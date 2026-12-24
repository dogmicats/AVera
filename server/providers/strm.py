"""STRM text is a reference, never a video to probe, cache or decode."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

from server.db.canonical import parse_media_identity
from server.db.connection import utc_now_iso

_MAX_LINE = 16 * 1024


def read_reference(path: Path, *, raise_io: bool = False) -> str:
    """Read only the small text next to the local metadata. Never request the target."""
    try:
        with path.open("rb") as handle:
            raw = handle.readline(_MAX_LINE + 1)
        if not raw or len(raw) > _MAX_LINE:
            return ""
        value = raw.decode("utf-8-sig").strip()
        if not value or any(ord(c) < 32 for c in value):
            return ""
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or "\\" in parts.netloc:
            return ""
        if any(c.isspace() for c in parts.netloc) or parts.port == 0:
            return ""
        if parts.username is not None or parts.password is not None:
            return ""
        return parts.scheme + value[value.index(":"):]
    except OSError:
        if raise_io:
            raise
        return ""
    except (ValueError, UnicodeError):
        return ""


def compatible_reference(previous: str, current: str, file_path: str) -> bool:
    """Only reject conflicting evidence. Query signatures are not version identities."""
    if not previous or not current or previous == current:
        return True
    try:
        old = unquote(urlsplit(previous).path).rsplit("/", 1)[-1]
        new = unquote(urlsplit(current).path).rsplit("/", 1)[-1]
    except ValueError:
        return False
    if old == new:
        return True
    before, after = parse_media_identity(old), parse_media_identity(new)
    if not before.is_non_standard and not after.is_non_standard:
        return (before.canonical_key == after.canonical_key and before.disc_part == after.disc_part
                and set(before.version_tags) == set(after.version_tags))
    file = parse_media_identity(file_path)
    if not after.is_non_standard and not file.is_non_standard:
        return file.canonical_key == after.canonical_key
    return not file.is_non_standard


def _current(conn, row):
    return conn.execute(
        "SELECT s.stream_ref,s.is_online,s.updated_at,s.media_info_json,l.root_path "
        "FROM catalog_sources s JOIN libraries l ON s.library_key=l.library_key "
        "WHERE s.id=? AND s.item_id=? AND s.library_key=? AND s.provider=? AND s.file_path=? AND s.is_strm=1",
        (row["id"], row["item_id"], row["library_key"], row["provider"], row["file_path"]),
    ).fetchone()


def refresh_link(ctx, row) -> str:
    """Recheck a user-selected placeholder. A late result must not undo a newer scan."""
    previous = str(row["stream_ref"] or "")
    path = str(row["file_path"] or "")
    info = json.loads(row["media_info_json"] or "{}")
    if info.get("strm_identity_conflict"):
        # Only a metadata scan can prove that the conflicting companion was corrected.
        return ""
    marker = bool(info.get("strm_zero_probe"))
    placeholder = ctx.resolve_local_media_path(path) if path.lower().endswith(".strm") else None
    if placeholder is None:
        # Older providers may have no on-disk placeholder.
        return previous if not marker and row["is_online"] and previous.startswith(("http://", "https://")) else ""
    with ctx.db.catalog_db() as conn:
        before = _current(conn, row)
    if not before or not before["root_path"]:
        return ""
    root = ctx.resolve_local_media_path(before["root_path"])
    if ".." in placeholder.parts or not placeholder.is_relative_to(root):
        return ""
    try:
        if not placeholder.resolve().is_relative_to(root.resolve()):
            return ""
    except (OSError, RuntimeError, ValueError):
        return ""
    legacy_url = not marker and previous and not placeholder.is_file()
    link = previous if legacy_url else read_reference(placeholder)
    if not compatible_reference(previous, link, path):
        link = ""
    update = not legacy_url and (not marker or link != previous or bool(row["is_online"]) != bool(link))
    with ctx.db.catalog_db() as conn:
        # Never keep a database writer over filesystem I/O. Even the unchanged
        # fast path must reject a late result after a remount or a conflicting scan.
        if update:
            conn.execute("BEGIN IMMEDIATE")
        current = _current(conn, row)
        if (not current or current["root_path"] != before["root_path"]
                or json.loads(current["media_info_json"] or "{}").get("strm_identity_conflict")):
            return ""
        if not update or any(current[k] != row[k] for k in ("stream_ref", "is_online", "updated_at", "media_info_json")):
            fresh = current["stream_ref"]
            return fresh if current["is_online"] and fresh.startswith(("http://", "https://")) else ""
        conn.execute(
            "UPDATE catalog_sources SET stream_ref=?,is_online=?,updated_at=?,"
            "media_info_json=json_set(COALESCE(NULLIF(media_info_json,''),'{}'),'$.strm_zero_probe',json('true')) "
            "WHERE id=?", (link or previous, int(bool(link)), utc_now_iso(), row["id"]),
        )
    return link
