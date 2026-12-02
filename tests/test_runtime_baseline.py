"""运行态基线测试：--smoke-test、端口占用防闪退、§5.4 进度 JSON 契约与 §3.3 增量清单合并。"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from starrail_runner import APP_ID, __version__, bootstrap_sync, server


def test_smoke_test_cli_exits_zero():
    proc = subprocess.run(
        [sys.executable, "scripts/runner_app.py", "--smoke-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert proc.returncode == 0, f"smoke-test failed: {proc.stdout}\n{proc.stderr}"
    assert "[SMOKE PASS]" in proc.stdout


def test_port_conflict_fallback_and_same_instance_reuse():
    # 1. 第三方占用端口 → 自动顺延空闲端口，不崩溃
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    occupied_port = blocker.getsockname()[1]
    try:
        httpd, guard, actual_port, mode = server.bind_server_with_fallback(occupied_port, embedded=True)
        assert mode == "fallback"
        assert httpd is not None and guard is not None
        assert actual_port != occupied_port
        assert guard.port == actual_port

        # 启动服务并验证同实例端口冲突时返回 reused
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            h2, g2, reused_port, mode2 = server.bind_server_with_fallback(actual_port, embedded=True)
            assert mode2 == "reused"
            assert h2 is None and g2 is None
            assert reused_port == actual_port

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:{actual_port}/api/status", timeout=3.0) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            assert st["ok"] is True
            assert st["id"] == APP_ID
            assert st["version"] == __version__
            assert isinstance(st["pid"], int)
            assert st["embedded"] is True
        finally:
            httpd.shutdown()
            httpd.server_close()
    finally:
        blocker.close()


def test_sync_progress_contract_and_incremental_manifest_merge(tmp_path: Path):
    mgr = bootstrap_sync.CoreSyncManager()
    snap = mgr.snapshot()
    for key in (
        "stage",
        "stageLabel",
        "percent",
        "downloadedBytes",
        "totalBytes",
        "speedBps",
        "mirror",
        "done",
        "error",
    ):
        assert key in snap

    # §3.3 增量合并写入 manifest.json：保留已有 art-hd，仅新增 core-meta
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    (data_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schema": "starrail-core-v1",
                "version": "1.4.0",
                "packs": {
                    "art-hd": {"file": "art-hd.zip", "sha256": "existing_art_sha"},
                },
            }
        ),
        encoding="utf-8",
    )
    remote = {
        "schema": "starrail-core-v1",
        "version": "1.4.2",
        "packs": {
            "core-meta": {"file": "core-meta.zip", "sha256": "new_core_sha"},
            "icons-common": {"file": "icons-common.zip", "sha256": "new_icons_sha"},
            "art-hd": {"file": "art-hd.zip", "sha256": "new_art_sha"},
        },
    }
    merged = bootstrap_sync.merge_local_manifest(data_dir, remote, ["core-meta"])
    assert merged["version"] == "1.4.2"
    assert merged["packs"]["art-hd"]["sha256"] == "existing_art_sha"
    assert merged["packs"]["core-meta"]["sha256"] == "new_core_sha"
    assert "icons-common" not in merged["packs"]


def test_semver_comparison_no_false_positive():
    assert bootstrap_sync.is_newer_version("v0.2.0", "0.2.0") is False
    assert bootstrap_sync.is_newer_version("0.2.0", "v0.2.0") is False
    assert bootstrap_sync.is_newer_version("v0.2", "0.2.0") is False
    assert bootstrap_sync.is_newer_version("v0.2.0-beta.1", "0.2.0") is False
    assert bootstrap_sync.is_newer_version("v0.2.1", "0.2.0") is True
    assert bootstrap_sync.is_newer_version("v0.10.0", "0.2.9") is True
    assert bootstrap_sync.is_newer_version("v0.1.9", "0.2.0") is False


def test_apply_patch_atomic_verify_and_rollback(tmp_path: Path):
    import hashlib
    import zipfile

    target = tmp_path / "app"
    (target / "web").mkdir(parents=True)
    (target / "web" / "index.html").write_text("old-content", encoding="utf-8")

    patch_zip = tmp_path / "patch.zip"
    with zipfile.ZipFile(patch_zip, "w") as zf:
        zf.writestr("web/index.html", "new-content")
        zf.writestr("_internal/should_skip.txt", "forbidden")

    good_sha = hashlib.sha256(patch_zip.read_bytes()).hexdigest()

    # 错误 SHA256 应拒绝且不修改原文件
    try:
        bootstrap_sync.apply_patch_atomic(patch_zip, target, tmp_path / "bak1", expected_sha256="0" * 64)
        assert False, "expected SHA256 failure"
    except RuntimeError:
        pass
    assert (target / "web" / "index.html").read_text(encoding="utf-8") == "old-content"

    # 正确 SHA256 应原子覆盖并跳过 _internal/
    updated = bootstrap_sync.apply_patch_atomic(patch_zip, target, tmp_path / "bak2", expected_sha256=good_sha)
    assert "web/index.html" in updated
    assert (target / "web" / "index.html").read_text(encoding="utf-8") == "new-content"
    assert not (target / "_internal" / "should_skip.txt").exists()


def test_embedded_mode_blocks_in_place_update_and_open_url_validates():
    import urllib.error

    httpd, guard = server.create_server(port=0, embedded=True)
    port = int(httpd.server_address[1])
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = f"http://127.0.0.1:{port}"
    headers = {
        "Host": f"127.0.0.1:{port}",
        "Origin": f"http://127.0.0.1:{port}",
        "Content-Type": "application/json",
        "X-SR-Token": guard.token,
    }
    try:
        # 1. 内嵌态禁止原地更新（返回 409）
        req = urllib.request.Request(
            f"{base}/api/hub/update/apply",
            data=json.dumps({"patchUrl": "https://example.com/a.zip"}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            opener.open(req, timeout=3.0)
            assert False, "expected 409 in embedded mode"
        except urllib.error.HTTPError as e:
            assert e.code == 409

        # 2. open-url 拒绝非本仓任意 URL（返回 400）
        req2 = urllib.request.Request(
            f"{base}/api/hub/open-url",
            data=json.dumps({"url": "https://evil.example.com/phish"}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            opener.open(req2, timeout=3.0)
            assert False, "expected 400 for non-repo URL"
        except urllib.error.HTTPError as e:
            assert e.code == 400
    finally:
        httpd.shutdown()
        httpd.server_close()

    # 3. 确认 web/index.html 与 web/app.js 对齐 §8.6：无 target="_blank"、无系统彩色 Emoji、有原版图标+16x16单色SVG备选与极简双卡片更新面板
    import re

    html = Path("web/index.html").read_text(encoding="utf-8")
    js = Path("web/app.js").read_text(encoding="utf-8")
    html_no_comments = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    assert 'id="topUpdatePill"' in html
    assert 'target="_blank"' not in html
    assert 'id="staminaPopover"' in html
    assert 'class="update-dual-grid"' in html
    assert 'id="updCorePacks"' in html
    assert 'class="sr-res-icon"' in html and 'class="sr-res-svg"' in html
    assert "星琼" not in html_no_comments
    for forbidden_emoji in ("⚡", "🔋", "💎", "🔥", "✨", "⭐"):
        assert forbidden_emoji not in html_no_comments
        assert forbidden_emoji not in js

    css = Path("web/style.css").read_text(encoding="utf-8")
    assert "[hidden]" in css and "display: none !important" in css
    assert 'id="quickPlanModal"' in html
    assert 'id="btnAddInstance"' in html


def test_farm_plan_parses_starrail_calc_schema_cleanly():
    from starrail_runner import data as data_mod, plan as plan_mod

    class _FakeStore(data_mod.DataStore):
        def load_core(self):
            return {
                "items": {
                    "110131": {
                        "name": "灵感之钥",
                        "sources": [{"kind": "calyx", "place": "铆钉镇"}],
                    },
                    "110402": {
                        "name": "恒温晶壳",
                        "sources": [{"kind": "stagnant", "place": "铁卫禁区"}],
                    },
                }
            }

        def load_aux(self):
            return {
                "available": True,
                "mat2inst": {
                    "灵感之钥": [("拟造花萼（赤）", "铆钉镇")],
                    "恒温晶壳": [("凝滞虚影", "炎华之形")],
                },
                "valid": {
                    "拟造花萼（金）": {"回忆之蕾", "以太之蕾", "藏珍之蕾"},
                    "拟造花萼（赤）": {"铆钉镇"},
                    "凝滞虚影": {"炎华之形"},
                },
                "drops": {},
                "names": {},
            }

    shared = {
        "schema": "starrail-farm-plan-v1",
        "rev": 2,
        "source": "calc",
        "rows": [
            {
                "domainType": "calyx-exp",
                "domainId": "exp:character",
                "label": "角色经验（回忆之蕾）",
                "source": "",
                "itemId": "",
                "runs": 100,
                "priority": 1,
            },
            {
                "domainType": "calyx_golden_credits",
                "domainId": "credits",
                "label": "信用点（藏珍之蕾）",
                "source": "",
                "itemId": "",
                "runs": 196,
                "priority": 2,
            },
            {
                "domainType": "calyx_crimson",
                "domainId": "calyx:11013",
                "label": "智识系列（拟造花萼）",
                "source": "拟造花萼 · 铆钉镇",
                "itemId": "110131",
                "runs": 291,
                "priority": 3,
            },
            {
                "domainType": "stagnant_shadow",
                "domainId": "stagnant:110402",
                "label": "恒温晶壳",
                "source": "凝滞虚影 · 铁卫禁区",
                "itemId": "",
                "runs": 11,
                "priority": 4,
            },
        ],
    }

    p = plan_mod.plan_from_shared_farm_plan(shared, store=_FakeStore())
    assert p.skipped == []
    assert [(r.type, r.name, r.times) for r in p.rows] == [
        ("拟造花萼（金）", "回忆之蕾", 100),
        ("拟造花萼（金）", "藏珍之蕾", 196),
        ("拟造花萼（赤）", "铆钉镇", 291),
        ("凝滞虚影", "炎华之形", 11),
    ]
