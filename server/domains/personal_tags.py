"""Private, per-work labels. A label and a catalog genre may have the same spelling."""
from __future__ import annotations

from datetime import datetime, timezone
import unicodedata

from server.domains.discovery import stable_facet_id
from server.domains.personal_memory import _works


def _clean(raw: str) -> str:
    return unicodedata.normalize("NFC", raw.strip())


def item_labels(conn, user_id: int, ck: str) -> list[dict]:
    return [
        {"name": name, "id": stable_facet_id("user_tag", name)}
        for name, in conn.execute(
            "SELECT name FROM personal_tags WHERE user_id=? AND canonical_key=? AND removed=0 "
            "ORDER BY updated_at DESC,name", (user_id, ck),
        )
    ]


def labels(ctx, user_id: int, allowed, item_id: int, *, change=None):
    works = _works(ctx.db, allowed, iid=item_id)
    if not works:
        return None
    key = next(iter(works))
    with ctx.db.user_db() as conn:
        if change is not None:
            name, present = change
            name = _clean(name)
            if not name or any(unicodedata.category(c) == "Cc" for c in name):
                raise ValueError("请填写一行标签文字。")
            if present and len(name) > 64:
                raise ValueError("标签请控制在 64 个字以内。")
            stamp = datetime.now(timezone.utc).isoformat()
            if present:
                conn.execute(
                    "INSERT INTO personal_tags(user_id,canonical_key,name,updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(user_id,canonical_key,name) DO UPDATE "
                    "SET removed=0,origin='manual',updated_at=excluded.updated_at WHERE removed=1",
                    (user_id, key, name, stamp),
                )
            else:
                conn.execute(
                    "UPDATE personal_tags SET removed=1,updated_at=? WHERE user_id=? AND canonical_key=? "
                    "AND name=? AND removed=0", (stamp, user_id, key, name),
                )
        selected = item_labels(conn, user_id, key)
        # Never suggest names linked solely to a now-inaccessible library.
        recent = list(conn.execute(
            "SELECT name,canonical_key FROM personal_tags WHERE user_id=? AND removed=0 "
            "ORDER BY updated_at DESC,name LIMIT 200", (user_id,),
        ))
    visible = _works(ctx.db, allowed, keys={ck for _, ck in recent})
    already = {row["name"] for row in selected}
    names = dict.fromkeys(name for name, ck in recent if ck in visible and name not in already)
    return {"items": selected, "common": list(names)[:12]}


def import_labels(db, user_id: int, key_by_id: dict[int, str], by_id: dict[int, list[str]], now: str) -> int:
    rows = [(user_id, key_by_id[mid], _clean(v), now)
            for mid, tags in by_id.items() if mid in key_by_id for v in tags if v.strip()]
    if not rows:
        return 0
    with db.user_db() as conn:
        result = conn.executemany(
            "INSERT OR IGNORE INTO personal_tags(user_id,canonical_key,name,origin,updated_at) "
            "VALUES(?,?,?,'legacy_amane',?)", rows,
        )
        return result.rowcount
