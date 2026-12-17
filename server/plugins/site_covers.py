"""Local administrator approvals for public, image-only origins.

Separate from the publisher's signed record. A preview visits only the accepted
directory. No generic proxy, manually typed host, or URL in persistent state.
"""
from __future__ import annotations

import copy
import secrets
import time
from urllib.parse import urlsplit

from server.db.connection import utc_now_iso
from server.plugins.site_adapters import DEFAULTS, SiteError, builtin, expect, origin_allowed
from server.plugins.site_updates import digest

_LIMIT = 4
_TTL = 600


def _definition(site, entry):
    if not site.startswith("drama."):
        return None
    active = entry.get("active")
    rule = active["plugin"] if active else builtin(site) if site in DEFAULTS else None
    if not rule:
        return None
    return dict(rule, origin=entry.get("address") or rule["origin"])


def validate(site, entry):
    """Permissions never follow a renamed, replaced or removed adapter."""
    extra = entry.get("extra_images")
    spec = _definition(site, entry)
    if not (spec and isinstance(extra, list) and 0 < len(extra) <= _LIMIT
            and all(origin_allowed(h) for h in extra) and len(set(extra)) == len(extra)
            and entry.get("image_version") == digest(spec)):
        entry.pop("extra_images", None)
        entry.pop("image_version", None)


def description(site, entry):
    if not _definition(site, entry):
        return {}
    return {"approved_covers": list(entry.get("extra_images", ()))}


def effective(site, entry):
    spec = _definition(site, entry)
    allowed = [*spec["board"].get("cover_origins", ()), *entry.get("extra_images", ())]
    return dict(spec, board=dict(spec["board"], cover_origins=list(dict.fromkeys(allowed))))


def _scan(router, site, spec):
    from server.ingest import drama_catalog as catalog

    suggestions = {}
    try:
        with catalog.using({site: spec}):
            data = catalog._fetch(router, spec["origin"] + spec["board"]["path"])
            catalog.parse_board(site[6:], data, suggestions=suggestions)
    except Exception:
        raise SiteError("暂时读不到这个来源的公开目录。已保留现有设置，请稍后再检查。") from None
    return suggestions


def _probe(router, home, origin, url):
    from server.ingest import drama_art

    try:
        link = urlsplit(url)
        if link.scheme != "https" or "https://" + link.netloc != origin or link.fragment or link.query:
            raise ValueError
        code, _, raw = drama_art.public_fetch(
            router, url, limit=drama_art._LIMIT, timeout=5, follow_redirects=False,
            headers={"User-Agent": "AVera/0.3", "Accept": "image/webp,image/jpeg,image/png",
                     "Referer": home + "/"},
        )
        if code != 200:
            raise ValueError
        drama_art._decode(raw)
    except Exception:
        raise SiteError(f"{origin[8:]} 没有返回可用图片。这次没有增加图源，可只选其他域名重试。") from None


def _write(rules, site, current, origins):
    entry = dict(current, active=current.get("active"), changed_at=utc_now_iso(), base=secrets.token_hex(12))
    if origins:
        entry.update(image_version=digest(_definition(site, current)), extra_images=sorted(origins))
    else:
        entry.pop("extra_images", None)
        entry.pop("image_version", None)
    state = copy.deepcopy(rules._state)
    state["sites"][site] = entry
    # No directory rewrite, publisher change or invalidation of personal follows.
    rules._commit(state, site, images_only=True)
    rules._trials.pop(site, None)


def manage(rules, uid, site, base, action, origins, receipt):
    identity = (uid, site)
    with rules.lock:
        entry = rules._check_base(site, base)
        expect(_definition(site, entry), "该站点没有短剧目录。")
        extra = set(entry.get("extra_images", ()))
        expect(isinstance(origins, list) and len(origins) <= _LIMIT
               and all(origin_allowed(o) for o in origins) and len(origins) == len(set(origins)))
        requested = set(origins)
        if action == "remove":
            expect(requested and requested <= extra and not receipt, "图源已有变化，请刷新后核对。")
            _write(rules, site, entry, extra - requested)
            return "已撤回所选图片域名，保留已有封面和追更记录。", None
        expect(not entry.get("paused"), "这个来源已暂停，没有访问外站。")
        spec = effective(site, entry)
        now = time.monotonic()
        rules._cover_trials = {k: v for k, v in rules._cover_trials.items() if now < v[0]}
        if action == "scan":
            expect(not origins and not receipt)
            rules._cover_trials.pop(identity, None)
        else:
            check = rules._cover_trials.get(identity)
            expect(action == "allow" and check and check[1] == base and receipt == check[2]
                   and requested and requested <= check[3], "图源检查已变化或过期，请重新检查。")
            expect(len(extra | requested) <= _LIMIT, "每站最多额外允许四个图片域名。可先撤回不再使用的域名。")
    # No network call holds the settings lock. Re-read the public page so the
    # receipt never stores a sample URL, signature query or private article.
    offers = _scan(rules.router, site, spec)
    with rules.lock:
        rules._check_base(site, base)
        if action == "scan":
            if not offers:
                return "当前公开目录未发现需要额外允许的图片域名。", None
            token = secrets.token_hex(16)
            if len(rules._cover_trials) >= 64:
                rules._cover_trials.pop(next(iter(rules._cover_trials)))
            rules._cover_trials[identity] = (time.monotonic() + _TTL, base, token, set(offers))
            choices = [dict(origin=h, count=len(v)) for h, v in sorted(offers.items())]
            return "只检查了来源目录，尚未访问新的图片域名。", dict(
                id=site, base=base, receipt=token, candidates=choices)
        expect(requested <= offers.keys(), "目录已变化，请重新检查图源。")
    for origin in origins:
        with rules.lock:
            rules._check_base(site, base)
            expect(rules._cover_trials.get(identity) is check and time.monotonic() < check[0],
                   "检查已过期，请重新检查图源。")
        _probe(rules.router, spec["origin"], origin, next(iter(offers[origin].values())))
    with rules.lock:
        current = rules._check_base(site, base)
        expect(rules._cover_trials.get(identity) is check and time.monotonic() < check[0],
               "检查已过期，请重新检查图源。")
        _write(rules, site, current, extra | requested)
    return "试读通过，已仅为这个来源增加图片域名。可回到热门短剧补封面。", None
