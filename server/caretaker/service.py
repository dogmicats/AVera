"""Library Caretaker: Built-In Autonomous Services, 4-State SLA Watchdog, Digest Card & External Heartbeat."""

from __future__ import annotations

import datetime as dt
import json
import logging
import time
import threading
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from server.ai.idle import TRACKS, clear_track_alert, idle_stats, llm_gate, record_tick
from server.ai.llm_core import LLMFuseTrippedError, LLMInputTooLargeError
from server.ai.palette import PaletteService
from server.ai.subtitles import NATIVE_CN_TYPES, SubtitlePlotService
from server.ai.vision import VisionIntelligenceService
from server.db.connection import DatabaseManager, utc_now_iso
from server.media.classifier import catalog_content_type
from server.media.cloud_guard import get_cloud_mount_scope
from server.scraper.engine import sanitize_diagnostics
from server.scraper.quality import QualityVersionManager
from server.scraper.rule_packs import RulePackManager
from server.scraper.translator import MetadataTranslator

BUILTIN_CARETAKER_JOBS: list[dict[str, Any]] = [
    {
        "job_id": "subtitle_backfill",
        "name": "查找字幕",
        "description": "检查本地影片的字幕，尝试提取内嵌字幕或在线查找。跳过网盘。",
        "schedule_mode": "night_only",
        "sla_minutes": 1440,
        "fix_hint": "检查影片文件夹能否读取，或在播放器中添加字幕。",
    },
    {
        "job_id": "metadata_enrich",
        "name": "补全影片资料",
        "description": "查找缺少的影片资料。开启自动翻译后，也会按预算翻译资料。",
        "schedule_mode": "night_only",
        "sla_minutes": 1440,
        "fix_hint": "检查资料来源能否连接。翻译失败时，查看模型设置与预算。",
    },
    {
        "job_id": "cover_polish",
        "name": "补齐竖版封面",
        "description": "先找本地封面，再查找竖版图。没有合适图片时会尝试裁剪横图。",
        "schedule_mode": "manual",
        "sla_minutes": 2880,
        "fix_hint": "检查原图能否打开，或在影片详情更换封面。",
    },
    {
        "job_id": "actor_dedupe",
        "name": "查找重复演员",
        "description": "找出可能属于同一人的不同名字，是否合并由你决定。",
        "schedule_mode": "manual",
        "sla_minutes": 2880,
        "fix_hint": "检查演员名字和别名。",
    },
    {
        "job_id": "quality_scan",
        "name": "对比影片版本",
        "description": "比较同一部影片的不同版本，估算占用空间。不会删除文件。",
        "schedule_mode": "night_only",
        "sla_minutes": 1440,
        "fix_hint": "先确认片源可用，再对比版本。",
    },
    {
        "job_id": "ai_warmup",
        "name": "准备图片和章节",
        "description": "为封面取色，让剧照可用于找相似影片，并按设置生成剧情章节。",
        "schedule_mode": "immediate",
        "sla_minutes": 1440,
        "fix_hint": "图片处理失败时检查原图。生成章节需要可用的字幕和模型。",
        "default_enabled": True,
    },
    {
        "job_id": "creator_trends_refresh",
        "name": "更新创作者榜单",
        "description": "从已开启的来源更新榜单，并为创作者补图。",
        "schedule_mode": "immediate",
        "sla_minutes": 720,
        "fix_hint": "在插件管理中检查榜单来源和网络。",
    },
    {
        "job_id": "file_organizer",
        "name": "预览文件整理",
        "description": "查看哪些文件可以整理、哪些文件名有冲突。预览不会移动文件。",
        "schedule_mode": "manual",
        "sla_minutes": 2880,
        "fix_hint": "请先在本地文件整理中选择允许整理的片库。",
        "default_enabled": False,
    },
]


_BUILTINS = {job["job_id"]: job for job in BUILTIN_CARETAKER_JOBS}
_RUN_LABELS = {
    "subtitle_backfill": "查字幕",
    "metadata_enrich": "补资料",
    "cover_polish": "补封面",
    "actor_dedupe": "查重",
    "quality_scan": "对比版本",
    "ai_warmup": "开始处理",
    "creator_trends_refresh": "更新榜单",
    "file_organizer": "预览整理",
}


def _schedule_label(job: dict) -> str:
    if job["schedule_mode"] == "manual":
        return "仅手动"
    external = job["category"] == "external"
    minutes = max(1 if external else 15, int(job["sla_minutes"] or 1440))
    if minutes % 1440 == 0:
        interval = "每天" if minutes == 1440 else f"每 {minutes // 1440} 天"
    elif minutes % 60 == 0:
        interval = f"每 {minutes // 60} 小时"
    else:
        interval = f"每 {minutes} 分钟"
    if external:
        return f"外部任务 · {interval}报告一次" if job["enabled"] else "外部任务 · 提醒已关"
    if not job["enabled"]:
        return "自动运行已关"
    if job["schedule_mode"] == "night_only":
        return f"{interval} · 凌晨 0–7 点运行"
    return interval


def _result(job_id: str, stats: dict, fallback: str = "") -> str:
    # Reuse the saved counts on older installations without rewriting run history.
    if not stats:
        return fallback
    if job_id == "subtitle_backfill" and "checked" in stats:
        parts = [f"检查了 {stats['checked']} 部"]
        if stats.get("extracted_soft_sub"):
            parts.append(f"提取字幕 {stats['extracted_soft_sub']} 部")
        if stats.get("online_matched"):
            parts.append(f"在线找到 {stats['online_matched']} 部")
        if len(parts) == 1:
            parts.append("没有新增字幕")
        if stats.get("skipped_cloud_libraries"):
            parts.append("已跳过网盘")
        return " · ".join(parts)
    if job_id == "metadata_enrich":
        return _changes(stats, (("enriched", "补全资料", "部"), ("translated", "翻译", "项")), "没有新增资料")
    if job_id == "cover_polish":
        return _changes(stats, (("polished", "更新", "张"), ("needs_polish", "还缺", "张")), "没有更新封面")
    if job_id == "actor_dedupe" and "candidate_groups" in stats:
        n = stats["candidate_groups"]
        return f"有 {n} 组名字可能属于同一人" if n else "没发现重复演员"
    if job_id == "quality_scan" and "duplicate_groups" in stats:
        n = stats["duplicate_groups"]
        return f"{n} 部影片有多个版本" if n else "没发现重复版本"
    if job_id == "ai_warmup":
        return _changes(stats, (("palettes_warmed", "提取配色", "部"), ("stills_indexed", "处理剧照", "张"),
                                ("stills_tagged", "标注剧照", "张"),
                                ("chapters_analyzed", "生成章节", "部"), ("translated", "翻译", "项")), "没有新增图片或章节")
    if job_id == "file_organizer" and "enabled_libraries" in stats:
        if not stats["enabled_libraries"]:
            return "还没有可整理的片库"
        return _changes(stats, (("ready_files", "可整理", "项"), ("conflicts", "有冲突", "项")), "没有待整理文件")
    if job_id == "creator_trends_refresh" and "plugins_run" in stats:
        if not stats["plugins_run"]:
            return "没有可用的榜单来源"
        failed = sum(not x.get("ok") for x in stats.get("source_reports", []))
        if failed or stats.get("ok") is False:
            return (f"{failed} 个来源更新失败" if failed else "榜单更新失败") + "，请检查来源设置"
        return _changes(stats, (("ingested", "更新", "位创作者"), ("visuals_queued", "待补图", "位")), "榜单没有更新")
    return fallback


def _changes(stats, fields, empty):
    return " · ".join(f"{label} {stats[key]} {unit}" for key, label, unit in fields if stats.get(key)) or empty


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
        self._idle_lock = threading.Lock()
        self._idle_due = time.monotonic() + 900
        stats = idle_stats(db)
        alerts = ("fuse_tripped", "error")
        if stats["last_status"] in alerts or any(status in alerts for status in stats["track_status"].values()):
            llm = getattr(subtitles, "llm", None) or getattr(translator, "llm", None)
            if llm and not llm.cfg.paused and not llm._circuit_tripped:
                usage = llm.today_usage("backfill")
                if usage["tok_total"] < usage["token_limit"] and usage["items_count"] < usage["item_limit"]:
                    tracks = tuple(track for track, status in stats["track_status"].items() if status in alerts)
                    clear_track_alert(db, tracks or ("chapters", "translate"))
        self.translator.playback_active = self._playing
        self.subtitles.playback_active = self._playing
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
                "fix_hint=excluded.fix_hint, updated_at=excluded.updated_at",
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

    def list_jobs(self, *, user_id=None) -> list[dict[str, Any]]:
        from server.ingest import source_health
        self.evaluate_sla_watchdog()
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT * FROM caretaker_jobs ORDER BY CASE category WHEN 'builtin' THEN 0 ELSE 1 END, job_id ASC"
            ).fetchall()
            sources = source_health.bindings(self.plugin_manager)
            hidden = source_health.restricted(uconn, self.plugin_manager, user_id)
            health = {r["job_id"]: source_health.status(uconn, sources[r["job_id"]], user_id, r)
                      for r in rows if r["job_id"] in sources and r["job_id"] not in hidden}
        out = []
        for r in rows:
            if r["job_id"] in hidden or not self._available(r):
                continue
            d = dict(r)
            d["enabled"] = bool(d["enabled"])
            d["stats"] = json.loads(d.pop("stats_json", "{}") or "{}")
            spec = _BUILTINS.get(d["job_id"]) if d["category"] == "builtin" else None
            if spec:
                d.update({key: spec[key] for key in ("name", "description", "fix_hint")})
                d["last_summary"] = _result(d["job_id"], d["stats"], d["last_summary"])
            if d["category"] == "external":
                d["description"] = "由其他程序运行。关闭提醒不会停止该程序。"
            d["schedule_label"] = _schedule_label(d)
            d["can_run"] = d["category"] in ("builtin", "plugin")
            d["run_label"] = _RUN_LABELS.get(d["job_id"], "运行一次") if d["can_run"] else ""
            if d["job_id"] in health:
                d["health"] = data = health[d["job_id"]]
                d["last_ok_at"] = data["source_ok_at"]
                d["last_summary"] = data["message"]
                d["can_run"] = source_health.may_sync(d, data)
                d["run_label"] = "验证后同步" if data["status"] == "verification_required" else "立即同步"
                if data["status"] not in ("ok", "expiring"):
                    d["state"] = "degraded"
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
            mode = "immediate" if str(schedule_mode).strip().lower() == "auto" else schedule_mode
            if mode not in ("immediate", "night_only", "manual"):
                raise ValueError("schedule_mode 仅支持 immediate / night_only / manual")
            updates.append("schedule_mode = ?")
            params.append(mode)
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
        """Detect duplicate actors across BOTH rule-pack alias maps AND mutual/recorded aliases_json."""
        amap = self.rules.actor_alias_map()
        with self.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT a.id, a.canonical_name, a.aliases_json, a.avatar_path, "
                "(SELECT COUNT(*) FROM item_actors ia WHERE ia.actor_id = a.id) AS work_cnt "
                "FROM actors a ORDER BY a.id ASC"
            ).fetchall()

        names_by_low: dict[str, str] = {str(r["canonical_name"]).casefold(): str(r["canonical_name"]) for r in rows}
        meta_by_name: dict[str, tuple[int, int, int]] = {
            str(r["canonical_name"]): (
                int(r["work_cnt"] or 0),
                1 if str(r["avatar_path"] or "").strip() else 0,
                -int(r["id"]),
            )
            for r in rows
        }

        parent: dict[str, str] = {str(r["canonical_name"]): str(r["canonical_name"]) for r in rows}

        def find(x: str) -> str:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        # 1. Static rule-pack alias links
        by_rule: dict[str, list[str]] = {}
        for r in rows:
            nm = str(r["canonical_name"])
            target = amap.get(nm.lower(), nm)
            by_rule.setdefault(target, []).append(nm)
        for group in by_rule.values():
            for nm in group[1:]:
                union(group[0], nm)

        # 2. Recorded aliases_json links between existing actor rows
        for r in rows:
            nm = str(r["canonical_name"])
            try:
                als = json.loads(r["aliases_json"] or "[]")
            except Exception:
                als = []
            for a in als:
                other = names_by_low.get(str(a or "").strip().casefold())
                if other and other != nm:
                    union(nm, other)

        clusters: dict[str, list[str]] = {}
        for r in rows:
            nm = str(r["canonical_name"])
            clusters.setdefault(find(nm), []).append(nm)

        out: list[dict[str, Any]] = []
        for group in clusters.values():
            if len(group) <= 1:
                continue
            # Prefer rule-pack target if present in cluster; otherwise pick actor with most works / avatar / earliest id
            rule_targets = [amap.get(n.lower()) for n in group if amap.get(n.lower()) in group]
            if rule_targets:
                target = rule_targets[0]
            else:
                target = max(group, key=lambda n: meta_by_name.get(n, (0, 0, 0)))
            out.append({
                "target": target,
                "duplicates": [n for n in group if n != target],
                "total_variants": len(group),
            })
        return out

    def repair_concatenated_and_alias_actors(self, *, dry_run: bool = False) -> dict[str, Any]:
        """Safely split space-concatenated CJK co-star rows (e.g. GIGA scrape bug) and merge alias-linked duplicates."""
        import re as _re
        from server.db import actor_identity as identity
        from server.domains import actor_merge

        cjk_tok = _re.compile(r"^[\u3040-\u30ff\u3400-\u9fff々ー]{2,10}$")
        split_actions: list[dict[str, Any]] = []
        now = utc_now_iso()

        with actor_merge.AccountCheck(self.db.user_path, assets=self.db.backups_dir.parent) as check, self.db.catalog_db() as cconn:
            cconn.execute("BEGIN IMMEDIATE")
            identity.refresh(cconn)
            all_rows = cconn.execute("SELECT * FROM actors ORDER BY id ASC").fetchall()
            existing_low = {str(r["canonical_name"]).casefold() for r in all_rows}
            alias_low: set[str] = set()
            for r in all_rows:
                try:
                    for a in json.loads(r["aliases_json"] or "[]"):
                        alias_low.add(str(a or "").strip().casefold())
                except Exception:
                    pass
            known_low = existing_low | alias_low

            for r in all_rows:
                raw_name = str(r["canonical_name"] or "").strip()
                if " " not in raw_name and "\u3000" not in raw_name:
                    continue
                parts = [p.strip() for p in _re.split(r"[\s\u3000]+", raw_name) if p.strip()]
                if len(parts) < 2 or len(parts) > 6:
                    continue
                if not all(cjk_tok.match(p) for p in parts):
                    continue
                # Safety guardrail: only auto-split when at least one part already matches a known actor/alias
                # (prevents splitting legitimate 2-part CJK stage names like "蒼井 そら" into unknown fragments)
                if not any(p.casefold() in known_low for p in parts):
                    continue
                if (r["creator_kind"] != "jav_actor" or not r["auto_match_enabled"] or
                        any(r[col] for col in ("birthday", "social_handle", "avatar_path", "platform")) or
                        any(r[col] != "[]" for col in ("aliases_json", "tags_json", "locked_fields_json")) or
                        r["bio_json"] != "{}" or r["external_ids_json"] != "{}" or
                        actor_merge._owned(check, r)):
                    continue
                # Never guess the identity of a component from the popularity of
                # a shared alias. An exact, existing credit may still be split.
                resolved = [identity.resolve(cconn, part) for part in parts]
                if (any(not row or row["id"] == r["id"] or row["creator_kind"] != "jav_actor" or
                        not row["auto_match_enabled"] for row in resolved)
                        or len({row["id"] for row in resolved}) != len(parts)):
                    continue
                if cconn.execute("SELECT 1 FROM item_actors ia JOIN catalog_items i ON i.id=ia.item_id "
                                 "WHERE ia.actor_id=? AND i.locked_fields_json!='[]' LIMIT 1", (r["id"],)).fetchone():
                    continue
                split_actions.append({"actor_id": int(r["id"]), "raw": raw_name, "parts": parts})
                part_ids = [(row["id"], row["canonical_name"]) for row in resolved]

                linked_items = cconn.execute(
                    "SELECT item_id FROM item_actors WHERE actor_id = ?", (int(r["id"]),)
                ).fetchall()
                item_ids = {int(x["item_id"]) for x in linked_items}
                for f in cconn.execute(
                    "SELECT id FROM catalog_items WHERE actors_json LIKE ?", (f'%"{raw_name}"%',)
                ).fetchall():
                    item_ids.add(int(f["id"]))

                resolved_part_names = [nm for _, nm in part_ids]
                for iid in item_ids:
                    for pid, _ in part_ids:
                        cconn.execute("INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?,?)", (iid, pid))
                    frow = cconn.execute(
                        "SELECT canonical_key, number, title, plot, actors_json, tags_json, studio, series "
                        "FROM catalog_items WHERE id = ?",
                        (iid,),
                    ).fetchone()
                    if frow:
                        cur_acts = json.loads(frow["actors_json"] or "[]")
                        new_acts: list[str] = []
                        for a in cur_acts:
                            if a == raw_name:
                                new_acts.extend(resolved_part_names)
                            else:
                                new_acts.append(a)
                        new_acts = list(dict.fromkeys(new_acts))
                        cconn.execute(
                            "UPDATE catalog_items SET actors_json = ?, updated_at = ? WHERE id = ?",
                            (json.dumps(new_acts, ensure_ascii=False), now, iid),
                        )
                        cconn.execute("DELETE FROM catalog_fts WHERE rowid = ?", (iid,))
                        cconn.execute(
                            "INSERT INTO catalog_fts(rowid, canonical_key, number, title, plot, actors_text, tags_text, studio, series) "
                            "VALUES(?,?,?,?,?,?,?,?,?)",
                            (
                                iid, frow["canonical_key"] or "", frow["number"] or "",
                                frow["title"] or "", frow["plot"] or "", " ".join(new_acts),
                                " ".join(json.loads(frow["tags_json"] or "[]")),
                                frow["studio"] or "", frow["series"] or "",
                            ),
                        )
                cconn.execute("DELETE FROM actors WHERE id = ?", (int(r["id"]),))

            # The suggestion list uses transitive clusters. It is not an
            # authorization for unattended merges. Only consider mutual pairs.
            identity.refresh(cconn)
            rows = cconn.execute("SELECT a.id,a.canonical_name,a.aliases_json,COUNT(i.item_id) AS works "
                                 "FROM actors a LEFT JOIN item_actors i ON a.id=i.actor_id GROUP BY a.id "
                                 "ORDER BY works DESC,a.id").fetchall()
            by_name = {row["canonical_name"]: row for row in rows}
            merged_actions: list[dict[str, Any]] = []
            visited = set()
            for row in rows:
                target = row["canonical_name"]
                for dup in identity.words(row["aliases_json"]):
                    other = by_name.get(dup)
                    if (not other or dup == target or {dup, target} & visited
                            or target not in identity.words(other["aliases_json"])):
                        continue
                    visited.update((dup, target))
                    if actor_merge.merge(cconn, check, row["id"], other["id"], "confirmed_pair"):
                        continue
                    identity.refresh(cconn)
                    cconn.execute("DELETE FROM actor_name_changes WHERE actor_id=?", (row["id"],))
                    result = {"source": dup, "target": target}
                    result.update({"dry_run": True} if dry_run else {"updated_films": other["works"]})
                    merged_actions.append(result)
            if dry_run:
                cconn.rollback()

        return {
            "ok": True,
            "dry_run": dry_run,
            "split_count": len(split_actions),
            "split_actions": split_actions,
            "merged_count": len(merged_actions),
            "merged_actions": merged_actions,
        }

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

    def refresh_creator_trends(self, *, visual_limit: int = 24) -> dict[str, Any]:
        visuals = self.creator_visuals
        live_ingested = 0
        purged_invalid = 0
        remaining_targets: list[dict[str, Any]] = []
        live_report: dict[str, Any] = {}
        with visuals.batch_warmup() if visuals else nullcontext([]) as keys:
            # 1. Built-in live public release/seeder trend aggregator (fast parallel RSS + top-8 immediate visuals)
            try:
                from server.domains.creator_trends_live import (
                    fetch_live_creator_trends,
                    purge_invalid_live_trends,
                )
                from server.domains.creators import ingest_creator_trends

                purged_invalid = purge_invalid_live_trends(self.db)
                live = fetch_live_creator_trends(
                    getattr(self, "proxy_router", None),
                    db=self.db,
                    resolve_visuals=bool(visuals and visual_limit > 0),
                    max_visual_lookups=min(8, visual_limit) if visual_limit > 0 else 0,
                )
                from server.ingest.creator_public import remember
                remember(self.db, live.pop("_public_releases", []))
                remaining_targets = list(live.pop("_remaining_view_targets", []) or [])
                live_items = live.get("items") or []
                if live_items:
                    ing = ingest_creator_trends(
                        self.db,
                        live_items,
                        source_name="全网实时热度",
                        source_kind="live_trend",
                        source_plugin="builtin_live_trends",
                        visuals=visuals,
                    )
                    live_ingested = int(ing.get("ingested", len(live_items)))
                    live_report = {
                        "source": "全网实时热度", "ok": bool(ing.get("ok")), "plugin_id": "builtin_live_trends",
                        "feeds_fetched": live.get("feeds_fetched", 0),
                        "releases_scanned": live.get("releases_scanned", 0),
                        "ingested": live_ingested,
                        "purged_invalid": purged_invalid,
                    }
            except Exception:
                live_report = {"source": "公开榜单", "plugin_id": "builtin_live_trends", "ok": False, "ingested": 0,
                               "detail": "本次更新未完成，已保留上次结果，请稍后重试"}
            # 2. Also run any plugin-contributed creator trend providers
            result = self.plugin_manager.run_creator_trend_providers() if self.plugin_manager else {
                "ok": True, "plugins_run": 0, "ingested": 0, "source_reports": [],
            }
            if live_report:
                result = {
                    **result,
                    "ingested": int(result.get("ingested") or 0) + live_ingested,
                    "purged_invalid": purged_invalid,
                    "source_reports": [live_report, *(result.get("source_reports") or [])],
                }
        queued = 0
        if visuals and visual_limit > 0:
            with self.db.user_db() as conn:
                keys.extend(r[0] for r in conn.execute(
                    "SELECT canonical_key FROM creator_discover_entries WHERE dismissed=0 "
                    "ORDER BY CASE WHEN source_kind IN ('live_trend','plugin') THEN 0 ELSE 1 END, "
                    "visuals_updated_at, trend_score DESC, canonical_key"
                ))
            queued = visuals.schedule_warmup(keys, limit=visual_limit)

            # 3. Non-blocking background backfill for remaining live & curated missing visuals
            # Keeps HTTP refresh response snappy (<10s) while real release previews stream in!
            from server.ingest import cn_directory, cn_portraits
            with self.db.user_db() as conn:
                work_previews = cn_directory.get(conn, cn_portraits.ENABLED, False)
            if work_previews and not getattr(self, "_creator_visual_bg_running", False):
                self._creator_visual_bg_running = True
                if hasattr(visuals, "set_resolving"):
                    visuals.set_resolving(True)

                def _bg_resolve() -> None:
                    try:
                        from server.domains.creator_trends_live import (
                            collect_missing_visual_hints,
                            resolve_view_targets_batch,
                        )
                        hints = resolve_view_targets_batch(
                            remaining_targets,
                            proxy_router=getattr(self, "proxy_router", None),
                        )
                        extra = collect_missing_visual_hints(
                            self.db,
                            getattr(self, "proxy_router", None),
                            max_entries=12,
                            visuals=visuals,
                        )
                        for ck, val in extra.items():
                            hints.setdefault(ck, val)
                        if hints:
                            img_map = {ck: (av, prevs) for ck, (av, prevs, _refs) in hints.items()}
                            ref_map = {ck: refs for ck, (_av, _prevs, refs) in hints.items() if refs}
                            visuals.offer_plugin_images(img_map, allow_scene_previews=True, referers=ref_map)
                            visuals.schedule_warmup(list(hints.keys()), limit=len(hints))
                    except Exception as exc:
                        logging.getLogger(__name__).warning("Creator preview refresh failed (%s)", type(exc).__name__)
                    finally:
                        self._creator_visual_bg_running = False
                        if hasattr(visuals, "set_resolving"):
                            visuals.set_resolving(False)

                threading.Thread(target=_bg_resolve, name="creator-visual-bg", daemon=True).start()
            if hasattr(visuals, "schedule_discovery"):
                result["discovery_queued"] = visuals.schedule_discovery()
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

    def _playing(self) -> bool:
        return self.ingest_pipeline is not None and self.ingest_pipeline.playback_active()

    def idle_ai_due(self) -> bool:
        return time.monotonic() >= self._idle_due and not self._idle_lock.locked()

    def trigger_idle_ai_backfill_now(self) -> dict[str, Any]:
        self._idle_due = 0.0
        if self._idle_lock.locked():
            return {"triggered": False, "busy": True, "idle_stats": idle_stats(self.db)}
        threading.Thread(target=self.run_idle_ai_backfill_tick, name="avera-idle-ai-resume", daemon=True).start()
        return {"triggered": True, "busy": False, "idle_stats": idle_stats(self.db)}

    def run_idle_ai_backfill_tick(self, *, stop_event: threading.Event | None = None) -> dict[str, Any]:
        counts = dict.fromkeys(TRACKS, 0)
        if not self._idle_lock.acquire(blocking=False):
            return {"status": "busy", **counts}
        interrupted = ""
        waiting = False
        failed = False
        track_status: dict[str, str] = {}
        track_note: dict[str, str] = {}
        notes = {"fuse_tripped": "额度/熔断保护已暂停", "disabled": "未配置或已暂停",
                 "offpeak_wait": "等待空闲时段", "error": "本轮执行异常",
                 "yielded_playback": "播放中已让出", "stopped": "已停止"}

        def mark(track: str, status: str) -> None:
            track_status[track] = status
            if status in notes:
                track_note[track] = notes[status]

        def stopped() -> bool:
            nonlocal interrupted
            if stop_event is not None and stop_event.is_set():
                interrupted = "stopped"
            elif not interrupted and self._playing():
                interrupted = "yielded_playback"
                self.ingest_pipeline.yield_to_playback()
            return bool(interrupted)

        try:
            for track in TRACKS:
                if stopped():
                    mark(track, interrupted)
                    continue
                try:
                    if track == "vision":
                        counts[track], errors = self.vision.idle_vision_batch(stopped)
                        failed |= bool(errors and not counts[track])
                        mark(track, interrupted or ("ran" if counts[track] else "error" if errors else "idle"))
                        continue
                    if track == "chapters":
                        policy = self.subtitles.get_chapters_policy()
                        gate = llm_gate(self.subtitles.llm, "plot_split", policy)
                    else:
                        policy = self.translator.get_translate_policy()
                        gate = self.translator.idle_gate(policy)
                    if gate != "ready":
                        waiting |= gate == "offpeak_wait"
                        mark(track, gate if gate in ("offpeak_wait", "disabled") else "disabled")
                        continue
                    if track == "chapters":
                        result = self.subtitles.start_chapters_backfill(
                            limit=10, automatic=True, auto_find_subtitles=False, should_stop=stopped,
                        )
                        if result.get("already_running"):
                            mark(track, "idle")
                            continue
                        counts[track] = result["ok_count"]
                        errors = bool(result["errors"])
                        failed |= bool(errors and not counts[track])
                        if result.get("fuse_tripped") or self.subtitles.llm.cfg.paused or self.subtitles.llm._circuit_tripped:
                            interrupted = "fuse_tripped"
                        mark(track, interrupted or ("ran" if counts[track] else "error" if errors else "idle"))
                    else:
                        def stop_translation():
                            return stopped() or self.translator.idle_gate(self.translator.get_translate_policy()) != "ready"

                        result = self.translator.backfill_batch(
                            limit=20, ignore_window=not policy["offpeak_only"], should_stop=stop_translation,
                        )
                        counts[track] = result["translated"] + result["cache_hits"]
                        errors = bool(result.get("failed"))
                        failed |= bool(errors and not counts[track])
                        if result.get("fuse_tripped"):
                            interrupted = "fuse_tripped"
                        elif result.get("stopped_reason") and not interrupted and not errors:
                            interrupted = "paused"
                        mark(track, "disabled" if interrupted == "paused" else
                             interrupted or ("ran" if counts[track] else "error" if errors else "idle"))
                except LLMInputTooLargeError:
                    failed = True
                    mark(track, "error")
                except LLMFuseTrippedError:
                    interrupted = "fuse_tripped"
                    mark(track, interrupted)
                except Exception as exc:
                    failed = True
                    mark(track, "error")
                    logging.getLogger(__name__).warning("Idle %s failed (%s)", track, type(exc).__name__)
            stopped()
            status = interrupted or ("error" if failed else "ran" if any(counts.values())
                                     else "offpeak_wait" if waiting else "idle")
            stats = record_tick(self.db, counts, status, track_status=track_status, track_note=track_note)
            return {"status": status, **counts, "idle_stats": stats}
        finally:
            self._idle_due = time.monotonic() + 900
            self._idle_lock.release()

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
            from server.domains.queue_scope import auto_queue_eligible_keys

            cloud_keys, _cloud_roots = get_cloud_mount_scope(self.db)
            eligible_keys = auto_queue_eligible_keys(self.db)
            cursor = self._get_job_cursor(job_id)
            batch_size = 80
            max_online_attempts = 25
            with self.db.user_db() as uconn:
                cooldown_map = self.subtitles._subtitle_cooldown_map(uconn)
            with self.db.catalog_db() as cconn:
                rows = cconn.execute(
                    "SELECT id, canonical_key, content_type FROM catalog_items WHERE id > ? ORDER BY id ASC LIMIT ?",
                    (cursor, batch_size),
                ).fetchall()
                if not rows and cursor > 0:
                    cursor = 0
                    rows = cconn.execute(
                        "SELECT id, canonical_key, content_type FROM catalog_items ORDER BY id ASC LIMIT ?",
                        (batch_size,),
                    ).fetchall()
            next_cursor = int(rows[-1]["id"]) if rows else 0
            found_n = 0
            extracted_n = 0
            online_matched_n = 0
            online_attempts = 0
            skipped_unowned = 0
            skipped_cooldown = 0
            for r in rows:
                if stop_event is not None and stop_event.is_set():
                    return interrupted
                ck = str(r["canonical_key"])
                if ck not in eligible_keys:
                    skipped_unowned += 1
                    continue
                if catalog_content_type(r["content_type"]) in NATIVE_CN_TYPES:
                    continue
                if ck in cooldown_map:
                    skipped_cooldown += 1
                    continue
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
                        else:
                            reason_code = str((mres or {}).get("reason_code") or "")
                            if not reason_code:
                                reason_txt = str((mres or {}).get("reason") or "")
                                if "综合分" in reason_txt or "未达" in reason_txt or "分线" in reason_txt:
                                    reason_code = "low_score"
                                elif "no_candidate" in reason_txt or "暂无" in reason_txt:
                                    reason_code = "no_candidates"
                            if reason_code in ("no_candidates", "low_score"):
                                with self.db.user_db() as uconn:
                                    self.subtitles._record_miss_cooldown(
                                        uconn, ck,
                                        reason_code=reason_code,
                                        error=str((mres or {}).get("error") or (mres or {}).get("reason") or ""),
                                        best_candidate=(mres or {}).get("best_candidate"),
                                        days=14,
                                    )
                    except Exception:
                        pass
            if stop_event is not None and stop_event.is_set():
                return interrupted
            affected = extracted_n + online_matched_n
            stats = {
                "checked": len(rows),
                "with_subtitles": found_n,
                "extracted_soft_sub": extracted_n,
                "online_matched": online_matched_n,
                "skipped_cloud_libraries": len(cloud_keys),
                "skipped_cooldown": skipped_cooldown,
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
            # Bounded JAV/GIGA actor deduplication & profile enrichment sweep
            je = getattr(self, "jav_actor_enrichment", None)
            if je is not None and hasattr(je, "run_background_maintenance"):
                try:
                    je_res = je.run_background_maintenance(limit=6)
                    enriched_n += int(je_res.get("enriched") or 0)
                except Exception:
                    pass
            # Real LLM metadata backfill when background auto-backfill policy is enabled & LLM ready
            tpol = self.translator.get_translate_policy()
            cands = self.translator.scan_candidates(limit=20)
            if cands and self.translator.idle_gate(tpol) == "ready" and not self._playing():
                try:
                    bres = self.translator.backfill_batch(
                        limit=min(20, len(cands)),
                        ignore_window=not bool(tpol.get("offpeak_only", False)),
                        should_stop=lambda: self._playing() or bool(stop_event and stop_event.is_set())
                        or self.translator.idle_gate(self.translator.get_translate_policy()) != "ready",
                    )
                    translated_n = int(bres.get("translated") or 0) + int(bres.get("cache_hits") or 0)
                    if bres.get("details"):
                        details.extend(bres["details"][:8])
                except Exception:
                    pass
            affected = enriched_n + translated_n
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
                scraper_obj = getattr(self, "scraper", None)
                if (not p or is_temp_crop) and r["can_scrape"] and scraper_obj is not None and scraper_attempts < max_scraper_attempts:
                    scraper_attempts += 1
                    try:
                        sres = scraper_obj.scrape_number(ck, use_cache=True, persist=False)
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
                    # Step C: Smart multi-frame local fallback cover for coverless local non-cloud works (e.g. cn_selfie / comic_3d)
                    mexp = getattr(self, "media_exp", None)
                    tc_ok = False
                    if mexp is not None and not p and not fanart:
                        try:
                            tc_path = mexp.ensure_temp_cover(ck)
                            if tc_path is not None and tc_path.is_file():
                                tc_ok = True
                                polished_n += 1
                                local_ok += 1
                                details.append({"canonical_key": ck, "action": "temp_frame_cover", "poster_path": tc_path.name})
                        except Exception:
                            pass
                    if not tc_ok:
                        needs_polish += 1
                        details.append({"canonical_key": ck, "status": "missing_local_crop"})
            affected = polished_n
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
            stats = {"candidate_groups": len(cands)}
            details = cands[:10]

        elif job_id == "quality_scan":
            scan = self.quality.scan_redundant_versions()
            affected = int(scan["duplicate_groups"])
            stats = {"duplicate_groups": scan["duplicate_groups"], "reclaimable_gb": scan["reclaimable_gb"]}
            details = [{"canonical_key": g["canonical_key"], "reclaimable_bytes": g["reclaimable_bytes"]} for g in scan["groups"][:10]]

        elif job_id == "ai_warmup":
            tick = self.run_idle_ai_backfill_tick(stop_event=stop_event)
            if tick["status"] == "stopped":
                return interrupted
            if tick["status"] in ("busy", "yielded_playback") or self._playing():
                return {"ok": True, "job_id": job_id, "summary": "后台任务已让行", "stats": tick}
            w_pal = self.palettes.warm_missing(limit=40)
            affected = int(w_pal["warmed"]) + tick["vision"] + tick["chapters"] + tick["translate"]
            tagged_n = 0
            try:
                from server.ai.gallery import tagger as gallery_tagger

                tag_res = gallery_tagger.tag_existing_stills(
                    db=self.db, vision=self.vision, assets_dir=self.vision.assets_dir,
                    limit=2400, stop_event=stop_event,
                )
                tagged_n = int(tag_res.get("tagged") or 0) if tag_res.get("ok") else 0
            except Exception:
                tagged_n = 0
            affected += tagged_n
            stats = {
                "palettes_warmed": w_pal["warmed"],
                "stills_indexed": tick["vision"],
                "stills_tagged": tagged_n,
                "chapters_analyzed": tick["chapters"],
                "chapters_warm_mode": self.subtitles.get_chapters_policy()["warm_mode"],
                "translated": tick["translate"],
                "idle_status": tick["status"],
            }

        elif job_id == "file_organizer":
            if not self.organizer:
                summary = "文件整理暂时不可用"
            else:
                enabled_libs = [p for p in self.organizer.list_policies() if p["enabled"] and p["eligible"]]
                if not enabled_libs:
                    summary = "还没有可整理的片库"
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
                    stats = {"enabled_libraries": len(enabled_libs), "ready_files": ready_total, "conflicts": conflicts_total}

        elif job_id == "creator_trends_refresh":
            stats = self.refresh_creator_trends()
            affected = stats["ingested"]
            details = stats["source_reports"]
            summary = _result(job_id, stats)
            if not stats["ok"]:
                failed = [r["plugin_id"] for r in details if not r["ok"]]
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
                pres = (self.plugin_manager.run_schedule(job_id, stop_event=stop_event) if stop_event is not None
                        else self.plugin_manager.run_schedule(job_id))
                if pres.get("busy") or pres.get("interrupted"):
                    return {"ok": False, "job_id": job_id, "interrupted": bool(pres.get("interrupted")),
                            "summary": "本次同步已在处理中。" if pres.get("busy") else interrupted["summary"]}
                if pres.get("ok") is False or pres.get("status") in ("failed", "error"):
                    return self._plugin_failed(job_id, started)
                affected = int(pres.get("affected") or pres.get("inserted_new") or 0)
                summary = str(pres.get("summary") or f"已处理 {affected} 项")
                stats = {k: v for k, v in pres.items() if k not in ("summary", "details")}
                if isinstance(pres.get("details"), list):
                    details = pres["details"][:20]
            except Exception:
                return self._plugin_failed(job_id, started)

        else:
            raise FileNotFoundError(f"不支持立即运行未知任务：{job_id}")

        summary = _result(job_id, stats, summary)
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
            ex = uconn.execute(
                "SELECT category, consecutive_failures FROM caretaker_jobs WHERE job_id = ?", (jid,)
            ).fetchone()
            if ex and str(ex["category"] or "") != "external":
                raise ValueError(f"任务 {jid} 为内置或插件任务，不能被外部心跳覆盖")
            fails = 0 if ok_like else (int(ex["consecutive_failures"]) + 1 if ex else 1)
            if fails >= 3 and not ok_like:
                state = "stalled"
            uconn.execute(
                "INSERT INTO caretaker_jobs("
                "job_id, name, category, description, enabled, schedule_mode, sla_minutes, "
                "state, consecutive_failures, last_run_at, last_ok_at, last_summary, last_error, fix_hint, updated_at"
                ") VALUES(?, ?, 'external', '由其他程序运行，管家只接收结果。', 1, 'immediate', ?, ?, ?, ?, ?, ?, ?, ?, ?) "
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
                    impact_scope="上次之后的变化可能还没显示。",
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
                    title = f"「{j['name']}」未按时返回结果"
                    reason = f"已 {int(age_min)} 分钟没收到成功通知，通常每 {sla} 分钟一次。"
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
                    impact_scope="上次之后的变化可能还没显示。",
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
        self, *, now: dt.datetime | None = None, stop_event: threading.Event | None = None, skip_radar: bool = False,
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
        if in_night_window and not skip_radar and self.search_curate is not None:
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

    def get_digest(self, *, user_id=None) -> dict[str, Any]:
        """Calm Caretaker Digest Card + detail runs + open incidents (DESIGN_CARETAKER_ECOSYSTEM.md §1.3)."""
        from server.ingest import source_health
        jobs = self.list_jobs(user_id=user_id)
        with self.db.user_db() as uconn:
            hidden = source_health.restricted(uconn, self.plugin_manager, user_id)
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
        runs = [r for r in runs if r["job_id"] not in hidden]
        incidents = [i for i in incidents if i["job_id"] not in hidden]
        by_key = {job["job_id"]: job for job in jobs}
        for inc in incidents:
            inc["actionable_fixes"] = json.loads(inc.pop("actionable_fixes", "[]") or "[]")
            inc["diagnostics"] = json.loads(inc.pop("diagnostics_json", "{}") or "{}")

            job = by_key.get(inc["job_id"])
            inc["can_run"] = bool(job and job["can_run"])
            inc["reason"] = sanitize_diagnostics(inc["reason_human"] or "")
            inc["impact"] = sanitize_diagnostics(inc["impact_scope"] or "")
            hint = next((x.get("label") for x in inc["actionable_fixes"] if x.get("action") == "fix_hint"), "")
            inc["fix_hint"] = sanitize_diagnostics(hint or "")
            if job and job["category"] == "builtin":
                inc["fix_hint"] = job["fix_hint"]
                if inc["severity"] == "stalled":
                    inc["title"] = f"{job['name']}未按时完成"
            if job and inc["severity"] == "stalled" and "已超时未报心跳" in inc["title"]:
                inc["title"] = f"{job['name']}未按时返回结果"
                inc["reason"] = "已过预计时间，尚未收到结果。"
            if not inc["can_run"]:
                if not job:
                    inc["fix_hint"] = "请检查对应的插件是否已启用。"
                elif not inc["fix_hint"] or any(word in inc["fix_hint"] for word in ("MCP", "网络出口", "手动触发")):
                    inc["fix_hint"] = "请在运行该任务的设备上检查。"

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
        metrics_ready = False
        if self.ingest_pipeline is not None:
            try:
                flywheel_today = {**self.ingest_pipeline.today_metrics(), "open_triage_count": open_triage}
                metrics_ready = True
                flywheel_queue = self.ingest_pipeline.get_status().get("queue") or flywheel_queue
            except Exception:
                pass

        headline = "今日统计暂不可用"
        if metrics_ready:
            today = _changes(flywheel_today, (
                ("new_ingested", "加入处理队列", "项"), ("auto_scraped", "补全资料", "部"),
                ("auto_subtitled", "找到字幕", "部"), ("auto_chapters", "生成章节", "部"),
                ("auto_translated", "翻译资料", "项"), ("auto_organized", "整理文件", "项"),
            ), "")
            headline = f"今天 · {today}" if today else "今天暂无新增处理记录"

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
