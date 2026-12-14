"""Same spelling must not mix public genres with an account's own annotations."""
import json
import secrets
import sqlite3
from contextlib import closing

from server.providers.base import upsert_catalog_item
from test_subscription_inventory import _login, _source, api


def test_personal_label_click_uses_only_own_membership_and_invalidates_cached_results(api):
    client, ctx = api
    with ctx.db.catalog_db() as conn:
        shared = upsert_catalog_item(conn, canonical_key="TEST-1", number="TEST-1", title="one", tags=["再看"])
        mine = upsert_catalog_item(conn, canonical_key="TEST-2", number="TEST-2", title="two", tags=["故事"])
    _source(ctx, shared, "test1")
    _source(ctx, mine, "test2")
    link = f"/api/v1/memories/{mine}/tags"
    facets = "/api/user/facets"
    own = f"{facets}/user_tag"
    browse = "/api/user/browse"
    assert client.get(own).json()["items"] == []
    assert client.get(link).json() == {"items": [], "common": []}
    assert client.post(link, json={"name": "  ", "present": True}).status_code == 400
    for _ in range(2):
        res = client.post(link, json={"name": " 再看 ", "present": True})
        assert "no-store" in res.headers["cache-control"]
        assert len(res.json()["items"]) == 1
    row = client.get(own).json()["items"][0]
    pub = next(v for v in client.get(f"{facets}/tag").json()["items"] if v["name"] == "再看")
    assert pub["count"] == row["count"] == 1 and pub["id"] != row["id"]
    assert [v["id"] for v in client.get(f"{own}/{row['id']}/media").json()["items"]] == [mine]
    assert [v["id"] for v in client.get(f"{facets}/tag/{pub['id']}/media").json()["items"]] == [shared]
    assert client.get(f"/api/user/item/{mine}/facets").json()["user_tags"][0]["name"] == "再看"
    assert client.get(f"/api/v1/memories/{shared}/tags").json()["common"] == ["再看"]
    assert client.get(f"/api/user/item/{mine}").json()["tags"] == ["故事"]
    params = {"facet_kind": "user_tag_id", "facet_name": row["id"]}
    assert [v["id"] for v in client.get(browse, params=params).json()["items"]] == [mine]
    assert client.get(browse, params={"facet_kind": "user_tag", "facet_name": "不存在"}).json()["total"] == 0
    other = {"username": "other", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**other, "role": "viewer"}).is_success
    headers = _login(client, other)
    assert client.get(link, headers=headers).json() == {"items": [], "common": []}
    assert client.get(own, headers=headers).json()["total"] == 0
    assert client.get(f"/api/user/item/{mine}/facets", headers=headers).json()["user_tags"] == []
    assert client.get(browse, params=params, headers=headers).json()["total"] == 0
    assert client.post(link, json={"name": "再看", "present": False}).is_success
    assert client.get(browse, params=params).json()["total"] == 0
    assert client.get(own).json()["total"] == 0
    assert client.get(f"{facets}/tag/{pub['id']}/media").json()["total"] == 1


def test_reimport_private_tags_without_recreating_removed_links(api, tmp_path):
    client, ctx = api
    legacy = tmp_path / "old.db"
    with closing(sqlite3.connect(legacy)) as conn:
        conn.executescript("""
            CREATE TABLE metadata(id INTEGER PRIMARY KEY,number TEXT,title TEXT,tags TEXT);
            CREATE TABLE user_tags(id INTEGER PRIMARY KEY,name TEXT);
            CREATE TABLE metadata_user_tags(metadata_id INTEGER,user_tag_id INTEGER);
            INSERT INTO metadata VALUES(19,'DEMO-019','nineteen','[]'),(20,'DEMO-020','twenty','["好片"]');
            INSERT INTO user_tags VALUES(1,'好片');
            INSERT INTO metadata_user_tags VALUES(19,1),(20,1);
        """)
    with ctx.db.catalog_db() as conn:
        upsert_catalog_item(conn, canonical_key="DEMO-019", number="DEMO-019", title="nineteen",
                            tags=["好片"], legacy_metadata_id=19)
    res = ctx.legacy_provider.import_catalog(legacy, user_id=1)
    assert res["personal_tags_imported"] == 2
    with ctx.db.catalog_db() as conn:
        rows = conn.execute("SELECT id,tags_json FROM catalog_items ORDER BY legacy_metadata_id").fetchall()
        assert [json.loads(row[1]) for row in rows] == [[], ["好片"]]
    link = f"/api/v1/memories/{rows[0][0]}/tags"
    assert client.post(link, json={"name": "好片", "present": False}).is_success
    assert ctx.legacy_provider.import_catalog(legacy)["personal_tags_imported"] == 0
    assert not client.get(link).json()["items"]
    assert client.get("/api/user/facets/user_tag").json()["items"][0]["count"] == 1
    assert ctx.legacy_provider.import_catalog(legacy, user_id=2)["personal_tags_imported"] == 2
    assert ctx.discovery.list_facets("user_tag", user_id=2)["items"][0]["count"] == 2
    assert ctx.discovery.list_facets("user_tag", user_id=1, allowed_library_keys=set())["total"] == 0
