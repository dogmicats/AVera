"""Targeted checks for the implemented performance changes."""
from concurrent.futures import ThreadPoolExecutor
import threading
import time

from test_m3_audit_18_fixes import _login_headers, _make_app_client
from test_subscription_inventory import api, _catalog, _source


def test_physical_library_counts_do_not_build_snapshot(api, monkeypatch):
    _, ctx = api
    item = _catalog(ctx, "PERF-001")
    _source(ctx, item, "one", library="main")
    _source(ctx, item, "two", library="main")
    monkeypatch.setattr(ctx.query_builder, "_catalog_snapshot", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("snapshot built")))
    assert ctx.query_builder.library_item_counts()["main"] == 1
    second = _catalog(ctx, "PERF-002")
    _source(ctx, second, "three", library="main")
    assert ctx.query_builder.library_item_counts()["main"] == 2


def test_home_retains_multiple_filter_snapshots(tmp_path, monkeypatch):
    client, ctx = _make_app_client(tmp_path)
    headers = _login_headers(client)
    original = ctx.discovery.build_banners
    calls = []

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(ctx.discovery, "build_banners", counted)
    for query in ("?test_filter=a", "?test_filter=b", "?test_filter=a"):
        assert client.get("/api/user/home" + query, headers=headers).status_code == 200
    assert len(calls) == 2


def test_stats_concurrent_requests_rebuild_once(tmp_path, monkeypatch):
    _, ctx = _make_app_client(tmp_path)
    service = ctx.search_stats_tier if hasattr(ctx, "search_stats_tier") else ctx.stats
    original = service.rebuild_stats
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def blocked(*args, **kwargs):
        calls.append(1)
        entered.set()
        assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "rebuild_stats", blocked)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(service.ensure_stats, user_id=1)
        try:
            assert entered.wait(10)
            second = pool.submit(service.ensure_stats, user_id=1)
            time.sleep(0.05)
        finally:
            release.set()
        assert first.result(timeout=20) == second.result(timeout=20)
    assert len(calls) == 1


def test_ascii_prefilter_preserves_code_variants_and_overrides():
    from server.domains.keyword import KeywordMatch, index
    row = {"number": "IPX-0643", "canonical_key": "IPX-0643", "title": "Example",
           "original_title": "", "studio": "", "series": "", "director": "",
           "_actors": [], "_tags": []}
    matcher = KeywordMatch(["ipx0643"], {"ipx0643": []})
    assert matcher.possible(row, [], None)
    assert matcher.match(index(row, [])) is not None
    other = {**row, "number": "ABC-001", "canonical_key": "ABC-001"}
    other.pop("_keywords", None)
    assert not matcher.possible(other, [], None)
    assert matcher.possible(other, [], ("ipx0643", ""))


def test_daily_catalog_shared_across_users(tmp_path):
    _, ctx = _make_app_client(tmp_path)
    first = ctx.search_curate._daily_snapshot(1)
    second = ctx.search_curate._daily_snapshot(2)
    assert first[0] is second[0]
    assert first[1] is second[1]
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id, canonical_key, created_at) VALUES (?, ?, CURRENT_TIMESTAMP)", (1, "PERF-001"))
    after = ctx.search_curate._daily_snapshot(1)
    assert after[0] is first[0]
    assert "PERF-001" in after[3]


def test_live_cover_scan_cache_and_invalidation(tmp_path, monkeypatch):
    from server.media import live_portrait
    root = live_portrait.live_cover_dir(tmp_path)
    root.mkdir()
    cover = root / "item_5_v2.webp"
    cover.write_bytes(b"x" * 5000)
    original = live_portrait.os.scandir
    scans = []
    def counted(path):
        scans.append(path)
        return original(path)
    monkeypatch.setattr(live_portrait.os, "scandir", counted)
    assert live_portrait.get_live_cover_path(tmp_path, 5) == cover
    assert live_portrait.get_live_cover_path(tmp_path, 5) == cover
    assert len(scans) == 1
    assert live_portrait.delete_item_live_cover(tmp_path, 5)
    assert live_portrait.get_live_cover_path(tmp_path, 5) is None
    assert len(scans) == 2


def test_heal_cooldown_singleflight_and_force(monkeypatch):
    from types import SimpleNamespace
    from server.ingest import inventory
    class DB:
        revision = 0
        def version(self, *tables):
            return (self.revision,)
    ctx = SimpleNamespace(db=DB())
    calls = []
    def heal(_ctx, _item):
        calls.append(1)
        time.sleep(.05)
        return 0
    monkeypatch.setattr(inventory, "_heal_item_offline_sources", heal)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda _: inventory.heal_item_offline_sources(ctx, 7), range(2))) == [0, 0]
    assert len(calls) == 1
    inventory.heal_item_offline_sources(ctx, 7, force=True)
    assert len(calls) == 2
    ctx.db.revision += 1
    inventory.heal_item_offline_sources(ctx, 7)
    assert len(calls) == 3
    inventory.invalidate_item_heal_cache(ctx, 7)
    inventory.heal_item_offline_sources(ctx, 7)
    assert len(calls) == 4


def test_compat_config_cache_and_invalidation(tmp_path, monkeypatch):
    client, ctx = _make_app_client(tmp_path)
    headers = _login_headers(client)
    original = ctx.smart_groups.hidden_metadata_ids
    calls = []
    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(ctx.smart_groups, "hidden_metadata_ids", counted)
    first = client.get("/api/user/config", headers=headers)
    assert first.status_code == 200
    initial_calls = len(calls)
    assert initial_calls > 0
    assert client.get("/api/user/config", headers=headers).json() == first.json()
    assert len(calls) == initial_calls
    _catalog(ctx, "PERF-NEW")
    assert client.get("/api/user/config", headers=headers).status_code == 200
    assert len(calls) > initial_calls


def test_similar_index_scores_and_restricts_libraries(api):
    import json
    _, ctx = api
    ids = [_catalog(ctx, f"SIM-{i:03d}") for i in range(4)]
    for iid in ids[:3]:
        _source(ctx, iid, str(iid), library="main")
    _source(ctx, ids[3], "hidden", library="other")
    values = [
        ("series", "studio", "2020-01-01", ["actor"], ["tag"]),
        ("series", "", "2021-01-01", [], []),
        ("", "studio", "2020-03-01", ["actor"], ["tag"]),
        ("series", "studio", "2020-01-02", ["actor"], ["tag"]),
    ]
    with ctx.db.catalog_db() as conn:
        for iid, (series, studio, release, actors, tags) in zip(ids, values):
            conn.execute("UPDATE catalog_items SET series=?,studio=?,release_date=?,actors_json=?,tags_json=? WHERE id=?",
                         (series, studio, release, json.dumps(actors), json.dumps(tags), iid))
    result = ctx.discovery.get_item_similar("SIM-000", allowed_library_keys={"main"})
    assert [item["id"] for item in result["items"]] == [ids[1], ids[2]]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET series='series' WHERE id=?", (ids[2],))
    result = ctx.discovery.get_item_similar("SIM-000", allowed_library_keys={"main"})
    assert [item["id"] for item in result["items"]] == [ids[2], ids[1]]


def test_entity_suggest_does_not_build_film_rows(api):
    _, ctx = api
    iid = _catalog(ctx, "SUG-001")
    _source(ctx, iid, "sug", library="main")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET actors_json=? WHERE id=?", ('["Test Actor"]', iid))
    service = ctx.search_stats_tier if hasattr(ctx, "search_stats_tier") else ctx.stats
    result = service.suggest("Test", types=["actor"], allowed_library_keys={"main"})
    assert any(item.get("type") == "actor" for item in result["items"])
    snap = service._suggest_cache[False]
    assert snap["films"] == []
    assert True not in service._suggest_cache


def test_retrieval_evidence_cache_ignores_unrelated_writes_and_sees_external_insert(tmp_path):
    import sqlite3
    from server.ai.retrieval import Retrieval

    _, ctx = _make_app_client(tmp_path)
    retrieval = Retrieval(ctx.db)
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO still_attrs VALUES (?, ?, ?, ?)",
                     ("PERF-001", "one", '{}', '2026-01-01'))
    def evidence():
        return list(retrieval._cached_blobs({"PERF-001"}, True))
    assert len(evidence()) == 1
    first = retrieval._evidence._entries[("still_attrs",)][2]
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id, canonical_key, created_at) VALUES (1, 'PERF-001', CURRENT_TIMESTAMP)")
    assert len(evidence()) == 1
    assert retrieval._evidence._entries[("still_attrs",)][2] is first
    with sqlite3.connect(ctx.db.user_path) as conn:
        conn.execute("INSERT INTO still_attrs VALUES (?, ?, ?, ?)",
                     ("PERF-001", "two", '{}', '2026-01-02'))
    assert len(evidence()) == 2
    assert retrieval._evidence._entries[("still_attrs",)][2] is not first
    second = retrieval._evidence._entries[("still_attrs",)][2]
    with sqlite3.connect(ctx.db.user_path) as conn:
        conn.execute("UPDATE still_attrs SET attrs_json=? WHERE still_ref='one'", ('{"x":1}',))
    assert len(evidence()) == 2
    assert retrieval._evidence._entries[("still_attrs",)][2] is not second
