"""Smart Quality Upgrade & Multi-Version Manager with Same-Volume Atomic Recycle Bin (DESIGN_DATA_SCRAPER.md §8).

Physical storage invariants:
  - Recycle bin lives in `<library_root>/.avera_recycle/` (or `<orig_parent>/.avera_recycle/`) on the
    EXACT same filesystem/volume as the source video, using `os.replace()` for millisecond atomic moves
    (NEVER copies 10GB+ HDD files across disks onto SSD `/data/assets`!).
  - When a media volume is mounted `:ro` read-only (EROFS/EACCES/EPERM), NEVER crashes with a naked
    OSError; returns an actionable structured payload with a one-click deletion list export URL.
"""

from __future__ import annotations

import datetime as dt
import errno
import json
import os
import shutil
from pathlib import Path
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso
from server.providers.base import compute_marks
from server.providers.fs_probe import PathState, probe_path

RECYCLE_DIR_NAME = ".avera_recycle"
_READ_ONLY_ERRNOS = {
    getattr(errno, name)
    for name in ("EROFS", "EACCES", "EPERM")
    if hasattr(errno, name)
}
_READ_ONLY_WINERRORS = {5, 19}  # ERROR_ACCESS_DENIED, ERROR_WRITE_PROTECT


def _is_read_only_oserror(exc: OSError) -> bool:
    if isinstance(exc, PermissionError):
        return True
    if exc.errno in _READ_ONLY_ERRNOS:
        return True
    winerr = getattr(exc, "winerror", None)
    if winerr in _READ_ONLY_WINERRORS:
        return True
    return False


def _same_device(p1: Path, p2: Path) -> bool:
    try:
        return os.stat(p1).st_dev == os.stat(p2).st_dev
    except OSError:
        return False


def quality_score_of(version_tags: list[str], file_size: int = 0, has_external_sub: bool = False) -> tuple[int, str]:
    """Deterministic quality ladder (DESIGN_DATA_SCRAPER.md §8):
      1. Native Uncensored / Leaked (+1200) > LTX HD Cracked (+1100) > Legacy Cracked (+1000) > Standard Censored (+0)
      2. Native / External Chinese Subtitles > Unsubbed (+300)
      3. 4K (+120) > 1080P (+60) > 720P (+20) + reasonable file size tie-breaker (0..40)
    """
    marks = compute_marks(version_tags, has_external_sub=has_external_sub)
    upper_tags = {str(t).upper() for t in version_tags}
    score = 0
    labels: list[str] = []

    if "流出" in marks or "无码" in marks:
        score += 1200
        labels.append("原生无码/流出")
    elif "LTX" in marks or "LTX" in upper_tags:
        score += 1100
        labels.append("LTX高清破解")
    elif "破解" in marks:
        score += 1000
        labels.append("常规破解")
    else:
        labels.append("普通有码")

    if "中字" in marks:
        score += 300
        labels.append("中字")
    else:
        labels.append("无字")

    if "4K" in marks or "4K" in upper_tags:
        score += 120
        labels.append("4K")
    elif "1080P" in upper_tags:
        score += 60
        labels.append("1080P")
    elif "720P" in upper_tags:
        score += 20
        labels.append("720P")

    gb = max(0.0, file_size / float(1024 ** 3))
    score += min(40, int(gb * 4))
    return score, " · ".join(labels)


class QualityVersionManager:
    def __init__(self, db: DatabaseManager, assets_dir: Path) -> None:
        self.db = db
        self.assets_dir = Path(assets_dir)

    def _resolve_same_volume_recycle_dir(self, orig_path: Path, library_root: str = "") -> Path:
        """Choose `<library_root>/.avera_recycle` if same volume as `orig_path`, else `<orig_path.parent>/.avera_recycle`."""
        if library_root:
            lib_p = Path(library_root)
            if lib_p.is_dir() and orig_path.parent.exists() and _same_device(lib_p, orig_path.parent):
                return lib_p / RECYCLE_DIR_NAME
        return orig_path.parent / RECYCLE_DIR_NAME

    def scan_redundant_versions(self) -> dict[str, Any]:
        """Find multi-version items (excluding multi-disc CD1/CD2 pairs!) and compute reclaimable space."""
        groups: list[dict[str, Any]] = []
        total_reclaimable = 0

        with self.db.catalog_db() as conn:
            multi_items = conn.execute(
                "SELECT ci.id, ci.canonical_key, ci.title, ci.content_type, COUNT(cs.id) AS src_n "
                "FROM catalog_items ci JOIN catalog_sources cs ON cs.item_id = ci.id "
                "WHERE cs.is_online = 1 AND COALESCE(LOWER(ci.content_type), '') NOT IN ('clip', 'anime', 'cn_selfie') "
                "GROUP BY ci.id HAVING COUNT(cs.id) >= 2 ORDER BY ci.id DESC"
            ).fetchall()

            for item in multi_items:
                srcs = [
                    dict(s)
                    for s in conn.execute(
                        "SELECT * FROM catalog_sources WHERE item_id = ? AND is_online = 1 ORDER BY id ASC",
                        (item["id"],),
                    ).fetchall()
                ]
                # Separate multi-disc pairs (CD1 + CD2 of the same release are NOT duplicates!)
                distinct_discs = {s["disc_part"] for s in srcs if s["disc_part"]}
                if len(distinct_discs) == len(srcs) and len(distinct_discs) > 1:
                    continue

                ranked = []
                for s in srcs:
                    vtags = json.loads(s["version_tags_json"] or "[]")
                    qscore, qlabel = quality_score_of(vtags, int(s["file_size"] or 0), bool(s["has_external_sub"]))
                    ranked.append({
                        "source_id": int(s["id"]),
                        "library_key": s["library_key"],
                        "file_path": s["file_path"],
                        "file_size": int(s["file_size"] or 0),
                        "disc_part": s["disc_part"],
                        "marks": compute_marks(vtags, has_external_sub=bool(s["has_external_sub"])),
                        "quality_score": qscore,
                        "quality_label": qlabel,
                        "is_strm": bool(s["is_strm"]),
                    })
                ranked.sort(key=lambda x: (-x["quality_score"], -x["file_size"]))
                best = ranked[0]
                redundant = [
                    r for r in ranked[1:]
                    if r["quality_score"] < best["quality_score"] or (r["disc_part"] == best["disc_part"])
                ]
                if not redundant:
                    continue
                reclaim_bytes = sum(r["file_size"] for r in redundant)
                total_reclaimable += reclaim_bytes
                groups.append({
                    "canonical_key": item["canonical_key"],
                    "title": item["title"],
                    "keep_best": best,
                    "redundant": redundant,
                    "reclaimable_bytes": reclaim_bytes,
                })

        return {
            "ok": True,
            "duplicate_groups": len(groups),
            "reclaimable_bytes": total_reclaimable,
            "reclaimable_gb": round(total_reclaimable / float(1024 ** 3), 2),
            "groups": groups,
            "export_url": "/api/v1/quality/redundant/export",
        }

    def export_redundant_text(self) -> str:
        """Render a clean human-readable deletion checklist for :ro volumes / NAS manual cleanup."""
        scan = self.scan_redundant_versions()
        lines = [
            f"# AVera 智能洗版待清理清单（生成时间：{utc_now_iso()}）",
            f"# 共发现 {scan['duplicate_groups']} 组冗余旧版，预计可释放 {scan['reclaimable_gb']} GB",
            "# 说明：以下路径均为已有更高画质/破解/中字版本覆盖的冗余旧版，确认后可在 NAS/宿主机安全清理。",
            "",
        ]
        for g in scan["groups"]:
            best = g["keep_best"]
            lines.append(f"## {g['canonical_key']} {g['title']}")
            lines.append(f"# 保留最佳：{best['quality_label']} -> {best['file_path']}")
            for r in g["redundant"]:
                mb = round((r["file_size"] or 0) / (1024 * 1024), 1)
                lines.append(f"{r['file_path']}  # [{r['quality_label']} · {mb} MB]")
            lines.append("")
        if not scan["groups"]:
            lines.append("# 当前片库非常整洁，暂无待清理的冗余旧版。")
        return "\n".join(lines) + "\n"

    def move_to_recycle_bin(self, source_id: int, *, confirmed: bool = False, reason: str = "quality_upgrade") -> dict[str, Any]:
        """Require explicit confirmation; atomically move redundant file into same-volume `.avera_recycle/`.

        NEVER copies huge media files across disks onto SSD `/data/assets`.
        Gracefully catches EROFS / EACCES on `:ro` read-only mounts and returns actionable guidance.
        """
        if not confirmed:
            raise ValueError("删除或清理旧版本必须显式二次确认（confirmed=true）。")

        with self.db.catalog_db() as conn:
            src = conn.execute(
                "SELECT cs.*, ci.canonical_key FROM catalog_sources cs "
                "JOIN catalog_items ci ON ci.id = cs.item_id WHERE cs.id = ?",
                (source_id,),
            ).fetchone()
            if not src:
                raise FileNotFoundError(f"片源 #{source_id} 不存在")

            lib_row = conn.execute(
                "SELECT root_path, read_only, writeback_enabled FROM libraries WHERE library_key = ?",
                (src["library_key"],),
            ).fetchone()
            lib_root = str(lib_row["root_path"] or "") if lib_row else ""

            orig_path = Path(src["file_path"])
            pr = probe_path(orig_path)
            if pr.state == PathState.MOUNT_UNAVAILABLE:
                return {
                    "ok": False,
                    "read_only_blocked": False,
                    "mount_unavailable": True,
                    "error_code": "MOUNT_UNAVAILABLE",
                    "canonical_key": src["canonical_key"],
                    "original_path": str(orig_path),
                    "reason_human": f"存储挂载通道暂不可用，已保护原文件与库存状态不动：{pr.detail}",
                    "impact_scope": "原文件与数据库均未被改动。",
                    "action_hint": "请先确认网盘/SMB 挂载恢复后再执行洗版清理。",
                    "export_url": "/api/v1/quality/redundant/export",
                }

            stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            moved_bytes = int(src["file_size"] or 0)
            recycled_path = Path("")
            atomic_same_volume = False

            if pr.state == PathState.PRESENT_FILE:
                moved_bytes = orig_path.stat().st_size
                target_recycle_dir = self._resolve_same_volume_recycle_dir(orig_path, lib_root)
                recycled_path = target_recycle_dir / f"{stamp}_{source_id}_{orig_path.name}"
                try:
                    target_recycle_dir.mkdir(parents=True, exist_ok=True)
                    os.replace(str(orig_path), str(recycled_path))
                    atomic_same_volume = True
                except OSError as exc:
                    if _is_read_only_oserror(exc):
                        return {
                            "ok": False,
                            "read_only_blocked": True,
                            "error_code": "MEDIA_VOLUME_READ_ONLY",
                            "canonical_key": src["canonical_key"],
                            "original_path": str(orig_path),
                            "reason_human": "当前媒体库所在磁盘为只读挂载（保护原盘安全），AVera 无法直接移动旧版文件。",
                            "impact_scope": "原文件未被改动，也未从片库中移除。",
                            "action_hint": "请点击「导出待删清单」在 NAS 文件管理器或宿主机手动清理；或按需为该目录解除只读后再执行同卷原子回收。",
                            "export_url": "/api/v1/quality/redundant/export",
                        }
                    if exc.errno == getattr(errno, "EXDEV", 18):
                        return {
                            "ok": False,
                            "read_only_blocked": False,
                            "error_code": "CROSS_VOLUME_BLOCKED",
                            "canonical_key": src["canonical_key"],
                            "original_path": str(orig_path),
                            "reason_human": "检测到回收站与视频文件不在同一块磁盘/卷，已拦截跨盘搬运以免拖慢或撑爆系统盘。",
                            "impact_scope": "原文件未被改动。",
                            "action_hint": "请使用「导出待删清单」在原盘本地清理，或确保库根目录与文件位于同一挂载卷。",
                            "export_url": "/api/v1/quality/redundant/export",
                        }
                    raise

            now = utc_now_iso()
            cur = conn.execute(
                "INSERT INTO recycle_bin_records(canonical_key, original_path, recycled_path, file_size, version_tags_json, reason, deleted_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    src["canonical_key"],
                    str(orig_path),
                    str(recycled_path),
                    moved_bytes,
                    src["version_tags_json"],
                    reason,
                    now,
                ),
            )
            rec_id = int(cur.lastrowid)
            conn.execute("UPDATE catalog_sources SET is_online = 0, updated_at = ? WHERE id = ?", (now, source_id))

        return {
            "ok": True,
            "recycle_id": rec_id,
            "canonical_key": src["canonical_key"],
            "original_path": str(orig_path),
            "recycled_path": str(recycled_path),
            "atomic_same_volume": atomic_same_volume,
            "freed_bytes": moved_bytes,
            "recoverable": True,
        }

    def list_recycle_bin(self) -> list[dict[str, Any]]:
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT * FROM recycle_bin_records ORDER BY id DESC LIMIT 100"
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["version_tags"] = json.loads(d.pop("version_tags_json", "[]") or "[]")
            out.append(d)
        return out

    def restore_from_recycle_bin(self, recycle_id: int) -> dict[str, Any]:
        with self.db.catalog_db() as conn:
            rec = conn.execute("SELECT * FROM recycle_bin_records WHERE id = ?", (recycle_id,)).fetchone()
            if not rec:
                raise FileNotFoundError(f"回收站记录 #{recycle_id} 不存在")
            if rec["restored_at"]:
                return {"ok": True, "already_restored": True, "recycle_id": recycle_id}

            orig_p = Path(rec["original_path"])
            rec_p = Path(rec["recycled_path"]) if rec["recycled_path"] else None
            if rec_p and rec_p.is_file():
                try:
                    orig_p.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        os.replace(str(rec_p), str(orig_p))
                    except OSError as exc:
                        if exc.errno == getattr(errno, "EXDEV", 18):
                            shutil.move(str(rec_p), str(orig_p))
                        else:
                            raise
                except OSError as exc:
                    if _is_read_only_oserror(exc):
                        return {
                            "ok": False,
                            "read_only_blocked": True,
                            "error_code": "MEDIA_VOLUME_READ_ONLY",
                            "recycle_id": recycle_id,
                            "reason_human": "目标媒体库当前为只读挂载，暂无法自动还原该文件，请解除只读或在宿主机从 .avera_recycle 移回原路径。",
                        }
                    raise

            now = utc_now_iso()
            conn.execute("UPDATE recycle_bin_records SET restored_at = ? WHERE id = ?", (now, recycle_id))
            conn.execute(
                "UPDATE catalog_sources SET is_online = 1, updated_at = ? WHERE file_path = ?",
                (now, rec["original_path"]),
            )
        return {"ok": True, "recycle_id": recycle_id, "restored_to": rec["original_path"]}
