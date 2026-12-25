"""Library boundaries for radar and download selection regressions."""
import json

import httpx
import pytest

from test_subscription_inventory import api, _catalog, _source, _login, _item
from test_download_selection import scoped, grant, selection, submit


@pytest.fixture
def radar_data(api, monkeypatch):
    c, ctx = api
    with ctx.db.catalog_db() as db:
        for key in ("lib_pub", "lib_priv"):
            db.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) VALUES(?,?, 'local','/sample','{}','','')", (key, key))
        pub_id = db.execute("SELECT id FROM libraries WHERE library_key='lib_pub'").fetchone()[0]
        ids = {}
        for name in ("Public Actor", "Private Actor"):
            ids[name] = db.execute("INSERT INTO actors(canonical_name,aliases_json,avatar_path,updated_at) VALUES(?,?,?, '')", (name, json.dumps([name + " Alias"]), "/" + name + ".jpg")).lastrowid
    for name, lib in (("Public Actor", "lib_pub"), ("Private Actor", "lib_priv")):
        item = _catalog(ctx, name.replace(" ", "-"))
        _source(ctx, item, name, library=lib)
        with ctx.db.catalog_db() as db:
            db.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (item, ids[name]))
    creds = {"username":"viewer_pub", "password":"Password123!", "role":"viewer", "allowed_library_ids":[pub_id], "can_edit_meta":False, "can_download":False}
    response = c.post("/api/v1/users", json=creds)
    assert response.is_success, response.text
    uid = response.json()["user"]["id"]
    headers = _login(c, creds)
    return c, ctx, ids, uid, headers


def test_radar_actor_follow_and_feed_scope(radar_data, monkeypatch):
    c, ctx, ids, uid, h = radar_data
    monkeypatch.setattr(ctx.search_curate, "start_radar_sync_bg", lambda *a, **kw: {"ok": True})
    public, private = ids["Public Actor"], ids["Private Actor"]
    assert c.post("/api/user/radar/follow", json={"actor_id":private}, headers=h).status_code == 404
    assert c.get(f"/api/user/radar/actor/{private}", headers=h).status_code == 404
    assert c.get(f"/api/user/radar/actor/{public}", headers=h).status_code == 200
    follow = c.post("/api/user/radar/follow", json={"actor_id":public}, headers=h)
    assert follow.json()["actor_id"] == public
    follow = c.post("/api/user/radar/follow", json={"actor_key":"Private Actor"}, headers=h)
    assert follow.json()["actor_id"] == 0
    created = ctx.search_curate.ingest_radar_candidate("Private Actor", "RADAR-123", "Example", user_id=uid)
    assert created["ok"]
    feed = c.get("/api/user/radar", headers=h).json()
    follows = {x["name"]: x for x in feed["follows"]}
    assert follows["Public Actor"]["actor_id"] == public
    assert follows["Private Actor"]["actor_id"] == 0 and follows["Private Actor"]["avatar"] == ""
    item = next(x for x in feed["regular_items"] if x["actor_key"] == "Private Actor")
    assert item["actor_id"] == 0
    assert c.post("/api/user/radar/follow", json={"actor_id":private, "action":"remove"}).json()["actor_id"] == private


def test_sync_scope_and_intake_resolution(radar_data, monkeypatch):
    c, ctx, ids, uid, h = radar_data
    service = ctx.search_curate
    assert service._actor_id("Private Actor", allowed_library_keys={"lib_pub"}) == 0
    assert service._catalog_actor_names("Private Actor", allowed_library_keys={"lib_pub"}) == (0, ["Private Actor"])
    missing = service.start_radar_sync_bg(actor_id=99999999, user_id=uid)
    assert service.start_radar_sync_bg(actor_id=ids["Private Actor"], user_id=uid) == missing
    assert service.start_radar_sync_bg(actor_id=ids["Public Actor"], user_id=uid) != missing
    calls = []
    monkeypatch.setattr(service, "start_radar_sync_bg", lambda **kw: calls.append(kw) or {"ok":True})
    for name in ("Public Actor", "Private Actor"):
        assert c.post("/api/v1/pool/intake/sync", json={"actor_name":name}, headers=h).is_success
    assert calls[0]["actor_id"] == ids["Public Actor"]
    assert calls[1]["actor_id"] is None


def test_alias_scope_permissions_and_subscription(radar_data, monkeypatch):
    c, ctx, ids, uid, h = radar_data
    service = ctx.search_curate
    lookup = service.lookup_avwiki_aliases
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="<article>Private Actor (alias: Remote)</article>"))
    monkeypatch.setattr(service, "lookup_avwiki_aliases", lambda *a, **kw: lookup(*a, **kw, transport=transport))
    endpoint = "/api/v1/radar/avwiki-aliases"
    with ctx.db.catalog_db() as db:
        before = [tuple(r) for r in db.execute("SELECT * FROM actors ORDER BY id")]
        public_aliases_before = db.execute("SELECT aliases_json FROM actors WHERE id=?", (ids["Public Actor"],)).fetchone()[0]
    assert c.post(endpoint, json={"actor_name":"Private Actor", "persist":True}, headers=h).status_code == 403
    assert c.post(endpoint, json={"actor_name":"Public Actor", "persist":1}, headers=h).status_code == 403
    private = c.post(endpoint, json={"actor_name":"Private Actor"}, headers=h)
    assert private.is_success and "Private Actor Alias" not in private.json()["aliases"]
    public = c.post(endpoint, json={"actor_name":"Public Actor"}, headers=h)
    assert "Public Actor Alias" in public.json()["aliases"]
    admin = c.post(endpoint, json={"actor_name":"Private Actor", "persist":False})
    assert "Private Actor Alias" in admin.json()["aliases"]
    service._persist_actor_aliases("Private Actor", ["Forbidden Alias"], allowed_library_keys={"lib_pub"})
    sub = service.upsert_radar_subscription(kind="actor", target_value="Private Actor", user_id=uid, defer_aliases=True)
    assert "Private Actor Alias" not in sub["subscription"]["aliases"]
    service.refresh_subscription_aliases(sub["subscription"])
    assert "Private Actor Alias" not in service.list_radar_subscriptions(user_id=uid)["items"][0]["aliases"]
    public_transport = httpx.MockTransport(
        lambda request: httpx.Response(200, text="<article>Public Actor (別名: RemotePublicAlias)</article>")
    )
    monkeypatch.setattr(service, "lookup_avwiki_aliases", lambda *a, **kw: lookup(*a, **kw, transport=public_transport))
    public_sub = service.upsert_radar_subscription(kind="actor", target_value="Public Actor", user_id=uid, defer_aliases=True)
    service.refresh_subscription_aliases(public_sub["subscription"])
    with ctx.db.user_db() as db:
        personal = db.execute("SELECT aliases_json FROM radar_subscriptions WHERE user_id=? AND target_value=?", (uid, "Public Actor")).fetchone()
    assert "RemotePublicAlias" in json.loads(personal["aliases_json"])
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT aliases_json FROM actors WHERE id=?", (ids["Public Actor"],)).fetchone()[0] == public_aliases_before
    immediate = service.upsert_radar_subscription(kind="actor", target_value="Public Actor", user_id=uid, defer_aliases=False)
    assert "RemotePublicAlias" in immediate["subscription"]["aliases"]
    with ctx.db.catalog_db() as db:
        after = [tuple(r) for r in db.execute("SELECT * FROM actors ORDER BY id")]
    assert before == after


def test_download_pagination_and_persistent_dedup(scoped):
    c, ctx, receiver, iid = scoped
    assert c.get("/api/v1/downloads?tab=active&offset=0&limit=1").status_code == 200
    assert c.get("/api/v1/downloads?tab=active&offset=0&limit=0").status_code == 422
    grant(ctx)
    body = selection(c, iid)
    first = submit(c, body)
    second = submit(c, body)
    assert first.is_success and first.json()["created"]
    assert second.is_success and not second.json()["created"]
    assert first.json()["task"]["task_id"] == second.json()["task"]["task_id"]
    with ctx.db.user_db() as db:
        assert db.execute("SELECT COUNT(*) FROM download_tasks").fetchone()[0] == 1
