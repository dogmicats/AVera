"""Undo only the latest unchanged personal mark. Never replay a third-party action."""
from __future__ import annotations

from server.db.connection import utc_now_iso

TABLES = {"favorite": "favorites", "later": "watch_later", "rating": "user_ratings"}
HISTORY_LIMIT = 20


def current(c, uid, ck, kind):
    cols = "score,updated_at" if kind == "rating" else "1,created_at"
    row = c.execute(f"SELECT {cols} FROM {TABLES[kind]} WHERE user_id=? AND canonical_key=?", (uid, ck)).fetchone()
    return tuple(row) if row else (0, "")


def _set(c, uid, ck, kind, value, stamp):
    if not value:
        c.execute(f"DELETE FROM {TABLES[kind]} WHERE user_id=? AND canonical_key=?", (uid, ck))
    elif kind == "rating":
        c.execute("INSERT INTO user_ratings(user_id,canonical_key,score,updated_at) VALUES(?,?,?,?) "
                  "ON CONFLICT(user_id,canonical_key) DO UPDATE SET score=excluded.score,updated_at=excluded.updated_at",
                  (uid, ck, value, stamp))
    else:
        c.execute(f"INSERT INTO {TABLES[kind]}(user_id,canonical_key,created_at) VALUES(?,?,?)", (uid, ck, stamp))


def change(view, ck, args):
    kind = args.get("mark", "rating")
    value = int(args["score"] if kind == "rating" else args["selected"])
    uid = view.uid
    result = {"score": value} if kind == "rating" else {"mark": kind, "selected": bool(value)}
    with view.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        before, stamp = current(c, uid, ck, kind)
        if value == before:
            return dict(ok=True, changed=False, **result)
        if before != args["previous"]:
            raise ValueError("原记录已变化，请先检查。")
        now = utc_now_iso()
        _set(c, uid, ck, kind, value, now)
        c.execute("INSERT INTO assistant_changes(user_id,canonical_key,kind,before,after,original_stamp,created_at) "
                  "VALUES(?,?,?,?,?,?,?)", (uid, ck, kind, before, value, stamp, now))
        c.execute("DELETE FROM assistant_changes WHERE user_id=? AND id NOT IN ("
                  "SELECT id FROM assistant_changes WHERE user_id=? ORDER BY id DESC LIMIT ?)",
                  (uid, uid, HISTORY_LIMIT))
    return dict(ok=True, changed=True, **result)


def recent(view):
    with view.db.user_db() as c:
        changes = c.execute(
            "SELECT id,canonical_key,kind,before,after,created_at,undone,stale FROM assistant_changes "
            "WHERE user_id=? ORDER BY id DESC LIMIT ?", (view.uid, HISTORY_LIMIT),
        ).fetchall()
    keys = view.visible([r["canonical_key"] for r in changes])
    if not keys:
        return {"items": []}
    with view.db.catalog_db() as c:
        names = dict(c.execute("SELECT canonical_key,title FROM catalog_items WHERE canonical_key IN (" +
                               ",".join("?" for _ in keys) + ")", list(keys)))
    return {"items": [dict(id=r["id"], canonical_key=r["canonical_key"], title=names[r["canonical_key"]],
                           kind=r["kind"], before=r["before"], after=r["after"], created_at=r["created_at"],
                           undone=bool(r["undone"]), can_undo=not r["stale"] and not r["undone"])
                      for r in changes if r["canonical_key"] in names]}


def undo(view, change_id):
    uid = view.uid
    with view.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM assistant_changes WHERE id=? AND user_id=?", (change_id, uid)).fetchone()
        if not row or row["stale"] or row["undone"]:
            return False
        key, kind = row["canonical_key"], row["kind"]
        if key not in view.visible([key]) or current(c, uid, key, kind)[0] != row["after"]:
            return False
        _set(c, uid, key, kind, row["before"], row["original_stamp"])
        c.execute("UPDATE assistant_changes SET undone=1,stale=1 WHERE id=? AND user_id=?", (change_id, uid))
    return True
