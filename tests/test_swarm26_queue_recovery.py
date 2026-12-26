"""Concurrent recovery must invalidate stale UI actions just like a startup interruption."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

from server.downloads import queue
from server.downloads.service import DownloadCenter
from test_download_center import BASE, attach, connect, now, txn
from test_download_selection import sent
from test_subscription_inventory import api
from test_swarm26_queue_receipts import order


def test_two_sweepers_one_late_receipt_and_stale_dismissal(api):
    client, ctx = api
    receiver = attach(ctx)
    connect(client)
    task = order(client, 0)
    tid = task["task_id"]
    entered, release = Event(), Event()
    ready = Barrier(2)

    def delayed(payload):
        entered.set()
        assert release.wait(15)
        return dict(state="submitted", remote_id="late")

    def sweep():
        other = DownloadCenter(ctx.db, ctx.plugins, ctx.smart_groups, dispatch=True)
        ready.wait(timeout=8)
        return other.dispatch.tick()

    receiver.result = delayed
    with ThreadPoolExecutor(3) as pool:
        transfer = pool.submit(now, ctx, task)
        try:
            assert entered.wait(10)
            with txn(ctx) as db:
                before = queue.get_task(db, 1, tid)
                assert before["state"] == "sending"
                db.execute("UPDATE download_tasks SET updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now',"
                           "'-125 seconds') WHERE task_id=?", (tid,))
            jobs = [pool.submit(sweep) for _ in range(2)]
            assert [job.result(timeout=10) for job in jobs] == [0, 0]
        finally:
            release.set()
        assert transfer.result(timeout=10)["state"] == "needs_review"

    assert client.post(f"{BASE}/tasks/{tid}", json={
        "revision": before["revision"], "action": "dismiss",
    }).status_code == 409
    assert ctx.downloads.dispatch.tick() == 0
    assert len(sent(receiver)) == 1
    with ctx.db.user_db() as db:
        current = queue.get_task(db, 1, tid)
        assert (current["state"], current["issue"]) == ("needs_review", "send_interrupted")
        assert current["revision"] == before["revision"] + 1
        events = db.execute("SELECT state, revision, event FROM download_receipts "
                            "WHERE task_id=? AND revision>?", (tid, before["revision"])).fetchall()
        assert [tuple(row) for row in events] == [("needs_review", current["revision"], "interrupted")]
