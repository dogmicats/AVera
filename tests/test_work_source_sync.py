"""Account scoped full discovery. No real site or real receiver is used."""
from __future__ import annotations

import hashlib
import json
import threading
import time

import pytest

from server.db.connection import utc_now_iso
from server.ingest import source_changes, source_health, source_snapshot, source_sync
from test_source_clues import viewer
from test_subscription_inventory import api
from test_work_library import listing, POOL

PLUGIN, JOB = "fixture-feed", "fixture_origin_refresh"
LABEL = "新作资料"
CHECK = POOL + "/intake/sync"


def mag(key, variant=""):
    return "magnet:?xt=urn:btih:"+hashlib.sha1((key+variant).encode()).hexdigest()+"&dn="+key+variant+".mp4"


def ed(key, variant=""):
    return f"ed2k://|file|{key}{variant}.mp4|850000000|{hashlib.md5((key+variant).encode()).hexdigest()}|/"


def work(n, kind=""):
    key = f"SAMP-{n:03}"
    links = ([mag(key)] if "m" in kind else []) + ([ed(key)] if "e" in kind else [])
    return dict(number=key, title="待挑选作品 "+str(n), actors=["春日"], release_date="2029-01-10",
                tags=["剧情"], links=links)


def envelope(rows, *, at=0, size=40):
    at = at or int(time.time())-30
    pages = [dict(number=i//size+1, items=rows[i:i+size]) for i in range(0, len(rows), size)]
    return dict(status="ok", complete=True, total=len(rows), page_count=len(pages),
                pages=pages, source_ok_at=at, observed_at=at+1)


class Source:
    def __init__(self, ctx):
        self.now = int(time.time())-240
        self.host = ctx.plugins
        self.received = []
        self.data = envelope([work(1),work(2,"m"),work(3,"e"),work(4,"me")], at=self.now)
        self.regular = 0
        with ctx.db.user_db() as c:
            c.execute("INSERT INTO plugin_registry(plugin_id,name,version,slot,enabled,source_type,status,updated_at) "
                      "VALUES(?,?,?,'sources',1,'local','loaded',?)", (PLUGIN, "订阅扩展", "1.0", utc_now_iso()))
        self.register()

    def register(self, owner=1):
        api = self.host._host_api(PLUGIN, {}, plugin_name="订阅扩展", version="1.0", code_digest="d"*64)
        self.api = api
        api.register_action("sync", lambda params: api.sync_work_source(JOB))
        api.register_schedule(JOB, self.regular_job, name="检查订阅", schedule_mode="immediate", sla_minutes=60,
                              work_source=dict(owner=owner, name=LABEL, identity="a"*64, read=self.read,
                                               max_age=3600, recovery="original"))
        self.source = source_health.bindings(self.host)[JOB]

    def regular_job(self):
        self.regular += 1
        return {"ok": True}

    def read(self, request):
        self.received.append(request)
        return self.data

    def run(self, stop=None):
        return source_sync.run(self.host, self.source, stop=stop)


@pytest.fixture
def connected(api):
    client, ctx = api
    return client, ctx, Source(ctx)


def intake(client):
    feeds = client.get(POOL+"/intake").json()["feeds"]
    return next(f for f in feeds if f["label"] == LABEL)


def check_no_sends(ctx):
    with ctx.db.user_db() as c:
        for table in ("download_tasks", "download_receipts", "pool_deliveries", "download_saved_links"):
            assert c.execute("SELECT count(*) FROM "+table).fetchone()[0] == 0
    assert "<item>" not in ctx.sniffer.build_wanted_rss(user_id=1)


def test_received_before_choice_and_without_receiver(connected):
    client, ctx, adapter = connected
    first = intake(client)
    assert first["total"] == 0 and first["sync"]["health"]["status"] == "cache_only"
    res = client.post(CHECK, json={"job_id": JOB})
    assert res.is_success and res.json()["ok"], res.text
    actual = res.json()
    assert actual["health"]["repaired_count"] == 4 and actual["health"]["new_count"] == 0
    assert actual["health"]["status"] == "ok"
    feed = intake(client)
    assert (feed["total"], feed["history_count"], feed["review"]) == (4,4,4)
    rows = listing(client, POOL+"/items", state="history", channel=feed["key"])["items"]
    assert len(rows)==4 and sorted(v["work"]["resource_count"] for v in rows)==[0,1,1,2]
    assert not any(("magnet:?" in json.dumps(row) or "ed2k:" in json.dumps(row)) for row in rows)
    assert all(row["work"]["historical"] for row in rows)
    assert listing(client, q="SAMP")["total"] == 4
    jobs = client.get("/api/v1/caretaker/digest").json()["jobs"]
    job, = [j for j in jobs if j["job_id"]==JOB]
    assert job["health"]["visible_count"] == 4 and job["sla_minutes"] == 60
    assert not listing(client, POOL+"/items", state="recent")["items"]
    assert adapter.regular == 1
    check_no_sends(ctx)


def test_permission_expiry_and_account_isolation(connected):
    from test_work_library import second
    client, ctx, adapter = connected
    other = second(client)
    assert adapter.run()["ok"]
    old = intake(client)["sync"]["health"]["source_ok_at"]
    adapter.data = {"status":"verification_required", "url":"https://example.invalid/session/?token=DO-NOT-EXPOSE"}
    result = client.post(CHECK, json={"job_id": JOB}).json()
    assert not result["ok"] and result["health"]["status"] == "verification_required"
    alert = intake(client)["sync"]["health"]
    assert alert["source_ok_at"] == old and alert["has_snapshot"] and "本人验证" in alert["next_step"]
    assert "DO-NOT-EXPOSE" not in json.dumps(result)
    for _ in range(2):
        assert not client.post(CHECK,json={"job_id":JOB}).json()["ok"]
    digest = client.get("/api/v1/caretaker/digest").json()
    alerts = [i for i in digest["open_incidents"] if i["job_id"] == JOB]
    assert len(alerts)==1
    for path in (POOL+"/intake", POOL+"/items", "/api/v1/caretaker/digest"):
        body = client.get(path, headers=other)
        assert body.is_success
        assert JOB not in body.text and LABEL not in body.text and "SAMP-" not in body.text
    assert client.get(f"/api/v1/caretaker/incidents/{alerts[0]['id']}/diagnostics", headers=other).status_code==404
    assert client.post(CHECK, json={"job_id":JOB}, headers=other).status_code==404
    assert client.post("/api/v1/caretaker/jobs/"+JOB+"/run", headers=other).status_code==404
    adapter.data = envelope([work(i) for i in range(1,6)],at=adapter.now+50)
    again = client.post(CHECK,json={"job_id":JOB}).json()
    assert again["ok"] and again["health"]["new_count"]==1
    assert not [i for i in client.get("/api/v1/caretaker/digest").json()["open_incidents"] if i["job_id"]==JOB]
    check_no_sends(ctx)


def test_pages_fail_closed_without_erasing_a_good_snapshot(connected):
    import copy
    client, ctx, adapter = connected
    assert adapter.run()["ok"]
    original = intake(client)["sync"]["health"]
    assert original["has_snapshot"]
    valid = envelope([work(i) for i in range(2,6)],at=adapter.now+30,size=2)
    for case in ("shrink", "repeat", "last_missing", "empty", "too_old", "no_confirmation", "timeout", "cache_only"):
        data = copy.deepcopy(valid)
        if case == "shrink":
            data = envelope([work(7)],at=adapter.now+20)
        if case == "repeat":
            data["pages"][1]["items"]=data["pages"][0]["items"]
        if case == "last_missing":
            del data["pages"][1]
        if case == "empty":
            data["total"]=0
            data["page_count"]=1
            data["pages"]=[{"number":1, "items":[]}]
        if case == "too_old":
            data["source_ok_at"]=adapter.now-7200
        if case == "no_confirmation":
            data["complete"]=False
        if case == "timeout":
            data={"status":"offline"}
        if case == "cache_only":
            data["status"]="cache_only"
        adapter.data=data
        assert not adapter.run()["ok"]
        latest = intake(client)["sync"]["health"]
        assert latest["status"] == {"too_old":"stale","timeout":"offline","cache_only":"cache_only"}.get(case,"partial")
        assert latest["source_ok_at"] == original["source_ok_at"]
        assert latest["imported_at"] == original["imported_at"]
        assert listing(client, q="SAMP")["total"] == 4
    adapter.data=valid
    result=adapter.run()
    assert result["ok"] and result["new_count"]==1
    assert listing(client, q="SAMP")["total"] == 5
    active=listing(client, POOL+"/items", state="recent", channel=intake(client)["key"])
    assert "SAMP-005" in [r["number"] for r in active["items"]]
    check_no_sends(ctx)


def test_expected_later_decision_wins_over_a_resumed_history(connected, monkeypatch):
    client, ctx, adapter = connected
    size = source_changes.BATCH
    rows = [work(i,"m" if i%2 else "e") for i in range(100,100+size*3)]
    adapter.data = envelope(rows, at=adapter.now)
    stop = threading.Event()
    original = source_changes.apply_batch
    def split(*a):
        original(*a)
        stop.set()
    monkeypatch.setattr(source_changes,"apply_batch",split)
    assert adapter.run(stop)["status"]=="restoring"
    page = listing(client,POOL+"/items",state="review",limit=100)
    assert page["total"] == size
    skip = page["items"][0]
    assert client.post(f"{POOL}/items/{skip['id']}/decide",json={"decision":"tombstone"}).is_success
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO tombstone_ledger(user_id,canonical_key,created_at) VALUES(1,?,?)",
                  (rows[-1]["number"],utc_now_iso()))
        assert c.execute("SELECT count(*) FROM work_sync_pending").fetchone()[0]==2
    monkeypatch.setattr(source_changes,"apply_batch",original)
    updated=rows+[work(901,"me")]
    adapter.data=envelope(updated,at=adapter.now+120)
    result=adapter.run()
    assert result["ok"] and result["new_count"]==1
    assert listing(client,POOL+"/items",state="review")["total"]==len(updated)-2
    assert listing(client,POOL+"/items",state="recent")["total"]==1
    with ctx.db.user_db() as c:
        assert c.execute("SELECT count(*) FROM work_sync_pending").fetchone()[0]==0
        assert c.execute("SELECT count(*) FROM tombstone_ledger").fetchone()[0]==2
    assert not adapter.run()["new_count"]
    check_no_sends(ctx)


def test_withdrawal_and_restoration_require_evidence(connected):
    client, ctx, adapter = connected
    def resources():
        rows=listing(client,POOL+"/items",state="review",search="SAMP-002")["items"]
        row=next(x for x in rows if x["number"]=="SAMP-002")
        return client.post(f"{POOL}/items/{row['id']}/resources",json={}).json()["items"]
    assert adapter.run()["ok"]
    assert [v["protocol"] for v in resources()]==["magnet"]
    adapter.data=envelope([work(1),work(2,"e"),work(3,"e"),work(4,"me")],at=adapter.now+30)
    assert adapter.run()["ok"]
    assert len(resources())==2
    assert adapter.run()["ok"] and len(resources())==2
    adapter.data["observed_at"]=adapter.data["source_ok_at"]=adapter.now+60
    assert adapter.run()["ok"]
    assert [v["protocol"] for v in resources()]==["ed2k"]
    adapter.data["pages"][0]["items"][1]["links"]=[
        {"uri":ed("SAMP-002"),"state":"pending"}, mag("SAMP-004"), ed("SAMP-002")[:24]]
    adapter.data["observed_at"]=adapter.data["source_ok_at"]=adapter.now+90
    assert adapter.run()["ok"]
    assert not resources()
    adapter.data["pages"][0]["items"][1]=work(2,"me")
    adapter.data["observed_at"]=adapter.data["source_ok_at"]=adapter.now+120
    assert adapter.run()["ok"] and len(resources())==2
    check_no_sends(ctx)


def test_same_job_cannot_overlap_or_write_after_disable(connected):
    client,ctx,adapter=connected
    entered=threading.Event()
    release=threading.Event()
    original=adapter.source
    def read(req):
        entered.set()
        assert release.wait(8)
        return adapter.read(req)
    from dataclasses import replace
    adapter.source=replace(original,reader=read)
    ctx.plugins._schedule_handlers[JOB]["work_source"]=adapter.source
    outcome=[]
    worker=threading.Thread(target=lambda:outcome.append(adapter.run()))
    worker.start()
    try:
        assert entered.wait(5)
        assert adapter.run()["busy"]
        ctx.caretaker.update_job_config(JOB,enabled=False)
    finally:
        release.set()
        worker.join(8)
    assert not worker.is_alive() and outcome == [dict(ok=False,status="blocked")]
    assert len(adapter.received)==1 and listing(client, q="SAMP")["total"]==0
    assert not adapter.run()["ok"]
    check_no_sends(ctx)


def test_cursor_overlap_and_full_fallback(connected):
    client,ctx,adapter=connected
    adapter.data["cursor"]="c"*64
    assert adapter.run()["ok"]
    delta=envelope([work(5)],at=adapter.now+10)
    delta.update(mode="delta",base="c"*64,cursor="d"*64,overlap_seconds=7200)
    adapter.data=delta
    assert adapter.run()["new_count"]==1
    assert adapter.received[-1]["cursor"]=="c"*64
    assert not adapter.run()["ok"]
    assert adapter.received[-1]["cursor"]=="d"*64
    adapter.data=envelope([work(n) for n in range(1,6)],at=adapter.now+60)
    assert adapter.run()["ok"] and adapter.received[-1]["mode"]=="full"
    assert listing(client,q="SAMP")["total"]==5
    check_no_sends(ctx)


def test_full_replay_uses_the_same_snapshot_without_new_work_or_choice(connected):
    client, ctx, adapter = connected
    first = adapter.run()
    assert first["ok"] and first["created"] == 4
    with ctx.db.user_db() as c:
        def projection():
            return [list(map(tuple, c.execute("select * from "+name+" order by 1,2"))) for name in
                    ("personal_works","work_origins","subscription_pool_items","work_decisions","work_sync_entries")]
        before = projection()
        sample = adapter.run()
        assert sample["ok"] and not sample["new_count"] and not sample["repaired_count"]
        assert before == projection()

    check_no_sends(ctx)


def test_login_recovery_needs_a_new_observation_and_rate_limit_is_shared(connected):
    client, ctx, adapter = connected
    assert adapter.run()["ok"]
    before = intake(client)["sync"]["health"]
    adapter.data = {"status": "verification_required"}
    assert not adapter.run()["ok"]
    adapter.data = envelope([work(i) for i in range(1, 5)], at=adapter.now)
    adapter.data["observed_at"] = adapter.now + 40
    assert adapter.run()["status"] == "cache_only"
    after = intake(client)["sync"]["health"]
    assert after["source_ok_at"] == before["source_ok_at"] and after["imported_at"] == before["imported_at"]
    adapter.data = {"status": "rate_limited", "retry_at": int(time.time()) + 240}
    assert adapter.run()["status"] == "rate_limited"
    calls = len(adapter.received)
    assert not intake(client)["sync"]["can_sync"]
    job, = [item for item in client.get("/api/v1/caretaker/digest").json()["jobs"] if item["job_id"] == JOB]
    assert not job["can_run"]
    assert not adapter.run()["ok"] and len(adapter.received) == calls


def test_resource_conflict_is_scoped_to_one_link_not_the_work(connected):
    client, ctx, adapter = connected
    assert adapter.run()["ok"]
    def read():
        with ctx.db.user_db() as c:
            return json.loads(c.execute("SELECT resources_json FROM work_origins WHERE canonical_key='SAMP-004'").fetchone()[0])
    key = "SAMP-004"
    suspect, good = ed(key), mag(key)
    v = work(4)
    v["links"] = [{"uri": suspect, "state": "pending"}]
    rows = [work(1), work(2, "m"), work(3, "e"), v]
    adapter.data = envelope(rows, at=adapter.now + 10, size=2)
    assert adapter.run()["ok"]
    assert read() == [good]
    info = intake(client)["sync"]["health"]
    assert info["held_link_count"] == 1 and info["unresolved"] == 0
    assert info["unchanged_count"] == 3 and info["repaired_count"] == 1
    assert adapter.run()["changes"] == 0 and read() == [good]
    sibling = dict(v, links=[suspect, good, good.replace(".mp4", "-other.mp4")])
    adapter.data = envelope(rows + [sibling], at=adapter.now + 30, size=2)
    assert adapter.run()["ok"] and not read()
    assert intake(client)["total"] == 4


def test_more_than_one_batch_undo_keeps_new_choices_and_existing_cast(connected):
    client, ctx, adapter = connected
    rows = [dict(work(i), actors=["留存", "新演员" + str(i)]) for i in range(100, 205)]
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO personal_cast VALUES(-9,1,'留存')")
        c.execute("INSERT INTO personal_hidden_metadata VALUES(1,8,'SAMP-110',?)", (utc_now_iso(),))
        c.execute("INSERT INTO tombstone_ledger(user_id,canonical_key,created_at) VALUES(1,'SAMP109',?)",
                  (utc_now_iso(),))
    adapter.data = envelope(rows, at=adapter.now)
    assert adapter.run()["ok"]
    assert intake(client)["total"] == len(rows) - 2
    row = listing(client, POOL+"/items", state="review", limit=1)["items"][0]
    assert client.post(f"{POOL}/items/{row['id']}/decide", json={"decision":"tombstone"}).is_success
    assert not adapter.run()["changes"]
    with ctx.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        with pytest.raises(PermissionError):
            source_changes.undo_latest(c, adapter.source)
        c.execute("UPDATE caretaker_jobs SET enabled=0 WHERE job_id=?", (JOB,))
        report = source_changes.undo_latest(c, adapter.source)
        assert report["preserved"] == 1 and report["restored"] == len(rows)-1
        assert c.execute("SELECT count(*) FROM personal_works").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM personal_cast").fetchone()[0] == 2
        assert c.execute("SELECT count(*) FROM work_origins").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM work_sync_undo").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM personal_hidden_metadata").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM tombstone_ledger").fetchone()[0] == 2

    check_no_sends(ctx)


def test_plugin_button_and_original_job_are_owner_bound_and_revocable(connected):
    from server.downloads import action_scope
    from test_work_library import second
    client, ctx, adapter = connected
    second(client)
    host = ctx.plugins
    assert not host.invoke_action(PLUGIN, "sync", {"user_id": 2})["ok"]
    assert not adapter.received
    user = host.invoke_action(PLUGIN, "sync", {"user_id": 1})
    assert user["ok"] and user["result"]["ok"] and len(adapter.received) == 1
    with ctx.db.user_db() as c:
        initial = list(map(tuple, c.execute("select * from subscription_pool_items order by id")))
    old_api = adapter.api
    host._detach(PLUGIN)
    assert "sync" not in intake(client)
    assert client.post(CHECK, json={"job_id": JOB}).status_code == 404
    assert JOB not in client.get("/api/v1/caretaker/digest").text
    with action_scope(PLUGIN, 1), pytest.raises(PermissionError):
        old_api.sync_work_source(JOB)
    adapter.register()
    with action_scope(PLUGIN, 1), pytest.raises(PermissionError):
        old_api.sync_work_source(JOB)
    assert intake(client)["sync"]["can_sync"]
    assert host.invoke_action(PLUGIN, "sync", {"user_id": 1})["result"]["ok"]
    with ctx.db.user_db() as c:
        assert list(map(tuple, c.execute("select * from subscription_pool_items order by id"))) == initial
    check_no_sends(ctx)


def test_folded_items_and_ambiguous_numbers_are_counted_separately(connected):
    client, ctx, adapter = connected
    adapter.data = envelope([work(1), dict(work(2), title="SAMP-002 与 SAMP-003"),
                             dict(work(4), title="二十部作品精选总集篇")], at=adapter.now)
    assert adapter.run()["ok"]
    feed = intake(client)
    health = feed["sync"]["health"]
    assert health["unresolved"] == 1 and health["held_link_count"] == 0
    assert health["folded_count"] == 1 and feed["total"] == feed["history_count"] == 1
    assert listing(client, POOL + "/items", state="folded_compilation", channel=feed["key"])["total"] == 1
    with ctx.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("UPDATE caretaker_jobs SET enabled=0 WHERE job_id=?", (JOB,))
        report = source_changes.undo_latest(c, adapter.source)
        assert report["restored"] == 3
        for table in ("work_unresolved","work_issue_details","work_origins","personal_works"):
            assert c.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0
    check_no_sends(ctx)
