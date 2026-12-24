"""Shared policy and small, non-identifying idle backfill counters."""
from __future__ import annotations

import datetime as dt
import json
from typing import Any

from server.ai.llm_core import LLMCore, in_time_window
from server.db.connection import DatabaseManager, utc_now_iso

STATS_KEY = "idle_ai_backfill_stats_v1"
TRACKS = ("vision", "chapters", "translate")


def llm_gate(llm: LLMCore, task: str, policy: dict, *, free: bool = False) -> str:
    if policy["warm_mode"] != "backfill" or not llm or llm.cfg.paused or llm._circuit_tripped:
        return "disabled"
    if not llm.is_configured(task) and not free:
        return "disabled"
    if policy["offpeak_only"] and not in_time_window(llm.cfg):
        return "offpeak_wait"
    return "ready"


def idle_stats(db: DatabaseManager) -> dict[str, Any]:
    with db.user_db() as conn:
        row = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (STATS_KEY,)).fetchone()
    try:
        saved = json.loads(row[0]) if row else {}
    except (ValueError, TypeError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    today = dt.date.today().isoformat()
    stats = {"today_date": today, "last_status": saved.get("last_status", "idle"),
             "last_tick_at": saved.get("last_tick_at", "")}
    for track in TRACKS:
        count = saved.get(f"today_{track}", 0)
        stats[f"today_{track}"] = count if saved.get("today_date") == today and isinstance(count, int) else 0
        stats[f"last_{track}_at"] = saved.get(f"last_{track}_at", "")
    for field in ("track_status", "track_note"):
        value = saved.get(field)
        stats[field] = {k: v for k, v in value.items() if k in TRACKS and isinstance(v, str)} if isinstance(value, dict) else {}
    if stats["track_status"].get("vision") == "fuse_tripped":
        stats["track_status"].pop("vision")
    if not saved.get("track_status") and stats["last_status"] == "fuse_tripped":
        stats["track_status"]["vision"] = "idle"
    return stats


def clear_track_alert(db: DatabaseManager, tracks: tuple[str, ...] = ("chapters", "translate")) -> dict[str, Any]:
    stats = idle_stats(db)
    for track in tracks:
        if stats["track_status"].get(track) in ("fuse_tripped", "disabled", "error"):
            stats["track_status"][track] = "idle"
        stats["track_note"].pop(track, None)
    if stats["last_status"] in ("fuse_tripped", "error") and not any(
        status in ("fuse_tripped", "error") for status in stats["track_status"].values()
    ):
        stats["last_status"] = "idle"
    with db.user_db() as conn:
        conn.execute(
            "INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
            (STATS_KEY, json.dumps(stats), utc_now_iso()),
        )
    return stats


_TRACK_STATUSES = {"ran", "idle", "offpeak_wait", "disabled", "fuse_tripped", "error", "yielded_playback", "stopped"}
_TRACK_NOTES = {"额度/熔断保护已暂停", "未配置或已暂停", "本轮执行异常", "等待空闲时段", "播放中已让出", "已停止"}


def record_tick(db: DatabaseManager, counts: dict[str, int], status: str, *,
                track_status: dict[str, str] | None = None,
                track_note: dict[str, str] | None = None) -> dict[str, Any]:
    now = utc_now_iso()
    stats = idle_stats(db)
    stats.update(last_tick_at=now, last_status=status)
    if track_status is not None:
        stats["track_status"] = {k: v for k, v in track_status.items() if k in TRACKS and v in _TRACK_STATUSES}
    if track_note is not None:
        stats["track_note"] = {k: v for k, v in track_note.items() if k in TRACKS and v in _TRACK_NOTES}
    for track, count in counts.items():
        if count:
            stats[f"today_{track}"] += count
            stats[f"last_{track}_at"] = now
    with db.user_db() as conn:
        conn.execute(
            "INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
            (STATS_KEY, json.dumps(stats), now),
        )
    return stats
