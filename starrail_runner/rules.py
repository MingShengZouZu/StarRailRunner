"""纯函数折算规则：材料需求 → 刷本次数、开拓力与预计天数。"""
from __future__ import annotations

import math
from dataclasses import dataclass

# 单次挑战消耗的开拓力
STAMINA: dict[str, int] = {
    "拟造花萼（金）": 10,
    "拟造花萼（赤）": 10,
    "凝滞虚影": 30,
    "历战余响": 30,
    "侵蚀隧洞": 40,
    "饰品提取": 40,
}

# 推荐排序优先级
ORDER: dict[str, int] = {
    "历战余响": 0,
    "凝滞虚影": 1,
    "拟造花萼（赤）": 2,
    "拟造花萼（金）": 3,
    "侵蚀隧洞": 4,
    "饰品提取": 5,
}

# 自然日回复开拓力（每 6 分钟 1 点 = 240/天）
DAILY_STAMINA = 240


@dataclass(frozen=True)
class Rates:
    calyx_trace_purple: float
    calyx_trace_blue: float
    calyx_trace_green: float
    calyx_exp_character: float
    calyx_exp_lightcone: float
    calyx_credits: float
    stagnant_per_run: float
    echo_per_run: float
    echo_fate_per_run: float
    echo_weekly_cap: int

    @property
    def purple_equivalent(self) -> float:
        """单次拟造花萼（赤）折合紫色材料份数。"""
        return (
            self.calyx_trace_purple
            + self.calyx_trace_blue / 3.0
            + self.calyx_trace_green / 9.0
        )


def rates_from(data: dict) -> Rates:
    r = data.get("rates") or {}
    calyx = r.get("calyx") or {}
    trace = calyx.get("trace") or {}
    exp = calyx.get("exp") or {}
    stagnant = r.get("stagnant") or {}
    echo = r.get("echo") or {}
    return Rates(
        calyx_trace_purple=float(trace.get("purple", 0.155)),
        calyx_trace_blue=float(trace.get("blue", 1.0)),
        calyx_trace_green=float(trace.get("green", 1.25)),
        calyx_exp_character=float(exp.get("character", 45000)),
        calyx_exp_lightcone=float(exp.get("lightcone", 11250)),
        calyx_credits=float(calyx.get("credits", 24000)),
        stagnant_per_run=float(stagnant.get("perRun", 5)),
        echo_per_run=float(echo.get("perRun", 3.5)),
        echo_fate_per_run=float(echo.get("fate", 1.0)),
        echo_weekly_cap=int(echo.get("weeklyCap", 3)),
    )


def stagnant_times(material_count: int, rates: Rates) -> int:
    if material_count <= 0:
        return 0
    return math.ceil(material_count / rates.stagnant_per_run)


def calyx_red_times(mats: list[tuple[str, int]], rarity_of: dict[str, int], rates: Rates) -> int:
    total = 0.0
    for name, count in mats:
        if count <= 0:
            continue
        rarity = rarity_of.get(name, 4)
        total += count / (3 ** (4 - min(rarity, 4)))
    if total <= 0:
        return 0
    return math.ceil(total / rates.purple_equivalent)


def echo_times(weekly_total: int, fate_total: int, rates: Rates) -> tuple[int, str]:
    if weekly_total <= 0 and fate_total <= 0:
        return 0, ""
    runs = max(
        math.ceil(weekly_total / rates.echo_per_run) if weekly_total > 0 else 0,
        math.ceil(fate_total / rates.echo_fate_per_run) if fate_total > 0 else 0,
    )
    if runs > rates.echo_weekly_cap:
        weeks = math.ceil(runs / rates.echo_weekly_cap)
        return rates.echo_weekly_cap, f"每周上限 {rates.echo_weekly_cap} 次，需约 {weeks} 周"
    return runs, ""


def exp_times(exp: int, rates: Rates, kind: str = "character") -> int:
    if exp <= 0:
        return 0
    per = rates.calyx_exp_character if kind == "character" else rates.calyx_exp_lightcone
    return math.ceil(exp / per)


def credits_times(credits: int, rates: Rates) -> int:
    if credits <= 0:
        return 0
    return math.ceil(credits / rates.calyx_credits)


def days(total_stamina: int) -> float:
    return total_stamina / DAILY_STAMINA
