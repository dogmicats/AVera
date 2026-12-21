"""Restricted application slots. Runs beside the application, never in its request handler."""
from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from server.upgrade_wire import Pair

from . import admission
from .activity import in_flight
from .control import administrator
from .packages import atomic, digest, prepare_tree, regular, sync_dir
from .plugins import PluginUnverified, verify_plugin_copy, verify_plugins
from .reconcile import capture_basis, verify_reconciliation
from .recovery import _clone_file, _entries, assert_private_tree, clone_live, seal, size, verify
from .locks import exclusive, writer_active
from .locations import live_data, enrolled_environment
from .slots import Slots
from .supervisor import Deferred, PortInUse, RestoreSpace, TrialTimeout
from .snapshot import DATABASES


def _data(path):
    regular(path, 128 * 1024)
    return json.loads(path.read_bytes())


def _probe_recovery(slots):
    """Exercise the actual directory and file permissions before draining the running app."""
    try:
        assert_private_tree(slots)
        probe = Path(tempfile.mkdtemp(prefix=".write-test-", dir=slots))
        identity = probe.lstat()
        try:
            with tempfile.TemporaryFile(dir=probe) as stream:
                stream.write(b"1")
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            if probe.resolve() != probe or not os.path.samestat(identity, probe.lstat()):
                raise ValueError("replaced recovery probe")
            probe.rmdir()  # Never remove unexpected contents.
            sync_dir(slots)
    except OSError as exc:
        raise Deferred("recovery_write", seconds=60) from exc


def check_port(host, port):
    with socket.socket() as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif os.name == "posix":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))


def _swap(a, b):
    if a.resolve() != a or b.resolve() != b or b.exists() or not a.is_dir():
        raise ValueError("unsafe placement")
    a.rename(b)
    for parent in {a.parent, b.parent}:
        sync_dir(parent)


def _copy_plugins(source, dest):
    for rel, info in _entries(source):
        target = dest / rel
        if info is None:
            target.mkdir(mode=0o700)
        else:
            src = source / rel
            current = regular(src, 16 * 1024 * 1024)
            _clone_file(src, target, current)


def _schema(root):
    result = {}
    for name in DATABASES:
        path = root / "db" / name
        regular(path)
        with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("database")
            result[path.stem] = db.execute("SELECT max(version) FROM schema_migrations").fetchone()[0]
    return result


def installation_stamp(root, instance):
    # No private paths, key material or authentication secrets in this record.
    return dict(instance=instance, config=digest(root / "installation.json"),
                channel=digest(root / "channel/pair.json"), key=digest(root / "release.pub"))


def _live_size(root: Path):
    # SQLite can unlink its WAL and SHM as the last short-lived writer closes.
    # Keep readers attached for the walk, without holding a transaction or
    # waiting for the writer. A missing or replaced file remains an error.
    with contextlib.ExitStack() as readers:
        for name in DATABASES:
            path = root / "db" / name
            regular(path)
            db = readers.enter_context(contextlib.closing(
                sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)))
            db.execute("PRAGMA query_only=1")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchall()
        return size(root)


def _check_portrait_storage(live: Path, candidate: Path) -> None:
    """Do not hand assets managed by the byte budget to a count-only cleaner.

    Called only with an attested release tree. The second check runs after the
    writer has stopped, before any candidate has access to the live directory.
    """
    spec = candidate / "server/media/portrait_storage.py"
    if spec.is_file():
        regular(spec, 512 * 1024)
        if b"PORTRAIT_BUDGET_FORMAT = 1" in spec.read_bytes().splitlines():
            return
    source = live / "db/user.db"
    regular(source)
    with contextlib.closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        if (conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_settings'").fetchone()
                and conn.execute("SELECT 1 FROM app_settings WHERE key='actor_portrait_storage_v1'").fetchone()):
            raise Deferred("portraits_incompatible", seconds=3600)
    root = live / "assets/live_portraits"
    if root.is_symlink() or root.resolve() != root:
        raise ValueError("portrait placement")
    if not root.exists():
        return
    count = size_bytes = 0
    for item in root.iterdir():
        if item.name.startswith(".previous-"):
            raise Deferred("portraits_incompatible", seconds=3600)
        if item.name.startswith(".") or item.suffix.lower() != ".webp":
            continue
        regular(item)
        count += 1
        size_bytes += item.stat().st_size
        # These constants describe the legacy release, not current retention.
        if count > 400 or size_bytes > 200 * (1 << 20):
            raise Deferred("portraits_incompatible", seconds=3600)


class ManagedRuntime:
    """Only a previously paired installation may own live/, versions/ and recovery/."""

    def __init__(self, root, editions, releases, *, executable=sys.executable,
                 plugin_attest=None, order_attest=None):
        self.root = root
        self.plugin_attest = plugin_attest
        self.order_attest = order_attest
        self.slots = root / "recovery"
        self.versions = root / "versions"
        self.internal = Pair.load(root / "internal")
        self.storage = Slots(root, self.internal)
        self.conf = _data(root / "installation.json")
        self.live = live_data(root, self.conf)
        enrolled_environment(self.conf)
        self.editions = {e.target: e for e in editions}
        self.releases = releases
        self.executable = Path(executable).resolve(strict=True)
        self.child = None
        self.running = None
        if (root.resolve() != root or any(not p.is_dir() or p.resolve() != p for p in (self.slots, self.versions))
                or self.conf["instance"] != self.internal.instance):
            raise ValueError("placement")

    def _slot(self, job):
        if not re.fullmatch("[0-9a-f]{32}", job):
            raise ValueError("job")
        path = self.slots / job
        if path.resolve() != path:
            raise ValueError("placement")
        return path

    def current(self):
        active = _data(self.root / "active.json")["target"]
        if active not in self.editions:
            raise ValueError("unknown edition")
        return active

    def authorized(self, owner, target):
        return target in self.releases and administrator(self.live / "db/user.db", owner)

    def reverse_edge(self, current, target):
        state = _data(self.root / "active.json")
        if (state["target"] != current or state.get("previous") != target or
                not state.get("checkpoint") or target not in self.releases):
            return False
        new = json.loads(self.releases[current].manifest)
        prior = json.loads(self.releases[target].manifest)
        if target not in new["from"] or new["schema"] != prior["schema"]:
            return False
        slot = self._slot(state["checkpoint"])
        # This small authorization proof does not hash an entire library on a status poll.
        for name in ("expected", "confirmed"):
            regular(slot / name, 64)
        stamp = (slot / "expected").read_text("ascii")
        self.storage._owned(slot)
        return ((slot / "confirmed").read_bytes() == self.storage._proof(slot.name + "/" + stamp)
                and (slot / "original").is_dir())

    def _tree(self, edition):
        return prepare_tree(self.versions, self.releases[edition], self.editions[edition])

    def _check_health(self, status, target):
        info = json.loads(self.releases[target].manifest)
        if (status.get("target") != target or status.get("version") != self.editions[target].version
                or status.get("schema") != info["schema"]):
            raise ValueError("candidate")
        if self.conf.get("portable") and status.get("address") != self.conf["host"]:
            raise ValueError("different portable instance")

    def _check_port(self):
        check_port(self.conf["host"], self.conf["port"])

    def _check_recovery_port(self):
        try:
            self._check_port()
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048:
                raise PortInUse("application address in use") from exc
            raise

    def _control(self, op):
        if not self.running:
            raise RuntimeError("inactive")
        result = self.internal.call(1, self.running, op)
        if result.get("error"):
            raise RuntimeError("not owned")
        return result

    def _check_boot(self, target):
        # Only the installer can authorize a new empty instance, and only once.
        assert_private_tree(self.live)
        dbs = [self.live / "db" / name for name in DATABASES]
        first = self.root / "first-boot.json"
        if "enrolled" in self.conf and (first.exists() or first.is_symlink()):
            raise ValueError("refuse reinitialization")
        if first.exists():
            if _data(first) != {"instance": self.internal.instance, "target": target}:
                raise ValueError("first boot")
            if all(not db.exists() for db in dbs) and not any((self.live / "db").iterdir()):
                return
        if any(regular(p).st_size < 512 for p in dbs):
            raise ValueError("missing database")
        _schema(self.live)

    def _verify_enrollment(self, target):
        marker = self.root / "enrollment-pending"
        if not marker.exists() and not marker.is_symlink():
            return
        from .adopt import _source_signature, _reserve
        regular(marker, 64)
        expected = self.conf["enrollment_proof"]
        if marker.read_bytes() != expected.encode():
            raise ValueError("enrollment record")
        checkpoint = self.root / "enrollment"
        saved = verify(checkpoint, checkpoint / "original", expected)
        with _reserve(self.live):
            if (saved["previous"] != target or saved["settings"]["instance"] != self.internal.instance
                    or saved["settings"]["source"] != _source_signature(self.live)):
                raise ValueError("enrollment changed")
            # Verify exactly once before handing the original to its first managed
            # writer. Never restore the enrollment copy over later user changes.
            marker.unlink()
            sync_dir(self.root)

    def _checking(self, state, target, job, child=None):
        self._check_health(state, target)
        if "checking" not in state:
            return False
        pid = state.get("process")
        if (state["checking"] is not True or state.get("live") is not False
                or state.get("blocked") is not True or type(pid) is not int or pid <= 0
                or child is not None and child.pid != pid):
            raise ValueError("unexpected validation response")
        if job:
            admission.standby(self.root, self.internal, job, target)
        elif (not self.conf.get("container") or child is None or child is not self.child
              or self.running != target or target != self.current()
              or admission.blocked(self.root, self.internal) is not None):
            # Only a newly spawned, paired container may report the current
            # edition's cold-start checks. Never extend an unknown writer.
            raise ValueError("unexpected startup progress")
        return True

    def _launch(self, target, *, rehearsal=False, trial_job=""):
        if trial_job and rehearsal:
            raise ValueError("trial")
        tree = self._tree(target)
        data = self.root / "rehearsal" if rehearsal else self.live
        if not rehearsal:
            self._check_boot(target)
            self._check_port()
            self._verify_enrollment(target)
        mode = "rehearse" if rehearsal else "live"
        if self.conf.get("portable") and self.conf["host"] == "127.0.0.4":
            mode = "portable-rehearse" if rehearsal else "portable-side"
        args = [str(self.executable), "-I", "-B", str(Path(__file__).with_name("child.py").resolve()),
                str(self.root), str(tree), str(data), mode]
        run = dict(stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=tree,
                   env=dict(os.environ, AVERA_UPGRADE_STANDBY=trial_job),
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if self.conf.get("container"):
            run["start_new_session"] = True
        if rehearsal:
            proc = subprocess.run(args, stdout=subprocess.PIPE, timeout=180, **run)
            if proc.returncode:
                raise RuntimeError("rehearsal")
            self._check_health(json.loads(proc.stdout.splitlines()[-1]), target)
            return
        proof = admission.standby(self.root, self.internal, trial_job, target) if trial_job else None
        child = self.child = subprocess.Popen(args, stdout=subprocess.DEVNULL, **run)
        self.running = target
        deadline = time.monotonic() + admission.STARTUP_SECONDS
        validating = False
        query = "startup" if trial_job or self.conf.get("container") else "check"
        while time.monotonic() < deadline:
            code = child.poll()
            if code is not None:
                self.running = None
                if (proof and code == admission.STARTUP_EXPIRED
                        and admission.standby(self.root, self.internal, trial_job, target) == proof):
                    raise TrialTimeout(checking=validating)
                raise RuntimeError("start")
            try:
                status = self._control(query)
            except (OSError, RuntimeError):
                time.sleep(.1)
                continue
            if self._checking(status, target, trial_job, child):
                if not validating:
                    validating = True
                    deadline = time.monotonic() + admission.STARTUP_SECONDS
                time.sleep(.25)
                continue
            if status["live"] or not status["blocked"]:
                raise RuntimeError("unexpected activation")
            return
        if proof:
            self._expire_startup(child, trial_job, target, proof)
            raise TrialTimeout(checking=validating)
        raise TimeoutError("startup")

    def _expire_startup(self, child, job, target, proof):
        # A hung native import may prevent even the child's own timer from running.
        # Never signal a reattached process, a listener PID or the current edition.
        slot = self._slot(job)
        self._sealed(slot, slot / "original")
        if (child is not self.child or self.running != target or target == self.current()
                or admission.standby(self.root, self.internal, job, target) != proof):
            raise RuntimeError("uncertain startup")
        if child.poll() is None:
            child.kill()
        child.wait(timeout=10)
        if admission.standby(self.root, self.internal, job, target) != proof:
            raise RuntimeError("changed startup proof")

    def attach(self, targets, *, trial_job=""):
        """Rejoin an owned process after a supervisor restart. An unknown listener is never evicted."""
        until = time.monotonic() + admission.STARTUP_SECONDS + 5
        validating = False
        choices = tuple(dict.fromkeys(targets))
        while writer_active(self.root):
            for target in choices:
                if target not in self.editions:
                    continue
                self.running = target
                candidate = trial_job if len(choices) == 2 and target == choices[1] else ""
                try:
                    state = self._control("startup" if candidate else "check")
                except (OSError, RuntimeError):
                    self.running = None
                    continue
                if self._checking(state, target, candidate):
                    self.running = None
                    if not validating:
                        validating = True
                        until = time.monotonic() + admission.STARTUP_SECONDS + 5
                    continue
                return state
            if not writer_active(self.root):
                break
            if not trial_job or time.monotonic() >= until or len(choices) != 2:
                raise RuntimeError("writer still active")
            # Only the original trial may stop itself. Wait for its own deadline
            # or authenticated ready response, never kill an inherited process.
            admission.standby(self.root, self.internal, trial_job, choices[1])
            time.sleep(.25)
        if trial_job:
            self._check_recovery_port()
        else:
            self._check_port()
        return None

    def activity(self):
        if self.running:
            return self._control("status")
        return in_flight(self.live)

    def _stop_idle(self):
        if not self.running:
            self._check_port()
            return True
        if self.child is None and sys.platform == "win32":
            # A supervisor restarted since launch. A wait-only handle keeps track
            # of this exact process until Windows releases the working directory.
            import _winapi
            pid = self._control("check")["process"]
            if type(pid) is not int or pid <= 0:
                raise ValueError("process")
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
            try:
                return self._drain(handle)
            finally:
                _winapi.CloseHandle(handle)
        return self._drain()

    def _drain(self, handle=None):
        reply = self._control("close")
        if "deferred" in reply:
            return False
        if reply.get("closing") is not True:
            raise RuntimeError("unknown owner")
        if self.child is not None:
            self.child.wait(timeout=120)  # Never kill a server on timeout.
        elif handle is not None:
            import _winapi
            if _winapi.WaitForSingleObject(handle, 120000) != _winapi.WAIT_OBJECT_0:
                raise TimeoutError("drain")
        else:
            end = time.monotonic() + 120
            # A reset on a closing listener proves nothing about a background
            # writer. Require the actual application lifetime lock to be free.
            while writer_active(self.root):
                if time.monotonic() >= end:
                    raise TimeoutError("drain")
                time.sleep(.1)
        if writer_active(self.root):
            raise RuntimeError("writer still active")
        self.child = self.running = None
        self._check_port()
        return True

    def fence(self, job):
        self._deployment()
        _probe_recovery(self.slots)
        return self._stop_idle()

    def _deployment(self):
        if self.conf.get("container"):
            from .container import recheck
            try:
                recheck(self.root)
            except (ValueError, OSError, KeyError):
                raise Deferred("deployment", seconds=120) from None

    def _metadata(self):
        return installation_stamp(self.root, self.conf["instance"])

    def _space(self, target):
        self._deployment()
        current = _schema(self.live)
        expected = json.loads(self.releases[target].manifest)["schema"]
        if any(current[k] > expected[k] for k in current):
            raise ValueError("downgrade would lose data")
        try:
            verify_plugins(self.live, plugin_attest=self.plugin_attest, order_attest=self.order_attest)
        except PluginUnverified:
            # Unattested plugins can own external work not reflected in the server databases.
            raise Deferred("plugin", seconds=300) from None
        try:
            footprint = _live_size(self.live)
        except sqlite3.OperationalError as exc:
            if (getattr(exc, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise Deferred("handover", seconds=5) from None
            raise
        if footprint > self.conf["slot_limit"]:
            raise Deferred("capacity", seconds=300)
        shortfall = footprint * 2 + self.conf["reserve"] - shutil.disk_usage(self.root).free
        if shortfall > 0:
            raise Deferred("space", seconds=300, shortfall=shortfall)

    def rehearse(self, job, target):
        _probe_recovery(self.slots)
        latest = _data(self.root / "active.json").get("checkpoint")
        if latest:
            self.storage.collect(latest)
        if len(tuple(self.slots.iterdir())) >= 3:
            raise Deferred("capacity", seconds=300)
        self._space(target)
        self._tree(self.current())
        _check_portrait_storage(self.live, self._tree(target))
        try:
            plugin_snap = verify_plugins(self.live, plugin_attest=self.plugin_attest,
                                         order_attest=self.order_attest)
        except PluginUnverified:
            raise Deferred("plugin", seconds=300) from None
        tmp = self.storage.scratch()
        try:
            for k in ("db", "assets", "plugins"):
                (tmp / k).mkdir(mode=0o700)
            if plugin_snap.plugins:
                _copy_plugins(self.live / "plugins", tmp / "plugins")
            # A live rehearsal must not reserve the writer or replace the final snapshot.
            for name in DATABASES:
                with contextlib.closing(sqlite3.connect((self.live / "db" / name).as_uri() + "?mode=ro", uri=True)) as src:
                    with contextlib.closing(sqlite3.connect(tmp / "db" / name)) as out:
                        src.backup(out, pages=128)
            before_basis = capture_basis(tmp, plugin_snapshot=plugin_snap)
            try:
                verify_plugin_copy(self.live, tmp, expected=plugin_snap, plugin_attest=self.plugin_attest,
                                   order_attest=self.order_attest)
                self._launch(target, rehearsal=True)
                after_snap = verify_plugins(tmp, plugin_attest=self.plugin_attest,
                                            order_attest=self.order_attest, registry_root=self.live)
            except PluginUnverified:
                raise Deferred("plugin", seconds=300) from None
            after_basis = capture_basis(tmp, plugin_snapshot=after_snap)
            verify_reconciliation(before_basis, after_basis, mode="upgrade")
        finally:
            self.storage.clear_scratch()

    def snapshot(self, job, previous):
        try:
            plugin_snap = verify_plugins(self.live, plugin_attest=self.plugin_attest,
                                         order_attest=self.order_attest)
        except PluginUnverified:
            raise RuntimeError("handover") from None
        act = self.activity()
        if plugin_snap.orders_count > 0:
            allowed_transfer = (act.get("transfer", 0) == plugin_snap.orders_count and
                                all(value == 0 for key, value in act.items() if key != "transfer"))
        else:
            allowed_transfer = not any(act.values())
        if self.running or previous != self.current() or not allowed_transfer:
            raise RuntimeError("handover")
        slot = self._slot(job)
        self.storage.allocate(slot)
        clone_live(self.live, slot / "next")
        # Opening a WAL database, even in read-only mode, can create its empty
        # WAL after the last writer closed. Finish these reads *before* sealing
        # the original. Do not exempt any WAL from the recovery fingerprint.
        capture_basis(self.live, plugin_snapshot=plugin_snap)
        baseline = self._metadata()
        checksum = seal(slot, self.live, previous, baseline)
        verify(slot, self.live, checksum)
        atomic(slot / "expected", checksum.encode())

    def _sealed(self, slot, path):
        regular(slot / "expected", 64)
        details = verify(slot, path, (slot / "expected").read_text("ascii"))
        if details["settings"] != self._metadata() or details["previous"] != self.current():
            raise ValueError("installation changed")

    def trial(self, job, target):
        slot = self._slot(job)
        self._sealed(slot, self.live)
        _check_portrait_storage(self.live, self._tree(target))
        verify_plugin_copy(self.live, slot / "next", plugin_attest=self.plugin_attest,
                           order_attest=self.order_attest)
        admission.arm(self.root, self.internal, job, target, _data(self.root / "active.json"))
        _swap(self.live, slot / "original")
        _swap(slot / "next", self.live)
        self._launch(target, trial_job=job)

    def validate(self, job, version):
        if version != self.current():
            self._deployment()
        if not self.running:
            self._launch(version)
        if self.running != version:
            raise RuntimeError("wrong app")
        status = self._control("check")
        self._check_health(status, version)
        if _schema(self.live) != status["schema"]:
            raise RuntimeError("schema")
        if version != self.current():
            if not status["blocked"] or status["live"]:
                raise RuntimeError("already live")
            slot = self._slot(job)
            self._sealed(slot, slot / "original")
            now = int(time.time())
            try:
                before_snap = verify_plugins(slot / "original", plugin_attest=self.plugin_attest,
                                             order_attest=self.order_attest, now=now, registry_root=self.live)
            except PluginUnverified:
                raise RuntimeError("plugin") from None
            before_basis = capture_basis(slot / "original", plugin_snapshot=before_snap)
            try:
                after_snap = verify_plugins(self.live, plugin_attest=self.plugin_attest,
                                            order_attest=self.order_attest, now=now)
            except PluginUnverified:
                raise RuntimeError("plugin") from None
            after_basis = capture_basis(self.live, plugin_snapshot=after_snap)
            verify_reconciliation(before_basis, after_basis, mode="upgrade")

    def _pending(self, job):
        proof = admission.blocked(self.root, self.internal)
        if not proof or proof["job"] != job:
            raise ValueError("no proof of blocked writes")
        old = proof["active"]
        state = _data(self.root / "active.json")
        if state not in (old, dict(target=proof["target"], previous=old["target"], checkpoint=job)):
            raise ValueError("wrong installation")
        return proof

    def admitted(self, job, version):
        """A missing reply is not evidence of failure. Rejoin only the checked, live candidate."""
        state = _data(self.root / "active.json")
        if (state.get("checkpoint") != job or state.get("target") != version
                or self.running != version or admission.blocked(self.root, self.internal) is not None):
            return False
        status = self._control("check")
        self._check_health(status, version)
        if not status["live"] or status["blocked"] or status["schema"] != _schema(self.live):
            return False
        sealed = self.storage._verified(self._slot(job))
        return sealed["previous"] == state["previous"] and sealed["settings"] == self._metadata()

    def unadmitted(self, job, previous, target):
        # The 'committed' journal entry alone cannot say whether any requests were accepted.
        # Stop only the blocked candidate, then inspect the durable marker a second time.
        pending = self._pending(job)
        if pending["active"]["target"] != previous or pending["target"] != target:
            return False
        if self.child is not None and self.child.poll() is not None:
            self.child = self.running = None
        if self.running:
            if self.running != target:
                return False
            status = self._control("check")
            if status["live"] or not status["blocked"] or not self._stop_idle():
                return False
        if writer_active(self.root) or self._pending(job) != pending:
            return False
        self._check_port()
        return True

    def check_restore_port(self, job, previous, target):
        # A listening service is not evidence of a successful launch. Never
        # contact it. Prove the exact unadmitted trial is still ours first.
        proof = admission.standby(self.root, self.internal, job, target)
        original = self._slot(job) / "original"
        if (self.running or writer_active(self.root) or proof["active"]["target"] != previous
                or original.resolve() != original or not original.is_dir()):
            raise RuntimeError("unverified recovery")
        self._check_recovery_port()

    def restore_space_ready(self, job):
        slot = self._slot(job)
        self.storage._owned(slot)
        for name in ("original", "rejected"):
            folder = slot / name
            if not folder.is_dir() or folder.resolve() != folder:
                raise ValueError("missing recovery data")
        if os.path.lexists(self.live):
            raise ValueError("live data reappeared")
        return shutil.disk_usage(self.root).free >= self.conf["reserve"]

    def discard_candidate(self, job):
        slot = self._slot(job)
        original = slot / "original"
        if original.exists():
            pending = self._pending(job)
            if self.child is not None and self.child.poll() is not None:
                self.child = self.running = None
            if self.running and self.running != self.current():
                if self.running != pending["target"]:
                    raise RuntimeError("unexpected trial")
                status = self._control("check")
                if status["live"] or not status["blocked"] or not self._stop_idle():
                    raise RuntimeError("uncertain writes")
            if self.running:
                raise RuntimeError("candidate has a writer")
            # A slow child can reach the writer lock after its launcher died.
            # Keep it out until its startup proof has been invalidated.
            with exclusive(self.root, writer=True):
                if self._pending(job) != pending:
                    raise RuntimeError("changed startup proof")
                self._check_recovery_port()
                if _data(self.root / "active.json").get("checkpoint") == job:
                    atomic(self.root / "active.json", json.dumps(pending["active"]).encode())
                self._sealed(slot, original)
                if self.live.exists():
                    _swap(self.live, slot / "rejected")
                try:
                    _swap(original, self.live)
                except OSError as exc:
                    # Only retry a known failed rename. An error after the move,
                    # during fsync or after admission is never sufficient proof.
                    if exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) in (39, 112):
                        self.restore_space_ready(job)  # Require both copies even if the disk is still full.
                        raise RestoreSpace("recovery storage full") from exc
                    raise
                admission.release(self.root, self.internal, pending["active"])
        if not self.live.is_dir():
            raise RuntimeError("missing previous data")
        pending = admission.blocked(self.root, self.internal)
        if pending:
            # Interruption before the first move or immediately after restoring.
            with exclusive(self.root, writer=True):
                if self._pending(job) != pending or pending["active"] != _data(self.root / "active.json"):
                    raise ValueError("activation mismatch")
                self._sealed(slot, self.live)
                admission.release(self.root, self.internal, pending["active"])

    def serve(self, job, version):
        if not self.running:
            self._launch(version)
        if self.running != version:
            raise RuntimeError("unexpected process")
        self._check_health(self._control("check"), version)
        first = self.root / "first-boot.json"
        if first.exists():
            if job or self.current() != version:
                raise RuntimeError("incomplete enrollment")
            self._check_boot(version)
            first.unlink()
            sync_dir(self.root)
        if self.current() != version:
            self.storage.confirm(self._slot(job))
            atomic(self.root / "active.json", json.dumps(dict(target=version, previous=self.current(),
                                                              checkpoint=job)).encode())
        if not self._control("admit").get("admitted") or not self._control("check")["live"]:
            raise RuntimeError("not ready")
        if job and _data(self.root / "active.json").get("checkpoint") != job:
            # The old service is already live. A cleanup failure must not report a failed rescue.
            with contextlib.suppress(OSError, ValueError):
                self.storage.discard_failed(self._slot(job))
