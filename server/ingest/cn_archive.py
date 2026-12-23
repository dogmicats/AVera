"""Opt-in, bounded X archive reader. Never send a local name or query to a source."""
import hashlib
import json
import re
import time
from collections import Counter
from urllib.parse import parse_qs, urlsplit

import httpx

from server.ingest.cn_directory import eligible, get, put

INDEX = "cn_x_archive_v1"
ENABLED = "cn_x_archive_enabled"
URL = "https://raw.githubusercontent.com/ethanaicode/nv-pu-sa/HEAD/archive.json"
CDN = "https://img.boomboom.nyc.mn/"
HANDLE = re.compile(r"[A-Za-z0-9_]{1,15}")
MAX_IMAGES = 8


def accounts(raw):
    if not isinstance(raw, list) or not raw or len(raw) > 5000:
        raise ValueError("archive unavailable")
    rows = [row for row in raw if isinstance(row, dict)]
    ids = Counter(str(row.get("id")) for row in rows)
    handles = Counter(str(row.get("screen_name")).casefold() for row in rows)
    for row in rows:
        sid = str(row.get("id"))
        handle = str(row.get("screen_name") or "")
        name = str(row.get("name") or "").strip()
        if (not re.fullmatch(r"[1-9][0-9]{2,19}", sid) or ids[sid] != 1
                or not HANDLE.fullmatch(handle) or handles[handle.casefold()] != 1
                or row.get("is_suspended", 1) != 0 or row.get("is_blocked", 1) != 0
                or not name or len(name) > 80 or not eligible(name+" "+str(row.get("description","")))):
            continue
        # No proxy target or absolute URL from untrusted JSON is ever followed.
        path = str(row.get("avatar_url") or "")
        if not path.startswith("/api/media?") or len(path) > 128:
            continue
        keys = parse_qs(urlsplit(path).query)
        expected = "avatars/" + handle + "_400x400.jpg"
        if keys != {"key": [expected]}:
            continue
        yield dict(id="x:"+sid, handle=handle, name=name, avatar=CDN+expected,
                   date=str(row.get("backed_up_at") or "")[:10])


def link(row, entry):
    """Candidate selection is local. A nickname can only nominate a picture for proof."""
    name = row["canonical_name"].strip().casefold()
    handle = entry["handle"].casefold()
    handles = {s.strip().lstrip("@").casefold() for s in json.loads(row["handles_json"]) if isinstance(s,str)}
    if handles and handle not in handles:
        return ""
    if row["kind"] == "twitter_creator" and handles == {handle} and name == entry["name"].casefold():
        return "account"
    if name == entry["name"].casefold() or handle in handles:
        return "compare"
    return ""


def prove(visuals, row, entry, image):
    from server.domains.creator_visuals import ASSET_PREFIX, qualified_image, _owner_prefix
    if not link(row, entry) or not qualified_image(image, entry["id"]):
        return False
    if link(row, entry) == "account":
        return True
    # c3's filename is not identity evidence. Require an independently attributed
    # copy with exactly the same normalized bytes, never similarity or a face score.
    cached = visuals.cached_path(image)
    if not cached:
        return False
    for url in [row["avatar_url"], *json.loads(row["preview_images_json"])]:
        if not isinstance(url, str) or not url.startswith(ASSET_PREFIX+"c3"+_owner_prefix(row["canonical_key"])[2:]):
            continue
        local = visuals.cached_path(url)
        if local and local.stat().st_size <= 2_000_000 and local.read_bytes() == cached.read_bytes():
            return True
    return False


def revision(row):
    return hashlib.sha256(json.dumps([row[k] for k in ("canonical_key", "canonical_name", "handles_json",
        "kind", "avatar_url", "preview_images_json")],ensure_ascii=False).encode()).hexdigest()


def image_map(conn, visuals, profiles):
    if not visuals or not get(conn, ENABLED, False):
        return {}
    from server.domains.creator_visuals import qualified_image
    state = get(conn, INDEX, {})
    if state.get("success", 0) < time.time()-7*86400:
        return {}
    live = {entry["id"]:entry for entry in state.get("entries", [])}
    result = {}
    for p in profiles:
        owner = p["canonical_key"]
        proof = state.get("proofs", {}).get(owner)
        if not proof or p["kind"] == "cn_studio" or p["avatar_url"].startswith("/api/v1/creators/discover/asset/c5"):
            continue
        item = live.get(proof["id"])
        if not item or not qualified_image(item["image"], item["id"]) or not visuals.cached_path(item["image"]):
            continue
        row = conn.execute("SELECT * FROM creator_discover_entries WHERE canonical_key=? AND dismissed=0", (owner,)).fetchone()
        if row and revision(row) == proof["revision"]:
            result[owner] = item["image"]
    return result


def refresh(db, visuals, *, clock=time.time, stop=lambda: False):
    now = int(clock())
    with db.user_db() as conn:
        old = get(conn, INDEX, {})
        if not get(conn, ENABLED, False) or not visuals or stop():
            return {"state":"off"}
        if now-old.get("attempt", 0) < 3600:
            return {"state":"cooldown"}
        people = conn.execute("SELECT * FROM creator_discover_entries WHERE dismissed=0 AND kind IN "
                              "('cn_selfie','onlyfans','twitter_creator')").fetchall()
    state = dict(old, attempt=now, failed=True)
    retry = {key: deadline for key, deadline in old.get("retry", {}).items() if deadline > now}
    try:
        status, _, body = visuals._fetch(URL, 4*1024*1024)
        if status != 200:
            raise ValueError("no archive")
        valid = list(accounts(json.loads(body)))
        if not valid:
            raise ValueError("empty archive")
        previous = {r["id"]:r for r in old.get("entries", [])}
        matches = {}
        for row in people:
            if visuals._locked(row):
                continue
            found = [entry for entry in valid if link(row, entry)]
            if len(found) == 1:
                matches.setdefault(found[0]["id"], []).append(row)
        valid.sort(key=lambda entry: (entry["id"] not in matches, entry["id"] in retry,
                                      previous.get(entry["id"], {}).get("checked", 0)))
        saved, proofs, budget = [], {}, MAX_IMAGES
        for entry in valid:
            if not budget and entry["id"] not in previous:
                continue
            if stop():
                return {"state":"paused"}
            prior = previous.get(entry["id"], {})
            image = prior.get("image","") if entry["avatar"] == prior.get("avatar") else ""
            if image and not visuals.cached_path(image):
                image = ""
            checked = prior.get("checked", 0)
            if budget and entry["id"] not in retry and (not image or checked < now - 7*86400):
                with db.user_db() as conn:
                    if not get(conn, ENABLED, False):
                        return {"state":"off"}
                budget -= 1
                result = visuals._cache_candidate(entry["avatar"], False, set(), owner=entry["id"])
                if result:
                    checked, image = now, result[0]
                else:
                    retry[entry["id"]] = now + 86400
            if not image:
                continue
            saved.append(dict(entry, image=image, checked=checked))
            linked = matches.get(entry["id"], [])
            if len(linked)==1 and prove(visuals, linked[0], entry, image):
                row=linked[0]
                proofs[row["canonical_key"]]=dict(id=entry["id"], revision=revision(row))
            if len(saved) >= 180:
                break
        state.update(success=now, entries=saved, proofs=proofs, failed=not saved,
                     matched=len(matches), retry=dict(list(retry.items())[-256:]))
    except (ValueError, OSError, TypeError, httpx.HTTPError):
        state["failed"] = True
    with db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not get(conn, ENABLED, False) or old != get(conn, INDEX, {}):
            return {"state":"superseded"}
        put(conn, INDEX, state)
    return {"state":"failed" if state["failed"] else "updated", "images":len(state.get("entries", [])),
            "matched":state.get("matched",0), "confirmed":len(state.get("proofs", {}))}
