"""Cloud-Mount & STRM Anti-Ban Guardrails (inherited from legacy Amane CD2/115 lessons).

Distinguishes local physical drives from CloudDrive2 / Rclone / 115 FUSE-mounted cloud libraries so:
  - Background warmups (palettes, ML stills, subtitle scans) NEVER hammer cloud FUSE mounts.
  - Embedded subtitle extraction (`ffmpeg -i`) NEVER downloads multi-GB cloud videos.
  - Playback routes cloud-mount sources through the 4 MiB aligned single-flight CloudBlockCache.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from server.db.connection import DatabaseManager

_CLOUD_HINT_RE = re.compile(
    r"(网盘|云盘|clouddrive|cd2|rclone|alist|115|pikpak|quark|aliyundrive|media2)",
    re.I,
)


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


def get_cloud_mount_scope(db: DatabaseManager) -> tuple[set[str], list[str]]:
    """Return `(cloud_library_keys, cloud_root_paths)` across all registered libraries."""
    keys: set[str] = set()
    roots: list[str] = []
    with db.catalog_db() as cconn:
        rows = cconn.execute("SELECT library_key, name, provider, root_path, config_json FROM libraries").fetchall()
    for r in rows:
        cfg = json.loads(r["config_json"] or "{}")
        explicit = cfg.get("is_cloud_mount")
        is_cloud = (
            bool(explicit)
            if explicit is not None
            else (r["provider"] == "strm" or looks_like_cloud_mount(r["name"], r["root_path"]))
        )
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
