"""Collection browsing must not deliver anything, even during repeated or stale choices."""
from concurrent.futures import ThreadPoolExecutor

from server.ai.radar_catalogue import store
from test_radar_participation import NAME, prepare
from test_subscription_inventory import api, _catalog, _source


def feed(c, aid, tab="all"):
    r = c.get("/api/user/radar", params=dict(actor_id=aid, collection=True, include_picks=True, tab=tab))
    assert r.status_code == 200, r.text[:180]
    return r.json()


def choice(c, key, action="pick", name=NAME):
    return c.post("/api/user/radar/collection-choice", json=dict(actor=name, number=key, action=action))


def sample(ctx, monkeypatch):
    _, aid = prepare(ctx, monkeypatch)
    with ctx.db.user_db() as db:
        store(db, 1, NAME, [
            ("DOC-011","avbase","Old","2018-01-01",0,""),
            ("DOC-011","javdb","Old","2018-01-01",0,""),
            ("DOC-012","avbase","Recent","2020-01-01",0,""),
            ("DOC-013","avbase","Future","2090-01-01",0,""),
            ("DOC-014","avbase","Conflict","2090-01-01",0,""),
            ("DOC-014","javdb","Conflict","2089-12-31",0,""),
            ("DOC-015","javdb","Special","2018-01-01",1,""),
            ("DOC-016","javdb","Owned","2019-01-01",0,""),
        ], "now")
        db.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,created_at,updated_at) "
                   "VALUES(1,'DOC-014','actor_radar','pending','now','now')")
    _source(ctx, _catalog(ctx, "DOC-016"), "local")
    return aid


def test_roster_counts_match_every_selected_collection(api, monkeypatch):
    c, ctx = api
    first = sample(ctx, monkeypatch)
    second, legacy = "Second", "No catalogue"
    linked = _catalog(ctx, "DOC-021")
    _source(ctx, linked, "linked")
    ids = {NAME: first}
    with ctx.db.catalog_db() as db:
        for name in (second, legacy):
            ids[name] = db.execute("INSERT INTO actors(canonical_name,updated_at) VALUES(?, 'now')",
                                   (name,)).lastrowid
            db.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (linked, ids[name]))
    for name in (second, legacy):
        ctx.search_curate.follow_actor(name)
    ctx.search_curate.ingest_radar_candidate(legacy, "DOC-022", "Future", release_date="2090-01-01")
    with ctx.db.user_db() as db:
        store(db, 1, second, [
            ("DOC-016", "avbase", "Shared", "2019-01-01", 0, ""),
            ("DOC-011", "avbase", "Ignored only here", "2018-01-01", 0, ""),
            ("DOC-023", "javdb", "Missing", "2018-01-01", 0, ""),
            ("DOC-023BOD", "javdb", "Reissue", "2018-01-01", 0, ""),
        ], "now")
        db.execute("INSERT INTO radar_items(user_id,kind,canonical_key,actor_key,meta_json,state,updated_at) "
                   "VALUES(1,'actor','DOC-011',?,'{}','ignored','now')", (second,))
        store(db, 2, legacy, [("DOC-024", "javdb", "Other user", "2018-01-01", 0, "")], "now")

    def radar(**params):
        response = c.get("/api/user/radar", params=params)
        assert response.status_code == 200
        return response.json()

    def roster(data):
        return {f["actor_name"]: (f["owned_count"], f["missing_count"], f["total_count"])
                for f in data["follows"]}

    all_counts = roster(radar(actor_id=0))
    assert all_counts == {NAME: (1, 2, 3), second: (2, 1, 3), legacy: (1, 1, 2)}
    for name, aid in ids.items():
        selected = radar(collection=True, actor_id=aid)
        assert roster(selected) == all_counts
        if name != legacy:
            assert all_counts[name] == (selected["collection"]["owned"], selected["tab_counts"]["all"],
                                        selected["collection"]["total"])


def test_collection_scope(api, monkeypatch):
    c, ctx = api
    aid = sample(ctx, monkeypatch)
    data = feed(c, aid)
    assert data["tab_counts"] == dict(all=2, missing_old=1, missing_new=1, upcoming=2, wanted=0)
    assert [x["number"] for x in data["items"]] == ["DOC-012","DOC-011"]
    assert data["follows"][0]["missing_count"] == 2
    assert data["collection"]["total"] == 3 and data["collection"]["owned"] == 1
    assert feed(c, aid, "missing_old")["items"][0]["number"] == "DOC-011"
    assert {row["number"] for row in feed(c, aid, "upcoming")["items"]} == {"DOC-013", "DOC-014"}
    assert not c.get("/api/user/radar", params={"actor_id":aid}).json()["items"]
    for key in ("DOC-013", "DOC-014", "DOC-015", "DOC-016", "DOC-017"):
        assert choice(c, key).status_code == 409
    assert choice(c,"DOC-011",name="other").status_code == 404
    from server.ingest import work_index
    with ctx.db.user_db() as conn:
        group = work_index.WorkIndex(conn,1).groups["DOC-014"]
        assert group.state == "pending" and group.matches("review")
        assert work_index.pending_history(conn,1,"DOC-014") == ""
        assert conn.execute("SELECT decision FROM subscription_pool_items").fetchall()[0][0] == "pending"
        assert not conn.execute("SELECT 1 FROM radar_items").fetchone()
        assert not conn.execute("SELECT 1 FROM download_tasks").fetchone()


def test_repeat_and_choice(api, monkeypatch):
    c, ctx = api
    aid = sample(ctx, monkeypatch)
    with ThreadPoolExecutor(2) as threads:
        results = list(threads.map(lambda _: choice(c, "DOC-011"), range(2)))
    assert all(x.is_success for x in results), [x.text for x in results]
    assert sum(x.json()["created"] for x in results)==1
    assert feed(c, aid, "missing_old")["items"][0]["pick_state"] == "pending"
    assert choice(c,"DOC-011","wanted").is_success
    assert feed(c, aid,"wanted")["items"][0]["number"] == "DOC-011"
    assert choice(c,"DOC-011","new").is_success
    assert choice(c,"DOC-011","ignored").is_success
    assert not feed(c,aid,"missing_old")["items"]
    assert choice(c,"DOC-011").status_code == 409
    _source(ctx, _catalog(ctx,"DOC-012"),"just arrived")
    assert choice(c,"DOC-012").status_code == 409
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM subscription_pool_items WHERE canonical_key='DOC-011'").fetchone()[0]==1
        assert not db.execute("SELECT 1 FROM download_tasks").fetchone()


def test_unchanged_job_aliases_and_stale_choices(api, monkeypatch):
    c, ctx = api
    aid = sample(ctx, monkeypatch)
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO download_tasks(user_id,task_id,work_key,canonical_key,provider,origin,state,"
                   "created_at,updated_at) VALUES(1,'busy','DOC-011','DOC-011','test','sample','running','x','x')")
        before = tuple(db.execute("SELECT * FROM download_tasks").fetchone())
        store(db, 1, NAME, [("DOC-012BOD","avbase","Edition","2011-01-01",0,"")], "now")
    for action in ("pick","ignored","wanted"):
        assert choice(c,"DOC-011",action).status_code == 409
    assert choice(c,"DOC-012BOD").status_code == 409
    by_key = {r["number"]: r for r in feed(c,aid)["items"]}
    assert by_key["DOC-011"]["pick_state"] == "queued"
    assert "DOC-012BOD" not in by_key  # Reissues are folded, never offered as missing works.
    with ctx.db.user_db() as db:
        assert tuple(db.execute("SELECT * FROM download_tasks").fetchone()) == before
        assert not db.execute("SELECT 1 FROM subscription_pool_items WHERE canonical_key='DOC-012'").fetchone()
    ctx.search_curate.unfollow_actor(NAME,user_id=1)
    assert choice(c, "DOC-012").status_code == 404


def test_old_artwork_on_normal_sync(api, monkeypatch):
    from test_radar_participation import check, catalogues
    c, ctx = api
    r, aid = prepare(ctx, monkeypatch)
    fetch = catalogues([])
    def old(*args, **kwargs):
        code, body = fetch(*args, **kwargs)
        return code, body.replace('"min_date": "2026-12-09"',
            '"min_date": "2018-01-01", "image_url": "https://pics.dmm.co.jp/demo.jpg", '
            '"sample_image_urls": ["https://pics.dmm.co.jp/detail.jpg", "https://invalid.example/other.jpg"]'
        ).replace("2026-12-09", "2018-01-01")
    monkeypatch.setattr(r, "_http_fetch", old)
    check(r, ctx)
    cards = feed(c, aid, "missing_old")["items"]
    assert len(cards) == 6
    assert sum(bool(it["cover"]) and len(it["stills"]) == 1 for it in cards) == 2
    with ctx.db.user_db() as db:
        assert db.execute("SELECT COUNT(*) FROM radar_card_media").fetchone()[0] == 2
        assert not db.execute("SELECT 1 FROM subscription_pool_items").fetchone()
        assert not db.execute("SELECT 1 FROM download_tasks").fetchone()
    r.unfollow_actor(NAME,user_id=1)
    with ctx.db.user_db() as db:
        assert not db.execute("SELECT 1 FROM radar_card_media").fetchone()


def test_artwork_upgrade_rollback(tmp_path):
    import pytest
    from server.db.connection import DatabaseManager, SchemaUpgradeError
    from server.db.schema import USER_MIGRATIONS
    db = DatabaseManager(tmp_path/"store", tmp_path/"history")
    old = [m for m in USER_MIGRATIONS if m[0] <= 44]
    upgrade = next(m for m in USER_MIGRATIONS if m[0] == 45)
    db.init_and_migrate(user_migrations=old)
    with db.user_db() as conn:
        store(conn,1,NAME,[("DOC-001","avbase","Old","2000-01-01",0,"")],"now")
    with pytest.raises(SchemaUpgradeError):
        db.init_and_migrate(user_migrations=old+[(45,upgrade[1],upgrade[2]+"SELECT * FROM broken;")])
    with db.user_db() as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_schema WHERE name='radar_card_media'").fetchone()
        assert conn.execute("SELECT COUNT(*) FROM radar_catalogue").fetchone()[0] == 1
    for _ in range(2):
        assert db.init_and_migrate(user_migrations=old+[upgrade])["user_version"] == 45
    with db.user_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM radar_catalogue").fetchone()[0] == 1


def test_name_only_subscription_and_other_account(api):
    from test_work_library import second
    c, ctx = api
    ctx.search_curate.upsert_radar_subscription(kind="actor", target_value=NAME, mode="new_only",
                                                baseline_date="2020-01-01", fetch_avwiki=False)
    with ctx.db.user_db() as db:
        store(db, 1, NAME, [("DOC-020", "avbase", "Before", "2012-01-01", 0, "")], "now")
    params = dict(collection=True, actor_name=NAME)
    assert c.get("/api/user/radar", params=params).json()["tab_counts"]["missing_old"] == 1
    other = second(c, admin=False)
    assert c.get("/api/user/radar", params=params, headers=other).status_code == 404
    payload = dict(number="DOC-020", actor=NAME, action="pick")
    assert c.post("/api/user/radar/collection-choice", json=payload, headers=other).status_code == 404
    with ctx.db.user_db() as db:
        assert not db.execute("SELECT 1 FROM subscription_pool_items").fetchone()
    assert choice(c,"DOC-020").is_success


def test_existing_pool_conflict_window():
    import sqlite3
    from server.ingest.work_index import radar_conflicts
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE radar_catalogue(user_id, target, number, site, released, folded);
        CREATE TABLE subscription_pool_items(user_id, canonical_key, channel, decision);
        CREATE TABLE radar_subscriptions(user_id, kind, target_value, baseline_date);
        INSERT INTO subscription_pool_items VALUES(1, 'SNOS-109', 'actor_radar', 'pending');
        INSERT INTO radar_subscriptions VALUES(1, 'actor', 'actor', '2020-01-01');
        INSERT INTO radar_catalogue VALUES(1, 'actor', 'SNOS-109', 'one', '2024-12-27', 0);
        INSERT INTO radar_catalogue VALUES(1, 'actor', 'SNOS-109', 'two', '2025-01-14', 0);
    """)
    assert radar_conflicts(conn, 1) == set()
    conn.execute("UPDATE radar_catalogue SET released='2025-03-01' WHERE site='two'")
    assert radar_conflicts(conn, 1) == {"SNOS-109"}
