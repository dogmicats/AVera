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
    return stats


def record_tick(db: DatabaseManager, counts: dict[str, int], status: str) -> dict[str, Any]:
    now = utc_now_iso()
    stats = idle_stats(db)
    stats.update(last_tick_at=now, last_status=status)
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
