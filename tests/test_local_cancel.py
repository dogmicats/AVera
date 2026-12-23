"""Cancel the server's copy, not the source or a request already accepted elsewhere."""
import json
import threading
import pytest

from server.ingest import copy_files as files
from test_copy_queue import pause_at_block
from test_local_copies import BASE, accept, finish, info, prepare, sample, select
from test_subscription_inventory import api


def cancel(client, job, confirm=True, revision=None):
    return client.post(f"{BASE}/{job['job_id']}/cancel",
                       params={"generation": revision or job["generation"]}, json={"confirm":confirm})


@pytest.mark.parametrize("pausing", [False, True])
def test_cancel_during_stalled_read_even_if_pause_pending(api, tmp_path, sample, monkeypatch, pausing):
    client, ctx = api
    original, target, iid, sid = prepare(api, tmp_path, sample)
    payload = select(client, iid, sid)
    entered, release = threading.Event(), threading.Event()
    chunks = files._chunks

    def blocked(path):
        entered.set()
        assert release.wait(6)
        yield from chunks(path)

    monkeypatch.setattr(files, "_chunks", blocked)
    job = accept(client, payload)
    assert entered.wait(5)
    try:
        assert job["method"] == "普通挂载复制"
        if pausing:
            result = client.post(f"{BASE}/{job['job_id']}/pause")
            assert result.json()["pausing"]
        running = info(client, 0)["queue"]["current"]
        assert running.get("pausing", False) == pausing and running["can_cancel"]
        assert cancel(client, running, False).status_code == 403
        assert cancel(client, running, revision=running["generation"]+1).status_code == 409
        resp = cancel(client, running)
        assert resp.is_success, resp.text
        assert resp.json()["state"] == "cancelled" and resp.json()["cancel_pending"]
        assert not resp.json()["can_retry"] and not resp.json()["can_cancel"]
        assert cancel(client, job).is_success
        assert info(client, 0)["queue"]["current"] is None
        assert client.get("/api/v1/downloads/activity").json()["active"] == 0
        assert not info(client, 0)["counts"]["attention"]
        assert client.post(f"{BASE}/{job['job_id']}/retry").status_code == 409
    finally:
        release.set()
    stopped = finish(ctx, iid)
    assert stopped["state"] == "cancelled" and not stopped["cancel_pending"]
    assert original.read_bytes() == sample and not list(target.iterdir())
    ctx.local_copies.start()
    assert info(client, 0)["jobs"][0]["state"] == "cancelled"
    fresh = accept(client, payload)
    assert fresh["job_id"] != job["job_id"]
    assert finish(ctx, iid)["state"] == "ready"
    assert not finish(ctx, iid)["can_cancel"]
    assert cancel(client, fresh).status_code == 409
    assert len(list(target.rglob("*.mp4"))) == 1 and original.read_bytes() == sample


def test_cancel_queued_and_paused_does_not_read_source(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    original, target, iid, sid = prepare(api, tmp_path, sample)
    monkeypatch.setattr(ctx.local_copies, "_wake", lambda: None)
    payload = select(client, iid, sid)
    job = accept(client, payload)
    assert job["can_cancel"]
    assert cancel(client, job).json()["state"] == "cancelled"
    job = accept(client, payload)
    paused = client.post(f"{BASE}/{job['job_id']}/pause").json()
    assert paused["state"] == "paused"
    assert cancel(client, job).status_code == 409
    assert cancel(client, paused).json()["state"] == "cancelled"
    assert original.read_bytes() == sample and not list(target.iterdir())


def test_cancel_only_removes_proven_partial(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    original, target, iid, sid = prepare(api, tmp_path, sample)
    paused = pause_at_block(client, ctx, iid, sid, monkeypatch)
    assert cancel(client, paused).is_success
    assert not list(target.iterdir()) and original.read_bytes() == sample
    paused = pause_at_block(client, ctx, iid, sid, monkeypatch)
    foreign = next(target.iterdir()) / "other.txt"
    foreign.write_text("keep")
    reply = cancel(client, paused)
    assert reply.is_success and "未删除" in reply.json()["message"]
    assert foreign.read_text() == "keep" and original.read_bytes() == sample


def test_cancel_waiting_remote_keeps_identity_and_does_not_discard_receipt(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    original, target, iid, sid = prepare(api, tmp_path, sample)
    monkeypatch.setattr(ctx.local_copies, "_wake", lambda: None)
    payload = select(client, iid, sid)
    job = accept(client, payload)
    with ctx.db.user_db() as db:
        db.execute("UPDATE local_copy_jobs SET state='paused',manifest_json=? WHERE job_id=?",
                   (json.dumps({"mounted_request":True}), job["job_id"]))
    reply = cancel(client, job)
    assert reply.is_success and reply.json()["remote_active"]
    assert "云端原件保留，可随时重新保存到本地。" in reply.json()["message"]
    assert client.post(BASE, json=payload).status_code == 409
    assert client.post(f"{BASE}/{job['job_id']}/discard").status_code == 409
    assert client.post(f"{BASE}/{job['job_id']}/retry").status_code == 409
    cancelled = reply.json()
    assert cancelled["can_unlock"]
    url = f"{BASE}/{job['job_id']}/unlock"
    assert client.post(url, params={"generation": cancelled["generation"] - 1}, json={"confirm": True}).status_code == 409
    assert client.post(url, params={"generation": cancelled["generation"]}, json={"confirm": False}).status_code == 403
    unlocked = client.post(url, params={"generation": cancelled["generation"]}, json={"confirm": True})
    assert unlocked.is_success and not unlocked.json()["can_unlock"]
    assert accept(client, payload)["job_id"] != job["job_id"]
    assert original.read_bytes() == sample and not list(target.iterdir())


def test_unlock_failed_mounted_review_allows_resubmit(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    original, target, iid, sid = prepare(api, tmp_path, sample)
    monkeypatch.setattr(ctx.local_copies, "_wake", lambda: None)
    payload = select(client, iid, sid)
    job = accept(client, payload)
    with ctx.db.user_db() as db:
        db.execute(
            "UPDATE local_copy_jobs SET state='failed',failure='export_review',"
            "choice='mounted-v1:' || choice,manifest_json=? WHERE job_id=?",
            (json.dumps({"mounted_request": True}), job["job_id"]),
        )
    row = next(j for j in client.get(f"{BASE}?item_id={iid}").json()["jobs"] if j["job_id"] == job["job_id"])
    assert row["can_unlock"] is True
    unlocked = client.post(
        f"{BASE}/{job['job_id']}/unlock",
        params={"generation": row["generation"]},
        json={"confirm": True},
    )
    assert unlocked.is_success and not unlocked.json()["can_unlock"]
    resubmitted = accept(client, payload)
    assert resubmitted["job_id"] != job["job_id"] and resubmitted["state"] == "queued"


def test_cancelled_mount_releases_queue_before_late_read(api, tmp_path, sample, monkeypatch):
    import time
    client, ctx = api
    original, target, first, first_id = prepare(api, tmp_path, sample)
    next_source = original.parent / "DEMO-509.mp4"
    next_source.write_bytes(sample)
    ctx.local_provider.scan_library("from", original.parent, is_cloud_mount=True)
    with ctx.db.catalog_db() as db:
        second, second_id = db.execute(
            "SELECT item_id,id FROM catalog_sources WHERE library_key='from' AND id!=?",
            (first_id,),
        ).fetchone()
    assert second != first
    a, b = select(client, first, first_id), select(client, second, second_id)
    entered, release, closed, next_read = (threading.Event() for _ in range(4))
    real_chunks = files._chunks
    reads = []

    def read_one(path):
        if path == original:
            reads.append(1)
            try:
                yield sample[:8192]
                entered.set()
                assert release.wait(12)
                yield sample[8192:]
            finally:
                closed.set()
        else:
            if path == next_source:
                next_read.set()
            yield from real_chunks(path)

    monkeypatch.setattr(files, "_chunks", read_one)
    one = accept(client, a)
    assert entered.wait(5)
    try:
        two = accept(client, b)
        start = time.monotonic()
        reply = cancel(client, one)
        assert reply.is_success and reply.json()["cancel_pending"]
        assert cancel(client, one).is_success
        assert next_read.wait(2.5), "the cancelled mount is still blocking the only worker"
        assert not closed.is_set()
        assert time.monotonic() - start < 3.5
        for _ in range(120):
            with ctx.db.user_db() as db:
                states = {r[0]: tuple(r[1:]) for r in db.execute(
                    "SELECT job_id,state,failure FROM local_copy_jobs")}
            if states[two["job_id"]][0] == "ready":
                break
            time.sleep(.025)
        assert states[two["job_id"]][0] == "ready"
        assert states[one["job_id"]] == ("cancelled", "cancel_cleanup")
        assert not release.is_set() and not closed.is_set()
        assert client.post(f"{BASE}/{one['job_id']}/retry").status_code == 409
        assert client.post(BASE, json=a).status_code == 409
        assert len(reads) == 1
    finally:
        release.set()
        assert closed.wait(4)
        finish(ctx, second)
    for _ in range(80):
        final = info(client, first)["jobs"][0]
        if not final["cancel_pending"]:
            break
        time.sleep(.025)
    assert final["state"] == "cancelled" and not final["cancel_pending"]
    assert original.read_bytes() == next_source.read_bytes() == sample
    results = list(target.rglob("*.mp4"))
    assert len(results) == 1 and results[0].name.startswith("DEMO-509")
    assert results[0].read_bytes() == sample
    with ctx.db.catalog_db() as db:
        assert [r[0] for r in db.execute("SELECT item_id FROM catalog_sources WHERE library_key='to'")] == [second]


def test_stop_paired_local_write_keeps_receipt_and_blocks_replay(api, tmp_path, sample, monkeypatch):
    from contextlib import contextmanager
    from test_mounted_exports import PAIR, register
    import hashlib

    c, ctx = api
    src, dest, iid, sid = prepare(api, tmp_path, sample)
    original = src.read_bytes()
    asked, writing, stopped, proceed = [], threading.Event(), threading.Event(), threading.Event()

    @contextmanager
    def stream(**args):
        asked.append(args["job_id"])

        def pieces():
            try:
                yield sample[:4096]
                writing.set()
                while not proceed.wait(.02):
                    args["check"]()
                yield sample[4096:]
            finally:
                stopped.set()

        yield {"size_bytes": len(sample), "chunks": pieces(), "suffix": ".mp4",
               "sha256": hashlib.sha256(sample).hexdigest(), "revision": args["revision"]}

    register(ctx, stream)
    assert c.put("/api/v1/libraries/from", json={"config": PAIR}).is_success
    selection = select(c, iid, sid)
    one = accept(c, selection)
    try:
        assert writing.wait(3)
        current = info(c, 0)["queue"]["current"]
        assert current["phase"] == "transferring" and current["remote_active"]
        assert current["can_cancel"] and not current["can_pause"]
        assert cancel(c, current).is_success
        assert stopped.wait(1.5)
    finally:
        proceed.set()
        result = finish(ctx, iid)
    assert result["state"] == "cancelled" and result["remote_active"] and not result["cancel_pending"]
    assert cancel(c, one).is_success
    assert c.post(BASE, json=selection).status_code == 409
    assert c.post(f"{BASE}/{one['job_id']}/retry").status_code == 409
    ctx.local_copies.start()
    assert c.post(BASE, json=selection).status_code == 409
    assert asked == [one["job_id"]]
    assert src.read_bytes() == original and not list(dest.iterdir())


def test_cancel_cleanup_blocks_upgrade_and_media_reads(api, tmp_path):
    from test_upgrade_activity import gate_for
    from deploy.upgrade.activity import in_flight
    from server.media.cloud_guard import active_transfer_or_cast

    _, ctx = api
    gate = gate_for(api, tmp_path)
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO local_copy_jobs(job_id,identity,user_id,item_id,source_id,target_key,"
                   "choice,label,title,target_name,state,failure,created_at,updated_at)"
                   " VALUES('j','identity',1,2,3,'k','test','test','sample','test','cancelled',"
                   "'cancel_cleanup','now','now')")
    assert in_flight(gate.root)["transfer"] == 1
    assert active_transfer_or_cast(ctx.db)
    with ctx.db.user_db() as db:
        db.execute("UPDATE local_copy_jobs SET failure='cancelled',identity=job_id")
    assert not in_flight(gate.root)["transfer"]
    assert not active_transfer_or_cast(ctx.db)
