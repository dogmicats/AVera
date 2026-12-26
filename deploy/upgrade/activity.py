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


_PLAY_PATHS = ("/api/v1/media/play/", "/api/v1/media/download/", "/api/v1/stream/",
               "/api/user/play/", "/api/user/streams/", "/api/user/cast/", "/api/v1/cast/")
_WRITERS = ("avera-vision-", "avera-nonjav-enrich-", "avera-mig-", "manual-", "averascan-", "avera-scan-",
            "read-", "cast-", "avera-still-webp-", "wd-", "siglip-install", "r18-index",
            "radar-sync", "gal-fill-", "gf-probe-bg", "gf-idx-bg")
_PAID = ("avera-chapters-", "subtitle-", "avera-sub-auto-", "story-", "novel-", "avera-translate-")


def _request_kind(scope):
    path = scope["path"]
    if (path.startswith(_PLAY_PATHS) or
            scope.get("method") == "POST" and path in ("/api/v1/user/history", "/api/user/history")):
        return "playback"
    return "maintenance"


def in_flight(root):
    result = counts()
    with closing(sqlite3.connect((root / "db/user.db").as_uri() + "?mode=ro", uri=True, timeout=1)) as c:
        c.execute("PRAGMA query_only=1")
        c.execute("BEGIN")
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        def count(source):
            return c.execute("SELECT COUNT(*) FROM " + source).fetchone()[0]
        # Redirection and a buffered cast can both be quiet between range reads.
        # Preserve the last confirmed progress even if the launcher itself restarted.
        result["playback"] = count("cast_tokens WHERE julianday(expires_at)>julianday('now')")
        if c.execute("""SELECT 1 FROM (SELECT at FROM play_progress WHERE trusted=1
                       ORDER BY id DESC LIMIT 256) WHERE julianday(at)
                       BETWEEN julianday('now','-3 minutes') AND julianday('now','+1 minute') LIMIT 1""").fetchone():
            result["playback"] = max(1, result["playback"])
        result["transfer"] = count(
            "local_copy_jobs WHERE state IN ('planned','queued','copying','checking','indexing') "
            "OR (state='cancelled' AND failure='cancel_cleanup')")
        result["transfer"] += count("download_tasks WHERE state IN ('sending','submitted','running') AND migration_hold=0")
        result["receipt"] = count("download_tasks WHERE state='needs_review' AND migration_hold=0")
        result["receipt"] += count("pool_deliveries WHERE state='sending'")
        # A cancellation may still be outstanding after the UI stops tracking
        # the transfer. A timeout never turns it into a confirmed cancellation.
        if "download_cancel_requests" in tables:
            result["receipt"] += count(
                "download_cancel_requests r WHERE r.status NOT IN ('confirmed','downloaded') "
                "AND NOT EXISTS (SELECT 1 FROM download_tasks t WHERE t.task_id=r.task_id "
                "AND t.state='needs_review' AND t.migration_hold=0)")
        result["receipt"] += count("""local_copy_jobs WHERE state NOT IN ('ready','cancelled')
                                  AND json_extract(manifest_json,'$.mounted_request')=1""")
        result["generation"] = count("reading_jobs WHERE state IN ('queued','running','writing')")
        result["generation"] += count("subtitle_auto_tasks WHERE state IN ('queued','running')")
        if "subtitle_progress" in tables:
            result["generation"] += count("subtitle_progress WHERE json_extract(payload,'$.state') IN ('queued','running')")
        result["maintenance"] = count("ingest_pipeline_jobs WHERE state IN ('pending','running')")
        if "work_sync_sources" in tables:
            # Only the owner releases the running marker. Its age cannot prove
            # that a slow reader returned. Staged, released batches are durable.
            result["maintenance"] += count("work_sync_sources WHERE last_job<>''")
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
        kind = _request_kind(scope)
        accepted = False

        async def observe_response(event):
            nonlocal accepted
            if event["type"] == "http.response.start":
                accepted = 200 <= event["status"] < 400
            await send(event)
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
            await self.app(scope, receive, observe_response if kind == "playback" else send)
        finally:
            with self.lock:
                self.running[kind] -= 1
                if kind == "playback" and accepted:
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
        if getattr(getattr(ctx, "lan_discovery", None), "home", None):
            ctx.home_admission = self
        for service, names in (
            (ctx.caretaker, ("evaluate_sla_watchdog", "run_due_scheduled_jobs", "run_job")),
            (ctx.ingest_pipeline, ("run_incremental_local_scans", "process_next_pending")),
            (ctx.ingest_pipeline.measurements, ("tick",)), (ctx, ("run_periodic_maintenance",)),
            (ctx.drama_tracker, ("tick",)), (ctx.site_rules, ("tick",)), (ctx.scraper.r18, ("tick",)),
        ):
            for name in names:
                self.track(service, name, "maintenance")
        self.track(ctx.downloads.dispatch, "tick", "transfer")
        self.track(ctx.downloads.dispatch, "reconcile_indexed", "transfer")
        if gallery := getattr(ctx, "gallery_maintenance", None):
            self.track(gallery, "tick", "maintenance")
        if inventory := getattr(ctx.downloads, "reconciliation", None):
            self.track(inventory, "tick", "receipt")

    def _background_downloads(self, out):
        # tick can hand off a reservation and return before its thread runs.
        # Read the reservations, not Thread.is_alive() or a network timeout.
        dispatch = self.ctx.downloads.dispatch
        # The queue tick starts a rotation worker before returning. Its first
        # read and its last commit need protection even outside a provider call.
        rotator = getattr(dispatch, "_rotator", None)
        if rotator is not None and rotator.is_alive():
            out["receipt"] = max(out["receipt"], 1)
        if hasattr(dispatch, "_flight_lock"):
            with dispatch._flight_lock:
                out["transfer"] = max(out["transfer"], len(dispatch._sending))
                out["receipt"] = max(out["receipt"], len(dispatch._checking))
        # The caller may have timed out while the provider is still running.
        calls = getattr(dispatch, "calls", None)
        if calls is not None:
            with calls._lock:
                out["receipt"] = max(out["receipt"], len(calls._inflight))

    def observe(self, *, freeze=False):
        with self.lock:
            out = in_flight(self.root)
            for k, v in self.running.items():
                out[k] = max(v, out[k])
            self._background_downloads(out)
            if time.monotonic() < self.recent_media or self.ctx.ingest_pipeline.playback_active():
                out["playback"] = max(1, out["playback"])
            # A task may own a file after a database error. Account for the writer independently.
            worker = self.ctx.local_copies._thread
            if worker and worker.is_alive():
                out["transfer"] = max(1, out["transfer"])
            # Executor threads remain alive when idle. Count work, not the size of the pool.
            out["maintenance"] += self.ctx.creator_visuals.warming_count()
            tracker = self.ctx.drama_tracker
            out["maintenance"] += len(tracker._jobs) + int(bool(tracker.art and tracker.art.pending))
            out["maintenance"] += len(self.ctx.media_exp._sprite_inflight)
            discovery = self.ctx.discovery
            out["maintenance"] += len(discovery._gallery_bg_inflight) + int(bool(discovery.warmup._active))
            paid = 0
            for thread in threading.enumerate():
                if thread.name.startswith(_PAID):
                    paid += 1
                elif thread.name.startswith(_WRITERS):
                    out["maintenance"] += 1
            out["generation"] = max(out["generation"], paid)
            if freeze and not any(out.values()):
                self.blocked = True
            return out
