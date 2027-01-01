"""Bound only the owner overlay, preserving the exact detail, access and old bookmarks."""
import sqlite3

import pytest

from server.db.personal_catalog import resolve_id
from test_subscription_inventory import _catalog, _source, api
from test_work_library import feed, full, second


def test_item_filter_shared_private_and_old_bookmarks(api, monkeypatch):
    client, ctx = api
    other = second(client)
    feed(client, [full("PIER-120"), full("PIER-121"), full("PIER-122")])
    with ctx.db.user_db() as conn:
        old = dict(conn.execute("SELECT canonical_key,id FROM personal_works WHERE user_id=1"))
    merged = _catalog(ctx, "PIER-120")
    _source(ctx, merged, "PIER-120")
    unrelated = _catalog(ctx, "SHORE-100")
    private = old["PIER-121"]
    wanted = (old["PIER-120"], private, private)
    with ctx.db.catalog_for_user(1, item_ids=wanted) as conn:
        assert resolve_id(conn, 1, old["PIER-120"]) == merged
        assert {r[0] for r in conn.execute("SELECT id FROM catalog_items")} == {merged, private}
        assert {r[0] for r in conn.execute("SELECT item_id FROM work_provenance")} == {merged, private}
        assert {r[0] for r in conn.execute("SELECT item_id FROM item_actors")} == {merged, private}
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM main.catalog_items")
    with ctx.db.catalog_for_user(1, item_ids=[]) as conn:
        assert conn.execute("SELECT 1 FROM catalog_items").fetchone() is None
    with pytest.raises(ValueError), ctx.db.catalog_for_user(1, item_ids=["0) OR 1"]):
        pytest.fail("non-integer entered a view")

    def detail(iid, **kwargs):
        response = client.get(f"/api/user/item/{iid}", **kwargs)
        assert response.is_success, response.text
        return response.json()

    ids = (merged, old["PIER-120"], private, unrelated)
    optimized = [detail(i) for i in ids]
    unbounded = ctx.db.catalog_for_user
    with monkeypatch.context() as patch:
        patch.setattr(ctx.db, "catalog_for_user", lambda uid, **kwargs: unbounded(uid))
        assert [detail(i) for i in ids] == optimized
    assert optimized[0] == optimized[1] and optimized[1]["id"] == merged
    assert optimized[2]["actor_details"][0]["name"] == full()["actors"][0]
    assert client.get(f"/api/user/item/{private}", headers=other).status_code == 404
    assert client.get(f"/api/user/item/{old['PIER-120']}", headers=other).status_code == 404
    assert detail(merged, headers=other)["actor_details"] == []
    assert detail(merged, headers=other)["plot"] == ""
    with ctx.db.catalog_db() as conn:
        conn.execute("""UPDATE catalog_items SET locked_fields_json='["actors","plot"]' WHERE id=?""", (merged,))
    locked = detail(old["PIER-120"])
    assert locked["actor_details"] == [] and locked["plot"] == ""


def test_legacy_item_fallback_exact_collision_and_retirement(api):
    client, ctx = api
    feed(client, [full()])
    first = _catalog(ctx, "SHORE-101")
    second_id = _catalog(ctx, "SHORE-102")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET legacy_metadata_id=? WHERE id=?", (first, second_id))
        conn.execute("UPDATE catalog_items SET legacy_metadata_id=9999 WHERE id=?", (first,))
    assert client.get(f"/api/item/{first}").json()["id"] == first
    assert client.get("/api/user/item/9999").json()["id"] == first
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO retired_catalog_ids(id) VALUES(9999)")
    assert client.get("/api/user/item/9999").status_code == 404
