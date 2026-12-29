"""Personal JAV previews. Only an explicit file match may create a library item."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any

from server.db.canonical import code_search_variants, normalize_number
from server.ingest.inventory import owned_condition
from server.ingest.pool import radar_paused
from server.scraper.normalizer import normalize_iso_date

_JAV = re.compile(
    r"(?:[A-Z]{1,9}-\d{2,6}|[0-9]{1,2}[A-Z]{2,7}-[0-9]{2,5}|[0-9]{3}[A-Z]{2,6}-?[0-9]{2,6}|FC2-PPV-\d{5,9}"
    r"|(?:1PONDO|CARIB|PACO|10MUSUME)-\d{6}-\d{2,4}|\d{6}[-_]\d{2,4})"
)
_EXCLUDED_PREFIXES = {"WSC", "BGM", "CR", "LEGACY", "LOCAL", "TEMP", "WEST"}
_SCALARS = ("title", "original_title", "plot", "studio", "series", "publisher", "director")


class ShelfUnavailable(LookupError):
    """A follow was removed or is outside the current account's scope."""


def number_key(value: Any) -> str:
    from server.ai.search_and_curate import base_work_number
    raw = base_work_number(str(value or "").strip().upper())
    # Some actor and release feeds omit the dash. Match the radar's normalization,
    # without accepting unrelated free text or converting private channel keys.
    raw = re.sub(r"^([A-Z]{1,8})([0-9]{2,5})$", r"\1-\2", raw)
    if not _JAV.fullmatch(raw) or raw.partition("-")[0] in _EXCLUDED_PREFIXES:
        return ""
    return normalize_number(raw)


def _decode(encoded, default):
    try:
        result = json.loads(encoded)
    except (ValueError, TypeError):
        return default
    return result if isinstance(result, type(default)) else default


def _text(value, limit=360):
    return value.strip()[:limit] if isinstance(value, str) else ""


def _strings(values, cap=48):
    if not isinstance(values, list):
        return []
    return list(dict.fromkeys(x for v in values if (x := _text(v, 100))))[:cap]


def _remote(raw):
    url = _text(raw, 4096)
    return url if url.startswith(("https://", "http://")) else ""


def _photos(values):
    if not isinstance(values, list):
        return []
    return list(dict.fromkeys(u for v in values if (u := _remote(v))))[:24]


def _seconds(value):
    try:
        n = int(value or 0)
        return n if 0 < n < 864000 else 0
    except (ValueError, TypeError, OverflowError):
        return 0


def _record(meta, *, clean_cover=_remote):
    from server.ingest.work_records import ranked_covers
    covers = ranked_covers(meta, clean_cover)
    return {
        **{k: _text(meta.get(k), 8000 if k == "plot" else 480) for k in _SCALARS},
        "release_date": normalize_iso_date(_text(meta.get("release_date"))),
        "runtime_sec": _seconds(meta.get("runtime_sec")) or _seconds(60 * _seconds(meta.get("runtime"))),
        "actors": _strings(meta.get("actors")),
        "tags": _strings(meta.get("tags")),
        "cover": covers[0] if covers else "",
        "stills": _photos(meta.get("stills") or meta.get("extrafanart")),
    }


def _combine(rows, number):
    data = _record({})
    for line in rows:
        for k, v in line.items():
            if k == "title" and number_key(v) == number:
                continue
            if not data.get(k) and v:
                data[k] = v
    data["title"] = data["title"] or number
    return data


def _selections(conn, uid, key=""):
    """Choose only active follows and explicit wishes, never undecided imports."""
    from server.ai.search_and_curate import detect_noise, radar_work_key
    active = {(r[0], r[1]) for r in conn.execute(
        "SELECT kind,target_value FROM radar_subscriptions WHERE user_id=? "
        "UNION SELECT 'actor',actor_key FROM radar_follows WHERE user_id=?", (uid, uid),
    )}
    hidden = radar_paused(conn, uid)
    hidden.update(r[0] for r in conn.execute(
        "SELECT canonical_key FROM tombstone_ledger WHERE user_id=?", (uid,)))
    hidden = {radar_work_key(number_key(k)) for k in hidden if number_key(k)}
    by_number = defaultdict(list)
    representatives = {}
    for row in conn.execute(
        "SELECT canonical_key,kind,actor_key,state,updated_at,meta_json FROM radar_items "
        "WHERE user_id=? AND kind IN ('actor','series','keyword','studio','director') "
        "ORDER BY updated_at DESC", (uid,),
    ):
        num = number_key(row["canonical_key"])
        identity = radar_work_key(num)
        if not num or identity in hidden or (key and radar_work_key(key) != identity):
            continue
        if row["state"] == "ignored":
            hidden.add(identity)
            continue
        wanted = row["state"] == "wanted"
        if not wanted and (row["kind"], row["actor_key"]) not in active:
            continue
        meta = _decode(row["meta_json"], {})
        folded = row["state"] not in ("promoted_regular", "legit") and (
            row["state"] == "folded_compilation" or bool(meta.get("is_compilation"))
            or bool(detect_noise(row["canonical_key"], meta.get("title") or ""))) and not meta.get("legit")
        num = representatives.setdefault(identity, key or num)
        by_number[num].append((row, meta, wanted, folded))
    for row in conn.execute(
        "SELECT canonical_key, 'wanted' AS kind,channel AS actor_key,decision AS state,updated_at,meta_json "
        "FROM subscription_pool_items WHERE user_id=? AND decision='wanted' ORDER BY updated_at DESC", (uid,),
    ):
        num = number_key(row["canonical_key"])
        identity = radar_work_key(num)
        if num and identity not in hidden and (not key or radar_work_key(key) == identity):
            num = representatives.setdefault(identity, key or num)
            by_number[num].append((row, _decode(row["meta_json"], {}), True, False))
    for num in list(by_number):
        if radar_work_key(num) in hidden:
            by_number.pop(num, None)
    return by_number


def _inventory(conn, keys, allowed):
    if not keys:
        return {}
    owned_sql, args = owned_condition(allowed)
    from server.ai.search_and_curate import radar_work_key
    aliases = {alias for key in keys for variant in code_search_variants(key, max_variants=4)
               for alias in (variant, variant.replace("-", ""))}
    values = json.dumps(sorted(aliases | set(keys)))
    requested = {radar_work_key(key): key for key in keys}
    result = {}
    # Never use a denied library or private group to fill in a shared-looking card.
    for row in conn.execute(
        "SELECT ci.id,ci.canonical_key,ci.number,ci.title,ci.original_title,ci.plot,ci.studio,"
        "ci.publisher,ci.series,ci.director,ci.release_date,ci.runtime_sec,ci.actors_json,"
        f"ci.tags_json,ci.poster_path,ci.extrafanart_json,{owned_sql} AS owned "
        "FROM catalog_items ci WHERE (ci.canonical_key IN (SELECT value FROM json_each(?)) OR "
        "ci.number IN (SELECT value FROM json_each(?))) AND NOT EXISTS ("
        "SELECT 1 FROM group_members gm JOIN smart_groups sg ON sg.id=gm.group_id "
        "WHERE gm.item_id=ci.id AND sg.visibility_mode='private')", (*args, values, values),
    ):
        if not row["owned"] and allowed is not None:
            continue
        raw_key = number_key(row["canonical_key"]) or number_key(row["number"])
        key = requested.get(radar_work_key(raw_key), raw_key)
        if key not in keys or (key in result and row["owned"] <= result[key]["owned"]):
            continue
        result[key] = row
    return result


def _library_data(row):
    if row is None:
        return {}
    local = _record(dict(row))
    local["actors"] = _strings(_decode(row["actors_json"], []))
    local["tags"] = _strings(_decode(row["tags_json"], []))
    # Managed local paths are signed only when rendering the requested page.
    local["cover"] = _text(row["poster_path"], 4096)
    local["stills"] = [v for v in _decode(row["extrafanart_json"], []) if isinstance(v, str) and v][:24]
    return local


def credits(provider, key, payload, *, clean_cover=_remote):
    """Retain details from an already authorized radar response without another request."""
    from server.scraper.adapters import AVBaseAdapter, R18DevAdapter

    if not number_key(key) or not isinstance(payload, dict):
        return {}
    try:
        if provider == "avbase":
            rec = AVBaseAdapter.from_work(key, payload)
        elif provider == "r18dev":
            rec = R18DevAdapter.from_detail(key, payload)
        else:
            return {}
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return {}
    if not rec or number_key(rec.number) != number_key(key):
        return {}
    values = _record(vars(rec), clean_cover=clean_cover)
    return {k: v for k, v in values.items() if v}


def _cards(ctx, uid, allowed, *, only=""):
    with ctx.db.user_db() as conn:
        selections = _selections(conn, uid, only)
    hidden = ctx.smart_groups.get_hidden_canonical_keys(scope="catalog", user_id=uid)
    keys = set(selections) - {number_key(k) for k in hidden}
    with ctx.db.catalog_db() as conn:
        inventory = _inventory(conn, keys, allowed)
    result = []
    for num in keys:
        origin = selections[num]
        local = inventory.get(num)
        supplemented = [m["shelf"] for _, m, _, _ in origin if isinstance(m.get("shelf"), dict)]
        data = _combine([
            _library_data(local), *(_record(m) for m in supplemented),
            *(_record(m) for _, m, _, _ in origin),
        ], num)
        matches = [{"kind": r["kind"], "target_value": r["actor_key"]}
                   for r, *_ in origin if r["kind"] != "wanted"]
        wanted = any(w for _, _, w, _ in origin)
        from_radar = next((r["canonical_key"] for r, *_ in origin if r["kind"] != "wanted"), "")
        data.update(
            number=num, matches=matches, wanted=wanted, radar_key=from_radar,
            folded=all(f for _, _, _, f in origin), owned=bool(local and local["owned"]),
            item_id=int(local["id"]) if local else 0,
            canonical_key=str(local["canonical_key"]) if local else "",
            enriched=any(m.get("sources") for m in supplemented),
            sources=_strings([s for m in supplemented for s in _strings(m.get("sources"))]),
        )
        result.append(data)
    result.sort(key=lambda x: (x["release_date"], x["number"]), reverse=True)
    return result


def _display(ctx, row, detail):
    card = {**row, "cover": ctx.public_image_url(row["cover"])}
    if detail:
        card["stills"] = [ctx.public_image_url(url) for url in row["stills"]]
    else:
        for key in ("plot", "stills", "publisher", "sources", "original_title"):
            card.pop(key, None)
    return card


def list_shelf(ctx, uid, allowed, *, section="missing", q="", offset=0, limit=30):
    cards = _cards(ctx, uid, allowed)
    terms = q.casefold().split()
    if terms:
        def matches(row):
            fields = [row[k] for k in ("number", "title", "original_title", "series", "studio", "director")]
            fields.extend(row["actors"] + row["tags"])
            fields.extend(m["target_value"] for m in row["matches"])
            fields.append(row["number"].replace("-", "").replace("_", ""))
            text = "\n".join(fields).casefold()
            return all(term in text for term in terms)
        cards = [row for row in cards if matches(row)]
    groups = {
        "missing": [c for c in cards if not c["owned"] and not c["folded"]],
        "wanted": [c for c in cards if c["wanted"] and not c["owned"]],
        "folded": [c for c in cards if c["folded"] and not c["owned"]],
        "owned": [c for c in cards if c["owned"]],
    }
    page = groups[section]
    return {"items": [_display(ctx, r, False) for r in page[offset:offset + limit]],
            "counts": {k: len(v) for k, v in groups.items()}, "total": len(page),
            "offset": offset, "limit": limit, "has_more": len(page) > offset + limit}


def _one(ctx, uid, allowed, number):
    key = number_key(number)
    cards = _cards(ctx, uid, allowed, only=key) if key else []
    if not cards:
        raise ShelfUnavailable("这部作品已不在你的订阅资料中，返回列表刷新即可。")
    return cards[0]


def detail(ctx, uid, allowed, number):
    return _display(ctx, _one(ctx, uid, allowed, number), True)


def _snapshot(selection):
    return sorted((r["kind"], r["actor_key"], r["canonical_key"], r["updated_at"], r["state"], r["meta_json"])
                  for r, *_ in selection)


def _persist(conn, uid, key, expected, data):
    conn.execute("BEGIN IMMEDIATE")
    selection = _selections(conn, uid, key).get(key, [])
    if not selection or _snapshot(selection) != expected or not conn.execute(
        "SELECT 1 FROM users WHERE id=? AND role='admin' AND NOT is_disabled", (uid,),
    ).fetchone():
        raise ValueError("关注或权限已经改变，资料没有写入。请刷新。")
    # Preserve original records and dates. Metadata is not a state change or a new arrival.
    for row, meta, _, _ in selection:
        before = meta.get("shelf") if isinstance(meta.get("shelf"), dict) else {}
        meta["shelf"] = {**before, **{k: v for k, v in data.items() if v}}
        encoded = json.dumps(meta, ensure_ascii=False)
        if row["kind"] == "wanted":
            conn.execute(
                "UPDATE subscription_pool_items SET meta_json=? "
                "WHERE user_id=? AND channel=? AND canonical_key=? AND decision='wanted'",
                (encoded, uid, row["actor_key"], row["canonical_key"]),
            )
        else:
            conn.execute(
                "UPDATE radar_items SET meta_json=? WHERE user_id=? AND actor_key=? AND canonical_key=? AND kind=?",
                (encoded, uid, row["actor_key"], row["canonical_key"], row["kind"]),
            )


def supplement(ctx, uid, allowed, number):
    """Explicit single-work action. No scan, shared catalog write, model, or asset download."""
    card = _one(ctx, uid, allowed, number)
    key = card["number"]
    with ctx.db.user_db() as conn:
        expected = _snapshot(_selections(conn, uid, key).get(key, []))
    if not expected:
        raise ValueError("关注已改变，返回列表刷新即可。")
    try:
        raw, errors = ctx.scraper.fetch_sources(key, use_cache=False, cache_results=False)
        records = {s: rec for s, rec in raw.items()
                   if number_key(rec.canonical_key) == key and (not rec.number or number_key(rec.number) == key)}
        merged = ctx.scraper.normalizer.merge_records(key, records) if records else None
    except Exception:
        return {"status": "offline", "item": detail(ctx, uid, allowed, key)}
    if not merged:
        status = "offline" if errors and all(v != "未命中该番号" for v in errors.values()) else "empty"
        return {"status": status, "item": detail(ctx, uid, allowed, key)}
    data = _record(vars(merged))
    if number_key(data["title"]) == key:
        data.pop("title")
    if not any(data.values()):
        return {"status": "empty", "item": detail(ctx, uid, allowed, key)}
    data["sources"] = sorted(records)
    if _one(ctx, uid, allowed, key)["owned"] and not card["owned"]:
        return {"status": "arrived", "item": detail(ctx, uid, allowed, key)}
    with ctx.db.user_db() as conn:
        _persist(conn, uid, key, expected, data)
    partial = any(v != "未命中该番号" for v in errors.values())
    return {"status": "partial" if partial else "ok", "item": detail(ctx, uid, allowed, key)}


def file_choices(ctx, uid, allowed, number, q, offset):
    from server.domains.source_assignment import files_for
    card = _one(ctx, uid, allowed, number)
    if card["owned"] or card["item_id"]:
        raise ValueError("已找到片库条目，请从影片详情核对文件。")
    return files_for(ctx, 0, allowed, q, offset, pending_key=card["number"])


def match_file(ctx, uid, allowed, number, payload):
    from server.domains.source_assignment import assign
    from server.providers.base import upsert_catalog_item

    card = _one(ctx, uid, allowed, number)
    key = card["number"]
    if card["owned"] or card["item_id"] or key != payload.target or payload.undo:
        raise ValueError("条目已改变，请刷新后从影片详情核对文件。")

    def create(conn):
        if conn.execute("SELECT 1 FROM catalog_items WHERE canonical_key=? OR number=?", (key, key)).fetchone():
            raise ValueError("已有对应条目，请从影片详情核对文件。")
        return upsert_catalog_item(
            conn, canonical_key=key, number=key, content_type="jav",
            **{k: card[k] for k in (*_SCALARS, "release_date", "runtime_sec", "actors", "tags")},
            poster_path=card["cover"], extrafanart=card["stills"],
        )

    return assign(ctx, uid, allowed, 0, source_id=payload.source_id, version=payload.version,
                  target=key, create_item=create)
