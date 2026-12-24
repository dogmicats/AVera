"""Subscription delivery requires a visible source of the requested edition."""

import secrets

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from server.providers.base import upsert_catalog_item, upsert_catalog_source


@pytest.fixture
def api(tmp_path):
    app = create_app(AveraSettings(
        db_dir=tmp_path / "db", assets_dir=tmp_path / "assets", plugins_dir=tmp_path / "plugins",
        signing_secret=secrets.token_hex(32), discovery_enabled=False, sandbox_mode=True,
    ))
    client = TestClient(app)
    credentials = {"username": "admin", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/auth/setup", json=credentials).is_success
    client.headers.update(_login(client, credentials))
    try:
        yield client, app.state.ctx
    finally:
        client.close()


def _login(client, credentials):
    result = client.post("/api/v1/auth/login", json=credentials)
    assert result.is_success
    return {"Authorization": "Bearer " + result.json()["bearer_token"]}


def _catalog(ctx, ck):
    with ctx.db.catalog_db() as conn:
        return upsert_catalog_item(conn, canonical_key=ck, number=ck, title=ck)


def _source(ctx, iid, name, tags=(), online=True, library="sample", sub=False):
    with ctx.db.catalog_db() as conn:
        return upsert_catalog_source(
            conn, item_id=iid, provider="local", library_key=library, file_path=f"/sample/{name}.mp4",
            version_tags=list(tags), is_online=online, has_external_sub=sub,
        )


def _item(client, ck, **options):
    rows = client.get("/api/v1/pool/items", **options).json()["items"]
    return next(row for row in rows if row["canonical_key"] == ck)


def test_metadata_only_radar_check_and_offline_recovery(api):
    client, ctx = api
    ck = "CHECK-919"
    assert client.get("/api/v1/pool/items").json()["items"] == []
    iid = _catalog(ctx, ck)
    assert client.post("/api/v1/radar/candidates", json={
        "actor_key": "Sample", "canonical_key": ck, "title": ck, "runtime_sec": 4000,
    }).is_success

    def status():
        return client.post("/api/v1/catalog/check-batch", json={"numbers": [ck]}).json()["results"][ck]["status"]

    def radar():
        return client.get("/api/v1/radar").json()["regular_items"][0]["owned"]

    assert status() == "missing" and not radar()
    entry = {"items": [{"number": ck, "ingest_note": "这部想看"}]}
    assert client.post("/api/v1/pool/import-batch", json=entry).json()["inserted_new"] == 1
    pid = _item(client, ck)["id"]
    assert client.post(f"/api/v1/pool/items/{pid}/decide", json={"decision": "want"}).is_success
    assert _item(client, ck)["state"] == "wanted"
    assert not _item(client, ck)["owned"]
    _source(ctx, iid, ck)
    for online in (True, False, False, True):
        _source(ctx, iid, ck, online=online)
        item = _item(client, ck)
        assert item["state"] == "fulfilled" and item["owned"] and item["target_met"]
        assert item["is_online"] == item["target_online"] == online
        assert status() == "owned" and radar()
        assert client.post("/api/v1/pool/import-batch", json=entry).json()["skipped_owned"] == 1
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM catalog_comments WHERE canonical_key=?", (ck,)).fetchone()[0] == 0
    comments = ctx.media_exp.list_catalog_comments(ck, user_id=1)
    assert [r["body"] for r in comments] == ["这部想看"]


def test_selected_upgrade_requires_one_matching_source_and_no_duplicate_dispatch(api):
    client, ctx = api
    ck = "CHECK-920"
    iid = _catalog(ctx, ck)
    _source(ctx, iid, "original", ["1080P"])
    pool = ctx.pool
    events = []
    pool.event_emitter = lambda event, data: events.append((event, data["canonical_key"]))
    pool.update_channel_config("quality_upgrade", {"dispatch_mode": "auto_push"})
    target = {"number": ck, "version_tags": ["4K", "中字"], "file_size": 10 * 1024**3}
    result = pool.ingest_items([target, target], source_channel="quality_upgrade")
    assert result["auto_pushed"] == result["upgrade_available"] == 1
    assert _item(client, ck)["state"] == "wanted"
    pool.ingest_items([target], source_channel="quality_upgrade")
    assert events == [("on_wanted", ck)]
    _source(ctx, iid, "subtitled", ["1080P", "中字", "破解"])
    _source(ctx, iid, "high-resolution", ["4K"])
    pool.ingest_items([{"number": ck}], source_channel="quality_upgrade")
    row = _item(client, ck)
    assert row["owned"] and row["is_online"] and not row["target_met"] and row["state"] == "wanted"
    subtitle_source = _source(ctx, iid, "high-resolution", ["4K"], sub=True)
    # Presence alone does not identify the subtitle language.
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET media_info_json=? WHERE id=?", ('{"zh_subtitle":1}', subtitle_source))
    assert pool.reconcile_fulfilled(canonical_key="OTHER-921") == 0
    assert pool.reconcile_fulfilled(canonical_key=ck) == 1
    assert pool.reconcile_fulfilled(canonical_key=ck) == 0
    subtitle_source = _source(ctx, iid, "high-resolution", ["4K"], sub=True, online=False)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET media_info_json=? WHERE id=?", ('{"zh_subtitle":1}', subtitle_source))
    row = _item(client, ck)
    assert row["state"] == "fulfilled" and row["is_online"] and row["target_met"] and not row["target_online"]


def test_restricted_inventory_and_ignore_are_account_scoped(api):
    client, ctx = api
    credentials = {"username": "viewer", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**credentials, "allowed_library_ids": ["sample"]}).is_success
    limited = _login(client, credentials)
    ck = "CHECK-922"
    iid = _catalog(ctx, ck)
    _source(ctx, iid, ck, library="private")
    payload = {"items": [{"number": ck}]}
    assert client.post("/api/v1/pool/import-batch", json=payload).json()["skipped_owned"] == 1
    assert client.post("/api/v1/pool/import-batch", json=payload, headers=limited).json()["inserted_new"] == 1
    row = _item(client, ck, headers=limited)
    assert row["state"] == "new" and not row["owned"]
    path = f"/api/v1/pool/items/{row['id']}/decide"
    assert client.post(path, json={"decision": "want"}).status_code == 400
    assert client.post(path, json={"decision": "want"}, headers=limited).is_success
    assert _item(client, ck, headers=limited)["state"] == "wanted"
    _source(ctx, iid, "public")
    assert _item(client, ck, headers=limited)["state"] == "fulfilled"

    other = "CHECK-923"
    other_payload = {"items": [{"number": other}]}
    client.post("/api/v1/pool/import-batch", json=other_payload)
    pid = _item(client, other)["id"]
    client.post(f"/api/v1/pool/items/{pid}/decide", json={"decision": "tombstone"})
    assert client.get("/api/v1/pool/tombstones", headers=limited).json()["total"] == 0
    assert client.post("/api/v1/pool/import-batch", json=other_payload, headers=limited).json()["inserted_new"] == 1
    client.post(f"/api/v1/pool/tombstones/{other}/restore", headers=limited)
    assert client.post("/api/v1/pool/import-batch", json=other_payload).json()["skipped_tombstone"] == 1


def test_radar_pending_filter_and_defer_survive_refresh(api):
    client, ctx = api
    ck = "CHECK-925"
    payload = {"source_channel": "actor_radar", "items": [{"number": ck, "state": "pending"}]}
    client.post("/api/v1/pool/import-batch", json=payload)
    items = client.get("/api/v1/pool/items?state=new").json()["items"]
    assert [r["canonical_key"] for r in items] == [ck]
    channel = next(c for c in ctx.pool.list_channels()["channels"] if c["channel"] == "actor_radar")
    assert channel["pending_count"] == 1
    pid = items[0]["id"]
    client.post(f"/api/v1/pool/items/{pid}/decide", json={"decision": "defer"})
    client.post("/api/v1/pool/import-batch", json=payload)
    assert _item(client, ck)["state"] == "deferred"
    assert client.get("/api/v1/pool/items?state=new").json()["items"] == []
