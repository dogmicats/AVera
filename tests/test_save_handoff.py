"""No real receivers, processes only operate on generated media in tmp_path."""
import threading
import time
import pytest

from server.ingest import copy_files, probe_worker, copy_queue
from test_local_copies import BASE, sample, finish
from test_subscription_inventory import api
from test_retrieve_history import pair


def bind(ctx, item):
    with ctx.db.catalog_db() as c:
        aid = c.execute("INSERT INTO actors(canonical_name,updated_at) VALUES('Case A','now')").lastrowid
        c.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (item["item_id"], aid))
    return aid


def test_two_entrypoints_one_transfer(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    item, target, requests = pair(api, tmp_path, sample)
    aid = bind(ctx, item)
    manager = ctx.plugins
    key = "save-bridge-test"
    spec = [{"id": "batch", "requires_admin": True}]
    entry = manager._host_api(key, {}, declarations=spec)
    def old(data, save):
        return save(actor_id=aid, source_ids=[item["source_id"]], target=str(target))
    entry.register_save_action("batch", old)
    with pytest.raises(PermissionError):
        manager.invoke_action(key, "batch", {"user_id": 1}, is_admin=False)
    with pytest.raises(PermissionError):
        manager._host_api("untrusted", {}).register_save_action("other", old)
    with monkeypatch.context() as m:
        m.setattr(ctx.local_copies, "_wake", lambda: None)
        assert not manager.invoke_action(key, "batch", {"user_id": 1}, is_admin=True)["ok"]
        assert not requests
        first = manager.invoke_action(key, "batch", {"user_id": 1, "mode":"execute",
                                                       "item_ids":[item["source_id"]]}, is_admin=True)
        assert first["ok"] and first["result"]["submitted"] == 1, first
        assert first["local_save"] is True
        assert client.post(BASE+"/batch", json={"items": [item]}).json()["existing"] == 1
    ctx.local_copies._wake()
    assert finish(ctx, item["item_id"])["state"] == "ready"
    assert len(requests) == len(list(target.rglob("*.mp4"))) == 1
    query = dict(batch_id=first["result"]["batch_id"])
    assert copy_queue.actor_handoff(ctx.local_copies, 1, **query)["outcomes"] == {"ready": 1}


def test_previous_file_held(api, tmp_path, sample):
    client, ctx = api
    item, target, calls = pair(api, tmp_path, sample)
    src = ctx.local_copies._sources(item["item_id"])[0]
    old = target / (src["number"] or src["canonical_key"])
    old.mkdir()
    marker = old / ("." + copy_files.Path(src["file_path"]).name + ".avera_transfer.part")
    marker.write_bytes(b"still active")
    assert not client.post(BASE, json=item).is_success
    assert not calls and marker.read_bytes() == b"still active"


def test_timeout_holds_bytes_and_retry_is_local(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    item, target, calls = pair(api, tmp_path, sample)
    with monkeypatch.context() as m:
        def blocked(*a, **kw):
            raise probe_worker.subprocess.TimeoutExpired("helper", 1)
        m.setattr(probe_worker, "run", blocked)
        assert client.post(BASE, json=item).is_success
        report = finish(ctx, item["item_id"])
        assert report["verify_only"] and report["failure"] == "probe_wait"
        assert not list(target.glob("AVera-*"))
    assert client.post(BASE+"/"+report["job_id"]+"/retry").is_success
    assert finish(ctx, item["item_id"])["state"] == "ready"
    assert len(calls) == len(list(target.rglob("*.mp4"))) == 1


def test_creation_timeout_bounded_and_actual_media(tmp_path, sample, monkeypatch):
    worker = probe_worker.ProbeWorker()
    unblock = threading.Event()
    def delayed():
        unblock.wait(5)
        raise OSError("late spawn")
    try:
        with monkeypatch.context() as m:
            m.setattr(worker, "_launch", delayed)
            start = time.monotonic()
            with pytest.raises(probe_worker.subprocess.TimeoutExpired):
                worker.call(["ffprobe"], .15)
            assert time.monotonic() - start < 2
            with pytest.raises(OSError):
                worker.call(["ffprobe"], .3)
        unblock.set()
        assert worker._spawning.acquire(timeout=1)
        worker._spawning.release()
        clip = tmp_path / "test.mp4"
        clip.write_bytes(sample)
        worker.warm()
        actual = worker.verify(copy_files.verify_video, clip)
        assert actual["video_width"] == 256 and actual["video_height"] == 144
    finally:
        unblock.set()
        worker.close()
