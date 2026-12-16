"""Read existing personal records together, without inferring a rating from playback."""
from __future__ import annotations

from collections import defaultdict
from itertools import islice
import json
from pathlib import Path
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
            f"{file_key} AS fk,{position} AS ms,{stamp} AS stamp,{rev} AS revision,"
            f"0 AS end_ms,0 AS playlist_id,0 AS quick_save,NULL AS search_body FROM {table} r" + clause + extra
        )
    selects.append(
        "SELECT canonical_key, r.moment_kind AS kind, r.created_at AS at, r.id, "
        "coalesce(nullif(trim(r.label),''),nullif(trim(r.quote_text),''),p.name) AS body, "
        "r.file_key AS fk,r.start_ms AS ms,r.source_stamp AS stamp,r.file_revision AS revision,"
        "r.end_ms,r.playlist_id,p.quick_save,"
        # Search fields separately. A fragment of a label joined to a playlist name isn't a quote.
        "CASE WHEN :query!='' THEN CASE "
        "WHEN instr(lower(r.quote_text),lower(:query))>0 THEN r.quote_text "
        "WHEN instr(lower(r.label),lower(:query))>0 THEN r.label "
        "WHEN instr(lower(p.name),lower(:query))>0 THEN p.name END "
        "END AS search_body FROM moment_playlist_items r "
        "JOIN moment_playlists p ON p.id=r.playlist_id" + clause
    )
    sql = " UNION ALL ".join(selects)
    if page is None and key is None:
        sql = (
            "SELECT canonical_key,kind,at,fk,CASE WHEN :query!='' AND instr(lower(coalesce(search_body,body)),lower(:query))>0 "
            "THEN coalesce(search_body,body) ELSE '' END AS body FROM (" + sql + ") WHERE body IS NOT NULL"
        )
    with db.user_db() as conn:
        return conn.execute(sql + " ORDER BY at DESC,canonical_key", params).fetchall()


def _visible(row, allowed, versions):
    # Unassigned historical text belongs to the account, not to whichever
    # edition currently sorts first. Known inaccessible files stay private.
    return allowed is None or not row["fk"] or row["fk"] in versions


def browse(ctx, uid: int, allowed, query: str, offset: int):
    rows = _record_rows(ctx.db, uid, query=query)
    if not rows:
        return {"items": [], "total": 0, "next_offset": None}
    candidates = _works(ctx.db, allowed, keys={r["canonical_key"] for r in rows})
    # The personal search surface follows the same private-group rule as catalog search.
    # Direct access to an authorized work from its own group still shows its full record.
    hidden = ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=uid)
    candidates = {key: work for key, work in candidates.items() if work["id"] not in hidden}
    versions = playback_history.sources_for(ctx.db, candidates, allowed) if allowed is not None else {}
    ordered, hits = {}, set()
    needle = query.casefold()
    for row in rows:
        ck = row["canonical_key"]
        work = candidates.get(ck)
        if not work or not _visible(row, allowed, versions.get(ck, {})):
            continue
        ordered.setdefault(ck, work)
        if needle and row["body"]:
            hits.add(ck)
    selected = [ck for ck, work in ordered.items() if not needle or ck in hits or any(
        needle in str(val or "").casefold() for val in (ck, work["number"], work["title"])
    )]
    page = selected[offset:offset + PAGE_SIZE]
    items = []
    if page:
        subset = {ck: ordered[ck] for ck in page}
        details = _record_rows(ctx.db, uid, page=page, query=query)
        items = _assemble(ctx, allowed, subset, details, compact=True, query=query)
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


def _snippet(text, needle):
    """Keep the actual phrase, including queries longer than the usual excerpt."""
    start = max(0, text.casefold().find(needle) - 24)
    end = start + max(100, len(needle) + 48)
    return ("…" if start else "") + text[start:end] + ("…" if len(text) > end else "")


def _preview_rows(item, related, moments, query):
    """Pick actual hits before clipping. Full lists keep every independently editable copy."""
    needle = query.casefold()
    if needle:
        # A work-level note is evidence about the work, never about a particular edit.
        for row in related:
            if row["kind"] in ("comment", "list") and needle in row["body"].casefold():
                item.update(match=_snippet(row["body"], needle), match_kind=row["kind"], match_id=row["id"])
                break

    recent, hits = {}, {}
    playlists = defaultdict(set)
    for i, row in enumerate(moments):
        group = i
        if row["kind"] in ("chapter", "segment") and row["fk"] and row["end_ms"] > row["ms"]:
            # Keep different cuts, unknown cuts, ranges, and replacement files apart.
            group = (row["kind"], row["fk"], row["stamp"] or row["revision"], row["ms"], row["end_ms"])
            playlists[group].add(row["playlist_id"])
        recent.setdefault(group, row)
        text = row["search_body"] or row["body"]
        if needle and needle in text.casefold():
            hits.setdefault(group, row)

    for group, row in islice((hits or recent).items(), 2):
        extra = {}
        if len(playlists.get(group, ())) > 1:
            extra["playlist_count"] = len(playlists[group])
        if hits:
            snippet = _snippet(row["search_body"] or row["body"], needle)
            extra["matched_text"] = snippet
            if "match" not in item:
                item.update(match=snippet, match_kind=row["kind"])
        yield row, extra


def _assemble(ctx, allowed, works, records, *, compact, query=""):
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
            "item_id": iid, "canonical_key": ck, "number": work["number"] or "", "title": work["title"] or work["number"] or ck,
            "poster": ctx.sign_media_urls(iid).get("thumb_md", "") if work["poster_path"] else "",
            "favorite": False, "score": 0, "collections": [], "comments": [], "moments": [],
            "moment_count": 0, "comment_count": 0, "updated_at": related[0]["at"],
        }
        moments = []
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
                moments.append(r)
        item["moment_count"] = len(moments)
        visible = _preview_rows(item, related, moments, query) if compact else ((r, {}) for r in moments)
        for r, extra in visible:
            kind = r["kind"]
            sid, status, label = locate(r, versions[ck])
            image = ""
            if kind == "pick" and r["fk"] and r["fk"] in versions[ck]:
                fid = int(r["fk"][1:])
                if (ctx.media_exp.picks_dir / str(fid) / f'{r["ms"]}.jpg').is_file():
                    image = pick_url(fid, r["ms"])
            item["moments"].append({
                **extra, "kind": kind, "id": r["id"], "source_id": sid, "record_key": r["fk"], "ms": r["ms"], "body": r["body"],
                "url": image, "at": r["at"], "label": label, "status": status,
                **({"end_ms": r["end_ms"], "playlist_id": r["playlist_id"], "quick_save": bool(r["quick_save"])}
                   if kind in ("segment", "chapter") else {}),
            })
        results.append(item)
    return results


def _stale_bookmark_source(db, row):
    # In-place replacements may leave the directory timestamp untouched. Mark
    # this directory for the next regular scan without probing any other file.
    from server.providers.base import canonical_source_path

    parent = canonical_source_path(Path(row["file_path"]).parent)
    with db.user_db() as conn:
        conn.execute(
            "DELETE FROM library_dir_mtimes WHERE library_key=? AND dir_path=?",
            (row["library_key"], parent),
        )
    raise ValueError("文件与库中的版本不一致，请重新扫描这个片库，再确认收藏位置。")


def _new_bookmark_source(db, iid: int, sid: int, allowed, start_ms: int, end_ms: int):
    from server.media.live_portrait import resolve_local_item_video

    works = _works(db, allowed, iid=iid)
    if not works:
        raise FileNotFoundError("这部影片暂时不可用，原有收藏仍然保留。")
    ck = next(iter(works))
    key, stamp = playback_history.check_source(db, ck, f"f{sid}", allowed)
    with db.catalog_db() as conn:
        row = conn.execute(
            "SELECT cs.*,l.provider AS library_provider FROM catalog_sources cs "
            "LEFT JOIN libraries l ON l.library_key=cs.library_key WHERE cs.id=? AND cs.item_id=? AND cs.is_online=1",
            (sid, iid),
        ).fetchone()
    if not row:
        raise FileNotFoundError("这个版本暂时不在线，请在影片的文件里选一个可播放的版本。")
    if row["duration_sec"] and (start_ms >= row["duration_sec"] * 1000 or end_ms > (row["duration_sec"] + 1) * 1000):
        raise ValueError("这段时间超出了所选版本，换到当时播放的文件再收藏。")
    revision = ""
    if potentially_local(row, get_cloud_mount_scope(db)):
        selected = resolve_local_item_video(db, iid, sid, exact=True)
        if not selected or selected[0] != sid:
            raise FileNotFoundError("本地文件暂时不可读，请确认文件在线后重试。")
        try:
            path = selected[1]
            revision = local_revision(sid, path)
            size = path.stat().st_size
            if not size:
                raise FileNotFoundError
            if row["file_size"] and size != row["file_size"]:
                _stale_bookmark_source(db, row)
            if stamp:
                from server.media.fingerprint import compute_oshash

                digest = compute_oshash(path)
                if not digest:
                    raise FileNotFoundError
                if f"{digest}:{size}" != stamp or local_revision(sid, path) != revision:
                    _stale_bookmark_source(db, row)
        except OSError:
            raise FileNotFoundError("本地文件暂时不可读，请确认文件在线后重试。") from None
    return ck, key, stamp, revision


def save_bookmark(ctx, uid: int, allowed, iid: int, *, sid: int, kind: str, start_ms: int, end_ms: int):
    """Anchor the selected edition and range. No media export, whole-film favorite or AI call."""
    from server.db.connection import utc_now_iso

    if kind not in ("chapter", "segment") or not 0 <= start_ms < end_ms:
        raise ValueError("请在播放进度里选择一段有效的时间。")
    ck, key, stamp, revision = _new_bookmark_source(ctx.db, iid, sid, allowed, start_ms, end_ms)
    now = utc_now_iso()
    with ctx.db.user_db() as conn:
        # Duplicate taps and two devices must converge, including the first save.
        conn.execute("BEGIN IMMEDIATE")
        label, quote = "收藏的片段", ""
        if kind == "chapter":
            current = conn.execute(
                "SELECT chapters_json,status FROM media_chapters WHERE canonical_key=? ORDER BY updated_at DESC LIMIT 1",
                (ck,),
            ).fetchone()
            try:
                chapters = json.loads(current[0]) if current and current[1] == "ok" else []
                hits = [
                    ch for ch in chapters
                    if isinstance(ch, dict) and type(ch.get("start_ms")) is int and ch["start_ms"] == start_ms
                    and type(ch.get("end_ms")) is int and ch["end_ms"] == end_ms
                ]
            except (TypeError, ValueError):
                hits = []
            if len(hits) != 1:
                raise ValueError("章节已变化，请刷新章节列表后再收藏。")
            label = str(hits[0].get("title") or "").strip()[:180] or "收藏的章节"
            quote = str(hits[0].get("quote_text") or "").strip()[:500]
        pl = conn.execute(
            "SELECT id,name FROM moment_playlists WHERE user_id=? AND quick_save=1", (uid,),
        ).fetchone()
        if pl:
            pid, name = pl
        else:
            name = "收藏的片段与章节"
            pid = conn.execute(
                "INSERT INTO moment_playlists(user_id,name,created_at,updated_at,quick_save) VALUES(?,?,?,?,1)",
                (uid, name, now, now),
            ).lastrowid
        edition = (pid, ck, key, start_ms, end_ms, kind)
        existing = conn.execute(
            "SELECT id,file_revision,source_stamp FROM moment_playlist_items WHERE playlist_id=? "
            "AND canonical_key=? AND file_key=? AND start_ms=? AND end_ms=? AND moment_kind=?",
            edition,
        ).fetchall()
        for entry, rev, previous_stamp in existing:
            if (stamp and previous_stamp and stamp == previous_stamp) or (
                not (stamp and previous_stamp) and rev == revision
            ):
                return {"ok": True, "created": False, "id": entry, "playlist_id": pid, "name": name,
                        "kind": kind, "source_id": sid, "ms": start_ms, "end_ms": end_ms}
        entry = conn.execute(
            "INSERT INTO moment_playlist_items(playlist_id,canonical_key,file_key,start_ms,end_ms,moment_kind,"
            "label,quote_text,created_at,source_stamp,file_revision) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (*edition, label, quote, now, stamp, revision),
        ).lastrowid
        conn.execute("UPDATE moment_playlists SET updated_at=? WHERE id=?", (now, pid))
    return {"ok": True, "created": True, "id": entry, "playlist_id": pid, "name": name,
            "kind": kind, "source_id": sid, "ms": start_ms, "end_ms": end_ms}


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
