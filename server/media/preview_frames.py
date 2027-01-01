"""Opt-in previews of independently decodable fragments. Never open a media path or URL here."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from io import BytesIO
import json
import shutil
import subprocess
import threading
import time

from server.providers.source_facts import combined, current, fingerprint, scope
from .ffmpeg_guard import is_heavy_ffmpeg_busy, run_ffmpeg_guarded
from .preview_budget import Deferred
from .preview_control import Permissions
from .preview_store import MAX_IMAGE, usage


def decode(data):
    """Only the bytes already charged to the account can reach the decoder."""
    if data[4:8] in (b"ftyp", b"styp"):
        fmt = "mov"
    elif data[:4] == bytes.fromhex("1a45dfa3"):
        fmt = "matroska"
    elif data[:4] == b"RIFF" and data[8:12] == b"AVI ":
        fmt = "avi"
    elif data[0:1] == data[188:189] == b"G":
        fmt = "mpegts"
    else:
        raise Deferred("image")
    try:
        # The conversion has no input filename, resolver, redirects or retry loop.
        from PIL import Image
        cmd = [shutil.which("ffmpeg") or "ffmpeg", "-hide_banner", "-v", "error", "-nostdin",
               "-protocol_whitelist", "pipe", "-max_alloc", "33554432", "-f", fmt, "-i", "pipe:0",
               "-map", "0:V:0", "-frames:v", "1", "-an", "-sn", "-dn", "-vf",
               "scale=480:480:force_original_aspect_ratio=decrease", "-c:v", "mjpeg",
               "-q:v", "4", "-f", "image2pipe", "pipe:1"]
        raw = run_ffmpeg_guarded(cmd, timeout=4, wait_timeout=0, check=True, preview_fragment=data,
                                 stdout=subprocess.PIPE).stdout
        if 0 < len(raw) <= MAX_IMAGE:
            with Image.open(BytesIO(raw), formats=["JPEG"]) as image:
                if 12 <= min(image.size) and max(image.size) <= 480:
                    image.load()
                    return raw
    except Exception:
        pass
    raise Deferred("image")


@dataclass(frozen=True)
class Work:
    owner: int
    sid: str = field(repr=False)
    item: int
    source_id: int
    identity: str
    grant: str
    binding: str
    adapter: object = field(repr=False)
    frame: object


@dataclass(frozen=True)
class View:
    sid: str = field(repr=False)
    sequence: int | None
    expires: float
    priorities: dict[int, tuple[int, float, int]]


class Previews(Permissions):
    """A view is a transient hint, not permission. Only the holder's current grant permits I/O."""
    def __init__(self, ctx):
        super().__init__(ctx)
        self._stop = threading.Event()
        self._views = {}
        self._thread = None
        self._current = None
        self._foreground_until = 0.0
        self._signal_lock = threading.Lock()
        self._signal_thread = None

    def close(self):
        self._stop.set()
        with self.lock:
            self._views.clear()
            worker = self._thread
        if worker:
            worker.join(timeout=14)
        with self._signal_lock:
            signal = self._signal_thread
        if signal:
            signal.join(timeout=3)

    def observe(self, user=None, payload=None, visible=None):
        # Foreground calls must never fail because a preview provider or its store failed.
        try:
            if payload is None:
                self.foreground()
            else:
                self.focus(user, payload, visible)
        except Exception:
            # A single failed view heartbeat must not make the queue appear
            # enabled while silently disabling it until the process restarts.
            self._foreground_until = time.monotonic() + 35

    def focus(self, user, payload, visible):
        if self._stop.is_set() or not self.configured:
            return
        if payload.playing:
            self.foreground()
        if not user.is_admin or user.auth_mode not in ("cookie", "bearer") or not user.session_id:
            return
        now = time.monotonic()
        key = (user.user_id, payload.view_id)
        with self.lock:
            self._prune(now)
            old = self._views.get(key)
            if old and old.sequence is not None and (payload.sequence is None or payload.sequence <= old.sequence):
                return
            times = {}
            for priority, ids in enumerate(((payload.active_id,), payload.visible_ids)):
                for item_id in ids:
                    if item_id not in visible or item_id in times:
                        continue
                    since, first = now, time.time_ns()
                    if old and old.sid == user.session_id and item_id in old.priorities:
                        previous, started, entered = old.priorities[item_id]
                        if priority == previous:
                            since, first = started, entered
                    times[item_id] = (priority, since, first)
            self._views.pop(key, None)
            while len(self._views) >= 16:
                self._views.pop(next(iter(self._views)))
            self._views[key] = View(user.session_id, payload.sequence, now + 27, times)
            if times and not payload.playing and (not self._thread or not self._thread.is_alive()):
                self._thread = threading.Thread(target=self._loop, name="bounded-preview", daemon=True)
                self._thread.start()

    def foreground(self):
        if not self.configured:
            return
        now = time.monotonic()
        # No SQLite transaction or plugin lock on the path to the first byte.
        # The local reader observes this cancellation before its next chunk.
        with self._signal_lock:
            if self._foreground_until - now > 31 or self._stop.is_set():
                return
            self._foreground_until = now + 35
            if not self._signal_thread or not self._signal_thread.is_alive():
                self._signal_thread = threading.Thread(target=self._publish_foreground,
                                                       name="preview-priority", daemon=True)
                self._signal_thread.start()

    def _publish_foreground(self):
        while not self._stop.is_set():
            until = self._foreground_until
            try:
                store = self.storage()
                if store is not None:
                    store.priority(time.time() + until - time.monotonic())
            except Exception:
                # Busy snapshots cannot start a read either. Preserve the local
                # interruption and use the next real heartbeat for a new lease.
                pass
            with self._signal_lock:
                if until == self._foreground_until:
                    self._signal_thread = None
                    return

    def _prune(self, now):
        self._views = {k: v for k, v in self._views.items() if v.expires > now}

    def _order(self):
        now = time.monotonic()
        with self.lock:
            self._prune(now)
            due = {}
            for (uid, _), view in reversed(self._views.items()):
                for item, (priority, since, _) in view.priorities.items():
                    if now - since >= (1 if priority == 0 else 3):
                        key = (uid, view.sid, item)
                        due[key] = min(priority, due.get(key, 2))
            return sorted(due, key=due.get)

    def _entered(self, owner, sid):
        # Never wait for the view lock while a permission update waits for
        # the store. A newly opened tab must also meet its own dwell threshold.
        now = time.monotonic()
        entries = {}
        with self.lock:
            for (uid, _), view in self._views.items():
                if uid == owner and view.sid == sid and view.expires > now:
                    for item, (priority, since, entered) in view.priorities.items():
                        if now - since >= (1 if priority == 0 else 3):
                            entries[item] = max(entries.get(item, 0), entered)
        return entries

    def _loop(self):
        while not self._stop.wait(1.0):
            with self.lock:
                self._prune(time.monotonic())
                if not any(w.priorities for w in self._views.values()):
                    self._thread = None
                    return
            try:
                self.once()
            except Exception:
                # No adapter exception text, user data or signed links in logs.
                if self._stop.wait(3):
                    break

    def _lookup(self, owner, items, *, source_id=None):
        if not items and source_id is None:
            return []
        hidden = self.ctx.smart_groups.get_hidden_item_ids(user_id=owner)
        ids = tuple(items)
        selector = ("s.id=?" if source_id else
                    "i.id IN (" + ",".join("?" for _ in ids) + ")")
        with self.ctx.db.catalog_for_user(owner) as catalog:
            rows = catalog.execute(
                """SELECT s.* FROM catalog_sources s JOIN catalog_items i ON i.id=s.item_id
                   WHERE s.is_online=1 AND """ + selector + " ORDER BY s.id LIMIT 256",
                (source_id,) if source_id else ids).fetchall()
            cache = {}
            result = []
            for row in rows:
                if row["item_id"] in hidden:
                    continue
                key = row["library_key"]
                if key not in cache:
                    cache[key] = catalog.execute("SELECT * FROM libraries WHERE library_key=?", (key,)).fetchone()
                lib = cache[key]
                if not lib:
                    continue
                info = json.loads(row["media_info_json"] or "{}")
                report = current(row, info, scope(lib))
                if (not report.get("identity") or report.get("origin") not in ("directory", "emby", "jellyfin")
                        or report.get("original") is not True):
                    continue
                values, _, conflict = combined(report)
                if conflict or not values.get("bytes"):
                    continue
                if source_id is None:
                    # A verified copy takes precedence, including during a temporary
                    # disconnection of its disk. Disconnection is not permission to fetch.
                    from server.ingest.local_copies import _revision
                    if catalog.execute(
                            """SELECT 1 FROM local_copy_proofs p JOIN catalog_sources d ON d.id=p.local_source_id
                            WHERE p.origin_source_id=? AND p.origin_revision=? AND p.same_cut=1
                            AND d.item_id=? AND d.is_strm=0 AND p.bytes=d.file_size""",
                            (row["id"], _revision(dict(row)), row["item_id"])).fetchone():
                        continue
                result.append((lib, row, report, values))
            return result

    @staticmethod
    def _applicable(source, choice, report, values):
        frames = source.ranges.get(report.get("revision"), ())
        count = 1 if choice["mode"] == "light" else source.depth
        return [f for f in frames[:count] if f.size == values["bytes"] and
                (not values.get("seconds") or f.at_ms < values["seconds"] * 1000)]

    def _candidates(self, owner, sid, items, *, source_id=None, watch=None, include_images=True):
        if not self.configured or not self.authorized(owner, sid, idle=source_id is None):
            return []
        store = self.storage()
        rows = self._lookup(owner, items, source_id=source_id)
        if not rows:
            return []
        entered = self._entered(owner, sid) if source_id is None else {}
        bindings = {}
        for lib, *_ in rows:
            key = lib["library_key"]
            if key not in bindings:
                bindings[key] = self.binding(owner, key, lib)
        ready, pending, checked = [], [], {}
        with store.reading() as db:
            for lib, row, report, values in rows:
                key = lib["library_key"]
                if key not in checked:
                    checked[key] = self.current(db, bindings[key])
                if not checked[key]:
                    continue
                choice, adapter = checked[key]
                if source_id is None:
                    if (entered.get(row["item_id"], -1) < choice["updated"]
                            or store.connected(db, adapter.pool) or usage(db, adapter)[1]):
                        continue
                selected = self._applicable(adapter, choice, report, values)
                if watch is not None and selected:
                    watch.update(preview_ref=fingerprint("preview-view", report["identity"]),
                                 count=len(selected), binding=choice["nonce"])
                for frame in selected:
                    image = store.picture(db, adapter, frame, since=choice["enabled_since"],
                                          data=bool(source_id and include_images))
                    if image:
                        if source_id:
                            ready.append((image["at_ms"], image["created"],
                                          image["content"] if include_images else None))
                        continue
                    pending.append(Work(owner, sid, row["item_id"], row["id"], report["identity"],
                                        choice["nonce"], choice["binding"], adapter, frame))
        if source_id:
            return ready
        order = {k: n for n, k in enumerate(items)}
        return sorted(pending, key=lambda job: (order[job.item], job.frame.at_ms))

    def pictures(self, owner, sid, source_id, include_images=True):
        watch = {}
        result = self._candidates(owner, sid, (), source_id=source_id, watch=watch, include_images=include_images)
        active = self._current
        pending = active and active.owner == owner and active.source_id == source_id and self._permitted(active)
        # Only the local permission and cache are consulted. No view, media
        # request, reservation or provider probe is created by either read.
        status = {"state": "ready" if result else "pending" if pending else "empty", "items": []}
        if watch:
            status.update(preview_ref=watch["preview_ref"], more=len(result) < watch["count"],
                          version=fingerprint("preview-list", watch, [(ms, when) for ms, when, _ in result]))
        if include_images:
            status["items"] = [{"at_ms": ms, "data_url": "data:image/jpeg;base64," + base64.b64encode(pic).decode()}
                               for ms, _, pic in result]
        return status

    def _permitted(self, job):
        if (self._stop.is_set() or not self.configured or self._foreground_until > time.monotonic()
                or (job.owner, job.sid, job.item) not in self._order()
                or is_heavy_ffmpeg_busy() or not self.authorized(job.owner, job.sid)):
            return False
        store = self.storage()
        binding = self.binding(job.owner, job.adapter.library)
        entered = self._entered(job.owner, job.sid).get(job.item, -1)
        with store.reading() as db:
            pair = self.current(db, binding)
            if (not pair or pair[1] is not job.adapter or pair[0]["nonce"] != job.grant
                    or entered < pair[0]["updated"] or store.connected(db, job.adapter.pool)):
                return False
        for lib, row, report, values in self._lookup(job.owner, (job.item,)):
            if row["id"] == job.source_id and report["identity"] == job.identity:
                return job.frame in self._applicable(job.adapter, pair[0], report, values)
        return False

    def _execute(self, job):
        from .preview_store import source_key
        from .cloud_reads import read_preview
        slot = source_key(job.owner, job.adapter.library)
        store = self.storage()
        self._current = job
        try:
            segment = read_preview(self.ctx.db, job.adapter.library, job.adapter.reader, store,
                                   job.frame, job.adapter.limits, permitted=lambda _: self._permitted(job))
            if not self._permitted(job):
                return False
            image = decode(segment)
            if not self._permitted(job):
                return False
            store.publish(slot, job.binding, job.grant, job.adapter, job.frame, image)
            return True
        except Deferred as exc:
            if str(exc) not in {"sampled", "busy", "withdrawn", "quota"}:
                store.report(slot, job.grant, str(exc))
            return False
        finally:
            self._current = None

    def once(self):
        if not self.configured or self._foreground_until > time.monotonic() or is_heavy_ffmpeg_busy():
            return False
        views = {}
        for owner, sid, item in self._order():
            views.setdefault((owner, sid), []).append(item)
        for (owner, sid), items in views.items():
            for job in self._candidates(owner, sid, items[:48]):
                if self._execute(job):
                    return True
        return False
