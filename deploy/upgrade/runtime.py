"""Restricted application slots. Runs beside the application, never in its request handler."""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from server.upgrade_wire import Pair

from . import admission
from .activity import in_flight
from .control import administrator
from .packages import atomic, digest, prepare_tree, regular, sync_dir
from .recovery import assert_private_tree, clone_live, seal, size, verify
from .locks import writer_active
from .locations import live_data, enrolled_environment
from .slots import Slots
from .supervisor import Deferred
from .snapshot import DATABASES


def _data(path):
    regular(path, 128 * 1024)
    return json.loads(path.read_bytes())


def _swap(a, b):
    if a.resolve() != a or b.resolve() != b or b.exists() or not a.is_dir():
        raise ValueError("unsafe placement")
    a.rename(b)
    for parent in {a.parent, b.parent}:
        sync_dir(parent)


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

    def __init__(self, root, editions, releases, *, executable=sys.executable):
        self.root = root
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

    def _check_port(self):
        with socket.socket() as sock:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            elif os.name == "posix":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.conf["host"], self.conf["port"]))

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

    def _launch(self, target, *, rehearsal=False):
        tree = self._tree(target)
        data = self.root / "rehearsal" if rehearsal else self.live
        if not rehearsal:
            self._check_boot(target)
            self._check_port()
            self._verify_enrollment(target)
        args = [str(self.executable), "-I", "-B", str(Path(__file__).with_name("child.py").resolve()),
                str(self.root), str(tree), str(data), "rehearse" if rehearsal else "live"]
        run = dict(stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=tree,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if rehearsal:
            proc = subprocess.run(args, stdout=subprocess.PIPE, timeout=180, **run)
            if proc.returncode:
                raise RuntimeError("rehearsal")
            self._check_health(json.loads(proc.stdout.splitlines()[-1]), target)
            return
        self.child = subprocess.Popen(args, stdout=subprocess.DEVNULL, **run)
        self.running = target
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if self.child.poll() is not None:
                self.running = None
                raise RuntimeError("start")
            try:
                status = self._control("check")
            except (OSError, RuntimeError):
                time.sleep(.1)
                continue
            self._check_health(status, target)
            if status["live"] or not status["blocked"]:
                raise RuntimeError("unexpected activation")
            return
        raise TimeoutError("startup")

    def attach(self, targets):
        """Rejoin an owned process after a supervisor restart. An unknown listener is never evicted."""
        if not writer_active(self.root):
            self._check_port()
            return None
        for target in dict.fromkeys(targets):
            if target not in self.editions:
                continue
            self.running = target
            try:
                state = self._control("check")
            except (OSError, RuntimeError):
                self.running = None
                continue
            self._check_health(state, target)
            return state
        if writer_active(self.root):
            raise RuntimeError("writer still active")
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
        self._check_port()
        self.child = self.running = None
        return True

    def fence(self, job):
        return self._stop_idle()

    def _metadata(self):
        # No private paths, key material or authentication secrets in this record.
        return dict(instance=self.conf["instance"], config=digest(self.root / "installation.json"),
                    channel=digest(self.root / "channel/pair.json"), key=digest(self.root / "release.pub"))

    def _space(self, target):
        current = _schema(self.live)
        expected = json.loads(self.releases[target].manifest)["schema"]
        if any(current[k] > expected[k] for k in current):
            raise ValueError("downgrade would lose data")
        if any((self.live / "plugins").iterdir()):
            # Unattested plugins can own external work not reflected in the server databases.
            raise Deferred("plugin", seconds=300)
        footprint = size(self.live)
        if footprint > self.conf["slot_limit"]:
            raise Deferred("capacity", seconds=300)
        shortfall = footprint * 2 + self.conf["reserve"] - shutil.disk_usage(self.root).free
        if shortfall > 0:
            raise Deferred("space", seconds=300, shortfall=shortfall)

    def rehearse(self, job, target):
        latest = _data(self.root / "active.json").get("checkpoint")
        if latest:
            self.storage.collect(latest)
        if len(tuple(self.slots.iterdir())) >= 3:
            raise Deferred("capacity", seconds=300)
        self._space(target)
        self._tree(self.current())
        _check_portrait_storage(self.live, self._tree(target))
        tmp = self.storage.scratch()
        try:
            for k in ("db", "assets", "plugins"):
                (tmp / k).mkdir(mode=0o700)
            # A live rehearsal must not reserve the writer or replace the final snapshot.
            for name in DATABASES:
                with contextlib.closing(sqlite3.connect((self.live / "db" / name).as_uri() + "?mode=ro", uri=True)) as src:
                    with contextlib.closing(sqlite3.connect(tmp / "db" / name)) as out:
                        src.backup(out, pages=128)
            self._launch(target, rehearsal=True)
        finally:
            self.storage.clear_scratch()

    def snapshot(self, job, previous):
        if self.running or previous != self.current() or any(self.activity().values()):
            raise RuntimeError("handover")
        slot = self._slot(job)
        self.storage.allocate(slot)
        clone_live(self.live, slot / "next")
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
        admission.arm(self.root, self.internal, job, target, _data(self.root / "active.json"))
        _swap(self.live, slot / "original")
        _swap(slot / "next", self.live)
        self._launch(target)

    def validate(self, job, version):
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
            self._sealed(self._slot(job), self._slot(job) / "original")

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

    def discard_candidate(self, job):
        slot = self._slot(job)
        original = slot / "original"
        if original.exists():
            if self.child is not None and self.child.poll() is not None:
                self._check_port()
                self.child = self.running = None
            if self.running and self.running != self.current():
                if self._control("check")["live"] or not self._stop_idle():
                    raise RuntimeError("uncertain writes")
            if _data(self.root / "active.json").get("checkpoint") == job:
                pending = self._pending(job)
                if self.running or writer_active(self.root):
                    raise RuntimeError("candidate has a writer")
                # Return the launcher pointer before moving files. The restoring journal
                # makes either ordering recoverable when the supervisor itself is interrupted.
                atomic(self.root / "active.json", json.dumps(pending["active"]).encode())
            self._sealed(slot, original)
            if self.live.exists():
                _swap(self.live, slot / "rejected")
            _swap(original, self.live)
        if not self.live.is_dir():
            raise RuntimeError("missing previous data")
        pending = admission.blocked(self.root, self.internal)
        if pending:
            if self._pending(job)["active"] != _data(self.root / "active.json"):
                raise ValueError("activation mismatch")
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
