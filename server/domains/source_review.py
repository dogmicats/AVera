"""Personal review and reversible administrator actions on catalog records only."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import secrets
import sqlite3
import unicodedata

from fastapi import HTTPException

from server.db.canonical import extract_disc_part, is_domain_companion, is_junk_ad_video
from server.db.connection import utc_now_iso
from server.domains.file_facts import Evidence
from server.ingest.inventory import source_condition
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.providers.base import source_filename
from server.providers.local_dir import is_sidecar_video_file
from server.providers.promotions import promotion_names
from server.rbac import resolve_allowed_library_keys


SMALL = 16 * 1024**2
MAX_CHECK = 64 * 1024**2
SUPPORT = re.compile(r"(?<![a-z])(?:sample|teaser|trailer|promo|preview)(?![a-z])|预告|预览|宣传片|推广|扫码|试看|试播|片花|花絮|广告", re.I)
EPISODE = re.compile(r"(?:第\s*\d+\s*[集话話]|(?:^|[^a-z])(?:s\d+)?e(?:p)?\s*\d+)", re.I)
TYPES = ("pending", "kept", "ignored", "missing", "small", "removed")


def _hash(*data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()[:32]


def _text(value):
    safe = re.sub(r"[\x00-\x1f\x7f]+", " ", value or "").strip()
    if "://" in safe or safe.lower().startswith(("magnet:", "ed2k:")):
        return ""
    return safe[:240]


def _signature(row, missing_at, replaced_at):
    # A verified move preserves a decision. A new file or a new absence does not.
    return _hash(row["item_id"], row["id"], row["library_key"], row["provider"], row["created_at"],
                 row["file_size"], row["oshash"], row["file_path"] if not row["oshash"] else "",
                 replaced_at, missing_at, json.loads(row["media_info_json"] or "{}").get("mount_stamp_ns"))


def _reason(row, leaf, seconds, same_size, same_leaf, adjacent, promotion=False):
    size = row["file_size"]
    if not 0 < size <= MAX_CHECK:
        return ""
    if row["disc_part"] or extract_disc_part(Path(leaf).stem):
        return ""
    if promotion and not row["episode_no"] and row["content_type"] != "comic_3d" and not EPISODE.search(leaf):
        return "文件名有推广用语、变形网址或成组推广特征。请对照原片确认。"
    if is_domain_companion(row["file_path"], size):
        return "编号文件夹中的独立域名小视频，可能是随包内容。"
    if is_junk_ad_video(leaf):
        return "文件名包含常见推广用语，请对照正片。"
    if row["content_type"] == "comic_3d" or row["episode_no"] or EPISODE.search(leaf):
        return ""
    labeled = bool(SUPPORT.search(leaf) or is_sidecar_video_file(Path(leaf)))
    if labeled and (adjacent or seconds and seconds <= 180):
        return "有预告或推广等附属片段标记，" + ("同目录还有较大的视频。" if adjacent else "实测不超过 3 分钟。")
    if size <= SMALL and same_leaf >= 3:
        return f"在 {same_leaf} 个目录发现同名、同字节数的小视频。请确认是不是重复附带的片段。"
    if size <= SMALL and adjacent and same_size >= 3:
        return f"与较大文件同目录，且 {same_size} 个目录有相同字节数的小文件。请核实是否同一内容。"
    return ""


def _candidates(ctx, user, catalog, choices, protected=None):
    hidden = ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=user.user_id)
    allowed = resolve_allowed_library_keys(ctx, user)
    condition, args = source_condition(allowed)
    cloud, roots = get_cloud_mount_scope(ctx.db)
    facts = Evidence(catalog)
    largest, repeats, names, candidates = defaultdict(int), defaultdict(set), defaultdict(set), []
    folders = defaultdict(set)
    for row in catalog.execute(
        "SELECT cs.*,i.title,i.number,i.canonical_key,i.episode_no,i.content_type,l.name AS library,l.root_path AS root,change.seq AS seq "
        "FROM catalog_sources cs JOIN catalog_items i ON i.id=cs.item_id "
        "LEFT JOIN libraries l ON l.library_key=cs.library_key LEFT JOIN inventory_changes change ON change.item_id=i.id "
        "WHERE cs.is_strm=0 AND cs.provider IN ('local','legacy_amane') AND cs.file_path!='' "
        f"AND {condition}", args,
    ):
        if row["item_id"] in hidden or "://" in row["file_path"]:
            continue
        obs = facts.observed.get(row["id"])
        missing_at = obs["missing_at"] if obs and not row["is_online"] else ""
        parent = (row["library_key"], row["file_path"].replace("\\", "/").rpartition("/")[0])
        size = row["file_size"]
        largest[parent] = max(largest[parent], size)
        if 0 < size <= SMALL:
            repeats[size].add(parent)
            names[size, source_filename(row["file_path"]).casefold()].add(parent)
        if missing_at or 0 < size <= MAX_CHECK:
            candidates.append((row, parent, missing_at))
            if row["is_online"]:
                folders[parent].add(source_filename(row["file_path"]))
    promotions = {folder: promotion_names(files) for folder, files in folders.items()}
    for row, parent, missing_at in candidates:
        sid = row["id"]
        leaf = source_filename(row["file_path"])
        promotion = leaf in promotions.get(parent, ())
        filename = _text(leaf)
        if not filename:
            continue
        obs = facts.observed.get(sid)
        signature = _signature(row, missing_at, obs["replaced_at"] if obs else "")
        missing = bool(missing_at)
        topic = "location" if missing else "clip"
        saved = choices.get((sid, topic))
        choice = saved["choice"] if saved and saved["signature"] == signature else ""
        size = row["file_size"]
        small = 0 < size <= SMALL
        mounted = row["library_key"] in cloud or is_path_on_cloud_mount(row["file_path"], roots)
        fact = facts.measure(row, "cloud" if mounted else "local", row["library"] or "", allowed=allowed)["fact"]
        if missing:
            reason = "同一磁盘和目录完整检查后，原位置找不到文件。记录和观看进度仍在。"
        else:
            reason = _reason(row, filename, fact["seconds"], len(repeats[size]),
                             len(names[size, filename.casefold()]), largest[parent] >= size * 5, promotion)
        state = choice or ("missing" if missing else "pending" if reason else "small")
        if state == "small" and not small:
            continue
        stamp = _hash(user.user_id, signature, choice, saved["decided_at"] if choice else "",
                      row["file_path"], row["is_online"], state, row["seq"], row["canonical_key"],
                      row["root"], row["media_info_json"], row["external_id"], row["updated_at"])
        blocked = ""
        if state in ("pending", "small"):
            if not row["is_online"] or row["provider"] != "local" or not row["root"]:
                blocked = "仅可移出当前在线且归属明确的片源。"
            elif protected and sid in protected:
                blocked = "已有保留决定、任务或其他关联，请先核对。"
            elif json.loads(row["media_info_json"] or "{}").get("manual_assignment"):
                blocked = "已手动指定作品，保留片源。"
        data = dict(can_remove=state in ("pending", "small") and not blocked, block_reason=blocked,
                    item_id=row["item_id"], source_id=sid, stamp=stamp, title=_text(row["title"]),
                    canonical_key=_text(row["canonical_key"]),
                    number=_text(row["number"]), filename=filename, library=_text(fact["library"]),
                    reason=reason or "仅按体积列出，可能是正常短片。", state=state, online=fact["online"],
                    missing=missing, size_bytes=fact["bytes"], duration=fact["seconds"],
                    where="网盘" if mounted else "本地")
        yield data, small, topic, signature


def _choices(conn, uid):
    return {(r["source_id"], r["topic"]): r for r in conn.execute(
        "SELECT * FROM personal_source_checks WHERE user_id=?", (uid,))}


def listing(ctx, user, group, q, offset):
    def key(text):
        return unicodedata.normalize("NFKC", text).casefold()
    counts, items = dict.fromkeys(TYPES, 0), []
    needle = key(q.strip())
    with ctx.db.user_db() as conn:
        choices = _choices(conn, user.user_id)
        protected = _user_protected(conn)
    with ctx.db.catalog_db() as catalog:
        catalog.execute("BEGIN")
        protected.update(_catalog_protected(catalog))
        for row in _removed(ctx, user, catalog):
            if not needle or any(needle in key(row[k]) for k in ("filename", "title", "number", "library")):
                counts["removed"] += 1
                if group == "removed":
                    items.append(row)
        for row, small, _, _ in _candidates(ctx, user, catalog, choices, protected):
            if needle and not any(needle in key(row[k]) for k in ("filename", "title", "number", "library")):
                continue
            state = row["state"]
            if state != "small":
                counts[state] += 1
            if small:
                counts["small"] += 1
            if state == group or group == "small" and small:
                items.append(row)
    items.sort(key=lambda item: (-item["source_id"], item["item_id"]))
    return dict(items=items[offset:offset + 30], total=len(items), offset=offset, counts=counts, can_manage=True)


def decide(ctx, user, sid, stamp, action):
    with ctx.db.user_db() as conn, ctx.db.catalog_db() as catalog:
        conn.execute("BEGIN IMMEDIATE")
        catalog.execute("BEGIN")
        choices = _choices(conn, user.user_id)
        found = next((c for c in _candidates(ctx, user, catalog, choices) if c[0]["source_id"] == sid), None)
        if not found:
            raise HTTPException(404, "这条核对记录已不在当前列表，刷新后查看。")
        row, _, topic, signature = found
        existing = row["state"] in ("kept", "ignored")
        if (row["stamp"] != stamp or existing != (action == "reset") or
                (action == "keep" and row["missing"])):
            raise HTTPException(409, "片源或你的决定有变化，刷新后再核对。")
        if action == "reset":
            conn.execute("DELETE FROM personal_source_checks WHERE user_id=? AND source_id=? AND topic=?",
                         (user.user_id, sid, topic))
        else:
            conn.execute("INSERT OR REPLACE INTO personal_source_checks"
                         "(user_id,source_id,topic,signature,choice,decided_at) VALUES(?,?,?,?,?,?)",
                         (user.user_id, sid, topic, signature, "kept" if action == "keep" else "ignored", utc_now_iso()))
    return {"ok": True}


def _user_protected(conn):
    return {r[0] for r in conn.execute(
        "SELECT source_id FROM personal_source_checks WHERE choice='kept' "
        "UNION SELECT source_id FROM local_copy_jobs UNION SELECT local_source_id FROM local_copy_jobs "
        "UNION SELECT source_id FROM download_matches UNION SELECT source_id FROM download_inventory_reviews "
        "UNION SELECT source_id FROM organize_ledger WHERE status!='rolled_back' "
        "UNION SELECT source_id FROM subtitle_sidecars"
    )}


def _catalog_protected(c):
    return {r[0] for r in c.execute(
        "SELECT local_source_id FROM local_copy_proofs UNION SELECT origin_source_id FROM local_copy_proofs "
        "UNION SELECT source_a_id FROM duplicate_candidates UNION SELECT source_b_id FROM duplicate_candidates "
        "UNION SELECT s.id FROM catalog_sources s JOIN recycle_bin_records b ON b.original_path=s.file_path "
        "WHERE b.restored_at=''"
    )}


def _removed(ctx, user, catalog):
    hidden = ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=user.user_id, include_removed=True)
    allowed = resolve_allowed_library_keys(ctx, user)
    cloud, roots = get_cloud_mount_scope(ctx.db)
    for r in catalog.execute(
        "SELECT r.source_id,r.item_id,r.file_path,r.library_key,r.revision,r.file_size,l.name,l.root_path,"
        "i.canonical_key,i.number,i.title FROM removed_review_sources r JOIN catalog_items i ON i.id=r.item_id "
        "JOIN libraries l ON l.library_key=r.library_key"
    ):
        if r["item_id"] in hidden or (allowed is not None and r["library_key"] not in allowed):
            continue
        mounted = r["library_key"] in cloud or is_path_on_cloud_mount(r["file_path"], roots)
        yield dict(source_id=r["source_id"], item_id=r["item_id"], state="removed",
                   stamp=_hash(user.user_id, "removed", r["revision"], r["root_path"], r["canonical_key"]),
                   filename=_text(source_filename(r["file_path"])), library=_text(r["name"]),
                   where="网盘" if mounted else "本地", size_bytes=r["file_size"], duration=None,
                   canonical_key=_text(r["canonical_key"]), title=_text(r["title"]), number=_text(r["number"]),
                   online=False, missing=False, can_remove=False, block_reason="",
                   reason="已移出片库，原文件未动。")


# Only the relationships that cascade on source removal. Copies, matches and active work
# are protected above. Keep stable IDs so personal progress and original evidence survive.
_RELATED = ("source_observations", "source_locations", "video_fingerprints")


def _archive(c, sid):
    row = dict(c.execute("SELECT * FROM catalog_sources WHERE id=?", (sid,)).fetchone())
    identity = c.execute(
        "SELECT i.canonical_key,l.root_path FROM catalog_items i JOIN libraries l ON l.library_key=? WHERE i.id=?",
        (row["library_key"], row["item_id"]),
    ).fetchone()
    snapshot = dict(source=row, identity=list(identity))
    for table in _RELATED:
        value = c.execute(f"SELECT * FROM {table} WHERE source_id=?", (sid,)).fetchone()
        if value:
            snapshot[table] = dict(value)
    stamp = json.loads(row["media_info_json"] or "{}").get("mount_stamp_ns") or 0
    c.execute(
        "INSERT INTO removed_review_sources(source_id,item_id,library_key,file_path,file_size,oshash,"
        "mount_stamp_ns,snapshot,revision) VALUES(?,?,?,?,?,?,?,?,?)",
        (sid, row["item_id"], row["library_key"], row["file_path"], row["file_size"], row["oshash"],
         stamp, json.dumps(snapshot, ensure_ascii=False), secrets.token_hex(16)),
    )
    c.execute("DELETE FROM catalog_sources WHERE id=?", (sid,))


def _restore(c, sid):
    saved = c.execute(
        "SELECT r.*,i.canonical_key,l.root_path FROM removed_review_sources r "
        "JOIN catalog_items i ON i.id=r.item_id JOIN libraries l ON l.library_key=r.library_key "
        "WHERE r.source_id=?", (sid,),
    ).fetchone()
    snapshot = json.loads(saved["snapshot"])
    if snapshot["identity"] != [saved["canonical_key"], saved["root_path"]] or c.execute(
        "SELECT 1 FROM catalog_sources WHERE id=? OR (library_key=? AND file_path=?)",
        (sid, saved["library_key"], saved["file_path"]),
    ).fetchone():
        raise HTTPException(409, "原位置或作品已变化，未覆盖已有片源。请刷新后核对。")
    for table in ("catalog_sources", *_RELATED):
        values = snapshot.get("source" if table == "catalog_sources" else table)
        if values:
            cols = [r["name"] for r in c.execute(f"PRAGMA table_info({table})") if r["name"] in values]
            c.execute(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                      tuple(values[col] for col in cols))
    c.execute("DELETE FROM removed_review_sources WHERE source_id=?", (sid,))


def batch(ctx, user, action, items):
    requested = {entry.source_id: entry.stamp for entry in items}
    if len(requested) != len(items):
        raise HTTPException(422, "选择里有重复文件，请重新勾选。")
    try:
        with ctx.db.user_db() as u, ctx.db.catalog_db() as c:
            # Same lock order as keep/ignore. Re-evaluate the entire selection before the first write.
            u.execute("BEGIN IMMEDIATE")
            c.execute("BEGIN IMMEDIATE")
            protected = _user_protected(u) | _catalog_protected(c)
            if action == "remove":
                rows = (row for row, _, _, _ in _candidates(ctx, user, c, _choices(u, user.user_id), protected)
                        if row["can_remove"])
            else:
                rows = _removed(ctx, user, c)
            valid = {row["source_id"]: row["stamp"] for row in rows if row["source_id"] in requested}
            if valid != requested or protected.intersection(requested):
                raise HTTPException(409, "选择中有文件已变化、已保留或有任务关联。本次未处理，请刷新后重新选择。")
            for sid in requested:
                if action == "remove":
                    _archive(c, sid)
                else:
                    _restore(c, sid)
    except sqlite3.OperationalError as exc:
        if "locked" not in str(exc) and "busy" not in str(exc):
            raise
        raise HTTPException(409, "片库正在处理其他任务，未改动，请稍后刷新。") from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "片源存在关联或冲突，本次未处理，请刷新后核对。") from exc
    return {"ok": True, "changed": len(requested)}
