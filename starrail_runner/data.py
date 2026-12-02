"""数据层：按 CONTRACT.md v2.3 §4.1 多级兜底链加载 StarRailCore 底库与小助手副本表。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import detect, hub

KIND2TYPE: dict[str, str] = {
    "stagnant": "凝滞虚影",
    "echo": "历战余响",
    "calyx": "拟造花萼（赤）",
    "calyx_gold": "拟造花萼（金）",
    "cavern": "侵蚀隧洞",
    "ornament": "饰品提取",
}

DOMAIN_TYPE_MAP: dict[str, str] = {
    "calyx_gold": "拟造花萼（金）",
    "calyx_golden": "拟造花萼（金）",
    "calyx-exp": "拟造花萼（金）",
    "calyx_exp": "拟造花萼（金）",
    "calyx-exp-char": "拟造花萼（金）",
    "calyx_golden_exp": "拟造花萼（金）",
    "calyx-exp-lc": "拟造花萼（金）",
    "calyx_golden_lc": "拟造花萼（金）",
    "calyx-credits": "拟造花萼（金）",
    "calyx_golden_credits": "拟造花萼（金）",
    "calyx": "拟造花萼（赤）",
    "calyx_crimson": "拟造花萼（赤）",
    "calyx_red": "拟造花萼（赤）",
    "calyx-trace": "拟造花萼（赤）",
    "calyx_trace": "拟造花萼（赤）",
    "stagnant": "凝滞虚影",
    "stagnant_shadow": "凝滞虚影",
    "stagnant-shadow": "凝滞虚影",
    "echo": "历战余响",
    "echo_of_war": "历战余响",
    "echo-of-war": "历战余响",
    "cavern": "侵蚀隧洞",
    "cavern_of_corrosion": "侵蚀隧洞",
    "cavern-of-corrosion": "侵蚀隧洞",
    "ornament": "饰品提取",
    "planar_ornament": "饰品提取",
    "planar-ornament": "饰品提取",
}

GOLDEN_CALYX_DEFAULT: list[dict[str, str]] = [
    {"name": "回忆之蕾", "desc": "角色经验"},
    {"name": "以太之蕾", "desc": "光锥经验"},
    {"name": "藏珍之蕾", "desc": "信用点"},
]


class DataStore:
    """只读缓存 StarRailCore data.json 与小助手 instance_drops/names 映射。"""

    def __init__(self) -> None:
        self._data: dict[str, Any] | None = None
        self._data_source: str = ""
        self._assets_dir: Path | None = None
        self._aux: dict[str, Any] | None = None
        self._aux_source: str = ""
        self._icons: dict[str, dict[str, str]] | None = None

    def reset(self) -> None:
        self._data = None
        self._data_source = ""
        self._assets_dir = None
        self._aux = None
        self._aux_source = ""
        self._icons = None

    def _candidate_data_dirs(self) -> list[tuple[str, Path]]:
        out: list[tuple[str, Path]] = []
        dd = hub.get_data_dir()
        if dd:
            out.append(("core", dd))
        # 同级开发布局兜底
        parent = hub.app_dir().parent
        for sibling in ("StarRailCore", "StarRailMagicData", "StarRail-MagicData", "StarRail MagicData"):
            for sub in ("dist", "web", "data", ""):
                cand = (parent / sibling / sub) if sub else (parent / sibling)
                out.append((f"dev:{sibling}", cand))
        return out

    def load_core(self) -> dict[str, Any]:
        if self._data is not None:
            return self._data

        # 1 & 2: STARRAIL_DATA_DIR / <dataRoot>/data/ / 开发同级目录
        for label, d in self._candidate_data_dirs():
            fp = d / "data.json"
            if fp.is_file():
                self._data = json.loads(fp.read_text(encoding="utf-8"))
                self._data_source = f"{label}:{fp}"
                if (d / "assets").is_dir():
                    self._assets_dir = d / "assets"
                return self._data

        # 3: 运行中的 StarRailMagicData 本地 HTTP 服务（查 services.json + GetTcpTable + 无代理）
        svc = hub.get_live_service("magicdata")
        if svc and svc.get("url"):
            raw = hub.http_get_local(f"{svc['url'].rstrip('/')}/data.json", timeout=2.0)
            if raw:
                self._data = json.loads(raw.decode("utf-8"))
                self._data_source = f"service:{svc['url']}"
                return self._data

        dd = hub.get_data_dir()
        raise FileNotFoundError(
            f"未找到 StarRailCore 基础数据（data.json）。当前底库目录：{dd or '未配置 <dataRoot>'}"
        )

    def load_aux(self) -> dict[str, Any]:
        """加载三月七小助手的副本掉落表与有效副本名白名单；缺失时降级为空映射。"""
        if self._aux is not None:
            return self._aux

        cfg_dir = detect.m7a_assets_config_dir()
        if cfg_dir and (cfg_dir / "instance_drops.json").is_file() and (cfg_dir / "instance_names.json").is_file():
            drops = json.loads((cfg_dir / "instance_drops.json").read_text(encoding="utf-8"))
            names = json.loads((cfg_dir / "instance_names.json").read_text(encoding="utf-8"))
            mat2inst: dict[str, list[tuple[str, str]]] = {}
            for kind, entries in drops.items():
                if not isinstance(entries, dict):
                    continue
                for inst_name, mats in entries.items():
                    for mat in mats or []:
                        mat2inst.setdefault(mat, []).append((kind, inst_name))
            valid: dict[str, set[str]] = {}
            for t, v in names.items():
                if isinstance(v, list):
                    valid[t] = {str(x) for x in v if x and str(x) != "无"}
                elif isinstance(v, dict):
                    valid[t] = {str(k) for k in v.keys() if k and str(k) != "无"}
            self._aux = {
                "available": True,
                "mat2inst": mat2inst,
                "valid": valid,
                "drops": drops,
                "names": names,
            }
            self._aux_source = str(cfg_dir)
            return self._aux

        self._aux = {"available": False, "mat2inst": {}, "valid": {}, "drops": {}, "names": {}}
        self._aux_source = ""
        return self._aux

    @property
    def data_source(self) -> str:
        return self._data_source

    @property
    def aux_source(self) -> str:
        return self._aux_source

    @property
    def assets_dir(self) -> Path | None:
        if self._assets_dir and self._assets_dir.is_dir():
            return self._assets_dir
        dd = hub.get_data_dir()
        if dd and (dd / "assets").is_dir():
            return dd / "assets"
        return None

    def find_character(self, name: str) -> dict[str, Any]:
        d = self.load_core()
        for c in d.get("characters", []):
            if c.get("name") == name or str(c.get("id")) == str(name):
                return c
        raise KeyError(f"未找到角色：{name}")

    def find_cone(self, name: str) -> dict[str, Any]:
        d = self.load_core()
        for c in d.get("lightCones", []):
            if c.get("name") == name or str(c.get("id")) == str(name):
                return c
        raise KeyError(f"未找到光锥：{name}")

    def resolve_item(self, item_id: str | int) -> tuple[str, str] | None:
        """材料 id → (副本类型, 副本名称)。"""
        d = self.load_core()
        aux = self.load_aux()
        it = d.get("items", {}).get(str(item_id))
        if not it:
            return None
        hit = aux["mat2inst"].get(it["name"])
        if hit:
            t, n = hit[0]
            if not aux["valid"] or n in aux["valid"].get(t, ()):
                return t, n
        for src in it.get("sources", []):
            t = KIND2TYPE.get(src.get("kind", ""))
            place = src.get("place", "")
            if t and place:
                if not aux["valid"] or place in aux["valid"].get(t, ()):
                    return t, place
        return None

    def resolve_material_name(self, mat_name: str) -> tuple[str, str] | None:
        """材料中文名 → (副本类型, 副本名称)，兼容未传 itemId 的共享计划条目。"""
        clean = str(mat_name or "").strip()
        if not clean:
            return None
        aux = self.load_aux()
        hit = aux["mat2inst"].get(clean)
        if hit:
            t, n = hit[0]
            if not aux["valid"] or n in aux["valid"].get(t, ()):
                return t, n
        d = self.load_core()
        for iid, it in d.get("items", {}).items():
            if it.get("name") == clean:
                res = self.resolve_item(iid)
                if res:
                    return res
        return None

    def instance_catalog(self) -> dict[str, list[dict[str, str]]]:
        """返回按 6 大副本类型分组的可选副本列表（供手动添加副本使用）。"""
        types_order = (
            "拟造花萼（金）",
            "拟造花萼（赤）",
            "凝滞虚影",
            "侵蚀隧洞",
            "饰品提取",
            "历战余响",
        )
        aux = self.load_aux()
        names = aux.get("names") or {}
        if aux.get("available") and isinstance(names, dict):
            out: dict[str, list[dict[str, str]]] = {}
            for kind in types_order:
                raw = names.get(kind)
                entries: list[dict[str, str]] = []
                if isinstance(raw, dict):
                    for k, desc in raw.items():
                        ks = str(k).strip()
                        if not ks or ks == "无":
                            continue
                        entries.append({"name": ks, "desc": str(desc or "").strip()})
                elif isinstance(raw, list):
                    for k in raw:
                        ks = str(k).strip()
                        if not ks or ks == "无":
                            continue
                        entries.append({"name": ks, "desc": ""})
                out[kind] = entries
            if any(out.values()):
                return out

        # 未安装小助手时从 StarRailCore data.json 聚合兜底
        out = {kind: [] for kind in types_order}
        out["拟造花萼（金）"] = list(GOLDEN_CALYX_DEFAULT)
        seen: dict[str, set[str]] = {k: {e["name"] for e in v} for k, v in out.items()}
        try:
            d = self.load_core()
        except Exception:
            return out
        for it in (d.get("items") or {}).values():
            for src in it.get("sources") or []:
                t = KIND2TYPE.get(src.get("kind", ""))
                place = str(src.get("place") or "").strip()
                if t in out and place and place not in seen[t]:
                    seen[t].add(place)
                    out[t].append({"name": place, "desc": str(it.get("name") or "")})
        return out

    def is_valid_instance(self, kind: str, name: str) -> bool:
        aux = self.load_aux()
        if not aux["available"]:
            return bool(kind and name)
        return name in aux["valid"].get(kind, set())

    def relic_recommend(self, character: str) -> dict[str, Any]:
        c = self.find_character(character)
        rr = c.get("relicRec") or {}
        aux = self.load_aux()
        out: dict[str, Any] = {
            "sets4": [],
            "sets2": [],
            "main": rr.get("main", {}),
            "sub": rr.get("sub", []),
        }
        for key in ("sets4", "sets2"):
            for s in rr.get(key, []):
                hit = aux["mat2inst"].get(s["name"])
                out[key].append({"name": s["name"], "inst": list(hit[0]) if hit else None})
        return out

    def icon_url(self, rel: str | None) -> str:
        if not rel:
            return ""
        clean = str(rel).lstrip("/")
        if clean.startswith("assets/"):
            return "/" + clean
        return "/assets/" + clean

    def icon_index(self) -> dict[str, dict[str, str]]:
        if self._icons is not None:
            return self._icons
        d = self.load_core()
        idx: dict[str, dict[str, str]] = {"character": {}, "light_cone": {}, "item": {}, "relic": {}}
        for c in d.get("characters", []):
            idx["character"][c["name"]] = c.get("icon") or ""
        for c in d.get("lightCones", []):
            idx["light_cone"][c["name"]] = c.get("icon") or ""
        for it in d.get("items", {}).values():
            idx["item"][it["name"]] = it.get("icon") or ""
        for r in d.get("relics", []):
            idx["relic"][r["name"]] = r.get("icon") or ""
        self._icons = idx
        return self._icons

    def material_icon(self, name: str) -> str:
        idx = self.icon_index()
        return self.icon_url(idx["item"].get(name) or idx["relic"].get(name))

    def character_cards(self) -> list[dict[str, Any]]:
        d = self.load_core()
        return [
            {
                "name": c["name"],
                "id": str(c.get("id", "")),
                "rarity": c.get("rarity", 4),
                "path": c.get("path", ""),
                "element": c.get("element", ""),
                "elementColor": c.get("elementColor", ""),
                "icon": self.icon_url(c.get("icon")),
                "pathIcon": self.icon_url(c.get("pathIcon")),
            }
            for c in d.get("characters", [])
        ]

    def cone_cards(self) -> list[dict[str, Any]]:
        d = self.load_core()
        return [
            {
                "name": c["name"],
                "id": str(c.get("id", "")),
                "rarity": c.get("rarity", 4),
                "path": c.get("path", ""),
                "icon": self.icon_url(c.get("icon")),
            }
            for c in d.get("lightCones", [])
        ]


store = DataStore()
