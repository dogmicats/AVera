"""PERF31 cold home and ordinary Web/Harmony browse, including real stock defaults."""
from contextlib import contextmanager
import json

from server.ai import daily_curator as daily
from test_perf31_catalog import api, seed
from test_subscription_inventory import _source
from test_work_library import feed, full, second


def _sample(client, ctx):
    second(client)
    feed(client, [{**full("PF-003"), "director": "Ada"}, {**full("PRIV-113"), "director": "Ada"}])
    ids = seed(ctx)
    _source(ctx, ids[3], "shared", library="b", online=False)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET created_at='2019',director='Ada' WHERE id%2=1")
        db.execute("UPDATE catalog_items SET director='Adaline' WHERE id=?", (ids[6],))
        db.execute("UPDATE catalog_items SET director='First / Ada、Third, Fourth ' WHERE id=?", (ids[5],))
        db.execute("UPDATE catalog_items SET content_type='cn_selfie' WHERE id IN (?,?)", (ids[2], ids[4]))
        db.executemany("UPDATE catalog_items SET content_type='anime',episode_group_key='A',"
                       "episode_no=?,episode_sort_num=?,poster_path=? WHERE id=?",
                       [(str(i), i, "cover.jpg" if i == 1 else "", ids[i]) for i in (1, 3, 7)])
        db.execute("UPDATE catalog_sources SET is_online=0 WHERE item_id=?", (ids[1],))
        db.execute("DELETE FROM catalog_sources WHERE item_id=?", (ids[8],))
        db.execute("UPDATE catalog_sources SET is_strm=1,stream_ref='invalid' WHERE item_id=?", (ids[10],))
        db.execute("UPDATE catalog_sources SET is_strm=1,stream_ref='https://test/1' WHERE item_id=?", (ids[11],))
        db.execute("INSERT INTO smart_groups(id,group_key,name,created_at,updated_at,visibility_mode) "
                   "VALUES(1,'private','private','now','now','private')")
        db.execute("INSERT INTO group_members(group_id,item_id) VALUES(1,?)", (ids[0],))
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) VALUES(1,?,?,'now')",
                       [("PF-001", json.dumps({"director": ["Ada"]})),
                        ("PF-002", json.dumps({"director": "Another"}))])
        db.execute("INSERT INTO history(user_id,canonical_key,position,duration,finished,played_at) "
                   "VALUES(1,'PF-001',100,100,1,'today')")
    return ids


def test_page_ownership_grouping_and_director_match_general_reader(api, monkeypatch):
    client, ctx = api
    ids = _sample(client, ctx)
    qb = ctx.query_builder
    direct_reads = []
    original = qb._load_snapshot
    def measured(*a, **kw):
        result = original(*a, **kw)
        direct_reads.append((kw.get("focus"), len(result["rows"])))
        return result
    monkeypatch.setattr(qb, "_load_snapshot", measured)
    web = dict(stock="owned", series_collapse="1")
    for user, scope in ((1, None), (1, {"a"}), (1, {"b"}), (2, None)):
        full_snapshot = qb._catalog_snapshot(allowed=scope, owner=user)
        options = dict(user_id=user, allowed_library_keys=scope)
        for conditions in ({}, web, {**web, "content_type": "anime"}, {"stock": "missing"},
                           {"content_type": "jav", "stock": "owned"},
                           {"facet_kind": "director", "facet_name": "Ada"},
                           {"facet_kind": "director", "facet_name": "First / Ada、Third, Fourth"},
                           {"facet_kind": "director", "facet_name": "none"}):
            for offset in (0, 4):
                params = dict(conditions, limit="4", offset=str(offset), sort="recent", order="desc")
                style = "v1" if params.get("series_collapse") else "compat"
                expected = qb._query_items_uncached(params, snapshot=full_snapshot, card_style=style, **options)
                direct_reads.clear()
                page = qb.query_items(params, card_style=style, **options)
                assert page == expected, (user, scope, params)
                assert direct_reads == [([row["id"] for row in page["items"]], len(page["items"]))]
    assert not qb.query_items(web, allowed_library_keys=set())["items"]
    result = qb.query_items(web, card_style="v1")
    visible = {item["id"]: item for item in result["items"]}
    assert visible[ids[1]]["episode_count"] == 3 and visible[ids[1]]["watched_episodes"] == 1
    assert ids[11] in visible and {ids[0], ids[8], ids[10]}.isdisjoint(visible)
    direct = dict(facet_kind="director", facet_name="Ada", stock="all")
    actual = {row["canonical_key"] for row in qb.query_items(direct)["items"]}
    assert {"PF-001", "PF-002", "PF-005"} <= actual and "PF-006" not in actual
    assert "PRIV-113" not in {row["canonical_key"] for row in qb.query_items(direct, user_id=2)["items"]}


def test_web_and_harmony_use_page_bounded_personal_cast_and_keep_live_changes(api, monkeypatch):
    client, ctx = api
    ids = _sample(client, ctx)
    captured = []
    original = ctx.db.catalog_for_user
    @contextmanager
    def reader(uid, *, item_ids=None):
        with original(uid, item_ids=item_ids) as db:
            def trace(query):
                if "FROM item_actors" in query or "ORDER BY coalesce(" in query:
                    captured.append((item_ids, query))
            db.set_trace_callback(trace)
            yield db
    monkeypatch.setattr(ctx.db, "catalog_for_user", reader)
    def page(**params):
        response = client.get("/api/user/browse", params=dict(sort="recent", order="desc", **params))
        return response.raise_for_status().json()
    web = dict(stock="owned", series_collapse="1")
    first = page(**web, limit=48, offset=0)
    assert first["total"] and captured
    captured.clear()
    second_page = page(**web, limit=2, offset=2)
    assert second_page["total"] == first["total"]
    assert not any("ORDER BY coalesce(" in sql for _, sql in captured)
    native = page(limit=45, offset=0)
    assert native["total"] > first["total"]
    assert all(ids is not None and len(ids) <= 45 for ids, sql in captured if "FROM item_actors" in sql)
    _source(ctx, ids[8], "new", library="a")
    assert page(**web, limit=48, offset=0)["total"] == first["total"] + 1
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO group_members(group_id,item_id) VALUES(1,?)", (ids[8],))
    assert page(**web, limit=48, offset=0)["total"] == first["total"]


def test_home_chapter_write_only_reloads_counts_and_banner_selected_after_ranking(api):
    client, ctx = api
    seed(ctx)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET extrafanart_json='[\"wide\"]' WHERE id%2=0")
        db.execute("UPDATE catalog_items SET fanart_path='wide.jpg' WHERE id=1")
    service = ctx.search_curate
    first = service._daily_snapshot(1)
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO media_chapters(canonical_key,chapters_json,prompt_ver,status,updated_at)"
                       " VALUES(?,?,?,?,'today')",
                       [("PF-001", "[1,2]", "a", "ok"), ("PF-001", "[1,2,3]", "b", "ok"),
                        ("PF-001", "[1,2,3,4]", "c", "bad"), ("PF-002", "broken", "a", "ok"),
                        ("PF-003", "{\"key\":1}", "a", "ok")])
    after = service._daily_snapshot(1)
    assert after[0] is first[0] and after[1] == {"PF-001": 3, "PF-003": 1}
    result = service.build_daily_recommendations(user_id=1, limit=12)
    assert len(result) == 12
    assert all(card["banner_ok"] == (card["id"] % 2 == 0 or card["id"] == 1) for card in result)


def test_scoped_visual_aggregation_visits_each_key_once_and_isolation_on_edits(api, monkeypatch):
    _, ctx = api
    class Observations(dict):
        def get(self, key, default):
            calls.append(key)
            return super().get(key, default)
    calls = []
    observations = Observations({key: [(key, None, None, frozenset({"office"}))]
                                 for key in ("a", "b", "c", "liked")})
    monkeypatch.setattr(daily, "_parse_observations", lambda db: observations)
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'liked','now')")
    def read(keys):
        return daily.load_visual_signals(ctx.db, 1, keys)
    with daily.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None):
        first = read(["a", "b"])
        first["ck_terms"]["a"].clear()
        second = read(["a", "c"])
        assert second["ck_terms"] == {"a": {"office"}, "c": {"office"}, "liked": {"office"}}
        assert second["user_term_weights"]["office"] == 1 and sorted(calls) == ["a", "b", "c", "liked"]
        with ctx.db.user_db() as db:
            db.execute("DELETE FROM favorites WHERE user_id=1")
        assert read(["a"])["user_term_weights"]["office"] == 0
    assert read(["a"])["ck_terms"] == {"a": {"office"}}
