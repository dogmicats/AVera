"""Offline, real polling and worker. No live provider, downloads or filesystem media."""
import json
from urllib.parse import parse_qs, urlsplit
import pytest
from server.ai.radar_coverage import public
from test_delivery_radar import ctx
from test_subscription_inventory import api

NAME = "演示演员"


def source(radar, monkeypatch, total, *, error_at=None, date="2022-01-01"):
    pages = []

    def fetch(url, **kw):
        if "/search?" in url or "/searchstar/" in url:
            return 200, "No results"
        page = int(parse_qs(urlsplit(url).query).get("page", ["1"])[0])
        pages.append(page)
        if page == error_at:
            return 503, ""
        works = [dict(work_id=f"DOC-{i:04d}", title=f"Example {i}", min_date=date)
                 for i in range((page-1)*30+1, min(total,page*30)+1)]
        data = {"props": {"pageProps": {"total":total,"works":works}}}
        return 200, '<script id="__NEXT_DATA__">' + json.dumps(data) + '</script>'
    monkeypatch.setattr(radar, "_http_fetch", fetch)
    monkeypatch.setattr(radar, "_enrich_r18dev", lambda _:None)
    monkeypatch.setattr(radar, "_provider_ok", lambda _:True)
    return pages


def run(radar, mode="incremental"):
    rule = radar.list_radar_subscriptions()["items"][0]
    radar._sync_states[1] = dict(radar._new_sync_state(), running=True,total=1)
    radar._sync_queue.append(((1,"actor",NAME),rule,mode,None))
    radar._sync_batch_bg()
    return radar.list_radar_subscriptions()["items"][0]


def test_blocked_auxiliary_sources_keep_diagnostics_without_hard_failure(ctx, monkeypatch):
    radar = ctx.search_curate
    radar.upsert_radar_subscription(kind="actor", target_value=NAME, mode="new_only", fetch_avwiki=False)
    source(radar, monkeypatch, 3)
    for method in ("_fetch_javdb_actor", "_fetch_javbus_actor"):
        monkeypatch.setattr(radar, method, lambda *args, **kwargs: ([], "来源冷却"))
    row = run(radar)
    assert row["last_status"] == "ok"
    assert row["coverage"]["problems"] == {"javdb": "cooldown", "javbus": "cooldown"}
    assert row["coverage"]["phase"] == "incomplete"


@pytest.mark.parametrize("only_new,prior", [(True,False),(False,True),(False,False)])
def test_continuation_on_zero_eligible_and_no_double_counts(ctx,monkeypatch,only_new,prior):
    radar=ctx.search_curate
    radar.upsert_radar_subscription(kind="actor",target_value=NAME,mode="new_only" if only_new else "full_backfill",
                                    baseline_date="2026-12-06",fetch_avwiki=False)
    if prior:
        rule=radar.list_radar_subscriptions()["items"][0]
        radar._record_radar_poll(rule,1,1,"",0,set())
    pages=source(radar,monkeypatch,418)
    row=run(radar)
    assert pages == [*range(1,11),1,*range(10,15)]
    assert row["last_status"]=="ok" and row["last_fetched"]==418
    assert row["coverage"]["counts"]=={"avbase":418}
    assert radar.sync_state(1)["fetched_total"]==418
    assert row["coverage"]["filtered" if only_new else "eligible"]==418
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM radar_items").fetchone()[0]==(0 if only_new else 418)
        assert not db.execute("SELECT 1 FROM download_tasks").fetchone()


def test_disconnect_is_not_page_budget_and_resumes(ctx,monkeypatch):
    radar=ctx.search_curate
    radar.upsert_radar_subscription(kind="actor",target_value=NAME,mode="new_only",fetch_avwiki=False)
    pages=source(radar,monkeypatch,418,error_at=6)
    first=run(radar)
    assert pages==list(range(1,7))
    assert first["coverage"]["phase"]=="incomplete" and not first["last_sync"]
    assert first["coverage"]["next_pages"]=={"avbase":6}
    assert first["coverage"]["problems"]=={"avbase":"interrupted"}
    pages=source(radar,monkeypatch,418)
    final=run(radar)
    assert pages[:3]==[1,5,6] and pages[-1]==14 and final["last_sync"]


def test_old_snapshot_and_restart(api,monkeypatch):
    client,ctx=api
    r=ctx.search_curate
    r.upsert_radar_subscription(kind="actor",target_value=NAME,mode="new_only",fetch_avwiki=False)
    sub=r.list_radar_subscriptions()["items"][0]
    sub["_resume"]={NAME:{"avbase":dict(page=35,numbers=["DOC-1020"],count=1020)}}
    r._record_radar_poll(sub,1,300,"old",0,{"avbase"})
    for path,key in [("/api/user/radar","follows"),("/api/v1/radar/subscriptions","items")]:
        data=client.get(path).json()[key][0]
        assert "DOC-1020" not in str(data) and data["coverage"]["legacy"]
        assert data["coverage"]["next_pages"]["avbase"]==35
    pages=source(r,monkeypatch,1090)
    row=run(r)
    assert pages==[1,34,35,36,37] and row["coverage"]["phase"]=="checked"
    assert not public("garbage",NAME)


def test_budget_and_neutral_status(ctx,monkeypatch):
    r=ctx.search_curate
    r.upsert_radar_subscription(kind="actor",target_value=NAME,mode="new_only",fetch_avwiki=False)
    pages=source(r,monkeypatch,1205)
    row=run(r)
    assert len(pages)==40 and row["last_fetched"]==1020
    assert row["coverage"]["phase"]=="continuing" and row["coverage"]["next_pages"]=={"avbase":35}
    assert "连接" not in row["last_error"] and not row["last_sync"]
    assert not r.sync_state(1)["failed_actors"]
    assert run(r)["last_sync"]
    assert pages[40:43]==[1,34,35]


def test_selected_exact_scope_and_no_double_submit(api):
    c, ctx = api
    r = ctx.search_curate
    for key in [NAME, "other"]:
        r.upsert_radar_subscription(kind="actor", target_value=key, mode="new_only", fetch_avwiki=False)
    r._worker_running = True  # hold queue before dispatch
    path = "/api/v1/radar/check-selected"
    assert c.post(path, json={"names": []}).status_code == 422
    assert not c.post(path, json={"names": [NAME, "expired"]}).json()["ok"]
    assert not r._sync_queue
    for _ in range(2):
        assert c.post(path, json={"names": [NAME, NAME]}).json()["ok"]
    assert [job[0] for job in r._sync_queue] == [(1, "actor", NAME)]
    assert r.sync_state(1)["total"] == 1


def test_repeated_page_is_not_completion(ctx, monkeypatch):
    radar = ctx.search_curate
    radar.upsert_radar_subscription(kind="actor", target_value=NAME, mode="new_only", fetch_avwiki=False)
    pages = source(radar, monkeypatch, 90)
    fetch = radar._http_fetch
    monkeypatch.setattr(radar, "_http_fetch", lambda url, **kw: fetch(url.split("?")[0] if "/talents/" in url else url))
    row = run(radar)
    assert pages == [1, 1]
    assert row["last_status"] == "error" and not row["last_sync"]
    assert row["coverage"]["phase"] == "incomplete" and row["last_fetched"] == 30


def test_selected_check_suppresses_autopush_even_on_replay(api, monkeypatch):
    c, ctx = api
    r = ctx.search_curate
    r.upsert_radar_subscription(kind="actor", target_value=NAME, mode="new_only",
                                baseline_date="2026-12-06", fetch_avwiki=False)
    ctx.pool.update_channel_config("actor_radar", {
        "dispatch_mode": "auto_push", "auto_push_filters": {"require_links": False}})
    assert ctx.pool.get_channel_config("actor_radar")["dispatch_mode"] == "auto_push"
    source(r, monkeypatch, 2, date="2026-12-07")
    for turn in range(2):
        r._worker_running = True
        assert c.post("/api/v1/radar/check-selected", json={"names": [NAME]}).json()["ok"]
        r._sync_batch_bg()
        row = r.list_radar_subscriptions()["items"][0]
        assert row["last_added"] == (2 if turn == 0 else 0)
        with ctx.db.user_db() as db:
            items = list(db.execute("SELECT decision FROM subscription_pool_items"))
            assert len(items) == 2 and all(i[0] != "wanted" for i in items)
            assert not db.execute("SELECT 1 FROM download_tasks").fetchone()


def test_filtered_history_has_incremental_watermark_without_leaking_it(ctx, monkeypatch):
    r = ctx.search_curate
    r.upsert_radar_subscription(kind="actor", target_value=NAME, mode="new_only",
                                baseline_date="2026-12-06", fetch_avwiki=False)
    pages = source(r, monkeypatch, 63)
    assert run(r)["coverage"]["filtered"] == 63
    assert pages == [1, 2, 3]
    pages.clear()
    result = run(r)["coverage"]
    assert result["incremental"] and pages == [1] and "head" not in result
    assert result["statuses"]["javdb"] == "no_match"
    assert result["statuses"]["r18dev_local"] == "not_ready"
    pages = source(r, monkeypatch, 64)
    assert run(r)["coverage"]["filtered"] == 64 and pages == [1, 2, 3]
    pages.clear()
    run(r, "full")
    assert pages == [1, 2, 3]


def test_owned_first_batch_and_linked_secondary_source(api, monkeypatch):
    from test_subscription_inventory import _catalog, _source
    _, ctx = api
    radar = ctx.search_curate
    radar.upsert_radar_subscription(kind="actor", target_value=NAME, mode="full_backfill", fetch_avwiki=False)
    for i in range(1, 11):
        key = f"DOC-{i:04d}"
        _source(ctx, _catalog(ctx, key), key)
    calls = []

    def fetch(url, **kwargs):
        if "/search?" in url or "/searchstar/" in url:
            return 200, "No results"
        page = int(parse_qs(urlsplit(url).query).get("page", ["1"])[0])
        calls.append(page)
        data = {"props": {"pageProps": {"total": 11, "works": [{"work_id": f"DOC-{page:04d}"}]}}}
        return 200, '<script id="__NEXT_DATA__">' + json.dumps(data) + '</script>'

    monkeypatch.setattr(radar, "_http_fetch", fetch)
    monkeypatch.setattr(radar, "_actor_source_hints", lambda *args: {"javdb_id": "demo"})
    monkeypatch.setattr(radar, "_fetch_javdb_actor", lambda *a, **kw: ([
        {"source": "javdb", "number": key} for key in ("DOC-0011", "DOC-0012")], ""))
    monkeypatch.setattr(radar, "_enrich_r18dev", lambda _: None)
    result = run(radar)["coverage"]
    assert calls == [*range(1, 11), 1, 10, 11]
    assert result["counts"] == {"avbase": 11, "javdb": 2}
    assert (result["unique"], result["owned"], result["eligible"]) == (12, 10, 2)


def test_other_viewer_and_unfollow_during_selected_check(api, monkeypatch):
    from test_work_library import second
    c, ctx = api
    r = ctx.search_curate
    other = second(c, admin=False)
    sub = r.upsert_radar_subscription(kind="actor", target_value=NAME, mode="new_only", fetch_avwiki=False)
    path = "/api/v1/radar/check-selected"
    r._worker_running = True
    assert not c.post(path, headers=other, json={"names": [NAME]}).json()["ok"]
    assert not r._sync_queue
    assert c.post(path, json={"names": [NAME]}).json()["ok"]

    def revoke(*args, **kwargs):
        assert r.delete_radar_subscription(sub["subscription"]["id"])["deleted"]
        return [{"number": "DOC-1234", "source": "avbase"}], ""

    monkeypatch.setattr(r, "_actor_releases", revoke)
    r._sync_batch_bg()
    with ctx.db.user_db() as db:
        for table in ("radar_checks", "radar_items", "subscription_pool_items", "download_tasks"):
            assert not db.execute("SELECT 1 FROM " + table).fetchone()


@pytest.mark.parametrize("at", ["radar", "pool", "disabled", "changed"])
def test_selected_rechecks_scope_at_each_write(api, monkeypatch, at):
    # Revoke after the last outside check, just as the corresponding writer starts.
    c, ctx = api
    radar = ctx.search_curate
    original = radar.upsert_radar_subscription(kind="actor", target_value=NAME,
                                               mode="new_only", fetch_avwiki=False)["subscription"]
    source(radar, monkeypatch, 3, date="2030-01-01")
    radar._worker_running = True
    assert c.post("/api/v1/radar/check-selected", json={"names": [NAME]}).json()["ok"]
    seen = []
    owner, method = ((ctx.pool, "ingest_items") if at == "pool" else (radar, "ingest_radar_candidate"))
    write = getattr(owner, method)

    def revoke_then_write(*args, **options):
        if not seen:
            seen.append(True)
            if at == "disabled":
                with ctx.db.user_db() as db:
                    db.execute("UPDATE users SET is_disabled=1 WHERE id=1")
            elif at == "changed":
                radar.upsert_radar_subscription(kind="actor", target_value=NAME, mode="full_backfill",
                                                fetch_avwiki=False)
            else:
                assert radar.delete_radar_subscription(original["id"])["deleted"]
        return write(*args, **options)

    monkeypatch.setattr(owner, method, revoke_then_write)
    radar._sync_batch_bg()
    assert seen and not radar.sync_state(1)["failed_actors"]
    with ctx.db.user_db() as db:
        for table in ("radar_checks", "subscription_pool_items", "download_tasks"):
            assert not db.execute("SELECT 1 FROM " + table).fetchone()
        # Do not delete records saved before revocation.
        assert db.execute("SELECT count(*) FROM radar_items").fetchone()[0] == (3 if at == "pool" else 0)


def test_moved_boundary_does_not_advance_success(ctx, monkeypatch):
    r = ctx.search_curate
    r.upsert_radar_subscription(kind="actor", target_value=NAME, mode="new_only", fetch_avwiki=False)
    sub = r.list_radar_subscriptions()["items"][0]
    sub["_resume"] = {NAME: {"avbase": dict(page=11, numbers=["OLD-0001"], count=300)}}
    r._record_radar_poll(sub, 1, 300, "old", 0, {"avbase"})
    pages = source(r, monkeypatch, 318)
    row = run(r)
    assert pages == [1, 10] and not row["last_sync"]
    assert row["coverage"]["problems"] == {"avbase": "changed"}
    assert not row["coverage"]["next_pages"]
    assert run(r)["last_sync"]
