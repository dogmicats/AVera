"""Short lived, session-bound correlation, not a playback log or source resolver."""
from collections import OrderedDict
import json
import threading
import time

from server.db.connection import utc_now_iso
from server.providers.source_facts import combined, current, fields, fingerprint, scope

_lock = threading.Lock()
_pending = OrderedDict()


def _key(ctx, principal, sid):
    if not principal.session_id or principal.role != "admin" or principal.auth_mode not in ("cookie", "bearer"):
        return None
    return fingerprint(str(ctx.db.catalog_path), principal.user_id, principal.session_id, sid)


def _load(conn, sid):
    row = conn.execute("SELECT * FROM catalog_sources WHERE id=? AND is_online=1", (sid,)).fetchone()
    if not row:
        return None, {}
    lib = conn.execute("SELECT * FROM libraries WHERE library_key=?", (row["library_key"],)).fetchone()
    return row, current(row, json.loads(row["media_info_json"] or "{}"), scope(lib))


def _expire(now):
    while _pending and next(iter(_pending.values()))[0] < now:
        _pending.popitem(last=False)


def media_request(ctx, request, src, mode, download, response):
    """Disarm on a source switch. A redirect by itself never updates the database."""
    if request.method != "GET" or download:
        return
    if not _pending and "_original" not in (src["media_info_json"] or ""):
        return
    try:
        user = ctx.auth.authenticate_request(request, enforce_csrf=False)
        key = _key(ctx, user, 0)
        if not key:
            return
        with _lock:
            _pending.pop(key, None)
        if mode != "direct" or response is None or "_original" not in (src["media_info_json"] or ""):
            return
        with ctx.db.catalog_db() as conn:
            row, meta = _load(conn, src["id"])
        if not meta.get("original") or row["stream_ref"] != src["stream_ref"]:
            return
        if row["is_strm"]:
            if response.status_code != 302 or response.headers.get("location") != row["stream_ref"]:
                return
        elif row["provider"] not in ("emby", "jellyfin"):
            return
        def confirm(headers=None):
            if headers is not None:
                tag = headers.get("etag", "")
                mime = headers.get("content-type", "").split(";")[0].lower()
                if (not tag or tag.startswith("W/") or fingerprint(tag.strip('"')) != meta.get("etag")
                        or not mime.startswith("video/") or headers.get("content-encoding", "identity") != "identity"):
                    return
            now = time.monotonic()
            with _lock:
                _expire(now)
                _pending[key] = (now + 600, row["id"], meta["identity"], meta["binding"])
                if len(_pending) > 256:
                    _pending.popitem(last=False)
        if row["is_strm"]:
            confirm()
        else:
            response.observe_headers = confirm
    except Exception:
        # Failure of this optional observation must not affect playback.
        return


def accept(ctx, principal, sid, ticket, report):
    key = _key(ctx, principal, 0)
    valid = fields(report)
    if not key or set(valid) != {"seconds", "width", "height"}:
        return False
    with _lock:
        _expire(time.monotonic())
        session = _pending.get(key)
        if not session or session[1:3] != (sid, ticket):
            return False
        del _pending[key]
    with ctx.db.catalog_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row, meta = _load(conn, sid)
        if (not meta.get("original") or meta["identity"] != ticket or meta["binding"] != session[3]
                or (principal.allowed_library_ids is not None and row["library_key"] not in principal.allowed_library_ids)):
            return False
        existing = meta.get("played") or {}
        if existing == valid:
            return True
        if existing:
            meta["disputed"] = True
        else:
            meta["played"] = valid
        meta["observed"] = utc_now_iso()
        conn.execute("UPDATE catalog_sources SET media_info_json=json_set(media_info_json,'$._original',json(?)) "
                     "WHERE id=?", (json.dumps(meta), sid))
        return not combined(meta)[2]
