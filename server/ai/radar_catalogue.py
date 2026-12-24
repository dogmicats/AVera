"""Per-user actor catalogue. Evidence is recorded before notification filters, never delivered here."""
from contextlib import nullcontext
import datetime as dt
import json
import re
from collections import Counter, defaultdict

from server.ai import radar_coverage
from server.db.canonical import code_equivalence_key


def day(value):
    try:
        return dt.date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return ""


def _date_conflict(dates):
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


def card_media(found, rows):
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
            result[key] = dumps(dict(cover=cover or stills[0], stills=stills, runtime_sec=runtime))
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
        groups[code_equivalence_key(code)].add(code)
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


def project(rows, local, choices, excluded, baseline, *, work_keys=None, library_keys=(), details=True):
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
    uncertain.update(code for code in works if code not in local and code_equivalence_key(code) in library_keys)
    priority = {"ignored": 7, "review": 6, "folded": 5, "owned": 4, "undated": 3,
                "upcoming": 2, "recent": 1, "history": 1}
    states, sites, items = {}, {}, {}
    today = dt.date.today().isoformat()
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
                                                and (detect_noise(code, "") or all(r[2] or bool(detect_noise(code, r[0])) for r in sources.values()))):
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


def projections(db, uid, names, detail=None, *, transaction=None):
    """Share inventory and user reads across the roster. Only the selected actor needs items."""
    from server.ai.search_and_curate import _norm_number, detect_noise, radar_work_key
    from server.ingest.inventory import inventory_scope, owned_condition
    from server.ingest.pool import radar_paused

    targets = json.dumps(list(names))
    rows, alerts, linked = defaultdict(list), defaultdict(list), defaultdict(list)
    with (nullcontext(transaction) if transaction is not None else db.user_db()) as conn:
        for name, *row in conn.execute(
                "SELECT target,number,site,title,released,folded,version FROM radar_catalogue "
                "WHERE user_id=? AND target IN (SELECT value FROM json_each(?))", (uid, targets)):
            rows[name].append(row)
        if not rows and detail is None:
            return {}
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
        excluded = {_norm_number(r[0]) for r in conn.execute(
            "SELECT canonical_key FROM tombstone_ledger WHERE user_id=?", (uid,))}
        excluded.update(_norm_number(k) for k in radar_paused(conn, uid))

    owned, args = owned_condition(inventory_scope(db, uid))
    visible_sql = (f"{owned} AND NOT EXISTS(SELECT 1 FROM group_members gm JOIN smart_groups sg "
                   "ON sg.id=gm.group_id WHERE gm.item_id=ci.id AND sg.visibility_mode='private')")
    local_by_work = defaultdict(set)
    local_identity = {}
    library_keys = set()
    with db.catalog_db() as c:
        from server.db.text_norm import norm_query
        actor_names = defaultdict(set)
        canonical_names = defaultdict(set)
        for aid, canonical, raw in c.execute("SELECT id,canonical_name,aliases_json FROM actors"):
            if norm_query(canonical or ""):
                canonical_names[norm_query(canonical)].add(aid)
            try:
                alternatives = json.loads(raw or "[]")
            except (TypeError, ValueError):
                alternatives = []
            if not isinstance(alternatives, list):
                alternatives = []
            for value in [canonical, *alternatives]:
                if isinstance(value, str) and norm_query(value):
                    actor_names[norm_query(value)].add(aid)
        matches = {}
        for name in rows:
            candidates = set()
            for value in [name, *aliases.get(name, [])]:
                candidates.update(actor_names.get(norm_query(value), ()))
            # Distinct alias names can point to separate unmerged actor records;
            # a shared name alone cannot disambiguate same-name people.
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
        if any(rows.values()) or alerts or linked:
            for iid, num, ck in c.execute(
                    f"SELECT ci.id,ci.number,ci.canonical_key FROM catalog_items ci WHERE {visible_sql}", args):
                local_identity[iid] = ck
                for raw in {num, ck}:
                    if raw and (number := _library_number("", raw, _norm_number)):
                        local_by_work[radar_work_key(number)].add(iid)
                        library_keys.add(code_equivalence_key(number))

    excluded_keys = {radar_work_key(number) for number in excluded}
    result = {}
    for name, (mode, baseline) in subs.items():
        evidence = rows[name]
        has_catalogue = bool(evidence)
        choices = supplement(evidence, alerts[name], linked[name], _norm_number, detect_noise)
        ignored = {radar_work_key(code) for code, state in choices.items() if state == "ignored"}
        keys = {code: radar_work_key(code) for code in {row[0] for row in evidence}}
        local = {code: local_by_work[key] for code, key in keys.items() if key in local_by_work}
        hidden = {code for code, key in keys.items() if key in excluded_keys or key in ignored}
        def current_fold(code, title, folded):
            if folded == -1:
                return -1
            detected = bool(detect_noise(code, title))
            if (folded == 1 and title and not detect_noise(code, "") and not detected
                    and re.search(r"生写真|チェキセット|ブルーレイディスク|特典付き|特典DVD付き|【FANZA限定】", title)):
                return 0
            return int(bool(folded or detected))

        normalized = ((code, source, title, released,
                       current_fold(code, title, folded), version)
                      for code, source, title, released, folded, version in evidence)
        counts, sites, items = project(normalized, local, choices, hidden, baseline, work_keys=keys,
                                       library_keys=library_keys, details=name == detail)
        for item in items:
            hits = local.get(item["number"], set())
            if item["owned"] and len(hits) == 1:
                iid = next(iter(hits))
                item.update(canonical_key=local_identity[iid], metadata_id=iid)
        items.sort(key=lambda r: (r["released"], r["number"]), reverse=True)
        result[name] = dict(mode=mode, baseline=baseline, counts=counts, sites=sites, items=items,
                            has_catalogue=has_catalogue,
                            released_regular=counts["owned"] + counts["history"] + counts["recent"])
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
