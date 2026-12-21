"""A writable application directory says nothing about the recovery directory."""
import errno
import json
import time
from types import SimpleNamespace

import pytest

from deploy.upgrade import runtime
from deploy.upgrade.recovery import fingerprint
from deploy.upgrade.supervisor import Deferred, RestoreSpace, recovery_wait
from test_upgrade_installation import fill, installation as installation, standby_trial as standby_trial
from test_upgrade_supervisor import update as update


@pytest.mark.parametrize("stage", ["before", "late"])
@pytest.mark.parametrize("error", [errno.EACCES, errno.EROFS, errno.ENOSPC])
def test_unwritable_recovery_does_not_drain_or_erase(installation, monkeypatch, stage, error):
    app, old, new = installation
    rt = app.runtime
    fill(rt.live)
    keep = rt.slots / "existing"
    keep.mkdir()
    (keep / "note").write_text("preserve")
    before = fingerprint(rt.live)
    runtime._probe_recovery(rt.slots)
    monkeypatch.setattr(rt, "_stop_idle", lambda: pytest.fail("interrupted old service"))

    def blocked(*args, **kwargs):
        raise OSError(error, "blocked")

    monkeypatch.setattr(runtime.tempfile, "TemporaryFile" if stage == "late" else "mkdtemp", blocked)
    with pytest.raises(Deferred) as result:
        if stage == "before":
            rt.rehearse("7" * 32, new)
        else:
            rt.fence("7" * 32)
    reason = result.value.reason
    assert reason["recovery_write"] and reason["until"] > time.time()
    shown = app.controls._job(dict(id="7" * 32, target=new, start=0, stop=0, state="waiting",
                                   reason=json.dumps(reason), revision=1))
    assert "恢复目录" in shown["message"] and shown["can_cancel"]
    assert rt.current() == old and fingerprint(rt.live) == before
    assert list(rt.slots.iterdir()) == [keep] and (keep / "note").read_text() == "preserve"


def test_refusal_after_rehearsal_is_a_cancellable_wait(update, monkeypatch):
    reopen, rt, target = update
    job = reopen().request("local", 1, target)

    def hold(uid):
        assert uid == job["id"]
        raise Deferred("recovery_write", seconds=60)

    monkeypatch.setattr(rt, "fence", hold)
    reopen().tick()
    state = reopen().status()
    assert state["state"] == "waiting" and json.loads(state["reason"])["recovery_write"]
    reopen().tick()
    assert state == reopen().status() and rt.events == ["rehearse"]
    reopen().cancel("local", 1, state["id"], revision=state["revision"])
    assert reopen().status()["state"] == "cancelled"


@pytest.mark.parametrize("case", ["ok", "altered", "reappeared", "missing", "after_move", "denied"])
def test_only_the_exact_unfinished_rename_is_resumable(standby_trial, monkeypatch, case):
    rt, slot, old, new = standby_trial
    original, rejected = slot / "original", slot / "rejected"
    real = runtime._swap

    def interrupt(source, dest):
        if source != original:
            return real(source, dest)
        if case == "after_move":
            real(source, dest)
        if case == "denied":
            raise PermissionError(errno.EACCES, "denied")
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(rt, "_check_port", lambda: None)
    with monkeypatch.context() as patch:
        patch.setattr(runtime, "_swap", interrupt)
        with pytest.raises({"after_move": ValueError, "denied": PermissionError}.get(case, RestoreSpace)):
            rt.discard_candidate(slot.name)
    assert (rejected / "assets/user.txt").read_text() == "only in candidate"
    if case == "after_move":
        assert not original.exists() and (rt.live / "assets/user.txt").read_text() == "untouched"
        return
    assert not rt.live.exists() and original.is_dir()
    rt.check_restore_port(slot.name, old, new)
    monkeypatch.setattr(runtime.shutil, "disk_usage", lambda p: SimpleNamespace(free=0))
    assert not rt.restore_space_ready(slot.name)
    monkeypatch.setattr(runtime.shutil, "disk_usage", lambda p: SimpleNamespace(free=rt.conf["reserve"]))
    if case == "reappeared":
        rt.live.mkdir()
    elif case == "missing":
        rejected.rename(slot / "other")
    if case in {"missing", "reappeared"}:
        with pytest.raises(ValueError):
            rt.restore_space_ready(slot.name)
        assert original.is_dir()
    elif case == "altered":
        (original / "assets/user.txt").write_text("changed")
        with pytest.raises(ValueError, match="recovery changed"):
            rt.discard_candidate(slot.name)
        assert original.is_dir() and rejected.is_dir() and not rt.live.exists()
    elif case == "ok":
        assert rt.restore_space_ready(slot.name)
        rt.discard_candidate(slot.name)
        assert (rt.live / "assets/user.txt").read_text() == "untouched"


def test_restore_wait_survives_restart_and_does_not_prepare_again(update, monkeypatch):
    reopen, rt, target = update
    uid = reopen().request("local", 1, target)["id"]
    rt.failure = "trial"
    attempts = []
    ready = False

    def discard(job):
        attempts.append(job)
        if len(attempts) == 1:
            raise RestoreSpace()

    def check(job, previous, candidate):
        assert (job, previous, candidate) == (uid, rt.version, target)

    monkeypatch.setattr(rt, "discard_candidate", discard)
    monkeypatch.setattr(rt, "check_restore_port", check, raising=False)
    monkeypatch.setattr(rt, "restore_space_ready", lambda job: ready, raising=False)
    reopen().tick()
    waiting = reopen().status()
    assert recovery_wait(waiting) == "recovery_space"
    reopen().tick()
    assert reopen().status() == waiting
    monkeypatch.setattr(time, "time", lambda: json.loads(waiting["reason"])["until"] + 1)
    reopen().tick()
    assert reopen().status() == waiting and attempts == [uid]
    ready = True
    reopen().tick()
    restored = reopen().status()
    assert restored["state"] == "restored" and restored["id"] == uid
    assert json.loads(restored["reason"]) == {"recovery_space": 1}
    assert attempts == [uid, uid] and rt.events.count("trial") == rt.events.count("serve") == 1
