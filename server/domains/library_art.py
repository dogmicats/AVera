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
from server.media.metadata_common import is_address_token

_DOMESTIC = frozenset(("cn", "cn_studio", "cn_selfie"))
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
    seconds = int(card.get("runtime_sec") or 0)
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
        "variant": zlib.crc32(seed.encode("utf-8")) % 6,
        "cloud": bool(cloud),
    }


def creator_facts(items: list[dict], total: int) -> str:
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
    titles = ((str(it.get("release_date") or ""), int(it.get("id") or it.get("item_id") or 0), s)
              for it in items if (s := label(it.get("title"), 26)) and not s.isdecimal())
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
