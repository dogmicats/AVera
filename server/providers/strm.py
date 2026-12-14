"""STRM text is a reference, never a video to probe, cache or decode."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

from server.db.canonical import parse_media_identity
from server.db.connection import utc_now_iso

_MAX_LINE = 16 * 1024


def read_reference(path: Path) -> str:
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
    except (OSError, ValueError, UnicodeError):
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
    if not marker and previous and (placeholder is None or not placeholder.is_file()):
        # Some older remote providers have no on-disk placeholder. Retain their URL
        # until the first actual local file is read. Never resurrect a known missing file.
        return previous if row["is_online"] and previous.startswith(("http://", "https://")) else ""
    if placeholder is None:
        return ""
    link = read_reference(placeholder)
    if not compatible_reference(previous, link, path):
        link = ""
    if marker and link == previous and bool(row["is_online"]) == bool(link):
        return link
    with ctx.db.catalog_db() as conn:
        changed = conn.execute(
            "UPDATE catalog_sources SET stream_ref=?,is_online=?,updated_at=?,"
            "media_info_json=json_set(COALESCE(NULLIF(media_info_json,''),'{}'),'$.strm_zero_probe',json('true')) "
            "WHERE id=? AND item_id=? AND file_path=? AND stream_ref=? AND is_online=? AND updated_at=?",
            (link or previous, int(bool(link)), utc_now_iso(), row["id"], row["item_id"],
             path, previous, row["is_online"], row["updated_at"]),
        ).rowcount
        if not changed:
            newer = conn.execute(
                "SELECT stream_ref FROM catalog_sources WHERE id=? AND item_id=? AND is_strm=1 AND is_online=1",
                (row["id"], row["item_id"]),
            ).fetchone()
            return newer[0] if newer and newer[0].startswith(("http://", "https://")) else ""
    return link
