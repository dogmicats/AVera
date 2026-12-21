"""Run the admission checks on a real, temporary AVera server and independent application state."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import secrets
import threading
import time

from fastapi.testclient import TestClient
import pytest

from deploy.upgrade.activity import Admission, in_flight
from server.ingest import copy_files
from test_local_copies import accept, finish, prepare, sample, select
from test_subscription_inventory import api


def gate_for(api, tmp_path):
    client, _ = api
    gate = Admission(client.app, tmp_path.resolve(), blocked=False)
    gate.bind()
    return gate


def test_previews_and_unauthorized_requests_cannot_block_update(api, tmp_path):
    client, _ = api
    gate = gate_for(api, tmp_path)
    with _client(gate) as guest:
        for route in ("/api/v1/media/play/1", "/api/v1/media/download/1"):
            assert guest.get(route).status_code in (401, 403)
    with _client(gate, client.headers) as user:
        for route in ("/api/v1/media/thumb/999999", "/api/user/playcache"):
            assert user.get(route).status_code in (200, 404)
        assert gate.recent_media == 0
        assert not any(gate.observe(freeze=True).values()) and gate.blocked
        held = user.get("/api/v1/health")
        assert held.status_code == 503 and held.headers["retry-after"]
        assert not any(gate.running.values())


@contextmanager
def _client(gate, headers=None):
    # Avoid starting a second copy of the scheduler via TestClient lifespan.
    user = TestClient(gate, headers=headers or {})
    try:
        yield user
    finally:
        user.close()


def test_active_seek_cast_and_offline_download_keep_playback_credentials(api, tmp_path, sample):
    client, ctx = api
    src, _, iid, sid = prepare(api, tmp_path, sample)
    gate = gate_for(api, tmp_path)
    ctx.ingest_pipeline.update_focus(1, "tv", "demo", [], playing=True)
    assert gate.observe(freeze=True)["playback"] and not gate.blocked
    ctx.ingest_pipeline.update_focus(1, "tv", "", [], playing=False)
    assert not gate.observe()["playback"]
    with _client(gate, client.headers) as user:
        for route in ("play", "download"):
            gate.recent_media = 0
            for start in (0, len(sample)//2, len(sample)-512):
                res = user.get(f"/api/v1/media/{route}/{sid}", headers={"Range": f"bytes={start}-{start+511}"})
                assert res.status_code == 206 and res.content == sample[start:start+512]
                assert gate.observe(freeze=True)["playback"] >= 1 and not gate.blocked
        assert src.read_bytes() == sample
    with ctx.db.user_db() as db:
        db.execute("""INSERT INTO cast_tokens VALUES(?,1,'sample',datetime('now'),datetime('now','+1 hour'))""",
                   (secrets.token_hex(16),))
    assert in_flight(gate.root)["playback"]
    with ctx.db.user_db() as db:
        db.execute("UPDATE cast_tokens SET expires_at=datetime('now','-1 minute')")
        db.execute("""INSERT INTO play_progress(canonical_key,at,local_date,position)
                   VALUES('sample',datetime('now'),date('now'),54)""")
    assert in_flight(gate.root)["playback"]
    with ctx.db.user_db() as db:
        db.execute("UPDATE play_progress SET at=datetime('now','-5 minutes')")
    assert not in_flight(gate.root)["playback"]


def test_unfinished_local_copy_is_protected_through_index_commit(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    gate = gate_for(api, tmp_path)
    evidence = []
    def observe(fn):
        def wrapper(*args, **kwargs):
            with ctx.db.user_db() as db:
                state, done, total = db.execute("SELECT state,bytes_done,bytes_total FROM local_copy_jobs").fetchone()
            busy = gate.observe(freeze=True)
            evidence.append((state, done, total, busy["transfer"], gate.blocked))
            return fn(*args, **kwargs)
        return wrapper
    monkeypatch.setattr(copy_files, "receive", observe(copy_files.receive))
    monkeypatch.setattr(copy_files, "verify_video", observe(copy_files.verify_video))
    # Observe the actual binding boundary; a second probe is no longer necessary.
    monkeypatch.setattr(ctx.local_copies, "_index", observe(ctx.local_copies._index))
    selection = select(client, iid, sid)
    original = accept(client, selection)
    task = finish(ctx, iid)
    assert task["state"] == "ready", (task["state"], evidence)
    assert [line[0] for line in evidence] == ["copying", "checking", "indexing"]
    assert all(busy > 0 and not frozen for _, _, _, busy, frozen in evidence)
    assert all(done == total == len(sample) for _, done, total, _, _ in evidence[1:])
    assert accept(client, selection)["job_id"] == original["job_id"]
    saved, = target.rglob("*.mp4")
    assert saved.read_bytes() == src.read_bytes() == sample
    assert not gate.observe()["transfer"]


def test_live_work_cannot_be_fenced_during_an_unreturned_model_request(api, tmp_path):
    _, ctx = api
    gate = gate_for(api, tmp_path)
    arrived, release, done = (threading.Event() for _ in range(3))
    calls = []
    def write(progress):
        calls.append(1)
        progress(1, 2)
        arrived.set()
        if not release.wait(10):
            raise TimeoutError()
        progress(2, 2)
        done.set()
        return {"ok": True}
    try:
        writer = ctx.subtitles.story_jobs
        ticket = writer.start("sample", "one", 1, write)
        assert arrived.wait(5)
        assert writer.start("sample", "one", 1, write)["job_id"] == ticket["job_id"]
        assert gate.observe(freeze=True)["generation"] and not gate.blocked
    finally:
        release.set()
    assert done.wait(5) and calls == [1]
    end = time.monotonic() + 5
    while gate.observe()["generation"] and time.monotonic() < end:
        time.sleep(.01)
    assert not gate.observe()["generation"]


def test_maintenance_during_handoff_and_late_requests(api, tmp_path):
    _, ctx = api
    gate = gate_for(api, tmp_path)
    begin, end = threading.Event(), threading.Event()
    class Job:
        def step(self):
            begin.set()
            return end.wait(5)
    scheduler = Job()
    gate.track(scheduler, "step", "maintenance")
    with ThreadPoolExecutor(max_workers=1) as pool:
        started = pool.submit(scheduler.step)
        assert begin.wait(3)
        try:
            assert gate.observe(freeze=True)["maintenance"] and not gate.blocked
        finally:
            end.set()
        assert started.result()
        begin.clear()
        assert not any(gate.observe(freeze=True).values()) and gate.blocked
        assert scheduler.step() is None and not begin.is_set()


def test_pending_outbound_id_and_active_receipt_are_not_ready(api, tmp_path):
    _, ctx = api
    gate = gate_for(api, tmp_path)
    with ctx.db.user_db() as c:
        c.execute("""INSERT INTO download_tasks(user_id,task_id,work_key,canonical_key,provider,origin,state,
                     request_id,created_at,updated_at) VALUES(1,'one','demo','demo','mock','test','sending',
                     'reserved',datetime('now'),datetime('now'))""")
    for state in ("sending", "submitted", "running", "needs_review"):
        with ctx.db.user_db() as c:
            c.execute("UPDATE download_tasks SET state=?", (state,))
        result = gate.observe(freeze=True)
        assert result["receipt" if state == "needs_review" else "transfer"] == 1 and not gate.blocked
    with ctx.db.user_db() as c:
        c.execute("UPDATE download_tasks SET state='completed',remote_id='unique'")
    assert not any(gate.observe(freeze=True).values())
    with ctx.db.user_db() as c:
        assert tuple(c.execute("SELECT request_id,remote_id FROM download_tasks").fetchone()) == ("reserved", "unique")


def test_subtitle_batch_waits_for_response_and_reuses_completed_lines(api, tmp_path):
    from test_subtitle_translation import fixture, wait

    client, ctx = api
    gate = gate_for(api, tmp_path)
    iid, ck, sid, model = fixture(ctx)
    url = f"/api/v1/subtitles/translation/{iid}"
    payload = {"source_sid": sid, "mode": "zh"}
    model.release.clear()
    model.bad = True
    try:
        assert client.post(url, json=payload).is_success
        limit = time.monotonic() + 5
        while not model.calls and time.monotonic() < limit:
            time.sleep(.01)
        assert len(model.calls) == 1
        assert gate.observe(freeze=True)["generation"] and not gate.blocked
        assert client.post(url, json=payload).status_code == 400
        assert len(model.calls) == 1
    finally:
        model.release.set()
    partial = wait(client, url)
    assert partial["state"] == "partial" and partial["done"] == 1
    assert len(model.calls) == 1 and not in_flight(gate.root)["generation"]
    assert client.post(url, json=payload).is_success
    assert wait(client, url)["state"] == "complete"
    assert len(model.calls) == 2 and "0" not in model.calls[1]
    assert ctx.subtitles.get_choice(ck, user_id=1)["subtitle_id"] == sid


def test_user_pause_and_external_receipt_are_separate(api, tmp_path):
    _, ctx = api
    gate = gate_for(api, tmp_path)
    with ctx.db.user_db() as c:
        c.execute("""INSERT INTO local_copy_jobs(job_id,identity,user_id,item_id,source_id,target_key,
                     choice,label,title,target_name,state,bytes_done,bytes_total,created_at,updated_at)
                     VALUES('stage','demo',1,2,3,'dest','test','Test','Demo','local','paused',
                     187,1000,datetime('now'),datetime('now'))""")
        c.execute("""INSERT INTO ingest_pipeline_jobs(canonical_key,state,created_at,updated_at)
                     VALUES('test','running',datetime('now'),datetime('now'))""")
    assert gate.observe(freeze=True)["maintenance"] and not gate.blocked
    with ctx.db.user_db() as c:
        c.execute("UPDATE ingest_pipeline_jobs SET state='done'")
        c.execute("""UPDATE local_copy_jobs SET manifest_json='{"mounted_request":true}'""")
    assert gate.observe(freeze=True)["receipt"] and not gate.blocked
    with ctx.db.user_db() as c:
        c.execute("""UPDATE local_copy_jobs SET manifest_json='{}'""")
    assert not any(gate.observe(freeze=True).values()) and gate.blocked
    with ctx.db.user_db() as c:
        assert tuple(c.execute("SELECT state,bytes_done FROM local_copy_jobs").fetchone()) == ("paused", 187)
