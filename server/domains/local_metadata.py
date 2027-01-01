"""Persist offline parser results without bypassing item/creator locks or blocklists."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from server.db.connection import utc_now_iso
from server.domains.creator_profiles import Directory
from server.domains.creators import CreatorMatchIndex, match_creators_for_path
from server.media.cn_parser import parse_cn_metadata
from server.media.metadata_common import ascii_tag_matches, is_address_token
from server.media.western_parser import parse_western_metadata

LOCAL_TYPES = {"western", "cn", "cn_studio", "cn_selfie", "comic_3d"}

_JUNK_CONTAINER_TITLE_RE = None


def extract_container_metadata(file_path: str) -> dict[str, str]:
    """Read embedded container tags (title/artist/album/comment) from a local video via ffprobe (zero network)."""
    import re

    p = Path(file_path or "")
    if not p.is_file():
        return {}
    try:
        from server.media import isolated_run
        proc = isolated_run.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_entries",
                "format_tags=title,artist,author,album_artist,album,show,comment,description,date,creation_time",
                str(p),
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        data = json.loads(proc.stdout)
        raw_tags = (data.get("format") or {}).get("tags") or {}
        tags = {str(k).lower(): str(v).strip() for k, v in raw_tags.items() if str(v or "").strip()}
    except Exception:
        return {}

    out: dict[str, str] = {}
    junk_re = re.compile(r"^(?:lavf|ffmpeg|handbrake|untitled|video|clip|movie|\d{6,}|[a-f0-9]{16,})$", re.I)
    title = tags.get("title") or ""
    if title and len(title) >= 2 and not junk_re.match(title) and title.casefold() != p.stem.casefold():
        out["title"] = title[:160]
    artist = tags.get("artist") or tags.get("author") or tags.get("album_artist") or ""
    if artist and len(artist) >= 2 and not junk_re.match(artist):
        out["artist"] = artist[:80]
    series = tags.get("show") or tags.get("album") or ""
    if series and len(series) >= 2 and not junk_re.match(series):
        out["series"] = series[:100]
    plot = tags.get("description") or tags.get("comment") or ""
    if plot and len(plot) >= 6 and not junk_re.match(plot):
        out["plot"] = plot[:600]
    date_raw = tags.get("date") or tags.get("creation_time") or ""
    dm = re.search(r"(\d{4}-\d{2}-\d{2})", date_raw)
    if dm:
        out["release_date"] = dm.group(1)
    return out


def migrate_group_keys(conn: sqlite3.Connection, old_key: str, new_key: str) -> None:
    for group in conn.execute("SELECT id, include_keys_json, exclude_keys_json FROM smart_groups").fetchall():
        updates = {}
        for field in ("include_keys_json", "exclude_keys_json"):
            keys = json.loads(group[field] or "[]")
            if old_key in keys:
                updates[field] = json.dumps(list(dict.fromkeys(new_key if key == old_key else key for key in keys)), ensure_ascii=False)
        if updates:
            conn.execute("UPDATE smart_groups SET " + ", ".join(f"{key}=?" for key in updates) + " WHERE id=?", (*updates.values(), group["id"]))


def migrate_catalog_key_references(conn: sqlite3.Connection, old_key: str, new_key: str) -> None:
    """Move catalog references and journal the user-side change in the caller's transaction."""
    if old_key == new_key:
        return
    migrate_group_keys(conn, old_key, new_key)
    conn.execute(
        "DELETE FROM catalog_comments AS old WHERE canonical_key=? AND EXISTS ("
        "SELECT 1 FROM catalog_comments dest WHERE dest.canonical_key=? "
        "AND dest.source=old.source AND dest.body=old.body)", (old_key, new_key),
    )
    conn.execute("UPDATE catalog_comments SET canonical_key=? WHERE canonical_key=?", (new_key, old_key))
    conn.execute("UPDATE OR IGNORE scrape_raw_cache SET canonical_key=? WHERE canonical_key=?", (new_key, old_key))
    conn.execute("DELETE FROM scrape_raw_cache WHERE canonical_key=?", (old_key,))
    conn.execute(
        "INSERT OR IGNORE INTO pending_key_migrations(old_key, new_key, created_at) VALUES(?,?,?)",
        (old_key, new_key, utc_now_iso()),
    )


def rekey_local_item(db: Any, item_id: int, new_key: str) -> bool:
    """Keep the item ID and every source/relationship; never merge on a guess."""
    with db.catalog_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT canonical_key, locked_fields_json FROM catalog_items WHERE id=?", (item_id,)).fetchone()
        if not row or row["canonical_key"] == new_key:
            return False
        if "canonical_key" in json.loads(row["locked_fields_json"] or "[]"):
            return False
        if conn.execute("SELECT id FROM catalog_items WHERE canonical_key=?", (new_key,)).fetchone():
            return False
        old_key = row["canonical_key"]
        conn.execute("UPDATE catalog_items SET canonical_key=? WHERE id=?", (new_key, item_id))
        migrate_catalog_key_references(conn, old_key, new_key)
        refresh_local_fts(conn, item_id)
    db.replay_key_migrations()
    return True


def parse_local_metadata(
    path: str, root: str, content_type: str, *, probe_container: bool = False
) -> dict[str, Any]:
    import re

    if content_type == "western":
        meta = parse_western_metadata(path, root)
    elif content_type in LOCAL_TYPES:
        meta = parse_cn_metadata(path, root)
    else:
        return {}

    # For comic_3d / short drama: also infer studio from 【工作室】 or series cleanly (never clobbering season dirs)
    if content_type == "comic_3d":
        from server.media.classifier import short_series_parts, short_series_span

        p = Path(path)
        stem = p.stem
        if not meta.get("studio"):
            sm = re.search(r"[【\[]([^】\]]{2,28})[】\]]", stem)
            if sm:
                cand = sm.group(1).strip()
                if not re.fullmatch(r"(?:4k|1080p|720p|60fps|hd|mp4|mkv|uncensored|无修正|中字)", cand, re.I):
                    meta["studio"] = cand
        if not meta.get("series"):
            ep = short_series_span(p.name, str(p.parent))
            if ep and ep[0]:
                series_clean = short_series_parts(ep[0])[0].strip()
                if series_clean:
                    meta["series"] = series_clean[:80]
                    cur_title = str(meta.get("title") or "").strip()
                    if (not cur_title or re.fullmatch(r"(?:season\s*\d+|s\d{1,2}|第[一二三四五六七八九十百零\d]+季|\d{1,4})", cur_title, re.I)):
                        meta["title"] = (
                            f"{series_clean} S{ep[1]:02d}E{ep[2][0]:02d}" if ep[1] else f"{series_clean} 第{ep[2][0]}集"
                        )
            if not meta.get("series"):
                parent_name = p.parent.name.strip()
                root_name = Path(root).name.strip() if root else ""
                is_season_dir = bool(re.fullmatch(r"(?:season\s*\d+|s\d{1,2}|第[一二三四五六七八九十百零\d]+季)", parent_name, re.I))
                if parent_name and parent_name != root_name and len(parent_name) >= 2 and not is_season_dir:
                    meta["series"] = parent_name[:80]
        if not meta.get("title"):
            clean_title = re.sub(r"^[【\[][^】\]]+[】\]]\s*", "", stem).strip()
            meta["title"] = clean_title or stem

    if probe_container and path:
        ctags = extract_container_metadata(path)
        if ctags:
            if ctags.get("title") and (not meta.get("title") or meta.get("title") == Path(path).stem):
                meta["title"] = ctags["title"]
            if ctags.get("artist") and not meta.get("actors"):
                meta["actors"] = [ctags["artist"]]
            if ctags.get("series") and not meta.get("series"):
                meta["series"] = ctags["series"]
            if ctags.get("plot") and not meta.get("plot"):
                meta["plot"] = ctags["plot"]
            if ctags.get("release_date") and not meta.get("release_date"):
                meta["release_date"] = ctags["release_date"]
    return meta


def register_local_creators(
    conn: sqlite3.Connection, metadata: dict[str, Any], content_type: str,
    actor_cache: CreatorMatchIndex | None = None,
) -> list[str]:
    """Resolve existing aliases before creating profiles; never resurrect dismissed names."""
    if not metadata.get("actors"):
        return []
    names = []
    cache = actor_cache if actor_cache is not None else CreatorMatchIndex(conn)
    from server.domains.creator_review import KINDS, uncertain
    for name in metadata.get("actors") or []:
        if content_type == "cn_selfie" and uncertain(name):
            continue
        aliases = metadata.get("creator_aliases", []) if name == metadata.get("creator_name") else []
        if is_address_token(name):
            continue
        aliases = [v for v in aliases if not is_address_token(v)]
        terms = {n.casefold() for n in [name, *aliases]}
        if terms & cache.blocked:
            continue
        if content_type in ("cn_selfie", "comic_3d"):
            owners = cache.credit_owners(terms)
            if len(owners) > 1:
                continue
            row = cache.rows[next(iter(owners))] if owners else None
        else:
            row = cache.lookup(name, terms)
        if content_type == "comic_3d":
            kind = "comic_creator"
        elif content_type == "western":
            kind = "western_star"
        else:
            kind = "twitter_creator" if metadata.get("platform") == "twitter" else "cn_selfie"
        if row and content_type in ("cn_selfie", "comic_3d"):
            categories = {"comic_creator", "3d_artist"} if content_type == "comic_3d" else KINDS
            if not row["auto_match_enabled"] or row["creator_kind"] not in categories:
                continue
            if row["profile_source"] == "manual":
                names.append(row["canonical_name"])
                continue
        now = utc_now_iso()
        if row is None:
            conn.execute(
                "INSERT INTO actors(canonical_name, aliases_json, creator_kind, platform, profile_source, auto_match_enabled, updated_at) VALUES(?,?,?,?,?,1,?)",
                (name, json.dumps(aliases, ensure_ascii=False), kind, metadata.get("platform", ""), "local_parser", now),
            )
            cache.refresh(conn, name)
            names.append(name)
        else:
            locks = set(json.loads(row["locked_fields_json"] or "[]"))
            updates: dict[str, Any] = {}
            if "aliases" not in locks and "aliases_json" not in locks:
                updates["aliases_json"] = json.dumps(list(dict.fromkeys([*json.loads(row["aliases_json"] or "[]"), *aliases])), ensure_ascii=False)
            if "creator_kind" not in locks and row["creator_kind"] == "jav_actor":
                updates["creator_kind"] = kind
            if "platform" not in locks and not row["platform"] and metadata.get("platform"):
                updates["platform"] = metadata["platform"]
            updates = {k: v for k, v in updates.items() if row[k] != v}
            if updates:
                conn.execute("UPDATE actors SET " + ", ".join(f"{key}=?" for key in updates) + " WHERE id=?", (*updates.values(), row["id"]))
                cache.refresh(conn, row["canonical_name"])
            names.append(row["canonical_name"])
    return list(dict.fromkeys(names))


def match_creator_folder(
    conn: sqlite3.Connection, metadata: dict, relative: Path, directory: Directory,
    cache: CreatorMatchIndex, title: str = "",
) -> list[str]:
    """Use the same credits in first scan and offline reparse, even without a model."""
    identified = match_creators_for_path(
        conn, relative, title=title, creator_index=cache, directory=directory, claim_seeds=True,
    )
    parsed = str(metadata.get("creator_name") or "")
    if identified:
        # Parser fields are useful for the same creator. Never append [Travel]
        # to a known @account just because the prefix happened to be bracketed.
        if parsed and identified == [parsed] and metadata.get("actors") == [parsed]:
            register_local_creators(conn, metadata, "cn_selfie", cache)
        return identified
    if any(directory.ambiguous(v) or cache.disallowed(v)
           for v in [parsed, *metadata.get("actors", []), *metadata.get("creator_aliases", [])] if v):
        return []
    return register_local_creators(conn, metadata, "cn_selfie", cache)


def refresh_local_fts(conn: sqlite3.Connection, item_id: int) -> None:
    row = conn.execute("SELECT * FROM catalog_items WHERE id=?", (item_id,)).fetchone()
    if not row:
        return
    conn.execute("DELETE FROM catalog_fts WHERE rowid=?", (item_id,))
    conn.execute(
        "INSERT INTO catalog_fts(rowid, canonical_key, number, title, plot, actors_text, tags_text, studio, series) VALUES(?,?,?,?,?,?,?,?,?)",
        (item_id, row["canonical_key"], row["number"], row["title"], row["plot"], " ".join(json.loads(row["actors_json"] or "[]")), " ".join(json.loads(row["tags_json"] or "[]")), row["studio"], row["series"]),
    )


def apply_local_metadata(
    conn: sqlite3.Connection, item_id: int, metadata: dict[str, Any], content_type: str,
    evidence: str = "", actor_cache: CreatorMatchIndex | None = None,
    *, directory: Directory | None = None, root: str = "",
) -> None:
    row = conn.execute("SELECT * FROM catalog_items WHERE id=?", (item_id,)).fetchone()
    if not row:
        return
    locks = set(json.loads(row["locked_fields_json"] or "[]"))
    updates: dict[str, Any] = {}
    # A successful registry/NFO enrichment has precedence over filename heuristics.
    authoritative = bool(json.loads(row["external_ids_json"] or "{}")) or bool(metadata.get("_authoritative"))
    for field in ("title", "plot", "studio", "series", "release_date"):
        if field in locks or (field == "release_date" and "release" in locks):
            continue
        if metadata.get(field) and (not row[field] or not authoritative):
            updates[field] = metadata[field]
    if metadata.get("upgraded_content_type") and "content_type" not in locks:
        updates["content_type"] = metadata["upgraded_content_type"]
    if "actors" not in locks and "actors_json" not in locks:
        existing = json.loads(row["actors_json"] or "[]")
        if directory is not None:
            actors = []
            # Never override or extend explicit, remote, or previously linked
            # credits with a weaker filename guess during enrichment.
            if not existing and not metadata.get("_credited") and not json.loads(row["external_ids_json"] or "{}"):
                try:
                    relative = Path(evidence).relative_to(root) if root else Path(evidence).name
                except ValueError:
                    relative = Path(evidence).name
                actors = match_creator_folder(conn, metadata, Path(relative), directory,
                                               actor_cache or CreatorMatchIndex(conn), str(metadata.get("title") or ""))
        else:
            actors = register_local_creators(conn, metadata, content_type, actor_cache)
        actors = list(dict.fromkeys([*existing, *actors]))
        updates["actors_json"] = json.dumps(actors, ensure_ascii=False)
        for name in actors:
            actor = conn.execute("SELECT id FROM actors WHERE canonical_name=?", (name,)).fetchone()
            if actor:
                conn.execute("INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?,?)", (item_id, actor[0]))
    if "tags" not in locks and "tags_json" not in locks:
        tags = json.loads(row["tags_json"] or "[]")
        if not ascii_tag_matches("OL", evidence):
            tags = [t for t in tags if t.upper() != "OL"]
        updates["tags_json"] = json.dumps(list(dict.fromkeys([*tags, *metadata.get("tags", [])])), ensure_ascii=False)
    if any(metadata.get(f) for f in ("title", "studio", "actors", "tags", "release_date")):
        updates["has_metadata"] = 1
    if updates:
        updates["updated_at"] = utc_now_iso()
        conn.execute("UPDATE catalog_items SET " + ", ".join(f"{key}=?" for key in updates) + " WHERE id=?", (*updates.values(), item_id))
    refresh_local_fts(conn, item_id)
