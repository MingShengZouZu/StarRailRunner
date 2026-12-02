"""本地回环 HTTP 服务（仅绑定 127.0.0.1，遵循 CONTRACT.md v2.5 §4.2 / §5.1 / §5.3 / §5.4）。"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from . import (
    APP_ID,
    APP_NAME,
    CONTRACT_VERSION,
    DEFAULT_PORT,
    __version__,
    bootstrap_sync,
    config,
    data,
    detect,
    hub,
    plan as plan_mod,
    runner,
    security,
)

MAX_BODY_BYTES = 256 * 1024  # 256 KB 请求体上限


def _strict_int(val: Any, name: str, lo: int, hi: int, default: int) -> int:
    if val is None:
        return default
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{name} 必须是整数")
    n = int(val)
    if n < lo or n > hi:
        raise ValueError(f"{name} 超出允许范围 [{lo}, {hi}]")
    return n


def _strict_bool(val: Any, name: str, default: bool) -> bool:
    if val is None:
        return default
    if not isinstance(val, bool):
        raise ValueError(f"{name} 必须是布尔值")
    return val


def create_server(
    port: int = DEFAULT_PORT,
    *,
    embedded: bool = False,
    web_dir: Path | None = None,
    data_store: data.DataStore | None = None,
    guard: security.SessionGuard | None = None,
    dir_picker: Callable[[str, str], str] | None = None,
    sync_mgr: bootstrap_sync.CoreSyncManager | None = None,
    update_mgr: bootstrap_sync.AppUpdateManager | None = None,
) -> tuple[ThreadingHTTPServer, security.SessionGuard]:
    """创建仅监听 127.0.0.1 的 HTTP 服务实例（便于测试注入依赖）。"""
    web_root = (web_dir or (hub.app_root() / "web")).resolve()
    store = data_store or data.store
    session_guard = guard or security.SessionGuard(port=port)
    core_sync = sync_mgr or bootstrap_sync.sync_manager
    app_upd = update_mgr or bootstrap_sync.app_updater
    bound_port_box = [port]

    class RunnerHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            # 静默控制台刷屏；重要错误走日志
            return

        # ---------------- 基础响应辅助 ----------------

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8")

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length")
            if raw_len is None:
                return {}
            try:
                length = int(raw_len)
            except ValueError as e:
                raise security.SecurityError(400, "无效的 Content-Length") from e
            if length < 0 or length > MAX_BODY_BYTES:
                raise security.SecurityError(413, f"请求体超过上限（{MAX_BODY_BYTES} 字节）")
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                raise security.SecurityError(400, f"非法 JSON 请求体：{e}") from e
            if not isinstance(parsed, dict):
                raise security.SecurityError(400, "JSON 顶层必须是对象")
            return parsed

        def _serve_file(self, file_path: Path, *, cache_control: str = "no-cache") -> None:
            if not file_path.is_file():
                self._send_json(404, {"ok": False, "error": "资源不存在"})
                return
            raw = file_path.read_bytes()
            etag = f'"{hashlib.md5(raw).hexdigest()}"'
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.end_headers()
                return
            mime, _ = mimetypes.guess_type(str(file_path))
            ctype = mime or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
                ctype = f"{ctype}; charset=utf-8"
            self._send_bytes(200, raw, ctype, {"ETag": etag, "Cache-Control": cache_control})

        # ---------------- GET 路由 ----------------

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            try:
                session_guard.validate_host(self.headers)
            except security.SecurityError as e:
                self._send_json(e.status, {"ok": False, "error": e.message})
                return

            if path == "/api/status":
                packs = hub.inspect_core_packs()
                dr = hub.get_data_root()
                self._send_json(200, {
                    "ok": True,
                    "id": APP_ID,
                    "version": __version__,
                    "pid": os.getpid(),
                    "embedded": bool(embedded),
                    "status": "ok",
                    "app": APP_ID,
                    "name": APP_NAME,
                    "contractVersion": CONTRACT_VERSION,
                    "port": bound_port_box[0],
                    "dataRoot": str(dr) if dr else "",
                    "coreReady": packs["ready"],
                })
                return

            if path == "/api/hub/status":
                dr = hub.get_data_root()
                packs = hub.inspect_core_packs()
                self._send_json(200, {
                    "ok": True,
                    "needsBootstrap": dr is None,
                    "dataRoot": str(dr) if dr else "",
                    "suggestedRoot": str(hub.default_suggested_root()),
                    "bootstrapFile": str(hub.bootstrap_path()),
                    "core": packs,
                    "dataSource": store.data_source,
                    "auxSource": store.aux_source,
                })
                return

            if path == "/api/hub/sync/progress":
                self._send_json(200, core_sync.snapshot())
                return

            if path == "/api/hub/check-update":
                self._send_json(200, bootstrap_sync.check_app_update())
                return

            if path == "/api/hub/update/progress":
                self._send_json(200, app_upd.snapshot())
                return

            if path == "/api/options":
                self._handle_options()
                return

            if path == "/api/inventory":
                self._send_json(200, {"ok": True, "inventory": hub.read_inventory()})
                return

            if path == "/api/farm-plan":
                self._handle_get_farm_plan()
                return

            if path == "/api/m7a/detect":
                self._send_json(200, {"ok": True, **detect.detect_m7a()})
                return

            if path == "/api/m7a/status":
                busy, why = runner.busy_state()
                st = runner.status()
                self._send_json(200, {
                    "ok": True,
                    "busy": busy,
                    "busyWhy": why,
                    "dir": str(detect.resolve_m7a_dir() or ""),
                    **st,
                })
                return

            if path.startswith("/assets/"):
                rel = urllib.parse.unquote(path[len("/assets/"):])
                # 先查 StarRailCore 底库 assets/，再回退模块私有 web/assets/（如 app.svg）
                assets_root = store.assets_dir
                if assets_root:
                    target = security.safe_resolve(assets_root, rel)
                    if target and target.is_file():
                        self._serve_file(target, cache_control="public, max-age=604800")
                        return
                local_asset = security.safe_resolve(web_root / "assets", rel)
                if local_asset and local_asset.is_file():
                    self._serve_file(local_asset, cache_control="public, max-age=86400")
                    return
                self._send_json(404, {"ok": False, "error": "素材不存在"})
                return

            if path in ("/", "/index.html"):
                index_file = web_root / "index.html"
                if not index_file.is_file():
                    self._send_json(404, {"ok": False, "error": "缺少 web/index.html"})
                    return
                html = index_file.read_text(encoding="utf-8")
                meta = f'<meta name="sr-token" content="{session_guard.token}">'
                if "</head>" in html:
                    html = html.replace("</head>", f"  {meta}\n</head>", 1)
                else:
                    html = meta + html
                self._send_bytes(200, html.encode("utf-8"), "text/html; charset=utf-8")
                return

            target = security.safe_resolve(web_root, path.lstrip("/"))
            if target and target.is_file():
                self._serve_file(target)
                return
            self._send_json(404, {"ok": False, "error": "页面或接口不存在"})

        # ---------------- POST 路由 ----------------

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            # 所有写/执行接口强制 §4.2 安全校验
            high_risk = path in (
                "/api/hub/data-root",
                "/api/hub/pick-dir",
                "/api/hub/sync",
                "/api/hub/sync/cancel",
                "/api/hub/update/apply",
                "/api/hub/update/cancel",
                "/api/hub/open-url",
                "/api/inventory",
                "/api/farm-plan",
                "/api/m7a/dir",
                "/api/m7a/settings",
                "/api/run/start",
                "/api/run/control",
            )
            try:
                session_guard.check_write(self.headers, require_token=high_risk)
                body = self._read_json_body()
            except security.SecurityError as e:
                self._send_json(e.status, {"ok": False, "error": e.message})
                return

            try:
                if path == "/api/plan":
                    self._handle_plan(body)
                elif path == "/api/hub/data-root":
                    self._handle_set_data_root(body)
                elif path == "/api/hub/pick-dir":
                    self._handle_pick_dir(body)
                elif path == "/api/hub/sync":
                    raw_root = str(body.get("dataRoot") or "").strip() or None
                    rotate = _strict_bool(body.get("rotateMirror"), "rotateMirror", False)
                    snap = core_sync.start(raw_root, rotate_mirror=rotate)
                    self._send_json(200, {"ok": True, **snap})
                elif path == "/api/hub/sync/cancel":
                    snap = core_sync.cancel()
                    self._send_json(200, {"ok": True, **snap})
                elif path == "/api/hub/update/apply":
                    if embedded:
                        self._send_json(409, {"ok": False, "error": "当前由 StarRailToolbox 托管，请在 Toolbox 中统一更新"})
                        return
                    patch_url = str(body.get("patchUrl") or "").strip()
                    sha_url = str(body.get("patchSha256Url") or "").strip()
                    rotate = _strict_bool(body.get("rotateMirror"), "rotateMirror", False)
                    snap = app_upd.start(patch_url=patch_url, patch_sha256_url=sha_url, rotate_mirror=rotate)
                    self._send_json(200, {"ok": True, **snap})
                elif path == "/api/hub/update/cancel":
                    snap = app_upd.cancel()
                    self._send_json(200, {"ok": True, **snap})
                elif path == "/api/hub/open-url":
                    raw_url = str(body.get("url") or "").strip()
                    opened = bootstrap_sync.open_safe_release_url(raw_url)
                    self._send_json(200, {"ok": True, "opened": opened})
                elif path == "/api/inventory":
                    saved = hub.write_inventory(body, source=APP_ID)
                    self._send_json(200, {"ok": True, "inventory": saved})
                elif path == "/api/farm-plan":
                    rows = body.get("rows")
                    if not isinstance(rows, list):
                        self._send_json(400, {"ok": False, "error": "rows 必须是数组"})
                        return
                    saved = hub.write_farm_plan(rows, source=APP_ID)
                    self._send_json(200, {"ok": True, "farmPlan": saved})
                elif path == "/api/m7a/dir":
                    raw_dir = body.get("dir")
                    if not isinstance(raw_dir, str):
                        self._send_json(400, {"ok": False, "error": "dir 必须是字符串"})
                        return
                    res = detect.set_m7a_dir(raw_dir)
                    if res.get("ok"):
                        store.reset()
                    self._send_json(200 if res.get("ok") else 400, res)
                elif path == "/api/m7a/settings":
                    settings = body.get("settings")
                    if not isinstance(settings, dict):
                        self._send_json(400, {"ok": False, "error": "settings 必须是对象"})
                        return
                    res = config.apply(None, settings)
                    self._send_json(200, {"ok": True, "backup": str(res.backup), "changed": res.changed})
                elif path == "/api/run/start":
                    self._handle_run_start(body)
                elif path == "/api/run/control":
                    action = body.get("action")
                    if not isinstance(action, str) or action not in ("pause", "resume", "stop"):
                        self._send_json(400, {"ok": False, "error": "action 仅支持 pause / resume / stop"})
                        return
                    self._send_json(200, runner.control(action))
                else:
                    self._send_json(404, {"ok": False, "error": "未知接口"})
            except config.BusyError as e:
                self._send_json(409, {"ok": False, "busy": True, "error": str(e)})
            except (ValueError, KeyError, FileNotFoundError) as e:
                self._send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self._send_json(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})

        # ---------------- 具体业务处理器 ----------------

        def _handle_options(self) -> None:
            dr = hub.get_data_root()
            packs = hub.inspect_core_packs()
            chars: list[dict[str, Any]] = []
            cones: list[dict[str, Any]] = []
            core_error = ""
            try:
                chars = store.character_cards()
                cones = store.cone_cards()
            except Exception as e:
                core_error = str(e)

            m7a_dir = detect.resolve_m7a_dir()
            m7a_settings: dict[str, Any] = {}
            try:
                m7a_settings = config.read_settings()
            except Exception as e:
                m7a_settings = {"error": str(e)}

            busy, why = runner.busy_state()
            st = runner.status()
            inv = hub.read_inventory()
            fp = hub.read_farm_plan()

            self._send_json(200, {
                "ok": True,
                "version": __version__,
                "needsBootstrap": dr is None,
                "dataRoot": str(dr) if dr else "",
                "suggestedRoot": str(hub.default_suggested_root()),
                "core": packs,
                "coreError": core_error,
                "auxAvailable": store.load_aux().get("available", False),
                "characters": chars,
                "cones": cones,
                "instances": store.instance_catalog(),
                "m7a": {
                    "dir": str(m7a_dir) if m7a_dir else "",
                    "exe_exists": bool(m7a_dir and (m7a_dir / "m7a.exe").is_file()),
                    "config_exists": bool(m7a_dir and (m7a_dir / "config.yaml").is_file()),
                    "version": st.get("version"),
                    "gui_running": bool(st.get("gui_running")),
                    "active_run": st.get("active_run"),
                    "busy": busy,
                    "busy_why": why,
                },
                "settings": m7a_settings,
                "inventory": {
                    "rev": inv.get("rev", 0),
                    "updatedAt": inv.get("updatedAt", ""),
                    "source": inv.get("source", ""),
                    "itemCount": len(inv.get("items") or {}),
                    "stamina": inv.get("stamina"),
                },
                "farmPlan": {
                    "rev": fp.get("rev", 0),
                    "updatedAt": fp.get("updatedAt", ""),
                    "source": fp.get("source", ""),
                    "rowCount": len(fp.get("rows") or []),
                },
            })

        def _handle_get_farm_plan(self) -> None:
            shared = hub.read_farm_plan()
            rows = shared.get("rows") or []
            if not rows:
                self._send_json(200, {"ok": True, "empty": True, "shared": shared})
                return
            p = plan_mod.plan_from_shared_farm_plan(shared, store=store)
            out = p.to_dict(store=store)
            out["yaml"] = config.render_power_plan(p.rows)
            out["shared"] = {
                "rev": shared.get("rev", 0),
                "updatedAt": shared.get("updatedAt", ""),
                "source": shared.get("source", ""),
            }
            self._send_json(200, out)

        def _handle_plan(self, body: dict[str, Any]) -> None:
            character = body.get("character")
            if not isinstance(character, str) or not character.strip():
                raise ValueError("character 必须是非空字符串")
            cone_raw = body.get("cone")
            if cone_raw is not None and not isinstance(cone_raw, str):
                raise ValueError("cone 必须是字符串或 null")
            cone = (cone_raw or "").strip() or None

            level = _strict_int(body.get("level"), "level", 1, 80, 80)
            cone_level = _strict_int(body.get("cone_level"), "cone_level", 1, 80, 80)
            relic_times = _strict_int(body.get("relic_times"), "relic_times", 0, 999, 0)
            traces = _strict_bool(body.get("traces"), "traces", True)
            use_inventory = _strict_bool(body.get("use_inventory"), "use_inventory", False)

            inv_items = hub.read_inventory().get("items") if use_inventory else None
            p = plan_mod.build_plan(
                character.strip(),
                cone=cone,
                level=level,
                traces=traces,
                relic_times=relic_times,
                cone_level=cone_level,
                inventory_items=inv_items,
                store=store,
            )
            out = p.to_dict(store=store)
            out["yaml"] = config.render_power_plan(p.rows)
            self._send_json(200, out)

        def _handle_set_data_root(self, body: dict[str, Any]) -> None:
            raw = body.get("dataRoot")
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError("dataRoot 必须是非空路径字符串")
            saved = hub.save_bootstrap(raw.strip())
            store.reset()
            packs = hub.inspect_core_packs(saved / "data")
            self._send_json(200, {
                "ok": True,
                "dataRoot": str(saved),
                "core": packs,
            })

        def _handle_pick_dir(self, body: dict[str, Any]) -> None:
            title = str(body.get("title") or "选择文件夹")
            initial = str(body.get("initialDir") or "")
            if dir_picker is not None:
                chosen = dir_picker(title, initial)
            else:
                from .desktop import pick_directory_native

                chosen = pick_directory_native(title, initial)
            self._send_json(200, {"ok": True, "path": chosen or ""})

        def _handle_run_start(self, body: dict[str, Any]) -> None:
            rows = body.get("rows")
            if not isinstance(rows, list) or not rows:
                raise ValueError("rows 必须是非空数组")
            clean_rows: list[dict[str, Any]] = []
            for idx, r in enumerate(rows):
                if not isinstance(r, dict):
                    raise ValueError(f"rows[{idx}] 必须是对象")
                kind = r.get("type")
                name = r.get("name")
                if not isinstance(kind, str) or not isinstance(name, str) or not kind.strip() or not name.strip():
                    raise ValueError(f"rows[{idx}] 缺少有效的 type/name")
                times = _strict_int(r.get("times"), f"rows[{idx}].times", 1, 999, 1)
                if not store.is_valid_instance(kind.strip(), name.strip()):
                    raise ValueError(f"不在小助手白名单中的副本：{kind} / {name}")
                clean_rows.append({"type": kind.strip(), "name": name.strip(), "times": times})

            settings = body.get("settings")
            if settings is not None and not isinstance(settings, dict):
                raise ValueError("settings 必须是对象")

            res = runner.apply_and_start(clean_rows, settings)
            status_code = 200 if res.get("ok") else (409 if res.get("busy") else 500)
            self._send_json(status_code, res)

    class _ExclusiveHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = False
        daemon_threads = True

    httpd = _ExclusiveHTTPServer(("127.0.0.1", port), RunnerHandler)
    actual_port = int(httpd.server_address[1])
    bound_port_box[0] = actual_port
    session_guard.set_port(actual_port)
    return httpd, session_guard


def bind_server_with_fallback(
    preferred_port: int = DEFAULT_PORT,
    *,
    embedded: bool = False,
    max_tries: int = 50,
    **kwargs: Any,
) -> tuple[ThreadingHTTPServer | None, security.SessionGuard | None, int, str]:
    """§5.3 端口冲突防闪退：
    1. 优先绑定 preferred_port；
    2. 若遇占用，先探活 GET /api/status：若 id 与自身一致则返回 mode='reused'；
    3. 若被第三方程序占用，则自动顺延寻找空闲端口（最后兜底 port=0），严禁直接崩溃闪退。
    """
    try:
        httpd, guard = create_server(port=preferred_port, embedded=embedded, **kwargs)
        actual_port = int(httpd.server_address[1])
        return httpd, guard, actual_port, "primary"
    except OSError:
        raw = hub.http_get_local(f"http://127.0.0.1:{preferred_port}/api/status", timeout=1.0)
        probe: Any = None
        if raw:
            try:
                probe = json.loads(raw.decode("utf-8"))
            except Exception:
                probe = None
        if isinstance(probe, dict) and probe.get("ok") and (
            probe.get("id") == APP_ID or probe.get("app") == APP_ID
        ):
            return None, None, preferred_port, "reused"

    for candidate in range(preferred_port + 1, preferred_port + 1 + max_tries):
        try:
            httpd, guard = create_server(port=candidate, embedded=embedded, **kwargs)
            actual_port = int(httpd.server_address[1])
            return httpd, guard, actual_port, "fallback"
        except OSError:
            continue

    httpd, guard = create_server(port=0, embedded=embedded, **kwargs)
    actual_port = int(httpd.server_address[1])
    return httpd, guard, actual_port, "fallback"
