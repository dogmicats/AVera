"""One deliberate change from an existing still. Reading the index starts no media jobs."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from server.ai.vision import _film_outfit_cues, _RE_COMPILATION, _RELAXED_SKIN_OUTFITS
from server.ingest.inventory import source_condition


def _strings(value):
    try:
        values = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return []
    if not isinstance(values, list):
        return []
    return [s for s in values if isinstance(s, str) and s.strip()]


def _single_actor(row):
    # A cast credit is not evidence about the face in a group photograph.
    names = _strings(row["actors_json"])
    linked = _strings(row["linked"])
    if len(names) > 1 or len(linked) > 1 or _RE_COMPILATION.search(row["title"]):
        return ""
    name = (linked or names or [""])[0].strip()
    return "" if name.casefold() in {"未知", "素人", "不明", "unknown", "n/a", "佚名"} else name


def _year(row):
    match = re.match(r"^(19\d{2}|20\d{2})(?:[-./]|$)", row["release_date"] or "")
    return match[1] if match else ""


@dataclass(frozen=True)
class Look:
    outfits: tuple = ()
    styles: tuple = ()
    quality: float = 0.0
    duplicate: bool = False


def _look(row, attrs):
    """Use the wardrobe's original still-specific evidence and gates, never its cover fallback."""
    if not attrs:
        return Look()
    try:
        data = json.loads(attrs)
        if not isinstance(data, dict) or data.get("dup_of"):
            return Look(duplicate=True)
        clean = float(data.get("clean_score", 0))
        person = float(data.get("person_score", 0))
        skin = float(data.get("skin_ratio", 1))
    except (ValueError, TypeError, OverflowError):
        return Look()
    if not 0.45 <= clean <= 1:
        return Look()
    outfits = []
    if 0.36 <= person <= 1 and 0 <= skin <= 0.55:
        cues = _film_outfit_cues(row["title"], row["tags_json"], row["original_title"], row["series"])
        strongest = sorted(cues, key=cues.get, reverse=True)[:2]
        outfits = [name for name in _strings(data.get("outfit_tags_json"))
                   if name in strongest and cues[name] >= 2.0
                   and skin <= (0.55 if name in _RELAXED_SKIN_OUTFITS else 0.36)]
    return Look(tuple(outfits[:2]), tuple(_strings(data.get("style_tags"))[:4]), clean)


def _works(db, allowed, iid):
    condition, args = source_condition(allowed)
    sql = (
        "SELECT ci.id,ci.canonical_key,ci.title,ci.original_title,ci.number,ci.series,ci.actors_json,"
        "ci.release_date,ci.tags_json,ci.extrafanart_json,"
        "(SELECT json_group_array(a.canonical_name) FROM item_actors ia JOIN actors a ON a.id=ia.actor_id "
        "WHERE ia.item_id=ci.id) AS linked FROM catalog_items ci "
        "WHERE ci.extrafanart_json NOT IN ('','[]') AND EXISTS (SELECT 1 FROM catalog_sources cs "
        f"WHERE cs.item_id=ci.id AND cs.is_online=1 AND {condition})"
    )
    with db.catalog_db() as conn:
        origin = conn.execute(sql + " AND ci.id=?", (*args, iid)).fetchone()
        if not origin:
            return None, []
        others = conn.execute(sql + " AND ci.id!=? ORDER BY ci.updated_at DESC,ci.id", (*args, iid)).fetchall()
    return origin, others


def from_still(ctx, allowed, iid, index):
    """No face inference, no position in a video, no changes to favorites or taste."""
    origin, others = _works(ctx.db, allowed, iid)
    refs = _strings(origin["extrafanart_json"]) if origin else []
    if not 0 <= index < len(refs) or not others:
        return {"groups": []}
    ref = refs[index]
    actor, year = _single_actor(origin), _year(origin)
    with ctx.db.user_db() as conn:
        source = conn.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key=? AND still_ref=?",
                              (origin["canonical_key"], ref)).fetchone()
        anchor = _look(origin, source[0] if source else None)
    if not actor and not anchor.styles:
        return {"groups": []}

    # Read still evidence in bounded batches and only for works visible to this account.
    groups = {}
    def offer(key, label, reason, row, image, caption, score=0.0):
        group = groups.setdefault(key, {"key": key, "label": label, "reason": reason, "items": {}})
        items = group["items"]
        if row["id"] in items and items[row["id"]][0] >= score:
            return
        if len(items) >= 12 and row["id"] not in items:
            return
        items[row["id"]] = (score, {
            "item_id": row["id"], "number": row["number"], "title": row["title"],
            "url": ctx.public_image_url(image), "caption": caption,
        })

    tags = [tag for tag in _strings(origin["tags_json"]) if len(tag) <= 24 and tag not in {
        "高清", "HD", "4K", "中字", "字幕", "独占", "单体作品", "単体作品", "高画質", "1080p",
    }]
    for start in range(0, len(others), 256):
        batch = others[start:start + 256]
        attrs = {}
        if anchor.outfits or anchor.styles:
            with ctx.db.user_db() as conn:
                attrs = {(x[0], x[1]): x[2] for x in conn.execute(
                    "SELECT canonical_key,still_ref,attrs_json FROM still_attrs "
                    "WHERE canonical_key IN (SELECT value FROM json_each(?))",
                    (json.dumps([row["canonical_key"] for row in batch]),),
                )}
        for row in batch:
            other_actor, other_year = _single_actor(row), _year(row)
            same = bool(actor and actor == other_actor)
            different = bool(actor and other_actor and actor != other_actor)
            shared_tags = set(_strings(row["tags_json"])).intersection(tags) if different else set()
            if not (same or shared_tags or anchor.styles or (anchor.outfits and different)):
                continue
            for image in _strings(row["extrafanart_json"]):
                if image == ref:
                    continue
                look = _look(row, attrs.get((row["canonical_key"], image)))
                if look.duplicate:
                    continue
                quality = look.quality
                if different:
                    for n, outfit in enumerate(anchor.outfits):
                        if outfit in look.outfits:
                            offer(f"outfit{n}", "同造型 · 换演员", f"剧照与作品资料都指向「{outfit}」",
                                  row, image, f"{other_actor} · {outfit}", quality)
                    for n, tag in enumerate(tags[:4]):
                        if tag in shared_tags:
                            offer(f"tag{n}", f"同标签 · {tag}", "换位演员，保留作品标签。剧照供对照",
                                  row, image, f"{other_actor} · {tag}", quality)
                if same and year and other_year and other_year != year:
                    offer("year", "同演员 · 换年份", f"{actor} · 从 {year} 年看向其他年份",
                          row, image, f"{actor} · {other_year} 年", quality)
                if (same and anchor.styles and look.styles and set(look.styles).isdisjoint(anchor.styles)):
                    offer("different", "同演员 · 换风格", f"同为{actor}出演，换一种画面风格",
                          row, image, look.styles[0], quality)
                for n, style in enumerate(anchor.styles[:2]):
                    if style in look.styles:
                        offer(f"light{n}", f"相似 · {style}", "按这张剧照的画面风格找，不代表正片时间点",
                              row, image, style, quality)

    order = ["outfit0", "outfit1", "different", "year", "light0", "light1", "tag0", "tag1", "tag2", "tag3"]
    result = []
    for key in order:
        if key not in groups:
            continue
        group = groups[key]
        group["items"] = [item for _, item in group["items"].values()]
        result.append(group)
    return {"origin": ctx.public_image_url(ref), "groups": result}
