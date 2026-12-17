"""Accept evidence of a missing *location* only on a verified local volume.

Keep the normal offline fallback for empty libraries, removable drives and
incomplete scans. A path disappearing is never proof of a deletion.
"""
from __future__ import annotations

import os
from pathlib import Path

from server.ingest.file_measurements import local_filesystem, local_path
from server.providers.base import canonical_source_path


def identity(st):
    if st is not None and st.st_dev and st.st_ino:
        return f"{st.st_dev:x}-{st.st_ino:x}"
    return ""


class LocalScanEvidence:
    def __init__(self, root, enabled):
        self.root = root
        self.disk = ""
        self.visited = {}
        self.survivors = set()
        if enabled:
            try:
                if local_path(root, root):
                    self.disk = identity(root.stat())
            except OSError:
                pass

    def directory(self, path, st):
        if self.disk and identity(st).split("-", 1)[0] == self.disk.split("-", 1)[0]:
            self.visited[canonical_source_path(path)] = (identity(st), st.st_mtime_ns)

    def remember(self, db, source, path, st):
        if not self.disk or not identity(st):
            return
        folder = self.visited.get(canonical_source_path(path.parent))
        if not folder or not identity(st).startswith(self.disk.partition("-")[0] + "-"):
            return
        prior = db.execute(
            "SELECT root_identity,folder_identity,file_identity FROM source_locations WHERE source_id=?",
            (source,),
        ).fetchone()
        current = self.disk, folder[0], identity(st)
        if prior and tuple(prior) == current:
            self.survivors.add(source)
            return
        db.execute(
            "INSERT OR REPLACE INTO source_locations(source_id,root_identity,folder_identity,file_identity) "
            "VALUES(?,?,?,?)", (source, *current),
        )

    def same_volume(self):
        try:
            return bool(self.disk and identity(self.root.stat()) == self.disk and local_filesystem(self.root))
        except OSError:
            return False

    def can_move(self, row, new_file, st, library):
        """Never reassign a missing file on another disk merely because OSHash agrees."""
        if (not self.disk or row["library_key"] != library or row["root_identity"] != self.disk
                or row["file_identity"] != identity(st) or not st or row["file_size"] != st.st_size
                or st.st_nlink != 1 or row["verified_copy"]):
            return False
        old_file = Path(row["file_path"])
        try:
            return (self.same_volume() and local_path(self.root, new_file) and
                    local_path(self.root, old_file) and not new_file.is_symlink())
        except OSError:
            return False

    def witness(self, rows, seen):
        """An incremental pass may have skipped the only unchanged media directory."""
        if self.survivors or not self.disk:
            return
        for row in rows:
            if row["root_identity"] != self.disk or row["file_path"] not in seen:
                continue
            path = Path(row["file_path"])
            folder = self.visited.get(canonical_source_path(path.parent))
            if folder and folder[0] == row["folder_identity"]:
                try:
                    if local_path(self.root, path) and identity(path.stat()) == row["file_identity"]:
                        self.survivors.add(row["id"])
                except OSError:
                    pass
                return

    def location_missing(self, row):
        if not self.disk or row["root_identity"] != self.disk or not self.survivors:
            return False
        full = Path(row["file_path"])
        parent = self.visited.get(canonical_source_path(full.parent))
        if not parent or parent[0] != row["folder_identity"]:
            return False
        try:
            if not local_path(self.root, full.parent):
                return False
            # Disallow a scan-to-commit directory change and dangling symbolic links.
            latest = full.parent.stat()
            if (identity(latest), latest.st_mtime_ns) != parent:
                return False
            try:
                os.lstat(full)
            except FileNotFoundError:
                return True
        except OSError:
            pass
        return False
