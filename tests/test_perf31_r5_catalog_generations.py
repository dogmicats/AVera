"""Catalog readers must not pin old full snapshots or roll back a concurrent hit."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from test_perf31_catalog import api, seed


def test_catalog_generations_release_old_snapshots_and_keep_scopes_separate(api):
    client, ctx = api
    ids = seed(ctx)
    qb = ctx.query_builder
    for n in range(8):
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE catalog_items SET title=? WHERE id=?", (f"AAA-{n}", ids[0]))
        result = client.get("/api/user/browse", params={"sort": "title", "limit": 2}).raise_for_status().json()
        assert result["items"][0]["title"] == f"AAA-{n}"
        assert len(qb._ordered._entries) == 1
        assert len(qb._results._entries) == 1
        if not n:
            qb.query_items({"sort": "runtime"}, allowed_library_keys={"a"})
            assert len(qb._ordered._entries) == 2

    for scope, count in (({"a"}, 10), ({"b"}, 2), (set(), 0), (None, 12)):
        assert qb.query_items({"sort": "title", "limit": 2}, allowed_library_keys=scope)["total"] == count
    assert qb.query_items({"sort": "title"}, user_id=2)["total"] == 12


def test_catalog_older_query_cannot_overwrite_new_snapshot_order_or_page(api, monkeypatch):
    _, ctx = api
    ids = seed(ctx)
    qb = ctx.query_builder
    started, release = Event(), Event()
    load = qb._load_snapshot
    params = {"sort": "title", "limit": 2}

    def pause_first(*args, **kwargs):
        snapshot = load(*args, **kwargs)
        if not started.is_set():
            started.set()
            assert release.wait(10)
        return snapshot

    monkeypatch.setattr(qb, "_load_snapshot", pause_first)
    with ThreadPoolExecutor(max_workers=1) as pool:
        old = pool.submit(qb.query_items, params)
        try:
            assert started.wait(10)
            with ctx.db.catalog_db() as db:
                db.execute("UPDATE catalog_items SET title='AAA-new' WHERE id=?", (ids[0],))
            current = qb.query_items(params)
            assert current["items"][0]["title"] == "AAA-new"
            caches = (qb._snapshots, qb._ordered, qb._results)
            published = [next(iter(cache._entries.values())) for cache in caches]
        finally:
            release.set()
        assert old.result()["items"][0]["title"] != "AAA-new"
    for cache, expected in zip(caches, published):
        assert len(cache._entries) == 1
        assert next(iter(cache._entries.values())) is expected
    assert qb.query_items(params) == current
