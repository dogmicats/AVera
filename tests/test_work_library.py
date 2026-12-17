"""Subscription-to-library acceptance using isolated accounts, no models or live providers."""
import json
import secrets

import pytest

from test_subscription_inventory import _catalog, _item, _login, _source, api


def feed(c, entries, source="rss:试映室", **kwargs):
    response = c.post("/api/v1/pool/import-batch", json={"source_channel": source, "items": entries, **kwargs})
    assert response.is_success, response.text
    return response.json()


def listing(c, path="/api/v1/catalog/items", headers=None, **params):
    response = c.get(path, params=params, headers=headers or {})
    assert response.is_success, response.text
    return response.json()


def second(c, admin=True):
    credentials = {"username": "viewer", "password": secrets.token_urlsafe(22)}
    assert c.post("/api/v1/users", json={**credentials, "role": "admin" if admin else "viewer"}).is_success
    return _login(c, credentials)


def full(key="PIER-120"):
    return {"number": key, "title": "沿着旧渡口", "original_title": "Ferry",
            "plot": "旧码头改造前，摄影师带着留存多年的底片回到故乡。",
            "actors": ["程小溪"], "studio": "临海映像", "series": "远山",
            "tags": ["纪实", "旅行"], "runtime_sec": 6432, "release_date": "2032-04-18",
            "reason": "关注的旅行系列", "ingest_note": "私人提醒"}


def test_scoped_work_before_any_decision_and_first_source(api):
    c, ctx = api
    key = "PIER-120"
    other = second(c)
    receipt = feed(c, [full()])
    assert receipt["personal_added"] == 1
    assert feed(c, [full()])["personal_added"] == 0
    assert listing(c, stock="owned")["total"] == 0
    result = listing(c, stock="missing")
    assert result["total"] == 1
    item, = result["items"]
    assert item["title"] == full()["title"] and item["source_count"] == 0
    assert listing(c, q="程小溪")["total"] == listing(c, actor="程小溪")["total"] == 1
    path = "/api/v1/catalog/items/" + key
    detail = listing(c, path)
    assert detail["plot"] == full()["plot"] and not detail["sources"]
    assert listing(c, "/api/item/" + str(item["id"]))["title"] == full()["title"]
    assert listing(c, headers=other)["total"] == 0
    assert c.get(path, headers=other).status_code == 404
    assert c.get("/api/item/" + str(item["id"]), headers=other).status_code == 404
    with ctx.db.catalog_db() as db:
        assert not db.execute("SELECT 1 FROM catalog_items").fetchone()
        assert not db.execute("SELECT 1 FROM actors").fetchone()
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM download_tasks").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM watch_later").fetchone()[0] == 0
    iid = _catalog(ctx, key)
    _source(ctx, iid, key)
    assert listing(c, stock="missing")["total"] == 0
    assert listing(c, stock="all")["total"] == 1
    assert listing(c, "/api/item/" + str(item["id"]))["title"] == full()["title"]
    assert listing(c, path)["plot"] == full()["plot"]
    assert listing(c, path, headers=other)["plot"] == ""
    assert "私人提醒" not in c.get(path, headers=other).text


POOL = "/api/v1/pool"


def decision(c, rows, action):
    req = {"item_ids": [r["id"] for r in rows], "decision": action,
           "revisions": {str(r["id"]): r["work"]["revision"] for r in rows}}
    response = c.post(f"{POOL}/items/batch-decide", json=req)
    assert response.is_success, response.text
    assert not response.json()["failed"], response.text
    return response.json()


def ed(n):
    return f"ed2k://|file|HARBOR-{n} 旅途 1080p.mp4|88400000|{n:032x}|/"


def check(c, state="review", **kwargs):
    return listing(c, POOL + "/items", state=state, limit=200, **kwargs)


def receiver_setup(c, ctx):
    from test_download_center import LEFT, RIGHT, attach
    from test_download_selection import grant, bind
    import hashlib
    ctx.downloads.dispatch.upgrades_only = True
    receiver = attach(ctx, RIGHT)
    attach(ctx, LEFT)
    for name in (LEFT, RIGHT):
        ctx.plugins._download_providers[name]["revision"] = hashlib.sha256(name.encode()).hexdigest()
    grant(ctx)
    bind(c, RIGHT)
    receiver.result = lambda p: {"state": "submitted", "remote_id": "ok-" + p["request_id"][:16]}
    receiver.query = dict(state="downloaded", progress=100)
    return receiver


def select_resources(c, ctx, rows):
    from test_download_center import BASE, RIGHT
    from test_download_intents import planned, confirm
    for row in rows:
        res = c.post(f"{POOL}/items/{row['id']}/resources", json={})
        assert res.is_success and "no-store" in res.headers["cache-control"]
        link, = res.json()["items"]
        opts = c.get(BASE + "/choices").json()
        draft = dict(item_id=row["id"], selected_uri=link["uri"], provider=RIGHT,
                     selection_revision=opts["selection"]["revision"])
        view = planned(c, draft)
        result = confirm(c, draft, view)
        assert result.is_success and result.json()["created"], result.text
    # The scheduler takes one new send and one active query per account and service per tick.
    # Advance only these synthetic timers. Do not put completed cloud jobs ahead of a pending query.
    for _ in range(len(rows) + 1):
        with ctx.db.user_db() as db:
            db.execute("UPDATE download_tasks SET not_before=0 WHERE state IN ('queued','submitted','running')")
        ctx.downloads.dispatch.tick()


def test_five_stages_100_works_120_origins_no_implicit_transfer(api):
    from test_download_selection import sent
    c, ctx = api
    receiver = receiver_setup(c, ctx)
    batch = [{"number": f"HARBOR-{n}", "title": f"第 {n} 次航行"} for n in range(101, 201)]
    feed(c, batch)
    feed(c, batch[:20], "rss:第二路")
    def status():
        pending = check(c)
        summary = listing(c, POOL + "/summary")
        assert pending["total"] == summary["review"]
        return (summary["catalog_total"], summary["review"], summary["wanted"],
                pending["counts"].get("tombstoned", 0), summary["owned"], len(sent(receiver)))
    assert status() == (100, 100, 0, 0, 0, 0)
    only = {r["canonical_key"]: r for r in check(c)["items"]}
    assert len(only) == 100 and only["HARBOR-101"]["work"]["origin_count"] == 2
    selected = [only[v["number"]] for v in batch[:20]]
    decision(c, selected, "want")
    decision(c, [only[v["number"]] for v in batch[20:90]], "tombstone")
    assert status() == (100, 10, 20, 70, 0, 0)
    for n, entry in enumerate(batch[:5], 101):
        entry["links"] = [ed(n)]
    feed(c, batch, "rss:第三路")
    assert status() == (100, 10, 20, 70, 0, 0)
    a = check(c, "wanted")
    assert "ed2k://" not in json.dumps(a)
    items = {r["canonical_key"]: r for r in a["items"]}
    assert items["HARBOR-101"]["work"]["resource_count"] == 1
    select_resources(c, ctx, [items["HARBOR-101"], items["HARBOR-102"]])
    assert status() == (100, 10, 20, 70, 0, 2)
    with ctx.db.user_db() as db:
        assert [r[0] for r in db.execute("SELECT state FROM download_tasks")] == ["downloaded"] * 2
    for n in (101, 102, 103):
        key = f"HARBOR-{n}"
        _source(ctx, _catalog(ctx, key), key)
    assert status() == (100, 10, 17, 70, 3, 2)
    assert c.post("/api/v1/watch-later/HARBOR-101").is_success
    assert status() == (100, 10, 17, 70, 3, 2)
    with ctx.db.user_db() as db:
        assert db.execute("SELECT COUNT(*) FROM personal_updates WHERE kind='ready'").fetchone()[0] == 3
        assert db.execute("SELECT COUNT(*) FROM watch_later").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM download_tasks WHERE state='downloaded'").fetchone()[0] == 2
    assert listing(c, stock="missing")["total"] == 97
    assert listing(c, stock="owned")["total"] == 3


def test_cast_scope_and_chronology(api):
    c, ctx = api
    other = second(c)
    feed(c, [full()])
    actor = listing(c, "/api/v1/actors/lookup", name="程小溪")
    assert actor["id"] > 0
    assert listing(c, "/api/v1/actors/lookup", name="程小溪", headers=other)["id"] == 0
    url = "/api/v1/actors/" + str(actor["id"])
    assert listing(c, url)["count"] == 1
    assert c.get(url, headers=other).status_code == 404
    assert listing(c, actor_id=actor["id"])["total"] == 1
    assert listing(c, series="远山")["total"] == 1
    row, = check(c)["items"]
    assert row["work"]["archived"] and row["work"]["availability"] == "none"
    assert row["review"]["reasons"] == ["关注的旅行系列"]
    assert row["review"]["series"] == "远山" and row["review"]["status"] == "ready"
    assert row["work"]["progress_label"] == "待发行"
    assert row["actors"] == ["程小溪"] and row["plot"] == full()["plot"]
    assert row["release_date"] == "2032-04-18"
    item = listing(c, "/api/item/" + str(row["work"]["item_id"]))
    assert "试映室" in item["metadata_origin"]["label"]
    assert "私人提醒" not in json.dumps(listing(c, "/api/v1/catalog/items", headers=other), ensure_ascii=False)


def test_other_accounts_cannot_guess_a_paper_id_or_see_feed_media(api):
    c, ctx = api
    other = second(c)
    key = "PIER-120"
    row = dict(full(), poster_url="https://pics.dmm.co.jp/digital/video/pier120/pier120pl.jpg",
               stills=["https://c0.jdbstatic.com/samples/image1.jpg"])
    feed(c, [row])
    record, = check(c)["items"]
    iid = record["work"]["item_id"]
    assert "http" not in record["cover"] and record["cover"].startswith("/api/v1/pool/art/")
    assert "pics.dmm" not in json.dumps(record)
    assert c.get(record["cover"], headers=other).status_code == 404
    assert c.put(f"/api/user/favorites/{iid}", headers=other).status_code == 404
    assert c.put(f"/api/user/favorites/{iid}").is_success
    assert listing(c, "/api/user/favorites")["items"][0]["id"] == iid
    assert c.post(f"/api/user/watch_later/{iid}").is_success
    assert listing(c, "/api/user/watch_later")["canonical_keys"] == [key]
    assert check(c)["total"] == 1
    assert not check(c, "wanted")["items"]
    assert listing(c, "/api/user/watch_later", headers=other)["total"] == 0
    assert c.post(f"{POOL}/items/{record['id']}/decide", json={"decision": "want",
                  "revision": record["work"]["revision"]}).is_success
    work, = check(c, "wanted")["items"]
    stale = c.post(f"{POOL}/items/{record['id']}/decide", json={"decision": "defer",
                   "revision": record["work"]["revision"]})
    assert stale.status_code == 400 and check(c, "wanted")["total"] == 1
    assert c.post(f"{POOL}/items/{work['id']}/decide", json={"decision": "cancel",
                  "revision": work["work"]["revision"]}).is_success
    assert check(c, "wanted")["total"] == 0
    assert listing(c, "/api/user/watch_later")["total"] == 1
    assert listing(c, "/api/user/favorites")["total"] == 1
    assert listing(c, stock="missing")["total"] == 1


def test_conflicting_post_and_url_never_supply_metadata_or_links_to_two_films(api):
    c, ctx = api
    link = ed(117)
    feed(c, [{"title": "HARBOR-117 HARBOR-118", "links": [link], "plot": "不应串联",
              "actors": ["错误归属"], "poster_url": "https://pics.dmm.co.jp/harbor-117.jpg"},
             {"title": "只有标题", "links": [link]},
             {"number": "HARBOR-119", "poster_url": "https://pics.dmm.co.jp/HARBOR-117.jpg"},
             {"number": "HARBOR-120", "links": [ed(120).split(" ")[0]]}])
    rows = check(c)["items"]
    assert {r["canonical_key"] for r in rows} == {f"HARBOR-{n}" for n in (117, 118, 119, 120)}
    assert all(not row.get("plot") and not row.get("cover") and not row.get("actors") for row in rows)
    assert all(row["work"]["resource_count"] == 0 for row in rows)
    counts = listing(c, POOL + "/summary")
    assert counts["issues"] >= 2
    assert counts["catalog_total"] == 4
    assert not listing(c, q="错误归属")["items"]


def test_followed_cast_200_120_80_15_5(api):
    from server.providers.base import upsert_catalog_item, upsert_catalog_source
    from test_download_selection import sent
    c, ctx = api
    receiver = receiver_setup(c, ctx)
    batch = [{"number": f"HARBOR-{n}", "title": f"港口 {n}", "actors": ["岸青"],
              "links": [ed(n)]} for n in range(301, 501)]
    with ctx.db.catalog_db() as conn:
        for entry in batch[:120]:
            key = entry["number"]
            iid = upsert_catalog_item(conn, canonical_key=key, title=entry["title"], actors=entry["actors"])
            upsert_catalog_source(conn, item_id=iid, provider="local", library_key="sample",
                                  file_path=f"/sample/{key}.mp4", is_online=True)
    assert listing(c, actor="岸青")["total"] == 120
    ctx.pool.ingest_items(batch, source_channel="actor_radar", subscribed=True, historical=True)
    assert listing(c, actor="岸青")["total"] == 200
    assert listing(c, actor="岸青", stock="owned")["total"] == 120
    assert listing(c, actor="岸青", stock="missing")["total"] == 80
    chosen = check(c)["items"][:15]
    decision(c, chosen, "want")
    wanted = check(c, "wanted")
    assert wanted["total"] == 15
    select_resources(c, ctx, wanted["items"][:5])
    assert len(sent(receiver)) == 5 and check(c, "wanted")["total"] == 15
    assert listing(c, stock="owned")["total"] == 120
    assert listing(c, stock="missing")["total"] == 80


def test_new_account_without_metadata_right_does_not_create_shared_work(api):
    c, ctx = api
    other = second(c, admin=False)
    res = c.post(POOL + "/import-batch", json={"source_channel": "rss:首播", "items": [full()]}, headers=other)
    assert res.is_success and res.json()["unresolved"] == 1
    assert listing(c, headers=other)["total"] == listing(c)["total"] == 0
    mine, = check(c, headers=other)["items"]
    assert not mine["work"]["archived"] and "权限" in mine["review"]["message"]
    assert not check(c)["items"]


def test_interrupted_backfill_and_restart_keep_fresh_items_separate(api, monkeypatch):
    from server.app import create_app
    from server.ingest import work_records
    from fastapi.testclient import TestClient
    c, ctx = api
    original = work_records.remember
    _source(ctx, _catalog(ctx, "REEL-999"), "REEL-999")

    def add(pg):
        start = 1000 + pg * 250
        rows = [dict(number=f"REEL-{i}", title=f"书影 {i}", actors=["档案员"]) for i in range(start, start+250)]
        return feed(c, rows, source="rss:旧片", historical=True)

    def fault(*args, **kwargs):
        if args[2] == "REEL-1197":
            raise RuntimeError("模拟分页中断")
        return original(*args, **kwargs)

    with monkeypatch.context() as scope:
        scope.setattr(work_records, "remember", fault)
        with pytest.raises(RuntimeError, match="模拟分页中断"):
            add(0)
    assert listing(c, POOL + "/summary")["catalog_total"] == 1
    assert check(c)["total"] == 0
    assert add(0)["personal_added"] == 250
    assert feed(c, [full()])["personal_added"] == 1
    live, = check(c, "recent")["items"]
    decision(c, [live], "want")
    assert add(0)["personal_added"] == 0
    ctx.pool.update_channel_config("rss_forum", {"enabled": False})
    assert add(1)["skipped_channel_disabled"]
    assert check(c, "wanted")["total"] == 1
    ctx.pool.update_channel_config("rss_forum", {"enabled": True})
    for pg in range(1, 21):
        assert add(pg)["personal_added"] == 250
    assert add(3)["personal_added"] == 0
    # Open a new server from the same durable volume, without reusing its caches or service objects.
    fresh = create_app(ctx.settings)
    again = TestClient(fresh)
    again.headers.update(c.headers)
    try:
        counts = listing(again, POOL + "/summary")
        assert (counts["recent"], counts["history"], counts["wanted"]) == (1, 5250, 1)
        assert (counts["catalog_total"], counts["owned"], counts["metadata_only"]) == (5252, 1, 5251)
        assert check(again, "recent")["items"][0]["title"] == full()["title"]
        assert check(again, "history", offset=5200)["total"] == 5250
        assert len(check(again, "history", offset=5200)["items"]) == 50
        assert listing(again, stock="owned")["items"][0]["canonical_key"] == "REEL-999"
        assert listing(again, stock="missing", q="档案员")["total"] == 5250
        with fresh.state.ctx.db.user_db() as db:
            for table in ("personal_updates", "history", "download_tasks", "work_review_cache"):
                assert not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
    finally:
        again.close()


def test_concurrent_actions_and_undo_do_not_replay_or_erase_decisions(api):
    from concurrent.futures import ThreadPoolExecutor
    c, ctx = api
    events = []
    ctx.pool.event_emitter = lambda *args: events.append(args)
    ctx.plugins._event_hooks.setdefault("on_wanted", []).append(("demo", lambda ev: events.append(ev)))
    feed(c, [full(), full("PIER-121")])
    feed(c, [full()], "actor_radar")
    first, second_row = sorted(check(c)["items"], key=lambda r: r["canonical_key"])
    path = f"{POOL}/items/{first['id']}/decide"
    version = first["work"]["revision"]
    def change():
        return c.post(path, json={"decision": "want", "revision": version})
    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(lambda _: change(), range(2)))
    assert sorted(res.status_code for res in results) == [200, 400]
    stamp = next(res.json()["revision"] for res in results if res.is_success)
    request = c.post(path, json={"decision": "tombstone", "revision": stamp})
    assert request.is_success and check(c, "wanted")["total"] == 0
    assert c.post(path, json={"decision": "revert", "revision": stamp}).status_code == 400
    after = request.json()["revision"]
    assert c.post(path, json={"decision": "revert", "revision": after}).is_success
    assert c.post(path, json={"decision": "revert", "revision": after}).status_code == 400
    assert check(c, "wanted")["total"] == 1 and not listing(c, POOL + "/tombstones")["items"]
    assert not events
    res = c.post(f"{POOL}/items/batch-decide", json={
        "item_ids": [r["id"] for r in [first, second_row]], "decision": "want",
        "revisions": {str(r["id"]): r["work"]["revision"] for r in [first, second_row]}})
    assert res.json()["failed_ids"] == [first["id"]] and res.json()["succeeded"] == 1
    assert not events and check(c,"wanted")["total"] == 2


def test_no_pre_sniff_for_disabled_unrelated_or_rollback(api, monkeypatch):
    from server.ingest import work_records
    c, ctx = api
    first = dict(number="HARBOR-154", links=[ed(154)])
    ctx.pool.update_channel_config("rss_forum", {"enabled": False})
    assert feed(c, [first])["skipped_channel_disabled"]
    ctx.pool.update_channel_config("rss_forum", {"enabled": True})
    def bad(*args):
        if args[2] == "HARBOR-155":
            raise RuntimeError("模拟存储中断")
        return original(*args)
    original = work_records.note_origin
    with monkeypatch.context() as scope:
        scope.setattr(work_records, "note_origin", bad)
        with pytest.raises(RuntimeError, match="模拟存储中断"):
            feed(c, [first, dict(number="HARBOR-155")])
    assert check(c)["total"] == 0
    feed(c, [dict(first, body="HARBOR-155 共同发布"), dict(first, links=[ed(156)], state="wanted")])
    assert not ctx.sniffer.list_resources("HARBOR-154")
    assert check(c, "wanted")["total"] == 0
    feed(c, [first])
    assert len(ctx.sniffer.list_resources("HARBOR-154")) == 1


def test_visible_prior_decisions_retain_exact_stage_and_prevent_repeat_submit(api, monkeypatch):
    from test_download_center import BASE, RIGHT
    from test_download_selection import sent
    from hashlib import sha256
    c, ctx = api
    receiver = receiver_setup(c, ctx)
    before = second(c)
    for n in (610, 612):
        _catalog(ctx, f"HARBOR-{n}")
    cases = {f"HARBOR-{n}": st for n, st in enumerate(["queued","queued","verify","ignored"], start=610)}
    def prior(uid, keys):
        return {k: [{"decision": "ignored" if stage=="ignored" else "wanted", "stage": stage,
                     "reference": sha256(k.encode()).hexdigest()}]
                for k, stage in cases.items() if k in keys and uid == 1}
    rows = [dict(number=f"HARBOR-{n}", links=[ed(n)]) for n in range(610, 615)]
    plugin = ctx.plugins
    with monkeypatch.context() as scope:
        scope.setattr(plugin, "review_history", prior)
        assert feed(c, rows)["personal_added"] == 3
        assert feed(c, rows, "rss:另一份名单")["personal_added"] == 0
        assert listing(c, POOL + "/summary")["wanted"] == 3
        assert listing(c, headers=before)["total"] == 2
        assert check(c, headers=before)["total"] == 0
    # Disabling the adapter cannot put choices back in the ordinary queue.
    assert check(c)["items"][0]["canonical_key"] == "HARBOR-614" and check(c)["total"] == 1
    assert check(c, "tombstoned")["total"] == 1
    assert listing(c)["total"] == 5
    pending = check(c, "wanted")
    assert pending["total"] == 3
    for card in pending["items"]:
        ck, item_id = card["canonical_key"], card["id"]
        assert cases[ck] == card["work"]["stage"] and card["work"]["archived"]
        assert c.post(f"{POOL}/items/{item_id}/decide", json={"decision":"want"}).status_code == 400
        assert c.post(f"{POOL}/items/{item_id}/resources", json={}).status_code == 404
        assert c.put(f"{POOL}/items/{item_id}/target", json={"target":{"subtitled":True}}).status_code == 409
        draft = dict(item_id=item_id, selected_uri=ed(int(ck[-3:])), provider=RIGHT,
                     selection_revision=c.get(BASE + "/choices").json()["selection"]["revision"])
        assert not c.post(BASE + "/preview", json={"picks":[draft]}).is_success
        assert not c.post(BASE + "/selections", json=draft).is_success
    ctx.downloads.dispatch.tick()
    assert not sent(receiver)
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM work_prior_choices").fetchone()[0] == 4
        assert not db.execute("SELECT 1 FROM download_tasks").fetchone()
        assert not db.execute("SELECT 1 FROM work_decisions").fetchone()


def test_choice_from_library_is_shared_and_target_is_one_source(api):
    c, ctx = api
    key = "PIER-120"
    other = second(c)
    feed(c,[full()])
    card, = check(c)["items"]
    iid = card["work"]["item_id"]
    view = f"{POOL}/library/{iid}"
    initial = listing(c,view)
    assert initial["id"] == card["id"] and initial["work"]["revision"] == card["work"]["revision"]
    assert c.get(view,headers=other).status_code == 404
    action = {"decision":"want", "target":{"min_resolution":2160,"subtitled":True},
              "revision":card["work"]["revision"]}
    assert c.post(view+"/choice",json=action).is_success
    assert c.post(view+"/choice",json=action).status_code == 409
    assert check(c)["total"] == 0
    assert listing(c,view)["state"] == "wanted"
    new = _catalog(ctx,key)
    _source(ctx,new,key+"-a",["4K"])
    _source(ctx,new,key+"-b",["1080P","中字"])
    assert check(c,"wanted")["total"] == 1 and not listing(c,view)["target_met"]
    _source(ctx,new,key+"-c",["4K","中字"],online=False)
    assert listing(c, POOL+"/summary")["wanted"] == 0
    achieved = listing(c,view)
    assert achieved["state"] == "fulfilled" and achieved["target_met"] and not achieved["target_online"]
    assert "离线" in achieved["work"]["progress_label"]
    _source(ctx,new,key+"-c",["4K","中字"],online=True)
    assert listing(c,view)["target_online"]
    assert listing(c,view)["matched_source_id"] == achieved["matched_source_id"]
    assert listing(c,view)["work"]["item_id"] == new
    assert listing(c)["total"] == 1
    assert listing(c,f"{POOL}/library/{new}",headers=other)["state"] == "untracked"
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM personal_updates").fetchone()[0] == 1
        assert not db.execute("SELECT 1 FROM watch_later").fetchone()
        assert not db.execute("SELECT 1 FROM download_tasks").fetchone()


def test_formal_catalog_first_and_manual_choice_preserve_acquisition_and_personal_records(api):
    c,ctx = api
    iid = _catalog(ctx,"PIER-120")
    path = f"{POOL}/library/{iid}"
    before = listing(c,path)
    assert not before["id"] and before["state"] == "untracked"
    assert check(c)["total"] == 0
    assert c.post(f"/api/user/watch_later/{iid}").is_success
    assert check(c,"wanted")["total"] == 0
    target = dict(decision="want",revision=before["work"]["revision"])
    assert c.post(path+"/choice",json=target).is_success
    assert c.post(path+"/choice",json=target).status_code == 409
    assert listing(c, POOL+"/summary")["recent"] == 0
    assert feed(c,[full()])["personal_added"] == 0
    wanted, = check(c,"wanted")["items"]
    assert listing(c,path)["state"] == "wanted" and wanted["work"]["item_id"] == iid
    assert check(c)["total"] == 0 and check(c,"recent")["total"] == 0
    assert c.post(path+"/choice",json=dict(decision="cancel",revision=wanted["work"]["revision"])).is_success
    feed(c,[full()],"rss:重复")
    assert check(c,"wanted")["total"] == 0 and not check(c)["items"]
    assert listing(c,path)["state"] == "cancelled"
    assert listing(c,"/api/user/watch_later")["total"] == 1
    assert listing(c)["total"] == 1
