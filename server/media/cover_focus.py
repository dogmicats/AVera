"""Offline framing for a movie's vertical animated cover, independent of actor portraits."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math
from pathlib import Path
import sqlite3

from server.media import portrait_verify, wardrobe_portrait


def cast_references(db, assets: Path, item_id: int):
    """Use only the current item's linked cast and already managed single-face photos."""
    if db is None or not portrait_verify.ensure_sface_model(assets, allow_download=False):
        return {}
    try:
        with db.catalog_db() as conn:
            cast = conn.execute(
                "SELECT a.id,a.avatar_path,a.updated_at FROM item_actors ia "
                "JOIN actors a ON a.id=ia.actor_id WHERE ia.item_id=? "
                "AND lower(trim(a.gender)) IN ('female','f','女') AND a.avatar_path!='' "
                "ORDER BY a.id LIMIT 8", (item_id,),
            ).fetchall()
    except sqlite3.Error:
        return {}
    refs = {}
    for aid, raw, updated in cast:
        ref = wardrobe_portrait.reference(assets, aid, raw, updated)
        features = wardrobe_portrait.read_features(ref, assets)
        if len(features) == 1:
            refs[aid] = features[0]
    return refs


@dataclass(frozen=True)
class Location:
    x: float  # face centre as fraction of frame width
    eye: float  # eye line as fraction of height
    height: float  # face height as fraction of height


def locate(info, refs, assets):
    """Match each face, never interpreting an unavailable match as a positive."""
    faces = info.get("all_faces", ())
    if not refs or not 1 <= len(faces) <= 6 or info.get("best_bgr") is None:
        return {}
    bgr = info["best_bgr"]
    h, w = bgr.shape[:2]
    vectors = portrait_verify.extract_face_features(bgr, faces, assets, allow_download=False)
    if len(vectors) != len(faces):
        return {}
    matches = {}
    for aid, ref in refs.items():
        index = wardrobe_portrait._unique_match(ref, vectors)
        if index is None:
            continue
        f = faces[index]
        x = float(f[0] + f[2] / 2) / w
        eye = float(f[5] + f[7]) / (2 * h)
        size = float(f[3]) / h
        if float(f[-1]) >= .70 and 0 < x < 1 and 0 < eye < 1 and .05 <= size <= .88:
            matches[aid] = Location(x, eye, size)
    return matches


# Preserve everyone when identity is uncertain. The backdrop fills the poster
# without stretching the picture or centring a close-up on an unrelated face.
FULL_FRAME = (
    "fps=12,split[bg][fg];[bg]scale=100:140:force_original_aspect_ratio=increase,"
    "crop=100:140,boxblur=8:2,eq=brightness=-0.12,scale=300:420[matte];"
    "[fg]scale=300:420:force_original_aspect_ratio=decrease:force_divisible_by=2[front];"
    "[matte][front]overlay=(W-w)/2:(H-h)/2:shortest=1,setsar=1"
)


def _pan(values, interval):
    # Dead band for detection noise. Interpolate genuine movement and cut
    # directly at a shot change instead of panning across the other subject.
    held = [values[0]]
    for x in values[1:]:
        held.append(held[-1] if abs(x-held[-1]) < .022 else x)
    expr = f"{held[-1]:.6f}"
    for i in reversed(range(len(held)-1)):
        a, b = held[i:i+2]
        part = f"{a:.6f}"
        end = interval * (i+1)
        if abs(b-a) > .24:
            end -= interval/2
        elif a != b:
            part += f"+({b-a:.6f})*clip((t-{i*interval:.5f})/{interval:.5f},0,1)"
        expr = f"if(lt(t,{end:.5f}),{part},{expr})"
    return expr


def framing(samples, interval, aspect):
    """Use a single consistent performer and fixed zoom for the whole loop."""
    counts = Counter(aid for frame in samples for aid in frame)
    if not counts or len(samples) < 3:
        return None
    target = max(counts, key=lambda key: (counts[key], sum(
        frame[key].height for frame in samples if key in frame)))
    points = [s.get(target) for s in samples]
    if counts[target] < math.ceil(len(samples)*.75) or not points[0] or not points[-1]:
        return None
    for i, p in enumerate(points):
        if p:
            continue
        a, b = points[i-1], points[i+1]
        if samples[i] or not a or not b or abs(a.x-b.x) > .13 or abs(a.eye-b.eye) > .14:
            return None
        points[i] = Location((a.x+b.x)/2, (a.eye+b.eye)/2, max(a.height,b.height))
    # Frame at 5:7 to match the actual poster. Keep the head and shoulders,
    # never upscale a small face into a full-frame close-up.
    largest = max(p.height for p in points)
    height = min(1., aspect * 7/5, max(.72, largest * 3.15))
    if height < 1.55 * largest:
        return None
    width = height * 5 / (7 * aspect)
    def bound(v, span):
        return max(0., min(1.-span, v))
    x = _pan([bound(p.x - width/2, width) for p in points], interval)
    y = _pan([bound(p.eye - height*.34, height) for p in points], interval)
    return (f"fps=12,crop=w='trunc(iw*{width:.7f}/2)*2':h='trunc(ih*{height:.7f}/2)*2':"
            f"x='iw*({x})':y='ih*({y})',scale=300:420:flags=lanczos,setsar=1")
