"""Storage housekeeping: LRU thumbnail cleanup, log truncation, and SQLite WAL checkpointing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso
from server.media.thumbs import ThumbnailPipeline


class HousekeepingService:
    def __init__(
        self,
        db: DatabaseManager,
        thumbs: ThumbnailPipeline,
        logs_dir: Path,
        max_log_bytes: int = 10 * 1024 * 1024,
        play_cache: Any | None = None,
    ) -> None:
        self.db = db
        self.thumbs = thumbs
        self.logs_dir = Path(logs_dir)
        self.max_log_bytes = max_log_bytes
        self.play_cache = play_cache

    def truncate_logs(self) -> int:
        truncated = 0
        if not self.logs_dir.is_dir():
            return 0
        for p in self.logs_dir.glob("*.log"):
            try:
                sz = p.stat().st_size
                if sz > self.max_log_bytes:
                    keep = self.max_log_bytes // 2
                    with p.open("rb") as fh:
                        fh.seek(max(0, sz - keep))
                        tail = fh.read(keep)
                    p.write_bytes(tail)
                    truncated += 1
            except OSError:
                continue
        return truncated

    def purge_expired_caches(self) -> dict[str, int]:
        now = utc_now_iso()
        expired_scrape = 0
        try:
            with self.db.catalog_db() as cconn:
                cur = cconn.execute(
                    "DELETE FROM scrape_raw_cache WHERE expires_at != '' AND expires_at < ?",
                    (now,),
                )
                expired_scrape = int(cur.rowcount or 0)
        except Exception:
            pass
        return {"expired_scrape_cache": expired_scrape}

    def run_all(self) -> dict[str, Any]:
        stale_versions_purged = self.thumbs.purge_stale_versions()
        thumb_res = self.thumbs.enforce_lru_quota()
        play_res = self.play_cache.prune() if self.play_cache is not None else {"evicted": 0, "total_bytes": 0}
        logs_trimmed = self.truncate_logs()
        cache_purged = self.purge_expired_caches()
        wal_res = self.db.checkpoint_all()
        return {
            "ok": True,
            "thumbs": {**thumb_res, "stale_versions_purged": stale_versions_purged},
            "play_cache": play_res,
            "logs_trimmed": logs_trimmed,
            "cache_purged": cache_purged,
            "wal_checkpoint": wal_res,
        }
