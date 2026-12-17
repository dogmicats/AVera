"""One work per account before counting, searching and paginating. No changes on read."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
import re

from server.ingest import pool_sources
from server.ingest.work_records import dumps

REVIEW = {"pending", "new", "upgrade_available"}
INACTIVE = {"owned_sufficient", "tombstoned"}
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


def guard_history(c, uid, key, hints=None):
    if not key or c.execute("SELECT 1 FROM work_decisions WHERE user_id=? AND canonical_key=?",
                            (uid, key)).fetchone():
        return
    if c.execute("SELECT 1 FROM subscription_pool_items WHERE user_id=? AND canonical_key=? AND "
                 "decision NOT IN ('new','pending','upgrade_available')", (uid, key)).fetchone():
        return
    if prior_stages(c, uid, {key}, hints or {}).get(key):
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

    def matches(self, state):
        if state == "review":
            return self.state in REVIEW
        if state in ("recent", "history"):
            return bool(self.first) and self.backfill == (state == "history") and self.state not in INACTIVE
        if state == "new":
            return self.state in ("pending", "new")
        return self.state == state if state else self.state not in INACTIVE


class WorkIndex:
    def __init__(self, c, uid, *, plugin=None, denied=(), search="", only=""):
        self.groups = {}
        self.counts = Counter()
        self.per_channel = defaultdict(Counter)
        self.archive = pool_sources.archive(c, uid)
        self.issues = c.execute(
            "SELECT count(*) FROM work_unresolved i LEFT JOIN work_issue_details d ON i.user_id=d.user_id AND "
            "i.reference=d.reference WHERE i.user_id=? AND coalesce(d.resolved_key,'')=''", (uid,)).fetchone()[0]
        self.matches = None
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
        where = " WHERE user_id=?" + (" AND canonical_key=?" if only else "")
        args = (uid, only) if only else (uid,)
        choices = {row["canonical_key"]: row for row in c.execute(
            "SELECT canonical_key,item_id,version FROM work_decisions" + where, args)}
        archived = {k: (t, bool(h)) for k, t, h in c.execute(
            "SELECT canonical_key,created_at,historical FROM personal_works" + where + " AND reused=0", args)}
        ignored = {x[0] for x in c.execute("SELECT canonical_key FROM tombstone_ledger" + where, args)}
        by_work = defaultdict(list)
        for row in c.execute(
            "SELECT id,canonical_key,decision,channel,updated_at FROM subscription_pool_items" + where, args,
        ):
            if row["canonical_key"] not in denied:
                by_work[row["canonical_key"]].append(row)
        look_up = {key for key, rows in by_work.items() if key not in choices and key not in ignored
                   and all(r["decision"] in REVIEW for r in rows)}
        active = plugin.review_history(uid, look_up) if plugin and look_up else {}
        old = prior_stages(c, uid, look_up, active)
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
            if key in ignored or previous == "ignored":
                state = "tombstoned"
            elif previous in ("queued", "verify"):
                state = "wanted"
            elif previous == "uncertain":
                state = "needs_review"
                self.issues += 1
            channels = {self.archive.source(r, {})[0] for r in rows}
            first, backlog = archived.get(key, ("", False))
            entry = Group(key, rows, state, best["id"], channels, max(r["updated_at"] for r in rows),
                          first, backlog, choice["version"] if choice else 0, previous)
            self.groups[key] = entry
            self.counts[state] += 1
            for bucket in ("review", "recent", "history"):
                if entry.matches(bucket):
                    self.counts[bucket] += 1
            for ch in channels:
                self.per_channel[ch][state] += 1
        for name in ("review", "recent", "history", "wanted"):
            self.counts.setdefault(name, 0)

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
