"""三月七小助手安装目录探测与保存（零硬编码个人路径）。"""
from __future__ import annotations

import json
import os
import string
from pathlib import Path
from typing import Any

from . import hub

M7A_DIR_ENV = "M7A_DIR"

COMMON_TAILS = (
    "March7thAssistant",
    "Software/March7thAssistant",
    "Games/March7thAssistant",
    "Tools/March7thAssistant",
    "Program Files/March7thAssistant",
)


def _scan_candidates() -> tuple[list[dict[str, Any]], str]:
    """扫描环境变量、已保存设置、小助手安装登记表与通用盘符标准路径（无递归调用）。"""
    seen: set[str] = set()
    candidates: list[dict[str, Any]] = []

    def add(raw: Any, source: str) -> None:
        if not raw:
            return
        p = Path(str(raw).strip().strip('"'))
        key = str(p).lower()
        if key in seen:
            return
        seen.add(key)
        try:
            exe = (p / "m7a.exe").is_file()
            cfg = (p / "config.yaml").is_file()
        except OSError:
            return
        if not (exe or cfg):
            return
        candidates.append({"dir": str(p), "source": source, "exe": exe, "config": cfg})

    add(os.environ.get(M7A_DIR_ENV), "环境变量")
    saved = str(hub.load_runner_settings().get("m7a_dir") or "").strip().strip('"')
    add(saved, "已保存配置")

    local_app = os.environ.get("LOCALAPPDATA") or ""
    if local_app:
        add(Path(local_app) / "March7thAssistant", "用户应用目录")
        reg = Path(local_app) / "March7thAssistant" / "installs.json"
        if reg.is_file():
            try:
                blob = json.loads(reg.read_text(encoding="utf-8"))
                entries = blob if isinstance(blob, list) else (blob.values() if isinstance(blob, dict) else [])
                for item in entries:
                    if isinstance(item, dict):
                        add(item.get("path") or item.get("install_dir"), "安装登记表")
                    elif isinstance(item, str):
                        add(item, "安装登记表")
            except Exception:
                pass

    if os.name == "nt":
        for letter in string.ascii_uppercase:
            root = Path(f"{letter}:\\")
            try:
                if not root.exists():
                    continue
            except OSError:
                continue
            for tail in COMMON_TAILS:
                add(root / tail, "常见位置")

    return candidates, saved


def resolve_m7a_dir() -> Path | None:
    """按优先级解析当前生效的三月七小助手目录。"""
    env = (os.environ.get(M7A_DIR_ENV) or "").strip().strip('"')
    if env:
        return Path(env)
    saved = str(hub.load_runner_settings().get("m7a_dir") or "").strip().strip('"')
    if saved:
        return Path(saved)
    candidates, _ = _scan_candidates()
    for cand in candidates:
        if cand["exe"]:
            return Path(cand["dir"])
    return None


def m7a_exe(m7a_dir: Path | None = None) -> Path | None:
    d = m7a_dir or resolve_m7a_dir()
    return (d / "m7a.exe") if d else None


def m7a_config_file(m7a_dir: Path | None = None) -> Path | None:
    d = m7a_dir or resolve_m7a_dir()
    return (d / "config.yaml") if d else None


def m7a_assets_config_dir(m7a_dir: Path | None = None) -> Path | None:
    d = m7a_dir or resolve_m7a_dir()
    return (d / "assets" / "config") if d else None


def detect_m7a() -> dict[str, Any]:
    """返回候选列表与当前生效目录。"""
    candidates, saved = _scan_candidates()
    env = (os.environ.get(M7A_DIR_ENV) or "").strip().strip('"')
    current = env or saved
    if not current:
        for cand in candidates:
            if cand["exe"]:
                current = cand["dir"]
                break
    return {
        "candidates": candidates,
        "current": current,
        "saved": saved,
    }


def set_m7a_dir(raw: str) -> dict[str, Any]:
    """校验并保存三月七小助手目录（必须含 m7a.exe）。"""
    text = str(raw or "").strip().strip('"')
    if not text:
        return {"ok": False, "error": "目录不能为空"}
    target = Path(text).resolve()
    if not (target / "m7a.exe").is_file():
        return {"ok": False, "error": f"该目录下未找到 m7a.exe：{target}"}
    hub.save_runner_settings({"m7a_dir": str(target)})
    return {
        "ok": True,
        "dir": str(target),
        "exe_exists": (target / "m7a.exe").is_file(),
        "config_exists": (target / "config.yaml").is_file(),
    }
