"""Library Caretaker: Built-In Autonomous Services, 4-State SLA Watchdog, Digest Card & External Heartbeat."""

from __future__ import annotations

import datetime as dt
import json
import threading
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from server.ai.llm_core import LLMFuseTrippedError
from server.ai.palette import PaletteService
from server.ai.subtitles import MIN_PLOT_LINES, SubtitlePlotService, is_auto_plot_split_eligible
from server.ai.vision import VisionIntelligenceService
from server.db.connection import DatabaseManager, utc_now_iso
from server.media.cloud_guard import get_cloud_mount_scope
from server.scraper.engine import sanitize_diagnostics
from server.scraper.quality import QualityVersionManager
from server.scraper.rule_packs import RulePackManager
from server.scraper.translator import MetadataTranslator

BUILTIN_CARETAKER_JOBS: list[dict[str, Any]] = [
    {
        "job_id": "subtitle_backfill",
        "name": "字幕自动补全",
        "description": "巡检本地同目录外挂字幕与缓存字幕，自动区分硬字幕分析模式，不改动原盘文件。",
        "schedule_mode": "night_only",
        "sla_minutes": 1440,
        "fix_hint": "检查媒体目录只读权限或上传对应外挂字幕。",
    },
    {
        "job_id": "metadata_enrich",
        "name": "元数据闲时丰满与补译",
        "description": "清点完整度账本中的 Tier 1/2 缺口与待补译日文标题，遵守每日预算天花板。",
        "schedule_mode": "night_only",
        "sla_minutes": 1440,
        "fix_hint": "在「网络与路径」测通刮削代理，或在「洗版与补译」检查 AI 预算与密钥。",
    },
    {
        "job_id": "cover_polish",
        "name": "视觉封面精修",
        "description": "检出缺失本地竖版裁图或占位图的影片并保护所有已加锁封面不被覆盖。",
        "schedule_mode": "manual",
        "sla_minutes": 2880,
        "fix_hint": "检查本地原图是否存在，或使用「立即刮削」重新拉取高清封面。",
    },
    {
        "job_id": "actor_dedupe",
        "name": "演员实体无损归并",
        "description": "按最新规则包别名表扫描疑似简繁/日文分裂的同人异名演员，生成可逆合并预览。",
        "schedule_mode": "manual",
        "sla_minutes": 2880,
        "fix_hint": "在管家次级页面一键审批合并即可，过程完全可逆。",
    },
    {
        "job_id": "quality_scan",
        "name": "库内洗版与冗余评估",
        "description": "自动识别同片低画质旧版并估算可释放空间（仅扫描评估，删旧版强制二次确认）。",
        "schedule_mode": "night_only",
        "sla_minutes": 1440,
        "fix_hint": "前往「洗版与补译」确认后移入同卷原子回收站，或一键导出待删清单。",
    },
    {
        "job_id": "ai_warmup",
        "name": "AI 体验资产预热",
        "description": "按克制策略为影片预提取 OKLCH 动态氛围色卡、剧照视觉特征，并在夜间闲时为有字幕的历史老片补齐剧情章节（严禁预跑视觉轻小说故事模式）。",
        "schedule_mode": "immediate",
        "sla_minutes": 1440,
        "fix_hint": "检查本地封面文件可读性，按需手动触发一次预热。",
        "default_enabled": True,
    },
    {
        "job_id": "creator_trends_refresh",
        "name": "创作者热榜同步",
        "description": "每十二小时同步已启用的外部榜单，后台补齐创作者预览图。",
        "schedule_mode": "immediate",
        "sla_minutes": 720,
        "fix_hint": "在「管理 → 插件」检查热榜来源和网络设置，然后重新同步。",
    },
    {
        "job_id": "file_organizer",
        "name": "本地文件规范整理（可选）",
        "description": "按媒体库命名模板执行刮削后目录移动/硬链、伴生字幕联动搬迁与 NFO/图片写回（默认关闭，强制干跑预览并支持一键撤销）。",
        "schedule_mode": "manual",
        "sla_minutes": 2880,
        "fix_hint": "在下方「本地文件规范整理」中先开启目标库总闸并执行干跑预览。",
        "default_enabled": False,
    },
]


def _parse_iso(ts: str) -> dt.datetime | None:
    if not ts:
        return None
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _eligible_at(last: dt.datetime, mode: str, minutes: int) -> dt.datetime:
    """First instant a scheduled run can start, in the same local zone as dispatch."""
    due = last.astimezone(dt.timezone.utc) + dt.timedelta(minutes=max(15, minutes))
    return _in_window(due, mode)


def _in_window(due: dt.datetime, mode: str) -> dt.datetime:
    local = due.astimezone()
    if mode == "night_only" and local.hour >= 7:
        # Convert that local midnight independently (DST may change overnight).
        midnight = dt.datetime.combine(local.date() + dt.timedelta(days=1), dt.time())
        return midnight.astimezone(dt.timezone.utc)
    return due


def _clear_early_alarm(conn, job, stamp: str) -> None:
    """Repair only an obsolete age alarm. Never fabricate a successful check."""
    if (job["state"] != "stalled" or job["consecutive_failures"] or job["last_error"]
            or job["last_run_at"] != job["last_ok_at"]):
        return
    events = conn.execute(
        "SELECT id, title, severity, diagnostics_json FROM caretaker_incidents WHERE job_id=? AND status='open'",
        (job["job_id"],),
    ).fetchall()
    if len(events) != 1 or events[0]["severity"] != "stalled" or "已超时未报心跳" not in events[0]["title"]:
        return
    try:
        diag = json.loads(events[0]["diagnostics_json"])
    except (ValueError, TypeError):
        return
    if (not isinstance(diag, dict) or diag.get("job_id") != job["job_id"]
            or diag.get("last_ok_at") != job["last_ok_at"] or diag.get("sla_minutes") != job["sla_minutes"]):
        return
    changed = conn.execute(
        "UPDATE caretaker_jobs SET state='healthy', webhook_notified_at='', updated_at=? "
        "WHERE job_id=? AND state='stalled' AND last_ok_at=? AND last_run_at=? "
        "AND consecutive_failures=0 AND last_error='' AND updated_at=?",
        (stamp, job["job_id"], job["last_ok_at"], job["last_run_at"], job["updated_at"]),
    ).rowcount
    if changed:
        conn.execute("UPDATE caretaker_incidents SET status='resolved', updated_at=? WHERE id=? AND status='open'",
                     (stamp, events[0]["id"]))


# Apply before LIMIT so a few permanent exclusions cannot starve the retry queue.
_SCRAPE_ELIGIBLE = """
    ci.is_non_standard=0 AND ci.id NOT IN (
        WITH blocked(k) AS (
            SELECT upper(file_path) FROM scrape_triage_inbox
            WHERE status IN ('ignored','non_standard') AND file_path<>''
            UNION SELECT upper(extracted_number) FROM scrape_triage_inbox
            WHERE status IN ('ignored','non_standard') AND extracted_number<>''
            UNION SELECT upper(resolved_canonical_key) FROM scrape_triage_inbox
            WHERE status IN ('ignored','non_standard') AND resolved_canonical_key<>''
        )
        SELECT item_id FROM catalog_sources WHERE upper(file_path) IN blocked
        UNION SELECT id FROM catalog_items WHERE upper(canonical_key) IN blocked OR upper(number) IN blocked
    )
"""


class CaretakerService:
    def __init__(
        self,
        db: DatabaseManager,
        rules: RulePackManager,
        quality: QualityVersionManager,
        translator: MetadataTranslator,
        palettes: PaletteService,
        subtitles: SubtitlePlotService,
        vision: VisionIntelligenceService,
        organizer: Any | None = None,
        event_emitter: Any | None = None,
        search_curate: Any | None = None,
        pool: Any | None = None,
        ingest_pipeline: Any | None = None,
        plugin_manager: Any | None = None,
    ) -> None:
        self.db = db
        self.rules = rules
        self.quality = quality
        self.translator = translator
        self.palettes = palettes
        self.subtitles = subtitles
        self.vision = vision
        self.organizer = organizer
        self.event_emitter = event_emitter
        self.search_curate = search_curate
        self.pool = pool
        self.ingest_pipeline = ingest_pipeline
        self.plugin_manager = plugin_manager
        self.watchdog_interval_sec = 60.0
        self.creator_visuals = None
        self._seed_jobs()

    def _available(self, job) -> bool:
        # Dormant plugin jobs keep their schedules and user choices. Never
        # display or run them (including SLA escalation) without a handler.
        return (job["category"] != "plugin" or
                bool(self.plugin_manager and self.plugin_manager.has_schedule(job["job_id"])))

    def register_plugin_job(
        self,
        *,
        job_id: str,
        plugin_id: str,
        name: str,
        description: str,
        sla_minutes: int,
        schedule_mode: str,
        fix_hint: str,
    ) -> None:
        """Register or update a plugin-owned scheduled job in caretaker_jobs (never overwrites built-in jobs)."""
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            ex = uconn.execute("SELECT category FROM caretaker_jobs WHERE job_id = ?", (job_id,)).fetchone()
            if ex and str(ex["category"]) == "builtin":
                raise ValueError(f"不能覆盖内置自治管家任务：{job_id}")
            uconn.execute(
                "INSERT INTO caretaker_jobs("
                "job_id, name, category, description, enabled, schedule_mode, sla_minutes, "
                "state, consecutive_failures, fix_hint, updated_at"
                ") VALUES(?, ?, 'plugin', ?, 1, ?, ?, 'healthy', 0, ?, ?) "
                "ON CONFLICT(job_id) DO UPDATE SET name=excluded.name, description=excluded.description, "
                "sla_minutes=excluded.sla_minutes, fix_hint=excluded.fix_hint, updated_at=excluded.updated_at",
                (job_id, name or f"{plugin_id}:{job_id}", description, schedule_mode, int(sla_minutes), fix_hint, now),
            )

    def _seed_jobs(self) -> None:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            for j in BUILTIN_CARETAKER_JOBS:
                uconn.execute(
                    "INSERT OR IGNORE INTO caretaker_jobs("
                    "job_id, name, category, description, enabled, schedule_mode, sla_minutes, "
                    "state, consecutive_failures, fix_hint, updated_at"
                    ") VALUES(?,?, 'builtin', ?, ?, ?, ?, 'healthy', 0, ?, ?)",
                    (
                        j["job_id"],
                        j["name"],
                        j["description"],
                        1 if j.get("default_enabled", True) else 0,
                        j["schedule_mode"],
                        j["sla_minutes"],
                        j["fix_hint"],
                        now,
                    ),
                )

    def list_jobs(self) -> list[dict[str, Any]]:
        self.evaluate_sla_watchdog()
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT * FROM caretaker_jobs ORDER BY CASE category WHEN 'builtin' THEN 0 ELSE 1 END, job_id ASC"
            ).fetchall()
        out = []
        for r in rows:
            if not self._available(r):
                continue
            d = dict(r)
            d["enabled"] = bool(d["enabled"])
            d["stats"] = json.loads(d.pop("stats_json", "{}") or "{}")
            out.append(d)
        return out

    def update_job_config(
        self,
        job_id: str,
        *,
        enabled: bool | None = None,
        schedule_mode: str | None = None,
        sla_minutes: int | None = None,
    ) -> dict[str, Any]:
        updates: list[str] = []
        params: list[Any] = []
        if enabled is not None:
            updates.append("enabled = ?")
            params.append(1 if enabled else 0)
        if schedule_mode is not None:
            if schedule_mode not in ("immediate", "night_only", "manual"):
                raise ValueError("schedule_mode 仅支持 immediate / night_only / manual")
            updates.append("schedule_mode = ?")
            params.append(schedule_mode)
        if sla_minutes is not None:
            updates.append("sla_minutes = ?")
            params.append(max(1, int(sla_minutes)))
        if not updates:
            return {"ok": True, "job_id": job_id}
        updates.append("updated_at = ?")
        params.extend([utc_now_iso(), job_id])
        with self.db.user_db() as uconn:
            cur = uconn.execute(f"UPDATE caretaker_jobs SET {', '.join(updates)} WHERE job_id = ?", tuple(params))
            if cur.rowcount == 0:
                raise FileNotFoundError(f"自治任务 {job_id} 不存在")
        return {"ok": True, "job_id": job_id}

    def scan_actor_dedupe_candidates(self) -> list[dict[str, Any]]:
        amap = self.rules.actor_alias_map()
        with self.db.catalog_db() as cconn:
            rows = cconn.execute("SELECT id, canonical_name, aliases_json FROM actors ORDER BY id ASC").fetchall()
        by_target: dict[str, list[str]] = {}
        for r in rows:
            nm = str(r["canonical_name"])
            target = amap.get(nm.lower(), nm)
            by_target.setdefault(target, []).append(nm)
        return [
            {"target": target, "duplicates": [n for n in names if n != target], "total_variants": len(names)}
            for target, names in by_target.items()
            if len(names) > 1
        ]

    def merge_actor_duplicates(self, source_name: str, target_name: str) -> dict[str, Any]:
        """Reversible lossless actor merge updating catalog_items, item_actors, catalog_fts & user.db actor assets (P1-1)."""
        src = source_name.strip()
        dst = target_name.strip()
        if not src or not dst or src == dst:
            raise ValueError("源演员名与目标演员名无效")
        now = utc_now_iso()
        updated_films = 0
        migrated_links = 0
        src_actor_id: int | None = None
        with self.db.catalog_db() as cconn:
            srow = cconn.execute("SELECT id, aliases_json FROM actors WHERE canonical_name = ?", (src,)).fetchone()
            src_actor_id = int(srow["id"]) if srow else None
            src_aliases = set(json.loads(srow["aliases_json"] or "[]")) if srow else set()

            cconn.execute("INSERT OR IGNORE INTO actors(canonical_name, updated_at) VALUES(?,?)", (dst, now))
            trow = cconn.execute("SELECT id, aliases_json FROM actors WHERE canonical_name = ?", (dst,)).fetchone()
            dst_actor_id = int(trow["id"]) if trow else 0

            # Migrate item_actors BEFORE deleting src actor (prevents ON DELETE CASCADE loss!)
            if src_actor_id and dst_actor_id and src_actor_id != dst_actor_id:
                cur_links = cconn.execute(
                    "SELECT item_id FROM item_actors WHERE actor_id = ?", (src_actor_id,)
                ).fetchall()
                for lr in cur_links:
                    cconn.execute(
                        "INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?, ?)",
                        (int(lr["item_id"]), dst_actor_id),
                    )
                    migrated_links += 1

            films = cconn.execute(
                "SELECT id, canonical_key, number, title, actors_json, tags_json, studio, series, plot "
                "FROM catalog_items WHERE actors_json LIKE ?",
                (f'%"{src}"%',),
            ).fetchall()
            for f in films:
                acts = json.loads(f["actors_json"] or "[]")
                new_acts = list(dict.fromkeys(dst if a == src else a for a in acts))
                if new_acts != acts:
                    cconn.execute(
                        "UPDATE catalog_items SET actors_json = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(new_acts, ensure_ascii=False), now, f["id"]),
                    )
                    if dst_actor_id:
                        cconn.execute(
                            "INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?, ?)",
                            (int(f["id"]), dst_actor_id),
                        )
                    # Keep catalog_fts synchronized
                    tags_txt = " ".join(json.loads(f["tags_json"] or "[]"))
                    cconn.execute("DELETE FROM catalog_fts WHERE rowid = ?", (int(f["id"]),))
                    cconn.execute(
                        "INSERT INTO catalog_fts(rowid, canonical_key, number, title, plot, actors_text, tags_text, studio, series) "
                        "VALUES(?,?,?,?,?,?,?,?,?)",
                        (
                            int(f["id"]),
                            f["canonical_key"] or "",
                            f["number"] or "",
                            f["title"] or "",
                            f["plot"] or "",
                            " ".join(new_acts),
                            tags_txt,
                            f["studio"] or "",
                            f["series"] or "",
                        ),
                    )
                    updated_films += 1

            if trow:
                aliases = set(json.loads(trow["aliases_json"] or "[]")) | src_aliases | {src}
                aliases.discard(dst)
                cconn.execute(
                    "UPDATE actors SET aliases_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(sorted(aliases), ensure_ascii=False), now, dst_actor_id),
                )
            cconn.execute("DELETE FROM actors WHERE canonical_name = ?", (src,))

        # Merge user.db actor-keyed tables (actor_favorites, actor_gallery, actor_photos, radar_follows)
        old_keys = [src] + ([str(src_actor_id), f"actor:{src_actor_id}"] if src_actor_id else [])
        ph = ",".join("?" * len(old_keys))
        with self.db.user_db() as uconn:
            for r in uconn.execute(
                f"SELECT user_id, created_at FROM actor_favorites WHERE actor_key IN ({ph})", tuple(old_keys)
            ).fetchall():
                uconn.execute(
                    "INSERT OR IGNORE INTO actor_favorites(user_id, actor_key, created_at) VALUES(?,?,?)",
                    (int(r["user_id"]), dst, str(r["created_at"] or now)),
                )
            uconn.execute(f"DELETE FROM actor_favorites WHERE actor_key IN ({ph})", tuple(old_keys))

            for r in uconn.execute(
                f"SELECT user_id, url, created_at FROM actor_gallery WHERE actor_key IN ({ph})", tuple(old_keys)
            ).fetchall():
                uconn.execute(
                    "INSERT OR IGNORE INTO actor_gallery(user_id, actor_key, url, created_at) VALUES(?,?,?,?)",
                    (int(r["user_id"]), dst, str(r["url"]), str(r["created_at"] or now)),
                )
            uconn.execute(f"DELETE FROM actor_gallery WHERE actor_key IN ({ph})", tuple(old_keys))

            for r in uconn.execute(
                f"SELECT kind, file_path, attrs_json, created_at FROM actor_photos WHERE actor_key IN ({ph})",
                tuple(old_keys),
            ).fetchall():
                uconn.execute(
                    "INSERT OR IGNORE INTO actor_photos(actor_key, kind, file_path, attrs_json, created_at) VALUES(?,?,?,?,?)",
                    (dst, str(r["kind"] or "sns"), str(r["file_path"]), str(r["attrs_json"] or "{}"), str(r["created_at"] or now)),
                )
            uconn.execute(f"DELETE FROM actor_photos WHERE actor_key IN ({ph})", tuple(old_keys))

            for r in uconn.execute(
                f"SELECT user_id, created_at FROM radar_follows WHERE actor_key IN ({ph})", tuple(old_keys)
            ).fetchall():
                uconn.execute(
                    "INSERT OR IGNORE INTO radar_follows(user_id, actor_key, created_at) VALUES(?,?,?)",
                    (int(r["user_id"]), dst, str(r["created_at"] or now)),
                )
            uconn.execute(f"DELETE FROM radar_follows WHERE actor_key IN ({ph})", tuple(old_keys))

        return {
            "ok": True,
            "merged": src,
            "into": dst,
            "updated_films": updated_films,
            "migrated_item_actors": migrated_links,
        }

    def _get_job_cursor(self, job_id: str) -> int:
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT stats_json FROM caretaker_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if not row:
            return 0
        try:
            return int((json.loads(row["stats_json"] or "{}")).get("cursor_id") or 0)
        except Exception:
            return 0

    def refresh_creator_trends(self, *, visual_limit: int = 12) -> dict[str, Any]:
        visuals = self.creator_visuals
        with visuals.batch_warmup() if visuals else nullcontext([]) as keys:
            result = self.plugin_manager.run_creator_trend_providers() if self.plugin_manager else {
                "ok": True, "plugins_run": 0, "ingested": 0, "source_reports": [],
            }
        queued = 0
        if visuals and visual_limit > 0:
            with self.db.user_db() as conn:
                keys.extend(r[0] for r in conn.execute(
                    "SELECT canonical_key FROM creator_discover_entries WHERE dismissed=0 "
                    "ORDER BY visuals_updated_at,trend_score DESC,canonical_key"
                ))
            queued = visuals.schedule_warmup(keys, limit=visual_limit)
        return {**result, "visuals_queued": queued}

    def _plugin_failed(self, job_id: str, started: str) -> dict[str, Any]:
        # Hooks are third-party code. Never include exception text, URLs or the
        # hook's request/response in the digest, diagnostics or notification.
        finished = utc_now_iso()
        message = "插件未完成本次检查，已有记录保留。"
        with self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM caretaker_jobs WHERE job_id=? AND category='plugin'", (job_id,)).fetchone()
            if row:
                failures = row["consecutive_failures"] + 1
                state = "stalled" if failures >= 3 else "degraded"
                conn.execute(
                    "UPDATE caretaker_jobs SET state=?, consecutive_failures=?, last_run_at=?, "
                    "last_summary=?, last_error=?, updated_at=? WHERE job_id=?",
                    (state, failures, finished, message, message, finished, job_id),
                )
                conn.execute(
                    "INSERT INTO caretaker_runs(job_id,status,summary,started_at,finished_at) VALUES(?,'failed',?,?,?)",
                    (job_id, message, started, finished),
                )
                self._upsert_incident(
                    conn, job_id=job_id, severity=state, title=f"「{row['name']}」检查失败",
                    reason_human=message, impact_scope="本次更新可能不完整，其他任务不受影响。",
                    fix_hint=row["fix_hint"] or "在插件管理中检查设置，然后重新运行该任务。",
                    diagnostics={"job_id": job_id, "consecutive_failures": failures},
                )
        return {"ok": False, "job_id": job_id, "summary": message, "error": message}

    def run_job(self, job_id: str, *, stop_event: threading.Event | None = None) -> dict[str, Any]:
        # Do not advance the job cursor or its SLA until a batch actually finishes.
        interrupted = {"ok": False, "interrupted": True, "summary": "退出前暂停，下次巡检时继续。"}
        if stop_event is not None and stop_event.is_set():
            return interrupted
        started = utc_now_iso()
        affected = 0
        details: list[dict[str, Any]] = []
        summary = ""
        stats: dict[str, Any] = {}

        if job_id == "subtitle_backfill":
            cloud_keys, _cloud_roots = get_cloud_mount_scope(self.db)
            cursor = self._get_job_cursor(job_id)
            batch_size = 50
            max_online_attempts = 8
            with self.db.catalog_db() as cconn:
                rows = cconn.execute(
                    "SELECT id, canonical_key FROM catalog_items WHERE id > ? ORDER BY id ASC LIMIT ?",
                    (cursor, batch_size),
                ).fetchall()
                if not rows and cursor > 0:
                    cursor = 0
                    rows = cconn.execute(
                        "SELECT id, canonical_key FROM catalog_items ORDER BY id ASC LIMIT ?",
                        (batch_size,),
                    ).fetchall()
            next_cursor = int(rows[-1]["id"]) if rows else 0
            found_n = 0
            extracted_n = 0
            online_matched_n = 0
            online_attempts = 0
            for r in rows:
                if stop_event is not None and stop_event.is_set():
                    return interrupted
                ck = r["canonical_key"]
                # Strictly skips cloud_mount libraries (`include_cloud=False`) to prevent CD2/115 QPS spikes
                subs = self.subtitles.discover_subtitles(ck, include_cloud=False)
                if subs:
                    found_n += 1
                    continue
                # Step 1: Attempt local embedded soft-sub extraction on non-cloud sources
                try:
                    ext_res = self.subtitles.extract_embedded_soft_sub(ck)
                    if ext_res and ext_res.get("ok"):
                        extracted_n += 1
                        found_n += 1
                        details.append({"canonical_key": ck, "action": "extracted_soft_sub"})
                        continue
                except Exception:
                    pass
                # Step 2: Online dual-source subtitle auto-match (bounded per run)
                if stop_event is not None and stop_event.is_set():
                    return interrupted
                if online_attempts < max_online_attempts:
                    online_attempts += 1
                    try:
                        mres = (self.subtitles.auto_match_one(ck, stop_event=stop_event)
                                if stop_event is not None else self.subtitles.auto_match_one(ck))
                        if mres and mres.get("ok") and mres.get("saved"):
                            online_matched_n += 1
                            found_n += 1
                            details.append({"canonical_key": ck, "action": "online_matched", "provider": mres.get("provider", "")})
                    except Exception:
                        pass
            if stop_event is not None and stop_event.is_set():
                return interrupted
            affected = extracted_n + online_matched_n
            cloud_note = f"（已自动跳过 {len(cloud_keys)} 个网盘挂载库防触发风控）" if cloud_keys else ""
            summary = (
                f"巡检 {len(rows)} 部：现有字幕 {found_n} 部 · 新提取内嵌 {extracted_n} 部 · "
                f"在线补全 {online_matched_n} 部{cloud_note}"
            )
            stats = {
                "checked": len(rows),
                "with_subtitles": found_n,
                "extracted_soft_sub": extracted_n,
                "online_matched": online_matched_n,
                "skipped_cloud_libraries": len(cloud_keys),
                "cursor_id": next_cursor,
            }

        elif job_id == "metadata_enrich":
            scraper = getattr(self, "scraper", None)
            enriched_n = 0
            translated_n = 0
            with self.db.catalog_db() as cconn:
                pending_rows = cconn.execute(
                    "SELECT ci.id, ci.canonical_key, ci.number FROM item_completeness ic "
                    "JOIN catalog_items ci ON ci.id = ic.item_id "
                    f"WHERE (ic.tier1_json LIKE '%pending_enrich%' OR ic.tier0_status != 'complete') AND {_SCRAPE_ELIGIBLE} "
                    "ORDER BY ic.updated_at ASC LIMIT 8"
                ).fetchall()
                pending_t1 = int(
                    cconn.execute("SELECT COUNT(*) FROM item_completeness WHERE tier1_json LIKE '%pending_enrich%'").fetchone()[0]
                )
            if scraper is not None and pending_rows:
                for pr in pending_rows:
                    if stop_event is not None and stop_event.is_set():
                        return interrupted
                    try:
                        sres = scraper.scrape_number(str(pr["number"] or pr["canonical_key"]), persist=True)
                        if sres and sres.get("ok"):
                            enriched_n += 1
                            details.append({"canonical_key": pr["canonical_key"], "action": "scraped_enrich"})
                    except Exception:
                        pass
            # Autonomous non-JAV online enrichment sweep (Western StashDB/TPDB, Anime Bangumi, 3D DLsite)
            ce = getattr(self, "creator_enrichment", None)
            non_jav_n = 0
            if ce is not None and hasattr(ce, "run_pending_non_jav_sweep"):
                try:
                    nj_res = ce.run_pending_non_jav_sweep(limit=12)
                    non_jav_n = int(nj_res.get("matched") or 0)
                    enriched_n += non_jav_n
                except Exception:
                    pass
            # Real LLM metadata backfill when background auto-backfill policy is enabled & LLM ready
            tpol = self.translator.get_translate_policy()
            cands = self.translator.scan_candidates(limit=20)
            if (
                tpol.get("warm_mode") == "backfill"
                and cands
                and self.translator.llm.is_configured("translate")
                and not self.translator.llm.cfg.paused
            ):
                try:
                    bres = self.translator.backfill_batch(
                        limit=min(20, len(cands)),
                        ignore_window=not bool(tpol.get("offpeak_only", False)),
                    )
                    translated_n = int(bres.get("translated") or 0) + int(bres.get("cache_hits") or 0)
                    if bres.get("details"):
                        details.extend(bres["details"][:8])
                except Exception:
                    pass
            affected = enriched_n + translated_n
            summary = (
                f"实执行补齐元数据 {enriched_n} 部 · 补译落库 {translated_n} 项"
                f"（剩余待补缺口 {max(0, pending_t1 - enriched_n)} / 待译 {max(0, len(cands) - translated_n)}）"
            )
            stats = {
                "enriched": enriched_n,
                "translated": translated_n,
                "pending_enrich": pending_t1,
                "pending_translate": len(cands),
            }

        elif job_id == "cover_polish":
            from server.media.poster_localizer import (
                _configured_emby_bases,
                _fetch_remote_bytes_safe,
                localize_remote_posters,
                rebind_local_companion_posters,
            )
            from server.scraper.cropper import smart_crop_poster

            cursor = self._get_job_cursor(job_id)
            batch_size = 24
            assets_dir = Path(getattr(self, "assets_dir", self.db.db_dir.parent / "assets"))
            posters_dir = assets_dir / "posters"
            posters_dir.mkdir(parents=True, exist_ok=True)
            proxy_router = getattr(self, "proxy_router", None)
            path_mapper = getattr(self, "path_mapper", None)
            emby_bases = tuple(_configured_emby_bases(self.db))

            # Step 0 (Zero extra disk usage + zero external network): rebind any local companion
            # *-poster.* / poster.* / *-fanart.* already sitting next to local video files, then
            # gently localize a batch of remaining remote-only posters into permanent local WebP.
            rebind_res = rebind_local_companion_posters(self.db, path_mapper=path_mapper)
            rebound_local_n = int(rebind_res.get("rebound_local_posters", 0) or 0)
            rebound_fanart_n = int(rebind_res.get("rebound_local_fanarts", 0) or 0)
            loc_res = localize_remote_posters(
                self.db,
                assets_dir,
                proxy_router=proxy_router,
                limit=batch_size,
                max_workers=4,
                smart_crop_landscape=True,
            )
            localized_remote_n = int(loc_res.get("localized_remote_posters", 0) or 0)

            with self.db.catalog_db() as cconn:
                rows = cconn.execute(
                    f"SELECT id, canonical_key, poster_path, fanart_path, locked_fields_json, ({_SCRAPE_ELIGIBLE}) AS can_scrape FROM catalog_items ci "
                    "WHERE id > ? ORDER BY CASE WHEN poster_path = '' OR poster_path LIKE '%v3_temp_poster_%' OR poster_path LIKE 'http%' THEN 0 ELSE 1 END, id ASC LIMIT ?",
                    (cursor, batch_size),
                ).fetchall()
                if not rows and cursor > 0:
                    cursor = 0
                    rows = cconn.execute(
                        f"SELECT id, canonical_key, poster_path, fanart_path, locked_fields_json, ({_SCRAPE_ELIGIBLE}) AS can_scrape FROM catalog_items ci "
                        "ORDER BY CASE WHEN poster_path = '' OR poster_path LIKE '%v3_temp_poster_%' OR poster_path LIKE 'http%' THEN 0 ELSE 1 END, id ASC LIMIT ?",
                        (batch_size,),
                    ).fetchall()
            next_cursor = max((int(r["id"]) for r in rows), default=0)
            local_ok = 0
            polished_n = rebound_local_n + localized_remote_n
            scraped_official_n = 0
            temp_cropped_n = 0
            needs_polish = 0
            scraper_attempts = 0
            max_scraper_attempts = 6
            for r in rows:
                if stop_event is not None and stop_event.is_set():
                    return interrupted
                ck = str(r["canonical_key"])
                p = str(r["poster_path"] or "").strip()
                fanart = str(r["fanart_path"] or "").strip()
                locked = set(json.loads(r["locked_fields_json"] or "[]"))
                if "poster" in locked:
                    if p:
                        local_ok += 1
                    continue
                is_temp_crop = "v3_temp_poster_" in Path(p).name if p else False
                if p and not is_temp_crop and not p.startswith(("http://", "https://")) and Path(p).is_file():
                    p_name = Path(p).name
                    if "v3_poster_" in p_name or "v3_official_poster_" in p_name or "loc_poster_" in p_name:
                        local_ok += 1
                        continue
                    try:
                        from PIL import Image as _PilCheck

                        with _PilCheck.open(p) as _im_local:
                            _lw, _lh = _im_local.size
                        if _lh >= _lw:
                            # Already a native local portrait poster — never redundantly re-crop or duplicate it
                            local_ok += 1
                            continue
                    except Exception:
                        pass

                # Step A: If missing vertical poster OR currently using a temporary fanart crop, try AVera's own
                # scraper first to backfill an official vertical poster (gentle batch cap)!
                if (not p or is_temp_crop) and r["can_scrape"] and self.scraper is not None and scraper_attempts < max_scraper_attempts:
                    scraper_attempts += 1
                    try:
                        sres = self.scraper.scrape_number(ck, use_cache=True, persist=False)
                        off_url = str((sres.get("merged") or {}).get("poster_url") or "").strip() if sres.get("ok") else ""
                        if off_url and off_url.startswith(("http://", "https://")):
                            from server.media.media_optimizer import WEBP_MAX_EDGE, WEBP_QUALITY, transcode_image_to_webp

                            raw_off = _fetch_remote_bytes_safe(
                                off_url,
                                assets_dir=assets_dir,
                                proxy_router=proxy_router,
                                emby_bases=emby_bases,
                                timeout=10.0,
                            )
                            if raw_off and len(raw_off) >= 512:
                                tmp_off = posters_dir / f"raw_off_{ck}.jpg"
                                tmp_off.write_bytes(raw_off)
                                try:
                                    from PIL import Image as _PilImg

                                    with _PilImg.open(tmp_off) as im_chk:
                                        iw, ih = im_chk.size
                                    if ih > iw:
                                        # True official portrait poster -> save directly as compact WebP!
                                        dst_off = posters_dir / f"v3_official_poster_{ck}.webp"
                                        ok_w, final_p, _o, _n = transcode_image_to_webp(
                                            tmp_off, dst_off, max_edge=WEBP_MAX_EDGE, quality=WEBP_QUALITY
                                        )
                                        out_off = str(final_p) if ok_w and final_p.is_file() else ""
                                    else:
                                        cres_o = smart_crop_poster(tmp_off, posters_dir)
                                        out_off = str(cres_o.get("output_path") or "")
                                    if out_off and Path(out_off).is_file():
                                        with self.db.catalog_db() as cconn:
                                            cconn.execute(
                                                "UPDATE catalog_items SET poster_path = ?, updated_at = ? WHERE id = ?",
                                                (out_off, utc_now_iso(), int(r["id"])),
                                            )
                                        scraped_official_n += 1
                                        polished_n += 1
                                        local_ok += 1
                                        details.append({"canonical_key": ck, "action": "official_poster_backfilled", "poster_path": Path(out_off).name})
                                        continue
                                finally:
                                    tmp_off.unlink(missing_ok=True)
                    except Exception:
                        pass

                # Step B: Temporary smart-crop fallback from local/remote fanart (marked v3_temp_poster_ when poster was empty
                # so future scraper runs continue trying to upgrade it to an official vertical poster!)
                src_file: Path | None = None
                temp_dl: Path | None = None
                cand_local = Path(p) if (p and not is_temp_crop and not p.startswith(("http://", "https://"))) else (
                    Path(fanart) if (fanart and not fanart.startswith(("http://", "https://"))) else None
                )
                if cand_local is not None and not cand_local.is_file() and cand_local.suffix.lower() in (".jpg", ".jpeg", ".png"):
                    wp_c = cand_local.with_suffix(".webp")
                    if wp_c.is_file():
                        cand_local = wp_c
                if cand_local is not None and cand_local.is_file():
                    src_file = cand_local
                else:
                    remote_u = p if p.startswith(("http://", "https://")) else (fanart if fanart.startswith(("http://", "https://")) else "")
                    if remote_u:
                        raw_rem = _fetch_remote_bytes_safe(
                            remote_u,
                            assets_dir=assets_dir,
                            proxy_router=proxy_router,
                            emby_bases=emby_bases,
                            timeout=10.0,
                        )
                        if raw_rem and len(raw_rem) >= 512:
                            temp_dl = posters_dir / f"dl_{ck}.jpg"
                            temp_dl.write_bytes(raw_rem)
                            src_file = temp_dl
                if src_file is not None and src_file.is_file():
                    try:
                        use_temp_prefix = "v3_temp_poster_" if (not p or is_temp_crop) else ""
                        cres = smart_crop_poster(src_file, posters_dir, filename_prefix=use_temp_prefix)
                        out_p = str(cres.get("output_path") or "")
                        if out_p and Path(out_p).is_file():
                            with self.db.catalog_db() as cconn:
                                cconn.execute(
                                    "UPDATE catalog_items SET poster_path = ?, updated_at = ? WHERE id = ?",
                                    (out_p, utc_now_iso(), int(r["id"])),
                                )
                            polished_n += 1
                            if use_temp_prefix:
                                temp_cropped_n += 1
                            local_ok += 1
                            details.append({
                                "canonical_key": ck,
                                "action": "temp_fanart_crop" if use_temp_prefix else "v3_cropped",
                                "poster_path": Path(out_p).name,
                            })
                            continue
                    except Exception:
                        pass
                    finally:
                        if temp_dl is not None:
                            temp_dl.unlink(missing_ok=True)
                if p and not p.startswith(("http://", "https://")) and Path(p).is_file():
                    local_ok += 1
                else:
                    needs_polish += 1
                    details.append({"canonical_key": ck, "status": "missing_local_crop"})
            affected = polished_n
            summary = (
                f"本批巡检 {len(rows)} 部：本地回绑 {rebound_local_n} 张 · 远程转本地 {localized_remote_n} 张 · "
                f"刮削补官方竖版 {scraped_official_n} 张 · 临时横图裁剪 {temp_cropped_n} 张 · 本地就绪 {local_ok} 张 · 待补 {needs_polish} 张"
            )
            stats = {
                "polished": polished_n,
                "rebound_local_posters": rebound_local_n,
                "rebound_local_fanarts": rebound_fanart_n,
                "localized_remote_posters": localized_remote_n,
                "scraped_official": scraped_official_n,
                "temp_cropped": temp_cropped_n,
                "local_ok": local_ok,
                "needs_polish": needs_polish,
                "cursor_id": next_cursor,
            }

        elif job_id == "actor_dedupe":
            cands = self.scan_actor_dedupe_candidates()
            affected = len(cands)
            summary = f"扫描演员库：发现 {len(cands)} 组可一键归并的异名演员" if cands else "演员实体整洁，暂未发现分裂异名"
            stats = {"candidate_groups": len(cands)}
            details = cands[:10]

        elif job_id == "quality_scan":
            scan = self.quality.scan_redundant_versions()
            affected = int(scan["duplicate_groups"])
            summary = (
                f"发现 {scan['duplicate_groups']} 组冗余旧版，可安全释放 {scan['reclaimable_gb']} GB"
                if scan["duplicate_groups"]
                else "片库版本整洁，暂无冗余旧版"
            )
            stats = {"duplicate_groups": scan["duplicate_groups"], "reclaimable_gb": scan["reclaimable_gb"]}
            details = [{"canonical_key": g["canonical_key"], "reclaimable_bytes": g["reclaimable_bytes"]} for g in scan["groups"][:10]]

        elif job_id == "ai_warmup":
            w_pal = self.palettes.warm_missing(limit=40)
            cursor = self._get_job_cursor(job_id)
            with self.db.catalog_db() as cconn:
                rows = cconn.execute(
                    "SELECT id, canonical_key, content_type FROM catalog_items WHERE id > ? ORDER BY id ASC LIMIT 40",
                    (cursor,),
                ).fetchall()
                if not rows and cursor > 0:
                    cursor = 0
                    rows = cconn.execute(
                        "SELECT id, canonical_key, content_type FROM catalog_items ORDER BY id ASC LIMIT 40"
                    ).fetchall()
            next_cursor = int(rows[-1]["id"]) if rows else 0
            stills_n = 0
            chapters_n = 0
            llm = getattr(self.subtitles, "llm", None)
            llm_ok = bool(llm and llm.is_configured("plot_split") and not llm.cfg.paused and not llm._circuit_tripped)
            existing_ch_cks: set[str] = set()
            if llm_ok and rows:
                with self.db.user_db() as uconn:
                    existing_ch_cks = {
                        str(x[0])
                        for x in uconn.execute("SELECT canonical_key FROM media_chapters WHERE status = 'ok'").fetchall()
                    }
            for r in rows:
                if stop_event is not None and stop_event.is_set():
                    return interrupted
                ck = str(r["canonical_key"])
                res = self.vision.index_item_stills(ck)
                stills_n += int(res.get("indexed") or 0)
                # Historical chapter backfill cursor (bounded to 5/run; strictly skips unconfigured/tripped LLM; NEVER pre-runs Story Mode!)
                if (llm_ok and chapters_n < 5 and ck not in existing_ch_cks
                        and is_auto_plot_split_eligible(r["content_type"])):
                    try:
                        cues, _sha, _ao = self.subtitles.load_cues(ck)
                        if len(cues) >= MIN_PLOT_LINES:
                            cres = self.subtitles.analyze_chapters(ck, ignore_window=False)
                            if cres.get("fuse_tripped"):
                                llm_ok = False
                            elif cres.get("ok") and cres.get("status") == "ok":
                                chapters_n += 1
                                existing_ch_cks.add(ck)
                                details.append({"canonical_key": ck, "action": "chapters_analyzed"})
                    except LLMFuseTrippedError:
                        llm_ok = False
                    except Exception:
                        pass
            affected = int(w_pal["warmed"]) + stills_n + chapters_n
            summary = f"预热 {w_pal['warmed']} 部动态氛围色卡 · 游标索引 {stills_n} 张剧照视觉特征 · 补齐 {chapters_n} 部历史剧情章节"
            stats = {
                "palettes_warmed": w_pal["warmed"],
                "stills_indexed": stills_n,
                "chapters_analyzed": chapters_n,
                "cursor_id": next_cursor,
            }

        elif job_id == "file_organizer":
            if not self.organizer:
                summary = "本地文件整理服务未初始化"
            else:
                enabled_libs = [p for p in self.organizer.list_policies() if p["enabled"] and p["eligible"]]
                if not enabled_libs:
                    summary = "暂无开启本地整理的媒体库（严格遵循默认只读托管安全总闸）"
                    stats = {"enabled_libraries": 0, "ready_files": 0}
                else:
                    ready_total = 0
                    conflicts_total = 0
                    for pol in enabled_libs:
                        if stop_event is not None and stop_event.is_set():
                            return interrupted
                        prev = self.organizer.preview_batch(pol["library_key"], limit=100)
                        ready_total += int(prev["summary"]["ready"])
                        conflicts_total += int(prev["summary"]["conflict"])
                        details.append({
                            "library_key": pol["library_key"],
                            "ready": prev["summary"]["ready"],
                            "conflicts": prev["summary"]["conflict"],
                            "can_execute": prev["can_execute"],
                        })
                    affected = ready_total
                    summary = f"已干跑预检 {len(enabled_libs)} 个已授权库：待规范整理 {ready_total} 部，冲突跳过 {conflicts_total} 部（需人工确认后执行）"
                    stats = {"enabled_libraries": len(enabled_libs), "ready_files": ready_total, "conflicts": conflicts_total}

        elif job_id == "creator_trends_refresh":
            stats = self.refresh_creator_trends()
            affected = stats["ingested"]
            details = stats["source_reports"]
            summary = f"同步 {stats['plugins_run']} 个热榜来源，更新 {affected} 位创作者，后台补图 {stats['visuals_queued']} 位"
            if not stats["ok"]:
                failed = [r["plugin_id"] for r in details if not r["ok"]]
                summary += f"。{len(failed)} 个来源失败，请检查插件配置后重试"
                with self.db.user_db() as conn:
                    conn.execute(
                        "UPDATE caretaker_jobs SET state='degraded',consecutive_failures=consecutive_failures+1,"
                        "last_run_at=?,last_summary=?,last_error=?,stats_json=?,updated_at=? WHERE job_id=?",
                        (started, summary, ", ".join(failed), json.dumps(stats), utc_now_iso(), job_id),
                    )
                    conn.execute(
                        "INSERT INTO caretaker_runs(job_id,status,summary,affected_n,details_json,started_at,finished_at) "
                        "VALUES(?,'failed',?,?,?,?,?)", (job_id, summary, affected, json.dumps(details), started, utc_now_iso()),
                    )
                return {"ok": False, "job_id": job_id, "summary": summary, "stats": stats, "details": details}

        elif self.plugin_manager is not None and self.plugin_manager.has_schedule(job_id):
            try:
                pres = self.plugin_manager.run_schedule(job_id)
                if pres.get("ok") is False or pres.get("status") in ("failed", "error"):
                    return self._plugin_failed(job_id, started)
                affected = int(pres.get("affected") or pres.get("inserted_new") or 0)
                summary = str(pres.get("summary") or f"插件任务 {job_id} 执行完成（处理 {affected} 项）")
                stats = {k: v for k, v in pres.items() if k not in ("summary", "details")}
                if isinstance(pres.get("details"), list):
                    details = pres["details"][:20]
            except Exception:
                return self._plugin_failed(job_id, started)

        else:
            raise FileNotFoundError(f"不支持立即运行未知任务：{job_id}")

        finished = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO caretaker_runs(job_id, status, summary, affected_n, details_json, started_at, finished_at) "
                "VALUES(?, 'ok', ?, ?, ?, ?, ?)",
                (job_id, summary, affected, json.dumps(details, ensure_ascii=False), started, finished),
            )
            uconn.execute(
                "UPDATE caretaker_jobs SET state='healthy', consecutive_failures=0, last_run_at=?, last_ok_at=?, "
                "last_summary=?, last_error='', stats_json=?, webhook_notified_at='', updated_at=? WHERE job_id = ?",
                (finished, finished, summary, json.dumps(stats, ensure_ascii=False), finished, job_id),
            )
            uconn.execute(
                "UPDATE caretaker_incidents SET status='resolved', updated_at=? WHERE job_id=? AND status='open'",
                (finished, job_id),
            )

        return {
            "ok": True,
            "job_id": job_id,
            "summary": summary,
            "affected_n": affected,
            "stats": stats,
            "details": details[:10],
            "finished_at": finished,
        }

    def record_external_heartbeat(
        self,
        *,
        job_id: str,
        name: str = "",
        status: str = "ok",
        summary: str = "",
        sla_minutes: int = 360,
        fix_hint: str = "",
        error: str = "",
    ) -> dict[str, Any]:
        """External script workshop heartbeat intake (DESIGN_CARETAKER_ECOSYSTEM.md §5.3)."""
        jid = job_id.strip()
        if not jid:
            raise ValueError("job_id 不能为空")
        now = utc_now_iso()
        ok_like = status.lower() in ("ok", "healthy", "success")
        state = "healthy" if ok_like else ("degraded" if status.lower() == "degraded" else "needs_attention")

        with self.db.user_db() as uconn:
            ex = uconn.execute("SELECT consecutive_failures FROM caretaker_jobs WHERE job_id = ?", (jid,)).fetchone()
            fails = 0 if ok_like else (int(ex["consecutive_failures"]) + 1 if ex else 1)
            if fails >= 3 and not ok_like:
                state = "stalled"
            uconn.execute(
                "INSERT INTO caretaker_jobs("
                "job_id, name, category, description, enabled, schedule_mode, sla_minutes, "
                "state, consecutive_failures, last_run_at, last_ok_at, last_summary, last_error, fix_hint, updated_at"
                ") VALUES(?, ?, 'external', '外部接入脚本心跳任务', 1, 'immediate', ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(job_id) DO UPDATE SET "
                "name=CASE WHEN excluded.name != '' THEN excluded.name ELSE caretaker_jobs.name END, "
                "sla_minutes=excluded.sla_minutes, state=excluded.state, "
                "consecutive_failures=excluded.consecutive_failures, last_run_at=excluded.last_run_at, "
                "last_ok_at=CASE WHEN excluded.last_ok_at != '' THEN excluded.last_ok_at ELSE caretaker_jobs.last_ok_at END, "
                "last_summary=excluded.last_summary, last_error=excluded.last_error, "
                "fix_hint=CASE WHEN excluded.fix_hint != '' THEN excluded.fix_hint ELSE caretaker_jobs.fix_hint END, "
                "updated_at=excluded.updated_at",
                (
                    jid,
                    name or jid,
                    max(1, int(sla_minutes)),
                    state,
                    fails,
                    now,
                    now if ok_like else "",
                    summary or ("运行正常" if ok_like else "外部任务上报异常"),
                    error if not ok_like else "",
                    fix_hint or "检查外部脚本日志与网络出口配置。",
                    now,
                ),
            )
            uconn.execute(
                "INSERT INTO caretaker_runs(job_id, status, summary, affected_n, details_json, started_at, finished_at) "
                "VALUES(?, ?, ?, 0, '[]', ?, ?)",
                (jid, "ok" if ok_like else "failed", summary or error, now, now),
            )
            pending_alert: dict[str, Any] | None = None
            if ok_like:
                uconn.execute(
                    "UPDATE caretaker_jobs SET webhook_notified_at='' WHERE job_id=?",
                    (jid,),
                )
                uconn.execute(
                    "UPDATE caretaker_incidents SET status='resolved', updated_at=? WHERE job_id=? AND status='open'",
                    (now, jid),
                )
            else:
                inc_id = self._upsert_incident(
                    uconn,
                    job_id=jid,
                    severity=state,
                    title=f"外部任务「{name or jid}」异常（连续失败 {fails} 次）",
                    reason_human=error or summary or "外部脚本上报执行失败",
                    impact_scope="仅影响该外部自动化链路，不影响 AVera 核心片库与播片。",
                    fix_hint=fix_hint or "检查外部脚本凭据或通过 MCP 交由 AI 排查。",
                    diagnostics={"job_id": jid, "status": status, "error": error, "consecutive_failures": fails},
                )
                if self._should_notify(uconn, jid, dt.datetime.now(dt.timezone.utc)):
                    uconn.execute(
                        "UPDATE caretaker_jobs SET webhook_notified_at=? WHERE job_id=?",
                        (now, jid),
                    )
                    pending_alert = {
                        "incident_id": inc_id,
                        "job_id": jid,
                        "job_name": name or jid,
                        "severity": state,
                        "title": sanitize_diagnostics(f"外部任务「{name or jid}」异常（连续失败 {fails} 次）"),
                        "reason_human": sanitize_diagnostics(error or summary or "外部脚本上报执行失败"),
                        "fix_hint": fix_hint or "检查外部脚本凭据或通过 MCP 交由 AI 排查。",
                        "occurred_at": now,
                    }

        if pending_alert and callable(self.event_emitter):
            self.event_emitter("on_caretaker_alert", pending_alert)

        return {"ok": True, "job_id": jid, "state": state, "recorded_at": now}

    def _should_notify(self, uconn, job_id: str, ref: dt.datetime, *, cooldown_minutes: int = 60) -> bool:
        """Deduplicate outgoing alerts per job within cooldown_minutes (reset upon healthy recovery)."""
        row = uconn.execute(
            "SELECT webhook_notified_at FROM caretaker_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        if not row or not row["webhook_notified_at"]:
            return True
        prev = _parse_iso(row["webhook_notified_at"])
        if prev is None:
            return True
        return (ref - prev).total_seconds() >= cooldown_minutes * 60

    def _upsert_incident(
        self,
        uconn,
        *,
        job_id: str,
        severity: str,
        title: str,
        reason_human: str,
        impact_scope: str,
        fix_hint: str,
        diagnostics: dict[str, Any],
    ) -> int:
        now = utc_now_iso()
        safe_diag = sanitize_diagnostics(diagnostics)
        fixes = [
            {"action": "fix_hint", "label": fix_hint},
            {"action": "mcp_handoff", "label": "复制脱敏诊断包 / 通过 MCP 交给 AI 排查"},
        ]
        existing = uconn.execute(
            "SELECT id FROM caretaker_incidents WHERE job_id = ? AND status = 'open' ORDER BY id DESC LIMIT 1",
            (job_id,),
        ).fetchone()
        if existing:
            uconn.execute(
                "UPDATE caretaker_incidents SET severity=?, title=?, reason_human=?, impact_scope=?, actionable_fixes=?, diagnostics_json=?, updated_at=? WHERE id=?",
                (severity, title, reason_human, impact_scope, json.dumps(fixes, ensure_ascii=False),
                 json.dumps(safe_diag, ensure_ascii=False), now, existing["id"]),
            )
            return int(existing["id"])
        cur = uconn.execute(
            "INSERT INTO caretaker_incidents(job_id, severity, title, reason_human, impact_scope, actionable_fixes, diagnostics_json, status, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,'open',?,?)",
            (
                job_id,
                severity,
                title,
                reason_human,
                impact_scope,
                json.dumps(fixes, ensure_ascii=False),
                json.dumps(safe_diag, ensure_ascii=False),
                now,
                now,
            ),
        )
        return int(cur.lastrowid)

    def evaluate_sla_watchdog(self, *, now_dt: dt.datetime | None = None) -> list[dict[str, Any]]:
        """Check all enabled jobs against their SLA window, escalate stalled jobs & emit deduplicated alerts."""
        ref = now_dt or dt.datetime.now(dt.timezone.utc)
        ref_iso = ref.isoformat().replace("+00:00", "Z")
        escalated: list[dict[str, Any]] = []
        alerts_to_emit: list[dict[str, Any]] = []
        with self.db.user_db() as uconn:
            jobs = uconn.execute(
                "SELECT * FROM caretaker_jobs WHERE enabled = 1 AND schedule_mode != 'manual'"
            ).fetchall()
            for j in jobs:
                if not self._available(j):
                    continue
                last_ok = _parse_iso(j["last_ok_at"])
                if last_ok is None:
                    continue
                age_min = (ref - last_ok).total_seconds() / 60.0
                sla = int(j["sla_minutes"] or 1440)
                external = j["category"] == "external"
                due = (last_ok + dt.timedelta(minutes=sla) if external else
                       _eligible_at(last_ok, j["schedule_mode"], sla))
                # This loop runs BEFORE dispatch. Give the dispatcher a full
                # tick plus one to finish. An external sender owns its own SLA.
                grace = dt.timedelta(seconds=0 if external else 2 * self.watchdog_interval_sec)
                deadline = due + grace
                if not external and j["schedule_mode"] == "night_only" and deadline.astimezone().hour >= 7:
                    deadline = _in_window(deadline, "night_only") + grace
                if ref <= deadline:
                    if not external:
                        _clear_early_alarm(uconn, j, ref_iso)
                    continue
                if j["category"] == "plugin" and j["last_error"] and j["consecutive_failures"]:
                    # A failed run is accounted for separately, not a missing heartbeat.
                    continue
                uconn.execute(
                    "UPDATE caretaker_jobs SET state='stalled', updated_at=? WHERE job_id=?",
                    (ref_iso, j["job_id"]),
                )
                if external:
                    title = f"「{j['name']}」超过约定时间未报到"
                    reason = f"已 {int(age_min)} 分钟未收到外部脚本的成功报告，约定间隔 {sla} 分钟。"
                else:
                    title = f"「{j['name']}」错过了计划检查"
                    due_text = due.astimezone().strftime("%m-%d %H:%M")
                    reason = f"原定服务器时间 {due_text} 检查，尚未收到完成结果。"
                    if j["schedule_mode"] == "night_only":
                        reason += "这项检查只在每天 00:00–07:00 自动运行。"
                inc_id = self._upsert_incident(
                    uconn,
                    job_id=j["job_id"],
                    severity="stalled",
                    title=title,
                    reason_human=reason,
                    impact_scope="这项任务的更新可能延迟，已保存的结果仍可使用。",
                    fix_hint=j["fix_hint"] or "手动触发运行一次或通过 MCP 排查。",
                    diagnostics={"job_id": j["job_id"], "last_ok_at": j["last_ok_at"], "age_minutes": round(age_min, 1), "sla_minutes": sla},
                )
                notified = False
                if self._should_notify(uconn, j["job_id"], ref):
                    uconn.execute(
                        "UPDATE caretaker_jobs SET webhook_notified_at=? WHERE job_id=?",
                        (ref_iso, j["job_id"]),
                    )
                    notified = True
                    alerts_to_emit.append({
                        "incident_id": inc_id,
                        "job_id": j["job_id"],
                        "job_name": j["name"],
                        "severity": "stalled",
                        "title": sanitize_diagnostics(title),
                        "reason_human": sanitize_diagnostics(reason),
                        "fix_hint": j["fix_hint"] or "手动触发运行一次或通过 MCP 排查。",
                        "age_minutes": round(age_min, 1),
                        "sla_minutes": sla,
                        "occurred_at": ref_iso,
                    })
                escalated.append({
                    "job_id": j["job_id"],
                    "incident_id": inc_id,
                    "age_minutes": round(age_min, 1),
                    "alert_emitted": notified,
                })

        if alerts_to_emit and callable(self.event_emitter):
            for payload in alerts_to_emit:
                self.event_emitter("on_caretaker_alert", payload)
        return escalated

    def run_due_scheduled_jobs(
        self, *, now: dt.datetime | None = None, stop_event: threading.Event | None = None,
    ) -> list[dict[str, Any]]:
        """Auto-dispatch enabled built-in Caretaker jobs respecting schedule_mode (immediate / night_only) & SLA cadence."""
        ref_utc = now or dt.datetime.now(dt.timezone.utc)
        ref_local = ref_utc.astimezone()
        in_night_window = 0 <= ref_local.hour < 7
        due_ids: list[str] = []

        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT job_id, category, schedule_mode, sla_minutes, last_run_at "
                "FROM caretaker_jobs WHERE category IN ('builtin', 'plugin') AND enabled = 1 ORDER BY job_id ASC"
            ).fetchall()

        for r in rows:
            if not self._available(r):
                continue
            mode = str(r["schedule_mode"] or "manual")
            if mode == "manual":
                continue
            if mode == "night_only" and not in_night_window:
                continue
            last_run = _parse_iso(str(r["last_run_at"] or ""))
            if last_run and ref_utc < _eligible_at(last_run, mode, int(r["sla_minutes"] or 1440)):
                continue
            due_ids.append(str(r["job_id"]))

        executed: list[dict[str, Any]] = []
        for jid in due_ids:
            if stop_event is not None and stop_event.is_set():
                return executed
            try:
                res = self.run_job(jid, stop_event=stop_event) if stop_event is not None else self.run_job(jid)
                if res.get("interrupted"):
                    return executed
                executed.append({"job_id": jid, "ok": res.get("ok", True), "summary": res.get("summary", "")})
            except Exception as exc:
                executed.append({"job_id": jid, "ok": False, "error": str(exc)})
        # Scheduled Actor Radar polling during night window (M3.5c #4)
        if stop_event is not None and stop_event.is_set():
            return executed
        if in_night_window and self.search_curate is not None:
            try:
                # The watchdog ticks frequently. Schedule each active account once
                # per window; never hold the discovery loop during external requests.
                for uid in self.search_curate.due_radar_users(ref_utc):
                    result = self.search_curate.start_radar_sync_bg(user_id=uid, pool_service=self.pool, due_at=ref_utc)
                    executed.append({
                        "job_id": "actor_radar_poll",
                        "ok": bool(result.get("ok")),
                        "summary": "已安排追更检查，可在追更页查看结果。" if result.get("ok")
                                   else "未能开始追更检查，请在追更页重试。",
                    })
            except Exception:
                executed.append({"job_id": "actor_radar_poll", "ok": False,
                                 "summary": "追更检查未完成，已保留原有记录。请检查来源连接后重新巡检。"})
        return executed

    def get_sanitized_incident(self, incident_id: int) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT * FROM caretaker_incidents WHERE id = ?", (incident_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f"故障记录 #{incident_id} 不存在")
        return {
            "bundle_format": "avera.caretaker.incident.v1",
            "generated_at": utc_now_iso(),
            "incident_id": int(row["id"]),
            "job_id": row["job_id"],
            "severity": row["severity"],
            "title": sanitize_diagnostics(row["title"]),
            "reason_human": sanitize_diagnostics(row["reason_human"]),
            "impact_scope": sanitize_diagnostics(row["impact_scope"]),
            "actionable_fixes": sanitize_diagnostics(json.loads(row["actionable_fixes"] or "[]")),
            "diagnostics": sanitize_diagnostics(json.loads(row["diagnostics_json"] or "{}")),
            "mcp_hint": "可直接发给连接了 AVera MCP 的 AI 助手，执行诊断与配置自愈。",
        }

    def get_digest(self) -> dict[str, Any]:
        """Calm Caretaker Digest Card + detail runs + open incidents (DESIGN_CARETAKER_ECOSYSTEM.md §1.3)."""
        jobs = self.list_jobs()
        with self.db.user_db() as uconn:
            runs = [
                dict(r)
                for r in uconn.execute("SELECT * FROM caretaker_runs ORDER BY id DESC LIMIT 12").fetchall()
            ]
            incidents = [
                dict(r)
                for r in uconn.execute(
                    "SELECT * FROM caretaker_incidents WHERE status = 'open' ORDER BY id DESC LIMIT 20"
                ).fetchall()
            ]
        for inc in incidents:
            inc["actionable_fixes"] = json.loads(inc.pop("actionable_fixes", "[]") or "[]")
            inc["diagnostics"] = json.loads(inc.pop("diagnostics_json", "{}") or "{}")

        with self.db.catalog_db() as cconn:
            open_triage = int(
                cconn.execute("SELECT COUNT(*) FROM scrape_triage_inbox WHERE status IN ('red', 'yellow')").fetchone()[0]
            )

        flywheel_today: dict[str, Any] = {
            "day": dt.datetime.now().strftime("%Y-%m-%d"),
            "new_ingested": 0,
            "auto_scraped": 0,
            "auto_subtitled": 0,
            "auto_chapters": 0,
            "auto_translated": 0,
            "auto_organized": 0,
            "pool_fulfilled": 0,
            "upgrade_candidates": 0,
            "triage_routed": 0,
            "open_triage_count": open_triage,
        }
        flywheel_queue: dict[str, Any] = {"pending": 0, "running": 0, "deferred_night": 0, "done": 0, "failed": 0}
        if self.ingest_pipeline is not None:
            try:
                flywheel_today = {**self.ingest_pipeline.today_metrics(), "open_triage_count": open_triage}
                flywheel_queue = self.ingest_pipeline.get_status().get("queue") or flywheel_queue
            except Exception:
                pass

        fw_parts: list[str] = []
        if flywheel_today.get("new_ingested"):
            fw_parts.append(f"新入库 {flywheel_today['new_ingested']} 部")
        if flywheel_today.get("auto_scraped"):
            fw_parts.append(f"自动刮削 {flywheel_today['auto_scraped']} 部")
        if flywheel_today.get("auto_subtitled"):
            fw_parts.append(f"自动补中字 {flywheel_today['auto_subtitled']} 部")
        if flywheel_today.get("auto_chapters"):
            fw_parts.append(f"剧情分章节 {flywheel_today['auto_chapters']} 部")
        if flywheel_today.get("upgrade_candidates"):
            fw_parts.append(f"新发现可洗版 {flywheel_today['upgrade_candidates']} 组")

        highlights = [j["last_summary"] for j in jobs if j["last_summary"] and j["state"] == "healthy"][:3]
        attention_n = len(incidents) + open_triage
        if fw_parts:
            headline = f"今日自动飞轮：{' · '.join(fw_parts)}"
            if highlights:
                headline += f"；近期巡检：{' · '.join(highlights[:2])}"
        elif highlights:
            headline = f"最近自治成果：{' · '.join(highlights)}"
        else:
            headline = "片库自治管家已就位，点下方任意服务即可立即巡检或按夜间时间窗自动守护。"
        if attention_n > 0:
            headline += f"；另有 {attention_n} 项存疑待你确认 ›"

        return {
            "ok": True,
            "headline": headline,
            "healthy_jobs": sum(1 for j in jobs if j["state"] == "healthy"),
            "total_jobs": len(jobs),
            "open_incidents_count": len(incidents),
            "open_triage_count": open_triage,
            "flywheel_today": flywheel_today,
            "flywheel_queue": flywheel_queue,
            "jobs": jobs,
            "recent_runs": runs,
            "open_incidents": incidents,
        }
