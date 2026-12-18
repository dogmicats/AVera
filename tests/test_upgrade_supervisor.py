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
    path = tmp_path.resolve() / "installer"
    (path / "db").mkdir(parents=True)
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


def test_nightly_request_survives_missed_window_and_busy_restart(update, monkeypatch):
    from deploy.upgrade.windows import NightWindow
    from datetime import datetime, timezone
    reopen, engine, target = update
    now = int(datetime(2024, 12, 10, 16, 30, tzinfo=timezone.utc).timestamp())
    monkeypatch.setattr(time, "time", lambda: now)
    nightly = NightWindow("Asia/Shanghai", 23 * 60, 2 * 60)
    first = reopen().request("local", 1, target, nightly=nightly)
    assert first["start"] == now - 5400 and first["stop"] == now + 5400
    engine.busy["playback"] = 1
    reopen().tick()
    assert not engine.events
    now += 3 * 86400 + 7200
    engine.busy.clear()
    reopen().tick()
    later = reopen().status()
    assert later["id"] == first["id"] and later["target"] == target
    assert later["start"] == first["start"] + 4 * 86400 and not engine.events
    assert json.loads(later["reason"]) == {"window": 1}
    now = later["start"]
    reopen().tick()
    assert reopen().status()["state"] == "complete" and engine.events.count("trial") == 1


def test_rebook_is_per_instance_and_revision(update):
    from deploy.upgrade.windows import NightWindow
    reopen, engine, target = update
    job = reopen().request("local", 1, target)
    control = reopen()
    night = NightWindow("Asia/Shanghai", 1, 60)
    for endpoint, owner in (("other", 1), ("local", 2)):
        with pytest.raises(PermissionError):
            control.reschedule(endpoint, owner, job["id"], job["revision"], night)
    changed = control.reschedule("local", 1, job["id"], job["revision"], night)
    assert changed["schedule"] and changed["revision"] > job["revision"]
    with pytest.raises(ValueError):
        control.reschedule("local", 1, job["id"], job["revision"], None)
    assert control.status() == changed
    immediate = control.reschedule("local", 1, job["id"], changed["revision"], None)
    assert immediate["id"] == job["id"] and immediate["stop"] == 0
    control.cancel("local", 1, job["id"])
    control.tick()
    assert not engine.events


def test_skip_missing_local_time_and_prefer_short_repeated_interval():
    from deploy.upgrade.windows import NightWindow
    from datetime import datetime
    def utc(value):
        return int(datetime.fromisoformat(value + "+00:00").timestamp())
    w = NightWindow("America/New_York", 150, 210)
    assert w.bounds(utc("2025-03-09T05:00")) == (utc("2025-03-10T06:30"), utc("2025-03-10T07:30"))
    w = NightWindow("America/New_York", 90, 150)
    assert w.bounds(utc("2025-11-02T04:00")) == (utc("2025-11-02T06:30"), utc("2025-11-02T07:30"))


def test_reschedule_wins_over_old_tick_and_keeps_target(update, monkeypatch):
    from deploy.upgrade.windows import NightWindow

    reopen, engine, target = update
    now = 1704103200  # 10:00 UTC
    monkeypatch.setattr(time, "time", lambda: now)
    s = reopen()
    old = s.request("local", 1, target)
    check = engine.activity

    def move():
        engine.activity = check
        reopen().reschedule("local", 1, old["id"], old["revision"], NightWindow("UTC", 660, 720))
        return check()

    engine.activity = move
    s.tick()
    assert s.status()["start"] == now + 3600 and not engine.events
    other = "c" * 64
    s.releases[other] = s.releases[target]
    with pytest.raises(ValueError, match="busy"):
        s.request("local", 1, other)
    assert reopen().status()["target"] == target
    now += 3600
    reopen().tick()
    assert engine.version == target and engine.events.count("serve") == 1


def test_missed_during_rehearsal_does_not_fence_or_update(update, monkeypatch):
    from deploy.upgrade.windows import NightWindow

    reopen, engine, target = update
    now = 1704103200
    monkeypatch.setattr(time, "time", lambda: now)
    s = reopen()
    initial = s.request("local", 1, target, nightly=NightWindow("UTC", 600, 601))

    def run_late(*_):
        nonlocal now
        now += 60

    engine.rehearse = run_late
    s.tick()
    reopen().tick()
    assert not engine.events and s.status()["start"] == initial["start"] + 86400
    assert s.status()["state"] == "waiting"
    with pytest.raises(ValueError, match="window"):
        s.reschedule("local", 1, initial["id"], s.status()["revision"], NightWindow("Invalid/Zone", 1, 60))
    assert s.status()["start"] == initial["start"] + 86400


@pytest.mark.parametrize("outcome,final", [
    ("gated", "restored"), ("live", "complete"), ("uncertain", "rescue"), ("unreadable", "rescue"),
])
def test_lost_handover_response_after_commit(update, outcome, final):
    reopen, engine, target = update
    first = reopen()
    old = engine.current()
    job = first.request("local", 1, target)["id"]
    original = engine.serve
    attempts = []

    def interrupt(uid, version):
        assert uid == job
        attempts.append(version)
        if version == target:
            if outcome != "gated":
                original(uid, version)
            raise ConnectionError("handover response lost")
        assert version == old and outcome == "gated"
        original(uid, version)

    def prove(uid, previous, version):
        assert (uid, previous, version) == (job, old, target)
        if outcome == "unreadable":
            raise ValueError("offline")
        return outcome == "gated"

    engine.serve = interrupt
    engine.admitted = lambda uid, version: uid == job and version == target and outcome == "live"
    engine.unadmitted = prove
    first.tick()
    assert reopen().status()["state"] == final
    reopen().tick()
    assert engine.events.count("isolate") == (1 if outcome == "gated" else 0)
    assert attempts == ([target, old] if outcome == "gated" else [target])
    assert reopen().status()["state"] == final
