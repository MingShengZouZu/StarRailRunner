"""本地 HTTP 安全守卫（严格遵循 CONTRACT.md v2.3 §4.2）。

防护要点：
1. 严格校验 Host 为本机回环源（防 DNS Rebinding）；
2. 校验 Origin / Referer 仅放行自身源与 StarRailToolbox 宿主源（http://127.0.0.1:8730）；
3. 写接口强制 Content-Type: application/json；
4. 高危执行/写入接口校验随机会话令牌 X-SR-Token（HTML 注入，兼容同源 iframe）；
5. 静态资源路径解析严格基于 Path.resolve() + is_relative_to() 防目录穿越。
"""
from __future__ import annotations

import secrets
from pathlib import Path
from typing import Mapping


class SecurityError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class SessionGuard:
    def __init__(self, port: int, token: str | None = None, toolbox_port: int = 8730) -> None:
        self.toolbox_port = int(toolbox_port)
        self.token = token or secrets.token_urlsafe(24)
        self.set_port(port)

    def set_port(self, port: int) -> None:
        self.port = int(port)
        self.allowed_hosts = {
            f"127.0.0.1:{self.port}",
            f"localhost:{self.port}",
        }
        self.allowed_origins = {
            f"http://127.0.0.1:{self.port}",
            f"http://localhost:{self.port}",
            f"http://127.0.0.1:{self.toolbox_port}",
            f"http://localhost:{self.toolbox_port}",
        }

    def validate_host(self, headers: Mapping[str, str]) -> None:
        host = (headers.get("Host") or "").strip().lower()
        if host not in self.allowed_hosts:
            raise SecurityError(403, f"拒绝不受信任的 Host：{host or '<empty>'}")

    def validate_origin(self, headers: Mapping[str, str]) -> None:
        origin = (headers.get("Origin") or "").strip().rstrip("/").lower()
        if origin:
            if origin not in self.allowed_origins:
                raise SecurityError(403, f"拒绝跨站 Origin：{origin}")
            return
        referer = (headers.get("Referer") or "").strip().lower()
        if referer:
            if not any(referer.startswith(orig + "/") or referer == orig for orig in self.allowed_origins):
                raise SecurityError(403, "拒绝不受信任的 Referer")

    def validate_json_content_type(self, headers: Mapping[str, str]) -> None:
        ctype = (headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            raise SecurityError(415, "写接口必须使用 Content-Type: application/json")

    def validate_token(self, headers: Mapping[str, str]) -> None:
        got = (headers.get("X-SR-Token") or "").strip()
        if not got or not secrets.compare_digest(got, self.token):
            raise SecurityError(403, "缺少或无效的会话令牌（X-SR-Token）")

    def check_write(self, headers: Mapping[str, str], *, require_token: bool = True) -> None:
        self.validate_host(headers)
        self.validate_origin(headers)
        self.validate_json_content_type(headers)
        if require_token:
            self.validate_token(headers)


def safe_resolve(root: Path, rel_path: str) -> Path | None:
    """安全拼接并校验目标路径仍在 root 内，防路径穿越。"""
    clean = rel_path.lstrip("/\\")
    if not clean or "\x00" in clean:
        return None
    try:
        base = root.resolve()
        target = (base / clean).resolve()
        if not target.is_relative_to(base):
            return None
        return target
    except (OSError, ValueError):
        return None
