"""Read existing personal records together, without inferring a rating from playback."""
from __future__ import annotations

from collections import defaultdict
import json
from typing import Any

from server.domains import playback_history
from server.domains.local_samples import local_revision, potentially_local
from server.ingest.inventory import owned_condition
from server.media.cloud_guard import get_cloud_mount_scope

PAGE_SIZE = 12
PICK_VERSION = 1


def pick_url(fid: int, ms: int, *, live=False) -> str:
    part, ext = ("live", "webp") if live else ("pick", "jpg")
    return f"/api/user/highlights/{part}/{fid}/{ms}.{ext}?v={PICK_VERSION}"


def _works(db, allowed, *, keys=None, iid=None):
    """Restrict at the catalog before bringing any personal text into the response."""
    where, args = ("1", ()) if allowed is None else owned_condition(allowed)
    if iid is not None:
        where += " AND ci.id=?"
        args = (*args, iid)
    elif not keys:
        return {}
    else:
        where += " AND ci.canonical_key IN (SELECT value FROM json_each(?))"
        args = (*args, json.dumps(list(keys)))
    with db.catalog_db() as conn:
        return {row["canonical_key"]: dict(row) for row in conn.execute(
            "SELECT ci.id,ci.canonical_key,ci.number,ci.title,ci.poster_path FROM catalog_items ci WHERE " + where, args,
        )}


def _record_rows(db, uid, *, key=None, page=None, query=""):
    """One record per personal action. The index reads only dates, keys and actual text hits."""
    # Static collections are work-level. A playlist segment does not make its
    # work a member of a static folder.
    tables = [
        ("favorite", "favorites", "created_at", "0", "''", "''", "0", "''", "''", ""),
        ("score", "user_ratings", "updated_at", "score", "''", "''", "0", "''", "''", " AND score>0"),
        ("list", "collection_items", "created_at", "collection_id",
         "(SELECT name FROM collections WHERE id=r.collection_id AND user_id=r.user_id AND kind='static')",
         "''", "0", "''", "''", " AND start_ms=0 AND end_ms=0"),
        ("comment", "user_comments", "updated_at", "id", "body", "''", "0", "''", "''", ""),
        ("annotation", "annotations", "created_at", "id", "body",
         "CASE WHEN needs_version_match=1 THEN '' ELSE file_key END", "t_ms", "source_stamp", "''", ""),
        ("pick", "frame_picks", "created_at", "CASE WHEN file_id<0 THEN -file_id ELSE 0 END", "''", "CASE WHEN file_id>0 THEN 'f'||file_id ELSE '' END",
         "ms", "source_stamp", "file_revision", ""),
    ]
    params: dict[str, Any] = {"uid": uid, "query": query}
    clause = " WHERE user_id=:uid"
    if key is not None:
        clause += " AND canonical_key=:key"
        params["key"] = key
    if page is not None:
        clause += " AND canonical_key IN (SELECT value FROM json_each(:keys))"
        params["keys"] = json.dumps(page)
    selects = []
    for kind, table, date, rid, text, file_key, position, stamp, rev, extra in tables:
        selects.append(
            f"SELECT canonical_key,'{kind}' AS kind,{date} AS at,{rid} AS id,{text} AS body,"
            f"{file_key} AS fk,{position} AS ms,{stamp} AS stamp,{rev} AS revision FROM {table} r" + clause + extra
        )
    sql = " UNION ALL ".join(selects)
    if page is None and key is None:
        sql = (
            "SELECT canonical_key,kind,at,fk,CASE WHEN :query!='' AND instr(lower(body),lower(:query))>0 "
            "THEN body ELSE '' END AS body FROM (" + sql + ") WHERE body IS NOT NULL"
        )
    with db.user_db() as conn:
        return conn.execute(sql + " ORDER BY at DESC,canonical_key", params).fetchall()


def _visible(row, allowed, versions):
    # Unassigned historical text belongs to the account, not to whichever
    # edition currently sorts first. Known inaccessible files stay private.
    return allowed is None or not row["fk"] or row["fk"] in versions


def browse(ctx, uid: int, allowed, query: str, offset: int):
    rows = _record_rows(ctx.db, uid, query=query)
    candidates = _works(ctx.db, allowed, keys={r["canonical_key"] for r in rows})
    versions = playback_history.sources_for(ctx.db, candidates, allowed) if allowed is not None else {}
    ordered, hits = {}, {}
    needle = query.casefold()
    for row in rows:
        ck = row["canonical_key"]
        work = candidates.get(ck)
        if not work or not _visible(row, allowed, versions.get(ck, {})):
            continue
        ordered.setdefault(ck, work)
        if needle and row["body"]:
            hits.setdefault(ck, row["body"])
    selected = [ck for ck, work in ordered.items() if not needle or ck in hits or any(
        needle in str(val or "").casefold() for val in (ck, work["number"], work["title"])
    )]
    page = selected[offset:offset + PAGE_SIZE]
    items = []
    if page:
        subset = {ck: ordered[ck] for ck in page}
        details = _record_rows(ctx.db, uid, page=page)
        items = _assemble(ctx, allowed, subset, details, compact=True)
        for item in items:
            match = hits.get(item.pop("_key"), "")
            if match:
                start = max(0, match.casefold().find(needle) - 24)
                item["match"] = ("…" if start else "") + match[start:start + 100]
    return {"items": items, "total": len(selected),
            "next_offset": offset + PAGE_SIZE if offset + PAGE_SIZE < len(selected) else None}


def one(ctx, uid: int, allowed, iid: int):
    works = _works(ctx.db, allowed, iid=iid)
    if not works:
        return None
    ck = next(iter(works))
    details = _record_rows(ctx.db, uid, key=ck)
    items = _assemble(ctx, allowed, works, details, compact=False)
    return items[0] if items else None


def locate(row, versions):
    """Return a catalog-backed status. Never ask cloud media for a byte here."""
    fk, stamp = row["fk"], row["stamp"]
    source = versions.get(fk)
    if not fk:
        return 0, "unknown", "历史记录未区分版本"
    if source and not source["online"]:
        return 0, "offline", source["label"] + " · 暂时离线"
    # A snap may already know the hash before the background scan does.
    # Keep the exact ID eligible for a fresh byte check in verified_play.
    if source and stamp and not source["stamp"] and row["revision"]:
        return int(fk[1:]), "matched", source["label"]
    matched, status, label = playback_history.match_source(fk, stamp, versions)
    if status != "matched":
        if source:
            return 0, "changed", "原文件已变化，记录仍保留"
        return 0, "unknown", "还没找到原来的版本"
    return int(matched[1:]), "matched", label


def _assemble(ctx, allowed, works, records, *, compact):
    versions = playback_history.sources_for(ctx.db, works, allowed)
    by_key = defaultdict(list)
    for r in records:
        if r["body"] is not None and _visible(r, allowed, versions.get(r["canonical_key"], {})):
            by_key[r["canonical_key"]].append(r)
    results = []
    for ck, work in works.items():
        related = by_key[ck]
        if not related:
            continue
        iid = work["id"]
        item = {
            "item_id": iid, "number": work["number"] or "", "title": work["title"] or work["number"] or ck,
            "poster": ctx.sign_media_urls(iid).get("thumb_md", "") if work["poster_path"] else "",
            "favorite": False, "score": 0, "collections": [], "comments": [], "moments": [],
            "moment_count": 0, "comment_count": 0, "updated_at": related[0]["at"],
        }
        if compact:
            item["_key"] = ck
        for r in related:
            kind = r["kind"]
            if kind == "favorite":
                item["favorite"] = True
            elif kind == "score":
                item["score"] = r["id"]
            elif kind == "list":
                item["collections"].append({"id": r["id"], "name": r["body"]})
            elif kind == "comment":
                item["comment_count"] += 1
                if not compact or not item["comments"]:
                    item["comments"].append({"id": r["id"], "body": r["body"], "at": r["at"]})
            else:
                item["moment_count"] += 1
                if compact and len(item["moments"]) >= 2:
                    continue
                sid, status, label = locate(r, versions[ck])
                image = ""
                if kind == "pick" and r["fk"] and r["fk"] in versions[ck]:
                    fid = int(r["fk"][1:])
                    if (ctx.media_exp.picks_dir / str(fid) / f'{r["ms"]}.jpg').is_file():
                        image = pick_url(fid, r["ms"])
                item["moments"].append({
                    "kind": kind, "id": r["id"], "source_id": sid, "record_key": r["fk"], "ms": r["ms"], "body": r["body"],
                    "url": image, "at": r["at"], "label": label, "status": status,
                })
        results.append(item)
    return results


def verified_play(ctx, uid, allowed, iid, *, kind, record_id, source_id, ms):
    works = _works(ctx.db, allowed, iid=iid)
    if not works or not source_id:
        return None
    ck = next(iter(works))
    versions = playback_history.sources_for(ctx.db, works, allowed)[ck]
    matching = [
        r for r in _record_rows(ctx.db, uid, key=ck)
        if r["kind"] == kind and r["id"] == record_id and r["ms"] == ms and _visible(r, allowed, versions)
        and locate(r, versions)[0] == source_id
    ]
    if len(matching) != 1:
        return None
    original = matching[0]
    if not verify_edition(ctx.db, iid, source_id, ms, original["stamp"], original["revision"],
                          original["fk"] == f"f{source_id}"):
        return None
    return {"ok": True, "source_id": source_id, "ms": ms}


def verify_edition(db, iid, sid, ms, stamp, revision, same_id=True):
    from server.media.fingerprint import compute_oshash
    from server.media.live_portrait import resolve_local_item_video

    with db.catalog_db() as conn:
        row = conn.execute(
            "SELECT cs.*,l.provider AS library_provider FROM catalog_sources cs "
            "LEFT JOIN libraries l ON l.library_key=cs.library_key WHERE cs.id=? AND cs.item_id=? AND cs.is_online=1",
            (sid, iid),
        ).fetchone()
    if not row or (row["duration_sec"] and ms >= row["duration_sec"] * 1000):
        return False
    if not potentially_local(row, get_cloud_mount_scope(db)):
        # Remote and mounted editions are never inspected to resolve a memory.
        return same_id and not revision
    try:
        selected = resolve_local_item_video(db, iid, sid, exact=True)
        if not selected or selected[0] != sid:
            return False
        path = selected[1]
        stat = path.stat()
        if not stat.st_size or (row["file_size"] and stat.st_size != row["file_size"]):
            return False
        if same_id and revision and local_revision(sid, path) != revision and not stamp:
            return False
        if stamp:
            return f"{compute_oshash(path)}:{stat.st_size}" == stamp
        return same_id
    except (ValueError, OSError, RuntimeError):
        return False
