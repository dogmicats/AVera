"""Governance hardening tests: FUSE ENOTCONN vs ENOENT, unified marks, parallel_lock, device_gate, cleanup_local."""

from __future__ import annotations

import errno
import os
import subprocess
import sys
from pathlib import Path

from server.config import REPO_ROOT
from server.db.connection import DatabaseManager
from server.providers.base import compute_marks
from server.providers.fs_probe import PathState, probe_path
from server.providers.local_dir import LocalDirProvider


def test_unified_server_marks_order_and_dedup() -> None:
    assert compute_marks(["中字", "破解", "LTX", "4K", "无码流出", "无码"]) == ["无码", "流出", "LTX", "破解", "中字", "4K"]
    assert compute_marks(["CRACKED"], has_external_sub=True) == ["破解"]
    assert compute_marks(["CRACKED", "CHS"], has_external_sub=True) == ["破解", "中字"]
    assert compute_marks([]) == []


def test_fuse_mount_unavailable_does_not_mark_inventory_offline(tmp_path: Path, monkeypatch) -> None:
    media = tmp_path / "cloud-mount"
    media.mkdir()
    vid = media / "SSIS-500.mp4"
    vid.write_bytes(b"demo-bytes")

    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    provider = LocalDirProvider(db)

    # Initial healthy scan -> online
    r1 = provider.scan_library("cloud-lib", media)
    assert r1["ok"] is True and r1["mount_status"] == "healthy" and r1["items_upserted"] == 1

    # Simulate FUSE / CloudDrive2 transient ENOTCONN on os.stat -> MUST NOT mark source offline!
    enotconn = getattr(errno, "ENOTCONN", errno.EIO)

    def fake_stat_disconnect(_p):
        raise OSError(enotconn, "Transport endpoint is not connected")

    monkeypatch.setattr(os, "stat", fake_stat_disconnect)
    p_res = probe_path(media)
    assert p_res.state == PathState.MOUNT_UNAVAILABLE

    r2 = provider.scan_library("cloud-lib", media)
    assert r2["ok"] is False
    assert r2["mount_status"] == "unavailable"
    assert r2["marked_offline"] == 0

    with db.catalog_db() as conn:
        online = conn.execute("SELECT is_online FROM catalog_sources WHERE library_key = 'cloud-lib'").fetchone()[0]
        assert online == 1  # Protected!


def test_parallel_lock_device_gate_and_cleanup_dry_run() -> None:
    def run(script: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "tools" / script), *args],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    # 1. parallel_lock acquire -> conflict -> verify -> release
    acq = run("parallel_lock.py", "acquire", "test_lock_ci", "--ttl", "60", "--note", "pytest")
    assert acq.returncode == 0, acq.stderr
    token_line = next(ln for ln in acq.stdout.splitlines() if "token=" in ln)
    token = token_line.split("token=")[1].strip()
    try:
        dup = run("parallel_lock.py", "acquire", "test_lock_ci", "--ttl", "60")
        assert dup.returncode == 3  # blocked while held
        assert run("parallel_lock.py", "verify", "test_lock_ci", "--token", token).returncode == 0
        assert run("parallel_lock.py", "verify", "test_lock_ci", "--token", "wrong000").returncode == 3
    finally:
        assert run("parallel_lock.py", "release", "test_lock_ci").returncode == 0

    # 2. device_gate fail-safe check (status = exit 0; check matches .avera-local/device-access.json or defaults denied=1)
    assert run("device_gate.py", "status").returncode == 0
    state_file = REPO_ROOT / ".avera-local" / "device-access.json"
    expected_rc = 1
    if state_file.is_file():
        import json as _json

        try:
            if bool(_json.loads(state_file.read_text(encoding="utf-8")).get("granted")):
                expected_rc = 0
        except Exception:
            expected_rc = 1
    assert run("device_gate.py", "check").returncode == expected_rc

    # 3. cleanup_local dry-run succeeds without deleting anything
    cl = run("cleanup_local.py")
    assert cl.returncode == 0
