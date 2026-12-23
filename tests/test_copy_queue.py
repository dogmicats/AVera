"""Resumable manual copies require both origin evidence and the actual local prefix."""
import errno
import os

import pytest

from server.ingest import copy_files as files
from test_local_copies import BASE, accept, finish, info, prepare, sample, select
from test_subscription_inventory import api


def pause_at_block(client, ctx, iid, sid, monkeypatch, *, fault=False):
    original = files._chunks
    rs = []
    def chunks(path):
        for i, chunk in enumerate(original(path)):
            if i == 2:
                if fault:
                    raise OSError(errno.EIO, "offline")
                job = ctx.local_copies.list(1, iid, admin=True)["jobs"][0]
                response = ctx.local_copies.pause(1, job["job_id"])
                rs.append(response["pausing"])
            yield chunk
    with monkeypatch.context() as patch:
        patch.setattr(files, "BLOCK", 16384)
        patch.setattr(files, "_chunks", chunks)
        accept(client, select(client, iid, sid))
        job = finish(ctx, iid)
    assert fault or rs == [True]
    assert job["state"] == ("failed" if fault else "paused")
    assert job["resume_bytes"] == job["bytes_done"] == 32768
    assert job["can_retry"] and job["can_discard"]
    return job


@pytest.mark.parametrize("fault", [True, False])
def test_pause_shutdown_and_resume_does_not_replay_network_prefix(api, tmp_path, sample, monkeypatch, fault):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    job = pause_at_block(client, ctx, iid, sid, monkeypatch, fault=fault)
    assert len(sample) > 32768
    prefix = next(target.rglob("*.mp4"))
    assert prefix.read_bytes() == sample[:32768]
    ctx.local_provider.scan_library("to", target)
    assert len(info(client, iid)["sources"]) == 1
    ctx.local_copies.close()
    ctx.local_copies.start()
    assert info(client, iid)["jobs"][0]["resume_bytes"] == 32768
    offsets = []
    original = files._remainder
    def from_block(path, offset):
        assert path == src
        offsets.append(offset)
        yield from original(path, offset)
    monkeypatch.setattr(files, "_remainder", from_block)
    assert client.post(BASE+"/"+job["job_id"]+"/retry").is_success
    done = finish(ctx, iid)
    assert done["state"] == "ready" and not done["can_discard"]
    assert offsets == [32768]
    assert not prefix.exists() and not list(target.glob(".avera-incoming-*"))
    copy, = target.rglob("*.mp4")
    assert src.read_bytes() == sample == copy.read_bytes()
    assert client.post(BASE+"/"+job["job_id"]+"/discard").status_code == 409
    assert src.exists() and copy.exists()


@pytest.mark.parametrize("corrupt", ["source", "stage"])
def test_tamper_does_not_append_another_cut_or_publish_corruption(api, tmp_path, sample, monkeypatch, corrupt):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    job = pause_at_block(client, ctx, iid, sid, monkeypatch)
    path = next(target.rglob("*.mp4")) if corrupt == "stage" else src
    before = path.stat()
    with path.open("r+b") as handle:
        handle.seek(120)
        handle.write(bytes([sample[120] ^ 0xff]))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert client.post(BASE+"/"+job["job_id"]+"/retry").is_success
    failed = finish(ctx, iid)
    assert failed["state"] == "failed" and not failed["resume_bytes"]
    assert len(info(client, iid)["sources"]) == 1
    assert src.exists() and not list(target.iterdir())


@pytest.mark.parametrize("mode", ["discard", "expire", "foreign"])
def test_abandoned_checkpoint_only_reclaims_owned_scratch(api, tmp_path, sample, monkeypatch, mode):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    job = pause_at_block(client, ctx, iid, sid, monkeypatch)
    if mode == "expire":
        with ctx.db.user_db() as conn:
            conn.execute("UPDATE local_copy_jobs SET updated_at='2023-01-01' WHERE job_id=?", (job["job_id"],))
        assert ctx.local_copies.maintain() == 1
        expired = info(client, iid)["jobs"][0]
        assert expired["resume_bytes"] == 0 and "从头" in expired["message"]
    else:
        path = BASE+"/"+job["job_id"]+"/discard"
        if mode == "foreign":
            foreign = next(target.glob(".avera-incoming-*")) / "note.txt"
            foreign.write_bytes(b"owned-by-user")
            assert client.post(path).status_code == 409
            assert foreign.read_bytes() == b"owned-by-user" and next(target.rglob("*.mp4")).exists()
            return
        assert client.post(path).is_success
        assert not info(client, iid)["jobs"]
    assert not list(target.iterdir()) and src.read_bytes() == sample

def test_actual_actor_selection_skips_an_unrelated_cut_and_a_duplicate_job(api, tmp_path, sample):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    from test_subscription_inventory import _catalog
    from server.providers.base import upsert_catalog_source
    iid2 = _catalog(ctx, "DEMO-287")
    other = _catalog(ctx, "DEMO-288")
    for mid, name in ((iid2, "DEMO-287"), (other, "DEMO-288")):
        path = src.parent / (name+".mp4")
        path.write_bytes(sample)
        with ctx.db.catalog_db() as c:
            upsert_catalog_source(c, item_id=mid, library_key="from", provider="local", file_path=str(path),
                                  file_size=len(sample), version_tags=[], is_online=True)
    with ctx.db.catalog_db() as c:
        aid = c.execute("INSERT INTO actors(canonical_name,updated_at) VALUES('夏叶','now')").lastrowid
        c.executemany("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", [(i, aid) for i in [iid, iid2]])
    r = client.get(BASE+"/batch", params={"q": "夏叶"}).json()
    assert r["actors"][0] == {"id": aid, "name": "夏叶", "works": 2}
    result = client.get(BASE+"/batch", params={"actor_id": aid, "target_library_key": "to"}).json()
    assert result["total"] == 2 and not result["has_more"]
    assert sorted(i["item_id"] for i in result["items"]) == [iid, iid2]
    assert not list(target.iterdir()) and not info(client, iid)["jobs"]
    prepared = [dict(item_id=i["item_id"], source_id=s["source_id"], choice=s["choice"],
                     target_library_key="to") for i in result["items"] for s in i["sources"]]
    assert len(prepared) == 2
    assert client.post(BASE+"/batch", json={"items": prepared+prepared}).status_code == 409
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ctx.local_copies, "_wake", lambda: None)
        submitted = client.post(BASE+"/batch", json={"items": prepared})
        assert submitted.is_success and submitted.json()["submitted"] == 2
        again = client.post(BASE+"/batch", json={"items": prepared}).json()
        assert again["existing"] == 2 and not again["submitted"]
        jobs = client.get(BASE+"?bucket=active").json()
        assert jobs["counts"]["active"] == len(jobs["jobs"]) == 2
        ids = [j["job_id"] for j in jobs["jobs"]]
        assert client.post(BASE+"/control", json={"action": "pause", "job_ids": ids}).json()["accepted"] == ids
        assert client.get(BASE+"?bucket=attention").json()["counts"]["attention"] == 2
        res = client.post(BASE+"/control", json={"action": "retry", "job_ids": ids}).json()
        assert res["accepted"] == ids and not res["rejected"]
    ctx.local_copies._wake()
    assert finish(ctx, iid)["state"] == "ready"
    assert finish(ctx, iid2)["state"] == "ready"
    assert not info(client, other)["jobs"]
    assert not client.get(BASE+"/batch", params={"actor_id": aid}).json()["items"]
    assert client.get(BASE+"?bucket=ready").json()["counts"]["ready"] == 2
    assert len(list(target.rglob("*.mp4"))) == 2
    assert src.read_bytes() == sample


def test_large_actor_fanout_is_staged_without_raising_the_active_limit(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    from test_subscription_inventory import _catalog
    from server.providers.base import upsert_catalog_source
    with ctx.db.catalog_db() as c:
        aid = c.execute("INSERT INTO actors(canonical_name,updated_at) VALUES('听雨','now')").lastrowid
    for n in range(105):
        name = f"DEMO-{n+468}"
        mid = _catalog(ctx, name)
        with ctx.db.catalog_db() as c:
            c.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (mid, aid))
            upsert_catalog_source(c, item_id=mid, library_key="from", provider="local",
                                  file_path=str(src.parent / (name+".mp4")), file_size=len(sample),
                                  version_tags=[], is_online=True)
    monkeypatch.setattr(ctx.local_copies, "_wake", lambda: None)
    result = client.get(BASE+"/batch", params={"actor_id": aid}).json()
    prepared = [dict(item_id=i["item_id"], source_id=s["source_id"], choice=s["choice"],
                     target_library_key="to") for i in result["items"] for s in i["sources"]]
    assert len(prepared) == 105
    prepared[-1]["choice"] = "stale"
    submitted = client.post(BASE+"/batch", json={"items": prepared})
    assert submitted.json()["submitted"] == 104 and len(submitted.json()["rejected"]) == 1
    with ctx.db.user_db() as conn:
        assert dict(conn.execute("SELECT state,count(*) FROM local_copy_jobs GROUP BY state")) == {
            "queued": 64, "planned": 40,
        }
        waiting = conn.execute("SELECT source_id FROM local_copy_jobs WHERE state='planned' LIMIT 1").fetchone()[0]
    with ctx.db.catalog_db() as db:
        number = db.execute("SELECT i.number FROM catalog_sources s JOIN catalog_items i ON i.id=s.item_id "
                            "WHERE s.id=?", (waiting,)).fetchone()[0]
    files_url = f"/api/v1/catalog/items/{iid}/files"
    lookup = client.get(files_url, params={"q":number}).json()
    candidate = next(e for e in lookup["items"] if e["id"] == waiting)
    attempt = client.post(files_url, json={"source_id": waiting, "target":lookup["target"],
                                           "version":candidate["version"]})
    assert attempt.status_code == 409 and "正在保存" in attempt.json()["detail"]
    page = client.get(BASE+"?bucket=active").json()
    assert len(page["jobs"]) == 100 and page["has_more"]
    assert len(client.get(BASE+"?bucket=active&offset=100").json()["jobs"]) == 4
    ctx.local_copies.start()
    assert client.get(BASE+"?bucket=active").json()["counts"]["active"] == 104
    assert not list(target.iterdir())

def test_checkpoints_bounded_even_before_daily_housekeeping(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    from server.ingest import local_copies
    monkeypatch.setattr(local_copies, "MAX_PREFIXES", 0)
    original = files._chunks
    def broken(path):
        for i, chunk in enumerate(original(path)):
            if i == 3:
                raise OSError(errno.EIO, "break")
            yield chunk
    monkeypatch.setattr(files, "BLOCK", 8192)
    monkeypatch.setattr(files, "_chunks", broken)
    accept(client, select(client, iid, sid))
    failed = finish(ctx, iid)
    assert failed["state"] == "failed" and failed["resume_bytes"] == 0
    assert "清理" in failed["message"] and src.read_bytes() == sample
    assert not list(target.iterdir())


def test_old_interrupted_count_without_file_is_never_promised_as_resumable(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    monkeypatch.setattr(ctx.local_copies, "_wake", lambda: None)
    job = accept(client, select(client, iid, sid))
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE local_copy_jobs SET state='copying',bytes_done=60543 WHERE job_id=?", (job["job_id"],))
    ctx.local_copies.start()
    old = info(client, iid)["jobs"][0]
    assert old["state"] == "paused" and old["resume_bytes"] == 0 and old["bytes_done"] == 0
    assert "从头" in old["message"] and old["can_retry"]
    assert not list(target.iterdir())
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT bytes_done FROM local_copy_jobs").fetchone()[0] == 60543


def test_queue_filters_follow_verified_local_file_even_for_old_labels(api, tmp_path, sample):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    accept(client, select(client, iid, sid))
    ready = finish(ctx, iid)
    assert ready["state"] == "ready"
    with ctx.db.user_db() as user:
        user.execute("UPDATE local_copy_jobs SET title='渡船',label='正片' WHERE job_id=?", (ready["job_id"],))
    with ctx.db.catalog_db() as cat:
        number = cat.execute("SELECT number FROM catalog_items WHERE id=?", (iid,)).fetchone()[0]
    assert number
    def listing(bucket):
        return client.get(BASE, params={"q": number.lower(), "bucket": bucket}).json()
    assert listing("ready")["counts"]["ready"] == 1
    with ctx.db.catalog_db() as cat:
        cat.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (ready["local_source_id"],))
    assert not listing("ready")["jobs"]
    stopped = listing("attention")
    assert stopped["counts"] == {"ready": 0, "attention": 1, "all": 1, "active": 0}
    job, = stopped["jobs"]
    assert job["state"] == "missing" and not job["can_retry"] and not job["can_discard"]
    assert next(target.rglob("*.mp4")).read_bytes() == src.read_bytes() == sample
    with ctx.db.catalog_db() as cat:
        cat.execute("UPDATE catalog_sources SET is_online=1 WHERE id=?", (ready["local_source_id"],))
    assert not listing("attention")["jobs"]
    assert listing("ready")["jobs"][0]["state"] == "ready"


def test_low_space_rejects_new_batch_without_changing_queued_requests(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    selection = select(client, iid, sid)
    from collections import namedtuple
    usage = namedtuple("Usage", "total used free")
    with monkeypatch.context() as patch:
        patch.setattr(files.shutil, "disk_usage",
                      lambda path: usage(2**35, 2**34, files.HEADROOM + len(sample) - 1))
        res = client.post(BASE + "/batch", json={"items": [selection]})
    assert res.status_code == 409 and "空间" in res.json()["detail"]
    assert not list(target.iterdir()) and src.read_bytes() == sample
    assert info(client, iid)["jobs"] == []
    assert client.post(BASE + "/batch", json={"items": [selection]}).json()["submitted"] == 1
    assert finish(ctx, iid)["state"] == "ready"


def test_job_progress_no_new_source_in_synchronous_retry_or_double_submit(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    selection = select(client, iid, sid)
    with monkeypatch.context() as patch:
        patch.setattr(ctx.local_copies, "_wake", lambda: None)
        res = client.post(BASE + "/batch", json={"items": [
            selection, {**selection, "source_id": sid + 101},
        ]}).json()
        assert res["submitted"] == 1 and res["existing"] == 0
        assert [r["source_id"] for r in res["rejected"]] == [sid+101]
        only, = res["jobs"]
        assert only["state"] == "queued" and only["can_pause"]
        result = client.post(BASE+"/control", json={"action":"pause", "job_ids":[only["job_id"]]*2}).json()
        assert result == {"accepted":[only["job_id"]],"rejected":[]}
        old = info(client, iid)["jobs"][0]
        assert not old["verify_only"] and old["can_discard"] and old["can_retry"]
        denied = client.post(BASE+"/batch", json={"items":[selection, selection]})
        assert not denied.is_success
        assert len(info(client, iid)["jobs"]) == 1 and not list(target.iterdir())
        assert client.post(BASE+"/"+only["job_id"]+"/discard").is_success
        assert not info(client, iid)["jobs"] and src.read_bytes() == sample


def test_failure_does_not_block_next_queued_job(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    from test_subscription_inventory import _catalog
    from server.providers.base import upsert_catalog_source
    other = _catalog(ctx, "QUEUE-002")
    path = src.parent / "QUEUE-002.mp4"
    path.write_bytes(sample)
    with ctx.db.catalog_db() as db:
        other_sid = upsert_catalog_source(db, item_id=other, library_key="from", provider="local",
                                         file_path=str(path), file_size=len(sample), version_tags=[], is_online=True)
    with monkeypatch.context() as patch:
        patch.setattr(ctx.local_copies, "_wake", lambda: None)
        first = accept(client, select(client, iid, sid))
        accept(client, select(client, other, other_sid))
    run = ctx.local_copies._run
    def fail_first(job):
        if job["job_id"] == first["job_id"]:
            raise files.CopyIssue("export_review")
        return run(job)
    monkeypatch.setattr(ctx.local_copies, "_run", fail_first)
    ctx.local_copies._wake()
    assert finish(ctx, iid)["state"] == "failed"
    assert finish(ctx, other)["state"] == "ready"
