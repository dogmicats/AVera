"""Lossless Legacy Amane Migration Engine (Step 1 Dry-Run -> Step 2 Full -> Step 3 Incremental).

Strictly READ-ONLY against all legacy files (amane.db, user.db, translations.db,
resources/, subtitles/, photos/, highlights/). Never writes a byte to the legacy directory.

Usage (CLI):
  python -m server.db.migrate_v3 --legacy-dir /upstream-data --dry-run
  python -m server.db.migrate_v3 --legacy-dir /upstream-data --apply --link-mode hardlink
  python -m server.db.migrate_v3 --legacy-dir /upstream-data --incremental
"""

from __future__ import annotations

import argparse
import datetime as dt
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
from itertools import groupby
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from urllib.parse import unquote
from pathlib import Path
from typing import Any, Callable

from server.domains.playback_history import merge_imported_progress

from server.config import AveraSettings, PathMapper
from server.db.canonical import normalize_number
from server.db.connection import DatabaseManager, utc_now_iso
from server.providers.base import canonical_source_path
from server.providers.legacy_amane import LegacyAmaneProvider, open_legacy_ro

LEGACY_USER_TABLES = [
    # 1. Core watch memory
    "favorites", "history", "play_progress", "watch_later", "user_ratings",
    "user_comments", "annotations", "collections", "collection_items",
    "stream_choice", "search_history", "search_alias", "search_miss", "name_variant",
    # 2. Stats & taste
    "stats_daily", "stats_hour", "stats_heat", "stats_meta", "tier_snapshot",
    # 3. Overrides & prefs
    "meta_override", "cover_override", "temp_cover", "facet_hidden", "facet_rating",
    "actor_favorites", "actor_gallery", "still_likes", "frame_picks",
    # 4. Subtitles
    "subtitle_choice", "subtitle_item", "subtitle_owned", "subtitle_version",
    # 5. AI assets
    "media_palettes", "media_plot_meta", "media_chapters", "plot_tags", "plot_tag_aliases",
    "media_plot_tags", "story_scripts", "story_scripts_v2", "llm_usage_log", "still_embeddings",
    "still_attrs", "visual_channels", "actor_photos", "radar_follows",
    "actor_source_ids", "radar_items",
    # 7. Legacy self private extensions
    "pending_pick", "ok_films", "ingest_queue", "ingest_triage",
    "facet_merge_group", "facet_merge_job", "facet_merge_nfo",
]

LEGACY_EXT_STAGING_TABLES = (
    ("ok_rating", "ok_films"),
    ("favorite_ingest", "ingest_queue"),
    ("favorite_ingest", "ingest_triage"),
    ("facet_merge", "facet_merge_group"),
    ("facet_merge", "facet_merge_job"),
    ("facet_merge", "facet_merge_nfo"),
)


MIGRATION_STATE_SETTING_KEY = "migration_job_state"


def _resolve_legacy_ck(keys: dict[int, str], mid: Any) -> tuple[str, bool]:
    try:
        legacy_id = int(mid)
    except (TypeError, ValueError):
        return f"LEGACY-RAW-{mid}", True
    ck = keys.get(legacy_id)
    return (ck, False) if ck else (f"LEGACY-ID-{legacy_id}", True)


class MigrationCancelledError(Exception):
    """Raised cleanly at safe checkpoints when a running migration is paused/cancelled."""


def _copy_or_link(src: Path, dst: Path, link_mode: str = "copy") -> tuple[str, int]:
    """Atomic, crash-safe, resumable file copy/hardlink.

    Returns `(action, size_bytes)` where action is `'skipped' | 'linked' | 'copied'`.
    Only skips when `dst` already exists AND matches `src` file size (never skips a truncated
    half-written file left over from an interrupted run).
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_size = src.stat().st_size
    if dst.exists():
        try:
            if dst.stat().st_size == src_size:
                return "skipped", 0
        except OSError:
            pass
    if link_mode == "hardlink":
        try:
            if dst.exists():
                dst.unlink()
            os.link(src, dst)
            return "linked", src_size
        except OSError:
            pass
    tmp = dst.with_name(f".{dst.name}.{threading.get_ident()}.avera.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        return "copied", src_size
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def _format_eta(seconds: float) -> str:
    if seconds <= 0:
        return ""
    sec = int(round(seconds))
    if sec < 60:
        return f"预计剩余 {sec} 秒"
    mins, rem = divmod(sec, 60)
    if mins < 60:
        return f"预计剩余 {mins} 分 {rem} 秒"
    hrs, mins = divmod(mins, 60)
    return f"预计剩余 {hrs} 小时 {mins} 分"


def _discover_legacy_paths(
    legacy_dir: Path,
    extra_user_db: Path | None = None,
    extra_trans_db: Path | None = None,
    legacy_user_dir: Path | None = None,
    legacy_resources_dir: Path | None = None,
) -> dict[str, Path | None]:
    def find_first(candidates: list[Path | None]) -> Path | None:
        for p in candidates:
            if p and p.exists():
                return p
        return None

    def find_first_nonempty_dir(candidates: list[Path | None]) -> Path | None:
        first_existing: Path | None = None
        for p in candidates:
            if p and p.is_dir():
                if first_existing is None:
                    first_existing = p
                try:
                    if any(p.iterdir()):
                        return p
                except OSError:
                    continue
        return first_existing

    # Allow user to pass either a folder or direct .db file cleanly
    amane_base = legacy_dir.parent if legacy_dir.is_file() else legacy_dir
    if legacy_user_dir is not None:
        user_base = legacy_user_dir.parent if legacy_user_dir.is_file() else legacy_user_dir
    elif extra_user_db is not None:
        user_base = extra_user_db.parent if extra_user_db.is_file() else extra_user_db
    else:
        user_base = amane_base

    amane_db = legacy_dir if (legacy_dir.is_file() and legacy_dir.suffix.lower() == ".db") else find_first([
        amane_base / "amane.db",
        amane_base / "data" / "amane.db",
    ])

    if extra_user_db and extra_user_db.is_file():
        user_db: Path | None = extra_user_db
    elif legacy_user_dir and legacy_user_dir.is_file() and legacy_user_dir.suffix.lower() == ".db":
        user_db = legacy_user_dir
    else:
        user_db = find_first([
            user_base / "user.db",
            user_base / "data" / "user.db",
            amane_base / "user.db",
            amane_base / "amane-user" / "data" / "user.db",
            amane_base / "amane-user" / "user.db",
            amane_base / "data" / "user.db",
        ])

    if extra_trans_db and extra_trans_db.is_file():
        trans_db: Path | None = extra_trans_db
    else:
        trans_db = find_first([
            user_base / "translations.db",
            amane_base / "translations.db",
            amane_base / "translate-backfill" / "data" / "translations.db",
            amane_base / "data" / "translations.db",
        ])

    return {
        "amane_db": amane_db,
        "user_db": user_db,
        "translations_db": trans_db,
        "resources_dir": find_first_nonempty_dir([
            legacy_resources_dir,
            amane_base / "resources",
            amane_base.parent / "amane-resources",
            user_base / "resources",
        ]),
        "subtitles_dir": find_first([
            user_base / "subtitles",
            user_base / "data" / "subtitles",
            amane_base / "subtitles",
            amane_base / "data" / "subtitles",
        ]),
        "photos_dir": find_first([
            user_base / "photos",
            user_base / "data" / "photos",
            amane_base / "photos",
            amane_base / "data" / "photos",
        ]),
        "picks_dir": find_first_nonempty_dir([
            user_db.parent / "frames" / "picks" if user_db else None,
            user_base / "frames" / "picks",
            user_base / "data" / "frames" / "picks",
            amane_base / "frames" / "picks",
            amane_base / "data" / "frames" / "picks",
        ]),
        "highlights_dir": find_first([
            user_base / "highlights",
            user_base / "data" / "highlights",
            amane_base / "highlights",
            amane_base / "data" / "highlights",
        ]),
    }


def _dir_stats(
    d: Path | None,
    *,
    cap_files: int = 2000,
    time_budget_sec: float = 0.45,
) -> tuple[int, int, bool]:
    """Bounded fast os.scandir file counter (<0.45s even on 100k-file sharded NAS HDD directories)."""
    if not d or not d.is_dir():
        return 0, 0, False
    count = 0
    total = 0
    truncated = False
    deadline = time.monotonic() + max(0.05, float(time_budget_sec))
    stack = [d]
    while stack:
        if time.monotonic() >= deadline:
            truncated = True
            break
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_file(follow_symlinks=False):
                            count += 1
                            try:
                                total += entry.stat(follow_symlinks=False).st_size
                            except OSError:
                                pass
                            if count >= cap_files or (count % 128 == 0 and time.monotonic() >= deadline):
                                truncated = True
                                return count, total, True
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue
    return count, total, truncated


def _norm_slash(p: str) -> str:
    s = (p or "").strip().replace("\\", "/")
    while len(s) > 1 and s.endswith("/"):
        s = s[:-1]
    return s


def _rel_under_root(file_path: str, root_path: str) -> str:
    fp = _norm_slash(file_path)
    rp = _norm_slash(root_path)
    if not fp or not rp:
        return ""
    if fp.lower().startswith(rp.lower() + "/"):
        return fp[len(rp) + 1 :]
    return ""


def _default_media_mount_roots() -> list[Path]:
    candidates = [
        "/media",
        "/media2",
        "/media3",
        "/mnt",
        "/vol1",
        "/vol2",
        "/vol3",
        "/vol4",
        "/videos",
        "/video",
        "/share",
        "/srv",
        "/data/media",
        "/nas",
        "/movies",
    ]
    found: list[Path] = [Path(c) for c in candidates if Path(c).is_dir()]
    # Also pick up any extra top-level /media* mount points (e.g. /media4)
    try:
        for entry in os.scandir("/"):
            if entry.name.startswith("media") and entry.is_dir(follow_symlinks=False):
                p = Path(entry.path)
                if p not in found:
                    found.append(p)
    except OSError:
        pass
    return found


def _collect_candidate_media_dirs(
    roots: list[Path],
    *,
    exclude_dirs: set[Path] | None = None,
    max_depth: int = 3,
    max_dirs: int = 240,
) -> list[Path]:
    """Bounded shallow BFS over mounted media roots (<50ms, cloud-safe, never deep-crawls)."""
    skip_names = {"proc", "sys", "dev", "tmp", "run", "legacy", "backups", ".git", "@eaDir", "#recycle", ".avera_recycle"}
    excl_resolved: set[str] = set()
    for ex in exclude_dirs or set():
        try:
            excl_resolved.add(str(ex.resolve()).lower())
        except OSError:
            excl_resolved.add(str(ex).lower())

    out: list[Path] = []
    seen: set[str] = set()
    queue: list[tuple[Path, int]] = []
    for r in roots:
        if r and r.is_dir():
            queue.append((r, 0))

    idx = 0
    while idx < len(queue) and len(out) < max_dirs:
        cur, depth = queue[idx]
        idx += 1
        try:
            rkey = str(cur.resolve()).lower()
        except OSError:
            rkey = str(cur).lower()
        if rkey in seen or rkey in excl_resolved:
            continue
        if any(rkey.startswith(ex + os.sep) or rkey.startswith(ex + "/") for ex in excl_resolved if ex):
            continue
        seen.add(rkey)
        out.append(cur)
        if depth >= max_depth:
            continue
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if len(out) + len(queue) - idx >= max_dirs * 2:
                        break
                    try:
                        if entry.name in skip_names or entry.name.startswith("."):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            queue.append((Path(entry.path), depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue
    return out


def verify_candidate_media_dir(
    legacy_root: str,
    candidate_dir: str,
    sample_rels: list[str],
) -> dict[str, Any]:
    """Verify whether a user-entered or discovered folder contains real sample files from the legacy library."""
    raw_cand = (candidate_dir or "").strip()
    if not raw_cand:
        return {"ok": False, "matched": False, "resolved_target": "", "verified_samples": 0, "checked_samples": len(sample_rels), "reason": "请输入目录路径"}
    cand_p = Path(raw_cand)
    if not cand_p.is_dir():
        return {"ok": False, "matched": False, "resolved_target": "", "verified_samples": 0, "checked_samples": len(sample_rels), "reason": "该路径在当前服务环境中不存在或不可访问"}

    # Check exact candidate AND smart 1-level child with same leaf name (prevents common parent-folder typo!)
    leaf = Path(_norm_slash(legacy_root)).name if legacy_root else ""
    to_try = [cand_p]
    if leaf and (cand_p / leaf).is_dir():
        to_try.append(cand_p / leaf)

    best_path = cand_p
    best_hits = -1
    for p in to_try:
        hits = 0
        for rel in sample_rels:
            rel_clean = rel.replace("\\", "/").lstrip("/")
            if rel_clean and (p / Path(rel_clean)).is_file():
                hits += 1
        if hits > best_hits:
            best_hits = hits
            best_path = p

    resolved = canonical_source_path(str(best_path))
    if sample_rels:
        matched = best_hits > 0
        reason = (
            f"验证通过！在该目录下实测找到 {best_hits}/{len(sample_rels)} 部样本影片。"
            if matched
            else f"目录存在，但未找到抽检的 {len(sample_rels)} 部样本影片（示例：{sample_rels[0]}），请确认是否选对了对应片库的文件夹。"
        )
    else:
        matched = True
        reason = "目录可访问（该旧库暂无样本文件可供抽检，已允许直接映射）。"
    return {
        "ok": True,
        "matched": matched,
        "resolved_target": resolved,
        "verified_samples": max(0, best_hits),
        "checked_samples": len(sample_rels),
        "reason": reason,
    }


def apply_confirmed_path_mappings(
    db: DatabaseManager,
    path_mapper: PathMapper,
    mappings: list[dict[str, Any]],
    *,
    remap_existing: bool = False,
) -> dict[str, Any]:
    """Persist confirmed source_prefix -> target_prefix rules idempotently and reload PathMapper."""
    from server.config import PathMappingRule

    now = utc_now_iso()
    saved: list[dict[str, str]] = []
    with db.catalog_db() as cconn:
        for idx, m in enumerate(mappings or []):
            src = _norm_slash(str(m.get("source_prefix") or ""))
            dst = _norm_slash(str(m.get("target_prefix") or ""))
            if not src or not dst or src.lower() == dst.lower():
                continue
            name = str(m.get("name") or f"迁移自动映射-{idx + 1}").strip()[:80]
            existing = cconn.execute(
                "SELECT id FROM path_mappings WHERE lower(source_prefix) = lower(?)",
                (src,),
            ).fetchone()
            if existing:
                cconn.execute(
                    "UPDATE path_mappings SET target_prefix = ?, priority = 50, updated_at = ? WHERE id = ?",
                    (dst, now, int(existing["id"])),
                )
            else:
                cconn.execute(
                    "INSERT INTO path_mappings(name, source_prefix, target_prefix, desktop_smb_prefix, priority, created_at, updated_at) "
                    "VALUES(?,?,?,'',50,?,?) "
                    "ON CONFLICT(name) DO UPDATE SET source_prefix=excluded.source_prefix, "
                    "target_prefix=excluded.target_prefix, priority=excluded.priority, updated_at=excluded.updated_at",
                    (name, src, dst, now, now),
                )
            saved.append({"name": name, "source_prefix": src, "target_prefix": dst})

        rows = cconn.execute(
            "SELECT name, source_prefix, target_prefix, desktop_smb_prefix, priority "
            "FROM path_mappings ORDER BY priority ASC, id ASC"
        ).fetchall()
        path_mapper.set_rules([
            PathMappingRule(
                name=r["name"],
                source_prefix=r["source_prefix"],
                target_prefix=r["target_prefix"],
                desktop_smb_prefix=r["desktop_smb_prefix"] or "",
                priority=int(r["priority"] or 100),
            )
            for r in rows
        ])

        remapped_libs = 0
        remapped_sources = 0
        if remap_existing and saved:
            for lib in cconn.execute("SELECT id, root_path FROM libraries WHERE root_path != ''").fetchall():
                old_rp = str(lib["root_path"] or "")
                new_rp = canonical_source_path(path_mapper.to_local(old_rp))
                if new_rp and _norm_slash(new_rp) != _norm_slash(old_rp):
                    cconn.execute(
                        "UPDATE libraries SET root_path = ?, updated_at = ? WHERE id = ?",
                        (new_rp, now, int(lib["id"])),
                    )
                    remapped_libs += 1
            for src_r in cconn.execute(
                "SELECT id, provider, file_path FROM catalog_sources WHERE provider IN ('local', 'strm') AND file_path != ''"
            ).fetchall():
                old_fp = str(src_r["file_path"] or "")
                new_fp = canonical_source_path(path_mapper.to_local(old_fp))
                if new_fp and _norm_slash(new_fp) != _norm_slash(old_fp):
                    is_on = 1 if Path(new_fp).is_file() else 0
                    try:
                        cconn.execute(
                            "UPDATE catalog_sources SET file_path = ?, external_id = ?, is_online = ?, updated_at = ? WHERE id = ?",
                            (new_fp, new_fp, is_on, now, int(src_r["id"])),
                        )
                        remapped_sources += 1
                    except sqlite3.IntegrityError:
                        # Target path already scanned natively -> keep existing row cleanly
                        pass
    return {
        "saved_count": len(saved),
        "saved": saved,
        "remapped_libraries": remapped_libs,
        "remapped_sources": remapped_sources,
    }


def _initial_stages(mode: str) -> list[dict[str, Any]]:
    if mode == "dry_run":
        return [
            {"key": "discover", "label": "识别旧版目录与数据库", "status": "pending", "detail": ""},
            {"key": "probe_libraries", "label": "核对媒体库挂载路径", "status": "pending", "detail": ""},
            {"key": "user_db", "label": "统计观影记忆与翻译缓存", "status": "pending", "detail": ""},
            {"key": "disk_assets", "label": "快速采样字幕、写真与缓存目录", "status": "pending", "detail": ""},
        ]
    return [
        {"key": "catalog", "label": "① 旧片库影片档案与媒体库分组", "status": "pending", "detail": ""},
        {"key": "translations", "label": "② 中文翻译缓存", "status": "pending", "detail": ""},
        {"key": "user_db", "label": "③ 收藏、播放进度、字幕与 AI 个人数据", "status": "pending", "detail": ""},
        {"key": "disk_assets", "label": "④ 外挂字幕、演员写真与缩略图缓存", "status": "pending", "detail": ""},
    ]


class LegacyMigrationEngine:
    def __init__(
        self,
        db: DatabaseManager,
        assets_dir: Path,
        path_mapper: PathMapper | None = None,
    ) -> None:
        self.db = db
        self.assets_dir = Path(assets_dir)
        self.path_mapper = path_mapper or PathMapper()
        self._progress_lock = threading.Lock()
        self._worker_context = threading.local()
        self._cancel_event = threading.Event()
        self._job_started_at: float = 0.0
        self._last_persist_at: float = 0.0
        self._progress: dict[str, Any] = self._default_idle_progress()
        self._restore_persisted_state()

    @staticmethod
    def _default_idle_progress() -> dict[str, Any]:
        return {
            "job_id": "",
            "status": "idle",
            "running": False,
            "mode": "",
            "phase": "idle",
            "phase_label": "",
            "percent": 0,
            "current": 0,
            "total": 0,
            "elapsed_sec": 0.0,
            "eta_sec": None,
            "eta_text": "",
            "speed_text": "",
            "detail": "",
            "stages": [],
            "completed_stages": [],
            "completed_shards": [],
            "can_resume": False,
            "request_params": {},
            "started_at": "",
            "updated_at": "",
            "finished_at": "",
            "result": None,
            "error": "",
        }

    def _persist_state_locked(self, *, force: bool = False) -> None:
        now_m = time.monotonic()
        if not force and (now_m - self._last_persist_at) < 1.2:
            return
        self._last_persist_at = now_m
        self._progress["updated_at"] = utc_now_iso()
        snap = dict(self._progress)
        try:
            with self.db.user_db() as uconn:
                uconn.execute(
                    "INSERT INTO app_settings(key, value_json, is_secret, updated_at) VALUES(?,?,0,?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                    (MIGRATION_STATE_SETTING_KEY, json.dumps(snap, ensure_ascii=False), snap["updated_at"]),
                )
        except (sqlite3.Error, OSError, TypeError, ValueError) as exc:
            logging.getLogger(__name__).warning("Could not save migration progress (%s)", type(exc).__name__)

    def _restore_persisted_state(self) -> None:
        """Load last persisted job state from SQLite so page refresh & server restarts never lose status."""
        try:
            with self.db.user_db() as uconn:
                row = uconn.execute(
                    "SELECT value_json FROM app_settings WHERE key = ?",
                    (MIGRATION_STATE_SETTING_KEY,),
                ).fetchone()
            if not row or not row["value_json"]:
                return
            saved = json.loads(row["value_json"])
            if not isinstance(saved, dict):
                return
            merged = self._default_idle_progress()
            merged.update(saved)
            if merged.get("running") or merged.get("status") == "running":
                # Process restarted while a job was running -> convert cleanly to resumable interrupted state
                old_label = str(merged.get("phase_label") or "迁移进行中")
                for st in merged.get("stages") or []:
                    if st.get("status") == "running":
                        st["status"] = "interrupted"
                merged["running"] = False
                merged["status"] = "interrupted"
                merged["phase"] = "interrupted"
                merged["phase_label"] = f"上次任务因服务重启中断（中断于：{old_label}）"
                merged["detail"] = "已写入的数据和已搬运文件均已安全落盘；点击「继续完成迁移」即可自动跳过已完成部分、断点续传。"
                merged["can_resume"] = bool(merged.get("mode") in ("full", "incremental") and merged.get("request_params"))
                merged["eta_sec"] = None
                merged["eta_text"] = ""
                merged["speed_text"] = ""
                merged["finished_at"] = utc_now_iso()
                with self._progress_lock:
                    self._progress = merged
                    self._persist_state_locked(force=True)
            else:
                with self._progress_lock:
                    self._progress = merged
        except (sqlite3.Error, OSError, TypeError, ValueError, AttributeError) as exc:
            logging.getLogger(__name__).warning("Could not read migration progress (%s)", type(exc).__name__)

    def _check_cancelled(self) -> None:
        if self._cancel_event.is_set() and getattr(self._worker_context, "active", False):
            raise MigrationCancelledError("任务已按你的要求安全暂停，已完成的数据和文件均已保留，随时可点击「继续完成迁移」断点续传。")

    def _set_stage(
        self, key: str, status: str, detail: str = "", *, receipt: dict[str, Any] | None = None,
    ) -> None:
        if not getattr(self._worker_context, "active", False):
            return  # A synchronous inspection must not overwrite the resumable job.
        with self._progress_lock:
            stages = self._progress.get("stages") or []
            for st in stages:
                if st.get("key") == key:
                    st["status"] = status
                    if detail:
                        st["detail"] = detail
                    break
            if status in ("done", "skipped"):
                done_list = self._progress.setdefault("completed_stages", [])
                if key not in done_list:
                    done_list.append(key)
                # Commit the counts and the skip marker in the same progress snapshot.
                # An empty receipt is a known zero, unlike an older checkpoint without one.
                if receipt is not None and self._progress.get("running"):
                    self._progress.setdefault("stage_receipts", {})[key] = dict(receipt)
            self._persist_state_locked(force=(status in ("done", "skipped", "error", "interrupted")))

    def _mark_shard_done(self, shard_name: str) -> None:
        if not shard_name or not getattr(self._worker_context, "active", False):
            return
        with self._progress_lock:
            shards = self._progress.setdefault("completed_shards", [])
            if shard_name not in shards:
                shards.append(shard_name)
            self._persist_state_locked(force=True)

    def _set_progress(
        self,
        *,
        phase: str | None = None,
        phase_label: str | None = None,
        percent: int | None = None,
        current: int | None = None,
        total: int | None = None,
        detail: str | None = None,
        eta_sec: float | None = None,
        speed_text: str | None = None,
        force_persist: bool = False,
    ) -> None:
        if not getattr(self._worker_context, "active", False):
            return
        with self._progress_lock:
            if phase is not None:
                self._progress["phase"] = phase
            if phase_label is not None:
                self._progress["phase_label"] = phase_label
            if percent is not None:
                self._progress["percent"] = max(0, min(100, int(percent)))
            if current is not None:
                self._progress["current"] = int(current)
            if total is not None:
                self._progress["total"] = int(total)
            if detail is not None:
                self._progress["detail"] = detail
            if eta_sec is not None:
                self._progress["eta_sec"] = round(max(0.0, float(eta_sec)), 1)
                self._progress["eta_text"] = _format_eta(eta_sec)
            if speed_text is not None:
                self._progress["speed_text"] = speed_text
            if self._job_started_at > 0:
                self._progress["elapsed_sec"] = round(time.monotonic() - self._job_started_at, 1)
            self._persist_state_locked(force=force_persist)

    def get_progress(self) -> dict[str, Any]:
        with self._progress_lock:
            snap = json.loads(json.dumps(self._progress, ensure_ascii=False))
            if snap.get("running") and self._job_started_at > 0:
                snap["elapsed_sec"] = round(time.monotonic() - self._job_started_at, 1)
            return snap

    def cancel_job(self) -> dict[str, Any]:
        """Request a clean, checkpoint-safe stop of the currently running migration job."""
        with self._progress_lock:
            if not self._progress.get("running"):
                return {"ok": False, "detail": "当前没有正在运行的搬家任务。", "progress": dict(self._progress)}
            self._cancel_event.set()
            self._progress["detail"] = "正在完成当前批次并安全暂停，请稍候 1–2 秒…"
            self._persist_state_locked(force=True)
            return {"ok": True, "cancelling": True, "progress": dict(self._progress)}

    def start_async_job(
        self,
        mode: str,
        fn: Callable[[], dict[str, Any]],
        *,
        request_params: dict[str, Any] | None = None,
        initial_completed_stages: list[str] | None = None,
        initial_completed_shards: list[str] | None = None,
        owner_id: int | None = None,
        resume_job_id: str | None = None,
    ) -> dict[str, Any]:
        """Run dry_run / full / incremental migration in a persistent, refresh-proof background thread."""
        with self._progress_lock:
            if self._progress.get("running"):
                return {"ok": True, "accepted": True, "already_running": True, "progress": dict(self._progress)}
            if resume_job_id is not None and (
                self._progress.get("job_id") != resume_job_id or not self._progress.get("can_resume")
            ):
                raise ValueError("上次搬家的进度已变化，请刷新后再核对。")
            self._cancel_event.clear()
            self._job_started_at = time.monotonic()
            now_iso = utc_now_iso()
            init_stages = _initial_stages(mode)
            done_stage_set = set(initial_completed_stages or [])
            saved = self._progress.get("stage_receipts") if resume_job_id else None
            for st in init_stages:
                if st["key"] in done_stage_set:
                    st["status"] = "done"
                    st["detail"] = "已完成（断点续传跳过）"
            self._progress = {
                "job_id": f"mig-{int(time.time())}-{uuid.uuid4().hex[:6]}",
                "status": "running",
                "running": True,
                "mode": mode,
                "phase": "starting",
                "phase_label": "正在准备检查旧数据…" if mode == "dry_run" else ("正在断点续传（直跳未完成阶段）…" if done_stage_set else "正在准备执行搬家迁移…"),
                "percent": 3,
                "current": 0,
                "total": 0,
                "elapsed_sec": 0.0,
                "eta_sec": None,
                "eta_text": "",
                "speed_text": "",
                "detail": "任务在服务端后台独立运行，刷新或关闭页面均不会中断。",
                "stages": init_stages,
                "completed_stages": list(initial_completed_stages or []),
                "owner_id": owner_id,
                "stage_receipts": {
                    key: saved[key] for key in done_stage_set
                    if isinstance(saved, dict) and isinstance(saved.get(key), dict)
                },
                "completed_shards": list(initial_completed_shards or []),
                "can_resume": False,
                "request_params": dict(request_params or {}),
                "started_at": now_iso,
                "updated_at": now_iso,
                "finished_at": "",
                "result": None,
                "error": "",
            }
            self._persist_state_locked(force=True)

        def _worker() -> None:
            self._worker_context.active = True
            try:
                res = fn()
                with self._progress_lock:
                    for st in self._progress.get("stages") or []:
                        if st.get("status") in ("running", "pending"):
                            st["status"] = "done"
                    self._progress["running"] = False
                    self._progress["status"] = "completed"
                    self._progress["phase"] = "done"
                    self._progress["phase_label"] = "检查完成" if mode == "dry_run" else "迁移完成"
                    self._progress["percent"] = 100
                    self._progress["elapsed_sec"] = round(time.monotonic() - self._job_started_at, 1)
                    self._progress["eta_sec"] = 0.0
                    self._progress["eta_text"] = ""
                    self._progress["can_resume"] = False
                    self._progress["finished_at"] = utc_now_iso()
                    self._progress["result"] = res
                    self._progress["error"] = ""
                    self._persist_state_locked(force=True)
            except MigrationCancelledError as exc:
                with self._progress_lock:
                    for st in self._progress.get("stages") or []:
                        if st.get("status") == "running":
                            st["status"] = "interrupted"
                    self._progress["running"] = False
                    self._progress["status"] = "cancelled"
                    self._progress["phase"] = "cancelled"
                    self._progress["phase_label"] = "任务已安全暂停（已完成部分已保留）"
                    self._progress["elapsed_sec"] = round(time.monotonic() - self._job_started_at, 1)
                    self._progress["eta_sec"] = None
                    self._progress["eta_text"] = ""
                    self._progress["speed_text"] = ""
                    self._progress["detail"] = str(exc)
                    self._progress["can_resume"] = bool(mode in ("full", "incremental") and self._progress.get("request_params"))
                    self._progress["finished_at"] = utc_now_iso()
                    self._progress["error"] = ""
                    self._persist_state_locked(force=True)
            except Exception as exc:
                with self._progress_lock:
                    for st in self._progress.get("stages") or []:
                        if st.get("status") == "running":
                            st["status"] = "error"
                    self._progress["running"] = False
                    self._progress["status"] = "failed"
                    self._progress["phase"] = "error"
                    self._progress["phase_label"] = "执行失败"
                    self._progress["elapsed_sec"] = round(time.monotonic() - self._job_started_at, 1)
                    self._progress["eta_sec"] = None
                    self._progress["eta_text"] = ""
                    self._progress["speed_text"] = ""
                    self._progress["can_resume"] = bool(mode in ("full", "incremental") and self._progress.get("request_params"))
                    self._progress["finished_at"] = utc_now_iso()
                    self._progress["error"] = str(exc)
                    self._persist_state_locked(force=True)

        t = threading.Thread(target=_worker, name=f"avera-mig-{mode}", daemon=True)
        t.start()
        return {"ok": True, "accepted": True, "already_running": False, "progress": self.get_progress()}

    def _probe_legacy_libraries(
        self,
        amane_db: Path,
        *,
        exclude_dirs: set[Path] | None = None,
        extra_search_roots: list[Path] | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Inspect each legacy library's actual accessibility & auto-discover remounted folders via real sample files."""
        libs_raw: list[dict[str, Any]] = []
        samples_by_lib: dict[int, list[str]] = {}

        def _read_from_conn(c: sqlite3.Connection) -> None:
            tbls = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            mf_cols = (
                {r[1] for r in c.execute("PRAGMA table_info(media_files)").fetchall()}
                if "media_files" in tbls
                else set()
            )
            mf_path_col = "file_path" if "file_path" in mf_cols else ("path" if "path" in mf_cols else "")

            if "libraries" in tbls:
                for lr in c.execute("SELECT * FROM libraries ORDER BY id").fetchall():
                    lcols = set(lr.keys())
                    lid = int(lr["id"])
                    raw_p = str(lr["path"] or "").strip() if "path" in lcols else ""
                    libs_raw.append({
                        "legacy_id": lid,
                        "name": str(lr["name"] or f"媒体库 {lid}") if "name" in lcols else f"媒体库 {lid}",
                        "legacy_root": _norm_slash(raw_p),
                    })
                    if mf_path_col and "library_id" in mf_cols:
                        srows = c.execute(
                            f"SELECT {mf_path_col} FROM media_files WHERE library_id = ? AND {mf_path_col} != '' LIMIT 5",
                            (lid,),
                        ).fetchall()
                        samples_by_lib[lid] = [str(r[0]) for r in srows if r[0]]

            # Fallback for libraries without library_id on media_files OR DB without libraries table
            if mf_path_col and (not libs_raw or any(not samples_by_lib.get(int(lb["legacy_id"])) for lb in libs_raw)):
                all_mfs = [
                    str(r[0])
                    for r in c.execute(
                        f"SELECT {mf_path_col} FROM media_files WHERE {mf_path_col} != '' LIMIT 200"
                    ).fetchall()
                    if r[0]
                ]
                if libs_raw:
                    for lb in libs_raw:
                        lid = int(lb["legacy_id"])
                        if not samples_by_lib.get(lid) and lb["legacy_root"]:
                            rp = lb["legacy_root"].lower() + "/"
                            samples_by_lib[lid] = [p for p in all_mfs if _norm_slash(p).lower().startswith(rp)][:3]
                elif all_mfs:
                    grouped: dict[str, list[str]] = {}
                    for fp in all_mfs:
                        parent = _norm_slash(str(Path(fp).parent))
                        if parent:
                            grouped.setdefault(parent, []).append(fp)
                    for idx, (root_p, fps) in enumerate(sorted(grouped.items())[:8], 1):
                        libs_raw.append({
                            "legacy_id": idx,
                            "name": Path(root_p).name or f"旧片库 {idx}",
                            "legacy_root": root_p,
                        })
                        samples_by_lib[idx] = fps[:3]

        if conn is not None:
            _read_from_conn(conn)
        else:
            with open_legacy_ro(amane_db) as lconn:
                _read_from_conn(lconn)

        # Build candidate media directories ONLY if at least one library is not directly accessible
        need_search = False
        pre_checks: list[dict[str, Any]] = []
        total_libs = max(1, len(libs_raw))
        for idx_lb, lb in enumerate(libs_raw, 1):
            self._set_progress(
                phase="probe_libraries",
                phase_label=f"正在核对媒体库路径（{idx_lb}/{total_libs}）：{lb['name']}",
                percent=20 + int((idx_lb / total_libs) * 30),
                current=idx_lb,
                total=total_libs,
                detail=lb["legacy_root"],
            )
            raw_root = lb["legacy_root"]
            mapped_root = canonical_source_path(self.path_mapper.to_local(raw_root)) if raw_root else ""
            raw_samples = samples_by_lib.get(int(lb["legacy_id"]), [])[:3]
            rels = [r for r in (_rel_under_root(fp, raw_root) for fp in raw_samples) if r]
            direct_hits = 0
            checked_direct = 0
            if mapped_root and Path(mapped_root).is_dir():
                for rel in rels:
                    checked_direct += 1
                    if (Path(mapped_root) / Path(rel)).is_file():
                        direct_hits += 1
                        # Fast path for cloud mounts: 2 verified hits already proves direct access!
                        if direct_hits >= 2:
                            break
            is_direct = bool(mapped_root and Path(mapped_root).is_dir() and (direct_hits > 0 or not rels))
            if not is_direct and raw_root:
                need_search = True
            pre_checks.append({
                **lb,
                "mapped_root": mapped_root,
                "sample_rels": rels,
                "direct_hits": direct_hits,
                "checked_direct": checked_direct if is_direct else len(rels),
                "is_direct": is_direct,
            })

        candidate_dirs: list[Path] = []
        if need_search:
            roots: list[Path] = []
            for er in extra_search_roots or []:
                if er and er.is_dir():
                    roots.append(er)
            with self.db.catalog_db() as cconn:
                for r in cconn.execute("SELECT root_path FROM libraries WHERE root_path != ''").fetchall():
                    rp = Path(str(r["root_path"]))
                    if rp.is_dir():
                        roots.append(rp)
            roots.extend(_default_media_mount_roots())
            candidate_dirs = _collect_candidate_media_dirs(roots, exclude_dirs=exclude_dirs)

        results: list[dict[str, Any]] = []
        auto_mappings: list[dict[str, Any]] = []
        seen_src: set[str] = set()

        for item in pre_checks:
            raw_root = item["legacy_root"]
            mapped_root = item["mapped_root"]
            rels = item["sample_rels"]
            sample_preview = rels[0] if rels else ""

            if item["is_direct"]:
                chk_n = int(item.get("checked_direct") or len(rels))
                reason = (
                    f"旧路径在当前环境直接可访问（抽检 {item['direct_hits']}/{chk_n} 部影片实测存在）"
                    if rels
                    else "旧路径目录在当前环境直接可访问"
                )
                results.append({
                    "legacy_id": item["legacy_id"],
                    "name": item["name"],
                    "legacy_root": raw_root,
                    "root_path": mapped_root,
                    "status": "direct",
                    "suggested_target": "",
                    "verified_samples": item["direct_hits"],
                    "checked_samples": chk_n,
                    "sample_rels": rels,
                    "sample_file": sample_preview,
                    "reason": reason,
                })
                continue

            # Try sample-verified auto-match across mounted roots
            best_cand: Path | None = None
            best_hits = 0
            leaf_low = Path(raw_root).name.lower() if raw_root else ""
            if rels:
                for cand in candidate_dirs:
                    hits = sum(1 for rel in rels if (cand / Path(rel)).is_file())
                    if hits > best_hits or (hits > 0 and hits == best_hits and cand.name.lower() == leaf_low):
                        best_hits = hits
                        best_cand = cand
            elif leaf_low:
                # Empty legacy library: match unique directory leaf name under mounted roots
                leaf_matches = [c for c in candidate_dirs if c.name.lower() == leaf_low]
                if len(leaf_matches) == 1:
                    best_cand = leaf_matches[0]

            if best_cand is not None:
                target_str = canonical_source_path(str(best_cand))
                reason = (
                    f"已自动找回新挂载位置（抽检 {best_hits}/{len(rels)} 部样本影片实测存在），搬家时将自动接通！"
                    if rels
                    else "按同名文件夹自动发现挂载位置，搬家时可自动接通。"
                )
                results.append({
                    "legacy_id": item["legacy_id"],
                    "name": item["name"],
                    "legacy_root": raw_root,
                    "root_path": target_str,
                    "status": "auto_matched",
                    "suggested_target": target_str,
                    "verified_samples": best_hits,
                    "checked_samples": len(rels),
                    "sample_rels": rels,
                    "sample_file": sample_preview,
                    "reason": reason,
                })
                if raw_root and raw_root.lower() not in seen_src:
                    seen_src.add(raw_root.lower())
                    auto_mappings.append({
                        "name": f"{item['name']}（自动识别）",
                        "source_prefix": raw_root,
                        "target_prefix": target_str,
                        "verified_samples": best_hits,
                        "checked_samples": len(rels),
                    })
            else:
                reason = (
                    f"当前环境暂未找到该片库（原路径：{raw_root}）；可在下方指定当前挂载目录并验证，或先只搬个人数据稍后再挂载。"
                    if raw_root
                    else "该旧库未记录本地目录路径。"
                )
                results.append({
                    "legacy_id": item["legacy_id"],
                    "name": item["name"],
                    "legacy_root": raw_root,
                    "root_path": mapped_root or raw_root,
                    "status": "unmounted",
                    "suggested_target": "",
                    "verified_samples": 0,
                    "checked_samples": len(rels),
                    "sample_rels": rels,
                    "sample_file": sample_preview,
                    "reason": reason,
                })

        return results, auto_mappings

    def detect_post_migration_mappings(
        self,
        *,
        extra_search_roots: list[Path] | None = None,
        apply: bool = False,
    ) -> dict[str, Any]:
        """Post-migration smart auto-detect: finds new mount locations for any currently unreachable libraries."""
        exclude_dirs = {self.assets_dir, self.db.db_dir}
        libs_info: list[dict[str, Any]] = []
        samples_by_key: dict[str, list[str]] = {}
        with self.db.catalog_db() as cconn:
            for lr in cconn.execute(
                "SELECT id, library_key, name, provider, root_path FROM libraries WHERE provider IN ('local', 'strm') ORDER BY id"
            ).fetchall():
                lkey = str(lr["library_key"])
                rp = _norm_slash(str(lr["root_path"] or ""))
                libs_info.append({"id": int(lr["id"]), "library_key": lkey, "name": str(lr["name"]), "root_path": rp})
                srows = cconn.execute(
                    "SELECT file_path FROM catalog_sources WHERE library_key = ? AND file_path != '' LIMIT 6",
                    (lkey,),
                ).fetchall()
                samples_by_key[lkey] = [str(r["file_path"]) for r in srows if r["file_path"]]

        roots: list[Path] = [er for er in (extra_search_roots or []) if er and er.is_dir()]
        roots.extend(_default_media_mount_roots())
        candidate_dirs = _collect_candidate_media_dirs(roots, exclude_dirs=exclude_dirs)

        items_out: list[dict[str, Any]] = []
        suggestions: list[dict[str, Any]] = []
        for lb in libs_info:
            rp = lb["root_path"]
            rels = [r for r in (_rel_under_root(fp, rp) for fp in samples_by_key.get(lb["library_key"], [])) if r]
            if rp and Path(rp).is_dir():
                hits = sum(1 for rel in rels if (Path(rp) / Path(rel)).is_file())
                if hits > 0 or not rels:
                    items_out.append({**lb, "status": "direct", "suggested_target": "", "verified_samples": hits, "checked_samples": len(rels)})
                    continue
            best_cand: Path | None = None
            best_hits = 0
            leaf_low = Path(rp).name.lower() if rp else ""
            for cand in candidate_dirs:
                hits = sum(1 for rel in rels if (cand / Path(rel)).is_file())
                if hits > best_hits or (hits > 0 and hits == best_hits and cand.name.lower() == leaf_low):
                    best_hits = hits
                    best_cand = cand
            if best_cand is not None:
                tgt = canonical_source_path(str(best_cand))
                items_out.append({**lb, "status": "auto_matched", "suggested_target": tgt, "verified_samples": best_hits, "checked_samples": len(rels)})
                suggestions.append({
                    "name": f"{lb['name']}（自动接通）",
                    "source_prefix": rp,
                    "target_prefix": tgt,
                    "verified_samples": best_hits,
                    "checked_samples": len(rels),
                })
            else:
                items_out.append({**lb, "status": "unmounted", "suggested_target": "", "verified_samples": 0, "checked_samples": len(rels)})

        applied_res: dict[str, Any] | None = None
        if apply and suggestions:
            applied_res = apply_confirmed_path_mappings(
                self.db, self.path_mapper, suggestions, remap_existing=True
            )
        return {
            "ok": True,
            "libraries": items_out,
            "suggestions": suggestions,
            "applied": applied_res,
        }

    def dry_run(
        self,
        legacy_dir: Path,
        *,
        legacy_user_dir: Path | None = None,
        legacy_resources_dir: Path | None = None,
        user_db_path: Path | None = None,
        translations_db_path: Path | None = None,
        media_search_roots: list[Path] | None = None,
    ) -> dict[str, Any]:
        """Step 1: Non-destructive preflight inspection report with smart media-path verification."""
        self._check_cancelled()
        self._set_stage("discover", "running")
        self._set_progress(phase="discover", phase_label="正在识别旧版数据库与资源目录…", percent=8, force_persist=True)
        paths = _discover_legacy_paths(
            Path(legacy_dir),
            user_db_path,
            translations_db_path,
            legacy_user_dir=legacy_user_dir,
            legacy_resources_dir=legacy_resources_dir,
        )
        self._set_stage("discover", "done", "目录识别完成")
        table_counts: dict[str, int] = {}
        catalog_count = 0
        translations_count = 0
        legacy_libraries: list[dict[str, Any]] = []
        auto_path_mappings: list[dict[str, Any]] = []

        exclude_dirs = {
            self.assets_dir,
            self.db.db_dir,
            Path(legacy_dir),
        }
        for k in ("resources_dir", "subtitles_dir", "photos_dir", "highlights_dir", "picks_dir"):
            if paths.get(k):
                exclude_dirs.add(paths[k])  # type: ignore[arg-type]
        if legacy_user_dir:
            exclude_dirs.add(Path(legacy_user_dir))

        if paths["amane_db"]:
            self._check_cancelled()
            self._set_stage("probe_libraries", "running")
            self._set_progress(phase="amane_db", phase_label="正在只读打开旧主片库（amane.db）…", percent=15, force_persist=True)
            with open_legacy_ro(paths["amane_db"]) as conn:
                tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "metadata" in tbls:
                    catalog_count = int(conn.execute("SELECT COUNT(*) FROM metadata").fetchone()[0])
                legacy_libraries, auto_path_mappings = self._probe_legacy_libraries(
                    paths["amane_db"],
                    exclude_dirs=exclude_dirs,
                    extra_search_roots=media_search_roots,
                    conn=conn,
                )
            self._set_stage("probe_libraries", "done", f"{len(legacy_libraries)} 个媒体库 · {catalog_count:,} 部影片")
        else:
            self._set_stage("probe_libraries", "skipped", "未检测到主片库")

        self._set_stage("user_db", "running")
        if paths["user_db"]:
            self._check_cancelled()
            self._set_progress(phase="user_db", phase_label="正在统计旧版观影记忆与个人数据（user.db）…", percent=62, force_persist=True)
            with open_legacy_ro(paths["user_db"]) as conn:
                tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for t in LEGACY_USER_TABLES:
                    if t in tbls:
                        table_counts[t] = int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])

        if paths["translations_db"]:
            self._check_cancelled()
            self._set_progress(phase="translations_db", phase_label="正在统计旧版翻译缓存…", percent=74)
            with open_legacy_ro(paths["translations_db"]) as conn:
                tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "backfill" in tbls:
                    translations_count += int(
                        conn.execute("SELECT COUNT(*) FROM backfill WHERE status = 'ok'").fetchone()[0]
                    )
                if "translations" in tbls:
                    translations_count += int(
                        conn.execute("SELECT COUNT(*) FROM translations WHERE TRIM(COALESCE(translation,'')) != ''").fetchone()[0]
                    )
        self._set_stage("user_db", "done", f"个人记录 {sum(table_counts.values()):,} 条 · 翻译 {translations_count:,} 条")

        self._check_cancelled()
        self._set_stage("disk_assets", "running")
        self._set_progress(phase="disk_assets", phase_label="正在快速采样字幕、写真与缩略图目录…", percent=84, force_persist=True)
        disk_assets = {}
        total_bytes = 0
        for key in ("resources_dir", "subtitles_dir", "photos_dir", "highlights_dir", "picks_dir"):
            cnt, sz, truncated = _dir_stats(paths[key])
            disk_assets[key] = {"files": cnt, "bytes": sz, "truncated": truncated, "found": paths[key] is not None}
            total_bytes += sz
        self._set_stage("disk_assets", "done", "目录采样完成")
        self._set_progress(phase="done", phase_label="检查完成", percent=100, force_persist=True)

        direct_cnt = sum(1 for lb in legacy_libraries if lb.get("status") == "direct")
        auto_cnt = sum(1 for lb in legacy_libraries if lb.get("status") == "auto_matched")
        unmounted_cnt = sum(1 for lb in legacy_libraries if lb.get("status") == "unmounted")

        est_seconds = max(1, round((catalog_count + sum(table_counts.values())) / 2500.0 + total_bytes / (80 * 1024 * 1024), 1))
        return {
            "ok": True,
            "mode": "dry_run",
            "detected": {k: str(v) if v else None for k, v in paths.items()},
            "catalog_items": catalog_count,
            "libraries_count": len(legacy_libraries),
            "libraries": legacy_libraries,
            "media_path_summary": {
                "direct": direct_cnt,
                "auto_matched": auto_cnt,
                "unmounted": unmounted_cnt,
            },
            "auto_path_mappings": auto_path_mappings,
            "translations_ok": translations_count,
            "user_tables": table_counts,
            "tables": {**table_counts, "translations_backfill": translations_count},
            "user_records_total": sum(table_counts.values()),
            "disk_assets": disk_assets,
            "estimated_seconds": est_seconds,
            "conflicts": 0,
            "read_only_guaranteed": True,
        }

    def _legacy_file_sources(
        self, amane_db: Path | None, catalog: sqlite3.Connection, keys: dict[int, str],
    ) -> dict[tuple[str, int], int]:
        """Rebuild the catalog import's path matches, including on a resumed run."""
        if not amane_db:
            return {}
        by_path: dict[tuple[str, str], int | None] = {}
        for ck, path, sid in catalog.execute(
            "SELECT ci.canonical_key, cs.file_path, cs.id FROM catalog_sources cs "
            "JOIN catalog_items ci ON ci.id = cs.item_id WHERE cs.file_path != ''"
        ):
            key = (ck, path)
            by_path[key] = None if key in by_path else sid

        matches: dict[tuple[str, int], int | None] = {}
        with open_legacy_ro(amane_db) as legacy:
            for table in ("files", "media_files"):
                cols = {r[1] for r in legacy.execute(f"PRAGMA table_info({table})")}
                path_col = "path" if "path" in cols else "file_path"
                if not {"id", "metadata_id", path_col} <= cols:
                    continue
                for fid, mid, raw_path in legacy.execute(f"SELECT id, metadata_id, {path_col} FROM {table}"):
                    ck, ghost = _resolve_legacy_ck(keys, mid)
                    if ghost or not str(fid).isdecimal():
                        continue
                    path = canonical_source_path(self.path_mapper.to_local(str(raw_path or "")))
                    sid = by_path.get((ck, path))
                    file_id = (ck, int(fid))
                    # Conflicting legacy rows must never be resolved by iteration order.
                    matches[file_id] = sid if matches.get(file_id, sid) == sid else None
        return {key: sid for key, sid in matches.items() if sid is not None}

    def migrate(
        self,
        legacy_dir: Path,
        *,
        legacy_user_dir: Path | None = None,
        legacy_resources_dir: Path | None = None,
        user_db_path: Path | None = None,
        translations_db_path: Path | None = None,
        incremental: bool = False,
        link_mode: str = "copy",
        include_resources: bool = True,
        resources_mode: str = "",
        skip_stages: set[str] | None = None,
        skip_resource_shards: set[str] | None = None,
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Step 2 (full) & Step 3 (incremental) idempotent lossless migration with reconciliation receipt."""
        self._check_cancelled()
        eff_res_mode = (resources_mode or "").strip().lower()
        if eff_res_mode not in ("smart_webp", "referenced_only", "all", "skip"):
            eff_res_mode = "all" if include_resources else "skip"
        skip_set = set(skip_stages or set()) if not incremental else set()
        skip_shards = set(skip_resource_shards or set())
        skipped_stages_applied: list[str] = []
        missing_receipts: list[str] = []
        receipts = (self.get_progress().get("stage_receipts", {})
                    if skip_set and getattr(self._worker_context, "active", False) else {})
        referenced_resource_rels: set[str] = set()
        referenced_all_rels: set[str] = set()
        paths = _discover_legacy_paths(
            Path(legacy_dir),
            user_db_path,
            translations_db_path,
            legacy_user_dir=legacy_user_dir,
            legacy_resources_dir=legacy_resources_dir,
        )
        now = utc_now_iso()
        reconciliation: dict[str, dict[str, int]] = {}
        id_to_ck: dict[int, str] = {}
        actor_id_to_name: dict[int, str] = {}
        facet_id_to_name: dict[tuple[str, int], str] = {}

        # Load existing catalog legacy_metadata_id map first
        with self.db.catalog_db() as cconn:
            for r in cconn.execute(
                "SELECT legacy_metadata_id, canonical_key FROM catalog_items WHERE legacy_metadata_id IS NOT NULL"
            ):
                id_to_ck[int(r["legacy_metadata_id"])] = r["canonical_key"]

        # 6A. Legacy catalog (amane.db)
        catalog_summary: dict[str, Any] = {"items_imported": 0, "sources_imported": 0, "comments_imported": 0}
        if "catalog" in skip_set and id_to_ck:
            skipped_stages_applied.append("catalog")
            with self.db.catalog_db() as cconn:
                existing_libs = [
                    {"library_key": r["library_key"], "name": r["name"], "provider": r["provider"], "root_path": r["root_path"]}
                    for r in cconn.execute("SELECT library_key, name, provider, root_path FROM libraries ORDER BY id").fetchall()
                ]
                item_cnt = int(cconn.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0])
                src_cnt = int(cconn.execute("SELECT COUNT(*) FROM catalog_sources").fetchone()[0])
            catalog_summary = {
                "items_imported": item_cnt,
                "sources_imported": src_cnt,
                "comments_imported": 0,
                "libraries_created": len(existing_libs),
                "libraries": existing_libs,
                "promoted_to_native": True,
                "skipped_by_resume": True,
            }
            # Counts for this import can differ from the size of the entire target library.
            if "catalog" in receipts:
                catalog_summary.update(receipts["catalog"])
                item_cnt = catalog_summary["items_imported"]
            self._set_stage("catalog", "done", f"已完成（断点续传跳过 · {item_cnt:,} 部）")
            self._set_progress(phase="catalog", phase_label="已完成旧片库导入，断点续传直接跳过…", percent=42)
            # Only load actor/facet name maps if Stage 3 (user_db) still needs to run
            if "user_db" not in skip_set and paths["amane_db"]:
                with open_legacy_ro(paths["amane_db"]) as lconn:
                    tbls = {r[0] for r in lconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    if "actors" in tbls:
                        for ar in lconn.execute("SELECT id, name FROM actors"):
                            if ar["name"]:
                                actor_id_to_name[int(ar["id"])] = str(ar["name"]).strip()
                    facet_tables = (
                        ("tag", ("tags", "tag")),
                        ("series", ("series",)),
                        ("studio", ("studios", "studio")),
                        ("publisher", ("publishers", "publisher")),
                        ("director", ("directors", "director")),
                    )
                    for fkind, cand_tbls in facet_tables:
                        for ctbl in cand_tbls:
                            if ctbl in tbls:
                                try:
                                    for fr in lconn.execute(f"SELECT id, name FROM {ctbl}"):
                                        if fr["name"]:
                                            facet_id_to_name[(fkind, int(fr["id"]))] = str(fr["name"]).strip()
                                except Exception:
                                    pass
                                break
        elif paths["amane_db"]:
            self._set_stage("catalog", "running")
            self._set_progress(phase="catalog", phase_label="正在只读导入旧片库影片档案与媒体库分组…", percent=8, force_persist=True)
            provider = LegacyAmaneProvider(self.db, self.path_mapper, assets_dir=self.assets_dir)
            cat_t0 = time.monotonic()

            def _on_cat_prog(done_n: int, total_n: int) -> None:
                dt = max(0.05, time.monotonic() - cat_t0)
                rate = done_n / dt
                rem = max(0.0, (total_n - done_n) / max(rate, 1.0))
                pct = 8 + int((done_n / max(1, total_n)) * 34)
                self._set_progress(
                    phase="catalog",
                    phase_label=f"正在导入旧片库影片档案（{done_n:,} / {total_n:,} 部）…",
                    percent=pct,
                    current=done_n,
                    total=total_n,
                    eta_sec=rem,
                    speed_text=f"{int(round(rate))} 部/秒",
                )

            cat_res = provider.import_catalog(
                paths["amane_db"], user_id=user_id,
                progress_cb=_on_cat_prog,
                cancel_check=self._check_cancelled,
            )
            id_to_ck.update(cat_res["id_to_canonical_key"])
            referenced_resource_rels.update(cat_res.get("referenced_resource_rels") or [])
            referenced_all_rels.update(cat_res.get("referenced_all_rels") or cat_res.get("referenced_resource_rels") or [])
            catalog_summary = {
                "items_imported": cat_res["items_imported"],
                "personal_tags_imported": cat_res["personal_tags_imported"],
                "sources_imported": cat_res["sources_imported"],
                "replaced_sources": cat_res.get("replaced_sources", 0),
                "comments_imported": cat_res["comments_imported"],
                "libraries_created": cat_res["libraries_created"],
                "libraries": cat_res["libraries"],
                "promoted_to_native": cat_res["promoted_to_native"],
            }
            changed = catalog_summary["replaced_sources"]
            warning = (f" · {changed} 个原路径的文件已更换，保留现有归属，请在片源中核对" if changed else "")
            self._set_stage(
                "catalog",
                "done",
                f"已落库 {cat_res['items_imported']:,} 部影片 · {cat_res['libraries_created']} 个媒体库{warning}",
                receipt={k: v for k, v in catalog_summary.items() if type(v) is int},
            )
            with open_legacy_ro(paths["amane_db"]) as lconn:
                tbls = {r[0] for r in lconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "actors" in tbls:
                    for ar in lconn.execute("SELECT id, name FROM actors"):
                        if ar["name"]:
                            actor_id_to_name[int(ar["id"])] = str(ar["name"]).strip()
                # P1-2: Build (kind, id) -> name map for facet_hidden / facet_rating resolution
                facet_tables = (
                    ("tag", ("tags", "tag")),
                    ("series", ("series",)),
                    ("studio", ("studios", "studio")),
                    ("publisher", ("publishers", "publisher")),
                    ("director", ("directors", "director")),
                )
                for fkind, cand_tbls in facet_tables:
                    for ctbl in cand_tbls:
                        if ctbl in tbls:
                            try:
                                for fr in lconn.execute(f"SELECT id, name FROM {ctbl}"):
                                    if fr["name"]:
                                        facet_id_to_name[(fkind, int(fr["id"]))] = str(fr["name"]).strip()
                            except Exception:
                                pass
                            break
        else:
            self._set_stage("catalog", "skipped", "未检测到旧主片库")

        def resolve_ck(mid: Any) -> tuple[str, bool]:
            return _resolve_legacy_ck(id_to_ck, mid)

        def rec(table: str, source_n: int, migrated_n: int, ghost_n: int = 0, skipped_n: int = 0) -> None:
            reconciliation[table] = {
                "source": source_n,
                "migrated": migrated_n,
                "ghost_retained": ghost_n,
                "skipped": skipped_n,
            }

        # 6B. Translations cache (translations.db)
        self._check_cancelled()
        if "translations" in skip_set:
            skipped_stages_applied.append("translations")
            if "translations" in receipts:
                reconciliation.update(receipts["translations"])
            else:
                missing_receipts.append("translations")
            self._set_stage("translations", "done", "已完成（断点续传跳过）")
            self._set_progress(phase="translations", phase_label="翻译缓存已完成，断点续传直接跳过…", percent=48)
        elif paths["translations_db"]:
            self._set_stage("translations", "running")
            self._set_progress(phase="translations", phase_label="正在导入中文翻译缓存…", percent=45, force_persist=True)
            with open_legacy_ro(paths["translations_db"]) as tconn, self.db.catalog_db() as cconn:
                tbls = {r[0] for r in tconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                mig = 0
                src_total = 0
                if "backfill" in tbls:
                    rows = tconn.execute("SELECT * FROM backfill WHERE status = 'ok'").fetchall()
                    src_total += len(rows)
                    for idx_tr, r in enumerate(rows, 1):
                        if idx_tr % 500 == 0:
                            self._check_cancelled()
                        dst_txt = str(r["dst"] or "").strip()
                        if not dst_txt:
                            continue
                        src_hash = str(r["src_hash"] or "").strip() or hashlib.sha256(
                            f"{r['metadata_id']}:{r['field']}".encode("utf-8")
                        ).hexdigest()
                        cconn.execute(
                            "INSERT OR IGNORE INTO translation_cache(src_hash, target_lang, field_type, prompt_ver, translated_text, provider, created_at) "
                            "VALUES(?, 'zh-CN', ?, 'legacy_v1', ?, 'legacy_backfill', ?)",
                            (src_hash, str(r["field"] or "title"), dst_txt, now),
                        )
                        mig += 1
                if "translations" in tbls:
                    tcols = {r[1] for r in tconn.execute("PRAGMA table_info(translations)")}
                    rows = tconn.execute("SELECT * FROM translations").fetchall()
                    src_total += len(rows)
                    for idx_tr, r in enumerate(rows, 1):
                        if idx_tr % 1000 == 0:
                            self._check_cancelled()
                        dst_txt = str(r["translation"] or "").strip() if "translation" in tcols else ""
                        if not dst_txt:
                            continue
                        raw_hash = str(r["text_hash"] or "").strip() if "text_hash" in tcols else ""
                        if not raw_hash:
                            continue
                        raw_target = str(r["target"] or "zh-CN").strip() if "target" in tcols else "zh-CN"
                        norm_target = "zh-CN" if raw_target.lower().replace("_", "-") in ("zh-cn", "zh") else raw_target
                        field_type = str(r["field"] or "title").strip() if "field" in tcols else "title"
                        pver = (str(r["prompt_hash"] or "legacy_v1").strip()[:24] if "prompt_hash" in tcols else "legacy_v1") or "legacy_v1"
                        cconn.execute(
                            "INSERT OR IGNORE INTO translation_cache(src_hash, target_lang, field_type, prompt_ver, translated_text, provider, created_at) "
                            "VALUES(?, ?, ?, ?, ?, 'legacy_translations', ?)",
                            (raw_hash, norm_target, field_type, pver, dst_txt, now),
                        )
                        mig += 1
            if src_total > 0:
                rec("translations_backfill", src_total, mig)
                self._set_stage("translations", "done", f"已落库 {mig:,} 条翻译缓存", receipt=reconciliation)
            else:
                self._set_stage("translations", "skipped", "无翻译缓存记录", receipt={})
        else:
            self._set_stage("translations", "skipped", "未配置翻译缓存", receipt={})

        # User DB tables (Categories 1, 2, 3, 4, 5, 7)
        self._check_cancelled()
        if "user_db" in skip_set:
            skipped_stages_applied.append("user_db")
            if "user_db" in receipts:
                reconciliation.update(receipts["user_db"])
            else:
                missing_receipts.append("user_db")
            self._set_stage("user_db", "done", "已完成（断点续传跳过）")
            self._set_progress(phase="user_db", phase_label="个人观影记忆已完成，断点续传直接跳过…", percent=60)
        elif paths["user_db"]:
            self._set_stage("user_db", "running")
            self._set_progress(phase="user_db", phase_label="正在搬运收藏、播放进度、字幕与 AI 个人数据…", percent=52, force_persist=True)
            with open_legacy_ro(paths["user_db"]) as lconn, self.db.user_db() as uconn, self.db.catalog_db() as cconn:
                tbls = {r[0] for r in lconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

                # 1. Core Watch Memory
                legacy_file_id_to_source_id: dict[tuple[str, int], int] = {}
                if {"annotations", "stream_choice", "history", "frame_picks", "still_likes"} & tbls:
                    legacy_file_id_to_source_id = self._legacy_file_sources(paths["amane_db"], cconn, id_to_ck)

                def map_file_key(ck: str, raw_fk: str) -> str | None:
                    match = re.fullmatch(r"f(\d+)", raw_fk)
                    if match:
                        sid = legacy_file_id_to_source_id.get((ck, int(match[1])))
                        if sid is not None:
                            return f"f{sid}"
                    return None

                # Reuse the original favorites ledger, separating other categories by
                # origin namespace. Only store digests of stable keys, never note text.
                uconn.execute(
                    "CREATE TABLE IF NOT EXISTS legacy_favorite_baseline ("
                    "user_id INTEGER NOT NULL, origin TEXT NOT NULL, canonical_key TEXT NOT NULL, "
                    "PRIMARY KEY(user_id, origin, canonical_key))"
                )
                source_origin = hashlib.sha256(str(paths["user_db"].resolve()).encode("utf-8")).hexdigest()
                omitted: dict[str, int] = {}

                def removed(table, identity, predicate="", values=()):
                    digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
                    inserted = uconn.execute(
                        "INSERT OR IGNORE INTO legacy_favorite_baseline VALUES(?,?,?)",
                        (user_id, source_origin + ":" + table, digest),
                    ).rowcount
                    if inserted or not incremental:
                        return False
                    # Mutable rows still participate in the existing timestamp merge.
                    if predicate and uconn.execute(
                        f"SELECT 1 FROM {table} WHERE user_id=? AND {predicate}", (user_id, *values)
                    ).fetchone():
                        return False
                    omitted[table] = omitted.get(table, 0) + 1
                    return True

                if "favorites" in tbls:
                    origin = source_origin
                    has_baseline = bool(uconn.execute(
                        "SELECT 1 FROM legacy_favorite_baseline WHERE user_id=? AND origin=? AND canonical_key=''",
                        (user_id, origin),
                    ).fetchone())
                    rows = lconn.execute("SELECT metadata_id, created_at FROM favorites").fetchall()
                    ghosts = 0
                    migrated_favorites = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        seen = uconn.execute(
                            "SELECT 1 FROM legacy_favorite_baseline WHERE user_id=? AND origin=? AND canonical_key=?",
                            (user_id, origin, ck),
                        ).fetchone()
                        if incremental and seen:
                            continue
                        if incremental and not has_baseline:
                            uconn.execute(
                                "INSERT OR IGNORE INTO legacy_favorite_baseline(user_id,origin,canonical_key) VALUES(?,?,?)",
                                (user_id, origin, ck),
                            )
                            continue
                        uconn.execute(
                            "INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(?,?,?)",
                            (user_id, ck, str(r["created_at"] or now)),
                        )
                        uconn.execute(
                            "INSERT OR IGNORE INTO legacy_favorite_baseline(user_id,origin,canonical_key) VALUES(?,?,?)",
                            (user_id, origin, ck),
                        )
                        migrated_favorites += 1
                    uconn.execute(
                        "INSERT OR IGNORE INTO legacy_favorite_baseline(user_id,origin,canonical_key) VALUES(?,?, '')",
                        (user_id, origin),
                    )
                    rec("favorites", len(rows), migrated_favorites, ghosts, len(rows) - migrated_favorites)

                if "history" in tbls:
                    rows = lconn.execute("SELECT * FROM history").fetchall()
                    cols = set(rows[0].keys()) if rows else set()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        if removed("history", ck, "canonical_key=?", (ck,)):
                            continue
                        plays = int(r["plays"] or 1) if "plays" in cols else 1
                        raw_key = str(r["file_key"] or "") if "file_key" in cols else ""
                        if not raw_key and "file_id" in cols and r["file_id"]:
                            raw_key = f'f{r["file_id"]}'
                        file_key = map_file_key(ck, raw_key) or ""
                        merge_imported_progress(uconn, user_id, ck, {
                            "position": r["position"], "duration": r["duration"], "played_at": r["played_at"],
                            "finished": r["finished"], "plays": plays, "file_key": file_key,
                        }, now=now)
                    skipped = omitted.get("history", 0)
                    rec("history", len(rows), len(rows) - skipped, ghosts, skipped)

                if "play_progress" in tbls:
                    rows = lconn.execute("SELECT * FROM play_progress").fetchall()
                    ghosts = 0
                    existing_keys = {
                        (r["canonical_key"], r["at"])
                        for r in uconn.execute("SELECT canonical_key, at FROM play_progress WHERE user_id = ?", (user_id,))
                    }
                    mig = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        key = (ck, str(r["at"] or ""))
                        if removed("play_progress", key):
                            continue
                        if key in existing_keys:
                            continue
                        existing_keys.add(key)
                        uconn.execute(
                            "INSERT INTO play_progress(user_id, canonical_key, at, local_date, local_hour, position, duration, src, trusted) "
                            "VALUES(?,?,?,?,?,?,?,?,?)",
                            (
                                user_id, ck, str(r["at"] or now), str(r["local_date"] or ""),
                                int(r["local_hour"] if r["local_hour"] is not None else -1),
                                float(r["position"] or 0), float(r["duration"] or 0),
                                str(r["src"] or "legacy"), int(r["trusted"] if r["trusted"] is not None else 1),
                            ),
                        )
                        mig += 1
                    rec("play_progress", len(rows), mig, ghosts, len(rows) - mig)

                if "watch_later" in tbls:
                    rows = lconn.execute("SELECT metadata_id, created_at FROM watch_later").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        if removed("watch_later", ck):
                            continue
                        uconn.execute(
                            "INSERT OR IGNORE INTO watch_later(user_id, canonical_key, created_at) VALUES(?,?,?)",
                            (user_id, ck, str(r["created_at"] or now)),
                        )
                    skipped = omitted.get("watch_later", 0)
                    rec("watch_later", len(rows), len(rows) - skipped, ghosts, skipped)

                if "user_ratings" in tbls:
                    rows = lconn.execute("SELECT * FROM user_ratings").fetchall()
                    ghosts = migrated = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        if removed("user_ratings", ck, "canonical_key=?", (ck,)):
                            continue
                        stamp = str(r["updated_at"] or "").strip() if "updated_at" in r.keys() else ""
                        try:
                            dt.datetime.fromisoformat(stamp)
                        except ValueError:
                            stamp = ""
                        # As in portable merge, only an actual, later source instant
                        # can replace an existing score. Import time is for inserts only.
                        migrated += uconn.execute(
                            "INSERT INTO user_ratings(user_id, canonical_key, score, updated_at) VALUES(?,?,?,?) "
                            "ON CONFLICT(user_id, canonical_key) DO UPDATE SET "
                            "score=excluded.score, updated_at=excluded.updated_at "
                            "WHERE julianday(?) > julianday(user_ratings.updated_at)",
                            (user_id, ck, int(r["score"] or 0), stamp or now, stamp),
                        ).rowcount
                    rec("user_ratings", len(rows), migrated, ghosts, len(rows) - migrated)

                if "user_comments" in tbls:
                    columns = {r[1] for r in lconn.execute("PRAGMA table_info(user_comments)")}
                    identity = "id" if "id" in columns else "rowid"
                    rows = lconn.execute(
                        f"SELECT {identity} AS legacy_id,metadata_id,body,created_at,updated_at FROM user_comments"
                    ).fetchall()
                    origin = hashlib.sha1(str(paths["user_db"].resolve()).encode("utf-8")).hexdigest()[:12]
                    ghosts = mig = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        body, created = str(r["body"] or ""), str(r["created_at"] or now)
                        updated = str(r["updated_at"] or created)
                        ref = f"legacy:{origin}:note:{int(r['legacy_id'])}"
                        if removed("user_comments", (ck, ref), "canonical_key=? AND client_id=?", (ck, ref)):
                            continue
                        # Claim one exact pre-v16 match. Equal text can be two
                        # separately authored notes. A later edit on this side
                        # must not cause the original text to be inserted again.
                        uconn.execute(
                            "UPDATE user_comments SET client_id=? WHERE id=(SELECT id FROM user_comments "
                            "WHERE user_id=? AND canonical_key=? AND client_id='' AND body=? AND created_at=? "
                            "ORDER BY id LIMIT 1) AND NOT EXISTS(SELECT 1 FROM user_comments "
                            "WHERE user_id=? AND canonical_key=? AND client_id=?)",
                            (ref, user_id, ck, body, created, user_id, ck, ref),
                        )
                        cur = uconn.execute(
                            "INSERT INTO user_comments(user_id,canonical_key,body,created_at,updated_at,client_id) "
                            "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,canonical_key,client_id) WHERE client_id!='' "
                            "DO UPDATE SET body=excluded.body, updated_at=excluded.updated_at "
                            "WHERE excluded.updated_at>user_comments.updated_at",
                            (user_id, ck, body, created, updated, ref),
                        )
                        mig += cur.rowcount
                    rec("user_comments", len(rows), mig, ghosts, len(rows) - mig)

                if "annotations" in tbls:
                    user_db_path = paths["user_db"]
                    source_db_fp = hashlib.sha1(str(user_db_path.resolve()).encode("utf-8")).hexdigest()[:12]
                    cols = {r[1] for r in lconn.execute("PRAGMA table_info(annotations)")}
                    id_col = "id," if "id" in cols else ""
                    fk_col = "file_key" if "file_key" in cols else "'' AS file_key"
                    rows = lconn.execute(
                        f"SELECT rowid AS rowid, {id_col} metadata_id, {fk_col}, t_ms, body, created_at FROM annotations"
                    ).fetchall()
                    ghosts = 0
                    mig = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        row_id = r["id"] if "id" in cols and r["id"] is not None else r["rowid"]
                        source_uid = f"legacy:{source_db_fp}:ann:{row_id}"
                        if removed("annotations", source_uid, "source_uid=?", (source_uid,)):
                            continue
                        raw_fk = str(r["file_key"] or "").strip()[:64]
                        resolved = map_file_key(ck, raw_fk)
                        # Old and current file IDs live in different namespaces. Even
                        # identical numbers are not evidence of a path match.
                        mapped_fk = resolved or raw_fk
                        pending = int(bool(raw_fk) and resolved is None)
                        t_ms, body, created = int(r["t_ms"] or 0), str(r["body"] or ""), str(r["created_at"] or now)
                        # Pre-v10 kept the original key. Claim at most one copy, never
                        # a second one on retry or a row already assigned by the user.
                        cur = uconn.execute(
                            "UPDATE annotations SET source_uid=?, legacy_file_key=?, file_key=?, needs_version_match=? "
                            "WHERE id=(SELECT id FROM annotations WHERE user_id=? AND source_uid='' "
                            "AND canonical_key=? AND file_key=? AND t_ms=? AND body=? AND created_at=? "
                            "ORDER BY id LIMIT 1) AND NOT EXISTS "
                            "(SELECT 1 FROM annotations WHERE user_id=? AND source_uid=?)",
                            (source_uid, raw_fk, mapped_fk, pending, user_id, ck, raw_fk, t_ms, body, created, user_id, source_uid),
                        )
                        if cur.rowcount:
                            continue
                        cur = uconn.execute(
                            "INSERT OR IGNORE INTO annotations(user_id, canonical_key, file_key, t_ms, body, created_at, "
                            "source_uid, legacy_file_key, needs_version_match) VALUES(?,?,?,?,?,?,?,?,?)",
                            (user_id, ck, mapped_fk, t_ms, body, created, source_uid, raw_fk, pending),
                        )
                        if cur.rowcount > 0:
                            mig += 1
                        elif resolved:
                            # A later catalog pass can establish the mapping. Never
                            # overwrite a manual assignment on a subsequent import.
                            uconn.execute(
                                "UPDATE annotations SET file_key=?, needs_version_match=0 "
                                "WHERE user_id=? AND source_uid=? AND canonical_key=? "
                                "AND legacy_file_key=? AND needs_version_match=1",
                                (resolved, user_id, source_uid, ck, raw_fk),
                            )
                    rec("annotations", len(rows), mig, ghosts, len(rows) - mig)

                if "collections" in tbls:
                    crows = lconn.execute("SELECT id, name, created_at FROM collections").fetchall()
                    old_cid_to_new: dict[int, int] = {}
                    for r in crows:
                        cname = str(r["name"] or "").strip()
                        if not cname:
                            continue
                        if removed("collections", r["id"], "name=?", (cname,)):
                            continue
                        uconn.execute(
                            "INSERT OR IGNORE INTO collections(user_id, name, created_at) VALUES(?,?,?)",
                            (user_id, cname, str(r["created_at"] or now)),
                        )
                        nrow = uconn.execute(
                            "SELECT id FROM collections WHERE user_id = ? AND name = ?", (user_id, cname)
                        ).fetchone()
                        if nrow:
                            old_cid_to_new[int(r["id"])] = int(nrow["id"])
                    rec("collections", len(crows), len(old_cid_to_new), 0, len(crows) - len(old_cid_to_new))

                    if "collection_items" in tbls:
                        columns = {col[1] for col in lconn.execute("PRAGMA table_info(collection_items)")}
                        optional = ", ".join(
                            name if name in columns else f"{fallback} AS {name}"
                            for name, fallback in (("start_ms", "0"), ("end_ms", "0"), ("note", "''"))
                        )
                        ci_rows = lconn.execute(
                            f"SELECT collection_id, metadata_id, created_at, {optional} FROM collection_items"
                        ).fetchall()
                        ghosts = 0
                        mig = 0
                        for r in ci_rows:
                            if removed("collection_items", (r["collection_id"], r["metadata_id"], r["start_ms"] or 0)):
                                continue
                            new_cid = old_cid_to_new.get(int(r["collection_id"]))
                            if not new_cid:
                                continue
                            ck, is_g = resolve_ck(r["metadata_id"])
                            ghosts += int(is_g)
                            uconn.execute(
                                "INSERT OR IGNORE INTO collection_items(user_id,collection_id,canonical_key,start_ms,end_ms,note,created_at) "
                                "VALUES(?,?,?,?,?,?,?)",
                                (user_id, new_cid, ck, int(r["start_ms"] or 0), int(r["end_ms"] or 0),
                                 str(r["note"] or ""), str(r["created_at"] or now)),
                            )
                            mig += 1
                        rec("collection_items", len(ci_rows), mig, ghosts, len(ci_rows) - mig)

                if "stream_choice" in tbls:
                    rows = lconn.execute("SELECT metadata_id, file_key, updated_at FROM stream_choice").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        raw_fk = str(r["file_key"] or "").strip()[:64]
                        uconn.execute(
                            "INSERT INTO stream_choice(user_id, canonical_key, file_key, updated_at) VALUES(?,?,?,?) "
                            "ON CONFLICT(user_id, canonical_key) DO UPDATE SET "
                            "file_key=excluded.file_key, updated_at=excluded.updated_at "
                            "WHERE excluded.updated_at >= stream_choice.updated_at",
                            (user_id, ck, map_file_key(ck, raw_fk) or raw_fk, str(r["updated_at"] or now)),
                        )
                    rec("stream_choice", len(rows), len(rows), ghosts)

                if "search_history" in tbls:
                    rows = lconn.execute("SELECT norm, q, hits, created_at, used_at FROM search_history").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT INTO search_history(user_id, norm, q, hits, created_at, used_at) VALUES(?,?,?,?,?,?) "
                            "ON CONFLICT(user_id, norm) DO UPDATE SET hits=MAX(search_history.hits, excluded.hits), "
                            "used_at=MAX(search_history.used_at, excluded.used_at)",
                            (user_id, r["norm"], r["q"], int(r["hits"] or 1), str(r["created_at"] or now), str(r["used_at"] or now)),
                        )
                    rec("search_history", len(rows), len(rows))

                if "search_alias" in tbls:
                    rows = lconn.execute("SELECT alias, kind, target, created_at FROM search_alias").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT OR IGNORE INTO search_alias(user_id, alias, kind, target, created_at) VALUES(?,?,?,?,?)",
                            (user_id, r["alias"], r["kind"], r["target"], str(r["created_at"] or now)),
                        )
                    rec("search_alias", len(rows), len(rows))

                if "name_variant" in tbls:
                    rows = lconn.execute("SELECT alias, kind, target FROM name_variant").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT OR IGNORE INTO name_variant(user_id, alias, kind, target) VALUES(?,?,?,?)",
                            (user_id, r["alias"], r["kind"], r["target"]),
                        )
                    rec("name_variant", len(rows), len(rows))

                # 2. Stats & Taste History
                if "stats_daily" in tbls:
                    rows = lconn.execute("SELECT * FROM stats_daily").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR REPLACE INTO stats_daily(user_id, date, canonical_key, scope, secs, samples, max_pos, duration, finished, version) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (user_id, r["date"], ck, r["scope"], float(r["secs"] or 0), int(r["samples"] or 0),
                             float(r["max_pos"] or 0), float(r["duration"] or 0), int(r["finished"] or 0), int(r["version"] or 0)),
                        )
                    rec("stats_daily", len(rows), len(rows), ghosts)

                if "stats_hour" in tbls:
                    rows = lconn.execute("SELECT * FROM stats_hour").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT OR REPLACE INTO stats_hour(user_id, local_date, local_hour, scope, secs, samples, version) "
                            "VALUES(?,?,?,?,?,?,?)",
                            (user_id, r["local_date"], int(r["local_hour"]), r["scope"], float(r["secs"] or 0),
                             int(r["samples"] or 0), int(r["version"] or 0)),
                        )
                    rec("stats_hour", len(rows), len(rows))

                if "stats_heat" in tbls:
                    rows = lconn.execute("SELECT * FROM stats_heat").fetchall()
                    ghosts = 0
                    for r in rows:
                        mid = int(r["metadata_id"] or 0)
                        if mid == 0:
                            ck, is_g = "ALL", False
                        else:
                            ck, is_g = resolve_ck(mid)
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR REPLACE INTO stats_heat(user_id, local_date, canonical_key, bucket, scope, secs, version) "
                            "VALUES(?,?,?,?,?,?,?)",
                            (user_id, r["local_date"], ck, int(r["bucket"]), r["scope"], float(r["secs"] or 0), int(r["version"] or 0)),
                        )
                    rec("stats_heat", len(rows), len(rows), ghosts)

                if "stats_meta" in tbls:
                    rows = lconn.execute("SELECT key, value FROM stats_meta").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT OR REPLACE INTO stats_meta(user_id, key, value) VALUES(?,?,?)",
                            (user_id, r["key"], r["value"]),
                        )
                    rec("stats_meta", len(rows), len(rows))

                if "tier_snapshot" in tbls:
                    rows = lconn.execute("SELECT * FROM tier_snapshot").fetchall()
                    existing_ts = {
                        (r["created_at"], r["title"])
                        for r in uconn.execute("SELECT created_at, title FROM tier_snapshot WHERE user_id = ?", (user_id,))
                    }
                    mig = 0
                    for r in rows:
                        key = (str(r["created_at"] or ""), str(r["title"] or ""))
                        if key in existing_ts:
                            continue
                        existing_ts.add(key)
                        uconn.execute(
                            "INSERT INTO tier_snapshot(user_id, filters, payload, summary, title, thumbs, created_at, picked) "
                            "VALUES(?,?,?,?,?,?,?,?)",
                            (user_id, r["filters"], r["payload"], r["summary"], str(r["title"] or ""),
                             r["thumbs"], str(r["created_at"] or now), int(r["picked"] or 0)),
                        )
                        mig += 1
                    rec("tier_snapshot", len(rows), mig, 0, len(rows) - mig)

                # 3. Manual Overrides -> auto-convert to locked_fields_json on catalog_items!
                if "meta_override" in tbls:
                    has_wide = any(col[1] == "wide" for col in lconn.execute("PRAGMA table_info(meta_override)"))
                    wide = "wide" if has_wide else "'' AS wide"
                    rows = lconn.execute(f"SELECT metadata_id, fields, cover, {wide}, updated_at FROM meta_override").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        fields_str = str(r["fields"] or "{}")
                        cover = str(r["cover"] or "")
                        local_override = uconn.execute(
                            "SELECT updated_at FROM meta_override WHERE user_id=? AND canonical_key=?", (user_id, ck)
                        ).fetchone()
                        if local_override and (not r["updated_at"] or str(local_override["updated_at"] or "") >= str(r["updated_at"])):
                            continue
                        locked = cconn.execute("SELECT locked_fields_json FROM catalog_items WHERE canonical_key=?", (ck,)).fetchone()
                        if incremental and locked and json.loads(locked["locked_fields_json"] or "[]"):
                            continue
                        uconn.execute(
                            "INSERT OR REPLACE INTO meta_override(user_id, canonical_key, fields_json, cover, wide, updated_at) "
                            "VALUES(?,?,?,?,?,?)",
                            (user_id, ck, fields_str, cover, str(r["wide"] or ""), str(r["updated_at"] or now)),
                        )
                        # Lock edited fields in catalog_items so future scrapes NEVER overwrite them
                        try:
                            fdict = json.loads(fields_str)
                        except Exception:
                            fdict = {}
                        locks = set(fdict.keys()) if isinstance(fdict, dict) else set()
                        if cover:
                            locks.add("poster")
                        crow = cconn.execute(
                            "SELECT id, locked_fields_json FROM catalog_items WHERE canonical_key = ?", (ck,)
                        ).fetchone()
                        if crow and locks:
                            cur_locks = set(json.loads(crow["locked_fields_json"] or "[]"))
                            merged_locks = sorted(cur_locks | locks)
                            updates: dict[str, Any] = {"locked_fields_json": json.dumps(merged_locks, ensure_ascii=False)}
                            col_map = {"title": "title", "plot": "plot", "studio": "studio", "series": "series", "release": "release_date"}
                            for fk, col in col_map.items():
                                if fk in fdict and fdict[fk]:
                                    updates[col] = str(fdict[fk])
                            if "actors" in fdict and isinstance(fdict["actors"], list):
                                updates["actors_json"] = json.dumps(fdict["actors"], ensure_ascii=False)
                            if "tags" in fdict and isinstance(fdict["tags"], list):
                                updates["tags_json"] = json.dumps(fdict["tags"], ensure_ascii=False)
                            if cover:
                                updates["poster_path"] = cover
                            set_sql = ", ".join(f"{k} = ?" for k in updates)
                            cconn.execute(f"UPDATE catalog_items SET {set_sql} WHERE id = ?", (*updates.values(), crow["id"]))
                    rec("meta_override", len(rows), len(rows), ghosts)

                if "cover_override" in tbls:
                    has_wide = any(col[1] == "wide" for col in lconn.execute("PRAGMA table_info(cover_override)"))
                    wide = "wide" if has_wide else "'' AS wide"
                    rows = lconn.execute(f"SELECT kind, key, url, {wide}, updated_at FROM cover_override").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT OR REPLACE INTO cover_override(user_id, kind, key, url, wide, updated_at) VALUES(?,?,?,?,?,?)",
                            (user_id, r["kind"], r["key"], r["url"], str(r["wide"] or ""), str(r["updated_at"] or now)),
                        )
                    rec("cover_override", len(rows), len(rows))

                if "temp_cover" in tbls:
                    rows = lconn.execute("SELECT metadata_id, file_id, ms, ready, updated_at FROM temp_cover").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR REPLACE INTO temp_cover(user_id, canonical_key, file_id, ms, ready, updated_at) VALUES(?,?,?,?,?,?)",
                            (user_id, ck, int(r["file_id"] or 0), int(r["ms"] or 0), int(r["ready"] or 0), str(r["updated_at"] or now)),
                        )
                    rec("temp_cover", len(rows), len(rows), ghosts)

                for ftbl, extra_col in (("facet_hidden", "created_at"), ("facet_rating", "updated_at")):
                    if ftbl in tbls:
                        rows = lconn.execute(f"SELECT * FROM {ftbl}").fetchall()
                        for r in rows:
                            raw_fid = r["facet_id"]
                            fkind = str(r["kind"] or "")
                            fkey = str(raw_fid)
                            try:
                                resolved_nm = facet_id_to_name.get((fkind, int(raw_fid)))
                                if resolved_nm:
                                    fkey = resolved_nm
                            except (TypeError, ValueError):
                                pass
                            if ftbl == "facet_hidden":
                                uconn.execute(
                                    "INSERT OR IGNORE INTO facet_hidden(user_id, kind, facet_key, created_at) VALUES(?,?,?,?)",
                                    (user_id, fkind, fkey, str(r["created_at"] or now)),
                                )
                            else:
                                uconn.execute(
                                    "INSERT OR REPLACE INTO facet_rating(user_id, kind, facet_key, stars, updated_at) VALUES(?,?,?,?,?)",
                                    (user_id, fkind, fkey, int(r["stars"] or 0), str(r["updated_at"] or now)),
                                )
                        rec(ftbl, len(rows), len(rows))

                if "actor_favorites" in tbls:
                    rows = lconn.execute("SELECT actor_id, created_at FROM actor_favorites").fetchall()
                    for r in rows:
                        akey = actor_id_to_name.get(int(r["actor_id"]), f"actor:{r['actor_id']}")
                        if removed("actor_favorites", akey):
                            continue
                        uconn.execute(
                            "INSERT OR IGNORE INTO actor_favorites(user_id, actor_key, created_at) VALUES(?,?,?)",
                            (user_id, akey, str(r["created_at"] or now)),
                        )
                    skipped = omitted.get("actor_favorites", 0)
                    rec("actor_favorites", len(rows), len(rows) - skipped, 0, skipped)

                if "actor_gallery" in tbls:
                    rows = lconn.execute("SELECT actor_id, url, created_at FROM actor_gallery").fetchall()
                    for r in rows:
                        akey = actor_id_to_name.get(int(r["actor_id"]), f"actor:{r['actor_id']}")
                        uconn.execute(
                            "INSERT OR IGNORE INTO actor_gallery(user_id, actor_key, url, created_at) VALUES(?,?,?,?)",
                            (user_id, akey, r["url"], str(r["created_at"] or now)),
                        )
                    rec("actor_gallery", len(rows), len(rows))

                if "still_likes" in tbls:
                    rows = lconn.execute("SELECT metadata_id, url, ratio, created_at FROM still_likes").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        url = str(r["url"] or "")
                        link = re.fullmatch(r"/api/user/highlights/pick/(\d+)/(\d+)\.jpg(?:\?.*)?", url)
                        if link:
                            mapped = legacy_file_id_to_source_id.get((ck, int(link[1])))
                            if mapped:
                                url = f"/api/user/highlights/pick/{mapped}/{link[2]}.jpg"
                            else:
                                # Unresolved IDs must not point to an unrelated current picture.
                                url = f"legacy:pick:{int(link[1])}:{int(link[2])}"
                        uconn.execute(
                            "INSERT OR IGNORE INTO still_likes(user_id, canonical_key, url, ratio, created_at) VALUES(?,?,?,?,?)",
                            (user_id, ck, url, float(r["ratio"] or 0), str(r["created_at"] or now)),
                        )
                    rec("still_likes", len(rows), len(rows), ghosts)

                if "frame_picks" in tbls:
                    rows = lconn.execute("SELECT metadata_id, file_id, ms, strong, created_at FROM frame_picks").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        legacy_id = abs(int(r["file_id"] or 0))
                        ms = int(r["ms"] or 0)
                        # Negative IDs never select a source. Two unmapped observations at
                        # the same time must remain distinct without adopting a current ID.
                        sid = legacy_file_id_to_source_id.get((ck, legacy_id), -legacy_id)
                        if sid > 0:
                            uconn.execute(
                                "UPDATE OR IGNORE frame_picks SET file_id=? WHERE user_id=? AND canonical_key=? "
                                "AND file_id=? AND legacy_file_id=? AND ms=?",
                                (sid, user_id, ck, -legacy_id, legacy_id, ms),
                            )
                        uconn.execute(
                            "INSERT OR IGNORE INTO frame_picks(user_id,canonical_key,file_id,ms,strong,created_at,legacy_file_id) "
                            "VALUES(?,?,?,?,?,?,?)",
                            (user_id, ck, sid, ms, int(r["strong"] or 0), str(r["created_at"] or now), legacy_id),
                        )
                    rec("frame_picks", len(rows), len(rows), ghosts)

                # 4. Subtitle tables
                if "subtitle_choice" in tbls:
                    rows = lconn.execute("SELECT item_id, subtitle_id, updated_at FROM subtitle_choice").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["item_id"])
                        ghosts += int(is_g)
                        if removed("subtitle_choice", ck, "canonical_key=?", (ck,)):
                            continue
                        uconn.execute(
                            "INSERT INTO subtitle_choice(user_id, canonical_key, subtitle_id, updated_at) VALUES(?,?,?,?) "
                            "ON CONFLICT(user_id,canonical_key) DO UPDATE SET subtitle_id=excluded.subtitle_id, updated_at=excluded.updated_at "
                            "WHERE subtitle_choice.subtitle_id != '' AND excluded.updated_at > subtitle_choice.updated_at",
                            (user_id, ck, str(r["subtitle_id"]), str(r["updated_at"] or now)),
                        )
                    skipped = omitted.get("subtitle_choice", 0)
                    rec("subtitle_choice", len(rows), len(rows) - skipped, ghosts, skipped)

                self._migrate_subtitle_tables(lconn, uconn, tbls, resolve_ck, rec, now)

                # 5. AI Experience Assets (lossless pass-through)
                self._migrate_ai_tables(lconn, uconn, tbls, resolve_ck, rec, now, user_id)

                # 7. Legacy self private extensions
                if "pending_pick" in tbls:
                    rows = lconn.execute("SELECT * FROM pending_pick").fetchall()
                    cols = set(rows[0].keys()) if rows else set()
                    tomb_n = 0
                    pool_n = 0
                    for r in rows:
                        raw_num = str(r["number"] or "") if "number" in cols else str(r["id"])
                        ck = normalize_number(raw_num) or raw_num
                        state = str(r["state"] or "new") if "state" in cols else "new"
                        source = str(r["source"] or "legacy_pending") if "source" in cols else "legacy_pending"
                        meta_j = str(r["meta_json"] or "{}") if "meta_json" in cols else "{}"
                        created = str(r["created_at"] or now) if "created_at" in cols else now
                        updated = str(r["updated_at"] or created) if "updated_at" in cols else now
                        if state == "skipped":
                            uconn.execute(
                                "INSERT OR IGNORE INTO tombstone_ledger(user_id, canonical_key, reason, source, created_at) "
                                "VALUES(?, ?, 'legacy_skipped', ?, ?)",
                                (user_id, ck, source, created),
                            )
                            tomb_n += 1
                        else:
                            dec_map = {"new": "pending", "submitted": "wanted", "done": "fulfilled"}
                            uconn.execute(
                                "INSERT OR REPLACE INTO subscription_pool_items(user_id, canonical_key, channel, decision, meta_json, created_at, updated_at) "
                                "VALUES(?, ?, 'legacy_pending', ?, ?, ?, ?)",
                                (user_id, ck, dec_map.get(state, "pending"), meta_j, created, updated),
                            )
                            pool_n += 1
                    rec("pending_pick", len(rows), pool_n + tomb_n)

                for ext_name, ext_table in LEGACY_EXT_STAGING_TABLES:
                    if ext_table in tbls:
                        rows = lconn.execute(f"SELECT * FROM {ext_table}").fetchall()
                        for idx, r in enumerate(rows):
                            d = dict(r)
                            rkey = str(d.get("id") or d.get("metadata_id") or d.get("number") or idx)
                            uconn.execute(
                                "INSERT OR REPLACE INTO legacy_ext_records(ext_name, table_name, record_key, payload_json, migrated_at) "
                                "VALUES(?,?,?,?,?)",
                                (ext_name, ext_table, rkey, json.dumps(d, ensure_ascii=False), now),
                            )
                        rec(ext_table, len(rows), len(rows))

                # 8. Performance caches: img_dims & name_pinyin
                if "img_dims" in tbls:
                    icols = {r[1] for r in lconn.execute("PRAGMA table_info(img_dims)")}
                    if {"url", "w", "h"}.issubset(icols):
                        irows = lconn.execute("SELECT url, w, h, updated_at FROM img_dims" if "updated_at" in icols else "SELECT url, w, h, '' AS updated_at FROM img_dims").fetchall()
                        uconn.executemany(
                            "INSERT OR IGNORE INTO img_dims(url, w, h, updated_at) VALUES(?,?,?,?)",
                            [(str(r["url"]), int(r["w"] or 0), int(r["h"] or 0), str(r["updated_at"] or now)) for r in irows if r["url"]],
                        )
                        rec("img_dims", len(irows), len(irows))

                if "name_pinyin" in tbls:
                    pcols = {r[1] for r in lconn.execute("PRAGMA table_info(name_pinyin)")}
                    if {"kind", "name"}.issubset(pcols):
                        prows = lconn.execute("SELECT kind, name, initials, pinyin FROM name_pinyin").fetchall()
                        uconn.executemany(
                            "INSERT OR IGNORE INTO name_pinyin(kind, name, initials, pinyin) VALUES(?,?,?,?)",
                            [(str(r["kind"]), str(r["name"]), str(r["initials"] or ""), str(r["pinyin"] or "")) for r in prows if r["name"]],
                        )
                        rec("name_pinyin", len(prows), len(prows))

            # 9. Sync facet/actor is_favorite flags from legacy amane.db into user.db
            if paths.get("amane_db") and paths["amane_db"].is_file():
                try:
                    with open_legacy_ro(paths["amane_db"]) as aconn, self.db.user_db() as uconn:
                        atbls = {r[0] for r in aconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                        ff_migrated = 0
                        for tbl_name, fkind in (
                            ("directors", "director"),
                            ("studios", "studio"),
                            ("series", "series"),
                            ("tags", "tag"),
                            ("publishers", "publisher"),
                        ):
                            if tbl_name not in atbls:
                                continue
                            acols = {r[1] for r in aconn.execute(f'PRAGMA table_info("{tbl_name}")')}
                            if "is_favorite" not in acols or "name" not in acols:
                                continue
                            fnames = [
                                str(r["name"]).strip()
                                for r in aconn.execute(f'SELECT name FROM "{tbl_name}" WHERE is_favorite != 0 AND is_favorite IS NOT NULL')
                                if str(r["name"] or "").strip()
                            ]
                            if not fnames:
                                continue
                            akey = f"facet_favorites:{user_id}:{fkind}"
                            cur_row = uconn.execute("SELECT value_json FROM app_settings WHERE key = ?", (akey,)).fetchone()
                            cur_set = set(json.loads(cur_row["value_json"] or "[]")) if cur_row else set()
                            cur_set.update(fnames)
                            uconn.execute(
                                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) VALUES(?,?,0,?)",
                                (akey, json.dumps(sorted(cur_set), ensure_ascii=False), now),
                            )
                            ff_migrated += len(fnames)
                        if ff_migrated > 0:
                            rec("amane_facet_favorites", ff_migrated, ff_migrated)
                        if "actors" in atbls:
                            acols = {r[1] for r in aconn.execute("PRAGMA table_info(actors)")}
                            if "is_favorite" in acols and "name" in acols:
                                afavs = [
                                    str(r["name"]).strip()
                                    for r in aconn.execute("SELECT name FROM actors WHERE is_favorite != 0 AND is_favorite IS NOT NULL")
                                    if str(r["name"] or "").strip()
                                ]
                                for anm in afavs:
                                    if removed("actor_favorites", anm):
                                        continue
                                    uconn.execute(
                                        "INSERT OR IGNORE INTO actor_favorites(user_id, actor_key, created_at) VALUES(?,?,?)",
                                        (user_id, anm, now),
                                    )
                                if afavs:
                                    rec("amane_actor_favorites", len(afavs), len(afavs))
                except Exception:
                    pass
            user_mig_total = sum(v.get("migrated", 0) for k, v in reconciliation.items() if k != "translations_backfill")
            self._set_stage(
                "user_db", "done", f"已搬运 {user_mig_total:,} 条个人与 AI 记录",
                receipt={k: v for k, v in reconciliation.items() if k != "translations_backfill"},
            )
        else:
            self._set_stage("user_db", "skipped", "未检测到旧版个人数据库", receipt={})

        # If catalog stage was skipped on resume & smart mode requested, gather referenced resource paths from catalog.db
        if eff_res_mode in ("referenced_only", "smart_webp") and not referenced_all_rels:
            res_prefix = str((self.assets_dir / "resources")).replace("\\", "/").rstrip("/") + "/"
            with self.db.catalog_db() as cconn:
                for row in cconn.execute("SELECT poster_path, fanart_path, extrafanart_json FROM catalog_items"):
                    for val in (row["poster_path"], row["fanart_path"]):
                        s = str(val or "").replace("\\", "/")
                        if s.startswith(res_prefix):
                            rel = s[len(res_prefix):].lstrip("/")
                            referenced_resource_rels.add(rel)
                            referenced_all_rels.add(rel)
                    if eff_res_mode == "smart_webp":
                        try:
                            for su in json.loads(row["extrafanart_json"] or "[]"):
                                s = str(su or "").replace("\\", "/")
                                if s.startswith(res_prefix):
                                    referenced_all_rels.add(s[len(res_prefix):].lstrip("/"))
                        except Exception:
                            pass

        # Disk assets migration (subtitles, photos, resources, highlights scores.json)
        self._check_cancelled()
        if "disk_assets" in skip_set:
            skipped_stages_applied.append("disk_assets")
            files_summary = {"skipped_by_resume": {"migrated_files": 0, "skipped_existing": 0, "bytes": 0}}
            self._set_stage("disk_assets", "done", "已完成（断点续传跳过）")
        else:
            self._set_stage("disk_assets", "running")
            self._set_progress(phase="disk_assets", phase_label="正在搬运外挂字幕、演员写真与高清 WebP 图库…", percent=62, force_persist=True)
            files_summary = self._migrate_disk_assets(
                paths,
                id_to_ck,
                link_mode,
                now,
                include_resources=(eff_res_mode != "skip"),
                resources_mode=eff_res_mode,
                referenced_resource_rels=(referenced_all_rels if eff_res_mode == "smart_webp" else referenced_resource_rels),
                skip_resource_shards=skip_shards, user_id=user_id,
            )
            total_copied_f = sum(int(v.get("migrated_files") or 0) for v in files_summary.values())
            total_skipped_f = sum(int(v.get("skipped_existing") or 0) for v in files_summary.values())
            res_note = (
                "（已按极速模式跳过旧图包）"
                if eff_res_mode == "skip"
                else (
                    "（一步直转高清 WebP · 已自动跳过孤图与多源重复图）"
                    if eff_res_mode == "smart_webp"
                    else ("（仅搬核心海报）" if eff_res_mode == "referenced_only" else "")
                )
            )
            self._set_stage(
                "disk_assets",
                "done",
                f"新增 {total_copied_f:,} 份 · 跳过已存在 {total_skipped_f:,} 份{res_note}",
            )
        with self.db.user_db() as uconn:
            self._relink_migrated_stills(uconn)
        self._set_progress(phase="done", phase_label="迁移完成", percent=100, eta_sec=0.0, detail="", force_persist=True)

        return {
            "ok": True,
            "mode": "incremental" if incremental else "full",
            "link_mode": link_mode,
            "include_resources": eff_res_mode != "skip",
            "resources_mode": eff_res_mode,
            "skipped_stages": skipped_stages_applied,
            **({"missing_receipt_stages": missing_receipts} if missing_receipts else {}),
            "catalog": catalog_summary,
            "catalog_items": catalog_summary["items_imported"],
            "reconciliation": reconciliation,
            "files": files_summary,
            "completed_at": utc_now_iso(),
        }

    def migrate_user_db_incremental(
        self, user_db_path: Path, amane_db_path: Path | None = None, *, user_id: int = 1,
    ) -> dict[str, Any]:
        """Replay subtitle and AI data only. Never run catalog import, overrides or asset copies."""
        with self.db.catalog_db() as catalog:
            keys = {int(mid): ck for mid, ck in catalog.execute(
                "SELECT legacy_metadata_id, canonical_key FROM catalog_items WHERE legacy_metadata_id IS NOT NULL"
            )}
            if amane_db_path:
                with open_legacy_ro(Path(amane_db_path)) as source:
                    cols = {r[1] for r in source.execute("PRAGMA table_info(metadata)")}
                    if "id" in cols:
                        for row in source.execute("SELECT " + ", ".join(
                            col for col in ("id", "canonical_key", "number") if col in cols
                        ) + " FROM metadata"):
                            d = dict(row)
                            mid = int(d["id"])
                            ck = d.get("canonical_key") or normalize_number(d.get("number") or "") or f"LEGACY-ID-{mid}"
                            keys.setdefault(mid, ck)

        missing: set[str] = set()

        def resolve_ck(mid: Any) -> tuple[str, bool]:
            if mid is None or not str(mid).strip():
                return "", True
            ck, ghost = _resolve_legacy_ck(keys, mid)
            if ghost:
                missing.add(str(mid))
            return ck, ghost

        receipt = {}

        def rec(table, source_n, migrated_n, ghost_n=0, skipped_n=0):
            receipt[table] = {"source": source_n, "migrated": migrated_n,
                              "ghost_retained": ghost_n, "skipped": skipped_n}

        now = utc_now_iso()
        with open_legacy_ro(Path(user_db_path)) as src, self.db.user_db() as dst:
            tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self._migrate_subtitle_tables(src, dst, tables, resolve_ck, rec, now)
            # This repair pass must not replay unrelated radar, actor, palette or usage history.
            repair_tables = tables & {
                "media_plot_meta", "media_chapters", "plot_tags", "plot_tag_aliases", "media_plot_tags",
                "story_scripts", "story_scripts_v2", "still_attrs", "still_embeddings", "visual_channels",
            }
            self._migrate_ai_tables(src, dst, repair_tables, resolve_ck, rec, now, user_id)
        return {"ok": True, "mode": "incremental", "mapped_ids": len(keys),
                "unresolved_ids": len(missing), "reconciliation": receipt}

    @staticmethod
    def _migrate_subtitle_tables(lconn, uconn, tbls, resolve_ck, rec, now):
        for table in ("subtitle_item", "subtitle_owned", "subtitle_version"):
            if table not in tbls:
                continue
            source = migrated = ghosts = 0
            if table == "subtitle_version":
                # Two actions can share the same timestamp. Keep their multiplicity across reruns.
                seen = Counter(tuple(r) for r in uconn.execute(
                    "SELECT canonical_key, filename, source, provider, sid, action, created_at FROM subtitle_version"
                ))
            for row in lconn.execute(f"SELECT * FROM {table}"):
                source += 1
                d = dict(row)
                ck = str(d.get("canonical_key") or "").strip()
                if not ck:
                    ck, ghost = resolve_ck(d.get("item_id"))
                    ghosts += int(ghost)
                if not ck:
                    continue
                created = str(d.get("created_at") or d.get("updated_at") or "")
                if table == "subtitle_item":
                    cur = uconn.execute(
                        "INSERT OR IGNORE INTO subtitle_item(subtitle_id, canonical_key, created_at) VALUES(?,?,?)",
                        (str(d["subtitle_id"]), ck, created or now),
                    )
                elif table == "subtitle_owned":
                    cur = uconn.execute(
                        "INSERT OR IGNORE INTO subtitle_owned(canonical_key, filename, source, provider, analysis_only, created_at) "
                        "VALUES(?,?,?,?,?,?)",
                        (ck, d["filename"], d.get("source") or "", d.get("provider") or "",
                         int(d.get("analysis_only") or 0), created or now),
                    )
                else:
                    key = (ck, *(str(d.get(k) or "") for k in ("filename", "source", "provider", "sid", "action")), created)
                    if seen[key]:
                        seen[key] -= 1
                        continue
                    cur = uconn.execute(
                        "INSERT INTO subtitle_version(canonical_key, filename, source, provider, sid, action, created_at) "
                        "VALUES(?,?,?,?,?,?,?)", key,
                    )
                migrated += cur.rowcount
            rec(table, source, migrated, ghosts, source - migrated)

    @staticmethod
    def _migrate_normalized_chapters(lconn, uconn, tbls, columns, resolve_ck, rec, now):
        meta = {}
        if "media_plot_meta" in tbls:
            meta = {row["metadata_id"]: dict(row) for row in lconn.execute("SELECT * FROM media_plot_meta")}
        fields = ("idx", "start_ms", "end_ms", "kind", "title", "detail", "quote_line",
                  "quote_ms", "quote_text", "spoiler", "thumb_ms")
        total = migrated = ghosts = 0

        def save(mid, chapters):
            nonlocal total, migrated, ghosts
            total += 1
            d = meta.pop(mid, {})
            if mid is None or not str(mid).strip():
                return
            ck, ghost = resolve_ck(mid)
            if not ck:
                return
            ghosts += int(ghost)
            status = d.get("status") or "ok"
            sha, ver = d.get("subtitle_sha256") or "", d.get("prompt_ver") or "v1"
            # Older imports created an empty v1 placeholder with a fresh timestamp.
            # Repair it in place if the actual version does not already exist.
            if sha or ver != "v1":
                uconn.execute(
                    "UPDATE OR IGNORE media_chapters SET subtitle_sha256=?, prompt_ver=? "
                    "WHERE canonical_key=? AND subtitle_sha256='' AND prompt_ver='v1' AND summary='' "
                    "AND trim(chapters_json) IN ('','[]') AND status='ok'", (sha, ver, ck),
                )
            cur = uconn.execute(
                "INSERT INTO media_chapters(canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(canonical_key, subtitle_sha256, prompt_ver) DO UPDATE SET "
                "summary=excluded.summary, chapters_json=excluded.chapters_json, status=excluded.status, updated_at=excluded.updated_at "
                "WHERE trim(media_chapters.chapters_json) IN ('','[]','null') AND "
                "(excluded.chapters_json!='[]' OR (media_chapters.summary='' AND "
                "(excluded.summary!='' OR media_chapters.status!=excluded.status)))",
                (ck, sha, ver, d.get("summary") or "", json.dumps(chapters, ensure_ascii=False),
                 "ok" if status == "done" else status, d.get("updated_at") or now),
            )
            migrated += cur.rowcount

        if columns:
            order = ", ".join(k for k in ("metadata_id", "idx", "id") if k in columns)
            rows = lconn.execute(f"SELECT * FROM media_chapters ORDER BY {order}")
            for mid, group in groupby(rows, key=lambda row: row["metadata_id"]):
                if "chapters_json" in columns:
                    row = dict(next(group))
                    meta[mid] = {**row, **meta.get(mid, {})}
                    save(mid, json.loads(row.get("chapters_json") or "[]"))
                else:
                    save(mid, [{k: row[k] if k in columns else None for k in fields} for row in group])
        for mid in list(meta):
            save(mid, [])
        rec("media_chapters", total, migrated, ghosts, total - migrated)

    def _local_still_ref(self, ref: str) -> str:
        if ref.lower().startswith(("http://", "https://")):
            return ref
        path = unquote(ref.split("?", 1)[0]).replace("\\", "/")
        if path.startswith("file://"):
            local = Path(path[7:])
            if local.is_absolute() and local.is_relative_to(self.assets_dir) and ".." not in local.parts:
                if local.is_file() and local.resolve().is_relative_to(self.assets_dir.resolve()):
                    return local.as_posix()
        if "/resources/" in path:
            rel = path.split("/resources/", 1)[1]
        elif path.startswith("file://"):
            rel = path[7:].lstrip("/")
        else:
            return ref
        root = self.assets_dir / "resources"
        if not rel or ":" in rel or ".." in Path(rel).parts or rel.startswith("/"):
            return ref
        target = root / rel
        if target == root or not target.name:
            return ref
        for candidate in (target.with_suffix(".webp"), target):
            if candidate.is_file() and candidate.resolve().is_relative_to(root.resolve()):
                return candidate.as_posix()
        return ref

    def _relink_migrated_stills(self, uconn: sqlite3.Connection) -> None:
        # Asset copying/transcoding runs after the AI tables. Keep vector keys in sync.
        rows = uconn.execute(
            "SELECT canonical_key, still_ref FROM still_attrs WHERE still_ref LIKE 'file://%' "
            "OR still_ref LIKE '/resources/%' OR still_ref LIKE '/api/resources/%'"
        ).fetchall()
        for ck, ref in rows:
            local = self._local_still_ref(ref)
            if local != ref:
                for table in ("still_attrs", "still_embeddings"):
                    uconn.execute(
                        f"UPDATE OR IGNORE {table} SET still_ref=? WHERE canonical_key=? AND still_ref=?",
                        (local, ck, ref),
                    )

    def _migrate_ai_tables(
        self,
        lconn: sqlite3.Connection,
        uconn: sqlite3.Connection,
        tbls: set[str],
        resolve_ck: Any,
        rec: Any,
        now: str,
        user_id: int,
    ) -> None:
        from server.ai.subtitles import consolidate_plot_tag_synonyms

        with self.db.catalog_db() as catalog:
            has_catalog = catalog.execute("SELECT 1 FROM catalog_items LIMIT 1").fetchone() is not None
            valid_legacy = {r[0] for r in catalog.execute(
                "SELECT canonical_key FROM catalog_items WHERE canonical_key GLOB 'LEGACY-ID-*'"
            )}

        def orphan(ck: str) -> bool:
            return has_catalog and ck.startswith("LEGACY-ID-") and ck not in valid_legacy

        def chapter_key(mid: Any) -> tuple[str, bool]:
            ck, ghost = resolve_ck(mid)
            return ("" if orphan(ck) else ck), ghost

        if "media_palettes" in tbls:
            rows = lconn.execute("SELECT * FROM media_palettes").fetchall()
            for r in rows:
                d = dict(r)
                ck = str(d.get("canonical_key") or "")
                if not ck:
                    ck, _ = resolve_ck(d.get("metadata_id"))
                uconn.execute(
                    "INSERT OR REPLACE INTO media_palettes(canonical_key, dominant, secondary, muted_bg, glow, on_dominant, updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (ck, str(d.get("dominant") or "#D95382"), str(d.get("secondary") or "#F28CB0"),
                     str(d.get("muted_bg") or "#161215"), str(d.get("glow") or "#D95382"),
                     str(d.get("on_dominant") or "#FFFFFF"), str(d.get("updated_at") or now)),
                )
            rec("media_palettes", len(rows), len(rows))

        columns = {r[1] for r in lconn.execute("PRAGMA table_info(media_chapters)")}
        normalized = "metadata_id" in columns and ("media_plot_meta" in tbls or "chapters_json" not in columns)
        if normalized or (not columns and "media_plot_meta" in tbls):
            self._migrate_normalized_chapters(lconn, uconn, tbls, columns, chapter_key, rec, now)
        elif "media_chapters" in tbls:
            rows = lconn.execute("SELECT * FROM media_chapters").fetchall()
            migrated = 0
            for r in rows:
                d = dict(r)
                ck = str(d.get("canonical_key") or "").strip()
                if not ck:
                    ck, _ = resolve_ck(d.get("metadata_id", d.get("item_id")))
                if not ck or orphan(ck):
                    continue
                migrated += uconn.execute(
                    "INSERT OR IGNORE INTO media_chapters(canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (ck, str(d.get("subtitle_sha256") or ""), str(d.get("prompt_ver") or "v1"),
                     str(d.get("summary") or ""), str(d.get("chapters_json") or "[]"),
                     str(d.get("status") or "ok"), str(d.get("updated_at") or now)),
                ).rowcount
            rec("media_chapters", len(rows), migrated, 0, len(rows) - migrated)

        def media_key(d):
            key = str(d.get("canonical_key") or "").strip()
            mid = d.get("metadata_id", d.get("item_id"))
            return key or (resolve_ck(mid)[0] if mid is not None else "")

        tag_id_to_name = {}
        if "plot_tags" in tbls:
            rows = lconn.execute("SELECT * FROM plot_tags").fetchall()
            migrated = 0
            for r in rows:
                d = dict(r)
                name = str(d.get("name") or "").strip()
                if not name:
                    continue
                if d.get("id") is not None:
                    tag_id_to_name[int(d["id"])] = name
                count = int(d["hit_count"] if d.get("hit_count") is not None else d.get("count") or 0)
                migrated += uconn.execute(
                    "INSERT INTO plot_tags(name, status, hit_count, created_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(name) DO UPDATE SET hit_count=excluded.hit_count, created_at=excluded.created_at "
                    "WHERE plot_tags.hit_count=0 AND excluded.hit_count>0",
                    (name, d.get("status") or "seed", count, d.get("created_at") or d.get("updated_at") or now),
                ).rowcount
            rec("plot_tags", len(rows), migrated, 0, len(rows) - migrated)

        if "plot_tag_aliases" in tbls:
            rows = lconn.execute("SELECT * FROM plot_tag_aliases").fetchall()
            migrated = 0
            for r in rows:
                d = dict(r)
                alias = str(d.get("alias") or "").strip()
                target = str(d.get("target") or d.get("canonical") or "").strip()
                if not alias or not target:
                    continue
                migrated += uconn.execute(
                    "INSERT INTO plot_tag_aliases(alias, target, created_at) VALUES(?,?,?) "
                    "ON CONFLICT(alias) DO UPDATE SET target=excluded.target WHERE trim(plot_tag_aliases.target)=''",
                    (alias, target, d.get("created_at") or d.get("updated_at") or now),
                ).rowcount
            rec("plot_tag_aliases", len(rows), migrated, 0, len(rows) - migrated)

        if "media_plot_tags" in tbls:
            total = migrated = 0
            for r in lconn.execute("SELECT * FROM media_plot_tags"):
                total += 1
                d = dict(r)
                ck = media_key(d)
                name = str(d.get("tag_name") or "").strip()
                if not name and d.get("tag_id") is not None:
                    try:
                        name = tag_id_to_name.get(int(d["tag_id"]), "")
                    except (TypeError, ValueError):
                        continue
                if not ck or orphan(ck) or not name:
                    continue
                migrated += uconn.execute(
                    "INSERT OR IGNORE INTO media_plot_tags(canonical_key, tag_name, confidence, created_at) VALUES(?,?,?,?)",
                    (ck, name, float(d["confidence"] if d.get("confidence") is not None else 1.0),
                     d.get("created_at") or d.get("updated_at") or now),
                ).rowcount
            rec("media_plot_tags", total, migrated, 0, total - migrated)

        for table in ("media_plot_tags", "media_chapters", "still_attrs"):
            stale = [
                (r[0],) for r in uconn.execute(
                    f"SELECT DISTINCT canonical_key FROM {table} WHERE canonical_key GLOB 'LEGACY-ID-*'"
                ) if orphan(r[0])
            ]
            if stale:
                uconn.executemany(f"DELETE FROM {table} WHERE canonical_key=?", stale)

        consolidate_plot_tag_synonyms(uconn)

        # Prefer v2 on style collisions. Pages remain an array for story-mode clients.
        for table in ("story_scripts_v2", "story_scripts"):
            if table not in tbls:
                continue
            total = migrated = 0
            for r in lconn.execute(f"SELECT * FROM {table}"):
                total += 1
                d = dict(r)
                ck = media_key(d)
                if not ck:
                    continue
                raw = d.get("pages_json") or "[]"
                title = str(d.get("story_title") or "").strip()
                if title:
                    try:
                        pages = json.loads(raw)
                    except (ValueError, TypeError):
                        pages = None
                    if isinstance(pages, list) and pages and all(isinstance(page, dict) for page in pages):
                        pages[0].setdefault("_story_title", title)
                        raw = json.dumps(pages, ensure_ascii=False)
                migrated += uconn.execute(
                    "INSERT INTO story_scripts(canonical_key, style, pages_json, updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(canonical_key, style) DO UPDATE SET pages_json=excluded.pages_json, updated_at=excluded.updated_at "
                    "WHERE trim(story_scripts.pages_json) IN ('','[]') AND excluded.pages_json!='[]'",
                    (ck, d.get("style") or "default", raw, d.get("updated_at") or now),
                ).rowcount
            rec(table, total, migrated, 0, total - migrated)

        if "llm_usage_log" in tbls:
            rows = lconn.execute("SELECT * FROM llm_usage_log").fetchall()
            existing_llm = {
                (r["task_type"], r["model"], int(r["tok_in"] or 0), int(r["tok_out"] or 0), r["created_at"], r["note"])
                for r in uconn.execute("SELECT task_type, model, tok_in, tok_out, created_at, note FROM llm_usage_log")
            }
            mig = 0
            for r in rows:
                d = dict(r)
                t_type = str(d.get("task_type") or "legacy")
                mdl = str(d.get("model") or "")
                tin = int(d.get("tok_in") or 0)
                tout = int(d.get("tok_out") or 0)
                note_s = str(d.get("note") or "")
                cat_s = str(d.get("created_at") or now)
                key = (t_type, mdl, tin, tout, cat_s, note_s)
                if key in existing_llm:
                    continue
                existing_llm.add(key)
                uconn.execute(
                    "INSERT INTO llm_usage_log(task_type, model, tok_in, tok_out, cost, status, note, created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (t_type, mdl, tin, tout, float(d.get("cost") or 0.0), str(d.get("status") or "ok"), note_s, cat_s),
                )
                mig += 1
            rec("llm_usage_log", len(rows), mig, 0, len(rows) - mig)

        def still_owner(d):
            ck = media_key(d)
            mid = d.get("metadata_id", d.get("item_id"))
            if d.get("canonical_key") and mid is not None:
                mapped, unresolved = resolve_ck(mid)
                if not unresolved and mapped != ck:
                    return ""
            return ck

        if "still_embeddings" in tbls:
            total = migrated = 0
            for r in lconn.execute("SELECT * FROM still_embeddings"):
                total += 1
                d = dict(r)
                ck = still_owner(d)
                ref = str(d.get("still_ref") or "")
                if not ck or not ref.strip():
                    continue
                migrated += uconn.execute(
                    "INSERT OR IGNORE INTO still_embeddings(canonical_key, still_ref, model, vector_blob, updated_at) VALUES(?,?,?,?,?)",
                    (ck, self._local_still_ref(ref), str(d.get("model") or ""), d.get("vector_blob"), str(d.get("updated_at") or now)),
                ).rowcount
            rec("still_embeddings", total, migrated, 0, total - migrated)

        if "still_attrs" in tbls:
            total = migrated = 0
            for r in lconn.execute("SELECT * FROM still_attrs"):
                total += 1
                d = dict(r)
                ck = still_owner(d)
                ref = str(d.get("still_ref") or d.get("still_key") or d.get("url") or "")
                if not ck or orphan(ck) or not ref.strip():
                    continue
                ref = self._local_still_ref(ref)
                updated = d.get("updated_at") or now
                raw = d.get("attrs_json")
                if not raw:
                    attrs = {k: d.get(k) for k in ("url", "clean_score", "mood_score", "crop_box",
                                                    "person_score", "skin_ratio", "dup_of")}
                    for field in ("persona_tags", "visual_tags", "outfit_tags"):
                        value = d.get(field + "_json") or "[]"
                        try:
                            attrs[field] = json.loads(value)
                        except (ValueError, TypeError):
                            attrs[field] = value
                    raw = json.dumps(attrs, ensure_ascii=False)
                migrated += uconn.execute(
                    "INSERT INTO still_attrs(canonical_key, still_ref, attrs_json, updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(canonical_key, still_ref) DO UPDATE SET attrs_json=excluded.attrs_json, updated_at=excluded.updated_at "
                    "WHERE still_attrs.attrs_json='{}' AND excluded.attrs_json!='{}'",
                    (ck, ref, raw, updated),
                ).rowcount
                # AVera stores one vector per still. Prefer the semantic embedding.
                for field, model in (("sem_vec_blob", "legacy_sem"), ("vec_blob", "legacy_vec")):
                    blob = d.get(field)
                    if isinstance(blob, bytes) and blob:
                        uconn.execute(
                            "INSERT OR IGNORE INTO still_embeddings(canonical_key, still_ref, model, vector_blob, updated_at) "
                            "VALUES(?,?,?,?,?)", (ck, ref, model, blob, updated),
                        )
                        break
            rec("still_attrs", total, migrated, 0, total - migrated)

        if "visual_channels" in tbls:
            rows = lconn.execute("SELECT * FROM visual_channels").fetchall()
            migrated = 0
            for idx, r in enumerate(rows, 1):
                d = dict(r)
                if int(d.get("hidden") or 0) == 1:
                    continue
                slug = str(d.get("slug") or f"legacy-vc-{d.get('id') or idx}")
                preset = int(d["is_preset"] if d.get("is_preset") is not None else d.get("is_builtin") or 0)
                migrated += uconn.execute(
                    "INSERT OR IGNORE INTO visual_channels(user_id, slug, name, prompt_text, is_preset, created_at) VALUES(?,?,?,?,?,?)",
                    (user_id, slug, d.get("name") or "", d.get("prompt_text") or "", preset,
                     d.get("created_at") or d.get("updated_at") or now),
                ).rowcount
            rec("visual_channels", len(rows), migrated, 0, len(rows) - migrated)

        if "actor_photos" in tbls:
            rows = lconn.execute("SELECT * FROM actor_photos").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT OR IGNORE INTO actor_photos(actor_key, kind, file_path, attrs_json, created_at) VALUES(?,?,?,?,?)",
                    (str(d.get("actor_key") or ""), str(d.get("kind") or "sns"), str(d.get("file_path") or ""),
                     str(d.get("attrs_json") or "{}"), str(d.get("created_at") or now)),
                )
            rec("actor_photos", len(rows), len(rows))

        if "radar_follows" in tbls:
            rows = lconn.execute("SELECT * FROM radar_follows").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT OR IGNORE INTO radar_follows(user_id, actor_key, created_at) VALUES(?,?,?)",
                    (user_id, str(d.get("actor_key") or d.get("actor_name") or ""), str(d.get("created_at") or now)),
                )
            rec("radar_follows", len(rows), len(rows))

        if "actor_source_ids" in tbls:
            rows = lconn.execute("SELECT * FROM actor_source_ids").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT OR REPLACE INTO actor_source_ids(actor_key, source, source_id, updated_at) VALUES(?,?,?,?)",
                    (str(d.get("actor_key") or ""), str(d.get("source") or ""), str(d.get("source_id") or ""), str(d.get("updated_at") or now)),
                )
            rec("actor_source_ids", len(rows), len(rows))

        if "radar_items" in tbls:
            rows = lconn.execute("SELECT * FROM radar_items").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT OR IGNORE INTO radar_items(user_id,canonical_key,actor_key,source,meta_json,state,updated_at) VALUES(?,?,?,?,?,?,?)",
                    (user_id, str(d.get("canonical_key") or d.get("number") or ""), str(d.get("actor_key") or ""),
                     str(d.get("source") or ""), str(d.get("meta_json") or "{}"), str(d.get("state") or "new"),
                     str(d.get("updated_at") or now)),
                )
            rec("radar_items", len(rows), len(rows))

    def _copy_saved_picks(self, src: Path | None, user_id: int, link_mode: str):
        stats = {"migrated_files": 0, "skipped_existing": 0, "bytes": 0, "unavailable": 0}
        with self.db.user_db() as conn:
            rows = conn.execute(
                "SELECT file_id,legacy_file_id,ms FROM frame_picks WHERE user_id=? AND legacy_file_id>0",
                (user_id,),
            ).fetchall()
        for sid, legacy_id, ms in rows:
            self._check_cancelled()
            if sid <= 0 or not src:
                stats["unavailable"] += 1
                continue
            target = self.assets_dir / "frames" / "picks" / str(sid) / f"{ms}.jpg"
            if target.exists():
                stats["skipped_existing"] += 1
                continue
            picture = src / str(legacy_id) / f"{ms}.jpg"
            try:
                if (not picture.is_file() or not picture.resolve().is_relative_to(src.resolve())
                        or not 0 < picture.stat().st_size <= 24 * 1024 * 1024):
                    stats["unavailable"] += 1
                    continue
                with picture.open("rb") as f:
                    if f.read(3) != b"\xff\xd8\xff":
                        stats["unavailable"] += 1
                        continue
                action, length = _copy_or_link(picture, target, link_mode)
                stats["skipped_existing" if action == "skipped" else "migrated_files"] += 1
                stats["bytes"] += length
            except OSError:
                stats["unavailable"] += 1
        return stats

    def _migrate_disk_assets(
        self,
        paths: dict[str, Path | None],
        id_to_ck: dict[int, str],
        link_mode: str,
        now: str,
        *,
        user_id: int = 1,
        include_resources: bool = True,
        resources_mode: str = "all",
        referenced_resource_rels: set[str] | None = None,
        skip_resource_shards: set[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        summary: dict[str, dict[str, Any]] = {}
        skip_shards = set(skip_resource_shards or set())
        ref_rels = sorted(r for r in (referenced_resource_rels or set()) if r)
        mapping = [
            ("subtitles", "外挂字幕", paths["subtitles_dir"], self.assets_dir / "subtitles", {".srt", ".vtt", ".ass", ".ssa"}, 62, 66),
            ("photos", "演员写真", paths["photos_dir"], self.assets_dir / "actors", None, 66, 70),
        ]
        if resources_mode == "skip" or not include_resources:
            summary["resources"] = {"migrated_files": 0, "skipped_existing": 0, "bytes": 0, "skipped_by_option": True, "mode": "skip"}
        elif resources_mode == "smart_webp":
            # Single-pass multi-core migration: read :ro legacy JPEG -> write crisp WebP directly!
            # Automatically skips all orphan garbage & multi-site duplicates, keeps ALL unique stills, zero double-write!
            from server.media.media_optimizer import WEBP_MAX_EDGE, WEBP_QUALITY, transcode_image_to_webp

            res_src = paths["resources_dir"]
            res_dst = self.assets_dir / "resources"
            copied = 0
            skipped_existing = 0
            missing_refs = 0
            total_bytes = 0
            saved_bytes = 0
            rewrites: dict[str, str] = {}
            if res_src and res_src.is_dir() and ref_rels:
                total_refs = len(ref_rels)
                workers = min(8, max(2, os.cpu_count() or 4))
                self._set_progress(
                    phase="disk_assets",
                    phase_label=f"正在边搬边转为高清 WebP（{workers} 线程并行 · 共 {total_refs:,} 张有效海报与剧照）…",
                    percent=70,
                    current=0,
                    total=total_refs,
                    force_persist=True,
                )

                def _one_webp(rel: str) -> tuple[str, int, int, str, str]:
                    if self._cancel_event.is_set():
                        return "cancelled", 0, 0, "", ""
                    src_f = res_src / Path(rel)
                    if not src_f.is_file():
                        return "missing", 0, 0, "", ""
                    dst_orig = res_dst / Path(rel)
                    dst_webp = dst_orig.with_suffix(".webp")
                    old_key = str(dst_orig).replace("\\", "/").lower()
                    new_val = str(dst_webp).replace("\\", "/")
                    if dst_webp.is_file() and dst_webp.stat().st_size > 100:
                        return "skipped", 0, 0, old_key, new_val
                    if src_f.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"):
                        ok_w, final_p, old_sz, new_sz = transcode_image_to_webp(
                            src_f, dst_webp, max_edge=WEBP_MAX_EDGE, quality=WEBP_QUALITY
                        )
                        if ok_w and final_p.is_file():
                            return "copied", new_sz, max(0, old_sz - new_sz), old_key, str(final_p).replace("\\", "/")
                    try:
                        act, sz = _copy_or_link(src_f, dst_orig, link_mode=link_mode)
                        return act, sz, 0, "", ""
                    except OSError:
                        return "error", 0, 0, "", ""

                t0 = time.monotonic()
                done_n = 0
                try:
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        for start in range(0, total_refs, 200):
                            self._check_cancelled()
                            for act, sz, sv, ok_k, nv in pool.map(_one_webp, ref_rels[start : start + 200]):
                                if act == "cancelled":
                                    self._check_cancelled()
                                done_n += 1
                                if act in ("copied", "linked"):
                                    copied += 1
                                    total_bytes += sz
                                    saved_bytes += sv
                                elif act == "skipped":
                                    skipped_existing += 1
                                elif act == "missing":
                                    missing_refs += 1
                                if ok_k and nv:
                                    rewrites[ok_k] = nv
                            dt = max(0.05, time.monotonic() - t0)
                            rate = done_n / dt
                            eta = max(0.0, (total_refs - done_n) / max(rate, 1.0))
                            mb = round(total_bytes / (1024 * 1024), 1)
                            sv_mb = round(saved_bytes / (1024 * 1024), 1)
                            self._set_progress(
                                phase="disk_assets",
                                phase_label=f"正在边搬边转为高清 WebP（{done_n:,} / {total_refs:,} 张）",
                                percent=70 + int((done_n / total_refs) * 26),
                                current=done_n,
                                total=total_refs,
                                eta_sec=eta,
                                speed_text=f"{int(round(rate))} 张/秒",
                                detail=f"落地 {copied:,} 张（仅占 {mb} MB · 已直接省掉 {sv_mb} MB） · 跳过已存在 {skipped_existing:,} 张",
                            )
                finally:
                    # Update catalog_items paths (.jpg -> .webp) even if paused/cancelled mid-way
                    if rewrites:
                        with self.db.catalog_db() as cconn:
                            for r in cconn.execute("SELECT id, poster_path, fanart_path, extrafanart_json FROM catalog_items").fetchall():
                                upd: dict[str, Any] = {}
                                p_old = str(r["poster_path"] or "").replace("\\", "/")
                                f_old = str(r["fanart_path"] or "").replace("\\", "/")
                                if p_old.lower() in rewrites:
                                    upd["poster_path"] = rewrites[p_old.lower()]
                                if f_old.lower() in rewrites:
                                    upd["fanart_path"] = rewrites[f_old.lower()]
                                try:
                                    st_l = json.loads(r["extrafanart_json"] or "[]")
                                except Exception:
                                    st_l = []
                                ch = False
                                new_st = []
                                for u in st_l:
                                    repl = rewrites.get(str(u or "").replace("\\", "/").lower())
                                    if repl:
                                        new_st.append(repl)
                                        ch = True
                                    else:
                                        new_st.append(u)
                                if ch:
                                    upd["extrafanart_json"] = json.dumps(new_st, ensure_ascii=False)
                                if upd:
                                    upd["updated_at"] = now
                                    set_sql = ", ".join(f"{k} = ?" for k in upd)
                                    cconn.execute(f"UPDATE catalog_items SET {set_sql} WHERE id = ?", (*upd.values(), int(r["id"])))

            summary["resources"] = {
                "migrated_files": copied,
                "skipped_existing": skipped_existing,
                "missing_refs": missing_refs,
                "referenced_total": len(ref_rels),
                "bytes": total_bytes,
                "saved_bytes": saved_bytes,
                "mode": "smart_webp",
            }
        elif resources_mode == "referenced_only":
            # Smart slim copy: copy ONLY the ~10k core posters/covers referenced by catalog_items (~0.9 GB, ~20s!)
            res_src = paths["resources_dir"]
            res_dst = self.assets_dir / "resources"
            copied = 0
            skipped_existing = 0
            missing_refs = 0
            total_bytes = 0
            if res_src and res_src.is_dir() and ref_rels:
                total_refs = len(ref_rels)
                self._set_progress(
                    phase="disk_assets",
                    phase_label=f"正在智能精简搬运核心海报（共 {total_refs:,} 张，自动跳过冗余剧照缓存）…",
                    percent=70,
                    current=0,
                    total=total_refs,
                    force_persist=True,
                )
                t0 = time.monotonic()
                for idx_r, rel in enumerate(ref_rels, 1):
                    if idx_r % 30 == 0:
                        self._check_cancelled()
                    src_f = res_src / Path(rel)
                    if not src_f.is_file():
                        missing_refs += 1
                        continue
                    try:
                        act, sz = _copy_or_link(src_f, res_dst / Path(rel), link_mode=link_mode)
                        if act in ("copied", "linked"):
                            copied += 1
                            total_bytes += sz
                        elif act == "skipped":
                            skipped_existing += 1
                    except OSError:
                        continue
                    if idx_r % 150 == 0 or idx_r == total_refs:
                        dt = max(0.05, time.monotonic() - t0)
                        rate = idx_r / dt
                        eta = max(0.0, (total_refs - idx_r) / max(rate, 1.0))
                        mb = round(total_bytes / (1024 * 1024), 1)
                        self._set_progress(
                            phase="disk_assets",
                            phase_label=f"正在智能搬运核心海报（{idx_r:,} / {total_refs:,} 张）",
                            percent=70 + int((idx_r / total_refs) * 27),
                            current=idx_r,
                            total=total_refs,
                            eta_sec=eta,
                            speed_text=f"{int(round(rate))} 张/秒",
                            detail=f"新增 {copied:,} 张（{mb} MB） · 跳过已存在 {skipped_existing:,} 张（自动省掉冗余外网剧照缓存）",
                        )
            summary["resources"] = {
                "migrated_files": copied,
                "skipped_existing": skipped_existing,
                "missing_refs": missing_refs,
                "referenced_total": len(ref_rels),
                "bytes": total_bytes,
                "mode": "referenced_only",
            }
        else:
            mapping.append(
                ("resources", "缩略图与剧照缓存", paths["resources_dir"], self.assets_dir / "resources", None, 70, 97)
            )

        for label, cn_label, src_dir, dst_dir, exts, pct_start, pct_end in mapping:
            self._check_cancelled()
            copied = 0
            skipped_existing = 0
            skipped_shards = 0
            scanned = 0
            total_bytes = 0
            if src_dir and src_dir.is_dir():
                self._set_progress(
                    phase="disk_assets",
                    phase_label=f"正在搬运{cn_label}…",
                    percent=pct_start,
                    force_persist=True,
                )
                # Sort top-level entries so sharded directories (e.g. 00..ff = 256 shards) give TRUE linear % & ETA!
                top_dirs: list[Path] = []
                top_files: list[Path] = []
                try:
                    with os.scandir(src_dir) as it:
                        for entry in sorted(it, key=lambda e: e.name):
                            try:
                                if entry.is_dir(follow_symlinks=False):
                                    top_dirs.append(Path(entry.path))
                                elif entry.is_file(follow_symlinks=False):
                                    top_files.append(Path(entry.path))
                            except OSError:
                                continue
                except OSError:
                    pass

                stage_t0 = time.monotonic()
                active_shards_total = (
                    sum(1 for d in top_dirs if not (label == "resources" and d.name in skip_shards))
                    if top_dirs
                    else 0
                )
                active_shards_done = 0

                def _process_batch(file_list: list[Path], shard_idx: int = 0, shard_total: int = 0, shard_name: str = "") -> None:
                    nonlocal copied, skipped_existing, scanned, total_bytes
                    if not file_list:
                        return

                    def _one(fp: Path) -> tuple[str, int]:
                        if self._cancel_event.is_set():
                            return "cancelled", 0
                        rel = fp.relative_to(src_dir)
                        try:
                            return _copy_or_link(fp, dst_dir / rel, link_mode=link_mode)
                        except OSError:
                            return "error", 0

                    # Gentle 4-worker parallel I/O for large sharded caches (2-3x faster on NAS without thrashing HDD)
                    use_pool = label == "resources" and len(file_list) >= 32
                    if use_pool:
                        with ThreadPoolExecutor(max_workers=4) as pool:
                            for idx_f, (act, sz) in enumerate(pool.map(_one, file_list), 1):
                                if idx_f % 24 == 0:
                                    self._check_cancelled()
                                if act == "cancelled":
                                    self._check_cancelled()
                                scanned += 1
                                if act in ("copied", "linked"):
                                    copied += 1
                                    total_bytes += sz
                                elif act == "skipped":
                                    skipped_existing += 1
                                if scanned % 150 == 0:
                                    dt = max(0.05, time.monotonic() - stage_t0)
                                    rate = scanned / dt
                                    mb = round(total_bytes / (1024 * 1024), 1)
                                    if shard_total > 0:
                                        frac = (shard_idx - 1 + idx_f / max(1, len(file_list))) / shard_total
                                        pct = pct_start + int(frac * (pct_end - pct_start))
                                        act_frac = (active_shards_done + idx_f / max(1, len(file_list))) / max(1, active_shards_total)
                                        eta = ((dt / act_frac) - dt) if act_frac > 0.005 else None
                                        lbl = f"正在搬运{cn_label}（分片 {shard_idx}/{shard_total} · 目录 {shard_name}）"
                                    else:
                                        pct = min(pct_end, pct_start + int((pct_end - pct_start) * min(0.95, scanned / max(scanned + 400, 1))))
                                        eta = None
                                        lbl = f"正在搬运{cn_label}（已处理 {scanned:,} 份）"
                                    skip_s_note = f" · 续传直跳 {skipped_shards} 分片" if skipped_shards else ""
                                    self._set_progress(
                                        phase="disk_assets",
                                        phase_label=lbl,
                                        percent=pct,
                                        current=scanned,
                                        eta_sec=eta,
                                        speed_text=f"{int(round(rate))} 份/秒",
                                        detail=f"新增 {copied:,} 份（{mb} MB） · 跳过已存在 {skipped_existing:,} 份{skip_s_note}",
                                    )
                    else:
                        for idx_f, fp in enumerate(file_list, 1):
                            if idx_f % 20 == 0:
                                self._check_cancelled()
                            act, sz = _one(fp)
                            scanned += 1
                            if act in ("copied", "linked"):
                                copied += 1
                                total_bytes += sz
                            elif act == "skipped":
                                skipped_existing += 1
                            if scanned % 100 == 0:
                                dt = max(0.05, time.monotonic() - stage_t0)
                                rate = scanned / dt
                                mb = round(total_bytes / (1024 * 1024), 1)
                                frac = (shard_idx / shard_total) if shard_total > 0 else min(0.95, scanned / max(scanned + 200, 1))
                                self._set_progress(
                                    phase="disk_assets",
                                    phase_label=f"正在搬运{cn_label}（已处理 {scanned:,} 份）",
                                    percent=pct_start + int(frac * (pct_end - pct_start)),
                                    current=scanned,
                                    speed_text=f"{int(round(rate))} 份/秒",
                                    detail=f"新增 {copied:,} 份（{mb} MB） · 跳过已存在 {skipped_existing:,} 份",
                                )

                # Top-level loose files first
                filtered_top = [f for f in top_files if exts is None or f.suffix.lower() in exts]
                _process_batch(filtered_top)

                # Then shard-by-shard in deterministic sorted order (skipping already-completed shards instantaneously!)
                total_shards = len(top_dirs)
                for s_idx, s_dir in enumerate(top_dirs, 1):
                    self._check_cancelled()
                    if label == "resources" and s_dir.name in skip_shards:
                        skipped_shards += 1
                        continue
                    shard_files: list[Path] = []
                    stack = [s_dir]
                    while stack:
                        cur = stack.pop()
                        try:
                            with os.scandir(cur) as it:
                                for entry in it:
                                    try:
                                        if entry.is_dir(follow_symlinks=False):
                                            stack.append(Path(entry.path))
                                        elif entry.is_file(follow_symlinks=False):
                                            fp = Path(entry.path)
                                            if exts is None or fp.suffix.lower() in exts:
                                                shard_files.append(fp)
                                    except OSError:
                                        continue
                        except OSError:
                            continue
                    _process_batch(shard_files, shard_idx=s_idx, shard_total=total_shards, shard_name=s_dir.name)
                    active_shards_done += 1
                    if label == "resources":
                        self._mark_shard_done(s_dir.name)
                    if total_shards > 0:
                        dt = max(0.05, time.monotonic() - stage_t0)
                        rate = scanned / dt
                        frac = s_idx / total_shards
                        act_frac = active_shards_done / max(1, active_shards_total)
                        eta = ((dt / act_frac) - dt) if act_frac > 0.01 else None
                        mb = round(total_bytes / (1024 * 1024), 1)
                        skip_s_note = f" · 续传直跳 {skipped_shards} 分片" if skipped_shards else ""
                        self._set_progress(
                            phase="disk_assets",
                            phase_label=f"正在搬运{cn_label}（分片 {s_idx}/{total_shards} · 目录 {s_dir.name}）",
                            percent=pct_start + int(frac * (pct_end - pct_start)),
                            current=scanned,
                            eta_sec=eta,
                            speed_text=f"{int(round(rate))} 份/秒",
                            detail=f"新增 {copied:,} 份（{mb} MB） · 跳过已存在 {skipped_existing:,} 份{skip_s_note}",
                        )

            summary[label] = {
                "migrated_files": copied,
                "skipped_existing": skipped_existing,
                "skipped_shards": skipped_shards,
                "bytes": total_bytes,
            }

        # Highlights scores.json migration
        self._check_cancelled()
        hl_count = 0
        hl_dir = paths["highlights_dir"]
        if hl_dir and hl_dir.is_dir():
            with self.db.user_db() as uconn:
                for sf in hl_dir.rglob("scores.json"):
                    try:
                        raw = sf.read_text(encoding="utf-8", errors="ignore")
                        parent_key = sf.parent.name
                        ck = id_to_ck.get(int(parent_key), f"LEGACY-ID-{parent_key}") if parent_key.isdigit() else normalize_number(parent_key) or parent_key
                        uconn.execute(
                            "INSERT OR REPLACE INTO highlight_scores(canonical_key, scores_json, updated_at) VALUES(?,?,?)",
                            (ck, raw, now),
                        )
                        hl_count += 1
                    except Exception:
                        continue
        summary["saved_picks"] = self._copy_saved_picks(paths.get("picks_dir"), user_id, link_mode)
        summary["highlight_scores"] = {"migrated_files": hl_count, "skipped_existing": 0, "bytes": 0}
        return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="AVera Lossless Legacy Amane Migration Tool (v3)")
    parser.add_argument("--legacy-dir", required=True, help="Path to read-only legacy AMANE_DATA directory (amane/data)")
    parser.add_argument("--legacy-user-dir", default="", help="Optional path to read-only legacy amane-user DATA_DIR (amane-user/data)")
    parser.add_argument("--legacy-resources-dir", default="", help="Optional path to external read-only legacy amane resources dir (e.g. amane-resources)")
    parser.add_argument("--user-db", default="", help="Optional explicit path to legacy user.db")
    parser.add_argument("--translations-db", default="", help="Optional explicit path to legacy translations.db")
    parser.add_argument("--dry-run", action="store_true", help="Step 1: Non-destructive preflight report")
    parser.add_argument("--apply", action="store_true", help="Step 2: Execute idempotent full migration")
    parser.add_argument("--incremental", action="store_true", help="Step 3: Execute incremental catch-up")
    parser.add_argument("--link-mode", choices=("copy", "hardlink"), default="copy", help="Asset transfer mode")
    args = parser.parse_args()

    settings = AveraSettings.from_env()
    settings.ensure_dirs()
    db = DatabaseManager(settings.db_dir, settings.backups_dir)
    db.init_and_migrate()
    engine = LegacyMigrationEngine(db, settings.assets_dir)

    legacy_user_p = Path(args.legacy_user_dir) if args.legacy_user_dir else None
    legacy_res_p = (
        Path(args.legacy_resources_dir)
        if args.legacy_resources_dir
        else (Path(settings.legacy_resources_dir) if settings.legacy_resources_dir else None)
    )
    user_db_p = Path(args.user_db) if args.user_db else None
    trans_db_p = Path(args.translations_db) if args.translations_db else None

    if args.apply or args.incremental:
        res = engine.migrate(
            Path(args.legacy_dir),
            legacy_user_dir=legacy_user_p,
            legacy_resources_dir=legacy_res_p,
            user_db_path=user_db_p,
            translations_db_path=trans_db_p,
            incremental=args.incremental,
            link_mode=args.link_mode,
        )
    else:
        res = engine.dry_run(
            Path(args.legacy_dir),
            legacy_user_dir=legacy_user_p,
            legacy_resources_dir=legacy_res_p,
            user_db_path=user_db_p,
            translations_db_path=trans_db_p,
        )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
