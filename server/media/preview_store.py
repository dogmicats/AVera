"""Private, bounded permission and frame store. Nothing is created by unconfigured browsers."""
from __future__ import annotations

import math
from pathlib import Path
import secrets
import sqlite3
import time

from server.providers.source_facts import fingerprint
from .preview_budget import Budget, Deferred

# A shared pool of owner-only JPEGs. No raw video, provider URL, or viewing history.
MAX_CACHE = 24 * 1024**2
MAX_IMAGE = 256 * 1024
RECIPE = 1


def source_key(owner, library):
    return fingerprint("preview-library", owner, library)


def frame_key(source, frame):
    return fingerprint("preview-frame", RECIPE, source.owner, source.pool, frame.revision, frame.at_ms)


def peek(db, slot):
    if db is None:
        return None
    return db.execute("SELECT * FROM choices WHERE slot=?", (slot,)).fetchone()


def allowed(db, slot, service, grant):
    row = peek(db, slot)
    return (row is not None and row["binding"] == service and row["nonce"] == grant
            and row["mode"] in ("light", "deep") and not row["paused"])


def revision(slot, service, row):
    return fingerprint(slot, service, row["nonce"] if row else "")


def usage(db, source):
    """Summarize the same rolling 24-hour request window as the reservation."""
    view = {"requests": 0, "bytes": 0, "reserved": 0, "completed": 0, "active": False, "until": 0}
    if db is None or source is None:
        return view, ""
    now = math.ceil(time.time())
    pool = source.pool
    row = db.execute("SELECT * FROM accounts WHERE pool=?", (pool,)).fetchone()
    if not row:
        return view, ""
    stats = db.execute(
        """SELECT count(*) AS requests, coalesce(sum(reserved),0) AS reserved,
           coalesce(sum(actual),0) AS consumed, max(outcome='running') AS active,
           max(started) AS latest, min(started) AS oldest FROM charges
           WHERE pool=? AND (started>=? OR outcome='running')""", (pool, now - 86401)).fetchone()
    view.update(requests=stats["requests"], bytes=stats["consumed"], reserved=stats["reserved"],
                active=bool(stats["active"]), until=row["until_sec"] if row["until_sec"] >= now and row["reason"] not in ("read", "withdrawn") else 0)
    view["completed"] = db.execute("SELECT count(*) FROM pictures WHERE pool=? AND created>=?",
                                   (pool, (now - 86401) * 1_000_000_000)).fetchone()[0]
    if row["budget"] != fingerprint(vars(source.limits)):
        return view, "limits"
    if row["reason"] in {"paused", "authorization"} or view["until"]:
        return view, row["reason"]
    if view["active"]:
        return view, "busy"
    if view["requests"] >= source.limits.requests or view["reserved"] >= source.limits.bytes:
        view["until"] = stats["oldest"] + 86402
        return view, "quota"
    if stats["latest"] and stats["latest"] + source.limits.interval >= now:
        view["until"] = stats["latest"] + source.limits.interval + 1
        return view, "interval"
    return view, ""


class Store(Budget):
    def __init__(self, path: Path):
        super().__init__(path)
        with self._locked() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS choices(
                slot TEXT PRIMARY KEY, binding TEXT, pool TEXT, auth TEXT, mode TEXT, paused INTEGER,
                nonce TEXT, enabled_since INTEGER, reason TEXT, updated INTEGER)""")
            c.execute("""CREATE TABLE IF NOT EXISTS pictures(
                id TEXT PRIMARY KEY, pool TEXT, created INTEGER, at_ms INTEGER, content BLOB)""")
            c.execute("""CREATE TABLE IF NOT EXISTS foreground(
                pool TEXT PRIMARY KEY, until_sec INTEGER)""")
            c.execute("CREATE INDEX IF NOT EXISTS pictures_age ON pictures(created)")

    def reading(self):
        """Only for short status snapshots. Never keep this handle open during a range read."""
        from contextlib import closing
        conn = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=1)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("BEGIN")
        return closing(conn)

    def reconcile(self, by_slot):
        with self._locked() as db:
            for row in db.execute("SELECT slot,binding FROM choices WHERE mode!='off' AND binding!=''").fetchall():
                if by_slot.get(row["slot"]) != row["binding"]:
                    db.execute("UPDATE choices SET binding='',paused=1,nonce=?,reason='changed' WHERE slot=?",
                               (secrets.token_hex(16), row["slot"]))

    def choose(self, slot, binding, source, expected, action):
        now = time.time_ns()
        with self._locked() as db:
            old = peek(db, slot)
            if revision(slot, binding, old) != expected:
                raise Deferred("changed")
            if action == "off":
                if not old or old["mode"] == "off":
                    raise Deferred("changed")
                db.execute("""UPDATE choices SET mode='off',paused=0,nonce=?,updated=?,reason=''
                              WHERE slot=?""", (secrets.token_hex(16), now, slot))
                return
            if action == "pause":
                if not old or old["mode"] == "off" or old["paused"]:
                    raise Deferred("changed")
                db.execute("UPDATE choices SET paused=1,nonce=?,updated=? WHERE slot=?",
                           (secrets.token_hex(16), now, slot))
                return
            if not source or not source.ranges:
                raise Deferred("provider")
            same = old and old["binding"] == binding
            if action == "resume":
                if not same or not old["paused"] or old["mode"] == "off":
                    raise Deferred("changed")
                action = old["mode"]
            if action not in {"light", "deep"} or (action == "deep" and source.depth < 2):
                raise Deferred("limits")
            account = db.execute("SELECT * FROM accounts WHERE pool=?", (source.pool,)).fetchone()
            # Changing the mode never resets a provider wait, counter or outstanding reservation.
            if account and account["budget"] != fingerprint(vars(source.limits)):
                raise Deferred("limits")
            if account and account["reason"] in ("authorization", "paused"):
                if (not old or old["pool"] != source.pool or old["auth"] == source.authorization
                        or account["until_sec"] >= math.ceil(time.time())):
                    raise Deferred("authorization")
                db.execute("UPDATE accounts SET reason='',failures=0 WHERE pool=?", (source.pool,))
            since = old["enabled_since"] if same and old["mode"] != "off" else now
            db.execute("INSERT OR REPLACE INTO choices VALUES(?,?,?,?,?,0,?,?,'',?)",
                       (slot, binding, source.pool, source.authorization, action, secrets.token_hex(16), since, now))

    def report(self, slot, grant, reason):
        with self._locked() as db:
            db.execute("UPDATE choices SET reason=? WHERE slot=? AND nonce=? AND reason!=?", (reason, slot, grant, reason))

    def connected(self, db, pool):
        return bool(db.execute("SELECT 1 FROM foreground WHERE pool=? AND until_sec>=?", (pool, time.time())).fetchone())

    def priority(self, until):
        # Lease only the pools already opted in, never individual viewing data.
        with self._locked() as db:
            now = math.ceil(time.time())
            if until < now:
                return
            db.execute("DELETE FROM foreground WHERE until_sec<?", (now,))
            db.execute("""INSERT INTO foreground SELECT DISTINCT pool,? FROM choices
                          WHERE mode!='off' AND paused=0 AND binding!=''
                          ON CONFLICT(pool) DO UPDATE SET until_sec=max(until_sec,excluded.until_sec)""",
                       (math.ceil(until),))

    @staticmethod
    def picture(db, source, frame, *, since, data=False):
        # An image produced before a new consent cannot be republished by a late reply.
        columns = "id,at_ms,created,content" if data else "id,at_ms,created"
        return db.execute(f"SELECT {columns} FROM pictures WHERE id=? AND created>=?",
                          (frame_key(source, frame), since)).fetchone()

    def publish(self, slot, binding, grant, source, frame, picture):
        if not 0 < len(picture) <= MAX_IMAGE:
            raise Deferred("image")
        with self._locked() as db:
            if not allowed(db, slot, binding, grant) or self.connected(db, source.pool):
                raise Deferred("withdrawn")
            used = db.execute("SELECT coalesce(sum(length(content)),0) FROM pictures").fetchone()[0]
            while used + len(picture) > MAX_CACHE:
                oldest = db.execute("SELECT id,length(content) FROM pictures ORDER BY created,id LIMIT 1").fetchone()
                if not oldest:
                    raise Deferred("storage")
                db.execute("DELETE FROM pictures WHERE id=?", (oldest[0],))
                used -= oldest[1]
            db.execute("INSERT OR REPLACE INTO pictures VALUES(?,?,?,?,?)",
                       (frame_key(source, frame), source.pool, time.time_ns(), frame.at_ms, picture))
            db.execute("UPDATE choices SET reason='' WHERE slot=?", (slot,))
