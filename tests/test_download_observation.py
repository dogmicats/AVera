"""Provider-neutral receipt observation against a real, temporary center and two owners."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from server.downloads import dispatch, observation as obs, queue as q
from server.downloads.service import DownloadCenter
from test_download_center import BASE, LEFT, RIGHT, attach, connect, put, txn, viewer
from test_download_remote_queue_and_cancel import _insert_tracked
from test_local_copies import accept, finish, prepare, sample, select
from test_subscription_inventory import api


def setup(api, monkeypatch):
    client, ctx = api
    now = [int(time.time())]
    clock = SimpleNamespace(time=lambda: now[0], monotonic=time.monotonic)
    monkeypatch.setattr(obs, "time", clock)
    monkeypatch.setattr(dispatch, "time", clock)
    recv = attach(ctx)
    connect(client)
    recv.calls.clear()
    ctx.downloads.dispatch.enabled = True
    entry = ctx.plugins._download_providers[LEFT]
    entry.update(revision="b"*64, queue_scope="cloud-jobs", queue_stage="cloud")
    target = _insert_tracked(ctx, idx=1, state="running", updated_at="2001-01-01T00:00:00Z")
    return client, ctx, now, recv, entry, target


def spin(ctx, now, count=16):
    for _ in range(count):
        now[0] += 120
        ctx.downloads.dispatch.step(1, "n38-001")


def view(client, tab="active"):
    resp = client.get(BASE,params={"tab":tab})
    assert resp.is_success
    return resp.json()


def unit(n, ready=False):
    return dict(unit_id=f"unit-{n}", owned=True, account_ref="original-1", remote_id=f"rem-{n}", ready=ready)


def runtime(now, **changes):
    return {**dict(scope="cloud-jobs", stage="cloud", account_ref="original-1", capacity=1, shared=True,
                   complete=True, paginated=False, includes_external=True, runtime=True, flow_revision="round-1",
                   observed_at=now[0], occupied=[unit(1),unit(1)], waiting=[unit(2, True)]), **changes}


def fill(ctx, now, recv):
    waiting = _insert_tracked(ctx, idx=2, state="submitted", updated_at="2001-01-01T00:00:00Z")
    for _ in range(16):
        now[0] += 120
        recv.query=dict(state="running",progress=0,queue_snapshot=runtime(now))
        ctx.downloads.dispatch.step(1,"n38-001")
    return waiting


def test_times_and_progress_are_not_interchangeable(api,monkeypatch):
    client,ctx,now,recv,entry,tid = setup(api,monkeypatch)
    recv.query = dict(state="running", progress=0, bytes_done=0)
    spin(ctx, now, 15)
    assert view(client)["items"][0]["observation"]["status"] == "watching"
    recv.query["bytes_done"]=1
    spin(ctx, now, 15)
    recv.query["progress"]=.01
    spin(ctx, now, 15)
    row = view(client)["items"][0]
    assert row["observation"]["status"]=="watching" and row["progress"] == 0
    spin(ctx,now,1)
    card = view(client)
    info = card["items"][0]["observation"]
    assert not card["queue_alerts"] and info["status"]=="stalled"
    assert 300 <= info["next_check_at"]-now[0] <= 330
    assert info["last_progress_at"] == now[0]-1800 and info["last_success_at"]==now[0]
    assert "长时间" in client.get(BASE+"/activity?details=true").json()["items"][0]["status"]
    with txn(ctx) as c:
        assert c.execute("select count(*) from download_receipts").fetchone()[0]==0
        assert c.execute("select count(*) from download_observations").fetchone()[0]==1
    reopened = DownloadCenter(ctx.db,ctx.plugins,ctx.smart_groups,dispatch=True)
    assert reopened.listing(1)["items"][0]["observation"]==info
    assert reopened.dispatch.tick()==0
    now[0]+=330
    recv.query["bytes_done"]=8
    reopened.dispatch.step(1,tid)
    assert view(client)["items"][0]["observation"]["status"]=="watching"
    assert {name for name,_ in recv.calls}=={"query"}


def test_missing_stale_and_unreadable_observations_break_continuity(api, monkeypatch):
    client,ctx,now,recv,entry,tid = setup(api,monkeypatch)
    recv.query=dict(state="running",progress=33)
    spin(ctx,now,16)
    assert view(client)["items"][0]["observation"]["status"]=="stalled"
    good = now[0]
    for reply in [dict(state="running"),dict(state="unavailable"),
                  dict(state="running",progress=0,observed_at=good-10)]:
        now[0]+=700
        recv.query=reply
        ctx.downloads.dispatch.step(1,tid)
        row=view(client)["items"][0]
        assert row["observation"]["status"]=="unknown"
        assert row["observation"]["last_success_at"]==good and row["progress"]==33
    recv.query = dict(state="running",progress=33)
    now[0]+=1800
    spin(ctx,now,1)
    assert view(client)["items"][0]["observation"]["status"]=="watching"
    recv.query["phase"]="verifying"
    spin(ctx,now,17)
    assert view(client)["items"][0]["observation"]["status"]=="watching"
    recv.query["phase"]="running"
    spin(ctx,now,16)
    assert view(client)["items"][0]["observation"]["status"]=="stalled"
    recv.query["progress"]=11
    now[0]+=330
    spin(ctx,now,1)
    assert view(client)["items"][0]["observation"]["status"]=="watching"
    now[0]+=5000
    assert view(client)["items"][0]["observation"]["status"]=="unknown"


def test_runtime_queue_scope_full_waiting_and_no_turnover_required(api,monkeypatch):
    client,ctx,now,recv,entry,tid = setup(api,monkeypatch)
    other = viewer(client)
    waiting=fill(ctx,now,recv)
    data = client.get(BASE+"?limit=1").json()
    alert, = data["queue_alerts"]
    assert len(data["items"])==1
    assert (alert["waiting"],alert["stalled"],alert["capacity"],alert["occupied"]) == (1,1,1,1)
    assert all(s not in str(alert) for s in ("original-1","rem-1","unit-1","cloud-jobs","related"))
    key = alert["key"]
    page=client.get(BASE,params=dict(queue=key,offset=1,limit=1)).json()
    assert page["items"][0]["task_id"]==waiting and page["queue_alerts"]==[alert]
    assert page["items"][0]["observation"]["queue_role"]=="waiting"
    hidden = client.get(BASE,headers=other,params={"queue":key}).json()
    assert hidden["queue_alerts"]==hidden["items"]==[]
    new = put(ctx)
    with txn(ctx) as db:
        db.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?",(new["task_id"],))
    assert ctx.downloads.dispatch.step(1,new["task_id"])["state"]=="queued"
    assert not any(op=="submit" for op,_ in recv.calls)
    # An unrelated account, unreadable provider or a page transition cannot fabricate capacity.
    ctx.plugins._download_providers.pop(LEFT)
    assert view(client)["queue_alerts"]==[]
    ctx.plugins._download_providers[LEFT]=entry
    now[0]+=65
    recv.query=dict(state="submitted",progress=0,queue_snapshot=runtime(now,flow_revision="round-2", occupied=[]))
    ctx.downloads.dispatch.step(1,waiting)
    assert not view(client)["queue_alerts"]
    now[0]+=65
    ctx.downloads.dispatch.step(1,new["task_id"])
    assert [op for op,_ in recv.calls].count("submit")==1


def test_fresh_saturation_blocks_immediately_and_recovers(api, monkeypatch):
    client, ctx, now, recv, entry, tid = setup(api, monkeypatch)
    recv.query = dict(state="running", progress=0, queue_snapshot=runtime(
        now, capacity=5, occupied=[unit(1)] + [dict(unit_id=f"ext-{i}", owned=False) for i in range(4)],
        waiting=[]))
    ctx.downloads.dispatch.step(1, tid)
    new = put(ctx)
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?", (new["task_id"],))
        assert obs.saturated(c, 1, LEFT, entry)
        assert not obs.saturated(c, 1, LEFT, {**entry, "queue_scope": ""})
    result = ctx.downloads.dispatch.step(1, new["task_id"])
    assert result["state"] == "queued" and result["issue"] == "queue_full"
    assert {"pause", "cancel"} <= set(q.actions(result))
    item = next(x for x in client.get(BASE + "/activity?details=true").json()["items"]
                if x.get("id") == new["task_id"])
    assert item["bucket"] == "active" and not item["problem"]
    assert not any(op == "submit" for op, _ in recv.calls)
    now[0] += 61
    recv.query["queue_snapshot"] = runtime(now, capacity=5, occupied=[unit(1)], waiting=[])
    ctx.downloads.dispatch.step(1, tid)
    assert ctx.downloads.dispatch.step(1, new["task_id"])["issue"] == ""
    assert any(op == "submit" for op, _ in recv.calls)
    now[0] += obs.FRESH + 1
    with txn(ctx) as c:
        assert not obs.saturated(c, 1, LEFT, entry)


def test_capacity_not_inferred_from_partial_scope_or_stale_snapshots(api,monkeypatch):
    client,ctx,now,recv,entry,tid=setup(api,monkeypatch)
    waiting=fill(ctx,now,recv)
    assert view(client)["queue_alerts"]
    now[0]+=181
    assert not view(client)["queue_alerts"]
    for change in [dict(paginated=True),dict(complete=False),dict(includes_external=False),
                   dict(runtime=False),dict(stage="intermediate"),dict(scope="another"),
                   dict(account_ref="other"),dict(occupied=[]),dict(waiting=[]),dict(waiting=[unit(2)]),
                   dict(capacity=5),dict(capacity=False),dict(waiting=[unit(1,True)])]:
        for i in range(2):
            now[0]+=75
            recv.query=dict(state="submitted",progress=0,queue_snapshot=runtime(now, **change))
            ctx.downloads.dispatch.step(1,waiting)
        assert not view(client)["queue_alerts"]


def test_timeout_does_not_serialize_other_tasks_or_allow_late_overwrite(api,monkeypatch):
    client,ctx,now,recv,entry,tid=setup(api,monkeypatch)
    monkeypatch.setattr(obs,"POLL_TIMEOUT",1)
    active=_insert_tracked(ctx,idx=2,state="running",updated_at="2001-01-01")
    entered,release,finished=threading.Event(),threading.Event(),threading.Event()
    def plugin(op,payload):
        if payload["task_id"] == tid:
            entered.set()
            try:
                release.wait(6)
                return dict(state="downloaded",progress=100)
            finally:
                finished.set()
        return recv(op,payload)
    entry["handler"]=plugin
    recv.query=dict(state="running",progress=52)
    try:
        with ThreadPoolExecutor(2) as pool:
            future=pool.submit(ctx.downloads.dispatch.step,1,tid)
            assert entered.wait(2)
            # Same owner and service; do not hold a writer lock or serialize unrelated work.
            assert ctx.downloads.dispatch.step(1,active)["progress"]==52
            assert not future.done()
            assert ctx.downloads.dispatch.step(1,tid,check_revision=1)["revision"]==1
            pending=future.result(timeout=3)
            assert pending["state"]=="running" and pending["issue"]=="query_later"
            assert ctx.downloads.change(1,tid,"dismiss",pending["revision"])["state"]=="cancelled"
    finally:
        release.set()
    assert finished.wait(3)
    assert [t["task_id"] for t in view(client)["items"]]==[active]
    with txn(ctx) as db:
        assert q.get_task(db,1,tid)["state"]=="cancelled"
    assert [op for op,_ in recv.calls]==["query"]


def test_retry_after_and_refresh_never_requery_early(api,monkeypatch):
    client,ctx,now,recv,entry,tid=setup(api,monkeypatch)
    recv.query=dict(state="unavailable",retry_after=450)
    spin(ctx,now,1)
    task=view(client)["items"][0]
    for _ in range(5):
        now[0]+=80
        assert client.post(BASE+"/tasks/"+tid,json={"action":"check","revision":task["revision"]}).is_success
        view(client)
        assert ctx.downloads.dispatch.tick()==0
    assert len(recv.calls)==1
    now[0]+=60
    recv.query=dict(state="downloaded")
    assert ctx.downloads.dispatch.step(1,tid)["state"]=="downloaded"
    assert len(recv.calls)==2


def test_slow_service_checks_have_their_own_bounded_turn(api,monkeypatch):
    client,ctx,now,recv,entry,tid=setup(api,monkeypatch)
    recv.query=dict(state="running",progress=0)
    spin(ctx,now)
    for i in range(2,10):
        _insert_tracked(ctx,idx=i,state="running",updated_at="2001-01-01")
    other=attach(ctx,RIGHT)
    connect(client,RIGHT)
    new=put(ctx,provider=RIGHT)
    with txn(ctx) as db:
        db.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?",(new["task_id"],))
    now[0]+=350
    recv.calls.clear()
    assert ctx.downloads.dispatch.tick()==6
    got=[data["task_id"] for op,data in recv.calls if op=="query"]
    assert tid in got and len(got)==len(set(got))==5
    assert sum(op=="submit" for op,_ in other.calls)==1


def test_slow_receipt_and_send_do_not_block_other_owners_services_or_copies(api, monkeypatch, tmp_path, sample):
    client, ctx, clock, recv, entry, slow = setup(api, monkeypatch)
    source, target, iid, sid = prepare(api, tmp_path, sample)
    user = viewer(client)
    path = BASE + "/providers/" + LEFT
    for route, payload in (("status", {}), ("folders", {"parent_id": "0"}),
                           ("destination", {"key": "default", "folder_id": "7"})):
        assert client.post(path + "/" + route, json=payload, headers=user).is_success
    recv.query = dict(state="running", progress=0)
    spin(ctx, clock)
    recv.calls.clear()
    other = attach(ctx, RIGHT)
    connect(client, RIGHT)
    healthy = _insert_tracked(ctx, idx=2, state="running", updated_at="2001-01-01")
    queued = put(ctx, ck="CASE-301")
    cross = put(ctx, ck="CASE-302", uid=2)
    new = put(ctx, ck="CASE-303", provider=RIGHT, link="magnet:?xt=urn:btih:" + "d"*40)
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET not_before=0 WHERE state='queued'")
    clock[0] += 350
    reading, sending, release = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def delayed(op, data):
        key = data["task_id"]
        calls.append((op, key))
        if key in (slow, queued["task_id"]):
            (reading if op == "query" else sending).set()
            if not release.wait(15):
                raise TimeoutError
        if op == "query" and key == healthy:
            return dict(state="running", progress=65)
        return recv(op, data)

    entry["handler"] = delayed
    scheduler = ctx.downloads.dispatch
    try:
        assert scheduler.tick(background=True) == 5
        assert reading.wait(2) and sending.wait(2)
        with txn(ctx) as c:
            assert q.get_task(c, 1, healthy)["progress"] == 65
            assert q.get_task(c, 2, cross["task_id"])["state"] == "submitted"
            assert q.get_task(c, 1, new["task_id"])["state"] == "submitted"
        assert scheduler.tick(background=True) == 0
        accept(client, select(client, iid, sid))
        assert finish(ctx, iid)["state"] == "ready"
        saved, = target.rglob("*.mp4")
        assert saved.read_bytes() == source.read_bytes() == sample
        assert calls.count(("query", slow)) == calls.count(("submit", queued["task_id"])) == 1
        assert calls.count(("submit", cross["task_id"])) == 1
        assert [op for op, _ in other.calls].count("submit") == 1
        assert not any(op == "cancel" for op, _ in calls)
    finally:
        release.set()
        deadline = time.monotonic() + 5
        while (scheduler._sending or scheduler._checking) and time.monotonic() < deadline:
            time.sleep(.01)
    with txn(ctx) as c:
        assert q.get_task(c, 1, queued["task_id"])["state"] == "submitted"
        assert q.get_task(c, 1, slow)["remote_id"] == "rem-1"


def test_ambiguous_checks_use_the_original_receipt_and_collapse(api, monkeypatch):
    client, ctx, clock, recv, entry, tid = setup(api, monkeypatch)
    recv.query = dict(state="needs_review")
    task = ctx.downloads.dispatch.step(1, tid)
    assert task["state"] == "needs_review"
    path = BASE + "/tasks/" + tid
    recv.query.update(retry_after=90)
    for delay in (0, 1, 10, 78):
        clock[0] += delay
        assert client.post(path, json=dict(action="check", revision=task["revision"])).is_success
    assert [op for op,_ in recv.calls] == ["query","query"]
    clock[0] += 2
    recv.query = dict(state="downloaded")
    assert ctx.downloads.dispatch.step(1, tid, check_revision=task["revision"])["state"] == "downloaded"
    assert all(data["remote_id"] == "rem-1" for _, data in recv.calls)


def test_many_stalled_checks_keep_an_independent_round_robin_after_restart(api, monkeypatch):
    client, ctx, clock, recv, entry, first = setup(api, monkeypatch)
    recv.query = dict(state="running", progress=0)
    ids = [first] + [_insert_tracked(ctx, idx=i, state="running", updated_at="2000-01-01")
                     for i in range(2, 32)]
    with txn(ctx) as c:
        for tid in ids:
            task = q.get_task(c, 1, tid)
            c.execute("INSERT INTO download_observations(task_id,binding,phase,status,baseline,sampled,percent) "
                      "VALUES(?,?,'running','stalled',?,?,0)",
                      (tid, obs.binding(task, entry), clock[0] - 2400, clock[0]))
    new = _insert_tracked(ctx, idx=32, state="running", updated_at="2000-01-01")
    scheduler = ctx.downloads.dispatch
    for i in range(5):
        if i == 2:
            scheduler = DownloadCenter(ctx.db, ctx.plugins, ctx.smart_groups, dispatch=True).dispatch
        assert scheduler.tick() == (2 if i in (0, 4) else 1)
        clock[0] += 15
    keys = [data["task_id"] for op, data in recv.calls if op == "query"]
    assert [k for k in keys if k != new] == ids[:5] and keys.count(new) == 2
