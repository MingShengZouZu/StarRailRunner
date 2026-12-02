"""测试 §4.2 本地 HTTP 安全基线（Host/Origin/CSRF/Content-Type/会话令牌/路径穿越）。"""
from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path

from starrail_runner import data, server


def _start_test_server(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("STARRAIL_HUB_HOME", str(tmp_path))
    monkeypatch.delenv("STARRAIL_DATA_DIR", raising=False)
    st = data.DataStore()
    httpd, guard = server.create_server(port=0, data_store=st, dir_picker=lambda t, i: str(tmp_path))
    port = httpd.server_address[1]
    # 同步动态分配端口到安全守卫
    guard.port = port
    guard.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    guard.allowed_origins = {
        f"http://127.0.0.1:{port}",
        f"http://localhost:{port}",
        "http://127.0.0.1:8730",
        "http://localhost:8730",
    }
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    return httpd, port, guard.token


def _req(port: int, method: str, path: str, headers: dict[str, str] | None = None, body: bytes = b""):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, raw
    finally:
        conn.close()


def test_status_and_security_guards(tmp_path: Path, monkeypatch):
    httpd, port, token = _start_test_server(tmp_path, monkeypatch)
    try:
        # 1) 通用探活 /api/status 正常返回
        code, raw = _req(port, "GET", "/api/status", {"Host": f"127.0.0.1:{port}"})
        assert code == 200
        payload = json.loads(raw)
        assert payload["ok"] is True
        assert payload["app"] == "runner"

        # 2) DNS Rebinding: 非本机 Host 必须拒绝
        code, _ = _req(port, "GET", "/api/status", {"Host": "evil.example.com"})
        assert code == 403

        # 3) 跨站 Origin 发起写请求必须拒绝
        code, _ = _req(
            port,
            "POST",
            "/api/hub/data-root",
            {
                "Host": f"127.0.0.1:{port}",
                "Origin": "https://evil.example.com",
                "Content-Type": "application/json",
                "X-SR-Token": token,
            },
            json.dumps({"dataRoot": str(tmp_path)}).encode("utf-8"),
        )
        assert code == 403

        # 4) text/plain 承载 JSON 必须拒绝 (415)
        code, _ = _req(
            port,
            "POST",
            "/api/hub/data-root",
            {
                "Host": f"127.0.0.1:{port}",
                "Origin": f"http://127.0.0.1:{port}",
                "Content-Type": "text/plain",
                "X-SR-Token": token,
            },
            json.dumps({"dataRoot": str(tmp_path)}).encode("utf-8"),
        )
        assert code == 415

        # 5) 高危接口缺少会话令牌必须拒绝 (403)
        code, _ = _req(
            port,
            "POST",
            "/api/hub/data-root",
            {
                "Host": f"127.0.0.1:{port}",
                "Origin": f"http://127.0.0.1:{port}",
                "Content-Type": "application/json",
            },
            json.dumps({"dataRoot": str(tmp_path)}).encode("utf-8"),
        )
        assert code == 403

        # 6) 允许来自 StarRailToolbox (127.0.0.1:8730) 宿主源 + 正确令牌的合法调用
        code, raw = _req(
            port,
            "POST",
            "/api/hub/pick-dir",
            {
                "Host": f"127.0.0.1:{port}",
                "Origin": "http://127.0.0.1:8730",
                "Content-Type": "application/json",
                "X-SR-Token": token,
            },
            json.dumps({"title": "测试选择目录"}).encode("utf-8"),
        )
        assert code == 200
        assert json.loads(raw)["path"] == str(tmp_path)

        # 7) 路径穿越必须被拦截
        code, _ = _req(port, "GET", "/assets/../../module.json", {"Host": f"127.0.0.1:{port}"})
        assert code == 404
    finally:
        httpd.shutdown()
        httpd.server_close()
