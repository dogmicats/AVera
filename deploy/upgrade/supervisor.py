"""Offline, installer-owned upgrade journal. There is deliberately no shell or HTTP endpoint here.

The **installer** owns a private state directory, immutable releases, and the exclusive
process lock. Runtime.fence must persist across power loss and exclude all writers.
A candidate operates only on its own copy until the journal commits its selection.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .windows import NightWindow


@dataclass(frozen=True)
class Release:
    artifact: Path
    manifest: bytes
    signature: bytes

    def check(self, key: Ed25519PublicKey, arch: str, target: str, current: str, *, rollback=False) -> None:
        key.verify(self.signature, self.manifest)
        desc = json.loads(self.manifest)
        required = {"product", "arch", "target", "from", "expires"}
        if (set(desc) not in (required, required | {"version", "notes", "format", "schema"})
                or desc["product"] != "AVera" or desc["arch"] != arch
                or desc["target"] != target or type(desc["from"]) is not list
                or not rollback and current not in desc["from"] or type(desc["expires"]) is not int
                or desc["expires"] <= time.time()):
            raise ValueError("incompatible")
        if not self.artifact.is_file() or self.artifact.resolve() != self.artifact:
            raise ValueError("unavailable")
        digest = hashlib.sha256()
        with self.artifact.open("rb") as src:
            for piece in iter(lambda: src.read(1024 * 1024), b""):
                digest.update(piece)
        if digest.hexdigest() != target:
            raise ValueError("artifact")


class Runtime(Protocol):
    """No client supplied commands. All operations keyed by installer-owned opaque IDs."""

    def authorized(self, owner: int, target: str) -> bool: ...
    def current(self) -> str: ...
    def rehearse(self, job: str, target: str) -> None: ...
    def activity(self) -> dict[str, int]: ...
    def fence(self, job: str) -> bool | None: ...
    def snapshot(self, job: str, current: str) -> None: ...
    def trial(self, job: str, target: str) -> None: ...
    def validate(self, job: str, version: str) -> None: ...
    def check_restore_port(self, job: str, previous: str, target: str) -> None: ...
    def restore_space_ready(self, job: str) -> bool: ...
    def discard_candidate(self, job: str) -> None: ...
    def serve(self, job: str, version: str) -> None: ...


_KINDS = {"playback", "transfer", "receipt", "generation", "maintenance", "unknown"}
_TERMINAL = {"cancelled", "failed", "restored", "complete"}
_CANCELLABLE = {"scheduled", "waiting", "preparing"}
_DIGEST = re.compile("[0-9a-f]{64}")


class PortInUse(OSError):
    """Only a bind collision on the paired application's listening address."""


class TrialTimeout(TimeoutError):
    """Only the paired runtime can report a timed-out, still unadmitted trial."""

    def __init__(self, *, checking):
        self.stage = "validation_timeout" if checking else "startup_timeout"
        super().__init__(self.stage)


class RestoreSpace(OSError):
    """Failed to move the verified original back. Both directories are still in place."""


def recovery_wait(job):
    if job and job["state"] == "restoring":
        reason = json.loads(job["reason"])
        if reason == {"port": 1}:
            return "port"
        if reason.get("recovery_space") == 1:
            return "recovery_space"
    return ""


class Deferred(Exception):
    """Transport is temporarily unavailable or data is still arriving."""

    def __init__(self, reason, *, seconds=0, received=0, total=0, shortfall=0):
        super().__init__(reason)
        self.reason = {reason: 1, "received": received, "total": total,
                       "until": int(time.time()) + seconds if seconds else 0}
        if shortfall > 0:
            self.reason["shortfall"] = int(shortfall)


class _StaleJob(RuntimeError):
    """A different administrator action won the journal transaction."""


class Supervisor:
    def __init__(self, state: Path, instance: str, key: Ed25519PublicKey, arch: str,
                 releases: dict[str, Release], runtime: Runtime):
        if not state.is_dir() or state.resolve() != state or not instance:
            raise ValueError("installation")
        self.instance, self.key, self.arch = instance, key, arch
        self.releases, self.runtime = dict(releases), runtime
        self.obtain = None
        self.path = state / "upgrade.sqlite"
        with self._write() as db:
            db.execute("CREATE TABLE IF NOT EXISTS installation(id INTEGER PRIMARY KEY CHECK(id=1), name TEXT)")
            db.execute("INSERT OR IGNORE INTO installation VALUES (1,?)", (instance,))
            if db.execute("SELECT name FROM installation").fetchone()[0] != instance:
                raise ValueError("instance")
            db.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, previous TEXT NOT NULL, target TEXT NOT NULL, owner INTEGER NOT NULL,
                state TEXT NOT NULL, reason TEXT NOT NULL, start INTEGER NOT NULL, stop INTEGER NOT NULL,
                updated INTEGER NOT NULL)""")

            columns = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
            if "schedule" not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN schedule TEXT")
            if "revision" not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")

    @contextmanager
    def _write(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _last(db):
        row = db.execute("SELECT * FROM jobs ORDER BY rowid DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def status(self):
        with self._write() as db:
            return self._last(db)

    def request(self, instance, owner, target, *, start=0, stop=0, nightly: NightWindow | None = None,
                expected: tuple[str, int] | None = None):
        """Authenticated installer adapter supplies principal and the server's approved UTC window."""
        if (instance != self.instance or type(owner) is not int or owner < 1 or not isinstance(target, str)
                or not _DIGEST.fullmatch(target) or target not in self.releases
                or not self.runtime.authorized(owner, target)):
            raise PermissionError()
        if nightly is not None:
            if not isinstance(nightly, NightWindow) or start or stop:
                raise ValueError("window")
            start, stop = nightly.bounds(time.time())
        if (type(start) is not int or type(stop) is not int
                or (start, stop) != (0, 0) and not (0 < start < stop and stop - start <= 86400)):
            raise ValueError("window")
        with self._write() as db:
            last = self._last(db)
            if last and last["state"] not in _TERMINAL:
                if last["target"] == target:
                    return last
                raise ValueError("busy")
            if expected is not None and expected != ((last["id"], last["revision"]) if last else ("", 0)):
                raise ValueError("changed")
            before = self.runtime.current()
            if not _DIGEST.fullmatch(before) or before == target:
                raise ValueError("version")
            db.execute("INSERT INTO jobs(id,previous,target,owner,state,reason,start,stop,updated,schedule) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (uuid.uuid4().hex, before, target, owner, "scheduled", "{}", start, stop, int(time.time()),
                        json.dumps(asdict(nightly)) if nightly else None))
            # Only finalized installer receipts can age out. No application data is deleted.
            db.execute("DELETE FROM jobs WHERE rowid NOT IN (SELECT rowid FROM jobs ORDER BY rowid DESC LIMIT 100)")
            return self._last(db)

    def _mark(self, job, state, reason=None):
        with self._write() as db:
            changed = db.execute("UPDATE jobs SET state=?,reason=?,updated=?,revision=revision+1 WHERE id=? AND state=? AND revision=?",
                                 (state, json.dumps(reason or {}), int(time.time()), job["id"], job["state"], job["revision"]))
            if not changed.rowcount:
                raise _StaleJob("state changed")
        job["state"] = state
        job["revision"] += 1

    def reschedule(self, instance, owner, job_id, revision, nightly: NightWindow | None):
        """Replace only this job's window. An explicit None requests the next idle opportunity."""
        with self._write() as db:
            job = self._last(db)
            if (instance != self.instance or not job or job["id"] != job_id or type(owner) is not int or owner < 1
                    or not self.runtime.authorized(owner, job["target"])):
                raise PermissionError()
            if (job["state"] not in {"scheduled", "waiting"} or type(revision) is not int
                    or job["revision"] != revision):
                raise ValueError("changed")
            if nightly is not None and not isinstance(nightly, NightWindow):
                raise ValueError("window")
            start, stop = nightly.bounds(time.time()) if nightly else (0, 0)
            db.execute("UPDATE jobs SET schedule=?,start=?,stop=?,updated=?,state='scheduled',"
                       "reason='{}',revision=revision+1 WHERE id=?",
                       (json.dumps(asdict(nightly)) if nightly else None, start, stop, int(time.time()), job_id))
            return self._last(db)

    def cancel(self, instance, owner, job_id, *, revision=None):
        job = self.status()
        if (instance != self.instance or not job or job["id"] != job_id
                or type(owner) is not int or not self.runtime.authorized(owner, job["target"])):
            raise PermissionError()
        if revision is not None and (type(revision) is not int or revision != job["revision"]):
            raise ValueError("changed")
        if job["state"] not in _CANCELLABLE:
            raise ValueError("handover")
        try:
            self._mark(job, "cancelled")
        except _StaleJob as exc:
            raise ValueError("changed") from exc

    def _check(self, job):
        target = job["target"]
        if (not self.runtime.authorized(job["owner"], target)
                or self.runtime.current() != job["previous"]):
            raise ValueError("changed")
        # An older release cannot have predicted a future package digest. A rollback uses
        # the signed forward edge, the exact local checkpoint and equal schema versions.
        reverse = getattr(self.runtime, "reverse_edge", None)
        self.releases[target].check(self.key, self.arch, target, job["previous"],
                                    rollback=bool(reverse and reverse(job["previous"], target)))

    def _busy(self):
        try:
            facts = self.runtime.activity()
            if set(facts) == _KINDS and all(type(v) is int and v >= 0 for v in facts.values()):
                return {kind: n for kind, n in facts.items() if n}
        except Exception:
            pass
        return {"unknown": 1}

    def _restore(self, job, *, cause=None):
        # Called only before commit. Old data and receipt ledger have never been replaced.
        waiting = recovery_wait(job)
        reason = json.loads(job["reason"]) if job["state"] == "restoring" else {}
        cause = waiting or reason.get("resumed") or cause
        if cause not in ("port", "recovery_space", "validation_timeout", "startup_timeout"):
            cause = "port" if reason.get("port_released") else ""
        try:
            if waiting:
                if waiting == "recovery_space" and time.time() < reason.get("until", 0):
                    return
                try:
                    self.runtime.check_restore_port(job["id"], job["previous"], job["target"])
                except PortInUse:
                    return  # Don't rewrite the journal or stage another copy on every poll.
                if waiting == "recovery_space" and not self.runtime.restore_space_ready(job["id"]):
                    return
            self._mark(job, "restoring", {"resumed": cause} if cause else None)
            try:
                self.runtime.discard_candidate(job["id"])
            except PortInUse:
                self._mark(job, "restoring", {"port": 1})
                return
            except RestoreSpace:
                self._mark(job, "restoring", {"recovery_space": 1, "until": int(time.time()) + 60})
                return
            self.runtime.validate(job["id"], job["previous"])
            self.runtime.serve(job["id"], job["previous"])
        except _StaleJob:
            raise
        except Exception:
            self._mark(job, "rescue")
        else:
            self._mark(job, "restored", {cause: 1} if cause else None)

    def tick(self):
        """An OS lock is released even if the supervisor loses power."""
        with self.path.with_suffix(".lock").open("a+b") as lease:
            lease.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return
            try:
                self._tick()
            except _StaleJob:
                return

    def _tick(self):
        job = self.status()
        if not job or job["state"] in _TERMINAL | {"rescue"}:
            return
        uid, target = job["id"], job["target"]
        def window_open():
            return not job["stop"] or job["start"] <= time.time() < job["stop"]

        if job["state"] in {"fencing", "snapshot", "trial", "restoring"}:
            self._restore(job)
            return
        if job["state"] in _CANCELLABLE:
            if job["schedule"] and time.time() >= job["stop"]:
                start, stop = NightWindow(**json.loads(job["schedule"])).bounds(time.time())
                with self._write() as db:
                    if not db.execute("UPDATE jobs SET start=?,stop=?,updated=?,state='waiting',"
                                      "reason=?,revision=revision+1 WHERE id=? AND revision=?",
                                      (start, stop, int(time.time()), json.dumps({"window": 1}),
                                       uid, job["revision"])).rowcount:
                        return
                    job = self._last(db)
            if not window_open():
                if job["state"] == "waiting" and json.loads(job["reason"]) == {"window": 1}:
                    return
                self._mark(job, "waiting", {"window": 1})
                return
            reason = json.loads(job["reason"])
            if reason.get("until", 0) > time.time():
                return
            busy = self._busy()
            if busy:
                if job["state"] == "waiting" and json.loads(job["reason"]) == busy:
                    return
                self._mark(job, "waiting", busy)
                return
            self._mark(job, "preparing")
            try:
                if self.obtain and target in self.releases and not self.releases[target].artifact.exists():
                    if (not self.runtime.authorized(job["owner"], target)
                            or self.runtime.current() != job["previous"]):
                        raise ValueError("changed")
                    def available():
                        latest = self.status()
                        return (latest and latest["id"] == uid and latest["revision"] == job["revision"]
                                and window_open() and not self._busy())
                    self.obtain(self.releases[target], available=available)
                    if not available():
                        self._mark(job, "waiting", self._busy() or {"handover": 1})
                        return
                self._check(job)
                self.runtime.rehearse(uid, target)
                self._check(job)
            except Deferred as deferred:
                self._mark(job, "waiting", deferred.reason)
                return
            except Exception:
                self._mark(job, "failed", {"preflight": 1})
                return
            busy = self._busy()
            if busy or not window_open():
                self._mark(job, "waiting", busy or {"window": 1})
                return
            self._mark(job, "fencing")
            try:
                # A pre-fence rejection is strictly before closing admission.
                # Once the runtime starts draining, failure must use recovery.
                try:
                    fenced = self.runtime.fence(uid)
                except Deferred as deferred:
                    if not (deferred.reason.get("deployment") or deferred.reason.get("recovery_write")):
                        raise
                    self._mark(job, "waiting", deferred.reason)
                    return
                if fenced is False:
                    self._mark(job, "waiting", {"handover": 1})
                    return
                self._check(job)
                if self._busy() or not window_open():
                    self.runtime.serve(uid, job["previous"])
                    self._mark(job, "waiting", {"handover": 1})
                    return
                self._mark(job, "snapshot")
                self.runtime.snapshot(uid, job["previous"])
                self._mark(job, "trial")
                self.runtime.trial(uid, target)
                self.runtime.validate(uid, target)
                self._check(job)
                if self._busy() or not window_open():
                    raise RuntimeError("changed")
            except TrialTimeout as exc:
                self._restore(job, cause=exc.stage)
                return
            except Exception:
                self._restore(job)
                return
            self._mark(job, "committed")
        if job["state"] != "committed":
            raise RuntimeError("journal")
        # After commit a client may already have written. Restore only when the
        # independent launcher proves this exact candidate never opened admission.
        try:
            self.runtime.serve(uid, target)
        except Exception:
            try:
                live = getattr(self.runtime, "admitted", None)
                delivered = live is not None and live(uid, target) is True
            except Exception:
                delivered = False
            if delivered:
                self._mark(job, "complete")
                return
            try:
                proof = getattr(self.runtime, "unadmitted", None)
                unopened = proof is not None and proof(uid, job["previous"], target) is True
            except Exception:
                unopened = False
            if unopened:
                self._restore(job)
            else:
                self._mark(job, "rescue")
        else:
            self._mark(job, "complete")
