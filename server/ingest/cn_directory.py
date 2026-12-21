"""Small public account directory. No local search terms leave the library."""
import json
import re
import time
from urllib.parse import urlencode

import httpx

from server.db.connection import utc_now_iso
from server.ingest.discovery_search import allowed_listing

INDEX = "cn_public_directory_v1"
ENABLED = "cn_public_directory_enabled"
QUERIES = ("fansone.co", "男攝影師", "男创作者", "男博主", "男攝影", "情侶創作")
_STUDIO = re.compile(r"工作室|厂牌|廠牌|制片厂|製片廠|传媒|傳媒|studio|麻豆|天美|精东|星空傳媒|制片公司", re.I)
_RISK = re.compile(r"偷拍|偷录|未成年|泄密|洩密|泄露|外流|流出|leak(?:ed|s)?\b|hidden camera", re.I)
_ROLE = re.compile(r"男(?:性)?(?:独立|獨立)?(?:攝影師|摄影师|博主|創作者|创作者|导演|導演|主持人)")
_LINK = re.compile(r"https://(?:www\.)?(fansone\.co|fansly\.com|onlyfans\.com|x\.com|twitter\.com)/([a-zA-Z0-9_.-]{2,64})(?=$|[/?#\s])", re.I)
_DID = re.compile(r"did:plc:[a-z2-7]{24}")


def eligible(text):
    return bool(text and not _STUDIO.search(text) and not _RISK.search(text)
                and allowed_listing({"title": text}))


def get(conn, key, fallback):
    row = conn.execute("SELECT value_json FROM app_settings WHERE key=? AND is_secret=0", (key,)).fetchone()
    if not row:
        return fallback
    try:
        value = json.loads(row[0])
    except (ValueError, TypeError):
        return fallback
    return value if type(value) is type(fallback) else fallback


def put(conn, key, value):
    conn.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at "
                 "WHERE app_settings.is_secret=0", (key, json.dumps(value, ensure_ascii=False), utc_now_iso()))


def account(row):
    did, handle = row.get("did"), row.get("handle")
    if not isinstance(did, str) or not _DID.fullmatch(did) or not isinstance(handle, str):
        return None
    if not re.fullmatch(r"[a-z0-9.-]{3,253}", handle) or handle.endswith(".invalid"):
        return None
    name = str(row.get("displayName") or handle)[:80]
    bio = str(row.get("description") or "")[:1500]
    text = name + " " + bio
    if not eligible(text) or any(l.get("val") in ("!hide", "!no-unauthenticated", "!warn")
                                 for l in row.get("labels") or [] if isinstance(l, dict)):
        return None
    links = {site.lower() for site, slug in _LINK.findall(bio)
             if slug.lower() not in {"home", "login", "search", "explore", "intent", "share", "i"}}
    # Search returns loosely related results. No gender or ownership inference.
    role = bool(_ROLE.search(text))
    if not role and not links.intersection({"fansone.co", "fansly.com", "onlyfans.com"}):
        return None
    if not re.search(r"[\u3400-\u9fff]", text):
        return None
    avatar = str(row.get("avatar") or "")
    if not re.fullmatch(r"https://cdn\.bsky\.app/img/avatar/plain/" + re.escape(did)
                        + r"/[a-zA-Z0-9]{20,120}(?:@(?:jpeg|png|webp))?", avatar):
        avatar = ""
    return dict(id=did, handle=handle, name=name, role=role, sites=sorted(links), avatar=avatar)


def refresh(db, visuals, *, clock=time.time):
    """Rotate fixed public queries. Revalidate older accounts by DID, never by alias."""
    now = int(clock())
    with db.user_db() as conn:
        old = get(conn, INDEX, {})
        if not get(conn, ENABLED, False) or not visuals:
            return {"state": "off"}
        if now - old.get("attempt", 0) < 3600:
            return {"state": "cooldown"}
    step = old.get("step", 0)
    entries = {i["id"]: i for i in old.get("entries", []) if i["seen"] > now - 30 * 86400}
    cursors = dict(old.get("cursors", {}))
    before = entries.copy()
    changed = 0
    failed = 0

    def request(method, params):
        url = "https://public.api.bsky.app/xrpc/app.bsky.actor." + method + "?" + urlencode(params, doseq=True)
        status, _, raw = visuals._fetch(url, 768 * 1024)
        if status != 200:
            raise ValueError("directory unavailable")
        data = json.loads(raw)
        # AT Protocol uses different envelopes on searchActors and getProfiles.
        field = "profiles" if method == "getProfiles" else "actors"
        if not isinstance(data, dict) or not isinstance(data.get(field), list):
            raise ValueError("unexpected directory response")
        if method == "searchActors":
            cursor = data.get("cursor")
            if isinstance(cursor, str) and 0 < len(cursor) <= 512 and cursor != params.get("cursor"):
                cursors[params["q"]] = cursor
            else:
                cursors.pop(params["q"], None)
        return data[field][:25]

    try:
        index = step % len(QUERIES)
        term = QUERIES[index]
        paging = {"cursor": cursors[term]} if term in cursors and (step // len(QUERIES)) % 4 else {}
        batch = request("searchActors", {"q": term, "limit": 25, **paging})
        stale = sorted((i for i in entries.values() if i["seen"] < now - 86400),
                       key=lambda i: i["seen"])[:16]
        if stale:
            ids = {i["id"] for i in stale}
            checked = request("getProfiles", {"actors": sorted(ids)})
            for k in ids:
                entries.pop(k)
            batch.extend(i for i in checked if isinstance(i, dict) and i.get("did") in ids)
        budget = 6
        for row in batch:
            candidate = account(row) if isinstance(row, dict) else None
            if not candidate:
                continue
            did = candidate["id"]
            prev = entries.get(did) or before.get(did, {})
            image = prev.get("image", "") if prev.get("avatar") == candidate["avatar"] else ""
            if image and not visuals.cached_path(image):
                image = ""
            if candidate["avatar"] and not image and budget > 0:
                budget -= 1
                cached = visuals._cache_candidate(candidate["avatar"], False, set(), owner=did)
                image = cached[0] if cached else ""
            entries[did] = dict(candidate, image=image, seen=now, first=prev.get("first", now))
            changed += int(not prev)
        # Backfill accounts left out by the previous image budget before re-querying them.
        for item in sorted(entries.values(), key=lambda entry: entry.get("tried", 0)):
            if not budget or getattr(visuals, "_stop", None) and visuals._stop.is_set():
                break
            if not item["avatar"] or item["image"] or item["seen"] == now:
                continue
            budget -= 1
            item = entries[item["id"]] = dict(item, tried=now)
            cached = visuals._cache_candidate(item["avatar"], False, set(), owner=item["id"])
            item["image"] = cached[0] if cached else ""
        step += 1
    except (OSError, ValueError, httpx.HTTPError, TypeError):
        failed = 1
        entries = before
        cursors.pop(QUERIES[index], None)
        step += 1
    with db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not get(conn, ENABLED, False) or get(conn, INDEX, {}) != old:
            return {"state": "superseded"}
        put(conn, INDEX, dict(step=step, attempt=now, failed=failed, cursors=cursors,
                              entries=sorted(entries.values(), key=lambda i: -i["seen"])[:300]))
    return {"state": "failed" if failed else "updated", "added": 0 if failed else changed}
