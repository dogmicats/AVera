"""Read local story editions without generation, and retain one reversible predecessor."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass

from server.ai.novel import LONG_STYLES

# The second slot shares the story's canonical key, backup and re-key lifecycle.
# It is never accepted as a user-supplied style or enumerated as a separate work.
PRIOR = "@prior/"
STYLES = {*LONG_STYLES, "noir"}
OLD_NAMES = {"cinema": "noir", "diary": "diary_female", "cinematic": "light_novel"}


def decode(raw: str) -> list[dict]:
    try:
        pages = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(pages, list) or not pages or not all(isinstance(page, dict) for page in pages):
        return []
    if pages[0].get("_novelized") is False or pages[0].get("_offline_fallback"):
        return []
    if not any(isinstance(p.get("narration"), str) and p["narration"].strip() for p in pages):
        return []
    return pages


def identity(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


@dataclass
class Edition:
    storage: str
    content: str
    updated_at: str
    pages: list[dict]

    @property
    def revision(self) -> str:
        return identity(self.content)


def editions(conn: sqlite3.Connection, key: str) -> dict[str, Edition]:
    rows = conn.execute(
        "SELECT style,pages_json,updated_at FROM story_scripts WHERE canonical_key=? ORDER BY updated_at DESC,style",
        (key,),
    )
    out: dict[str, Edition] = {}
    for storage, raw, when in rows:
        original = storage.removeprefix(PRIOR)
        style = OLD_NAMES.get(original, original)
        if style not in STYLES:
            continue
        slot = (PRIOR if storage.startswith(PRIOR) else "") + style
        if slot in out and original != style:
            continue
        pages = decode(raw)
        if pages:
            out[slot] = Edition(storage, raw, when, pages)
    # Pre-versioned short scene descriptions duplicated the plot data. Never let them
    # unlock the AI route for an account that is only allowed to read.
    unknown = [s for s, e in out.items() if "_novelized" not in e.pages[0] and len(e.pages) >= 2
               and sum(len(str(p.get("narration") or "")) for p in e.pages) <= 45 * len(e.pages)]
    if unknown:
        row = conn.execute(
            "SELECT chapters_json FROM media_chapters WHERE canonical_key=? ORDER BY updated_at DESC LIMIT 1", (key,)
        ).fetchone()
        if row:
            try:
                chapters = json.loads(row[0])
                details = {str(ch.get("idx") or i): str(ch.get("detail") or "").strip()
                           for i, ch in enumerate(chapters, 1) if isinstance(ch, dict)}
            except (ValueError, TypeError):
                details = {}
            for slot in unknown:
                if all(str(p.get("narration") or "").strip() == details.get(str(p.get("chapter_idx") or p.get("idx") or i))
                       for i, p in enumerate(out[slot].pages, 1)):
                    del out[slot]
    return out


def store(conn, key: str, style: str, raw: str, when: str, expected: str, *, offline: bool = False) -> bool:
    """A late result cannot replace a book that changed while the model was writing."""
    assert style in STYLES
    conn.execute("BEGIN IMMEDIATE")
    prior = editions(conn, key).get(style)
    if (prior.revision if prior else "") != expected or (offline and prior):
        return False
    if not offline and not decode(raw):
        return False
    sql = (
        "INSERT INTO story_scripts(canonical_key,style,pages_json,updated_at) VALUES(?,?,?,?) "
        "ON CONFLICT(canonical_key,style) DO UPDATE SET pages_json=excluded.pages_json,updated_at=excluded.updated_at"
    )
    if prior:
        if prior.content == raw:
            return True
        conn.execute(sql, (key, PRIOR + style, prior.content, prior.updated_at))
    conn.execute(sql, (key, style, raw, when))
    # Bound each reader's choices to the two recoverable manuscripts. An
    # offline re-analysis is never a reason to discard an existing book.
    if not offline:
        slots = editions(conn, key)
        kept = [e.revision for name, e in slots.items() if name in (style, PRIOR + style)]
        if kept:
            placeholders = ",".join("?" for _ in kept)
            conn.execute(
                "DELETE FROM story_chapter_voices WHERE canonical_key=? AND style=? "
                f"AND revision NOT IN ({placeholders})", (key, style, *kept),
            )
    return True


def swap(conn, key: str, style: str, active: str, previous: str) -> bool:
    if style not in STYLES:
        return False
    conn.execute("BEGIN IMMEDIATE")
    entries = editions(conn, key)
    a, b = entries.get(style), entries.get(PRIOR + style)
    if not a or not b or a.revision != active or b.revision != previous:
        return False
    for to_slot, src in ((a.storage, b), (b.storage, a)):
        conn.execute(
            "UPDATE story_scripts SET pages_json=?,updated_at=? WHERE canonical_key=? AND style=?",
            (src.content, src.updated_at, key, to_slot),
        )
    return True


def _bounds(page: dict) -> tuple[int, int] | None:
    try:
        a, b = int(page["start_ms"]), int(page["end_ms"])
        if 0 <= a < b:
            return a, b
    except (KeyError, ValueError, OverflowError, TypeError):
        pass
    return None


def _same_moment(original: dict, candidate: dict) -> bool:
    # Two cuts may use the same idx for entirely different scenes. A combined chapter
    # can correspond to several shorter passages. Do not guess on absent timing.
    a, b = _bounds(original), _bounds(candidate)
    if a is None or b is None:
        return False
    overlap = min(a[1], b[1]) - max(a[0], b[0])
    return overlap >= .8 * min(a[1] - a[0], b[1] - b[0])


def readings(original: dict, current: str, editions_by_slot: dict[str, Edition]) -> list[dict]:
    out = []
    for slot, edition in editions_by_slot.items():
        style = slot.removeprefix(PRIOR)
        if slot == current or (slot.startswith(PRIOR) and style != current):
            continue
        previous = slot.startswith(PRIOR)
        matches = []
        for pos, pg in enumerate(edition.pages, 1):
            if not _same_moment(original, pg):
                continue
            prose = str(pg.get("narration") or "").strip()
            if not prose or prose == original.get("narration"):
                continue
            matches.append({
                "number": pos, "title": str(pg.get("title") or ""),
                "pov": str(pg.get("pov") or LONG_STYLES.get(style, "")),
                "narration": prose, "quote": str(pg.get("quote") or pg.get("quote_text") or ""),
                "start_ms": int(pg["start_ms"]), "end_ms": int(pg["end_ms"]),
            })
        if matches:
            out.append({"style": style, "previous": previous, "passages": matches})
    return out


def decorate(response: dict, shelf: dict[str, Edition], *, previous: bool = False, alongside: bool = False) -> None:
    if not response.get("ok") or not response.get("novelized"):
        return
    style = response["style"]
    slot = (PRIOR if previous else "") + style
    active = shelf.get(style)
    prior = shelf.get(PRIOR + style)
    selected = shelf.get(slot)
    if not selected:
        return
    response["active_revision"] = active.revision if active else ""
    response["previous_revision"] = prior.revision if prior else ""
    response["previous"] = previous
    response["reading"] = selected.pages[0].get("_reading") or ("book" if style == "ultimate" else "slides")
    if alongside:
        response["pages"] = [
            dict(page, readings=readings(page, slot, shelf)) for page in response["pages"]
        ]
