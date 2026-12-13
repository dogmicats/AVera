"""Administrator task history. Background queues remain owned by their services."""
from __future__ import annotations

import heapq
import json
from datetime import datetime
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso
from server.db.schema import TASK_LOG_SCHEMA
from server.scraper.engine import sanitize_diagnostics


def _decode(raw: str, default: Any) -> Any:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def _duration(start: str, end: str) -> int:
    try:
        return max(0, round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() * 1000))
    except (TypeError, ValueError):
        return 0


def _step(name: str, status: str, detail: Any) -> dict[str, str]:
    if status not in ("ok", "warn", "error", "info"):
        status = "info"
    return {"step": str(name), "status": status, "detail": str(detail)}


_FIELDS = {
    "canonical_key": "番号", "provider": "来源", "action": "操作", "status": "状态", "ok": "成功",
    "error": "异常", "reason": "原因", "subtitle_id": "字幕编号", "has_nfo": "本地资料",
    "is_non_standard": "非标准文件", "scraped": "已刮削", "triage_routed": "转入收件箱",
    "scrape_error": "刮削异常", "pool_fulfilled": "满足订阅", "upgrade_candidate": "可升级",
    "organized": "已整理", "skipped": "跳过", "matched": "匹配成功", "count": "数量",
    "frame_poster_ok": "截帧封面", "palette_ok": "色卡", "banner_ok": "横幅",
    "local_subtitles": "本地字幕", "embedded_sub_extracted": "提取内嵌字幕", "cloud_guarded": "云端保护",
    "translated_fields": "翻译字段", "chapters_status": "章节分析", "story_prewarmed": "故事预热",
}
_VALUES = {
    "policy_off": "策略已关闭", "non_standard": "非标准文件", "subtitle_already_present": "已有字幕",
    "no_candidate": "没有候选字幕", "skipped": "已跳过", "llm_unconfigured": "未配置模型",
    "insufficient_cues": "字幕不足", "already_ok": "已有结果", "extracted_soft_sub": "提取内嵌字幕",
    "online_matched": "在线匹配", "scraped_enrich": "补全资料", "official_poster_backfilled": "补齐官方封面",
    "chapters_analyzed": "分析章节",
}


def _detail(value: Any) -> str:
    if isinstance(value, dict):
        parts = []
        for key, val in sanitize_diagnostics(value).items():
            if isinstance(val, bool):
                val = "是" if val else "否"
            elif isinstance(val, list):
                val = "、".join(map(str, val)) or "无"
            elif isinstance(val, str):
                val = _VALUES.get(val, val)
            parts.append(f"{_FIELDS.get(key, key)}：{val}")
        return " · ".join(parts)
    return str(value)


_STAGES = {"stage1": "识别入库", "stage2": "画面预热", "stage3": "字幕匹配", "stage4": "AI 分析"}
_STATES = {"pending": "等待处理", "queued": "排队中", "running": "处理中", "deferred_night": "等待夜间运行",
           "cancelled": "已取消", "failed": "失败", "done": "完成", "partial": "部分完成", "ok": "成功"}


def _background_entry(table: str, row: Any) -> dict[str, Any]:
    steps = []
    if table == "caretaker_runs":
        category, action, target = "caretaker", row["job_id"], row["job_id"]
        state, start = row["status"], row["started_at"]
        summary = row["summary"] or _STATES.get(state, state)
        for i, value in enumerate(_decode(row["details_json"], []), 1):
            data = value if isinstance(value, dict) else {}
            status = "error" if data.get("error") or data.get("ok") is False else data.get("status", "info")
            steps.append(_step(data.get("step") or data.get("canonical_key") or f"记录 {i}", status, _detail(value)))
    elif table == "subtitle_auto_tasks":
        category, action, target = "subtitle", "auto_subtitle", row["scope"] or f"字幕任务 #{row['id']}"
        state, start = row["state"], row["created_at"]
        summary = f"{_STATES.get(state, state)} · 已处理 {row['done']}/{row['total']}，匹配 {row['ok_count']} 部"
        for value in _decode(row["results_json"], []):
            data = value if isinstance(value, dict) else {}
            steps.append(_step(data.get("canonical_key") or "字幕", "ok" if data.get("ok") else "error", _detail(value)))
        if row["note"] or row["error"]:
            steps.append(_step("任务说明", "error" if row["error"] else "info", row["error"] or row["note"]))
        if state == "done" and row["done"] > row["ok_count"]:
            state = "partial" if row["ok_count"] else "failed"
    else:
        category, action, target = "ingest", "auto_ingest", row["canonical_key"]
        state, start = row["state"], row["created_at"]
        summary = row["last_error"] or f"自动入库 · {_STATES.get(state, state)}"
        if row["file_path"]:
            steps.append(_step("文件", "info", row["file_path"]))
        for key, value in sorted(_decode(row["stage_results_json"], {}).items()):
            data = value if isinstance(value, dict) else {}
            status = "info" if data.get("skipped") else "ok"
            if data.get("triage_routed"):
                summary = "已转入收件箱 · " + (data.get("scrape_error") or "请核对番号")
                status = "warn"
            elif data.get("matched") is False or any(v for k, v in data.items() if k.endswith("error")):
                status = "warn"
            if status == "warn" and state == "done":
                state = "partial"
            steps.append(_step(_STAGES.get(key, key), status, _detail(value)))
        if row["last_error"]:
            steps.append(_step("入库异常", "error", row["last_error"]))

    status = "error" if state in ("failed", "error") else "ok" if state in ("ok", "done") else "warn"
    return {
        "category": category, "action": action, "target": target, "status": status, "summary": summary,
        "steps": steps or [_step("执行结果", status, summary)], "created_at": start,
        "duration_ms": _duration(start, row["finished_at"]), "item_id": 0,
    }


class TaskLogService:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self._ensure_table()

    def _ensure_table(self) -> None:
        with self.db.catalog_db() as conn:
            conn.executescript(TASK_LOG_SCHEMA)

    def record(self, category: str, action: str, target: str, status: str, summary: str, *,
               steps: list[dict[str, str]] | None = None, item_id: int = 0, duration_ms: int = 0) -> int:
        with self.db.catalog_db() as conn:
            cur = conn.execute(
                "INSERT INTO task_logs(category,action,target,status,summary,steps_json,item_id,duration_ms,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (category, action, sanitize_diagnostics(target), status, sanitize_diagnostics(summary),
                 json.dumps(sanitize_diagnostics(steps or []), ensure_ascii=False), item_id, duration_ms, utc_now_iso()),
            )
            conn.execute("DELETE FROM task_logs WHERE id IN "
                         "(SELECT id FROM task_logs ORDER BY created_at DESC, id DESC LIMIT -1 OFFSET 1000)")
            return int(cur.lastrowid)

    def list_logs(self, *, category: str = "all", status: str = "all", q: str = "", limit: int = 80) -> dict[str, Any]:
        needle = q.strip().casefold()
        items = []
        with self.db.catalog_db() as catalog, self.db.user_db() as user:
            # Merge ordered cursors lazily so a rare filter still finds older matches.
            streams = [catalog.execute(
                "SELECT 'task_logs' AS source_table, * FROM task_logs WHERE (?='all' OR category=?) "
                "ORDER BY created_at DESC, id DESC", (category, category),
            )]
            for kind, table, created in (
                ("ingest", "ingest_pipeline_jobs", "created_at"),
                ("caretaker", "caretaker_runs", "started_at"),
                ("subtitle", "subtitle_auto_tasks", "created_at"),
            ):
                if category not in ("all", kind) or not user.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,),
                ).fetchone():
                    continue
                extra = "rowid AS id," if kind == "ingest" else "started_at AS created_at," if kind == "caretaker" else ""
                streams.append(user.execute(
                    f"SELECT '{table}' AS source_table, {extra} * FROM {table} ORDER BY {created} DESC, rowid DESC"
                ))
            for row in heapq.merge(*streams, key=lambda r: (r["created_at"], r["id"]), reverse=True):
                table = row["source_table"]
                if table == "task_logs":
                    entry = dict(row)
                    entry["steps"] = _decode(entry.pop("steps_json"), [])
                else:
                    entry = sanitize_diagnostics(_background_entry(table, row))
                if status != "all" and entry["status"] != status:
                    continue
                if needle and not (
                    any(needle in entry[key].casefold() for key in ("target", "summary", "action"))
                    or any(needle in s["detail"].casefold() for s in entry["steps"])
                ):
                    continue
                entry.update(uid=f"{table}:{row['id']}", id=row["id"], source_table=table)
                items.append(entry)
                if len(items) >= max(1, min(limit, 1000)):
                    break

            jobs = {it["target"]: it for it in items if it["source_table"] == "ingest_pipeline_jobs"}
            if jobs:
                for row in catalog.execute(
                    f"SELECT canonical_key,id FROM catalog_items WHERE canonical_key IN ({','.join('?' for _ in jobs)})",
                    tuple(jobs),
                ):
                    jobs[row["canonical_key"]]["item_id"] = row["id"]
        counts = {"all": len(items), **{s: sum(it["status"] == s for it in items) for s in ("ok", "error")}}
        return {"ok": True, "items": items, "total": len(items), "counts": counts}

    def clear_logs(self) -> dict[str, Any]:
        with self.db.catalog_db() as conn:
            return {"ok": True, "cleared": conn.execute("DELETE FROM task_logs").rowcount}
