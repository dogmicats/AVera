"""Inventory evidence for subscriptions. Never probe disks or remote hosts on the read path."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

from server.auth import parse_allowed_library_ids
from server.db.connection import DatabaseManager
from server.providers.base import compute_marks
from server.rbac import library_keys_for_ids


def inventory_scope(db: DatabaseManager, user_id: int) -> set[str] | None:
    """Background jobs do not have a request principal. Use the account's current grants."""
    with db.user_db() as conn:
        row = conn.execute("SELECT role, allowed_library_ids_json FROM users WHERE id=?", (user_id,)).fetchone()
    if row is None:
        return None if user_id == 1 else set()  # Initial single-user bootstrap.
    ids = parse_allowed_library_ids(row["allowed_library_ids_json"])
    if row["role"] == "admin" or ids is None:
        return None
    return library_keys_for_ids(db, ids)


def source_condition(allowed: set[str] | None) -> tuple[str, tuple[str, ...]]:
    """SQL for alias cs. An offline file or remote provider ID still proves ownership."""
    sql = (
        "((cs.is_strm=0 AND (cs.file_path != '' OR cs.stream_ref != '' OR cs.external_id != '')) "
        "OR (cs.is_strm=1 AND "
        "(cs.stream_ref LIKE 'https://_%' OR cs.stream_ref LIKE 'http://_%')))"
    )
    if allowed is None:
        return sql, ()
    return sql + " AND cs.library_key IN (SELECT value FROM json_each(?))", (json.dumps(sorted(allowed)),)


def owned_condition(allowed: set[str] | None) -> tuple[str, tuple[str, ...]]:
    """Correlated predicate for a catalog_items row aliased as ci."""
    sql, args = source_condition(allowed)
    return f"EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ci.id AND {sql})", args


_REMOTE_KEY = re.compile(r"(?:WSC-[A-F0-9]{10}|CR-[A-F0-9]{24}|BGM-\d+-E\d+(?:P\d+)?)", re.I)


def remote_key(value: str) -> str:
    return value.upper() if _REMOTE_KEY.fullmatch(value) else ""


def episode_key(subject, episode) -> str:
    """A title, a series or a filename without an episode is not an owned episode."""
    match = re.fullmatch(r"(?:EP?|第)?0*(\d{1,6})(?:\.(\d{1,4}))?(?:集|话|話)?",
                         str(episode or "").strip(), re.I)
    if not str(subject).isdecimal() or not match or not int(subject):
        return ""
    fraction = (match[2] or "").rstrip("0")
    return f"BGM-{int(subject)}-E{int(match[1])}" + ("P" + fraction if fraction else "")


def scene_signature(studio: str, release_date: str, title: str) -> str:
    """Keep existing scene IDs, without merging unknown dates/studios by title."""
    st = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (studio or "").lower())
    rd = (release_date or "").strip()[:10]
    ti = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (title or "").lower())[:36]
    return f"{st}|{rd}|{ti}" if st and rd and ti else ""


def scene_key(signature: str) -> str:
    return "WSC-" + hashlib.sha1(signature.encode("utf-8")).hexdigest()[:10].upper() if signature else ""


def library_aliases(row) -> set[str]:
    """Only use a provider ID or all three scene fields. Caller checks source scope."""
    try:
        ids = json.loads(row["external_ids_json"] or "{}")
    except ValueError:
        ids = {}
    if not isinstance(ids, dict):
        ids = {}
    aliases = {episode_key(ids.get("bangumi"), row["episode_no"])}
    if row["content_type"] in ("western", "western_av", "western_scene") or any(
        ids.get(k) for k in ("stashdb", "fansdb", "tpdb", "stashbox_custom")
    ):
        aliases.add(scene_key(scene_signature(row["studio"], row["release_date"], row["title"])))
        aliases.update(scene_key(f"{key}:{ids[key]}") for key in ("stashdb", "fansdb", "tpdb", "stashbox_custom")
                       if ids.get(key))
    return aliases - {""}


@dataclass(frozen=True)
class Edition:
    quality: int
    resolution: int
    subtitled: bool

    @classmethod
    def from_tags(cls, tags: list[str], external_sub: bool = False) -> Edition:
        marks = set(compute_marks([*tags, *(["中字"] if external_sub else [])]))
        upper = {str(t).upper() for t in tags}
        quality = 3 if marks & {"无码", "流出"} else 2 if "LTX" in marks else 1 if "破解" in marks else 0
        resolution = 2160 if "4K" in marks else 1080 if "1080P" in upper else 720 if "720P" in upper else 0
        return cls(quality, resolution, "中字" in marks)

    def meets(self, target: Edition) -> bool:
        # File size breaks ranking ties. It cannot replace a missing subtitle or resolution.
        return (self.quality >= target.quality and self.resolution >= target.resolution
                and (self.subtitled or not target.subtitled))


def measured_resolution(width, height, fallback: int) -> int:
    width, height = int(width or 0), int(height or 0)
    if min(width, height) <= 0:
        return fallback
    longest = max(width, height)
    return 2160 if longest >= 3840 else 1080 if longest >= 1920 else 720 if longest >= 1280 else 0


_EDITION_QUALITY = {"": 0, "cracked": 1, "ltx": 2, "uncensored": 3}


@dataclass(frozen=True)
class OwnedEdition:
    """Evidence from exactly one visible file, never the union of a title's marks."""
    item_id: int
    source_id: int
    edition: Edition
    local: bool
    online: bool
    score: int
    measured: Edition
    remote: bool

    @classmethod
    def from_source(cls, row, edition: Edition, score: int, cloud_keys: set, roots: list[str]):
        from server.media.cloud_guard import is_path_on_cloud_mount

        path = str(row["file_path"] or "")
        local = bool(
            row["provider"] in ("local", "legacy_amane")
            and row["library_kind"] in ("local", "legacy_amane", "strm")
            and row["library_key"] not in cloud_keys and not row["is_strm"]
            and row["file_size"] > 0 and path and not path.lower().endswith(".strm")
            and "://" not in path and not path.startswith(("//", "\\\\"))
            and not is_path_on_cloud_mount(path, roots)
        )
        res = measured_resolution(row["video_width"], row["video_height"], edition.resolution)
        zh = row["zh_subtitle"]
        measured = Edition(edition.quality, res, edition.subtitled if zh is None else bool(zh))
        remote = (bool(row["is_strm"]) or row["provider"] in ("emby", "jellyfin")
                  or row["library_key"] in cloud_keys or is_path_on_cloud_mount(path, roots))
        return cls(row["item_id"], row["source_id"], edition, local, bool(row["is_online"]), score,
                   measured, remote)

    def matches(self, target: Edition, advanced: dict | None) -> bool:
        if not advanced:
            return self.edition.meets(target)
        if advanced.get("require_local") and not self.local:
            return False
        # Selecting advanced conditions does not discard a quality tag on the original clue.
        min_q = _EDITION_QUALITY.get(str(advanced.get("min_edition") or ""), 0)
        requested = Edition(
            max(target.quality, min_q),
            max(target.resolution, int(advanced.get("min_resolution") or 0)),
            target.subtitled or bool(advanced.get("subtitled")),
        )
        return self.measured.meets(requested)


def _heal_rows(ctx, rows):
    from server.providers.fs_probe import PathState, probe_path
    found = []
    for row in rows:
        result = probe_path(ctx.resolve_local_media_path(row["file_path"]))
        size = getattr(result.stat, "st_size", 0)
        if result.state == PathState.PRESENT_FILE and size > 0:
            found.append((int(size), int(row["id"]), row["file_path"]))
    if not found:
        return 0
    changed = 0
    with ctx.db.catalog_db() as conn:
        for size, source_id, path in found:
            cursor = conn.execute("UPDATE catalog_sources SET is_online=1, file_size=CASE WHEN file_size>0 THEN file_size ELSE ? END, updated_at=CURRENT_TIMESTAMP WHERE id=? AND file_path=? AND is_online=0 AND is_strm=0 AND provider IN ('local','legacy_amane')", (size, source_id, path))
            changed += cursor.rowcount
    if changed:
        ctx.query_builder.invalidate_catalog()
    return changed


def _library_root_actively_mounted(ctx, library_key: str, cache: dict[str, bool]) -> bool:
    from server.providers.fs_probe import PathState, probe_path
    if library_key not in cache:
        with ctx.db.catalog_db() as conn:
            row = conn.execute("SELECT root_path FROM libraries WHERE library_key=? AND provider IN ('local','legacy_amane')", (library_key,)).fetchone()
        active = False
        if row and row["root_path"]:
            try:
                root = ctx.resolve_local_media_path(row["root_path"])
                active = probe_path(root).state == PathState.PRESENT_DIR and any(root.iterdir())
            except OSError:
                pass
        cache[library_key] = active
    return cache[library_key]


_heal_locks = [threading.Lock() for _ in range(128)]
_heal_cache_lock = threading.Lock()
_heal_recent = OrderedDict()


def invalidate_item_heal_cache(ctx, item_id: int) -> None:
    with _heal_cache_lock:
        _heal_recent.pop((ctx.db, int(item_id)), None)


def heal_item_offline_sources(ctx, item_id: int, *, force: bool = False) -> int:
    # Lightweight test or embedding adapters without version tracking must not
    # cache results, since source changes cannot be observed reliably.
    if not callable(getattr(ctx.db, "version", None)):
        return _heal_item_offline_sources(ctx, item_id)
    key = (ctx.db, int(item_id))
    with _heal_locks[hash(key) % len(_heal_locks)]:
        version = ctx.db.version("catalog_sources")
        with _heal_cache_lock:
            cached = _heal_recent.get(key)
            if not force and cached and cached[1] == version and time.monotonic() - cached[0] < 30:
                return 0
        changed = _heal_item_offline_sources(ctx, item_id)
        with _heal_cache_lock:
            _heal_recent[key] = (time.monotonic(), ctx.db.version("catalog_sources"))
            _heal_recent.move_to_end(key)
            while len(_heal_recent) > 4096:
                _heal_recent.popitem(last=False)
        return changed


def _heal_item_offline_sources(ctx, item_id: int) -> int:
    from server.providers.fs_probe import PathState, probe_path
    with ctx.db.catalog_db() as conn:
        rows = conn.execute("SELECT id,library_key,file_path,is_online FROM catalog_sources WHERE item_id=? AND is_strm=0 AND provider IN ('local','legacy_amane') AND file_path!=''", (item_id,)).fetchall()
    found, missing, cache = [], [], {}
    for row in rows:
        result = probe_path(ctx.resolve_local_media_path(row["file_path"]))
        size = getattr(result.stat, "st_size", 0)
        if not row["is_online"] and result.state == PathState.PRESENT_FILE and size > 0:
            found.append((int(size), row["id"], row["file_path"]))
        elif row["is_online"] and result.state == PathState.MISSING and _library_root_actively_mounted(ctx, row["library_key"], cache):
            missing.append((row["id"], row["file_path"]))
    if not found and not missing:
        return 0
    changed = 0
    previous_version = (ctx.query_builder._snapshot_ver_token()
                        if callable(getattr(ctx.query_builder, "_snapshot_ver_token", None)) else None)
    with ctx.db.catalog_db() as conn:
        for size, source_id, path in found:
            changed += conn.execute("UPDATE catalog_sources SET is_online=1, file_size=CASE WHEN file_size>0 THEN file_size ELSE ? END, updated_at=CURRENT_TIMESTAMP WHERE id=? AND file_path=? AND is_online=0 AND is_strm=0 AND provider IN ('local','legacy_amane')", (size, source_id, path)).rowcount
        for source_id, path in missing:
            changed += conn.execute("UPDATE catalog_sources SET is_online=0, updated_at=CURRENT_TIMESTAMP WHERE id=? AND file_path=? AND is_online!=0 AND is_strm=0 AND provider IN ('local','legacy_amane')", (source_id, path)).rowcount
    if changed:
        patch = getattr(ctx.query_builder, "patch_item_online", None)
        if callable(patch) and previous_version is not None:
            with ctx.db.catalog_db() as conn:
                online_ids = {int(r[0]) for r in conn.execute(
                    "SELECT id FROM catalog_sources WHERE item_id=? AND is_online!=0", (item_id,))}
            patch(item_id, online_ids, previous_version=previous_version)
        else:
            ctx.query_builder.invalidate_catalog()
    return changed


def heal_false_offline_sources(ctx, *, max_checks: int = 800) -> int:
    from server.providers.fs_probe import PathState, probe_path
    if max_checks <= 0:
        return 0
    with ctx.db.catalog_db() as conn:
        libs = conn.execute(
            "SELECT library_key,root_path FROM libraries WHERE provider IN ('local','legacy_amane') "
            "AND root_path!='' AND library_key IN (SELECT library_key FROM catalog_sources WHERE "
            "is_online=0 AND is_strm=0 AND provider IN ('local','legacy_amane') AND file_path!='')"
        ).fetchall()
    # Mounts can stall independently. Never hold the database while checking a root.
    reachable = [r["library_key"] for r in libs
                 if probe_path(ctx.resolve_local_media_path(r["root_path"])).state == PathState.PRESENT_DIR]
    if not reachable:
        return 0
    with ctx.db.catalog_db() as conn:
        rows = conn.execute("SELECT id,file_path FROM catalog_sources WHERE is_online=0 AND is_strm=0 AND provider IN ('local','legacy_amane') AND file_path!='' AND library_key IN (SELECT value FROM json_each(?)) LIMIT ?", (json.dumps(reachable), max_checks)).fetchall()
    return _heal_rows(ctx, rows)
