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
    assert "外部" in reply.json()["message"]
    assert client.post(BASE, json=payload).status_code == 409
    assert client.post(f"{BASE}/{job['job_id']}/discard").status_code == 409
    assert client.post(f"{BASE}/{job['job_id']}/retry").status_code == 409
    assert original.read_bytes() == sample and not list(target.iterdir())
