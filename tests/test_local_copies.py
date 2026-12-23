"""A save is only complete after a separate, decodable target exists in the same work."""

import errno
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

import pytest

from server.ingest import copy_files as files
from server.ingest.local_copies import LocalCopyService
from test_subscription_inventory import api, _login

BASE = "/api/v1/local-copies"


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("These end-to-end file tests require an installed FFmpeg toolchain")
    path = tmp_path_factory.mktemp("clips") / "sample.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=256x144:r=12",
                    "-t", "6", "-c:v", "mpeg4", "-movflags", "+faststart", str(path)], check=True)
    return path.read_bytes()


def prepare(api, tmp_path, sample, *, link=False, name="DEMO-284-C", writable=True, grants=True):
    client, ctx = api
    origin, target = tmp_path / "mounted", tmp_path / "destination"
    origin.mkdir()
    target.mkdir()
    file = origin / (name + (".strm" if link else ".mp4"))
    if link:
        file.write_text("https://store.invalid/exports/study.mp4?example=one", encoding="utf-8")
    else:
        file.write_bytes(sample)
    file.with_suffix(".zh.srt").write_text("1\n00:00:00,100 --> 00:00:01,000\n字幕\n", encoding="utf-8")
    (origin / "unrelated.jpg").write_bytes(b"not ours")
    for key, root, cloud in [("from", origin, True), ("to", target, False)]:
        result = client.post("/api/v1/libraries", json={
            "name": "Sample" if cloud else "Local", "library_key": key,
            "provider": "local", "root_path": str(root), "is_cloud_mount": cloud,
            "read_only": cloud or not writable, "config": {"accept_local_copies": not cloud and grants},
        })
        assert result.is_success
    ctx.local_provider.scan_library("from", origin, is_cloud_mount=True)
    with ctx.db.catalog_db() as db:
        iid, sid = db.execute("SELECT item_id,id FROM catalog_sources WHERE library_key='from'").fetchone()
    return file, target, iid, sid


def info(client, iid, **opts):
    r = client.get(BASE, params={"item_id": iid}, **opts)
    assert r.is_success
    return r.json()


def select(client, iid, sid):
    entry = next(e for e in info(client, iid)["sources"] if e["source_id"] == sid)
    assert entry["can_save"] and entry["target_keys"] == ["to"]
    return dict(item_id=iid, source_id=sid, target_library_key="to", choice=entry["choice"])


def finish(ctx, iid):
    thread = ctx.local_copies._thread
    if thread:
        thread.join(35)
        assert not thread.is_alive()
    jobs = ctx.local_copies.list(1, iid, admin=True)["jobs"]
    assert jobs
    return jobs[0]


def accept(client, payload):
    r = client.post(BASE, json=payload)
    assert r.is_success, r.text
    return r.json()


def test_manual_single_edition_survives_loss_of_origin_and_duplicate_requests(api, tmp_path, sample):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    (src.parent / "DEMO-284-4K.mp4").write_bytes(sample)
    assert not info(client, iid)["jobs"] and not list(target.iterdir())
    assert client.get(BASE + "/candidates?q=284").json()["items"][0]["item_id"] == iid
    chosen = select(client, iid, sid)
    a = accept(client, chosen)
    b = accept(client, chosen)
    assert a["job_id"] == b["job_id"]
    job = finish(ctx, iid)
    assert job["state"] == "ready", job
    assert job["bytes_done"] == job["bytes_total"] == len(sample)
    assert accept(client, chosen)["job_id"] == a["job_id"]
    saved, = target.rglob("*.mp4")
    assert saved.read_bytes() == src.read_bytes() == sample
    assert {p.suffix for p in saved.parent.iterdir()} == {".mp4", ".srt"}
    assert not list(target.rglob("*.jpg"))
    assert not list(target.rglob("*.strm"))
    local = job["local_source_id"]
    items = info(client, iid)["sources"]
    assert [(s["kind"], s["same_cut_ids"]) for s in items] == [("mounted", [local]), ("local", [sid])]
    assert not items[0]["can_save"]
    src.parent.rename(tmp_path / "disconnected")
    mid = len(sample)//2
    for a, b in [(0, 511), (mid, mid+511), (len(sample)-512, len(sample)-1)]:
        res = client.get(f"/api/v1/media/play/{local}", headers={"Range": f"bytes={a}-{b}"})
        assert res.status_code == 206 and res.content == sample[a:b+1]
    ctx.local_provider.scan_library("to", target)
    with ctx.db.catalog_db() as conn:
        assert [tuple(r) for r in conn.execute("SELECT id,item_id FROM catalog_sources ORDER BY id")] == [
            (sid, iid), (local, iid),
        ]


def test_explicit_permission_only_no_target_reassignment_or_other_account(api, tmp_path, sample):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample, writable=False)
    assert not info(client, iid)["sources"][0]["can_save"]
    assert client.put("/api/v1/libraries/to", json={
        "read_only": False, "config": {"accept_local_copies": True}
    }).is_success
    payload = select(client, iid, sid)
    viewer = {"username": "guest", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**viewer, "allowed_library_ids": ["from"], "can_download": True}).is_success
    headers = _login(client, viewer)
    view = info(client, iid, headers=headers)
    assert not view["can_manage"] and not view["targets"] and not view["jobs"]
    assert not view["sources"][0]["choice"] and not view["sources"][0]["can_save"]
    assert client.post(BASE, json=payload, headers=headers).status_code == 403
    assert client.get(BASE+"/candidates", headers=headers).status_code == 403
    assert client.post(BASE, json={**payload, "item_id": iid+500}).status_code == 409
    assert client.post(BASE, json={**payload, "target_library_key": "from"}).status_code == 409
    other = tmp_path / "new"
    other.mkdir()
    assert client.put("/api/v1/libraries/to", json={"root_path": str(other)}).is_success
    assert client.post(BASE, json=payload).status_code == 409
    assert not info(client, iid)["jobs"] and not list(target.iterdir()) and not list(other.iterdir())


def test_pause_restart_and_index_only_recovery_never_copy_twice(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample, name="summer recording")
    calls = []
    original = files.receive
    def counted(*a, **kw):
        calls.append(1)
        return original(*a, **kw)
    monkeypatch.setattr(files, "receive", counted)
    chosen = select(client, iid, sid)
    with monkeypatch.context() as patch:
        patch.setattr(ctx.local_copies, "_wake", lambda: None)
        receipt = accept(client, chosen)
    ctx.local_copies = LocalCopyService(ctx)
    path = BASE+"/"+receipt["job_id"]+"/retry"
    with monkeypatch.context() as patch:
        def fail_index(*a, **kw):
            raise sqlite3.OperationalError("test")
        patch.setattr(ctx.local_copies, "_index", fail_index)
        ctx.local_copies.start()
        job = finish(ctx, iid)
    assert job["state"] == "failed" and job["can_retry"] and "关联" in job["message"]
    assert len(list(target.rglob("*.mp4"))) == 1
    ctx.local_provider.scan_library("to", target)
    assert len(info(client, iid)["sources"]) == 1
    with ctx.db.catalog_db() as db:
        assert not db.execute("SELECT 1 FROM catalog_sources WHERE library_key='to'").fetchone()
    src.parent.rename(tmp_path / "away")
    assert client.post(path).is_success
    assert finish(ctx, iid)["state"] == "ready"
    assert calls == [1]
    ctx.local_provider.scan_library("to", target)
    assert len(info(client, iid)["sources"]) == 2
    assert len(list(target.rglob("*.mp4"))) == 1


@pytest.mark.parametrize("error", ["space", "broken", "corrupt", "permission"])
def test_failure_before_publish_preserves_original_and_retry(api, tmp_path, sample, monkeypatch, error):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    original = files._chunks
    def broken(path):
        yield sample[:512]
        raise OSError(errno.EIO, "break")
    def fail(*a, **kw):
        raise OSError(errno.ENOSPC, "no space")
    def new_denied(*a, **kw):
        raise files.CopyIssue("permission")
    with monkeypatch.context() as patch:
        if error == "space":
            patch.setattr(files, "verify_space", fail)
        elif error == "broken":
            patch.setattr(files, "_chunks", broken)
        elif error == "permission":
            patch.setattr(files, "copy_companions", new_denied)
        else:
            patch.setattr(files, "verify_video", lambda p: (_ for _ in ()).throw(files.CopyIssue("invalid")))
        receipt = accept(client, select(client, iid, sid))
        failed = finish(ctx, iid)
    assert failed["state"] == "failed" and failed["message"] and failed["can_retry"]
    assert not list(target.iterdir()) and src.read_bytes() == sample
    assert client.post(BASE+"/"+receipt["job_id"]+"/retry").is_success
    assert finish(ctx, iid)["state"] == "ready"


def enable_grant(ctx, enabled=True):
    ctx.plugins.update_plugin("owned_http_export", enabled=enabled, config={
        "library": "from", "allow_export": True, "export_prefix": "https://store.invalid/exports/",
    })


def test_playable_link_is_not_permission_and_authorized_copy_is_independent(api, tmp_path, sample, monkeypatch):
    import io
    import http.client
    c, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample, link=True)
    calls = []
    class LocalResponse(io.BytesIO):
        status = 200
        def getheader(self, name, default=None):
            return {"Content-Length":str(len(sample)), "Content-Type":"video/mp4"}.get(name, default)
    class Origin:
        def __init__(self, host, port, timeout):
            assert host == "store.invalid"
        def request(self, method, path, headers):
            assert method == "GET" and path.startswith("/exports/study.mp4")
            calls.append("request")
        def getresponse(self):
            return LocalResponse(sample)
        def close(self):
            pass
    monkeypatch.setattr(http.client, "HTTPSConnection", Origin)
    assert not info(c, iid)["sources"][0]["can_save"]
    assert not c.get(BASE+"/candidates").json()["items"]
    assert c.get(f"/api/v1/media/play/{sid}", follow_redirects=False).status_code == 302
    assert not info(c, iid)["jobs"] and not calls
    enable_grant(ctx)
    req = select(c, iid, sid)
    assert not calls
    assert "store.invalid" not in json.dumps(info(c, iid))
    assert "store.invalid" not in c.get("/api/v1/catalog/items/DEMO-284").text
    enable_grant(ctx, False)
    assert c.post(BASE, json=req).status_code == 409
    assert not calls and not list(target.iterdir())
    enable_grant(ctx)
    accept(c, req)
    job = finish(ctx, iid)
    assert job["state"] == "ready" and len(calls)==1
    new = job["local_source_id"]
    assert not info(c, iid)["sources"][0]["same_cut_ids"]
    enable_grant(ctx, False)
    src.parent.rename(tmp_path/"offline")
    assert c.get(f"/api/v1/media/play/{new}").content == sample
    assert len(calls)==1 and len(list(target.rglob("*.mp4")))==1
    assert c.get(f"/api/v1/media/play/{sid}", follow_redirects=False).status_code == 409
    assert info(c, iid)["jobs"][0]["state"] == "ready"


@pytest.mark.parametrize("fault", ["invalid", "short", "redirect", "denied", "rate", "change", "disable"])
def test_provider_never_accepts_an_error_page_stale_grant_or_incomplete_file(api, tmp_path, sample, monkeypatch, fault):
    import io
    import http.client
    c, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample, link=True)
    enable_grant(ctx)
    contents = b"<html>not a movie</html>" if fault == "invalid" else sample
    class Response(io.BytesIO):
        status = {"denied": 403, "rate": 429, "redirect": 302}.get(fault, 200)
        def getheader(self, name, default=None):
            size = len(contents) + (90 if fault == "short" else 0)
            return {"Content-Length": str(size), "Content-Type": "video/mp4"}.get(name, default)
    events = []
    class Origin:
        def __init__(self, *a, **kw):
            events.append(True)
        def request(self, method, path, headers):
            if fault == "change":
                src.write_text("https://store.invalid/exports/new.mp4", encoding="utf-8")
            if fault == "disable":
                enable_grant(ctx, False)
        def getresponse(self):
            return Response(contents)
        def close(self):
            pass
    monkeypatch.setattr(http.client, "HTTPSConnection", Origin)
    accept(c, select(c, iid, sid))
    job = finish(ctx, iid)
    assert job["state"] == "failed" and "store.invalid" not in json.dumps(job)
    assert len(events) == 1
    assert not list(target.iterdir()) and len(info(c, iid)["sources"]) == 1
    if fault == "disable":
        assert not job["can_retry"]
        assert c.post(BASE+"/"+job["job_id"]+"/retry").status_code == 409


def test_replacement_or_deletion_of_local_movie_invalidates_only_its_proof(api, tmp_path, sample):
    c, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    accept(c, select(c, iid, sid))
    assert finish(ctx, iid)["state"] == "ready"
    saved, = target.rglob("*.mp4")
    saved.write_bytes(b"!" * len(sample))
    ctx.local_provider.scan_library("to", target)
    snapshot = info(c, iid)
    assert snapshot["jobs"][0]["state"] == "missing"
    assert not snapshot["sources"][1]["available"] and not snapshot["sources"][0]["same_cut_ids"]
    assert src.read_bytes() == sample
    saved.write_bytes(sample)
    ctx.local_provider.scan_library("to", target)
    assert info(c, iid)["jobs"][0]["state"] == "ready"
    saved.unlink()
    ctx.local_provider.scan_library("to", target)
    assert info(c, iid)["jobs"][0]["state"] == "missing"


def test_changed_mounted_clip_same_length_cannot_reuse_old_time(api, tmp_path, sample):
    c, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    old = select(c, iid, sid)
    previous = src.stat()
    os.utime(src, ns=(previous.st_atime_ns, previous.st_mtime_ns + 10_000_000))
    accept(c, old)
    job = finish(ctx, iid)
    assert job["state"] == "failed" and "变化" in job["message"]
    assert not list(target.iterdir())
    assert not info(c, iid)["sources"][0]["same_cut_ids"]


def test_reused_library_key_requires_fresh_target_grant(api, tmp_path, sample):
    c, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    old = select(c, iid, sid)
    another = tmp_path / "elsewhere"
    another.mkdir()
    assert c.post("/api/v1/libraries", json={
        "library_key": "to", "name": "relocated", "provider": "local", "root_path": str(another),
        "read_only": False, "config": {"accept_local_copies": True}, "is_cloud_mount": False,
    }).is_success
    assert not info(c, iid)["targets"]
    assert c.post(BASE, json=old).status_code == 409
    assert not list(target.iterdir()) and not list(another.iterdir())


def test_incremental_removal_never_reports_old_copy_as_complete(api, tmp_path, sample):
    c, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    old = select(c, iid, sid)
    accept(c, old)
    assert finish(ctx, iid)["state"] == "ready"
    assert not c.get(BASE + "/candidates").json()["items"]
    first = ctx.local_provider.scan_library("to", target)
    saved, = target.rglob("*.mp4")
    saved.unlink()
    delta = ctx.local_provider.scan_library("to", target, prev_dir_mtimes=first["dir_mtimes"])
    assert delta["marked_offline"] == 1
    state = info(c, iid)
    assert state["jobs"][0]["state"] == "missing" and not state["sources"][0]["can_save"]
    assert c.post(BASE, json=old).status_code == 409
    assert src.read_bytes() == sample and not list(target.rglob("*.mp4"))


def test_full_play_url_is_not_saved_as_a_plugin_setting(api):
    client, ctx = api
    url = "/api/v1/plugins/owned_http_export"
    good = {"library": "source", "export_prefix": "https://store.invalid/exports/", "allow_export": False}
    assert client.put(url, json={"config": good}).is_success
    for bad in ["https://store.invalid/exports/?example=private", "https://name@store.invalid/path/",
                "https://store.invalid/a/#private", "https://store.invalid/no-slash",
                "https://store.invalid/dir/%2e%2e/"]:
        resp = client.put(url, json={"enabled": True, "config": {"export_prefix": bad}})
        assert resp.status_code == 422 and bad not in resp.text
    with ctx.db.user_db() as user:
        row = user.execute("SELECT enabled,config_json FROM plugin_registry WHERE plugin_id='owned_http_export'").fetchone()
    assert not row["enabled"] and json.loads(row["config_json"]) == good


def test_completed_groups_cloud_arrival_and_independent_saved_copy(api, tmp_path, sample, monkeypatch):
    from test_download_center import BASE as CENTER, LEFT, attach, connect, now, put
    from test_source_clues import viewer

    client, ctx = api
    url = CENTER + "/completed"
    assert client.get(url).json() == {"items": [], "total": 0}
    receiver = attach(ctx)
    connect(client)
    job = put(ctx, ck="ARC-284")
    assert now(ctx, job)["state"] == "submitted"
    assert client.get(url).json()["total"] == 0
    receiver.query = {"state": "downloaded"}
    assert now(ctx, job)["state"] == "downloaded"
    pending = client.get(url)
    assert pending.json() == {"items": [], "total": 0}
    assert client.get(CENTER).json()["items"][0]["match_state"] == "mapping"
    assert "no-store" in pending.headers["cache-control"]
    file, _, iid, sid = prepare(api, tmp_path, sample, name="ARC-284-C")
    mapping = CENTER + "/providers/" + LEFT + "/inboxes"
    options = client.get(mapping).json()
    payload = dict(revision=options["revision"], key="default", library_id=options["libraries"][0]["id"])
    assert client.post(mapping, json=payload).is_success
    assert now(ctx, job)["state"] == "completed"
    result = client.get(url).json()["items"][0]
    assert result["cloud"][0]["matched_source_id"] == sid
    assert not result["local"]
    accept(client, select(client, iid, sid))
    copied = finish(ctx, iid)
    assert copied["state"] == "ready" and file.read_bytes() == sample
    result = client.get(url)
    assert result.json()["total"] == 1
    group = result.json()["items"][0]
    assert group["cloud"][0]["matched_item_id"] == group["local"][0]["item_id"] == iid
    assert group["local"][0]["local_source_id"] != sid
    assert "magnet:" not in result.text and str(tmp_path.name) not in result.text
    assert client.get(url + "?offset=1").json() == {"items": [], "total": 1}
    other = client.get(url, headers=viewer(client))
    assert other.status_code == 403 or other.json() == {"items": [], "total": 0}
    monkeypatch.setattr(ctx.smart_groups, "get_hidden_item_ids", lambda **kw: {iid})
    assert client.get(url).json() == {"items": [], "total": 0}
    assert len([k for k, _ in receiver.calls if k == "submit"]) == 1


def test_space_only_for_approved_target_accounts_for_current_queue(api, tmp_path, sample, monkeypatch):
    from types import SimpleNamespace
    from test_source_clues import viewer

    c, ctx = api
    _, root, iid, sid = prepare(api, tmp_path, sample)
    request = select(c, iid, sid)
    monkeypatch.setattr(ctx.local_copies, "_wake", lambda: None)
    seen = []

    def capacity(path):
        assert path == root.resolve()
        seen.append(path)
        return SimpleNamespace(free=files.HEADROOM + len(sample) + 42)

    monkeypatch.setattr(files.shutil, "disk_usage", capacity)
    uri = BASE + "/space"
    body = {"target_library_key": "to"}
    assert c.post(uri, json=body, headers=viewer(c)).status_code == 403
    for unknown in ("from", "../mounted", "absent"):
        assert c.post(uri, json={"target_library_key": unknown}).status_code == 409
    assert c.post(uri, json=dict(body, root_path="anything")).status_code == 422
    assert not seen
    assert c.post(uri, json=body).json() == {"available_bytes": len(sample) + 42}
    first = accept(c, request)
    assert c.post(uri, json=body).json() == {"available_bytes": 42}
    assert c.post(BASE + "/" + first["job_id"] + "/cancel?generation=1", json={"confirm": True}).is_success
    assert c.post(uri, json=body).json() == {"available_bytes": len(sample) + 42}
    assert len(seen) == 3 and not any(root.iterdir())


def test_fresh_receive_detects_change_without_full_readback(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    src, target, iid, sid = prepare(api, tmp_path, sample)
    receive = files.receive
    def tamper(stage, *args, **kwargs):
        record = receive(stage, *args, **kwargs)
        path = stage / record["name"]
        with path.open("r+b") as out:
            out.write(b"changed")
        return record
    monkeypatch.setattr(files, "receive", tamper)
    accept(client, select(client, iid, sid))
    assert finish(ctx, iid)["state"] == "failed"
    assert not list(target.rglob("*.mp4")) and src.read_bytes() == sample
