"""Regression checks for partial library scan outcomes."""
import time

from server.providers import volume_identity
from test_subscription_inventory import api


def _library(client, root):
    response = client.post("/api/v1/libraries", json={
        "library_key": "scan_wave_b", "name": "Scan", "provider": "local",
        "root_path": str(root), "is_cloud_mount": False,
    })
    assert response.is_success, response.text


def _sources(ctx):
    with ctx.db.catalog_db() as conn:
        return [tuple(row) for row in conn.execute(
            "SELECT file_path, is_online FROM catalog_sources WHERE library_key=? ORDER BY file_path",
            ("scan_wave_b",),
        )]


def _scan_async(client, ctx, query, reason):
    response = client.post(f"/api/v1/libraries/scan_wave_b/scan?async_mode=true{query}")
    assert response.is_success and response.json()["async_started"]
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        state = ctx.ingest_pipeline.local_scan_status("scan_wave_b")
        if state.get("scan_stop_reason") == reason and state["monitor_status"] not in ("queued", "scanning"):
            return
        time.sleep(0.05)
    raise AssertionError(f"background scan did not finish: {state}")


def test_async_truncation_keeps_online_sources_and_persisted_status(api, tmp_path):
    client, ctx = api
    ctx.ingest_pipeline.update_config({"auto_scan_enabled": False})
    root = tmp_path / "media"
    root.mkdir()
    for number in range(3):
        (root / f"SAFE-{number + 101}.mp4").write_bytes(b"video")
    _library(client, root)
    assert ctx.local_provider.scan_library("scan_wave_b", root, limit=0)["scanned"] == 3
    before = _sources(ctx)
    assert len(before) == 3 and all(online for _, online in before)

    _scan_async(client, ctx, "&limit=1", "truncated")
    assert _sources(ctx) == before
    ctx.ingest_pipeline._monitor_health.clear()  # The result survives a fresh process.
    rows = client.get("/api/v1/libraries").json()["items"]
    state = next(row for row in rows if row["library_key"] == "scan_wave_b")
    assert state["last_scan_status"] == "partial"
    assert state["scan_stop_reason"] == "truncated" and state["scan_scanned_count"] == 1
    assert state["last_error"] and state["fix_hint"]


def test_async_identity_mismatch_keeps_online_sources_and_persisted_status(api, tmp_path, monkeypatch):
    client, ctx = api
    ctx.ingest_pipeline.update_config({"auto_scan_enabled": False})
    root = tmp_path / "disk"
    root.mkdir()
    (root / "SAFE-101.mp4").write_bytes(b"video")
    disk = ["original"]
    monkeypatch.setattr(volume_identity, "identify", lambda _: disk[0])
    _library(client, root)
    assert ctx.local_provider.scan_library("scan_wave_b", root, limit=0)["scanned"] == 1
    before = _sources(ctx)
    disk[0] = "other"

    _scan_async(client, ctx, "", "identity_mismatch")
    assert _sources(ctx) == before and before[0][1] == 1
    ctx.ingest_pipeline._monitor_health.clear()
    state = next(row for row in client.get("/api/v1/libraries").json()["items"]
                 if row["library_key"] == "scan_wave_b")
    assert state["scan_stop_reason"] == "identity_mismatch" and state["scan_scanned_count"] == 0
    assert "磁盘" in state["last_error"] and state["fix_hint"]
