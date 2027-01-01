"""One-Click Empty Directory & Orphan NFO/Image Cleanup Tool (DESIGN_DATA_SCRAPER.md §12.5).

Safety invariants:
  - Strictly dry-run preview first; NEVER hard-deletes user files.
  - Moves confirmed candidates into same-volume `<library_root>/.avera_recycle/` via atomic `os.replace()`.
  - If a media volume is mounted `:ro` read-only (EROFS/EACCES), NEVER crashes; returns an actionable
    read-only notice and a ready-to-export shell/deletion checklist.
  - Skips `is_cloud_mount=1` / `.strm` libraries by default to prevent cloud drive rate-limit bans.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso
from server.media.cloud_guard import looks_like_cloud_mount, get_cloud_mount_scope, is_path_on_cloud_mount
from server.providers.base import canonical_source_path
from server.providers.local_dir import VIDEO_EXTS
from server.scraper.quality import RECYCLE_DIR_NAME

ORPHAN_EXTS: frozenset[str] = frozenset({".nfo", ".jpg", ".jpeg", ".png", ".webp", ".tbn", ".tmp", ".part", ".!qb"})
_READ_ONLY_ERRNOS = {getattr(errno, n) for n in ("EROFS", "EACCES", "EPERM") if hasattr(errno, n)}


def _is_ro_err(exc: OSError) -> bool:
    if isinstance(exc, PermissionError):
        return True
    if exc.errno in _READ_ONLY_ERRNOS:
        return True
    return getattr(exc, "winerror", None) in (5, 19)


class LibraryHousekeepingService:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def _get_target_libraries(self, library_key: str = "", *, include_cloud: bool = False) -> list[dict[str, Any]]:
        with self.db.catalog_db() as cconn:
            if library_key:
                rows = cconn.execute(
                    "SELECT * FROM libraries WHERE library_key = ? AND provider = 'local'",
                    (library_key.strip(),),
                ).fetchall()
            else:
                rows = cconn.execute("SELECT * FROM libraries WHERE provider = 'local' ORDER BY id ASC").fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            is_cloud = bool(d.get("is_cloud_mount")) or looks_like_cloud_mount(str(d.get("name") or ""), str(d.get("root_path") or ""))
            if not include_cloud and is_cloud:
                continue
            rp = str(d.get("root_path") or "").strip()
            if rp and Path(rp).is_dir():
                out.append(d)
        return out

    def preview_cleanup(
        self,
        *,
        library_key: str = "",
        include_cloud: bool = False,
        max_items: int = 300,
    ) -> dict[str, Any]:
        """Dry-run scan for empty directories and orphan `.nfo`/stray image files lacking any sibling video."""
        libs = self._get_target_libraries(library_key=library_key, include_cloud=include_cloud)
        empty_dirs: list[dict[str, Any]] = []
        orphan_files: list[dict[str, Any]] = []
        reclaim_bytes = 0

        for lib in libs:
            root = Path(str(lib["root_path"]))
            lkey = str(lib["library_key"])
            lname = str(lib["name"] or lkey)
            # Bottom-up walk so we accurately detect directories whose entire subtree has zero videos
            dir_has_video: dict[str, bool] = {}
            for dirpath, dirnames, filenames in os.walk(root, topdown=False):
                # Ignore hidden/recycle dirs
                dp = Path(dirpath)
                if RECYCLE_DIR_NAME in dp.parts or any(part.startswith((".", "@", "#")) for part in dp.relative_to(root).parts):
                    continue
                own_videos = [f for f in filenames if Path(f).suffix.lower() in VIDEO_EXTS]
                child_has_video = any(dir_has_video.get(str(dp / dn), False) for dn in dirnames)
                has_vid = bool(own_videos) or child_has_video
                dir_has_video[str(dp)] = has_vid

                if dp == root:
                    continue

                if not has_vid:
                    if not filenames and not any(
                        (dp / dn).exists() and not dn.startswith(".") for dn in dirnames
                    ):
                        if len(empty_dirs) < max_items:
                            empty_dirs.append({
                                "kind": "empty_dir",
                                "library_key": lkey,
                                "library_name": lname,
                                "path": canonical_source_path(str(dp)),
                                "size_bytes": 0,
                                "reason": "目录及子目录内已无任何视频文件",
                            })
                    else:
                        # No video anywhere in this folder subtree: flag orphan .nfo / stray images
                        for fn in filenames:
                            ext = Path(fn).suffix.lower()
                            if ext in ORPHAN_EXTS and len(orphan_files) < max_items:
                                fp = dp / fn
                                try:
                                    sz = fp.stat().st_size
                                except OSError:
                                    sz = 0
                                reclaim_bytes += sz
                                orphan_files.append({
                                    "kind": "orphan_file",
                                    "library_key": lkey,
                                    "library_name": lname,
                                    "path": canonical_source_path(str(fp)),
                                    "size_bytes": sz,
                                    "reason": f"同目录已无主视频的孤儿残留 ({ext})",
                                })

        return {
            "ok": True,
            "dry_run": True,
            "libraries_scanned": len(libs),
            "empty_dirs": empty_dirs,
            "orphan_files": orphan_files,
            "empty_dir_count": len(empty_dirs),
            "orphan_file_count": len(orphan_files),
            "reclaimable_bytes": reclaim_bytes,
            "scanned_at": utc_now_iso(),
        }

    def execute_cleanup(
        self,
        *,
        paths: list[str],
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Move confirmed empty dirs / orphan files into same-volume `.avera_recycle/` (never hard-delete)."""
        libs = self._get_target_libraries(include_cloud=True)
        lib_roots = [Path(str(l["root_path"])).resolve() for l in libs]
        _, cloud_roots = get_cloud_mount_scope(self.db)
        blocked = cloud_roots + [str(l["root_path"]) for l in libs if l["read_only"]]

        valid_targets: list[tuple[Path, Path]] = []
        rejected: list[dict[str, str]] = []
        for raw in paths or []:
            p_str = str(raw or "").strip()
            if not p_str:
                continue
            try:
                rp = Path(p_str).resolve()
            except OSError:
                rejected.append({"path": p_str, "reason": "非法路径"})
                continue
            owner_root = None
            for lr in lib_roots:
                try:
                    rp.relative_to(lr)
                    if rp != lr:
                        owner_root = lr
                        break
                except ValueError:
                    continue
            if owner_root is None:
                rejected.append({"path": p_str, "reason": "安全拦截：仅允许清理已登记媒体库内部路径"})
                continue
            if is_path_on_cloud_mount(rp, blocked) or any(Path(p).is_relative_to(rp) for p in blocked):
                rejected.append({"path": p_str, "reason": "只读或网盘目录禁止通用清理。"})
                continue
            if not rp.exists():
                rejected.append({"path": p_str, "reason": "路径已不存在"})
                continue
            valid_targets.append((rp, owner_root))

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "would_move": [canonical_source_path(str(p)) for p, _ in valid_targets],
                "rejected": rejected,
                "hint": "以上为干跑预览；确认无误后传 dry_run=false 将移入同卷 .avera_recycle 回收站。",
            }

        moved: list[dict[str, str]] = []
        read_only_paths: list[str] = []
        ts_tag = utc_now_iso().replace(":", "").replace("-", "")[:15]
        for target, lr in valid_targets:
            rec_dir = lr / RECYCLE_DIR_NAME / f"housekeeping_{ts_tag}"
            try:
                rec_dir.mkdir(parents=True, exist_ok=True)
                rel_safe = str(target.relative_to(lr)).replace("\\", "__").replace("/", "__")
                dst = rec_dir / rel_safe
                os.replace(target, dst)
                moved.append({
                    "src": canonical_source_path(str(target)),
                    "recycle_path": canonical_source_path(str(dst)),
                })
            except OSError as exc:
                if _is_ro_err(exc):
                    read_only_paths.append(canonical_source_path(str(target)))
                else:
                    rejected.append({"path": canonical_source_path(str(target)), "reason": str(exc)})

        return {
            "ok": len(read_only_paths) == 0,
            "dry_run": False,
            "moved_count": len(moved),
            "moved": moved,
            "read_only": len(read_only_paths) > 0,
            "read_only_paths": read_only_paths,
            "read_only_hint": (
                "目标媒体库当前为只读挂载（:ro），已自动拦截硬删并为您生成待删清单，可复制到宿主机按需执行。"
                if read_only_paths
                else ""
            ),
            "rejected": rejected,
        }
