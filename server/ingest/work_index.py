"""One work per account before counting, searching and paginating. No changes on read."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace as dc_replace
import hashlib
import json
import re

from server.ingest import pool_sources
from server.ingest.work_records import dumps

REVIEW = {"pending", "new", "upgrade_available"}
INACTIVE = {"owned_sufficient", "tombstoned", "folded_compilation"}
PRIORITY = {"tombstoned": 9, "wanted": 7, "deferred": 6, "upgrade_available": 5, "fulfilled": 4,
            "pending": 3, "new": 3, "owned_sufficient": 1}


def revision(rows, version):
    records = sorted((r["id"], r["updated_at"], r["decision"]) for r in rows)
    return hashlib.sha256(dumps([version, records]).encode()).hexdigest()


def unopened_revision(uid, iid, key):
    return hashlib.sha256(dumps(["library", uid, iid, key]).encode()).hexdigest()


def current_revision(c, uid, key):
    rows = c.execute("SELECT id,updated_at,decision FROM subscription_pool_items "
                     "WHERE user_id=? AND canonical_key=?", (uid, key)).fetchall()
    mark = c.execute("SELECT version FROM work_decisions WHERE user_id=? AND canonical_key=?",
                     (uid, key)).fetchone()
    return revision(rows, mark[0] if mark else 0)


def record(c, uid, key, iid, decision, now, *, previous=None):
    # The last action is reversible, never the file, edition, delivery or task.
    c.execute("INSERT INTO work_decisions(user_id,canonical_key,item_id,decision,version,previous_json,updated_at) "
              "SELECT id,?,?,?,1,?,? FROM users WHERE id=? AND is_disabled=0 "
              "ON CONFLICT(user_id,canonical_key) DO UPDATE SET version=version+1,decision=excluded.decision,"
              "item_id=excluded.item_id,previous_json=excluded.previous_json,updated_at=excluded.updated_at",
              (key, iid, decision, dumps(previous or {}), now, uid))


def before_choice(c, uid, key):
    args = (uid, key)
    rows = [list(r) for r in c.execute(
        "SELECT id,decision FROM subscription_pool_items WHERE user_id=? AND canonical_key=?", args)]
    radar = [list(r) for r in c.execute(
        "SELECT kind,actor_key,state FROM radar_items WHERE user_id=? AND canonical_key=?", args)]
    selected = c.execute("SELECT item_id,decision FROM work_decisions WHERE user_id=? AND canonical_key=?",
                         args).fetchone()
    return {"items": rows, "radar": radar, "selection": list(selected) if selected else []}


def revert(c, uid, key, iid, version, now):
    """Undo the immediately preceding choice, only from its exact response."""
    row = c.execute("SELECT * FROM work_decisions WHERE user_id=? AND canonical_key=?", (uid, key)).fetchone()
    if not version or not row or row["item_id"] != iid or version != current_revision(c, uid, key):
        raise ValueError("这部作品已经有新的决定，请刷新后再查看。")
    old = json.loads(row["previous_json"])
    if not old.get("items"):
        raise ValueError("没有可撤销的选择，请刷新后再查看。")
    if row["decision"] == "tombstoned":
        if not c.execute("DELETE FROM tombstone_ledger WHERE user_id=? AND canonical_key=? AND created_at=?",
                         (uid, key, row["updated_at"])).rowcount:
            raise ValueError("跳过记录已变更，请在历史中核对。")
    elif c.execute("SELECT 1 FROM tombstone_ledger WHERE user_id=? AND canonical_key=?", (uid, key)).fetchone():
        raise ValueError("这部作品已跳过，请在历史中核对。")
    c.executemany("UPDATE subscription_pool_items SET decision=?,updated_at=? WHERE user_id=? "
                  "AND canonical_key=? AND id=?", [(st, now, uid, key, rid) for rid, st in old["items"]])
    c.executemany("UPDATE radar_items SET state=?,updated_at=? WHERE user_id=? AND canonical_key=? "
                  "AND kind=? AND actor_key=? AND updated_at=?",
                  [(st, now, uid, key, kind, actor, row["updated_at"]) for kind, actor, st in old["radar"]])
    selected = old["selection"] or max(old["items"], key=lambda v: (PRIORITY.get(v[1], 2), v[0]))
    record(c, uid, key, *selected, now)


def historical_stage(values):
    """Never order past choices by import time. A reference is a reconciliation hint, not a receipt."""
    stages = set()
    for value in values:
        if not isinstance(value, dict) or not re.fullmatch("[a-f0-9]{64}", str(value.get("reference"))):
            continue
        pair = value.get("decision"), value.get("stage")
        if pair in (("wanted", "queued"), ("wanted", "verify"), ("ignored", "ignored")):
            stages.add(pair[1])
        else:
            stages.add("uncertain")
    if stages == {"queued", "verify"}:
        return "verify"
    return (next(iter(stages)) if len(stages) == 1 else "uncertain") if stages else ""


def remember_history(c, uid, key, rows, now):
    """Keep only the signed adapter's explicit mappings across disable and reinstall.

    Never infer click order from a legacy update time. A changed reference or
    disputed mapping cannot grant a new choice or redirect the sender.
    """
    for row in rows:
        stage = historical_stage([row])
        if stage not in ("ignored", "queued", "verify"):
            continue
        c.execute(
            "INSERT INTO work_prior_choices VALUES(?,?,?,?,?) "
            "ON CONFLICT(user_id,canonical_key,reference) DO UPDATE SET stage=CASE "
            "WHEN stage=excluded.stage THEN stage WHEN stage IN ('queued','verify') AND "
            "excluded.stage IN ('queued','verify') THEN 'verify' ELSE 'uncertain' END, "
            "observed_at=excluded.observed_at WHERE stage!=excluded.stage",
            (uid, key, row["reference"], stage, now),
        )


def prior_stages(c, uid, keys, active):
    if not keys:
        return {}
    result = {}
    for key, ref, stage in c.execute(
            "SELECT canonical_key,reference,stage FROM work_prior_choices WHERE user_id=? "
            "AND canonical_key IN (SELECT value FROM json_each(?))", (uid, dumps(sorted(keys)))):
        result.setdefault(key, []).append({"decision": "ignored" if stage == "ignored" else "wanted",
                                          "stage": stage, "reference": ref})
    return {k: historical_stage([*result.get(k, ()), *active.get(k, ())])
            for k in set(result).union(active).intersection(keys)}


def radar_conflicts(c, uid, only="", *, work_keys=None):
    """Reclassify old actor picks on read without changing saved decisions or deliveries."""
    clause = " AND r.number=?" if only else ""
    args = (uid, only) if only else (uid,)
    if work_keys is not None:
        clause = " AND r.number IN (SELECT value FROM json_each(?))"
        args = (uid, dumps(sorted(work_keys)))
    return {r[0] for r in c.execute(
        "SELECT r.number FROM radar_catalogue r JOIN subscription_pool_items p "
        "ON p.user_id=r.user_id AND p.canonical_key=r.number AND p.channel='actor_radar' "
        "LEFT JOIN radar_subscriptions s ON s.user_id=r.user_id AND s.kind='actor' AND s.target_value=r.target "
        "WHERE r.user_id=? AND p.decision IN ('pending','new','upgrade_available')" + clause +
        " GROUP BY r.target,r.number HAVING min(r.folded)<0 OR "
        "(min(substr(nullif(r.released,''),1,4))<>max(substr(nullif(r.released,''),1,4)) "
        "AND (julianday(max(r.released))-julianday(min(nullif(r.released,''))) > 60 "
        "OR julianday(max(r.released)) IS NULL OR julianday(min(nullif(r.released,''))) IS NULL)) OR "
        "(min(nullif(r.released,''))<s.baseline_date AND max(r.released)>=s.baseline_date)",
        args)}


def pending_history(c, uid, key, hints=None):
    """Return exactly the prior-only stage that blocks a new work choice."""
    if not key or c.execute("SELECT 1 FROM work_decisions WHERE user_id=? AND canonical_key=?",
                            (uid, key)).fetchone():
        return ""
    if c.execute("SELECT 1 FROM subscription_pool_items WHERE user_id=? AND canonical_key=? AND "
                 "decision NOT IN ('new','pending','upgrade_available')", (uid, key)).fetchone():
        return ""
    previous = prior_stages(c, uid, {key}, hints or {}).get(key, "")
    return previous or ("uncertain" if radar_conflicts(c, uid, key) else "")


def guard_history(c, uid, key, hints=None):
    if pending_history(c, uid, key, hints):
        raise ValueError("已有历史决定或回执，请先核对原记录。未再次提交。")


@dataclass
class Group:
    key: str
    rows: list
    state: str
    lead: int
    channels: set
    stamp: str
    first: str
    backfill: bool
    version: int
    history: str = ""
    noise_reason: str = ""

    def matches(self, state):
        if state == "review":
            return self.state in REVIEW
        if state in ("recent", "history"):
            return bool(self.first) and self.backfill == (state == "history") and self.state not in INACTIVE
        if state == "new":
            return self.state in ("pending", "new")
        return self.state == state if state else self.state not in INACTIVE


def actor_matches(c, uid, actor_keys, actor_names):
    # Membership is request-local. Do not bake it into the shared counts.
    names_cf = {str(n).strip().casefold() for n in (actor_names or ()) if str(n or "").strip()}
    sub_names = [n for n in names_cf if len(n) >= 2]
    actor_matched = set(actor_keys or ())
    if names_cf:
        for k, fj in c.execute("SELECT canonical_key,fields_json FROM personal_works WHERE user_id=?", (uid,)):
            if k in actor_matched:
                continue
            try:
                acts = json.loads(fj or "{}").get("actors") or []
            except (TypeError, ValueError):
                acts = []
            if any(str(a).strip().casefold() in names_cf for a in acts if a):
                actor_matched.add(k)
        for k, dj in c.execute("SELECT canonical_key,data_json FROM work_review_cache WHERE user_id=?", (uid,)):
            if k in actor_matched:
                continue
            try:
                acts = json.loads(dj or "{}").get("actors") or []
            except (TypeError, ValueError):
                acts = []
            if any(str(a).strip().casefold() in names_cf for a in acts if a):
                actor_matched.add(k)
        for k, akey in c.execute("SELECT canonical_key,actor_key FROM radar_items WHERE user_id=? AND kind='actor'", (uid,)):
            if k not in actor_matched and str(akey or "").strip().casefold() in names_cf:
                actor_matched.add(k)
        for k, mj in c.execute("SELECT canonical_key,meta_json FROM subscription_pool_items WHERE user_id=?", (uid,)):
            if k in actor_matched or not mj:
                continue
            try:
                meta = json.loads(mj)
            except (TypeError, ValueError):
                continue
            if not isinstance(meta, dict):
                continue
            m_acts = [a for a in (meta.get("actors") or []) if isinstance(a, str)]
            if isinstance(meta.get("actor_name"), str) and meta["actor_name"]:
                m_acts.append(meta["actor_name"])
            if any(a.strip().casefold() in names_cf for a in m_acts):
                actor_matched.add(k)
                continue
            if sub_names:
                title_cf = str(meta.get("title") or "").casefold()
                if title_cf and any(n in title_cf for n in sub_names):
                    actor_matched.add(k)
    return actor_matched


class WorkIndex:
    def __init__(self, c, uid, *, plugin=None, denied=(), search="", only="",
                 actor_keys=None, actor_names=None, work_keys=None):
        self.groups = {}
        self.counts = Counter()
        self.per_channel = defaultdict(Counter)
        self.archive = pool_sources.archive(c, uid)
        self.issues = c.execute(
            "SELECT count(*) FROM work_unresolved i LEFT JOIN work_issue_details d ON i.user_id=d.user_id AND "
            "i.reference=d.reference WHERE i.user_id=? AND coalesce(d.resolved_key,'')=''", (uid,)).fetchone()[0]
        self.matches = None
        self.release_dates = {}
        self.discovered = {}
        if search:
            q = search.strip().casefold()[:96]
            c.create_function("match_text", 1, lambda v: int(q in str(v or "").casefold()))
            self.matches = {x[0] for x in c.execute(
                """SELECT canonical_key FROM subscription_pool_items WHERE user_id=? AND
                (match_text(canonical_key) OR match_text(CASE WHEN json_valid(meta_json)
                  THEN json_extract(meta_json,'$.title') END))
                UNION SELECT canonical_key FROM personal_works WHERE user_id=? AND
                  (match_text(json_extract(fields_json,'$.actors')) OR match_text(json_extract(fields_json,'$.title'))
                    OR match_text(json_extract(fields_json,'$.series')))""", (uid, uid))}
        self.actor_compatible = True
        if actor_keys is not None or actor_names is not None:
            actor_matched = actor_matches(c, uid, actor_keys, actor_names)
            self.matches = actor_matched if self.matches is None else (self.matches & actor_matched)
        # A compact radar page already knows its complete set of cards, including
        # bonus editions. Filter each source consistently; decision precedence,
        # receipts, conflict checks and plugin history stay on the original path.
        comparison = "=?" if only else ""
        args = (uid, only) if only else (uid,)
        if work_keys is not None:
            if only:
                raise ValueError("choose a single key or a set of works")
            comparison = " IN (SELECT value FROM json_each(?))"
            args = (uid, dumps(sorted(work_keys)))
        where = " WHERE user_id=?" + (" AND canonical_key" + comparison if comparison else "")
        choices = {row["canonical_key"]: row for row in c.execute(
            "SELECT canonical_key,item_id,version FROM work_decisions" + where, args)}
        archived = {k: (t, bool(h)) for k, t, h in c.execute(
            "SELECT canonical_key,created_at,historical FROM personal_works" + where + " AND reused=0", args)}
        # A new edition on an older work is fresh in its source. It must not
        # change the library's original date, or the time of the user's choice.
        incoming = {}
        for key, moment, backlog, outcome in c.execute(
                "SELECT e.canonical_key,e.changed,e.historical,e.outcome FROM work_sync_entries e "
                "JOIN work_sync_sources s USING(scope) WHERE s.user_id=? AND e.outcome IN "
                "('visible','tracking','owned')"+(" AND e.canonical_key" + comparison if comparison else "")+
                " ORDER BY e.historical DESC,e.changed", args):
            from server.ingest.source_changes import stamp
            incoming[key] = (stamp(moment), bool(backlog), outcome)
        ignored = {x[0] for x in c.execute("SELECT canonical_key FROM tombstone_ledger" + where, args)}
        by_work = defaultdict(list)
        meta_expr = (
            "meta_json"
            if (actor_keys is not None or actor_names is not None or only)
            else "CASE WHEN decision IN ('pending','new','upgrade_available') THEN meta_json ELSE '' END AS meta_json"
        )
        for row in c.execute(
            f"SELECT id,canonical_key,decision,channel,updated_at,{meta_expr},created_at,"
            "strftime('%Y-%m-%dT%H:%M:%SZ',created_at) AS discovered_utc FROM subscription_pool_items" + where, args,
        ):
            if row["canonical_key"] not in denied:
                by_work[row["canonical_key"]].append(row)
        radar_folded = {}
        radar_promoted = set()
        for rkey, rstate, rmeta in c.execute(
            "SELECT canonical_key,state,meta_json FROM radar_items" + where
            + " AND state IN ('folded_compilation','promoted_regular','legit')", args,
        ):
            if rstate in ("promoted_regular", "legit"):
                radar_promoted.add(rkey)
            elif rstate == "folded_compilation" and rkey not in radar_folded:
                try:
                    radar_folded[rkey] = str(json.loads(rmeta or "{}").get("noise_reason") or "合集/特典")
                except (TypeError, ValueError):
                    radar_folded[rkey] = "合集/特典"
        active_keys = {k for k in by_work if k not in ignored}
        review_meta_by_key = {}
        if active_keys:
            for k, rel_d, ttl, rt_s, acts_j, tags_j in c.execute(
                "SELECT canonical_key,"
                "json_extract(fields_json,'$.release_date'),"
                "json_extract(fields_json,'$.title'),"
                "json_extract(fields_json,'$.runtime_sec'),"
                "json_extract(fields_json,'$.actors'),"
                "json_extract(fields_json,'$.tags') "
                "FROM personal_works" + where, args,
            ):
                if k not in active_keys:
                    continue
                try:
                    acts = json.loads(acts_j) if acts_j else []
                except (TypeError, ValueError):
                    acts = []
                try:
                    tgs = json.loads(tags_j) if tags_j else []
                except (TypeError, ValueError):
                    tgs = []
                review_meta_by_key[k] = {
                    "release_date": rel_d or "",
                    "title": ttl or "",
                    "runtime_sec": int(rt_s or 0),
                    "actors": acts if isinstance(acts, list) else [],
                    "tags": tgs if isinstance(tgs, list) else [],
                }
            for k, dj in c.execute("SELECT canonical_key,data_json FROM work_review_cache" + where, args):
                if k not in active_keys:
                    continue
                try:
                    d = json.loads(dj or "{}")
                except (TypeError, ValueError):
                    continue
                cur_d = review_meta_by_key.get(k) or {}
                review_meta_by_key[k] = {
                    "release_date": cur_d.get("release_date") or d.get("release_date") or "",
                    "title": cur_d.get("title") or d.get("title") or "",
                    "runtime_sec": max(int(cur_d.get("runtime_sec") or 0), int(d.get("runtime_sec") or 0)),
                    "actors": cur_d.get("actors") if len(cur_d.get("actors") or []) >= len(d.get("actors") or []) else (d.get("actors") or []),
                    "tags": list(dict.fromkeys([*(cur_d.get("tags") or []), *(d.get("tags") or [])])),
                }
        from server.ai.search_and_curate import detect_noise
        look_up = {key for key, rows in by_work.items() if key not in choices and key not in ignored
                   and all(r["decision"] in REVIEW for r in rows)}
        active = plugin.review_history(uid, look_up) if plugin and look_up else {}
        old = prior_stages(c, uid, look_up, active)
        if look_up:
            for key in radar_conflicts(c, uid, only, work_keys=look_up if work_keys is not None else None) & look_up:
                old.setdefault(key, "uncertain")
        for key, rows in by_work.items():
            choice = choices.get(key)
            best = max(rows, key=lambda v: (PRIORITY.get(v["decision"], 2), v["updated_at"], v["id"]))
            if choice:
                # A newer file arrival may finish the selected target. It does not remove the decision.
                chosen = next((r for r in rows if r["id"] == choice["item_id"]), None)
                if chosen and chosen["decision"] not in REVIEW:
                    best = chosen
            state = best["decision"]
            previous = old.get(key, "")
            noise_reason = ""
            if key in ignored or previous == "ignored":
                state = "tombstoned"
            elif previous in ("queued", "verify"):
                state = "wanted"
            elif previous == "uncertain":
                state = "needs_review"
                self.issues += 1
            elif state in REVIEW and key not in choices and key not in radar_promoted:
                if key in radar_folded:
                    noise_reason = radar_folded[key]
                else:
                    # The actor path reads metadata from non-review siblings as
                    # well. Mixed decisions can change noise detection.
                    if any(r["decision"] not in REVIEW for r in rows):
                        self.actor_compatible = False
                    rm = review_meta_by_key.get(key) or {}
                    p_title = ""
                    p_rt = int(rm.get("runtime_sec") or 0)
                    p_actors = list(rm.get("actors") or [])
                    p_tags = list(rm.get("tags") or [])
                    for r in rows:
                        try:
                            pm = json.loads(r["meta_json"] or "{}")
                        except (TypeError, ValueError):
                            pm = {}
                        if not isinstance(pm, dict):
                            continue
                        if not p_title and pm.get("title") and pm.get("title") != key:
                            p_title = str(pm["title"])
                        p_rt = max(p_rt, int(pm.get("runtime_sec") or 0))
                        if len(pm.get("actors") or []) > len(p_actors):
                            p_actors = list(pm["actors"])
                        if pm.get("tags"):
                            p_tags = list(dict.fromkeys([*p_tags, *pm["tags"]]))
                    noise_reason = detect_noise(
                        key, p_title or str(rm.get("title") or ""), p_rt // 60, p_tags, len(p_actors),
                    )
                if noise_reason:
                    state = "folded_compilation"
            channels = {self.archive.source(r, {})[0] for r in rows}
            first, backlog = archived.get(key, ("", False))
            updated = max(r["updated_at"] for r in rows)
            if key in incoming:
                event_at, is_history, outcome = incoming[key]
                if not first or not is_history or backlog:
                    first, backlog = event_at, is_history
                    updated = event_at if backlog else max(event_at, updated)
                if not choice and not previous and state in REVIEW:
                    if outcome == "tracking":
                        state = "wanted"
                    elif outcome == "owned":
                        state = "fulfilled"
            entry = Group(key, rows, state, best["id"], channels, updated,
                          first, backlog, choice["version"] if choice else 0, previous, noise_reason)
            # Pool records can use offsets or fractional seconds. Compare their
            # first instant at the same UTC precision as the viewer's cutoff.
            self.discovered[key] = min((r["discovered_utc"] for r in rows if r["discovered_utc"]), default="")
            info = review_meta_by_key.get(key) or {}
            if info.get("release_date"):
                self.release_dates[key] = info["release_date"]
            self.groups[key] = entry
            self.counts[state] += 1
            for bucket in ("review", "recent", "history"):
                if entry.matches(bucket):
                    self.counts[bucket] += 1
            for ch in channels:
                self.per_channel[ch][state] += 1
        for name in ("review", "recent", "history", "wanted", "folded_compilation"):
            self.counts.setdefault(name, 0)

    def clone(self) -> "WorkIndex":
        dup = object.__new__(WorkIndex)
        dup.groups = {k: dc_replace(g) for k, g in self.groups.items()}
        dup.counts = Counter(self.counts)
        dup.per_channel = defaultdict(Counter, {k: Counter(v) for k, v in self.per_channel.items()})
        dup.archive = self.archive
        dup.issues = self.issues
        dup.matches = None
        dup.actor_compatible = self.actor_compatible
        dup.release_dates = dict(self.release_dates)
        dup.discovered = dict(self.discovered)
        return dup

    def view(self, channel="", state=""):
        selected = [g for g in self.groups.values() if g.matches(state)
                    and (not channel or channel in g.channels)
                    and (self.matches is None or g.key in self.matches)]
        latest = state in ("recent", "history")
        selected.sort(key=lambda g: (not g.backfill, g.first if latest else g.stamp, g.lead), reverse=True)
        return selected

    def summary(self):
        return {k: self.counts[k] for k in ("recent", "review", "wanted", "history")} | {"issues": self.issues}

    def rows(self, c, uid, entries, channel=""):
        ids = [r["id"] for g in entries for r in g.rows]
        by_id = {r["id"]: dict(r) for r in c.execute(
            "SELECT * FROM subscription_pool_items WHERE user_id=? AND id IN (SELECT value FROM json_each(?))",
            (uid, json.dumps(ids)))}
        for entry in entries:
            selected = [by_id[r["id"]] for r in entry.rows]
            selected.sort(key=lambda r: (bool(channel and self.archive.source(r, {})[0] == channel),
                                         r["id"] == entry.lead, r["id"]), reverse=True)
            yield entry, selected
