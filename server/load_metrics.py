"""Local, opt-in performance counters. Never record URLs, SQL, payloads or identities."""
from contextvars import ContextVar
import os
import re
import stat
import time

_current = ContextVar("load_sample", default=None)
_PIPE = "/dev/shm/avera-load-v1.fifo"
_LABELS = {
    "/api/v1/experience/focus": "focus",
    "/api/user/favorites": "favorites", "/api/user/history": "history", "/api/v1/stills/liked": "liked",
    "/api/user/stats": "stats", "/api/user/stats/calendar": "calendar", "/api/user/stats/overview": "overview",
    "/img": "image",
    "/api/user/home": "home", "/api/user/browse": "browse", "/api/user/actors": "actors",
    "/api/user/radar/cover-recovery": "coverrecovery",
    "/api/user/stills": "stills",
    "/api/v1/pool/summary": "poolsummary", "/api/v1/pool/intake": "intake",
    "/api/v1/pool/channels": "channels", "/api/v1/pool/items": "poolitems",
    "/api/user/radar": "radar", "/api/user/plot-tags": "plots", "/api/v1/filter/facets": "filter",
    "/api/v1/gallery/browse": "gallery", "/api/v1/gallery/actors": "wall", "/api/v1/storage": "storage",
    "/api/user/watch_later": "watchlater",
    "/api/user/collections": "collections",
    "/api/user/highlights/picks": "highlights",
    "/api/user/taste": "taste",
    "/api/user/config": "config",
    "/api/user/libraries": "userlibs",
    "/api/user/warmup": "warmup",
    "/api/user/subtitles/health": "sublegacy",
    "/api/user/img": "userimage",
    "/api/user/vision/portrait": "portrait",
    "/api/v1/admin/sessions": "admin",
    "/api/v1/admin/auth-settings": "authsettings",
    "/api/v1/backup/list": "backups",
    "/api/v1/backup/rollback-info": "rollbackinfo",
    "/api/v1/libraries": "libraries",
    "/api/v1/catalog/content-types": "contenttypes",
    "/api/v1/groups": "groups",
    "/api/v1/collections/smart": "smart",
    "/api/v1/collections/moments": "moments",
    "/api/v1/annotations": "annotations",
    "/api/v1/comments/mine": "comments",
    "/api/v1/cast/tokens": "cast",
    "/api/v1/tasks/logs": "tasklogs",
    "/api/v1/caretaker/digest": "caretaker",
    "/api/v1/triage/inbox": "inbox",
    "/api/v1/triage/clusters": "clusters",
    "/api/v1/quality/redundant": "quality",
    "/api/v1/quality/recycle-bin": "recycle",
    "/api/v1/organizer/policies": "policies",
    "/api/v1/organizer/ledger": "ledger",
    "/api/v1/ingest/pipeline/status": "ingest",
    "/api/v1/ingest/pipeline/config": "pipeline",
    "/api/v1/scraper/sources/health": "scraper",
    "/api/v1/scraper/mirrors": "mirrors",
    "/api/v1/scraper/affixes": "affixes",
    "/api/v1/network/proxies": "network",
    "/api/v1/settings/trailers": "trailers",
    "/api/v1/subtitles/health": "subhealth",
    "/api/v1/subtitles/autopilot": "subauto",
    "/api/v1/subtitles/auto/tasks": "subtasks",
    "/api/v1/subtitles/queue": "subqueue",
    "/api/v1/subtitles/owned": "subowned",
    "/api/v1/subtitles/providers": "subproviders",
    "/api/v1/subtitles/javzimu/status": "substatus",
    "/api/v1/subtitles/explore/trials": "subtrials",
    "/api/v1/llm/config": "llmconfig",
    "/api/v1/llm/usage": "llmusage",
    "/api/v1/llm/profiles": "llmprofiles",
    "/api/v1/plugins": "plugins",
    "/api/v1/network/discovery": "discovery",
    "/api/v1/storage/slim/progress": "slim",
    "/api/v1/downloads": "downloads",
    "/api/v1/downloads/links/list": "links",
    "/api/v1/downloads/completed": "completed",
    "/api/v1/local-copy/jobs": "copyjobs",
    "/api/v1/local-copies": "copies",
    "/api/v1/local-copies/batch": "copybatch",
    "/api/v1/gallery/status": "galleryinfo",
    "/api/v1/media/proxy": "proxy",
    "/api/v1/media/asset": "asset",
    "/tokens.css": "static",
    "/logo.png": "static",
    "/app-icon.png": "static",
}
_STATIC = {"image", "chunk", "thumb", "galleryimage", "userimage", "portrait", "livecover", "scene", "asset", "proxy", "static"}


def _label(path):
    if re.fullmatch(r"/api/v1/pool/art/[1-9][0-9]{0,18}/[0-9a-f]{32}", path):
        return "privateimage"
    if path.startswith("/assets/chunk-") and path.endswith(".js"):
        return "chunk"
    if path.startswith("/api/v1/media/thumb/"):
        return "thumb"
    if path in _LABELS:
        return _LABELS[path]
    if path.startswith("/assets/") and path.endswith((".js", ".css", ".woff2", ".png", ".svg", ".webp")):
        return "static"
    if re.fullmatch(r"/api/v1/gallery/images/[1-9][0-9]{0,15}/[0-9a-f]{32}", path):
        return "galleryimage"
    if re.fullmatch(r"/api/user/items/[0-9]+/live-cover", path):
        return "livecover"
    if re.fullmatch(r"/api/user/chapters/[0-9]+/(?:thumb|frame)/[0-9]+", path):
        return "scene"
    if re.fullmatch(r"/api/user/item/[0-9]+", path):
        return "detail"
    if path.startswith(("/api/user/actors/", "/api/v1/actors/")):
        match = re.fullmatch(r"/api/(?:user|v1)/actors/[1-9][0-9]{0,15}(?:/([a-z-]+))?", path)
        if match:
            return {
                None: "profile", "media": "actorworks", "gallery": "actorphotos", "wardrobe": "wardrobe",
                "co-actors": "coactors", "stills": "actorstills", "series": "actorseries",
                "plot-tags": "actorplots", "sns": "actorsocial",
            }.get(match[1])
    if path == "/api/v1/catalog/items":
        return "catalog"
    if re.fullmatch(r"/api/user/plot-tags/[^/]+/media", path):
        return "plotmedia"
    if re.fullmatch(r"/api/user/facets/[^/]+", path):
        return "category"
    return None


def mark(index, amount=1):
    row = _current.get()
    if row is not None:
        row[index] += amount


def album_cause(flags):
    """Only anonymous reason bits, never album keys, counts or filesystem details."""
    row = _current.get()
    if row is not None:
        row[11] |= flags


def db_start():
    row = _current.get()
    if row is None:
        return None
    now = time.perf_counter_ns()
    if not row[2]:
        row[1] = now - row[0]
    row[2] += 1
    return now


def _open():
    # Only a local operator can create a private FIFO. No listener means no collection.
    if os.name != "posix":
        return None
    try:
        info = os.lstat(_PIPE)
        if not stat.S_ISFIFO(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid():
            return None
        if not 0 <= time.time() - info.st_ctime < 3600:
            return None
        fd = os.open(_PIPE, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            if os.path.samestat(info, os.fstat(fd)):
                return fd
        except OSError:
            pass
        os.close(fd)
    except OSError:
        pass
    return None


def _measure(scope, fd, start):
    """Only with a local reader. Accept at most eight anonymous numeric timings.

    Each mark refers to the server start time *of a preceding response*, not
    the receiving request. Browser clocks and server clocks need not agree.
    """
    if scope.get("method") != "GET" and not (
            scope.get("method") == "POST" and scope.get("path") == "/api/v1/gallery/browse"):
        return False
    value = next((v for k, v in scope.get("headers", ()) if k == b"x-avera-measure"), b"")
    if not value or len(value) > 305 or value.split(b";", 1)[0] != b"1":
        return False
    timings = set()
    for sample in value.split(b";")[1:9]:
        if not re.fullmatch(rb"[0-9]{13}(?:,[0-9]{1,5}){4}", sample):
            continue
        stamp, queued, waiting, body, caller = map(int, sample.split(b","))
        if 0 <= start - stamp <= 120_000:
            timings.add(stamp)
            try:
                os.write(fd, f"webtime {stamp} {queued} {waiting} {body} {caller} 0 0 0 0 0 0 0\n".encode("ascii"))
            except OSError:
                break
    # Keep the four-field protocol for earlier clients. Companion counters
    # describe completed, same-origin resources only. Never accept free text.
    phases = next((v for k, v in scope.get("headers", ()) if k == b"x-avera-phases"), b"")
    if timings and 0 < len(phases) <= 640:
        for entry in phases.split(b";")[:8]:
            if not re.fullmatch(rb"[0-9]{13}(?:,[0-9]{1,5}){11}", entry):
                continue
            stamp = int(entry[:13])
            if stamp in timings:
                try:
                    os.write(fd, b"webphase " + entry.replace(b",", b" ") + b"\n")
                except OSError:
                    break
    return True


class LoadMetrics:
    """One small atomic line per request while the local reader is attached."""
    def __init__(self, app):
        self.app = app
        self._last_seen = {}

    async def __call__(self, scope, receive, send):
        name = _label(scope["path"]) if scope["type"] == "http" else None
        carrier = scope["type"] == "http" and scope.get("method") == "GET" and any(
            k == b"x-avera-measure" and v.startswith(b"1;") for k, v in scope.get("headers", ()))
        fd = _open() if name or carrier else None
        if fd is None:
            return await self.app(scope, receive, send)
        if not name or name in _STATIC and carrier:
            try:
                _measure(scope, fd, time.time_ns() // 1_000_000)
            finally:
                os.close(fd)
            return await self.app(scope, receive, send)
        # start, first DB, DB scopes, DB scope time, hits, misses, wait, pictures, hashes, status, bytes
        row = [time.perf_counter_ns()] + [0] * 11
        start = time.time_ns() // 1_000_000
        measure = name not in _STATIC and _measure(scope, fd, start)
        # A bounded process-local hint, never log the peer or its hash. A
        # reverse proxy can multiplex clients, so omit forwarded peers.
        peer = scope.get("client")
        peer_key = None
        if peer and len(peer) == 2 and peer[1] and not any(
                k in (b"forwarded", b"x-forwarded-for") for k, _ in scope.get("headers", ())):
            peer_key = hash(tuple(peer))
            previous = self._last_seen.get(peer_key, 0)
            if measure:
                gap = start - previous
                reused = int(0 <= gap <= 120_000)
                try:
                    os.write(fd, f"connection {start} {reused} {gap if reused else 0} 0 0 0 0 0 0 0 0 0\n".encode("ascii"))
                except OSError:
                    pass
        token = _current.set(row)

        async def forward(message):
            if message["type"] == "http.response.start":
                row[9] = message["status"]
                if measure and row[9] == 200:
                    message = dict(message, headers=[*message.get("headers", ()),
                                                     (b"x-avera-sample", str(start).encode("ascii"))])
            elif message["type"] == "http.response.body":
                row[10] += len(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, forward)
        finally:
            _current.reset(token)
            if peer_key is not None:
                if len(self._last_seen) >= 256:
                    self._last_seen.pop(next(iter(self._last_seen)), None)
                self._last_seen[peer_key] = time.time_ns() // 1_000_000
            row[0] = time.perf_counter_ns() - row[0]
            for i in (0, 1, 3, 6):
                row[i] //= 1_000_000
            try:
                if row[11]:
                    os.write(fd, f"albumcause {start} {row[11]} 0 0 0 0 0 0 0 0 0 0\n".encode("ascii"))
                # Only retain slow or failed static requests. Never record a filename or source.
                if name not in _STATIC or row[0] >= 250 or not 200 <= row[9] < 400:
                    os.write(fd, (" ".join(map(str, [name, start, *row[:11]])) + "\n").encode("ascii"))
            except OSError:
                pass
            finally:
                os.close(fd)
