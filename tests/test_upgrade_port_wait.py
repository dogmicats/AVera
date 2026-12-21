"""The installer can wait for its address, never take ownership of another listener."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import errno
import json
import socket
from types import SimpleNamespace

import pytest

from deploy.upgrade import admission
from deploy.upgrade.locks import exclusive
from deploy.upgrade.supervisor import PortInUse, recovery_wait
from deploy.windows import managed
from test_upgrade_installation import installation as installation, standby_trial as standby_trial
from test_upgrade_supervisor import update as update


def test_wait_neither_retries_update_nor_rewrites_journal(update, monkeypatch):
    reopen, runtime, target = update
    runtime.failure = "trial"
    busy = True

    def check(job, previous, candidate):
        assert (job, previous, candidate) == (uid, runtime.version, target)
        if busy:
            raise PortInUse()

    def discard(job):
        check(job, runtime.version, target)
        runtime.step("isolate")

    monkeypatch.setattr(runtime, "check_restore_port", check, raising=False)
    monkeypatch.setattr(runtime, "discard_candidate", discard)
    uid = reopen().request("local", 1, target)["id"]
    reopen().tick()
    first = reopen().status()
    assert recovery_wait(first) == "port"
    reopen().tick()
    assert reopen().status() == first and "isolate" not in runtime.events
    busy = False
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: reopen().tick(), range(4)))
    last = reopen().status()
    assert last["id"] == uid and last["state"] == "restored"
    assert json.loads(last["reason"]) == {"port": 1}
    assert runtime.events.count("trial") == runtime.events.count("isolate") == runtime.events.count("serve") == 1


@pytest.mark.parametrize("failure", [PermissionError(errno.EACCES, "denied"), OSError(errno.EIO, "disk")])
def test_other_operating_system_errors_do_not_authorize_retry(update, monkeypatch, failure):
    reopen, runtime, target = update
    runtime.failure = "trial"

    def discard(job):
        raise failure

    monkeypatch.setattr(runtime, "discard_candidate", discard)
    reopen().request("local", 1, target)
    reopen().tick()
    failed = reopen().status()
    assert failed["state"] == "rescue"
    reopen().tick()
    assert reopen().status() == failed and "serve" not in runtime.events


def test_probe_is_local_and_requires_the_original_unopened_trial(standby_trial):
    rt, slot, old, new = standby_trial
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen(1)
        other.setblocking(False)
        rt.conf["host"], rt.conf["port"] = other.getsockname()
        with pytest.raises(PortInUse):
            rt.discard_candidate(slot.name)
        with pytest.raises(PortInUse):
            rt.check_restore_port(slot.name, old, new)
        with pytest.raises(BlockingIOError):
            other.accept()
        with pytest.raises(ValueError):
            rt.check_restore_port(slot.name, old, old)
        with exclusive(rt.root, writer=True), pytest.raises(RuntimeError):
            rt.check_restore_port(slot.name, old, new)
    rt.check_restore_port(slot.name, old, new)
    admission.release(rt.root, rt.internal, rt._pending(slot.name)["active"])
    with pytest.raises(ValueError):
        rt.check_restore_port(slot.name, old, new)
    assert (slot / "original/assets/user.txt").read_text() == "untouched"
    assert (rt.live / "assets/user.txt").read_text() == "only in candidate"


def test_tray_does_not_offer_a_foreign_listener_after_restart(monkeypatch):
    job = dict(state="restoring", reason='{"port": 1}')
    messages = []
    rt = SimpleNamespace(running=None, child=None)
    app = SimpleNamespace(serving=nullcontext, engine=SimpleNamespace(status=lambda: job), runtime=rt)
    monkeypatch.setattr(managed.time, "sleep", lambda seconds: None)
    assert managed.supervise(app, lambda: "stop", messages.append, interval=0) == 0
    assert messages == ["AVERA_PORT_WAIT"]
