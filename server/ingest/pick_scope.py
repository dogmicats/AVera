"""Personal radar gaps and independent facets, evaluated before pagination."""
from collections import Counter
import datetime as dt
import json

from fastapi import HTTPException


def cutoff(value):
    if not value:
        return ""
    try:
        moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if moment.tzinfo:
            return moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError):
        pass
    raise HTTPException(422, "请选择有效的发现时间。")


def gap_scope(ctx, uid, actor_id):
    # Resolve membership from the viewer's own radar. Never accept a client key list.
    feed = ctx.search_curate.get_radar_feed(user_id=uid, group=False)
    rows = [it for it in feed["regular_items"] if not it["owned"]]
    name = ""
    if actor_id:
        with ctx.db.catalog_for_user(uid) as cat:
            row = cat.execute("SELECT canonical_name FROM actors WHERE id=?", (actor_id,)).fetchone()
        if not row:
            return "", {}
        name = row[0]
        rows = [it for it in rows if it["kind"] == "actor" and it["actor_key"].lower() == name.lower()]
        if name in feed["follows"]:
            from server.ai.radar_gaps import selection
            try:
                items = selection(ctx.db, uid, name)["items"]
            except LookupError:
                return "", {}
            return name, {item["number"]: item["released"] for item in items
                          if item["state"] in ("recent", "history")}
        if not rows and name not in feed["follows"]:
            name = ""
    return name, {it["canonical_key"]: it.get("release_date") for it in ctx.search_curate.merge_matches(rows)}


def period(value, today):
    try:
        day = dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return "unknown"
    if day > today:
        return "future"
    return "recent" if (today - day).days <= 180 else "past"


def narrow(idx, gap, after, window):
    keys = set(idx.groups)
    scope = None
    dates = {}
    if gap is not None:
        actor, dates = gap
        keys.intersection_update(dates)
        folded = sum(idx.groups[k].state == "folded_compilation" for k in keys)
        visible = sum(idx.groups[k].matches("") for k in keys)
        scope = dict(actor=actor, total=len(dates), visible=visible, folded=folded,
                     excluded=len(dates) - visible - folded)
    if after:
        keys = {k for k in keys if idx.discovered[k] >= after}
    if window:
        today = dt.date.today()
        def released(k):
            value = idx.release_dates.get(k) or dates.get(k)
            if not value:
                for row in idx.groups[k].rows:
                    try:
                        value = json.loads(row["meta_json"] or "{}").get("release_date")
                    except (ValueError, AttributeError, TypeError):
                        continue
                    if value:
                        break
            return period(value, today)
        keys = {k for k in keys if released(k) == window}
    if gap is not None or after or window:
        idx.matches = keys if idx.matches is None else idx.matches.intersection(keys)
    return scope


def facets(c, uid, idx, state):
    """Count a work once per alternative source within the current non-source filters."""
    from server.ingest.work_intake import _sources, source_key
    selected = {g.key for g in idx.view("", state)}
    counts = Counter({"all": len(selected)})
    for k in selected:
        counts.update(idx.groups[k].channels)
    # Legacy deep links classify a syndicated change relative to its own source.
    overrides = {}
    if state in ("recent", "history"):
        for origin, k, old in c.execute(
                "SELECT s.origin,e.canonical_key,e.historical FROM work_sync_entries e "
                "JOIN work_sync_sources s USING(scope) WHERE s.user_id=? "
                "AND e.outcome IN ('visible','tracking','owned')", (uid,)):
            overrides[origin, k] = bool(old)
    labels = {}
    for ch, label, k, _ in _sources(c, uid):
        match = k in selected
        if ch == "rss_forum" and (label, k) in overrides:
            match = (k in idx.groups and idx.groups[k].matches("") and
                     (idx.matches is None or k in idx.matches) and
                     overrides[label, k] == (state == "history"))
        if match:
            if (ch, label) not in labels:
                labels[ch, label] = source_key(uid, ch, label)
            counts[labels[ch, label]] += 1
    return dict(counts)
