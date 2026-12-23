"""Per-user actor catalogue. Evidence is recorded before notification filters, never delivered here."""
from contextlib import nullcontext
import datetime as dt
import re
from collections import Counter, defaultdict

from server.ai import radar_coverage
from server.db.canonical import code_equivalence_key


def day(value):
    try:
        return dt.date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return ""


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
        elif len({d[:4] for d in dates}) > 1:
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


def project(rows, local, choices, excluded, baseline):
    """Pure read model. Mixed years or ambiguous local matches are reviewable, never automatic credits."""
    works = defaultdict(dict)
    for code, site, title, released, folded, version in rows:
        works[code][site] = (title, released, folded, version)
    # Leading zero variants may be aliases or different issues. Never credit one for the other.
    uncertain = _ambiguous_codes(set(works) | set(local))
    counts, sites = Counter(), {}
    items = []
    for code, sources in works.items():
        for site, (_, released, _, version) in sources.items():
            fact = sites.setdefault(site, dict(count=0, unique=0, latest="", version=""))
            fact["count"] += 1
            fact["unique"] += int(len(sources) == 1)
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
        elif len(hits) > 1 or (not hits and code in uncertain) or len({d[:4] for d in dates}) > 1:
            state = "review"
        elif choice == "folded_compilation" or (choice not in ("promoted_regular", "legit", "wanted", "new")
                                                and any(r[2] for r in sources.values())):
            state = "folded"
        elif hits:
            state = "owned"
        elif not released or not baseline or min(dates) < baseline <= max(dates):
            state = "undated"
        else:
            state = "upcoming" if released > dt.date.today().isoformat() else (
                "history" if released < baseline else "recent")
        counts[state] += 1
        items.append(dict(number=code, title=next((r[0] for r in sources.values() if r[0]), code),
                          released=released, state=state, sources=sorted(sources), owned=len(hits) == 1))
    for site, fact in sites.items():
        fact["behind"] = site not in ("library", "alert") and bool(
            fact["latest"] and baseline and fact["latest"] < baseline)
    return counts, sites, items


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


def directory(db, uid, name, view, offset, limit, query, site, *, transaction=None):
    from server.ai.search_and_curate import _norm_number, detect_noise, radar_work_key
    from server.ingest.inventory import inventory_scope, owned_condition
    from server.ingest.pool import radar_paused
    with (nullcontext(transaction) if transaction is not None else db.user_db()) as conn:
        sub = conn.execute("SELECT mode,baseline_date,created_at FROM radar_subscriptions "
                           "WHERE user_id=? AND kind='actor' AND target_value=?", (uid, name)).fetchone()
        if not sub:
            sub = conn.execute("SELECT 'full_backfill','',created_at FROM radar_follows "
                               "WHERE user_id=? AND actor_key=?", (uid,name)).fetchone()
        if not sub:
            raise LookupError
        baseline = day(sub[1]) or day(sub[2])
        check = conn.execute("SELECT resume_json,last_attempt FROM radar_checks WHERE user_id=? AND kind='actor' "
                             "AND target_value=?", (uid,name)).fetchone()
        report = (radar_coverage.public(check[0],name) if check else None) or {}
        rows = list(conn.execute("SELECT number,site,title,released,folded,version FROM radar_catalogue "
                                 "WHERE user_id=? AND target=?", (uid,name)))
        alerts = list(conn.execute(
            "SELECT canonical_key,state,meta_json FROM radar_items WHERE user_id=? AND kind='actor' AND actor_key=?",
            (uid, name)))
        excluded = {_norm_number(r[0]) for r in conn.execute(
            "SELECT canonical_key FROM tombstone_ledger WHERE user_id=?", (uid,))}
        excluded.update(_norm_number(k) for k in radar_paused(conn,uid))
    local = defaultdict(set)
    owned, args = owned_condition(inventory_scope(db, uid))
    visible_sql = (f"{owned} AND NOT EXISTS(SELECT 1 FROM group_members gm JOIN smart_groups sg "
                   "ON sg.id=gm.group_id WHERE gm.item_id=ci.id AND sg.visibility_mode='private')")
    with db.catalog_db() as c:
        linked = c.execute(
            "SELECT ci.number,ci.canonical_key,ci.title,ci.release_date,ci.runtime_sec FROM item_actors ia "
            "JOIN catalog_items ci ON ci.id=ia.item_id WHERE ia.actor_id=("
            "SELECT min(id) FROM actors WHERE canonical_name=? COLLATE NOCASE HAVING count(*)=1) "
            f"AND {visible_sql}", (name, *args))
        choices = supplement(rows, alerts, linked, _norm_number, detect_noise)
        if rows:
            for iid, num, ck in c.execute(
                    f"SELECT ci.id,ci.number,ci.canonical_key FROM catalog_items ci WHERE {visible_sql}", args):
                for raw in (num, ck):
                    if raw and (number := _library_number("", raw, _norm_number)):
                        local[number].add(iid)
    # Resolve aliases only in this read model; keep the original source evidence.
    local_by_work = defaultdict(set)
    for number, ids in local.items():
        local_by_work[radar_work_key(number)].update(ids)
    excluded_keys = {radar_work_key(number) for number in excluded}
    ignored_keys = {radar_work_key(number) for number, state in choices.items() if state == "ignored"}
    for row in rows:
        code = row[0]
        work_key = radar_work_key(code)
        if work_key in local_by_work:
            local[code].update(local_by_work[work_key])
        if work_key in excluded_keys or work_key in ignored_keys:
            excluded.add(code)
    rows = [(code, source, title, released,
             folded if folded == -1 else int(bool(folded or detect_noise(code, title))), version)
            for code, source, title, released, folded, version in rows]
    counts, sites, items = project(rows, local, choices, excluded, baseline)
    grouped = {}
    priority = {"ignored": 7, "review": 6, "folded": 5, "owned": 4, "undated": 3,
                "upcoming": 2, "recent": 1, "history": 1}
    for item in items:
        identity = (radar_work_key(item["number"]), item["state"] == "folded")
        old = grouped.get(identity)
        if old is None:
            grouped[identity] = item
            continue
        sources = sorted(set(old["sources"]) | set(item["sources"]))
        if priority.get(item["state"], 0) > priority.get(old["state"], 0):
            grouped[identity] = item
        grouped[identity]["sources"] = sources
    items = list(grouped.values())
    counts = Counter(item["state"] for item in items)
    for key, status in report.get("statuses", {}).items():
        fact = sites.setdefault(key, dict(count=0, unique=0, latest="", version="", behind=False))
        fact["status"] = status
        fact["problem"] = report.get("problems", {}).get(key, "")
    for key in ("avbase", "javdb", "javbus", "r18dev_local"):
        sites.setdefault(key, dict(count=0, unique=0, latest="", version="", behind=False, status="standby"))

    def compact(text):
        return re.sub(r"[\s._-]+", "", text).casefold()
    key = compact(query)
    visible = [r for r in items if (view == "all" or r["state"] == view)
               and (not site or site in r["sources"]) and (not key or key in compact(r["number"]+" "+r["title"]))]
    visible.sort(key=lambda r: (r["released"], r["number"]), reverse=True)
    confirmed = sum(item["owned"] for item in items)
    return dict(in_inventory=confirmed, released_regular=counts["owned"] + counts["history"] + counts["recent"],
                mode=sub[0], baseline=baseline, counts=counts, sites=sites, total=len(items), matched=len(visible),
                phase="backfill" if report.get("prefix_missing") else report.get("phase") or ("continuing" if report.get("next_pages") else "pending"),
                pages=report.get("next_pages", {}), checked_at=check[1] if check else "",
                items=visible[offset:offset+limit] if limit is not None else visible[offset:])
