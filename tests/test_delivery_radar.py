"""The same subscriptions must work from automatic, manual and multi-user paths."""
from __future__ import annotations

import threading
import time

import pytest

from server.app import create_app
from server.db.connection import DatabaseManager
from server.db.schema import USER_MIGRATIONS
from test_multi_user_rbac import _make_settings


@pytest.fixture
def ctx(tmp_path):
    return create_app(_make_settings(tmp_path)).state.ctx


def catalogue(prefix, label="Example"):
    return f'<div class="section-container"><a class="box" href="/{prefix}/abc"><strong>{label}</strong></a></div>'


def results(*numbers, more=False, title="Example"):
    body = "".join(
        f'<div class="item"><a href="/v/{i}" title="{title}"><strong>{n}</strong>'
        '<span>2026-12-01</span></a></div>' for i, n in enumerate(numbers)
    )
    return '<div class="movie-list">' + body + '</div>' + ('<a rel="next">Next</a>' if more else '')


@pytest.mark.parametrize("kind,query,prefix", [
    ("studio", "maker", "makers"), ("series", "series", "series"),
    ("director", "director", "directors"), ("keyword", "all", ""),
])
def test_each_subscription_uses_its_own_public_catalogue(ctx, monkeypatch, kind, query, prefix):
    service = ctx.search_curate
    rule = service.upsert_radar_subscription(kind=kind, target_value="Example", mode="full_backfill")["subscription"]
    requested = []
    def fetch(url):
        requested.append(url)
        if f"q=Example&f={query}" in url:
            if prefix:
                return 200, catalogue(prefix)
            return 200, results("ONE-001") + results("BAD-001", title="Unrelated")
        if prefix and url.endswith(f"/{prefix}/abc"):
            return 200, results("ONE-001")
        raise AssertionError("unexpected category")
    monkeypatch.setattr(service, "_http_fetch", fetch)
    for added in (1, 0):
        response = service.poll_followed_actors(pool_service=ctx.pool)
        assert response["ok"] and response["enqueued_to_pool"] == added
        item, = service.get_radar_feed()["regular_items"]
        assert item["kind"] == kind and item["canonical_key"] == "ONE-001"
        status, = service.list_radar_subscriptions()["items"]
        assert status["last_sync"] and status["last_status"] == "ok"
        assert status["last_fetched"] == 1 and status["last_added"] == added
    assert all("actor" not in url for url in requested)
    assert service.delete_radar_subscription(rule["id"])["deleted"]
    assert service.poll_followed_actors(pool_service=ctx.pool)["actors_checked"] == 0


def test_partial_recovery_valid_empty_and_no_accidental_match(ctx, monkeypatch):
    service = ctx.search_curate
    service.upsert_radar_subscription(kind="series", target_value="Example", mode="full_backfill")
    phase = "ambiguous"
    def fetch(url):
        if "/search?" in url:
            if phase == "ambiguous":
                return 200, catalogue("series", "Example Two") + catalogue("series", "Example Three")
            return 200, catalogue("series")
        if phase == "empty":
            return 200, "<div>沒有相關影片</div>"
        if phase == "blocked":
            return 200, "<html>登入 | JavDB</html>"
        if "?page=2" in url:
            if phase == "partial":
                return 503, ""
            return 200, results("TWO-002")
        return 200, results("ONE-001", more=True)
    monkeypatch.setattr(service, "_http_fetch", fetch)
    def run():
        return service.poll_followed_actors(pool_service=ctx.pool)
    def status():
        return service.list_radar_subscriptions()["items"][0]
    assert not run()["ok"] and not status()["last_sync"]
    phase = "partial"
    part = run()
    assert part["partial"] and part["enqueued_to_pool"] == 1
    assert not status()["last_sync"] and status()["last_fetched"] == 1
    phase = "complete"
    assert run()["enqueued_to_pool"] == 1
    assert status()["last_sync"] and status()["last_fetched"] == 2
    assert run()["enqueued_to_pool"] == 0
    before = status()["last_sync"]
    phase = "blocked"
    assert not run()["ok"] and status()["last_sync"] == before
    phase = "empty"
    assert run()["ok"] and status()["last_status"] == "ok" and status()["last_fetched"] == 0


def test_accounts_do_not_share_results_decisions_or_retry_queue(ctx, monkeypatch):
    service = ctx.search_curate
    service.follow_actor("Alice", user_id=1)
    service.upsert_radar_subscription(kind="studio", target_value="Alice", user_id=2, mode="full_backfill")
    service.poll_followed_actors(fetcher=lambda name: [{"number":"DEMO-123"}], user_id=1, pool_service=ctx.pool)
    assert not service.get_radar_feed(user_id=2)["regular_items"]
    assert service.set_radar_state("DEMO-123", "ignored", user_id=2)["updated"] == 0
    gate, release = threading.Event(), threading.Event()
    def load(kind, name, full, known, cursor):
        gate.set()
        assert release.wait(5)
        return [{"number": "DEMO-123"}], ""
    monkeypatch.setattr(service, "_target_releases", load)
    service.start_radar_sync_bg(pool_service=ctx.pool, user_id=2)
    try:
        assert gate.wait(5)
        assert service.sync_state(2)["current_actor"] == "Alice"
        assert not service.sync_state(1)["running"] and not service.sync_state(1)["current_actor"]
        assert service.start_radar_sync_bg(pool_service=ctx.pool, user_id=2)["sync_state"]["total"] == 1
    finally:
        release.set()
    end = time.monotonic() + 5
    while service.sync_state(2)["running"] and time.monotonic() < end:
        time.sleep(.01)
    assert service.sync_state(2)["last_status"] == "ok"
    assert service.set_radar_state("DEMO-123", "ignored", user_id=2)["updated"] == 1
    assert not service.get_radar_feed(user_id=2)["regular_items"]
    assert len(service.get_radar_feed(user_id=1)["regular_items"]) == 1
    with ctx.db.user_db() as conn:
        assert {row[0] for row in conn.execute("SELECT user_id FROM subscription_pool_items")} == {1, 2}


def test_unsubscribe_while_loading_a_non_actor_and_alias_partial(ctx, monkeypatch):
    service = ctx.search_curate
    rule = service.upsert_radar_subscription(kind="series", target_value="Series")["subscription"]
    def fetch(name):
        service.delete_radar_subscription(rule["id"])
        return [{"number":"DEMO-999"}]
    assert not service.poll_followed_actors(fetcher=fetch, pool_service=ctx.pool)["enqueued_to_pool"]
    service.upsert_radar_subscription(kind="actor", target_value="A", fetch_avwiki=False)
    with ctx.db.user_db() as conn:
        conn.execute("""UPDATE radar_subscriptions SET aliases_json='["B"]'""")
    def check(name):
        if name == "B":
            raise OSError("private test detail")
        return [{"number":"DEMO-888"}]
    result = service.poll_followed_actors(fetcher=check, pool_service=ctx.pool)
    assert result["partial"] and result["failed_checks"] == 1
    rule, = service.list_radar_subscriptions()["items"]
    assert "private" not in rule["last_error"] and rule["last_sync"] == ""
    assert service.poll_followed_actors(fetcher=lambda name: [{"number":"DEMO-888"}],
                                         pool_service=ctx.pool)["enqueued_to_pool"] == 0
    items = service.get_radar_feed()["regular_items"]
    assert len(items) == 1 and items[0]["actor_key"] == "A"


@pytest.mark.parametrize("account_count", [1, 2])
def test_upgrade_preserves_unattributed_rows_without_exposing_other_profiles(tmp_path, account_count):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate(user_migrations=[m for m in USER_MIGRATIONS if m[0] <= 10])
    with db.user_db() as conn:
        for i in range(account_count):
            conn.execute("INSERT INTO users(username,password_hash,salt,created_at,updated_at) VALUES(?, '', '', 't','t')",
                         (f"local{i}",))
        conn.execute("INSERT INTO radar_items(canonical_key,actor_key,state,updated_at) VALUES('AB-001','test','ignored','t')")
        conn.execute("INSERT INTO radar_follows(user_id,actor_key,created_at,last_sync) VALUES(1,'test','t','old')")
    db.init_and_migrate()
    db.init_and_migrate()
    with db.user_db() as conn:
        assert [tuple(r) for r in conn.execute("SELECT user_id,state FROM radar_items")] == [(1 if account_count == 1 else 0,"ignored")]
        assert conn.execute("SELECT last_sync FROM radar_checks").fetchone()[0] == "old"
    assert list((tmp_path/"backups").glob("pre_upgrade_user_v10_*.db"))


def test_nightly_work_is_account_scoped_and_does_not_run_every_minute(ctx):
    import datetime as dt
    service = ctx.search_curate
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO users(username,password_hash,salt,created_at,updated_at,is_disabled) VALUES(?, '', '', 't','t',?)",
                         [("u1",0),("u2",0),("disabled",1)])
    for uid in (1,2,3):
        service.follow_actor("Alice", user_id=uid)
    now = dt.datetime.now(dt.timezone.utc)
    assert set(service.due_radar_users(now)) == {1,2}
    service.poll_followed_actors(user_id=1, fetcher=lambda name: [])
    def failure(name):
        raise OSError()
    service.poll_followed_actors(user_id=2, fetcher=failure)
    assert not service.due_radar_users(now + dt.timedelta(minutes=2))
    assert service.due_radar_users(now + dt.timedelta(hours=2)) == [2]
    assert set(service.due_radar_users(now + dt.timedelta(hours=13))) == {1,2}


def test_multi_match_keeps_reasons_and_one_decision(ctx):
    service = ctx.search_curate
    service.follow_actor("Actor")
    for kind in ("studio", "series", "keyword"):
        service.upsert_radar_subscription(kind=kind, target_value="Example", mode="full_backfill")
    result = service.poll_followed_actors(fetcher=lambda name: [{"number":"XX-777","title":"Example"}],
                                          pool_service=ctx.pool)
    assert result["ok"] and result["enqueued_to_pool"] == 1
    row, = service.get_radar_feed()["regular_items"]
    assert {r["kind"] for r in row["matches"]} == {"actor", "studio", "series", "keyword"}
    assert service.set_radar_state("XX-777", "ignored")["updated"] == 4
    assert not service.get_radar_feed()["regular_items"]


def test_long_catalogue_preserves_progress_across_restarts(ctx, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    service = ctx.search_curate
    service.upsert_radar_subscription(kind="keyword", target_value="Example", mode="full_backfill")
    requests = []
    def fetch(url):
        page = int(parse_qs(urlsplit(url).query).get("page", [1])[0])
        requests.append(page)
        return 200, results(f"EX-{page:03d}", more=page < 8)
    monkeypatch.setattr(service, "_http_fetch", fetch)
    for expected in ([1, 2, 3, 4], [1, 4, 5, 6], [1, 6, 7, 8]):
        result = service.poll_followed_actors(pool_service=ctx.pool)
        assert requests == expected
        rule, = service.list_radar_subscriptions()["items"]
        assert bool(rule["last_sync"]) == (expected[-1] == 8) == result["ok"]
        requests.clear()
    assert len(service.get_radar_feed()["regular_items"]) == 8
    assert service.poll_followed_actors(pool_service=ctx.pool)["enqueued_to_pool"] == 0
    assert requests == [1]


def test_creator_real_pipeline_uses_only_configured_sources_and_owner(ctx, monkeypatch):
    import json
    from types import SimpleNamespace
    from server.api.v1.m3_router import _set_creator_subscription
    from server.domains.creators import creator_subscription_ids
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO users(username,password_hash,salt,created_at,updated_at) VALUES(?, '', '', 't','t')",
                         [("first",),("second",)])
    with ctx.db.catalog_db() as conn:
        conn.execute("""INSERT INTO actors(canonical_name,aliases_json,social_handle,updated_at)
                     VALUES('Casey','["Alias"]','@handle','t')""")
    service = ctx.search_curate
    _set_creator_subscription(ctx, 1, "Casey", True, 1)
    with ctx.db.user_db() as conn:
        assert creator_subscription_ids(conn, 1) == {1}
        assert creator_subscription_ids(conn, 2) == set()
    assert service.list_radar_subscriptions(user_id=2)["items"] == []
    monkeypatch.delenv("AVERA_CREATOR_SNIFF_INDEXERS", raising=False)
    assert not service.poll_followed_actors(pool_service=ctx.pool)["ok"]
    rule, = service.list_radar_subscriptions()["items"]
    assert "来源" in rule["last_error"] and not rule["last_sync"]
    queries = []
    def feed(payload):
        queries.extend(payload["queries"])
        return [{"title":"Casey sample", "uri":"https://example.invalid/sample"},
                {"title":"Casey sample", "uri":"https://example.invalid/sample#ref"}]
    monkeypatch.setattr(ctx.plugins, "_loaded_modules", {"example":SimpleNamespace(sniff_creator_resources=feed)})
    assert service.poll_followed_actors(pool_service=ctx.pool)["enqueued_to_pool"] == 1
    assert set(queries) == {"Casey","Alias","handle"}
    row, = service.get_radar_feed()["regular_items"]
    assert row["kind"] == "creator" and row["canonical_key"].startswith("CR-")
    with ctx.db.user_db() as conn:
        key, meta = conn.execute("SELECT canonical_key,meta_json FROM subscription_pool_items WHERE decision='pending'").fetchone()
        assert key == row["canonical_key"]
        assert json.loads(meta)["links"] == ["https://example.invalid/sample"]
    _set_creator_subscription(ctx, 1, "Casey", False, 1)
    assert not service.list_radar_subscriptions()["items"]
    assert not service.poll_followed_actors(pool_service=ctx.pool)["actors_checked"]


def test_anime_counts_only_episodes_with_accessible_sources(ctx):
    import httpx
    from test_subscription_inventory import _catalog, _source
    def source(req):
        if req.url.path.endswith("/search/subjects"):
            return httpx.Response(200,json={"data":[{"id":123,"name":"Example","eps":3}]})
        assert req.url.path.endswith("/episodes") and req.url.params["subject_id"] == "123"
        return httpx.Response(200,json={"total":3,"data":[
            {"id":i,"name":f"Episode {i}", "sort": i, "airdate":"2026-01-01"} for i in (1,2,3)
        ]})
    ctx.creator_enrichment._transport = httpx.MockTransport(source)
    service = ctx.search_curate
    service.upsert_radar_subscription(kind="anime", target_value="Example", mode="full_backfill")
    def episode(n, has_file):
        iid = _catalog(ctx, f"ROW-10{n}")
        with ctx.db.catalog_db() as conn:
            conn.execute("""UPDATE catalog_items SET content_type='anime', external_ids_json='{"bangumi":"123"}',
                         episode_no=? WHERE id=?""", (f"EP0{n}",iid))
        if has_file:
            _source(ctx, iid, f"sample{n}")
        return iid
    episode(1,True)
    second = episode(2,False)
    res = service.poll_followed_actors(pool_service=ctx.pool)
    assert res["ok"] and res["enqueued_to_pool"] == 2
    assert {r["canonical_key"] for r in service.get_radar_feed()["regular_items"]} == {"BGM-123-E2","BGM-123-E3"}
    _source(ctx, second,"sample2")
    snapshot = ctx.pool._inventory_snapshot(1,{"BGM-123-E2","BGM-123-E3"})
    assert set(snapshot) == {"BGM-123-E2"}
    owned, = [r for r in service.get_radar_feed()["regular_items"] if r["owned"]]
    assert owned["metadata_id"] == second and owned["canonical_key"] == "BGM-123-E2"
    assert service.poll_followed_actors(pool_service=ctx.pool)["enqueued_to_pool"] == 0



def test_actor_long_catalogue_resumes_after_network_and_page_budget(ctx, monkeypatch):
    import json
    from urllib.parse import urlsplit, parse_qs

    radar = ctx.search_curate
    radar.upsert_radar_subscription(kind="actor", target_value="演示演员", mode="full_backfill", fetch_avwiki=False)
    calls = []
    offline = True

    def fetch(url, **kw):
        if "/search?" in url or "/searchstar/" in url:
            return 200, "No results"
        assert "/talents/" in url
        p = int(parse_qs(urlsplit(url).query).get("page", ["1"])[0])
        calls.append(p)
        if offline and p == 6:
            return 503, ""
        data = {"props": {"pageProps": {"total": 17, "works": [
            {"work_id": f"SAMPLE-{p:03d}", "title": f"Example {p}"}
        ]}}}
        return 200, '<script id="__NEXT_DATA__">' + json.dumps(data) + '</script>'

    monkeypatch.setattr(radar, "_http_fetch", fetch)
    monkeypatch.setattr(radar, "_provider_ok", lambda _: True)
    monkeypatch.setattr(radar, "_enrich_r18dev", lambda _: None)

    def poll():
        calls.clear()
        return radar.poll_followed_actors(pool_service=ctx.pool)

    first = poll()
    assert calls == [1, 2, 3, 4, 5, 6] and not first["ok"]
    assert first["enqueued_to_pool"] == 5
    offline = False
    again = poll()
    assert calls == [1, *range(5, 14)] and not again["ok"]
    assert again["enqueued_to_pool"] == 8
    final = poll()
    assert calls == [1, *range(13, 18)] and final["ok"]
    assert final["enqueued_to_pool"] == 4
    assert poll()["enqueued_to_pool"] == 0 and calls == [1]


def test_western_known_actor_keeps_valid_source_when_second_fails(ctx, monkeypatch):
    from types import SimpleNamespace

    class Source:
        def __init__(self, name, failed):
            self.source_name = name
            self.last_network_error, self.last_response_invalid = failed, False

        def find_performers(self, name, **kwargs):
            return [{"name": "Similar", "external_id": "other"}, {"name": name, "external_id": "correct"}]

        def get_performer_scenes(self, pid, *, page, per_page):
            assert pid == "correct"
            if self.last_network_error:
                return []
            return [{"scene_id": f"S-{i}", "studio": "Sample", "release_date": "2026-11-11",
                     "title": f"Title {i}", "source": self.source_name}
                    for i in range((page-1)*per_page, min(page*per_page, 53))]

    radar = ctx.search_curate
    src = [Source("stashdb", False), Source("fansdb", True)]
    monkeypatch.setattr(radar, "creator_enrichment", SimpleNamespace(_build_clients=lambda: {"stash_clients": src}))
    rows, error = radar._actor_releases(0, "Example Actor", set(), True, 12)
    assert len(rows) == 53 and error
    src[1].last_network_error = False
    rows, error = radar._actor_releases(0, "Example Actor", set(), True, 12)
    assert len(rows) == 53 and not error


def test_alias_discovery_cannot_follow_another_person_in_same_search_result(ctx):
    import httpx

    html = """<article><b>样本甲</b>（别名：原名甲、别号甲）</article>
              <article>样本乙（别名：混入乙）</article><aside>別名：推荐作品</aside>"""
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=html))
    radar = ctx.search_curate
    assert radar.lookup_avwiki_aliases("样本甲", transport=transport)["aliases"] == ["原名甲", "别号甲"]
    assert not radar.lookup_avwiki_aliases("样本", transport=transport)["aliases"]


def test_choice_from_either_entry_refresh_snooze_and_restore(ctx):
    radar = ctx.search_curate
    ck = "COURSE-278"
    radar.follow_actor("Course")
    def refresh():
        return radar.poll_followed_actors(fetcher=lambda _: [{"number": ck, "title": "Sample"}], pool_service=ctx.pool)
    assert refresh()["enqueued_to_pool"] == 1
    row, = ctx.pool.list_pool()["items"]
    assert row["channel"] == "actor_radar"
    def pool(state=""):
        return ctx.pool.list_pool(source_channel="actor_radar", state=state)["items"][0]["decision"]
    def feed():
        return [i["state"] for i in radar.get_radar_feed()["regular_items"]]
    assert radar.set_radar_state(ck, "wanted")["updated"] == 1
    assert pool() == "wanted" and feed() == ["wanted"]
    radar.set_radar_state(ck, "new")
    assert pool() == "new" and feed() == ["new"]
    ctx.pool.decide(row["id"], "defer")
    assert not refresh()["enqueued_to_pool"] and not feed() and pool() == "deferred"
    ctx.pool.decide(row["id"], "want")
    assert feed() == ["wanted"] and pool() == "wanted"
    # A separate hand-picked edition retains its request on a radar-only undo.
    ctx.pool.ingest_items([{"number": ck, "version_tags": ["4K"]}], source_channel="manual_mcp")
    manual, = ctx.pool.list_pool(source_channel="manual_mcp")["items"]
    ctx.pool.decide(manual["id"], "want")
    radar.set_radar_state(ck, "new")
    assert ctx.pool.list_pool(source_channel="manual_mcp")["items"][0]["decision"] == "wanted"
    radar.set_radar_state(ck, "ignored")
    assert pool("tombstoned") == "tombstoned" and not feed() and not refresh()["enqueued_to_pool"]
    ctx.pool.restore_tombstone(ck, user_id=2)
    assert pool("tombstoned") == "tombstoned" and not feed()
    ctx.pool.restore_tombstone(ck)
    assert pool() == "new" and feed() == ["new"]
    ctx.pool.decide(row["id"], "tombstone")
    assert not feed()
    ctx.pool.restore_tombstone(ck)
    assert feed() == ["new"]


def test_fulfilled_note_on_shared_item_is_not_a_public_comment(ctx):
    from test_subscription_inventory import _catalog, _source
    ck = "COURSE-297"
    ctx.pool.ingest_items([{"number": ck, "ingest_note": "private wish"}], source_channel="manual_mcp")
    _source(ctx, _catalog(ctx, ck), "shared")
    assert ctx.pool.reconcile_fulfilled() == 1
    assert [r["body"] for r in ctx.media_exp.list_item_comments(ck, user_id=1)] == ["private wish"]
    assert ctx.media_exp.list_item_comments(ck, user_id=2) == []
