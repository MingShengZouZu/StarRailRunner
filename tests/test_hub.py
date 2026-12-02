"""测试轻 Hub 协议：bootstrap / manifest+目录非空 / inventory 前向无损合并 / farm_plan / services。"""
from __future__ import annotations

import json
import os
from pathlib import Path

from starrail_runner import hub


def test_bootstrap_and_core_pack_inspection(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("STARRAIL_HUB_HOME", str(tmp_path))
    monkeypatch.delenv("STARRAIL_DATA_DIR", raising=False)

    assert hub.get_data_root() == tmp_path.resolve()
    hub.ensure_layout(tmp_path)

    # 仅有 manifest.json 但目录为空时，必须判定为未就绪 (§3.3 / §4.1)
    data_dir = tmp_path / "data"
    (data_dir / "manifest.json").write_text(
        json.dumps({
            "schema": "starrail-core-v1",
            "version": "1.4.1",
            "packs": {
                "core-meta": {"version": "1.4.1", "sha256": "aaa"},
                "icons-common": {"version": "1.4.1", "sha256": "bbb"},
            },
        }),
        encoding="utf-8",
    )
    info = hub.inspect_core_packs(data_dir)
    assert info["ready"] is False
    assert info["packs"]["core-meta"]["installed"] is False
    assert info["packs"]["icons-common"]["installed"] is False

    # 写入实际文件后才算就绪
    (data_dir / "data.json").write_text("{}", encoding="utf-8")
    icon_dir = data_dir / "assets" / "icon" / "item"
    icon_dir.mkdir(parents=True, exist_ok=True)
    (icon_dir / "2.png").write_bytes(b"png")

    info2 = hub.inspect_core_packs(data_dir)
    assert info2["ready"] is True
    assert info2["packs"]["core-meta"]["installed"] is True
    assert info2["packs"]["icons-common"]["installed"] is True
    assert info2["packs"]["art-hd"]["installed"] is False


def test_inventory_forward_lossless_and_stamina_aliases(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("STARRAIL_HUB_HOME", str(tmp_path))
    hub.ensure_layout(tmp_path)

    # 写入带旧别名 + 未知扩展域的 inventory.json
    inv_file = tmp_path / "user" / "inventory.json"
    inv_file.write_text(
        json.dumps({
            "schema": "starrail-inventory-v1",
            "rev": 5,
            "source": "ocr",
            "items": {"110111": 45},
            "stamina": {
                "current": 180,
                "max": 300,
                "reserve": 1200,
                "fuel": 12,
                "stellarJade": 16000,
            },
            "characters": {"1001": {"level": 80}},
            "customFutureField": {"keep": True},
        }),
        encoding="utf-8",
    )

    loaded = hub.read_inventory(tmp_path)
    assert loaded["stamina"]["power"] == 180
    assert loaded["stamina"]["powerMax"] == 300
    assert loaded["stamina"]["reservedPower"] == 1200
    assert loaded["stamina"]["fuel"] == 12
    assert loaded["stamina"]["stellarJade"] == 16000
    assert loaded["characters"] == {"1001": {"level": 80}}

    # 前向无损合并写入：仅更新 power，必须保留 fuel、stellarJade、characters 与 customFutureField
    updated = hub.write_inventory({"stamina": {"power": 210}}, source="runner", root=tmp_path)
    assert updated["rev"] == 6
    assert updated["source"] == "runner"
    assert updated["stamina"]["power"] == 210
    assert updated["stamina"]["powerMax"] == 300
    assert updated["stamina"]["fuel"] == 12
    assert updated["stamina"]["stellarJade"] == 16000
    assert updated["characters"] == {"1001": {"level": 80}}
    assert updated["customFutureField"] == {"keep": True}


def test_farm_plan_and_service_registry(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("STARRAIL_HUB_HOME", str(tmp_path))
    hub.ensure_layout(tmp_path)

    saved = hub.write_farm_plan(
        [{"domainType": "calyx_crimson", "itemId": "110223", "runs": 18, "priority": 1}],
        source="calc",
        root=tmp_path,
    )
    assert saved["schema"] == "starrail-farm-plan-v1"
    assert saved["rev"] == 1
    read_back = hub.read_farm_plan(tmp_path)
    assert len(read_back["rows"]) == 1
    assert read_back["rows"][0]["runs"] == 18

    assert hub.register_service("runner", "http://127.0.0.1:8734", version="0.1.0", root=tmp_path, pid=os.getpid())
    assert hub.unregister_service("runner", root=tmp_path, pid=os.getpid())
