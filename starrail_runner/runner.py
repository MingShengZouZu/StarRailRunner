"""小助手进程适配器：唯一允许调用 m7a.exe 的模块（带串行锁与启动失败自动恢复）。"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import config, detect

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
_EXEC_LOCK = threading.Lock()


def exe_exists(m7a_dir: Path | None = None) -> bool:
    exe = detect.m7a_exe(m7a_dir)
    return bool(exe and exe.is_file())


def _decode_bytes(raw: bytes | None) -> str:
    if not raw:
        return ""
    for enc in ("utf-8", "gbk", "mbcs"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _run(*args: str, timeout: int = 30, m7a_dir: Path | None = None) -> tuple[int, str, str]:
    d = m7a_dir or detect.resolve_m7a_dir()
    exe = detect.m7a_exe(d)
    if not d or not exe or not exe.is_file():
        raise FileNotFoundError(f"未找到 m7a.exe：{exe or '未配置目录'}")
    proc = subprocess.run(
        [str(exe), *args],
        cwd=str(d),
        capture_output=True,
        timeout=timeout,
        creationflags=_NO_WINDOW,
    )
    return proc.returncode, _decode_bytes(proc.stdout), _decode_bytes(proc.stderr)


def status(m7a_dir: Path | None = None) -> dict[str, Any]:
    """永不抛异常：返回小助手版本、运行态与错误信息。"""
    exe = detect.m7a_exe(m7a_dir)
    if not exe or not exe.is_file():
        return {"exe_exists": False, "dir": str(m7a_dir or detect.resolve_m7a_dir() or ""), "error": "未找到 m7a.exe"}
    try:
        _code, stdout, stderr = _run("--status", timeout=15, m7a_dir=m7a_dir)
    except Exception as e:
        return {"exe_exists": True, "error": f"{type(e).__name__}: {e}"}
    try:
        payload = json.loads(stdout)
        if not isinstance(payload, dict):
            payload = {"raw": str(payload)[:400]}
    except json.JSONDecodeError:
        return {"exe_exists": True, "raw": (stdout or stderr).strip()[:400]}
    payload.setdefault("exe_exists", True)
    return payload


def busy_state(m7a_dir: Path | None = None) -> tuple[bool, str]:
    s = status(m7a_dir)
    if s.get("exe_exists") is False:
        return False, ""
    if s.get("error"):
        return True, f"无法读取小助手状态：{s['error']}"
    run = s.get("active_run")
    if run:
        task = run.get("task") if isinstance(run, dict) else str(run)
        return True, f"有任务正在运行：{task}"
    if s.get("gui_running"):
        return True, "三月七小助手图形界面正在运行"
    return False, ""


def start_power(m7a_dir: Path | None = None, confirm_seconds: float = 0.6) -> subprocess.Popen:
    """无窗后台启动清体力，并在确认窗口内检查是否立即异常退出。"""
    d = m7a_dir or detect.resolve_m7a_dir()
    exe = detect.m7a_exe(d)
    if not d or not exe or not exe.is_file():
        raise FileNotFoundError(f"未找到 m7a.exe：{exe or '未配置目录'}")

    proc = subprocess.Popen(
        [str(exe), "power", "--after-finish", "None"],
        cwd=str(d),
        creationflags=_NO_WINDOW | _NEW_GROUP,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if confirm_seconds > 0:
        time.sleep(confirm_seconds)
        code = proc.poll()
        if code is not None and code != 0:
            raise RuntimeError(f"m7a.exe 启动后立即退出（退出码 {code}）")
    return proc


def apply_and_start(
    rows: list[dict[str, Any]],
    settings: dict[str, Any] | None = None,
    config_path: str | Path | None = None,
    starter=start_power,
    is_busy=None,
) -> dict[str, Any]:
    """串行编排：忙碌检查 → 备份与原子写配置 → 启动进程 → 失败时原子恢复旧配置。"""
    if not rows:
        return {"ok": False, "error": "没有勾选任何副本"}
    clean = [
        {"type": str(r["type"]), "name": str(r["name"]), "times": int(r["times"])}
        for r in rows
        if int(r.get("times") or 0) > 0
    ]
    if not clean:
        return {"ok": False, "error": "勾选的副本次数都为 0"}

    with _EXEC_LOCK:
        try:
            res = config.apply(clean, settings, config_path=config_path, is_busy=is_busy)
        except config.BusyError as e:
            return {"ok": False, "busy": True, "error": str(e)}
        except Exception as e:
            return {"ok": False, "error": f"写入配置失败：{e}"}

        try:
            proc = starter()
        except Exception as start_err:
            # 启动失败：原子恢复旧配置并保留备份
            restored = False
            restore_err = ""
            try:
                config.restore(res.backup, config_path=config_path)
                restored = True
            except Exception as re_err:
                restore_err = str(re_err)
            return {
                "ok": False,
                "error": f"启动小助手失败：{start_err}",
                "backup": str(res.backup),
                "restored": restored,
                "restoreError": restore_err,
            }

        return {
            "ok": True,
            "backup": str(res.backup),
            "changed": res.changed,
            "pid": getattr(proc, "pid", None),
            "count": len(clean),
        }


def control(action: str, m7a_dir: Path | None = None) -> dict[str, Any]:
    """暂停 / 继续 / 停止当前任务。"""
    if action not in ("pause", "resume", "stop"):
        raise ValueError(f"不支持的控制指令：{action}")
    code, stdout, stderr = _run("--control", "current", action, timeout=20, m7a_dir=m7a_dir)
    return {
        "ok": code == 0,
        "action": action,
        "code": code,
        "out": (stdout or stderr).strip()[-800:],
    }
