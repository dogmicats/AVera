"""Regression guards for real Web parameters, not just the simple tag alias."""
import json

from server.domains import query_builder
from test_subscription_inventory import api, _catalog, _source


def seed(ctx):
    ids = []
    for i in range(12):
        iid = _catalog(ctx, f"PF-{i:03}")
        _source(ctx, iid, f"PF-{i:03}", library="a" if i < 10 else "b")
        ids.append(iid)
    with ctx.db.catalog_db() as con:
        con.executemany(
            "UPDATE catalog_items SET tags_json=?, poster_path='demo.jpg',series='S' WHERE id=?",
            [(json.dumps(["general", "even" if i % 2 == 0 else "odd"]), iid)
             for i, iid in enumerate(ids)])
        con.execute("INSERT INTO actors(id,canonical_name,updated_at) VALUES (1,'Alice','now')")
        con.executemany("INSERT INTO item_actors(item_id, actor_id) VALUES (?,1)", [(iid,) for iid in ids[::3]])
    return ids


def test_selected_page_only_and_no_signature_reuse(api):
    _, ctx = api
    ids = seed(ctx)
    calls = []
    def sign(iid):
        calls.append(iid)
        return {"thumb_md": "thumb-" + str(iid)}
    def first(scope, group=None):
        return ctx.discovery.list_facets("tag", sign_fn=sign, allowed_library_keys=scope,
                                         group_item_ids=group, limit=1)["items"][0]
    row = first({"a"})
    assert row["count"] == 10 and calls == ids[6:10][::-1]
    assert [x["name"] for x in row["topTags"]] == ["odd", "even"]
    assert [x["id"] for x in row["posterItems"]] == calls
    assert first({"a"}, set(ids[:4]))["count"] == 4
    assert first({"b"})["count"] == 2
    calls.clear()
    assert first({"a"}) == row and len(calls) == 4
    with ctx.db.catalog_db() as con:
        con.execute("UPDATE catalog_items SET tags_json='[]' WHERE id=?", (ids[9],))
    assert first({"a"})["count"] == 9


def test_facet_and_actor_pages_match_full_reader_with_user_edits(api, monkeypatch):
    _, ctx = api
    seed(ctx)
    with ctx.db.user_db() as con:
        con.executemany("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) VALUES(1,?,?,'now')",
                        [("PF-001", '{"tags":["even"]}'), ("PF-000", '{"tags":["other"]}'),
                         ("PF-002", '{"series":"Edited"}')])
    qb = ctx.query_builder
    full = qb._catalog_snapshot(allowed={"a"}, owner=1)
    calls = []
    original = query_builder._cast_and_tags
    def meter(row, *args):
        calls.append(row["id"])
        return original(row, *args)
    monkeypatch.setattr(query_builder, "_cast_and_tags", meter)
    for params in (dict(facet_kind="tag", facet_name="even"),
                   dict(facet_kind="series", facet_name="S"),
                   dict(facet_kind="series", facet_name="Edited"),
                   dict(actor_id="1"), dict(actor_id="1", facet_kind="tag", facet_name="odd"),
                   dict(facet_kind="tag", facet_name="missing"), dict(actor_id="1,2")):
        for offset in (0, 2):
            query = dict(params, limit=2, offset=offset, sort="recent")
            expected = qb._query_items_uncached(query, allowed_library_keys={"a"}, snapshot=full)
            calls.clear()
            actual = qb.query_items(query, allowed_library_keys={"a"})
            assert actual == expected, params
            assert len(calls) == len(actual["items"]) <= 2
