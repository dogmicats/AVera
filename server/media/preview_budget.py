"""Fail-closed core for explicitly bounded preview providers.

This module cannot resolve a URL or open a mount. The adapter must already have
a revision-bound, self-contained keyframe range and enforce a single request,
no redirects, no retries, no transparent decoding and a real I/O deadline.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import math
import os
import stat
from pathlib import Path
import re
import sqlite3
import time
import uuid

from server.providers.source_facts import fingerprint


class Deferred(Exception):
    """Contains only a public reason, never a source name or URL."""


@dataclass(frozen=True)
class Limit:
    requests: int
    bytes: int
    per_file: int
    per_read: int
    interval: int
    timeout: int

    def validate(self):
        if not all(type(v) is int and v > 0 for v in vars(self).values()):
            raise Deferred("limits")
        if not (self.per_file <= self.requests <= 1000 and self.per_read <= self.bytes
                and self.per_read <= 4 * 1024**2 and self.bytes <= 2**30 and self.timeout <= 30):
            raise Deferred("limits")


@dataclass(frozen=True)
class Frame:
    provider: str
    account: str
    revision: str
    size: int
    offset: int
    length: int
    at_ms: int

    def check(self, limits):
        limits.validate()
        if not all(isinstance(x, str) and re.fullmatch("[a-f0-9]{64}", x)
                   for x in (self.provider, self.account, self.revision)):
            raise Deferred("identity")
        if (any(type(x) is not int for x in (self.size, self.offset, self.length, self.at_ms))
                or self.at_ms < 0 or self.offset < 0 or self.offset + self.length > self.size
                or not 0 < self.length <= limits.per_read
                or self.length * limits.per_file >= self.size):
            raise Deferred("range")


class Budget:
    """Reserve full cost before I/O. An interrupted attempt retains its reservation."""

    def __init__(self, path: Path):
        self.path = path.absolute()
        if path.resolve() != path.absolute() or path.is_symlink() or path.exists() and path.stat().st_nlink != 1:
            raise Deferred("limits")
        with self._locked() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS charges(
                id TEXT PRIMARY KEY, pool TEXT, revision TEXT, at_ms INTEGER, started INTEGER,
                reserved INTEGER, actual INTEGER, outcome TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS charges_pool ON charges(pool,started)")
            db.execute("""CREATE TABLE IF NOT EXISTS accounts(
                pool TEXT PRIMARY KEY, budget TEXT, until_sec INTEGER, failures INTEGER, reason TEXT)""")

            interrupted = [row[0] for row in db.execute(
                "SELECT DISTINCT pool FROM charges WHERE outcome='running'")]
        for pool in interrupted:
            try:
                with self._lease(pool), self._locked() as db:
                    changed = db.execute("UPDATE charges SET outcome='interrupted' "
                                         "WHERE pool=? AND outcome='running'", (pool,)).rowcount
                    if changed:
                        # The writer exited without accounting for the final bytes.
                        # Keep the full reservation and require a new provider check.
                        db.execute("UPDATE accounts SET reason='paused' WHERE pool=?", (pool,))
            except Deferred:
                continue

    @contextmanager
    def _lease(self, pool):
        # Separate from the SQLite transaction so a pause or a second provider
        # can proceed while the adapter waits for a bounded read. OS locks die
        # with the owner; elapsed time is never evidence an old reader stopped.
        if not re.fullmatch("[a-f0-9]{64}", pool):
            raise Deferred("limits")
        home = self.path.with_suffix(".guards")
        home.mkdir(exist_ok=True, mode=0o700)
        target = home / pool
        if home.resolve() != home or home.is_mount() or target.is_symlink() or target.resolve() != target:
            raise Deferred("limits")
        with self._locked():
            if not target.exists() and sum(1 for _ in home.iterdir()) >= 256:
                raise Deferred("storage")
            descriptor = os.open(target, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(descriptor, "r+b") as handle:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_size > 1 or info.st_nlink != 1
                    or not os.path.samestat(target.lstat(), info)):
                raise Deferred("limits")
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Deferred("busy") from None
            yield

    @contextmanager
    def _locked(self):
        db = sqlite3.connect(self.path, timeout=2)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA max_page_count=16384")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _pool(frame):
        return fingerprint(frame.provider, frame.account)

    def _begin(self, f, limits):
        pool = self._pool(f)
        now = math.ceil(time.time())
        token = uuid.uuid4().hex
        policy = fingerprint(vars(limits))
        with self._locked() as db:
            db.execute("DELETE FROM charges WHERE started < ? AND outcome != 'running'", (now - 86401,))
            db.execute("INSERT OR IGNORE INTO accounts VALUES(?,?,0,0,'')", (pool, policy))
            old, until, reason = db.execute(
                "SELECT budget,until_sec,reason FROM accounts WHERE pool=?", (pool,)).fetchone()
            if old != policy:
                raise Deferred("limits")
            if until >= now or reason in {"authorization", "paused"}:
                raise Deferred(reason or "cooldown")
            count, used, recent, active = db.execute(
                """SELECT count(*),coalesce(sum(reserved),0),max(started),sum(outcome='running')
                   FROM charges WHERE pool=?""", (pool,)).fetchone()
            if active or (recent and now - recent <= limits.interval):
                raise Deferred("busy")
            if count >= limits.requests or used + f.length > limits.bytes:
                raise Deferred("quota")
            per_file, same = db.execute(
                "SELECT count(*),sum(at_ms=? AND outcome='read') FROM charges WHERE pool=? AND revision=?",
                (f.at_ms, pool, f.revision)).fetchone()
            # Varying range sizes and multiple libraries must not read a
            # whole small resource in disjoint segments under different plans.
            previous = db.execute("SELECT coalesce(sum(reserved),0) FROM charges "
                                  "WHERE pool=? AND revision=?", (pool, f.revision)).fetchone()[0]
            if same or per_file >= limits.per_file or previous + f.length >= f.size:
                raise Deferred("sampled")
            db.execute("INSERT INTO charges VALUES(?,?,?,?,?,?,0,'running')",
                       (token, pool, f.revision, f.at_ms, now, f.length))
        return token

    def _finish(self, f, token, count, reason, wait):
        pool = self._pool(f)
        with self._locked() as db:
            failures = db.execute("SELECT failures FROM accounts WHERE pool=?", (pool,)).fetchone()[0]
            failures = 0 if reason in ("read", "withdrawn") else failures + 1
            if reason == "limited":
                wait = max(900, wait)
            elif reason == "authorization":
                wait = 0
            elif failures:
                wait = min(3600, 60 * 2 ** min(failures, 5))
            db.execute("UPDATE charges SET actual=?,outcome=? WHERE id=? AND outcome='running'",
                       (count, reason, token))
            db.execute("UPDATE accounts SET until_sec=max(until_sec,?),reason=?,failures=? WHERE pool=?",
                       (math.ceil(time.time()) + wait, "paused" if failures >= 3 else reason, failures, pool))

    def read(self, frame, limits, *, permitted, reader):
        """permitted must recheck the library grant, revision, membership and foreground work."""
        frame.check(limits)
        if getattr(reader, "enforces_bounds", False) is not True or permitted(frame) is not True:
            raise Deferred("withdrawn")
        with self._lease(self._pool(frame)):
            return self._read_locked(frame, limits, permitted, reader)

    def _read_locked(self, frame, limits, permitted, reader):
        token = self._begin(frame, limits)
        deadline = time.monotonic() + limits.timeout
        consumed = bytearray()
        outcome, wait = "unavailable", 0

        def guard():
            if permitted(frame) is not True:
                raise Deferred("withdrawn")
            if time.monotonic() >= deadline:
                raise Deferred("timeout")

        try:
            guard()
            with reader.once(frame, deadline) as response:
                # A pause that races the headers does not cancel a provider's
                # instruction to stop or extend the wait across this account.
                if response.status in (401, 403):
                    raise Deferred("authorization")
                if response.status == 429:
                    wait = response.retry_after_seconds
                    if type(wait) is not int or not 0 <= wait < 2**40:
                        wait = 0
                        raise Deferred("paused")
                    raise Deferred("limited")
                guard()
                if (response.status != 206 or response.revision != frame.revision
                        or response.extent != (frame.offset, frame.offset + frame.length - 1, frame.size)
                        or response.length != frame.length or response.content_type not in ("video/mp4", "video/mp2t")
                        or response.encoding != "identity"):
                    raise Deferred("range")
                while len(consumed) < frame.length:
                    guard()
                    take = min(32768, frame.length - len(consumed))
                    data = response.read(take)
                    if not isinstance(data, bytes) or not 0 < len(data) <= take:
                        raise Deferred("range")
                    consumed.extend(data)
            guard()
            outcome = "read"
            return bytes(consumed)
        except Deferred as err:
            outcome = str(err) if str(err) in {
                "paused", "limited", "authorization", "range", "withdrawn", "timeout"} else "unavailable"
            raise Deferred(outcome) from None
        except TimeoutError:
            outcome = "timeout"
            raise Deferred(outcome) from None
        except Exception:
            raise Deferred("unavailable") from None
        finally:
            self._finish(frame, token, len(consumed), outcome, wait)
