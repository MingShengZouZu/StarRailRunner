"""测试领域计算、config.yaml 原子写入与失败恢复、farm_plan.json 跨模块转换。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from starrail_runner import config, data, detect, plan, runner


def _make_sample_core(tmp_path: Path) -> data.DataStore:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    sample = {
        "rates": {
            "calyx": {
                "trace": {"purple": 0.16, "blue": 1.15, "green": 1.25},
                "exp": {"character": 45000, "lightcone": 45000},
                "credits": 24000,
            },
            "stagnant": {"perRun": 5},
            "echo": {"perRun": 3, "fate": 1, "weeklyCap": 3},
        },
        "curves": {
            "character": {"cum": [0] + [i * 1000 for i in range(1, 81)], "creditsRate": 0.1},
            "lightcone": {"cum": [0] + [i * 800 for i in range(1, 81)], "creditsRate": 0.1},
        },
        "items": {
            "101": {"name": "突破材料A", "subType": "AvatarRank", "rarity": 4, "icon": "icon/item/101.png",
                    "sources": [{"kind": "stagnant", "place": "霜风之形"}]},
            "102": {"name": "行迹紫A", "subType": "TracePath", "rarity": 4, "icon": "icon/item/102.png",
                    "sources": [{"kind": "calyx", "place": "虚无之蕾"}]},
            "103": {"name": "周本材料A", "subType": "WeeklyMonsterDrop", "rarity": 4, "icon": "icon/item/103.png",
                    "sources": [{"kind": "echo", "place": "毁灭的开端"}]},
            "104": {"name": "命运的足迹", "subType": "TracePath", "rarity": 5, "icon": "icon/item/104.png", "sources": []},
            "105": {"name": "小怪掉落A", "subType": "CommonMonsterDrop", "rarity": 3, "icon": "icon/item/105.png", "sources": []},
        },
        "characters": [
            {
                "id": "1006",
                "name": "测试角色",
                "rarity": 5,
                "path": "虚无",
                "element": "量子",
                "icon": "icon/character/1006.png",
                "asc": {"mats": {"101": 65, "105": 15}, "credits": 300000},
                "trace": {"mats": {"102": 18, "103": 12, "104": 8}, "credits": 500000},
                "relicRec": {"sets4": [], "sets2": [], "main": {}, "sub": []},
            }
        ],
        "lightCones": [],
        "relics": [],
    }
    (data_dir / "data.json").write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")

    st = data.DataStore()
    st._data = sample
    st._aux = {
        "available": True,
        "mat2inst": {
            "突破材料A": [("凝滞虚影", "霜风之形")],
            "行迹紫A": [("拟造花萼（赤）", "虚无之蕾")],
            "周本材料A": [("历战余响", "毁灭的开端")],
        },
        "valid": {
            "凝滞虚影": {"霜风之形"},
            "拟造花萼（赤）": {"虚无之蕾"},
            "历战余响": {"毁灭的开端"},
            "拟造花萼（金）": {"回忆之蕾", "以太之蕾", "藏珍之蕾"},
        },
        "drops": {},
        "names": {},
    }
    return st


def test_build_plan_and_inventory_deduction(tmp_path: Path):
    st = _make_sample_core(tmp_path)
    p1 = plan.build_plan("测试角色", level=80, traces=True, store=st)
    stagnant = next(r for r in p1.rows if r.type == "凝滞虚影")
    assert stagnant.times == 13  # 65 / 5 = 13
    echo = next(r for r in p1.rows if r.type == "历战余响")
    assert echo.times == 3  # 每周上限 3 次
    assert "每周上限 3 次" in echo.note

    # 扣减背包已有 50 个突破材料A → 仅剩 15 个 → 3 次
    p2 = plan.build_plan("测试角色", level=80, traces=True, inventory_items={"101": 50}, store=st)
    stagnant2 = next(r for r in p2.rows if r.type == "凝滞虚影")
    assert stagnant2.times == 3


def test_shared_farm_plan_conversion(tmp_path: Path):
    st = _make_sample_core(tmp_path)
    shared = {
        "schema": "starrail-farm-plan-v1",
        "source": "calc",
        "rows": [{"domainType": "calyx_crimson", "itemId": "102", "runs": 12, "priority": 1}],
    }
    p = plan.plan_from_shared_farm_plan(shared, store=st)
    assert len(p.rows) == 1
    assert p.rows[0].type == "拟造花萼（赤）"
    assert p.rows[0].name == "虚无之蕾"
    assert p.rows[0].times == 12


def test_config_apply_busy_reject_and_start_failure_restore(tmp_path: Path):
    cfg = tmp_path / "config.yaml"
    original = (
        "# 保留用户顶部注释\n"
        "power_enable: true\n"
        "power_plan_keep: true\n"
        "power_plan_continue: false\n"
        "tp_before_instance: false\n"
        "calyx_golden_preference: Jarilo-VI\n"
        "instance_type: 拟造花萼（金）\n"
        "power_plan:\n"
        "  []\n"
        "instance_names_challenge_count:\n"
        "  拟造花萼（金）: 6\n"
    )
    cfg.write_text(original, encoding="utf-8")

    # 1) 忙碌状态必须拒绝写入且不改动原文件
    with pytest.raises(config.BusyError):
        config.apply(
            [{"type": "凝滞虚影", "name": "霜风之形", "times": 5}],
            config_path=cfg,
            is_busy=lambda: (True, "GUI 正在运行"),
        )
    assert cfg.read_text(encoding="utf-8") == original

    # 2) 正常写入应保留注释与生成备份
    res = config.apply(
        [{"type": "凝滞虚影", "name": "霜风之形", "times": 5}],
        settings={"tp_before_instance": True, "challenge_count": {"拟造花萼（金）": 12}},
        config_path=cfg,
        is_busy=lambda: (False, ""),
    )
    updated = cfg.read_text(encoding="utf-8")
    assert "# 保留用户顶部注释" in updated
    assert '- ["凝滞虚影", "霜风之形", 5]' in updated
    assert "tp_before_instance: true" in updated
    assert "拟造花萼（金）: 12" in updated
    assert res.backup.is_file()

    # 3) 启动失败时必须原子恢复旧配置并保留备份
    before_fail = cfg.read_text(encoding="utf-8")

    def boom_starter():
        raise RuntimeError("模拟 m7a.exe 秒退")

    out = runner.apply_and_start(
        [{"type": "拟造花萼（赤）", "name": "虚无之蕾", "times": 9}],
        config_path=cfg,
        starter=boom_starter,
        is_busy=lambda: (False, ""),
    )
    assert out["ok"] is False
    assert out["restored"] is True
    assert Path(out["backup"]).is_file()
    assert cfg.read_text(encoding="utf-8") == before_fail


def test_detect_m7a_no_recursion_when_unset(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("STARRAIL_HUB_HOME", str(tmp_path))
    monkeypatch.delenv("M7A_DIR", raising=False)
    res = detect.detect_m7a()
    assert isinstance(res["candidates"], list)
    assert isinstance(res["current"], str)
    # resolve_m7a_dir 同样不可触发递归
    detect.resolve_m7a_dir()


def test_rates_without_echo_fate():
    from starrail_runner import rules

    r = rules.rates_from({
        "rates": {
            "calyx": {"trace": {"purple": 0.155, "blue": 1.0, "green": 1.25}, "exp": {"character": 45000, "lightcone": 11250}, "credits": 24000},
            "stagnant": {"perRun": 5},
            "echo": {"perRun": 3.5, "weeklyCap": 3},
        }
    })
    assert r.echo_fate_per_run == 1.0
    assert r.echo_weekly_cap == 3


def test_chinese_path_set_m7a_dir_and_ps_utf8(tmp_path: Path, monkeypatch):
    import base64
    import os
    import subprocess

    monkeypatch.setenv("STARRAIL_HUB_HOME", str(tmp_path))
    cn_dir = tmp_path / "中文桌面" / "三月七小助手"
    cn_dir.mkdir(parents=True, exist_ok=True)
    (cn_dir / "m7a.exe").write_bytes(b"MZ")

    res = detect.set_m7a_dir(str(cn_dir))
    assert res["ok"] is True
    assert Path(res["dir"]) == cn_dir.resolve()
    assert detect.resolve_m7a_dir() == cn_dir.resolve()

    if os.name == "nt":
        ps = (
            "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
            f"[Console]::Out.Write('{str(cn_dir)}')"
        )
        enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
        proc = subprocess.run(["powershell", "-NoProfile", "-EncodedCommand", enc], capture_output=True, timeout=15)
        assert proc.stdout.decode("utf-8") == str(cn_dir)


