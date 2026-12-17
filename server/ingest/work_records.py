"""Durable subscription works, each limited to its owner's account.

Only the incoming page is processed. No HTTP, media probes, thumbnails, model
requests, downloads or changes to a shared catalog are performed on this path.
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urlsplit

from server.db.personal_catalog import account, can_archive, new_id
from server.downloads.queue import resource_identity
from server.ingest import pool_sources
from server.ingest.inventory import remote_key
from server.ingest.source_clues import dedup_links, public_notes

_UNSAFE = re.compile(r"(?i)(?:\w+://|magnet:|(?:\btoken|[?&](?:key|auth|sign))\s*=|cookie\s*:|"
                     r"\b[A-F0-9]{32,}\b|[a-z]:[\\/]|(?:^|\s)/(?:mnt|media|data|home|vol\d+)[/\\])")
_ART = re.compile(r"^https://(?:pics\.dmm\.co\.jp|c0\.jdbstatic\.com)/[a-zA-Z0-9_./-]+\.(?:jpe?g|png|webp)$", re.I)
_NAMES = {"rss_forum": "RSS 订阅", "manual_mcp": "手动添加", "userscript_import": "浏览器伴侣",
          "actor_radar": "演员与系列追更", "western_radar": "演员与厂牌追更",
          "quality_upgrade": "版本更新", "@history": "历史导入"}


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def rating(value):
    try:
        num = float(value)
        return num if 0 < num <= 100 else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def text(value, limit=320):
    raw = value.strip() if isinstance(value, str) else ""
    if _UNSAFE.search(raw) or "<script" in raw.lower():
        return ""
    return raw[:limit]


def label(channel, source=""):
    return pool_sources.feed_label(source) or _NAMES.get(channel, "订阅来源")


def artwork(value, key):
    """A source can provide public artwork, never its credentials or an arbitrary fetch URL."""
    from server.ingest.pool import extract_all_numbers
    if not isinstance(value, str) or len(value) > 1024 or not _ART.fullmatch(value):
        return ""
    path = urlsplit(value).path
    if "//" in path or any(v in (".", "..") for v in path.split("/")):
        return ""
    if any(t in path.lower() for t in ("now_printing", "nowprinting", "noimage", "no_image", "placeholder")):
        return ""
    if any(n != key for n in extract_all_numbers(path)):
        return ""
    return value


def valid_key(key):
    from server.domains.radar_shelf import number_key
    # CR-* denotes a clue, not a verified identity.
    return bool(key and (number_key(key) == key or (remote_key(key) and not key.startswith("CR-"))))


def split_entry(entry):
    from server.domains.radar_shelf import number_key
    from server.ingest.pool import extract_all_numbers
    from server.db.canonical import normalize_number

    raw = str(entry.get("number") or entry.get("canonical_key") or "").strip()
    keys = extract_all_numbers(" ".join(str(entry.get(t) or "") for t in ("title", "body")))
    if raw:
        claimed = remote_key(raw) or number_key(raw)
        if claimed:
            return [claimed], not remote_key(claimed) and bool(set(keys) - {claimed})
        # Keep old opaque clues accessible, without promoting an arbitrary slug to an archive.
        if re.fullmatch(r"[\w-]{1,180}", raw, re.ASCII) and not valid_key(normalize_number(raw)):
            return [normalize_number(raw)], False
        return [], True
    return keys, len(keys) != 1


def checked_links(values, key):
    from server.downloads.links import filename
    from server.ingest.pool import extract_all_numbers
    if not isinstance(values, list):
        return []
    valid = []
    for value in values:
        if not isinstance(value, str) or not resource_identity(value):
            continue
        try:
            names = extract_all_numbers(filename(value))
        except (ValueError, IndexError):
            continue
        # A deliberately kept episode is keyed by its exact resource digest.
        # A code in its display filename does not turn it into a different movie.
        exact_clue = key.startswith("CR-") and key == "CR-" + hashlib.sha256(
            resource_identity(value).encode()).hexdigest()[:24].upper()
        if exact_clue or not names or set(names) == {key}:
            valid.append(value)
    return dedup_links(valid)[:96]


def creator_pages(values):
    """Keep public web references as private clues, not as downloadable resources."""
    hints = []
    for value in values:
        if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\s\\]", value):
            continue
        try:
            uri = urlsplit(value)
            if uri.scheme not in ("http", "https") or not uri.hostname or uri.username or uri.password:
                continue
            if re.search(r"(?i)[?&](?:api_?key|access_token|key|token|sign|auth|password|passkey)=", value):
                continue
        except ValueError:
            continue
        hints.append(uri._replace(fragment="").geturl())
    return hints


def normalized_fields(entry, key):
    from server.domains.radar_shelf import _record, number_key
    from server.ingest.pool import extract_all_numbers
    if not isinstance(entry, dict):
        return {}
    for field in ("number", "canonical_key"):
        if entry.get(field) and (remote_key(str(entry[field])) or number_key(entry[field])) != key:
            return {}
    title = text(entry.get("title"), 480)
    if set(extract_all_numbers(title)) - {key}:
        return {}
    rec = _record(entry)
    for k in ("actors", "tags"):
        rec[k] = [v for v in rec[k] if text(v)]
    for k in ("title", "plot", "studio", "publisher", "director", "original_title", "series"):
        rec[k] = text(rec[k], 8000 if k == "plot" else 480)
    if number_key(title) == key or title.casefold() in ("n/a", "unknown", "未知", "暂无标题", key.casefold()):
        rec["title"] = ""
    rec["cover"] = artwork(rec["cover"], key)
    rec["stills"] = [u for u in rec["stills"] if artwork(u, key)]
    if not rec["cover"] and rec["stills"]:
        rec["cover"] = rec["stills"][0]
    return {k: v for k, v in rec.items() if v}


def remember(c, uid, key, fields, credit, now, *, historical=False, existing_only=False, reused=False):
    """A single transaction retains stable identity, acquisition time and field provenance."""
    if not c.in_transaction:
        raise RuntimeError("请在同一笔收录中保存作品和来源。")
    row = c.execute("SELECT * FROM personal_works WHERE user_id=? AND canonical_key=?", (uid, key)).fetchone()
    if not row and existing_only:
        return False
    info = json.loads(row["fields_json"]) if row else {}
    sources = json.loads(row["credits_json"]) if row else {}
    iid = row["id"] if row else new_id()
    changed = False
    for k, value in fields.items():
        if not value or info.get(k):
            continue
        # The standard catalog view gets only opaque, account-checked media paths.
        if k in ("cover", "stills"):
            urls = [value] if k == "cover" else value
            paths = []
            for url in urls:
                if not artwork(url, key):
                    continue
                token = hashlib.sha256(url.encode()).hexdigest()[:32]
                info.setdefault("pictures", {})[token] = url
                paths.append(f"/api/v1/pool/art/{iid}/{token}")
            if not paths:
                continue
            value = paths[0] if k == "cover" else paths
        info[k] = value
        sources[k] = credit
        changed = True
    if row and not changed:
        return False
    info["has_metadata"] = int(any(info.get(k) for k in ("title", "actors", "plot", "studio", "release_date")))
    info["content_type"] = ("western" if key.startswith("WSC-") else "anime" if key.startswith("BGM-")
                            else "fc2" if key.startswith("FC2-") else "censored")
    c.execute(
        "INSERT INTO personal_works(id,user_id,canonical_key,fields_json,credits_json,first_origin,historical,"
        "reused,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,canonical_key) DO UPDATE SET "
        "fields_json=excluded.fields_json,credits_json=excluded.credits_json,updated_at=excluded.updated_at",
        (iid, uid, key, dumps(info), dumps(sources), credit, int(historical), int(reused), now, now),
    )
    c.executemany("INSERT OR IGNORE INTO personal_cast(id,user_id,name) VALUES(?,?,?)",
                  [(new_id(), uid, name) for name in info.get("actors", [])])
    return row is None and not reused


def note_origin(c, uid, key, channel, origin, note, reason, links, now):
    prior = c.execute("SELECT * FROM work_origins WHERE user_id=? AND canonical_key=? AND channel=? AND origin=?",
                      (uid, key, channel, origin)).fetchone()
    notes = json.loads(prior["notes_json"]) if prior else []
    notes = list(dict.fromkeys([*notes, *public_notes({}, note)]))
    resources = json.loads(prior["resources_json"]) if prior else []
    merged = dedup_links([*resources, *links])
    c.execute(
        "INSERT INTO work_origins(user_id,canonical_key,channel,origin,description,notes_json,resources_json,"
        "first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,canonical_key,channel,origin) "
        "DO UPDATE SET last_seen=excluded.last_seen, notes_json=excluded.notes_json, "
        "resources_json=excluded.resources_json,description=COALESCE(NULLIF(excluded.description,''),description)",
        (uid, key, channel, origin, text(reason, 240), dumps(notes[:32]), dumps(merged[:256]), now, now),
    )


def issue(c, uid, channel, entry, why, now, *, origin=""):
    title = text(entry.get("title") or entry.get("number"), 180) or "缺少可靠作品编号"
    raw = str(entry.get("number") or entry.get("canonical_key") or "").strip()
    safe_origin = text(origin, 80) or label(channel)
    # A confirmation applies only to this account and this precise source clue.
    # Save neither the raw message nor any URL passed along with it.
    proof = [uid, channel, safe_origin, entry.get("title"), raw, entry.get("body"), why]
    ref = hashlib.sha256(dumps(proof).encode()).hexdigest()
    keys, mixed = split_entry(entry)
    suggested = keys[0] if not mixed and len(keys) == 1 and valid_key(keys[0]) else ""
    if c.execute("SELECT 1 FROM work_issue_details WHERE user_id=? AND reference=? "
                 "AND resolved_key!=''", (uid, ref)).fetchone():
        return False
    c.execute("INSERT INTO work_unresolved VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,reference) "
              "DO UPDATE SET reason=excluded.reason,seen_at=excluded.seen_at",
              (uid, ref, channel, why, title, now))
    c.execute("INSERT OR IGNORE INTO work_issue_details(user_id,reference,origin,suggested) VALUES(?,?,?,?)",
              (uid, ref, safe_origin, suggested))
    return True
