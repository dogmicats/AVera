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


def test_only_new_opted_in_physical_library_scans(tmp_path):
    app = create_app(_make_settings(tmp_path))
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


def test_cached_novel_independent_of_generation(tmp_path):
    app = create_app(_make_settings(tmp_path))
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
