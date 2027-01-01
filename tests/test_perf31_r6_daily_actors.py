"""Ordered daily facts, actor counts and home hero under scoped access."""
from contextlib import contextmanager

from server.ai import daily_curator, search_and_curate
from server.domains import discovery
from test_perf31_catalog import api, seed
from test_subscription_inventory import _source
from test_work_library import feed, full, second


def test_rankings_and_actor_counts_match_scalar_reader(api, monkeypatch):
    client, ctx = api
    second(client)
    feed(client, [full("PF-003"), full("PRIVATE-023")])
    ids = seed(ctx)
    _source(ctx, ids[3], "extra", library="b", tags=["4K"], online=False)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET title=?, tags_json='broken' WHERE id=?",
                     ('字段 "引号" \\ \n🧪' * 1024, ids[-1]))
        conn.execute("UPDATE actors SET birthday='1999-01-01',aliases_json='[\"Test\"]'")
        conn.execute("UPDATE catalog_sources SET version_tags_json='broken' WHERE item_id=?", (ids[-2],))
        conn.execute("UPDATE catalog_items SET content_type='anime' WHERE id=?", (ids[3],))
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'PF-003','now')")
        conn.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES('PF-003','test','now')")
        conn.executemany("INSERT INTO media_chapters(canonical_key,chapters_json,updated_at) VALUES(?,?,'now')",
                         [("PF-003", "[{},{}]"), ("PF-004", "invalid"), ("PF-005", '{"key":1}')])
    svc = ctx.search_curate

    def read():
        for field in ("catalog", "chapter", "snapshot", "source", "personal"):
            getattr(svc, "_daily_" + field + "_cache").clear()
        svc._daily_cache.clear()
        ctx.discovery.invalidate_actors_cache()
        options = dict(user_id=1, date_iso="2026-01-01", allowed_library_keys={"a", "b"})
        return (
            svc._daily_snapshot(1), svc._daily_snapshot(2),
            [svc._daily_source_facts(scope) for scope in (None, {"a"}, {"b"}, {"a", "b"}, set())],
            svc.build_daily_recommendations(**options), svc.build_daily_decks(**options),
            ctx.discovery.list_actors(),
        )

    actual = read()
    assert actual[0][1] == {"PF-003": 2, "PF-005": 1}
    assert actual[0][2] and not actual[1][2]
    assert [r["id"] for r in actual[0][0]] == ids[::-1]
    assert actual[3] and actual[-1]["total"]

    def scalar(conn, sql, args=(), *, columns):
        return map(tuple, conn.execute(sql, args))

    for module in (search_and_curate, daily_curator, discovery):
        monkeypatch.setattr(module, "packed_rows", scalar)
    assert read() == actual


def test_actor_distinct_per_type_and_hero_scope_after_sampling(api, monkeypatch):
    client, ctx = api
    ids = seed(ctx)
    _source(ctx, ids[3], "duplicate", library="b")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET content_type='anime' WHERE id=?", (ids[3],))
    actors = ctx.discovery.list_actors
    assert actors(allowed_library_keys={"a", "b"})["items"][0]["count"] == 4
    assert actors(allowed_library_keys={"b"})["items"][0]["count"] == 1
    assert actors(group_item_ids=set(ids[1:7]))["items"][0]["count"] == 2
    assert actors(group_item_ids=set(ids[1:7]), allowed_library_keys={"b"},
                  content_type="anime")["items"][0]["count"] == 1
    assert not actors(group_item_ids=set(), allowed_library_keys={"a"})["items"]
    assert client.get("/api/user/actors").raise_for_status().json()["total"] == 1
    original = ctx.db.catalog_db
    queries = []

    @contextmanager
    def traced():
        with original() as conn:
            conn.set_trace_callback(queries.append)
            yield conn

    monkeypatch.setattr(ctx.db, "catalog_db", traced)
    pool = ctx.discovery.build_hero_free_pool
    assert {row["id"] for row in pool({}, allowed_library_keys={"b"})} == {ids[3], *ids[10:]}
    assert {row["id"] for row in pool({"plib": "a"}, allowed_library_keys={"b"})} == {ids[3]}
    assert pool({}, allowed_library_keys=set()) == []
    assert sum(sql.startswith("SELECT item_id,library_key FROM catalog_sources WHERE item_id IN")
               for sql in queries) == 2
