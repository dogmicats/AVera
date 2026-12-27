"""Signed releases, real SQLite recovery and process admission. No network or media dependencies."""
from contextlib import closing
import hashlib
import json
import sqlite3
import time
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from deploy.upgrade.installer import Installation, architecture, initialize
from deploy.upgrade.locks import exclusive, writer_active
from deploy.upgrade.packages import atomic, inspect_bundle, read_release
from deploy.upgrade.recovery import clone_live, fingerprint, seal, verify
from deploy.upgrade.snapshot import DATABASES


def package(repo, key, version, *, source=(), expires=None, extra=None, arch=None):
    content = {"server/app.py": b"# controlled fixture", "server/upgrade_wire.py": b"# synthetic",
               "apps/web/dist/assets/avera-app.js": b"void 0", "apps/web/dist/assets/avera-app.css": b"body{}",
               "apps/web/dist/index.html": b"<main></main>", "VERSION": version.encode()}
    path = repo / "draft.zip"
    with zipfile.ZipFile(path, "x") as archive:
        for filename, data in {**content, **(extra or {})}.items():
            archive.writestr(filename, data)
    # On Windows ZipFile normalizes backslashes while constructing a member.
    # Use the actual serialized bytes to exercise a foreign archive instead.
    for name in extra or ():
        if "\\" in name:
            path.write_bytes(path.read_bytes().replace(name.replace("\\", "/").encode(), name.encode()))
            assert name.encode() in path.read_bytes()
    target = hashlib.sha256(path.read_bytes()).hexdigest()
    path.rename(repo / (target + ".zip"))
    document = json.dumps({"product": "AVera", "arch": arch or architecture(), "target": target,
                           "expires": expires or int(time.time()) + 3600, "version": version, "notes": "",
                           "format": "avera-app-v1", "from": list(source), "schema": {"catalog": 2, "user": 2}}).encode()
    atomic(repo / (target + ".json"), document)
    atomic(repo / (target + ".sig"), key.sign(document))
    return target


@pytest.mark.parametrize("n", [0, 1, None])
def test_upgrade_keeps_only_the_signed_predecessors_examples(tmp_path, n):
    from tools.release_files import COMPAT_EXAMPLES, EXAMPLES, PLUGINS, _match_examples

    key = Ed25519PrivateKey.generate()
    pub = tmp_path / "public.key"
    pub.write_bytes(key.public_key().public_bytes_raw())
    core = {f"server/plugins/available/{name}/{leaf}": b"required"
            for name in PLUGINS for leaf in ("manifest.json", "plugin.py")}
    optional = {f"plugins-examples/{name}/{leaf}": b"new"
                for name in (*EXAMPLES, *COMPAT_EXAMPLES) for leaf in ("manifest.json", "plugin.py")}
    selected = {p for p in optional if p.split("/")[1] in (*EXAMPLES, *COMPAT_EXAMPLES)[:n]}
    old = {**core, **{p: optional[p] if p.endswith(".json") else b"never copy the old data"
                     for p in selected}}
    label = f"server/plugins/available/{PLUGINS[0]}/manifest.json"
    old[label] = b'{"id":"test"}\r\n'
    core[label] = b'{"id":"test"}\n'
    target = package(tmp_path, key, "1.0", extra=old, expires=int(time.time()) - 10)
    path = tmp_path / (target + ".zip")
    candidate = {**core, **optional, "server/main.py": b"new"}
    result = _match_examples(candidate, path, pub, architecture())
    assert set(result) == set(core) | selected | {"server/main.py"}
    assert all(result[p] == candidate[p] for p in result)
    assert candidate.keys() >= optional.keys()
    with pytest.raises(ValueError):
        _match_examples(candidate, path, pub, "other-platform")
    changed = pub.read_bytes()
    pub.write_bytes(Ed25519PrivateKey.generate().public_key().public_bytes_raw())
    with pytest.raises(InvalidSignature):
        _match_examples(candidate, path, pub, architecture())
    pub.write_bytes(changed)
    path.write_bytes(path.read_bytes() + b"changed")
    with pytest.raises(ValueError):
        _match_examples(candidate, path, pub, architecture())


@pytest.mark.parametrize("fault", ["missing", "incomplete", "unknown", "new-receiver", "changed-id",
                                   "changed-grant"])
def test_unverified_component_layouts_do_not_silently_change(tmp_path, fault):
    from tools.release_files import PLUGINS, _match_examples

    key = Ed25519PrivateKey.generate()
    pub = tmp_path / "public.key"
    pub.write_bytes(key.public_key().public_bytes_raw())
    candidate = {f"server/plugins/available/{name}/{leaf}": b"fixture"
                 for name in PLUGINS for leaf in ("manifest.json", "plugin.py")}
    previous = dict(candidate)
    if fault == "missing":
        previous.pop(next(iter(previous)))
    elif fault == "incomplete":
        previous["plugins-examples/ok_rating/manifest.json"] = b"unpaired"
    elif fault == "unknown":
        previous["plugins-examples/unknown/plugin.py"] = b"unknown"
    elif fault == "changed-id":
        previous[f"server/plugins/available/{PLUGINS[0]}/manifest.json"] = b'{"id":"other"}'
    elif fault == "changed-grant":
        for target in (previous, candidate):
            target["plugins-examples/ok_rating/plugin.py"] = b"example"
        previous["plugins-examples/ok_rating/manifest.json"] = b'{"default_enabled":false}'
        candidate["plugins-examples/ok_rating/manifest.json"] = b'{"default_enabled":true}'
    else:
        candidate["server/plugins/available/another/plugin.py"] = b"alternative"
    target = package(tmp_path, key, "1.0", extra=previous)
    with pytest.raises(ValueError):
        _match_examples(candidate, tmp_path / (target + ".zip"), pub, architecture())


def fill(root):
    for name in DATABASES:
        with closing(sqlite3.connect(root / "db" / name)) as db:
            db.execute("CREATE TABLE schema_migrations(version INTEGER)")
            db.execute("INSERT INTO schema_migrations VALUES(2)")
            db.execute("CREATE TABLE changes(v TEXT)")
            db.execute("INSERT INTO changes VALUES('after rehearsal')")
            if name == "catalog.db":
                db.execute("CREATE TABLE libraries(provider TEXT, root_path TEXT)")
            db.commit()
    (root / "assets" / "user.txt").write_text("untouched")


@pytest.fixture
def installation(tmp_path):
    base = tmp_path.resolve()
    repo = base / "repository"
    repo.mkdir()
    key = Ed25519PrivateKey.generate()
    old = package(repo, key, "0.0.0-prev")
    root = base / "installation"
    initialize(root, key.public_key().public_bytes_raw(), repo, old, port=39480)
    next_version = package(root / "repository", key, "0.0.0-next", source=[old])
    channel = json.dumps({"product": "AVera", "arch": architecture(), "target": next_version,
                          "expires": int(time.time()) + 3600}).encode()
    atomic(root / "repository/channel.json", channel)
    atomic(root / "repository/channel.sig", key.sign(channel))
    return Installation(root), old, next_version


def test_active_release_signature_offline_identity_and_fresh_boot(installation):
    app, old, new = installation
    runtime = app.runtime
    assert app.offers(old) == (new, None)
    runtime._check_boot(old)
    with pytest.raises(ValueError):
        runtime._check_boot(new)
    fill(runtime.live)
    runtime._check_boot(old)
    (app.root / "first-boot.json").unlink()
    assert not writer_active(app.root)
    with exclusive(app.root, writer=True):
        assert writer_active(app.root)
    assert not writer_active(app.root)
    (runtime.live / "db/user.db").unlink()
    with pytest.raises(FileNotFoundError):
        runtime._check_boot(old)
    assert not (runtime.live / "db/user.db").exists()
    (app.repo / "channel.sig").write_bytes(b"\0" * 64)
    app.refresh()
    assert app.offers(old) == (None, None)
    (app.repo / (new + ".sig")).write_bytes(b"\0" * 64)
    with pytest.raises(InvalidSignature):
        read_release(app.repo, new, app.key, app.arch)


@pytest.mark.parametrize("bad", ["server/../../../outside", "server/a\\b.py", "server/NUL.txt",
                                  "apps/web/dist/.env", "server/__pycache__/foo.pyc", "server/data.db",
                                  "server/mixed.py:stream", "server/App.py", "scripts/start.cmd"])
def test_rejects_untrusted_members(tmp_path, bad):
    repo = tmp_path.resolve()
    target = package(repo, Ed25519PrivateKey.generate(), "test", extra={bad: b"wrong"})
    with pytest.raises(ValueError):
        inspect_bundle(repo / (target + ".zip"), "test")


def test_arch_time_and_mutation_are_rechecked(installation):
    app, old, new = installation
    key = Ed25519PrivateKey.generate()
    for kw in [{"arch": "wrong"}, {"expires": 1}]:
        denied = package(app.repo, key, "bad-" + next(iter(kw)), **kw)
        with pytest.raises(ValueError):
            read_release(app.repo, denied, key.public_key(), app.arch)
    installed = app.runtime._tree(old)
    (installed / "server/app.py").write_text("# replaced")
    with pytest.raises(ValueError, match="tree mismatch"):
        app.runtime._tree(old)
    (app.repo / (new + ".zip")).write_bytes(b"different")
    with pytest.raises(ValueError):
        app.runtime._tree(new)


def test_recovery_includes_latest_writes_and_refuses_unrelated_media(installation):
    app, old, _ = installation
    rt = app.runtime
    fill(rt.live)
    slot = rt._slot("1" * 32)
    rt.storage.allocate(slot)
    clone_live(rt.live, slot / "next")
    assert (slot / "next/assets/user.txt").read_text() == "untouched"
    for name in DATABASES:
        with closing(sqlite3.connect(slot / "next/db" / name)) as c:
            assert c.execute("SELECT v FROM changes").fetchone() == ("after rehearsal",)
    proof = seal(slot, rt.live, old, rt._metadata())
    verify(slot, rt.live, proof)
    (rt.live / "assets/user.txt").write_text("later")
    with pytest.raises(ValueError, match="recovery changed"):
        verify(slot, rt.live, proof)
    with closing(sqlite3.connect(rt.live / "db/catalog.db")) as c:
        c.execute("INSERT INTO libraries VALUES('local',?)", (str(rt.live / "assets"),))
        c.commit()
    with pytest.raises(ValueError, match="media inside"):
        fingerprint(rt.live)


def test_retention_never_prunes_current_or_unknown_and_attests_reverse(installation):
    app, old, new = installation
    rt = app.runtime
    fill(rt.live)
    paths = []
    for index in range(3):
        path = rt._slot(str(index) * 32)
        paths.append(path)
        rt.storage.allocate(path)
        clone_live(rt.live, path / "original")
        proof = seal(path, path / "original", old, rt._metadata())
        atomic(path / "expected", proof.encode())
        rt.storage.confirm(path)
    unrelated = rt.slots / "unrecognized"
    unrelated.mkdir()
    marker = unrelated / "keep.txt"
    marker.write_text("not ours")
    rt.storage.collect(paths[-1].name)
    assert paths[-1].exists() and sum(p.exists() for p in paths) == 2
    assert marker.read_text() == "not ours"
    assert not rt.reverse_edge(new, old)
    atomic(app.root / "active.json", json.dumps({"target": new, "previous": old,
                                                "checkpoint": paths[-1].name}).encode())
    assert app.offers(new) == (None, old)
    (paths[-1] / "confirmed").write_bytes(b"0" * 64)
    assert app.offers(new) == (None, None)
    with pytest.raises(ValueError):
        rt.storage.collect(paths[-1].name)


def test_scratch_reuse_requires_an_owned_marker(installation):
    rt = installation[0].runtime
    scratch = rt.storage.scratch()
    (scratch / "db").mkdir()
    assert rt.storage.scratch() == scratch and not (scratch / "db").exists()
    (scratch / ".owned").write_bytes(b"0" * 64)
    with pytest.raises(ValueError):
        rt.storage.clear_scratch()
    assert scratch.exists()


def test_proof_of_blocked_requests_is_bound_to_installation_and_checkpoint(installation):
    from dataclasses import replace
    from deploy.upgrade import admission
    app, old, new = installation
    runtime, job = app.runtime, "a" * 32
    pair = runtime.internal
    previous = dict(target=old, previous="", checkpoint="")
    current = dict(target=new, previous=old, checkpoint=job)
    assert admission.blocked(app.root, pair) is None
    admission.arm(app.root, pair, job, new, previous)
    original = admission.blocked(app.root, pair)
    assert original == dict(job=job, target=new, active=previous)
    with pytest.raises(ValueError):
        admission.arm(app.root, pair, job, new, previous)
    with pytest.raises(ValueError):
        admission.blocked(app.root, replace(pair, instance="another"))
    with pytest.raises(ValueError):
        admission.blocked(app.root, replace(pair, key=b"z" * 32))
    with pytest.raises(ValueError):
        admission.release(app.root, pair, dict(current, checkpoint="b" * 32))
    assert runtime.unadmitted(job, new, old) is False
    with pytest.raises(ValueError):
        runtime.unadmitted("b" * 32, old, new)
    with exclusive(app.root, writer=True):
        assert not runtime.unadmitted(job, old, new)
    atomic(app.root / "active.json", json.dumps(current).encode())
    assert runtime._pending(job) == original
    admission.release(app.root, pair, current)
    with pytest.raises(ValueError):
        runtime.unadmitted(job, old, new)
    assert admission.blocked(app.root, pair) is None
    assert not runtime.admitted(job, new)  # no independent live, validated service


def test_corrupt_proof_cannot_claim_a_candidate_never_served(installation):
    from deploy.upgrade import admission

    app, old, new = installation
    job = "b" * 32
    admission.arm(app.root, app.runtime.internal, job, new, dict(target=old, previous="", checkpoint=""))
    path = app.root / "internal/before-admission.json"
    info, signature = json.loads(path.read_bytes())
    info["target"] = old
    atomic(path, json.dumps([info, signature]).encode())
    with pytest.raises(ValueError, match="proof"):
        app.runtime.unadmitted(job, old, old)
    assert path.exists() and app.runtime.current() == old


@pytest.fixture
def standby_trial(installation):
    from deploy.upgrade import admission

    app, old, new = installation
    rt, job = app.runtime, "e" * 32
    fill(rt.live)
    slot = rt._slot(job)
    rt.storage.allocate(slot)
    clone_live(rt.live, slot / "next")
    atomic(slot / "expected", seal(slot, rt.live, old, rt._metadata()).encode())
    admission.arm(app.root, rt.internal, job, new, json.loads((app.root / "active.json").read_bytes()))
    rt.live.rename(slot / "original")
    (slot / "next").rename(rt.live)
    (rt.live / "assets/user.txt").write_text("only in candidate")
    return rt, slot, old, new


@pytest.mark.parametrize("reason", [
    "timeout", "admitted", "changed_pointer", "tampering", "unrelated", "reattached", "backup", "old",
])
def test_timeout_is_limited_to_the_owned_unadmitted_process(standby_trial, reason):
    from deploy.upgrade import admission

    class Trial:
        killed = False

        def poll(self):
            return None

        def kill(self):
            self.killed = True

        def wait(self, timeout):
            assert self.killed

    rt, slot, old, new = standby_trial
    proc = rt.child = Trial()
    rt.running = new
    proof = admission.standby(rt.root, rt.internal, slot.name, new)
    if reason == "timeout":
        rt._expire_startup(proc, slot.name, new, proof)
        assert proc.killed
        return
    if reason == "admitted":
        admission.release(rt.root, rt.internal, proof["active"])
    elif reason == "changed_pointer":
        atomic(rt.root / "active.json", json.dumps(dict(target=new, previous=old, checkpoint=slot.name)).encode())
    elif reason == "tampering":
        atomic(rt.root / "internal/before-admission.json", b"[]")
    elif reason == "unrelated":
        rt.child = Trial()
    elif reason == "reattached":
        rt.child = None
    elif reason == "old":
        rt.running = old
    elif reason == "backup":
        (slot / "original/assets/user.txt").write_text("changed")
    with pytest.raises((ValueError, RuntimeError)):
        rt._expire_startup(proc, slot.name, new, proof)
    assert not proc.killed and (not rt.child or not rt.child.killed)
    assert (rt.live / "assets/user.txt").read_text() == "only in candidate"


@pytest.mark.parametrize("state", ["orphan", "ready", "withdrawn", "invalid", "changed"])
def test_trial_can_expire_itself_only_before_first_handshake(standby_trial, state, monkeypatch):
    from deploy.upgrade import admission

    rt, slot, old, new = standby_trial
    fired, callbacks = [], []

    class Timer:
        def __init__(self, duration, callback):
            assert duration == 90
            callbacks.append(callback)

        def start(self):
            assert self.daemon

        def cancel(self):
            self.cancelled = True

    monkeypatch.setattr(admission.threading, "Timer", Timer)
    monkeypatch.setattr(admission.os, "_exit", fired.append)
    with admission.startup(rt.root, rt.internal, slot.name, new) as retire:
        if state == "ready":
            retire()
        elif state == "withdrawn":
            admission.release(rt.root, rt.internal, rt._pending(slot.name)["active"])
        elif state == "invalid":
            atomic(rt.root / "internal/before-admission.json", b"bad")
        elif state == "changed":
            atomic(rt.root / "active.json", json.dumps(dict(target=new, previous=old, checkpoint=slot.name)).encode())
        callbacks[0]()
    callbacks[0]()  # late callback after normal shutdown
    assert fired == ([75] if state == "orphan" else [])


def test_login_validation_has_one_guard_and_a_late_first_timer_is_harmless(standby_trial, monkeypatch):
    from deploy.upgrade import admission

    rt, slot, _, new = standby_trial
    fired, timers = [], []

    class Timer:
        def __init__(self, seconds, callback):
            assert seconds == admission.STARTUP_SECONDS
            timers.append(callback)

        def start(self):
            assert self.daemon

        def cancel(self):
            pass

    monkeypatch.setattr(admission.threading, "Timer", Timer)
    monkeypatch.setattr(admission.os, "_exit", fired.append)
    with admission.startup(rt.root, rt.internal, slot.name, new) as ready:
        ready(checking=True)
        assert len(timers) == 2
        timers[0]()
        assert not fired
        with pytest.raises(ValueError):
            ready(checking=True)
        timers[1]()
        assert fired == [75]
        ready()
        timers[1]()
        with pytest.raises(ValueError):
            ready(checking=True)
    assert fired == [75] and len(timers) == 2


def _validation_state(rt, target):
    return dict(target=target, version=rt.editions[target].version,
                schema=json.loads(rt.releases[target].manifest)["schema"],
                process=43, checking=True, live=False, blocked=True)


def test_trial_progress_requires_the_same_blocked_child_and_checkpoint(standby_trial):
    from types import SimpleNamespace
    from deploy.upgrade import admission

    rt, slot, _, new = standby_trial
    state = _validation_state(rt, new)
    child = SimpleNamespace(pid=43)
    assert rt._checking(state, new, slot.name, child)
    for change in (dict(version="other"), dict(schema={}), dict(target="other"), dict(live=True),
                   dict(blocked=False), dict(process=42), dict(process=True), dict(checking=1)):
        with pytest.raises(ValueError):
            rt._checking({**state, **change}, new, slot.name, child)
    with pytest.raises(ValueError):
        rt._checking(state, new, "", child)
    admission.release(rt.root, rt.internal, rt._pending(slot.name)["active"])
    with pytest.raises(ValueError):
        rt._checking(state, new, slot.name, child)


@pytest.mark.parametrize("case", ["slow_ok", "stuck", "never_loaded"])
def test_trial_progress_does_not_admit_or_repeatedly_extend_startup(standby_trial, monkeypatch, case):
    from types import SimpleNamespace
    from deploy.upgrade import runtime

    rt, slot, _, new = standby_trial
    now, killed = [0], []
    child = SimpleNamespace(pid=43, poll=lambda: None)
    state = _validation_state(rt, new)

    def request(command):
        assert command == "startup" and now[0] <= 180
        if now[0] < 80 or case == "never_loaded":
            raise ConnectionError
        if now[0] < 120 or case == "stuck":
            return state
        return {k: v for k, v in state.items() if k != "checking"}

    monkeypatch.setattr(runtime, "time", SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda _: now.__setitem__(0, now[0] + 10)))
    monkeypatch.setattr(runtime.subprocess, "Popen", lambda *a, **kw: child)
    monkeypatch.setattr(rt, "_tree", lambda _: rt.root)
    monkeypatch.setattr(rt, "_check_boot", lambda _: None)
    monkeypatch.setattr(rt, "_check_port", lambda: None)
    monkeypatch.setattr(rt, "_control", request)
    monkeypatch.setattr(rt, "_expire_startup", lambda proc, *args: killed.append(proc))
    if case == "slow_ok":
        rt._launch(new, trial_job=slot.name)
        assert now == [120] and not killed
    else:
        with pytest.raises(TimeoutError):
            rt._launch(new, trial_job=slot.name)
        assert now == [170 if case == "stuck" else 90] and killed == [child]


def test_container_cold_progress_is_not_a_trial_or_an_inherited_process(installation):
    from types import SimpleNamespace
    from deploy.upgrade import admission

    app, old, new = installation
    rt = app.runtime
    rt.child = child = SimpleNamespace(pid=43)
    rt.running = old
    state = _validation_state(rt, old)
    with pytest.raises(ValueError):
        rt._checking(state, old, "", child)
    rt.conf["container"] = {"image": "fixture"}
    assert rt._checking(state, old, "", child)
    for other in (None, SimpleNamespace(pid=43), SimpleNamespace(pid=55)):
        with pytest.raises(ValueError):
            rt._checking(state, old, "", other)
    rt.running = new
    with pytest.raises(ValueError):
        rt._checking(_validation_state(rt, new), new, "", child)
    rt.running = old
    admission.arm(rt.root, rt.internal, "f" * 32, new, dict(target=old, previous="", checkpoint=""))
    with pytest.raises(ValueError):
        rt._checking(state, old, "", child)


@pytest.mark.parametrize("case", ["cold", "hung", "absent"])
def test_container_cold_checks_have_one_deadline_and_never_kill_the_current_version(installation, monkeypatch, case):
    from types import SimpleNamespace
    from deploy.upgrade import runtime

    app, old, _ = installation
    rt = app.runtime
    rt.conf["container"] = {"image": "fixture"}
    child = SimpleNamespace(pid=43, poll=lambda: None)
    now = [0]

    def request(command):
        assert command == "startup" and now[0] <= 180
        if now[0] < 80 or case == "absent":
            raise ConnectionError
        state = _validation_state(rt, old)
        if case == "cold" and now[0] >= 120:
            state.pop("checking")
        return state

    monkeypatch.setattr(runtime, "time", SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda _: now.__setitem__(0, now[0] + 10)))
    monkeypatch.setattr(runtime.subprocess, "Popen", lambda *a, **kw: child)
    monkeypatch.setattr(rt, "_tree", lambda _: rt.root)
    monkeypatch.setattr(rt, "_check_boot", lambda _: None)
    monkeypatch.setattr(rt, "_check_port", lambda: None)
    monkeypatch.setattr(rt, "_control", request)
    monkeypatch.setattr(rt, "_expire_startup", lambda *args: pytest.fail("current version"))
    if case == "cold":
        rt._launch(old)
        assert now == [120]
    else:
        with pytest.raises(TimeoutError, match="startup"):
            rt._launch(old)
        assert now == [170 if case == "hung" else 90]
    assert rt.child is child and rt.running == old


def test_restarted_launcher_waits_for_validation_but_never_owns_the_child(standby_trial, monkeypatch):
    from types import SimpleNamespace
    from deploy.upgrade import runtime

    rt, slot, old, new = standby_trial
    ticks = [0]
    progress = _validation_state(rt, new)

    def request(command):
        if rt.running == old or ticks[0] < 70:
            raise ConnectionError
        assert command == "startup"
        if ticks[0] < 120:
            return progress
        return {k: v for k, v in progress.items() if k != "checking"}

    monkeypatch.setattr(runtime, "time", SimpleNamespace(
        monotonic=lambda: ticks[0], sleep=lambda _: ticks.__setitem__(0, ticks[0] + 10)))
    monkeypatch.setattr(runtime, "writer_active", lambda _: True)
    monkeypatch.setattr(rt, "_control", request)
    result = rt.attach([old, new], trial_job=slot.name)
    assert ticks == [120] and result["blocked"] and not result["live"] and rt.child is None


def test_late_writer_cannot_start_against_restored_original(standby_trial, monkeypatch):
    from deploy.upgrade import admission

    rt, slot, old, new = standby_trial
    release = admission.release
    held = []

    def checked(*args):
        held.append(writer_active(rt.root))
        release(*args)

    monkeypatch.setattr(admission, "release", checked)
    with exclusive(rt.root, writer=True), pytest.raises(OSError):
        rt.discard_candidate(slot.name)
    assert (slot / "original").is_dir()
    rt.discard_candidate(slot.name)
    assert held == [True] and rt.current() == old
    assert (rt.live / "assets/user.txt").read_text() == "untouched"
    with pytest.raises(ValueError, match="not a pending trial"):
        with admission.startup(rt.root, rt.internal, slot.name, new):
            pytest.fail("late launch")


def test_lost_marker_or_listener_blocks_restore(standby_trial, monkeypatch):
    from deploy.upgrade import admission
    rt, slot, old, new = standby_trial
    with monkeypatch.context() as ctx:
        ctx.setattr(rt, "_check_port", lambda: (_ for _ in ()).throw(OSError("busy")))
        with pytest.raises(OSError, match="busy"):
            rt.discard_candidate(slot.name)
    assert (slot / "original").is_dir() and rt.current() == old
    admission.release(rt.root, rt.internal, rt._pending(slot.name)["active"])
    with pytest.raises(ValueError, match="no proof"):
        rt.discard_candidate(slot.name)
    assert (slot / "original/assets/user.txt").read_text() == "untouched"
    assert (rt.live / "assets/user.txt").read_text() == "only in candidate"


@pytest.mark.parametrize("condition", ["plugin", "capacity", "space"])
def test_preflight_explains_blocker_and_preserves_old_system(installation, monkeypatch, condition):
    from types import SimpleNamespace
    from deploy.upgrade.supervisor import Deferred
    app, old, new = installation
    runtime = app.runtime
    fill(runtime.live)
    if condition == "plugin":
        (runtime.live / "plugins" / "external").mkdir()
    if condition == "capacity":
        runtime.conf["slot_limit"] = 1
    if condition == "space":
        monkeypatch.setattr("deploy.upgrade.runtime.shutil.disk_usage", lambda p: SimpleNamespace(free=0))
    before = fingerprint(runtime.live)
    with pytest.raises(Deferred) as blocked:
        runtime.rehearse("7" * 32, new)
    reason = blocked.value.reason
    assert reason[condition] and int(time.time()) < reason["until"]
    status = app.controls._job(dict(id="7" * 32, target=new, start=0, stop=0,
                                    state="waiting", reason=json.dumps(reason), revision=4))
    assert {"plugin": "插件", "space": "MiB", "capacity": "备份容量"}[condition] in status["message"]
    assert status["can_cancel"] and status["can_reschedule"]
    assert runtime.current() == old and fingerprint(runtime.live) == before
    assert not any(runtime.slots.iterdir()) and not (app.root / "rehearsal").exists()


def test_old_capacity_cleaner_cannot_receive_an_updated_library(installation, monkeypatch):
    from deploy.upgrade.runtime import _check_portrait_storage
    from deploy.upgrade.supervisor import Deferred

    app, old, new = installation
    rt = app.runtime
    fill(rt.live)
    root = rt.live / "assets/live_portraits"
    root.mkdir()
    launched = []
    monkeypatch.setattr(rt, "_launch", lambda target, **kw: launched.append((target, kw)))
    monkeypatch.setattr(rt, "activity", lambda: {})
    for i in range(400):
        (root / f"actor_{i+1}_v1.webp").write_bytes(b"T" * 5000)
    job = "7" * 32
    rt.rehearse(job, new)
    assert launched == [(new, {"rehearsal": True})]
    last = root / "actor_401_v1.webp"
    last.write_bytes(b"M" * 5000)
    # Item 401 arrived after rehearsal. Recheck before first use of the new slot.
    rt.snapshot(job, old)
    with pytest.raises(Deferred, match="portraits_incompatible"):
        rt.trial(job, new)
    assert len(launched) == 1 and len(list(root.iterdir())) == 401 and rt.current() == old
    with pytest.raises(Deferred, match="portraits_incompatible"):
        rt.rehearse("6" * 32, new)
    assert last.read_bytes() == b"M" * 5000
    last.unlink()
    with closing(sqlite3.connect(rt.live / "db/user.db")) as conn:
        conn.execute("CREATE TABLE app_settings(key TEXT)")
        conn.execute("INSERT INTO app_settings VALUES ('actor_portrait_storage_v1')")
        conn.commit()
    with pytest.raises(Deferred, match="portraits_incompatible"):
        _check_portrait_storage(rt.live, rt._tree(old))
    # The signed, verified edition is the sole origin of the capability marker.
    key = Ed25519PrivateKey.generate()
    updated = package(app.repo, key, "supported", extra={
        "server/media/portrait_storage.py": b"PORTRAIT_BUDGET_FORMAT = 1\n"})
    edition, release = read_release(app.repo, updated, key.public_key(), app.arch)
    rt.editions[updated], rt.releases[updated] = edition, release
    _check_portrait_storage(rt.live, rt._tree(updated))
    assert len(list(root.iterdir())) == 400
