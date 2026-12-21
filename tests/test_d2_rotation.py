"""Local orders through real HTTP, sqlite and simulated receivers. No network."""
import time
import hashlib
from concurrent.futures import ThreadPoolExecutor

import pytest

from server.downloads import rotation, observation as obs, queue as q, remote_cancel
from test_download_order_routes import incoming, change, prepare
from test_download_center import BASE, LEFT, RIGHT, txn
from test_download_intents import planned, confirm
from test_download_selection import scoped, sent
from test_subscription_inventory import api


def setup_orders(scoped, enabled=True):
    client,ctx,printer,_ = scoped
    secondary = prepare(client,ctx)
    entry = ctx.plugins._download_providers[LEFT]
    entry.update(rotation=True,supports_cancel=True,cancel_scope="intermediate",queue_scope="offline",
                 queue_stage="intermediate")
    change(ctx, editions={})
    with txn(ctx) as c:
        version=rotation.policy(c,1,LEFT,entry)["revision"]
    if enabled:
        res=client.post(BASE+"/rotation",json=dict(provider=LEFT,revision=version,enabled=True,backup=True))
        assert res.status_code==200, res.text
    ids=[]
    for i in range(2):
        draft=incoming(client, "DOC-33"+str(i), LEFT, "ab"[i])
        tid=confirm(client,draft,planned(client,draft)).json()["task"]["task_id"]
        ids.append(tid)
        printer.result=dict(state="submitted" if i else "running",remote_id="job-"+str(i),progress=0)
        with txn(ctx) as c:
            c.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?",(tid,))
        result=ctx.downloads.dispatch.step(1,tid)
        assert result["state"]==printer.result["state"],(result["state"],result["issue"])
    assert len(sent(printer))==2
    calls=[]
    control=dict(stopped=True)
    def handle(op,p):
        calls.append((op,p.copy()))
        identity={key:p[key] for key in ("request_id","remote_id","account_ref")}
        if op=="cancel":
            assert p["delete_files"] is False and p["rotation"]
            if control.get("timeout"):
                raise TimeoutError
            evidence = dict(identity, task_id=p["task_id"], resource_id=p["resource_id"], final=True,
                            outcome="cancelled", retry_pending=False, file_created=False, observed=int(time.time()),
                            cloud_digest=hashlib.sha256(b"isolated-cloud-order").hexdigest())
            evidence.update(control.get("proof", {}))
            return dict(identity,state="cancelled",scope="intermediate",confirmed=True,cloud_stopped=control["stopped"],
                        terminal=None if control.get("no_proof") else evidence)
        assert op=="query"
        lane=dict(running=["job-0"]+["busy-"+str(i) for i in range(4)],
                  pending=["job-"+str(i) for i in range(1,96)],observed_at=int(time.time()),
                  account_ref=p["account_ref"],complete_for_owner=not control.get("incomplete"))
        return dict(identity,state="running",progress=control.get("progress",0),lane=lane,
                    can_cancel=True,cancel_scope="intermediate")
    entry["handler"]=handle
    with txn(ctx) as c:
        first=q.get_task(c,1,ids[0])
        ans=handle("query",first)
        obs.reserve(c,first,entry,False)
        obs.record(c,first,entry,ans)
        c.execute("UPDATE download_observations SET status='stalled',phase='running',baseline=sampled-3700,"
                  "lease_until=0,lease='',advanced=0,percent=0 WHERE task_id=?",(ids[0],))
        old = dict(ans, lane=dict(ans["lane"], observed_at=ans["lane"]["observed_at"] - 150))
        assert rotation.record(c,first,entry,old)
        assert rotation.record(c,first,entry,ans)
        if enabled:
            assert rotation._candidates(c,1,LEFT,entry,int(time.time()))
            assert remote_cancel.option(ctx.downloads,c,first,entry)
    calls.clear()
    return ids,control,calls,secondary


@pytest.mark.parametrize("fault",["none","unknown","progress","incomplete","timeout","old","quota"])
def test_safe_turnover(scoped, fault):
    client,ctx,*_=scoped
    ids,control,calls,second=setup_orders(scoped,enabled=fault!="old")
    if fault=="old":
        with txn(ctx) as c:
            rev=rotation.policy(c,1,LEFT,ctx.plugins._download_providers[LEFT])["revision"]
        rotation.configure(ctx.downloads,1,LEFT,rev,True,True)
    if fault=="quota":
        with txn(ctx) as c:
            c.execute("UPDATE download_accounts SET state='waiting_quota' WHERE provider=?",(RIGHT,))
    control.update(stopped=fault!="unknown",progress=8 if fault=="progress" else 0,
                   incomplete=fault=="incomplete",timeout=fault=="timeout")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(rotation.service,[ctx.downloads]*2))
    rotation.service(ctx.downloads)
    cancels=[p["remote_id"] for op,p in calls if op=="cancel"]
    assert cancels==([] if fault in ("progress","old","incomplete") else ["job-0"])
    with txn(ctx) as c:
        first,other=[q.get_task(c,1,i) for i in ids]
        assert other["state"]=="submitted" and other["provider"]==LEFT
        assert first["provider"]==(RIGHT if fault in ("none","quota") else LEFT), (first["state"],first["issue"])
        if fault=="quota":
            assert first["state"]=="waiting_quota"
        if fault=="none":
            c.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?",(ids[0],))
    if fault=="none":
        ctx.downloads.dispatch.step(1,ids[0])
        rotation.service(ctx.downloads)
    assert len(sent(second))==int(fault=="none")


def test_alternate(scoped):
    from test_download_order_routes import refuse
    import json
    client,ctx,*_=scoped
    ids,control,calls,second=setup_orders(scoped)
    rotation.service(ctx.downloads)
    rotation.service(ctx.downloads)
    second.result=refuse
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?",(ids[0],))
        original=q.get_task(c,1,ids[0])
        item=c.execute("SELECT meta_json FROM subscription_pool_items WHERE canonical_key='DOC-330'").fetchone()
        meta=json.loads(item[0])
        other=original["uri"].replace("a"*32,"e"*32)
        meta["links"]=[original["uri"],other,other,other.replace("DOC-330","DOC-998").replace("e"*32,"f"*32)]
        c.execute("UPDATE subscription_pool_items SET meta_json=? WHERE canonical_key='DOC-330'",(json.dumps(meta),))
    result=ctx.downloads.dispatch.step(1,ids[0])
    assert result["issue"]=="backup_refused",result["issue"]
    path=BASE+"/tasks/"+ids[0]+"/alternatives"
    body=dict(revision=result["revision"])
    preview=client.post(path,json=body)
    assert preview.is_success,preview.text
    options=preview.json()["items"]
    assert len(options)==1 and "ed2k:" not in preview.text
    assert not client.post(path,json=dict(body,choice="0"*32)).is_success
    selection=dict(body,choice=options[0]["choice"])
    assert client.post(path,json=selection).is_success
    assert not client.post(path,json=selection).is_success
    assert len(sent(second))==1
    with txn(ctx) as c:
        current=q.get_task(c,1,ids[0])
        assert current["uri"]==other and current["state"]=="queued" and not current["request_id"]
        assert c.execute("SELECT count(*) FROM download_recoveries").fetchone()[0]==1


def test_release_then_promotion(scoped,monkeypatch):
    client,ctx,*_=scoped
    ids,control,calls,second=setup_orders(scoped)
    control.update(stopped=False)
    rotation.service(ctx.downloads)
    entry=ctx.plugins._download_providers[LEFT]
    with txn(ctx) as c:
        first=q.get_task(c,1,ids[0])
        peer=q.get_task(c,1,ids[1])
        assert first["issue"]=="cancel_unknown" and peer["state"]=="submitted"
        sample=rotation._sample(c,1,LEFT)
        monkeypatch.setattr(time,"time",lambda:sample["sampled"]+10)
        reply=entry["handler"]("query",peer)
        reply["lane"].update(running=[],pending=["job-1","job-2"])
        assert rotation.record(c,peer,entry,reply)
        assert rotation._rule(c,1,LEFT)["last_task"] == ids[0]
        monkeypatch.setattr(time,"time",lambda:sample["sampled"]+15)
        reply=entry["handler"]("query",peer)
        reply["lane"].update(running=["job-1"],pending=["job-2"])
        assert rotation.record(c,peer,entry,reply)
        assert not rotation._rule(c,1,LEFT)["last_task"]
        c.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?",(ids[1],))
    ctx.downloads.dispatch.step(1,ids[1])
    with txn(ctx) as c:
        assert q.get_task(c,1,ids[1])["state"]=="running"
        assert c.execute("SELECT count(*) FROM download_receipts WHERE event='reserve'").fetchone()[0]==2
    assert not sent(second) and [p["remote_id"] for op,p in calls if op=="cancel"]==["job-0"]


def test_partition(scoped):
    client,ctx,*_=scoped
    ids,control,calls,second=setup_orders(scoped)
    res=client.get(BASE).json()
    assert res["schedule"]["groups"]=={"waiting":1,"stalled":1}
    assert res["schedule"]["lanes"][0]["busy"]==5
    assert "job-0" not in str(res)
    wait=client.get(BASE+"?queue=group-waiting").json()
    assert wait["total"]==1 and wait["items"][0]["task_id"]==ids[1]
    assert not calls and not sent(second)
    entry = ctx.plugins._download_providers[LEFT]
    entry.update(authorization="external",rotation=False,supports_cancel=False)
    lane = client.get(BASE).json()["schedule"]["lanes"][0]
    assert lane["unsupported"] and not lane["enabled"] and not lane["available"]
    assert not calls and not sent(second)


def test_incomplete_terminal_receipts_never_allow_fallback(scoped):
    _, ctx, *_ = scoped
    ids, control, calls, second = setup_orders(scoped)
    control.update(no_proof=True)
    rotation.service(ctx.downloads)
    rotation.service(ctx.downloads)
    with txn(ctx) as c:
        row = q.get_task(c, 1, ids[0])
        assert row["issue"] == "cancel_unknown" and row["provider"] == LEFT
        assert not c.execute("SELECT 1 FROM download_stop_evidence").fetchone()
        state = c.execute("SELECT * FROM download_rotations WHERE task_id=?", (ids[0],)).fetchone()
        entry = ctx.plugins._download_providers[LEFT]
        payload = {k: row[k] for k in ("task_id","request_id","remote_id","resource_id","account_ref")}
        identity = {k:row[k] for k in ("request_id","remote_id","account_ref")}
        valid = dict(**payload, final=True, outcome="cancelled", retry_pending=False, file_created=False,
                     cloud_digest=hashlib.sha256(b"trusted-id").hexdigest(), observed=state["requested"])
        for edit in [dict(resource_id="other"),dict(task_id="other"),dict(remote_id="different"),
                     dict(account_ref="another"),dict(request_id="different"),dict(cloud_digest=""),
                     dict(file_created=True),dict(retry_pending=True),dict(final=False),dict(outcome="completed"),
                     dict(observed=state["requested"] - 1),dict(observed=int(time.time())+600)]:
            reply = dict(**identity, confirmed=True, scope="intermediate", cloud_stopped=True,
                         terminal={**valid, **edit})
            assert rotation.resolve(c,row,entry,reply,{"state":"cancelled"}) == {"issue":"cancel_unknown"}
            assert not c.execute("SELECT 1 FROM download_stop_evidence").fetchone()
        assert not q.get_task(c,1,ids[1])["paused"]
    assert not sent(second) and len([1 for op,_ in calls if op=="cancel"]) == 1


def test_waiter_must_be_a_continuously_observed_local_order(scoped, monkeypatch):
    _, ctx, *_ = scoped
    ids, control, calls, second = setup_orders(scoped)
    entry = ctx.plugins._download_providers[LEFT]
    baseline = int(time.time())
    with txn(ctx) as c:
        first = q.get_task(c,1,ids[0])
        ans = entry["handler"]("query",first)
        for offset, pending in [(20,["job-2","job-3"]), (100,["job-1","job-2"]), (160,["job-1","job-3"])]:
            monkeypatch.setattr(time, "time", lambda: baseline+offset)
            ans["lane"].update(pending=pending, observed_at=baseline+offset)
            assert rotation.record(c,first,entry,ans)
            assert not rotation._candidates(c,1,LEFT,entry,int(time.time()))
    rotation.service(ctx.downloads)
    assert not sent(second) and not [1 for op,_ in calls if op=="cancel"]


def test_missing_evidence_after_restart_blocks_fallback(scoped):
    _,ctx,*_ = scoped
    ids, control, calls, second = setup_orders(scoped)
    rotation.service(ctx.downloads)
    with txn(ctx) as c:
        assert c.execute("DELETE FROM download_stop_evidence WHERE task_id=?", (ids[0],)).rowcount==1
    rotation.service(ctx.downloads)
    with txn(ctx) as c:
        assert q.get_task(c,1,ids[0])["provider"] == LEFT
    assert not sent(second) and len([1 for op,_ in calls if op=="cancel"]) == 1


def test_preflight_growth_cannot_reuse_a_stale_zero(scoped):
    _,ctx,*_ = scoped
    ids, control, calls, second = setup_orders(scoped)
    control["progress"] = 1
    rotation.service(ctx.downloads)
    control["progress"] = 0
    rotation.service(ctx.downloads)
    with txn(ctx) as c:
        assert c.execute("SELECT baseline FROM download_observations WHERE task_id=?", (ids[0],)).fetchone()[0]==0
        assert not c.execute("SELECT 1 FROM download_cancel_requests").fetchone()
        assert not rotation._sample(c,1,LEFT)
    assert not sent(second) and [op for op,_ in calls] == ["query"]


@pytest.mark.parametrize("fault",["disable","new_login","new_folder","available","grant","late"])
def test_freeze_after_reservation(scoped,fault):
    from test_subscription_inventory import _catalog,_source
    client,ctx,*_=scoped
    ids,control,calls,second=setup_orders(scoped)
    control["stopped"]=fault!="late"
    rotation.service(ctx.downloads)
    with txn(ctx) as c:
        if fault=="disable":
            c.execute("UPDATE download_rotation_rules SET enabled=0")
        if fault=="new_login":
            c.execute("UPDATE download_accounts SET account_ref='another' WHERE provider=?",(RIGHT,))
        if fault=="new_folder":
            c.execute("UPDATE download_destinations SET folder_id='changed' WHERE provider=?",(RIGHT,))
        if fault=="grant":
            c.execute("DELETE FROM download_selection_permissions WHERE user_id=1")
    if fault=="available":
        iid=_catalog(ctx,"DOC-330")
        _source(ctx,iid,"DOC-330.mp4")
    if fault=="late":
        def arrived(op,p):
            assert op=="query"
            return dict(state="downloaded",account_ref=p["account_ref"],remote_id=p["remote_id"],
                        request_id=p["request_id"],progress=100)
        ctx.plugins._download_providers[LEFT]["handler"]=arrived
        with txn(ctx) as c:
            c.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?",(ids[0],))
        ctx.downloads.dispatch.step(1,ids[0])
    rotation.service(ctx.downloads)
    with txn(ctx) as c:
        row=q.get_task(c,1,ids[0])
        if fault=="late":
            assert row["state"]=="downloaded"
        if fault!="available":
            assert row["provider"]==LEFT
        c.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?",(ids[0],))
    if fault=="available":
        ctx.downloads.dispatch.step(1,ids[0])
    assert not sent(second)


def test_thresholds_and_no_global_failover(scoped):
    client,ctx,*_=scoped
    ids,control,calls,second=setup_orders(scoped)
    entry=ctx.plugins._download_providers[LEFT]
    with txn(ctx) as c:
        now=int(time.time())
        def eligible():
            return rotation._candidates(c,1,LEFT,entry,now)
        task=q.get_task(c,1,ids[0])
        assert rotation.throttle(c,task,entry)
        c.execute("UPDATE download_observations SET baseline=sampled-3599")
        assert not eligible()
        c.execute("UPDATE download_observations SET baseline=sampled-3600")
        assert eligible()
        c.execute("UPDATE download_lane_samples SET since=sampled-119")
        assert not eligible()
        c.execute("UPDATE download_lane_samples SET since=sampled-120")
        assert eligible()
        c.execute("UPDATE download_rotation_rules SET strikes=2")
        assert not eligible()
        c.execute("UPDATE download_rotation_rules SET strikes=0")
        c.execute("UPDATE download_tasks SET paused=1 WHERE task_id=?",(ids[1],))
        assert not eligible()
        c.execute("UPDATE download_tasks SET paused=0 WHERE task_id=?",(ids[1],))
        c.execute("UPDATE download_lane_samples SET sampled=sampled-190")
        assert not eligible() and not rotation.throttle(c,task,entry)
    rotation.service(ctx.downloads)
    assert not calls and not sent(second)


def test_quota_returns_once(scoped):
    client,ctx,*_=scoped
    ids,control,calls,second=setup_orders(scoped)
    with txn(ctx) as c:
        c.execute("UPDATE download_accounts SET state='waiting_quota' WHERE provider=?",(RIGHT,))
    rotation.service(ctx.downloads)
    rotation.service(ctx.downloads)
    assert client.get(BASE+"?queue=group-quota").json()["total"]==1
    assert not sent(second)
    assert client.post(BASE+"/providers/"+RIGHT+"/status",json={}).is_success
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?",(ids[0],))
    ctx.downloads.dispatch.step(1,ids[0])
    rotation.service(ctx.downloads)
    assert len(sent(second))==1
