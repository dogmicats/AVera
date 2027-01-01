"""Cloud-Mount & STRM Anti-Ban Guardrails (inherited from legacy Amane CD2/115 lessons).

Distinguishes local physical drives from CloudDrive2 / Rclone / 115 FUSE-mounted cloud libraries so:
  - Background warmups (palettes, ML stills, subtitle scans) NEVER hammer cloud FUSE mounts.
  - Embedded subtitle extraction (`ffmpeg -i`) NEVER downloads multi-GB cloud videos.
  - Playback routes cloud-mount sources through the 4 MiB aligned single-flight CloudBlockCache.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from server.db.connection import DatabaseManager

_CLOUD_HINT_RE = re.compile(
    r"(网盘|云盘|迅雷|xunlei|thunder|clouddrive|cd2|rclone|openlist|webdav|alist|115|pikpak|quark|aliyundrive|media2)",
    re.I,
)


def active_transfer_or_cast(db: DatabaseManager) -> bool:
    """Never infer an idle transfer from its age or a missing progress sample."""
    if sys.platform.startswith("linux"):
        # Earlier copies have no job row. Read only symlink text, never open the mount.
        try:
            for fd in Path("/proc/self/fd").iterdir():
                try:
                    if os.readlink(fd).endswith(".avera_transfer.part"):
                        return True
                except FileNotFoundError:
                    continue  # the descriptor closed between listing and inspection
        except OSError:
            return True
    with db.user_db() as c:
        return bool(c.execute(
            "SELECT 1 WHERE EXISTS(SELECT 1 FROM local_copy_jobs WHERE state IN "
            "('planned','queued','copying','checking','indexing','pausing') "
            "OR (state='cancelled' AND failure='cancel_cleanup')) "
            "OR EXISTS(SELECT 1 FROM download_tasks WHERE state IN "
            "('running','copying','sending','submitted','transferring','checking','indexing')) "
            "OR EXISTS(SELECT 1 FROM pool_deliveries WHERE state='sending') "
            "OR EXISTS(SELECT 1 FROM cast_tokens WHERE julianday(expires_at)>julianday('now'))"
        ).fetchone())


def looks_like_cloud_mount(name: str = "", root_path: str = "") -> bool:
    """Heuristic default detection for CloudDrive2 / Rclone / 115 mounted cloud libraries."""
    return bool(_CLOUD_HINT_RE.search(f"{name or ''} {root_path or ''}"))


def _norm_path_str(p: str | Path) -> str:
    return str(p).replace("\\", "/").rstrip("/").lower()


def is_path_on_cloud_mount(path: str | Path, cloud_roots: list[str]) -> bool:
    """Strict directory-boundary prefix check (`/media2` does NOT match `/media`)."""
    raw = str(path or "").strip()
    if not raw or raw.startswith(("http://", "https://")):
        return False
    norm = _norm_path_str(raw)
    for root in cloud_roots:
        rn = _norm_path_str(root)
        if not rn:
            continue
        if norm == rn or norm.startswith(rn + "/"):
            return True
    return False


def cloud_mount_matcher(cloud_roots: list[str]):
    """Snapshot the same normalized, boundary-aware rule for a single batch."""
    roots = frozenset(name for root in cloud_roots if (name := _norm_path_str(root)))
    prefixes = tuple(root + "/" for root in roots)

    def matches(path: str | Path) -> bool:
        raw = str(path or "").strip()
        if not raw or raw.startswith(("http://", "https://")):
            return False
        name = _norm_path_str(raw)
        return name in roots or name.startswith(prefixes)
    return matches


def configured_cloud_mount(provider: str, name: str, root_path: str, cfg: dict) -> bool:
    """A generic old 'not FUSE' flag never opted a STRM library into local watching."""
    if provider == "virtual":
        return False
    if provider == "strm":
        return cfg.get("local_placeholders") is not True or cfg.get("is_cloud_mount") is not False
    explicit = cfg.get("is_cloud_mount")
    return bool(explicit) if explicit is not None else looks_like_cloud_mount(name, root_path)


def get_cloud_mount_scope(db: DatabaseManager) -> tuple[set[str], list[str]]:
    """Return `(cloud_library_keys, cloud_root_paths)` across all registered libraries."""
    keys: set[str] = set()
    roots: list[str] = []
    with db.catalog_db() as cconn:
        rows = cconn.execute("SELECT library_key, name, provider, root_path, config_json FROM libraries").fetchall()
    for r in rows:
        cfg = json.loads(r["config_json"] or "{}")
        is_cloud = configured_cloud_mount(r["provider"], r["name"], r["root_path"], cfg)
        if is_cloud:
            keys.add(str(r["library_key"]))
            if r["root_path"]:
                roots.append(str(r["root_path"]))
    return keys, roots


def is_library_cloud_mount(db: DatabaseManager, library_key: str) -> bool:
    if not library_key:
        return False
    keys, _roots = get_cloud_mount_scope(db)
    return library_key in keys
