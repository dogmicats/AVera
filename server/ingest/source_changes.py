"""Local subscription deltas. No send rights, remote I/O or implicit decisions."""
from __future__ import annotations

import datetime as dt
import json
import zlib

from server.downloads.links import file_marks, filename
from server.downloads.queue import resource_key
from server.ingest import pool_sources, work_index, work_records as works
from server.ingest.source_snapshot import hash_data

CHANNEL = pool_sources.RSS
MAX_UNDO = 64 * 1024 * 1024
BATCH = 48


def stamp(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pack(value):
    return zlib.compress(works.dumps(value).encode(), 1)


def unpack(blob):
    stream = zlib.decompressobj()
    data = stream.decompress(blob, 2 * 1024 * 1024)
    if not stream.eof or stream.unused_data:
        raise ValueError("这批资料未通过完整性检查，请重新核对来源。")
    return json.loads(data)


def _one(c, sql, args):
    row = c.execute(sql, args).fetchone()
    return dict(row) if row else {}


def _issue(row):
    return {"title": row.get("title") or "来源中有同名作品", "body": row["fingerprint"]}


def _capture(c, source, key, issue_ref=""):
    args = source.owner, key
    where = " WHERE user_id=? AND canonical_key=?"
    captured = {
        "origin": _one(c, "SELECT * FROM work_origins" + where + " AND channel=? AND origin=?",
                       (*args, CHANNEL, source.origin)),
        "work": _one(c, "SELECT * FROM personal_works" + where, args),
        "pool": _one(c, "SELECT * FROM subscription_pool_items" + where + " AND channel=?", (*args, CHANNEL)),
        "entry": _one(c, "SELECT * FROM work_sync_entries WHERE scope=? AND canonical_key=?", (source.scope, key)),
        "history": [dict(r) for r in c.execute("SELECT * FROM work_prior_choices" + where +
                                               " ORDER BY reference", args)],
    }
    if issue_ref:
        captured["ref"] = issue_ref
        for table in ("work_unresolved", "work_issue_details"):
            captured[table] = _one(c, "SELECT * FROM "+table+" WHERE user_id=? AND reference=?",
                                   (source.owner, issue_ref))
    return captured


def _guard(c, source, key, snapshot):
    # Include changes on a second device and decisions from every channel.
    args = source.owner, key
    choices = work_index.current_revision(c, source.owner, key)
    hidden = c.execute("SELECT 1 FROM tombstone_ledger WHERE user_id=? AND canonical_key=? UNION ALL "
                       "SELECT 1 FROM personal_hidden_metadata WHERE user_id=? AND canonical_key=?", args * 2).fetchone()
    siblings = [list(r) for r in c.execute(
        "SELECT channel,origin,last_seen FROM work_origins WHERE user_id=? AND canonical_key=? AND "
        "(channel!=? OR origin!=?) ORDER BY channel,origin", (*args, CHANNEL, source.origin))]
    tasks = [list(r) for r in c.execute("SELECT task_id,state,updated_at FROM download_tasks "
              "WHERE user_id=? AND canonical_key=? ORDER BY task_id", args)]
    return hash_data([snapshot, choices, bool(hidden), siblings, tasks])


def _links(incoming, previous, at, *, delta=False):
    old = json.loads(previous["origin"].get("resources_json", "[]"))
    losses = json.loads(previous["entry"].get("losses", "{}"))
    # An explicit hold removes that source's offer. An omission alone needs two
    # different complete observations before it can withdraw an existing link.
    links = {resource_key(v): v for v in incoming["links"]}
    absent = {}
    blocked = set(incoming["blocked"])
    for uri in old:
        rid = resource_key(uri)
        if rid in links or rid in blocked:
            continue
        if delta or losses.get(rid, at) >= at:
            links[rid] = uri
            if not delta or rid in losses:
                absent[rid] = losses.get(rid, at)
    return list(links.values()), absent


def _explanation(held):
    if not held:
        return "订阅来源已更新"
    if "mismatch" in held:
        return "有资源对应其他作品或文件名冲突，已保留作品资料。"
    if "invalid" in held:
        return "有链接不完整，已保留作品资料。"
    if "pending" in held:
        return "来源尚未确认部分资源，已保留作品资料。"
    return "来源已标记部分资源暂时不可用。"


def _has_file(owned, links):
    if not owned:
        return False
    versions = [set(file_marks(filename(link))) for link in links]
    # A version must be present on one file. Do not merge properties across
    # copies or treat an offline file as permission to download a replacement.
    if not versions or any(not marks for marks in versions):
        return True
    return any(marks.issubset(edition) for edition in owned for marks in versions)


def _save_entry(c, source, row, state, links=(), losses=None):
    c.execute(
        "INSERT INTO work_sync_entries(scope,canonical_key,fingerprint,outcome,historical,changed,link_count,"
        "held,losses) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(scope,canonical_key) DO UPDATE SET "
        "fingerprint=excluded.fingerprint,outcome=excluded.outcome,changed=excluded.changed,"
        "historical=excluded.historical,missing_since=0,link_count=excluded.link_count,"
        "held=excluded.held,losses=excluded.losses",
        (source.scope, row["key"], row["fingerprint"], state, int(row["historical"]), row["changed"],
         len(links), sum(row["held"].values()), works.dumps(losses or {})),
    )


def _apply(c, source, row, previous, facts, stats, now):
    key = row["key"]
    uid = source.owner
    args = uid, key
    prior = previous["entry"]
    # Absence on two successful snapshots retires only the offers provided by
    # this subscription. Decisions, works and other channels remain untouched.
    if row.get("absent"):
        if not prior["missing_since"]:
            c.execute("UPDATE work_sync_entries SET missing_since=? WHERE scope=? AND canonical_key=?",
                      (stats["source_ok_at"], source.scope, key))
        elif stats["source_ok_at"] > prior["missing_since"]:
            c.execute("UPDATE work_sync_entries SET outcome='withdrawn',link_count=0 WHERE scope=? AND canonical_key=?",
                      (source.scope, key))
            c.execute("UPDATE work_origins SET resources_json='[]',description=? WHERE user_id=? AND canonical_key=? "
                      "AND channel=? AND origin=?", ("来源暂时没有这部作品，已保留资料。", *args, CHANNEL, source.origin))
        return
    if key.startswith("?") or row.get("ambiguous"):
        works.issue(c, uid, CHANNEL, _issue(row), "identity", now, origin=source.origin)
        _save_entry(c, source, row, "identity")
        return
    state = facts["prior"].get(key)
    # Re-read under the writer lock. A selection made while parsing a page wins.
    chosen = c.execute("SELECT decision FROM work_decisions WHERE user_id=? AND canonical_key=?", args).fetchone()
    choices = [r[0] for r in c.execute("SELECT decision FROM subscription_pool_items WHERE user_id=? AND "
                                        "canonical_key=?", args)]
    if (key in facts["ignored"] or "tombstoned" in choices or (state == "ignored" and not chosen)
            or key in facts["denied"]):
        _save_entry(c, source, row, "denied" if key in facts["denied"] else "ignored")
        return
    if state and not chosen and all(v in work_index.REVIEW for v in choices):
        work_index.remember_history(c, uid, key, facts["history"].get(key, ()), now)
    at = stamp(row["changed"])
    links, losses = _links(row, previous, stats["source_ok_at"], delta=stats["delta"])
    existing = key in facts["catalog"]
    held = row["held"]
    fields = row["fields"]
    # Missing fields may be supplied. Never overwrite a person's corrections.
    works.remember(c, uid, key, fields, source.origin, now, historical=row["historical"], reused=existing)
    c.execute("INSERT INTO work_origins(user_id,canonical_key,channel,origin,description,resources_json,"
              "first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id,canonical_key,channel,origin) "
              "DO UPDATE SET description=excluded.description,resources_json=excluded.resources_json,"
              "last_seen=excluded.last_seen",
              (*args, CHANNEL, source.origin, _explanation(held), works.dumps(links), at, at))
    owned = _has_file(facts["inventory"].get(key), links)
    active = key in facts["active"] or state in ("queued", "verify")
    if not choices:
        # Only create a neutral selection row. Do not emit on_wanted, write an
        # auto-push decision, or append to an executable queue.
        payload = dict(title=fields.get("title") or key, feed_name=source.origin,
                       picked_by_plugin=True, pool_origin=CHANNEL, links=[])
        c.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,meta_json,"
                  "created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                  (*args, CHANNEL, "new", works.dumps(payload), now, now))
    outcome = "owned" if owned else "tracking" if active else "visible"
    _save_entry(c, source, row, outcome, links, losses)
    if not previous["work"] and not existing:
        stats["created"] += 1
    if not previous["origin"]:
        stats["associated"] += 1
    if row["historical"] or previous["origin"] or existing or previous["work"]:
        stats["repaired_count"] += 1
    else:
        stats["new_count"] += 1


def apply_batch(c, source, rows, facts, stats, now):
    uid = source.owner
    keys = {row["key"] for row in rows}
    args = uid, works.dumps(sorted(keys))
    scope = " WHERE user_id=? AND canonical_key IN (SELECT value FROM json_each(?))"
    # Old ignores sometimes lack the separator of the canonical number.
    # Only use this compatibility match to *withhold* recommendations.
    def compact(value):
        return value.upper().replace("-", "").replace("_", "").replace(" ", "")
    suppressed = {compact(x[0]) for x in c.execute(
        "SELECT canonical_key FROM tombstone_ledger WHERE user_id=? UNION ALL "
        "SELECT canonical_key FROM personal_hidden_metadata WHERE user_id=?", (uid, uid))}
    facts["ignored"] = {key for key in keys if compact(key) in suppressed}
    facts["active"] = {x[0] for x in c.execute("SELECT canonical_key FROM download_tasks"+scope+
                                              " AND state NOT IN ('cancelled','failed','completed')", args)}
    facts["prior"] = work_index.prior_stages(c, uid, keys, facts["history"])
    actors = {actor for row in rows for actor in row.get("fields", {}).get("actors", [])}
    names = works.dumps(sorted(actors))
    seen = {r[0] for r in c.execute("SELECT name FROM personal_cast WHERE user_id=? "
                                    "AND name IN (SELECT value FROM json_each(?))", (uid, names))}
    for row in rows:
        key = row["key"]
        ref = ""
        if not row.get("absent") and (key.startswith("?") or row.get("ambiguous")):
            ref = works.issue_reference(uid, CHANNEL, _issue(row), "identity", origin=source.origin)[0]
        before = _capture(c, source, key, ref)
        _apply(c, source, row, before, facts, stats, now)
        after = _capture(c, source, key, ref)
        if after == before:
            continue
        # Capture identities of newly introduced actors, never remove a name
        # which already existed or was subsequently used by another work.
        fresh = set(row.get("fields", {}).get("actors", [])) - seen
        if fresh and after["work"]:
            introduced = [list(r) for r in c.execute("SELECT id,name FROM personal_cast WHERE user_id=? AND "
                         "name IN (SELECT value FROM json_each(?))", (uid, works.dumps(sorted(fresh))))]
            if introduced:
                before["introduced"] = introduced
                seen.update(name for _, name in introduced)
        blob = pack(before)
        stats["undo_bytes"] += len(blob)
        if stats["undo_bytes"] > MAX_UNDO:
            raise ValueError("这批资料太大，请分批核对。")
        c.execute("INSERT INTO work_sync_undo VALUES(?,?,?,?)",
                  (source.scope, key, blob, _guard(c, source, key, after)))


def _restore(c, table, where, args, before):
    if not before:
        c.execute("DELETE FROM "+table+" WHERE "+where, args)
        return
    columns = {r[1] for r in c.execute("PRAGMA table_info("+table+")")}
    if set(before) != columns:
        raise ValueError("资料结构已变化，请先核对备份。")
    fields = ",".join(k+"=?" for k in before)
    update = c.execute("UPDATE "+table+" SET "+fields+" WHERE "+where, (*before.values(), *args))
    if not update.rowcount:
        raise ValueError("原资料已被移除，不能覆盖。")


def undo_latest(c, source):
    """Maintenance helper only, never a plugin action. Stop the source first."""
    if not c.in_transaction or c.execute("SELECT 1 FROM caretaker_jobs WHERE job_id=? AND enabled=1",
                                         (source.job,)).fetchone():
        raise PermissionError("请先停用这个来源的同步。")
    preserved = restored = 0
    keep_ids, keep_cast = _referenced(c, source)
    introduced = {}
    for key, blob, expected in c.execute("SELECT canonical_key,before_image,after_hash FROM work_sync_undo "
                                         "WHERE scope=?", (source.scope,)).fetchall():
        before = unpack(blob)
        current = _capture(c, source, key, before.get("ref", ""))
        args = source.owner, key
        if _guard(c, source, key, current) != expected:
            preserved += 1
            continue
        if current["work"] and not before["work"]:
            ident = current["work"]["id"]
            # Leave all referenced or hand-kept papers intact, including references
            # made by client versions newer than this source integration.
            if ident in keep_ids:
                preserved += 1
                continue
        if current["pool"] and not before["pool"] and c.execute(
                "SELECT 1 FROM pool_deliveries WHERE item_id=? AND user_id=?",
                (current["pool"]["id"], source.owner)).fetchone():
            preserved += 1
            continue
        target = "user_id=? AND canonical_key=?"
        introduced.update(before.get("introduced", []))
        if before.get("ref"):
            for table in ("work_issue_details", "work_unresolved"):
                if current[table] != before[table]:
                    _restore(c, table, "user_id=? AND reference=?", (source.owner, before["ref"]), before[table])
        if before["history"] != current["history"]:
            c.execute("DELETE FROM work_prior_choices WHERE "+target, args)
            c.executemany("INSERT INTO work_prior_choices VALUES(:user_id,:canonical_key,:reference,"
                          ":stage,:observed_at)", before["history"])
        for k, table, where, condition in (
            ("entry", "work_sync_entries", "scope=? AND canonical_key=?", (source.scope, key)),
            ("pool", "subscription_pool_items", target+" AND channel=?", (*args, CHANNEL)),
            ("origin", "work_origins", target+" AND channel=? AND origin=?", (*args, CHANNEL, source.origin)),
            ("work", "personal_works", target, args),
        ):
            if current[k] != before[k]:
                _restore(c, table, where, condition, before[k])
        restored += 1
    if introduced:
        used = {r[0] for r in c.execute("SELECT j.value FROM personal_works w,json_each(w.fields_json,'$.actors') j "
                                        "WHERE w.user_id=?", (source.owner,))}
        c.executemany("DELETE FROM personal_cast WHERE id=? AND user_id=? AND name=?",
                      [(iid, source.owner, name) for iid, name in introduced.items()
                       if iid not in keep_cast and name not in used])
    c.execute("DELETE FROM work_sync_pending WHERE scope=?", (source.scope,))
    c.execute("DELETE FROM work_sync_undo WHERE scope=?", (source.scope,))
    c.execute("UPDATE work_sync_sources SET health='blocked',progress='{}',receipt='{}',snapshot='',"
              "complete=0,imported=0,total=0,upstream=0,observed=0,returned=0,retry_at=0,expires=0,"
              "refresh_after=0,last_job='' WHERE scope=?", (source.scope,))
    return dict(restored=restored, preserved=preserved)


def _referenced(c, source):
    """Inspect each table once, not once per work. Exclude the journal itself."""
    ids, actors = set(), set()
    labels = {"item_id": ids, "catalog_id": ids, "actor_id": actors}
    owner = source.owner
    for table, in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        if table.startswith("work_sync_") or table in {
                "personal_works", "work_origins", "work_prior_choices", "subscription_pool_items"}:
            continue
        quoted = '"' + table.replace('"', '""') + '"'
        columns = {r[1] for r in c.execute("PRAGMA table_info("+quoted+")")}
        for name, found in labels.items():
            if name not in columns:
                continue
            source_table = "personal_cast" if name == "actor_id" else "personal_works"
            condition, args = name+" IN (SELECT id FROM "+source_table+" WHERE user_id=?)", [owner]
            if "user_id" in columns:
                condition += " AND user_id=?"
                args.append(owner)
            found.update(r[0] for r in c.execute("SELECT DISTINCT "+name+" FROM "+quoted+" WHERE "+condition, args))
    return ids, actors
