"""Check the default Web/Harmony/Flutter catalogue against the general matcher."""
from test_perf31_catalog import api, seed


def test_recent_reads_only_page_and_preserves_episode_and_user_state(api, monkeypatch):
    _, ctx = api
    ids = seed(ctx)
    with ctx.db.catalog_db() as conn:
        conn.executemany(
            "UPDATE catalog_items SET episode_group_key='s',episode_no=?,episode_sort_num=?,"
            "poster_path=?,created_at=? WHERE id=?",
            [(str(i), i, "image.jpg" if i == 3 else "", "2026-01-01", ids[i]) for i in (1, 3, 4)])
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) "
                     "VALUES(1,'PF-003','{\"tags\":[\"manual\"]}','now')")
    qb = ctx.query_builder
    seen = []
    original = qb._load_snapshot

    def check(*a, **kw):
        result = original(*a, **kw)
        seen.append(len(result["rows"]))
        return result

    monkeypatch.setattr(qb, "_load_snapshot", check)
    for scope in (None, {"a"}, {"b"}):
        old = qb._catalog_snapshot(allowed=scope, owner=1, lazy=True)
        for view in ({}, {"series_collapse": "1"}, {"library_key": "a"}, {"order": "asc", "sort": "release"}):
            if view.get("library_key") and scope == {"b"}:
                continue
            for offset in (0, 3, 10, 50):
                params = dict(view, limit=3, offset=offset)
                expected = qb._query_items_uncached(params, snapshot=old, card_style="v1", allowed_library_keys=scope)
                seen.clear()
                actual = qb.query_items(params, card_style="v1", allowed_library_keys=scope)
                assert expected == actual
                assert seen == [len(actual["items"])]


def test_restricted_empty_hidden_and_nondefault_conditions(api, monkeypatch):
    _, ctx = api
    ids = seed(ctx)
    qb = ctx.query_builder
    if qb.smart_groups:
        monkeypatch.setattr(qb.smart_groups, "get_hidden_item_ids", lambda **kwargs: set(ids[-3:]))
    for scope in (None, set(), {"a"}):
        old = qb._catalog_snapshot(allowed=scope, owner=1, lazy=True)
        for view in ({"sort":"recent"}, {"series_collapse":"1"}, {"stock":"owned"},
                     {"library_key":"b"}, {"sort":"recent","online_only":"1"}):
            params = dict(view, limit=5)
            expected = qb._query_items_uncached(params, snapshot=old, allowed_library_keys=scope)
            assert qb.query_items(params, allowed_library_keys=scope) == expected
