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
