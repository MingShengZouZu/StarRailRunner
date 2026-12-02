"""配置仓库：安全读写三月七小助手的 config.yaml（忙碌拒绝、保留注释、备份、校验、原子替换与恢复）。"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import detect
from .plan import Plan, Row

BOOL_KEYS = ("power_enable", "power_plan_keep", "power_plan_continue", "tp_before_instance")
CHOICE_KEYS: dict[str, tuple[str, ...]] = {
    "calyx_golden_preference": ("Jarilo-VI", "XianzhouLuofu", "Penacony"),
}
COUNT_KEYS = ("拟造花萼（金）", "拟造花萼（赤）", "凝滞虚影", "侵蚀隧洞", "饰品提取", "历战余响")


class BusyError(RuntimeError):
    """三月七小助手正在运行或 GUI 占用配置时拒绝写入。"""


@dataclass
class ApplyResult:
    backup: Path
    changed: list[str] = field(default_factory=list)


def _read_value(lines: list[str], key: str) -> str | None:
    for ln in lines:
        m = re.match(rf"^{re.escape(key)}:\s*([^#]*)", ln)
        if m:
            return m.group(1).strip()
    return None


def _read_nested(lines: list[str], block: str, child: str) -> str | None:
    inside = False
    for ln in lines:
        if re.match(rf"^{re.escape(block)}:", ln):
            inside = True
            continue
        if inside:
            if ln and not ln.startswith((" ", "\t")):
                break
            m = re.match(rf"^\s+{re.escape(child)}:\s*([^#]*)", ln)
            if m:
                return m.group(1).strip()
    return None


def read_settings(config_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(config_path) if config_path else detect.m7a_config_file()
    if not path or not path.is_file():
        raise FileNotFoundError(f"未找到小助手配置文件：{path or '未配置目录'}")
    lines = path.read_text(encoding="utf-8").splitlines()
    out: dict[str, Any] = {}
    for k in BOOL_KEYS:
        v = _read_value(lines, k)
        out[k] = {"true": True, "false": False}.get((v or "").lower())
    for k in CHOICE_KEYS:
        out[k] = _read_value(lines, k)
    out["challenge_count"] = {
        k: _read_nested(lines, "instance_names_challenge_count", k)
        for k in COUNT_KEYS
    }
    out["instance_type"] = _read_value(lines, "instance_type")
    out["power_plan"] = _read_value(lines, "power_plan")
    return out


def render_power_plan(rows: list[Row] | list[dict[str, Any]]) -> str:
    lines = ["power_plan:"]
    if not rows:
        lines.append("  []")
    for r in rows:
        if isinstance(r, Row):
            t, n, times = r.type, r.name, int(r.times)
        else:
            t, n, times = str(r["type"]), str(r["name"]), int(r["times"])
        lines.append(f'  - ["{t}", "{n}", {times}]')
    return "\n".join(lines)


def _set_value(lines: list[str], key: str, value: str) -> list[str]:
    for i, ln in enumerate(lines):
        m = re.match(rf"^({re.escape(key)}:)(\s*)([^#]*?)(\s*#.*)?$", ln)
        if m:
            comment = m.group(4) or ""
            lines[i] = f"{m.group(1)} {value}{(' ' + comment.lstrip()) if comment else ''}"
            return lines
    return lines


def _set_nested(lines: list[str], block: str, child: str, value: Any) -> list[str]:
    inside = False
    for i, ln in enumerate(lines):
        if re.match(rf"^{re.escape(block)}:", ln):
            inside = True
            continue
        if inside:
            if ln and not ln.startswith((" ", "\t")):
                break
            m = re.match(rf"^(\s+{re.escape(child)}:)\s*([^#]*)(#.*)?$", ln)
            if m:
                tail = f" {m.group(3)}" if m.group(3) else ""
                lines[i] = f"{m.group(1)} {value}{tail}"
                return lines
    return lines


def _replace_block(lines: list[str], key: str, block: list[str]) -> list[str]:
    start = None
    for i, ln in enumerate(lines):
        if re.match(rf"^{re.escape(key)}:", ln):
            start = i
            break
    if start is None:
        return lines + block
    end = start + 1
    while end < len(lines):
        ln = lines[end]
        if ln.strip() == "" or ln.startswith((" ", "\t", "#")):
            end += 1
            continue
        break
    return lines[:start] + block + lines[end:]


def _validate(text: str, expected_rows: int | None) -> None:
    if not text.strip():
        raise ValueError("生成的配置内容为空")
    try:
        import yaml  # type: ignore

        parsed = yaml.safe_load(text)
        if not isinstance(parsed, dict):
            raise ValueError("生成的 config.yaml 顶层不是映射对象")
        if expected_rows is not None:
            pp = parsed.get("power_plan")
            if not isinstance(pp, list) or len(pp) != expected_rows:
                raise ValueError("校验失败：power_plan 条目数与预期不符")
    except ImportError:
        if expected_rows is not None and "power_plan:" not in text:
            raise ValueError("校验失败：缺少 power_plan 字段")


def _atomic_write_text(target: Path, text: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f"{target.name}.", suffix=".tmp", dir=target.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def apply(
    plan: Plan | list[Row] | list[dict[str, Any]] | None,
    settings: dict[str, Any] | None = None,
    config_path: str | Path | None = None,
    is_busy: Callable[[], tuple[bool, str]] | None = None,
) -> ApplyResult:
    """安全写入 config.yaml；plan=None 表示仅修改小助手选项。"""
    target = Path(config_path) if config_path else detect.m7a_config_file()
    if not target or not target.is_file():
        raise FileNotFoundError(f"未找到配置文件：{target or '未配置小助手目录'}")

    if is_busy is None:
        from .runner import busy_state

        is_busy = busy_state
    busy, why = is_busy()
    if busy:
        raise BusyError(f"{why}。请先关闭小助手图形界面或等待任务结束后再写入。")

    rows = [] if plan is None else (plan.rows if isinstance(plan, Plan) else list(plan))
    ts = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = target.with_suffix(f".yaml.bak-{ts}")

    before = target.read_text(encoding="utf-8").splitlines()
    lines = list(before)
    changed: list[str] = []

    if plan is not None:
        lines = _replace_block(lines, "power_plan", render_power_plan(rows).splitlines())
        changed.append("power_plan")
        if rows:
            first = rows[0].type if isinstance(rows[0], Row) else rows[0]["type"]
            lines = _set_value(lines, "instance_type", str(first))
            changed.append("instance_type")
        lines = _set_value(lines, "power_plan_keep", "false")
        changed.append("power_plan_keep")

    if settings:
        for k in BOOL_KEYS:
            if k not in settings or settings[k] is None:
                continue
            if k == "power_plan_keep" and plan is not None:
                # 仅当用户显式设置时允许覆盖默认 false
                if isinstance(settings[k], bool):
                    lines = _set_value(lines, k, "true" if settings[k] else "false")
                    if k not in changed:
                        changed.append(k)
                continue
            if isinstance(settings[k], bool):
                lines = _set_value(lines, k, "true" if settings[k] else "false")
                changed.append(k)
        for k, allowed in CHOICE_KEYS.items():
            v = settings.get(k)
            if v in allowed:
                lines = _set_value(lines, k, str(v))
                changed.append(k)
        for k, v in (settings.get("challenge_count") or {}).items():
            if k not in COUNT_KEYS or isinstance(v, bool):
                continue
            try:
                n = int(v)
            except (TypeError, ValueError):
                continue
            if 1 <= n <= 99:
                lines = _set_nested(lines, "instance_names_challenge_count", k, n)
                changed.append(f"count:{k}")

    text = "\n".join(lines) + "\n"
    _validate(text, len(rows) if plan is not None else None)

    shutil.copy2(target, backup)
    _atomic_write_text(target, text)
    return ApplyResult(backup=backup, changed=changed)


def restore(backup_path: str | Path, config_path: str | Path | None = None) -> Path:
    """以相同的同目录临时文件 + 原子替换流程恢复备份；失败时保留备份。"""
    backup = Path(backup_path)
    target = Path(config_path) if config_path else detect.m7a_config_file()
    if not target:
        raise FileNotFoundError("未配置小助手目录，无法恢复配置")
    if not backup.is_file():
        raise FileNotFoundError(f"找不到备份文件：{backup}")
    text = backup.read_text(encoding="utf-8")
    _validate(text, None)
    _atomic_write_text(target, text)
    return target
