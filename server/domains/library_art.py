"""Artwork for image-poor collections, using only already visible catalog data.

A hint isn't a poster. Never use it to set has_cover, overwrite metadata, or
supply a face. A fallback still is specific to this film and must already be
under AVera's own image storage.
"""
from __future__ import annotations

import json
import re
import stat
import zlib
from collections import Counter
from pathlib import Path
from typing import Any

from server.media.cn_parser import strip_ad_domains
from server.media.creator_titles import locked_title, presentation_title
from server.media.metadata_common import is_address_token

_DOMESTIC = frozenset(("cn", "cn_studio", "cn_selfie", "comic_3d"))
_URL = re.compile(r"(?i)(?:[a-z][a-z0-9+.-]*://|www[.])\S+")
_EXTENSION = re.compile(r"(?i)[.](?:mp4|mov|mkv|wmv|avi|webm|m4v|strm)$")
_PRIVATE = re.compile(r"(?i)(?:^|[\s?&])(token|pass(?:word)?|cookie|key|sign(?:ature)?|auth|expires?)\s*=")
_DATE = re.compile(r"^(?:19|20)\d{2}(?:[-/.]\d{1,2}){0,2}$")


def label(value: Any, limit: int = 42) -> str:
    """Use display names only. Never turn a path, query or remote address into a caption."""
    if not isinstance(value, str) or _PRIVATE.search(value):
        return ""
    value = _URL.sub(" ", value)
    if re.search(r"[/\\]|[?&][\w.-]+=", value):
        return ""
    value = strip_ad_domains(_EXTENSION.sub("", value.strip()))
    return " ".join(value.split()).strip(" -_~[]【】")[:limit]


def _names(values) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    return list(dict.fromkeys(s for v in values if (s := label(v, 26)) and not is_address_token(s)))


def _size_text(size: int) -> str:
    if size <= 0:
        return ""
    unit = "GB" if size >= 1 << 30 else "MB" if size >= 1 << 20 else "KB"
    scale = {"GB": 1 << 30, "MB": 1 << 20, "KB": 1024}[unit]
    value = f"{size / scale:.2f}".rstrip("0").rstrip(".")
    return f"{value} {unit}" if value != "0" else ""


def reader_art(db, user_id: int, key: str | list[str] | None = None) -> dict[str, tuple[str, str, bool]]:
    """Account-specific additions for use *after* library and private-group filtering.

    Only AVera-hosted pictures are eligible here. A registered temp cover is
    displayed via the existing ready-only route, never by seeking a video.
    """
    from urllib.parse import quote

    if not user_id:
        return {}
    covers: dict[str, tuple[str, str, bool]] = {}
    keys = [key] if isinstance(key, str) else key
    if keys is not None and not keys:
        return {}
    suffix = f" IN ({','.join('?' * len(keys))})" if keys else ""
    clause = " AND canonical_key" + suffix if keys else ""
    args = (user_id, *(keys or []))
    with db.user_db() as conn:
        for row in conn.execute(
            "SELECT canonical_key,updated_at FROM temp_cover WHERE user_id IN (?, 1) AND ready=1"
            + clause
            + " ORDER BY CASE WHEN user_id=? THEN 1 ELSE 0 END ASC",
            (user_id, *(keys or []), user_id),
        ):
            ck, when = row
            cv = re.sub(r"\D", "", str(when))[-10:]
            url = f"/api/v1/media/tempcover/{quote(ck, safe='')}.jpg?cv={cv}"
            covers[ck] = (url, url, False)
        # Match the regular library's order of preference. Never reuse
        # remote URLs, filesystem paths or a signed link from another session.
        for sql in (
            "SELECT canonical_key,cover,wide FROM meta_override WHERE user_id=? AND cover!=''" + clause,
            "SELECT key,url,wide FROM cover_override WHERE user_id=? AND kind IN ('film','item') AND url!=''"
            + (" AND key" + suffix if keys else ""),
        ):
            for ck, poster, wide in conn.execute(sql, args):
                if _LOCAL_PHOTO.fullmatch(poster or ""):
                    covers[ck] = (poster, wide if _LOCAL_PHOTO.fullmatch(wide or "") else poster, True)
    return covers


_LOCAL_PHOTO = re.compile(r"/api/(?:user|v1/media)/photo/[0-9a-f]{40}\.(?:jpe?g|png|webp|gif)", re.I)


def cover_hint(card: dict[str, Any], *, cloud: bool = False, size: int = 0) -> dict[str, Any] | None:
    """Only use fields already allowed on the card, after per-account overrides."""
    if card.get("content_type") not in _DOMESTIC and not cloud:
        return None
    title = label(card.get("title"), 72)
    creator = "、".join(_names(card.get("actors"))[:2])
    series = label(card.get("series") or card.get("series_title") or card.get("studio"))
    number = label(card.get("number"), 32)
    if number == card.get("canonical_key") or re.match(r"^(?:local|file|strm|path|sha\d*)[:_-]", number, re.I):
        number = ""
    if not title:
        title = number
    if not title and not creator and not series:
        return None
    date = str(card.get("release_date") or card.get("release") or "")
    tags = [t for t in _names(card.get("tags")) if t not in {title, creator, series} and len(t) <= 12]
    details = []
    if _DATE.fullmatch(date):
        details.append(date)
    if tags:
        details += tags[:2]
    # Clients that put size and duration below the poster still need dates
    # and tags, without trying to parse or round the caption a second time.
    caption = " · ".join(details)
    fact = card.get("file_fact")
    seconds = int((fact.get("seconds") if fact else card.get("runtime_sec")) or 0)
    if seconds > 0 and not details:
        details.append(f"{seconds // 60} 分钟" if seconds >= 60 else f"{seconds} 秒")
    if cloud and (weight := _size_text(size)):
        # Use the size already indexed for one mounted file. Never sum across versions.
        details.insert(0, weight)
    seed = creator or series or str(card.get("id") or title)
    return {
        "title": title,
        "creator": creator if creator != title else "",
        "group": series if series not in {creator, title} else "",
        "detail": " · ".join(details),
        **({"caption": caption} if fact else {}),
        "variant": zlib.crc32(seed.encode("utf-8")) % 6,
        "cloud": bool(cloud),
    }


def style_domestic_cards(db, qb, items, *, user_id, allowed_library_keys):
    """Unify sparse home and recommendation cards after library filtering.

    All rows are already in the response. Get the lock state, size and mount
    flag in batches. Never probe a mount or edit a catalog record here.
    """
    from server.ingest.inventory import source_condition
    from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount

    cards = [it for it in items if it.get("content_type") in _DOMESTIC]
    if not cards:
        return
    ids = list({it["id"] for it in cards})
    keys = list({it["canonical_key"] for it in cards})
    cloud, roots = get_cloud_mount_scope(db)
    condition, args = source_condition(allowed_library_keys)
    frozen, sizes, all_cloud = {}, {}, {}
    with db.catalog_db() as c:
        for row in c.execute(
            "SELECT ci.id,ci.locked_fields_json,cs.library_key,cs.file_path,CASE WHEN cs.is_strm THEN 0 ELSE cs.file_size END "
            "FROM catalog_items ci LEFT JOIN catalog_sources cs ON cs.item_id=ci.id AND " + condition +
            " WHERE ci.id IN (SELECT value FROM json_each(?))", (*args, json.dumps(ids)),
        ):
            iid, locks, library, path, size = row
            frozen[iid] = locked_title(locks)
            mounted = library in cloud or is_path_on_cloud_mount(path or "", roots)
            all_cloud[iid] = all_cloud.get(iid, True) and mounted
            sizes[iid] = int(size or 0) if iid not in sizes else 0
    overrides = qb.load_overrides_map(keys, user_id=user_id)
    art = reader_art(db, user_id, keys)
    missing = {it["id"] for it in cards if not it.get("poster") and not it.get("fanart")
               and it["canonical_key"] not in art}
    stills = cached_stills(db, list(missing)) if missing else {}
    for item in cards:
        iid, ck = item["id"], item["canonical_key"]
        fields = (overrides.get(ck) or {}).get("fields") or {}
        if fields:
            qb.apply_overrides_to_card(item, {"fields": fields})
        if item["content_type"] == "cn_selfie":
            if not frozen.get(iid, True) and not fields.get("title"):
                clean = presentation_title(item.get("title") or "", item.get("actors") or [])
                item["title"] = clean or item.get("title", "")
            if (not fields.get("number") and item.get("number") == ck
                    and re.match(r"(?i)^(?:nonstd|file|local|path|sha\d*)[:_-]", ck)):
                item["number"] = ""
        selected = art.get(ck)
        if selected and (selected[2] or not (item.get("poster") or item.get("fanart"))):
            item["poster"] = qb._pub_url(selected[0])
            item["fanart"] = qb._pub_url(selected[1])
        elif iid in stills and not (item.get("poster") or item.get("fanart")):
            item["poster"] = item["fanart"] = qb._pub_url(stills[iid])
    remaining = [item for item in cards if not item.get("poster") and not item.get("fanart")]
    if remaining:
        fallback = resolve_fallback_covers(
            db,
            [{
                "canonical_key": str(item.get("canonical_key") or ""),
                "series": str(item.get("series") or item.get("series_title") or ""),
                "actors": item.get("actors") or [],
                "content_type": str(item.get("content_type") or ""),
            } for item in remaining],
            user_id=user_id,
            pub_url_fn=qb._pub_url,
        )
        for item in remaining:
            hit = fallback.get(str(item.get("canonical_key") or ""))
            if hit:
                item["poster"] = item["fanart"] = hit[0]
                item["cover_fallback"] = hit[1]
    for item in cards:
        if hint := cover_hint(item, cloud=all_cloud.get(item["id"], False), size=sizes.get(item["id"], 0)):
            item["cover_hint"] = hint


def creator_facts(items: list[dict], total: int, name: str = "") -> str:
    """Describe the visible works, never the person. No claims about their real life."""
    if not items or total <= 0:
        return ""
    facts = [f"片库中有 {total} 部作品"]
    if len(items) == total:
        years = sorted({x[:4] for it in items if _DATE.fullmatch(x := str(it.get("release_date") or ""))})
        if years:
            facts.append(f"{years[0]}–{years[-1]} 年" if len(years) > 1 else f"{years[0]} 年")
    topics: Counter = Counter()
    for it in items:
        try:
            tags = json.loads(it.get("tags_json") or "[]")
        except (TypeError, ValueError):
            continue
        topics.update(t for t in _names(tags) if len(t) <= 12)
    repeated = [tag for tag, n in sorted(topics.items(), key=lambda it: (-it[1], it[0]))[:3] if n > 1]
    if repeated:
        facts.append("常见标签 " + "、".join(repeated))
    def examples():
        for it in items:
            clean = presentation_title(it.get("title"), [name])
            if (not clean or len(clean) > 32 or clean == name or is_address_token(clean)
                    or re.fullmatch(r"作品 [0-9]+|[\d\W_]+|(?:[a-z0-9_]+|.{1,8})\s*[（(]\d+[)）]", clean, re.I)
                    or re.search(r"(?:[更上]新|[资資]源|限[时時]|(?:^|\s)@-)", clean)):
                continue
            yield str(it.get("release_date") or ""), int(it.get("id") or it.get("item_id") or 0), clean

    titles = examples()
    title = max(titles, default=("", 0, ""))[-1]
    if title:
        facts.append(f"《{title}》" if total == 1 else f"包括《{title}》")
    return " · ".join(facts)


def _cached_file(root: Path, raw: str) -> Path | None:
    if not raw or raw.startswith(("//", "\\")):
        return None
    # Do not stat() unknown paths, even to check whether they are on a mount.
    path = Path(raw)
    if not path.is_absolute() or path.suffix.lower() not in {".jpg", ".png", ".webp", ".jpeg"}:
        return None
    try:
        relative = path.relative_to(root)
        if not relative.parts or ".." in relative.parts or len(relative.parts) > 12:
            return None
        cur = root
        for part in ("", *relative.parts):
            cur = cur / part
            info = cur.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                return None
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 16 * 1024 * 1024:
            return None
    except (ValueError, OSError, RuntimeError):
        return None
    return path


def cached_stills(db, ids: list[int]) -> dict[int, str]:
    """One page-sized lookup. Do not download, extract, scan directories, or probe mounts."""
    if not ids:
        return {}
    from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
    from server.media.scene_art import SCENE_VERSION, inspect_file, still_refs, still_route

    _, roots = get_cloud_mount_scope(db)
    root = db.db_dir.parent / "assets"
    with db.catalog_db() as conn:
        rows = conn.execute(
            "SELECT id,extrafanart_json FROM catalog_items WHERE id IN (SELECT value FROM json_each(?)) "
            "AND extrafanart_json NOT IN ('','[]','{}','null')", (json.dumps(ids),),
        ).fetchall()
    hits = {}
    for iid, raw in rows:
        for ref in still_refs(raw)[:6]:
            if is_path_on_cloud_mount(ref, roots):
                continue
            path = _cached_file(root, ref)
            if not path or not inspect_file(path):
                continue
            try:
                rev = f"{SCENE_VERSION}-{path.stat().st_mtime_ns}"
            except OSError:
                continue
            hits[int(iid)] = still_route(int(iid), ref, rev)
            break
    return hits


def resolve_fallback_covers(
    db,
    missing_items: list[dict[str, Any]],
    *,
    user_id: int = 1,
    sign_fn: Any = None,
    pub_url_fn: Any = None,
) -> dict[str, tuple[str, str]]:
    """Zero-mount-read transitional cover resolver (Layer 1):
    1) Same-series sibling cover inheritance (poster_path or ready temp_cover);
    2) Primary creator avatar / representative work cover for domestic & short-drama works.
    Returns ``{canonical_key: (url, fallback_kind)}``.
    """
    from urllib.parse import quote

    if not missing_items:
        return {}
    pub = pub_url_fn if callable(pub_url_fn) else (lambda u: str(u or ""))
    out: dict[str, tuple[str, str]] = {}

    series_needed = {
        str(it.get("series") or "").strip()
        for it in missing_items
        if str(it.get("series") or "").strip()
        and str(it.get("content_type") or "").lower() == "comic_3d"
    }
    actors_needed: set[str] = set()
    for it in missing_items:
        ct = str(it.get("content_type") or "").lower()
        if ct in ("cn", "cn_studio", "cn_selfie", "comic_3d"):
            for a in (it.get("actors") or [])[:2]:
                nm = str(a or "").strip()
                if nm:
                    actors_needed.add(nm)

    # Preload ready temp_cover timestamps once (only needed for multi-episode comic_3d series)
    ready_tc: dict[str, str] = {}
    if series_needed:
        with db.user_db() as uconn:
            for r in uconn.execute(
                "SELECT canonical_key, updated_at FROM temp_cover "
                "WHERE user_id IN (?, 1) AND ready = 1 "
                "ORDER BY CASE WHEN user_id = ? THEN 1 ELSE 0 END ASC",
                (user_id, user_id),
            ).fetchall():
                if r[0]:
                    ready_tc[str(r[0])] = str(r[1] or "")

    def _tc_url(ck: str) -> str:
        cv = re.sub(r"\D", "", ready_tc.get(ck, ""))[-10:]
        raw = f"/api/v1/media/tempcover/{quote(ck, safe='')}.jpg" + (f"?cv={cv}" if cv else "")
        return pub(raw)

    series_cover: dict[str, str] = {}
    actor_cover: dict[str, str] = {}
    with db.catalog_db() as cconn:
        # 1. Series sibling cover lookup (strictly for multi-episode comic_3d dramas,
        # never copy one standalone domestic video's frame onto another unrelated video)
        if series_needed:
            s_list = sorted(series_needed)
            ph = ",".join("?" * len(s_list))
            for r in cconn.execute(
                f"SELECT id, canonical_key, series, poster_path, fanart_path FROM catalog_items "
                f"WHERE content_type = 'comic_3d' AND series IN ({ph}) "
                f"ORDER BY CASE WHEN poster_path != '' THEN 0 ELSE 1 END, id ASC",
                tuple(s_list),
            ).fetchall():
                ser = str(r["series"] or "").strip()
                if not ser or ser in series_cover:
                    continue
                sck = str(r["canonical_key"])
                if r["poster_path"] or r["fanart_path"]:
                    if callable(sign_fn):
                        u = sign_fn(int(r["id"])).get("thumb_md") or ""
                        if u:
                            series_cover[ser] = u
                            continue
                    series_cover[ser] = pub(str(r["poster_path"] or r["fanart_path"]))
                elif sck in ready_tc:
                    series_cover[ser] = _tc_url(sck)

        # 2. Explicit creator portrait avatar ONLY — never borrow another video's temp_cover/poster,
        # otherwise an entire page of coverless cloud videos shows one unrelated video's screenshot.
        if actors_needed:
            a_list = sorted(actors_needed)
            ph = ",".join("?" * len(a_list))
            for r in cconn.execute(
                f"SELECT canonical_name, avatar_path FROM actors WHERE canonical_name IN ({ph})",
                tuple(a_list),
            ).fetchall():
                nm = str(r["canonical_name"])
                av = str(r["avatar_path"] or "").strip()
                if av:
                    actor_cover[nm] = pub(av)

    for it in missing_items:
        ck = str(it.get("canonical_key") or "")
        if not ck:
            continue
        ct = str(it.get("content_type") or "").lower()
        ser = str(it.get("series") or "").strip()
        if ct == "comic_3d" and ser and ser in series_cover:
            out[ck] = (series_cover[ser], "series")
            continue
        for a in (it.get("actors") or [])[:2]:
            nm = str(a or "").strip()
            if nm and nm in actor_cover:
                out[ck] = (actor_cover[nm], "creator")
                break
    return out


def stills_pending(conn, row, visible_sources: list, user_id: int) -> bool:
    """Hint only for the visible video already queued for local frame extraction."""
    if (not user_id or row["content_type"] not in ("clip", "cn", "cn_selfie", "comic_3d")
            or row["poster_path"] or row["extrafanart_json"] not in ("", "[]", None)
            or not visible_sources):
        return False
    job = conn.execute(
        "SELECT j.library_key, j.file_path, j.state, j.stage, l.provider, l.name, l.root_path, l.config_json "
        "FROM personal.ingest_pipeline_jobs j JOIN libraries l ON l.library_key=j.library_key "
        "WHERE j.canonical_key=? AND l.provider IN ('local','legacy_amane')",
        (row["canonical_key"],),
    ).fetchone()
    if not job or not any(
        src["is_online"] and not src["is_strm"] and src["provider"] in ("local", "legacy_amane")
        and src["library_key"] == job["library_key"] and src["file_path"] == job["file_path"]
        for src in visible_sources
    ):
        return False
    from server.media.cloud_guard import configured_cloud_mount
    if configured_cloud_mount(job["provider"], job["name"], job["root_path"], json.loads(job["config_json"] or "{}")):
        return False
    if job["stage"] < 2 and job["state"] in ("pending", "running"):
        return True
    # The worker can publish between reading the item and checking the job.
    # Request one fresh detail snapshot only if this account can now see stills.
    return conn.execute(
        "SELECT 1 FROM catalog_items WHERE id=? AND canonical_key=? AND extrafanart_json NOT IN ('','[]')",
        (row["id"], row["canonical_key"]),
    ).fetchone() is not None


def apply_detail_art(ctx, data: dict, row, srcs: list, user_id: int, ov: dict | None, has_stills: bool) -> None:
    """Present the same per-account title and artwork on both detail APIs."""
    ck = row["canonical_key"]
    if (row["content_type"] == "cn_selfie" and not locked_title(row["locked_fields_json"])
            and not ((ov or {}).get("fields") or {}).get("title")):
        clean = presentation_title(data["title"], data.get("actors") or [])
        if clean and clean != data["title"]:
            data["display_title"] = clean
    if row["content_type"] in ("cn", "cn_studio", "cn_selfie", "comic_3d"):
        selected = reader_art(ctx.db, user_id, ck).get(ck)
        if selected and (selected[2] or not (data.get("poster") or data.get("fanart"))):
            data["poster"] = ctx.public_image_url(selected[0])
            data["fanart"] = ctx.public_image_url(selected[1])
            data["poster_is_custom"] = selected[2]
        if not data.get("poster") and not data.get("fanart") and has_stills:
            still = cached_stills(ctx.db, [data["id"]]).get(data["id"])
            if still:
                data["poster"] = ctx.public_image_url(still)
        if not data.get("poster") and not data.get("fanart"):
            fb = resolve_fallback_covers(
                ctx.db,
                [{
                    "canonical_key": ck,
                    "series": data.get("series") or "",
                    "actors": data.get("actors") or [],
                    "content_type": row["content_type"],
                }],
                user_id=user_id,
                sign_fn=getattr(ctx, "sign_media_urls", None),
                pub_url_fn=ctx.public_image_url,
            ).get(ck)
            if fb:
                data["poster"] = fb[0]
                data["fanart"] = fb[0]
                data["cover_fallback"] = fb[1]
        from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
        keys, roots = get_cloud_mount_scope(ctx.db)
        cloud = bool(srcs) and all(
            s["library_key"] in keys or is_path_on_cloud_mount(s["file_path"], roots) for s in srcs
        )
        size = int(srcs[0]["file_size"] or 0) if len(srcs) == 1 and not srcs[0]["is_strm"] else 0
        hint = cover_hint(dict(data, title=data.get("display_title") or data["title"]), cloud=cloud, size=size)
        if hint:
            data["cover_hint"] = hint
