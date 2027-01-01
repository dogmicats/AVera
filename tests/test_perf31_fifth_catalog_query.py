"""Fifth pass. Exercise the actual Web actor query and expired browse result."""
from test_perf31_catalog import api, seed
from test_work_library import feed, full, second


def test_actor_search_preserves_aliases_edits_coactors_and_private_candidates(api, monkeypatch):
    client, ctx = api
    other = second(client)
    ids = seed(ctx)
    feed(client, [{**full("SECRET-112"), "actors": ["Alice"]}])
    with ctx.db.catalog_db() as conn:
        conn.execute("""UPDATE actors SET aliases_json='["Wonderland"]' WHERE id=1""")
        conn.execute("INSERT INTO actors(id,canonical_name,updated_at) VALUES (2,'Bob','now')")
        conn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES (?,2)", (ids[3],))
        conn.execute("INSERT INTO smart_groups(id,group_key,name,created_at,updated_at,visibility_mode) "
                     "VALUES(1,'private','private','now','now','private')")
        conn.execute("INSERT INTO group_members(group_id,item_id) VALUES(1,?)", (ids[0],))
    with ctx.db.user_db() as conn:
        conn.execute("""INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at)
                        VALUES(1,'PF-003','{"title":"private-edit"}','now')""")
    qb = ctx.query_builder
    captures = []
    original = qb._load_snapshot

    def trace(*args, **kwargs):
        captures.append(kwargs.get("focus"))
        return original(*args, **kwargs)

    monkeypatch.setattr(qb, "_load_snapshot", trace)
    params = dict(limit="36", offset="0", sort_by="release", order="desc")

    def media(headers=None, **query):
        response = client.get("/api/user/actors/1/media", params={**params, **query}, headers=headers or {})
        return response.raise_for_status().json()

    assert media()["total"] == 4
    assert media(q="impossible")["total"] == 0
    assert media(q="private-edit")["total"] == 1
    assert media(q="Wonderland")["total"] == 4
    assert len(captures) == 1 and len(captures[0]) == 5
    assert media(q="Wonderland", co_actor_id=2)["total"] == 1
    assert media(q="SECRET", headers=other)["total"] == 0
    assert media(q="private-edit", headers=other)["total"] == 0
    for uid, scope in ((1, {"a"}), (1, {"b"}), (1, None), (2, None), (1, set())):
        base = qb._catalog_snapshot(owner=uid, allowed=scope)
        args = dict(user_id=uid, allowed_library_keys=scope)
        captures.clear()
        for filters in (dict(q="Wonderland"), dict(q="Bob SECRET", qmode="or"),
                        dict(q="private-edit", actor_id="1,2"), dict(q="PF", marks="4K"),
                        dict(q="missing"), dict(q="Alice", stock="missing")):
            query = {**params, "actor_id": "1", **filters}
            expected = qb._query_items_uncached(query, snapshot=base, **args)
            assert qb.query_items(query, **args) == expected
        assert all(ids is not None and len(ids) <= 5 for ids in captures)
    with ctx.db.catalog_db() as conn:
        conn.execute("DELETE FROM item_actors WHERE actor_id=1 AND item_id=?", (ids[3],))
    assert media(q="private-edit")["total"] == 0
    assert media(q="Wonderland")["total"] == 3


def test_browse_reuses_only_cast_across_result_misses_and_respects_edits(api, monkeypatch):
    client, ctx = api
    second(client)
    ids = seed(ctx)
    qb = ctx.query_builder
    original = qb._read_card_cast
    lookups = []

    def read(conn):
        cast = original(conn)
        lookups.append(set(cast[1]))
        return cast

    monkeypatch.setattr(qb, "_read_card_cast", read)
    params = dict(stock="owned", sort="recent", order="desc", series_collapse="1", limit="48", offset="0")

    def browse():
        return client.get("/api/user/browse", params=params).raise_for_status().json()

    assert browse()["total"] == 12
    qb._results.clear()
    assert browse()["total"] == 12
    assert lookups == [{"Alice"}]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE actors SET canonical_name='New Alice' WHERE id=1")
        conn.execute("DELETE FROM catalog_sources WHERE item_id=?", (ids[6],))
    assert browse()["total"] == 11
    assert lookups[-1] == {"New Alice"}
    feed(client, [full()])
    assert browse()["total"] == 11
    assert full()["actors"][0] in lookups[-1]
    assert qb.query_items(params, user_id=2)["total"] == 11
    assert lookups[-1] == {"New Alice"}
    assert qb.query_items(params, allowed_library_keys={"b"})["total"] == 2
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET role='viewer',can_edit_meta=0 WHERE id=1")
    assert qb.query_items(params)["total"] == 11
    assert lookups[-1] == {"New Alice"}
    qb.invalidate_catalog()
    assert not qb._card_cast._entries and not qb._actor_snapshots._entries
