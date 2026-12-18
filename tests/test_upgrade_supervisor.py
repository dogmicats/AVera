"""Isolated installer tests. A simulated runtime is not a verified production installer."""
import hashlib
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from deploy.upgrade.supervisor import Release, Supervisor
from deploy.upgrade.snapshot import capture_pair, verify_pair, DATABASES


class Engine:
    def __init__(self, path):
        self.path = path
        self.version = "a" * 64
        self.allowed = True
        self.busy = {}
        self.events = []
        self.crash = None
        self.failure = None

    def authorized(self, owner, target):
        return owner == 1 and self.allowed

    def current(self):
        return self.version

    def activity(self):
        return dict.fromkeys(("transfer", "generation", "receipt", "playback", "maintenance", "unknown"), 0) | self.busy

    def step(self, name):
        self.events.append(name)
        if name == self.failure:
            raise ValueError("simulated")
        if name == self.crash:
            raise SystemExit("power cut")

    def rehearse(self, job, target):
        self.step("rehearse")

    def fence(self, job):
        self.step("fence")

    def snapshot(self, job, current):
        self.step("backup")
        capture_pair(self.path / "db", self.path / job)

    def trial(self, job, target):
        verify_pair(self.path / job)
        self.step("trial")

    def validate(self, job, version):
        self.step("check-old" if version == self.version else "check-new")

    def discard_candidate(self, job):
        self.step("isolate")

    def serve(self, job, version):
        self.version = version
        self.step("serve")


@pytest.fixture
def update(tmp_path):
    path = tmp_path.resolve()
    (path / "db").mkdir()
    for name in DATABASES:
        with closing(sqlite3.connect(path / "db" / name)) as db:
            db.execute("CREATE TABLE edits(v TEXT)")
    engine = Engine(path)
    key = Ed25519PrivateKey.generate()
    file = path / "release"
    file.write_bytes(b"candidate")
    target = hashlib.sha256(file.read_bytes()).hexdigest()
    record = json.dumps({"product": "AVera", "target": target, "from": [engine.version],
                         "arch": "test", "expires": int(time.time()) + 300}).encode()
    release = Release(file, record, key.sign(record))
    def reopen():
        return Supervisor(path, "local", key.public_key(), "test", {target: release}, engine)
    return reopen, engine, target


def test_account_instance_and_concurrent_requests(update):
    reopen, engine, target = update
    installer = reopen()
    for instance, who in (("local", 2), ("other", 1)):
        with pytest.raises(PermissionError):
            installer.request(instance, who, target)
    with ThreadPoolExecutor(5) as pool:
        ids = list(pool.map(lambda _: reopen().request("local", 1, target)["id"], range(10)))
    assert len(set(ids)) == 1
    engine.busy["receipt"] = 1
    installer.tick()
    assert reopen().status()["state"] == "waiting" and not engine.events
    engine.busy.clear()
    with closing(sqlite3.connect(engine.path / "db/user.db")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("INSERT INTO edits VALUES ('late')")
        db.commit()
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda _: reopen().tick(), range(3)))
    assert reopen().status()["state"] == "complete"
    assert engine.events.count("serve") == engine.events.count("trial") == 1
    with closing(sqlite3.connect(engine.path / ids[0] / "user.db")) as db:
        assert db.execute("SELECT * FROM edits").fetchall() == [("late",)]
    (engine.path / ids[0] / "catalog.db").write_bytes(b"bad")
    with pytest.raises(ValueError):
        verify_pair(engine.path / ids[0])


@pytest.mark.parametrize("point", ["fence", "backup", "trial", "check-new", "serve"])
def test_independent_restart(update, point):
    reopen, engine, target = update
    first = reopen()
    first.request("local", 1, target)
    engine.crash = point
    with pytest.raises(SystemExit):
        first.tick()
    engine.crash = None
    reopen().tick()
    if point == "serve":
        assert reopen().status()["state"] == "complete" and engine.version == target
        assert "isolate" not in engine.events
    else:
        assert engine.version == "a" * 64 and reopen().status()["state"] == "restored"
    assert engine.events.count("trial") <= 1


@pytest.mark.parametrize("point", ["trial", "check-new", "serve", "rehearse"])
def test_no_retry_loop(update, point):
    reopen, engine, target = update
    first = reopen()
    first.request("local", 1, target)
    engine.failure = point
    first.tick()
    state = {"serve": "rescue", "rehearse": "failed"}.get(point, "restored")
    assert reopen().status()["state"] == state
    prev = list(engine.events)
    reopen().tick()
    assert prev == engine.events


def test_window_revoke_and_tamper(update):
    reopen, engine, target = update
    s = reopen()
    start = int(time.time()) + 1000
    job = s.request("local", 1, target, start=start, stop=start + 600)
    s.tick()
    assert not engine.events
    s.cancel("local", 1, job["id"])
    s.request("local", 1, target)
    engine.allowed = False
    s.tick()
    assert s.status()["state"] == "failed"
    engine.allowed = True
    s.request("local", 1, target)
    (engine.path / "release").write_bytes(b"bad")
    s.tick()
    assert s.status()["state"] == "failed" and not engine.events


def test_cancel_while_rehearsing(update):
    reopen, engine, target = update
    s = reopen()
    job = s.request("local", 1, target)
    started = threading.Event()
    finish = threading.Event()
    def wait(*_):
        started.set()
        assert finish.wait(5)
    engine.rehearse = wait
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(s.tick)
        assert started.wait(5)
        reopen().cancel("local", 1, job["id"])
        finish.set()
        task.result()
    assert s.status()["state"] == "cancelled" and not engine.events
