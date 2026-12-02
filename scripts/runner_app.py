#!/usr/bin/env python3
"""StarRailRunner 统一启动入口（独立无边框窗口 / --no-gui 供 StarRailToolbox 多标签内嵌）。"""
from __future__ import annotations

import argparse
import atexit
import logging
import signal
import sys
import threading
import time
from pathlib import Path

# 确保从 scripts/ 直接运行时也能导入根目录下 starrail_runner 包
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from starrail_runner import APP_ID, DEFAULT_PORT, WINDOW_TITLE, __version__, desktop, hub, server  # noqa: E402


def _setup_logging() -> None:
    try:
        lp = hub.log_path(APP_ID)
        lp.parent.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            filename=str(lp),
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(message)s",
            encoding="utf-8",
        )
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="StarRailRunner — StarRailHub 自动化刷本执行器前端")
    parser.add_argument("--no-gui", action="store_true", help="仅启动本地 HTTP 服务，不创建桌面窗口（Toolbox 内嵌模式）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"本地监听端口（默认 {DEFAULT_PORT}）")
    args = parser.parse_args(argv)

    _setup_logging()

    # 单实例毫秒级唤醒（§4.3）：独立窗口模式优先 FindWindowW 前置
    if not args.no_gui and hub.focus_existing_window(WINDOW_TITLE):
        return 0

    port = int(args.port)
    try:
        httpd, _guard = server.create_server(port=port)
    except OSError as e:
        logging.error("端口 %s 启动失败：%s", port, e)
        if not args.no_gui:
            hub.focus_existing_window(WINDOW_TITLE)
        return 1

    base_url = f"http://127.0.0.1:{port}"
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
