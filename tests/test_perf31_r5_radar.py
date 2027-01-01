"""Radar listings share evidence only when the facts affecting the result are identical."""
from contextlib import contextmanager
import json
import secrets

from server.ai import radar_catalogue
from server.ingest.inventory import scene_key, scene_signature
from test_radar_gaps import sample
from test_radar_participation import NAME
from test_subscription_inventory import api, _catalog, _source


def test_roster_progress_pool_note_and_relevant_changes(api, monkeypatch):
    client, ctx = api
    sample(ctx, monkeypatch)
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO radar_items(user_id,canonical_key,actor_key,updated_at) "
                     "VALUES(1,'DOC-011',?,'now')", (NAME,))
        conn.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,created_at,updated_at) "
                     "VALUES(1,'DOC-011','actor_radar','now','now')")
    reads = []
    for attr in ("catalog_db", "user_db"):
        original = getattr(ctx.db, attr)

        @contextmanager
        def tracked(original=original):
            with original() as conn:
                conn.set_trace_callback(reads.append)
                yield conn

        monkeypatch.setattr(ctx.db, attr, tracked)

    def listing():
        reads.clear()
        data = client.get("/api/user/radar?compact=1&include_picks=1&take=12").raise_for_status().json()
        return data["items_total"], data["follows"][0]

    total, follow = listing()
    assert (total, follow["missing_count"], follow["owned_count"]) == (1, 2, 1)
    assert sum("FROM catalog_items ci WHERE" in sql for sql in reads) == 1
    assert sum("FROM radar_catalogue " in sql and "target,number" in sql for sql in reads) == 1
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE radar_follows SET last_status='ok' WHERE user_id=1")
        conn.execute("UPDATE subscription_pool_items SET ingest_note='note' WHERE user_id=1")
    total, follow = listing()
    assert (total, follow["last_status"], follow["missing_count"]) == (1, "ok", 2)
    assert not any("FROM radar_catalogue " in sql and "target,number" in sql for sql in reads)
    assert not any("SELECT * FROM radar_items WHERE" in sql for sql in reads)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE subscription_pool_items SET decision='deferred' WHERE canonical_key='DOC-011'")
    total, follow = listing()
    assert (total, follow["missing_count"]) == (0, 1)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE subscription_pool_items SET decision='pending' WHERE canonical_key='DOC-011'")
        pending = radar_catalogue.projections(ctx.db, 1, [NAME], transaction=conn)
        assert pending[NAME]["counts"]["history"] == 1
        conn.rollback()
    total, follow = listing()
    assert (total, follow["missing_count"]) == (0, 1)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE subscription_pool_items SET decision='pending' WHERE canonical_key='DOC-011'")
    assert listing()[0] == 1
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO tombstone_ledger(user_id,canonical_key,created_at) VALUES(1,'DOC-011','now')")
    assert listing()[0] == 0
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO smart_groups(id,group_key,name,created_at,updated_at,visibility_mode) "
                     "VALUES(1,'private','hidden','now','now','private')")
        conn.execute("INSERT INTO group_members(group_id,item_id) "
                     "SELECT 1,id FROM catalog_items WHERE canonical_key='DOC-016'")
    assert listing()[1]["owned_count"] == 0


def test_inventory_aliases_and_current_account_grants(api):
    client, ctx = api
    assert client.post("/api/v1/users", json={
        "username": "viewer", "password": secrets.token_urlsafe(20), "role": "viewer",
        "allowed_library_ids": ["other"],
    }).is_success
    ids = [_catalog(ctx, key) for key in ("LOCAL-001", "LOCAL-002", "LOCAL-003", "LOCAL-004")]
    for iid in ids:
        _source(ctx, iid, f"file-{iid}", online=False)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET episode_no='E2',external_ids_json=? WHERE id=?",
                     (json.dumps({"bangumi": 123}), ids[0]))
        conn.execute("UPDATE catalog_items SET content_type='western_scene',studio='Studio',"
                     "title='A title',release_date='2026-01-01' WHERE id=?", (ids[1],))
        conn.execute("UPDATE catalog_items SET external_ids_json=? WHERE id=?",
                     (json.dumps({"stashdb": "sample"}), ids[2]))
    keys = ["BGM-123-E2", scene_key(scene_signature("Studio", "2026-01-01", "A title")),
            scene_key("stashdb:sample"), "LOCAL-004"]
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO radar_items(user_id,canonical_key,actor_key,updated_at) VALUES(?,?,'person','now')",
                         [(uid, key) for uid in (1, 2) for key in keys])

    def read(uid):
        data = ctx.search_curate.get_radar_feed(user_id=uid, group=False)
        return {row["canonical_key"]: row["metadata_id"] for row in data["regular_items"]}

    expected = dict(zip(keys, ids))
    assert read(1) == expected and read(2) == dict.fromkeys(keys, 0)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET allowed_library_ids_json='[\"sample\"]' WHERE id=2")
    assert read(2) == expected
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET allowed_library_ids_json='[\"other\"]' WHERE id=2")
    assert read(2) == dict.fromkeys(keys, 0)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET external_ids_json='{}' WHERE id=?", (ids[2],))
    assert read(1) == {**expected, keys[2]: 0}


def test_limited_radar_checks_all_actor_ids_on_one_reader_and_revokes(api, monkeypatch):
    from test_subscription_inventory import _login

    client, ctx = api
    with ctx.db.catalog_db() as cat:
        lib = cat.execute("INSERT INTO libraries(library_key,provider,name,created_at,updated_at) "
                          "VALUES('sample','local','Sample','today','today')").lastrowid
        cat.executemany("INSERT INTO actors(id,canonical_name,updated_at) VALUES(?,?,'today')",
                        [(i, f"Actor{i}") for i in range(1, 7)])
    for i in range(1, 6):
        iid = _catalog(ctx, f"BATCH-{i:03d}")
        _source(ctx, iid, f"item-{i}", online=False, library="sample" if i < 4 else "other")
        with ctx.db.catalog_db() as cat:
            cat.execute("INSERT INTO item_actors VALUES(?,?)", (iid, i))
    credentials = {"username": "limited", "password": secrets.token_urlsafe(22)}
    assert client.post("/api/v1/users", json={
        **credentials, "role": "viewer", "allowed_library_ids": [lib],
    }).is_success
    headers = _login(client, credentials)
    for i in range(1, 7):
        ctx.search_curate.follow_actor(f"Actor{i}", user_id=2)
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO radar_items(user_id,canonical_key,actor_key,kind,updated_at) "
                         "VALUES(2,?,?,?,'now')", [
                             ("NEW-010", "Actor1", "actor"), ("NEW-020", "Actor6", "actor"),
                             ("NEW-030", "Actor1", "keyword")])
    expected = {f"Actor{i}": i if ctx.discovery.is_actor_visible(i, {"sample"}, user_id=2) else 0
                for i in range(1, 7)}
    original = ctx.db.catalog_for_user
    calls = []

    @contextmanager
    def tracked(uid, **kwargs):
        calls.append(uid)
        with original(uid, **kwargs) as cat:
            yield cat

    monkeypatch.setattr(ctx.db, "catalog_for_user", tracked)

    def read(**query):
        calls.clear()
        return client.get("/api/user/radar", headers=headers, params=query).raise_for_status().json()

    response = read(compact=True, take=20)
    assert calls == [2]
    assert {row["actor_name"]: row["actor_id"] for row in response["follows"]} == expected
    assert {row["number"]: row["actor_id"] for row in response["items"]} == {
        "NEW-010": 1, "NEW-020": 0, "NEW-030": 0}
    assert [row["number"] for row in read(actor_id=1)["items"]] == ["NEW-010"]
    assert calls == [2]
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE id=2")
    denied = read()
    assert not calls and not any(row["actor_id"] for row in denied["follows"])
    assert not any(row["actor_id"] for row in denied["items"])
    assert not read(actor_id=1)["items"]


def test_one_radar_generation_per_scope_and_group(api, monkeypatch):
    _, ctx = api
    sample(ctx, monkeypatch)
    radar = ctx.search_curate
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO radar_items(user_id,canonical_key,actor_key,updated_at) "
                     "VALUES(1,'DOC-016',?,'now')", (NAME,))
    for i in range(10):
        with ctx.db.catalog_db() as conn:
            conn.execute("UPDATE catalog_items SET title=?", (f"film {i}",))
        with ctx.db.user_db() as conn:
            conn.execute("UPDATE radar_items SET meta_json=?", (json.dumps({"title": f"v{i}"}),))
        for grouped in (True, False):
            row, = radar.get_radar_feed(group=grouped)["regular_items"]
            assert row["title"] == f"v{i}" and ("matches" in row) == grouped
        assert radar_catalogue.projections(ctx.db, 1, [NAME], detail=NAME)[NAME]["counts"]["owned"] == 1
    assert len(radar._radar_feed_cache._entries) == 2
    assert len(radar._radar_owned_cache._entries) == 1
    for cache in (radar_catalogue._ACTOR_DETAIL_CACHE, radar_catalogue._ACTOR_SUMMARY_CACHE,
                  radar_catalogue._CATALOG_SNAP_CACHE):
        assert sum(key[0]() is ctx.db for key in cache._entries) == 1
    with ctx.db.catalog_db() as conn:
        conn.execute("DELETE FROM catalog_sources")
    assert not radar.get_radar_feed()["regular_items"][0]["owned"]
    assert not radar_catalogue.projections(ctx.db, 1, [NAME])[NAME]["counts"]["owned"]
    assert not any(key[0]() is ctx.db for key in radar_catalogue._ACTOR_DETAIL_CACHE._entries)


def test_late_radar_reader_cannot_displace_current_results(api, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, current_thread

    _, ctx = api
    sample(ctx, monkeypatch)
    service = ctx.search_curate
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO radar_items(user_id,canonical_key,actor_key,updated_at) "
                     "VALUES(1,'DOC-016',?,'now')", (NAME,))
    owner = current_thread()
    ready, release = Event(), Event()
    cache = service._radar_feed_cache
    real = cache.publish

    def delayed(*args, **kwargs):
        if current_thread() is not owner:
            ready.set()
            assert release.wait(8)
        return real(*args, **kwargs)

    monkeypatch.setattr(cache, "publish", delayed)
    with ThreadPoolExecutor(1) as workers:
        old = workers.submit(service.get_radar_feed)
        try:
            assert ready.wait(8)
            with ctx.db.catalog_db() as conn:
                conn.execute("DELETE FROM catalog_sources")
            current = service.get_radar_feed()
            assert not current["regular_items"][0]["owned"]
            entry, = cache._entries.values()
        finally:
            release.set()
        assert old.result(timeout=8)["regular_items"][0]["owned"]
    assert list(cache._entries.values())[0] is entry
    assert service.get_radar_feed() == current


def test_actor_progress_reuses_exact_owned_scope_and_reloads_when_sources_change(api, monkeypatch):
    from server.ai.search_and_curate import compute_actor_radar_progress

    _, ctx = api
    iid = _catalog(ctx, "DOC-011")
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO radar_items(user_id,canonical_key,actor_key,updated_at) "
                     "VALUES(1,'DOC-011',?,'now')", (NAME,))
    original = ctx.db.catalog_db
    reads = []

    @contextmanager
    def trace():
        with original() as conn:
            conn.set_trace_callback(lambda sql: reads.append(1) if "FROM catalog_items ci WHERE" in sql else None)
            yield conn

    monkeypatch.setattr(ctx.db, "catalog_db", trace)

    def check(owned, missing):
        result = compute_actor_radar_progress(ctx.db, actor_name=NAME)
        assert (result["owned_count"], result["missing_count"]) == (owned, missing)

    check(0, 1)
    check(0, 1)
    assert len(reads) == 1
    _source(ctx, iid, "file-one", online=False)
    reads.clear()
    assert len(radar_catalogue.owned_rows(ctx.db, None)) == 1
    check(1, 0)
    assert len(reads) == 1
    assert not radar_catalogue.owned_rows(ctx.db, set())
    check(1, 0)
    with ctx.db.catalog_db() as conn:
        conn.execute("DELETE FROM catalog_sources WHERE item_id=?", (iid,))
    check(0, 1)
