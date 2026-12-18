"""Local YuNet portrait screening and optional SFace reference matching."""

from __future__ import annotations

import io
import os
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from server.scraper.cropper import YUNET_MODEL_PATH

_detector_lock = threading.Lock()
_recognizer_lock = threading.Lock()
_download_lock = threading.Lock()
_retry_after = 0.0
_MODEL = "face_recognition_sface_2021dec.onnx"
_MODEL_ROOTS = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/",
    "https://cdn.jsdelivr.net/gh/opencv/opencv_zoo@main/models/face_recognition_sface/",
)


def is_ui_screenshot(bgr) -> bool:
    import numpy as np

    h = len(bgr)
    strip = max(1, round(h * .08))
    for bar in (bgr[:strip], bgr[-strip:]):
        # Measure spatial variance per channel so colored solid bars also count.
        flat = bar.std(axis=(0, 1)).max() < 7.5
        if flat or np.mean((bar.mean(2) > 238) & (bar.std(2) < 14)) >= .82:
            return bool(bgr[h // 5:h - h // 5].std() > 28)
    return False


def is_flat_graphic(bgr, face_count: int) -> bool:
    import cv2
    import numpy as np

    bins = cv2.resize(bgr, (64, 64), interpolation=cv2.INTER_AREA).astype(np.int32) >> 4
    counts = np.bincount((bins @ [256, 16, 1]).ravel())
    return bool(np.sort(counts)[-3:].sum() > 4096 * (.74 if face_count else .62))


def component_revision(path):
    """Refresh cached detector/recognizer when the local model is replaced."""
    try:
        entry = Path(path).stat()
    except OSError:
        return None
    return entry.st_dev, entry.st_ino, entry.st_size, entry.st_mtime_ns, entry.st_ctime_ns


@lru_cache(maxsize=1)
def _detector(revision):
    import cv2

    return cv2.FaceDetectorYN.create(str(YUNET_MODEL_PATH), "", (320, 320), score_threshold=.62)


def _detect(bgr) -> list[Any]:
    import cv2

    h, w = bgr.shape[:2]
    scale = min(1., 640 / max(h, w))
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    small = cv2.resize(bgr, size, interpolation=cv2.INTER_AREA) if scale < 1 else bgr
    with _detector_lock:
        detector = _detector(component_revision(YUNET_MODEL_PATH))
        detector.setInputSize(size)
        _, faces = detector.detect(small)
        if faces is None:
            return []
        faces = faces.copy()
    # Restore both box and all five landmarks for alignCrop.
    faces[:, :14:2] *= w / size[0]
    faces[:, 1:14:2] *= h / size[1]
    return list(faces)


def inspect_portrait_bytes(blob: bytes, *, video_frame: bool = False) -> dict[str, Any]:
    info = dict(ok=False, face_count=0, max_face_score=0., max_face_ratio=0.,
                best_face=None, all_faces=[], best_bgr=None, n_frames=0,
                is_animated=False, reject_reason="invalid_image")
    try:
        import cv2
        import numpy as np
    except ImportError:
        return {**info, "reject_reason": "detector_unavailable"}

    try:
        with Image.open(io.BytesIO(blob)) as img:
            if img.width * img.height > 32_000_000:
                return info
            n = img.n_frames if img.format == "GIF" else 1
            info.update(n_frames=n, is_animated=n >= 6)
            best_rank = ()
            for index in sorted({0, n // 4, n // 2, 3 * n // 4}):
                img.seek(index)
                rgb = ImageOps.exif_transpose(img.convert("RGB"))
                bgr = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
                faces = _detect(bgr)
                largest = max(faces, key=lambda f: f[2] * f[3], default=None)
                ratio = float(largest[2] * largest[3]) / (rgb.width * rgb.height) if faces else 0.
                score = max((float(f[-1]) for f in faces), default=0.)
                rank = (1 <= len(faces) <= 2 and ratio >= .012, score, ratio)
                if rank > best_rank:
                    best_rank = rank
                    info.update(face_count=len(faces), best_face=largest, all_faces=faces,
                                max_face_score=score, max_face_ratio=ratio, best_bgr=bgr)
    except (cv2.error, AttributeError, ImportError):
        return {**info, "reject_reason": "detector_unavailable"}
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        return info

    count = info["face_count"]
    # The gallery screenshot heuristic sees a perfectly flat top/bottom bar as app chrome.
    # A decoded video frame often has exactly those bars (letterbox). Never use this
    # exception for a gallery photo, remote search result or uploaded reference.
    if not video_frame and is_ui_screenshot(info["best_bgr"]):
        reason = "ui_screenshot"
    elif is_flat_graphic(info["best_bgr"], count):
        reason = "flat_graphic"
    elif not count:
        reason = "no_face"
    elif count > 2:
        reason = "too_many_faces"
    elif info["max_face_ratio"] < .012:
        reason = "face_too_small"
    else:
        reason = ""
    return {**info, "ok": not reason, "reject_reason": reason}


def ensure_sface_model(assets_dir: Path, proxy_router: Any = None, allow_download: bool = True) -> Path | None:
    global _retry_after
    path = assets_dir / "models" / _MODEL

    def ready() -> bool:
        try:
            return path.is_file() and path.stat().st_size > 10 << 20
        except OSError:
            return False

    if ready():
        return path
    if not allow_download or proxy_router is None or "PYTEST_CURRENT_TEST" in os.environ:
        return None
    from server.ai.vision import public_fetch

    with _download_lock:
        if ready():
            return path
        if time.monotonic() < _retry_after:
            return None
        _retry_after = time.monotonic() + 3600
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        for root in _MODEL_ROOTS:
            try:
                status, _, blob = public_fetch(proxy_router, root + _MODEL, timeout=30, limit=64 << 20)
                if status == 200 and len(blob) > 10 << 20:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    tmp.write_bytes(blob)
                    tmp.replace(path)
                    return path
            except Exception:
                # Optional model. Offline installs still have YuNet.
                continue
            finally:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
    return None


@lru_cache(maxsize=1)
def _recognizer(path: Path, revision):
    import cv2

    return cv2.FaceRecognizerSF.create(str(path), "")


def extract_face_features(bgr, faces, assets_dir, proxy_router=None, allow_download=False) -> list[Any]:
    path = ensure_sface_model(assets_dir, proxy_router, allow_download)
    if path is None:
        return []
    try:
        import cv2
        with _recognizer_lock:
            sf = _recognizer(path, component_revision(path))
            return [sf.feature(sf.alignCrop(bgr, f)).copy() for f in faces]
    except (ImportError, AttributeError, OSError):
        return []
    except cv2.error:
        return []


def verify_actor_identity(ref_features: list[Any], bgr, faces, assets_dir, *,
                          min_cos: float = .28, two_face_min_cos: float = .32) -> tuple[bool, float]:
    if not ref_features:
        return True, -1.
    candidates = extract_face_features(bgr, faces, assets_dir)
    return verify_vectors(ref_features, candidates, assets_dir,
                          min_cos=two_face_min_cos if len(faces) == 2 else min_cos)


def verify_vectors(ref_features, candidates, assets_dir, *, min_cos):
    """Compare observations with the current reference only, never store identity decisions."""
    if not ref_features or not candidates:
        return True, -1.
    import cv2

    with _recognizer_lock:
        path = assets_dir / "models" / _MODEL
        sf = _recognizer(path, component_revision(path))
        # Some OpenCV builds normalize match inputs in place.
        sim = max(float(sf.match(ref.copy(), cand.copy(), cv2.FaceRecognizerSF_FR_COSINE))
                  for ref in ref_features for cand in candidates)
    return sim >= min_cos, sim
