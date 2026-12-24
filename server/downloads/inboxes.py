"""Optional one-to-one mapping of cloud download folders to indexed cloud roots.

Discovery runs outside the queue transaction. Listing and matching use only indexed evidence.
"""
from __future__ import annotations

import json
import ntpath
import posixpath

from server.db.canonical import is_domain_companion, is_junk_ad_video
from server.db.connection import utc_now_iso
from server.downloads import queue as q
from server.downloads.directories import digest
from server.downloads.editions import source_marks
from server.downloads.links import file_marks, filename
from server.downloads.providers import BOUND, account
from server.downloads.upgrades import _admin, _operator
from server.ingest.inventory import inventory_scope, source_condition
from server.media.cloud_guard import configured_cloud_mount


def _roots(db, uid):
    scope = inventory_scope(db, uid)
    roots = {}
    with db.catalog_db() as cat:
        libraries = cat.execute(
            "SELECT id,library_key,provider,name,root_path,config_json FROM libraries "
            "WHERE provider IN ('local','strm') AND root_path!=''"
        ).fetchall()
    for lib in libraries:
        if scope is not None and lib["library_key"] not in scope:
            continue
        try:
            cfg = json.loads(lib["config_json"])
        except (ValueError, TypeError):
            continue
        if not isinstance(cfg, dict):
            continue
        if lib["provider"] != "strm" and not configured_cloud_mount(
                lib["provider"], lib["name"], lib["root_path"], cfg):
            continue
        if not (posixpath.isabs(lib["root_path"]) or ntpath.isabs(lib["root_path"])):
            continue
        roots[lib["id"]] = {
            "key":lib["library_key"], "root":lib["root_path"],
            "name":q.safe_text(lib["name"], 96) or "网盘媒体库",
            "digest":digest(lib["id"], lib["library_key"], lib["root_path"], lib["provider"]),
        }
    return roots


def _inside(path, root):
    # Compare indexed paths lexically. resolve() could wake the remote disk.
    paths = ntpath if ntpath.splitdrive(root)[0] else posixpath
    if not paths.isabs(path) or ".." in path.replace("\\", "/").split("/"):
        return False
    try:
        path = paths.normcase(paths.normpath(path))
        root = paths.normcase(paths.normpath(root))
        return path != root and paths.commonpath([path, root]) == root
    except ValueError:
        return False


def _status(c, uid, pid, ref, roots, locations):
    mappings = {r["folder_id"]: dict(r) for r in c.execute(
        "SELECT * FROM download_inboxes WHERE user_id=? AND provider=? AND account_ref=?", (uid, pid, ref),
    )}
    mapped = {r["library_id"] for r in c.execute("SELECT library_id FROM download_inboxes WHERE user_id=?", (uid,))}
    places = []
    for key, location in locations.items():
        row = mappings.get(location["id"])
        lib = roots.get(row["library_id"]) if row else None
        valid = bool(lib and lib["digest"] == row["root_digest"])
        places.append(dict(key=key, name=location["name"], label=location["label"],
                           library_id=row["library_id"] if valid else None, stale=bool(row and not valid)))
    revision = digest(uid, pid, ref, locations, sorted(mapped), mappings, roots)
    return dict(revision=revision, destinations=places, libraries=[
        dict(id=lid, name=lib["name"], used=lid in mapped) for lid, lib in roots.items()
    ])


def _pair_task(c, uid, task_id, pid, entry, ref, status, locations, roots, change):
    """An explicit, scoped first association. The client never supplies an account or a folder ID."""
    task = q.get_task(c, uid, task_id)
    folder = task["folder_id"]
    if (task["state"] != "downloaded" or task["migration_hold"] or not folder or task["provider"] != pid
            or task["paused"] or not ref or ref != task["account_ref"] or not task["remote_id"] or not task["request_id"]
            or not q.matches(c, uid, pid, entry) or q.receiver_changed(c, task, entry)):
        raise ValueError
    loc = next((v for v in locations.values() if v["id"] == folder), None)
    if not loc or c.execute("SELECT 1 FROM download_inboxes WHERE user_id=? AND provider=? AND account_ref=? "
                            "AND folder_id=?", (uid, pid, ref, folder)).fetchone():
        raise ValueError
    todo = c.execute(
        "SELECT task_id,revision FROM download_tasks WHERE user_id=? AND provider=? AND account_ref=? "
        "AND folder_id=? AND state='downloaded' AND migration_hold=0 AND paused=0 ORDER BY task_id",
        (uid, pid, ref, folder),
    ).fetchall()
    rev = digest(uid, pid, ref, task_id, list(map(tuple, todo)), entry.get("revision"), status["revision"])
    candidates = [dict(id=lib["id"], name=lib["name"],
                       suggested=bool(loc["name"] and ntpath.basename(roots[lib["id"]]["root"].rstrip("/\\"))
                                      == loc["name"]))
                  for lib in status["libraries"] if not lib["used"]]
    # A matching name is a hint for the owner, never evidence for automatic matching.
    if change is None:
        return dict(revision=rev, folder=q.safe_text(loc["name"], 96), libraries=candidates, count=len(todo))
    lid = change["library_id"]
    if (change.get("confirm") is not True or change["revision"] != rev
            or lid not in {s["id"] for s in candidates}):
        raise ValueError
    c.execute("INSERT INTO download_inboxes VALUES(?,?,?,?,?,?,?)",
              (uid, pid, ref, folder, lid, roots[lid]["digest"], utc_now_iso()))
    return {"ok": True}


def arrival(center, uid, task_id, change=None):
    with center.db.user_db() as c:
        _admin(c, uid)
        pid = q.get_task(c, uid, task_id)["provider"]
    return manage(center, uid, pid, change, task_id=task_id)


def manage(center, uid, pid, change=None, *, task_id=""):
    _operator()
    with center.access.guard(uid, pid):
        entry, bound = center.access._entry(uid, pid)
        with center.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE" if change else "BEGIN")
            _admin(c, uid)
            ref = bound.get("account_ref")
            if not ref or bound["state"] not in BOUND or account(c, uid, pid).get("account_ref") != ref:
                raise PermissionError
            choices = center.access.describe(c, uid, pid, entry, private=True)["destinations"]
            ids = dict(c.execute("SELECT destination_key,folder_id FROM download_destinations "
                                 "WHERE user_id=? AND provider=? AND account_ref=?", (uid, pid, ref)))
            locations = {d["key"]:dict(id=ids[d["key"]], name=d["name"], label=d["label"])
                         for d in choices if d["key"] in ids}
            # Single-use folders never become selectable defaults. While a
            # transfer or mapping exists they can still be paired for indexing.
            occupied = {v["id"] for v in locations.values()}
            for task in c.execute(
                "SELECT i.folder_key, i.folder_name, t.folder_id FROM download_intents i "
                "JOIN download_tasks t ON t.task_id=i.task_id AND t.user_id=i.user_id "
                "WHERE i.user_id=? AND t.provider=? AND t.account_ref=? AND i.folder_key LIKE '!%' "
                "AND (t.state NOT IN ('completed','cancelled','failed') OR EXISTS (SELECT 1 FROM download_inboxes b "
                "WHERE b.user_id=t.user_id AND b.account_ref=t.account_ref AND b.provider=t.provider "
                "AND b.folder_id=t.folder_id)) ORDER BY t.id", (uid, pid, ref),
            ):
                key, name, folder = task
                if folder and folder not in occupied and key == q.once_key(uid, pid, ref, folder):
                    locations[key] = dict(id=folder, name=name, label="单笔选定的文件夹")
                    occupied.add(folder)
            roots = _roots(center.db, uid)
            status = _status(c, uid, pid, ref, roots, locations)
            if task_id:
                result = _pair_task(c, uid, task_id, pid, entry, ref, status, locations, roots, change)
                if change:
                    folder = q.get_task(c, uid, task_id)["folder_id"]
                    _after_pairing(center, c, uid, pid, entry, ref, folder)
                return result
            if not change:
                return status
            key, lid = change["key"], change["library_id"]
            if key not in locations or change["revision"] != status["revision"]:
                raise ValueError
            f = locations[key]["id"]
            c.execute("DELETE FROM download_inboxes WHERE user_id=? AND provider=? AND account_ref=? AND folder_id=?",
                      (uid, pid, ref, f))
            if lid is not None:
                if lid not in roots or c.execute(
                        "SELECT 1 FROM download_inboxes WHERE user_id=? AND library_id=?", (uid, lid)).fetchone():
                    raise ValueError
                c.execute("INSERT INTO download_inboxes VALUES(?,?,?,?,?,?,?)",
                          (uid, pid, ref, f, lid, roots[lid]["digest"], utc_now_iso()))
                _after_pairing(center, c, uid, pid, entry, ref, f)
            return _status(c, uid, pid, ref, roots, locations)


def _after_pairing(center, c, uid, pid, entry, ref, folder):
    # Pairing is not permission to send, query or release a held task.
    rows = c.execute(
        "SELECT * FROM download_tasks WHERE user_id=? AND provider=? AND account_ref=? "
        "AND folder_id=? AND state='downloaded' AND migration_hold=0 AND paused=0 ORDER BY id LIMIT 32",
        (uid, pid, ref, folder),
    ).fetchall()
    for row in rows:
        confirm_indexed(center, c, dict(row), entry)


def missing_receipt(c, task):
    return c.execute(
        "SELECT 1 FROM download_receipts r JOIN download_receipts d "
        "ON d.user_id=r.user_id AND d.task_id=r.task_id AND d.revision=r.revision-1 "
        "WHERE r.user_id=? AND r.task_id=? AND r.event='inventory_missing' AND d.state='downloaded' "
        "AND r.revision=? AND r.state='needs_review'",
        (task["user_id"], task["task_id"], task["revision"])).fetchone()


def refresh(center, task, entry):
    """Return the exact refreshed mapping, never a global 'scan succeeded' flag."""
    from server.downloads import observation, reconcile
    uid, tid = task["user_id"], task["task_id"]
    if not center.ingest_pipeline:
        return None
    with center.db.user_db() as c:
        c.execute("BEGIN")
        q.check_user(c, uid)
        if (not observation.linked(c, task, entry)
                or q.get_task(c, uid, tid)["revision"] != task["revision"]):
            return None
        if (center.dispatch.upgrades_only and not task["target_mark"]
                and center.selections.check(c, task, submitted=True)):
            return None
        if task["state"] == "downloaded":
            if not c.execute("SELECT 1 FROM download_receipts WHERE user_id=? AND task_id=? "
                             "AND revision=? AND state='downloaded'", (uid, tid, task["revision"])).fetchone():
                return None
        elif task["issue"] != "library_missing" or not missing_receipt(c, task):
            return None
        pair = _current_inbox(c, task)
        if not pair:
            return None
        root = _roots(center.db, uid).get(pair[0])
        if not root or root["digest"] != pair[1]:
            return None
    token = reconcile._normalized(task["canonical_key"])
    if task["canonical_key"].upper().startswith(("RESOURCE:", "NONSTD-")):
        try:
            token = reconcile._normalized(filename(task["uri"]) or task["title"])
        except (ValueError, IndexError):
            return None
        if len(token) < 12 or token.isdecimal():
            return None
    if center.ingest_pipeline.refresh_arrival(root["key"], root["root"], token):
        return tuple(pair)


def check_indexed(center, c, task, entry, *, inventory=None):
    """Apply the same decision at startup, on periodic polls and on explicit checks."""
    linked, issue = match(center, c, task, entry, inventory=inventory)
    if linked:
        return q.update(c, task, "indexed", item_id=linked, state="completed", progress=100, issue="", not_before=0), ""
    if issue == "library_missing" and task["state"] == "downloaded":
        return q.update(c, task, "inventory_missing", state="needs_review", issue=issue, not_before=0), issue
    return task, issue


def confirm_indexed(center, c, task, entry):
    updated, _ = check_indexed(center, c, task, entry)
    return updated["state"] == "completed" and task["state"] == "downloaded"


def pin(c, task):
    uid = task["user_id"]
    row = c.execute(
        "SELECT library_id,root_digest FROM download_inboxes WHERE user_id=? AND provider=? "
        "AND account_ref=? AND folder_id=?", (uid, task["provider"], task["account_ref"], task["folder_id"]),
    ).fetchone()
    if not row:
        return None
    c.execute("INSERT OR IGNORE INTO download_matches(task_id,user_id,library_id,root_digest) VALUES(?,?,?,?)",
              (task["task_id"], uid, row[0], row[1]))
    pinned = c.execute("SELECT library_id,root_digest FROM download_matches WHERE user_id=? AND task_id=?",
                       (uid, task["task_id"])).fetchone()
    return tuple(row) if tuple(row) == tuple(pinned) else ()


def _current_inbox(c, task):
    return c.execute(
        "SELECT library_id,root_digest FROM download_inboxes WHERE user_id=? AND provider=? "
        "AND account_ref=? AND folder_id=?",
        (task["user_id"], task["provider"], task["account_ref"], task["folder_id"]),
    ).fetchone()


def _manual_target(c, task):
    """An explicit target check may find an owned edition without proving a cloud receipt."""
    if (task["state"] != "needs_review" or task["remote_id"] or not task["request_id"]
            or not task["original_item_id"] or not task["target_mark"] or task["legacy_order"] is not None):
        return False
    history = c.execute(
        "SELECT revision,state,event FROM download_receipts WHERE user_id=? AND task_id=? "
        "ORDER BY revision DESC LIMIT 2", (task["user_id"], task["task_id"]),
    ).fetchall()
    rev = task["revision"]
    if list(map(tuple, history)) != [(rev, "needs_review", "refresh"), (rev - 1, "sending", "reserve")]:
        return False
    pin = c.execute("SELECT library_id,root_digest FROM download_matches WHERE user_id=? AND task_id=? "
                    "AND source_id IS NULL AND confirmed_at IS NULL", (task["user_id"], task["task_id"])).fetchone()
    pair = _current_inbox(c, task)
    return bool(pair and pin and tuple(pair) == tuple(pin))


def match(center, c, task, entry, *, inventory=None, manual_target=False, _candidate=False):
    """Read only this account's indexed evidence. Never move a confirmed match."""
    from server.downloads import reconcile
    uid, tid = task["user_id"], task["task_id"]
    recheck = task["state"] == "needs_review" and task["issue"] == "library_missing"
    creator = task["canonical_key"].upper().startswith(("RESOURCE:", "NONSTD-")) and not manual_target
    if creator and _candidate:
        return None, "check_library"
    if (task["migration_hold"] or task["paused"] or
            not all(task[key] for key in ("request_id", "account_ref", "folder_id"))):
        return None, "check_library"
    if manual_target:
        if not _manual_target(c, task):
            return None, "check_library"
    elif (task["state"] != "downloaded" and not recheck) or not task["remote_id"]:
        return None, "check_library"
    if not q.matches(c, uid, task["provider"], entry) or q.receiver_changed(c, task, entry):
        return None, "receiver_changed"
    if entry.get("authorization") == "account" and not c.execute(
            "SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0", (uid,)).fetchone():
        return None, "access"
    bound = account(c, uid, task["provider"])
    if bound.get("account_ref") != task["account_ref"] or bound.get("state") not in BOUND:
        return None, "waiting_login"
    if recheck:
        # Only the recorded graduation, never an arbitrary ambiguous receipt,
        # can reuse this attempt's prior cloud completion.
        if not missing_receipt(c, task):
            return None, "check_library"
    elif not manual_target and not c.execute(
            "SELECT 1 FROM download_receipts WHERE user_id=? AND task_id=? AND revision=? AND state='downloaded'",
            (uid, tid, task["revision"])).fetchone():
        return None, "check_library"
    pair = _current_inbox(c, task)
    if not pair and not creator:
        return None, "unmapped"
    seen = c.execute("SELECT library_id,root_digest,source_id,confirmed_at FROM download_matches "
                     "WHERE user_id=? AND task_id=?", (uid, tid)).fetchone()
    if seen and (seen[2] is not None or seen[3]):
        return None, "match_changed"
    # The original reservation is about the remote folder, not an immutable
    # library choice. A later owner correction must still match that exact
    # account and folder. Keep the old evidence until a unique file qualifies.
    roots = _roots(center.db, uid)
    root = roots.get(pair[0]) if pair else None
    if (pair and (not root or root["digest"] != pair[1])) or (not pair and (seen or not roots)):
        return None, "match_changed"

    def missing():
        if not pair or inventory != tuple(pair) or manual_target or _candidate:
            return "check_library"
        return "library_missing" if recheck else reconcile.missing_issue(c, task)
    intent = c.execute("SELECT original_id,marks_json FROM download_intents WHERE user_id=? AND task_id=?",
                       (uid, tid)).fetchone()
    original = task["original_item_id"] or (intent and intent[0])
    if intent:
        try:
            labels = json.loads(intent[1])
            if not isinstance(labels, list) or not all(isinstance(v, str) and v for v in labels):
                return None, "check_library"
            marks = set(labels)
        except (TypeError, ValueError):
            return None, "check_library"
    elif task["target_mark"]:
        marks = {task["target_mark"]}
    else:
        try:
            marks = set(file_marks(filename(task["uri"])))
        except (ValueError, IndexError):
            return None, "check_library"
    if task["target_mark"]:
        marks.add(task["target_mark"])
    key = task["canonical_key"]
    hidden = center.smart_groups.get_hidden_item_ids(user_id=uid)
    with center.db.catalog_db() as cat:
        if creator:
            mapped_roots = {pair[0]: root} if pair and inventory == tuple(pair) else roots
            rows = reconcile.creator_sources(cat, task, mapped_roots, hidden, original,
                                             allow_earlier=bool(pair and inventory == tuple(pair)))
            if len(rows) != 1:
                return None, "check_library" if rows else missing()
            iid = rows[0]["item_id"]
            lid, root = next((lid, r) for lid, r in roots.items() if r["key"] == rows[0]["library_key"])
            pair = (lid, root["digest"])
        else:
            visible, args = source_condition(inventory_scope(center.db, uid))
            items = cat.execute("SELECT id,canonical_key FROM catalog_items WHERE canonical_key=? OR number=? LIMIT 2",
                                (key, key)).fetchall()
            if not items:
                return None, missing()
            if len(items) != 1 or items[0]["canonical_key"] != key:
                return None, "check_library"
            iid = items[0]["id"]
            if (original and iid != original) or iid in hidden:
                return None, "check_library"
            rows = cat.execute(
                "SELECT cs.* FROM catalog_sources cs WHERE cs.item_id=? AND cs.library_key=? AND cs.is_online=1 AND "
                + visible + " AND (cs.file_size>0 OR cs.is_strm=1) AND cs.created_at>=?",
                (iid, root["key"], *args, task["created_at"]),
            ).fetchall()
            if not rows:
                return None, missing()
    found = []
    eligible = []
    for row in rows:
        path = row["file_path"]
        if (not _inside(path, root["root"]) or path.lower().endswith((".part",".tmp",".downloading"))
                or is_junk_ad_video(ntpath.basename(path)) or is_domain_companion(path, row["file_size"])):
            continue
        try:
            if marks.issubset(source_marks(row)):
                found.append(row["id"])
        except (TypeError, ValueError):
            if _candidate:
                return None, "check_library"
            continue
        if _candidate and not c.execute("SELECT 1 FROM download_matches WHERE source_id=? AND task_id!=?",
                                        (row["id"], tid)).fetchone():
            eligible.append(row)
    if _candidate:
        if found or len(eligible) != 1:
            return None, "check_library"
        row = eligible[0]
        name = q.safe_text(ntpath.basename(row["file_path"]), 240)
        if not name:
            return None, "check_library"
        return dict(source_id=row["id"], item_id=iid, file_name=name, library_name=root["name"],
                    library_id=pair[0], root_digest=pair[1]), ""
    if len(found) != 1:
        return None, "check_library"
    # One indexed source cannot satisfy two separate receipts.
    if c.execute("SELECT 1 FROM download_matches WHERE source_id=? AND task_id!=?",
                 (found[0], tid)).fetchone():
        return None, "check_library"
    if manual_target:
        # The goal can be met by an independent import. Without an acceptance
        # receipt, do not claim its file or publish it as a proven delivery.
        return iid, "owned_unconfirmed"
    saved = c.execute(
        "INSERT INTO download_matches(task_id,user_id,library_id,root_digest,source_id,confirmed_at) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET library_id=excluded.library_id,"
        "root_digest=excluded.root_digest,source_id=excluded.source_id,confirmed_at=excluded.confirmed_at "
        "WHERE user_id=excluded.user_id AND source_id IS NULL AND confirmed_at IS NULL",
        (tid, uid, pair[0], pair[1], found[0], utc_now_iso()),
    )
    if not saved.rowcount:
        return None, "match_changed"
    return iid, ""


def arrival_candidate(center, c, task, entry):
    """Find a unique unclaimed source without changing any receipt or match."""
    candidate, _ = match(center, c, task, entry, _candidate=True)
    return candidate


def mark_arrived(center, uid, task_id, revision):
    with center.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        q.check_user(c, uid)
        task = q.get_task(c, uid, task_id)
        if task["revision"] != revision or task["state"] != "downloaded" or "mark_arrived" not in q.actions(task):
            raise ValueError("任务已变化，请刷新后核对。")
        return q.update(c, task, "marked_arrived", state="completed", progress=100, issue="", not_before=0)


def confirm_arrival(center, uid, task_id, revision):
    with center.plugins._installation_lock, center.db.catalog_db() as cat, center.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        cat.execute("BEGIN IMMEDIATE")
        q.check_user(c, uid)
        task = q.get_task(c, uid, task_id)
        if task["revision"] != revision or task["state"] != "downloaded":
            raise ValueError("任务已变化，请刷新后核对。")
        entry = center.plugins.download_providers().get(task["provider"])
        if not entry:
            raise ValueError("原接收服务不可用。")
        linked, _ = match(center, c, task, entry)
        if not linked:
            candidate = arrival_candidate(center, c, task, entry)
            if not candidate:
                raise ValueError("没有唯一可确认的文件。")
            saved = c.execute(
                "INSERT INTO download_matches(task_id,user_id,library_id,root_digest,source_id,confirmed_at) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET library_id=excluded.library_id,"
                "root_digest=excluded.root_digest,source_id=excluded.source_id,confirmed_at=excluded.confirmed_at "
                "WHERE user_id=excluded.user_id AND source_id IS NULL AND confirmed_at IS NULL",
                (task_id, uid, candidate["library_id"], candidate["root_digest"], candidate["source_id"], utc_now_iso()))
            if not saved.rowcount:
                raise ValueError("匹配记录已变化。")
            linked = candidate["item_id"]
        return q.update(c, task, "confirmed_arrival", item_id=linked, state="completed", progress=100, issue="", not_before=0)


def explain(center, c, uid, tasks):
    """No scans or receiver calls. Only disclose a currently accessible confirmed source."""
    by_id = {t["task_id"]: t for t in tasks if t["state"] in ("downloaded", "completed", "needs_review")}
    if not by_id:
        return
    roots = _roots(center.db, uid)
    records = c.execute(
        "SELECT t.task_id,t.state,t.issue,t.item_id,t.target_mark,m.source_id,m.library_id,m.root_digest,"
        "t.remote_id!='' AND t.request_id!='' AND t.folder_id!='' AND NOT t.migration_hold AND NOT t.paused AS eligible,"
        "a.account_ref=t.account_ref AS same_account,a.state AS connection,"
        "d.name AS folder,b.library_id AS configured,b.root_digest AS configured_root "
        "FROM download_tasks t LEFT JOIN download_matches m ON m.task_id=t.task_id AND m.user_id=t.user_id "
        "LEFT JOIN download_accounts a ON a.provider=t.provider AND a.user_id=t.user_id "
        "LEFT JOIN download_inboxes b ON b.provider=t.provider AND b.user_id=t.user_id AND b.folder_id=t.folder_id "
        "AND b.account_ref=t.account_ref LEFT JOIN download_destinations d ON d.provider=t.provider AND "
        "d.user_id=t.user_id AND d.account_ref=t.account_ref AND d.folder_id=t.folder_id "
        "WHERE t.user_id=? AND t.task_id IN (SELECT value FROM json_each(?)) GROUP BY t.task_id",
        (uid, json.dumps(list(by_id))),
    ).fetchall()
    source_ids = [r["source_id"] for r in records if r["source_id"]]
    sources = {}
    if source_ids:
        hidden = center.smart_groups.get_hidden_item_ids(user_id=uid)
        with center.db.catalog_db() as cat:
            sources = {r["id"]:r for r in cat.execute(
                "SELECT id,item_id,library_key,file_path FROM catalog_sources WHERE is_online=1 "
                "AND id IN (SELECT value FROM json_each(?))", (json.dumps(source_ids),),
            ) if r["item_id"] not in hidden}
    for row in records:
        item = by_id[row["task_id"]]
        intent = item.get("intent", {})
        folder = intent.get("folder") or q.safe_text(row["folder"], 96)
        marks = intent.get("marks") or ([row["target_mark"]] if row["target_mark"] else [])
        label = " · ".join(marks) or "本次所选版本"
        root = roots.get(row["library_id"] or row["configured"])
        if root and (row["root_digest"] or row["configured_root"]) != root["digest"]:
            root = None
        if row["state"] == "completed":
            src = sources.get(row["source_id"])
            if (root and src and src["item_id"] == row["item_id"] and src["library_key"] == root["key"]
                    and _inside(src["file_path"], root["root"])):
                item.update(matched_item_id=row["item_id"], matched_source_id=row["source_id"])
            continue
        if row["state"] != "downloaded":
            continue
        # Only a confirmed match follows its immutable recorded source.
        # Pending tasks use the owner's current explicit association.
        configured = roots.get(row["configured"])
        mapped = bool(configured and configured["digest"] == row["configured_root"])
        connected = bool(row["same_account"] and row["connection"] in BOUND)
        item["match_state"] = "indexed" if mapped else "mapping"
        item["match_library"] = configured["name"] if mapped else ""
        item["can_pair_arrival"] = bool(connected and row["eligible"] and not row["configured"] and roots)
        location = f"「{folder}」" if folder else "所选目录"
        if not connected:
            item["reason"] = f"云端下载已完成。请检查原网盘账号的连接，恢复后将继续核对{label}。"
        elif mapped:
            item["reason"] = (f"已下载到云盘{location}。正在自动核对「{configured['name']}」中的{label}，"
                              "识别到唯一匹配文件后会显示已入库。")
        elif row["configured"]:
            item["reason"] = "原片库位置或访问权限有变化，请在服务设置中检查原关联。"
        elif not roots:
            item["reason"] = f"已下载到云盘{location}。还没有可用的网盘库，请先添加对应的挂载或 STRM 目录。"
        else:
            item["reason"] = f"已下载到云盘{location}。首次选择它对应的片库后，同一文件夹会自动核对。"
        item["check_hint"] = ("核对会定向检查关联目录，不会重下或保存到本地。" if mapped else
                              "尚未关联目录，核对不触发扫描、重下或保存到本地。")
        if row["issue"] in ("", "check_library"):
            task = q.get_task(c, uid, row["task_id"])
            entry = center.plugins.download_providers().get(task["provider"])
            candidate = arrival_candidate(center, c, task, entry) if entry else None
            if candidate:
                item["arrival_candidate"] = {k: candidate[k] for k in ("source_id", "item_id", "file_name", "library_name")}
                item["can_confirm_arrival"] = True
                item["actions"] = [action for action in item.get("actions", []) if action != "mark_arrived"]
                item["reason"] = "云端已完成，目标片库中已找到对应新文件（文件名与所选标记不完全一致），可点「确认已入库」收口。"
    from server.downloads import reconcile
    reconcile.explain(center, c, uid, by_id, roots)
