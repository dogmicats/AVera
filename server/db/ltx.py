"""LTX is a file edition. Classify names without opening any media."""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata

# A delimiter can be punctuation, a catalog digit or Chinese text. A letter
# glued on the left is only meaningful after a known release suffix.
_EXPLICIT = re.compile(
    r"(?:(?<![a-z])|(?<=[._-]u)|(?<=[._-]uc)|(?<=_restored)|(?<=_restored_wm))"
    r"ltx(?:v(?:\d{1,2}(?:\.\d{1,2})*)?|\d{1,2}(?:\.\d{1,2})*|hd)?(?![a-z0-9])",
    re.IGNORECASE | re.ASCII,
)
_NAME_EXT = re.compile(r"\.(?:mp4|mkv|avi|mov|wmv|flv|m4v|ts|m2ts|webm|strm|mpg|mpeg|iso)$", re.I)
_RESTORED = re.compile(
    r"(?P<sep>[._])restored(?:[._-]wm)?"
    r"(?:(?:[ ._-]*(?:\(\s*(?:\d{1,3}|有水印|无水印)\s*\)|有水印|无水印|水印|中字))"
    r"|(?:[ ._-]+(?:cd[1-9]|part[1-9]|[uc]|uc|4k|2160p|1080p|720p|hd|fhd))"
    r"|(?:_\d{4}-\d{1,2}-\d{1,2}_\d{1,2}-\d{1,2}-\d{1,2}(?:_wm)?))*$",
    re.I,
)
_CODE = re.compile(r"(?<![a-z])[a-z]{2,8}[-_ ]?\d{2,6}(?!\d)", re.I | re.ASCII)


def has_ltx_filename(name: str) -> bool:
    """Check only the leaf. Avoid folder labels, URLs and ordinary restored titles."""
    if not name or "://" in name:
        return False
    leaf = name.replace("\\", "/").rsplit("/", 1)[-1]
    stem = _NAME_EXT.sub("", unicodedata.normalize("NFKC", leaf).strip())
    if _EXPLICIT.search(stem):
        return True
    # The dot-only spelling also occurs in restored mainstream film titles.
    # Require a code for that variant. HD_restored has an explicit underscore.
    hit = _RESTORED.search(stem)
    return bool(hit and (hit["sep"] == "_" or _CODE.search(stem[:hit.start()])))


def repair_ltx_tags(conn: sqlite3.Connection) -> int:
    """Add the missing mark once. Preserve other tags, identities and activity times."""
    count = 0
    last = -1
    while True:
        page = conn.execute(
            "SELECT id,file_path,version_tags_json FROM catalog_sources WHERE id>? "
            "AND provider IN ('local','legacy_amane','strm') AND file_path<>'' ORDER BY id LIMIT 512",
            (last,),
        ).fetchall()
        if not page:
            return count
        last = page[-1][0]
        changed = []
        for sid, name, raw in page:
            if not has_ltx_filename(name):
                continue
            try:
                tags = json.loads(raw or "[]")
            except (ValueError, TypeError, RecursionError):
                continue
            if not isinstance(tags, list) or not all(isinstance(v, str) for v in tags):
                continue
            if not any(v.strip().upper() == "LTX" for v in tags):
                changed.append((json.dumps([*tags, "LTX"], ensure_ascii=False), sid))
        if changed:
            conn.executemany("UPDATE catalog_sources SET version_tags_json=? WHERE id=?", changed)
            count += len(changed)
