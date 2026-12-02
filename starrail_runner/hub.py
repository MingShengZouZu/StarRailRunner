"""StarRailHub 轻 Hub 协议实现（严格遵循 CONTRACT.md v2.3）。

职责：
1. 目录定位器：STARRAIL_DATA_DIR / STARRAIL_HUB_HOME / %LOCALAPPDATA%\\StarRailHub\\bootstrap.json；
2. StarRailCore 三层分包就绪状态检测（校验 manifest.json 与磁盘实际目录非空）；
3. 共享用户存档前向无损原子读写：inventory.json（powerMax=300、旧别名兼容）、farm_plan.json；
4. 运行时服务发现（services.json）、Win32 GetTcpTable 监听表预检、无代理回环请求、FindWindowW 单实例唤醒。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import APP_ID, __version__

BOOTSTRAP_SCHEMA = "starrail-hub-bootstrap-v1"
INVENTORY_SCHEMA = "starrail-inventory-v1"
FARM_PLAN_SCHEMA = "starrail-farm-plan-v1"
DEFAULT_POWER_MAX = 300


# ---------------------------------------------------------------------------
# 1. 路径定位（§2.1 & §2.2）
# ---------------------------------------------------------------------------

def app_root() -> Path:
    """程序源码根目录（冻结后为 PyInstaller _MEIPASS 目录）。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parents[1]


def app_dir() -> Path:
    """可执行文件或仓库所在目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def bootstrap_dir() -> Path:
    """C 盘唯一固定门牌号目录：%LOCALAPPDATA%\\StarRailHub。"""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        return Path(base) / "StarRailHub"
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(xdg) / "StarRailHub"


def bootstrap_path() -> Path:
    return bootstrap_dir() / "bootstrap.json"


def get_data_root() -> Path | None:
    """解析生态总目录 <dataRoot>（绝不硬编码 StarRailHubData）；未配置时返回 None。"""
    env = (os.environ.get("STARRAIL_HUB_HOME") or "").strip()
    if env:
        return Path(os.path.expanduser(env)).resolve()
    bp = bootstrap_path()
    if bp.is_file():
        try:
            cfg = json.loads(bp.read_text(encoding="utf-8"))
            if isinstance(cfg, dict):
                raw = str(cfg.get("dataRoot") or "").strip()
                if raw:
                    return Path(os.path.expanduser(raw)).resolve()
        except Exception:
            pass
    return None


def get_data_dir(root: Path | None = None) -> Path | None:
    """解析 StarRailCore 底库目录 <dataDir>（STARRAIL_DATA_DIR 最高优先级）。"""
    env = (os.environ.get("STARRAIL_DATA_DIR") or "").strip()
    if env:
        return Path(os.path.expanduser(env)).resolve()
    dr = root or get_data_root()
    return (dr / "data") if dr else None


def needs_bootstrap() -> bool:
    return get_data_root() is None


def default_suggested_root() -> Path:
    """首次引导建议的默认目录（优先当前程序所在非 C 盘，不占系统盘）。"""
    if os.name == "nt":
        drive, _ = os.path.splitdrive(str(app_dir()))
        if drive and drive.upper() != "C:":
            return Path(drive + os.sep) / "StarRailHubData"
        return (Path.home() / "Documents" / "StarRailHubData").resolve()
    return (Path.home() / "StarRailHubData").resolve()


def user_dir(root: Path | None = None) -> Path | None:
    dr = root or get_data_root()
    return (dr / "user") if dr else None


def cache_dir(app_id: str = APP_ID, root: Path | None = None) -> Path:
    dr = root or get_data_root()
    if dr:
        return dr / "cache" / app_id
    return bootstrap_dir() / "cache" / app_id


def logs_dir(root: Path | None = None) -> Path:
    dr = root or get_data_root()
    if dr:
        return dr / "logs"
    return bootstrap_dir() / "logs"


def log_path(app_id: str = APP_ID, root: Path | None = None) -> Path:
    return logs_dir(root) / f"{app_id}.log"


def services_path(root: Path | None = None) -> Path | None:
    dr = root or get_data_root()
    return (dr / "services.json") if dr else None


def inventory_path(root: Path | None = None) -> Path | None:
    ud = user_dir(root)
    return (ud / "inventory.json") if ud else None


def farm_plan_path(root: Path | None = None) -> Path | None:
    ud = user_dir(root)
    return (ud / "farm_plan.json") if ud else None


def runner_settings_path(root: Path | None = None) -> Path:
    return cache_dir(APP_ID, root) / "settings.json"


def ensure_layout(root: str | Path) -> Path:
    norm = Path(os.path.expanduser(str(root))).resolve()
    for sub in (norm, norm / "data", norm / "user", norm / "cache" / APP_ID, norm / "logs"):
        sub.mkdir(parents=True, exist_ok=True)
    return norm


def atomic_write_json(path: str | Path, payload: Any) -> None:
    """写同目录临时文件 + flush/fsync + 原子 os.replace。"""
    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def save_bootstrap(root: str | Path) -> Path:
    norm = ensure_layout(root)
    atomic_write_json(bootstrap_path(), {
        "schema": BOOTSTRAP_SCHEMA,
        "dataRoot": str(norm),
    })
    return norm


# ---------------------------------------------------------------------------
# 2. StarRailCore 分包就绪检测（§3.3 & §4.1）
# ---------------------------------------------------------------------------

def _dir_has_files(path: Path) -> bool:
    if not path.is_dir():
        return False
    for _, _, files in os.walk(path):
        if files:
            return True
    return False


def inspect_core_packs(data_dir: Path | None = None) -> dict[str, Any]:
    """检查 StarRailCore 三层分包状态：校验 manifest.json 与磁盘目录非空。"""
    dd = data_dir or get_data_dir()
    manifest_file = (dd / "manifest.json") if dd else None
    manifest: dict[str, Any] = {}
    if manifest_file and manifest_file.is_file():
        try:
            loaded = json.loads(manifest_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                manifest = loaded
        except Exception:
            manifest = {}

    manifest_packs = manifest.get("packs") if isinstance(manifest.get("packs"), dict) else {}

    def _pack_state(pack_id: str, disk_ok: bool) -> dict[str, Any]:
        meta = manifest_packs.get(pack_id) if isinstance(manifest_packs.get(pack_id), dict) else None
        return {
            "installed": bool(disk_ok),
            "inManifest": meta is not None,
            "version": (meta or {}).get("version"),
            "sha256": (meta or {}).get("sha256"),
        }

    core_meta_ok = bool(dd and (dd / "data.json").is_file())
    icons_ok = bool(dd and _dir_has_files(dd / "assets" / "icon"))
    art_ok = bool(dd and _dir_has_files(dd / "assets" / "image"))

    return {
        "dataDir": str(dd) if dd else "",
        "manifestExists": bool(manifest_file and manifest_file.is_file()),
        "version": manifest.get("version"),
        "gameVersion": manifest.get("gameVersion"),
        "updatedAt": manifest.get("updatedAt"),
        "packs": {
            "core-meta": _pack_state("core-meta", core_meta_ok),
            "icons-common": _pack_state("icons-common", icons_ok),
            "art-hd": _pack_state("art-hd", art_ok),
        },
        "ready": core_meta_ok,
    }


# ---------------------------------------------------------------------------
# 3. 共享用户存档前向无损原子读写（§4.1）
# ---------------------------------------------------------------------------

def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _normalize_stamina(raw: Any) -> dict[str, Any]:
    """读取 stamina，兼容旧别名 current->power / max->powerMax / reserve->reservedPower，默认 powerMax=300。"""
    src = dict(raw) if isinstance(raw, dict) else {}
    out = dict(src)

    if "power" not in out and "current" in out:
        out["power"] = out["current"]
    if "powerMax" not in out and "max" in out:
        out["powerMax"] = out["max"]
    if "reservedPower" not in out and "reserve" in out:
        out["reservedPower"] = out["reserve"]

    out.setdefault("power", 0)
    out.setdefault("powerMax", DEFAULT_POWER_MAX)
    out.setdefault("reservedPower", 0)
    return out


def read_inventory(root: Path | None = None) -> dict[str, Any]:
    """读取 <dataRoot>/user/inventory.json，保留所有未知字段并归一化 stamina 别名。"""
    path = inventory_path(root)
    raw: dict[str, Any] = {}
    if path and path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except Exception:
            raw = {}

    merged = dict(raw)
    merged["schema"] = raw.get("schema") or INVENTORY_SCHEMA
    merged["rev"] = int(raw.get("rev") or 0)
    merged["updatedAt"] = raw.get("updatedAt") or ""
    merged["source"] = raw.get("source") or ""
    merged["items"] = dict(raw.get("items")) if isinstance(raw.get("items"), dict) else {}
    merged["stamina"] = _normalize_stamina(raw.get("stamina"))
    return merged


def write_inventory(patch: dict[str, Any], source: str = APP_ID, root: Path | None = None) -> dict[str, Any]:
    """前向无损合并写入 inventory.json：保留未知顶层域与未知 stamina 子字段，递增 rev。"""
    path = inventory_path(root)
    if not path:
        raise RuntimeError("未配置 <dataRoot>，无法写入 inventory.json")

    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            existing = {}

    merged = dict(existing)
    for k, v in patch.items():
        if k in ("items", "stamina", "rev", "schema", "updatedAt", "source"):
            continue
        merged[k] = v

    if "items" in patch and isinstance(patch["items"], dict):
        items = dict(existing.get("items")) if isinstance(existing.get("items"), dict) else {}
        items.update(patch["items"])
        merged["items"] = items
    else:
        merged["items"] = dict(existing.get("items")) if isinstance(existing.get("items"), dict) else {}

    existing_stamina = _normalize_stamina(existing.get("stamina"))
    if "stamina" in patch and isinstance(patch["stamina"], dict):
        patch_stamina = dict(patch["stamina"])
        # 归一化补丁中的旧别名
        if "current" in patch_stamina and "power" not in patch_stamina:
            patch_stamina["power"] = patch_stamina.pop("current")
        if "max" in patch_stamina and "powerMax" not in patch_stamina:
            patch_stamina["powerMax"] = patch_stamina.pop("max")
        if "reserve" in patch_stamina and "reservedPower" not in patch_stamina:
            patch_stamina["reservedPower"] = patch_stamina.pop("reserve")
        existing_stamina.update(patch_stamina)
    merged["stamina"] = existing_stamina

    merged["schema"] = INVENTORY_SCHEMA
    merged["rev"] = int(existing.get("rev") or 0) + 1
    merged["updatedAt"] = _utc_now()
    merged["source"] = source

    atomic_write_json(path, merged)
    return merged


def read_farm_plan(root: Path | None = None) -> dict[str, Any]:
    """读取 <dataRoot>/user/farm_plan.json（Calc 产出 -> Runner 消费）。"""
    path = farm_plan_path(root)
    raw: dict[str, Any] = {}
    if path and path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except Exception:
            raw = {}

    merged = dict(raw)
    merged["schema"] = raw.get("schema") or FARM_PLAN_SCHEMA
    merged["rev"] = int(raw.get("rev") or 0)
    merged["updatedAt"] = raw.get("updatedAt") or ""
    merged["source"] = raw.get("source") or ""
    merged["rows"] = list(raw.get("rows")) if isinstance(raw.get("rows"), list) else []
    return merged


def write_farm_plan(rows: list[dict[str, Any]], source: str = APP_ID,
                    extra: dict[str, Any] | None = None, root: Path | None = None) -> dict[str, Any]:
    """前向无损合并写入 <dataRoot>/user/farm_plan.json。"""
    path = farm_plan_path(root)
    if not path:
        raise RuntimeError("未配置 <dataRoot>，无法写入 farm_plan.json")

    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            existing = {}

    merged = dict(existing)
    if isinstance(extra, dict):
        for k, v in extra.items():
            if k not in ("schema", "rev", "updatedAt", "source", "rows"):
                merged[k] = v

    merged["schema"] = FARM_PLAN_SCHEMA
    merged["rev"] = int(existing.get("rev") or 0) + 1
    merged["updatedAt"] = _utc_now()
    merged["source"] = source
    merged["rows"] = list(rows)
    atomic_write_json(path, merged)
    return merged


def load_runner_settings(root: Path | None = None) -> dict[str, Any]:
    path = runner_settings_path(root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_runner_settings(changes: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    current = load_runner_settings(root)
    for k, v in changes.items():
        if v is None:
            current.pop(k, None)
        else:
            current[k] = v
    atomic_write_json(runner_settings_path(root), current)
    return current


# ---------------------------------------------------------------------------
# 4. 运行时服务发现与 Windows 性能约定（§4.1 & §4.3）
# ---------------------------------------------------------------------------

def is_pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            try:
                code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def get_listening_ports() -> set[int] | None:
    """通过 Win32 iphlpapi.GetTcpTable 一次性获取本机 LISTEN 端口集合（<1ms）。
    返回 None 表示当前平台或沙箱不支持，调用方可降级为直接探测。
    """
    if os.name != "nt":
        return None
    try:
        iphlpapi = ctypes.windll.iphlpapi
        MIB_TCP_STATE_LISTEN = 2

        class MIB_TCPROW(ctypes.Structure):
            _fields_ = [
                ("dwState", ctypes.wintypes.DWORD),
                ("dwLocalAddr", ctypes.wintypes.DWORD),
                ("dwLocalPort", ctypes.wintypes.DWORD),
                ("dwRemoteAddr", ctypes.wintypes.DWORD),
                ("dwRemotePort", ctypes.wintypes.DWORD),
            ]

        size = ctypes.wintypes.DWORD(0)
        rc = iphlpapi.GetTcpTable(None, ctypes.byref(size), False)
        if rc not in (0, 122):  # ERROR_INSUFFICIENT_BUFFER = 122
            return None
        buf = ctypes.create_string_buffer(size.value)
        rc = iphlpapi.GetTcpTable(buf, ctypes.byref(size), False)
        if rc != 0:
            return None

        count = ctypes.c_uint32.from_buffer(buf, 0).value
        row_size = ctypes.sizeof(MIB_TCPROW)
        ports: set[int] = set()
        for idx in range(count):
            offset = 4 + idx * row_size
            if offset + row_size > size.value:
                break
            row = MIB_TCPROW.from_buffer(buf, offset)
            if row.dwState == MIB_TCP_STATE_LISTEN:
                ports.add(socket.ntohs(row.dwLocalPort & 0xFFFF))
        return ports
    except Exception:
        return None


def http_get_local(url: str, timeout: float = 1.2) -> bytes | None:
    """访问本地 127.0.0.1 服务：强制 ProxyHandler({}) 绕过系统代理。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            if 200 <= resp.status < 300:
                return resp.read()
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return None


def get_live_service(app_id: str, root: Path | None = None) -> dict[str, Any] | None:
    sp = services_path(root)
    if not sp or not sp.is_file():
        return None
    try:
        data = json.loads(sp.read_text(encoding="utf-8"))
        entry = data.get(app_id) if isinstance(data, dict) else None
        if not isinstance(entry, dict):
            return None
        pid = int(entry.get("pid") or 0)
        url = str(entry.get("url") or "").strip().rstrip("/")
        if not url or not is_pid_alive(pid):
            return None
        # 若能解析端口，先用 GetTcpTable 预检避免盲连阻塞
        ports = get_listening_ports()
        if ports is not None:
            try:
                port_part = url.rsplit(":", 1)[-1].split("/", 1)[0]
                if port_part.isdigit() and int(port_part) not in ports:
                    return None
            except Exception:
                pass
        return entry
    except Exception:
        return None


def register_service(app_id: str, url: str, version: str = __version__,
                     root: Path | None = None, pid: int | None = None) -> bool:
    sp = services_path(root)
    if not sp:
        return False
    try:
        data: dict[str, Any] = {}
        if sp.is_file():
            loaded = json.loads(sp.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        data[app_id] = {
            "url": url.rstrip("/"),
            "pid": os.getpid() if pid is None else int(pid),
            "version": str(version or __version__),
            "updatedAt": _utc_now(),
        }
        atomic_write_json(sp, data)
        return True
    except Exception:
        return False


def unregister_service(app_id: str = APP_ID, root: Path | None = None, pid: int | None = None) -> bool:
    sp = services_path(root)
    if not sp or not sp.is_file():
        return False
    try:
        data = json.loads(sp.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or app_id not in data:
            return False
        want_pid = os.getpid() if pid is None else int(pid)
        cur = data.get(app_id)
        if isinstance(cur, dict) and cur.get("pid") not in (None, want_pid):
            return False
        data.pop(app_id, None)
        atomic_write_json(sp, data)
        return True
    except Exception:
        return False


def focus_existing_window(title: str) -> bool:
    """单实例毫秒级唤醒：通过 Win32 FindWindowW 前置已有窗口。"""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, title)
        if not hwnd:
            return False
        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False
