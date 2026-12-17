"""Optional one-to-one mapping of cloud download folders to indexed cloud roots.

No traversal, scans, network probes, or opening media on the queue path.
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


def manage(center, uid, pid, change=None):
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
            return _status(c, uid, pid, ref, roots, locations)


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


def match(center, c, task):
    """A receiver receipt and a matching catalog source are separate evidence."""
    pair = pin(c, task)
    if pair is None:
        return None, "unmapped"
    if not pair:
        return None, "match_changed"
    uid, tid = task["user_id"], task["task_id"]
    root = _roots(center.db, uid).get(pair[0])
    if not root or root["digest"] != pair[1]:
        return None, "match_changed"
    intent = c.execute("SELECT original_id,marks_json FROM download_intents WHERE user_id=? AND task_id=?",
                       (uid, tid)).fetchone()
    original = task["original_item_id"] or (intent and intent[0])
    if intent:
        marks = set(json.loads(intent[1]))
    elif task["target_mark"]:
        marks = {task["target_mark"]}
    else:
        try:
            marks = set(file_marks(filename(task["uri"])))
        except (ValueError, IndexError):
            return None, "check_library"
    key = task["canonical_key"]
    visible, args = source_condition(inventory_scope(center.db, uid))
    with center.db.catalog_db() as cat:
        items = cat.execute("SELECT id,canonical_key FROM catalog_items WHERE canonical_key=? OR number=? LIMIT 2",
                            (key, key)).fetchall()
        if len(items) != 1 or items[0]["canonical_key"] != key:
            return None, "check_library"
        iid = items[0]["id"]
        if (original and iid != original) or iid in center.smart_groups.get_hidden_item_ids(user_id=uid):
            return None, "check_library"
        rows = cat.execute(
            "SELECT cs.* FROM catalog_sources cs WHERE cs.item_id=? AND cs.library_key=? AND cs.is_online=1 AND "
            + visible + " AND (cs.file_size>0 OR cs.is_strm=1) AND cs.created_at>=?",
            (iid, root["key"], *args, task["created_at"]),
        ).fetchall()
    found = []
    for row in rows:
        path = row["file_path"]
        if (not _inside(path, root["root"]) or path.lower().endswith((".part",".tmp",".downloading"))
                or is_junk_ad_video(ntpath.basename(path)) or is_domain_companion(path, row["file_size"])):
            continue
        try:
            if marks.issubset(source_marks(row)):
                found.append(row["id"])
        except (TypeError, ValueError):
            continue
    if len(found) != 1:
        return None, "check_library"
    c.execute("UPDATE download_matches SET source_id=?,confirmed_at=? WHERE user_id=? AND task_id=?",
              (found[0], utc_now_iso(), uid, tid))
    return iid, ""


def explain(center, c, uid, tasks):
    """No scans or receiver calls. Only disclose a currently accessible confirmed source."""
    by_id = {t["task_id"]: t for t in tasks if t["state"] in ("downloaded", "completed", "needs_review")}
    if not by_id:
        return
    roots = _roots(center.db, uid)
    records = c.execute(
        "SELECT t.task_id,t.state,t.issue,t.item_id,t.target_mark,m.source_id,m.library_id,m.root_digest,"
        "d.name AS folder,b.library_id AS configured,b.root_digest AS configured_root "
        "FROM download_tasks t LEFT JOIN download_matches m ON m.task_id=t.task_id AND m.user_id=t.user_id "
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
        mapped = root and root["digest"] == row["configured_root"] and (
            not row["library_id"] or row["library_id"] == row["configured"])
        item["match_state"] = "indexed" if mapped else "mapping"
        item["match_library"] = root["name"] if mapped else ""
        location = f"「{folder}」" if folder else "所选目录"
        if mapped:
            item["reason"] = (f"已下载到云盘{location}。正在等「{root['name']}」识别{label}。"
                              "可检查云盘文件和片库扫描进度。")
        else:
            item["reason"] = f"已下载到云盘{location}。核对{label}入库前，请在服务设置关联对应网盘库。"
        item["check_hint"] = "核对只查看已索引的文件，不触发扫描、重下或保存到本地。"
