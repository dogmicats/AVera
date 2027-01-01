"""One failed collection card. No discovery, polling, metadata writes or image downloads."""
import json
import re
import threading
import weakref
from typing import NamedTuple

import httpx

from server.ai.radar_catalogue import avbase_thumbnails, public_alternatives
from server.ai.radar_gaps import offline_cards, selection
from server.ai.vision import public_fetch
from server.cache import TTLCache
from server.ingest import work_cards
from server.plugins.site_adapters import sites
from server.scraper.adapters import AVBaseAdapter


_attempts = TTLCache(30, 128)
_slots = threading.BoundedSemaphore(2)


class _Proof(NamedTuple):
    released: str
    originals: tuple
    avbase: bool
    local: tuple
    had_art: bool
    shown: tuple
    offline_card: bool


class _Busy(Exception):
    """No provider request was made. A busy slot is not a negative result."""


def _refs(key, data):
    if not isinstance(data, dict) or any(data.get(f) not in (None, "", key) for f in ("canonical_key", "number")):
        return []
    values = [data.get(f) for f in ("cover", "cover_url", "poster_url", "fanart_url")]
    for field in ("stills", "cover_alternatives", "extrafanart"):
        if isinstance(data.get(field), list):
            values.extend(data[field][:12])
    return public_alternatives(key, values)


def _card_refs(key, data, *, alert):
    """Only fields actually presented by the alert or the actor collection."""
    if any(data.get(f) not in (None, "", key) for f in ("canonical_key", "number")):
        return []
    values = [data.get("cover_url")] if alert else [data.get("cover"), data.get("poster_url")]
    if isinstance(data.get("stills"), list):
        values.extend(data["stills"][:12])
    urls = public_alternatives(key, values)
    if not alert:
        urls.extend(public_alternatives(key, data.get("cover_alternatives"), urls))
    return urls


def _consistent(data, name, released):
    actors = data.get("actors")
    return ((not data.get("release_date") or data["release_date"] == released)
            and (not actors or (isinstance(actors, list) and name in actors)))


def attach_alert_alternatives(ctx, uid, cards, *, compact):
    """One local lookup for the selected alerts. Never borrow another actor's art."""
    targets = {(c["actor_key"], c["canonical_key"]): c for c in cards
               if c.get("kind") == "actor" and not c.get("owned") and not c.get("is_noise")
               and c.get("release_date") and c["canonical_key"] == c.get("number")}
    if not targets:
        return
    with ctx.db.user_db() as conn:
        matches = conn.execute(
            "SELECT m.target,m.number,m.data_json,i.meta_json,json_extract(j.value,'$[2]') FROM json_each(?) j "
            "CROSS JOIN radar_card_media m ON m.user_id=? AND m.target=json_extract(j.value,'$[0]') "
            "AND m.number=json_extract(j.value,'$[1]') "
            "JOIN radar_items i ON i.user_id=m.user_id AND i.kind='actor' AND i.actor_key=m.target "
            "AND i.canonical_key=m.number AND i.state!='ignored' "
            "JOIN radar_follows f ON f.user_id=m.user_id AND f.actor_key=m.target "
            "JOIN users u ON u.id=m.user_id AND u.is_disabled=0 "
            "WHERE EXISTS (SELECT 1 FROM radar_catalogue r WHERE r.user_id=m.user_id AND r.target=m.target "
            "AND r.number=m.number AND r.folded=0 AND r.released=json_extract(j.value,'$[2]')) "
            "AND NOT EXISTS (SELECT 1 FROM personal_hidden_metadata WHERE user_id=m.user_id "
            "AND canonical_key=m.number)",
            (json.dumps([(a, k, c["release_date"]) for (a, k), c in targets.items()]), uid),
        ).fetchall()
    if not matches:
        return
    denied = work_cards.denied_keys(ctx.db, uid)
    for name, key, raw, source, released in matches:
        card = targets[name, key]
        if key in denied or card.get("cover_alternatives"):
            continue
        alert, media = work_cards.loads(source), work_cards.loads(raw)
        if (alert.get("release_date") != released or not _consistent(alert, name, released)
                or not _consistent(media, name, released)):
            continue
        shown = _card_refs(key, alert, alert=True)
        variants = _card_refs(key, media, alert=False)
        current = [card.get("cover"), *card.get("stills", ())]
        actual = (set(public_alternatives(key, current)) if compact else
                  {url for url in shown if ctx.public_image_url(url) in current})
        if not actual.intersection(shown, variants):
            continue
        extra = public_alternatives(key, variants, shown)
        if extra:
            card["cover_alternatives"] = extra if compact else [ctx.public_image_url(url) for url in extra]


def _proof(db, uid, name, key, index=None):
    # The request contains no URLs. Obtain both the identity and the failed
    # product's original URLs from the account's current, visible collection.
    if not name or len(name) > 180 or not re.fullmatch(r"[A-Z0-9]{2,12}-[0-9]{2,6}", key):
        raise LookupError
    with db.user_db() as conn:
        conn.execute("BEGIN")
        args = (uid, name, key)
        if not conn.execute(
                "SELECT 1 FROM radar_follows f JOIN users u ON f.user_id=u.id "
                "WHERE f.user_id=? AND f.actor_key=? AND u.is_disabled=0 AND NOT EXISTS "
                "(SELECT 1 FROM personal_hidden_metadata WHERE user_id=f.user_id AND canonical_key=?)", args).fetchone():
            raise LookupError
        row = next((it for it in selection(db, uid, name, conn)["items"] if it["number"] == key), None)
        if not row or row["state"] not in ("history", "recent") or row["owned"] or not row["released"]:
            raise LookupError
        released = row["released"]
        avbase = conn.execute(
            "SELECT 1 FROM radar_catalogue WHERE user_id=? AND target=? AND number=? "
            "AND site='avbase' AND folded=0 AND released=?", (*args, released)).fetchone()
        existing = conn.execute(
            "SELECT data_json,0 FROM radar_card_media WHERE user_id=? AND target=? AND number=? "
            "UNION ALL SELECT meta_json,1 FROM radar_items WHERE user_id=? AND actor_key=? "
            "AND canonical_key=? AND kind='actor' AND state!='ignored'", (*args, *args))
        known, other = set(), []
        for raw, alert in existing:
            data = work_cards.loads(raw)
            if not _consistent(data, name, released):
                continue
            refs = _card_refs(key, data, alert=alert)
            if refs:
                known.update(refs)
                other.extend(url for url in _refs(key, data) if url not in refs)
        shown = set(known)
        had_art = bool(known)
        for raw, in conn.execute(
                "SELECT fields_json FROM personal_works WHERE user_id=? AND canonical_key=? "
                "UNION ALL SELECT data_json FROM work_review_cache WHERE user_id=? AND canonical_key=?",
                (uid, key, uid, key)):
            data = work_cards.loads(raw)
            had_art |= any(bool(data.get(field)) for field in ("cover", "poster_url", "stills"))
            # These may suppress repeats, never authorize a provider or sign private art.
            shown.update(_card_refs(key, {k: data.get(k) for k in ("cover", "poster_url", "stills")}, alert=False))

        # A second followed actor can have an older, richer snapshot of this
        # product. Require the same date and at least one identical photo.
        for raw, in conn.execute(
                "SELECT m.data_json FROM radar_card_media m JOIN radar_follows f "
                "ON f.user_id=m.user_id AND f.actor_key=m.target "
                "WHERE m.user_id=? AND m.target<>? AND m.number=? AND EXISTS "
                "(SELECT 1 FROM radar_catalogue r WHERE r.user_id=m.user_id AND r.target=m.target "
                "AND r.number=m.number AND r.folded=0 AND r.released=?) ORDER BY m.target LIMIT 12",
                (*args, released)):
            urls = _refs(key, work_cards.loads(raw))
            if known.intersection(urls):
                other.extend(urls)
        for raw, in conn.execute(
                "SELECT meta_json FROM subscription_pool_items WHERE user_id=? AND canonical_key=? "
                "AND decision NOT IN ('tombstoned','skipped') LIMIT 12", (uid, key)):
            data = work_cards.loads(raw)
            if not _consistent(data, name, released):
                continue
            urls = _refs(key, data)
            if known.intersection(urls):
                other.extend(urls)
    if key in work_cards.denied_keys(db, uid):
        raise LookupError
    projected = None
    if index and "r18dev_local" in row.get("sources", ()):
        projected = offline_cards(index, [row], set()).get(key)
        if projected:
            shown.update(filter(None, (projected["cover"], projected.get("thumbnail"), *projected["stills"])))
    return _Proof(released, tuple(sorted(known)), bool(avbase),
                  tuple(public_alternatives(key, other, shown)), had_art or bool(shown),
                  tuple(sorted(shown)), bool(projected))


def _offline(index, key, name, proof):
    # A locally installed index can be newer than the actor's last sync.
    # card_records requires the exact, unambiguous code before lookup can
    # consider spelling variants. Confirm the hydrated identity separately.
    if not index.ready or (not proof.offline_card and not index.card_records([key]).get(key)):
        return []
    item = index.lookup(key)
    if (not item or item.get("dvd_id") != key or item.get("release_date") != proof.released
            or not any(isinstance(a, dict) and a.get("name_kanji") == name for a in item.get("actresses", ()))):
        return []
    refs = [item.get("jacket_full_url"), item.get("jacket_thumb_url")]
    refs.extend(s.get("image_full") for s in item.get("gallery", ()) if isinstance(s, dict))
    return public_alternatives(key, refs, proof.shown)


def _page(ctx, key):
    adapter = ctx.scraper._adapters.get("avbase")
    if not (adapter and adapter.is_enabled() and adapter.applies_to(key)
            and ctx.scraper.breaker.is_available("avbase") and ctx.search_curate._provider_ok("avbase")):
        return ""
    view = sites(ctx.db)
    origin = view.origin("avbase")
    config = adapter.source_config()
    if (not origin.startswith("https://") or origin not in config.get("domains", ())
            or config.get("channel", "scraper_proxy") != "scraper_proxy"):
        return ""
    return view.url("avbase", origin + "/works/" + key)


def _matches(record, key, name, released):
    return bool(record and record.number == key and record.canonical_key == key and record.source_id == "avbase"
                and record.release_date == released and name in record.actors)


def _product_urls(body, page, key, name, proof):
    from server.ai.search_and_curate import _norm_number
    match = re.search(r"""<script\b[^>]*\bid=["']__NEXT_DATA__["'][^>]*>(.*?)</script>""", body, re.S)
    if not match:
        return []
    work = json.loads(match[1])["props"]["pageProps"]["work"]
    if not isinstance(work, dict) or _norm_number(work.get("work_id")) != key:
        return []
    record = AVBaseAdapter.from_work(key, work, page)
    if not _matches(record, key, name, proof.released):
        return []
    # Never borrow the preferred edition of a different product. The same
    # package must still explicitly supply one of this card's original URLs.
    for product in (work.get("products") or [work])[:12]:
        if not isinstance(product, dict) or (product.get("work_id") and _norm_number(product["work_id"]) != key):
            continue
        candidates = [product.get("image_url") or product.get("thumbnail_url")]
        for sample in (product.get("sample_image_urls") or [])[:8]:
            candidates.append((sample.get("l") or sample.get("s")) if isinstance(sample, dict) else sample)
        large = public_alternatives(key, candidates)
        if set(large).intersection(proof.originals):
            urls = public_alternatives(key, [*avbase_thumbnails(key, product), *large], proof.shown)
            if urls:
                return urls
    return []


def _lookup(ctx, page, key, name, proof):
    if not _slots.acquire(blocking=False):
        raise _Busy
    try:
        # Use the existing guarded public reader. The sole outbound identifier
        # is the exact work number already supplied by this configured source.
        status, _, body = public_fetch(ctx.search_curate.proxy_router, page, timeout=8,
                                       limit=4 << 20, follow_redirects=False)
        if status != 200:
            return []
        return _product_urls(body.decode("utf-8"), page, key, name, proof)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError, OSError, httpx.HTTPError):
        return []
    finally:
        _slots.release()


def recover(ctx, uid, name, key):
    proof = _proof(ctx.db, uid, name, key, ctx.scraper.r18)
    urls = public_alternatives(key, [*proof.local, *_offline(ctx.scraper.r18, key, name, proof)], proof.shown)
    page = ""
    if not urls and proof.avbase and proof.originals and (page := _page(ctx, key)):
        record = ctx.scraper._get_cached_raw("avbase", key)
        if _matches(record, key, name, proof.released) and record.source_url == page:
            existing = _refs(key, vars(record))
            if set(existing).intersection(proof.originals):
                urls = public_alternatives(key, existing, proof.shown)
        if not urls:
            try:
                urls = _attempts.get_or_create((weakref.ref(ctx.db), uid, name, key, page),
                                               lambda: _lookup(ctx, page, key, name, proof), version=proof)
            except _Busy:
                urls = []
    # Local and remote results both need current permission before signing.
    if urls or page:
        if _proof(ctx.db, uid, name, key, ctx.scraper.r18) != proof or (page and _page(ctx, key) != page):
            raise LookupError
    alternatives = [ctx.public_image_url(url) for url in urls]
    state = "candidates" if alternatives else ("unavailable" if proof.had_art else "missing")
    return {"ok": True, "state": state, "cover_alternatives": alternatives}
