"""Project old feed imports without changing decisions, notes or subscription identifiers."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from server.ingest.source_clues import resource_identity

# Not a writable plugin slug. The historical view has no push rules or schedulers.
BATCH = "@history"
RSS = "rss_forum"
MANUAL = "manual_mcp"


def feed_label(source: str) -> str:
    """A plugin can supply a display name, never expose an endpoint or query here."""
    raw = source.partition(":")[2].strip()
    return raw if re.fullmatch(r"[\w .\-·（）()]{1,36}", raw) else ""


@dataclass
class Archive:
    rss: dict[int, str]
    uncertain: set[int]
    keys: dict[str, int]

    def condition(self, channel: str) -> tuple[str, list]:
        if channel == BATCH:
            return "id IN (SELECT value FROM json_each(?))", [json.dumps(sorted(self.uncertain))]
        if channel == RSS and self.rss:
            return "(channel=? OR id IN (SELECT value FROM json_each(?)))", [RSS, json.dumps(list(self.rss))]
        if channel == MANUAL and (self.rss or self.uncertain):
            return "channel=? AND id NOT IN (SELECT value FROM json_each(?))", [
                MANUAL, json.dumps(sorted(self.rss.keys() | self.uncertain))
            ]
        return "channel=?", [channel]

    def adjust(self, counts: dict[str, dict[str, int]], db, uid: int) -> None:
        for channel, ids in [(RSS, self.rss.keys()), (BATCH, self.uncertain)]:
            if not ids:
                continue
            for decision, qty in db.execute(
                "SELECT decision,COUNT(*) FROM subscription_pool_items WHERE user_id=? AND channel=? "
                "AND id IN (SELECT value FROM json_each(?)) GROUP BY decision",
                (uid, MANUAL, json.dumps(list(ids))),
            ):
                counts[MANUAL][decision] -= qty
                target = counts.setdefault(channel, {})
                target[decision] = target.get(decision, 0) + qty

    def source(self, row: dict, meta: dict) -> tuple[str, str]:
        if row["id"] in self.rss:
            name = self.rss[row["id"]] or feed_label("rss:" + str(meta.get("feed_name") or ""))
            return RSS, "历史记录 · 与 RSS 链接一致" + (f" · {name}" if name else "")
        if row["id"] in self.uncertain:
            return BATCH, "与订阅记录同批到达，具体来源待核对"
        name = feed_label("rss:" + str(meta.get("feed_name") or ""))
        return row["channel"], (name if row["channel"] == RSS else "")


def archive(db, uid: int) -> Archive:
    # Source identifiers and ED2K/BT hashes are matched in memory under the same
    # account AND catalog key. A number, title or timestamp alone proves nothing.
    matches: dict[int, str] = {}
    keys: dict[str, int] = {}
    stamps: dict[int, str] = {}
    grouped: dict[str, list[int]] = defaultdict(list)
    for iid, key, stamp, links, uri, provider, recorded in db.execute(
        "SELECT p.id,p.canonical_key,p.created_at,json_extract(p.meta_json,'$.links'),s.uri,s.source_plugin,json_extract(p.meta_json,'$.pool_origin') "
        "FROM subscription_pool_items p LEFT JOIN sniff_scoped s ON s.user_id=p.user_id "
        "AND s.canonical_key=p.canonical_key AND s.source_plugin LIKE 'rss:%' "
        "WHERE p.user_id=? AND p.channel=? "
        "AND (p.ingest_note='' OR CASE WHEN json_valid(p.meta_json) THEN json_extract(p.meta_json,'$.pool_origin')='rss_forum' END) "
        "AND CASE WHEN json_valid(p.meta_json) THEN json_array_length(p.meta_json,'$.links')>0 "
        "AND COALESCE(json_extract(p.meta_json,'$.pool_origin'),'rss_forum')='rss_forum' "
        "AND json_type(p.meta_json,'$.origins') IS NULL "
        "AND json_type(p.meta_json,'$.creator_clue') IS NULL ELSE 0 END",
        (uid, MANUAL),
    ):
        if iid not in stamps:
            stamps[iid] = stamp
            grouped[stamp].append(iid)
        if recorded == RSS:
            matches.setdefault(iid, "")
            keys[key] = iid
        if not uri:
            continue
        values = json.loads(links)
        if uri not in values:
            identity = resource_identity(uri)
            if not identity or not any(isinstance(v, str) and resource_identity(v) == identity for v in values):
                continue
        label = feed_label(provider)
        matches[iid] = label if iid not in matches or matches[iid] == label else ""
        keys[key] = iid
    confirmed = Counter(stamps[iid] for iid in matches)
    uncertain = {
        iid for instant, batch in grouped.items()
        if instant and len(batch) >= 10 and confirmed[instant] * 2 >= len(batch)
        for iid in batch if iid not in matches
    }
    return Archive(matches, uncertain, keys)
