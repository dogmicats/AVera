"""A reported cloud failure requires a new, single-task decision. No remote service."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from test_download_retarget import (BASE, LEFT, RIGHT, PATH, api, choose, configure, preview, rows,
                                    sent, snapshot, tasks, txn, viewer)


def step(ctx, tid):
    with txn(ctx) as db:
        db.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?", (tid,))
    return ctx.downloads.dispatch.step(1, tid)


def uncertain(client, ctx, *, remote=True):
    receivers = configure(client, ctx)
    _, selection = preview(client, [rows(ctx)[0]])
    assert client.post(PATH+"confirm", json=selection).json()["changed"] == 1
    task = rows(ctx)[0]
    old = receivers[LEFT]
    old.result = {"state": "submitted", "remote_id": "accepted-before-error"} if remote else {}
    first = step(ctx, task["task_id"])
    if remote:
        assert first["state"] == "submitted"
        old.query = {"state": "needs_review"}
        first = step(ctx, task["task_id"])
    assert first["state"] == "needs_review" and len(sent(old)) == 1
    return receivers, first


def proposal(c, item, provider=RIGHT, folder="9"):
    choose(c, provider)
    return dict(items=[dict(task_id=item["task_id"], revision=item["revision"])],
                provider=provider, folder_id=folder, recover=True)


def authorize(c, data):
    result = c.post(PATH+"preview", json=data)
    assert result.is_success and result.json()["recovery"]
    assert result.json()["eligible"] == 1, result.text
    assert "accepted-before-error" not in result.text and "ed2k:" not in result.text
    item = result.json()["items"][0]
    return dict(data, items=[{k:item[k] for k in ("task_id","revision","proof")}],
                confirm=True, failure_confirmed=True)


@pytest.mark.parametrize("remote", [True, False])
def test_recover_archives_old_attempt_and_waits_for_owner_and_quota(api, remote):
    c, ctx = api
    receivers, item = uncertain(c,ctx,remote=remote)
    before = snapshot(ctx)
    card = next(t for t in tasks(c) if t["task_id"] == item["task_id"])
    assert not card["can_retarget"] and card["can_recover"]
    assert not preview(c,[item],RIGHT)[0]["eligible"]
    data = proposal(c,item)
    approved = authorize(c,data)
    assert c.post(PATH+"confirm", json=dict(approved,failure_confirmed=False)).status_code == 409
    assert c.post(PATH+"confirm", json=dict(approved,recover=False)).status_code == 409
    assert c.post(PATH+"confirm", json=approved,headers=viewer(c)).status_code == 403
    assert snapshot(ctx) == before
    with ThreadPoolExecutor(2) as workers:
        replies = list(workers.map(lambda _: c.post(PATH+"confirm",json=approved).json()["changed"], range(2)))
    assert sorted(replies)==[0,1]
    changed = rows(ctx)[0]
    assert changed["provider"]==RIGHT and changed["state"]=="waiting_quota"
    assert not changed["request_id"] and not changed["remote_id"] and not changed["progress"]
    for field in ("id","user_id","task_id","source_ref","canonical_key","target_mark","resource_id",
                  "original_item_id","uri","upgrade_grant","priority","created_at"):
        assert changed[field]==item[field]
    with txn(ctx) as db:
        stored = db.execute("SELECT * FROM download_recoveries").fetchall()
        assert len(stored)==1 and stored[0]["remote_id"]==item["remote_id"]
        assert stored[0]["request_id"]==item["request_id"]
        assert set(before["download_receipts"]) <= set(map(tuple,db.execute("SELECT * FROM download_receipts")))
    assert next(t for t in tasks(c) if t["task_id"]==item["task_id"])["can_retarget"]
    assert not sent(receivers[RIGHT])
    receivers[RIGHT].state, receivers[RIGHT].free="ready",10
    assert c.post(BASE+"/providers/"+RIGHT+"/status",json={}).is_success
    step(ctx,item["task_id"])
    step(ctx,item["task_id"])
    assert len(sent(receivers[LEFT]))==len(sent(receivers[RIGHT]))==1
    assert sent(receivers[RIGHT])[0]["request_id"]!=item["request_id"]
    assert sent(receivers[RIGHT])[0]["destination"]=="9"


def test_late_receipt_and_batch_cannot_requeue(api):
    c, ctx = api
    receivers, item = uncertain(c, ctx)
    data=proposal(c,item)
    assert c.post(PATH+"preview",json=dict(data,items=data["items"]+[dict(task_id=rows(ctx)[1]["task_id"],revision=1)])).status_code==409
    approved=authorize(c,data)
    receivers[LEFT].query={"state":"downloaded"}
    state=ctx.downloads.dispatch.step(1,item["task_id"],check_revision=item["revision"])
    assert state["state"]=="downloaded"
    assert not c.post(PATH+"confirm",json=approved).json()["changed"]
    assert not sent(receivers[RIGHT])


def test_pinned_mapping_and_repeated_failures(api):
    c, ctx = api
    receivers, item = uncertain(c,ctx)
    with txn(ctx) as db:
        db.execute("INSERT INTO download_matches(task_id,user_id,library_id,root_digest) VALUES(?,1,7,?)",
                   (item["task_id"],"a"*32))
    signed=authorize(c,proposal(c,item,LEFT,"6"))
    assert c.post(PATH+"confirm",json=signed).json()["changed"]==1
    with txn(ctx) as db:
        assert db.execute("SELECT prior_library_id FROM download_recoveries").fetchone()[0]==7
        assert not db.execute("SELECT 1 FROM download_matches").fetchone()
    receivers[LEFT].result={}
    failed=step(ctx,item["task_id"])
    assert failed["state"]=="needs_review"
    again=authorize(c,proposal(c,failed))
    assert c.post(PATH+"confirm",json=again).json()["changed"]==1
    with txn(ctx) as db:
        assert db.execute("SELECT count(distinct request_id) FROM download_recoveries").fetchone()[0]==2
    assert not sent(receivers[RIGHT])

@pytest.mark.parametrize("change", ["held", "gap", "owned", "offline", "disconnect", "wrong_id"])
def test_review_confirmation_rechecks_current_evidence(api, change):
    c, ctx = api
    receivers, item = uncertain(c, ctx)
    data = authorize(c, proposal(c, item))
    tid = item["task_id"]
    if change == "offline":
        from test_subscription_inventory import _source
        _source(ctx, item["original_item_id"], "film_restored", online=False)
    else:
        with txn(ctx) as db:
            if change == "held":
                db.execute("UPDATE download_tasks SET migration_hold=1 WHERE task_id=?", (tid,))
            elif change == "owned":
                db.execute("INSERT INTO download_matches(task_id,user_id,library_id,root_digest,source_id) "
                           "VALUES(?,1,7,?,1)", (tid, "a"*32))
            elif change == "gap":
                db.execute("DELETE FROM download_receipts WHERE task_id=? AND event='reserve'", (tid,))
            elif change == "disconnect":
                db.execute("UPDATE download_accounts SET state='waiting_login' WHERE provider=?", (LEFT,))
            else:
                db.execute("UPDATE download_tasks SET remote_id='newer' WHERE task_id=?", (tid,))
    before = rows(ctx)
    assert c.post(PATH+"confirm", json=data).json()["changed"] == 0
    assert rows(ctx) == before and not sent(receivers[RIGHT])
    with txn(ctx) as db:
        assert not db.execute("SELECT 1 FROM download_recoveries").fetchone()


def test_pool_selection_recovery_allows_authorized_backup_service(api):
    from test_download_order_routes import change, incoming, prepare
    from test_download_intents import confirm, planned
    c, ctx = api
    ctx.downloads.dispatch.upgrades_only = True
    receivers = configure(c, ctx)
    secondary = receivers[RIGHT]
    primary = receivers[LEFT]
    primary.state, primary.free = "ready", 10
    secondary.state, secondary.free = "waiting_quota", 0
    assert c.post(BASE + "/providers/" + LEFT + "/status", json={}).is_success
    assert c.post(BASE + "/providers/" + RIGHT + "/status", json={}).is_success
    draft = incoming(c, "ISLE-901", LEFT, "e")
    view = planned(c, draft)
    assert RIGHT in view["fallback"]
    item = confirm(c, draft, view).json()["task"]
    primary.result = {}
    failed = step(ctx, item["task_id"])
    assert failed["state"] == "needs_review" and failed["provider"] == LEFT
    # Pre-send retarget still refuses backup-only target; explicit recovery after primary failure allows it.
    assert not preview(c, [failed], RIGHT)[0]["eligible"]
    approved = authorize(c, proposal(c, failed, RIGHT, "9"))
    assert c.post(PATH + "confirm", json=approved).json()["changed"] == 1
    moved = next(r for r in rows(ctx) if r["task_id"] == item["task_id"])
    assert moved["provider"] == RIGHT and moved["state"] == "waiting_quota"
    assert not sent(secondary)
    secondary.state, secondary.free = "ready", 5
    assert c.post(BASE + "/providers/" + RIGHT + "/status", json={}).is_success
    step(ctx, item["task_id"])
    assert any(p["task_id"] == item["task_id"] for p in sent(secondary))
