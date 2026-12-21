"""Owner-bound discovery using the existing plugin job and its selected cadence.

Nothing here may enqueue a transfer or fire a user-choice event. A single
verified page set is journaled locally before applying any work. The next
ordinary or explicit sync resumes it, then accounts for the newer snapshot.
"""
from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import time
from collections import defaultdict
from contextlib import contextmanager

from server.downloads import action_user, review_scope
from server.downloads.editions import source_marks
from server.ingest import source_changes as changes, source_snapshot as snapshot, work_records as works
from server.ingest.inventory import source_condition

log = logging.getLogger(__name__)
LEASE = 300


def _now():
    return int(time.time())


class Busy(Exception):
    """Another invocation already owns this source."""


class Revoked(Exception):
    """Re-check the plugin and the account instead of applying an old snapshot."""


def _current(c, source):
    row = c.execute("SELECT * FROM work_sync_sources WHERE scope=? AND user_id=?",
                    (source.scope, source.owner)).fetchone()
    return dict(row) if row else {}


def _active(host, c, source):
    owner = works.account(c, source.owner)
    if (not owner or owner["role"] != "admin" or not works.can_archive(owner)
            or host._schedule_handlers.get(source.job, {}).get("work_source") is not source):
        return False
    if not c.execute("SELECT 1 FROM plugin_registry WHERE plugin_id=? AND enabled=1 AND status='loaded'",
                     (source.plugin,)).fetchone():
        return False
    return bool(c.execute("SELECT 1 FROM caretaker_jobs WHERE job_id=? AND category='plugin' AND enabled=1 "
                          "AND NOT EXISTS (SELECT 1 FROM pool_channels WHERE channel=? AND enabled=0)",
                          (source.job, changes.CHANNEL)).fetchone())


@contextmanager
def _transaction(host, source, token, *, acquire=False):
    with host._installation_lock, host.db.user_db() as c:
        c.execute("PRAGMA busy_timeout=650")
        c.execute("BEGIN IMMEDIATE")
        if not _active(host, c, source):
            raise Revoked
        if acquire:
            c.execute("INSERT OR IGNORE INTO work_sync_sources(scope,user_id,plugin_id,job_id,origin) "
                      "VALUES(?,?,?,?,?)", (source.scope, source.owner, source.plugin, source.job, source.origin))
        state = _current(c, source)
        if (not state or state["origin"] != source.origin or state["job_id"] != source.job
                or state["plugin_id"] != source.plugin):
            raise Revoked
        previous, _, expiry = state["last_job"].partition(".")
        if acquire:
            if previous and int(expiry or 0) >= _now():
                raise Busy
        elif previous != token:
            raise Revoked
        c.execute("UPDATE work_sync_sources SET last_job=? WHERE scope=?",
                  (f"{token}.{_now()+LEASE}", source.scope))
        yield c, state


def _release(host, source, token):
    with host.db.user_db() as c:
        c.execute("UPDATE work_sync_sources SET last_job='' WHERE scope=? AND last_job LIKE ?",
                  (source.scope, token + ".%"))


def _classify(host, source, rows):
    # Review callbacks only run before the writer lock. Re-read local choices,
    # hidden/private status, rights and exact visible editions at commit.
    keys = [row["key"] for row in rows if not row.get("absent") and not row["key"].startswith("?")]
    return {"history": host.review_history(source.owner, keys), "keys": works.dumps(keys)}


def _files(cat, facts):
    keys = facts["keys"]
    table = " IN (SELECT value FROM json_each(?))"
    facts["catalog"] = {r[0] for r in cat.execute("SELECT canonical_key FROM catalog_items WHERE canonical_key"
                                               + table, (keys,))}
    facts["denied"] = {r[0] for r in cat.execute(
        "SELECT DISTINCT i.canonical_key FROM catalog_items i JOIN group_members m ON m.item_id=i.id "
        "JOIN smart_groups g ON g.id=m.group_id WHERE g.visibility_mode='private' AND i.canonical_key"+table, (keys,))}
    visible, args = source_condition(None)
    inventory = defaultdict(list)
    for r in cat.execute("SELECT i.canonical_key,cs.* FROM catalog_items i JOIN catalog_sources cs ON i.id=cs.item_id "
                         "WHERE i.canonical_key"+table+" AND "+visible, (keys, *args)):
        inventory[r["canonical_key"]].append(set(source_marks(r)))
    facts["inventory"] = inventory


def _pending(rows):
    batch = []
    size = 0
    for row in rows:
        amount = len(works.dumps(row).encode())
        if amount > 1024 * 1024:
            raise snapshot.Incomplete()
        if batch and (len(batch) == changes.BATCH or size + amount > 1024 * 1024):
            yield changes.pack(batch)
            batch, size = [], 0
        size += amount
        batch.append(row)
    if batch:
        yield changes.pack(batch)


def _stage(host, source, token, rows, batch, previous):
    old = {}
    with host.db.user_db() as c:
        for r in c.execute(
                "SELECT e.*,o.canonical_key IS NOT NULL AS present,p.id AS archive,"
                "EXISTS(SELECT 1 FROM subscription_pool_items i WHERE i.user_id=? AND "
                "i.canonical_key=e.canonical_key) AS linked FROM work_sync_entries e "
                "LEFT JOIN work_origins o ON o.user_id=? AND o.canonical_key=e.canonical_key AND o.channel=? "
                "AND o.origin=? LEFT JOIN personal_works p ON p.user_id=? AND p.canonical_key=e.canonical_key "
                "WHERE e.scope=?", (source.owner, source.owner, changes.CHANNEL, source.origin,
                                    source.owner, source.scope)):
            old[r["canonical_key"]] = r
    todo = []
    at = batch["source_ok_at"]
    for key, row in rows.items():
        prior = old.get(key)
        if prior and prior["fingerprint"] == row["fingerprint"] and not prior["missing_since"]:
            if prior["outcome"] == "identity":
                continue
            if prior["outcome"] in ("ignored", "denied"):
                # Never let an old hold expire into the review queue on a replay.
                continue
            if (prior["present"] and prior["archive"] and prior["linked"]
                    and (prior["losses"] == "{}" or at <= previous["complete"] or batch["delta"])):
                continue
        row["historical"] = not previous["complete"] or bool(
            row["changed"] and row["changed"] < previous["complete"] and not prior)
        if prior and row["fingerprint"] == prior["fingerprint"]:
            row["historical"] = bool(prior["historical"])
        # A new offer on an old film sorts by source change, not the release
        # date, nor the wall clock at which a historical repair happened.
        row["changed"] = row["changed"] or (prior["changed"] if prior else at)
        if prior and row["fingerprint"] != prior["fingerprint"] and row["changed"] <= prior["changed"]:
            row["changed"] = at
        todo.append(row)
    if not batch["delta"]:
        for key, row in old.items():
            if (key not in rows and row["outcome"] != "withdrawn"
                    and row["missing_since"] < at):
                todo.append(dict(key=key, absent=True))
    todo.sort(key=lambda r: (-r.get("changed", 0), r["key"]))
    chunks = list(_pending(todo))
    if sum(map(len, chunks)) > snapshot.MAX_BYTES:
        raise snapshot.Incomplete()
    stats = dict(batch, revision=source.revision, created=0, associated=0, repaired_count=0,
                 new_count=0, undo_bytes=0, processed=0, changes=len(todo), pages=len(chunks),
                 unchanged_count=len(rows) - sum(not r.get("absent") for r in todo))
    with _transaction(host, source, token) as (c, state):
        if (state["progress"] != "{}" or state["generation"] != previous["generation"]
                or state["complete"] > at):
            raise Revoked
        if chunks:
            c.execute("DELETE FROM work_sync_undo WHERE scope=?", (source.scope,))
            c.executemany("INSERT INTO work_sync_pending VALUES(?,?,?)",
                          ((source.scope, i, blob) for i, blob in enumerate(chunks)))
        c.execute("UPDATE work_sync_sources SET progress=?,health='restoring',upstream=?,observed=?,returned=?,"
                  "retry_at=0 WHERE scope=?", (works.dumps(stats), at, batch["observed_at"], _now(), source.scope))


def _finish(c, source, stats):
    counts = dict(c.execute("SELECT outcome,count(*) FROM work_sync_entries WHERE scope=? GROUP BY outcome",
                            (source.scope,)))
    total, offers, held = c.execute(
        "SELECT count(*),coalesce(sum(link_count),0),coalesce(sum(held),0) FROM work_sync_entries "
        "WHERE scope=? AND missing_since=0", (source.scope,)).fetchone()
    stats.update(visible_count=sum(counts.get(k, 0) for k in ("visible", "owned", "tracking")),
                 held_link_count=held, offers=offers, counts=counts)
    now = _now()
    if stats["processed"] != stats["changes"] or stats["pages"]:
        raise snapshot.Incomplete()
    if not stats["delta"] and total != stats["total"]:
        raise snapshot.Incomplete()
    c.execute("UPDATE work_sync_sources SET complete=?,imported=?,health='ok',expires=?,snapshot=?,total=?,"
              "refresh_after=CASE WHEN ? > refresh_after THEN 0 ELSE refresh_after END,"
              "progress='{}',receipt=?,generation=generation+1 WHERE scope=?",
              (stats["source_ok_at"], now, stats["expires"], stats["snapshot"], total,
               stats["source_ok_at"], works.dumps(stats), source.scope))
    return stats


def _resume(host, source, token, stop):
    while True:
        if stop and stop.is_set():
            raise InterruptedError
        with host.db.user_db() as c:
            item = c.execute("SELECT ordinal,payload FROM work_sync_pending WHERE scope=? ORDER BY ordinal LIMIT 1",
                             (source.scope,)).fetchone()
        if not item:
            with _transaction(host, source, token) as (c, state):
                stats = json.loads(state["progress"])
                if stats.get("revision") != source.revision:
                    raise Revoked
                return _finish(c, source, stats)
        rows = changes.unpack(item["payload"])
        facts = _classify(host, source, rows)
        with _transaction(host, source, token) as (c, state), host.db.catalog_db() as cat:
            stats = json.loads(state["progress"])
            if stats.get("revision") != source.revision:
                raise Revoked
            cat.execute("PRAGMA busy_timeout=450")
            cat.execute("BEGIN IMMEDIATE")
            _files(cat, facts)
            changes.apply_batch(c, source, rows, facts, stats, changes.stamp(_now()))
            stats["processed"] += len(rows)
            stats["pages"] -= 1
            changed = c.execute("DELETE FROM work_sync_pending WHERE scope=? AND ordinal=?",
                                (source.scope, item["ordinal"]))
            if not changed.rowcount:
                raise Revoked
            c.execute("UPDATE work_sync_sources SET progress=?,health='restoring' WHERE scope=?",
                      (works.dumps(stats), source.scope))
        # Give short user actions and in-flight transfers the next writer turn.
        time.sleep(.004)


def _report(host, source, token, status, retry_at=0):
    with _transaction(host, source, token) as (c, _):
        c.execute("UPDATE work_sync_sources SET health=?,returned=?,retry_at=?,"
                  "refresh_after=CASE WHEN ? IN ('verification_required','cache_only') "
                  "THEN max(upstream,refresh_after) ELSE refresh_after END WHERE scope=?",
                  (status, _now(), retry_at, status, source.scope))


def run(host, source, *, stop=None, companion=None):
    """Read once; resume an interrupted page set before consuming anything newer."""
    if action_user(source.owner) != source.owner:
        raise PermissionError("请使用订阅此来源的账号。")
    token = secrets.token_hex(16)
    acquired = False
    result = None
    try:
        with _transaction(host, source, token, acquire=True) as (_, initial):
            acquired = True
        # A previously registered poll may also serve unrelated subscriptions.
        # Keep that callback on its original cadence, never replay it per page.
        if companion:
            companion()
        if initial["retry_at"] > _now():
            return dict(ok=False, status=initial["health"])
        asked = snapshot.request(initial, _now())
        if initial["progress"] != "{}":
            asked.update(mode="full", cursor="")
        with review_scope():
            raw = source.reader(dict(asked))
        rows, receipt = snapshot.validate(source, raw, initial, asked, _now())
        if initial["progress"] != "{}":
            finished = _resume(host, source, token, stop)
            if finished["snapshot"] == receipt["snapshot"] and finished["source_ok_at"] == receipt["source_ok_at"]:
                return dict(ok=True, **finished)
            with host.db.user_db() as c:
                initial = _current(c, source)
        _stage(host, source, token, rows, receipt, initial)
        return dict(ok=True, **_resume(host, source, token, stop))
    except Busy:
        return dict(ok=False, status="restoring", busy=True)
    except Revoked:
        return dict(ok=False, status="blocked")
    except InterruptedError:
        return dict(ok=False, status="restoring")
    except snapshot.Incomplete as exc:
        result = dict(ok=False, status=exc.status, retry_at=exc.retry_at)
    except (OSError, sqlite3.Error) as exc:
        log.info("Source temporarily unavailable (%s)", type(exc).__name__)
        result = dict(ok=False, status="offline")
    except Exception as exc:
        log.warning("Source data could not be confirmed (%s)", type(exc).__name__)
        result = dict(ok=False, status="partial")
    finally:
        if acquired:
            try:
                if result is not None:
                    _report(host, source, token, result["status"], result.get("retry_at", 0))
            except (Revoked, sqlite3.Error):
                log.info("Source status changed before the check finished")
            finally:
                _release(host, source, token)
    return result


def run_schedule(host, entry, *, stop=None):
    legacy_failed = False
    def companion():
        nonlocal legacy_failed
        try:
            other = entry["fn"]()
            if isinstance(other, dict):
                legacy_failed = other.get("ok") is False or bool(other.get("errors"))
        except Exception as exc:
            log.warning("Companion subscription unavailable (%s)", type(exc).__name__)
            legacy_failed = True
    result = run(host, entry["work_source"], stop=stop, companion=companion)
    # No raw resource, cursor, identifier, scope digest or plugin response is
    # stored in general-purpose task logs or passed to a web notification.
    if result.get("busy"):
        return {"ok": False, "busy": True, "summary": "正在同步，稍后可查看结果。"}
    if stop and stop.is_set():
        return {"ok": False, "interrupted": True, "summary": "已保存进度，下次同步会继续。"}
    if not result["ok"] or legacy_failed:
        return {"ok": False, "summary": "部分来源未完成同步，原有作品已保留。"}
    added, fixed = result["new_count"], result["repaired_count"]
    return dict(ok=True, summary=f"新增 {added} 部，补齐 {fixed} 部。", affected=added + fixed)
