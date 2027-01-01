"""Storage GET stays responsive during a cache miss. All data is synthetic."""
import threading
import time

from server.domains import storage_usage
from server.domains.search_stats_tier import SearchStatsTierService
from test_subscription_inventory import api


def _wait(service):
    deadline = time.monotonic() + 8
    while service._storage_refreshing and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not service._storage_refreshing


def test_background_storage_single_flight_and_restart(api, monkeypatch):
    client, ctx = api
    service = ctx.search_stats_tier
    url = "/api/v1/storage?background=1"
    baseline = service._scan_legacy_resources_split
    entered, release = threading.Event(), threading.Event()
    calls = []

    def wait_for_disk():
        calls.append(1)
        entered.set()
        assert release.wait(8)
        return baseline()

    monkeypatch.setattr(service, "_scan_legacy_resources_split", wait_for_disk)
    try:
        preview = client.get(url).json()
        assert entered.wait(3)
        assert preview["measured_at"] is None and preview["total_mb"] is None
        assert preview["blocks"] == [] and preview["refreshing"] and preview["stale"]
        assert preview["disk_total_mb"] >= preview["free_mb"] >= 0
        assert client.get(url + "&refresh=1").json()["refreshing"]
        assert client.get(url).json()["refreshing"]
    finally:
        release.set()
        _wait(service)
    ready = client.get(url).json()
    assert ready["measured_at"] and not ready["refreshing"] and not ready["stale"]
    assert ready["blocks"] == client.get("/api/v1/storage").json()["blocks"]
    assert set(ready["db_breakdown"]) == {"catalog", "user"}
    assert len(calls) == 1

    resumed = SearchStatsTierService(service.db, service.assets_dir, service.backups_dir)
    monkeypatch.setattr(resumed, "_scan_legacy_resources_split", wait_for_disk)
    release.clear()
    entered.clear()
    try:
        last = resumed.storage_preview()
        assert entered.wait(3)
        assert last["measured_at"] == ready["measured_at"] and last["total_mb"] == ready["total_mb"]
        assert last["refreshing"] and last["stale"]
        assert not any(block["cleanable"] for block in last["blocks"])
        assert all(g["action"] == "none" for g in last["groups"])
    finally:
        release.set()
        _wait(resumed)
    assert len(calls) == 2
    assert resumed.storage_preview()["blocks"] == ready["blocks"]


def test_only_count_sqlite_sidecars_still_present_after_the_report_readers_exit(api, monkeypatch):
    _, ctx = api
    service = ctx.search_stats_tier
    scan, stats = service._scan_legacy_resources_split, service._dir_stats
    opened, release = threading.Event(), threading.Event()

    def hold_artwork_reader():
        with ctx.db.catalog_db() as conn:
            conn.execute("SELECT id FROM catalog_items LIMIT 1").fetchone()
            opened.set()
            assert release.wait(5)
        return scan()

    def other_directories(path):
        if path == service.assets_dir / "play-cache":
            assert opened.wait(5)
        if path == ctx.db.db_dir / "r18dev":
            release.set()
        return stats(path)

    def database_usage():
        report = service.storage_report(force_refresh=True)
        block = next(b for b in report["blocks"] if b["key"] == "db")
        return block["files"], block["used_mb"]

    def actual_usage():
        sizes = [p.stat().st_size for p in storage_usage.active_files(ctx.db)]
        return len(sizes), round(sum(sizes) / storage_usage.MIB, 2)

    monkeypatch.setattr(service, "_scan_legacy_resources_split", hold_artwork_reader)
    monkeypatch.setattr(service, "_dir_stats", other_directories)
    quiet = actual_usage()
    assert database_usage() == quiet
    # A different caller's live WAL and SHM must still count, including real writes.
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'STORAGE-1','now')")
        conn.commit()
        live = actual_usage()
        assert live[0] > quiet[0] and live[1] > quiet[1]
        assert database_usage() == live


def test_storage_bad_snapshot_and_failure_recovery(api, monkeypatch):
    client, ctx = api
    service = ctx.search_stats_tier
    path = service.db.db_dir / storage_usage._REPORT_NAME
    path.write_text("{", encoding="utf8")
    assert storage_usage.load_report(service.db.db_dir) is None
    url = "/api/v1/storage?background=1"

    def fail():
        raise OSError("private path")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_scan_legacy_resources_split", fail)
        assert client.get(url).json()["refreshing"]
        _wait(service)
        failure = client.get(url)
        assert failure.status_code == 503 and "private path" not in failure.text
    assert client.get(url + "&refresh=1").json()["refreshing"]
    _wait(service)
    assert client.get(url).json()["measured_at"]
    assert storage_usage.load_report(service.db.db_dir)["total_mb"] > 0

    # A failed manual scan must invalidate even a recent snapshot.
    with monkeypatch.context() as patch:
        patch.setattr(service, "_scan_legacy_resources_split", fail)
        assert client.get(url + "&refresh=1").json()["refreshing"]
        _wait(service)
        assert client.get(url).status_code == 503
    assert client.get(url + "&refresh=1").json()["refreshing"]
    _wait(service)
    assert client.get(url).json()["stale"] is False
