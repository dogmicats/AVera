"""Tests use an owned local stream with no remote service or mount reads."""
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
import hashlib

import pytest

from server.ingest import copy_files, mounted_exports
from server.ingest.copy_files import CopyIssue
from test_subscription_inventory import api
from test_local_copies import BASE, prepare, info, select, sample, accept, finish

PID = "mounted-test"
PAIR = {"mounted_export": {"plugin_id": PID, "owner": 1}}


def register(ctx, call, *, version="1.0.0"):
    ctx.plugins._host_api(PID, {}, version=version).register_mounted_export("from", call, owner=1)
    ctx.plugins._loaded_modules[PID] = ModuleType('fixture_stream')


@pytest.mark.parametrize("outcome", ["success", "wait", "lost", "changed", "reload", "pause", "wrong_hash"])
def test_single_paired_copy(api, tmp_path, sample, monkeypatch, outcome):
    c, ctx = api
    src, dest, iid, sid = prepare(api, tmp_path, sample)
    sent = []
    revision = src.stat().st_mtime_ns

    @contextmanager
    def call(**body):
        sent.append(body["job_id"])
        assert body["relative_path"] == src.name and body["owner"] == 1
        assert body["revision"] == str(revision) and body["size_bytes"] == len(sample)
        body["check"]()
        body["progress"](10, len(sample))
        if outcome == "lost":
            raise ConnectionError("do not send again")
        if outcome == "wait":
            raise CopyIssue("export_wait")
        if outcome == "pause" and len(sent) == 1:
            ctx.local_copies.pause(1, body["job_id"])
        if outcome == "reload":
            ctx.plugins._detach(PID)
        yield {"size_bytes": len(sample), "chunks": iter([sample]), "suffix": ".mp4",
               "sha256": hashlib.sha256(sample).hexdigest() if outcome != "wrong_hash" else "a" * 64,
               "revision": "99" if outcome == "changed" else str(revision)}

    def forbidden(*args, **kwargs):
        raise AssertionError("unexpected mounted transfer")

    register(ctx, call)
    assert c.put("/api/v1/libraries/from", json={"config": PAIR}).status_code == 200
    payload = select(c, iid, sid)
    src.parent.rename(tmp_path / "disconnected")
    assert not sent
    monkeypatch.setattr(copy_files, "mounted_file", forbidden)
    monkeypatch.setattr(copy_files, "copy_companions", forbidden)
    job = accept(c, payload)
    assert accept(c, payload)["job_id"] == job["job_id"]
    out = finish(ctx, iid)
    assert sent == [job["job_id"]]
    if outcome == "pause":
        assert out["state"] == "paused" and out["verify_only"]
        assert c.post(f"{BASE}/{job['job_id']}/retry").is_success
        out = finish(ctx, iid)
        assert sent == [job["job_id"]] * 2
    if outcome not in {"success", "pause"}:
        expected = {"lost": "export_review", "wait": "export_wait", "changed": "changed",
                    "wrong_hash": "incomplete", "reload": "export_unavailable"}
        assert out["state"] == "failed" and out["failure"] == expected[outcome], out
        assert not list(dest.rglob("*.mp4"))
        assert not out["can_discard"] and c.post(f"{BASE}/{job['job_id']}/discard").status_code == 409
        return
    assert out["state"] == "ready", out
    assert out["timing"]["elapsed_ms"] > 0 and "observed_bytes" not in out["timing"]
    assert out["timing"] == info(c, iid)["jobs"][0]["timing"]
    movies = list(dest.rglob("*.mp4"))
    assert len(movies) == 1 and movies[0].read_bytes() == sample and not list(dest.rglob("*.srt"))
    assert len(info(c, iid)["sources"]) == 2


def test_explicit_pairing_and_no_wrong_owner_or_missing_service_fallback(api, tmp_path, sample):
    c, ctx = api
    src, _, iid, sid = prepare(api, tmp_path, sample)
    old = select(c, iid, sid)
    assert c.put("/api/v1/libraries/from", json={"config": PAIR}).status_code == 409
    assert c.put("/api/v1/libraries/from", json={"config": {"mounted_export": {"plugin_id": PID, "owner": 2}}}).status_code == 403
    register(ctx, lambda **kw: pytest.fail("browsing or stale submission"))
    assert c.put("/api/v1/libraries/from", json={"config": PAIR}).is_success
    assert not ctx.local_copies.list(2, iid, admin=True)["sources"][0]["can_save"]
    paired = select(c, iid, sid)
    assert c.post(BASE, json=old).status_code == 409
    ctx.plugins._detach(PID)
    for version in (None, "1.1.0"):
        if version:
            register(ctx, lambda **kw: pytest.fail("stale version"), version=version)
        assert not info(c, iid)["sources"][0]["can_save"]
        assert c.post(BASE, json=paired).status_code == 409
        assert c.get(BASE + "/candidates", params={"q": ""}).json()["items"] == []
    assert not info(c, iid)["jobs"]


def test_relative_paths_are_not_resolved_on_the_mount():
    root = str(Path.cwd() / "drive")
    src = dict(provider="local", file_size=200, is_strm=0, media_info_json='{"mount_stamp_ns": "1"}',
               library_key="lib", id=1, canonical_key="sample")
    for filename in ("../outside.mp4", "path/../foreign.mp4", "file.mp4:other.mp4", "bad.exe", "x\n.mp4"):
        with pytest.raises(CopyIssue):
            mounted_exports.request_fields(dict(src, file_path=str(Path(root) / filename)), {"root_path": root})


def test_paired_handoff_survives_expiry_and_cannot_be_redirected(api, tmp_path, sample, monkeypatch):
    c, ctx = api
    _, dest, iid, sid = prepare(api, tmp_path, sample)
    requests = []

    @contextmanager
    def obtain(**body):
        requests.append(body["job_id"])
        yield dict(size_bytes=len(sample), chunks=iter([sample]), suffix=".mp4",
                   sha256=hashlib.sha256(sample).hexdigest(), revision=body["revision"])

    # A storage failure after verification leaves only a staged file. Old
    # scratch can expire, but a new remote request must never replace this one.
    register(ctx, obtain)
    assert c.put("/api/v1/libraries/from", json={"config": PAIR}).is_success
    source = select(c, iid, sid)
    rename = Path.rename

    def prevent_publish(path, target):
        if path.parent == dest and path.name.startswith(".avera-incoming-"):
            raise OSError("fixture disk offline")
        return rename(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", prevent_publish)
        job = accept(c, source)
        assert finish(ctx, iid)["state"] == "failed"
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE local_copy_jobs SET updated_at='2000-01-01' WHERE job_id=?", (job["job_id"],))
    assert ctx.local_copies.maintain() == 1
    assert not list(dest.iterdir())
    held = finish(ctx, iid)
    assert not held["can_discard"] and held["verify_only"]
    other = tmp_path / "alternative"
    other.mkdir()
    assert c.post("/api/v1/libraries", json={
        "name": "Alternative", "library_key": "other", "provider": "local", "root_path": str(other),
        "read_only": False, "config": {"accept_local_copies": True},
    }).is_success
    current = next(s for s in info(c, iid)["sources"] if s["source_id"] == sid)
    assert "other" in current["target_keys"]
    for target in ("other", "to"):
        assert c.post(BASE, json=dict(source, target_library_key=target, choice=current["choice"])).status_code == 409
    assert c.put("/api/v1/libraries/from", json={"config": {"mounted_export": None}}).is_success
    current = next(s for s in info(c, iid)["sources"] if s["source_id"] == sid)
    assert c.post(BASE, json=dict(source, choice=current["choice"])).status_code == 409
    assert c.post(f"{BASE}/{job['job_id']}/retry").status_code == 409
    assert requests == [job["job_id"]]
    assert len(info(c, iid)["jobs"]) == 1


def test_staged_handoff_and_invalid_hardlink(api, tmp_path, sample):
    c, ctx = api
    src, dest, iid, sid = prepare(api, tmp_path, sample)
    staged = tmp_path / "handoff.mp4"
    staged.write_bytes(sample)
    revision = str(src.stat().st_mtime_ns)

    @contextmanager
    def call(**body):
        yield {"staged_path": staged, "size_bytes": len(sample), "suffix": ".mp4", "revision": revision}

    register(ctx, call)
    assert c.put("/api/v1/libraries/from", json={"config": PAIR}).is_success
    accept(c, select(c, iid, sid))
    assert finish(ctx, iid)["state"] == "ready"
    assert not staged.exists() and next(dest.rglob("*.mp4")).read_bytes() == sample

    staged.write_bytes(sample)
    alias = tmp_path / "alias.mp4"
    try:
        import os
        os.link(staged, alias)
    except OSError:
        pytest.skip("hard links unavailable")
    stage = tmp_path / "stage"
    stage.mkdir()
    with pytest.raises(CopyIssue, match="changed"):
        copy_files.receive(stage, "movie", {"staged_path": staged, "size_bytes": len(sample),
                           "suffix": ".mp4"}, lambda: None, lambda *a: None, len(sample))
    assert staged.exists() and alias.exists()
