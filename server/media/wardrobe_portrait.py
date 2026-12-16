"""Actor-specific wardrobe framing. An ambiguous reference is never evidence for the largest face."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from server.media import portrait_verify
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount

VERSION = "wardrobe4"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf8")).hexdigest()[:24]


def source_id(src: str) -> str:
    return _digest(src.strip())


def _stamp(p: Path | None) -> str:
    if p:
        try:
            st = p.stat()
            return f"{st.st_mtime_ns}-{st.st_size}"
        except OSError:
            pass
    return "-"


@dataclass(frozen=True)
class Reference:
    actor_id: int
    path: Path | None
    version: str


def reference(assets: Path, actor_id: int, raw: str, updated: str) -> Reference:
    """Only use the selected avatar. No search images, network requests, or training on the still."""
    candidates: list[Path] = []
    if raw.startswith(("http://", "https://")):
        candidates = [assets / "img_proxy_cache" / f"p_{_digest(raw)}.{ext}"
                      for ext in ("jpg", "webp", "png", "gif")]
    elif raw.startswith("/api/user/photo/"):
        name = raw.split("?", 1)[0].removeprefix("/api/user/photo/")
        if name and Path(name).name == name:
            candidates = [assets / "photos" / name]
    elif raw and Path(raw).is_relative_to(assets) and ".." not in Path(raw).parts:
        candidates = [Path(raw)]
    path = None
    for p in candidates:
        try:
            if p.resolve().is_relative_to(assets.resolve()) and p.is_file() and not p.is_symlink():
                path = p
                break
        except (OSError, ValueError, RuntimeError):
            continue
    model = portrait_verify.ensure_sface_model(assets, allow_download=False) if path else None
    version = _digest(f"{actor_id}|{updated}|{raw}|{_stamp(path)}|{_stamp(model)}")
    return Reference(actor_id, path if model else None, version)


def managed(raw: str, assets: Path) -> bool:
    return bool(raw and Path(raw).is_relative_to(assets) and ".." not in Path(raw).parts
                and Path(raw).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"})


def resolve_source(db, assets: Path, actor_id: int, item_id: int, key: str) -> tuple[list[str], Reference]:
    """A request can select only a still actually attached to this actor's film."""
    with db.catalog_db() as conn:
        row = conn.execute(
            "SELECT a.avatar_path,a.updated_at,i.poster_path,i.fanart_path,i.extrafanart_json "
            "FROM actors a JOIN catalog_items i ON i.id=? WHERE a.id=? AND "
            "(EXISTS (SELECT 1 FROM item_actors ia WHERE ia.actor_id=a.id AND ia.item_id=i.id) "
            "OR EXISTS (SELECT 1 FROM json_each(i.actors_json) WHERE value=a.canonical_name))",
            (item_id, actor_id),
        ).fetchone()
    keys = key.split(".")
    if row and 1 <= len(keys) <= 3 and len(keys) == len(set(keys)):
        extra = json.loads(row["extrafanart_json"] or "[]")
        allowed = {source_id(s): s for s in [row["poster_path"], row["fanart_path"], *extra[:6]]
                   if isinstance(s, str) and s.strip()}
        if not all(k in allowed for k in keys):
            raise PermissionError("请重新打开当前造型")
        sources = [allowed[k] for k in keys]
        _, roots = get_cloud_mount_scope(db)
        for raw in sources:
            if len(keys) > 1 and not (managed(raw, assets) and Path(raw).resolve().is_relative_to(assets.resolve())):
                raise PermissionError("比较候选仅限已保存的剧照")
            if not raw.lower().startswith(("http://", "https://")):
                if is_path_on_cloud_mount(raw, roots) or ".." in Path(raw).parts:
                    raise PermissionError("不读取网盘原图")
        ref = reference(assets, actor_id, str(row["avatar_path"] or ""), str(row["updated_at"] or ""))
        return sources, ref
    raise PermissionError("图像不属于当前演员和影片")


def read_features(ref: Reference, assets: Path):
    if not ref.path:
        return []
    try:
        with ref.path.open("rb") as f:
            data = f.read((8 << 20) + 1)
        if len(data) > 8 << 20:
            return []
        info = portrait_verify.inspect_portrait_bytes(data)
        if info["ok"] and info["face_count"] == 1:
            return portrait_verify.extract_face_features(
                info["best_bgr"], info["all_faces"], assets, allow_download=False
            )
    except (OSError, ValueError):
        pass
    return []


def _unique_match(ref, candidates) -> int | None:
    """Cosine threshold and a runner-up margin. Never mutate a cached feature during comparison."""
    import numpy as np

    target = np.asarray(ref, dtype=float).reshape(-1)
    matrix = np.array(candidates, dtype=float).reshape(len(candidates), -1)
    if target.shape[0] != matrix.shape[1]:
        return None
    norms = np.linalg.norm(target) * np.linalg.norm(matrix, axis=1)
    if not np.all(np.isfinite(norms)) or np.any(norms <= 0):
        return None
    scores = (matrix @ target) / norms
    best = int(scores.argmax())
    if scores[best] < .36 or (len(scores) > 1 and scores[best] - np.partition(scores, -2)[-2] < .06):
        return None
    return best


def target_box(image: Image.Image, refs, assets: Path) -> tuple[int, int, int, int] | None:
    if not refs:
        return None
    try:
        import numpy as np

        # Work on bounded pixels while preserving both landmarks and the full width of a group shot.
        sample = image.copy() if max(image.size) > 960 else image
        if sample is not image:
            sample.thumbnail((960, 960), Image.Resampling.BILINEAR)
        bgr = np.ascontiguousarray(np.asarray(sample)[:, :, ::-1])
        faces = portrait_verify._detect(bgr)
        if not faces or len(faces) > 6:
            return None
        features = portrait_verify.extract_face_features(bgr, faces, assets, allow_download=False)
        if len(features) != len(faces):
            return None
        index = _unique_match(refs[0], features)
        if index is None:
            return None
        w, h = sample.size
        x, y, fw, fh = map(float, faces[index][:4])
        if min(fw, fh) < 22 or not (0 <= x + fw / 2 < w and 0 <= y + fh / 2 < h):
            return None
        # Keep the established 2:3 wardrobe framing, then trim the side of a nearby co-star.
        top = max(0., y - .58 * fh)
        height = min(h, w * 1.5, max(.56 * h, 5.2 * fh))
        top = min(top, h - height)
        center = x + fw / 2
        left_limit, right_limit = 0., float(w)
        for j, peer in enumerate(faces):
            if j == index:
                continue
            px, py, pw, ph = map(float, peer[:4])
            if py >= top + height or py + ph <= top:
                continue
            if px + pw < x:
                left_limit = max(left_limit, px + pw)
            elif px > x + fw:
                right_limit = min(right_limit, px)
            elif pw * ph > fw * fh:
                # A close, overlapping larger face cannot be cropped out safely.
                return None
        width = min(height * 2 / 3, right_limit - left_limit)
        if width < fw * 1.15:
            return None
        left = min(max(left_limit, center - width / 2), right_limit - width)
        height = width * 1.5
        top = max(0., min(h - height, y - .58 * fh))
        if y + fh > top + height:
            return None
        sx, sy = image.width / w, image.height / h
        return round(left * sx), round(top * sy), round((left + width) * sx), round((top + height) * sy)
    except (ImportError, AttributeError, ValueError, TypeError, OSError, ArithmeticError):
        return None
    except Exception as exc:
        # The optional native detector raises cv2.error, which cannot be imported on minimal builds.
        if type(exc).__module__ == "cv2":
            return None
        raise


def matches_file(path: Path, refs, assets: Path) -> bool:
    try:
        with Image.open(path) as img:
            if img.width * img.height > 32_000_000 or img.format not in ("JPEG", "WEBP", "PNG"):
                return False
            return target_box(ImageOps.exif_transpose(img).convert("RGB"), refs, assets) is not None
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


def frame(image: Image.Image, refs, assets: Path) -> Image.Image:
    box = target_box(image, refs, assets)
    if box:
        return ImageOps.fit(image.crop(box), (420, 630), Image.Resampling.LANCZOS)
    # Do not let object-fit:cover in any client turn uncertainty back into a wrong close-up.
    matte = tuple(v // 3 for v in image.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)))
    return ImageOps.pad(image, (420, 630), method=Image.Resampling.LANCZOS, color=matte)
