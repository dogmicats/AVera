"""Per-source exponential-backoff circuit breaker (DESIGN_DATA_SCRAPER.md §3.1)."""

from __future__ import annotations

import threading
import time
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso

BACKOFF_STEPS_SEC = (30, 120, 300, 900)
SILENT_MISS_THRESHOLD = 5
SUSPECT_CHANGED_MARKER = "可能换了网址或页面改版"


class SourceCircuitBreaker:
    """Prevents a 403/CF-blocked or silently broken source from stalling library ingestion."""

    def __init__(
        self,
        db: DatabaseManager,
        trip_threshold: int = 2,
        silent_miss_threshold: int = SILENT_MISS_THRESHOLD,
    ) -> None:
        self.db = db
        self.trip_threshold = max(1, trip_threshold)
        self.silent_miss_threshold = max(2, silent_miss_threshold)
        self._silent_lock = threading.Lock()
        self._silent_miss_streak: dict[str, int] = {}
        self._suspect_changed: set[str] = set()

    def is_available(self, source_id: str, now_ts: float | None = None) -> bool:
        now = now_ts if now_ts is not None else time.time()
        with self.db.catalog_db() as conn:
            row = conn.execute(
                "SELECT state, cooldown_until FROM scraper_source_health WHERE source_id = ?",
                (source_id,),
            ).fetchone()
        if not row:
            return True
        if row["state"] == "tripped" and float(row["cooldown_until"] or 0) > now:
            return False
        return True

    def record_success(self, source_id: str) -> None:
        with self._silent_lock:
            self._silent_miss_streak.pop(source_id, None)
            self._suspect_changed.discard(source_id)
        now_iso = utc_now_iso()
        with self.db.catalog_db() as conn:
            conn.execute(
                "INSERT INTO scraper_source_health(source_id, state, consecutive_failures, last_error, cooldown_until, last_ok_at, updated_at) "
                "VALUES(?, 'healthy', 0, '', 0, ?, ?) "
                "ON CONFLICT(source_id) DO UPDATE SET state='healthy', consecutive_failures=0, "
                "last_error='', cooldown_until=0, last_ok_at=excluded.last_ok_at, updated_at=excluded.updated_at",
                (source_id, now_iso, now_iso),
            )

    def record_silent_miss(self, source_id: str) -> dict[str, Any]:
        """Track consecutive empty parses on works confirmed to exist by peer sources."""
        with self._silent_lock:
            streak = self._silent_miss_streak.get(source_id, 0) + 1
            self._silent_miss_streak[source_id] = streak
            tripped = streak >= self.silent_miss_threshold
            if tripped:
                self._suspect_changed.add(source_id)
        if tripped:
            res = self.record_failure(
                source_id,
                f"连续 {streak} 次未查到其他来源已收录的影片，{SUSPECT_CHANGED_MARKER}",
                immediate_trip=True,
            )
            res["suspect_changed"] = True
            res["silent_miss_streak"] = streak
            return res
        return {
            "source_id": source_id,
            "state": "healthy",
            "suspect_changed": False,
            "silent_miss_streak": streak,
        }

    def is_suspect_changed(self, source_id: str) -> bool:
        with self._silent_lock:
            if source_id in self._suspect_changed:
                return True
        with self.db.catalog_db() as conn:
            row = conn.execute(
                "SELECT state, last_error FROM scraper_source_health WHERE source_id = ?",
                (source_id,),
            ).fetchone()
        return bool(
            row
            and row["state"] != "healthy"
            and SUSPECT_CHANGED_MARKER in str(row["last_error"] or "")
        )

    def record_failure(self, source_id: str, error: str, *, immediate_trip: bool = False) -> dict[str, Any]:
        now_ts = time.time()
        now_iso = utc_now_iso()
        with self.db.catalog_db() as conn:
            row = conn.execute(
                "SELECT consecutive_failures FROM scraper_source_health WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            fails = (int(row["consecutive_failures"]) if row else 0) + 1
            should_trip = immediate_trip or fails >= self.trip_threshold
            idx = min(len(BACKOFF_STEPS_SEC) - 1, max(0, fails - 1))
            cooldown_sec = BACKOFF_STEPS_SEC[idx] if should_trip else 0
            cooldown_until = now_ts + cooldown_sec if should_trip else 0.0
            state = "tripped" if should_trip else "degraded"
            conn.execute(
                "INSERT INTO scraper_source_health(source_id, state, consecutive_failures, last_error, cooldown_until, last_ok_at, updated_at) "
                "VALUES(?,?,?,?,?,'',?) "
                "ON CONFLICT(source_id) DO UPDATE SET state=excluded.state, "
                "consecutive_failures=excluded.consecutive_failures, last_error=excluded.last_error, "
                "cooldown_until=excluded.cooldown_until, updated_at=excluded.updated_at",
                (source_id, state, fails, error[:300], cooldown_until, now_iso),
            )
        return {
            "source_id": source_id,
            "state": state,
            "consecutive_failures": fails,
            "cooldown_sec": cooldown_sec,
            "last_error": error[:300],
        }

    def reset(self, source_id: str) -> None:
        with self._silent_lock:
            self._silent_miss_streak.pop(source_id, None)
            self._suspect_changed.discard(source_id)
        with self.db.catalog_db() as conn:
            conn.execute(
                "UPDATE scraper_source_health SET state='healthy', consecutive_failures=0, "
                "cooldown_until=0, last_error='', updated_at=? WHERE source_id = ?",
                (utc_now_iso(), source_id),
            )

    def snapshot_all(self) -> list[dict[str, Any]]:
        now_ts = time.time()
        with self.db.catalog_db() as conn:
            rows = conn.execute("SELECT * FROM scraper_source_health ORDER BY source_id ASC").fetchall()
        with self._silent_lock:
            suspect_mem = set(self._suspect_changed)
            streaks = dict(self._silent_miss_streak)
        out = []
        for r in rows:
            d = dict(r)
            sid = str(d.get("source_id") or "")
            cd = float(d.get("cooldown_until") or 0)
            d["cooldown_remaining_sec"] = max(0, int(cd - now_ts)) if cd > now_ts else 0
            d["silent_miss_streak"] = int(streaks.get(sid, 0))
            d["suspect_changed"] = bool(
                sid in suspect_mem
                or (d.get("state") != "healthy" and SUSPECT_CHANGED_MARKER in str(d.get("last_error") or ""))
            )
            out.append(d)
        return out
