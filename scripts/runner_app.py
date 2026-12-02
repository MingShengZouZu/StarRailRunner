#!/usr/bin/env python3
"""StarRailRunner 统一启动入口（独立无边框窗口 / --no-gui 内嵌 / --smoke-test 无头自检）。"""
from __future__ import annotations

import argparse
import atexit
import json
import logging
import logging.handlers
import signal
import sys
import threading
import time
import urllib.request
from pathlib import Path

# 确保从 scripts/ 直接运行时也能导入根目录下 starrail_runner 包
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from starrail_runner import APP_ID, DEFAULT_PORT, WINDOW_TITLE, __version__, desktop, hub, server  # noqa: E402

LOG_MAX_BYTES = 2 * 1024 * 1024  # §5.3 单文件轮转上限 ≤ 2 MB


def _setup_logging() -> None:
    try:
        lp = hub.log_path(APP_ID)
        lp.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            str(lp),
            maxBytes=LOG_MAX_BYTES,
            backupCount=2,
            encoding="utf-8",
        )
        logging.basicConfig(
            handlers=[handler],
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(message)s",
        )
    except Exception:
        pass


def run_smoke_test() -> int:
    """§5.3 无头启动自检：校验本地路由、静态资源与 §5.4 进度契约，通过后自动以退出码 0 退出。"""
    httpd, _guard = server.create_server(port=0, embedded=True)
    port = int(httpd.server_address[1])
    srv_thread = threading.Thread(target=httpd.serve_forever, name="sr-smoke-http", daemon=True)
    srv_thread.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = f"http://127.0.0.1:{port}"
    try:
        with opener.open(f"{base}/api/status", timeout=3.0) as r:
            st = json.loads(r.read().decode("utf-8"))
        assert st.get("ok") is True, f"/api/status ok!=True: {st}"
        assert st.get("id") == APP_ID, f"/api/status id mismatch: {st}"
        assert st.get("version") == __version__, f"/api/status version mismatch: {st}"
        assert isinstance(st.get("pid"), int), f"/api/status missing pid: {st}"
        assert isinstance(st.get("embedded"), bool), f"/api/status missing embedded: {st}"

        with opener.open(f"{base}/", timeout=3.0) as r:
            html = r.read().decode("utf-8")
        assert '<meta name="sr-token"' in html, "index.html missing sr-token meta"

        with opener.open(f"{base}/assets/app.svg", timeout=3.0) as r:
            svg = r.read().decode("utf-8")
        assert "<svg" in svg, "app.svg invalid"

        with opener.open(f"{base}/api/hub/sync/progress", timeout=3.0) as r:
            prog = json.loads(r.read().decode("utf-8"))
        for key in ("stage", "stageLabel", "percent", "downloadedBytes", "totalBytes", "speedBps", "mirror", "done", "error"):
            assert key in prog, f"/api/hub/sync/progress missing key: {key}"

        print(f"[SMOKE PASS] StarRailRunner v{__version__} (id={APP_ID}, port={port})")
        return 0
    except Exception as e:
        print(f"[SMOKE FAIL] {e}", file=sys.stderr)
        return 1
    finally:
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="StarRailRunner — StarRailHub 自动化刷本执行器前端")
    parser.add_argument("--no-gui", action="store_true", help="仅启动本地 HTTP 服务，不创建桌面窗口（Toolbox 内嵌模式）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"本地监听端口（默认 {DEFAULT_PORT}）")
    parser.add_argument("--smoke-test", action="store_true", help="无头启动自检（校验本地路由、静态资源与基础依赖后自动退出）")
    args = parser.parse_args(argv)

    if args.smoke_test:
        return run_smoke_test()

    _setup_logging()

    # 单实例毫秒级唤醒（§4.3）：独立窗口模式优先 FindWindowW 前置
    if not args.no_gui and hub.focus_existing_window(WINDOW_TITLE):
        return 0

    preferred_port = int(args.port)
    httpd, _guard, actual_port, bind_mode = server.bind_server_with_fallback(
        preferred_port,
        embedded=bool(args.no_gui),
    )
    if bind_mode == "reused" or httpd is None:
        logging.info("检测到已有 StarRailRunner 实例运行于 127.0.0.1:%s，复用已有实例", actual_port)
        if not args.no_gui:
            hub.focus_existing_window(WINDOW_TITLE)
        return 0

    if bind_mode == "fallback":
        logging.warning("默认端口 %s 已被其他程序占用，自动顺延至空闲端口 %s", preferred_port, actual_port)

    base_url = f"http://127.0.0.1:{actual_port}"
    hub.register_service(APP_ID, base_url, version=__version__)

    stop_event = threading.Event()

    def _cleanup() -> None:
        try:
            hub.unregister_service(APP_ID)
        except Exception:
            pass
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass

    atexit.register(_cleanup)

    def _on_signal(_signum: int, _frame: object) -> None:
        stop_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _on_signal)
            except Exception:
                pass

    srv_thread = threading.Thread(target=httpd.serve_forever, name="sr-runner-http", daemon=True)
    srv_thread.start()
    logging.info("StarRailRunner v%s listening on %s (no_gui=%s)", __version__, base_url, args.no_gui)

    if args.no_gui:
        try:
            while not stop_event.is_set():
                time.sleep(0.25)
        except KeyboardInterrupt:
            pass
        finally:
            _cleanup()
        return 0

    try:
        desktop.launch_window(f"{base_url}/?desktop=1")
    finally:
        _cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
