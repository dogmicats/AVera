"""Actor catalogues, independent pagination and protected picks. All requests stay in-process."""
import json
from urllib.parse import urlsplit, parse_qs

import pytest

from test_actor_radar_multisource_and_r18_local import _rich_pack, install
from test_subscription_inventory import api

NAME = "样本演员"
ALIAS = "サンプル"


def av(*numbers):
    works = [dict(work_id=n, title=n, min_date="2026-12-09") for n in numbers]
    return '<script id="__NEXT_DATA__">' + json.dumps({"props": {"pageProps": {
        "works": works, "total": len(works)}}}) + '</script>'


def dbpage(*numbers, more=False):
    return '<div class="movie-list">' + ''.join(
        f'<div class="item"><strong>{n}</strong><span>2026-12-09</span></div>' for n in numbers
    ) + '</div>' + ('<a rel="next">下一页</a>' if more else '')


def buspage(*numbers, more=False):
    return ''.join(f'<a class="movie-box" href="/sample"><date>{n}</date><date>2026-12-09</date></a>'
                   for n in numbers) + ('<a href="/star/Y/2" id="next">下一頁</a>' if more else '')


def prepare(ctx, monkeypatch, alias=ALIAS):
    r = ctx.search_curate
    with ctx.db.catalog_db() as c:
        aid = c.execute("INSERT INTO actors(canonical_name,aliases_json,updated_at) VALUES(?,?,?)",
                        (NAME, json.dumps([alias]), "2026-12-12")).lastrowid
    r.upsert_radar_subscription(kind="actor", target_value=NAME, mode="new_only",
                                baseline_date="2020-01-01", fetch_avwiki=False)
    monkeypatch.setattr(r, "_enrich_r18dev", lambda _: None)
    return r, aid


def check(r, ctx):
    r._worker_running = True
    r.start_radar_sync_bg(pool_service=ctx.pool)
    r._sync_batch_bg()
    return r.list_radar_subscriptions()["items"][0]


def catalogues(calls, alias=ALIAS, *, bus_length=2, db_error=False):
    def fetch(url, **kw):
        u = urlsplit(url)
        calls.append(u.path)
        if u.path.startswith("/talents/"):
            return 200, av("IPX-202", "TEST-001")
        if u.path == "/search":
            if db_error:
                return 200, "登入 | JavDB"
            return 200, f'<a href="/actors/NO">非目标</a><a href="/actors/X"><strong>{alias}</strong></a>'
        if u.path.startswith("/searchstar/"):
            return 200, f'<a href="/star/Y"><img alt="{alias}"></a>'
        if u.path == "/actors/X":
            if parse_qs(u.query).get("page") == ["2"]:
                return 200, dbpage("TEST-003")
            return 200, dbpage("IPX-202", "TEST-002", more=True)
        if u.path.startswith("/star/Y"):
            p = 1 if u.path == "/star/Y" else int(u.path.split("/")[-1])
            return 200, buspage("IPX-202", f"BUS-{p:03d}", more=p < bus_length)
        raise AssertionError(u.path)
    return fetch


def test_all_sources_can_contribute_when_primary_succeeds(api, monkeypatch):
    c, ctx = api
    local = ctx.scraper.r18
    local.minimum = 1
    assert install(c, local, _rich_pack())["ready"]
    r, aid = prepare(ctx, monkeypatch, "桃乃木かな")
    calls = []
    monkeypatch.setattr(r, "_http_fetch", catalogues(calls, "桃乃木かな"))
    result = check(r, ctx)
    coverage = result["coverage"]
    assert result["last_status"] == "ok"
    assert coverage["counts"] == {"avbase": 2, "javdb": 3, "javbus": 3, "r18dev_local": 2}
    assert coverage["exclusive"] == {"avbase": 1, "javdb": 2, "javbus": 2, "r18dev_local": 1}
    assert coverage["unique"] == 7
    assert r._actor_source_hints(aid, NAME)["javdb_id"] == "X"
    assert r._actor_source_hints(aid, NAME)["javbus_id"] == "Y"
    assert "/star/Y/2" in calls
    calls.clear()
    again = check(r, ctx)
    assert not again["last_added"] and "/search" not in calls and "/star/Y/2" not in calls
    assert set(again["coverage"]["incremental_sources"]) == {"javdb", "javbus"}
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT count(*) FROM radar_items").fetchone()[0] == 7
        assert not conn.execute("SELECT 1 FROM download_tasks").fetchone()


def test_blocked_provider_never_halts_other_sources(api, monkeypatch):
    _, ctx = api
    r, _ = prepare(ctx, monkeypatch)
    calls = []
    monkeypatch.setattr(r, "_http_fetch", catalogues(calls, bus_length=8, db_error=True))
    result = check(r, ctx)
    assert "/star/Y/8" in calls and calls.count("/search") == 1
    assert result["coverage"]["problems"] == {"javdb": "login"}
    assert result["coverage"]["counts"]["javbus"] == 9
    assert not result["last_sync"]
    assert not result["coverage"]["next_pages"]


@pytest.mark.parametrize("html", [
    f'<a href="/actors/A">{NAME}</a><a href="/actors/B">{ALIAS}</a>',
    '<a href="/actors/A">不同姓名</a>',
    f'<a href="https://other.invalid/actors/X">{ALIAS}</a>',
    f'<a href="/actors/censored">{ALIAS}</a>',
])
def test_no_binding_without_unique_name(api, monkeypatch, html):
    _, ctx = api
    r, aid = prepare(ctx, monkeypatch)
    fetched = []
    def fetch(url, **kw):
        fetched.append(urlsplit(url).path)
        return 200, html
    monkeypatch.setattr(r, "_http_fetch", fetch)
    rows, error = r._fetch_javdb_actor(aid, NAME, set(), {}, candidate_names=[NAME, ALIAS])
    assert not rows and "身份" in error and "javdb_id" not in r._actor_source_hints(aid, NAME)
    assert set(fetched) == {"/search"}


def test_new_secondary_works_not_auto_dispatched(api, monkeypatch):
    _, ctx = api
    r, _ = prepare(ctx, monkeypatch)
    ctx.pool.update_channel_config("actor_radar", {"dispatch_mode": "auto_push",
                                                  "auto_push_filters": {"require_links": False}})
    def fetch(url, **kw):
        if "/talents/" in url:
            return 200, av()
        return catalogues([])(url, **kw)
    monkeypatch.setattr(r, "_http_fetch", fetch)
    for i in range(2):
        result = check(r, ctx)
        assert result["last_added"] == (5 if i == 0 else 0)
        with ctx.db.user_db() as conn:
            assert not conn.execute("SELECT 1 FROM subscription_pool_items WHERE decision='wanted'").fetchone()
            assert not conn.execute("SELECT 1 FROM download_tasks").fetchone()


def test_r18_duplicate_display_name_needs_independent_evidence(api):
    import sqlite3
    c, ctx = api
    local = ctx.scraper.r18
    local.minimum = 1
    assert install(c, local, _rich_pack())["ready"]
    with sqlite3.connect(local.index) as db:
        db.execute("INSERT INTO names(kind,id,value) VALUES('actress',999,'桃乃木かな')")
        db.execute("INSERT INTO actress_movies(actress_id,code) VALUES(999,'OTHER-111')")
    pending = []
    assert not local.works_by_actress(["桃乃木かな"], evidence={"IPX-101"}, unresolved=pending)
    assert pending == ["identity"]
    found = local.works_by_actress(["桃乃木かな"], evidence={"IPX-101", "IPX-202"})
    assert {x["dvd_id"] for x in found} == {"IPX-101","IPX-202"}
    assert not local.works_by_actress(["桃乃木かな"], evidence={"IPX-101","IPX-202","OTHER-111"})

def test_healthy_pages_do_not_restart_due_to_other_site_failure(api, monkeypatch):
    _, ctx = api
    r, _ = prepare(ctx, monkeypatch)
    calls = []
    monkeypatch.setattr(r, "_http_fetch", catalogues(calls, db_error=True))
    first = check(r, ctx)
    assert first["coverage"]["problems"] == {"javdb": "login"}
    calls.clear()
    again = check(r, ctx)
    assert "/star/Y/2" not in calls and "/search" in calls
    assert again["coverage"]["incremental"]
    assert again["coverage"]["incremental_sources"] == ["javbus"]


def test_local_miss_no_network_fanout(api, monkeypatch):
    client, ctx = api
    ctx.scraper.r18.minimum = 1
    assert install(client, ctx.scraper.r18, _rich_pack())["ready"]
    def blocked(*args, **kwargs):
        pytest.fail("local miss must not fan out")
    monkeypatch.setattr(ctx.search_curate, "_http_fetch", blocked)
    ctx.search_curate._enrich_r18dev({"number": "UNKNOWN-9000"})
