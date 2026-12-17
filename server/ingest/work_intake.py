"""Owner-only provenance and explicit resolution of an ambiguous subscription clue.

Confirmation is intentionally unable to transfer the post's text, artwork, claim,
resource links or any download permission. Those require separate evidence.
"""
from __future__ import annotations

from collections import Counter
import hashlib

from server.db.connection import utc_now_iso
from server.domains.radar_shelf import number_key
from server.ingest import work_records as works
from server.ingest import work_index
from server.ingest.work_cards import index, denied_keys


_ISSUES = """FROM work_unresolved i LEFT JOIN work_issue_details d
             ON i.user_id=d.user_id AND i.reference=d.reference
             WHERE i.user_id=? AND coalesce(d.resolved_key,'')=''"""
_COLUMNS = """SELECT i.reference,i.channel,i.reason,i.title,i.seen_at,d.origin,d.suggested """
_MESSAGES = {
    "permission": "未获准保存资料。请先检查本人的片库编辑权限，再核对作品编号。",
    "identity": "作品编号缺失或同一帖提到多部。确认一部的编号即可建档，其他作品与链接不会跟着合并。",
}


def _rev(uid, row):
    return hashlib.sha256(works.dumps([uid, *row]).encode()).hexdigest()


def _sources(c, uid):
    return c.execute("SELECT channel,origin,canonical_key FROM work_origins WHERE user_id=? "
                     "ORDER BY channel,origin,canonical_key", (uid,))


def source_groups(c, uid, view):
    buckets = {}
    for channel, label, key in _sources(c, uid):
        group = view.groups.get(key)
        if not group or not group.matches("") or not works.text(label):
            continue
        pair = channel, label
        if pair not in buckets:
            buckets[pair] = dict(key=source_key(uid, *pair), channel=channel, label=label, total=0, review=0)
        data = buckets[pair]
        data["total"] += 1
        data["review"] += int(group.matches("review"))
    return sorted(buckets.values(), key=lambda d: (-d["review"], -d["total"], d["label"], d["key"]))


def source_key(uid, channel, origin):
    return "@feed." + hashlib.sha256(works.dumps([uid, channel, origin]).encode()).hexdigest()[:24]


def filter_feed(c, uid, view, selected):
    """Filter before counting and paging. A display feed is never a writable channel."""
    pair = next(((ch, label) for ch, label in c.execute(
        "SELECT DISTINCT channel,origin FROM work_origins WHERE user_id=?", (uid,))
        if source_key(uid, ch, label) == selected), None)
    if not pair:
        view.matches = set()
        return ""
    keys = {k for k, in c.execute(
        "SELECT canonical_key FROM work_origins WHERE user_id=? AND channel=? AND origin=?", (uid, *pair))}
    view.matches = keys if view.matches is None else view.matches.intersection(keys)
    return works.text(pair[1], 80)


def filtered_counts(view, channel):
    counts = Counter()
    for group in view.groups.values():
        if channel and channel not in group.channels:
            continue
        if view.matches is not None and group.key not in view.matches:
            continue
        counts[group.state] += 1
        for state in ("recent", "history", "review"):
            if group.matches(state):
                counts[state] += 1
    for state in ("recent", "history", "review", "wanted"):
        counts.setdefault(state, 0)
    return counts


def describe(ctx, uid, offset, limit):
    with ctx.db.user_db() as c:
        c.execute("BEGIN")
        can = works.can_archive(works.account(c, uid))
        view = index(ctx.pool, c, uid)
        total = c.execute("SELECT count(*) " + _ISSUES, (uid,)).fetchone()[0]
        items = []
        for row in c.execute(_COLUMNS + _ISSUES + " ORDER BY i.seen_at DESC,i.reference LIMIT ? OFFSET ?",
                             (uid, limit, offset)):
            items.append(dict(ref=row["reference"], revision=_rev(uid, row), seen_at=row["seen_at"],
                              title=works.text(row["title"], 180) or "缺少可靠作品编号",
                              source=works.text(row["origin"], 80) or works.label(row["channel"]),
                              suggested=row["suggested"] or "", can_confirm=can,
                              message=_MESSAGES.get(row["reason"], "请核对作品编号后再收录。")))
        return dict(feeds=source_groups(c, uid, view), items=items, total=total, has_more=offset + len(items) < total,
                    history_conflicts=view.counts["needs_review"])


def confirm(ctx, uid, reference, revision, number):
    key = number_key(number)
    if not key:
        raise ValueError("请只填写一个可确认的作品编号，无法判断时可先保留线索。")
    now = utc_now_iso()
    prior = ctx.plugins.review_history(uid, [key])
    with ctx.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        if not works.can_archive(works.account(c, uid)):
            raise PermissionError("当前账号不能正式收录，请先核对片库权限。")
        row = c.execute(_COLUMNS + _ISSUES + " AND i.reference=?", (uid, reference)).fetchone()
        if not row or _rev(uid, row) != revision:
            raise ValueError("线索已更新或已处理，请刷新后再核对。")
        if (row["suggested"] and row["reason"] == "permission" and key != row["suggested"]):
            raise ValueError("这条线索已有确定的作品编号，请按原编号重试。")
        if key in denied_keys(ctx.db, uid) or c.execute(
                "SELECT 1 FROM personal_hidden_metadata WHERE user_id=? AND canonical_key=? "
                "UNION SELECT 1 FROM tombstone_ledger WHERE user_id=? AND canonical_key=?",
                (uid, key, uid, key)).fetchone():
            raise ValueError("无法收录这部作品。请检查本人的隐藏或跳过记录及可访问的片库。")
        with ctx.db.catalog_db() as cat:
            reused = cat.execute("SELECT 1 FROM catalog_items WHERE canonical_key=?", (key,)).fetchone() is not None
        origin = works.text(row["origin"], 80) or works.label(row["channel"])
        owned = ctx.pool._inventory_snapshot(uid, {key}).get(key)
        added = works.remember(c, uid, key, {}, origin, now, reused=reused)
        works.note_origin(c, uid, key, row["channel"], origin, "", "", [], row["seen_at"] or now)
        # Keep the previously chosen goal, old task and explicit skips, even when
        # a different source supplies another clue for the same work.
        if not owned and not c.execute(
            "SELECT 1 FROM subscription_pool_items WHERE user_id=? AND canonical_key=? "
            "UNION SELECT 1 FROM work_decisions WHERE user_id=? AND canonical_key=?", (uid, key, uid, key)
        ).fetchone():
            stage = work_index.prior_stages(c, uid, {key}, prior).get(key)
            if stage:
                work_index.remember_history(c, uid, key, prior.get(key, ()), now)
            if stage != "ignored":
                c.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,created_at,"
                          "updated_at,meta_json) VALUES(?,?,?,'pending',?,?,?)",
                          (uid, key, row["channel"], now, now, works.dumps({"feed_name": origin})))
        c.execute("INSERT INTO work_issue_details VALUES(?,?,?,'',?,?) ON CONFLICT(user_id,reference) DO UPDATE "
                  "SET resolved_key=excluded.resolved_key,resolved_at=excluded.resolved_at",
                  (uid, reference, origin, key, now))
    return dict(canonical_key=key, added=added)
