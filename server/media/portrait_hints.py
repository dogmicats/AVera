"""Non-identifying, read-only priorities from already generated local previews."""
from __future__ import annotations

import io
import json
import math
from pathlib import Path
import re

from PIL import Image
from .cloud_guard import is_path_on_cloud_mount
from .portrait_evidence import VERSION, digest, regular, _local_directory

_LIMIT = 10
_MAX_BYTES = 4 * 1024 * 1024


def _read(path, limit=_MAX_BYTES):
    info = regular(path)
    if not 0 < info.st_size <= limit:
        raise OSError("invalid thumbnail size")
    with path.open("rb") as stream:
        data = stream.read(info.st_size + 1)
    now = regular(path)
    if (len(data) != info.st_size or
            any(getattr(now, k) != getattr(info, k) for k in
                ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns"))):
        raise OSError("unstable thumbnail")
    return data


def _pictures(assets: Path, source, duration, version, roots):
    frames = assets / "frames"
    # Do not stat an asset directory overlapping a blocked root, even a child mount.
    if (is_path_on_cloud_mount(frames, roots) or
            any(is_path_on_cloud_mount(p, [frames]) for p in roots) or not _local_directory(frames)):
        return
    directory = frames / str(source.file_id)
    if _local_directory(directory):
        pattern = re.compile(rf"([0-9]{{1,10}})\.v{version}\.{source.revision}\.jpg")
        # Nothing here calls a preview or screenshot producer.
        import os
        candidates = []
        with os.scandir(directory) as entries:
            for i, ent in enumerate(entries):
                if i >= 512:
                    break
                if match := pattern.fullmatch(ent.name):
                    ms = int(match[1])
                    if 0 <= ms <= (duration - 3)*1000:
                        candidates.append((ms, Path(ent.path)))
        candidates.sort(key=lambda t: t[0])
        step = max(1, len(candidates) / _LIMIT)
        for index in range(min(len(candidates), _LIMIT)):
            ms, image = candidates[int(index * step)]
            try:
                marker = regular(image)
                token = digest((version, "still", marker.st_ino, marker.st_mtime_ns, marker.st_size))
                yield ms, image, token, None
            except OSError:
                continue

    preview = frames / "preview"
    folder = preview / str(source.file_id)
    if not _local_directory(preview) or not _local_directory(folder):
        return
    metadata = _read(folder / "meta.json", 8192)
    data = json.loads(metadata)
    if (not isinstance(data, dict) or data.get("revision") != source.revision or data.get("v") != version
            or data.get("file_id") != source.file_id):
        return
    step, count, cols, rows, width, height = (data.get(k) for k in ("interval","count","cols","rows","w","h"))
    if not all(type(n) is int for n in (step, count, cols, rows, width, height)):
        return
    if not (10 <= step <= 120 and cols == 10 and 1 <= count <= 100 and rows == math.ceil(count / cols)
            and width == 160 and height == 90 and count * step <= duration + 1
            and abs(float(data["duration"]) - duration) <= 1):
        return
    sprite = folder / "sprite.jpg"
    marker = regular(sprite)
    token = digest((version, "sheet", marker.st_ino, marker.st_mtime_ns, marker.st_size,
                    digest(metadata.hex())))
    # fps=1/step chooses the closest frame to the centre of the interval.
    # It is a cue. The real seek and identity check are performed on the source.
    for i in range(min(_LIMIT, count)):
        k = int((i+.5) * count/min(_LIMIT, count))
        ms = int((k+.5) * step * 1000)
        if ms <= (duration-3)*1000:
            yield ms, sprite, token, (k, width, height, cols, rows)


def _face_hint(image):
    from .portrait_verify import _detect
    import cv2
    import numpy as np
    rgb = np.asarray(image.convert("RGB"))
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    try:
        boxes = _detect(bgr)
    except (cv2.error, AttributeError, ImportError) as exc:
        raise ValueError("preview unavailable") from exc
    if not boxes:
        return 0.
    # No identities or exclusions are inferred from a tiny preview.
    # Letterboxing, low resolution and rotation must not set the final crop.
    area = float(image.width * image.height)
    return max((min(.45, float(f[2]*f[3])/area)*float(f[-1])
                for f in boxes if float(f[-1]) >= .68), default=0.)


def priorities(store, assets, source, duration, original, *, cancelled, verify, detect=None):
    """Substitute at most one high potential spot in each third. Keep broad coverage."""
    if not store.path or duration < 25 or len(original) < 5:
        return original
    from server.domains.media_experience import PREVIEW_VERSION
    detect = detect or _face_hint
    candidates = []
    opened = {}
    try:
        verify()
        for ms, path, stamp, tile in _pictures(assets, source, duration, PREVIEW_VERSION, store.roots):
            if cancelled():
                break

            def evaluate():
                if path not in opened:
                    with Image.open(io.BytesIO(_read(path)), formats=["JPEG"]) as img:
                        if (img.width * img.height > 2_000_000 or
                                tile and img.size != (tile[1]*tile[3], tile[2]*tile[4])):
                            return
                        opened[path] = img.convert("RGB")
                    store.counter["sheets" if tile else "stills"] += 1
                picture = opened[path]
                if tile:
                    k, w, h, cols, _ = tile
                    x, y = k % cols * w, k // cols * h
                    picture = picture.crop((x, y, x+w, y+h))
                score = detect(picture)
                if math.isfinite(score) and 0 <= score <= 1:
                    return {"format": VERSION, "score": score}

            try:
                record = store.obtain(source, ms, "preview-"+stamp, evaluate,
                                      cancelled=cancelled, verify=verify)
                if record and record["score"] > 0:
                    candidates.append((record["score"], ms))
            except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
                continue
    except (OSError, ValueError, TypeError, KeyError, ImportError, Image.DecompressionBombError):
        store.counter["preview_missing"] += 1
    chosen = {}
    for score, ms in sorted(candidates, key=lambda item: (-item[0], item[1])):
        idx = min(2, int(ms/(duration * 1000) * 3))
        chosen.setdefault(idx, ms/1000)
        if len(chosen) == min(3, len(original)//3):
            break
    if not chosen:
        return original
    remaining = list(original)
    for ts in chosen.values():
        nearest = min(remaining, key=lambda t: abs(t-ts))
        remaining.remove(nearest)
    store.counter["prioritized"] += len(chosen)
    return list(chosen.values()) + remaining
