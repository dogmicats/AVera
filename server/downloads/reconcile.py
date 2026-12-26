"""Reconcile inventory independently of cloud receipts. Never invokes a receiver or reads a file."""
from __future__ import annotations

import datetime as dt
import json
import logging
import ntpath
import re
import sqlite3
import threading
import time
import unicodedata
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote

from server.db.canonical import is_domain_companion, is_junk_ad_video
from server.downloads import inboxes, observation, queue as q, retarget
from server.downloads.editions import source_marks
from server.downloads.links import file_marks, filename
from server.downloads.providers import BOUND, account, task_destination
from server.downloads.upgrades import key_for
from server.ingest.inventory import source_condition

log = logging.getLogger(__name__)
# Old database triggers enqueue pending rows as rule 1, including after upgrades.
# Advance the history cursor once and stamp 2 only after checking the evidence.
RULE = 2
WAIT = {
    "history": "原提交记录不完整，暂时无法确认是哪次请求。",
    "binding": "原网盘、账号或目录无法核实，请检查原连接和片库关联。",
    "access": "原授权或可见范围有变化，请核对访问权限。",
    "intent": "原文件或版本要求不明确，请核对所选资源。",
    "missing": "在原目录中还没找到对应的影片文件。",
    "identity": "作品编号有冲突，请核对原作品。",
    "earlier": "目前只找到提交前的文件，暂不能确认本次目标。",
    "version": "已找到同一作品，但没有一份文件同时符合这次选择的版本条件。",
    "name": "原目录的文件名与所选资源不一致。",
    "bytes": "文件大小与所选资源不符，或还不能核实完整大小。",
    "offline": "原文件暂时离线，恢复在线后会继续核对。",
    "conflict": "找到多份可能的文件，或有其他任务对应同一份文件，请先核对。",
    "retry": "片库暂时无法核实，稍后会自动再查。",
}


@dataclass(frozen=True)
class Result:
    reason: str
    item: int | None = None
    source: int | None = None
    evidence: str = ""


def _time(text):
    value = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError
    return value.timestamp()


def missing_issue(c, task):
    """Only age a verified, continuous run of completed cloud receipts."""
    if task["state"] != "downloaded":
        return "check_library"
    first = c.execute(
        "SELECT occurred_at FROM download_receipts WHERE task_id=? AND user_id=? AND state='downloaded' "
        "AND revision>COALESCE((SELECT MAX(revision) FROM download_receipts WHERE user_id=? AND task_id=? "
        "AND state!='downloaded'),0) ORDER BY revision LIMIT 1",
        (task["task_id"], task["user_id"], task["user_id"], task["task_id"])).fetchone()
    try:
        since = min(_time(task["updated_at"]), _time(first[0])) if first else _time(task["updated_at"])
    except (ValueError, TypeError, AttributeError, OverflowError):
        return "check_library"
    return "library_missing" if time.time() - since > 7200 else "check_library"


def _normalized(value):
    name = unicodedata.normalize("NFKC", value).casefold()
    name = re.sub(r"\.(?:mkv|mp4|mov|avi|wmv|webm|m4v|strm)$", "", name.strip())
    name = re.sub(r"(?:\s*[\[(]\s*\d+[pv](?:\s*\+\s*\d+[pv])*\s*[\])]|\s*\+?\s*\d+[pv])\s*$", "", name, flags=re.I)
    # Accept a release inside a quality-decorated folder, never a partial
    # title, episode prefix or a creator handle shared by unrelated releases.
    name = re.sub(r"[\W_]+(?:2160p|1080p|720p|4k|uhd|hd)[\W_]*$", "", name)
    return "".join(ch for ch in name if ch.isalnum())


def creator_sources(cat, task, roots, hidden, original, *, allow_earlier=False):
    """Look for a complete release name, never just a creator or a common word."""
    try:
        leaf = filename(task["uri"])
    except (ValueError, IndexError):
        return []
    names = {_normalized(leaf), _normalized(task["title"])}
    names = {name for name in names if len(name) >= 12 and not name.isdecimal()}
    by_key = {root["key"]: root for root in roots.values()}
    visible, args = source_condition(set(by_key))
    cutoff = task["created_at"]
    if allow_earlier and task["state"] == "downloaded" and any(len(name) >= 16 for name in names):
        try:
            cutoff = (dt.datetime.fromisoformat(cutoff.replace("Z", "+00:00")) - dt.timedelta(days=7)).isoformat()
        except (ValueError, TypeError, AttributeError):
            pass
    rows = cat.execute(
        "SELECT cs.id,cs.item_id,cs.library_key,cs.provider,cs.file_path,cs.file_size,cs.version_tags_json,"
        "cs.has_external_sub,cs.media_info_json,cs.created_at,i.title AS catalog_title,i.canonical_key "
        "FROM catalog_sources cs JOIN catalog_items i ON i.id=cs.item_id "
        "WHERE cs.is_online=1 AND (cs.file_size>0 OR cs.is_strm=1) AND cs.created_at>=? AND " + visible,
        (cutoff, *args))
    found = []
    for row in rows:
        if row["item_id"] in hidden or (original and row["item_id"] != original):
            continue
        root = by_key[row["library_key"]]["root"]
        if row["created_at"] < task["created_at"] and len(by_key) != 1:
            continue
        path = row["file_path"]
        folder, stem = ntpath.split(path)
        if (not inboxes._inside(path, root) or _PART.search(stem)
                or stem.lower().endswith((".part", ".partial", ".tmp", ".download", ".downloading",
                                          ".crdownload", ".td", ".aria2"))):
            continue
        labels = [_normalized(stem), _normalized(row["catalog_title"])]
        if inboxes._inside(folder, root):
            labels.append(_normalized(ntpath.basename(folder)))
        if row["created_at"] < task["created_at"] and not any(label in names and len(label) >= 16 for label in labels):
            continue
        if row["canonical_key"] == task["canonical_key"] or any(label in names for label in labels):
            found.append(row)
            if len(found) > 50:
                break
    if 1 < len(found) <= 50:
        folders = {(r["library_key"], ntpath.normcase(ntpath.normpath(ntpath.dirname(r["file_path"])))) for r in found}
        if len(folders) == 1 or len({r["item_id"] for r in found}) == 1:
            return [min(found, key=lambda r: (-int(r["file_size"] or 0), r["id"]))]
    return found


def _sent(c, task):
    """Use the reservation of this attempt, including after an owner-confirmed recovery."""
    uid, tid = task["user_id"], task["task_id"]
    events = retarget._current_attempt(c, uid, [tid], retarget._events(c, uid, [tid])).get(tid)
    if (not events or events[-1][:2] != (task["revision"], "needs_review")
            or task["issue"] in ("already_owned", "cancel_unknown", "cancel_pending")
            or task["legacy_order"] is not None or task["provider"] in ("pending", "bridge")):
        return None
    reserves = [v for v in events if v[2] == "reserve"]
    if not reserves:
        return None
    n, state, _ = reserves[-1]
    if state != "sending" or n < 2 or any(
            s not in ("submitted", "running", "needs_review") for i, s, _ in events if i > n):
        return None
    if not task["remote_id"] and any(
            s in ("submitted", "running") for i, s, _ in events if i > n):
        return None
    try:
        return _time(c.execute(
            "SELECT occurred_at FROM download_receipts WHERE user_id=? AND task_id=? AND revision=?",
            (uid, tid, n)).fetchone()[0])
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None


_NUMBER = re.compile(r"(?<![a-z0-9])[a-z]{2,9}-[0-9]{2,6}(?![a-z0-9])", re.I | re.ASCII)
_PART = re.compile(r"(?i)(?:sample|trailer|preview|预告|花絮|试看|合集|片段|(?:part|cd|disc)[._ -]*\d+)")


def _one_number(name, key):
    return _NUMBER.findall(name.upper()) == [key.upper()] and not _PART.search(name)


def _declared(uri, key=""):
    identity = q.resource_identity(uri)
    if identity.startswith("ed:"):
        raw = uri.split("|")[2]
        if re.search(r"%(?![a-f0-9]{2})", raw, re.I):
            raise ValueError
        name, size = unquote(raw, errors="strict"), int(identity.split(":")[1])
    elif identity.startswith("bt:"):
        fields = parse_qsl(uri[8:].split("#", 1)[0], max_num_fields=96,
                           keep_blank_values=True, errors="strict")
        names = [v for k, v in fields if k.lower() == "dn"]
        sizes = [v for k, v in fields if k.lower() == "xl"]
        if len(names) != 1 or len(sizes) > 1:
            raise ValueError
        name = names.pop()
        size = None
        if sizes:
            value = sizes.pop()
            if not re.fullmatch("[0-9]{1,20}", value) or int(value) <= 0:
                raise ValueError
            size = int(value)
    else:
        raise ValueError
    if (not name or name.strip() != name or ntpath.basename(name) != name or not name.isprintable()
            or name in (".", "..") or (not ntpath.splitext(name)[1] and
                not (identity.startswith("bt:") and size is None and key and _one_number(name, key)))):
        raise ValueError
    return name, size


def _account_access(c, t, entry):
    uid, tid, pid, ref = t["user_id"], t["task_id"], t["provider"], t["account_ref"]
    q.check_user(c, uid)
    if not (ref and t["folder_id"] and t["request_id"] and t["resource_id"]
            and t["canonical_key"] and not t["migration_hold"] and not t["paused"]):
        return False
    if (not entry or entry["plugin_id"] != t["provider_plugin"] or q.receiver_changed(c, t, entry)
            or not q.matches(c, uid, pid, entry)):
        return False
    if entry.get("revision") and not c.execute(
            "SELECT 1 FROM download_receiver_pins WHERE task_id=? AND provider=? AND revision=?",
            (tid, pid, entry["revision"])).fetchone():
        return False
    a = account(c, uid, pid)
    if (a.get("account_ref") != ref or a.get("plugin_id") != entry["plugin_id"] or a.get("state") not in BOUND
            or task_destination(c, t, ref) != t["folder_id"]):
        return False
    if entry.get("authorization") == "account" and not c.execute(
            "SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0", (uid,)).fetchone():
        return False
    return True


def _authority(center, c, t, entry):
    if not _account_access(c, t, entry):
        return False
    uid, tid = t["user_id"], t["task_id"]
    if t["target_mark"]:
        key = key_for(uid, t["origin"], t["target_mark"])
        _, grant = center.upgrades._authorized(c, key, t["upgrade_grant"])
        center.upgrades._check_route(c, uid, grant, t, existing=True)
    elif center.dispatch.upgrades_only or c.execute(
            "SELECT 1 FROM download_confirmations WHERE task_id=?", (tid,)).fetchone():
        if center.selections.check(c, t, submitted=True):
            return False
    return True


def _assignment(c, t):
    """No inference from a similar folder name or from the currently selected library."""
    pin = c.execute("SELECT library_id,root_digest,source_id,confirmed_at FROM download_matches "
                    "WHERE user_id=? AND task_id=?", (t["user_id"], t["task_id"])).fetchone()
    pair = inboxes._current_inbox(c, t)
    if not pin or not pair or pin[2] is not None or pin[3] or tuple(pair) != tuple(pin[:2]):
        return None
    return pair


def _goal(c, t):
    original = t["original_item_id"]
    row = c.execute("SELECT original_id,marks_json FROM download_intents WHERE user_id=? AND task_id=?",
                    (t["user_id"], t["task_id"])).fetchone()
    if not row or q.resource_key(t["uri"]) != t["resource_id"]:
        raise ValueError
    if original and row[0] and row[0] != original:
        raise ValueError
    labels = json.loads(row[1])
    if not isinstance(labels, list) or any(not isinstance(s, str) or not s.strip() for s in labels):
        raise ValueError
    name, size = _declared(t["uri"], t["canonical_key"])
    required = set(labels) | set(file_marks(name))
    if t["target_mark"]:
        required.add(t["target_mark"])
    if not ntpath.splitext(name)[1] and "LTX" not in (set(labels) | {t["target_mark"]}):
        raise ValueError
    if size is None and not required:
        # A display name alone in an unqualified magnet is not sufficient evidence.
        raise ValueError
    return original or row[0], required, name, size


def version_only(c, t, entry):
    # Existing manual ownership check: disabling future automated sends
    # doesn't revoke the owner's right to inspect their original library.
    # Never use this weaker evidence for background reconciliation or I/O.
    if not t["uri"].lower().startswith("magnet:?") or _sent(c, t) is None:
        return False
    try:
        pairs = parse_qsl(t["uri"][8:], keep_blank_values=True, max_num_fields=96, errors="strict")
        names = [value for key, value in pairs if key.lower() == "dn"]
        return (not any(k.lower() == "xl" for k, _ in pairs)
                and (not names or len(names) == 1 and ntpath.splitext(names[0])[0] == t["canonical_key"])
                and _account_access(c, t, entry) and q.resource_key(t["uri"]) == t["resource_id"])
    except (PermissionError, ValueError, TypeError):
        return False


def _fingerprint(t, row, root):
    # No raw name, locator, credential or link is copied into the review ledger.
    return q.digest(t["user_id"], t["task_id"], t["request_id"], t["resource_id"], t["folder_id"],
                    root["digest"], row["id"], row["item_id"], row["provider"], row["library_key"],
                    row["external_id"], row["file_path"], row["file_size"], row["created_at"])


def _usable(row, root):
    path = row["file_path"]
    return (not row["is_strm"] and row["provider"] in ("local", "legacy_amane")
            and inboxes._inside(path, root["root"]) and row["file_size"] > 0
            and not path.lower().endswith((".part", ".partial", ".tmp", ".download", ".downloading",
                                           ".crdownload", ".td", ".aria2", ".strm"))
            and not is_junk_ad_video(ntpath.basename(path)) and not is_domain_companion(path, row["file_size"]))


def inspect(center, c, cat, t, entry):
    uid, tid, key = t["user_id"], t["task_id"], t["canonical_key"]
    sent = _sent(c, t)
    if sent is None or sent > time.time() or c.execute(
            "SELECT 1 FROM download_cancel_requests WHERE task_id=?", (tid,)).fetchone():
        return Result("history")
    try:
        pair = _assignment(c, t)
        if not pair or not _authority(center, c, t, entry):
            return Result("binding")
        root = inboxes._roots(center.db, uid).get(pair[0])
        if not root or root["digest"] != pair[1]:
            return Result("binding")
    except (PermissionError, ValueError, TypeError, KeyError):
        return Result("access")
    try:
        original, required, name, size = _goal(c, t)
    except (TypeError, ValueError, KeyError, IndexError):
        return Result("intent")
    records = cat.execute("SELECT id,canonical_key FROM catalog_items WHERE canonical_key=? OR number=? LIMIT 2",
                          (key, key)).fetchall()
    if not records:
        return Result("missing")
    iid = records[0][0]
    if len(records) != 1 or records[0][1] != key or (original and original != iid):
        return Result("identity")
    if iid in center.smart_groups.get_hidden_item_ids(user_id=uid):
        return Result("access")
    visible, args = source_condition({root["key"]})
    files = cat.execute("SELECT cs.* FROM catalog_sources cs WHERE cs.item_id=? AND cs.library_key=? AND "
                        + visible + " ORDER BY cs.id LIMIT 129", (iid, root["key"], *args)).fetchall()
    if len(files) > 128:
        return Result("conflict")
    # A magnet display title may describe a directory. Only acknowledge an
    # existing edition, never the sender, for one fully identified main file.
    edition_goal = (size is None and "LTX" in required and _one_number(name, key)
                    and "LTX" in file_marks(name) and ntpath.splitext(name)[1].lower() not in
                    (".part", ".tmp", ".zip", ".rar", ".7z"))
    reasons, found, candidates = set(), [], []
    for row in files:
        leaf = ntpath.basename(row["file_path"])
        if not _usable(row, root):
            continue
        try:
            if not required.issubset(source_marks(row)):
                reasons.add("version")
            elif leaf != name or not ntpath.splitext(name)[1]:
                if (edition_goal and _one_number(leaf, key) and "LTX" in file_marks(leaf)
                        and leaf.lower().endswith((".mp4", ".mkv", ".avi", ".m4v", ".mov", ".ts"))
                        and row["file_size"] >= 64 * 1024 * 1024 and not row["disc_part"]):
                    if sent <= _time(row["created_at"]) <= time.time():
                        candidates.append(row)
                    else:
                        reasons.add("earlier")
                else:
                    reasons.add("name")
            elif size is not None and row["file_size"] != size:
                reasons.add("bytes")
            elif _time(row["created_at"]) < sent or _time(row["created_at"]) > time.time():
                reasons.add("earlier")
            else:
                found.append(row)
        except (TypeError, ValueError, AttributeError, OverflowError):
            reasons.add("intent")
    found.extend(candidates)
    if not found:
        return Result(next((why for why in ("bytes", "earlier", "name", "version", "intent") if why in reasons),
                           "missing"))
    if len(found) != 1:
        return Result("conflict")
    row = found[0]
    if not row["is_online"]:
        return Result("offline")
    if c.execute("SELECT 1 FROM download_matches WHERE source_id=? AND task_id!=? LIMIT 1",
                 (row["id"], tid)).fetchone():
        return Result("conflict")
    return Result("", iid, row["id"], _fingerprint(t, row, root))


def _begin(c):
    c.execute("PRAGMA busy_timeout=80")
    c.execute("BEGIN IMMEDIATE")


def _eligible(t):
    return (t["state"] == "needs_review" and t["request_id"] and not t["paused"] and not t["migration_hold"]
            and t["legacy_order"] is None and t["issue"] not in (
                "already_owned", "cancel_unknown", "cancel_pending", "library_missing"))


def _store(c, t, result, now):
    expected = t["revision"]
    if not result.reason:
        t = q.update(c, t, "checked_inventory", state="completed", issue="owned_unconfirmed",
                     item_id=result.item, checked_at=now, not_before=0)
    status = "waiting" if result.reason else "archived"
    # A connection, permission or competing match can be restored without a
    # catalog write. Revisit just these rows at low frequency, using the same
    # bounds as new evidence. Missing files wait for the catalog change feed.
    due = now + 900 if result.reason in ("binding", "access", "conflict") else 0
    saved = c.execute(
        "INSERT INTO download_inventory_reviews(task_id,user_id,rule,revision,status,reason,checked,source_id,item_id,evidence,due)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET "
        "rule=excluded.rule,revision=excluded.revision,status=excluded.status,reason=excluded.reason,"
        "checked=excluded.checked,source_id=excluded.source_id,item_id=excluded.item_id,evidence=excluded.evidence,"
        "failures=0,due=excluded.due WHERE status!='archived' AND revision<=? AND user_id=excluded.user_id",
        (t["task_id"], t["user_id"], RULE, t["revision"], status, result.reason, now,
         result.source, result.item, result.evidence, due, expected))
    if not saved.rowcount:
        raise ValueError("原核对结果有变化，请刷新。")
    return t


def _enroll(db, batch):
    """Advance both cursors only after the corresponding rechecks are durable."""
    with db.user_db() as read, db.catalog_db() as cat:
        cursor = read.execute("SELECT * FROM download_inventory_cursor WHERE rule=?", (RULE,)).fetchone()
        # The new history pass covers all outstanding goals. Resume the prior
        # change feed rather than replaying a large library from the beginning.
        start = cursor["catalog_seq"] if cursor else read.execute(
            "SELECT coalesce(max(catalog_seq),0) FROM download_inventory_cursor WHERE rule<?", (RULE,)).fetchone()[0]
        changed = cat.execute(
            "SELECT e.seq,i.canonical_key,i.number FROM inventory_changes e JOIN catalog_items i ON i.id=e.item_id "
            "WHERE e.seq>? ORDER BY e.seq LIMIT ?", (start, batch)).fetchall()
        now = int(time.time())
        due = read.execute("SELECT 1 FROM download_inventory_reviews "
                           "WHERE status='waiting' AND due>0 AND due<=? AND rule=? LIMIT 1", (now, RULE)).fetchone()
        if not changed and not due and cursor and cursor["history_done"]:
            return False
    with db.user_db() as c:
        _begin(c)
        c.execute("INSERT OR IGNORE INTO download_inventory_cursor(rule,history_through,catalog_seq) "
                  "SELECT ?,coalesce(max(id),0),? FROM download_tasks", (RULE, start))
        current = c.execute("SELECT * FROM download_inventory_cursor WHERE rule=?", (RULE,)).fetchone()
        if current["catalog_seq"] != start:
            return True
        if due:
            c.execute("UPDATE download_inventory_reviews SET status='pending',due=0 WHERE task_id IN "
                      "(SELECT task_id FROM download_inventory_reviews WHERE status='waiting' AND due>0 "
                      "AND due<=? AND rule=? ORDER BY due LIMIT ?)", (now, RULE, batch))
        if not current["history_done"]:
            rows = c.execute(
                "SELECT id,task_id,user_id,revision FROM download_tasks WHERE state='needs_review' AND paused=0 "
                "AND migration_hold=0 AND legacy_order IS NULL AND request_id<>'' AND id>? AND id<=? "
                "ORDER BY id LIMIT ?", (current["history_id"], current["history_through"], batch)).fetchall()
            c.executemany(
                "INSERT INTO download_inventory_reviews(task_id,user_id,rule,revision) VALUES(?,?,?,?) "
                "ON CONFLICT(task_id) DO UPDATE SET rule=excluded.rule,revision=excluded.revision,"
                "status='pending',due=0,failures=0 WHERE status!='archived' AND "
                "(rule!=excluded.rule OR revision!=excluded.revision)",
                [(r["task_id"], r["user_id"], RULE, r["revision"]) for r in rows])
            end = rows[-1]["id"] if len(rows) == batch else current["history_through"]
            c.execute("UPDATE download_inventory_cursor SET history_id=?,history_done=? WHERE rule=?",
                      (end, int(end == current["history_through"]), RULE))
        if changed:
            keys = {key for _, canonical, number in changed for key in (canonical, number) if key}
            c.execute(
                "INSERT INTO download_inventory_reviews(task_id,user_id,rule,revision) "
                "SELECT task_id,user_id,?,revision FROM download_tasks WHERE state='needs_review' "
                "AND canonical_key IN (SELECT value FROM json_each(?)) AND request_id<>'' AND paused=0 "
                "AND migration_hold=0 AND legacy_order IS NULL ON CONFLICT(task_id) DO UPDATE SET "
                "rule=excluded.rule,revision=excluded.revision,status='pending',due=0,failures=0 "
                "WHERE status!='archived'", (RULE, json.dumps(sorted(keys))))
            c.execute("UPDATE download_inventory_cursor SET catalog_seq=? WHERE rule=?", (changed[-1][0], RULE))
    return True


class Reconciliation:
    """Short, resumable local work. No dependence on the cloud scheduler or an open client."""

    def __init__(self, center):
        self.center = center
        self.db = center.db
        self._worker = None
        self._stop = threading.Event()
        self._lifecycle = threading.Lock()

    def start(self):
        with self._lifecycle:
            if self._worker and self._worker.is_alive():
                return
            self._stop.clear()
            self._worker = threading.Thread(target=self._run, name="download-inventory", daemon=True)
            self._worker.start()

    def close(self):
        with self._lifecycle:
            self._stop.set()
            if self._worker:
                self._worker.join(timeout=3)

    def _run(self):
        while not self._stop.is_set():
            try:
                delay = .25 if self.tick() else 5
            except sqlite3.OperationalError:
                delay = 2
            except Exception as exc:
                log.warning("Inventory check deferred (%s)", type(exc).__name__)
                delay = 15
            self._stop.wait(delay)

    def check(self, uid, tid, revision, *, manual=False):
        # Always take the plugin lock before touching SQLite. The catalog lock
        # prevents an unlink or a version edit between the read and the CAS.
        with self.center.plugins._installation_lock, self.db.catalog_db() as cat, self.db.user_db() as c:
            _begin(c)
            task = q.get_task(c, uid, tid)
            if manual:
                q.check_user(c, uid)
                if task["revision"] != revision or not _eligible(task):
                    raise ValueError("任务已变化，请先刷新。")
            else:
                current = c.execute(
                    "SELECT status,revision FROM download_inventory_reviews WHERE user_id=? AND task_id=?",
                    (uid, tid)).fetchone()
                if not current or tuple(current) != ("pending", revision):
                    return task
                if task["revision"] != revision or not _eligible(task):
                    c.execute("DELETE FROM download_inventory_reviews WHERE task_id=? AND status='pending'", (tid,))
                    return task
            _begin(cat)
            entry = self.center.plugins._download_providers.get(task["provider"])
            result = inspect(self.center, c, cat, task, entry)
            return _store(c, task, result, int(time.time()))

    def tick(self, limit=8):
        count = min(32, max(1, int(limit)))
        outstanding = _enroll(self.db, count * 4)
        with self.db.user_db() as c:
            rows = c.execute("SELECT user_id,task_id,revision FROM download_inventory_reviews "
                             "WHERE status='pending' AND due<=? AND rule IN (1,?) "
                             "ORDER BY due,checked,user_id,task_id LIMIT ?", (int(time.time()), RULE, count)).fetchall()
        end = time.monotonic() + .25
        for uid, tid, rev in rows:
            if self._stop.is_set() or time.monotonic() >= end:
                break
            try:
                self.check(uid, tid, rev)
            except Exception as exc:
                log.warning("Inventory item check deferred (%s)", type(exc).__name__)
                with self.db.user_db() as c:
                    _begin(c)
                    c.execute(
                        "UPDATE download_inventory_reviews SET failures=min(failures+1,10),reason='retry',"
                        "due=?+min(3600,5*(1<<min(failures,10))) "
                        "WHERE task_id=? AND revision=? AND user_id=? AND status='pending'",
                        (int(time.time()), tid, rev, uid))
        return bool(rows) or outstanding


def explain(center, c, uid, tasks, roots):
    """Re-check access and the exact version for display. Never enqueue from here."""
    if not tasks:
        return
    records = {r["task_id"]: dict(r) for r in c.execute(
        "SELECT r.* FROM download_inventory_reviews r JOIN download_tasks t ON t.task_id=r.task_id "
        "WHERE r.user_id=? AND t.issue!='library_missing' AND r.task_id IN (SELECT value FROM json_each(?))",
        (uid, json.dumps(list(tasks))))}
    archived = set()
    for tid, review in records.items():
        item = tasks[tid]
        if item["state"] == "needs_review":
            if review["reason"] == "history":
                item["reason"] = WAIT["history"]
                continue
            item["auto_check"] = True
            if review["status"] == "pending" and not review["failures"]:
                item["reason"] = "正在核对原目录中已有的版本。"
            else:
                item["reason"] = WAIT.get(review["reason"], WAIT["retry"])
            item["check_hint"] = "新文件入库后会自动核对。"
        elif review["status"] == "archived" and item["state"] == "completed":
            archived.add(tid)
            item.update(receipt_uncertain=True, inventory_checked_at=review["checked"],
                        reason="核对时目标版本已入库。原文件或查看权限有变化，请到片库核对。")
            item.pop("matched_item_id", None)
            item.pop("matched_source_id", None)
            if review["outcome"]:
                item["remote_outcome"] = review["outcome"]
    if not archived:
        return
    hidden = center.smart_groups.get_hidden_item_ids(user_id=uid)
    with center.db.catalog_db() as cat:
        sources = {r["id"]: r for r in cat.execute(
            "SELECT s.*,i.canonical_key FROM catalog_sources s JOIN catalog_items i ON i.id=s.item_id "
            "WHERE s.id IN (SELECT value FROM json_each(?)) AND s.is_online=1",
            (json.dumps([records[tid]["source_id"] for tid in archived]),))}
        for record in c.execute("SELECT * FROM download_tasks WHERE user_id=? AND issue='owned_unconfirmed' "
                                "AND task_id IN (SELECT value FROM json_each(?))", (uid, json.dumps(sorted(archived)))):
            t = dict(record)
            tid = t["task_id"]
            review, item = records[tid], tasks[tid]
            row = sources.get(review["source_id"])
            if not row or row["item_id"] in hidden or row["item_id"] != t["item_id"]:
                continue
            pair = _assignment(c, t)
            root = roots.get(pair[0]) if pair else None
            try:
                if (not root or root["digest"] != pair[1] or not _usable(row, root)
                        or row["canonical_key"] != t["canonical_key"] or row["library_key"] != root["key"]
                        or _fingerprint(t, row, root) != review["evidence"]
                        or not _authority(center, c, t, center.plugins._download_providers.get(t["provider"]))
                        or not _goal(c, t)[1].issubset(source_marks(row))):
                    continue
            except (PermissionError, ValueError, TypeError, IndexError, KeyError):
                continue
            item.update(matched_item_id=row["item_id"], matched_source_id=row["id"], match_library=root["name"],
                        reason="片库已有符合条件的文件，可能来自其他渠道。")
            if t["remote_id"] and not review["outcome"] and "actions" in item:
                item["actions"] = ["check"]



def current_file(center, uid, tid):
    """Revalidate the exact archived shortcut at click time without consulting the receiver."""
    with center.db.user_db() as c:
        c.execute("BEGIN")
        q.check_user(c, uid)
        row = c.execute("SELECT task_id,state FROM download_tasks WHERE user_id=? AND task_id=? "
                        "AND state='completed' AND issue='owned_unconfirmed'", (uid, tid)).fetchone()
        if not row:
            return {}
        task = dict(row)
        explain(center, c, uid, {tid: task}, inboxes._roots(center.db, uid))
        if "matched_item_id" not in task:
            return {}
        return dict(item_id=task["matched_item_id"], source_id=task["matched_source_id"])


def record_late(center, c, t, entry, reply):
    """Supplement the original receiver's outcome, never credit it with delivering the indexed file."""
    if (t["state"] != "completed" or t["issue"] != "owned_unconfirmed"
            or reply.get("state") not in ("downloaded", "failed")
            or any(not t[k] or reply.get(k) != t[k] for k in ("remote_id", "request_id", "account_ref"))
            or not observation.matches_order(t, reply) or not observation.settled(reply)
            or not observation.linked(c, t, entry) or not _authority(center, c, t, entry)):
        return False
    return bool(c.execute(
        "UPDATE download_inventory_reviews SET outcome=?,outcome_at=? WHERE user_id=? AND task_id=? "
        "AND status='archived' AND revision=? AND outcome=''",
        (reply["state"], int(time.time()), t["user_id"], t["task_id"], t["revision"])).rowcount)


def late_check(dispatch, uid, tid, revision):
    """An explicit status read only. A later reply cannot queue, move or finish the order again."""
    from server.downloads.providers import Unavailable
    center = dispatch.center
    with center.plugins._installation_lock, center.db.user_db() as c:
        _begin(c)
        q.check_user(c, uid)
        t = q.get_task(c, uid, tid)
        entry = center.plugins._download_providers.get(t["provider"])
        if (t["revision"] != revision or t["state"] != "completed" or t["issue"] != "owned_unconfirmed"
                or not observation.linked(c, t, entry) or not _authority(center, c, t, entry)
                or not c.execute(
                    "SELECT 1 FROM download_inventory_reviews WHERE user_id=? AND task_id=? AND revision=? "
                    "AND status='archived' AND outcome=''", (uid, tid, revision)).fetchone()):
            raise ValueError("任务或原连接已有变化，请刷新后核对。")
        lease = observation.reserve(c, t, entry, True)
        if not lease:
            return t
    try:
        center.access._unchanged(t["provider"], entry)
        answer = dispatch.calls.invoke(entry, "query", t, observation.POLL_TIMEOUT)
    except Unavailable:
        answer = {}
    with center.plugins._installation_lock, center.db.user_db() as c:
        _begin(c)
        q.check_user(c, uid)
        current = q.get_task(c, uid, tid)
        latest = center.plugins._download_providers.get(t["provider"])
        if (observation.finish(c, t, entry, lease) and latest and latest["handler"] is entry["handler"]
                and current["revision"] == revision and observation.binding(current, latest) == observation.binding(t, entry)):
            record_late(center, c, current, latest, answer)
            c.execute("UPDATE download_observations SET checked=? WHERE task_id=?", (int(time.time()), tid))
        return current
