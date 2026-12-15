"""Present split files together. Never change their identities or probe their storage."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any

from server.providers.base import source_filename


# Ported from self's common/Parts.ets (PART_TAIL, partNoOf, stemOf,
# partGroupKeys). Also accept disk, dots and tagged suffixes already used
# by canonical.extract_disc_part. Never use a parent folder as a part.
_PART_TAIL = re.compile(
    r"(?:[-_ .]?(?:cd|part|pt|disc|disk)[-_ .]?(\d{1,2})|[-_ ](\d{1,2}))$", re.I
)
# Organized libraries often prepend the number and disc, then the title.
# Keep the ENTIRE title in the comparison key, avoiding a join on code alone.
_INFIX = re.compile(
    r"(?:[-_ .]?(?:cd|part|pt|disc|disk)[-_ .]?(\d{1,2})|[-_]([ab]))(?=[-_ .\[])", re.I
)
_LETTER = re.compile(r"[-_]([ab])$", re.I)
_SUFFIX = re.compile(r"[-_ .](?:C|UC|U|4K|1080P|2160P|中字|中文字幕)$", re.I)


def _candidate(source: Any):
    raw = str(source["file_path"] or "").replace("\\", "/")
    name = source_filename(raw)
    stem = (name.rsplit(".", 1)[0] or name).strip().casefold()
    match = _PART_TAIL.search(stem)
    tail = ""
    if not match and (tag := _SUFFIX.search(stem)):
        tail = tag.group()
        stem = stem[:tag.start()]
        match = _PART_TAIL.search(stem)
    parent = ""
    if match:
        base = stem[:match.start()]
        number = int(match[1] or match[2])
        if match[2]:
            # The last digits may be a catalog number. For weaker bare
            # numeric tails require a numbered stem and the same directory.
            if not any(c.isdigit() for c in base) or number > 20:
                return None
            parent = raw.rpartition("/")[0]
    elif (letter := _LETTER.search(stem)):
        base, number = stem[:letter.start()], ord(letter[1]) - ord("a") + 1
        parent = raw.rpartition("/")[0]
    elif (slot := _INFIX.search(stem)):
        base, tail = stem[:slot.start()], stem[slot.end():] + tail
        if slot[1]:
            number = int(slot[1])
        else:
            number = ord(slot[2]) - ord("a") + 1
            parent = raw.rpartition("/")[0]
    else:
        return None
    if not base or not number:
        return None
    # Explicit cd1/cd2 can live in slightly different directories in a
    # single library. Keep separate libraries and different versions apart.
    return (source["library_key"], parent, base, tail), number


def part_fields(visible_sources: list) -> dict[int, dict[str, Any]]:
    """One already access-filtered work. Return only safe labels and ordinals."""
    if len(visible_sources) < 2:
        return {}
    groups = defaultdict(list)
    for source in sorted(visible_sources, key=lambda s: int(s["id"])):
        candidate = _candidate(source)
        if candidate:
            key, n = candidate
            groups[key].append((int(source["id"]), n))
    split = [members for members in groups.values() if len({n for _, n in members}) >= 2]
    result = {}
    for i, members in enumerate(split, 1):
        prefix = f"第 {i} 组 · " if len(split) > 1 else ""
        totals = Counter(n for _, n in members)
        ranks = Counter()
        for sid, number in members:
            ranks[number] += 1
            copy = f" · 第 {ranks[number]} 份" if totals[number] > 1 else ""
            result[sid] = {
                "part_group": i, "part_number": number, "part_count": len(totals),
                "source_title": f"{prefix}第 {number} 段{copy}",
            }
    if result:
        version = 0
        for source in sorted(visible_sources, key=lambda s: int(s["id"])):
            sid = int(source["id"])
            if sid not in result:
                version += 1
                result[sid] = {"source_title": f"版本 {version}"}
    return result


def order_parts(items: list, *, online: str = "is_online") -> None:
    """Keep existing priorities, but don't let the largest segment start first."""
    first = {}
    for i, source in enumerate(items):
        if group := source.get("part_group"):
            first.setdefault((group, bool(source[online])), i)
    if not first:
        return

    def order(pair):
        i, source = pair
        key = (source.get("part_group"), bool(source[online]))
        return first.get(key, i), source.get("part_number", 0)
    items[:] = [s for _, s in sorted(enumerate(items), key=order)]
