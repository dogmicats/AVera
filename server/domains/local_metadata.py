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

LOCAL_TYPES = {"western", "cn", "cn_studio", "cn_selfie"}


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


def parse_local_metadata(path: str, root: str, content_type: str) -> dict[str, Any]:
    if content_type == "western":
        return parse_western_metadata(path, root)
    if content_type in LOCAL_TYPES:
        return parse_cn_metadata(path, root)
    return {}


def register_local_creators(
    conn: sqlite3.Connection, metadata: dict[str, Any], content_type: str,
    actor_cache: CreatorMatchIndex | None = None,
) -> list[str]:
    """Resolve existing aliases before creating profiles; never resurrect dismissed names."""
    if not metadata.get("actors"):
        return []
    names = []
    cache = actor_cache if actor_cache is not None else CreatorMatchIndex(conn)
    for name in metadata.get("actors") or []:
        aliases = metadata.get("creator_aliases", []) if name == metadata.get("creator_name") else []
        if is_address_token(name):
            continue
        aliases = [v for v in aliases if not is_address_token(v)]
        terms = {n.casefold() for n in [name, *aliases]}
        if terms & cache.blocked:
            continue
        row = cache.lookup(name, terms)
        kind = "western_star" if content_type == "western" else ("twitter_creator" if metadata.get("platform") == "twitter" else "cn_selfie")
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
    for field in ("title", "studio", "series", "release_date"):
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
