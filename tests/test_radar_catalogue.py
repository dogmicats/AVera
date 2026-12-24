"""Isolated end-to-end actor directory regressions."""
import pytest
from server.ai import radar_catalogue
from test_subscription_inventory import api, _catalog, _source
from test_radar_participation import NAME, prepare, check, catalogues
from test_radar_continuity import source, run
from server.ai.radar_catalogue import project


def listing(client, **filters):
    response = client.get("/api/v1/radar/catalogue", params={"name": NAME, **filters})
    assert response.status_code == 200
    return response.json()


def test_reissue_and_number_variants_use_library_and_choices(api, monkeypatch):
    client, ctx = api
    radar, _ = prepare(ctx, monkeypatch)
    iid = _catalog(ctx, "ABP-950")
    _source(ctx, iid, "owned")
    with ctx.db.user_db() as conn:
        radar_catalogue.store(conn, 1, NAME, [
            ("ABP950BOD", "r18dev_local", "edition", "2025-01-01", 0, ""),
            ("R670", "avbase", "R670", "2025-01-01", 0, ""),
        ], "now")
        conn.execute("INSERT INTO radar_items(user_id,kind,canonical_key,actor_key,source,meta_json,state,updated_at) "
                     "VALUES(1,'actor','R-670',?,'test','{}','ignored','now')", (NAME,))
    rows = {row["number"]: row for row in listing(client)["items"]}
    assert rows["ABP950BOD"]["state"] == "folded" and rows["ABP950BOD"]["owned"]
    assert rows["R670"]["state"] == "ignored"


def test_old_catalogue_not_notifications(api, monkeypatch):
    client, ctx = api
    r, aid = prepare(ctx, monkeypatch)
    fetch = catalogues([])
    def old(*args, **kwargs):
        code, body = fetch(*args, **kwargs)
        return code, body.replace("2026-12-09", "2019-04-20")
    monkeypatch.setattr(r, "_http_fetch", old)
    assert listing(client)["total"] == 0
    assert client.get("/api/v1/radar/catalogue", params={"name": "other"}).status_code == 404
    check(r, ctx)
    data = listing(client, view="history", limit=2)
    assert data["matched"] == data["total"] == 6 and len(data["items"]) == 2
    assert data["sites"]["javdb"]["unique"] == 2
    assert data["sites"]["javbus"]["count"] == 3
    assert len(listing(client, q="ipx202")["items"][0]["sources"]) == 3
    assert listing(client, site="avbase")["matched"] == 2
    iid = _catalog(ctx, "TEST-003")
    _source(ctx, iid, "test", online=False)
    other = _catalog(ctx, "LOCAL-101")
    _source(ctx, other, "other")
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO item_actors(item_id,actor_id) VALUES (?,?)", (other, aid))
    assert listing(client, view="owned")["matched"] == 2
    monkeypatch.setattr(r, "_http_fetch", lambda *a, **kw: (503, ""))
    check(r, ctx)
    assert listing(client, view="history")["matched"] == 5
    with ctx.db.user_db() as db:
        for table in ("radar_items", "subscription_pool_items", "download_tasks"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
        db.execute("UPDATE radar_catalogue SET user_id=2 WHERE site='javdb'")
    assert listing(client, site="javdb")["matched"] == 0
    with ctx.db.user_db() as db:
        db.execute("DELETE FROM radar_subscriptions WHERE user_id=1")
        assert not db.execute("SELECT 1 FROM radar_catalogue WHERE user_id=1").fetchone()
        assert db.execute("SELECT 1 FROM radar_catalogue WHERE user_id=2").fetchone()


def test_legacy_tail_then_recover_prefix(api, monkeypatch):
    client, ctx = api
    from test_radar_continuity import NAME as actor
    r = ctx.search_curate
    r.upsert_radar_subscription(kind="actor", target_value=actor, mode="new_only",
                                baseline_date="2026-12-06", fetch_avwiki=False)
    sub = r.list_radar_subscriptions()["items"][0]
    sub["_resume"] = {actor: {"avbase": dict(page=5, numbers=["DOC-0120"], count=120)}}
    r._record_radar_poll(sub, 1, 120, "old", 0, {"avbase"})
    pages = source(r, monkeypatch, 164)
    assert run(r)["coverage"]["prefix_missing"]
    pages.clear()
    run(r)
    assert pages == [1, 2, 3, 4, 5, 6]
    assert listing(client, name=actor)["counts"]["history"] == 164
    pages.clear()
    run(r)
    assert pages == [1]
    assert listing(client, name=actor)["matched"] == 164


def test_ambiguous_dates_numbers_and_manual_decisions():
    rows = [(n, "r18dev_local", n, "2020-01-01", n == "D-12", "2026-12-15")
            for n in ["AA-012", "B-12", "C-12", "D-12", "E-12", "F-12"]]
    rows.append(("B-12", "javdb", "", "2021-01-01", False, ""))
    counts, sites, _ = project(rows, {"AA-12": {1}, "C-12": {2, 3}}, {"D-12": "legit", "E-12": "ignored"},
                               {"F-12"}, "2026-10-01")
    assert counts == {"review": 2, "owned": 1, "history": 1, "ignored": 2}
    assert sites["r18dev_local"]["behind"] and sites["r18dev_local"]["unique"] == 5


def test_conflicting_offline_numbers_never_dispatched(api, monkeypatch):
    client, ctx = api
    r, aid = prepare(ctx, monkeypatch)
    monkeypatch.setattr(r, "_http_fetch", catalogues([]))

    class Index:
        ready = True

        def works_by_actress(self, *args, unresolved, **kwargs):
            unresolved.append(("number", "MISMATCH-100"))
            return [dict(dvd_id=k, release_date="2025-04-09") for k in ("DUPE-012", "DUPE012")]

        def state(self):
            return {"version": "2026-12-15"}

    monkeypatch.setattr(ctx.scraper, "r18", Index())
    check(r, ctx)
    assert listing(client, view="review")["matched"] == 2
    with ctx.db.user_db() as db:
        for table in ("radar_items", "subscription_pool_items"):
            assert not db.execute(f"SELECT 1 FROM {table} WHERE canonical_key IN ('DUPE-012','MISMATCH-100')").fetchone()
        assert not db.execute("SELECT 1 FROM download_tasks").fetchone()


@pytest.mark.parametrize("event", ["disable", "delete", "unsubscribe"])
def test_inflight_revoke_has_no_late_side_effects(api, monkeypatch, event):
    _, ctx = api
    radar, _ = prepare(ctx, monkeypatch)
    original = catalogues([])
    changed = False

    def fetch(url, **kwargs):
        nonlocal changed
        if not changed:
            with ctx.db.user_db() as db:
                if event == "unsubscribe":
                    db.execute("DELETE FROM radar_subscriptions")
                    db.execute("DELETE FROM radar_follows")
                elif event == "disable":
                    db.execute("UPDATE users SET is_disabled=1 WHERE id=1")
                else:
                    db.execute("DELETE FROM users WHERE id=1")
            changed = True
        return original(url, **kwargs)

    monkeypatch.setattr(radar, "_http_fetch", fetch)
    radar._worker_running = True
    radar.start_radar_sync_bg(pool_service=ctx.pool)
    radar._sync_batch_bg()
    assert changed
    with ctx.db.user_db() as db:
        for table in ("radar_catalogue", "radar_checks", "radar_items", "subscription_pool_items", "download_tasks"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table


def test_existing_unresolved_number_does_not_reenter_via_a_different_site(api, monkeypatch):
    client, ctx = api
    radar, _ = prepare(ctx, monkeypatch)
    with ctx.db.user_db() as conn:
        radar_catalogue.store(conn, 1, NAME, [("TEST-001", "r18dev_local", "", "", -1, "2026-12-15")], "now")
    ctx.pool.update_channel_config("actor_radar", {"dispatch_mode": "auto_push",
                                                  "auto_push_filters": {"require_links": False}})
    monkeypatch.setattr(radar, "_http_fetch", catalogues([]))
    check(radar, ctx)
    assert {x["number"] for x in listing(client, view="review")["items"]} == {"TEST-001"}
    with ctx.db.user_db() as db:
        for table in ("radar_items", "subscription_pool_items", "download_tasks"):
            assert not db.execute(f"SELECT 1 FROM {table} WHERE canonical_key='TEST-001'").fetchall(), table


def test_unambiguous_number_from_canonical_only_is_visible_but_fingerprints_are_not(api, monkeypatch):
    client, ctx = api
    _, aid = prepare(ctx, monkeypatch)
    for key in ("DEMO-021", "FP-1234", "unknown:item"):
        item = _catalog(ctx, key)
        _source(ctx, item, key, online=False)
        with ctx.db.catalog_db() as conn:
            conn.execute("UPDATE catalog_items SET number='' WHERE id=?", (item,))
            conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (item, aid))
    data = listing(client)
    assert [r["number"] for r in data["items"]] == ["DEMO-021"]
    assert data["in_inventory"] == 1


def test_source_failure_never_turns_ambiguous_years_into_a_recent_release(api, monkeypatch):
    client, ctx = api
    radar, _ = prepare(ctx, monkeypatch)
    with ctx.db.user_db() as conn:
        radar_catalogue.store(conn, 1, NAME, [("TEST-001", "javbus", "Sample", "2019-01-03", 0, "")], "now")
    monkeypatch.setattr(radar, "_http_fetch", catalogues([]))
    check(radar, ctx)
    assert "TEST-001" in {r["number"] for r in listing(client, view="review")["items"]}
    with ctx.db.user_db() as db:
        for table in ("radar_items", "subscription_pool_items", "download_tasks"):
            assert not db.execute(f"SELECT 1 FROM {table} WHERE canonical_key='TEST-001'").fetchall(), table


def test_existing_account_metadata_survives_failed_poll_record(api, monkeypatch):
    _, ctx = api
    radar, _ = prepare(ctx, monkeypatch)
    rule = radar.list_radar_subscriptions()["items"][0]
    radar._record_radar_poll(rule, 1, 5, "", 0, {"avbase"})
    with ctx.db.user_db() as db:
        prior = tuple(db.execute("SELECT * FROM radar_checks").fetchone())
        db.execute("CREATE TRIGGER abort_check BEFORE UPDATE ON radar_checks "
                   "BEGIN SELECT RAISE(ABORT,'controlled rejection'); END")
    rule["_catalogue"] = [("DEMO-021", "avbase", "Sample", "2011-01-05", 0, "")]
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        radar._record_radar_poll(rule, 1, 7, "", 0, {"avbase"})
    with ctx.db.user_db() as db:
        assert tuple(db.execute("SELECT * FROM radar_checks").fetchone()) == prior
        assert not db.execute("SELECT 1 FROM radar_catalogue").fetchall()
        db.execute("DROP TRIGGER abort_check")
    radar._record_radar_poll(rule, 1, 7, "", 0, {"avbase"})
    with ctx.db.user_db() as db:
        assert db.execute("SELECT number FROM radar_catalogue").fetchone()[0] == "DEMO-021"


def test_conflicting_years_after_baseline_keep_reminder_without_dispatch(api, monkeypatch):
    client, ctx = api
    radar, _ = prepare(ctx, monkeypatch)
    with ctx.db.user_db() as conn:
        radar_catalogue.store(conn, 1, NAME, [("TEST-001", "javbus", "Sample", "2025-01-03", 0, "")], "now")
    ctx.pool.update_channel_config("actor_radar", {"dispatch_mode": "auto_push",
                                                   "auto_push_filters": {"require_links": False}})
    monkeypatch.setattr(radar, "_http_fetch", catalogues([]))
    check(radar, ctx)
    check(radar, ctx)
    assert "TEST-001" in {r["number"] for r in listing(client, view="review")["items"]}
    with ctx.db.user_db() as db:
        assert db.execute("SELECT COUNT(*) FROM radar_items WHERE canonical_key='TEST-001'").fetchone()[0] == 1
        for table in ("subscription_pool_items", "download_tasks"):
            assert not db.execute(f"SELECT 1 FROM {table} WHERE canonical_key='TEST-001'").fetchall(), table


def test_directory_upgrade_fails_closed_then_retries_without_losing_user_data(tmp_path):
    import sqlite3
    import pytest
    from server.db.connection import DatabaseManager, SchemaUpgradeError
    from server.db.schema import USER_MIGRATIONS
    db = DatabaseManager(tmp_path/"store", tmp_path/"history")
    prior = [m for m in USER_MIGRATIONS if m[0] <= 43]
    current = next(m for m in USER_MIGRATIONS if m[0] == 44)
    assert db.init_and_migrate(user_migrations=prior)["user_version"] == 43
    with db.user_db() as conn:
        conn.execute("CREATE TABLE interrupted_preflight(value TEXT)")
        conn.execute("INSERT INTO interrupted_preflight VALUES('keep')")
    with pytest.raises(SchemaUpgradeError):
        db.init_and_migrate(user_migrations=prior+[(44, current[1], current[2]+"SELECT * FROM not_a_table;")])
    with db.user_db() as conn:
        assert conn.execute("SELECT * FROM interrupted_preflight").fetchone()[0] == "keep"
        assert conn.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 43
        assert not conn.execute("SELECT 1 FROM sqlite_schema WHERE name LIKE 'radar_catalogue%'").fetchall()
        # A process exit after DDL and before the version marker cannot call the backup handler.
        conn.executescript(current[2])
        conn.rollback()
        assert not conn.execute("SELECT 1 FROM sqlite_schema WHERE name LIKE 'radar_catalogue%'").fetchall()
    assert db.init_and_migrate(user_migrations=prior+[current])["user_version"] == 44
    with db.user_db() as db1:
        db1.execute("INSERT INTO radar_catalogue VALUES(1,'sample','S-001','avbase','','',0,'','')")
    assert db.init_and_migrate(user_migrations=prior+[current])["user_version"] == 44
    with db.user_db() as db1:
        assert db1.execute("SELECT COUNT(*) FROM radar_catalogue").fetchone()[0] == 1
        assert db1.execute("SELECT * FROM interrupted_preflight").fetchone()[0] == "keep"
        assert db1.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    snapshots=list((tmp_path/"history").glob("pre_upgrade_user_v43_*.db"))
    assert snapshots
    from contextlib import closing
    with closing(sqlite3.connect(snapshots[0].as_uri()+"?mode=ro",uri=True)) as prior_copy:
        assert prior_copy.execute("SELECT * FROM interrupted_preflight").fetchone()[0] == "keep"
        assert prior_copy.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 43


def test_bonus_original_and_release_windows():
    from server.ai.search_and_curate import radar_work_key
    rows = [("SNOS-109", "javdb", "regular", "2024-12-27", 0, ""),
            ("SNOS-109", "javbus", "regular", "2025-01-14", 1, ""),
            ("TKSNOS-109", "r18dev_local", "bonus", "2025-01-14", 1, "")]
    keys = {row[0]: radar_work_key(row[0]) for row in rows}
    counts, _, items = project(rows, {}, {}, set(), "2020-01-01", work_keys=keys)
    assert counts == {"recent": 1}
    assert len(items) == 1 and items[0]["number"] == "SNOS-109"
    assert set(items[0]["sources"]) == {"javdb", "javbus", "r18dev_local"}
    rows[1] = ("SNOS-109", "javbus", "regular", "2025-03-01", 0, "")
    assert project(rows, {}, {}, set(), "2020-01-01", work_keys=keys)[0] == {"review": 1}


def test_actor_aliases_link_only_unambiguous_local_actor(api, monkeypatch):
    client, ctx = api
    _, aid = prepare(ctx, monkeypatch)
    iid = _catalog(ctx, "ALIAS-123")
    _source(ctx, iid, "alias", online=False)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE actors SET canonical_name=?,aliases_json=? WHERE id=?",
                     ("\u4e09\u7530\u771f\u9234", '["other alias"]', aid))
        conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (iid, aid))
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE radar_subscriptions SET aliases_json=? WHERE target_value=?",
                     ('["\u4e09\u7530\u771f\u94c3"]', NAME))
    assert any(row["number"] == "ALIAS-123" and row["owned"] for row in listing(client)["items"])


def test_release_conflict_boundary_in_existing_and_incoming_facts():
    import sqlite3
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE radar_catalogue(user_id, target, number, site, released, folded)")
    conn.execute("INSERT INTO radar_catalogue VALUES(1,'actor','SNOS-109','javdb','2024-12-27',0)")
    incoming = [("SNOS-109", "javbus", "regular", "2025-01-14", 0, "")]
    assert radar_catalogue.hold_for_review(conn, 1, "actor", incoming, set(), "2020-01-01") == (set(), set())
    assert not radar_catalogue._date_conflict({"2024-12-01", "2025-01-30"})
    assert radar_catalogue._date_conflict({"2024-12-01", "2025-01-31"})


def test_retail_stale_and_source_consensus(api, monkeypatch):
    client, ctx = api
    prepare(ctx, monkeypatch)
    with ctx.db.user_db() as conn:
        radar_catalogue.store(conn, 1, NAME, [
            ("SONE-123", "avbase", "\u3010FANZA\u9650\u5b9a\u3011\u751f\u5199\u771f3\u679a\u4ed8\u304d", "2025-01-01", 1, ""),
            ("IPZZ-456", "avbase", "8\u6642\u9593BEST", "2025-01-01", 1, ""),
            ("IPZZ-456", "javdb", "regular", "2025-01-01", 0, ""),
            ("SONE-124", "avbase", "long runtime", "2025-01-01", 1, ""),
        ], "now")
    rows = {r["number"]: r for r in listing(client)["items"]}
    assert rows["SONE-123"]["state"] in ("recent", "history")
    assert rows["IPZZ-456"]["state"] in ("recent", "history")
    assert rows["SONE-124"]["state"] == "folded"


def test_multi_alias_avbase_and_clean_product(api, monkeypatch):
    import json
    from urllib.parse import unquote
    _, ctx = api
    service = ctx.search_curate
    monkeypatch.setattr(service, "_provider_ok", lambda _: True)
    monkeypatch.setattr(service, "_provider_mark", lambda *a: None)
    _, names = service._catalog_actor_names("\u6d45\u91ce\u5fc3")
    assert "\u6d45\u91ce\u3053\u3053\u308d" in names and "\u6b4c\u91ce\u3053\u3053\u308d" in names
    def fetch(url, **kwargs):
        name = unquote(url).split("/talents/")[-1]
        number = {"\u6d45\u91ce\u3053\u3053\u308d": "SONE-123", "\u6b4c\u91ce\u3053\u3053\u308d": "IPZZ-456"}.get(name)
        if not number:
            return 404, ""
        work = {"work_id": number, "title": "main", "products": [
            {"title": "\u30d6\u30eb\u30fc\u30ec\u30a4", "image_url": "bad"},
            {"title": "digital", "image_url": "good"}]}
        return 200, '<script id="__NEXT_DATA__">' + json.dumps({"props":{"pageProps":{"total":1,"works":[work]}}}) + '</script>'
    monkeypatch.setattr(service, "_http_fetch", fetch)
    items, error = service._fetch_avbase_actor(0, "\u6d45\u91ce\u5fc3", set(), {}, candidate_names=names)
    assert not error
    assert {x["number"] for x in items} == {"SONE-123", "IPZZ-456"}
    assert all(x["title"] == "main" and x["cover"] == "good" for x in items)


def test_javdatabase_skips_missing_anchors():
    from types import SimpleNamespace
    from server.ai.fanza_catalogue import read_directory
    class Adapter:
        def is_enabled(self): return True
        def applies_to(self, code): return True
        def product(self, code):
            if code == "SONE-999": raise ValueError("404")
            return None, {"profile"}
        def directory(self, *args, **kwargs): return [{"number": "SONE-001"}], False, 0
    service = SimpleNamespace(scraper=SimpleNamespace(_adapters={"javdatabase": Adapter()}),
                              _provider_ok=lambda _: True, _provider_mark=lambda *args: None)
    sample = {"statuses": {}, "problems": {}}
    result = read_directory(service, "actor", {"SONE-999", "SONE-998", "SONE-997"}, {}, True, sample, set())
    assert result[0]["number"] == "SONE-001" and sample["statuses"]["javdatabase"] == "checked"


def test_unmerged_alias_actors_include_both_local_works(api, monkeypatch):
    import json
    client, ctx = api
    _, first = prepare(ctx, monkeypatch, alias="Stage Name")
    with ctx.db.user_db() as c:
        c.execute("UPDATE radar_subscriptions SET aliases_json=? WHERE target_value=?", (json.dumps(["Stage Name"]), NAME))
    a, b = _catalog(ctx, "SONE-101"), _catalog(ctx, "SONE-102")
    _source(ctx, a, "one")
    _source(ctx, b, "two")
    with ctx.db.catalog_db() as c:
        second = c.execute("INSERT INTO actors(canonical_name,aliases_json,updated_at) VALUES(?,?,?)",
                           ("Stage Name", "[]", "now")).lastrowid
        c.executemany("INSERT INTO item_actors(item_id,actor_id) VALUES (?,?)", [(a, first), (b, second)])
    assert {r["number"] for r in listing(client, view="owned")["items"]} == {"SONE-101", "SONE-102"}


def test_javdb_section_header_alias(api, monkeypatch):
    from test_radar_participation import dbpage
    _, ctx = api
    service = ctx.search_curate
    monkeypatch.setattr(service, "_provider_ok", lambda _: True)
    monkeypatch.setattr(service, "_provider_mark", lambda *a: None)
    html = '<h2 class="actor-section-name">Other / \u6b4c\u91ce\u3053\u3053\u308d</h2>' + dbpage("SONE-123")
    monkeypatch.setattr(service, "_http_fetch", lambda *a, **kw: (200, html))
    items, error = service._fetch_javdb_actor(0, "\u6d45\u91ce\u5fc3", set(), {"javdb_id":"ABC"},
                                              candidate_names=["\u6d45\u91ce\u5fc3", "\u6b4c\u91ce\u3053\u3053\u308d"])
    assert not error and items[0]["number"] == "SONE-123"
