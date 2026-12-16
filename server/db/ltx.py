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
    r"ltx(?:4k(?:[0-9]{2,3}(?:fps|hz|插帧|帧|幀))?|v(?:\d{1,2}(?:\.\d{1,2})*)?|\d{1,2}(?:\.\d{1,2})*|hd)?(?![a-z0-9])",
    re.IGNORECASE | re.ASCII,
)
_NAME_EXT = re.compile(r"\.(?:mp4|mkv|avi|mov|wmv|flv|m4v|ts|m2ts|webm|strm|mpg|mpeg|iso)$", re.I)
_RESTORED = re.compile(
    r"(?P<sep>[._])restored(?:[._-]wm)?"
    r"(?:(?:[ ._-]*(?:\(\s*(?:\d{1,3}|有水印|无水印)\s*\)|有水印|无水印|水印|中字))"
    r"|(?:[ ._-]+(?:cd[1-9]|part[1-9]|[uc]|uc|4k(?:[0-9]{2,3}(?:fps|hz|插帧|帧|幀))?|2160p|1080p|720p|hd|fhd))"
    r"|(?:_\d{4}-\d{1,2}-\d{1,2}_\d{1,2}-\d{1,2}-\d{1,2}(?:_wm)?))*$",
    re.I,
)
_CODE = re.compile(r"(?<![a-z])[a-z]{2,8}[-_ ]?\d{2,6}(?!\d)", re.I | re.ASCII)


_FPS = r"(?:24|25|30|48|50|60|90|100|120|144|240)(?:fps|hz|插帧|插幀|帧|幀)"
_UHD = re.compile(rf"(?:(?<![a-z0-9])|(?<=ltx))4k(?:{_FPS})?(?![a-z0-9])", re.I | re.ASCII)
_SUB_COPY = re.compile(r"[-_. ](?:c|uc|chs|cht|sub) *\(\d{1,3}\)$", re.I)


def _stem(name: str) -> str:
    leaf = name.replace("\\", "/").rsplit("/", 1)[-1]
    return _NAME_EXT.sub("", unicodedata.normalize("NFKC", leaf).strip())


def has_ltx_filename(name: str) -> bool:
    """Check only the leaf. Avoid folder labels, URLs and ordinary restored titles."""
    if not name or "://" in name:
        return False
    stem = _stem(name)
    if _EXPLICIT.search(stem):
        return True
    # The dot-only spelling also occurs in restored mainstream film titles.
    # Require a code for that variant. HD_restored has an explicit underscore.
    hit = _RESTORED.search(stem)
    return bool(hit and (hit["sep"] == "_" or _CODE.search(stem[:hit.start()])))


def ltx_filename_tags(name: str) -> tuple[str, ...]:
    """Retain explicit companion labels on this edition, including rate and copy suffixes."""
    if not has_ltx_filename(name):
        return ()
    stem = _stem(name)
    tags = ["LTX"]
    if _UHD.search(stem):
        tags.append("4K")
    if _SUB_COPY.search(stem):
        tags.append("中字")
    return tuple(tags)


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
            labels = ltx_filename_tags(name)
            if not labels:
                continue
            try:
                tags = json.loads(raw or "[]")
            except (ValueError, TypeError, RecursionError):
                continue
            if not isinstance(tags, list) or not all(isinstance(v, str) for v in tags):
                continue
            prior = {v.strip().upper() for v in tags}
            missing = [label for label in labels if label not in prior]
            if missing:
                changed.append((json.dumps([*tags, *missing], ensure_ascii=False), sid))
        if changed:
            conn.executemany("UPDATE catalog_sources SET version_tags_json=? WHERE id=?", changed)
            count += len(changed)
