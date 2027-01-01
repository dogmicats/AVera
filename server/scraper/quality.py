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
import re
from pathlib import Path
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.providers.base import compute_marks
from server.scraper.organize_guard import exclusive, safe
from server.scraper.recycle_state import offline_id, signature, verify_stored
from server.providers.fs_probe import PathState, is_mount_read_only, probe_path

RECYCLE_DIR_NAME = ".avera_recycle"
_PART_SCENE_RE = re.compile(
    r"(?:(?<![a-z0-9])(?:cd|disc|disk|part|pt|scene|sc|ep|episode|vol|ch|chapter|act)[\s._\-]*0*(\d{1,3})(?![0-9]))"
    r"|(?:(?<![a-z0-9])s0*(\d{1,2})e0*(\d{1,3})(?![0-9]))"
    r"|(?:第\s*0*(\d{1,3})\s*[集话話部章篇回卷])"
    r"|(上[集部篇]|下[集部篇]|中[集部篇]|前篇|后篇|後篇)",
    re.I,
)
_NOISE_TAIL_RE = re.compile(
    r"(?:[\s._\-]+(?:4k|8k|2160p|1440p|1080p|720p|480p|360p|fhd|hd|sd|uhd|hdr|60fps|30fps|h264|h265|hevc|x264|x265|avc|mp4|mkv|uncensored|uncen|leaked|cracked|restored|wm|ch|chs|cht|sub|subbed|uc|u|c|ltx))+$",
    re.I,
)
_TRAILING_BARE_NUM_RE = re.compile(r"^(.*?\d.*?)(?:[-_.\s]+)0*(\d{1,2})$")
_TRAILING_PAREN_NUM_RE = re.compile(r"^(.*?\d.*?)\s*[\(\[（【]\s*0*(\d{1,2})\s*[\)\]）】]$")
_TRAILING_LETTER_PART_RE = re.compile(r"^(.*?\d.*?)[-_]([ABDEFabdef])$")


def _extract_trailing_part_candidate(file_path: str) -> tuple[str, str, str]:
    """Extract `(normalized_base, token, style)` for bare trailing part indices like `FC2PPV-3292343-1.mp4` or `SSIS-123-A.mp4`.

    `style` is `'dash_num'`, `'paren_num'`, `'letter'`, or `''` (no trailing part).
    Strictly ignores standard JAV numbers (e.g. `MIGD-486` where base has no digits and 486 > 20),
    resolutions (`-1080p`), and subtitle/uncensored markers (`-C`, `-U`, `-UC`).
    """
    stem = Path(str(file_path or "").replace("\\", "/")).stem.strip()
    if not stem:
        return "", "", ""
    cleaned = _NOISE_TAIL_RE.sub("", stem).strip() or stem

    m = _TRAILING_BARE_NUM_RE.match(cleaned)
    if m:
        base, num_s = m.group(1).strip(" -_."), int(m.group(2))
        if 1 <= num_s <= 20 and len(base) >= 4:
            return base.lower(), f"num:{num_s}", "dash_num"

    m = _TRAILING_PAREN_NUM_RE.match(cleaned)
    if m:
        base, num_s = m.group(1).strip(" -_."), int(m.group(2))
        if 1 <= num_s <= 20 and len(base) >= 4:
            return base.lower(), f"num:{num_s}", "paren_num"

    m = _TRAILING_LETTER_PART_RE.match(cleaned)
    if m:
        base, letter = m.group(1).strip(" -_."), m.group(2).upper()
        if len(base) >= 4:
            return base.lower(), f"let:{letter}", "letter"

    return cleaned.lower(), "", ""


def _assign_sibling_trailing_parts(sources: list[dict[str, Any]]) -> None:
    """Detect sibling multi-part splits like `FC2PPV-3292343-1/-2/-3.mp4` without misclassifying Windows `foo (1).mp4` duplicates."""
    untagged = [s for s in sources if not s.get("_part_key")]
    if len(untagged) < 2:
        return
    by_base: dict[str, list[tuple[dict[str, Any], str, str]]] = {}
    for s in untagged:
        base, tok, style = _extract_trailing_part_candidate(str(s.get("file_path") or ""))
        if base:
            by_base.setdefault(base, []).append((s, tok, style))

    for _base, entries in by_base.items():
        if len(entries) < 2:
            continue
        non_empty_tokens = {tok for _, tok, _ in entries if tok}
        if not non_empty_tokens:
            continue
        styles = {style for _, _, style in entries if style}
        # Guard against Windows/NAS duplicate download naming: `foo.mp4` + `foo (1).mp4` (only paren_num 1 + bare)
        if styles == {"paren_num"} and non_empty_tokens == {"num:1"}:
            continue
        # Require either >= 2 distinct trailing tokens (e.g. -1, -2, -3 or -A, -B)
        # OR bare base + dash_num >= 2 (e.g. `ABC-123.mp4` + `ABC-123-2.mp4`)
        has_multi_distinct = len(non_empty_tokens) >= 2
        has_bare_plus_part2 = (
            any(tok == "" for _, tok, _ in entries)
            and any(style == "dash_num" and tok != "num:1" for _, tok, style in entries)
        )
        if not (has_multi_distinct or has_bare_plus_part2):
            continue
        for s, tok, _style in entries:
            s["_part_key"] = f"trail:{tok or 'num:1'}"


def _extract_part_or_scene_key(file_path: str, disc_part: str = "") -> str:
    """Return a canonical part/scene/episode token (e.g. 'scene:3', 'cd:1') so distinct episodes NEVER wash each other."""
    dp = (disc_part or "").strip().lower()
    if dp:
        return f"disc:{dp}"
    stem = Path(str(file_path or "").replace("\\", "/")).stem
    m = _PART_SCENE_RE.search(stem)
    if not m:
        return ""
    if m.group(1):
        prefix = re.match(r"^[a-z]+", m.group(0), re.I)
        kind = (prefix.group(0).lower() if prefix else "part")
        if kind in ("sc", "scene"):
            kind = "scene"
        elif kind in ("ep", "episode"):
            kind = "ep"
        elif kind in ("cd", "disc", "disk", "pt", "part"):
            kind = "part"
        return f"{kind}:{int(m.group(1))}"
    if m.group(2) and m.group(3):
        return f"ep:s{int(m.group(2))}e{int(m.group(3))}"
    if m.group(4):
        return f"ep:{int(m.group(4))}"
    if m.group(5):
        return f"part:{m.group(5)}"
    return ""


def _looks_like_real_local_path(raw: str) -> bool:
    p = (raw or "").strip()
    if not p:
        return False
    return p.startswith("/") or p.startswith("\\\\") or bool(re.match(r"^[A-Za-z]:[\\/]", p))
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
    def __init__(self, db: DatabaseManager, assets_dir: Path, *, plugin_manager: Any = None) -> None:
        self.db = db
        self.assets_dir = Path(assets_dir)
        self.plugin_manager = plugin_manager

    def _resolve_same_volume_recycle_dir(self, orig_path: Path, library_root: str = "") -> Path:
        """Choose `<library_root>/.avera_recycle` if same volume as `orig_path`, else `<orig_path.parent>/.avera_recycle`."""
        if library_root:
            lib_p = Path(library_root)
            if lib_p.is_dir() and orig_path.parent.exists() and _same_device(lib_p, orig_path.parent):
                return lib_p / RECYCLE_DIR_NAME
        return orig_path.parent / RECYCLE_DIR_NAME

    def scan_redundant_versions(self, *, include_plugin_protected: bool = False) -> dict[str, Any]:
        """Find genuinely redundant multi-version items (strictly excluding multi-disc/scene/episode parts & phantom 0B sources)."""
        groups: list[dict[str, Any]] = []
        cloud_keys, cloud_roots = get_cloud_mount_scope(self.db)

        with self.db.catalog_db() as conn:
            lib_meta: dict[str, dict[str, Any]] = {}
            for r in conn.execute("SELECT library_key, name, provider, read_only, config_json FROM libraries").fetchall():
                lk = str(r["library_key"])
                cfg = json.loads(r["config_json"] or "{}")
                prov = str(r["provider"] or "local")
                lib_meta[lk] = {
                    "name": str(r["name"] or lk),
                    "provider": prov,
                    "read_only": bool(r["read_only"]),
                    "is_cloud_mount": bool(cfg.get("is_cloud_mount", prov == "strm")),
                }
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
                verified_srcs: list[dict[str, Any]] = []
                for s in srcs:
                    lk = str(s["library_key"] or "")
                    fp = str(s["file_path"] or "")
                    lm = lib_meta.get(lk)
                    prov = str(s["provider"] or (lm["provider"] if lm else "local"))
                    if lib_meta and lk not in lib_meta:
                        continue
                    fsize = int(s["file_size"] or 0)
                    is_cloud = (
                        (lk in cloud_keys)
                        or is_path_on_cloud_mount(fp, cloud_roots)
                        or bool(lm and lm["is_cloud_mount"])
                        or bool(s["is_strm"])
                    )
                    if prov == "local" and not bool(s["is_strm"]):
                        if not _looks_like_real_local_path(fp):
                            continue
                        if fsize <= 0 and not is_cloud:
                            p = Path(fp)
                            try:
                                if p.is_file():
                                    fsize = int(p.stat().st_size)
                                    if fsize > 0:
                                        conn.execute("UPDATE catalog_sources SET file_size = ? WHERE id = ?", (fsize, int(s["id"])))
                            except OSError:
                                pass
                        if fsize <= 0 and not is_cloud:
                            continue
                    s["file_size"] = fsize
                    s["_is_cloud"] = is_cloud
                    s["_read_only"] = bool(lm and lm["read_only"])
                    s["_mount_ro"] = is_mount_read_only(fp) if prov in ("local", "strm") else False
                    s["_library_name"] = lm["name"] if lm else lk
                    s["_can_recycle_direct"] = (
                        prov == "local"
                        and not bool(s["is_strm"])
                        and not is_cloud
                        and not s["_read_only"]
                        and not s["_mount_ro"]
                    )
                    s["_part_key"] = _extract_part_or_scene_key(fp, str(s.get("disc_part") or ""))
                    verified_srcs.append(s)

                if len(verified_srcs) < 2:
                    continue

                # Also detect sibling bare trailing multi-part files (e.g. FC2PPV-3292343-1/-2/-3.mp4)
                _assign_sibling_trailing_parts(verified_srcs)

                # Group by part/scene/episode key so Scene 1..5, CD1..CD2, or -1/-2/-3 NEVER wash each other!
                by_part: dict[str, list[dict[str, Any]]] = {}
                for s in verified_srcs:
                    by_part.setdefault(s["_part_key"], []).append(s)

                # If item has multiple distinct parts/scenes and no single part has >= 2 copies, skip completely.
                best_overall: dict[str, Any] | None = None
                redundant_all: list[dict[str, Any]] = []
                for _pk, bucket in by_part.items():
                    if len(bucket) < 2:
                        continue
                    ranked = []
                    for s in bucket:
                        vtags = json.loads(s["version_tags_json"] or "[]")
                        qscore, qlabel = quality_score_of(vtags, int(s["file_size"] or 0), bool(s["has_external_sub"]))
                        ranked.append({
                            "source_id": int(s["id"]),
                            "library_key": s["library_key"],
                            "library_name": s["_library_name"],
                            "file_path": s["file_path"],
                            "file_size": int(s["file_size"] or 0),
                            "disc_part": s["disc_part"],
                            "marks": compute_marks(vtags, has_external_sub=bool(s["has_external_sub"])),
                            "quality_score": qscore,
                            "quality_label": qlabel,
                            "is_strm": bool(s["is_strm"]),
                            "is_cloud_mount": bool(s["_is_cloud"]),
                            "read_only": bool(s["_read_only"]),
                            "mount_read_only": bool(s["_mount_ro"]),
                            "can_recycle_direct": bool(s["_can_recycle_direct"]),
                        })
                    ranked.sort(key=lambda x: (-x["quality_score"], -x["file_size"]))
                    best = ranked[0]
                    # Safety guard: never wash real files against a 0-byte unknown source.
                    if best["file_size"] <= 0 and not best["is_strm"]:
                        continue
                    bucket_red = [
                        r for r in ranked[1:]
                        if (r["quality_score"] < best["quality_score"] or r["file_size"] <= best["file_size"])
                    ]
                    if bucket_red:
                        if best_overall is None or best["quality_score"] > best_overall["quality_score"]:
                            best_overall = best
                        redundant_all.extend(bucket_red)

                if not redundant_all or best_overall is None:
                    continue
                reclaim_bytes = sum(r["file_size"] for r in redundant_all)
                best_lbl = str(best_overall.get("quality_label") or "")
                same_tier_all = all(str(r.get("quality_label") or "") == best_lbl for r in redundant_all)
                wash_reason = "duplicate_same_tier" if same_tier_all else "quality_upgrade"
                red_libs = sorted({str(r.get("library_name") or r.get("library_key") or "") for r in redundant_all if (r.get("library_name") or r.get("library_key"))})
                best_is_cloud = bool(best_overall.get("is_cloud_mount"))
                is_cross_storage = any(bool(r.get("is_cloud_mount")) != best_is_cloud for r in redundant_all)
                groups.append({
                    "canonical_key": item["canonical_key"],
                    "title": item["title"],
                    "keep_best": best_overall,
                    "redundant": redundant_all,
                    "reclaimable_bytes": reclaim_bytes,
                    "wash_reason": wash_reason,
                    "same_library": all(r.get("library_key") == best_overall.get("library_key") for r in redundant_all),
                    "is_cross_storage_backup": is_cross_storage,
                    "can_recycle_direct": any(bool(r.get("can_recycle_direct")) for r in redundant_all),
                    "has_readonly_or_cloud": any(
                        bool(r.get("is_cloud_mount") or r.get("read_only") or r.get("mount_read_only"))
                        for r in redundant_all
                    ),
                    "library_names": red_libs,
                })

        protected_groups: list[dict[str, Any]] = []
        if self.plugin_manager is not None and hasattr(self.plugin_manager, "apply_wash_filters"):
            active_groups, protected_groups = self.plugin_manager.apply_wash_filters(groups)
            if include_plugin_protected:
                groups = active_groups + protected_groups
            else:
                groups = active_groups

        total_reclaimable = sum(int(g.get("reclaimable_bytes") or 0) for g in groups)
        summary = {
            "duplicate_same_tier_groups": sum(1 for g in groups if g["wash_reason"] == "duplicate_same_tier"),
            "quality_upgrade_groups": sum(1 for g in groups if g["wash_reason"] == "quality_upgrade"),
            "local_writable_groups": sum(1 for g in groups if g["can_recycle_direct"]),
            "cloud_or_readonly_groups": sum(1 for g in groups if g["has_readonly_or_cloud"]),
            "cross_storage_backup_groups": sum(1 for g in groups if g.get("is_cross_storage_backup")),
            "plugin_protected_groups": len(protected_groups),
        }
        return {
            "ok": True,
            "duplicate_groups": len(groups),
            "reclaimable_bytes": total_reclaimable,
            "reclaimable_gb": round(total_reclaimable / float(1024 ** 3), 2),
            "plugin_protected_count": len(protected_groups),
            "summary": summary,
            "groups": groups,
            "export_url": "/api/v1/quality/redundant/export",
        }

    def export_redundant_text(
        self,
        *,
        source_ids: set[int] | None = None,
        library_key: str = "",
        wash_reason: str = "",
    ) -> str:
        """Render a clean human-readable deletion checklist for :ro volumes / NAS manual cleanup."""
        scan = self.scan_redundant_versions()
        lk_f = (library_key or "").strip()
        wr_f = (wash_reason or "").strip()
        filtered_groups: list[dict[str, Any]] = []
        total_bytes = 0
        for g in scan["groups"]:
            if wr_f and g.get("wash_reason") != wr_f:
                continue
            reds = [
                r for r in g["redundant"]
                if (source_ids is None or int(r["source_id"]) in source_ids)
                and (not lk_f or str(r.get("library_key") or "") == lk_f)
            ]
            if not reds:
                continue
            total_bytes += sum(int(r.get("file_size") or 0) for r in reds)
            filtered_groups.append({**g, "redundant": reds})

        total_gb = round(total_bytes / float(1024 ** 3), 2)
        lines = [
            f"# AVera 智能洗版待清理清单（生成时间：{utc_now_iso()}）",
            f"# 共筛选出 {len(filtered_groups)} 组冗余旧版，预计可释放 {total_gb} GB",
            "# 说明：以下路径均为已有更高画质/破解/中字或同级更优副本覆盖的冗余文件，确认后可在 NAS/宿主机安全清理。",
            "",
        ]
        for g in filtered_groups:
            best = g["keep_best"]
            lines.append(f"## {g['canonical_key']} {g['title']}")
            lines.append(f"# 保留最佳：{best['quality_label']} -> {best['file_path']}")
            for r in g["redundant"]:
                mb = round((r["file_size"] or 0) / (1024 * 1024), 1)
                lines.append(f"{r['file_path']}  # [{r['quality_label']} · {mb} MB]")
            lines.append("")
        if not filtered_groups:
            lines.append("# 当前筛选条件下暂无待清理的冗余旧版。")
        return "\n".join(lines) + "\n"

    def move_batch_to_recycle_bin(
        self,
        source_ids: list[int],
        *,
        confirmed: bool = False,
        reason: str = "quality_upgrade",
    ) -> dict[str, Any]:
        """Batch-move selected redundant sources into same-volume `.avera_recycle/` safely."""
        if not confirmed:
            raise ValueError("批量移入回收站必须显式二次确认（confirmed=true）。")
        unique_ids: list[int] = []
        seen: set[int] = set()
        for raw_id in source_ids[:500]:
            sid = int(raw_id)
            if sid > 0 and sid not in seen:
                seen.add(sid)
                unique_ids.append(sid)

        recycled_count = 0
        read_only_count = 0
        mount_unavailable_count = 0
        error_count = 0
        freed_bytes = 0
        sample_errors: list[str] = []

        for sid in unique_ids:
            try:
                res = self.move_to_recycle_bin(sid, confirmed=True, reason=reason)
                if res.get("ok"):
                    recycled_count += 1
                    freed_bytes += int(res.get("freed_bytes") or 0)
                elif res.get("read_only_blocked"):
                    read_only_count += 1
                elif res.get("mount_unavailable"):
                    mount_unavailable_count += 1
                else:
                    error_count += 1
                    if len(sample_errors) < 5:
                        sample_errors.append(str(res.get("reason_human") or res.get("error_code") or "failed"))
            except Exception as exc:
                error_count += 1
                if len(sample_errors) < 5:
                    sample_errors.append(str(exc))

        return {
            "ok": recycled_count > 0 or (read_only_count == 0 and error_count == 0 and mount_unavailable_count == 0),
            "requested": len(unique_ids),
            "recycled_count": recycled_count,
            "read_only_count": read_only_count,
            "mount_unavailable_count": mount_unavailable_count,
            "error_count": error_count,
            "freed_bytes": freed_bytes,
            "freed_gb": round(freed_bytes / float(1024 ** 3), 2),
            "sample_errors": sample_errors,
            "export_url": "/api/v1/quality/redundant/export",
        }

    def _recycle_root(self, conn, original, source_key=""):
        """Wash has its own explicit confirmation, distinct from auto-organize."""
        key = self._match_library_key(conn, str(original))
        if not key:
            # Old standalone catalogs may contain local source rows only. In that
            # case the original parent is the only permitted same-volume target.
            if conn.execute("SELECT 1 FROM libraries LIMIT 1").fetchone() or not conn.execute(
                    "SELECT 1 FROM catalog_sources WHERE provider='local' AND is_strm=0 "
                    "AND replace(file_path,char(92),'/')=?", (original.as_posix(),)).fetchone():
                raise ValueError("原目录不在已登记的片库中，请先核对目录。")
            root = original.parent
        else:
            row = conn.execute("SELECT root_path,provider,read_only FROM libraries WHERE library_key=?", (key,)).fetchone()
            if (source_key and source_key != key) or row["provider"] != "local":
                raise ValueError("片源所属目录已经变化，请核对片库。")
            if row["read_only"]:
                raise PermissionError("此目录已开启只读保护。")
            root = Path(row["root_path"])
        cloud_keys, cloud_roots = get_cloud_mount_scope(self.db)
        if key in cloud_keys or is_path_on_cloud_mount(original, cloud_roots):
            raise ValueError("网盘挂载不能直接清理，请导出清单核对。")
        if is_mount_read_only(original):
            raise PermissionError("目录当前只读。")
        safe(root, original)
        if probe_path(root).state != PathState.PRESENT_DIR:
            raise ValueError("原目录暂不可用，请检查挂载。")
        return root, key

    def move_to_recycle_bin(self, source_id: int, *, confirmed: bool = False, reason: str = "quality_upgrade") -> dict[str, Any]:
        """Require explicit confirmation; atomically move redundant file into same-volume `.avera_recycle/`.

        NEVER copies huge media files across disks onto SSD `/data/assets`.
        Gracefully catches EROFS / EACCES on `:ro` read-only mounts and returns actionable guidance.
        """
        if not confirmed:
            raise ValueError("删除或清理旧版本必须显式二次确认（confirmed=true）。")

        with exclusive(self.db), self.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            src = conn.execute(
                "SELECT cs.*, ci.canonical_key FROM catalog_sources cs "
                "JOIN catalog_items ci ON ci.id = cs.item_id WHERE cs.id = ?",
                (source_id,),
            ).fetchone()
            if not src:
                raise FileNotFoundError(f"片源 #{source_id} 不存在")
            if not src["is_online"] or src["provider"] != "local" or src["is_strm"]:
                raise ValueError("片源已离线、已回收或不是本地影片。请刷新后核对。")

            lib_row = conn.execute(
                "SELECT root_path, read_only, writeback_enabled FROM libraries WHERE library_key = ?",
                (src["library_key"],),
            ).fetchone()
            lib_root = str(lib_row["root_path"] or "") if lib_row else ""
            orig_path = Path(src["file_path"])
            if lib_row and bool(lib_row["read_only"]):
                return {
                    "ok": False,
                    "read_only_blocked": True,
                    "error_code": "LIBRARY_READ_ONLY_GUARD",
                    "canonical_key": src["canonical_key"],
                    "original_path": str(orig_path),
                    "reason_human": "该文件夹在 AVera 内开启了「只读保护」，未改动原文件。如需直接移入回收站，请先在片库配置里取消勾选该文件夹的「只读保护」。",
                    "impact_scope": "原文件未被改动，也未从片库中移除。",
                    "action_hint": "取消该文件夹「只读保护」后重试，或点击「导出待删清单」手动清理。",
                    "export_url": "/api/v1/quality/redundant/export",
                }
            clouds, cloud_roots = get_cloud_mount_scope(self.db)
            if src["library_key"] in clouds or is_path_on_cloud_mount(orig_path, cloud_roots):
                raise ValueError("网盘挂载不能直接清理，请导出清单核对。")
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

            if pr.state != PathState.PRESENT_FILE:
                raise ValueError("原文件已不在此位置，未移入回收站，请刷新后核对。")
            stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            moved_bytes = int(src["file_size"] or 0)
            recycled_path = Path("")
            atomic_same_volume = False

            if pr.state == PathState.PRESENT_FILE:
                try:
                    root, key = self._recycle_root(conn, orig_path, src["library_key"])
                    moved_bytes = orig_path.stat().st_size
                    mark = signature(orig_path, src["canonical_key"], source_id, orig_path, key)
                    target_recycle_dir = self._resolve_same_volume_recycle_dir(orig_path, lib_root)
                    recycled_path = safe(root, target_recycle_dir / f"{stamp}-{mark}_{source_id}_{orig_path.name}")
                    target_recycle_dir.mkdir(parents=True, exist_ok=True)
                    if os.path.lexists(safe(root, recycled_path)):
                        raise ValueError("回收站已有同名文件，请先检查回收记录。")
                    if signature(safe(root, orig_path), src["canonical_key"], source_id, orig_path, key) != mark:
                        raise ValueError("原文件已更换，请重新核对。")
                    os.replace(str(orig_path), str(recycled_path))
                    atomic_same_volume = True
                except OSError as exc:
                    if _is_read_only_oserror(exc):
                        return {
                            "ok": False,
                            "read_only_blocked": True,
                            "mount_read_only": True,
                            "error_code": "MEDIA_VOLUME_READ_ONLY",
                            "canonical_key": src["canonical_key"],
                            "original_path": str(orig_path),
                            "reason_human": "Docker 容器当前以只读方式 (:ro) 挂载了该磁盘，系统内核拦截了文件移动。",
                            "impact_scope": "原文件未被改动，也未从片库中移除。",
                            "action_hint": "如需在 AVera 内直接洗版，请先在 Docker 挂载配置里把该目录的 :ro 改为读写并重启容器；或点「导出待删清单」在 NAS 文件管理器清理。",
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

    def remove_item_source(
        self,
        item_id: int,
        source_id: int,
        *,
        mode: str = "record_only",
        confirmed: bool = False,
    ) -> dict[str, Any]:
        """Manually remove a single version/source of a work (record-only or recycle file)."""
        if not confirmed:
            raise ValueError("移除版本必须显式二次确认（confirmed=true）。")
        if mode not in ("record_only", "recycle_file"):
            raise ValueError("不支持的删除模式。")

        with self.db.catalog_db() as conn:
            src = conn.execute(
                "SELECT cs.*, ci.canonical_key FROM catalog_sources cs "
                "JOIN catalog_items ci ON ci.id = cs.item_id "
                "WHERE cs.id = ? AND cs.item_id = ?",
                (source_id, item_id),
            ).fetchone()
        if not src:
            raise FileNotFoundError(f"片源 #{source_id} 不存在或不属于该作品")

        ck = str(src["canonical_key"])
        file_path = str(src["file_path"] or "")

        res: dict[str, Any] = {}
        if mode == "recycle_file":
            res = self.move_to_recycle_bin(source_id, confirmed=True, reason="manual_version_delete")
            if not res.get("ok"):
                return {
                    **res,
                    "mode": "recycle_file",
                    "removed": False,
                    "source_id": source_id,
                    "item_id": item_id,
                }

        now = utc_now_iso()
        with self.db.catalog_db() as conn:
            conn.execute(
                "DELETE FROM catalog_sources WHERE id = ? AND item_id = ?",
                (source_id, item_id),
            )
            conn.execute(
                "UPDATE catalog_items SET updated_at = ? WHERE id = ?",
                (now, item_id),
            )
            remaining = int(
                conn.execute(
                    "SELECT COUNT(*) FROM catalog_sources WHERE item_id = ?",
                    (item_id,),
                ).fetchone()[0]
            )

        if getattr(self, "query_builder", None) is not None:
            self.query_builder.invalidate_catalog()
        with self.db.user_db() as conn:
            conn.execute(
                "DELETE FROM stream_choice WHERE canonical_key = ? AND file_key = ?",
                (ck, f"f{source_id}"),
            )

        if mode == "recycle_file":
            return {
                **res,
                "ok": True,
                "mode": "recycle_file",
                "removed": True,
                "source_id": source_id,
                "item_id": item_id,
                "remaining_sources": remaining,
            }
        return {
            "ok": True,
            "mode": "record_only",
            "removed": True,
            "source_id": source_id,
            "item_id": item_id,
            "canonical_key": ck,
            "original_path": file_path,
            "remaining_sources": remaining,
            "file_untouched": True,
        }

    def list_recycle_bin(self) -> list[dict[str, Any]]:
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT * FROM recycle_bin_records WHERE restored_at='' ORDER BY id DESC LIMIT 100"
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["version_tags"] = json.loads(d.pop("version_tags_json", "[]") or "[]")
            out.append(d)
        return out

    def restore_from_recycle_bin(self, recycle_id: int) -> dict[str, Any]:
        with exclusive(self.db), self.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rec = conn.execute("SELECT * FROM recycle_bin_records WHERE id = ?", (recycle_id,)).fetchone()
            if not rec:
                raise FileNotFoundError(f"回收站记录 #{recycle_id} 不存在")
            if rec["restored_at"]:
                return {"ok": True, "already_restored": True, "recycle_id": recycle_id}

            if rec["reason"] == "cloud_wash":
                raise ValueError("请在原片库的网盘高级权限中核对并恢复旧版。")
            orig_p = Path(rec["original_path"])
            sid = offline_id(conn, rec)
            try:
                root, key = self._recycle_root(conn, orig_p)
                rec_p = verify_stored(rec, root, key)
                if os.path.lexists(orig_p):
                    raise FileExistsError("原位置已有文件，已保留两个版本。")
                if sid is None and conn.execute(
                    "SELECT 1 FROM catalog_sources WHERE replace(file_path,char(92),'/')=?",
                    (orig_p.as_posix(),)).fetchone():
                    raise ValueError("原位置已关联其他片源，已保留回收文件。")
                orig_p.parent.mkdir(parents=True, exist_ok=True)
                safe(root, orig_p)
                verify_stored(rec, root, key)
                # Both operations fail closed on name collisions and EXDEV.
                if os.name == "nt":
                    os.rename(rec_p, orig_p)
                else:
                    os.link(rec_p, orig_p, follow_symlinks=False)
                    if not os.path.samefile(orig_p, rec_p):
                        raise ValueError("还原时文件发生变化，已保留回收文件。")
                    rec_p.unlink()
            except FileNotFoundError as exc:
                raise FileNotFoundError("找不到回收站中的原件，未恢复片源。") from exc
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
            cur_upd = conn.execute(
                "UPDATE catalog_sources SET is_online = 1, updated_at = ? WHERE id = ? AND is_online=0",
                (now, sid),
            )
            if cur_upd.rowcount == 0:
                item_row = conn.execute(
                    "SELECT id FROM catalog_items WHERE canonical_key = ?",
                    (rec["canonical_key"],),
                ).fetchone()
                if item_row:
                    lib_key = self._match_library_key(conn, str(rec["original_path"] or ""))
                    existing_src = conn.execute(
                        "SELECT id FROM catalog_sources WHERE item_id = ? AND file_path = ?",
                        (int(item_row["id"]), rec["original_path"]),
                    ).fetchone()
                    if not existing_src:
                        conn.execute(
                            "INSERT OR IGNORE INTO catalog_sources("
                            "item_id, provider, library_key, file_path, file_size, "
                            "version_tags_json, is_online, created_at, updated_at"
                            ") VALUES(?,?,?,?,?,?,?,?,?)",
                            (
                                int(item_row["id"]),
                                "local",
                                lib_key,
                                rec["original_path"],
                                int(rec["file_size"] or 0),
                                rec["version_tags_json"] or "[]",
                                1,
                                now,
                                now,
                            ),
                        )
        return {"ok": True, "recycle_id": recycle_id, "restored_to": rec["original_path"]}

    @staticmethod
    def _match_library_key(conn: Any, original_path: str) -> str:
        target = str(original_path or "").replace("\\", "/").rstrip("/")
        best_key = ""
        best_len = -1
        for lib in conn.execute("SELECT library_key, root_path FROM libraries").fetchall():
            root = str(lib["root_path"] or "").replace("\\", "/").rstrip("/")
            if not root:
                continue
            if target == root or target.startswith(root + "/"):
                if len(root) > best_len:
                    best_len = len(root)
                    best_key = str(lib["library_key"] or "")
        return best_key

    def purge_recycle_bin(self, recycle_id: int | None = None) -> dict[str, Any]:
        """Permanently delete file(s) already moved into `.avera_recycle` to genuinely free disk space."""
        freed_bytes = 0
        purged = 0
        read_only_errors = 0
        skipped = 0
        with exclusive(self.db), self.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if recycle_id is not None:
                rows = conn.execute(
                    "SELECT * FROM recycle_bin_records WHERE id = ? AND restored_at = ''",
                    (int(recycle_id),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM recycle_bin_records WHERE restored_at = '' ORDER BY id DESC LIMIT 100"
                ).fetchall()
            for rec in rows:
                if rec["reason"] == "cloud_wash":
                    skipped += 1
                    continue
                try:
                    original = Path(rec["original_path"])
                    root, key = self._recycle_root(conn, original)
                    rec_p = verify_stored(rec, root, key)
                    if probe_path(original).state == PathState.MOUNT_UNAVAILABLE:
                        raise ValueError("原目录暂不可用，已保留回收记录。")
                    st = rec_p.lstat()
                    verify_stored(rec, root, key).unlink()
                    if st.st_nlink == 1:
                        freed_bytes += st.st_size
                except (OSError, ValueError) as exc:
                    if isinstance(exc, OSError) and _is_read_only_oserror(exc):
                        read_only_errors += 1
                    skipped += 1
                    continue
                # A later scan may have linked a new file at this path. Only
                # retire the exact offline source represented by this receipt.
                sid = offline_id(conn, rec)
                if sid is not None and probe_path(Path(rec["original_path"])).state == PathState.MISSING:
                    conn.execute("DELETE FROM catalog_sources WHERE id=? AND is_online=0", (sid,))
                conn.execute("DELETE FROM recycle_bin_records WHERE id = ?", (int(rec["id"]),))
                purged += 1
        return {
            "ok": skipped == 0,
            "skipped": skipped,
            "purged": purged,
            "freed_bytes": freed_bytes,
            "freed_gb": round(freed_bytes / float(1024 ** 3), 2),
            "read_only_blocked": read_only_errors > 0,
        }
