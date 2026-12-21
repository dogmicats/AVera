"""Opt-in public avatar refresh. Never turn a private name, alias or URL into a request."""
import json
import re
import time
from collections import defaultdict
from urllib.parse import urlsplit

import httpx

from server.ingest import cn_archive, creator_public
from server.ingest.cn_directory import eligible, get, put

INDEX = "cn_verified_profiles_v1"
ENABLED = "cn_verified_profiles_enabled"
DAY = 86400
# Audited public accounts for bundled profiles. A rename, ID change or
# different linked account invalidates the binding even if the photo survives.
# (X handle, X numeric ID, optional Fansly handle, Fansly numeric ID)
PUBLIC = {
    "HongKongDoll": ("HongKong_Doll", "1332890594604064768", "hongkongdoll", "285562328907259904"),
    "KittyXkum": ("kittyxkum", "936815461303508992", "kittyxkum", "228759611916681216"),
    # Public profile cross-checks: reciprocal link, secondary profile pointing
    # at the principal account, studio affiliation, or historical handle + alias.
    "桥本香菜": ("qiobnxingcai", "1585222046904365056", "", ""),
    "米娜学姐": ("Minaxuejie", "1540453695497846784", "", ""),
    "锅锅酱": ("guoguojiangMM", "1521388559088844801", "", ""),
    "周于希": ("zhouyuxi_77", "1240629522375925760", "", ""),
    "饼干姐姐": ("FortuneCutie00", "1622092931531444225", "", ""),
    "辛尤里": ("yui_xin_tw", "979202769297989632", "", ""),
}


def _candidates(conn):
    from server.domains.creator_trends_live import _extract_creator_from_release
    from server.domains.creators import load_cn_creators_seed
    seeds = {s["canonical_name"]: s for s in load_cn_creators_seed()}
    releases = defaultdict(set)
    for item in creator_public.recent(conn):
        title = item["title"]
        sources = set(re.findall(r"(?<![a-z])(fansly|onlyfans)(?![a-z])", title.lower()))
        if not eligible(title) or len(sources) != 1:
            continue
        name, _, kind, platform = _extract_creator_from_release(title, "cn_selfie", "")
        if (kind == "onlyfans" and platform.lower() in sources
                and re.fullmatch(r"[a-zA-Z0-9_]{4,30}", name or "")):
            releases[platform.lower(), name.lower()].add(item["hash"].lower())
    for row in conn.execute("SELECT * FROM creator_discover_entries WHERE dismissed=0 "
                            "AND kind IN ('onlyfans','twitter_creator','cn_selfie')"):
        name = row["canonical_name"]
        seed = seeds.get(name)
        handles = json.loads(row["handles_json"])
        if (row["source_kind"] == "curated" and not row["source_plugin"] and seed and name in PUBLIC
                and row["kind"] == seed["kind"] and row["platform"] == seed["platform"]
                and handles == seed["handles"]):
            yield row, PUBLIC[name]
        elif (row["source_kind"] == "live_trend" and row["source_plugin"] == "builtin_live_trends"
              and row["kind"] == "onlyfans" and len(releases.get((row["platform"].lower(), name.lower()), ())) >= 2
              and all(h.lower().lstrip("@") == name.lower() for h in handles)):
            handle = name.lower()
            if row["platform"].lower() == "fansly":
                yield row, (handle, "", handle, "")
            elif len(handle) <= 15:
                yield row, (handle, "", "", "")


class Conflict(ValueError):
    """A negative identity assertion must not be treated as a network failure."""


def _request(service, url):
    status, _, raw = service._fetch(url, 512 * 1024)
    # FxEmbed can return a transient 404 for a known public account. A
    # positively conflicting ID or a protected profile is never retried.
    if status == 410 or (status == 404 and not url.startswith("https://api.fxtwitter.com/")):
        raise Conflict()
    if status != 200:
        raise ValueError()
    return json.loads(raw)


def _fansly(service, handle, expected, social):
    result = _request(service, "https://api.fansly.com/api/v1/account?usernames=" + handle)
    if result.get("success") is not True:
        raise ValueError()
    rows = result["response"]
    if len(rows) != 1:
        raise Conflict()
    user = rows[0]
    uid = str(user["id"])
    links = {s["handle"].lower().lstrip("@") for s in user.get("profileSocials") or []
             if str(s.get("providerId")) == "1"}
    if (user["username"].lower() != handle or user["statusId"] != 3 or links != {social.lower()}
            or not re.fullmatch(r"[1-9]\d{4,19}", uid) or expected and uid != expected):
        raise Conflict()
    avatar = user.get("avatar") or {}
    aid = str(avatar.get("id", ""))
    if (str(avatar.get("accountId")) != uid or not re.fullmatch(r"[1-9]\d{4,19}", aid)
            or avatar.get("type") != 1 or avatar.get("status") != 1):
        raise Conflict()
    for loc in avatar["locations"]:
        url = loc["location"]
        parsed = urlsplit(url)
        if (parsed.scheme == "https" and re.fullmatch(r"cdn\d+\.fansly\.com", parsed.netloc)
                and re.fullmatch(rf"/{uid}/{aid}\.(jpg|png|webp|jpeg)", parsed.path)):
            return "fansly:" + uid, url
    raise Conflict()


def _twitter(service, handle, expected, name, *, backup=False):
    if backup:
        user = _request(service, "https://api.vxtwitter.com/" + handle)
        if not expected or not time.time() - 7 * DAY <= int(user["fetched_on"]) <= time.time() + 60:
            raise ValueError()
        user = dict(user, avatar_url=user["profile_image_url"])
    else:
        user = _request(service, "https://api.fxtwitter.com/" + handle)["user"]
    uid = str(user["id"])
    if not expected:
        # An OnlyFans mention is not evidence of a same-named X account.
        # Require a canonical link in the public profile, not a link in post text.
        backlink = (user.get("website") or {}).get("url") or ""
        if not re.fullmatch(r"https://(?:www\.)?onlyfans\.com/" + re.escape(handle) + r"/?", backlink.lower()):
            raise Conflict()
    if (not re.fullmatch(r"[1-9]\d{4,19}", uid) or (expected and uid != expected)
            or user["screen_name"].lower() != handle.lower()
            or user.get("protected") is not False
            or (not name.isascii() and name not in user.get("name", ""))):
        raise Conflict()
    url = user["avatar_url"]
    if not re.fullmatch(r"https://pbs\.twimg\.com/profile_images/\d+/[A-Za-z0-9_-]+\.(jpg|png|jpeg|webp)", url):
        raise Conflict()
    return "x:" + uid, re.sub(r"_normal\.", "_400x400.", url)


def _rev(row):
    return [cn_archive.revision(row), row["source_kind"], row["source_plugin"], row["platform"]]


def image_map(conn, visuals, profiles):
    from server.domains.creator_visuals import qualified_image
    result = cn_archive.image_map(conn, visuals, profiles)
    if not visuals or not get(conn, ENABLED, False):
        return result
    keys = {p["canonical_key"] for p in profiles}
    for e in get(conn, INDEX, {}).get("entries", []):
        key = e["key"]
        if key not in keys or e["checked"] < time.time() - 7 * DAY:
            continue
        row = conn.execute("SELECT * FROM creator_discover_entries WHERE canonical_key=? AND dismissed=0",
                           (key,)).fetchone()
        if (row and not visuals._locked(row) and _rev(row) == e["rev"]
                and qualified_image(e["image"], e["account"]) and visuals.cached_path(e["image"])):
            result[key] = e["image"]
    return result


def refresh(db, visuals, *, clock=time.time, stop=lambda: False):
    now = int(clock())
    with db.user_db() as conn:
        if not get(conn, ENABLED, False) or not visuals:
            return {"state": "off"}
        old = get(conn, INDEX, {})
        if now - old.get("attempt", 0) < 3600:
            return {"state": "cooldown"}
        targets = {r["canonical_key"]: (r, ids) for r, ids in _candidates(conn) if not visuals._locked(r)}
    # Keep a bounded account pin when a dynamic username disappears or changes
    # hands. An expired picture is never evidence of a new owner.
    pins = dict(old.get("pins", {}))
    saved = {e["key"]: e for e in old.get("entries", [])
             if e["key"] in targets and e["rev"] == _rev(targets[e["key"]][0])}
    retry = {k: v for k, v in old.get("retry", {}).items() if k in targets and v > now}
    budget = 12
    # Get new accounts through the budget before renewing last day's successes.
    order = sorted(targets, key=lambda k: (old.get("retry", {}).get(k, 0) or saved.get(k, {}).get("checked", 0)))
    for key in order:
        row, (x, xid, fan, fid) = targets[key]
        previous = saved.get(key, {})
        if key in retry or (previous and now - previous["checked"] < DAY and visuals.cached_path(previous["image"])):
            continue
        if not budget:
            break
        budget -= 1
        retry[key] = now + DAY
        sources = ["fansly"] if fan else []
        if xid or not fan:
            sources.append("x")
        if xid:
            sources.append("vx")
        for source in sources:
            if stop():
                return {"state": "paused"}
            with db.user_db() as conn:
                if not get(conn, ENABLED, False):
                    return {"state": "off"}
            try:
                account, url = (_fansly(visuals, fan, fid, x) if source == "fansly"
                                else _twitter(visuals, x, xid, row["canonical_name"], backup=source == "vx"))
                if not xid and pins.get(key, account) != account:
                    raise Conflict()
                if stop():
                    return {"state": "paused"}
                with db.user_db() as conn:
                    if not get(conn, ENABLED, False):
                        return {"state": "off"}
                photo = visuals._cache_candidate(url, False, set(), owner=account)
                if photo:
                    if not xid:
                        pins[key] = account
                    saved[key] = dict(key=key, rev=_rev(row), account=account, image=photo[0], checked=now)
                    retry.pop(key)
                    break
            except Conflict:
                saved.pop(key, None)
                break
            except (ValueError, IndexError, OSError, TypeError, AttributeError, KeyError, httpx.HTTPError):
                continue
    if stop():
        return {"state": "paused"}
    with db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not get(conn, ENABLED, False) or get(conn, INDEX, {}) != old:
            return {"state": "superseded"}
        current = {r["canonical_key"]: _rev(r) for r, _ in _candidates(conn) if not visuals._locked(r)}
        entries = [e for k, e in saved.items() if current.get(k) == e["rev"] and e["checked"] >= now - 7 * DAY]
        put(conn, INDEX, dict(attempt=now, entries=entries[:200], retry=retry,
                              pins=dict(list(pins.items())[-600:])))
    return {"state": "updated", "candidates": len(targets), "confirmed": len(entries[:200])}
