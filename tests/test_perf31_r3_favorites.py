"""Favorites must not turn an empty list into a cold catalog aggregation."""
import json

from server.domains.discovery import stable_facet_id
from test_perf31_catalog import seed
from test_subscription_inventory import api, _source
from test_work_library import feed, full


def _favorite(ctx, kind, values):
    with ctx.db.user_db() as conn:
        conn.execute("INSERT OR REPLACE INTO app_settings(key,value_json,updated_at) VALUES(?,?,'now')",
                     (f"facet_favorites:1:{kind}", json.dumps(values)))


def _sign(iid):
    return {"thumb_md": str(iid)}


def test_empty_favorites_skip_catalog_and_virtual_aggregation(api, monkeypatch):
    client, ctx = api

    def unexpected(*args, **kwargs):
        raise AssertionError("Empty favorites touched catalog or artwork")

    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO self_facets VALUES(1,'tag','Not a favorite','now')")
        conn.execute("INSERT INTO actor_favorites VALUES(2,'Other account','now')")
    monkeypatch.setattr(ctx.db, "catalog_for_user", unexpected)
    monkeypatch.setattr(ctx.discovery, "list_virtual_facets", unexpected)
    monkeypatch.setattr("server.domains.discovery.portrait_image_ids", unexpected)
    assert client.get("/api/user/actors?favorite=true&limit=80&has_image=1").json() == {
        "items": [], "total": 0, "offset": 0, "limit": 80,
    }
    for kind in ("tag", "series", "director"):
        result = client.get(f"/api/user/facets/{kind}?favorite=true&limit=500").json()
        assert result == {"kind": kind, "items": [], "total": 0, "limit": 500, "offset": 0,
                          "sort_by": "count", "seed": 0, "includeHidden": False, "hiddenCount": 0, "order": "desc"}


def test_sparse_actor_keys_counts_scope_samples_and_changes(api, monkeypatch):
    client, ctx = api
    ids = seed(ctx)
    _source(ctx, ids[0], "duplicate", library="a")
    feed(client, [full()])
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET poster_path='' WHERE id=?", (ids[3],))
        conn.execute("UPDATE catalog_items SET release_date='2026-01-01' WHERE id=?", (ids[6],))
        conn.execute("UPDATE actors SET avatar_path='photo.jpg'")
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO actor_favorites VALUES(1,?,'now')",
                         [("Alice",), ("1",), ("unknown",), (full()["actors"][0],)])
    def forbidden(*args):
        raise AssertionError("Loaded all actors")
    monkeypatch.setattr(ctx.discovery, "_actor_catalog_base", forbidden)
    listing = ctx.discovery.list_actors
    visible = listing(favorite=True, allowed_library_keys={"a"}, group_item_ids=set(ids[:7]), sign_fn=_sign)
    row, = visible["items"]
    assert row["name"] == "Alice" and row["count"] == 3
    assert [s["id"] for s in row["posters"]] == [ids[6], ids[0]]
    assert listing(favorite=True, allowed_library_keys={"b"})["total"] == 0
    assert listing(favorite=True, group_item_ids=set())["items"] == []
    assert listing(favorite=True, user_id=2)["items"] == []
    assert {v["name"]: v["count"] for v in listing(favorite=True)["items"]} == {
        "Alice": 4, full()["actors"][0]: 1,
    }
    ctx.discovery.set_actor_favorite(1, False)
    assert [r["name"] for r in listing(favorite=True)["items"]] == full()["actors"]


def test_sparse_facets_match_full_scope_hidden_and_virtual(api, monkeypatch):
    client, ctx = api
    ids = seed(ctx)
    feed(client, [full()])
    service = ctx.discovery
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO facet_hidden VALUES(1,'tag',?,'now')", [("odd",), ("stale",)])
        conn.execute("INSERT INTO self_facets VALUES(1,'tag','Virtual','now')")
        conn.execute("""INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at)
                        VALUES(1,'PF-002','{"tags":["Virtual","even","Others"]}','now')""")
    assert service.list_facets("tag", favorite=True)["hiddenCount"] == 1
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET director='　Director　', tags_json='broken' WHERE id=?", (ids[3],))
    _favorite(ctx, "director", ["Director"])
    assert service.list_facets("director", favorite=True)["items"][0]["count"] == 1
    _favorite(ctx, "tag", [str(stable_facet_id("tag", "even")), "Virtual", full()["tags"][0]])
    calls = [
        {}, {"allowed_library_keys": {"a"}}, {"allowed_library_keys": {"b"}},
        {"group_item_ids": set(ids[:5]), "limit": 1}, {"offset": 1, "include_hidden": True},
    ]
    def read():
        return [service.list_facets("tag", favorite=True, sign_fn=_sign, **args) for args in calls]

    optimized = read()
    assert {r["name"] for r in optimized[0]["items"]} == {"even", "Virtual", full()["tags"][0]}
    assert optimized[0]["hiddenCount"] == 1
    assert any(r["name"] == "general" for r in service.list_facets("tag", favorite=False)["items"])
    native, virtual = service._collect_native_facets, service.list_virtual_facets
    with monkeypatch.context() as patch:
        patch.setattr(service, "_collect_native_facets", lambda kind, requested=None, **kw: native(kind, **kw))
        patch.setattr(service, "list_virtual_facets", lambda selected=None, **kw: virtual(**kw))
        assert read() == optimized
    _favorite(ctx, "tag", [])
    assert service.list_facets("tag", favorite=True)["total"] == 0
