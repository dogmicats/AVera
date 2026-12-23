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
_ART = re.compile(
    r"^https://(?:"
    r"(?:pics|awsimgsrc)\.dmm\.co\.jp|"
    r"c\d+\.jdbstatic\.com|"
    r"(?:www\.)?javbus\.com|"
    r"images\.javtrailers\.com|"
    r"image\.mgstage\.com|"
    r"(?:www\.)?jav321\.com|"
    r"(?:www\.)?prestige-av\.com|"
    r"pics\.r18\.com|"
    r"(?:www\.)?giga-web\.jp|"
    r"ec\.sod\.co\.jp"
    r")/[a-zA-Z0-9_./-]+\.(?:jpe?g|png|webp)$",
    re.I,
)
_UPGRADE_HTTP_ART_HOSTS = frozenset({
    "pics.dmm.co.jp", "awsimgsrc.dmm.co.jp", "www.jav321.com", "image.mgstage.com",
})
_STILL_PATH_RE = re.compile(r"(?:jp-\d+\.|\bcap_e_|/samples?/|/extrafanart/)", re.I)
_DMM_THUMB_RE = re.compile(r"^https?://(?:pics|awsimgsrc)\.dmm\.co\.jp/[^?#]+ps\.jpe?g$", re.I)
_LANDSCAPE_COVER_RE = re.compile(r"(?:pl\.(?:jpe?g|png|webp)|pl\.w\d+\.webp|/pics/cover/[^/]+_b\.|pb_e_)", re.I)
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


def is_still_artwork_url(value: str) -> bool:
    if not isinstance(value, str) or not value:
        return False
    return bool(_STILL_PATH_RE.search(urlsplit(value).path))


def is_fallback_cover(value: str) -> bool:
    return isinstance(value, str) and (bool(_DMM_THUMB_RE.fullmatch(value)) or is_still_artwork_url(value))


def cover_rank(value: str) -> tuple[int, int]:
    """Lower tuple = better cover for 16:9 pool cards (HD landscape > portrait cover > still)."""
    if not isinstance(value, str) or not value:
        return (9, 9)
    try:
        parsed = urlsplit(value)
    except ValueError:
        return (9, 9)
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    if _STILL_PATH_RE.search(path):
        tier = 3
    elif _LANDSCAPE_COVER_RE.search(path) or host in ("images.javtrailers.com", "www.javbus.com", "javbus.com"):
        tier = 0
    elif host in ("image.mgstage.com", "www.prestige-av.com", "prestige-av.com") and "pf_" not in path.lower():
        tier = 1
    else:
        tier = 2
    host_pref = {
        "images.javtrailers.com": 0,
        "pics.dmm.co.jp": 1,
        "awsimgsrc.dmm.co.jp": 1,
        "www.javbus.com": 2,
        "javbus.com": 2,
        "image.mgstage.com": 3,
        "www.prestige-av.com": 3,
        "c0.jdbstatic.com": 4,
        "www.jav321.com": 5,
    }.get(host, 6)
    return (tier, host_pref)


def ranked_covers(entry, clean):
    candidates = (clean(entry.get(field)) for field in ("cover_url", "fanart_url", "poster_url", "cover"))
    return sorted(dict.fromkeys(url for url in candidates if url), key=cover_rank)


def artwork(value, key):
    """A source can provide public artwork, never its credentials or an arbitrary fetch URL."""
    from server.db.canonical import codes_equivalent
    from server.ingest.pool import extract_all_numbers
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if raw.lower().startswith("http://"):
        host = (urlsplit(raw).hostname or "").lower()
        if host in _UPGRADE_HTTP_ART_HOSTS:
            raw = "https://" + raw[7:]
    if raw.startswith("https://image.mgstage.com/images/"):
        # The package template contains "pake-03" and "sp-502". These are not
        # titles. Accept only the exact matching directory and file identifier.
        pack = re.fullmatch(r"https://image\.mgstage\.com/images/[a-zA-Z0-9_-]+/sp/([a-z0-9]+)/"
                            r"([0-9]+)/(?:pake-03|h1-06)_sp-\1-\2\.jpg", raw)
        if pack:
            return raw if (pack[1].upper() + "-" + pack[2]) == key else ""
    if raw.startswith("https://www.javdatabase.com/covers/thumb/"):
        # Require the exact product path, never an actor photo, ad or a guessed URL.
        code = re.fullmatch(r"([A-Z]{2,8})-([0-9]{2,6})", key or "")
        if not code:
            return ""
        prefix, digits = code[1].lower(), code[2]
        path = rf"https://www\.javdatabase\.com/covers/thumb/{prefix[:2]}/[0-9]{{0,4}}{prefix}0{{0,3}}{digits}ps\.webp"
        return raw if re.fullmatch(path, raw) else ""
    if len(raw) > 1024 or not _ART.fullmatch(raw):
        return ""
    parsed = urlsplit(raw)
    path = parsed.path
    if "//" in path or any(v in (".", "..") for v in path.split("/")):
        return ""
    low_path = path.lower()
    if any(t in low_path for t in ("now_printing", "nowprinting", "noimage", "no_image", "placeholder", "/actjpgs/")):
        return ""
    if any(n != key and not codes_equivalent(n, key) for n in extract_all_numbers(path)):
        return ""
    # DMM's zero-padded jacket names have no separator, so the ordinary
    # number extractor misses e.g. snis00170pl.jpg on an SNIS-151 record.
    if parsed.hostname in ("pics.dmm.co.jp", "awsimgsrc.dmm.co.jp"):
        jacket = re.search(r"/([a-z]{2,8})(\d{2,5})p[ls]\.jpe?g$", low_path)
        if jacket and key.startswith(jacket[1].upper() + "-") and not codes_equivalent(jacket[1] + jacket[2], key):
            return ""
    return raw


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
    from server.db.canonical import codes_equivalent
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
        if exact_clue or not names or all(codes_equivalent(n, key) for n in names):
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
    from server.scraper.source_checks import safe_facts
    rec = _record(safe_facts(entry, key), clean_cover=lambda url: artwork(url, key))
    for k in ("actors", "tags"):
        rec[k] = [v for v in rec[k] if text(v)]
    for k in ("title", "plot", "studio", "publisher", "director", "original_title", "series"):
        rec[k] = text(rec[k], 8000 if k == "plot" else 480)
    if number_key(title) == key or title.casefold() in ("n/a", "unknown", "未知", "暂无标题", key.casefold()):
        rec["title"] = ""
    stills_out = []
    for u in rec["stills"]:
        clean_u = artwork(u, key)
        if clean_u and clean_u not in stills_out:
            stills_out.append(clean_u)
    rec["stills"] = stills_out
    if not rec["cover"] and rec["stills"]:
        rec["cover"] = rec["stills"][0]
    return {k: v for k, v in rec.items() if v}


def remember(c, uid, key, fields, credit, now, *, historical=False, existing_only=False, reused=False, field_sources=None):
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
        if not value:
            continue
        existing_val = info.get(k)
        if existing_val:
            # Replace only a fallback image with better artwork for this same work.
            if k == "cover" and isinstance(existing_val, str) and existing_val.startswith("/api/v1/pool/art/"):
                old_tok = existing_val.rsplit("/", 1)[-1]
                old_raw = (info.get("pictures") or {}).get(old_tok, "")
                new_norm = artwork(value, key)
                if not (is_fallback_cover(old_raw) and new_norm and cover_rank(new_norm) < cover_rank(old_raw)
                        and not is_still_artwork_url(new_norm)):
                    continue
            else:
                continue
        # The standard catalog view gets only opaque, account-checked media paths.
        if k in ("cover", "stills"):
            urls = [value] if k == "cover" else value
            paths = []
            for url in urls:
                norm_url = artwork(url, key)
                if not norm_url:
                    continue
                token = hashlib.sha256(norm_url.encode()).hexdigest()[:32]
                info.setdefault("pictures", {})[token] = norm_url
                paths.append(f"/api/v1/pool/art/{iid}/{token}")
            if not paths:
                continue
            value = paths[0] if k == "cover" else paths
        info[k] = value
        sources[k] = (field_sources or {}).get(k) or credit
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


def issue_reference(uid, channel, entry, why, *, origin=""):
    title = text(entry.get("title") or entry.get("number"), 180) or "缺少可靠作品编号"
    raw = str(entry.get("number") or entry.get("canonical_key") or "").strip()
    safe_origin = text(origin, 80) or label(channel)
    # A confirmation applies only to this account and this precise source clue.
    # Save neither the raw message nor any URL passed along with it.
    proof = [uid, channel, safe_origin, entry.get("title"), raw, entry.get("body"), why]
    ref = hashlib.sha256(dumps(proof).encode()).hexdigest()
    return ref, title, safe_origin


def issue(c, uid, channel, entry, why, now, *, origin=""):
    ref, title, safe_origin = issue_reference(uid, channel, entry, why, origin=origin)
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
