"""Stopping the service must not consume an unfinished local or cloud cursor."""
import json
import os
import threading
import time

from test_subscription_inventory import api


def library(ctx, key, folder, cloud):
    folder.mkdir()
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO libraries(library_key,name,provider,root_path,read_only,config_json,created_at,updated_at) "
                   "VALUES(?,?,'local',?,1,?,'2026','2026')",
                   (key, key, str(folder), json.dumps({"is_cloud_mount": cloud})))


def test_shutdown_interrupts_cloud_wait_and_never_starts_a_second_mount_or_local_scan(api, tmp_path, monkeypatch):
    _, ctx = api
    for i in range(3):
        root = tmp_path / str(i)
        library(ctx, f"media{i}", root, i < 2)
        (root / "more").mkdir()
    svc = ctx.ingest_pipeline
    cfg = {**svc.get_config(), "auto_scan_enabled": True, "cloud_watch_enabled": True,
           "cloud_watch_step_delay_sec": 4., "cloud_watch_budget_per_tick": 35}
    monkeypatch.setattr(svc, "get_config", lambda: cfg)
    entered = threading.Event()

    class Close(threading.Event):
        def wait(self, timeout=None):
            entered.set()
            return super().wait(timeout)

    stop = Close()
    results = []
    thread = threading.Thread(target=lambda: results.append(
        svc.run_incremental_local_scans(stop_event=stop, start_async=False)))
    thread.start()
    assert entered.wait(2)
    stop.set()
    thread.join(timeout=1)
    assert not thread.is_alive() and results[0]["interrupted"]
    assert not svc._active_local_scans
    assert not svc._cloud_watch_lock.locked()
    with ctx.db.user_db() as db:
        visited = [tuple(r) for r in db.execute(
            "SELECT library_key,rel_path,last_checked_ts>0 FROM cloud_dir_index ORDER BY rel_path")]
    assert visited == [("media0", "", 1), ("media0", "more", 0)]
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT last_scan_at FROM libraries WHERE library_key='media2'").fetchone()[0] == ""
    assert svc.run_incremental_cloud_watch(force=True, start_async=False)["libraries_checked"] == 2
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM cloud_dir_index WHERE last_checked_ts>0").fetchone()[0] == 4


def test_cancelled_local_pass_retains_items_queue_and_mtimes_for_an_exact_restart(api, tmp_path, monkeypatch):
    _, ctx = api
    root = tmp_path / "local"
    library(ctx, "local", root, False)
    svc = ctx.ingest_pipeline
    old = root / "DEMO-120.mp4"
    old.write_bytes(bytes(8000))
    assert svc.run_incremental_local_scans(force=True, start_async=False)["enqueued"] == 1
    before = svc._load_dir_mtimes("local")
    old.rename(tmp_path / "detached.mp4")
    for i in range(2):
        (root / f"UNIT-{910+i}.mp4").write_bytes(bytes(7100+i))
    ts = time.time()+3
    os.utime(root, (ts,ts))
    signal = threading.Event()
    original = svc.local_provider.scan_library
    with monkeypatch.context() as patch:
        def during(*args, **kw):
            kw["before_read"] = signal.set
            return original(*args, **kw)
        patch.setattr(svc.local_provider, "scan_library", during)
        result = svc.run_incremental_local_scans(force=True, start_async=False, stop_event=signal)
    assert result["interrupted"]
    assert svc._load_dir_mtimes("local") == before
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT count(*) FROM catalog_sources WHERE is_online=1").fetchone()[0] == 2
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM ingest_pipeline_jobs WHERE state='pending'").fetchone()[0] == 2
    assert not svc._active_local_scans
    svc.run_incremental_local_scans(force=True, start_async=False)
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT count(*) FROM catalog_sources WHERE is_online=1").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM catalog_sources WHERE is_online=0").fetchone()[0] == 1
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM ingest_pipeline_jobs").fetchone()[0] == 3


def test_partial_watch_does_not_publish_the_unfinished_directory_as_baselined(api, tmp_path, monkeypatch):
    _, ctx = api
    root = tmp_path / "cloud"
    library(ctx, "watch", root, True)
    svc = ctx.ingest_pipeline
    svc.run_incremental_cloud_watch(force=True, start_async=False)
    for i in range(2):
        (root / f"DEMO-{901+i}.strm").write_text(f"https://example.invalid/{i}")
    stamp = time.time()+10
    os.utime(root, (stamp,stamp))
    old = svc.local_provider.scan_library
    stop = threading.Event()
    with monkeypatch.context() as patch:
        def first(*args, **kw):
            kw["before_read"] = stop.set
            return old(*args, **kw)
        patch.setattr(svc.local_provider, "scan_library", first)
        out = svc.run_incremental_cloud_watch(force=True, start_async=False, stop_event=stop)
    assert out["interrupted"]
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM ingest_pipeline_jobs").fetchone()[0] == 1
        assert db.execute("SELECT mtime_ns FROM cloud_dir_index WHERE library_key='watch'").fetchone()[0] < root.stat().st_mtime_ns
    svc.run_incremental_cloud_watch(force=True, start_async=False)
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM ingest_pipeline_jobs").fetchone()[0] == 2
        assert db.execute("SELECT mtime_ns FROM cloud_dir_index WHERE library_key='watch'").fetchone()[0] == root.stat().st_mtime_ns
