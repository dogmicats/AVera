"""Shared catalog upsert helpers respecting locked_fields and offline ghost retention."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

from server.db.connection import utc_now_iso
from server.db.ltx import ltx_filename_tags

# Authoritative display order for unified server-side marks (DESIGN_UI_RULES.md §2.2 & DESIGN_DATA_SCRAPER.md §8)
MARK_ORDER: tuple[str, ...] = ("无码", "流出", "LTX", "破解", "中字", "4K")


def source_filename(raw: str) -> str:
    """Return a display name without a local/UNC directory, URL authority or query."""
    path = (raw or "").replace("\\", "/")
    if "://" in path:
        path = path.split("://", 1)[1].partition("/")[2]
    path = path.partition("?")[0].partition("#")[0]
    return re.sub(r"^[A-Za-z]:", "", path.rsplit("/", 1)[-1])


def canonical_source_path(raw: str | Path) -> str:
    """Canonical path string shared by LocalDirProvider & LegacyAmaneProvider.

    Guarantees identical `file_path` and `external_id` across Windows and POSIX so
    promoted legacy files match LocalDirProvider scans 1:1 with zero duplicates.
    """
    s = str(raw or "").strip()
    if not s:
        return ""
    s = s.replace("\\", "/")
    if s.startswith("//"):
        s = "//" + re.sub(r"/+", "/", s[2:])
    else:
        s = re.sub(r"/+", "/", s)
    if len(s) >= 2 and s[1] == ":" and s[0].isalpha():
        s = s[0].upper() + s[1:]
    if len(s) > 1 and s.endswith("/") and not (len(s) == 3 and s[1] == ":"):
        s = s.rstrip("/")
    return s


def compute_marks(version_tags: list[str] | set[str], has_external_sub: bool = False) -> list[str]:
    """Single source of truth for item/card marks across ALL endpoints and clients."""
    raw = {str(t or "").strip() for t in version_tags if t}
    normalized: set[str] = set()
    for t in raw:
        if t in ("无码", "UNCENSORED"):
            normalized.add("无码")
        elif t.upper() == "LTX":
            normalized.add("LTX")
        elif t in ("破解", "CRACKED"):
            normalized.add("破解")
        elif t in ("流出", "无码流出", "LEAKED"):
            normalized.add("流出")
        elif t.upper() in ("中字", "SUB", "CHS", "CHT"):
            normalized.add("中字")
        elif t.upper() == "4K":
            normalized.add("4K")
    # has_external_sub indicates presence, not language. Only explicit
    # Chinese-language evidence may produce this badge.
    return [m for m in MARK_ORDER if m in normalized]


def _invalid_field(source, field):
    key = "id" if "id" in source.keys() else "item_id"
    logging.getLogger(__name__).warning("catalog_sources %s=%s invalid %s", key, source[key], field)


def display_duration(source):
    raw = source["duration_sec"]
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError, OverflowError):
        _invalid_field(source, "duration_sec")
        return 0


def display_tags(source):
    """Tolerate a damaged field on reads. Keep write/upgrade eligibility strict."""
    try:
        tags = json.loads(source["version_tags_json"] or "[]")
    except (ValueError, TypeError):
        tags = None
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        _invalid_field(source, "version_tags_json")
        return []
    return tags


def source_edition_marks(source: sqlite3.Row, *, display=False) -> set[str]:
    """Read per-file evidence, never aggregate another copy's badges."""
    tags = display_tags(source) if display else json.loads(source["version_tags_json"] or "[]")
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise ValueError("片源版本资料不完整。")
    if source["provider"] in ("local", "legacy_amane", "strm"):
        tags.extend(ltx_filename_tags(source["file_path"]))
    tags = _subtitle_tags(tags, source)
    if _chinese_subtitle(source):
        tags.append("中字")
    return set(compute_marks(tags))


def _chinese_subtitle(source: sqlite3.Row) -> bool:
    try:
        info = json.loads(source["media_info_json"] or "{}")
    except (KeyError, IndexError, TypeError, ValueError):
        info = {}
    return isinstance(info, dict) and info.get("zh_subtitle") is True or isinstance(info, dict) and info.get("zh_subtitle") == 1


def _subtitle_tags(tags: list[str], source: sqlite3.Row) -> list[str]:
    try:
        info = json.loads(source["media_info_json"] or "{}")
    except (KeyError, IndexError, TypeError, ValueError):
        info = {}
    if isinstance(info, dict) and info.get("zh_subtitle") is not None and not info["zh_subtitle"]:
        return [t for t in tags if str(t).upper() not in ("中字", "SUB", "CHS", "CHT")]
    return tags


def accumulate_source_tags(slot: dict[str, Any], source: sqlite3.Row, *,
                           location: tuple[str, str], kind: str = "") -> None:
    """Keep per-file evidence for filters alongside the work's combined badges."""
    tags = display_tags(source)
    tags = _subtitle_tags(tags, source)
    if _chinese_subtitle(source):
        tags.append("中字")
    slot["vtags"].update(tags)
    subtitled = _chinese_subtitle(source) or any(t in ("中字", "CHS", "CHT", "SUB") for t in tags)
    marks = tuple(compute_marks(tags, has_external_sub=subtitled))
    slot.setdefault("file_marks", set()).add(marks)
    if "LTX" in marks:
        slot.setdefault("ltx_sources", []).append((marks, bool(source["is_online"]), kind, *location))
    if subtitled:
        slot["has_sub"] = True
    mosaic = str(json.loads(source["media_info_json"] or "{}").get("mosaic") or "").upper()
    if mosaic:
        slot["mosaics"].add(mosaic)
    for t in tags:
        name = str(t).upper()
        if name == "LTX":
            slot["mosaics"].add("LTX")
        elif t == "破解" or name in ("CRACKED", "UC"):
            slot["mosaics"].add("CRACKED")
        elif t == "流出" or name == "LEAKED":
            slot["mosaics"].add("LEAKED")
        elif t == "无码" or name in ("UNCENSORED", "U"):
            slot["mosaics"].add("UNCENSORED")


def matches_ltx_edition(
    info: dict, marks: list[str], subtitles: bool | None, *, online: bool,
    folders: list[tuple[str, str]], stock: str = "", libraries: tuple[str, ...] = (),
) -> bool:
    """Check edition constraints on the same source. Multiple selected libraries are ANDed."""
    required = {"LTX", *marks}
    remaining = set(libraries).intersection(info.get("base_libs", ()))
    for row, available, kind, library, path in info.get("ltx_sources", ()):
        if not required.issubset(row) or (subtitles is not None and ("中字" in row) != subtitles):
            continue
        if (online or stock == "online") and not available:
            continue
        if stock in ("local", "strm") and kind != stock:
            continue
        if stock == "remote" and kind not in ("strm", "remote"):
            continue
        if folders and not any((not key or key == library) and
                               (not prefix or path == prefix or path.startswith(prefix + "/"))
                               for key, prefix in folders):
            continue
        remaining.discard(library)
        if not remaining:
            return True
    return False


def upsert_catalog_item(
    conn: sqlite3.Connection,
    *,
    canonical_key: str,
    number: str = "",
    title: str = "",
    original_title: str = "",
    plot: str = "",
    actors: list[str] | None = None,
    male_actors: list[str] | None = None,
    preserve_existing_male_actors: bool = True,
    tags: list[str] | None = None,
    studio: str = "",
    series: str = "",
    publisher: str = "",
    director: str = "",
    release_date: str = "",
    runtime_sec: int = 0,
    content_type: str = "",
    poster_path: str = "",
    fanart_path: str = "",
    extrafanart: list[str] | None = None,
    scores: dict[str, Any] | None = None,
    trailer_urls: list[str] | None = None,
    is_non_standard: bool = False,
    legacy_metadata_id: int | None = None,
    tier0_status: str | None = None,
    media_orientation: str = "",
    episode_group_key: str = "",
    episode_no: str = "",
    series_title: str = "",
    episode_sort_num: float = 0.0,
    classification_confidence: str = "high",
    classification_reason: str = "",
    has_metadata: bool | None = None,
) -> int:
    """Insert or update a catalog_items row without overwriting any locked_fields."""
    now = utc_now_iso()
    existing = conn.execute(
        "SELECT * FROM catalog_items WHERE canonical_key = ?", (canonical_key,)
    ).fetchone()

    eff_has_meta = (
        (1 if has_metadata else 0)
        if has_metadata is not None
        else (1 if (plot or (actors and len(actors) > 0) or studio or release_date) else 0)
    )
    incoming = {
        "number": number or canonical_key,
        "title": title,
        "original_title": original_title,
        "plot": plot,
        "actors_json": json.dumps(actors or [], ensure_ascii=False),
        "tags_json": json.dumps(tags or [], ensure_ascii=False),
        "studio": studio,
        "series": series,
        "publisher": publisher,
        "director": director,
        "release_date": release_date,
        "runtime_sec": int(runtime_sec or 0),
        "content_type": content_type,
        "poster_path": poster_path,
        "fanart_path": fanart_path,
        "extrafanart_json": json.dumps(extrafanart or [], ensure_ascii=False),
        "scores_json": json.dumps(scores or {}, ensure_ascii=False),
        "trailer_urls_json": json.dumps(trailer_urls or [], ensure_ascii=False),
        "is_non_standard": 1 if is_non_standard else 0,
        "media_orientation": media_orientation or "",
        "episode_group_key": episode_group_key or "",
        "episode_no": str(episode_no or ""),
        "series_title": str(series_title or ""),
        "episode_sort_num": float(episode_sort_num or 0.0),
        "classification_confidence": str(classification_confidence or "high"),
        "classification_reason": classification_reason or "",
        "has_metadata": eff_has_meta,
    }

    locked_cols: set[str] = set()
    if existing is None:
        cur = conn.execute(
            """
            INSERT INTO catalog_items(
                canonical_key, number, title, original_title, plot,
                actors_json, tags_json, studio, series, publisher, director,
                release_date, runtime_sec, content_type, poster_path, fanart_path,
                extrafanart_json, scores_json, trailer_urls_json, locked_fields_json,
                is_non_standard, legacy_metadata_id,
                media_orientation, episode_group_key, episode_no, series_title, episode_sort_num,
                classification_confidence, classification_reason, has_metadata,
                created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'[]',?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                canonical_key,
                incoming["number"],
                incoming["title"],
                incoming["original_title"],
                incoming["plot"],
                incoming["actors_json"],
                incoming["tags_json"],
                incoming["studio"],
                incoming["series"],
                incoming["publisher"],
                incoming["director"],
                incoming["release_date"],
                incoming["runtime_sec"],
                incoming["content_type"],
                incoming["poster_path"],
                incoming["fanart_path"],
                incoming["extrafanart_json"],
                incoming["scores_json"],
                incoming["trailer_urls_json"],
                incoming["is_non_standard"],
                legacy_metadata_id,
                incoming["media_orientation"],
                incoming["episode_group_key"],
                incoming["episode_no"],
                incoming["series_title"],
                incoming["episode_sort_num"],
                incoming["classification_confidence"],
                incoming["classification_reason"],
                incoming["has_metadata"],
                now,
                now,
            ),
        )
        item_id = int(cur.lastrowid)
        eff_t0 = tier0_status or ("triage" if is_non_standard else "complete")
        conn.execute(
            "INSERT OR IGNORE INTO item_completeness(item_id, tier0_status, updated_at) VALUES(?, ?, ?)",
            (item_id, eff_t0, now),
        )
    else:
        item_id = int(existing["id"])
        if tier0_status == "complete":
            conn.execute(
                "INSERT INTO item_completeness(item_id, tier0_status, updated_at) VALUES(?, 'complete', ?) "
                "ON CONFLICT(item_id) DO UPDATE SET tier0_status='complete', updated_at=excluded.updated_at",
                (item_id, now),
            )
        elif tier0_status:
            conn.execute(
                "INSERT OR IGNORE INTO item_completeness(item_id, tier0_status, updated_at) VALUES(?, ?, ?)",
                (item_id, tier0_status, now),
            )
        locked = set(json.loads(existing["locked_fields_json"] or "[]"))
        # Field name mapping from logical names to DB columns
        lock_col_map = {
            "title": "title",
            "original_title": "original_title",
            "plot": "plot",
            "actors": "actors_json",
            "tags": "tags_json",
            "studio": "studio",
            "series": "series",
            "publisher": "publisher",
            "director": "director",
            "release": "release_date",
            "release_date": "release_date",
            "poster": "poster_path",
            "cover": "poster_path",
            "fanart": "fanart_path",
            "wide": "fanart_path",
            "stills": "extrafanart_json",
            "extrafanart": "extrafanart_json",
            "runtime": "runtime_sec",
            "content_type": "content_type",
        }
        locked_cols = {lock_col_map.get(f, f) for f in locked}

        existing_keys = set(existing.keys())
        updates: dict[str, Any] = {}
        for col, val in incoming.items():
            if col not in existing_keys:
                continue
            if col in locked_cols:
                continue
            # Preserve existing non-empty values when incoming is empty
            if val in ("", "[]", "{}", 0, 0.0) and existing[col] not in ("", "[]", "{}", 0, 0.0, None):
                continue
            updates[col] = val

        if legacy_metadata_id is not None and not existing["legacy_metadata_id"]:
            updates["legacy_metadata_id"] = legacy_metadata_id

        if updates:
            updates["updated_at"] = now
            set_sql = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE catalog_items SET {set_sql} WHERE id = ?",
                (*updates.values(), item_id),
            )

    refresh_item_index(conn, item_id, actors, locked_cols, now, male_actors=male_actors,
                       preserve_existing_male_actors=preserve_existing_male_actors)
    return item_id


def refresh_item_index(conn, item_id, actors, locked_cols, now, *, sync_actors=True,
                       male_actors=None, preserve_existing_male_actors=True):
    # Sync actors table & item_actors join cleanly (resolve existing aliases_json before creating new actor rows)
    cur_actors_row = conn.execute("SELECT actors_json FROM catalog_items WHERE id = ?", (item_id,)).fetchone()
    authoritative_actors = json.loads(cur_actors_row["actors_json"] or "[]") if cur_actors_row else (actors or [])
    if sync_actors and "actors_json" not in locked_cols:
        preserved = []
        if preserve_existing_male_actors:
            preserved = [r[0] for r in conn.execute(
                "SELECT a.canonical_name FROM actors a JOIN item_actors ia ON ia.actor_id=a.id "
                "WHERE ia.item_id=? AND a.gender='male'", (item_id,))]
        males = list(dict.fromkeys([*(male_actors or []), *preserved]))
        for name in males:
            conn.execute("INSERT OR IGNORE INTO actors(canonical_name,gender,updated_at) VALUES(?, 'male', ?)",
                         (name, now))
        authoritative_actors = list(dict.fromkeys([*authoritative_actors, *males]))
    if sync_actors and (authoritative_actors or (actors is not None and "actors_json" not in locked_cols)):
        conn.execute("DELETE FROM item_actors WHERE item_id = ?", (item_id,))
        from server.db.actor_identity import credits
        dedup_resolved = credits(conn, item_id, authoritative_actors, now, locked="actors_json" in locked_cols)
        if "actors_json" not in locked_cols and cur_actors_row and json.loads(cur_actors_row["actors_json"] or "[]") != dedup_resolved:
            conn.execute(
                "UPDATE catalog_items SET actors_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(dedup_resolved, ensure_ascii=False), now, item_id),
            )

    # Refresh FTS row
    row = conn.execute(
        "SELECT canonical_key, number, title, plot, actors_json, tags_json, studio, series "
        "FROM catalog_items WHERE id = ?",
        (item_id,),
    ).fetchone()
    if row:
        conn.execute("DELETE FROM catalog_fts WHERE rowid = ?", (item_id,))
        conn.execute(
            "INSERT INTO catalog_fts(rowid, canonical_key, number, title, plot, actors_text, tags_text, studio, series) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                item_id,
                row["canonical_key"],
                row["number"],
                row["title"],
                row["plot"],
                " ".join(json.loads(row["actors_json"] or "[]")),
                " ".join(json.loads(row["tags_json"] or "[]")),
                row["studio"],
                row["series"],
            ),
        )

    return item_id


# Explicit manual associations survive a rescan and repeated legacy imports.
# A known replacement at the same path must be identified again.
_KEEP_MANUAL = """(
    CASE WHEN json_valid(catalog_sources.media_info_json) THEN
        json_extract(catalog_sources.media_info_json, '$.manual_assignment.to')=catalog_sources.item_id
    ELSE 0 END
    AND (excluded.file_size=0 OR catalog_sources.file_size=0 OR catalog_sources.file_size=excluded.file_size)
    AND (excluded.oshash='' OR catalog_sources.oshash='' OR excluded.oshash=catalog_sources.oshash)
)"""


def upsert_catalog_source(
    conn: sqlite3.Connection,
    *,
    item_id: int,
    provider: str,
    library_key: str,
    file_path: str = "",
    external_id: str = "",
    stream_ref: str = "",
    is_online: bool = True,
    is_strm: bool = False,
    disc_part: str = "",
    file_size: int = 0,
    duration_sec: int = 0,
    version_tags: list[str] | None = None,
    media_info: dict[str, Any] | None = None,
    has_external_sub: bool = False,
    oshash: str = "",
    rel_path: str = "",
    video_width: int = 0,
    video_height: int = 0,
    original_facts: dict | None = None,
) -> int:
    now = utc_now_iso()
    tags = set(version_tags or [])
    if provider in {"local", "legacy_amane", "strm"}:
        tags.update(ltx_filename_tags(file_path))
    vtags_json = json.dumps(sorted(tags), ensure_ascii=False)
    previous = None
    if original_facts:
        old = conn.execute("SELECT media_info_json FROM catalog_sources WHERE provider=? AND library_key=? "
                           "AND file_path=? AND external_id=?", (provider, library_key, file_path, external_id)).fetchone()
        if old:
            previous = json.loads(old[0] or "{}").get("_original")
    # Only a provider binding may populate trusted facts, not a raw metadata dictionary.
    media_info = {k: v for k, v in (media_info or {}).items() if k != "_original"}
    minfo_json = json.dumps(media_info or {}, ensure_ascii=False)
    row = conn.execute(
        f"""
        INSERT INTO catalog_sources(
            item_id, provider, external_id, library_key, file_path, stream_ref,
            is_online, is_strm, disc_part, file_size, duration_sec,
            version_tags_json, media_info_json, has_external_sub,
            oshash, rel_path, video_width, video_height,
            created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(provider, library_key, file_path, external_id) DO UPDATE SET
            item_id=CASE WHEN {_KEEP_MANUAL} THEN catalog_sources.item_id ELSE excluded.item_id END,
            stream_ref=excluded.stream_ref,
            is_online=excluded.is_online,
            is_strm=excluded.is_strm,
            disc_part=excluded.disc_part,
            file_size=excluded.file_size,
            duration_sec=CASE WHEN excluded.duration_sec > 0 THEN excluded.duration_sec ELSE catalog_sources.duration_sec END,
            version_tags_json=excluded.version_tags_json,
            media_info_json=CASE WHEN {_KEEP_MANUAL} THEN
                json_set(excluded.media_info_json, '$.manual_assignment',
                         json_extract(catalog_sources.media_info_json, '$.manual_assignment'))
                ELSE excluded.media_info_json END,
            has_external_sub=excluded.has_external_sub,
            oshash=CASE WHEN excluded.oshash != '' THEN excluded.oshash ELSE catalog_sources.oshash END,
            rel_path=CASE WHEN excluded.rel_path != '' THEN excluded.rel_path ELSE catalog_sources.rel_path END,
            video_width=CASE WHEN excluded.video_width > 0 THEN excluded.video_width ELSE catalog_sources.video_width END,
            video_height=CASE WHEN excluded.video_height > 0 THEN excluded.video_height ELSE catalog_sources.video_height END,
            updated_at=excluded.updated_at
        RETURNING id
        """,
        (
            item_id,
            provider,
            external_id,
            library_key,
            file_path,
            stream_ref,
            1 if is_online else 0,
            1 if is_strm else 0,
            disc_part,
            int(file_size or 0),
            int(duration_sec or 0),
            vtags_json,
            minfo_json,
            1 if has_external_sub else 0,
            str(oshash or ""),
            str(rel_path or ""),
            int(video_width or 0),
            int(video_height or 0),
            now,
            now,
        ),
    ).fetchone()
    if row and original_facts:
        from .source_facts import attach
        attach(conn, row["id"], original_facts, previous)
    return int(row["id"]) if row else 0
