"""Storage housekeeping: LRU thumbnail cleanup, log truncation, and SQLite WAL checkpointing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from server.db.connection import DatabaseManager
from server.media.thumbs import ThumbnailPipeline


class HousekeepingService:
    def __init__(
        self,
        db: DatabaseManager,
        thumbs: ThumbnailPipeline,
        logs_dir: Path,
        max_log_bytes: int = 10 * 1024 * 1024,
    ) -> None:
        self.db = db
        self.thumbs = thumbs
        self.logs_dir = Path(logs_dir)
        self.max_log_bytes = max_log_bytes

    def truncate_logs(self) -> int:
        truncated = 0
        if not self.logs_dir.is_dir():
            return 0
        for p in self.logs_dir.glob("*.log"):
            try:
                sz = p.stat().st_size
                if sz > self.max_log_bytes:
                    tail = p.read_bytes()[-(self.max_log_bytes // 2):]
                    p.write_bytes(tail)
                    truncated += 1
            except OSError:
                continue
        return truncated

    def run_all(self) -> dict[str, Any]:
        stale_versions_purged = self.thumbs.purge_stale_versions()
        thumb_res = self.thumbs.enforce_lru_quota()
        logs_trimmed = self.truncate_logs()
        wal_res = self.db.checkpoint_all()
        return {
            "ok": True,
            "thumbs": {**thumb_res, "stale_versions_purged": stale_versions_purged},
            "logs_trimmed": logs_trimmed,
            "wal_checkpoint": wal_res,
        }
