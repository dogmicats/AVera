"""Actor collection is a read model. Only a specific user click admits a work for picking."""
import json
import re
from hashlib import sha256
from typing import NamedTuple
import weakref

from server.cache import TTLCache

from server.ai.radar_catalogue import directory, public_alternatives
from server.db.connection import utc_now_iso
from server.db.personal_catalog import FIRST_PERSONAL_ID
from server.db.number_alias import expand, sibling
from server.downloads.queue import REVIEW, SUBMITTED, WAIT
from server.ingest import work_cards, work_index, work_records
from server.ingest.pool import apply_radar_choice

BUCKET = {"history": "missing_old", "recent": "missing_new", "upcoming": "upcoming"}


def selection(db, uid, name, conn=None):
    return directory(db, uid, name, "all", 0, None, "", "", transaction=conn)


def _personal_images(key, iid, data):
    """Keep the owner's opaque route only. Never turn a private picture into a signed proxy URL."""
    pictures = data.get("pictures")
    if iid < FIRST_PERSONAL_ID or not isinstance(pictures, dict):
        return set()
    stills = data.get("stills")
    refs = [data.get("cover"), *(stills[:12] if isinstance(stills, list) else ())]
    routes = set()
    for ref in refs:
        if not isinstance(ref, str) or not re.fullmatch(rf"/api/v1/pool/art/{iid}/[0-9a-f]{{32}}", ref):
            continue
        token = ref.rsplit("/", 1)[-1]
        raw = pictures.get(token)
        if (isinstance(raw, str) and len(raw) <= 1024 and sha256(raw.encode()).hexdigest()[:32] == token
                and public_alternatives(key, [raw])):
            routes.add(ref)
    return routes


def _metadata(conn, uid, name, keys, hidden=None, displaced=None, private=None):
    found = {}

    def keep_displaced(key, data):
        # Presentation only. Never copy backup URLs to a pick or alert.
        if displaced is None or key not in found:
            return
        for field in ("cover", "poster_url", "stills"):
            value = data.get(field)
            if value and found[key].get(field) and value != found[key][field]:
                displaced.setdefault(key, []).extend(
                    value[:8] if field == "stills" and isinstance(value, list) else [value])

    for table, column in (("personal_works", "fields_json"), ("work_review_cache", "data_json")):
        iid = "id" if table == "personal_works" else "0"
        for key, raw, item_id in conn.execute(
                f"SELECT canonical_key,{column},{iid} FROM {table} WHERE user_id=? "
                "AND canonical_key IN (SELECT value FROM json_each(?))", (uid, json.dumps(keys))):
            data = work_cards.loads(raw)
            if isinstance(data, dict):
                if private is not None and item_id and (routes := _personal_images(key, item_id, data)):
                    private[key] = routes
                keep_displaced(key, data)
                entry = found.setdefault(key, {})
                for field in ("cover", "poster_url", "stills", "runtime_sec", "title"):
                    if not entry.get(field) and data.get(field):
                        entry[field] = data[field]
    args = (uid, json.dumps(keys))
    for key, raw in conn.execute(
            "SELECT number,data_json FROM radar_card_media WHERE user_id=? "
            "AND number IN (SELECT value FROM json_each(?)) AND target=?", (*args, name)):
        data = work_cards.loads(raw)
        keep_displaced(key, data)
        found[key] = {**data, **found.get(key, {})}
    for (key,) in conn.execute(
            "SELECT canonical_key FROM personal_hidden_metadata WHERE user_id=? "
            "AND canonical_key IN (SELECT value FROM json_each(?))", args):
        found.pop(key, None)
        if displaced is not None:
            displaced.pop(key, None)
        if private is not None:
            private.pop(key, None)
        if hidden is not None:
            hidden.add(key)
    return found


_BONUS = re.compile(r"(?:F|Z|J|SR)?TKT([A-Z]{2,4}-[0-9]{2,5})")


def _bonus_rows(conn, uid, name, items):
    """Expand local bonus records only for manual selection, without changing roster totals."""
    bases = {r["number"]: r for r in items if r["state"] in BUCKET and "r18dev_local" in r["sources"]}
    if not bases:
        return []
    rows = []
    for key, title, released in conn.execute(
            "SELECT number,title,released FROM radar_catalogue WHERE user_id=? AND target=? "
            "AND site='r18dev_local' AND folded>=0 AND number LIKE '%TKT%' "
            "AND number NOT IN (SELECT canonical_key FROM personal_hidden_metadata WHERE user_id=?)",
            (uid, name, uid)):
        match = _BONUS.fullmatch(key)
        base = bases.get(match[1]) if match else None
        if (base and not base["owned"] and work_records.valid_key(base["number"])
                and released and released == base["released"] and key not in bases):
            rows.append(dict(number=key, title=title, released=released, state=base["state"],
                             sources=["r18dev_local"], owned=False))
    return rows


def offline_cards(index, entries, hidden):
    """Fill presentation only. A bundle suggestion never changes ownership or identity."""
    from server.scraper.r18_index import _image
    if not callable(getattr(index, "card_records", None)):
        return {}
    dates = {r["number"]: r["released"] for r in entries
             if "r18dev_local" in r.get("sources", ()) and r["number"] not in hidden
             and r["state"] in (*BUCKET, "owned")}
    owned = {r["number"] for r in entries if r["state"] == "owned"}
    facts = {k: v for k, v in index.card_records(dates).items()
             if k in dates and dates[k] and v.get("release_date", "")[:4] == dates[k][:4]}
    cards = {}
    for key, row in facts.items():
        if key in owned:
            continue
        images = [work_records.artwork(_image(row.get(field, "")), key) for field in
                  ("jacket_full_url", "jacket_thumb_url", "gallery_full_first", "gallery_full_last")]
        cards[key] = dict(cover=images[0] or images[1], stills=list(filter(None, images[2:])))
        if images[0] and images[1] and images[1] != images[0]:
            cards[key]["thumbnail"] = images[1]
        match = _BONUS.fullmatch(key)
        if not match:
            continue
        base = facts.get(match[1])
        if not base or any(not row.get(k) or row[k] != base.get(k)
                           for k in ("actress", "maker_id", "release_date", "runtime_mins")):
            continue
        plain = str(base.get("title_ja") or "").strip()
        special = re.sub(r"^【(?:FANZA限定|数量限定)】\s*", "", row.get("title_ja", ""))
        if len(plain) >= 5 and special.startswith(plain) and "特典" in special[len(plain):]:
            cards[key]["edition_of"] = match[1]
            cards[key]["base_owned"] = match[1] in owned
    return cards


def repair_covers(service, uid, name, current):
    """One manual actor update only. Never place a network request under a DB lock."""
    from time import monotonic
    from urllib.parse import urlsplit
    from server.scraper.adapters import SourceUnavailableError, SourceBlockedError
    engine = getattr(service, "scraper", None)
    if not getattr(engine, "_adapters", None):
        return {}
    try:
        rows = selection(service.db, uid, name)["items"]
    except LookupError:
        return {}
    candidates = [r for r in rows if r["state"] in ("recent", "history")
                  and r["number"] not in current and "r18dev_local" not in r["sources"]
                  and re.fullmatch(r"[A-Z0-9]{2,8}-[0-9]{2,6}", r["number"])]
    if not candidates:
        return {}
    with service.db.user_db() as c:
        hidden = set()
        existing = _metadata(c, uid, name, [r["number"] for r in candidates], hidden)
        covered = {k for k, in c.execute(
            "SELECT canonical_key FROM radar_items WHERE user_id=? AND kind='actor' AND actor_key=? "
            "AND json_valid(meta_json) AND coalesce(json_extract(meta_json,'$.cover_url'),'')<>''",
            (uid, name))}
    result = {}
    deadline, calls, failed = monotonic() + 12, 0, set()
    for row in candidates:
        key = row["number"]
        if key in covered or key in hidden or any(existing.get(key, {}).get(k) for k in ("cover", "poster_url")):
            continue
        sid = "avbase" if key[0].isdigit() or key.startswith("SIRO-") else "javbus"
        adapter = engine._adapters.get(sid)
        if (not adapter or sid in failed or not adapter.is_enabled() or not adapter.applies_to(key)
                or not engine.breaker.is_available(sid) or not service._provider_ok(sid)):
            continue
        if calls >= 8 or monotonic() >= deadline:
            break
        calls += 1
        try:
            record = adapter.fetch(key)
            if (not record or record.number != key or record.canonical_key != key or record.source_id != sid
                    or record.release_date != row["released"] or name not in record.actors
                    or urlsplit(record.source_url).path.rstrip("/").split("/")[-1].upper() != key):
                continue
            cover = work_records.artwork(record.fanart_url, key) or work_records.artwork(record.poster_url, key)
            if cover:
                result[key] = work_records.dumps(dict(cover=cover, stills=[], runtime_sec=0))
        except (SourceUnavailableError, SourceBlockedError, ValueError, OSError, RuntimeError):
            failed.add(sid)
    return result


class _PickState(NamedTuple):
    history: str
    state: str
    noise_reason: str


_pick_states = TTLCache(15, 8)


def pick_states(pool, uid, keys):
    """Keep the workbench's freshness contract across pages, without caching metadata."""
    if not keys:
        return {}
    plugin = pool.reviews.ctx.plugins if pool.reviews else None
    plugin_rev = tuple(sorted(getattr(plugin, "_loaded_modules", {}))) if plugin else ()
    version = (pool.db.version(*work_cards._WI_VERSION_TABLES), plugin_rev)

    def read():
        with pool.db.user_db() as conn:
            conn.execute("BEGIN")
            groups = work_index.WorkIndex(conn, uid, plugin=plugin, work_keys=keys).groups
            return {k: _PickState(g.history, g.state, g.noise_reason) for k, g in groups.items()}

    if len(keys) > 8192:
        return read()
    return _pick_states.get_or_create(
        (weakref.ref(pool.db), uid, frozenset(keys)), read, version=version, shared=True)


def collection_entries(conn, uid, name, data):
    entries = [r for r in data["items"] if r["state"] in BUCKET]
    entries.extend(_bonus_rows(conn, uid, name, entries))
    return entries


def collection(ctx, uid, follow, alerts, groups, data, *, compact_tab=None, take=0, entries=None):
    name = follow["actor_name"]
    originals = {item["canonical_key"]: item for item in alerts}
    with ctx.db.user_db() as c:
        if entries is None:
            entries = collection_entries(c, uid, name, data)
        keys = [r["number"] for r in entries]
        hidden = set()
        deliveries = {}
        for code, state in c.execute(
                "SELECT canonical_key,state FROM download_tasks WHERE user_id=? "
                "AND canonical_key IN (SELECT value FROM json_each(?)) AND state!='cancelled'",
                (uid, json.dumps(sorted(expand(keys))))):
            if state in REVIEW or state == "completed":
                deliveries[code] = "verify"
            elif state in WAIT or state in SUBMITTED:
                deliveries.setdefault(code, "queued")
    tabs = {key: [] for key in ("all", "missing_old", "missing_new", "upcoming", "wanted")}
    # Resolve membership and counts before looking up any pictures or offline
    # metadata. Prefix windows preserve the previous collection order.
    active = {"new": "missing_new", "missing": "all"}.get(compact_tab, compact_tab)
    if active not in tabs and active not in {"noise", "owned"}:
        active = "all"
    stages = {}
    for row in entries:
        key, bucket = row["number"], BUCKET[row["state"]]
        group = groups.get(key)
        stage = (group.history or group.state) if group else "unlisted"
        delivery = deliveries.get(key) or deliveries.get(sibling(key))
        stage = delivery or stage
        stages[key] = (stage, delivery)
        tabs[bucket].append(key)
        if bucket != "upcoming":
            tabs["all"].append(key)
        if originals.get(key, {}).get("state") == "wanted" or stage in ("wanted", "queued", "verify"):
            tabs["wanted"].append(key)

    if compact_tab is None:
        needed = set(keys)
    else:
        needed = set(tabs.get(active, [])[:take if take > 0 else None])
    bases = {match[1] for key in needed if (match := _BONUS.fullmatch(key))}
    relevant = needed | bases
    references = [r for r in data["items"] if r["state"] == "owned" and r["number"] in bases]
    visible_entries = [row for row in entries if row["number"] in relevant]
    displaced, private = {}, {}
    with ctx.db.user_db() as c:
        meta = _metadata(c, uid, name, sorted(relevant), hidden, displaced, private)
        if private and not work_records.can_archive(work_records.account(c, uid)):
            private.clear()
    if private:
        for key in work_cards.denied_keys(ctx.db, uid):
            private.pop(key, None)
    offline = offline_cards(getattr(getattr(ctx, "scraper", None), "r18", None), visible_entries + references, hidden)
    image = ctx.public_image_url if compact_tab is None else (lambda ref: ref)
    cards = {}
    for row in entries:
        key, bucket = row["number"], BUCKET[row["state"]]
        if key not in needed:
            continue
        original = originals.get(key, {})
        stage, delivery = stages[key]
        extra = meta.get(key, {})
        fallback = offline.get(key, {})
        stills = extra.get("stills") or fallback.get("stills")
        routes = private.get(key, ())
        art = [x if x in routes else work_records.artwork(x, key)
               for x in stills[:12] if isinstance(x, str)] if isinstance(stills, list) else []
        primary = extra.get("cover") or extra.get("poster_url")
        poster = primary if isinstance(primary, str) and primary in routes else work_records.artwork(primary, key)
        seconds = str(extra.get("runtime_sec") or "")
        poster = poster or fallback.get("cover")
        card = dict(original, number=key, canonical_key=key, actor_key=name, actor_name=name,
                    actor_id=follow["actor_id"], kind="actor", owned=False, bucket=bucket,
                    title=work_records.text(extra.get("title")) or original.get("title") or row["title"],
                    release_date=row["released"], collection=True,
                    runtime=original.get("runtime") or (int(seconds) // 60 if seconds.isascii() and seconds.isdigit() and len(seconds) < 8 else 0),
                    cover=original.get("cover") or (image(poster) if poster else ""),
                    stills=original.get("stills") or [image(x) for x in art if x],
                    state=original.get("state", "new"), pick_state=stage)
        # Do not replace alert artwork, count thumbnails as stills, or fetch a
        # new source while browsing. Keep validated same-work alternatives only.
        if key not in hidden:
            saved = extra.get("cover_alternatives")
            backups = public_alternatives(key, [
                *(saved[:12] if isinstance(saved, list) else ()), *displaced.get(key, ())])
            candidates = (poster, work_records.artwork(extra.get("poster_url"), key),
                          fallback.get("cover"), fallback.get("thumbnail"),
                          *backups, *art, *fallback.get("stills", ()))
            skip = {card["cover"], *card["stills"]}
            alternatives = []
            for raw in dict.fromkeys(candidates):
                if not raw or raw in skip:
                    continue
                url = image(raw)
                if url and url not in skip:
                    alternatives.append(url)
                    skip.add(url)
            if alternatives:
                card["cover_alternatives"] = alternatives
        if fallback.get("edition_of"):
            card.update(edition_of=fallback["edition_of"], base_owned=fallback["base_owned"])
        elif not work_records.valid_key(key) and not delivery:
            card.update(pick_state="uncertain", pick_reason="编号格式待核对，保留完整编号")
        cards[key] = card
    # Only the requested prefix is serialized; the other buckets supply counts.
    tabs = {tab: [cards.get(key) for key in ids] for tab, ids in tabs.items()}
    owned = data["counts"]["owned"]
    return tabs, dict(owned=owned, total=data["released_regular"], baseline=data["baseline"],
                      review=data["counts"]["review"] + data["counts"]["undated"], folded=data["counts"]["folded"])


def admit(ctx, uid, name, key, action):
    """No auto-push, source requests or task writes. Recheck under the same lock as the choice."""
    if action not in ("pick", "new", "wanted", "ignored") or not name or not key or len(key) > 80:
        raise ValueError("请选择一部作品后重试。")
    bonus = _BONUS.fullmatch(key) if not work_records.valid_key(key) else None
    if action != "ignored" and not bonus and not work_records.valid_key(key):
        raise ValueError("编号需要核对，未加入挑选。")
    keys = expand({key, bonus[1]} if bonus else {key})
    prior = ctx.plugins.review_history(uid, keys)
    with ctx.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("SELECT 1 FROM users WHERE id=? AND is_disabled=0", (uid,)).fetchone():
            raise LookupError
        data = selection(ctx.db, uid, name, c)
        item = next((i for i in data["items"] if i["number"] == key), None)
        if bonus:
            base = next((r for r in data["items"] if r["number"] == bonus[1]), None)
            variants = _bonus_rows(c, uid, name, [base]) if base else []
            item = next((r for r in variants if r["number"] == key), None)
            if item:
                hidden = set()
                _metadata(c, uid, name, [base["number"]], hidden)
                proof = offline_cards(ctx.scraper.r18, [base, item], hidden).get(key, {})
                if proof.get("edition_of") != base["number"]:
                    raise ValueError("附赠版信息已变化，请刷新作品列表。")
        if not item or item["state"] not in BUCKET or item["owned"]:
            raise ValueError("这部作品已收录、已处理或待核对，请刷新作品列表。")
        if action == "pick" and item["state"] == "upcoming":
            raise ValueError("尚未发行，可先加入想看。")
        args = (uid, json.dumps(sorted(keys)))
        if c.execute("SELECT 1 FROM download_tasks WHERE user_id=? AND state!='cancelled' AND canonical_key IN "
                     "(SELECT value FROM json_each(?)) LIMIT 1", args).fetchone():
            raise ValueError("已有下载记录，请到下载中心核对。")
        if work_index.prior_stages(c, uid, keys, prior):
            raise ValueError("已有历史决定，请先核对原记录。")
        for table in ("subscription_pool_items", "tombstone_ledger", "work_decisions"):
            if c.execute(f"SELECT 1 FROM {table} WHERE user_id=? AND canonical_key IN "
                         "(SELECT value FROM json_each(?)) AND canonical_key<>?", (*args, key)).fetchone():
                raise ValueError("相近编号已有记录，请先核对。")
        existing = work_index.WorkIndex(c, uid, only=key).groups.get(key)
        if existing and (existing.history or existing.state not in ("new", "pending", "wanted")):
            raise ValueError("已有处理记录，请先到挑选页核对。")
        if action == "pick" and existing:
            return {"ok": True, "created": False}
        if c.execute("SELECT 1 FROM work_decisions WHERE user_id=? AND canonical_key=?", (uid, key)).fetchone():
            raise ValueError("已在挑选页做过选择，请从挑选页调整。")
        if action == "new" and not (existing and existing.state == "wanted"):
            raise ValueError("想看状态已变化，请刷新。")
        now = utc_now_iso()
        meta = dict(number=key, title=item["title"], release_date=item["released"], actors=[name])
        media = _metadata(c, uid, name, [key]).get(key, {})
        if media:
            meta.update(work_records.normalized_fields(media, key))
        if bonus:
            meta["edition_of"] = bonus[1]
        raw = work_records.dumps(meta)
        if existing and action != "pick" and not any(r["channel"] == "actor_radar" for r in existing.rows):
            raise ValueError("已有其他来源的记录，请在挑选页调整。")
        if action != "ignored" and not existing:
            c.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,"
                      "ingest_note,meta_json,created_at,updated_at) VALUES(?,?,'actor_radar',?,?,?,?,?)",
                      (uid, key, "wanted" if action == "wanted" else "pending", "追更手动挑选", raw, now, now))
        c.execute("INSERT OR IGNORE INTO radar_items(user_id,kind,canonical_key,actor_key,source,"
                  "meta_json,state,updated_at) VALUES(?,'actor',?,?,?,?,?,?)",
                  (uid, key, name, ",".join(item["sources"]), raw, "legit" if bonus and action == "pick" else "new", now))
        if action != "pick":
            c.execute("UPDATE radar_items SET state=?,updated_at=? WHERE user_id=? AND canonical_key=? "
                      "AND state NOT IN ('ignored','folded_compilation')", (action, now, uid, key))
            apply_radar_choice(c, uid, key, action, now)
        return {"ok": True, "created": not existing and action != "ignored"}
