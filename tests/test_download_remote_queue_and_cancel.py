"""Regression tests for N38: external intermediate queue/stall honesty & optional remote cancel hook."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from server.downloads import queue as q
from test_download_center import LEFT, attach, api, connect


def _insert_tracked(ctx, *, idx: int, state: str, progress: int = 0, updated_at: str):
    tid = f"n38-{idx:03d}"
    ck = f"N38-{idx:03d}"
    uri = f"magnet:?xt=urn:btih:{idx + 500:040x}"
    rid = q.resource_key(uri)
    with ctx.db.user_db() as c:
        c.execute(
            "INSERT INTO download_tasks("
            "user_id,task_id,work_key,canonical_key,resource_id,uri,provider,provider_plugin,"
            "destination_key,destination_label,origin,source_ref,sources_json,title,state,"
            "priority,paused,migration_hold,created_at,updated_at,revision,progress,not_before,"
            "request_id,remote_id,account_ref,folder_id,checked_at,issue"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                1, tid, q.work_key(ck), ck, rid, uri, LEFT, "example-" + LEFT,
                "default", "已选目录", "pool", f"src-{idx}", "[]", ck, state,
                0, 0, 0, updated_at, updated_at, 1, progress, 0,
                f"req-{idx}", f"rem-{idx}", "original-1", "6", 0, "",
            ),
        )
    return tid



def test_zeroes_and_old_timestamps_never_infer_slot_occupancy(api):
    client, ctx = api
    attach(ctx, LEFT)
    ctx.plugins._download_providers[LEFT]["authorization"] = "external"
    connect(client, LEFT)
    now = datetime.now(timezone.utc)
    stale = (now - timedelta(hours=11)).isoformat()
    _insert_tracked(ctx, idx=1, state="submitted", updated_at=now.isoformat())
    for i in (2, 3):
        _insert_tracked(ctx, idx=i, state="running", updated_at=stale)
    for i in range(4, 18):
        _insert_tracked(ctx, idx=i, state="completed", progress=100, updated_at=now.isoformat())
    with ctx.db.user_db() as db:
        db.execute("UPDATE download_tasks SET issue='remote_stalled' WHERE state='submitted'")
    view = ctx.downloads.listing(1, tab="active")
    assert not view["queue_alerts"] and view["counts"]["completed"] == 14
    assert all("remote_queue_state" not in t and "清理" not in t["reason"] for t in view["items"])
    assert view["items"][0]["reason"] == "已提交，等待确认"
    assert all(t["observation"]["status"] == "watching" for t in view["items"])


def test_dismiss_always_local_even_with_a_cancel_hook(api):
    client, ctx = api
    handler = attach(ctx, LEFT)
    connect(client, LEFT)
    for idx, supports in enumerate([False, True, True], 1):
        entry = ctx.plugins._download_providers[LEFT]
        entry["supports_cancel"] = supports
        if idx == 3:
            entry["cancel_scope"] = "cloud"
        tid = _insert_tracked(ctx, idx=idx, state="running", updated_at=datetime.now(timezone.utc).isoformat())
        handler.calls.clear()
        assert ctx.downloads.change(1, tid, "dismiss", 1)["state"] == "cancelled"
        assert handler.calls == []
        with ctx.db.user_db() as c:
            task = q.get_task(c, 1, tid)
            assert q.old_receipt(c, 1, task["work_key"], task["resource_id"]) == "unknown"
            assert task["remote_id"] and task["request_id"] and task["issue"] == "stopped_tracking"
    assert ctx.downloads.listing(1)["total"] == 0


def cancellable(api):
    from test_download_center import now, put, txn
    client, ctx = api
    handler = attach(ctx, LEFT)
    entry = ctx.plugins._download_providers[LEFT]
    entry.update(supports_cancel=True, cancel_scope="intermediate", revision="d"*64)
    connect(client)
    job = put(ctx)
    original = now(ctx, job)
    with txn(ctx) as c:
        q._pin_receiver(c, original, entry["revision"])
    _insert_tracked(ctx, idx=8, state="running", updated_at=datetime.now(timezone.utc).isoformat())
    calls = []
    reply = {"state": "cancelled", "confirmed": True}
    def receive(op, payload):
        calls.append((op, payload))
        result = {k:payload[k] for k in ("request_id", "remote_id", "account_ref")}
        if op == "query":
            return dict(result, state="submitted", can_cancel=True, cancel_scope="intermediate")
        assert op == "cancel" and payload["delete_files"] is False
        if reply.get("drop"):
            raise TimeoutError
        return {**result, "scope": payload["scope"], **reply}
    entry["handler"] = receive
    path = "/api/v1/downloads/tasks/" + original["task_id"]
    item = next(v for v in client.get("/api/v1/downloads").json()["items"] if v["task_id"]==original["task_id"])
    assert item["remote_cancel"]["scope"] == "intermediate" and calls == []
    body = dict(revision=original["revision"], confirm=True, confirmation=item["remote_cancel"]["confirmation"])
    return entry, calls, reply, path, body, original


def test_explicit_cancel_precise_one_call_and_replay_denied(api):
    from concurrent.futures import ThreadPoolExecutor
    client, ctx = api
    entry, calls, _, path, body, old = cancellable(api)
    route = path + "/remote-cancel"
    assert client.post(route, json=dict(body, confirm=False)).status_code == 409
    assert client.post(route, json=dict(body, confirmation="0"*64)).status_code == 409
    assert client.post(route, json=dict(body, remote_id="foreign")).status_code == 422
    assert not calls
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _:client.post(route,json=body), [1, 2]))
    assert sorted(r.status_code for r in results) == [200, 409]
    item = next(r.json() for r in results if r.is_success)
    assert item["state"] == "cancelled" and item["cancel_status"]=="confirmed"
    assert "已释放" not in item["reason"]
    assert [op for op, _ in calls] == ["query", "cancel"]
    assert all(all(p[k] == old[k] for k in ("task_id","request_id","remote_id","account_ref"))
               and "uri" not in p for _,p in calls)
    assert client.post(route,json=body).status_code==409
    with ctx.db.user_db() as c:
        assert q.get_task(c,1,"n38-008")["revision"] == 1


def test_uncertain_cancel_does_not_repeat_and_late_confirmation_only_checks(api):
    client, ctx = api
    entry, calls, reply, path, body, old = cancellable(api)
    reply["drop"]=True
    result = client.post(path+"/remote-cancel",json=body).json()
    assert result["cancel_status"] == "unknown" and result["state"] == old["state"]
    assert result["actions"] == ["check"]
    assert client.post(path+"/remote-cancel",json=body).status_code==409
    def late(op, p):
        calls.append((op, p))
        return dict(state="cancelled",confirmed=True,scope="intermediate",
                    **{k:p[k] for k in ("request_id","remote_id","account_ref")})
    entry["handler"]=late
    result = client.post(path,json=dict(action="check",revision=result["revision"])).json()
    assert result["cancel_status"]=="confirmed"
    assert [op for op,_ in calls] == ["query","cancel","query"]


def test_unconfirmed_is_not_cancelled_and_no_target_inference(api):
    client, ctx = api
    entry, calls, reply, path, body, old = cancellable(api)
    reply.update(state="cancel_requested", confirmed=False)
    result = client.post(path+"/remote-cancel", json=body).json()
    assert result["cancel_status"]=="pending" and result["state"]==old["state"]
    assert "空位已释放" not in result["reason"]
    assert len(calls)==2


def test_pending_cancel_accepts_verified_cancelled_receipt_on_later_query(api):
    client, ctx = api
    entry, calls, reply, path, body, old = cancellable(api)
    reply.update(state="cancelling", confirmed=False)
    result = client.post(path + "/remote-cancel", json=body).json()
    assert result["cancel_status"] == "pending"
    def late(op, p):
        return dict(state="failed", issue="remote_cancelled", confirmed=True, scope="intermediate",
                    **{k: p[k] for k in ("request_id", "remote_id", "account_ref")})
    entry["handler"] = late
    result = client.post(path, json=dict(action="check", revision=result["revision"])).json()
    assert result["cancel_status"] == "confirmed" and result["state"] == "cancelled"


def test_preflight_refuses_completed_or_different_remote(api):
    client, ctx = api
    entry, calls, _, path, body, _ = cancellable(api)
    previous=entry["handler"]
    def changed(op,p):
        return dict(previous(op,p), state="downloaded", progress=100)
    entry["handler"]=changed
    assert client.post(path+"/remote-cancel",json=body).status_code==409
    assert [op for op,_ in calls]==["query"]
    assert ctx.downloads.listing(1)["total"]==2


def test_cached_client_dismiss_cannot_cancel_or_replay_on_another_tab(api):
    from server.downloads.service import DownloadCenter
    client, ctx = api
    _, calls, _, path, body, old = cancellable(api)
    before = dict(revision=old["revision"], action="dismiss")
    assert client.post(path, json=before).json()["state"] == "cancelled"
    assert client.post(path, json=before).status_code == 409
    assert client.post(path+"/remote-cancel", json=body).status_code == 409
    assert client.post(path, json=dict(before, action="cancel")).status_code == 409
    again = DownloadCenter(ctx.db, ctx.plugins, ctx.smart_groups, dispatch=True)
    with ctx.db.user_db() as db:
        task = q.get_task(db, 1, old["task_id"])
        assert task["issue"] == "stopped_tracking"
        assert q.old_receipt(db, 1, old["work_key"], old["resource_id"]) == "unknown"
    assert again.dispatch.step(1, old["task_id"]) == task and not calls


@pytest.mark.parametrize("change", ["identity", "logout", "revoked", "finished", "revision", "disabled"])
def test_cancellation_rechecks_after_concurrent_change_before_external_write(api, change):
    from test_download_center import txn
    client, ctx = api
    entry, calls, _, path, body, task = cancellable(api)
    previous = entry["handler"]

    def change_while_querying(op, payload):
        reply = previous(op, payload)
        if change == "identity":
            return dict(reply, remote_id="different-job")
        if change == "disabled":
            ctx.plugins._download_providers.pop(LEFT)
            return reply
        with txn(ctx) as db:
            if change == "logout":
                db.execute("UPDATE download_accounts SET account_ref='someone-else' WHERE provider=?", (LEFT,))
            elif change == "revoked":
                db.execute("UPDATE users SET can_download=0,role='viewer' WHERE id=1")
            elif change == "finished":
                q.update(db, task, "refresh", state="downloaded", progress=100)
            else:
                q.update(db, task, "refresh", state="running", progress=3)
        return reply

    entry["handler"] = change_while_querying
    assert client.post(path+"/remote-cancel", json=body).status_code in (403, 409, 503)
    assert [op for op, _ in calls] == ["query"]
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM download_cancel_requests").fetchone()[0] == 0
        assert q.get_task(db, 1, task["task_id"])["state"] != "cancelled"


def test_lost_response_then_disconnected_restarted_and_late_receipt(api):
    from server.downloads.service import DownloadCenter
    from test_download_center import txn
    client, ctx = api
    entry, calls, reply, path, body, old = cancellable(api)
    reply["drop"] = True
    pending = client.post(path+"/remote-cancel", json=body).json()
    assert pending["cancel_status"] == "unknown"
    again = DownloadCenter(ctx.db, ctx.plugins, ctx.smart_groups, dispatch=True)
    ctx.plugins._download_providers.pop(LEFT)
    result = again.change(1, old["task_id"], "check", pending["revision"])
    assert result["cancel_status"] == "unknown" and result["actions"] == ["check"]
    ctx.plugins._download_providers[LEFT] = entry
    assert all("remote_cancel" not in r for r in again.listing(1)["items"])
    assert client.post(path+"/remote-cancel", json=body).status_code == 409
    assert [op for op, _ in calls] == ["query", "cancel"]
    def late(op, data):
        calls.append((op, data))
        return dict(state="downloaded", **{k:data[k] for k in ("request_id","remote_id","account_ref")})
    entry["handler"] = late
    state = again.change(1, old["task_id"], "check", result["revision"])
    assert state["state"] == "downloaded" and "cancel_status" not in state
    with txn(ctx) as c:
        assert c.execute("SELECT status FROM download_cancel_requests").fetchone()[0] == "downloaded"
    assert [op for op,_ in calls] == ["query","cancel","query"]
