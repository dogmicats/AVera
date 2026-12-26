"""Interleave administrative changes with a real reserved, not yet submitted order."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

from fastapi.testclient import TestClient

from server.downloads import queue
from test_download_center import BASE, LEFT, attach, connect, now, put, txn
from test_download_selection import sent
from test_source_clues import viewer
from test_subscription_inventory import api
from test_swarm26_queue_receipts import order


def test_revocation_after_reservation_stops_transfer_and_does_not_rearm(api, monkeypatch):
    admin, ctx = api
    headers = viewer(admin)
    receiver = attach(ctx)
    ctx.downloads.dispatch.enabled = True

    def allow(value):
        assert admin.patch("/api/v1/users/2", json={"can_download": value}).is_success

    allow(True)
    with closing(TestClient(admin.app, headers=headers)) as user:
        base = f"{BASE}/providers/{LEFT}"
        assert user.post(base + "/status", json={}).is_success
        assert user.post(base + "/folders", json={"parent_id": "0"}).is_success
        assert user.post(base + "/destination", json={"key": "default", "folder_id": "7"}).is_success
        tid = order(user, 0)["task_id"]

    with txn(ctx) as db:
        db.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?", (tid,))
    reserved, resume = Event(), Event()
    unchanged = ctx.downloads.access._unchanged

    def before_transfer(pid, entry):
        reserved.set()
        assert resume.wait(10)
        unchanged(pid, entry)

    monkeypatch.setattr(ctx.downloads.access, "_unchanged", before_transfer)
    with ThreadPoolExecutor(1) as executor:
        pending = executor.submit(ctx.downloads.dispatch.step, 2, tid)
        try:
            assert reserved.wait(10)
            with ctx.db.user_db() as db:
                assert queue.get_task(db, 2, tid)["state"] == "sending"
            allow(False)
        finally:
            resume.set()
        result = pending.result(timeout=10)
    assert (result["state"], result["issue"]) == ("failed", "selection_permission")
    allow(True)
    assert ctx.downloads.dispatch.step(2, tid)["state"] == "failed"
    assert not sent(receiver)


def test_receiver_and_account_must_still_match_at_transfer(api, monkeypatch):
    client, ctx = api
    receiver = attach(ctx)
    entry = ctx.plugins._download_providers[LEFT]
    entry["revision"] = "d" * 64
    connect(client)
    task = order(client, 0)
    unchanged = ctx.downloads.access._unchanged

    def before_transfer(pid, selected):
        unchanged(pid, selected)
        entry["revision"] = "f" * 64

    with monkeypatch.context() as mp:
        mp.setattr(ctx.downloads.access, "_unchanged", before_transfer)
        assert now(ctx, task)["issue"] == "receiver_changed"
    assert not sent(receiver)
    entry["revision"] = "d" * 64
    assert now(ctx, task)["state"] == "submitted"
    assert len(sent(receiver)) == 1

    # A direct order has no selection or edition guard. A pause is reversible.
    direct = put(ctx)
    for state in ("waiting_login", "waiting_space", "waiting_quota"):
        def change_account(pid, selected):
            unchanged(pid, selected)
            with txn(ctx) as db:
                db.execute("UPDATE download_accounts SET state=? WHERE user_id=1 AND provider=?", (state, LEFT))

        with monkeypatch.context() as mp:
            mp.setattr(ctx.downloads.access, "_unchanged", change_account)
            assert now(ctx, direct)["state"] == state
        assert len(sent(receiver)) == 1
        with txn(ctx) as db:
            db.execute("UPDATE download_accounts SET state='ready' WHERE user_id=1 AND provider=?", (LEFT,))

    receiver.result = dict(state="submitted", remote_id="second")
    assert now(ctx, direct)["state"] == "submitted"
    assert len(sent(receiver)) == 2
