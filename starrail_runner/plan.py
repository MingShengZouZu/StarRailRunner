"""领域层：养成刷取计划计算 + user/farm_plan.json 跨模块计划转换。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import data as data_mod, rules

GROUPS = ("固有材料", "角色突破", "行迹", "遗器", "武器突破", "跨模块导入")


@dataclass
class Row:
    type: str
    name: str
    mats: list[tuple[str, int]] = field(default_factory=list)
    times: int = 0
    note: str = ""
    group: str = ""

    @property
    def each(self) -> int:
        return rules.STAMINA.get(self.type, 40)

    @property
    def stamina(self) -> int:
        return self.times * self.each

    def to_dict(self, store: data_mod.DataStore | None = None, row_id: int = 0) -> dict[str, Any]:
        st = store or data_mod.store
        return {
            "id": row_id,
            "type": self.type,
            "name": self.name,
            "times": self.times,
            "each": self.each,
            "stamina": self.stamina,
            "note": self.note,
            "group": self.group,
            "pick": self.type != "历战余响",
            "mats": [
                {"name": n, "count": c, "icon": st.material_icon(n)}
                for n, c in self.mats
            ],
        }


@dataclass
class Plan:
    character: str
    rows: list[Row]
    credits: int
    exp: int
    skipped: list[str]
    relic: dict[str, Any]
    deducted_inventory: bool = False

    @property
    def stamina(self) -> int:
        return sum(r.stamina for r in self.rows)

    @property
    def days(self) -> float:
        return rules.days(self.stamina)

    def to_dict(self, store: data_mod.DataStore | None = None) -> dict[str, Any]:
        st = store or data_mod.store
        return {
            "ok": True,
            "character": self.character,
            "rows": [r.to_dict(st, i) for i, r in enumerate(self.rows)],
            "stamina": self.stamina,
            "days": round(self.days, 1),
            "credits": self.credits,
            "exp": self.exp,
            "skipped": self.skipped,
            "relic": self.relic,
            "deductedInventory": self.deducted_inventory,
        }


def _add(rows: list[Row], kind: str, name: str, mats: list[tuple[str, int]], group: str = "") -> Row:
    for r in rows:
        if r.type == kind and r.name == name and r.group == group:
            r.mats.extend(mats)
            return r
    r = Row(type=kind, name=name, mats=list(mats), group=group)
    rows.append(r)
    return r


def _miss_text(it: dict[str, Any], n: int) -> str:
    kinds = {s.get("kind") for s in it.get("sources", [])}
    if kinds and kinds <= {"quest"}:
        return f"{it['name']}×{n}（任务/等级奖励，无需刷本）"
    return f"{it['name']}×{n}（未映射到小助手副本）"


def build_plan(
    character: str,
    cone: str | None = None,
    level: int = 80,
    traces: bool = True,
    relic_times: int = 0,
    cone_level: int = 80,
    inventory_items: dict[str, int] | None = None,
    store: data_mod.DataStore | None = None,
) -> Plan:
    """计算完整刷取计划；可选按 inventory.json 的 items 扣减已有库存。"""
    st = store or data_mod.store
    d = st.load_core()
    ch = st.find_character(character)
    items = d["items"]
    rows: list[Row] = []
    skipped: list[str] = []
    dropped: dict[str, list[int]] = {}

    lc = st.find_cone(cone) if cone else None
    inv_pool: dict[str, int] = (
        {str(k): max(0, int(v)) for k, v in inventory_items.items() if isinstance(v, (int, float))}
        if inventory_items is not None
        else {}
    )
    use_inv = inventory_items is not None

    def consume(item_id: str, need_count: int) -> int:
        if not use_inv or need_count <= 0:
            return need_count
        have = inv_pool.get(item_id, 0)
        used = min(have, need_count)
        inv_pool[item_id] = have - used
        return need_count - used

    sources: list[tuple[str, dict[str, int]]] = [
        ("角色突破", ch["asc"]["mats"]),
        ("行迹", ch["trace"]["mats"] if traces else {}),
        ("武器突破", lc["asc"]["mats"] if lc else {}),
    ]

    rates = rules.rates_from(d)
    rarity_of = {it["name"]: int(it.get("rarity", 4)) for it in items.values()}

    for group, mats in sources:
        need: dict[str, int] = {}
        for iid, n in mats.items():
            need[str(iid)] = need.get(str(iid), 0) + int(n)

        weekly_total = 0
        fate_total = 0
        group_rows: list[Row] = []

        for iid, raw_n in need.items():
            it = items.get(iid)
            if not it:
                continue
            n = consume(iid, raw_n)
            if n <= 0:
                continue
            sub_type = it.get("subType")
            if sub_type == "CommonMonsterDrop":
                slot = dropped.setdefault(it["name"], [0, int(it.get("rarity", 4))])
                slot[0] += n
                continue
            if it["name"] == "命运的足迹":
                fate_total += n
                continue
            if sub_type in ("AvatarRank", "TracePath", "WeeklyMonsterDrop"):
                hit = st.resolve_item(iid)
                if hit:
                    _add(group_rows, hit[0], hit[1], [(it["name"], n)], group)
                    if sub_type == "WeeklyMonsterDrop":
                        weekly_total += n
                else:
                    skipped.append(_miss_text(it, n))
            else:
                skipped.append(f"{it['name']}×{n}（{sub_type or '未知类型'}）")

        for r in group_rows:
            if r.type == "凝滞虚影":
                r.times = rules.stagnant_times(sum(c for _, c in r.mats), rates)
            elif r.type == "历战余响":
                r.times, r.note = rules.echo_times(weekly_total, fate_total, rates)
            elif r.type == "拟造花萼（赤）":
                r.times = rules.calyx_red_times(r.mats, rarity_of, rates)
            else:
                r.times = 0
        rows.extend(r for r in group_rows if r.times > 0)

    # 固有材料：经验与信用点
    cur = d["curves"]
    lv = max(1, min(int(level), len(cur["character"]["cum"]) - 1))
    exp = int(cur["character"]["cum"][lv])
    credits = (
        int(ch["asc"]["credits"])
        + (int(ch["trace"]["credits"]) if traces else 0)
        + int(exp * cur["character"]["creditsRate"])
    )
    exp_lc = 0
    if lc:
        clv = max(1, min(int(cone_level), len(cur["lightcone"]["cum"]) - 1))
        exp_lc = int(cur["lightcone"]["cum"][clv])
        credits += int(lc["asc"]["credits"]) + int(exp_lc * cur["lightcone"]["creditsRate"])

    fixed: list[Row] = []
    if lc:
        r_lc = _add(fixed, "拟造花萼（金）", "以太之蕾", [("光锥经验", exp_lc)], "固有材料")
        r_lc.times = rules.exp_times(exp_lc, rates, "lightcone")
    r_exp = _add(fixed, "拟造花萼（金）", "回忆之蕾", [("角色经验", exp)], "固有材料")
    r_exp.times = rules.exp_times(exp, rates)
    r_crd = _add(fixed, "拟造花萼（金）", "藏珍之蕾", [("信用点", credits)], "固有材料")
    r_crd.times = rules.credits_times(credits, rates)
    rows.extend(r for r in fixed if r.times > 0)

    # 遗器
    relic = st.relic_recommend(character)
    if relic_times and int(relic_times) > 0:
        for key in ("sets4", "sets2"):
            entry = relic[key][0] if relic[key] else None
            if entry and entry.get("inst"):
                t, n = entry["inst"]
                row = _add(rows, t, n, [(entry["name"], 0)], "遗器")
                row.times = int(relic_times)
                row.note = "遗器无毕业终点，按指定次数刷"

    for name, (count, _rarity) in dropped.items():
        skipped.append(f"{name}×{count}（敌人掉落，无需刷本）")

    rows.sort(
        key=lambda r: (
            GROUPS.index(r.group) if r.group in GROUPS else 99,
            rules.ORDER.get(r.type, 9),
            r.name,
        )
    )
    return Plan(
        character=ch["name"],
        rows=rows,
        credits=credits,
        exp=exp,
        skipped=skipped,
        relic=relic,
        deducted_inventory=use_inv,
    )


def _resolve_golden_calyx(
    dt: str,
    did: str,
    label: str,
    name: str,
) -> tuple[str, str] | None:
    """识别拟造花萼（金）的 3 个固定副本（回忆之蕾 / 以太之蕾 / 藏珍之蕾）。"""
    dl = did.lower()
    if name in ("回忆之蕾", "以太之蕾", "藏珍之蕾"):
        default_mat = {"回忆之蕾": "漫游指南", "以太之蕾": "提纯以太", "藏珍之蕾": "信用点"}[name]
        return name, default_mat
    if (
        dt in ("calyx_golden_credits", "calyx-credits")
        or dl == "credits"
        or "信用点" in label
        or "藏珍之蕾" in label
    ):
        return "藏珍之蕾", "信用点"
    if (
        dt in ("calyx_golden_lc", "calyx-exp-lc")
        or dl in ("exp:lc", "exp:lightcone", "exp:cone")
        or "光锥经验" in label
        or "武器经验" in label
        or "以太之蕾" in label
    ):
        return "以太之蕾", "提纯以太"
    if (
        dt in ("calyx-exp", "calyx_exp", "calyx-exp-char", "calyx_golden_exp")
        or dl in ("exp:character", "exp:char")
        or "角色经验" in label
        or "回忆之蕾" in label
    ):
        return "回忆之蕾", "漫游指南"
    return None


def _extract_item_id_from_domain_id(did: str, items: dict[str, Any]) -> str:
    """从 StarRailCalc 的 domainId（如 stagnant:110402 / calyx:11013）提取 itemId。"""
    if ":" not in did:
        return ""
    _, tail = did.split(":", 1)
    tail = tail.strip()
    if not tail.isdigit():
        return ""
    if tail in items:
        return tail
    # 行迹系列前缀（如 11013 -> 110131 / 110132 / 110133）
    for suffix in ("1", "2", "3"):
        cand = f"{tail}{suffix}"
        if cand in items:
            return cand
    return ""


def _extract_place_from_source(source: str) -> str:
    if not source:
        return ""
    for sep in ("·", "・", "-", ":"):
        if sep in source:
            right = source.rsplit(sep, 1)[-1].strip()
            if right:
                return right
    return ""


def plan_from_shared_farm_plan(
    shared: dict[str, Any],
    store: data_mod.DataStore | None = None,
) -> Plan:
    """把 <dataRoot>/user/farm_plan.json（starrail-farm-plan-v1）转换为可执行计划。"""
    st = store or data_mod.store
    d = st.load_core()
    items = d.get("items", {})
    raw_rows = shared.get("rows") if isinstance(shared.get("rows"), list) else []

    rows: list[Row] = []
    skipped: list[str] = []

    sorted_raw = sorted(
        (r for r in raw_rows if isinstance(r, dict)),
        key=lambda r: int(r.get("priority") or 999),
    )

    for entry in sorted_raw:
        runs = int(entry.get("runs") or entry.get("times") or 0)
        if runs <= 0:
            continue

        dt = str(entry.get("domainType") or "").strip().lower()
        did = str(entry.get("domainId") or "").strip()
        label = str(entry.get("label") or "").strip()
        source = str(entry.get("source") or "").strip()
        item_id = str(entry.get("itemId") or "").strip()
        kind = str(entry.get("type") or "").strip()
        name = str(entry.get("name") or entry.get("domainName") or "").strip()

        if not kind:
            kind = data_mod.DOMAIN_TYPE_MAP.get(dt, "")
        if not kind and ":" in did:
            prefix = did.split(":", 1)[0].strip().lower()
            kind = data_mod.DOMAIN_TYPE_MAP.get(prefix, "")

        mat_label = ""

        # 1. 拟造花萼（金）固定映射（角色经验 / 光锥经验 / 信用点）
        gold_hit = _resolve_golden_calyx(dt, did, label, name)
        if gold_hit and (not kind or kind == "拟造花萼（金）"):
            kind = "拟造花萼（金）"
            name, mat_label = gold_hit
        else:
            # 2. 若 itemId 缺失，尝试从 domainId 提取（如 stagnant:110402 / calyx:11013）
            if not item_id and did:
                item_id = _extract_item_id_from_domain_id(did, items)

            # 3. 优先通过 itemId 解析小助手真实副本名
            if item_id:
                it = items.get(item_id)
                if it:
                    mat_label = it.get("name", item_id)
                if not (kind and name):
                    hit = st.resolve_item(item_id)
                    if hit:
                        kind, name = hit

            # 4. 其次通过材料中文名（label）反查小助手掉落表
            if not (kind and name) and label:
                base_label = label.split("（", 1)[0].split("(", 1)[0].strip()
                hit = st.resolve_material_name(base_label)
                if hit:
                    kind, name = hit
                    if not mat_label:
                        mat_label = base_label

            # 5. 最后尝试从 source（如 "凝滞虚影 · 铁卫禁区"）提取副本名
            if kind and not name and source:
                place = _extract_place_from_source(source)
                if place and st.is_valid_instance(kind, place):
                    name = place

        if kind and name:
            display_mat = mat_label or label or name
            mats = [(display_mat, 0)]
            r = _add(rows, kind, name, mats, "跨模块导入")
            r.times += runs
            if entry.get("note"):
                r.note = str(entry["note"])
        else:
            hint_id = label or item_id or did or "未知"
            skipped.append(f"无法解析条目：{hint_id}（{runs} 次）")

    src = str(shared.get("source") or "calc")
    return Plan(
        character=f"共享计划（来自 {src}）",
        rows=rows,
        credits=0,
        exp=0,
        skipped=skipped,
        relic={},
    )
