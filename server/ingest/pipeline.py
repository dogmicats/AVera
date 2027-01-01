"""Auto-Ingest Flywheel Orchestrator (DESIGN_CARETAKER_ECOSYSTEM.md §1.5).

Decouples the high-priority New-Item Fast-Track (`AutoIngestPipeline`) from
nightly legacy catalog cursors (`CaretakerService`), with:
  - Persistent SQLite job queue (`ingest_pipeline_jobs`) surviving restarts;
  - Independent per-stage policy (`immediate | night_only | off`);
  - Single-flight background worker thread (non-blocking scan return);
  - Strict anti-ban isolation for `is_cloud_mount=1` / `.strm` libraries;
  - Daily metrics aggregation into `ingest_flywheel_daily` for Caretaker Digest.
"""

from __future__ import annotations

import datetime as dt
import errno
import json
import logging
import os
import stat
import threading
import time
from itertools import zip_longest
from pathlib import Path
from typing import Any, NamedTuple

from server.ai.llm_core import LLMFuseTrippedError
from server.ai.palette import PaletteService
from server.ai.subtitles import MIN_PLOT_LINES, NATIVE_CN_TYPES, SubtitlePlotService, is_auto_plot_split_eligible
from server.media.classifier import catalog_content_type
from server.ai.vision import VisionIntelligenceService
from server.db.canonical import is_domain_companion, is_junk_ad_video
from server.db.connection import DatabaseManager, utc_now_iso
from server.ingest.pool import SubscriptionPoolService
from server.media.cloud_guard import configured_cloud_mount, is_library_cloud_mount
from server.providers.fs_probe import PathState, probe_path
from server.plugins.manager import PluginManager
from server.providers.local_dir import LocalDirProvider, is_ignored_subdir, is_sidecar_video_file, safe_monitor_path
from server.scraper.engine import ScraperEngine, find_triage_tombstone, is_anime_source
from server.scraper.organizer import FileOrganizerService
from server.scraper.quality import QualityVersionManager
from server.scraper.translator import MetadataTranslator, native_chinese, needs_translation

VALID_STAGE_POLICIES = ("immediate", "night_only", "off")

_MOUNT_ERRORS = {
    errno.EACCES: "没有访问权限", errno.EPERM: "没有访问权限",
    errno.EIO: "读写错误", errno.ENOTCONN: "挂载连接已断开",
    errno.ETIMEDOUT: "连接超时", errno.ENOENT: "挂载目录不存在",
    errno.ENOTDIR: "挂载路径不是目录",
}

DEFAULT_PIPELINE_CONFIG: dict[str, Any] = {
    "stage1_scrape": "immediate",    # 入库分流 + Tier 0 即时刮削 + 插件事件 + 订阅池核销 + 洗版标出 + 可选整理
    "stage2_warmup": "immediate",    # 零成本色卡 + 128KB 尺寸探针/banner_ok + 外挂/本地内嵌软字幕
    "stage3_subtitle": "immediate",  # 新片优先在线双源 (xunlei + javzimu, v3 >= 75) 自动补字幕
    "stage4_ai": "immediate",        # 受预算与 7 道保险丝保护的补译 + 剧情分章节（绝不预跑轻小说故事）
    "subtitle_min_score": 75,
    "auto_scan_enabled": True,
    "auto_scan_interval_sec": 600,   # 本地物理库默认 10 分钟按目录 mtime 差量扫描
    "cloud_watch_enabled": True,
    "cloud_watch_interval_sec": 900,
    "cloud_watch_max_depth": 4,
    "cloud_watch_budget_per_tick": 35,
    "cloud_watch_step_delay_sec": 1.2,
    "night_start_hour": 1,
    "night_end_hour": 7,
}


def _in_night_window(start_h: int, end_h: int, now: dt.datetime | None = None) -> bool:
    cur = now or dt.datetime.now()
    h = cur.hour
    if start_h == end_h:
        return True
    if start_h < end_h:
        return start_h <= h < end_h
    return h >= start_h or h < end_h


class _BrowseLease(NamedTuple):
    expires: float
    active: str
    visible: tuple[str, ...]
    nearby: tuple[str, ...]
    playing: bool


def _interleave_views(groups: list[list[str]]) -> list[str]:
    """Give every screen its first card before one screen gets its whole list."""
    if len(groups) == 1:
        return list(dict.fromkeys(groups[0]))
    return list(dict.fromkeys(key for batch in zip_longest(*groups) for key in batch if key))


class AutoIngestPipeline:
    """Persistent, idempotent 4-stage Auto-Ingest Flywheel with single-flight worker."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        local_provider: LocalDirProvider,
        scraper: ScraperEngine,
        palettes: PaletteService,
        subtitles: SubtitlePlotService,
        vision: VisionIntelligenceService,
        translator: MetadataTranslator,
        pool: SubscriptionPoolService,
        quality: QualityVersionManager,
        organizer: FileOrganizerService,
        plugins: PluginManager,
        assets_dir: Path,
    ) -> None:
        self.db = db
        self.local_provider = local_provider
        self.scraper = scraper
        self.palettes = palettes
        self.subtitles = subtitles
        self.vision = vision
        from server.ingest.file_measurements import Measurements
        self.measurements = Measurements(db)
        self.translator = translator
        self.pool = pool
        self.quality = quality
        self.organizer = organizer
        self.plugins = plugins
        self.assets_dir = assets_dir
        self.perceptual_dedup: Any = None

        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._active_ck: str = ""
        self._last_auto_scan_ts: dict[str, float] = {}
        self._active_local_scans: set[str] = set()
        self._initial_scan_slot = threading.Lock()
        self._focus: dict[tuple[int, str], _BrowseLease] = {}
        # Clearing a lease must still reject its older requests in flight.
        # Only retain counters and expiration times, never the cleared item IDs.
        self._focus_order: dict[tuple[int, str], tuple[int, float]] = {}
        self._priority_turns = 0
        self._last_cloud_watch_ts: dict[str, float] = {}
        self._cloud_watch_lock = threading.Lock()
        self._watch_snapshot = threading.local()
        self._arrival_lock = threading.Lock()
        self._arrival_cache = {}
        self._monitor_health: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Configuration (`app_settings` key = 'ingest_pipeline_config')
    # ------------------------------------------------------------------

    def get_config(self) -> dict[str, Any]:
        cfg = dict(DEFAULT_PIPELINE_CONFIG)
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT value_json FROM app_settings WHERE key = 'ingest_pipeline_config'"
            ).fetchone()
        if row:
            try:
                saved = json.loads(row["value_json"] or "{}")
                if isinstance(saved, dict):
                    cfg.update(saved)
            except Exception:
                pass
        return cfg

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_config()
        for sk in ("stage1_scrape", "stage2_warmup", "stage3_subtitle", "stage4_ai"):
            if sk in patch and patch[sk] is not None:
                val = str(patch[sk]).strip().lower()
                if val not in VALID_STAGE_POLICIES:
                    raise ValueError(f"{sk} 仅支持 {', '.join(VALID_STAGE_POLICIES)}")
                cur[sk] = val
        if "subtitle_min_score" in patch and patch["subtitle_min_score"] is not None:
            cur["subtitle_min_score"] = max(30, min(100, int(patch["subtitle_min_score"])))
        if "auto_scan_enabled" in patch and patch["auto_scan_enabled"] is not None:
            cur["auto_scan_enabled"] = bool(patch["auto_scan_enabled"])
        if "auto_scan_interval_sec" in patch and patch["auto_scan_interval_sec"] is not None:
            iv = int(patch["auto_scan_interval_sec"])
            cur["auto_scan_interval_sec"] = 0 if iv <= 0 else max(60, min(86400, iv))
        if patch.get("cloud_watch_enabled") is not None:
            cur["cloud_watch_enabled"] = bool(patch["cloud_watch_enabled"])
        if patch.get("cloud_watch_interval_sec") is not None:
            cur["cloud_watch_interval_sec"] = max(60, min(86400, int(patch["cloud_watch_interval_sec"])))
        for key, low, high in (("cloud_watch_max_depth", 1, 16), ("cloud_watch_budget_per_tick", 1, 500)):
            if patch.get(key) is not None:
                cur[key] = max(low, min(high, int(patch[key])))
        if patch.get("cloud_watch_step_delay_sec") is not None:
            cur["cloud_watch_step_delay_sec"] = min(4.0, max(0.0, float(patch["cloud_watch_step_delay_sec"])))
        if "night_start_hour" in patch and patch["night_start_hour"] is not None:
            cur["night_start_hour"] = max(0, min(23, int(patch["night_start_hour"])))
        if "night_end_hour" in patch and patch["night_end_hour"] is not None:
            cur["night_end_hour"] = max(0, min(23, int(patch["night_end_hour"])))

        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                "VALUES('ingest_pipeline_config', ?, 0, ?)",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso()),
            )
        self._wake.set()
        return cur

    # ------------------------------------------------------------------
    # Lifecycle & Background Single-Flight Worker
    # ------------------------------------------------------------------

    def start_worker(self) -> None:
        """Reset any interrupted `running` jobs from a previous process and start single-flight worker."""
        with self._lock:
            with self.db.user_db() as uconn:
                uconn.execute(
                    "UPDATE ingest_pipeline_jobs SET state = 'pending', updated_at = ? "
                    "WHERE state = 'running' AND canonical_key != ?",
                    (utc_now_iso(), self._active_ck),
                )
            if self._worker_thread is not None and self._worker_thread.is_alive():
                self._wake.set()
                return
            self._stop.clear()
            self._worker_thread = threading.Thread(
                target=self._worker_loop, name="avera-auto-ingest-flywheel", daemon=True
            )
            self._worker_thread.start()
            self._wake.set()

    def stop_worker(self) -> None:
        self._stop.set()
        self._wake.set()
        t = self._worker_thread
        if t is not None and t.is_alive():
            t.join(timeout=2.0)

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.process_next_pending()
                if not worked and not self._stop.is_set() and hasattr(self, "cloud_wash_tick"):
                    try:
                        self.cloud_wash_tick()
                    except Exception as exc:
                        logging.getLogger(__name__).warning("Cloud wash paused (%s)", type(exc).__name__)
                if worked:
                    self.yield_to_playback()
                if not self.playback_active():
                    active, visible = self.browse_priority()
                    measured = self.measurements.tick(active + visible,
                        idle=not worked and self.get_config().get("auto_scan_enabled", False))
                    if measured and not worked:
                        self._wake.wait(timeout=1.0)
                        self._wake.clear()
                        continue
                if worked:
                    continue
            except Exception:
                pass
            self._wake.wait(timeout=5.0)
            self._wake.clear()

    # ------------------------------------------------------------------
    # Daily Metrics Ledger (`ingest_flywheel_daily`)
    # ------------------------------------------------------------------

    def _bump_daily(self, **increments: int) -> None:
        today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        now = utc_now_iso()
        allowed = {
            "new_ingested",
            "auto_scraped",
            "auto_subtitled",
            "auto_chapters",
            "auto_translated",
            "auto_organized",
            "pool_fulfilled",
            "upgrade_candidates",
            "triage_routed",
        }
        valid = {k: int(v) for k, v in increments.items() if k in allowed and int(v) > 0}
        if not valid:
            return
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR IGNORE INTO ingest_flywheel_daily(date, updated_at) VALUES(?, ?)",
                (today, now),
            )
            sets = ", ".join(f"{k} = {k} + ?" for k in valid)
            uconn.execute(
                f"UPDATE ingest_flywheel_daily SET {sets}, updated_at = ? WHERE date = ?",
                (*valid.values(), now, today),
            )

    def today_metrics(self) -> dict[str, int]:
        today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        base = {
            "new_ingested": 0,
            "auto_scraped": 0,
            "auto_subtitled": 0,
            "auto_chapters": 0,
            "auto_translated": 0,
            "auto_organized": 0,
            "pool_fulfilled": 0,
            "upgrade_candidates": 0,
            "triage_routed": 0,
        }
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT * FROM ingest_flywheel_daily WHERE date = ?", (today,)).fetchone()
        if row:
            for k in base:
                base[k] = int(row[k] or 0)
        return base

    # ------------------------------------------------------------------
    # Enqueue & Queue Status
    # ------------------------------------------------------------------

    def enqueue_from_scan(
        self,
        scan_result: dict[str, Any],
        *,
        start_async: bool = True,
    ) -> dict[str, Any]:
        """Enqueue newly discovered items from a scan result into the persistent pipeline queue."""
        entries = list(scan_result.get("new_entries") or [])
        if not entries:
            return {"ok": True, "enqueued": 0, "canonical_keys": []}

        now = utc_now_iso()
        enqueued_cks: list[str] = []
        with self.db.user_db() as uconn:
            for ent in entries:
                ck = str(ent.get("canonical_key") or "").strip()
                if not ck:
                    continue
                lkey = str(ent.get("library_key") or scan_result.get("library_key") or "")
                fp = str(ent.get("file_path") or "")
                has_nfo = 1 if ent.get("has_nfo") else 0
                is_ns = 1 if ent.get("is_non_standard") else 0
                uconn.execute(
                    "INSERT INTO ingest_pipeline_jobs("
                    "canonical_key, library_key, file_path, has_nfo, is_non_standard, "
                    "stage, state, stage_results_json, attempts, last_error, created_at, updated_at, finished_at"
                    ") VALUES(?,?,?,?,?,0,'pending','{}',0,'',?,?,'') "
                    "ON CONFLICT(canonical_key) DO UPDATE SET "
                    "library_key=excluded.library_key, file_path=excluded.file_path, "
                    "has_nfo=excluded.has_nfo, is_non_standard=excluded.is_non_standard, "
                    "stage=CASE WHEN ingest_pipeline_jobs.state IN ('done','failed') THEN 0 ELSE ingest_pipeline_jobs.stage END, "
                    "stage_results_json=json_remove(ingest_pipeline_jobs.stage_results_json,'$.warmup_only'), "
                    "state=CASE WHEN ingest_pipeline_jobs.state='running' THEN 'running' ELSE 'pending' END, "
                    "last_error='', updated_at=excluded.updated_at",
                    (ck, lkey, fp, has_nfo, is_ns, now, now),
                )
                enqueued_cks.append(ck)

        if enqueued_cks:
            self._bump_daily(new_ingested=len(enqueued_cks))
            if start_async:
                if self._worker_thread is not None and self._worker_thread.is_alive():
                    self._wake.set()
                else:
                    self.start_worker()
        return {"ok": True, "enqueued": len(enqueued_cks), "canonical_keys": enqueued_cks}

    def enqueue_local_warmup(self, key: str, library_key: str, path: str) -> None:
        """After a verified save, fill in local-only assets without another scrape or auto-organize."""
        now = utc_now_iso()
        with self.db.user_db() as conn:
            conn.execute(
                "INSERT INTO ingest_pipeline_jobs(canonical_key,library_key,file_path,stage,state,"
                "stage_results_json,created_at,updated_at) VALUES(?,?,?,1,'pending',?, ?, ?) "
                "ON CONFLICT(canonical_key) DO UPDATE SET "
                "stage=CASE WHEN state='done' THEN 1 ELSE MIN(stage,1) END, "
                "stage_results_json=CASE WHEN state='done' THEN "
                "json_set(stage_results_json,'$.warmup_only',json('true')) ELSE stage_results_json END,"
                "state='pending',updated_at=excluded.updated_at,finished_at='' "
                "WHERE state IN ('done','pending','deferred_night')",
                (key, library_key, path, '{"warmup_only":true}', now, now),
            )
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._wake.set()
        else:
            self.start_worker()

    @staticmethod
    def _error_group_key(raw_error: str) -> str:
        s = str(raw_error or "").strip()
        if not s:
            return ""
        if "Transport endpoint is not connected" in s or "Errno 107" in s or "网盘挂载连接暂时断开" in s:
            return "网盘挂载连接断开"
        if "磁盘或网盘读取出错" in s or "Errno 5" in s:
            return "存储读取异常"
        if "权限" in s or "Permission denied" in s or "Errno 13" in s:
            return "目录权限不足"
        if "timed out" in s.lower() or "超时" in s:
            return "网络请求超时"
        return s[:28]

    def retry_jobs(
        self,
        *,
        canonical_keys: list[str] | None = None,
        state: str = "failed",
        error_group: str = "",
        reset_stage: bool = False,
        start_async: bool = True,
    ) -> dict[str, Any]:
        """Re-queue failed/selected ingest pipeline jobs (single, same-error batch, or all failed)."""
        now = utc_now_iso()
        want_keys = [str(k).strip() for k in (canonical_keys or []) if str(k).strip()]
        eg = str(error_group or "").strip()
        st_filter = str(state or "failed").strip().lower()
        targets: list[str] = []
        with self.db.user_db() as uconn:
            if want_keys:
                ph = ",".join("?" * len(want_keys))
                rows = uconn.execute(
                    f"SELECT canonical_key FROM ingest_pipeline_jobs WHERE canonical_key IN ({ph})",
                    tuple(want_keys),
                ).fetchall()
                targets = [str(r["canonical_key"]) for r in rows]
            else:
                if st_filter == "all":
                    rows = uconn.execute(
                        "SELECT canonical_key, last_error, stage_results_json FROM ingest_pipeline_jobs "
                        "WHERE state IN ('failed', 'deferred_night')"
                    ).fetchall()
                else:
                    rows = uconn.execute(
                        "SELECT canonical_key, last_error, stage_results_json FROM ingest_pipeline_jobs WHERE state = ?",
                        (st_filter or "failed",),
                    ).fetchall()
                for r in rows:
                    if eg:
                        try:
                            sr = json.loads(r["stage_results_json"] or "{}")
                        except Exception:
                            sr = {}
                        st1 = sr.get("stage1") if isinstance(sr, dict) else {}
                        err_txt = str((st1.get("scrape_error") if isinstance(st1, dict) else "") or r["last_error"] or "")
                        if self._error_group_key(err_txt) != eg:
                            continue
                    targets.append(str(r["canonical_key"]))
            if targets:
                ph = ",".join("?" * len(targets))
                if reset_stage:
                    uconn.execute(
                        f"UPDATE ingest_pipeline_jobs SET stage = 0, state = 'pending', stage_results_json = '{{}}', "
                        f"last_error = '', updated_at = ? WHERE canonical_key IN ({ph})",
                        (now, *targets),
                    )
                else:
                    uconn.execute(
                        f"UPDATE ingest_pipeline_jobs SET state = 'pending', last_error = '', updated_at = ? "
                        f"WHERE canonical_key IN ({ph})",
                        (now, *targets),
                    )
        if targets and start_async:
            self.start_worker()
        return {"ok": True, "retried": len(targets), "canonical_keys": targets[:50]}

    @staticmethod
    def _activity_file(path, size=0, root=""):
        p = Path(path.replace("\\", "/"))
        relative = p.relative_to(root) if root and p.is_relative_to(root) else p
        return (not any(part.startswith(".") for part in relative.parts)
                and not is_junk_ad_video(p.name) and not is_domain_companion(path, size)
                and not is_sidecar_video_file(p, root))

    def _recent_jobs(self, uconn, state, limit, allowed, hidden, user_id):
        """Project visible sources without touching mounts or modifying queued work."""
        filtered = state in ("failed", "pending", "running", "deferred_night", "done")
        jobs = uconn.execute(
            "SELECT canonical_key, library_key, file_path, has_nfo, is_non_standard, "
            "stage, state, stage_results_json, attempts, last_error, created_at, updated_at, finished_at "
            "FROM ingest_pipeline_jobs " + ("WHERE state=? " if filtered else "") + "ORDER BY updated_at DESC",
            (state,) if filtered else (),
        )
        ignored = {r[0] for r in uconn.execute(
            "SELECT source_id FROM personal_source_checks WHERE user_id=? AND choice='ignored'", (user_id,)
        )} if user_id else set()
        recent = []
        with self.db.catalog_db() as catalog:
            while len(recent) < limit and (batch := jobs.fetchmany(max(32, limit))):
                keys = [row["canonical_key"] for row in batch]
                ignored_paths = {r[0] for r in catalog.execute(
                    "SELECT file_path FROM scrape_triage_inbox WHERE status='ignored' "
                    f"AND file_path IN ({','.join('?' * len(batch))})", [r["file_path"] for r in batch],
                )}
                sources = {}
                for src in catalog.execute(
                    "SELECT i.canonical_key,i.id AS item_id,s.id,s.library_key,s.file_path,s.file_size,"
                    "s.is_online,l.root_path,t.id AS ignored_id FROM catalog_items i "
                    "LEFT JOIN catalog_sources s ON s.item_id=i.id "
                    "LEFT JOIN libraries l ON l.library_key=s.library_key "
                    "LEFT JOIN scrape_triage_inbox t ON t.file_path=s.file_path AND t.status='ignored' "
                    f"WHERE i.canonical_key IN ({','.join('?' * len(keys))}) ORDER BY s.file_size DESC,s.id",
                    keys,
                ):
                    key = src["canonical_key"]
                    sources.setdefault(key, None)
                    if (sources[key] is None and src["item_id"] not in hidden and src["id"] not in ignored
                            and src["is_online"] and src["file_path"] and not src["ignored_id"]
                            and (allowed is None or src["library_key"] in allowed)
                            and self._activity_file(src["file_path"], src["file_size"], src["root_path"])):
                        sources[key] = src
                for row in batch:
                    key = row["canonical_key"]
                    if allowed is not None and row["library_key"] not in allowed:
                        continue
                    job = dict(row)
                    src = sources.get(key)
                    if src:
                        job.update(item_id=src["item_id"], file_path=src["file_path"], library_key=src["library_key"])
                    elif key in sources or row["file_path"] in ignored_paths or not self._activity_file(row["file_path"]):
                        continue
                    else:
                        job["item_id"] = 0  # Triage can predate the catalog entry.
                    job["has_nfo"] = bool(job["has_nfo"])
                    job["is_non_standard"] = bool(job["is_non_standard"])
                    job["stage_results"] = json.loads(job.pop("stage_results_json") or "{}")
                    recent.append(job)
                    if len(recent) == limit:
                        break
        return recent

    def get_pipeline_status(self, *, recent_limit: int = 20, state_filter: str = "", **visibility):
        return self.get_status(recent_limit=recent_limit, state_filter=state_filter, **visibility)

    def get_status(self, *, recent_limit: int = 20, state_filter: str = "", allowed=None,
                   hidden=frozenset(), user_id=None) -> dict[str, Any]:
        st_f = str(state_filter or "").strip().lower()
        with self.db.user_db() as uconn:
            counts = {
                str(r["state"]): int(r["cnt"])
                for r in uconn.execute(
                    "SELECT state, COUNT(*) AS cnt FROM ingest_pipeline_jobs GROUP BY state"
                ).fetchall()
            }
            lim = max(1, min(100, int(recent_limit or 20)))
            recent = self._recent_jobs(uconn, st_f, lim, allowed, hidden, user_id)
            # Count identical error groups across ALL failed jobs so UI can offer "重试同类 (N)"
            err_group_counts: dict[str, int] = {}
            # Only a returned failed job can expose a retry-group count.
            failures = uconn.execute(
                "SELECT last_error, stage_results_json FROM ingest_pipeline_jobs WHERE state = 'failed'"
            ) if any(row["state"] == "failed" for row in recent) else ()
            for fr in failures:
                try:
                    fsr = json.loads(fr["stage_results_json"] or "{}")
                except Exception:
                    fsr = {}
                fst1 = fsr.get("stage1") if isinstance(fsr, dict) else {}
                fe = str((fst1.get("scrape_error") if isinstance(fst1, dict) else "") or fr["last_error"] or "")
                gk = self._error_group_key(fe)
                if gk:
                    err_group_counts[gk] = err_group_counts.get(gk, 0) + 1
        for r in recent:
            sr = r.get("stage_results") or {}
            st1 = sr.get("stage1") if isinstance(sr, dict) else {}
            if not isinstance(st1, dict):
                st1 = {}
            st_state = str(r.get("state") or "")
            if st_state in ("pending", "running", "deferred_night", "failed"):
                outcome = st_state
            elif st1.get("needs_rescan"):
                outcome = "non_standard"
            elif st1.get("triage_routed"):
                outcome = "triage"
            elif r.get("is_non_standard"):
                outcome = "non_standard"
            elif st1.get("scraped") or st1.get("reused_existing_meta") or r.get("has_nfo"):
                outcome = "scraped"
            else:
                outcome = "done"
            r["outcome"] = outcome
            err_txt = str(st1.get("scrape_error") or r.get("last_error") or "")
            r["scrape_error"] = err_txt
            gk = self._error_group_key(err_txt)
            r["error_group"] = gk
            r["same_error_count"] = err_group_counts.get(gk, 0) if (st_state == "failed" and gk) else 0

        # Attach item_id + library_name + per-library monitor state
        lib_monitors: list[dict[str, Any]] = []
        lib_name_map: dict[str, str] = {}
        cfg = self.get_config()
        try:
            with self.db.catalog_db() as cconn:
                visible = []
                for lr in cconn.execute(
                    "SELECT library_key, name, provider, root_path, config_json, last_scan_at FROM libraries ORDER BY id ASC"
                ):
                    lkey = str(lr["library_key"])
                    if allowed is not None and lkey not in allowed:
                        continue
                    lcfg = json.loads(lr["config_json"] or "{}")
                    # Use the same guard inputs as get_cloud_mount_scope without
                    # opening and decoding the entire library table for each row.
                    is_cloud = bool(lkey) and configured_cloud_mount(lr["provider"], lr["name"], lr["root_path"], lcfg)
                    visible.append((lkey, lr, lcfg, is_cloud))
                metrics = self._monitor_metrics([key for key, _, _, cloud in visible if cloud])
                for lkey, lr, lcfg, is_cloud in visible:
                    lname = str(lr["name"] or lkey)
                    lib_name_map[lkey] = lname
                    provider = str(lr["provider"] or "local")
                    local_iv = int(lcfg.get("auto_scan_interval_sec", cfg["auto_scan_interval_sec"]))
                    cloud_iv = int(cfg["cloud_watch_interval_sec"])
                    mode = "remote_api" if provider not in ("local", "strm") else ("cloud_adaptive_ring" if is_cloud else "local_realtime")
                    enabled = (cfg["cloud_watch_enabled"] if is_cloud else cfg["auto_scan_enabled"] and local_iv > 0)
                    health = self._monitor_health.get(lkey, {})
                    state = health.get("status")
                    status = state if state in ("offline", "error", "degraded", "watching") else "healthy"
                    if state == "partial":
                        status = "degraded"
                    if mode == "remote_api" or not enabled:
                        status = "paused"
                    lib_monitors.append({
                        "library_key": lkey,
                        "name": lname,
                        "provider": provider,
                        "root_path": str(lr["root_path"] or ""),
                        "is_cloud_mount": is_cloud,
                        "auto_scan_interval_sec": local_iv if mode == "local_realtime" else 0,
                        "cloud_watch_interval_sec": cloud_iv if mode == "cloud_adaptive_ring" else 0,
                        **metrics.get(lkey, {}),
                        "monitor_mode": mode,
                        "monitor_status": status,
                        "last_check_at": health.get("last_check_at", ""),
                        "last_change_at": health.get("last_change_at", ""),
                        "last_error": health.get("last_error", ""),
                        "unreadable_dirs": health.get("unreadable_dirs", 0),
                        "unreadable_paths": health.get("unreadable_paths", [])[:10],
                        "fix_hint": health.get("fix_hint", ""),
                        "last_scan_at": str(lr["last_scan_at"] or ""),
                    })
        except Exception:
            pass
        for r in recent:
            r["library_name"] = lib_name_map.get(str(r.get("library_key") or ""), str(r.get("library_key") or ""))

        return {
            "ok": True,
            "worker_alive": bool(self._worker_thread and self._worker_thread.is_alive()),
            "active_canonical_key": self._active_ck,
            "config": cfg,
            "queue": {
                "pending": counts.get("pending", 0),
                "running": counts.get("running", 0),
                "deferred_night": counts.get("deferred_night", 0),
                "done": counts.get("done", 0),
                "failed": counts.get("failed", 0),
                "total": sum(counts.values()),
            },
            "today": self.today_metrics(),
            "recent_jobs": recent,
            "library_monitors": lib_monitors,
        }

    # ------------------------------------------------------------------
    # Stage Execution Engine (Stages 1 -> 2 -> 3 -> 4)
    # ------------------------------------------------------------------

    def _stage_allowed_now(self, policy: str, cfg: dict[str, Any], *, force_night: bool = False) -> str:
        """Returns 'run' | 'defer' | 'skip'."""
        if policy == "off":
            return "skip"
        if policy == "immediate":
            return "run"
        if force_night or _in_night_window(int(cfg["night_start_hour"]), int(cfg["night_end_hour"])):
            return "run"
        return "defer"

    def update_focus(self, user_id: int, view_id: str, active: str, visible: list[str],
                     nearby: list[str] | None = None, playing: bool = False,
                     sequence: int | None = None) -> None:
        """Transient scheduling hints only. No analytics or browsing history."""
        with self._lock:
            view = (user_id, view_id)
            now = time.monotonic()
            self._prune_browse_views(now)
            # A legacy window has its own random view ID. A late, unnumbered
            # request cannot supersede an ordered request from the same window.
            previous = self._focus_order.get(view)
            if previous and (sequence is None or sequence <= previous[0]):
                return
            if sequence is not None:
                self._focus_order.pop(view, None)
                if len(self._focus_order) >= 128:
                    # Expire unattached entries first, keeping every active window protected.
                    expired = next(k for k in self._focus_order if k not in self._focus)
                    del self._focus_order[expired]
                self._focus_order[view] = (sequence, now + 60)
            self._focus.pop(view, None)
            if active or visible:
                own = [v for v in self._focus if v[0] == user_id]
                if len(own) >= 4:
                    self._focus.pop(own[0])
                if len(self._focus) >= 16:
                    self._focus.pop(next(iter(self._focus)))
                self._focus[view] = _BrowseLease(
                    now + 30, active, tuple(visible[:48]),
                    tuple((nearby or [])[:24]) if visible else (), bool(active and playing),
                )

    def _prune_browse_views(self, now: float) -> None:
        # Caller holds _lock. Both maps are small, ephemeral and in memory only.
        for view, lease in list(self._focus.items()):
            if lease.expires <= now:
                del self._focus[view]
        for view, (_, expiry) in list(self._focus_order.items()):
            if expiry <= now:
                del self._focus_order[view]

    def _browse_groups(self) -> tuple[list[str], list[str], list[str]]:
        with self._lock:
            self._prune_browse_views(time.monotonic())
            windows = list(reversed(self._focus.items()))
        if not windows:
            return [], [], []
        by_user: dict[int, list[_BrowseLease]] = {}
        for (user, _), lease in windows:
            by_user.setdefault(user, []).append(lease)

        def combine(field: str) -> list[str]:
            # Several tabs belonging to one account count as one user's turn.
            return _interleave_views([
                _interleave_views([list(getattr(view, field)) for view in views])
                for views in by_user.values()
            ])

        return (list(dict.fromkeys(view.active for _, view in windows if view.active)),
                combine("visible"), combine("nearby"))

    def browse_priority(self) -> tuple[list[str], list[str]]:
        active, visible, nearby = self._browse_groups()
        return active, visible + nearby

    def playback_active(self) -> bool:
        with self._lock:
            now = time.monotonic()
            return any(v.playing and v.expires > now for v in self._focus.values())

    def yield_to_playback(self) -> None:
        # Leave a bounded I/O gap between background reads. Never block a player,
        # a database transaction or manual controls, even if a tab disconnects.
        if self.playback_active():
            self._stop.wait(0.25)

    def process_next_pending(self, *, force_night: bool = False) -> bool:
        """Pick one eligible pending/deferred_night job and advance it through allowed stages."""
        cfg = self.get_config()
        in_night = force_night or _in_night_window(int(cfg["night_start_hour"]), int(cfg["night_end_hour"]))
        groups = self._browse_groups()
        eligible = "state IN ('pending','deferred_night')" if in_night else "state='pending'"
        row = None
        with self.db.user_db() as uconn:
            # One ordinary turn after four boosted turns, even during continuous scrolling.
            if self._priority_turns < 4:
                for keys in groups:
                    if not keys:
                        continue
                    ph = ",".join("?" for _ in keys)
                    candidates = uconn.execute(
                        f"SELECT canonical_key, stage FROM ingest_pipeline_jobs WHERE {eligible} "
                        f"AND canonical_key IN ({ph})", keys,
                    ).fetchall()
                    if candidates:
                        ranks = {key: rank for rank, key in enumerate(keys)}
                        row = min(candidates, key=lambda r: (r["stage"], ranks[r["canonical_key"]]))
                        self._priority_turns += 1
                        break
            if not row:
                self._priority_turns = 0
                row = uconn.execute(
                    f"SELECT canonical_key FROM ingest_pipeline_jobs WHERE {eligible} ORDER BY created_at, rowid LIMIT 1"
                ).fetchone()
        if not row:
            return False
        self.process_job(str(row["canonical_key"]), force_night=force_night, yield_to_focus=True)
        return True

    def drain_sync(self, *, max_jobs: int = 50, force_night: bool = False) -> int:
        """Synchronously drain pending jobs (ideal for deterministic verification & night flush)."""
        processed = 0
        for _ in range(max_jobs):
            if not self.process_next_pending(force_night=force_night):
                break
            processed += 1
        return processed

    def process_job(self, canonical_key: str, *, force_night: bool = False, user_id: int = 1,
                    yield_to_focus: bool = False) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            uconn.execute("BEGIN IMMEDIATE")
            row = uconn.execute(
                "SELECT * FROM ingest_pipeline_jobs WHERE canonical_key = ?", (canonical_key,)
            ).fetchone()
            if not row:
                return {"ok": False, "reason": "job_not_found"}
            job = dict(row)
            cur = uconn.execute(
                "UPDATE ingest_pipeline_jobs SET state = 'running', attempts = attempts + 1, last_error = '', updated_at = ? "
                "WHERE canonical_key = ? AND state != 'running'",
                (utc_now_iso(), canonical_key),
            )
            if cur.rowcount == 0:
                return {"ok": False, "reason": "already_running", "canonical_key": canonical_key}

        self._active_ck = canonical_key
        cfg = self.get_config()
        stage = int(job["stage"] or 0)
        results = json.loads(job.get("stage_results_json") or "{}")
        deferred = False
        last_error = ""

        stages_plan = (
            (1, "stage1_scrape", self._run_stage1),
            (2, "stage2_warmup", self._run_stage2),
            (3, "stage3_subtitle", self._run_stage3),
            (4, "stage4_ai", self._run_stage4),
        )
        try:
            for st_num, cfg_key, fn in stages_plan:
                if stage >= st_num or results.get("warmup_only") and st_num != 2:
                    continue
                decision = self._stage_allowed_now(str(cfg.get(cfg_key) or "immediate"), cfg, force_night=force_night)
                if decision == "defer":
                    deferred = True
                    break
                if decision == "skip":
                    results[f"stage{st_num}"] = {"skipped": True, "reason": "policy_off"}
                    stage = st_num
                    self._save_job_progress(canonical_key, stage, "running", results)
                    continue
                st_out = fn(job, cfg, user_id=user_id)
                results[f"stage{st_num}"] = st_out
                stage = st_num
                if yield_to_focus and stage < 4 and any(
                    key != canonical_key for group in self.browse_priority() for key in group
                ):
                    self._save_job_progress(canonical_key, stage, "pending", results)
                    return {"ok": True, "stage": stage, "state": "pending", "canonical_key": canonical_key}
                self._save_job_progress(canonical_key, stage, "running", results)

            if not deferred and results.pop("warmup_only", False):
                stage = 4
            final_state = "deferred_night" if deferred else "done"
            self._save_job_progress(
                canonical_key,
                stage,
                final_state,
                results,
                finished=(final_state == "done"),
            )
            sg = getattr(self, "smart_groups", None)
            if sg is not None:
                try:
                    sg.recompute_item_by_ck(canonical_key, user_id=user_id)
                except Exception:
                    pass
            return {"ok": True, "canonical_key": canonical_key, "stage": stage, "state": final_state, "results": results}
        except Exception as exc:
            last_error = self._humanize_error(exc)
            self._save_job_progress(canonical_key, stage, "failed", results, last_error=last_error)
            return {"ok": False, "canonical_key": canonical_key, "stage": stage, "state": "failed", "error": last_error}
        finally:
            self._active_ck = ""

    @staticmethod
    def _humanize_error(exc: Exception) -> str:
        """Convert raw OS / FUSE errors into plain actionable Chinese messages (AGENTS.md §4.4)."""
        import errno as _errno

        if isinstance(exc, OSError):
            eno = getattr(exc, "errno", None)
            if eno in (_errno.ENOTCONN, getattr(_errno, "ESTALE", 116), 107, 116):
                return "网盘挂载连接暂时断开，请检查网盘挂载服务是否正常后点击「重刮」重试"
            if eno in (_errno.EIO, 5):
                return "磁盘或网盘读取出错，请检查存储连接后点击「重刮」重试"
            if eno in (_errno.EACCES, _errno.EPERM, 13, 1):
                return "目录缺少读取权限，请检查挂载权限后重试"
            if eno in (_errno.ENOENT, 2):
                return "源文件或目录已不存在，请刷新扫描后重试"
        raw = str(exc).strip()
        if "Transport endpoint is not connected" in raw or "Errno 107" in raw:
            return "网盘挂载连接暂时断开，请检查网盘挂载服务是否正常后点击「重刮」重试"
        return raw[:300]

    def _save_job_progress(
        self,
        canonical_key: str,
        stage: int,
        state: str,
        results: dict[str, Any],
        *,
        last_error: str = "",
        finished: bool = False,
    ) -> None:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "UPDATE ingest_pipeline_jobs SET stage = ?, state = ?, stage_results_json = ?, "
                "last_error = ?, updated_at = ?, finished_at = CASE WHEN ? THEN ? ELSE finished_at END "
                "WHERE canonical_key = ?",
                (stage, state, json.dumps(results, ensure_ascii=False), last_error, now, 1 if finished else 0, now, canonical_key),
            )

    def _item_cloud_flags(self, canonical_key: str, library_key: str) -> tuple[bool, bool]:
        """Returns (is_cloud_mount, is_strm) for the item/library."""
        is_cloud = is_library_cloud_mount(self.db, library_key) if library_key else False
        is_strm = False
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            if row:
                srcs = cconn.execute(
                    "SELECT library_key, is_strm FROM catalog_sources WHERE item_id = ?", (int(row["id"]),)
                ).fetchall()
                if srcs:
                    if all(int(s["is_strm"] or 0) == 1 for s in srcs):
                        is_strm = True
                    if any(is_library_cloud_mount(self.db, str(s["library_key"] or "")) for s in srcs):
                        is_cloud = True
        return is_cloud, is_strm

    @staticmethod
    def _has_existing_metadata(item: Any) -> bool:
        """True if catalog_items already has rich metadata (title + poster + actors/plot/tags/date),
        so attaching a newly discovered duplicate/upgraded file MUST NOT trigger redundant external scraping."""
        if not item:
            return False
        title = str(item["title"] or "").strip()
        number = str(item["number"] or "").strip()
        poster = str(item["poster_path"] or "").strip()
        if not title or not poster:
            return False
        if title.lower() == number.lower():
            return False
        has_actors = str(item["actors_json"] or "[]").strip() not in ("", "[]", "null")
        has_tags = str(item["tags_json"] or "[]").strip() not in ("", "[]", "null")
        has_plot = bool(str(item["plot"] or "").strip())
        has_date = bool(str(item["release_date"] or "").strip())
        return has_actors or has_tags or has_plot or has_date

    # --- Stage 1: Route + Tier 0 Instant Scrape + Events + Pool Fulfillment + Upgrade Hint + Auto Organize ---

    def _run_stage1(self, job: dict[str, Any], _cfg: dict[str, Any], *, user_id: int = 1) -> dict[str, Any]:
        ck = str(job["canonical_key"])
        lkey = str(job.get("library_key") or "")
        fp = str(job.get("file_path") or "")
        has_nfo = bool(job.get("has_nfo"))
        is_ns = bool(job.get("is_non_standard"))
        out: dict[str, Any] = {
            "has_nfo": has_nfo,
            "is_non_standard": is_ns,
            "reused_existing_meta": False,
            "scraped": False,
            "triage_routed": False,
            "pool_fulfilled": 0,
            "upgrade_candidate": False,
            "organized": False,
        }

        # Emit on_ingest lifecycle event
        try:
            self.plugins.emit_event(
                "on_ingest",
                {
                    "canonical_key": ck,
                    "library_key": lkey,
                    "file_path": fp,
                    "has_nfo": has_nfo,
                    "is_non_standard": is_ns,
                },
            )
        except Exception:
            pass

        with self.db.catalog_db() as cconn:
            item = cconn.execute(
                "SELECT id, number, title, poster_path, plot, actors_json, tags_json, release_date, "
                "is_non_standard, content_type FROM catalog_items WHERE canonical_key = ?",
                (ck,),
            ).fetchone()
            comp = (
                cconn.execute("SELECT tier0_status FROM item_completeness WHERE item_id = ?", (int(item["id"]),)).fetchone()
                if item
                else None
            )
            number = str(item["number"]) if item else ck
            tombstone = find_triage_tombstone(cconn, fp, number, ck)
            if (not item or item["content_type"] in ("jav", "fc2", "")) and is_anime_source(cconn, fp, lkey):
                # Old jobs may point to a shared JAV item. Only a scan can rebind this exact file.
                out.update(non_jav_direct=True, content_type="anime", needs_rescan=True,
                           scrape_error="请重新扫描动画目录，以便按文件重新识别作品。")
                return out
        t0_status = str(comp["tier0_status"]) if comp else ""
        content_type = str(item["content_type"] or "").strip().lower() if item else ""
        existing_meta = self._has_existing_metadata(item)
        is_non_jav_direct = content_type == "anime" or (
            bool(content_type) and content_type not in ("jav", "fc2") and t0_status != "triage"
        )

        if existing_meta:
            # First-principles: film ALREADY has complete metadata (e.g. second local/cracked copy added) ->
            # bind source only, NEVER trigger redundant external scraping!
            out["reused_existing_meta"] = True
            if item is not None and t0_status != "complete":
                try:
                    with self.db.catalog_db() as cconn:
                        cconn.execute(
                            "INSERT INTO item_completeness(item_id, tier0_status, updated_at) VALUES(?, 'complete', ?) "
                            "ON CONFLICT(item_id) DO UPDATE SET tier0_status='complete', updated_at=excluded.updated_at",
                            (int(item["id"]), utc_now_iso()),
                        )
                except Exception:
                    pass
            try:
                self.plugins.emit_event(
                    "on_scrape_done",
                    {"canonical_key": ck, "ok": True, "source": "existing_meta", "library_key": lkey},
                )
            except Exception:
                pass
        elif is_non_jav_direct:
            # Lane C: Clear non-JAV content (anime/cn/cn_selfie/western/comic_3d/clip/custom) —
            # MUST run BEFORE `is_ns` because non-JAV items have `is_non_standard=1`!
            out["non_jav_direct"] = True
            out["content_type"] = content_type
            ce = getattr(self, "creator_enrichment", None)
            if ce is not None and item is not None and content_type != "clip":
                try:
                    eres = ce.enrich_item_non_jav(int(item["id"]))
                    if eres.get("matched") or eres.get("provider"):
                        out["non_jav_enriched"] = eres.get("provider") or True
                        if eres.get("matched"):
                            self._bump_daily(auto_scraped=1)
                except Exception:
                    pass
            # Automatic smart-frame fallback cover for local non-cloud domestic/short-drama items missing a poster
            mexp = getattr(self, "media_exp", None)
            if mexp is not None and item is not None and not str(item["poster_path"] or "").strip():
                try:
                    tc = mexp.ensure_temp_cover(ck)
                    if tc is not None:
                        out["temp_cover_created"] = True
                except Exception:
                    pass
        elif tombstone:
            out["triage_state"] = tombstone["status"]
        elif is_ns:
            # Dirty/ambiguous JAV filename directly routed into Scrape Triage Inbox
            self.scraper._record_triage(
                file_path=fp or f"nonstd://{ck}",
                library_key=lkey,
                extracted_number="",
                status="red",
                reason_code="NON_STANDARD_FILENAME",
                reason_human="未能从文件名识别标准番号（疑似脏命名、无番号私藏或未知广告前后缀）。",
                impact_scope="影片已保留在片库中并可正常播放，但尚未自动匹配海报与档案。",
                suggested_fixes=[
                    {"action": "manual_fix_number", "label": "3 秒手填正确番号并自动学习广告前后缀"},
                    {"action": "mark_non_standard", "label": "标记为无番号私藏影片（移出收件箱）"},
                ],
                diagnostics={"canonical_key": ck, "file_path": Path(fp).name if fp else ""},
            )
            out["triage_routed"] = True
            self._bump_daily(triage_routed=1)
        elif not has_nfo and t0_status != "complete":
            # Bare video without NFO -> instant Tier 0 scrape
            try:
                sres = self.scraper.scrape_number(
                    number,
                    file_path=fp,
                    library_key=lkey,
                    persist=True,
                )
                if sres.get("ok"):
                    out["scraped"] = True
                    self._bump_daily(auto_scraped=1)
                    try:
                        self.plugins.emit_event(
                            "on_scrape_done",
                            {
                                "canonical_key": ck,
                                "ok": True,
                                "sources": sres.get("sources_hit") or [],
                                "library_key": lkey,
                            },
                        )
                    except Exception:
                        pass
                else:
                    out["triage_routed"] = True
                    out["scrape_error"] = str(sres.get("reason_human") or sres.get("status") or "scrape_failed")
                    self._bump_daily(triage_routed=1)
                    try:
                        self.plugins.emit_event(
                            "on_scrape_done",
                            {"canonical_key": ck, "ok": False, "library_key": lkey},
                        )
                    except Exception:
                        pass
            except Exception as exc:
                out["triage_routed"] = True
                out["scrape_error"] = str(exc)[:200]
                self._bump_daily(triage_routed=1)
        else:
            # NFO instant absorb already complete
            try:
                self.plugins.emit_event(
                    "on_scrape_done",
                    {"canonical_key": ck, "ok": True, "source": "nfo", "library_key": lkey},
                )
            except Exception:
                pass

        # Auto-reconcile Subscription Pool wishes & inherit ingest_note
        try:
            fulfilled_n = int(self.pool.reconcile_fulfilled(user_id=user_id, canonical_key=ck) or 0)
            if fulfilled_n > 0:
                out["pool_fulfilled"] = fulfilled_n
                self._bump_daily(pool_fulfilled=fulfilled_n)
        except Exception:
            pass

        # Detect multi-version redundant / upgrade candidate for this canonical_key
        try:
            if item:
                with self.db.catalog_db() as cconn:
                    src_cnt = int(
                        cconn.execute(
                            "SELECT COUNT(*) FROM catalog_sources WHERE item_id = ? AND is_online = 1",
                            (int(item["id"]),),
                        ).fetchone()[0]
                    )
                if src_cnt >= 2:
                    scan = self.quality.scan_redundant_versions()
                    if any(g.get("canonical_key") == ck for g in (scan.get("groups") or [])):
                        out["upgrade_candidate"] = True
                        self._bump_daily(upgrade_candidates=1)
        except Exception:
            pass

        # Optional post-Tier0 auto-organize (STRICTLY gated by non-cloud, writable, enabled=1 && auto_on_tier0=1)
        is_cloud, is_strm = self._item_cloud_flags(ck, lkey)
        ready_to_organize = (t0_status == "complete" or existing_meta or out["scraped"] or
                             (has_nfo and t0_status != "triage"))
        if (ready_to_organize and not out["triage_routed"] and not tombstone and fp and lkey
                and not is_ns and not is_cloud and not is_strm):
            try:
                pol = self.organizer.get_policy(lkey)
                if pol.get("enabled") and pol.get("auto_on_tier0"):
                    with self.db.catalog_db() as cconn:
                        lrow = cconn.execute(
                            "SELECT read_only FROM libraries WHERE library_key = ?", (lkey,)
                        ).fetchone()
                    if lrow and int(lrow["read_only"] or 0) == 0:
                        ores = self.organizer.execute_batch(lkey, canonical_keys=[ck], limit=1,
                                                            automatic=True, source_path=fp)
                        if ores.get("ok") and int(ores.get("moved") or ores.get("executed") or 0) > 0:
                            out["organized"] = True
                            self._bump_daily(auto_organized=1)
                        elif not ores.get("ok"):
                            out["organize_notice"] = "自动整理未完成，请在文件整理中核对批次。"
            except (ValueError, PermissionError, OSError) as exc:
                out["organize_notice"] = str(exc) if isinstance(exc, ValueError) else "存储不可写，已保留原件。"

        return out

    # --- Stage 2: Zero-Cost Instant Local Warmup (Palette, 128KB dims/banner_ok, Local & Embedded Soft Sub) ---

    def _run_stage2(self, job: dict[str, Any], _cfg: dict[str, Any], *, user_id: int = 1) -> dict[str, Any]:
        ck = str(job["canonical_key"])
        lkey = str(job.get("library_key") or "")
        # A title can have several mounted, link and local sources. Only feed a
        # verified local file to local analysis, even if the queue saw the link last.
        from server.media.live_portrait import resolve_local_item_video

        with self.db.catalog_db() as conn:
            item = conn.execute("SELECT id FROM catalog_items WHERE canonical_key=?", (ck,)).fetchone()
            preferred = conn.execute(
                "SELECT id FROM catalog_sources WHERE item_id=? AND library_key=? AND file_path=?",
                (item["id"], lkey, job.get("file_path") or ""),
            ).fetchone() if item else None
        selected = resolve_local_item_video(self.db, item["id"], preferred["id"] if preferred else 0) if item else None
        guarded = not selected
        out: dict[str, Any] = {
            "palette_ok": False,
            "banner_ok": False,
            "frame_poster_ok": False,
            "local_subtitles": 0,
            "embedded_sub_extracted": False,
            "cloud_guarded": guarded,
        }

        # 0. Auto non-black skip-intro frame thumbnail for unscraped local videos missing poster_path (STRICTLY skipped on cloud/strm!)
        if not guarded:
            try:
                from server.media.fingerprint import extract_skip_intro_previews, extract_smart_frame_poster
                with self.db.catalog_db() as cconn:
                    prow = cconn.execute(
                        "SELECT id, poster_path, extrafanart_json, runtime_sec, content_type FROM catalog_items WHERE canonical_key = ?",
                        (ck,),
                    ).fetchone()
                    src_fp = str(selected[1])
                    if prow and not str(prow["poster_path"] or "").strip():
                        if src_fp and Path(src_fp).is_file() and Path(src_fp).stat().st_size >= 16_384:
                            frame_dir = self.assets_dir / "frame_posters"
                            out_poster = extract_smart_frame_poster(
                                Path(src_fp),
                                frame_dir,
                                duration_sec=int(prow["runtime_sec"] or 0),
                            )
                            if out_poster:
                                upd_extra = prow["extrafanart_json"] or "[]"
                                if str(prow["content_type"] or "").lower() in ("cn_selfie", "clip", "cn", "comic_3d") and upd_extra == "[]":
                                    prevs = extract_skip_intro_previews(
                                        Path(src_fp),
                                        frame_dir,
                                        key_prefix=f"item_{int(prow['id'])}",
                                        duration_sec=int(prow["runtime_sec"] or 0),
                                        count=4,
                                    )
                                    if prevs:
                                        upd_extra = json.dumps(prevs, ensure_ascii=False)
                                cconn.execute(
                                    "UPDATE catalog_items SET poster_path = ?, extrafanart_json = ?, updated_at = ? "
                                    "WHERE id=? AND COALESCE(poster_path,'')='' AND extrafanart_json=?",
                                    (out_poster, upd_extra, utc_now_iso(), int(prow["id"]), prow["extrafanart_json"]),
                                )
                                out["frame_poster_ok"] = bool(cconn.execute("SELECT changes()").fetchone()[0])
            except Exception:
                pass

        # 1. OKLCH Dynamic Ambient Palette (<3ms)
        try:
            pal = self.palettes.get_or_extract(ck)
            out["palette_ok"] = bool(pal and pal.get("dominant"))
        except Exception:
            pass

        # 2. 128KB image dimensions probe + banner_ok flag
        try:
            with self.db.catalog_db() as cconn:
                row = cconn.execute(
                    "SELECT poster_path, fanart_path, extrafanart_json FROM catalog_items WHERE canonical_key = ?",
                    (ck,),
                ).fetchone()
            if row:
                cands: list[str] = []
                if row["fanart_path"]:
                    cands.append(str(row["fanart_path"]))
                for su in json.loads(row["extrafanart_json"] or "[]")[:3]:
                    if su:
                        cands.append(str(su))
                if row["poster_path"]:
                    cands.append(str(row["poster_path"]))
                best_banner: tuple[str, float] | None = None
                for ref in cands:
                    if not ref:
                        continue
                    dims = self.vision.probe_image_dims(ref, allow_remote=False)
                    if dims and dims[1] > 0:
                        ratio = round(dims[0] / float(dims[1]), 3)
                        if best_banner is None and ratio >= 1.25 and dims[0] >= 480:
                            best_banner = (ref, ratio)
                if best_banner is not None:
                    with self.db.user_db() as uconn:
                        uconn.execute(
                            "INSERT INTO banner_ok(canonical_key, url, ratio, updated_at) VALUES(?,?,?,?) "
                            "ON CONFLICT(canonical_key) DO UPDATE SET url=excluded.url, ratio=excluded.ratio, updated_at=excluded.updated_at",
                            (ck, best_banner[0], best_banner[1], utc_now_iso()),
                        )
                    out["banner_ok"] = True
        except Exception:
            pass

        # 3. Companion local subtitles + 1s lossless embedded soft-sub extraction (STRICTLY skipped on cloud/strm!)
        try:
            subs = self.subtitles.discover_subtitles(ck, include_cloud=False)
            out["local_subtitles"] = len(subs)
            if not subs and not guarded:
                ext_res = self.subtitles.extract_embedded_soft_sub(ck)
                if ext_res and ext_res.get("ok"):
                    out["embedded_sub_extracted"] = True
        except Exception:
            pass

        # 4. Auto perceptual video fingerprinting for local non-JAV videos (STRICTLY skipped on cloud/strm!)
        if self.perceptual_dedup is not None and not guarded:
            try:
                vres = self.perceptual_dedup.index_single_item(ck)
                if vres and int(vres.get("indexed") or 0) > 0:
                    out["vhash_indexed"] = int(vres["indexed"])
            except Exception:
                pass

        return out

    # --- Stage 3: Priority Online Subtitle Auto-Match (xunlei + javzimu, v3 >= 75, hardsub analysis_only=1) ---

    def _run_stage3(self, job: dict[str, Any], cfg: dict[str, Any], *, user_id: int = 1) -> dict[str, Any]:
        ck = str(job["canonical_key"])
        # Re-read the type from the catalog: stage 1 may have reclassified this job.
        with self.db.catalog_db() as conn:
            row = conn.execute("SELECT content_type FROM catalog_items WHERE canonical_key=?", (ck,)).fetchone()
        if row and catalog_content_type(row[0]) in NATIVE_CN_TYPES:
            return {"skipped": True, "reason": "native_cn", "note": "原生中文，无需自动查找外语字幕。"}
        if bool(job.get("is_non_standard")):
            return {"skipped": True, "reason": "non_standard"}

        # Already has local or cached subtitle, OR already split into chapters? (NEVER scan cloud FUSE mounts!)
        disc = self.subtitles.discover_subtitles(ck, include_cloud=False)
        cached = self.subtitles.list_item_subtitles(ck, user_id=user_id, include_cloud=False).get("cached") or []
        with self.db.user_db() as uconn:
            has_chapters = uconn.execute(
                "SELECT 1 FROM media_chapters WHERE canonical_key = ? AND status = 'ok' LIMIT 1",
                (ck,),
            ).fetchone() is not None
        if disc or cached or has_chapters:
            return {"skipped": True, "reason": "subtitle_already_present", "count": len(disc) + len(cached)}

        min_score = max(30, min(100, int(cfg.get("subtitle_min_score") or 75)))
        try:
            mres = self.subtitles.auto_match_one(ck, min_score=min_score, lang="chs")
            if mres.get("ok") and mres.get("saved"):
                return {
                    "matched": True,
                    "provider": mres.get("provider", ""),
                    "subtitle_id": mres.get("subtitle_id", ""),
                    "score": mres.get("score"), "score_kind": mres.get("score_kind"),
                }
            return {"matched": False, "reason": str(mres.get("reason") or "no_candidate")}
        except Exception as exc:
            return {"matched": False, "error": str(exc)[:200]}

    # --- Stage 4: Budget- & Fuse-Protected AI Processing (Translate + Chapters; NEVER pre-run Story Mode!) ---

    def _run_stage4(self, job: dict[str, Any], _cfg: dict[str, Any], *, user_id: int = 1) -> dict[str, Any]:
        ck = str(job["canonical_key"])
        out: dict[str, Any] = {
            "translated_fields": [],
            "chapters_status": "skipped",
            "story_prewarmed": False,  # Architectural invariant: Story Mode stays strictly lazy on click!
        }

        llm = self.translator.llm
        llm_ready = llm.is_configured("translate") and not llm.cfg.paused and not llm._circuit_tripped

        row = None
        # 1. Japanese title/plot backfill translation + FTS refresh (cache hits still work even if LLM paused)
        try:
            with self.db.catalog_db() as cconn:
                row = cconn.execute(
                    "SELECT id, canonical_key, number, title, plot, actors_json, tags_json, studio, series, locked_fields_json, content_type "
                    "FROM catalog_items WHERE canonical_key = ?",
                    (ck,),
                ).fetchone()
            if row and not native_chinese(row["content_type"]):
                locked = set(json.loads(row["locked_fields_json"] or "[]"))
                tpol = self.translator.get_translate_policy()
                auto_trans_allowed = tpol.get("warm_mode", "new_only") in ("new_only", "backfill")
                trans_ignore_window = not bool(tpol.get("offpeak_only", False))
                translated_any = False
                for fname in ("title", "plot"):
                    if fname in locked or not needs_translation(str(row[fname] or ""), fname):
                        continue
                    cached = self.translator.lookup_cache(str(row[fname]), fname)
                    if cached:
                        new_val = cached
                    elif llm_ready and auto_trans_allowed:
                        try:
                            tres = self.translator.translate_field(
                                str(row[fname]), fname, ignore_window=trans_ignore_window, item_key=ck
                            )
                            new_val = tres["text"] if (tres.get("ok") and tres.get("text")) else ""
                        except LLMFuseTrippedError as exc:
                            out["translate_fuse"] = str(exc)
                            llm_ready = False
                            new_val = ""
                    else:
                        new_val = ""
                    if new_val:
                        with self.db.catalog_db() as cconn:
                            cconn.execute(
                                f"UPDATE catalog_items SET {fname} = ?, updated_at = ? WHERE id = ?",
                                (new_val, utc_now_iso(), int(row["id"])),
                            )
                        out["translated_fields"].append(fname)
                        translated_any = True
                if translated_any:
                    with self.db.catalog_db() as cconn:
                        cur = cconn.execute(
                            "SELECT id, canonical_key, number, title, plot, actors_json, tags_json, studio, series "
                            "FROM catalog_items WHERE id = ?",
                            (int(row["id"]),),
                        ).fetchone()
                        if cur:
                            cconn.execute("DELETE FROM catalog_fts WHERE rowid = ?", (cur["id"],))
                            cconn.execute(
                                "INSERT INTO catalog_fts(rowid, canonical_key, number, title, plot, actors_text, tags_text, studio, series) "
                                "VALUES(?,?,?,?,?,?,?,?,?)",
                                (
                                    cur["id"],
                                    cur["canonical_key"],
                                    cur["number"] or "",
                                    cur["title"] or "",
                                    cur["plot"] or "",
                                    " ".join(json.loads(cur["actors_json"] or "[]")),
                                    " ".join(json.loads(cur["tags_json"] or "[]")),
                                    cur["studio"] or "",
                                    cur["series"] or "",
                                ),
                            )
                    self._bump_daily(auto_translated=1)
        except Exception as exc:
            out["translate_error"] = str(exc)[:200]

        # 2. Subtitle-driven plot chapter analysis (>= 30 cues; graceful skip if LLM unconfigured/paused/tripped)
        try:
            with self.db.user_db() as uconn:
                existing_ch = uconn.execute(
                    "SELECT status FROM media_chapters WHERE canonical_key = ?", (ck,)
                ).fetchone()
            if existing_ch and str(existing_ch["status"]) == "ok":
                out["chapters_status"] = "already_ok"
            elif not row or not is_auto_plot_split_eligible(row["content_type"]):
                out["chapters_status"] = "ineligible_content_type"
            elif not llm.is_configured("plot_split"):
                out["chapters_status"] = "llm_unconfigured"
            elif llm.cfg.paused or llm._circuit_tripped:
                out["chapters_status"] = "fuse_skipped"
            else:
                cues, _sha, _ao = self.subtitles.load_cues(ck)
                if len(cues) < MIN_PLOT_LINES:
                    out["chapters_status"] = "insufficient_cues"
                else:
                    try:
                        cres = self.subtitles.analyze_chapters(ck, ignore_window=False)
                        out["chapters_status"] = str(cres.get("status") or ("ok" if cres.get("ok") else "skipped"))
                        if cres.get("ok") and cres.get("status") == "ok":
                            self._bump_daily(auto_chapters=1)
                    except LLMFuseTrippedError as exc:
                        out["chapters_status"] = "fuse_skipped"
                        out["chapters_fuse"] = str(exc)
        except Exception as exc:
            out["chapters_status"] = "error_skipped"
            out["chapters_error"] = str(exc)[:200]

        return out

    # ------------------------------------------------------------------
    # Auto-Discovery: Local Physical mtime Diff Scan + Webhook Notify
    # ------------------------------------------------------------------

    def _load_dir_mtimes(self, library_key: str) -> dict[str, int]:
        with self.db.user_db() as uconn:
            return {
                str(r["dir_path"]): int(r["mtime_ns"] or 0)
                for r in uconn.execute(
                    "SELECT dir_path, mtime_ns FROM library_dir_mtimes WHERE library_key = ?",
                    (library_key,),
                ).fetchall()
            }

    def _save_dir_mtimes(self, library_key: str, dir_mtimes: dict[str, int]) -> None:
        if not dir_mtimes:
            return
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            for dp, mt in dir_mtimes.items():
                uconn.execute(
                    "INSERT INTO library_dir_mtimes(library_key, dir_path, mtime_ns, updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(library_key, dir_path) DO UPDATE SET mtime_ns=excluded.mtime_ns, updated_at=excluded.updated_at",
                    (library_key, dp, int(mt), now),
                )

    def _monitor_update(self, key: str, mode: str, status: str, *, changed: bool = False,
                        error: str = "", hint: str = "") -> None:
        now = utc_now_iso()
        self._monitor_health[key] = {
            "mode": mode, "status": status, "last_check_at": now,
            "last_change_at": now if changed else self._monitor_health.get(key, {}).get("last_change_at", ""),
            "error": error, "last_error": error, "fix_hint": hint,
        }

    def _cloud_metrics(self, key):
        return self._monitor_metrics([key])[key]

    def _monitor_metrics(self, keys):
        if not keys:
            return {}
        raw = json.dumps(keys)
        with self.db.user_db() as conn:
            counts = {key: (total, hot, recent) for key, total, hot, recent in conn.execute(
                "SELECT library_key,count(*),sum(depth=0 OR is_hot OR pinned_hot),sum(last_checked_ts>=?) "
                "FROM cloud_dir_index WHERE library_key IN (SELECT value FROM json_each(?)) "
                "GROUP BY library_key", (time.time() - 86400, raw))}
            pins = {key: [] for key in keys}
            for key, path in conn.execute(
                    "SELECT library_key,rel_path FROM cloud_dir_index "
                    "WHERE library_key IN (SELECT value FROM json_each(?)) AND pinned_hot=1 "
                    "ORDER BY library_key,rel_path", (raw,)):
                pins[key].append(path)
        out = {}
        for key in keys:
            total, hot, recent = counts.get(key, (0, 0, 0))
            out[key] = dict(indexed_dirs=total, hot_dirs=hot or 0, pinned_hot_dirs=pins[key],
                            coverage_pct=round(100 * recent / total, 1) if total else 0.0,
                            throttled=bool(self._monitor_health.get(key, {}).get("throttled")))
        return out

    @staticmethod
    def _watch_name(name):
        return (name and not name.startswith(".") and name == name.strip() and "\\" not in name
                and ":" not in name and name.lower() not in ("@eadir", "#recycle") and not is_ignored_subdir(name))

    def pin_hot_dirs(self, key, dirs):
        with self.db.catalog_db() as conn:
            lib = conn.execute("SELECT root_path FROM libraries WHERE library_key=? AND provider IN ('local','strm')",
                               (key,)).fetchone()
        if not lib or not lib[0] or not is_library_cloud_mount(self.db, key):
            raise ValueError("请选择已挂载的网盘库")
        if len(dirs) > 5:
            raise ValueError("最多常驻 5 个子目录")
        root = Path(lib[0]).resolve()
        limit = self.get_config()["cloud_watch_max_depth"]
        paths = set()
        for raw in dirs:
            parts = raw.strip().replace("\\", "/").split("/")
            if len(parts) > limit or not all(self._watch_name(n) for n in parts):
                raise ValueError("请填写监控深度内的相对子目录")
            path = root.joinpath(*parts)
            if root not in path.resolve().parents or probe_path(path).state != PathState.PRESENT_DIR:
                raise ValueError("目录不可用，请检查挂载及相对路径")
            paths.add("/".join(parts))
        with self.db.user_db() as conn:
            conn.execute("UPDATE cloud_dir_index SET pinned_hot=0 WHERE library_key=?", (key,))
            for rel in paths:
                conn.execute("INSERT INTO cloud_dir_index(library_key,rel_path,depth,pinned_hot) VALUES(?,?,?,1) "
                             "ON CONFLICT(library_key,rel_path) DO UPDATE SET pinned_hot=1",
                             (key, rel, rel.count("/") + 1))
        return {"ok": True, "library_key": key, **self._cloud_metrics(key)}

    def _watch_cloud_tree(self, key, root, cfg, force, start_async, stop_event=None):
        now = time.time()
        depth_limit = cfg["cloud_watch_max_depth"]
        budget = cfg["cloud_watch_budget_per_tick"]
        delay = 0.0 if force else cfg["cloud_watch_step_delay_sec"]
        hot_quota = max(1, int(budget * 0.6))
        with self.db.user_db() as conn:
            conn.execute("INSERT OR IGNORE INTO cloud_dir_index(library_key,rel_path) VALUES(?,'')", (key,))
            conn.execute("UPDATE cloud_dir_index SET is_hot=0 WHERE library_key=? AND depth>0 AND pinned_hot=0 "
                         "AND is_hot=1 AND last_changed_ts<?", (key, now - 30 * 86400))
            # A frontier folder at exactly max_depth must also be inspected for new files.
            sql = "SELECT * FROM cloud_dir_index WHERE library_key=? AND depth<=? "
            hot = conn.execute(sql + "AND (depth=0 OR pinned_hot OR is_hot) AND last_checked_ts<=? "
                               "ORDER BY last_checked_ts, depth, rel_path LIMIT ?",
                               (key, depth_limit, now if force else now - cfg["cloud_watch_interval_sec"], hot_quota)).fetchall()
            cold = conn.execute(sql + "AND depth>0 AND NOT pinned_hot AND NOT is_hot "
                                "ORDER BY last_checked_ts, rel_path LIMIT ?",
                                (key, depth_limit, budget - len(hot))).fetchall()
        queue = list(hot) + list(cold)
        checked = errors = added = unreadable = 0
        unreadable_paths = []
        throttled = changed = False
        problem = ""
        while checked < min(budget, len(queue)):
            row = queue[checked]
            rel, depth = row["rel_path"], row["depth"]
            path = root / rel
            if stop_event is not None:
                if stop_event.is_set() or (checked and delay and stop_event.wait(delay)):
                    return added
            elif checked and delay:
                time.sleep(delay)
            checked += 1
            reading_directory = True
            try:
                t0 = time.monotonic()
                if rel and root not in path.resolve().parents:
                    raise OSError("目录已映射到库外")
                info = os.stat(path, follow_symlinks=False)
                if not stat.S_ISDIR(info.st_mode):
                    raise NotADirectoryError(rel)
                files, children = [], []
                with os.scandir(path) as entries:
                    for entry in entries:
                        if stop_event is not None and stop_event.is_set():
                            return added
                        name = entry.name
                        if name.startswith(".") or entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if depth < depth_limit and self._watch_name(name):
                                children.append(f"{rel}/{name}" if rel else name)
                        elif entry.is_file(follow_symlinks=False):
                            files.append(name)
                reading_directory = False
                if stop_event is not None and stop_event.is_set():
                    return added
                if time.monotonic() - t0 > 2.5:
                    delay = min(4.0, delay * 2)
                    budget = checked + (budget - checked) // 2
                    throttled = True

                # Unvisited baseline children stay cold across ticks. A newly-created subtree
                # carries last_changed_ts until its first successful, targeted notification.
                baseline = not row["mtime_ns"] and not row["last_changed_ts"]
                fresh = []
                with self.db.user_db() as conn:
                    for child in children:
                        inserted = conn.execute(
                            "INSERT OR IGNORE INTO cloud_dir_index(library_key,rel_path,depth,is_hot,last_changed_ts) "
                            "VALUES(?,?,?,?,?)", (key, child, depth + 1, int(not baseline), 0 if baseline else now))
                        if inserted.rowcount:
                            fresh.append(child)
                            if len(queue) < budget:
                                queue.append(dict(rel_path=child, depth=depth + 1, mtime_ns=0,
                                                  last_changed_ts=0 if baseline else now))
                    dirty = not baseline and (info.st_mtime_ns > row["mtime_ns"] or bool(fresh))
                    if dirty:
                        conn.execute("UPDATE cloud_dir_index SET is_hot=1,last_changed_ts=? "
                                     "WHERE library_key=? AND rel_path IN (?,?)", (now, key, rel, rel.rpartition("/")[0]))
                if dirty:
                    self._watch_snapshot.files = files
                    try:
                        result = self.notify_library(key, subpath=rel, start_async=start_async,
                                                     **({"stop_event": stop_event} if stop_event is not None else {}))
                    finally:
                        del self._watch_snapshot.files
                    if result.get("interrupted"):
                        return added + int(result.get("enqueued", 0))
                    if not result.get("ok", True):
                        raise OSError("定向扫描未完成")
                    added += int(result.get("enqueued", 0))
                    changed = True
                with self.db.user_db() as conn:
                    conn.execute("UPDATE cloud_dir_index SET mtime_ns=?,last_checked_ts=? "
                                 "WHERE library_key=? AND rel_path=?", (info.st_mtime_ns, now, key, rel))
                errors = 0
            except OSError as exc:
                if (reading_directory and rel and isinstance(exc, (FileNotFoundError, NotADirectoryError))
                        and os.path.isdir(root)):
                    # Literal prefix, including the separator. Cloud names may contain % and _.
                    with self.db.user_db() as conn:
                        conn.execute("DELETE FROM cloud_dir_index WHERE library_key=? "
                                     "AND (rel_path=? OR instr(rel_path, ?)=1)", (key, rel, rel + "/"))
                    errors = 0
                    continue
                errors += 1
                unreadable += 1
                if len(unreadable_paths) < 10 and safe_monitor_path(rel):
                    unreadable_paths.append(rel)
                problem = f"网盘目录暂不可读（{_MOUNT_ERRORS.get(exc.errno, '挂载异常')}），原库存已保留"
                # Advance the cursor on failures too. Keep the old mtime for retry.
                with self.db.user_db() as conn:
                    conn.execute("UPDATE cloud_dir_index SET last_checked_ts=? WHERE library_key=? AND rel_path=?",
                                 (now, key, rel))
                if errors >= 2:
                    break
        self._monitor_update(key, "cloud_adaptive_ring", "degraded" if problem else "watching",
                             changed=changed, error=problem, hint="请检查挂载和目录权限后重试连接" if problem else "")
        self._monitor_health[key].update(throttled=throttled, checked_dirs=checked,
                                         unreadable_dirs=unreadable, unreadable_paths=unreadable_paths)
        return added

    def run_incremental_cloud_watch(self, *, force: bool = False, start_async: bool = True,
                                    stop_event: threading.Event | None = None) -> dict[str, Any]:
        """Rotate persistent cold cursors behind the due hot frontier, one mount at a time."""
        cfg = self.get_config()
        if not force and not cfg["cloud_watch_enabled"]:
            return {"ok": True, "skipped": True, "reason": "cloud_watch_disabled", "enqueued": 0}
        if not self._cloud_watch_lock.acquire(blocking=False):
            return {"ok": True, "skipped": True, "reason": "cloud_watch_running", "enqueued": 0}
        try:
            with self.db.catalog_db() as conn:
                libs = conn.execute(
                    "SELECT library_key, root_path FROM libraries WHERE provider IN ('local','strm') ORDER BY id"
                ).fetchall()
            details = []
            enqueued = 0
            mode = "cloud_adaptive_ring"
            for lib in libs:
                if stop_event is not None and stop_event.is_set():
                    break
                key = lib["library_key"]
                if not is_library_cloud_mount(self.db, key):
                    continue
                now = time.monotonic()
                last = self._last_cloud_watch_ts.get(key)
                if not force and last is not None and now - last < cfg["cloud_watch_interval_sec"]:
                    continue
                self._last_cloud_watch_ts[key] = now
                root = lib["root_path"]
                try:
                    if not root or probe_path(root).state != PathState.PRESENT_DIR:
                        self._monitor_update(key, mode, "offline", error="网盘挂载不可用，原库存已保留",
                                             hint="请恢复挂载并检查访问权限后重试连接")
                    else:
                        enqueued += self._watch_cloud_tree(key, Path(root).resolve(), cfg, force, start_async, stop_event)
                except OSError:
                    self._monitor_update(key, mode, "offline", error="网盘挂载断开，原库存已保留",
                                         hint="请恢复挂载后重试连接")
                except Exception as exc:
                    self._monitor_update(key, mode, "error", error=f"网盘检查失败：{exc}",
                                         hint="请检查目录配置和访问权限后点击「重试连接」")
                if stop_event is not None and stop_event.is_set():
                    self._last_cloud_watch_ts.pop(key, None)
                    break
                details.append({"library_key": key, **self._monitor_health[key]})
            return {"ok": True, "libraries_checked": len(details), "enqueued": enqueued, "details": details,
                    "interrupted": bool(stop_event and stop_event.is_set())}
        finally:
            self._cloud_watch_lock.release()

    def claim_local_scan(self, key: str) -> bool:
        with self._lock:
            if key in self._active_local_scans:
                return False
            self._active_local_scans.add(key)
            return True

    def release_local_scan(self, key: str) -> None:
        with self._lock:
            self._active_local_scans.discard(key)

    def queue_initial_scan(self, key: str, config: dict[str, Any]) -> bool:
        cfg = self.get_config()
        if not cfg.get("auto_scan_enabled", True) or config.get("is_cloud_mount"):
            return False
        try:
            interval = int(config.get("auto_scan_interval_sec", cfg["auto_scan_interval_sec"]))
        except (ValueError, TypeError):
            return False
        if interval <= 0 or not self.claim_local_scan(key):
            return False
        self._monitor_update(key, "local_realtime", "queued")
        return True

    def scan_new_library(self, key: str, root: str) -> None:
        """Run after the registration response. Re-read the source if it waited in line."""
        try:
            with self._initial_scan_slot:
                with self.db.catalog_db() as conn:
                    row = conn.execute(
                        "SELECT root_path, config_json FROM libraries WHERE library_key=? AND provider IN ('local','strm')",
                        (key,),
                    ).fetchone()
                cfg = self.get_config()
                if (not row or row["root_path"] != root or not cfg.get("auto_scan_enabled", True)
                        or is_library_cloud_mount(self.db, key)
                        or int(json.loads(row["config_json"] or "{}").get(
                            "auto_scan_interval_sec", cfg["auto_scan_interval_sec"])) <= 0):
                    self._monitor_health.pop(key, None)
                    return
                self._scan_local_directory(key, root, start_async=True, progressive=True)
        except Exception:
            self.record_local_result(key, {"ok": False, "root_online": False})
        finally:
            self.release_local_scan(key)

    def local_scan_status(self, key: str) -> dict[str, Any]:
        return self.local_scan_statuses([key])[key]

    def local_scan_statuses(self, keys: list[str]) -> dict[str, dict[str, Any]]:
        if not keys:
            return {}
        prefix = "library_scan_result:"
        with self.db.user_db() as conn:
            rows = dict(conn.execute(
                "SELECT key,value_json FROM app_settings WHERE key IN (SELECT value FROM json_each(?))",
                (json.dumps([prefix + key for key in keys]),)))
        return {key: self._local_scan_summary(key, rows.get(prefix + key)) for key in keys}

    def _local_scan_summary(self, key: str, raw: str | None) -> dict[str, Any]:
        # Store only safe, human-readable summaries, never raw filesystem exceptions.
        try:
            saved = json.loads(raw) if raw else {}
            if not isinstance(saved, dict):
                saved = {}
        except (TypeError, ValueError):
            saved = {}
        health = self._monitor_health.get(key, {})
        status = health.get("status") if health.get("mode") == "local_realtime" else None
        return {**saved, "monitor_status": status or saved.get("last_scan_status", "watching")} if saved or status else {}

    def record_local_result(self, key: str, result: dict[str, Any], *, update_monitor: bool = True) -> None:
        scanned = int(result.get("scanned") or 0)
        if result.get("mount_status") == "identity_mismatch":
            status, reason = "offline", "identity_mismatch"
            error = "磁盘身份与原片库不一致，扫描已停止，原记录已保留"
            hint = "请连接原磁盘并确认片库路径后重试"
        elif not result.get("ok") or not result.get("root_online", True):
            status, reason = "offline", "offline"
            error = "无法读取片库目录，扫描已停止，原记录已保留"
            hint = "请检查磁盘连接、挂载和目录读取权限后重试"
        elif result.get("truncated"):
            status, reason = "partial", "truncated"
            error = "上次扫描达到单批上限，未扫描的记录已保留"
            hint = "请调整扫描范围或上限后重试"
        elif result.get("partial") or result.get("interrupted"):
            status, reason = "partial", "partial"
            error = "上次扫描未完成，原记录已保留"
            hint = "请检查目录读取权限后重试"
        else:
            status, reason, error, hint = "watching", "", "", ""
        summary = {"last_scan_status": status, "scan_stop_reason": reason,
                   "scan_scanned_count": scanned, "last_error": error, "fix_hint": hint}
        with self.db.user_db() as conn:
            conn.execute("INSERT INTO app_settings(key,value_json,is_secret,updated_at) VALUES(?,?,0,?) "
                         "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                         ("library_scan_result:" + key, json.dumps(summary, ensure_ascii=False), utc_now_iso()))
        if update_monitor:
            self._monitor_update(key, "local_realtime", status, changed=bool(scanned), error=error, hint=hint)
            if status == "partial":
                self._monitor_health[key].update(
                    unreadable_dirs=result.get("unreadable_dirs", 0),
                    unreadable_paths=[p for p in result.get("unreadable_paths", ()) if safe_monitor_path(p)][:10],
                )

    def _auto_bind_creator_folders_after_scan(self, library_key: str, result: dict[str, Any]) -> None:
        """Offline folder->creator binding after a cn_selfie scan (pure DB/string, never raises)."""
        try:
            ce = getattr(self, "creator_enrichment", None)
            if ce is None or not hasattr(ce, "auto_bind_creator_folders"):
                return
            ct = ""
            with self.db.catalog_db() as cconn:
                lrow = cconn.execute(
                    "SELECT config_json FROM libraries WHERE library_key = ?", (library_key,)
                ).fetchone()
            if lrow:
                try:
                    ct = str(json.loads(lrow["config_json"] or "{}").get("default_content_type") or "").strip().lower()
                except Exception:
                    ct = ""
            entries = (result or {}).get("new_entries") or []
            has_selfie = any(
                isinstance(e, dict) and str(e.get("content_type") or "").strip().lower() == "cn_selfie"
                for e in entries
            )
            if ct != "cn_selfie" and not has_selfie:
                return
            ce.auto_bind_creator_folders(library_key=library_key)
        except Exception:
            pass

    def _scan_local_directory(self, key: str, root: str, *, start_async: bool, progressive: bool = False,
                              stop_event: threading.Event | None = None):
        self._last_auto_scan_ts[key] = time.time()
        mode = "local_realtime"
        try:
            probe = probe_path(root)
            if probe.state != PathState.PRESENT_DIR:
                raise OSError(probe.detail or "目录不可用")
            prev = self._load_dir_mtimes(key)
            self._monitor_update(key, mode, "scanning")
            enq = {"enqueued": 0}

            def publish(entries: list[dict[str, Any]]) -> None:
                batch = self.enqueue_from_scan({"library_key": key, "new_entries": entries}, start_async=start_async)
                enq["enqueued"] += int(batch["enqueued"])

            result = self.local_provider.scan_library(
                key, root, provider_name="local", prev_dir_mtimes=prev or None,
                **({"publish": publish, "before_read": self.yield_to_playback} if progressive else {}),
                **({"stop_event": stop_event} if stop_event is not None else {}),
            )
            if result.get("interrupted"):
                self._last_auto_scan_ts.pop(key, None)
                if not progressive:
                    enq = self.enqueue_from_scan(result, start_async=False)
                self.record_local_result(key, result)
                return result, enq
            if not result.get("ok") or not result.get("root_online", True):
                self.record_local_result(key, result)
                return result, enq
            if result.get("dir_mtimes"):
                self._save_dir_mtimes(key, result["dir_mtimes"])
            if not progressive:
                enq = self.enqueue_from_scan(result, start_async=start_async)
            self.record_local_result(key, result)
            self._auto_bind_creator_folders_after_scan(key, result)
            return result, enq
        except Exception:
            self.record_local_result(key, {"ok": False, "root_online": False})
        return None

    def run_incremental_local_scans(self, *, force: bool = False, start_async: bool = True,
                                    stop_event: threading.Event | None = None) -> dict[str, Any]:
        """Lightweight mtime-diff incremental scan STRICTLY for local physical libraries (is_cloud_mount=0)."""
        # The watchdog calls this entry point without force. Explicit local scans stay local.
        if not force:
            self.run_incremental_cloud_watch(start_async=start_async, stop_event=stop_event)
        if stop_event is not None and stop_event.is_set():
            return {"ok": True, "interrupted": True, "libraries_scanned": 0}
        cfg = self.get_config()
        if not force and not cfg.get("auto_scan_enabled", True):
            return {"ok": True, "skipped": True, "reason": "auto_scan_disabled", "libraries_scanned": 0, "enqueued": 0}

        default_iv = int(cfg["auto_scan_interval_sec"])
        now_ts = time.time()
        with self.db.catalog_db() as cconn:
            libs = [
                dict(r)
                for r in cconn.execute(
                    "SELECT library_key, provider, root_path, config_json FROM libraries WHERE provider IN ('local','strm')"
                ).fetchall()
            ]

        scanned_libs: list[dict[str, Any]] = []
        skipped_cloud = 0
        total_enqueued = 0
        for lib in libs:
            if stop_event is not None and stop_event.is_set():
                break
            lkey = str(lib["library_key"])
            # Recursive incremental polling is reserved for physical libraries.
            if is_library_cloud_mount(self.db, lkey):
                skipped_cloud += 1
                continue
            lcfg = json.loads(lib["config_json"] or "{}")
            iv = int(lcfg.get("auto_scan_interval_sec", default_iv))
            if not force:
                if iv <= 0:
                    continue

            if not self.claim_local_scan(lkey):
                continue
            try:
                if not force and now_ts - self._last_auto_scan_ts.get(lkey, 0.0) < iv:
                    continue
                completed = self._scan_local_directory(lkey, lib["root_path"], start_async=start_async, stop_event=stop_event)
                if completed is None:
                    continue
                sres, enq = completed
            finally:
                self.release_local_scan(lkey)
            total_enqueued += int(enq["enqueued"])
            scanned_libs.append({
                "library_key": lkey,
                "scanned": int(sres.get("scanned") or 0),
                "skipped_unchanged_dirs": int(sres.get("skipped_unchanged_dirs") or 0),
                "new_items": int(enq["enqueued"]),
            })

        return {
            "ok": True,
            "libraries_scanned": len(scanned_libs),
            "interrupted": bool(stop_event and stop_event.is_set()),
            "skipped_cloud_libraries": skipped_cloud,
            "enqueued": total_enqueued,
            "details": scanned_libs,
        }

    def refresh_arrival(self, key, root, token):
        """Share one shallow listing per mount for 30s. Never walk an inbox tree.

        A failed, busy or partial check is not evidence of absence. Names only
        narrow discovery. Matching still requires a unique indexed source.
        """
        if not token or not self._arrival_lock.acquire(blocking=False):
            return False
        try:
            now = time.monotonic()
            self._arrival_cache = {k: v for k, v in self._arrival_cache.items() if now - v[0] < 30}
            cache_key = (key, root)
            if cache_key not in self._arrival_cache:
                if len(self._arrival_cache) >= 8:
                    return False
                self._arrival_cache[cache_key] = (now, None, {})
                names = []
                with os.scandir(root) as entries:
                    for i, entry in enumerate(entries):
                        if i >= 16384 or time.monotonic() - now > 2:
                            return False
                        if not entry.name.startswith("."):
                            names.append((entry.name, "".join(ch for ch in entry.name.casefold() if ch.isalnum())))
                self._arrival_cache[cache_key] = (now, names, {})
            _, names, checks = self._arrival_cache[cache_key]
            if names is None or token in checks:
                return checks.get(token, False)
            if len(checks) >= 256:
                return False
            checks[token] = False
            files, folders = [], []
            for name, normalized in names:
                if token not in normalized:
                    continue
                # Many cloud filesystems do not populate d_type. Never stat
                # unrelated root entries just to tell files from directories.
                mode = os.stat(Path(root) / name, follow_symlinks=False).st_mode
                if stat.S_ISDIR(mode):
                    folders.append(name)
                elif stat.S_ISREG(mode):
                    files.append(name)
                if len(folders) > 8 or len(files) > 128 or time.monotonic() - now > 2:
                    return False
            snapshots = [("", files)]
            complete = True
            for folder in folders:
                if not self._watch_name(folder) or Path(root).resolve() not in (Path(root) / folder).resolve().parents:
                    return False
                children = []
                with os.scandir(Path(root) / folder) as entries:
                    for i, entry in enumerate(entries):
                        if i >= 128 or time.monotonic() - now > 2:
                            return False
                        if not entry.name.startswith("."):
                            if entry.is_dir(follow_symlinks=False):
                                # A deeper subtree is outside this scan's budget.
                                # Its absence cannot be inferred from the parent.
                                complete = False
                                continue
                            if entry.is_file(follow_symlinks=False):
                                children.append(entry.name)
                snapshots.append((folder, children))
            for rel, files in snapshots:
                if not files:
                    continue
                self._watch_snapshot.files = files
                try:
                    result = self.notify_library(key, subpath=rel, expected_root=root)
                finally:
                    del self._watch_snapshot.files
                if not result["ok"] or result["interrupted"] or not result["scanned"]:
                    return False
            checks[token] = complete
            return complete
        except (OSError, ValueError):
            return False
        finally:
            self._arrival_lock.release()

    def notify_library(
        self,
        library_key: str,
        *,
        subpath: str = "",
        expected_root: str | None = None,
        start_async: bool = True,
        stop_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Targeted webhook discovery for ANY library (including cloud mounts/.strm) without full-tree polling."""
        with self.db.catalog_db() as cconn:
            lib = cconn.execute(
                "SELECT library_key, provider, root_path, config_json FROM libraries WHERE library_key = ?",
                (library_key,),
            ).fetchone()
        if not lib:
            raise FileNotFoundError(f"媒体库 {library_key} 不存在")
        if expected_root is not None and lib["root_path"] != expected_root:
            raise ValueError("媒体库位置已变化")
        provider = str(lib["provider"] or "local")
        if provider not in ("local", "strm"):
            raise ValueError(f"媒体库类型 {provider} 不支持目录通知扫描")
        cfg = {}
        try:
            cfg = json.loads(lib["config_json"] or "{}") if "config_json" in lib.keys() else {}
        except Exception:
            cfg = {}
        is_cloud = is_library_cloud_mount(self.db, library_key)
        sres = self.local_provider.scan_library(
            library_key,
            lib["root_path"],
            provider_name=provider,
            subpath=subpath,
            is_cloud_mount=is_cloud or hasattr(self._watch_snapshot, "files"),
            **({"watch_files": self._watch_snapshot.files} if hasattr(self._watch_snapshot, "files") else {}),
            **({"stop_event": stop_event} if stop_event is not None else {}),
        )
        enq = self.enqueue_from_scan(sres, start_async=start_async and not (stop_event and stop_event.is_set()))
        if expected_root is not None and (sres.get("partial") or sres.get("truncated")):
            return {"ok": False, "interrupted": True}
        if sres.get("ok") and sres.get("root_online", True) and not sres.get("interrupted"):
            self._auto_bind_creator_folders_after_scan(library_key, sres)
        return {
            "interrupted": bool(sres.get("interrupted")),
            "ok": bool(sres.get("ok") and sres.get("root_online", True)),
            "note": sres.get("note", ""),
            "library_key": library_key,
            "subpath": subpath,
            "scanned": int(sres.get("scanned") or 0),
            "new_canonical_keys": sres.get("new_canonical_keys") or [],
            "non_standard_keys": sres.get("non_standard_keys") or [],
            "enqueued": int(enq["enqueued"]),
        }
