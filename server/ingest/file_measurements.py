"""Fill gaps in local file measurements one at a time, away from browse requests."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import sys
import time

from server.domains.file_facts import record
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount, looks_like_cloud_mount
from server.media.fingerprint import probe_video_meta


def local_filesystem(path):
    """Only trust an ordinary local disk. Never probe a cloud path to classify it."""
    raw = str(path)
    if not path.is_absolute() or ".." in path.parts or raw.startswith(("//", "\\\\")):
        return False
    if os.name == "nt":
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(path.anchor) in (2, 3, 6)
    if not sys.platform.startswith("linux"):
        return False
    try:
        mounts = Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines()
        best, fs = -1, ""
        for line in mounts:
            left, right = line.split(" - ", 1)
            mount = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), left.split()[4])
            if len(mount) >= best and (raw == mount or raw.startswith(mount.rstrip("/") + "/")):
                best, fs = len(mount), right.split()[0]
        return fs in ("ext2", "ext3", "ext4", "btrfs", "xfs", "zfs", "overlay", "tmpfs", "ntfs3", "exfat")
    except (OSError, ValueError, IndexError):
        return False


def local_path(root, file):
    if not (file.is_relative_to(root) and local_filesystem(file)):
        return False
    for part in reversed((file, *file.parents)):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            return False
    return True


class Measurements:
    def __init__(self, db):
        self.db = db
        self.later = {}
        self.next_run = 0.0

    def tick(self, priority, *, idle=False):
        now = time.monotonic()
        if now < self.next_run or (not priority and not idle):
            return False
        self.next_run = now + 1
        guarded, roots = get_cloud_mount_scope(self.db)
        with self.db.catalog_db() as conn:
            libs = {}
            for l in conn.execute("SELECT * FROM libraries WHERE provider='local' AND root_path!=''"):
                if (l["library_key"] not in guarded and not looks_like_cloud_mount(l["name"], l["root_path"])
                        and not is_path_on_cloud_mount(l["root_path"], roots)
                        and json.loads(l["config_json"] or "{}").get("auto_scan_enabled") is not False):
                    libs[l["library_key"]] = l["root_path"]
            if not libs:
                return False
            if len(self.later) >= 256:
                self.later = {k: v for k, v in self.later.items() if v > now}
                if len(self.later) >= 256:
                    return False
            order = {key: i for i, key in enumerate(priority[:64])}
            args = [json.dumps(list(libs)), json.dumps([k for k, v in self.later.items() if v > now])]
            sql = """SELECT s.id,s.file_path,s.file_size,s.library_key,s.updated_at,i.canonical_key
                FROM catalog_sources s JOIN catalog_items i ON i.id=s.item_id
                LEFT JOIN source_observations o ON o.source_id=s.id
                WHERE s.provider='local' AND s.is_online=1 AND s.is_strm=0 AND s.file_size>0
                AND s.library_key IN (SELECT value FROM json_each(?))
                AND s.id NOT IN (SELECT value FROM json_each(?))
                AND COALESCE(o.duration_sec,0)=0
                AND (s.duration_sec<=0 OR s.video_width<=0 OR COALESCE(o.replaced_at,'')!=''
                    OR json_extract(s.media_info_json,'$.metadata_source') IN ('nfo','social'))"""
            rows = []
            if order:
                rows = conn.execute(sql + " AND i.canonical_key IN (SELECT value FROM json_each(?)) LIMIT 128",
                                    (*args, json.dumps(list(order)))).fetchall()
                rows.sort(key=lambda row: (order[row["canonical_key"]], row["id"]))
            if not rows and idle:
                rows = conn.execute(sql + " ORDER BY s.id DESC LIMIT 4", args).fetchall()
        if not rows:
            self.next_run = now + 8
            return False
        src = rows[0]
        self.later[src["id"]] = now + 1800
        path = Path(src["file_path"])
        if (path.suffix.lower() not in {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".ts",
                                         ".mpg", ".mpeg", ".flv", ".m4v", ".rmvb", ".m2ts"}
                or is_path_on_cloud_mount(path, roots) or not local_path(Path(libs[src["library_key"]]), path)):
            return False
        try:
            before = path.stat()
            if not stat.S_ISREG(before.st_mode) or before.st_size != src["file_size"]:
                return False
            meta = probe_video_meta(path, timeout=3, file_only=True)
            after = path.stat()
        except OSError:
            return False
        if not (meta.get("duration_sec") and meta.get("width") and meta.get("height")) or any(
                getattr(before, k) != getattr(after, k) for k in ("st_dev", "st_ino", "st_mtime_ns", "st_size")):
            return False
        with self.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute(
                "SELECT 1 FROM catalog_sources WHERE id=? AND file_path=? AND library_key=? AND updated_at=? "
                "AND file_size=? AND is_online=1 AND is_strm=0",
                (src["id"], str(src["file_path"]), src["library_key"], src["updated_at"], src["file_size"]),
            ).fetchone():
                return False
            record(conn, src["id"], meta, after.st_mtime_ns)
        self.later.pop(src["id"], None)
        return True
