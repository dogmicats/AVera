"""Read-only transfer evidence. A match must be proven on ONE concrete source."""
from __future__ import annotations

import json
from dataclasses import dataclass

from server.db.number_alias import catalog_pairs
from server.downloads.links import file_marks
from server.ingest.inventory import inventory_scope, source_condition


def source_marks(row):
    tags = json.loads(row["version_tags_json"] or "[]")
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise ValueError("请核对原版资料。")
    name = row["file_path"] if row["provider"] in ("local", "strm", "legacy_amane") else ""
    if "://" in name:
        name = ""
    # Old imports could combine parent-directory labels with the actual file.
    # Ignore the labels explainable solely by the containing path.
    path, _, leaf = name.replace("\\", "/").rpartition("/")
    if path:
        from server.db.canonical import extract_version_tags
        inherited = set(extract_version_tags(path.rsplit("/", 1)[-1], filename=""))
        tags = [t for t in tags if t not in inherited]
    info = json.loads(row["media_info_json"] or "{}")
    zh = info.get("zh_subtitle") if isinstance(info, dict) else None
    if zh is not None and not zh:
        tags = [t for t in tags if t.upper() not in ("中字", "SUB", "CHS", "CHT")]
    marks = set(file_marks(leaf, tags, zh == 1))
    if zh is not None and not zh:
        marks.discard("中字")
    return tuple(sorted(marks))


@dataclass(frozen=True)
class Evidence:
    item_id: int | None = None
    metadata_only: bool = False
    present: bool = False
    online: bool = False
    ambiguous: bool = False

    @property
    def description(self):
        if self.ambiguous:
            return "请核对原作品"
        if self.present:
            return "已有目标片源" if self.online else "已收目标片源，暂时离线"
        if self.item_id:
            return "已有其他版本，原片保留"
        return "仅资料，尚无片源" if self.metadata_only else "尚未入库"


def inspect(center, uid, key, marks, *, original=None, check_spelling=False):
    if not key:
        return Evidence(ambiguous=True)
    visible, args = source_condition(inventory_scope(center.db, uid))
    with center.db.catalog_db() as cat:
        records = cat.execute(
            "SELECT id,canonical_key FROM catalog_items WHERE canonical_key=? OR (number=? AND number<>'') LIMIT 2",
            (key, key),
        ).fetchall()
        if not records and (check_spelling or original is not None):
            alt = catalog_pairs(cat, [key]).get(key)
            if alt:
                key = alt
                records = cat.execute(
                    "SELECT id,canonical_key FROM catalog_items WHERE canonical_key=? OR number=? LIMIT 2",
                    (key, key),
                ).fetchall()
        if not records:
            return Evidence(ambiguous=original is not None)
        iid = records[0]["id"]
        if (len(records) != 1 or records[0]["canonical_key"] != key or
                original is not None and original != iid or iid in center.smart_groups.get_hidden_item_ids(user_id=uid)):
            return Evidence(ambiguous=True)
        rows = cat.execute(
            "SELECT cs.provider,cs.file_path,cs.is_online,cs.version_tags_json,cs.has_external_sub,cs.media_info_json "
            "FROM catalog_sources cs WHERE cs.item_id=? AND " + visible +
            " AND lower(cs.file_path) NOT GLOB '*.part' AND lower(cs.file_path) NOT GLOB '*.tmp' "
            "AND lower(cs.file_path) NOT GLOB '*.downloading'", (iid, *args),
        ).fetchall()
        if not rows:
            any_source = cat.execute("SELECT 1 FROM catalog_sources WHERE item_id=? LIMIT 1", (iid,)).fetchone()
            return Evidence(metadata_only=not any_source, ambiguous=bool(any_source or original))
    try:
        hits = [r for r in rows if set(marks).issubset(source_marks(r))]
    except (ValueError, TypeError):
        return Evidence(ambiguous=True)
    return Evidence(iid, present=bool(hits), online=any(r["is_online"] for r in hits))


def for_task(center, c, task):
    plan = c.execute(
        "SELECT original_id,marks_json FROM download_intents WHERE user_id=? AND task_id=?",
        (task["user_id"], task["task_id"]),
    ).fetchone()
    if plan is None:
        return None
    return inspect(center, task["user_id"], task["canonical_key"], json.loads(plan["marks_json"]),
                   original=plan["original_id"])
