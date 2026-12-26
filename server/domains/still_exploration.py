"""One deliberate change from an existing still. Reading the index starts no media jobs."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from server.ai import still_index
from server.ai.siglip_engine import LIGHT
from server.ai.vision import _RE_COMPILATION, _RELAXED_SKIN_OUTFITS
from server.media.scene_art import valid_ref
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
    colors: tuple = ()
    quality: float = 0.0
    duplicate: bool = False


def _look(data):
    """Use only labels from this particular picture, with wardrobe's skin and crop guards."""
    if not still_index.usable(data, minimum=.45):
        return Look(duplicate=True)
    try:
        clean = float(data.get("clean_score", 0))
        person = float(data.get("person_score", 0))
        skin = float(data.get("skin_ratio", 1))
    except (ValueError, TypeError, OverflowError):
        return Look(duplicate=True)
    outfits = []
    if 0.36 <= person <= 1 and 0 <= skin <= 0.55:
        names = still_index.picture_outfits(data)
        outfits = [name for name in names if skin <= (0.55 if name in _RELAXED_SKIN_OUTFITS else 0.36)]
    styles = _strings(data.get("style_tags"))
    colors = [c for c in still_index.picture_labels(data) if c not in styles]
    return Look(tuple(dict.fromkeys(outfits))[:2], tuple(styles[:3]), tuple(colors[:3]), clean)


def _pictures(db, refs):
    with db.user_db() as conn:
        for ck, key, attrs in conn.execute(
            "SELECT canonical_key,still_ref,attrs_json FROM still_attrs "
            "WHERE canonical_key IN (SELECT value FROM json_each(?))", (json.dumps(list(refs)),)
        ):
            try:
                data = json.loads(attrs)
            except (ValueError, TypeError):
                continue
            actual = still_index.resolve(key, data, refs.get(ck))
            if actual and not (look := _look(data)).duplicate:
                yield ck, actual, look


_LOW_SIGNAL_TERMS = frozenset({"pair", "alone", "crowd", "standing", "seated", "clothed", "close", "half-body", "full-body", "wide"})


def item_still_gallery_terms(db, canonical_key: str, raw_stills: list[str], *, vision=None) -> list[list[dict[str, str]]]:
    """Read verified labels for the exact current stills, without starting media work."""
    from server.ai.gallery.terms import TERMS, ACTIVE_ONLY, FIXED
    priority = {name: i for i, name in enumerate(("outfit", "look", "state", "action", "scene", "angle"))}
    refs = set(raw_stills)
    found = {ref: set() for ref in raw_stills}
    with db.user_db() as conn:
        rows = conn.execute("SELECT still_ref,attrs_json FROM still_attrs WHERE canonical_key=?", (canonical_key,)).fetchall()
    for key, raw in rows:
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                continue
            ref = still_index.resolve(key, data, refs)
            proof = data.get("gallery_v1", {})
            if not ref or not isinstance(proof, dict) or proof.get("method") != "verified_still":
                continue
            labels = proof.get("labels", [])
            subjects = proof.get("subjects", [])
            values = list(labels) if isinstance(labels, list) else []
            if isinstance(subjects, list):
                for subject in subjects:
                    if isinstance(subject, list):
                        values.extend(subject)
            found[ref].update(t for t in values if isinstance(t, str) and t in TERMS and t not in ACTIVE_ONLY | FIXED | {"portrait", "landscape"})
        except (ValueError, TypeError):
            continue
    output = []
    for ref in raw_stills:
        values = found[ref]
        expressive = values - _LOW_SIGNAL_TERMS
        picked = sorted(expressive or values, key=lambda t: (t in _LOW_SIGNAL_TERMS, priority.get(TERMS[t].group, 99), t))
        if not expressive:
            picked = picked[:1]
        output.append([{"id": t, "name": TERMS[t].name, "group": TERMS[t].group} for t in picked[:4]])
    return output


def _works(db, allowed, iid):
    condition, args = source_condition(allowed)
    sql = (
        "SELECT ci.id,ci.canonical_key,ci.title,ci.number,ci.actors_json,"
        "ci.release_date,ci.extrafanart_json,"
        "(SELECT json_group_array(a.canonical_name) FROM item_actors ia JOIN actors a ON a.id=ia.actor_id "
        "WHERE ia.item_id=ci.id) AS linked FROM catalog_items ci "
        "WHERE ci.extrafanart_json NOT IN ('','[]') AND EXISTS (SELECT 1 FROM catalog_sources cs "
        f"WHERE cs.item_id=ci.id AND {condition})"
    )
    with db.catalog_db() as conn:
        origin = conn.execute(sql + " AND ci.id=?", (*args, iid)).fetchone()
        if not origin:
            return None, []
        others = conn.execute(sql + " AND ci.id!=? AND EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ci.id AND cs.is_online=1 AND " + condition + ") ORDER BY ci.updated_at DESC,ci.id", (*args, iid, *args)).fetchall()
    return origin, others


def from_still(ctx, allowed, iid, index, ref_url: str = ""):
    """No face inference, no position in a video, no changes to favorites or taste."""
    return related(ctx.vision, ctx.public_image_url, allowed, iid, index=index, ref_url=ref_url)


def related(vision, public_url, allowed, iid, *, index=-1, ref="", ref_url="", include_vectors=True):
    origin, others = _works(vision.db, allowed, iid)
    refs = _strings(origin["extrafanart_json"]) if origin else []
    if not ref and 0 <= index < len(refs):
        ref = refs[index]
    if not ref and ref_url:
        from server.domains.media_experience import still_url_identity
        identity = still_url_identity(ref_url)
        ref = next ( (r for r in refs if r == ref_url or still_url_identity(public_url(r)) == identity), "")
    if not ref or ref not in refs:
        return {"groups": []}
    if not valid_ref(ref):
        return {"groups": []}
    ck = origin["canonical_key"]
    gallery_terms = item_still_gallery_terms(vision.db, ck, [ref])[0]
    actor, year = _single_actor(origin), _year(origin)
    anchor = next((look for _, _, look in _pictures(vision.db, {ck: {ref}})), Look())
    model, vec = still_index.lookup(vision.db, ck, set(refs), ref) if include_vectors else ("", [])
    if model in (LIGHT, "legacy_vec", "avera-lite-v1") and len(vec) < 4:
        vec = []
    elements = (*anchor.outfits, *anchor.styles, *anchor.colors)
    if not others or (not vec and not elements):
        return {"origin": public_url(ref), "groups": [], "elements": [], "gallery_terms": gallery_terms}

    by_ck = {r["canonical_key"]: r for r in others}
    current = {k: {s for s in _strings(r["extrafanart_json"]) if valid_ref(s)} for k, r in by_ck.items()}
    current[ck] = {s for s in refs if valid_ref(s)}
    similarities = {}
    if vec:
        for score, key, url in still_index.similar(vision.db, current, model, vec, cache=vision.still_vectors):
            if key != ck and url != ref and score < .997:
                similarities[key, url] = score
    groups = {}

    def offer(key, label, reason, row, image, caption, score):
        group = groups.setdefault(key, {"key": key, "label": label, "reason": reason, "items": {}})
        items = group["items"]
        if row["id"] in items and items[row["id"]][0] >= score:
            return
        items[row["id"]] = (score, {
            "item_id": row["id"], "number": row["number"], "title": row["title"],
            "url": image, "caption": caption,
        })

    if elements:
        visible = frozenset((key, frozenset(images)) for key, images in current.items() if images)

        def read_looks():
            result = []
            for entry in _pictures(vision.db, current):
                if len(result) >= 200000:
                    return None
                result.append(entry)
            return result

        looks = vision.still_looks.get_or_create(
            (visible,), read_looks, version=vision.db.version("still_attrs"), shared=True,
        )
        for key, image, look in looks if looks is not None else _pictures(vision.db, current):
            if key == ck or image == ref:
                continue
            shared_style = set(look.styles) & set(anchor.styles)
            shared_outfit = set(look.outfits) & set(anchor.outfits)
            shared_color = set(look.colors) & set(anchor.colors)
            if not shared_style and not shared_outfit and not shared_color:
                continue
            row = by_ck[key]
            other_actor, other_year = _single_actor(row), _year(row)
            same = actor and actor == other_actor
            sim = similarities.get((key, image), 0.)
            quality = look.quality + sim + .25 * len(shared_style) + .5 * len(shared_outfit) + .1 * len(shared_color)
            for n, outfit in enumerate(anchor.outfits):
                if outfit in shared_outfit:
                    offer(f"outfit{n}", f"造型 · {outfit}", "两张剧照都识别到了这种造型",
                          row, image, f"{other_actor} · {outfit}" if other_actor else outfit, quality)
            for n, style in enumerate(anchor.styles):
                if style in shared_style:
                    offer(f"light{n}", f"风格 · {style}", "按所选剧照的构图和光线寻找",
                          row, image, style, quality)
            for n, color in enumerate(anchor.colors):
                if color in shared_color:
                    offer(f"color{n}", f"光色 · {color}", "按这张剧照的实际光色寻找",
                          row, image, color, quality)
            if same and year and other_year and other_year != year:
                element = next(t for t in elements if t in shared_style or t in shared_outfit or t in shared_color)
                offer("year", "同演员 · 换年份", f"{actor}出演的其他年份里，画面有哪些相似之处",
                      row, image, f"{other_year} 年 · {element}", quality)
    for (key, image), sim in similarities.items():
        light = model in (LIGHT, "legacy_vec", "avera-lite-v1")
        label = "色彩与构图" if light else "画面相近"
        offer("similar", label, "从这张剧照出发，寻找画面相近的瞬间", by_ck[key], image, label, sim)

    order = ["outfit0", "outfit1", "light0", "light1", "light2", "similar", "color0", "color1", "color2", "year"]
    result = []
    urls = {}
    for key in order:
        if key not in groups:
            continue
        group = groups[key]
        best = sorted(group["items"].values(), key=lambda v: (-v[0], -v[1]["item_id"]))
        group["items"] = []
        for _, item in best[:12]:
            image = item["url"]
            if image not in urls:
                urls[image] = public_url(image)
            group["items"].append({**item, "url": urls[image]})
        result.append(group)
    return {"origin": public_url(ref), "groups": result, "elements": list(elements), "gallery_terms": gallery_terms}
