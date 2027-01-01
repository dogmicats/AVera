"""Per-user actor catalogue. Evidence is recorded before notification filters, never delivered here."""
from contextlib import nullcontext
from functools import lru_cache
import datetime as dt
import json
import re
import threading
import weakref
from collections import Counter, defaultdict, OrderedDict

from server.ai import radar_coverage
from server.cache import TTLCache
from server.db.packed_rows import packed_rows
from server.db.canonical import code_equivalence_key

catalog_code_key = lru_cache(maxsize=65536)(code_equivalence_key)


def day(value):
    try:
        return dt.date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return ""


def _date_conflict(dates):
    if len(dates) < 2:
        return False
    days = [dt.date.fromisoformat(valid) for d in dates if (valid := day(d))]
    return bool(days and min(days).year != max(days).year and (max(days) - min(days)).days > 60)


def capture(batches, offline, conflicts=()):
    from server.ai.search_and_curate import _norm_number, detect_noise
    version = ""
    if callable(getattr(offline, "state", None)):
        state = offline.state()
        if isinstance(state, dict):
            version = day(state.get("version"))
    rows = {}
    for lane in batches:
        for row in lane or []:
            if not isinstance(row, dict):
                continue
            code = _norm_number(row.get("number") or row.get("canonical_key") or "")
            if not code or len(code) > 80:
                continue
            source = str(row.get("source", "")).strip().lower()
            if source not in radar_coverage.SOURCES:
                source = "plugin"
            title = str(row.get("title") or "")[:320]
            try:
                folded = int(bool(detect_noise(code, title, int(row.get("runtime") or 0),
                                               row.get("tags") or [], int(row.get("cast_count") or 1))))
            except (TypeError, ValueError, OverflowError):
                folded = -1
            rows[code, source] = (code, source, title, day(row.get("release_date")), int(folded),
                                  version if source == "r18dev_local" else "")
    for code in conflicts:
        if code:
            rows[code, "r18dev_local"] = (code, "r18dev_local", "", "", -1, version)
    return list(rows.values())


def store(conn, uid, actor, rows, now):
    # Executed only in the transaction committing this subscription's checkpoint.
    conn.executemany(
        "INSERT INTO radar_catalogue(user_id,target,number,site,title,released,folded,version,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,target,number,site) DO UPDATE SET "
        "title=coalesce(nullif(excluded.title,''),title), released=coalesce(nullif(excluded.released,''),released),"
        "folded=excluded.folded,version=excluded.version,updated_at=excluded.updated_at "
        "WHERE (excluded.title<>'' AND title<>excluded.title) OR (excluded.released<>'' AND released<>excluded.released) "
        "OR folded<>excluded.folded OR version<>excluded.version",
        ((uid, actor, *row, now) for row in rows))


def _public_art(value, key):
    from server.ingest.work_records import artwork
    if not isinstance(value, str) or len(value) > 1024:
        return ""
    try:
        return artwork(value, key)
    except ValueError:  # Malformed host in a provider-supplied HTTP URL.
        return ""


def avbase_thumbnails(key, product):
    """Only explicit large/small pairs on the selected product. Never synthesize a URL."""
    from urllib.parse import urlsplit
    from server.ai.search_and_curate import _norm_number
    if product.get("work_id") and _norm_number(product["work_id"]) != key:
        return []
    pairs = [(product.get("image_url"), product.get("thumbnail_url"))]
    samples = product.get("sample_image_urls")
    if isinstance(samples, list):
        pairs.extend((s.get("l"), s.get("s")) for s in samples[:8] if isinstance(s, dict))
    thumbs = []
    for large, small in pairs:
        thumb = _public_art(small, key)
        if not thumb:
            continue
        image = _public_art(large, key)
        if not image or image == thumb:
            continue
        # DMM package IDs can contain digits without separators, invisible to
        # number extraction. A thumbnail from another package is not a pair.
        if urlsplit(thumb).hostname in ("pics.dmm.co.jp", "awsimgsrc.dmm.co.jp"):
            if urlsplit(image).path.rpartition("/")[0] != urlsplit(thumb).path.rpartition("/")[0]:
                continue
        if thumb not in thumbs:
            thumbs.append(thumb)
    return thumbs


def card_variants(batches, rows):
    """Collect only built-in, non-folded evidence before the notification merge drops other covers."""
    eligible = {(key, site) for key, site, _, _, flag, _ in rows if flag == 0}
    variants = defaultdict(list)
    dates = {}
    for lane in batches:
        for item in lane or ():
            if not isinstance(item, dict):
                continue
            key, site = item.get("number"), item.get("source")
            thumbs = item.pop("_thumbnails", ())
            if site not in ("avbase", "javdb", "javbus", "javdatabase") or (key, site) not in eligible:
                continue
            date = day(item.get("release_date"))
            if date and dates.setdefault(key, date) != date:
                continue
            if site == "avbase":
                variants[key].extend(thumbs)
            if item.get("cover"):
                variants[key].append(item["cover"])
    return variants


def public_alternatives(key, values, exclude=()):
    if not isinstance(values, (list, tuple)):
        return []
    seen = set(exclude)
    result = []
    for value in values[:32]:
        url = _public_art(value, key)
        if url and url not in seen:
            seen.add(url)
            result.append(url)
            if len(result) == 12:
                break
    return result


def card_media(found, rows, variants=None):
    """Retain only public provider artwork, never links, credentials or media files."""
    from server.ingest.work_records import artwork, dumps
    keys = {row[0] for row in rows if row[4] == 0}
    result = {}
    for key, item in found.items():
        if key not in keys:
            continue
        images = item.get("stills")
        stills = [artwork(url, key) for url in images[:8]] if isinstance(images, list) else []
        stills = list(dict.fromkeys(filter(None, stills)))
        cover = artwork(item.get("cover_url") or item.get("cover"), key)
        seconds = str(item.get("runtime_sec") or "")
        minutes = str(item.get("runtime") or "")
        runtime = (int(seconds) if seconds.isascii() and seconds.isdigit() and len(seconds) <= 6
                   else int(minutes) * 60 if minutes.isascii() and minutes.isdigit() and len(minutes) <= 4 else 0)
        if cover or stills:
            data = dict(cover=cover or stills[0], stills=stills, runtime_sec=runtime)
            alternatives = public_alternatives(key, (variants or {}).get(key), (cover, *stills))
            if alternatives:
                data["cover_alternatives"] = alternatives
            result[key] = dumps(data)
    return result


def store_media(conn, uid, target, media):
    conn.executemany(
        "INSERT INTO radar_card_media(user_id,target,number,data_json) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id,target,number) DO UPDATE SET data_json=excluded.data_json "
        "WHERE data_json<>excluded.data_json AND ("
        "json_extract(excluded.data_json,'$.cover') NOT LIKE 'https://www.javdatabase.com/covers/thumb/%' "
        "OR coalesce(json_extract(data_json,'$.cover'),'')='') AND json_array_length(excluded.data_json,'$.stills')"
        ">=json_array_length(data_json,'$.stills')",
        ((uid, target, key, raw) for key, raw in media.items()))


def _ambiguous_codes(numbers):
    groups = defaultdict(set)
    for code in numbers:
        groups[catalog_code_key(code)].add(code)
    return {code for options in groups.values() if len(options) > 1 for code in options}


def hold_for_review(conn, uid, actor, incoming, owned, baseline):
    """A missing or failed source cannot clear an unresolved identity on the next poll."""
    facts = {(code, site): (date, flag) for code, site, date, flag in conn.execute(
        "SELECT number, site, released, folded FROM radar_catalogue WHERE user_id=? AND target=?",
        (uid, actor),
    )}
    # Match store() semantics. A later, valid response by the same source replaces its evidence.
    for code, site, _, date, flag, _ in incoming:
        previous = facts.get((code, site))
        facts[code, site] = (date or (previous[0] if previous else ""), flag)
    years = defaultdict(set)
    flagged = _ambiguous_codes({code for code, _ in facts} | owned)
    for (code, _), (date, flag) in facts.items():
        if flag < 0:
            flagged.add(code)
        if date:
            years[code].add(date)
    review_only = set()
    for code, dates in years.items():
        if baseline and min(dates) < baseline <= max(dates):
            flagged.add(code)
        elif _date_conflict(dates):
            # Preserve an existing reminder only when every date falls after the baseline.
            # A year conflict cannot authorise pool admission or automatic delivery.
            if baseline and min(dates) >= baseline and max(dates) <= dt.date.today().isoformat():
                review_only.add(code)
            else:
                flagged.add(code)
    return flagged, review_only


def _library_number(number, canonical, normalize):
    # Only a recognisable code can stand in for a missing display number.
    value = str(number or canonical or "").strip()
    if (value.upper().startswith(("FP-", "HASH-", "OSHASH-")) or len(value) > 80
            or not re.search(r"[0-9]", value)
            or not number and not re.fullmatch(r"[a-zA-Z0-9]+(?:[-_][a-zA-Z0-9]+)*", value)):
        return ""
    return normalize(value)


def project(rows, local, choices, excluded, baseline, *, work_keys=None, library_keys=(), details=True, review_bonus=False):
    """Pure read model. Mixed years or ambiguous local matches are reviewable, never automatic credits."""
    from server.ai.search_and_curate import _norm_number, base_work_number, detect_noise
    rows = list(rows)
    codes = {row[0] for row in rows}
    originals = defaultdict(set)
    for code in codes:
        normalized = _norm_number(code)
        if base_work_number(code) == normalized:
            originals[normalized].add(code)
    # Merge editions only when the explicitly named original is present. A lone
    # edition retains its historical folded status and display number.
    editions = defaultdict(dict)
    works = defaultdict(dict)
    for code, site, title, released, folded, version in rows:
        base = base_work_number(code)
        if base != _norm_number(code) and len(originals[base]) == 1:
            original = next(iter(originals[base]))
            editions[original][site] = (released, version)
            continue
        works[code][site] = (title, released, folded, version)
    # Leading zero variants may be aliases or different issues. Never credit one for the other.
    uncertain = _ambiguous_codes(set(works) | set(local))
    uncertain.update(code for code in works if code not in local and catalog_code_key(code) in library_keys)
    priority = {"ignored": 7, "review": 6, "folded": 5, "owned": 4, "undated": 3,
                "upcoming": 2, "recent": 1, "history": 1}
    states, sites, items = {}, {}, {}
    today = dt.date.today().isoformat()

    def noisy(code, row):
        title, _, folded, _ = row
        # A number-only match also matches that number with any title. Only
        # reconsider a stored fold for the old bonus-title exception. Defer
        # all regex work until the row can actually affect the projection.
        if folded and not (review_bonus and folded == 1 and title and _BONUS_KEEP_RE.search(title)):
            return True
        return bool(detect_noise(code, title))

    for code, sources in works.items():
        if details:
            combined_sites = set(sources) | set(editions.get(code, {}))
            for site in combined_sites:
                if site in sources:
                    _, released, _, version = sources[site]
                else:
                    released, version = editions[code][site]
                fact = sites.setdefault(site, dict(count=0, unique=0, latest="", version=""))
                fact["count"] += 1
                fact["unique"] += int(len(combined_sites) == 1)
                fact["latest"] = max(fact["latest"], released)
                fact["version"] = max(fact["version"], version)
        dates = {r[1] for r in sources.values() if r[1]}
        released = min(dates, default="")
        choice = choices.get(code, "")
        hits = local.get(code, set())
        if code in excluded or choice == "ignored":
            state = "ignored"
        elif any(r[2] == -1 for r in sources.values()):
            state = "review"
        elif (not hits and code in uncertain) or _date_conflict(dates):
            state = "review"
        elif choice == "folded_compilation" or (choice not in ("promoted_regular", "legit", "wanted", "new")
                                                and all(noisy(code, r) for r in sources.values())):
            state = "folded"
        elif hits:
            state = "owned"
        elif not released or not baseline or min(dates) < baseline <= max(dates):
            state = "undated"
        else:
            state = "upcoming" if released > today else (
                "history" if released < baseline else "recent")
        identity = (work_keys[code] if work_keys is not None else code, state == "folded")
        old = states.get(identity)
        if old is None or priority[state] > priority[old]:
            states[identity] = state
            if details:
                items[identity] = dict(number=code, title=next((r[0] for r in sources.values() if r[0]), code),
                                       released=released, state=state, sources=items.get(identity, {}).get("sources", []),
                                       owned=len(hits) == 1)
        if details:
            items[identity]["sources"] = sorted(set(items[identity]["sources"]).union(sources, editions.get(code, ())))
    for site, fact in sites.items():
        fact["behind"] = site not in ("library", "alert") and bool(
            fact["latest"] and baseline and fact["latest"] < baseline)
    return Counter(states.values()), sites, list(items.values())


def supplement(rows, alerts, linked, normalize, noise):
    # Include library-only numbers and old alerts without attributing them to a provider.
    seen = {row[0] for row in rows}
    choices = {}
    for number, canonical, title, released, seconds in linked:
        code = _library_number(number, canonical, normalize)
        if code and code not in seen:
            rows.append((code, "library", title, day(released), bool(noise(code, title, seconds // 60)), ""))
            seen.add(code)
    for key, state, raw in alerts:
        code = normalize(key)
        choices[code] = state
        if code and code not in seen:
            meta = radar_coverage.unpack(raw)
            rows.append((code, "alert", str(meta.get("title") or code)[:320], day(meta.get("release_date")),
                         state == "folded_compilation", ""))
            seen.add(code)
    return choices


OWNED_TABLES = ("catalog_items", "catalog_sources", "libraries", "group_members", "smart_groups")
_ROSTER_TABLES = ("radar_follows", "tombstone_ledger", "subscription_pool_items")
FEED_TABLES = (*OWNED_TABLES, *_ROSTER_TABLES, "users", "radar_items")
_CATALOG_TABLES = ("actors", "item_actors", *OWNED_TABLES)
_PROJECTION_TABLES = (*FEED_TABLES, "actors", "item_actors", "radar_catalogue", "radar_subscriptions")


class RadarCache:
    """One version per scope. A slow reader cannot displace a newer snapshot."""

    def __init__(self, capacity, tables):
        self._lock = threading.Lock()
        self._entries = OrderedDict()
        self._capacity = capacity
        self._tables = tables

    def get(self, key, version):
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry[0] == version:
                self._entries.move_to_end(key)
                return entry[1]
        return None

    def publish(self, db, key, version, data, *, started):
        # Validate monotonic DB counters while holding the publishing lock.
        # Only read hits compare the narrower, semantic roster inputs.
        with self._lock:
            if db.version(*self._tables) != started:
                return
            if data is None:
                # A newly read summary can retire stale detail, but it must
                # not evict a concurrent detail reader of this same version.
                if key in self._entries and self._entries[key][0] != version:
                    del self._entries[key]
                return
            self._entries[key] = (version, data)
            self._entries.move_to_end(key)
            while len(self._entries) > self._capacity:
                self._entries.popitem(last=False)


_CATALOG_SNAP_CACHE = RadarCache(8, _CATALOG_TABLES)
_ACTOR_SUMMARY_CACHE = RadarCache(512, _PROJECTION_TABLES)
_ACTOR_DETAIL_CACHE = RadarCache(8, _PROJECTION_TABLES)
_BONUS_KEEP_RE = re.compile(r"生写真|チェキセット|ブルーレイディスク|特典付き|特典DVD付き|【FANZA限定】")


_ROSTER = TTLCache(900, 16)
_INVENTORY = TTLCache(1800, 4)


def roster_inputs(db, uid):
    """Only membership, baseline dates and actual exclusions affect catalogue counts."""
    from server.ingest.pool import radar_paused

    def read():
        with db.user_db() as conn:
            conn.execute("BEGIN")
            follows = tuple((name, created) for name, created in conn.execute(
                "SELECT actor_key,created_at FROM radar_follows WHERE user_id=? ORDER BY created_at DESC",
                (uid,)))
            excluded = {row[0] for row in conn.execute(
                "SELECT canonical_key FROM tombstone_ledger WHERE user_id=?", (uid,))}
            excluded.update(radar_paused(conn, uid))
        return follows, frozenset(excluded)

    # A sync progress update or a note on a pool item must not reclassify
    # every work. The version changes cause a reread of those few inputs.
    return _ROSTER.get_or_create(
        (weakref.ref(db), uid), read, shared=True,
        version=db.version(*_ROSTER_TABLES))


def owned_rows(db, scope):
    """Read the same source-scoped IDs once for notifications and directory counts.

    The directory additionally removes private works. Bind their visibility
    and the optional provider aliases to the *same* catalog read snapshot.
    """
    from server.ingest.inventory import library_aliases, owned_condition

    def read():
        owned, args = owned_condition(scope)
        with db.catalog_db() as cat:
            cat.execute("BEGIN")
            rows = list(packed_rows(
                cat, "SELECT ci.id,ci.number,ci.canonical_key,"
                "(ci.external_ids_json NOT IN ('','{}') OR "
                "ci.content_type IN ('western','western_av','western_scene')),"
                "EXISTS(SELECT 1 FROM group_members gm JOIN smart_groups sg ON sg.id=gm.group_id "
                "WHERE gm.item_id=ci.id AND sg.visibility_mode='private') "
                f"FROM catalog_items ci WHERE {owned}", args,
                columns=("id", "number", "canonical_key", "possible_alias", "private")))
            # Western scenes can match by studio, title and date even without a
            # provider ID. Do not load those fields for ordinary numbered works.
            alias_ids = [iid for iid, _, _, possible, _ in rows if possible]
            aliases = {row["id"]: tuple(library_aliases(row)) for row in cat.execute(
                "SELECT id,external_ids_json,episode_no,studio,release_date,title,content_type "
                "FROM catalog_items WHERE id IN (SELECT value FROM json_each(?))",
                (json.dumps(alias_ids),))} if alias_ids else {}
        return tuple((iid, number, key, aliases.get(iid, ()), private)
                     for iid, number, key, _, private in rows)

    return _INVENTORY.get_or_create(
        (weakref.ref(db), None if scope is None else tuple(sorted(scope))),
        read, shared=True, version=db.version(*OWNED_TABLES))


def _clone_summary(entry: dict) -> dict:
    return {
        "mode": entry["mode"],
        "baseline": entry["baseline"],
        "counts": Counter(entry["counts"]),
        "sites": {k: dict(v) for k, v in entry["sites"].items()},
        "items": [],
        "has_catalogue": entry["has_catalogue"],
        "released_regular": entry["released_regular"],
    }


def _clone_detail(entry):
    copy = _clone_summary(entry)
    copy["items"] = [dict(row, sources=list(row["sources"])) for row in entry["items"]]
    return copy


def _load_catalog_snapshot(db, uid: int, scope, cat_ver: tuple):
    from server.ai.search_and_curate import _norm_number, radar_work_key
    from server.ingest.inventory import owned_condition
    from server.db.text_norm import norm_query

    scope_key = None if scope is None else tuple(sorted(scope))
    cache_key = (weakref.ref(db), scope_key)
    hit = _CATALOG_SNAP_CACHE.get(cache_key, cat_ver)
    if hit is not None:
        return hit

    owned, args = owned_condition(scope)
    visible_sql = (f"{owned} AND NOT EXISTS(SELECT 1 FROM group_members gm JOIN smart_groups sg "
                   "ON sg.id=gm.group_id WHERE gm.item_id=ci.id AND sg.visibility_mode='private')")
    local_by_work = defaultdict(set)
    local_identity = {}
    library_keys = set()
    actor_names = defaultdict(set)
    canonical_names = defaultdict(set)
    with db.catalog_db() as c:
        for aid, canonical, raw in packed_rows(
                c, "SELECT id,canonical_name,aliases_json FROM actors",
                columns=("id", "canonical_name", "aliases_json")):
            nc = norm_query(canonical or "")
            if nc:
                canonical_names[nc].add(aid)
                actor_names[nc].add(aid)
            if raw and raw != "[]":
                try:
                    alternatives = json.loads(raw)
                except (TypeError, ValueError):
                    alternatives = []
                if isinstance(alternatives, list):
                    for value in alternatives:
                        if isinstance(value, str):
                            nv = norm_query(value)
                            if nv:
                                actor_names[nv].add(aid)
    for iid, num, ck, _, private in owned_rows(db, scope):
        if private:
            continue
        local_identity[iid] = ck
        for raw in (num, ck) if num != ck else (ck,):
            if raw and (number := _library_number("", raw, _norm_number)):
                local_by_work[radar_work_key(number)].add(iid)
                library_keys.add(catalog_code_key(number))

    snap = (actor_names, canonical_names, local_by_work, local_identity, library_keys, visible_sql, args)
    _CATALOG_SNAP_CACHE.publish(db, cache_key, cat_ver, snap, started=cat_ver)
    return snap


def projections(db, uid, names, detail=None, *, transaction=None):
    """Share inventory and user reads across the roster. Only the selected actor needs items."""
    from server.ai.search_and_curate import _norm_number, detect_noise, radar_work_key
    from server.ingest.inventory import inventory_scope
    from server.ingest.pool import radar_paused
    from server.db.text_norm import norm_query

    name_list = list(names)
    if not name_list and detail is None:
        return {}

    can_cache = transaction is None
    started = db.version(*_PROJECTION_TABLES)
    cat_ver = db.version(*_CATALOG_TABLES)
    roster = roster_inputs(db, uid) if can_cache else None
    user_ver = (db.version("radar_catalogue", "radar_subscriptions", "radar_items"), roster)
    today_iso = dt.date.today().isoformat()
    scope = inventory_scope(db, uid)
    scope_key = None if scope is None else tuple(sorted(scope))
    database = weakref.ref(db)

    version = (today_iso, cat_ver, user_ver)

    def actor_key(name):
        return database, uid, scope_key, name

    def remember(name, summary, full=None):
        if dt.date.today().isoformat() == today_iso:
            _ACTOR_SUMMARY_CACHE.publish(db, actor_key(name), version, summary, started=started)
            _ACTOR_DETAIL_CACHE.publish(db, actor_key(name), version, full, started=started)

    # On an actor page the roster still needs *all* counts. Reuse its warm
    # entries, query only missing names and keep the selected actor's detail
    # separate so that a summary cannot turn into a response with private items.
    result = {}
    if can_cache:
        missing = []
        for name in name_list:
            if name == detail:
                continue
            hit = _ACTOR_SUMMARY_CACHE.get(actor_key(name), version)
            if hit is None:
                missing.append(name)
            elif hit.get("_present"):
                result[name] = _clone_summary(hit)
        if detail is not None:
            selected = _ACTOR_DETAIL_CACHE.get(actor_key(detail), version)
            if selected is None:
                missing.append(detail)
            else:
                result[detail] = _clone_detail(selected)
                detail = None
        if not missing:
            return result
        name_list = missing

    targets = json.dumps(name_list)
    rows, alerts, linked = defaultdict(list), defaultdict(list), defaultdict(list)
    with (nullcontext(transaction) if transaction is not None else db.user_db()) as conn:
        for name, *row in packed_rows(
                conn, "SELECT target,number,site,title,released,folded,version FROM radar_catalogue "
                "WHERE user_id=? AND target IN (SELECT value FROM json_each(?))", (uid, targets),
                columns=("target", "number", "site", "title", "released", "folded", "version")):
            rows[name].append(row)
        if not rows and detail is None:
            if can_cache:
                for nm in name_list:
                    remember(nm, {"_present": False})
            return result
        # An empty catalogue still has a detail page with library-only works and old alerts.
        if detail is not None:
            rows.setdefault(detail, [])
        targets = json.dumps(list(rows))
        aliases = {}
        for name, raw in conn.execute(
                "SELECT target_value,aliases_json FROM radar_subscriptions WHERE user_id=? AND kind='actor' "
                "AND target_value IN (SELECT value FROM json_each(?))", (uid, targets)):
            try:
                value = json.loads(raw or "[]")
                aliases[name] = [x for x in value if isinstance(x, str)] if isinstance(value, list) else []
            except (TypeError, ValueError):
                aliases[name] = []
        subs = {name: (mode, day(baseline) or day(created)) for name, mode, baseline, created in conn.execute(
            "SELECT value,coalesce(s.mode,'full_backfill'),s.baseline_date,coalesce(s.created_at,f.created_at) "
            "FROM json_each(?) LEFT JOIN radar_subscriptions s ON s.user_id=? AND s.kind='actor' AND s.target_value=value "
            "LEFT JOIN radar_follows f ON f.user_id=? AND f.actor_key=value "
            "WHERE s.target_value IS NOT NULL OR f.actor_key IS NOT NULL", (targets, uid, uid))}
        if detail is not None and detail not in subs:
            raise LookupError
        for name, *alert in conn.execute(
                "SELECT actor_key,canonical_key,state,meta_json FROM radar_items WHERE user_id=? AND kind='actor' "
                "AND actor_key IN (SELECT value FROM json_each(?))", (uid, targets)):
            alerts[name].append(alert)
        if roster is None:
            # A pending user transaction must see its own changes.
            excluded = {_norm_number(r[0]) for r in conn.execute(
                "SELECT canonical_key FROM tombstone_ledger WHERE user_id=?", (uid,))}
            excluded.update(_norm_number(k) for k in radar_paused(conn, uid))
        else:
            excluded = {_norm_number(k) for k in roster[1]}

    actor_names, canonical_names, local_by_work, local_identity, library_keys, visible_sql, args = _load_catalog_snapshot(
        db, uid, scope, cat_ver,
    )
    with db.catalog_db() as c:
        matches = {}
        for name in rows:
            candidates = set()
            for value in [name, *aliases.get(name, [])]:
                candidates.update(actor_names.get(norm_query(value), ()))
            keys = {norm_query(value) for value in [name, *aliases.get(name, [])] if norm_query(value)}
            if len(candidates) == 1 or (1 < len(candidates) <= 3 and all(
                    any(actor_names[key] == {aid} or canonical_names[key] == {aid} for key in keys)
                    for aid in candidates)):
                matches[name] = candidates
        for name, aids in matches.items():
            for aid in aids:
                for item in c.execute(
                        "SELECT ci.number,ci.canonical_key,ci.title,ci.release_date,ci.runtime_sec "
                        "FROM item_actors ia JOIN catalog_items ci ON ci.id=ia.item_id "
                        f"WHERE ia.actor_id=? AND {visible_sql}", (aid, *args)):
                    linked[name].append(tuple(item))

    excluded_keys = {radar_work_key(number) for number in excluded}
    for name, (mode, baseline) in subs.items():
        evidence = rows[name]
        has_catalogue = bool(evidence)
        choices = supplement(evidence, alerts[name], linked[name], _norm_number, detect_noise)
        ignored = {radar_work_key(code) for code, state in choices.items() if state == "ignored"}
        keys = {code: radar_work_key(code) for code in {row[0] for row in evidence}}
        local = {code: local_by_work[key] for code, key in keys.items() if key in local_by_work}
        hidden = {code for code, key in keys.items() if key in excluded_keys or key in ignored}
        counts, sites, items = project(evidence, local, choices, hidden, baseline, work_keys=keys,
                                       library_keys=library_keys, details=name == detail, review_bonus=True)
        for item in items:
            hits = local.get(item["number"], set())
            if item["owned"] and len(hits) == 1:
                iid = next(iter(hits))
                item.update(canonical_key=local_identity[iid], metadata_id=iid)
        items.sort(key=lambda r: (r["released"], r["number"]), reverse=True)
        entry_out = dict(mode=mode, baseline=baseline, counts=counts, sites=sites, items=items,
                         has_catalogue=has_catalogue,
                         released_regular=counts["owned"] + counts["history"] + counts["recent"])
        result[name] = entry_out
        if can_cache:
            summary = {"_present": True, **_clone_summary(entry_out)} if has_catalogue else {"_present": False}
            # Summaries never include per-site detail, including on a cold deep link.
            summary["sites"] = {}
            full = _clone_detail(entry_out) if name == detail and len(items) <= 8192 else None
            remember(name, summary, full)
    if can_cache:
        for nm in name_list:
            if nm not in result:
                remember(nm, {"_present": False})
    return result


def directory(db, uid, name, view, offset, limit, query, site, *, transaction=None):
    with (nullcontext(transaction) if transaction is not None else db.user_db()) as conn:
        data = projections(db, uid, [name], name, transaction=conn)[name]
        check = conn.execute("SELECT resume_json,last_attempt FROM radar_checks WHERE user_id=? AND kind='actor' "
                             "AND target_value=?", (uid, name)).fetchone()
        report = (radar_coverage.public(check[0], name) if check else None) or {}
    sites, items = data["sites"], data["items"]
    for key, status in report.get("statuses", {}).items():
        fact = sites.setdefault(key, dict(count=0, unique=0, latest="", version="", behind=False))
        fact["status"] = status
        fact["problem"] = report.get("problems", {}).get(key, "")
    for key in ("avbase", "javdb", "javbus", "r18dev_local"):
        sites.setdefault(key, dict(count=0, unique=0, latest="", version="", behind=False, status="standby"))

    def compact(text):
        return re.sub(r"[\s._-]+", "", text).casefold()
    key = compact(query)
    visible = [r for r in items if (view == "all" or r["state"] == view or (view == "missing" and r["state"] in ("recent", "history")))
               and (not site or site in r["sources"]) and (not key or key in compact(r["number"]+" "+r["title"]))]
    confirmed = sum(item["owned"] for item in items)
    return dict(in_inventory=confirmed, released_regular=data["released_regular"],
                mode=data["mode"], baseline=data["baseline"], counts=data["counts"], sites=sites,
                total=len(items), matched=len(visible),
                phase="backfill" if report.get("prefix_missing") else report.get("phase") or ("continuing" if report.get("next_pages") else "pending"),
                pages=report.get("next_pages", {}), checked_at=check[1] if check else "",
                items=visible[offset:offset+limit] if limit is not None else visible[offset:])
