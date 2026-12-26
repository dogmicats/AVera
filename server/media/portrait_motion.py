"""Short, local shot selection. No source paths, identities or pixels are persisted here."""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median

from server.media import cover_focus, portrait_verify

# Four output frames between observations. Eight positions cover frame 0..28.
FPS = 12
STRIDE = 4
COUNT = 8
INTERVAL = STRIDE / FPS


class Unavailable(Exception):
    """Unable to validate the shot with the installed local models."""


@dataclass(frozen=True)
class Pose:
    size: tuple[int, int]
    face: tuple[float, float, float, float]
    eyes: float
    others: tuple
    score: float
    detail: float

    @property
    def center(self):
        return self.face[0] + self.face[2] / 2


def pose(info, target, size, score, detail):
    # Store only in the actor's ephemeral selection, not the shared measurement.
    other = tuple(tuple(map(float, box[:4])) for box in info["all_faces"] if box is not target)
    return Pose(tuple(size), tuple(map(float, target[:4])), float(target[5] + target[7])/2,
                other, float(score), float(detail))


def _bound(value, upper):
    return max(0, min(upper, round(value / 2) * 2))


def _smooth(points, span, upper):
    """Hold a steady camera. Dampen detector jitter without lagging a pan."""
    middle = median(points)
    if max(abs(v - middle) for v in points) < span * .035:
        return [_bound(middle, upper)] * len(points)
    extended = [points[0], *points, points[-1]]
    result = []
    for a, b, c in zip(extended, extended[1:], extended[2:]):
        v = _bound((a + 2*b + c)/4, upper)
        result.append(result[-1] if result and abs(v-result[-1]) < .022*span else v)
    return result


def _in_frame(sample, left, top, width, height):
    x, y, w, h = sample.face
    if (x < left + .025*width or x+w > left + .975*width or
            y < top + .03*height or y+h > top + .96*height or
            not .19*height <= sample.eyes-top <= .48*height):
        return False
    for ox, oy, ow, oh in sample.others:
        if ox < left+width and ox+ow > left and oy < top+height and oy+oh > top:
            return False
    return True


def _compose(samples):
    if any(s is None or s.size != samples[0].size for s in samples):
        return None
    if any(not all(map(math.isfinite, (*s.face, s.eyes, s.score, s.detail))) or
           s.score <= 0 or s.detail < 18 or min(s.face[2:]) <= 0 for s in samples):
        return None
    w, h = samples[0].size
    heights = [s.face[3] for s in samples]
    if min(heights) < .74*max(heights):
        return None
    unit = min(w//6, h//8, max(1, round(median(heights)*2.9/8)))
    cw, ch = unit*6, unit*8
    if not unit or max(heights) > .66*ch:
        return None
    xs = _smooth([s.center-cw/2 for s in samples], cw, w-cw)
    ys = _smooth([s.eyes-.32*ch for s in samples], ch, h-ch)
    if not all(_in_frame(s, x, y, cw, ch) for s, x, y in zip(samples, xs, ys)):
        return None
    # Never pan through a cut. Require the end to join the first composition.
    framed = [((s.center-x)/cw, (s.eyes-y)/ch) for s, x, y in zip(samples, xs, ys)]
    if math.dist(framed[0], framed[-1]) > .115:
        return None
    if any(abs(a.center-b.center) > cw*.23 or abs(a.eyes-b.eyes) > ch*.19
           or max(a.face[3], b.face[3]) > 1.19*min(a.face[3], b.face[3])
           for a, b in zip(samples, samples[1:])):
        return None
    def axis(values, span):
        if all(v == values[0] for v in values):
            return str(values[0])
        return f"'{span}*({cover_focus._pan([v/span for v in values], INTERVAL)})'"
    return f"crop={cw}:{ch}:{axis(xs, cw)}:{axis(ys, ch)}"


def choose(anchor, duration, observation, *, remaining):
    """Try neighboring starts within the same small, verified window.

    The callback retrieves revision-bound measurements shared with other actors.
    At most ten different timestamps, regardless of the number of starts.
    """
    evidence = {}
    choices = []
    for start in (0, -1, 1):
        first = round(anchor + start*INTERVAL, 3)
        if first < 0 or duration and first+2.4 > duration:
            continue
        window = []
        for i in range(start, start+COUNT):
            if i not in evidence:
                if remaining() <= 0:
                    return max(choices, default=None)
                evidence[i] = observation(round(anchor+i*INTERVAL, 3))
            if evidence[i] is None:
                break
            window.append(evidence[i])
        if len(window) != COUNT or not (crop := _compose(window)):
            continue
        # Prefer a clear, well-identified first frame and a consistent subject.
        q = [item.score for item in window]
        sharpness = [item.detail for item in window]
        if sharpness[0] < .65*median(sharpness):
            continue
        score = min(q)*.30 + median(q)*.40 + q[0]*.30
        choices.append((score, -abs(start), first, crop))
    return max(choices, default=None)


def _motion_quality(levels, boxes, differences):
    """Review the actual encoded frames, including the wrap back to frame zero."""
    if not levels or len(boxes) != len(levels) or len(differences) != len(levels):
        return False
    if (min(levels) < 18 or levels[0] < .65*median(levels) or
            any(not math.isfinite(v) for v in (*levels, *differences))):
        return False
    steps, wrap = differences[:-1], differences[-1]
    ordinary = median(steps)
    if (sum(d >= .8 for d in steps) < len(steps)//3 or
            max(steps) > min(43., max(16., ordinary*5.5)) or
            wrap > min(28., max(10., ordinary*3.5))):
        return False
    if math.dist(boxes[0], boxes[-1]) > .125:
        return False
    return all(math.dist(a,b) < .105 for a,b in zip(boxes, boxes[1:]))


def review(path, refs, assets, *, match, cancelled, measure):
    """Automatic publishing gate. No match, model, motion or full duration means no replacement."""
    import cv2
    import numpy as np
    from PIL import Image

    if not refs:
        return False
    try:
        with Image.open(path, formats=["WEBP"]) as clip:
            if clip.size != (300, 400) or not 28 <= clip.n_frames <= 30 or clip.info.get("loop") != 0:
                return False
            previous = first = None
            boxes, levels, changes = [], [], []
            total = 0
            tolerated = 0
            for i in range(clip.n_frames):
                if cancelled():
                    return False
                clip.seek(i)
                frame = cv2.cvtColor(np.asarray(clip.convert("RGB")), cv2.COLOR_RGB2BGR)
                dt = clip.info.get("duration")
                if not isinstance(dt, int) or not 74 <= dt <= 94:
                    return False
                total += dt
                found = portrait_verify._detect(frame)
                if len(found) > 1:
                    return False
                full = False
                if found:
                    f = found[0]
                    if not np.isfinite(f).all() or f[-1] < .70:
                        return False
                    ok, score = match(refs, frame, found, assets, min_cos=.28)
                    if not math.isfinite(score) or score < .18 or score > 1.00001:
                        return False
                    full = ok and score >= .28
                    if not full and score < .22:
                        return False
                if not full:
                    tolerated += 1
                    if i == 0 or tolerated > 3:
                        return False
                    boxes.append(boxes[-1])
                    levels.append(levels[-1])
                else:
                    face = tuple(round(float(v)) for v in f[:4])
                    x,y,w,h = face
                    eyes = float(f[5] + f[7])/2
                    if min(w,h) < 1 or not _in_frame(Pose((300,400),face,eyes,(),score,0.),0,0,300,400):
                        return False
                    boxes.append(((x+w/2)/300, eyes/400, h/400))
                    levels.append(measure(frame, (300,400,0,0), face))
                # Compare the central face region. Background movement alone is not a portrait.
                patch = cv2.resize(frame[52:244,54:246], (48,48), interpolation=cv2.INTER_AREA)
                if previous is None:
                    first = patch
                else:
                    changes.append(float(cv2.absdiff(previous,patch).mean()))
                previous = patch
            if not 2300 <= total <= 2500:
                return False
            changes.append(float(cv2.absdiff(previous,first).mean()))
            return _motion_quality(levels, boxes, changes)
    except (OSError, ValueError, SyntaxError, EOFError, IndexError, Image.DecompressionBombError, cv2.error):
        return False
