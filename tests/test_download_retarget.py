"""Real HTTP, owner-scoped synthetic services. There is no network or production configuration."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import threading

import pytest

from server.app import create_app
from server.downloads import queue as q, assistant_scope, retarget
from test_source_clues import viewer
from test_download_center import BASE, LEFT, RIGHT, txn, ED, attach, connect
from test_download_intents import planned, confirm, store, resource
from test_download_order_routes import batch_source, change, incoming, PLUGIN, run, after
from test_download_selection import sent, grant
from test_subscription_inventory import _catalog, _source, api

PATH = BASE + "/retarget/"


def configure(c, ctx):
    source = batch_source(c, ctx)
    grant(ctx)
    receivers = {key: ctx.plugins._download_providers[key]["handler"] for key in [LEFT, RIGHT]}
    for pid, receiver in receivers.items():
        receiver.contents = [{"id":"6", "name":"默认位置"}, {"id":"9", "name":"新片"},
                             {"id":"11", "name":"只读", "writable":False}]
        def handler(op, data, *, r=receiver):
            reply = r(op,data)
            if op == "folders":
                reply["items"] = list(r.contents)
            return reply
        ctx.plugins._download_providers[pid]["handler"] = handler
    west = receivers[RIGHT]
    west.state, west.free = "waiting_quota", 0
    assert c.post(BASE + "/providers/" + RIGHT + "/status", json={}).is_success
    assert c.post(BASE + "/batch-choice", json={
        **{k:v for k,v in c.get(BASE).json()["batch_choices"][0].items() if k in ("id","revision")},
        "provider":RIGHT, "duration":"next", "confirm":True,
    }).is_success
    for n in range(1,4):
        name = f"ISLE-{310+n}"
        _source(ctx, _catalog(ctx,name), name)
        link = ED.replace("8100","884000000").replace("sample",name+"-LTX").replace("c"*32,str(n)*32)
        source.pending.append(dict(user_id=1, canonical_key=name, uri=link, source="collection",
                                   source_ref=f"row-{n}", provider=LEFT, destination_key="versions"))
    run(ctx)
    source.pending.clear()
    draft = incoming(c, "ISLE-314", RIGHT, "4")
    assert confirm(c, draft, planned(c, draft)).json()["created"]
    change(ctx, editions={(PLUGIN, "LTX"):after("versions")},batch_providers={(PLUGIN,"LTX"):[LEFT,RIGHT]})
    # A policy transition suspends upgrades until the original source has been verified again.
    plan, _ = preview(c, tasks(c))
    assert [t["eligible"] for t in plan["items"]] == [False, False, False, True]
    run(ctx)
    assert len(tasks(c)) == 4
    assert all(t["state"] == "waiting_quota" and t["provider"] == RIGHT for t in tasks(c))
    return receivers


def tasks(c):
    result=c.get(BASE+"?tab=all")
    assert result.is_success, result.text
    assert result.json()["retarget"]
    return result.json()["items"]


def choose(c, pid=LEFT):
    response = c.post(BASE+"/providers/"+pid+"/folders",json={"parent_id":"0"})
    assert response.is_success and {r["id"] for r in response.json()["items"]} == {"6","9"}


def preview(c, rows, pid=LEFT, folder="9"):
    choose(c,pid)
    query=dict(provider=pid,folder_id=folder,
               items=[dict(task_id=t["task_id"],revision=t["revision"]) for t in rows])
    res=c.post(PATH+"preview",json=query)
    assert res.is_success, res.text
    assert "no-store" in res.headers["cache-control"]
    assert all(s not in res.text for s in ("ed2k://","magnet:?","original-","account_ref","resource_id"))
    view=res.json()
    assert len(view["items"]) == len(rows)
    return view, dict(provider=pid,folder_id=folder,confirm=True,items=[
        {k:t[k] for k in ("task_id","revision","proof")} for t in view["items"] if t["eligible"]])


def snapshot(ctx):
    with ctx.db.user_db() as conn:
        return {name:[tuple(r) for r in conn.execute("SELECT * FROM "+name)] for name in (
            "download_tasks", "download_receipts","download_order_routes","download_confirmations",
            "download_upgrade_permissions","download_selection_permissions","download_destinations",
            "download_batch_choices","download_target_changes","download_intents","download_receiver_pins",
            "subscription_pool_items","download_accounts","download_routes","download_folder_rules",
        )}


def rows(ctx):
    with ctx.db.user_db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM download_tasks ORDER BY id")]


def run_all(ctx):
    with txn(ctx) as conn:
        conn.execute("UPDATE download_tasks SET not_before=0")
    for task in rows(ctx):
        ctx.downloads.dispatch.step(1, task["task_id"])


def test_four_waiting_tasks_change_only_selected_destinations(api):
    c,ctx=api
    receivers=configure(c,ctx)
    before=snapshot(ctx)
    original=rows(ctx)
    cards=tasks(c)
    assert all(t["can_retarget"] for t in cards)
    view,query=preview(c,cards)
    assert view["eligible"]==4, [x["reason"] for x in view["items"]]
    assert all(t["protocol"]=="ed2k" and t["provider"]==RIGHT for t in view["items"])
    assert view["folder"]=="新片" and view["service"]==LEFT and view["state"]=="ready"
    assert snapshot(ctx)==before
    applied=c.post(PATH+"confirm",json=query)
    assert applied.is_success and applied.json()["changed"]==4, applied.text
    again=c.post(PATH+"confirm",json=query)
    assert again.is_success and again.json()["changed"]==0
    changed=rows(ctx)
    for a,b in zip(original,changed):
        for field in ("id","task_id","resource_id","uri","original_item_id","priority","target_mark",
                      "created_at","source_ref","origin","upgrade_grant","paused","user_id","destination_key"):
            assert a[field]==b[field]
        assert b["provider"]==LEFT and b["folder_id"]=="9" and b["state"]=="queued"
    after_state=snapshot(ctx)
    for key in ("download_batch_choices","download_destinations","download_upgrade_permissions",
                "download_selection_permissions","download_accounts","download_routes","download_folder_rules",
                "subscription_pool_items"):
        assert after_state[key]==before[key]
    assert len(after_state["download_target_changes"])==4
    assert all("fallback" not in t["intent"] for t in tasks(c))
    assert not sent(receivers[LEFT]) and not sent(receivers[RIGHT])
    receivers[RIGHT].state="ready"
    receivers[RIGHT].free=60
    assert c.post(BASE+"/providers/"+RIGHT+"/status",json={}).is_success
    run_all(ctx)
    run_all(ctx)
    assert not sent(receivers[RIGHT])
    assert len(sent(receivers[LEFT]))==4
    assert {p["task_id"] for p in sent(receivers[LEFT])}=={t["task_id"] for t in original}
    assert {p["destination"] for p in sent(receivers[LEFT])}=={"9"}

def test_folder_only_preserves_pause_priority_and_never_promotes_a_backup(api):
    c, ctx = api
    receivers = configure(c, ctx)
    task = rows(ctx)[0]
    tid = task["task_id"]
    with txn(ctx) as db:
        for action in ("pause", "prioritize"):
            q.mutate(db, user_id=1, task_id=tid, action=action)
    before = rows(ctx)
    card = next(x for x in tasks(c) if x["task_id"] == tid)
    view, options = preview(c, [card], RIGHT, "6")
    assert not options["items"] and "无需" in view["items"][0]["reason"]
    view, options = preview(c, [card], RIGHT)
    assert view["state"] == "waiting_quota" and view["quota_left"] == 0
    assert view["items"][0]["paused"]
    assert c.post(PATH+"confirm", json=options).json()["changed"] == 1
    changed, *rest = rows(ctx)
    assert rest == before[1:]
    assert changed["paused"] == 1 and changed["priority"] == 100
    assert (changed["provider"], changed["folder_id"], changed["state"]) == (RIGHT, "9", "waiting_quota")
    receivers[RIGHT].state, receivers[RIGHT].free = "ready", 4
    assert c.post(BASE+"/providers/"+RIGHT+"/status", json={}).is_success
    ctx.downloads.dispatch.step(1, tid)
    assert not sent(receivers[RIGHT])
    with txn(ctx) as db:
        q.mutate(db, user_id=1, task_id=tid, action="resume")
        db.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?", (tid,))
    ctx.downloads.dispatch.step(1, tid)
    assert [p["destination"] for p in sent(receivers[RIGHT])] == ["9"]
    assert not sent(receivers[LEFT])


def test_mixed_review_skips_completed_and_held_then_rechecks_each_change(api):
    c, ctx = api
    receivers = configure(c, ctx)
    a, b, gone, held = rows(ctx)
    with txn(ctx) as db:
        q.update(db, gone, "refresh", state="completed", progress=100)
        db.execute("UPDATE download_tasks SET migration_hold=1 WHERE task_id=?", (held["task_id"],))
    cards = tasks(c)
    view, selection = preview(c, cards)
    assert len(view["items"]) == 4 and len(selection["items"]) == view["eligible"] == 2
    assert all(t["reason"] and not t["proof"] for t in view["items"] if not t["eligible"])
    with txn(ctx) as db:
        q.mutate(db, user_id=1, task_id=b["task_id"], action="pause")
    before = rows(ctx)
    applied = c.post(PATH+"confirm", json=selection).json()
    assert applied["changed"] == 1 and len(applied["items"]) == 2
    assert all(it["reason"] or it["changed"] for it in applied["items"])
    moved, *others = rows(ctx)
    assert moved["task_id"] == a["task_id"] and moved["provider"] == LEFT and others == before[1:]
    assert not any(sent(r) for r in receivers.values())


def test_empty_external_id_does_not_prove_non_delivery(api):
    c, ctx = api
    configure(c, ctx)
    touched, lost, legacy, reserved = rows(ctx)
    with txn(ctx) as db:
        saved = q.update(db, touched, "reserve", state="sending")
        q.update(db, saved, "refresh", state="waiting_quota", request_id="", remote_id="")
        db.execute("DELETE FROM download_receipts WHERE task_id=? AND revision=1", (lost["task_id"],))
        db.execute("UPDATE download_tasks SET legacy_order=7 WHERE task_id=?", (legacy["task_id"],))
        db.execute("UPDATE download_tasks SET request_id='reserved' WHERE task_id=?", (reserved["task_id"],))
    assert not any(t["can_retarget"] for t in tasks(c))
    before = snapshot(ctx)
    view, query = preview(c, tasks(c))
    assert not query["items"] and all(t["reason"] for t in view["items"])
    assert snapshot(ctx) == before


def test_preview_ownership_late_login_and_invalid_inputs(api):
    c, ctx = api
    configure(c, ctx)
    _, selection = preview(c, tasks(c)[:1])
    other = viewer(c)
    before = snapshot(ctx)
    assert c.post(PATH+"confirm", headers=other, json=selection).status_code == 403
    with assistant_scope(), pytest.raises(PermissionError):
        retarget.change_targets(ctx.downloads, 1, "other", **selection)
    field = selection["items"][0]
    for invalid in (dict(confirm=False),dict(items=[]), dict(items=[field]*2), dict(items=[field]*51),
                    dict(items=[dict(field, extra="redacted")]),dict(items=[dict(field,proof="redacted")]),
                    dict(folder_id="0"),dict(folder_id="11")):
        reply=c.post(PATH+"confirm", json={**selection, **invalid})
        assert reply.status_code in (409,422,503) and "redacted" not in reply.text
    for patch in (dict(task_id="f"*32),dict(proof="1000000001."+"c"*64),dict(revision=field["revision"]+1)):
        result=c.post(PATH+"confirm",json=dict(selection,items=[dict(field,**patch)])).json()
        assert result["changed"]==0 and result["items"][0]["reason"]
    for key,value in (("folder_id","6"),("provider",RIGHT)):
        result=c.post(PATH+"confirm", json={**selection,key:value})
        assert result.status_code==503 or result.json()["changed"]==0
    with txn(ctx) as db:
        db.execute("UPDATE users SET role='user',can_download=0 WHERE id=1")
    assert c.post(PATH+"confirm", json=selection).status_code==403
    assert snapshot(ctx)==before


@pytest.mark.parametrize("reason", ["removed","renamed","readonly","ambiguous","expired","receiver","protocol",
                                    "old_missing","old_user","old_folder","old_disabled","quota","source","grant",
                                    "offline_target","wrong_resource","lost_receipt"])
def test_change_after_preview_rejects_stale_target_and_original(api, reason):
    c, ctx = api
    receivers = configure(c, ctx)
    new = receivers[LEFT]
    first = rows(ctx)[0]
    task = next(t for t in tasks(c) if t["task_id"] == first["task_id"])
    _, selection = preview(c, [task])
    with txn(ctx) as db:
        if reason == "removed":
            new.contents = [dict(id="19", name="新片")]
        elif reason == "renamed":
            new.contents[1]["name"] = "已更名"
        elif reason == "readonly":
            new.contents[1]["can_write"] = False
        elif reason == "ambiguous":
            new.contents.append(dict(id="12",name="新片"))
        elif reason == "expired":
            db.execute("UPDATE download_accounts SET state='waiting_login' WHERE provider=?", (LEFT,))
        elif reason == "receiver":
            ctx.plugins._download_providers[LEFT]["revision"] = "another"
        elif reason == "protocol":
            ctx.plugins._download_providers[LEFT]["protocols"] = ("magnet",)
        elif reason == "old_missing":
            db.execute("DELETE FROM download_accounts WHERE provider=?", (RIGHT,))
        elif reason == "old_user":
            db.execute("UPDATE download_accounts SET account_ref='other' WHERE provider=?", (RIGHT,))
        elif reason == "old_folder":
            db.execute("DELETE FROM download_destinations WHERE provider=?", (RIGHT,))
        elif reason == "old_disabled":
            ctx.plugins._download_providers.pop(RIGHT)
        elif reason == "quota":
            db.execute("UPDATE download_accounts SET quota_left=0,state='waiting_quota' WHERE provider=?", (LEFT,))
        elif reason == "source":
            db.execute("UPDATE download_upgrade_permissions SET refresh_error=1")
        elif reason == "grant":
            db.execute("DELETE FROM download_upgrade_permissions")
        elif reason == "offline_target":
            _source(ctx, first["original_item_id"], "new-LTX", ["LTX"], online=False)
        elif reason == "wrong_resource":
            db.execute("UPDATE download_tasks SET uri=? WHERE task_id=?", (ED,first["task_id"]))
        else:
            q.update(db, first, "reserve", request_id="case", state="needs_review")
    before = snapshot(ctx)
    result = c.post(PATH+"confirm",json=selection)
    assert result.status_code in (403,409,503) or (result.json()["changed"]==0 and result.json()["items"][0]["reason"])
    assert snapshot(ctx)==before and not any(sent(r) for r in receivers.values())

def test_simultaneous_confirmation_and_restart_have_one_durable_binding(api):
    c, ctx = api
    original = configure(c, ctx)
    _, selection = preview(c, tasks(c))
    with ThreadPoolExecutor(2) as pool:
        results = [p.result(timeout=10) for p in
                   [pool.submit(c.post, PATH+"confirm", json=selection) for _ in range(2)]]
    assert sorted(x.json()["changed"] for x in results) == [0,4]
    assert len(snapshot(ctx)["download_target_changes"]) == 4
    assert not any(sent(r) for r in original.values())
    restart = create_app(ctx.settings).state.ctx
    restart.downloads.dispatch.upgrades_only=True
    restart.plugins.reload_all()
    fresh = {}
    for pid in (LEFT,RIGHT):
        fresh[pid] = attach(restart, pid)
        restart.plugins._download_providers[pid]["revision"] = hashlib.sha256(pid.encode()).hexdigest()
    run(restart)
    run_all(restart)
    run_all(restart)
    assert not sent(fresh[RIGHT])
    assert len({t["task_id"] for t in sent(fresh[LEFT])}) == len(sent(fresh[LEFT])) == 4
    assert all(t["destination"] == "9" for t in sent(fresh[LEFT]))


def test_dispatch_claim_wins_before_confirm_and_lost_receipt_cannot_move(api, monkeypatch):
    c, ctx = api
    receivers = configure(c, ctx)
    old = receivers[RIGHT]
    old.state, old.free = "ready", 3
    assert c.post(BASE+"/providers/"+RIGHT+"/status", json={}).is_success
    first = rows(ctx)[0]
    tid = first["task_id"]
    with txn(ctx) as db:
        db.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?", (tid,))
    _, selection = preview(c, [first])
    assert selection["items"]
    dispatching = threading.Event()
    proceed = threading.Event()
    def hold(data):
        dispatching.set()
        assert proceed.wait(8)
        raise TimeoutError("synthetic lost response")
    old.result = hold
    # Make the two accounts use distinct locks for this race even on hash collisions.
    guards = {k:threading.RLock() for k in (LEFT, RIGHT)}
    monkeypatch.setattr(ctx.downloads.access, "guard", lambda _uid,pid: guards[pid])
    with ThreadPoolExecutor(1) as runner:
        pending = runner.submit(ctx.downloads.dispatch.step, 1, tid)
        try:
            assert dispatching.wait(5)
            assert rows(ctx)[0]["state"] == "sending"
            result = c.post(PATH+"confirm",json=selection)
            assert result.json()["changed"]==0
        finally:
            proceed.set()
        pending.result(timeout=10)
    final = rows(ctx)[0]
    assert final["state"] == "needs_review" and not final["remote_id"]
    assert not preview(c,[final])[0]["eligible"]
    assert len(sent(old))==1 and not sent(receivers[LEFT])


def test_failure_after_partial_sql_cannot_split_task_authority(api, monkeypatch):
    c, ctx = api
    configure(c, ctx)
    _, selection = preview(c, tasks(c))
    real = retarget._apply
    def broken(db, task, *args):
        real(db,task,*args)
        if task["canonical_key"]=="ISLE-314":
            raise ValueError("injected")
    monkeypatch.setattr(retarget, "_apply", broken)
    before = snapshot(ctx)
    result = c.post(PATH+"confirm",json=selection)
    assert result.is_success and result.json()["changed"]==3
    assert "injected" not in result.text
    after = snapshot(ctx)
    assert before["download_confirmations"] == after["download_confirmations"]
    assert len(after["download_target_changes"]) == 3
    assert before["download_tasks"][-1] == after["download_tasks"][-1]
    assert rows(ctx)[-1]["provider"] == RIGHT


def test_non_restricted_saved_link_can_change_directory_after_explicit_selection(api):
    c, ctx = api
    ctx.downloads.dispatch.enabled = True
    receivers = {}
    for pid in (LEFT, RIGHT):
        receivers[pid] = attach(ctx, pid)
        ctx.plugins._download_providers[pid]["revision"] = hashlib.sha256(pid.encode()).hexdigest()
        connect(c, pid)
    draft = dict(link_id=store(c, resource()), provider=RIGHT)
    assert confirm(c, draft, planned(c,draft)).json()["created"]
    destination = LEFT
    resp = c.post(BASE+"/providers/"+destination+"/folders",json={"parent_id":"0"})
    assert resp.is_success
    original = tasks(c)[0]
    request = dict(provider=destination, folder_id="6",
                   items=[dict(task_id=original["task_id"], revision=original["revision"])])
    result = c.post(PATH+"preview",json=request)
    assert result.json()["eligible"]==1, result.text
    request["items"][0]["proof"]=result.json()["items"][0]["proof"]
    assert c.post(PATH+"confirm",json=dict(request, confirm=True)).json()["changed"]==1
    run_all(ctx)
    assert not sent(receivers[RIGHT]) and len(sent(receivers[LEFT]))==1

def early_order(ctx, *, blank=True):
    task = rows(ctx)[0]
    tid = task["task_id"]
    with txn(ctx) as db:
        # Old source directly enqueued the upgrade before the planning step
        # existed. Only the original selection and the pinned service survive.
        db.execute("DELETE FROM download_intents WHERE task_id=?", (tid,))
        db.execute("DELETE FROM download_receiver_pins WHERE task_id=?", (tid,))
        db.execute("DELETE FROM download_receipts WHERE task_id=? AND revision>1", (tid,))
        db.execute("UPDATE download_tasks SET revision=1 WHERE task_id=?", (tid,))
        if blank:
            db.execute("UPDATE download_tasks SET account_ref='',folder_id='' WHERE task_id=?", (tid,))
    return tid


@pytest.mark.parametrize("blank", [True, False])
def test_pre_planner_upgrade_requires_real_per_order_authority(api, blank):
    c, ctx = api
    receivers = configure(c, ctx)
    tid = early_order(ctx, blank=blank)
    before = snapshot(ctx)
    cards = tasks(c)
    old = next(x for x in cards if x["task_id"]==tid)
    assert old["can_retarget"] and old["intent"]["marks"]==["LTX"]
    assert "未记录" in old["intent"]["decision"]
    view, selected = preview(c, cards)
    assert view["eligible"]==4 and snapshot(ctx)==before
    assert next(i for i in view["items"] if i["task_id"]==tid)["folder"]=="已选目录"
    assert c.post(PATH+"confirm",json=selected).json()["changed"]==4
    changed = rows(ctx)[0]
    assert changed["task_id"]==tid and changed["provider"]==LEFT and changed["folder_id"]=="9"
    latest = snapshot(ctx)
    assert len(latest["download_intents"])==4
    assert len(latest["download_confirmations"])==len(before["download_confirmations"])==1
    assert latest["download_upgrade_permissions"]==before["download_upgrade_permissions"]
    assert c.post(PATH+"confirm",json=selected).json()["changed"]==0
    run_all(ctx)
    run_all(ctx)
    assert not sent(receivers[RIGHT]) and len(sent(receivers[LEFT]))==4


@pytest.mark.parametrize("missing", ["authority", "receiver", "old_user", "folder", "partial", "lost", "changed"])
def test_pre_planner_never_invents_missing_evidence(api, missing):
    c, ctx = api
    configure(c,ctx)
    tid = early_order(ctx)
    original = rows(ctx)[0]
    with txn(ctx) as db:
        if missing == "authority":
            db.execute("DELETE FROM download_order_routes WHERE task_id=?", (tid,))
        elif missing == "receiver":
            ctx.plugins._download_providers[RIGHT]["revision"]="another"
        elif missing == "old_user":
            db.execute("UPDATE download_accounts SET account_ref='other' WHERE provider=?", (RIGHT,))
        elif missing == "folder":
            db.execute("DELETE FROM download_destinations WHERE provider=?", (RIGHT,))
        elif missing == "partial":
            db.execute("UPDATE download_tasks SET folder_id='6' WHERE task_id=?", (tid,))
        elif missing == "lost":
            db.execute("DELETE FROM download_receipts WHERE task_id=?", (tid,))
        else:
            q.update(db, original, "location", folder_id="6")
    before=snapshot(ctx)
    old = next(x for x in tasks(c) if x["task_id"]==tid)
    assert not old["can_retarget"] and old["retarget_reason"]
    view, selected = preview(c, [old])
    assert not selected["items"] and view["items"][0]["reason"]
    assert snapshot(ctx)==before


def test_pre_planner_original_folder_changes_without_revision(api):
    c, ctx = api
    configure(c, ctx)
    early_order(ctx)
    _, selection = preview(c, rows(ctx)[:1])
    assert selection["items"]
    with txn(ctx) as db:
        db.execute("UPDATE download_destinations SET folder_id='other' WHERE provider=?", (RIGHT,))
    before=snapshot(ctx)
    assert c.post(PATH+"confirm",json=selection).json()["changed"]==0
    assert snapshot(ctx)==before
