"""Conservative comparison of known two-/three-digit distributor spellings.

Never re-key a historical row and never generalise padding to arbitrary series.
"""
import json
import re
from functools import lru_cache

from server.db.canonical import code_search_variants


@lru_cache(maxsize=1)
def _prefixes():
    from server.scraper.field_registry import FieldRegistry
    return frozenset(FieldRegistry().get("giga_tags").route_prefixes)


def sibling(key):
    hit = re.fullmatch(r"([A-Z]{2,8})-?(0?\d\d)", key or "", re.ASCII)
    if not hit or hit[1] not in _prefixes() or not int(hit[2]):
        return ""
    variants = code_search_variants(f"{hit[1]}-{hit[2]}")
    return variants[1] if len(variants) == 2 else ""


def expand(keys):
    return set(keys) | {other for k in keys if (other := sibling(k))}


def catalog_pairs(conn, keys):
    """Return only a unique, standard, non-episodic identity; callers enforce visibility."""
    candidates = {k: alt for k in keys if (alt := sibling(k))}
    if not candidates:
        return {}
    batch = json.dumps(sorted(set(candidates).union(candidates.values())))
    rows = {r[0]: r for r in conn.execute(
        "SELECT canonical_key,number,content_type,episode_no,is_non_standard,EXISTS ("
        "SELECT 1 FROM group_members gm JOIN smart_groups gr ON gr.id=gm.group_id "
        "WHERE gm.item_id=catalog_items.id AND gr.visibility_mode='private') FROM catalog_items "
        "WHERE canonical_key IN (SELECT value FROM json_each(?))", (batch,))}
    return {k: alt for k, alt in candidates.items()
            if k not in rows and (r := rows.get(alt)) and r[1] == alt
            and r[2] in ("", "jav", "giga") and not r[3] and not r[4] and not r[5]}


def other_receipt(conn, uid, wk, *, additional_copy=None):
    """The old database stores unpadded and padded work locks. Leave both untouched."""
    alt = sibling(wk)
    if not alt:
        return False
    other = alt.replace("-", "")
    # A separately verified new edition of a completed item is the only
    # exception. Resource and source locks still apply in queue.enqueue.
    return bool(conn.execute(
        "SELECT 1 FROM download_tasks WHERE user_id=? AND work_key=? "
        "AND (state!='cancelled' OR issue='stopped_tracking') "
        "AND NOT (state='completed' AND item_id IS NOT NULL AND item_id=? AND migration_hold=0) LIMIT 1",
        (uid, other, additional_copy or -1)).fetchone())


def protect_receipts(conn, uid, wk, *, additional_copy=None):
    if other_receipt(conn, uid, wk, additional_copy=additional_copy):
        raise ValueError("同一番号的另一种写法已有任务或回执，请先在下载中心核对。")
