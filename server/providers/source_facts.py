"""File-specific facts supplied during normal sync. No network or filesystem access."""
from __future__ import annotations

from hashlib import sha256
import json
import re

from server.db.connection import utc_now_iso


def fingerprint(*values):
    return sha256(json.dumps(values, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def _positive(value, maximum):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value):
        value = int(value)
    return value if type(value) is int and 0 < value <= maximum else None


def fields(data):
    clean = {}
    for key, cap in (("bytes", 2**60), ("seconds", 7 * 86400), ("bitrate", 10**10)):
        if value := _positive(data.get(key), cap):
            clean[key] = value
    width, height = (_positive(data.get(k), 32768) for k in ("width", "height"))
    if width and height:
        clean.update(width=width, height=height)
    codec = data.get("codec")
    if isinstance(codec, str) and re.fullmatch(r"[a-zA-Z0-9.+_-]{1,24}", codec):
        clean["codec"] = codec.lower()
    return clean


def scope(library):
    if not library:
        return ""
    cfg = json.loads(library["config_json"] or "{}")
    return fingerprint(library["provider"], library["root_path"],
                       {k: cfg.get(k) for k in ("base_url", "server_url", "username", "user_id", "account_id", "binding_id")})


def binding(src, root):
    return fingerprint(root, src["library_key"], src["provider"], src["id"], src["item_id"],
                       src["file_path"], src["disc_part"], src["stream_ref"])


def current(src, info, root):
    facts = info.get("_original")
    if not (root and isinstance(facts, dict) and not info.get("strm_identity_conflict")
            and facts.get("binding") == binding(src, root)):
        return {}
    return facts


def source_record(provider, account, file_id, revision, data, *, original_stream=False, parts=None):
    """An adapter must identify the original, never a playlist, transcoded stream or stub."""
    if provider not in ("directory", "emby", "jellyfin", "sidecar"):
        return None
    if not all(isinstance(v, str) and 0 < len(v.strip()) <= 512 for v in (account, file_id, revision)):
        return None
    result = dict(origin=provider, revision=fingerprint(provider, account, file_id, revision),
                  values=fields(data), original=original_stream is True, collected=utc_now_iso())
    count = _positive(parts, 1000)
    if count:
        result["parts"] = count
    return result


def media_record(item, provider, base, account):
    path = item.get("Path")
    if not isinstance(path, str) or not path or "://" in path:
        return None
    # Item-level runtime, a same-name stream, and a sibling encode are not evidence.
    media = item.get("MediaSources")
    if not isinstance(media, list):
        return None
    matches = [v for v in media if isinstance(v, dict) and v.get("Path") == path]
    if len(matches) != 1:
        return None
    src = matches[0]
    if (path.lower().endswith(".strm") or src.get("IsInfiniteStream") or src.get("IsRemote")
            or src.get("TranscodingUrl") or src.get("Type", "Default") != "Default"
            or str(src.get("Protocol", "File")).lower() != "file"):
        return None
    tracks = src.get("MediaStreams") or []
    video = [v for v in (tracks if isinstance(tracks, list) else []) if isinstance(v, dict)
             and v.get("Type") == "Video" and not v.get("IsExternal") and not v.get("IsImage")]
    v = video[0] if len(video) == 1 else {}
    ticks = _positive(src.get("RunTimeTicks"), 7 * 86400 * 10_000_000)
    data = dict(bytes=src.get("Size"), seconds=round(ticks / 10_000_000) if ticks else None,
                width=v.get("Width"), height=v.get("Height"), codec=v.get("Codec"), bitrate=src.get("Bitrate"))
    tag = src.get("ETag")
    record = source_record(provider, fingerprint(base, account), src.get("Id"), tag, data,
                           original_stream=len(media) == 1 and src.get("SupportsDirectPlay") is True)
    if record and record["original"]:
        record["etag"] = fingerprint(tag.strip('"'))
    return record


def attach(conn, sid, record, previous=None):
    """Called in the sync writer's transaction, after the source has its permanent id."""
    if not record:
        return
    row = conn.execute("SELECT * FROM catalog_sources WHERE id=?", (sid,)).fetchone()
    root = scope(conn.execute("SELECT * FROM libraries WHERE library_key=?", (row["library_key"],)).fetchone())
    if not root:
        return
    prior = previous or {}
    record = dict(record, binding=binding(row, root), scope=root)
    identity = fingerprint(root, row["library_key"], row["provider"], sid, row["item_id"], row["file_path"],
                           row["disc_part"], record["revision"])
    record["identity"] = identity
    if identity == prior.get("identity"):
        prior_values = prior.get("values", {})
        record["disputed_fields"] = sorted(set(prior.get("disputed_fields", [])) | {
            k for k, v in prior_values.items() if k in record["values"] and record["values"][k] != v})
        record["values"] = {**record["values"], **prior_values}
        if prior.get("played") and prior.get("original") and record["original"]:
            record["played"] = prior["played"]
            record["disputed"] = prior.get("disputed", False)
            record["observed"] = prior.get("observed")
    conn.execute("UPDATE catalog_sources SET media_info_json=json_set(media_info_json,'$._original',json(?)) "
                 "WHERE id=?", (json.dumps(record), sid))


def combined(report):
    reported = {k: v for k, v in report.get("values", {}).items() if k not in report.get("disputed_fields", [])}
    played = report.get("played", {})
    conflict = bool(report.get("disputed") or report.get("disputed_fields")) or any(k in reported and reported[k] != v and not (k == "seconds" and abs(reported[k]-v) <= 1)
                   for k, v in played.items())
    extra = {} if conflict else {k: v for k, v in played.items() if k not in reported}
    return {**reported, **extra}, list(extra), conflict
