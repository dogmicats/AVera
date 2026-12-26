"""Real selection, query and cancellation routes against a synthetic receiver."""
import random
import time

import pytest

from server.downloads.service import DownloadCenter
from test_download_center import BASE, LEFT, attach, connect, now, txn
from test_download_intents import confirm, planned, resource, store
from test_download_remote_queue_and_cancel import cancellable
from test_download_selection import sent
from test_subscription_inventory import api


def order(client, i):
    link = resource(f"FERRY-{i + 300}", char=f"{i + 1:x}")
    draft = dict(link_id=store(client, link), provider=LEFT)
    reply = confirm(client, draft, planned(client, draft))
    assert reply.is_success and reply.json()["created"]
    return reply.json()["task"]


def test_contradictory_receipts_hold_the_order_across_due_time_and_restart(api):
    client, ctx = api
    receiver = attach(ctx)
    ctx.downloads.dispatch.enabled = True
    connect(client)
    cases = [
        dict(state="waiting_quota", accepted=True),
        dict(state="waiting_space", retry_pending=True),
        dict(state="waiting_login", file_created=True),
        dict(state="waiting_quota", task_id="another"),
        dict(state="waiting_quota", resource_id="another"),
        dict(state="failed", confirmed=False),
        dict(state="failed", final=False),
        dict(state="failed", accepted=True),
        dict(state="submitted", remote_id="other", accepted=False),
        dict(state="downloaded", remote_id="other", task_id="another"),
        dict(state="downloaded", remote_id="pending", final=False),
    ]
    random.Random(261226).shuffle(cases)
    for i, reply in enumerate(cases):
        task = order(client, i)
        receiver.result = reply
        held = now(ctx, task)
        assert held["state"] == "needs_review", reply
        tid = task["task_id"]
        with txn(ctx) as db:
            db.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?", (tid,))
        reopened = DownloadCenter(ctx.db, ctx.plugins, ctx.smart_groups, dispatch=True)
        assert reopened.dispatch.step(1, tid)["state"] == "needs_review"
        assert len(sent(receiver)) == i + 1

    # Plain quota responses still support retry and keep their request identity.
    task = order(client, len(cases))
    receiver.result = dict(state="waiting_quota", accepted=False)
    assert now(ctx, task)["state"] == "waiting_quota"
    receiver.result = dict(state="submitted", remote_id="accepted")
    assert now(ctx, task)["state"] == "submitted"
    assert sent(receiver)[-1]["request_id"] == sent(receiver)[-2]["request_id"]


def test_cloud_completion_requires_consistent_identity_and_outcome(api):
    client, ctx = api
    receiver = attach(ctx)
    ctx.downloads.dispatch.enabled = True
    connect(client)
    replies = ({"task_id": "another"}, {"resource_id": "another"}, {"final": False},
               {"confirmed": False}, {"retry_pending": True}, {})
    for i, extra in enumerate(replies):
        receiver.result = dict(state="submitted", remote_id=f"remote-{i}")
        task = now(ctx, order(client, i))
        receiver.query = dict(state="downloaded", **extra)
        answer = client.post(f"{BASE}/tasks/{task['task_id']}", json={"action": "check", "revision": task["revision"]})
        assert answer.is_success
        if extra:
            assert answer.json()["state"] in ("submitted", "needs_review")
        else:
            assert answer.json()["state"] == "downloaded"
    assert len(sent(receiver)) == len(replies)


@pytest.mark.parametrize("conflict", [
    {"task_id": "other"}, {"resource_id": "other"}, {"final": False}, {"retry_pending": True},
])
def test_conflicting_cancel_proof_can_only_be_checked(api, conflict):
    client, _ = api
    entry, calls, reply, path, body, _ = cancellable(api)
    receive = entry["handler"]
    for extra in ({"task_id": "other"}, {"resource_id": "other"}, {"observed_at": int(time.time()) - 3600}):
        entry["handler"] = lambda op, p: {**receive(op, p), **extra}
        assert client.post(path + "/remote-cancel", json=body).status_code == 409
    assert [op for op, _ in calls] == ["query"] * 3

    entry["handler"] = receive
    reply.update(conflict)
    result = client.post(path + "/remote-cancel", json=body).json()
    assert result["cancel_status"] == "unknown" and result["actions"] == ["check"]
    assert client.post(path + "/remote-cancel", json=body).status_code == 409

    def verified(op, payload):
        assert op == "query"
        return dict(state="cancelled", confirmed=True, scope="intermediate",
                    **{k: payload[k] for k in ("account_ref", "remote_id", "request_id")})

    entry["handler"] = verified
    checked = client.post(path, json={"action": "check", "revision": result["revision"]}).json()
    assert checked["cancel_status"] == "confirmed" and checked["state"] == "cancelled"
    assert sum(op == "cancel" for op, _ in calls) == 1


def test_unconfirmed_remote_failure_stays_checkable_and_out_of_batch_dismissal(api):
    client, ctx = api
    receiver = attach(ctx)
    ctx.downloads.dispatch.enabled = True
    connect(client)
    task = now(ctx, order(client, 0))

    def check(current, **reply):
        path = f"{BASE}/tasks/{current['task_id']}"
        receiver.query = reply
        result = client.post(path, json={"action": "check", "revision": current["revision"]})
        assert result.is_success
        return result.json()

    pending = check(task, state="failed", issue="remote_cancelled", confirmed=False, final=False)
    assert pending["state"] == "needs_review" and "check" in pending["actions"]
    assert "cancel_status" not in pending
    assert client.post(BASE + "/review/batch", json={"action": "dismiss_failed"}).json()["dismissed"] == 0
    resumed = check(pending, state="running", progress=43)
    assert resumed["state"] == "running" and resumed["progress"] == 43
    receiver.result = dict(state="submitted", remote_id="legacy")
    legacy = check(now(ctx, order(client, 1)), state="failed", issue="remote_cancelled")
    assert legacy["state"] == "failed" and legacy["cancel_status"] == "confirmed"
    assert len(sent(receiver)) == 2
