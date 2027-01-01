"""Check full home shelf and ranking shortcuts against the existing readers."""
from collections import Counter
import json

from server.ai.daily_curator import build_daily_decks, daily_evidence_scope, daily_plot_map
from test_perf31_catalog import api, seed
from test_work_library import feed, full, second


def test_pinned_recent_hydrates_only_page_and_keeps_scopes(api, monkeypatch):
    client, ctx = api
    second(client)
    feed(client, [full("PF-009"), full("PIER-203")])
    ids = seed(ctx)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET created_at='2019-01-01'")
        conn.execute("DELETE FROM catalog_sources WHERE item_id IN (?,?)", (ids[8], ids[9]))
        conn.executemany("INSERT INTO smart_groups(id,group_key,name,visibility_mode,created_at,updated_at)"
                         " VALUES(?,?,'name',?,'now','now')",
                         [(1, "shelf", "normal"), (2, "hidden", "private")])
        conn.executemany("INSERT INTO group_members(group_id,item_id) VALUES(?,?)",
                         [(1, iid) for iid in ids] + [(2, ids[-1])])
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO personal_hidden_metadata VALUES(1,?,'PF-008','now')", (ids[8],))
        conn.execute("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) "
                     "VALUES(1,'PF-007','{\"tags\":[\"manual\"]}','now')")
        conn.execute("INSERT INTO user_ratings VALUES(1,'PF-007',4,'now')")
    qb = ctx.query_builder
    loaded = []
    original = qb._load_snapshot
    def record(*args, **kwargs):
        result = original(*args, **kwargs)
        loaded.append([row["id"] for row in result["rows"]])
        return result
    monkeypatch.setattr(qb, "_load_snapshot", record)
    for owner, scope in ((1, None), (2, None), (1, {"a"}), (1, {"b"}), (1, set())):
        base = qb._catalog_snapshot(allowed=scope, owner=owner, lazy=True)
        options = dict(user_id=owner, allowed_library_keys=scope)
        for key, offset in (("shelf", 0), ("shelf", 6), ("missing", 0), ("hidden", 0)):
            params = dict(group_key=key, sort="recent", limit="6", offset=str(offset))
            expected = qb._query_items_uncached(params, snapshot=base, **options)
            loaded.clear()
            actual = qb.query_items(params, **options)
            assert actual == expected
            if scope != set():
                assert len(loaded) == 1 and sorted(loaded[0]) == sorted(r["id"] for r in actual["items"])
    params = {"group_key": "shelf", "sort": "recent", "limit": "6"}
    check = qb.query_items(params)
    assert check["total"] == 10
    assert {ids[-1], ids[8]}.isdisjoint(row["id"] for row in check["items"])
    for owner in (1, 2):
        source_less = next(item for item in qb.query_items(params, user_id=owner)["items"] if item["id"] == ids[9])
        assert bool(source_less.get("metadata_origin", {}).get("subscription")) == (owner == 1)
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO group_members(group_id,item_id) VALUES(2,?)", (ids[9],))
    assert qb.query_items(params)["total"] == 9
    assert ids[9] not in [r["id"] for r in qb.query_items(params)["items"]]


def test_home_pinned_shelf_labels_and_signed_cards_match_general_path(api, monkeypatch):
    client, ctx = api
    seed(ctx)
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO smart_groups(id,group_key,name,created_at,updated_at) "
                     "VALUES(1,'list','Sample pinned shelf','now','now')")
        conn.execute("INSERT INTO group_members(group_id,item_id) SELECT 1,id FROM catalog_items")
    def home():
        result = client.get("/api/user/home").raise_for_status().json()
        return [row for row in result["category_rows"] if row["kind"] == "group"]
    actual = home()
    assert len(actual) == 1 and len(actual[0]["items"]) == 6 and actual[0]["count"] == 12
    assert all(entry["poster"] for entry in actual[0]["items"])
    ctx._home_snapshot_cache.clear()
    monkeypatch.setattr(ctx.query_builder, "_ordinary_page", lambda *args, **kwargs: None)
    ctx.query_builder.invalidate_catalog()
    expected = home()
    for shelves in (actual, expected):
        for entry in shelves[0]["items"]:
            for image in ("poster", "fanart"):
                entry[image] = entry[image].split("?")[0]
    assert actual == expected


def test_plot_map_shares_postings_but_not_tags_or_result_rows(api):
    _, ctx = api
    tags = ["乙", "a", "test,plot", "b", "one\"two", "A"]
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO media_plot_tags VALUES(?,?,1,'now')",
                         [(key, tag) for key in ("one", "two", "three") for tag in tags])
    with daily_evidence_scope(ctx.db, 1, allowed_library_keys=None):
        with ctx.db.user_db() as conn:
            reads = []
            conn.set_trace_callback(lambda sql: reads.append(sql) if "json_group_array" in sql else None)
            def previous(wanted):
                result = {}
                for ck, tag in conn.execute(
                        "SELECT canonical_key,tag_name FROM media_plot_tags WHERE tag_name IN "
                        "(SELECT value FROM json_each(?))", (json.dumps(wanted),)):
                    result.setdefault(ck, []).append(tag)
                return result
            result = daily_plot_map(ctx.db, 1, conn, tags[:4])
            assert result == previous(tags[:4])
            result["one"].clear()
            assert daily_plot_map(ctx.db, 1, conn, tags[:2]) == previous(tags[:2])
            assert len(reads) == 1
            assert daily_plot_map(ctx.db, 1, conn, tags[2:]) == previous(tags[2:])
            assert len(reads) == 2 and "test,plot" not in reads[-1]
            assert daily_plot_map(ctx.db, 2, conn, tags) == previous(tags)
            assert len(reads) == 3
        with ctx.db.user_db() as conn:
            conn.execute("DELETE FROM media_plot_tags WHERE canonical_key='two'")
        with ctx.db.user_db() as conn:
            assert set(daily_plot_map(ctx.db, 1, conn, tags)) == {"one", "three"}


def test_recent_echo_requires_two_distinct_features_and_final_taste_order(api):
    _, ctx = api
    anchor = {"id": 1, "canonical_key": "anchor", "actors": ["A"], "director": "D",
              "ptags": ["one", "two"]}
    rows = [{"id": i, "canonical_key": f"row-{i:02}", "rating_val": i / 3,
             "actors": ["A"] if i % 2 else [], "ptags": ["one"] if i % 2 else ["two", "one"]}
            for i in range(2, 20)]
    reject = {"id": 21, "canonical_key": "reject", "rating_val": 9, "ptags": ["one", "one"]}
    candidates = [*rows, reject]
    ctx_signals = {"favs": {"anchor"}, "plot_w": Counter({"one": 1}),
                   "visual_signals": {"ck_terms": {"anchor": {"portrait"}, "reject": {"portrait"}}}}
    decks = build_daily_decks(ctx.db, candidates, [anchor, *candidates], ctx_signals,
                              "all", "2026-12-31", 1, 0)
    echo = next(deck for deck in decks if deck["kind"] == "recent_echo")
    assert [row["id"] for row in echo["items"]] == list(range(19, 5, -1))
