"""Admission accounting for managed servers only. No media or remote probes."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import closing
from functools import wraps

from .supervisor import _KINDS


def counts():
    return dict.fromkeys(_KINDS, 0)


def in_flight(root):
    result = counts()
    with closing(sqlite3.connect((root / "db/user.db").as_uri() + "?mode=ro", uri=True, timeout=1)) as c:
        c.execute("PRAGMA query_only=1")
        c.execute("BEGIN")
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        def count(source):
            return c.execute("SELECT COUNT(*) FROM " + source).fetchone()[0]
        result["transfer"] = count("local_copy_jobs WHERE state IN ('planned','queued','copying','checking','indexing')")
        result["transfer"] += count("download_tasks WHERE state IN ('sending','submitted','running') AND migration_hold=0")
        result["receipt"] = count("download_tasks WHERE state='needs_review' AND migration_hold=0")
        result["receipt"] += count("pool_deliveries WHERE state='sending'")
        result["receipt"] += count("""local_copy_jobs WHERE state NOT IN ('ready','cancelled')
                                  AND json_extract(manifest_json,'$.mounted_request')=1""")
        result["generation"] = count("reading_jobs WHERE state IN ('queued','running','writing')")
        result["generation"] += count("subtitle_auto_tasks WHERE state IN ('queued','running')")
        if "subtitle_progress" in tables:
            result["generation"] += count("subtitle_progress WHERE json_extract(payload,'$.state') IN ('queued','running')")
        result["maintenance"] = count("ingest_pipeline_jobs WHERE state IN ('pending','running')")
    return result


class Admission:
    """Hold off *new* work only after a successful idle check. Never cancel an existing request."""

    def __init__(self, app, root, *, blocked=True):
        self.app, self.root, self.ctx = app, root, app.state.ctx
        self.lock = threading.RLock()
        self.blocked = blocked
        self.running = counts()
        self.recent_media = 0.0

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        path = scope["path"]
        kind = "playback" if path.startswith(("/api/v1/media/", "/api/user/play", "/api/v1/cast/",
                                               "/api/user/cast/", "/api/v1/stream/")) else "maintenance"
        with self.lock:
            admitted = not self.blocked
            if admitted:
                self.running[kind] += 1
        if not admitted:
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 1013})
            await send({"type": "http.response.start", "status": 503,
                        "headers": [(b"retry-after", b"3"), (b"cache-control", b"no-store"),
                                    (b"content-type", b"application/json")]})
            return await send({"type": "http.response.body",
                               "body": json.dumps({"detail": "服务器正在更新，请稍后重连。"}).encode()})
        try:
            await self.app(scope, receive, send)
        finally:
            with self.lock:
                self.running[kind] -= 1
                if kind == "playback":
                    self.recent_media = time.monotonic() + 180

    def track(self, service, attr, kind, on_hold=None):
        fn = getattr(service, attr)
        @wraps(fn)
        def tracked(*args, **kwargs):
            with self.lock:
                if self.blocked:
                    return on_hold
                self.running[kind] += 1
            try:
                return fn(*args, **kwargs)
            finally:
                with self.lock:
                    self.running[kind] -= 1
        setattr(service, attr, tracked)

    def bind(self):
        ctx = self.ctx
        for service, names in (
            (ctx.caretaker, ("evaluate_sla_watchdog", "run_due_scheduled_jobs")),
            (ctx.ingest_pipeline, ("run_incremental_local_scans", "process_next_pending")),
            (ctx.ingest_pipeline.measurements, ("tick",)), (ctx, ("run_periodic_maintenance",)),
            (ctx.drama_tracker, ("tick",)), (ctx.site_rules, ("tick",)), (ctx.scraper.r18, ("tick",)),
        ):
            for name in names:
                self.track(service, name, "maintenance")
        self.track(ctx.downloads.dispatch, "tick", "transfer")
        self.track(ctx.downloads.dispatch, "reconcile_indexed", "transfer")

    def observe(self, *, freeze=False):
        with self.lock:
            out = in_flight(self.root)
            for k, v in self.running.items():
                out[k] += v
            if time.monotonic() < self.recent_media or self.ctx.ingest_pipeline.playback_active():
                out["playback"] += 1
            # A task may own a file after a database error. Account for the writer independently.
            worker = self.ctx.local_copies._thread
            if worker and worker.is_alive():
                out["transfer"] = max(1, out["transfer"])
            # Executor threads remain alive when idle. Count work, not the size of the pool.
            out["maintenance"] += self.ctx.creator_visuals.warming_count()
            for thread in threading.enumerate():
                if thread.name.startswith(("avera-chapters-", "avera-vision-", "subtitle-", "avera-sub-auto-", "avera-nonjav-enrich-",
                                           "manual-", "averascan-", "read-", "story-", "novel-", "cast-")):
                    out["maintenance"] += 1
            if freeze and not any(out.values()):
                self.blocked = True
            return out
