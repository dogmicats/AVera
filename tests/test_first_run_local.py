"""First browse must work before the next directory or the scheduled tick."""
import errno
import os
import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.db.connection import DatabaseManager
from server.providers.local_dir import LocalDirProvider
from test_multi_user_rbac import _make_settings


@pytest.fixture
def provider(tmp_path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    return LocalDirProvider(db)


def test_missing_cloud_root_preserves_online_sources(tmp_path, provider):
    from server.media.cloud_guard import looks_like_cloud_mount

    root = tmp_path / "xunlei"
    root.mkdir()
    (root / "TEST-901.mp4").write_bytes(b"video")
    with provider.db.catalog_db() as conn:
        conn.execute("INSERT INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
                     "VALUES('cloud','迅雷','local',?,'','')", (str(root),))
    assert looks_like_cloud_mount("OpenList", "")
    assert provider.scan_library("cloud", root)["scanned"] == 1
    (root / "TEST-901.mp4").unlink()
    root.rmdir()
    result = provider.scan_library("cloud", root)
    assert result["mount_status"] == "unavailable" and result["marked_offline"] == 0
    with provider.db.catalog_db() as conn:
        assert conn.execute("SELECT is_online FROM catalog_sources WHERE library_key='cloud'").fetchone()[0] == 1


def test_sidecars_are_relative_to_the_selected_library(tmp_path, provider):
    from server.providers.local_dir import is_sidecar_video_file
    from server.scraper.triage import TriageInboxService

    root = tmp_path / "Samples" / "movies"
    bonus = root / "extras"
    bonus.mkdir(parents=True)
    main = root / "TEST-501.mp4"
    trailer = root / "TEST-501-trailer.mp4"
    scene = bonus / "TEST-502.mp4"
    for f in (main, trailer, scene):
        f.write_bytes(b"movie")
    with provider.db.catalog_db() as c:
        c.execute("INSERT INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
                  "VALUES('films','Films','local',?,'','')", (root.as_posix(),))
    for options in ({}, {"subpath": main.name}, {"watch_files": [main.name, trailer.name]}, {}):
        result = provider.scan_library("films", root, **options)
        assert result["scanned"] == 1
    for options in ({"subpath": "extras"}, {"subpath": "extras/TEST-502.mp4"},
                    {"subpath": "extras", "watch_files": [scene.name]}):
        assert provider.scan_library("films", root, **options)["scanned"] == 0
    with provider.db.catalog_db() as c:
        assert [r[0] for r in c.execute("SELECT file_path FROM catalog_sources")] == [main.as_posix()]
        for f in (main, trailer, scene):
            c.execute("INSERT INTO scrape_triage_inbox(library_key,file_path,created_at,updated_at) "
                      "VALUES('films',?,'','')", (f.as_posix(),))
    summary = TriageInboxService(provider.db, None).batch_action([], "purge_sidecars")
    assert summary["purged_inbox"] == 2 and summary["purged_catalog_sources"] == 0
    with provider.db.catalog_db() as c:
        assert c.execute("SELECT file_path FROM scrape_triage_inbox WHERE status='red'").fetchone()[0] == main.as_posix()
        assert c.execute("SELECT count(*) FROM catalog_sources").fetchone()[0] == 1
    assert all(f.read_bytes() == b"movie" for f in (main, trailer, scene))
    # Never consult or resolve remote paths when evaluating a cleanup record.
    assert is_sidecar_video_file(main)
    assert is_sidecar_video_file(main, tmp_path / "other")
    assert is_sidecar_video_file(root / ".." / "feature.mp4", root)
    assert not is_sidecar_video_file(main, root)
    assert not is_sidecar_video_file(root.parent / "feature.mp4", root.parent)
    assert is_sidecar_video_file(trailer, root)
    for system in ("#recycle", ".avera_recycle", ".trash", "$RECYCLE.BIN", "BDMV"):
        selected = tmp_path / system / "films"
        assert is_sidecar_video_file(selected / main.name, selected)


def test_publish_before_visiting_next_folder(tmp_path, provider, monkeypatch):
    root = tmp_path / "media"
    slow = root / "slow"
    slow.mkdir(parents=True)
    (root / "TEST-001.mp4").write_bytes(b"first")
    (slow / "TEST-002.mp4").write_bytes(b"second")
    walk = os.walk

    def blocked(*args, **kwargs):
        for entry in walk(*args, **kwargs):
            if Path(entry[0]) == slow:
                with provider.db.catalog_db() as conn:
                    assert conn.execute("SELECT count(*) FROM catalog_sources WHERE is_online=1").fetchone()[0] == 1
            yield entry

    monkeypatch.setattr(os, "walk", blocked)
    assert provider.scan_library("test", root)["scanned"] == 2


def test_unreadable_is_not_empty(tmp_path, provider, monkeypatch):
    root = tmp_path / "media"
    sub = root / "private"
    sub.mkdir(parents=True)
    assert provider.scan_library("test", root)["mount_status"] == "healthy"
    (root / "TEST-001.mp4").write_bytes(b"first")
    old = sub / "TEST-002.mp4"
    old.write_bytes(b"second")
    assert provider.scan_library("test", root)["scanned"] == 2
    old.unlink()
    scandir = os.scandir
    denied = sub

    def deny(path):
        if Path(path) == denied:
            raise PermissionError(errno.EACCES, "denied", str(path))
        return scandir(path)

    monkeypatch.setattr(os, "scandir", deny)
    partial = provider.scan_library("test", root)
    assert partial["partial"] and partial["scanned"] == 1 and partial["marked_offline"] == 0
    denied = root
    failed = provider.scan_library("test", root)
    assert failed["ok"] is False and not failed["root_online"]
    assert str(denied) not in failed["note"]
    with provider.db.catalog_db() as conn:
        assert conn.execute("SELECT count(*) FROM catalog_sources WHERE is_online=1").fetchone()[0] == 2


@pytest.fixture
def first_run_app(tmp_path, monkeypatch):
    # Use the real scheduler, queue and local provider. The built-in creator
    # preview and number lookup must never contact sites for synthetic files.
    app = create_app(_make_settings(tmp_path))
    ctx = app.state.ctx
    monkeypatch.setattr(ctx.creator_visuals, "fetch_visuals_for_entry", lambda *a, **kw: {})
    monkeypatch.setattr(ctx.ingest_pipeline.scraper, "scrape_number", lambda *a, **kw: {"ok": False})
    yield app
    worker = ctx.ingest_pipeline._worker_thread
    assert worker is None or not worker.is_alive()


def test_only_new_opted_in_physical_library_scans(tmp_path, first_run_app):
    app = first_run_app
    pipeline = app.state.ctx.ingest_pipeline
    root = tmp_path / "media"
    root.mkdir()
    (root / "TEST-901.mp4").write_bytes(b"demo")
    with TestClient(app) as client:
        account = {"username": "admin", "password": secrets.token_urlsafe(18)}
        assert client.post("/api/v1/auth/setup", json=account).is_success
        login = client.post("/api/v1/auth/login", json=account).json()
        client.headers["Authorization"] = "Bearer " + login["bearer_token"]
        url = "/api/v1/libraries"

        def add(key, **opts):
            payload = dict(name=key, library_key=key, root_path=str(root), provider="local",
                           is_cloud_mount=False, initial_scan=True)
            payload.update(opts)
            response = client.post(url, json=payload)
            assert response.is_success
            return response.json().get("initial_scan_started")

        assert not add("disabled", config={"auto_scan_interval_sec": 0})
        assert not add("legacy", initial_scan=False)
        assert not add("legacy")
        assert not add("cloud", is_cloud_mount=True)
        assert not add("strm", provider="strm")
        assert client.get("/api/v1/catalog/items").json()["total"] == 0
        assert add("physical")
        assert client.get("/api/v1/catalog/items").json()["total"] == 1
        row = next(x for x in client.get(url).json()["items"] if x["library_key"] == "physical")
        assert row["monitor_status"] == "watching" and row["item_count"] == 1
        assert "legacy" not in pipeline._last_auto_scan_ts
        assert pipeline.claim_local_scan("physical")
        try:
            assert client.post(url + "/physical/scan").status_code == 409
            assert not pipeline.queue_initial_scan("physical", {})
            results = pipeline.run_incremental_local_scans(force=True, start_async=False)
            assert "physical" not in {item["library_key"] for item in results["details"]}
        finally:
            pipeline.release_local_scan("physical")
        assert client.post(url + "/physical/scan").is_success


def test_priority_expiry_and_fair_progress(tmp_path, monkeypatch):
    pipeline = create_app(_make_settings(tmp_path)).state.ctx.ingest_pipeline
    keys = ["base", "older", "visible1", "visible2", "detail"]
    pipeline.enqueue_from_scan({"new_entries": [{"canonical_key": k} for k in keys]}, start_async=False)
    seen = []
    monkeypatch.setattr(pipeline, "process_job", lambda ck, **kw: seen.append(ck))
    pipeline.update_focus(1, "tab", "detail", ["visible1", "visible2"])
    pipeline.process_next_pending()
    pipeline.update_focus(1, "tab", "", ["visible2"])
    for _ in range(4):
        pipeline.process_next_pending()
    assert seen == ["detail", "visible2", "visible2", "visible2", "base"]
    pipeline.update_focus(2, "other", "older", [])
    pipeline.update_focus(1, "tab", "", [])
    pipeline.process_next_pending()
    assert seen[-1] == "older"
    import time
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + 31)
    assert pipeline.browse_priority() == ([], [])


def test_cached_novel_independent_of_generation(first_run_app):
    app = first_run_app
    ctx = app.state.ctx
    with TestClient(app) as client:
        account = {"username": "admin", "password": secrets.token_urlsafe(18)}
        url = "/api/v1/experience/capabilities"
        assert client.get(url).status_code == 401
        assert client.post("/api/v1/auth/setup", json=account).is_success
        login = client.post("/api/v1/auth/login", json=account).json()
        client.headers["Authorization"] = "Bearer " + login["bearer_token"]
        from server.providers.base import upsert_catalog_item
        with ctx.db.catalog_db() as db:
            iid = upsert_catalog_item(db, canonical_key="DEMO-3", number="DEMO-3", title="Demo")
        with ctx.db.user_db() as db:
            db.executemany(
                "INSERT INTO story_scripts(canonical_key, style, pages_json, updated_at) VALUES ('DEMO-3',?,?, 'now')",
                [("ultimate", '[{"narration":"read","_novelized":true}]'),
                 ("light_novel", '[{"narration":"raw","_novelized":false}]'),
                 ("noir", 'not JSON')],
            )
        def caps():
            r = client.get(url, params={"item_id": iid})
            assert r.is_success and "api_key" not in r.text
            return r.json()
        assert not caps()["story"] and caps()["cached_story_styles"] == ["ultimate"]
        ctx.llm.cfg.profiles = [{"id": "only", "base_url": "http://localhost:11434", "model": "local"}]
        ctx.llm.cfg.task_routes = {"story": "only"}
        assert caps()["story"] and not caps()["translate"]
        ctx.llm.cfg.paused = True
        assert not caps()["story"] and caps()["cached_story_styles"] == ["ultimate"]
        ctx.llm.cfg.paused = False
        ctx.llm.cfg.daily_light_token_limit = 0
        assert not caps()["story"]
        endpoint = "/api/v1/experience/focus"
        assert client.post(endpoint, json={"view_id": "tab", "visible_ids": list(range(49))}).status_code == 422
        assert client.post(endpoint, json={"view_id": "tab", "active_id": iid}).is_success
        assert ctx.ingest_pipeline.browse_priority() == ([], [])


def test_background_yields_only_during_live_playback(tmp_path, monkeypatch):
    ctx = create_app(_make_settings(tmp_path)).state.ctx
    pipeline = ctx.ingest_pipeline
    keys = ["ordinary", "next", "now", "player"]
    pipeline.enqueue_from_scan({"new_entries": [{"canonical_key": k} for k in keys]}, start_async=False)
    seen, waits = [], []
    monkeypatch.setattr(pipeline, "process_job", lambda ck, **kw: seen.append(ck))
    monkeypatch.setattr(pipeline._stop, "wait", waits.append)
    pipeline.update_focus(1, "tab", "", ["now"], ["next"], playing=True)
    pipeline.yield_to_playback()
    pipeline.process_next_pending()
    pipeline.update_focus(1, "tab", "", ["done"], ["next"])
    pipeline.process_next_pending()
    pipeline.update_focus(2, "tab", "player", [], playing=True)
    pipeline.process_next_pending()
    ctx.vision.yield_to_playback()
    pipeline.update_focus(2, "tab", "player", [], playing=False)
    pipeline.yield_to_playback()
    assert seen == ["now", "next", "player"]
    assert waits == [0.25]


def test_late_focus_cannot_undo_a_newer_view_or_exit(tmp_path, first_run_app):
    """Desktop/mobile requests can finish out of order during navigation."""
    from test_multi_user_rbac import _seed_two_libraries

    app = first_run_app
    pipeline = app.state.ctx.ingest_pipeline
    account = {"username": "admin", "password": secrets.token_urlsafe(18)}
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/setup", json=account).is_success

        def login(profile):
            auth = client.post("/api/v1/auth/login", json=profile).json()
            return {"Authorization": "Bearer " + auth["bearer_token"]}

        admin = login(account)
        catalog = _seed_two_libraries(tmp_path, client, admin)
        viewer = {"username": "viewer", "password": secrets.token_urlsafe(18)}
        assert client.post("/api/v1/users", headers=admin, json={
            **viewer, "role": "viewer", "allowed_library_ids": [catalog["lib_alpha_id"]],
        }).is_success
        limited = login(viewer)
        alpha, beta = catalog["alpha_item_id"], catalog["beta_item_id"]
        endpoint = "/api/v1/experience/focus"

        def post(headers, sequence=None, window="same", **state):
            data = {"view_id": window, **state}
            if sequence is not None:
                data["sequence"] = sequence
            resp = client.post(endpoint, headers=headers, json=data)
            assert resp.json() == {"ok": True}

        post(limited, 1, visible_ids=[alpha, beta], nearby_ids=[beta])
        post(admin, 2, active_id=beta, playing=True)
        post(admin, 1, visible_ids=[alpha])  # previous screen catches up
        post(admin, visible_ids=[alpha])  # mixed client must not overwrite an ordered window
        assert pipeline.browse_priority() == (["BETA-002"], ["ALPHA-001"])
        assert pipeline.playback_active()
        post(limited, 2)
        assert pipeline.browse_priority() == (["BETA-002"], [])
        post(admin, 4)
        post(admin, 3, active_id=beta, playing=True)
        post(admin, 4, active_id=alpha)
        assert not pipeline.playback_active()
        assert pipeline.browse_priority() == ([], [])
        post(admin, 6, active_id=alpha)
        post(admin, 5)
        assert pipeline.browse_priority() == (["ALPHA-001"], [])
        post(admin, window="older-client", visible_ids=[beta])
        assert pipeline.browse_priority() == (["ALPHA-001"], ["BETA-002"])
        post(admin, window="older-client")
        assert pipeline.browse_priority() == (["ALPHA-001"], [])


def test_two_screens_share_first_stage_before_anyone_gets_the_second(tmp_path, monkeypatch):
    """A newer user's viewport should not wait for another entire 48-card viewport."""
    pipe = create_app(_make_settings(tmp_path)).state.ctx.ingest_pipeline
    first = [f"OLD-{n}" for n in range(48)]
    second = [f"NEW-{n}" for n in range(48)]
    keys = ["ordinary", "near", *first, *second, "detail"]
    pipe.enqueue_from_scan({"new_entries": [{"canonical_key": k} for k in keys]}, start_async=False)
    calls = []

    def finish_one(key, **_):
        calls.append(key)
        with pipe.db.user_db() as conn:
            conn.execute("UPDATE ingest_pipeline_jobs SET state='done' WHERE canonical_key=?", (key,))

    monkeypatch.setattr(pipe, "process_job", finish_one)
    pipe.update_focus(1, "browse", "", first, ["near"])
    pipe.update_focus(2, "browse", "", second)
    pipe.update_focus(1, "detail", "detail", [])
    for _ in range(5):
        assert pipe.process_next_pending()
    assert calls[0] == "detail"
    assert set(calls[1:3]) == {"OLD-0", "NEW-0"}
    assert calls[4] == "ordinary"
    assert "near" not in calls
    pipe.update_focus(2, "browse", "", [])
    assert pipe.process_next_pending()
    assert calls[-1].startswith("OLD-")


def test_first_poster_uses_bounded_worker_pools(monkeypatch, tmp_path):
    import subprocess

    from server.media import ffmpeg_guard, fingerprint

    def inspect(command, **options):
        args = ffmpeg_guard.inject_ffmpeg_threads(command, threads=1)
        assert args.index("-threads") < args.index("-i") < args.index("-threads:v")
        assert args[args.index("-threads:v") + 1] == args[args.index("-filter_threads") + 1] == "1"
        assert options["mode"] == "snap" and options["movable_input"] == str(src)
        assert args[args.index("-quality") + 1] == "82"
        assert args[args.index("-vf") + 1] == "scale='min(960,iw)':-2"
        return subprocess.CompletedProcess(command, 0)

    src = tmp_path / "sample.mp4"
    monkeypatch.setattr(ffmpeg_guard, "run_ffmpeg_guarded", inspect)
    assert fingerprint._capture_local_frame("ffmpeg", src, tmp_path / "poster.webp", 1,
                                            width=960, quality=82, timeout=5)


def test_sequence_clear_tombstones_are_bounded_and_expire(tmp_path, monkeypatch):
    import time
    pipeline = create_app(_make_settings(tmp_path)).state.ctx.ingest_pipeline
    pipeline.update_focus(1, "playing", "active", [], playing=True, sequence=2)
    for n in range(160):
        pipeline.update_focus(2, f"closed-{n}", "", [], sequence=8)
    assert len(pipeline._focus_order) <= 128
    pipeline.update_focus(1, "playing", "", [], sequence=1)
    assert pipeline.playback_active()
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + 31)
    assert pipeline.browse_priority() == ([], [])
    pipeline.update_focus(1, "playing", "active", [], playing=True, sequence=2)
    assert not pipeline.playback_active()
    monkeypatch.setattr(time, "monotonic", lambda: now + 61)
    assert pipeline.browse_priority() == ([], []) and not pipeline._focus_order
    pipeline.update_focus(1, "playing", "active", [], sequence=1)
    assert pipeline.browse_priority() == (["active"], [])
