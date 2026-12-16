"""Removal is scoped to the selected source-less catalog row, never a file operation."""
import secrets

import pytest

from test_catalog_origin import _imported
from test_subscription_inventory import _catalog, _source, _login, api


def _payload(client, iid):
    doc = client.get(f"/api/user/item/{iid}").json()
    return {"revision": doc["removal_revision"], "confirm": True}


def _path(iid):
    return f"/api/v1/catalog/{iid}/remove-metadata"


def _count(ctx, sql):
    with ctx.db.catalog_db() as conn:
        return conn.execute(sql).fetchone()[0]


def test_admin_removes_only_orphan_and_can_restore_exactly_once(api):
    client, ctx = api
    iid = _imported(ctx)
    other = _catalog(ctx, "FIELD-52")
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET legacy_metadata_id=? WHERE id=?", (iid, other))
        c.execute("INSERT INTO actors(canonical_name,updated_at) VALUES ('云朵','2026')")
        c.execute("INSERT INTO item_actors SELECT ?,id FROM actors WHERE canonical_name='云朵'", (iid,))
        c.execute("INSERT INTO smart_groups(group_key,name,item_count,created_at,updated_at) "
                  "VALUES ('my-row','分组',1,'2026','2026')")
        c.execute("INSERT INTO group_members SELECT id,?,'pinned' FROM smart_groups WHERE group_key='my-row'", (iid,))
    with ctx.db.user_db() as u:
        u.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'FIELD-51','2026')")
    payload = _payload(client, iid)
    assert client.post(_path(iid), json={**payload, "confirm": False}).status_code in (400, 409, 422)
    assert client.post(_path(iid), json={"confirm": True}).status_code == 422
    assert client.get("/api/user/browse?stock=missing").json()["total"] == 2
    response = client.post(_path(iid), json=payload)
    assert response.status_code == 200, response.text
    assert client.get("/api/user/browse?stock=missing").json()["total"] == 1
    assert client.get(f"/api/user/item/{iid}").status_code == 404
    assert client.get(f"/api/user/item/{other}").json()["canonical_key"] == "FIELD-52"
    assert client.get("/api/user/item/97").status_code == 404
    from server.compat.m35_compat import resolve_ck_by_id
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as gone:
        resolve_ck_by_id(ctx, iid)
    assert gone.value.status_code == 404
    assert client.post(_path(iid), json=payload).status_code == 404
    assert _count(ctx, "SELECT COUNT(*) FROM catalog_fts WHERE canonical_key='FIELD-51'") == 0
    assert _count(ctx, "SELECT COUNT(*) FROM scrape_raw_cache WHERE canonical_key='FIELD-51'") == 0
    assert _count(ctx, "SELECT item_count FROM smart_groups WHERE group_key='my-row'") == 0
    with ctx.db.user_db() as u:
        assert u.execute("SELECT COUNT(*) FROM favorites WHERE canonical_key='FIELD-51'").fetchone()[0] == 1
    undo = {"undo_key": response.json()["undo_key"]}
    url = _path(iid) + "/undo"
    assert client.post(_path(other) + "/undo", json=undo).status_code in (404, 409)
    assert client.post(url, json=undo).status_code == 200
    assert client.post(url, json=undo).status_code in (404, 409)
    assert client.get(f"/api/user/item/{iid}").json()["metadata_origin"]["title_source"] == "JavDB"
    assert _count(ctx, "SELECT COUNT(*) FROM catalog_fts WHERE canonical_key='FIELD-51'") == 1
    assert _count(ctx, "SELECT COUNT(*) FROM item_actors") == 1
    assert _count(ctx, "SELECT item_count FROM smart_groups WHERE group_key='my-row'") == 1
    assert not _count(ctx, "SELECT COUNT(*) FROM pragma_foreign_key_check")


@pytest.mark.parametrize("change", ["offline", "online", "placeholder", "title"])
def test_arrival_rename_or_even_a_placeholder_prevents_deletion(api, change):
    client, ctx = api
    iid = _imported(ctx)
    payload = _payload(client, iid)
    if change == "title":
        with ctx.db.catalog_db() as c:
            c.execute("UPDATE catalog_items SET title='改名' WHERE id=?", (iid,))
    else:
        _source(ctx, iid, "late", online=change != "offline")
        if change == "placeholder":
            with ctx.db.catalog_db() as c:
                c.execute("UPDATE catalog_sources SET is_strm=1,stream_ref=''")
        assert "removal_revision" not in client.get(f"/api/user/item/{iid}").json()
    assert client.post(_path(iid), json=payload).status_code == 409
    assert _count(ctx, "SELECT COUNT(*) FROM catalog_items") == 1
    assert _count(ctx, "SELECT COUNT(*) FROM catalog_sources") == int(change != "title")
    assert _count(ctx, "SELECT COUNT(*) FROM scrape_raw_cache") == 1


def test_unprivileged_user_and_wrong_item_cannot_mutate_or_undo(api):
    client, ctx = api
    iid = _imported(ctx)
    other = _catalog(ctx, "FIELD-22")
    credentials = {"username": "viewer", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json=credentials).is_success
    viewer = _login(client, credentials)
    payload = _payload(client, iid)
    assert "removal_revision" not in client.get(f"/api/user/item/{iid}", headers=viewer).json()
    assert client.post(_path(iid), json=payload, headers=viewer).status_code == 403
    assert client.post(_path(other), json=payload).status_code == 409
    assert client.post(_path(97), json=payload).status_code == 404
    reply = client.post(_path(iid), json=payload).json()
    url = _path(iid) + "/undo"
    undo = {"undo_key": reply["undo_key"]}
    assert client.post(url, json=undo, headers=viewer).status_code == 403
    fresh = _catalog(ctx, "FIELD-51")
    _source(ctx, fresh, "arrived")
    assert client.post(url, json=undo).status_code == 409
    assert _count(ctx, "SELECT COUNT(*) FROM catalog_items") == 2
    assert _count(ctx, "SELECT COUNT(*) FROM catalog_sources") == 1
