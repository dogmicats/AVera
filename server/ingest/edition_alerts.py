"""Only notify a favourite's owner about an observed improvement, never a guess."""
from __future__ import annotations

import json
from collections import defaultdict

from server.db.connection import utc_now_iso
from server.ingest.inventory import Edition, inventory_scope, measured_resolution, source_condition


def _facts(row):
    res = Edition.from_tags(json.loads(row["version_tags_json"] or "[]")).resolution
    res = measured_resolution(row["video_width"], row["video_height"], res)
    return res, bool(row["zh"])


class FavouriteChanges:
    """One per scan. Keep the common non-favourite path free of per-file queries."""

    def __init__(self, db):
        self.db = db
        self.owners = defaultdict(list)
        self.grants = {}
        with db.user_db() as user:
            for r in user.execute(
                "SELECT f.user_id,f.canonical_key FROM favorites f JOIN users u ON f.user_id=u.id WHERE u.is_disabled=0"
            ):
                self.owners[r["canonical_key"]].append(r["user_id"])

    @staticmethod
    def _evidence(conn, item_id):
        condition, _ = source_condition(None)
        return conn.execute(
            "SELECT cs.id,cs.library_key,cs.video_width,cs.video_height,cs.version_tags_json,"
            "CASE WHEN json_valid(cs.media_info_json) THEN json_extract(cs.media_info_json,'$.zh_subtitle') END AS zh "
            f"FROM catalog_sources cs WHERE cs.item_id=? AND {condition}", (item_id,),
        ).fetchall()

    def before(self, conn, item_id, key):
        return self._evidence(conn, item_id) if key in self.owners else []

    def after(self, conn, before, item_id, source_id, key):
        """Called in the same catalog transaction. No writes or second database here."""
        if not before:
            return None
        src = next((r for r in self._evidence(conn, item_id) if r["id"] == source_id), None)
        if not src:
            return None
        facts = _facts(src)
        previous = next((r for r in before if r["id"] == source_id), None)
        if (not facts[1] and facts[0] < 1080) or previous and _facts(previous) == facts:
            return None
        return key, src["library_key"], source_id, facts, before

    def publish(self, difference):
        if not difference:
            return
        key, library, sid, (resolution, zh), previous = difference
        now = utc_now_iso()
        for uid in self.owners[key]:
            if uid not in self.grants:
                self.grants[uid] = inventory_scope(self.db, uid)
            visible = self.grants[uid]
            if visible is not None and library not in visible:
                continue
            old = [_facts(r) for r in previous if visible is None or r["library_key"] in visible]
            if not old:
                continue
            if zh and not any(sub for _, sub in old):
                reason = "zh"
            elif resolution >= 1080 and 0 < max(res for res, _ in old) < resolution:
                reason = str(resolution)
            else:
                continue
            with self.db.user_db() as user:
                # Never replace an unread, explicitly requested edition with
                # a different cut. The exact source is checked again on view.
                user.execute(
                    "INSERT OR REPLACE INTO personal_updates(user_id,canonical_key,kind,observed_at,source_id,feature) "
                    "SELECT ?,?,'ready',?,?,? WHERE EXISTS (SELECT 1 FROM favorites WHERE user_id=? AND canonical_key=?) "
                    "AND NOT EXISTS (SELECT 1 FROM personal_updates WHERE user_id=? AND canonical_key=? "
                    "AND pool_item_id IS NOT NULL AND seen_at IS NULL)",
                    (uid, key, now, sid, reason, uid, key, uid, key),
                )
