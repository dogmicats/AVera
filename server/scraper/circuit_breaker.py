"""Per-source exponential-backoff circuit breaker (DESIGN_DATA_SCRAPER.md §3.1)."""

from __future__ import annotations

import time
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso

BACKOFF_STEPS_SEC = (60, 300, 900, 3600)


class SourceCircuitBreaker:
    """Prevents a 403/CF-blocked source from stalling library ingestion."""

    def __init__(self, db: DatabaseManager, trip_threshold: int = 2) -> None:
        self.db = db
        self.trip_threshold = max(1, trip_threshold)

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
        now_iso = utc_now_iso()
        with self.db.catalog_db() as conn:
            conn.execute(
                "INSERT INTO scraper_source_health(source_id, state, consecutive_failures, last_error, cooldown_until, last_ok_at, updated_at) "
                "VALUES(?, 'healthy', 0, '', 0, ?, ?) "
                "ON CONFLICT(source_id) DO UPDATE SET state='healthy', consecutive_failures=0, "
                "last_error='', cooldown_until=0, last_ok_at=excluded.last_ok_at, updated_at=excluded.updated_at",
                (source_id, now_iso, now_iso),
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
        out = []
        for r in rows:
            d = dict(r)
            cd = float(d.get("cooldown_until") or 0)
            d["cooldown_remaining_sec"] = max(0, int(cd - now_ts)) if cd > now_ts else 0
            out.append(d)
        return out
