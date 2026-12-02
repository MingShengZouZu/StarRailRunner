"""StarRailCore 按需自拉底库、增量清单合并、轻量自更新与 §5.4 统一可视化下载进度。

严格遵循 CONTRACT.md v2.5 §3.3、§4.5、§5.4：
- 纯 Python 标准库（urllib / zipfile / hashlib / threading），零重依赖；
- 仅按 module.json requires（core-meta、icons-common）最小拉取，绝不拉取 art-hd；
- 公共镜像回退链 + 直连兜底（支持 <dataRoot>/user/settings.json 覆盖），零私网代理；
- 增量合并写入 <dataRoot>/data/manifest.json（同目录临时文件 + os.replace）；
- 统一进度 JSON 契约（stage / stageLabel / percent / downloadedBytes / totalBytes / speedBps / mirror / done / error）。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

from . import APP_ID, APP_NAME, __version__, data, hub

USER_AGENT = f"StarRailHub/{APP_ID}/{__version__}"
CORE_REPO = "MingShengZouZu/StarRailCore"
RUNNER_REPO = f"MingShengZouZu/{APP_NAME}"
CORE_RELEASE_BASE = f"https://github.com/{CORE_REPO}/releases/latest/download"
RUNNER_LATEST_API = f"https://api.github.com/repos/{RUNNER_REPO}/releases/latest"

REQUIRED_PACKS: tuple[str, ...] = ("core-meta", "icons-common")

# 公共 GitHub 加速镜像回退链（直连 "" 必选兜底；绝不包含任何开发者私网代理）
DEFAULT_MIRRORS: list[tuple[str, str]] = [
    ("gh-proxy.com", "https://gh-proxy.com/"),
    ("ghproxy.net", "https://ghproxy.net/"),
    ("GitHub 直连", ""),
]

CONNECT_TIMEOUT_S = 8.0
READ_TIMEOUT_S = 30.0


def load_mirror_chain(root: Path | None = None) -> list[tuple[str, str]]:
    """读取用户自定义镜像列表（<dataRoot>/user/settings.json），并始终追加直连兜底。"""
    mirrors: list[tuple[str, str]] = []
    ud = hub.user_dir(root)
    if ud:
        sp = ud / "settings.json"
        if sp.is_file():
            try:
                cfg = json.loads(sp.read_text(encoding="utf-8"))
                raw_list = cfg.get("githubMirrors") or cfg.get("mirrors")
                if isinstance(raw_list, list):
                    for item in raw_list:
                        if isinstance(item, str):
                            prefix = item.strip()
                            if prefix:
                                label = prefix.replace("https://", "").replace("http://", "").strip("/")
                                mirrors.append((label or "自定义镜像", prefix if prefix.endswith("/") else prefix + "/"))
            except Exception:
                pass
    if not mirrors:
        return list(DEFAULT_MIRRORS)
    if all(p != "" for _, p in mirrors):
        mirrors.append(("GitHub 直连", ""))
    return mirrors


def build_download_url(raw_url: str, mirror_prefix: str) -> str:
    if not mirror_prefix:
        return raw_url
    return f"{mirror_prefix.rstrip('/')}/{raw_url.lstrip('/')}"


def merge_local_manifest(
    data_dir: Path,
    remote_manifest: dict[str, Any],
    installed_pack_ids: list[str],
) -> dict[str, Any]:
    """§3.3 增量合并写入 <dataRoot>/data/manifest.json（保留其他模块已安装分包）。"""
    manifest_path = data_dir / "manifest.json"
    existing: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            existing = {}

    merged = dict(existing)
    merged["schema"] = remote_manifest.get("schema") or existing.get("schema") or "starrail-core-v1"
    if remote_manifest.get("version"):
        merged["version"] = remote_manifest["version"]
    if remote_manifest.get("gameVersion"):
        merged["gameVersion"] = remote_manifest["gameVersion"]
    merged["updatedAt"] = remote_manifest.get("updatedAt") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    existing_packs = existing.get("packs") if isinstance(existing.get("packs"), dict) else {}
    remote_packs = remote_manifest.get("packs") if isinstance(remote_manifest.get("packs"), dict) else {}
    merged_packs = dict(existing_packs)
    for pid in installed_pack_ids:
        if pid in remote_packs and isinstance(remote_packs[pid], dict):
            merged_packs[pid] = dict(remote_packs[pid])
    merged["packs"] = merged_packs

    hub.atomic_write_json(manifest_path, merged)
    return merged


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """安全解压 ZIP（防 Zip-Slip 路径穿越）。"""
    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            target = (dest_resolved / member.filename).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError as e:
                raise ValueError(f"压缩包包含非法路径：{member.filename}") from e
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, "r") as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    dst.write(chunk)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _parse_ver(tag: str) -> tuple[int, ...]:
    cleaned = tag.strip().lstrip("vV")
    parts = []
    for seg in cleaned.split("."):
        digits = "".join(ch for ch in seg if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def check_app_update(timeout: float = CONNECT_TIMEOUT_S) -> dict[str, Any]:
    """非阻塞查询 StarRailRunner 最新 Release（供顶栏静默提示）。"""
    req = urllib.request.Request(
        RUNNER_LATEST_API,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            info = json.loads(resp.read().decode("utf-8"))
        tag = str(info.get("tag_name") or "").strip()
        latest = tag.lstrip("vV") or __version__
        has_update = _parse_ver(latest) > _parse_ver(__version__)
        patch_url = ""
        release_zip_url = ""
        for asset in info.get("assets") or []:
            name = str(asset.get("name") or "")
            url = str(asset.get("browser_download_url") or "")
            if name.endswith("-app-patch.zip"):
                patch_url = url
            elif name.endswith("-release.zip"):
                release_zip_url = url
        return {
            "ok": True,
            "currentVersion": __version__,
            "latestVersion": latest,
            "hasUpdate": has_update,
            "releaseUrl": str(info.get("html_url") or f"https://github.com/{RUNNER_REPO}/releases"),
            "patchUrl": patch_url,
            "releaseZipUrl": release_zip_url,
        }
    except Exception as e:
        return {
            "ok": False,
            "currentVersion": __version__,
            "latestVersion": __version__,
            "hasUpdate": False,
            "releaseUrl": f"https://github.com/{RUNNER_REPO}/releases",
            "error": str(e),
        }


class CoreSyncManager:
    """线程安全的 StarRailCore 按需底库同步器（实现 §5.4 标准进度 JSON 契约）。"""

    def __init__(self, on_complete: Callable[[], None] | None = None) -> None:
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._mirror_offset = 0
        self._on_complete = on_complete
        self._state: dict[str, Any] = self._idle_state()

    @staticmethod
    def _idle_state() -> dict[str, Any]:
        return {
            "stage": "idle",
            "stageLabel": "等待初始化",
            "percent": 0.0,
            "downloadedBytes": 0,
            "totalBytes": 0,
            "speedBps": 0,
            "mirror": "",
            "done": True,
            "error": None,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def _update(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    def cancel(self) -> dict[str, Any]:
        self._cancel_event.set()
        if not self.is_running():
            self._update(stage="error", stageLabel="已取消下载", done=True, error="用户取消了下载")
        return self.snapshot()

    def start(
        self,
        data_root: str | Path | None = None,
        *,
        rotate_mirror: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return dict(self._state)
            if rotate_mirror:
                self._mirror_offset += 1
            offset = self._mirror_offset
            self._cancel_event.clear()
            self._state = {
                "stage": "connecting",
                "stageLabel": "正在连接 StarRailCore 镜像源...",
                "percent": 0.0,
                "downloadedBytes": 0,
                "totalBytes": 0,
                "speedBps": 0,
                "mirror": "",
                "done": False,
                "error": None,
            }
            self._thread = threading.Thread(
                target=self._run_worker,
                args=(data_root, offset),
                name="sr-core-sync",
                daemon=True,
            )
            self._thread.start()
            return dict(self._state)

    def _ordered_mirrors(self, root: Path, offset: int) -> list[tuple[str, str]]:
        chain = load_mirror_chain(root)
        if not chain:
            return [("GitHub 直连", "")]
        idx = offset % len(chain)
        return chain[idx:] + chain[:idx]

    def _fetch_remote_manifest(self, mirrors: list[tuple[str, str]]) -> tuple[dict[str, Any], str, str]:
        raw_url = f"{CORE_RELEASE_BASE}/manifest.json"
        last_err = "无法连接任何下载镜像"
        for label, prefix in mirrors:
            if self._cancel_event.is_set():
                raise RuntimeError("用户取消了下载")
            self._update(
                stage="connecting",
                stageLabel=f"正在连接 {label} 获取底库清单...",
                mirror=label,
            )
            url = build_download_url(raw_url, prefix)
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=CONNECT_TIMEOUT_S) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                if isinstance(payload, dict) and isinstance(payload.get("packs"), dict):
                    return payload, label, prefix
                last_err = f"{label} 返回的 manifest.json 格式无效"
            except Exception as e:
                last_err = f"{label} 连接失败：{e}"
        raise RuntimeError(last_err)

    def _download_pack(
        self,
        pack_id: str,
        filename: str,
        expected_sha256: str,
        expected_size: int,
        mirrors: list[tuple[str, str]],
        dest_file: Path,
        index: int,
        total_packs: int,
    ) -> str:
        raw_url = f"{CORE_RELEASE_BASE}/{filename}"
        last_err = f"下载 {filename} 失败"
        for label, prefix in mirrors:
            if self._cancel_event.is_set():
                raise RuntimeError("用户取消了下载")
            self._update(
                stage="connecting",
                stageLabel=f"正在连接 {label} ({index}/{total_packs})...",
                mirror=label,
                speedBps=0,
            )
            url = build_download_url(raw_url, prefix)
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=READ_TIMEOUT_S) as resp:
                    header_len = resp.headers.get("Content-Length")
                    total_bytes = int(header_len) if header_len and header_len.isdigit() else int(expected_size or 0)
                    downloaded = 0
                    started = time.monotonic()
                    last_tick = started
                    last_bytes = 0
                    dest_file.parent.mkdir(parents=True, exist_ok=True)
                    with open(dest_file, "wb") as out:
                        while True:
                            if self._cancel_event.is_set():
                                raise RuntimeError("用户取消了下载")
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            out.write(chunk)
                            downloaded += len(chunk)
                            now = time.monotonic()
                            dt = now - last_tick
                            if dt >= 0.12 or (total_bytes and downloaded >= total_bytes):
                                inst_speed = int((downloaded - last_bytes) / max(dt, 0.001))
                                avg_speed = int(downloaded / max(now - started, 0.001))
                                speed = inst_speed if inst_speed > 0 else avg_speed
                                pct = round((downloaded / total_bytes) * 100.0, 1) if total_bytes > 0 else 0.0
                                self._update(
                                    stage="downloading",
                                    stageLabel=f"正在下载 {filename} ({index}/{total_packs})",
                                    percent=min(pct, 99.9) if total_bytes > 0 else 0.0,
                                    downloadedBytes=downloaded,
                                    totalBytes=total_bytes,
                                    speedBps=speed,
                                    mirror=label,
                                )
                                last_tick = now
                                last_bytes = downloaded
                # 下载完毕 → SHA256 校验
                self._update(
                    stage="verifying",
                    stageLabel=f"正在校验 {filename} (SHA256)...",
                    percent=100.0 if total_bytes > 0 else 0.0,
                    downloadedBytes=downloaded,
                    totalBytes=total_bytes or downloaded,
                    speedBps=0,
                    mirror=label,
                )
                actual = sha256_file(dest_file)
                if expected_sha256 and actual != expected_sha256.lower():
                    raise RuntimeError(f"{filename} SHA256 校验不匹配")
                return label
            except RuntimeError as e:
                if "取消" in str(e):
                    raise
                last_err = str(e)
            except Exception as e:
                last_err = f"{label} 下载 {filename} 失败：{e}"
        raise RuntimeError(last_err)

    def _run_worker(self, data_root: str | Path | None, offset: int) -> None:
        tmp_files: list[Path] = []
        try:
            if data_root:
                target_root = hub.save_bootstrap(data_root)
            else:
                dr = hub.get_data_root()
                target_root = hub.ensure_layout(dr) if dr else hub.save_bootstrap(hub.default_suggested_root())

            data_dir = target_root / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            cache_tmp = hub.cache_dir(APP_ID, target_root) / "downloads"
            cache_tmp.mkdir(parents=True, exist_ok=True)

            mirrors = self._ordered_mirrors(target_root, offset)
            remote_manifest, active_label, active_prefix = self._fetch_remote_manifest(mirrors)
            # 优先使用已连通的镜像
            prioritized = [(active_label, active_prefix)] + [m for m in mirrors if m[0] != active_label]

            local_status = hub.inspect_core_packs(target_root)
            local_manifest = local_status.get("manifest") or {}
            local_packs = local_manifest.get("packs") if isinstance(local_manifest.get("packs"), dict) else {}
            remote_packs = remote_manifest.get("packs") or {}

            needed: list[tuple[str, dict[str, Any]]] = []
            for pid in REQUIRED_PACKS:
                rinfo = remote_packs.get(pid)
                if not isinstance(rinfo, dict):
                    continue
                linfo = local_packs.get(pid) if isinstance(local_packs.get(pid), dict) else {}
                pack_ok = (pid in local_status.get("installed", []))
                same_sha = bool(rinfo.get("sha256")) and str(linfo.get("sha256") or "").lower() == str(rinfo["sha256"]).lower()
                if not (pack_ok and same_sha):
                    needed.append((pid, rinfo))

            if not needed:
                if self._on_complete:
                    self._on_complete()
                self._update(
                    stage="done",
                    stageLabel="StarRailCore 底库已是最新版本",
                    percent=100.0,
                    speedBps=0,
                    done=True,
                    error=None,
                )
                return

            total_packs = len(needed)
            for idx, (pid, rinfo) in enumerate(needed, start=1):
                filename = str(rinfo.get("file") or f"{pid}.zip")
                expected_sha = str(rinfo.get("sha256") or "")
                expected_size = int(rinfo.get("size") or 0)
                zip_tmp = cache_tmp / f"{filename}.{os.getpid()}.part"
                tmp_files.append(zip_tmp)

                used_mirror = self._download_pack(
                    pid,
                    filename,
                    expected_sha,
                    expected_size,
                    prioritized,
                    zip_tmp,
                    idx,
                    total_packs,
                )
                self._update(
                    stage="extracting",
                    stageLabel=f"正在解压 {filename} ({idx}/{total_packs})...",
                    speedBps=0,
                    mirror=used_mirror,
                )
                safe_extract_zip(zip_tmp, data_dir)
                # §3.3 每校验解压通过一个分包，立即增量合并写入 manifest.json
                merge_local_manifest(data_dir, remote_manifest, [pid])
                try:
                    zip_tmp.unlink(missing_ok=True)
                except OSError:
                    pass

            if self._on_complete:
                self._on_complete()
            else:
                data.store.reload()

            self._update(
                stage="done",
                stageLabel="底库初始化完成，正在进入主界面...",
                percent=100.0,
                speedBps=0,
                done=True,
                error=None,
            )
        except Exception as e:
            self._update(
                stage="error",
                stageLabel="初始化失败",
                speedBps=0,
                done=True,
                error=str(e),
            )
        finally:
            for p in tmp_files:
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass


sync_manager = CoreSyncManager()
