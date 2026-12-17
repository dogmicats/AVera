"""Illustrate an existing edition with its own local frames. Never fetch an image or start a rewrite."""
from __future__ import annotations

import base64
import hashlib
import html
import io
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from server.media import scene_art
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount

_MAX_EMBEDDED = 8 * 1024 * 1024
_MAX_SOURCE = 20 * 1024 * 1024


class NoIllustration(ValueError):
    """An explicitly requested illustrated export has no usable image."""


def frame_slots(page: dict, start: int, end: int) -> tuple[int, int, int]:
    """Keep the reader and the offline copy on the same three frames."""
    times = page.get("frame_times")
    if isinstance(times, list) and len(times) >= 3:
        try:
            return int(times[0]), int(times[1]), int(times[2])
        except (ValueError, TypeError, OverflowError):
            pass
    span = max(0, end - start)
    return start + span // 6, start + span // 2, start + span * 5 // 6


def _jpeg_file_to_data_uri(path: Path, max_w: int = 720, quality: int = 76, *, limit: int = _MAX_EMBEDDED) -> str:
    """Re-encode even JPEGs. Never copy an undecodable file, GPS or other metadata verbatim."""
    try:
        if not path.is_file() or not 0 < path.stat().st_size <= _MAX_SOURCE:
            return ""
        with Image.open(path, formats=("JPEG", "PNG", "WEBP", "GIF", "BMP")) as original:
            if min(original.size) < 64 or original.width * original.height > 20_000_000:
                return ""
            original.draft("RGB", (max_w, max_w))
            im = ImageOps.exif_transpose(original).convert("RGB")
            im.thumbnail((max_w, 1080), Image.Resampling.LANCZOS)
            for _ in range(3):
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=quality, optimize=True)
                n = buf.tell()
                if 23 + 4 * ((n + 2) // 3) <= limit:
                    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                # Preserve space for every other chapter before considering any second image.
                ratio = min(.9, (.66 * limit / n) ** .5)
                if max(im.size) * ratio < 200:
                    break
                im.thumbnail((int(im.width * ratio), int(im.height * ratio)), Image.Resampling.LANCZOS)
        return ""
    except (OSError, ValueError, TypeError, SyntaxError, Image.DecompressionBombError):
        return ""


def _resolve_story_frame_paths(folder: Path, idx: int, times: tuple[int, int, int]):
    # Use the exact edition timestamps, never URLs from the book or another draft's glob.
    for slot, ms in enumerate(times):
        if 0 < ms < 2**63:
            yield folder / f"c{idx}_s{slot}_{ms}.jpg"


def _album_path(ctx, ref: str, roots: list[str]) -> Path | None:
    """Use the existing image proxy's local cache without invoking its network fallback."""
    if ref.lower().startswith(("https://", "http://")):
        key = hashlib.sha256(ref.encode("utf-8")).hexdigest()[:24]
        base = ctx.settings.assets_dir / "img_proxy_cache"
        for ext in (".jpg", ".webp", ".png", ".gif"):
            candidate = base / f"p_{key}{ext}"
            if candidate.is_file() and not candidate.is_symlink():
                return candidate
        return None
    if not ref or ".." in Path(ref).parts or is_path_on_cloud_mount(ctx.path_mapper.to_local(ref), roots):
        return None
    return scene_art.local_still(ctx, ref, roots)


@dataclass
class Illustrations:
    chapters: dict[int, list[str]] = field(default_factory=dict)
    album: list[str] = field(default_factory=list)


def collect(ctx, item_id: int, pages: list[dict], allowed_keys: set[str] | None = None) -> Illustrations:
    """One picture per chapter first, then a second if cached. Bound both time and total file size."""
    pictures = Illustrations()
    with ctx.db.catalog_db() as db:
        item = db.execute(
            "SELECT extrafanart_json,fanart_path,poster_path FROM catalog_items WHERE id=?", (item_id,)
        ).fetchone()
        sources = db.execute("SELECT library_key FROM catalog_sources WHERE item_id=? LIMIT 2", (item_id,)).fetchall()
    if not item:
        return pictures
    try:
        cloud_keys, roots = get_cloud_mount_scope(ctx.db)
    except (ValueError, TypeError, AttributeError):
        return pictures
    can_snap = (len(sources) == 1 and sources[0][0] not in cloud_keys
                and (allowed_keys is None or sources[0][0] in allowed_keys))
    base = ctx.media_exp.frames_dir / "chapters" / str(item_id)
    used: set[str] = set()
    visited: set[Path] = set()
    budget = _MAX_EMBEDDED
    start_time = time.monotonic()

    def take(path: Path | None) -> str:
        nonlocal budget
        if not path or path in visited or budget < 512 or path.is_symlink():
            return ""
        visited.add(path)
        remaining = max(1, len(pages) - len(pictures.chapters))
        uri = _jpeg_file_to_data_uri(path, limit=budget // remaining)
        if not uri or len(uri) > budget:
            return ""
        digest = hashlib.sha256(uri.encode("ascii")).hexdigest()
        if digest in used:
            return ""
        used.add(digest)
        budget -= len(uri)
        return uri

    missing: list[tuple[int, int]] = []
    pending: dict[int, list[Path]] = {}
    for pos, page in enumerate(pages, 1):
        try:
            idx = int(page.get("idx") or page.get("page") or pos)
            start = int(page.get("start_ms") or page.get("quote_ms") or 0)
            end = int(page.get("end_ms") or (start + 60000))
            times = frame_slots(page, start, end)
        except (TypeError, ValueError, OverflowError):
            continue
        if idx <= 0 or idx >= 2**31:
            continue
        paths = list(_resolve_story_frame_paths(base, idx, times))
        for k, path in enumerate(paths):
            if uri := take(path):
                pictures.chapters[pos] = [uri]
                pending[pos] = paths[k + 1:]
                break
        else:
            known = (isinstance(page.get("frame_times"), list) and len(page["frame_times"]) >= 3) or (page.get("end_ms") and (
                "start_ms" in page or "quote_ms" in page
            ))
            if can_snap and known and 0 < times[1] < 2**31 and end > start:
                missing.append((pos, times[1]))

    # Reuse the bounded local scene cache. No multi-edition guess, cloud reads or proxy requests.
    # Spend a cold export's budget across the book, including the last chapter.
    if len(missing) > 12:
        missing = [missing[round(i * (len(missing) - 1) / 11)] for i in range(12)]
    for pos, ms in missing:
        if time.monotonic() - start_time > 7 or budget < 512:
            break
        if uri := take(scene_art.snap_local_frame(ctx, item_id, ms)):
            pictures.chapters[pos] = [uri]
    for pos, paths in pending.items():
        for path in paths:
            if uri := take(path):
                pictures.chapters[pos].append(uri)
                break

    # Stills without a reliable timestamp belong to the film, not to an arbitrary scene.
    if len(pictures.chapters) < len(pages):
        album = [item["poster_path"], item["fanart_path"], *scene_art.still_refs(item["extrafanart_json"])[:16]]
        for raw in album:
            if not raw:
                continue
            try:
                if uri := take(_album_path(ctx, str(raw), roots)):
                    pictures.album.append(uri)
            except (OSError, ValueError, RuntimeError):
                continue
            if len(pictures.album) == (1 if pictures.chapters else 3):
                break
    return pictures


_PRINT_STYLES = """
:root{color-scheme:light dark}
*{box-sizing:border-box}
html{font:normal 17px/1.95 system-ui,sans-serif;overflow-wrap:anywhere;background:Canvas;color:CanvasText}
body{margin:auto;max-width:44rem;padding:clamp(1rem,4vw,2.5rem) clamp(1rem,3vw,1.65rem) 12vh}
h1,h2{line-height:1.45;text-wrap:balance;margin:.3em 0 .75em}
h1{font-size:clamp(1.62rem,5vw,2.3rem)} h2{font-size:1.35rem}
h1,h2,p,blockquote{font-family:"Songti SC","Noto Serif CJK SC","SimSun",serif}
p{white-space:pre-wrap;margin:1.25rem 0}
.small,small,summary,figcaption{font-size:.84rem;letter-spacing:.035em;opacity:.78}
summary{cursor:pointer}a{color:inherit;text-underline-offset:.3em}
blockquote{border-inline-start:.17rem solid currentColor;padding:0 1rem;margin:1em 0}
section,nav{margin-top:2.3rem;padding-top:1.5rem;border-top:1px solid GrayText}
section:target{scroll-margin:1rem}
figure{margin:1.3em 0}figcaption{margin-bottom:.5em}
img{display:block;height:auto;width:100%;max-height:75vh;object-fit:contain;border-radius:.5rem}
.album{display:flex;align-items:center;gap:.65em}
.album img{min-width:0;max-height:46vh;flex:1}
@media print{nav,.back{display:none}section{break-before:page}img,h2{break-inside:avoid;break-after:avoid}}
"""


def render(number: str, title: str, epigraph: str, pages: list[dict], labels: list[str],
           art: Illustrations, *, required: bool) -> str:
    """A self-contained document, with no script, network dependencies or saved reader URLs."""
    if required and not (art.chapters or art.album):
        raise NoIllustration("还没有可用的插图。可在阅读页等插图显示后重试，或选择纯文字。")
    esc = html.escape
    marker = '<meta name="avera-images" content="embedded">' if art.chapters or art.album else ""
    header = (
        f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">{marker}'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        'img-src data:; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
        f'<title>{esc(title)}</title><style>{_PRINT_STYLES}</style></head><body>'
        f'<header id="top"><div class="small">{esc(number)} · 共 {len(pages)} 章</div><h1>{esc(title)}</h1>'
    )
    if epigraph:
        header += f"<p>{esc(epigraph)}</p>"
    if art.album:
        photos = "".join(f'<img src="{u}" alt="影片配图">' for u in art.album)
        header += f'<figure><figcaption>影片配图</figcaption><div class="album">{photos}</div></figure>'
    elif not art.chapters:
        header += "<small>暂无可用插图，此文件仅包含文字。</small>"
    links = []
    blocks = []
    for i, p in enumerate(pages, 1):
        text = esc(str(p.get("title") or f"第 {i} 幕"))
        links.append(f'<li><a href="#ch-{i}">{text}</a></li>')
        voice = esc(labels[i - 1])
        narrator = f" · {voice}" if voice else ""
        block = f'<section id="ch-{i}"><small>第 {i} 章{narrator}</small><h2>{text}</h2>'
        imgs = [f'<figure><img loading="lazy" src="{uri}" alt="第 {i} 章画面"></figure>'
                for uri in art.chapters.get(i, [])]
        quote = p.get("quote") or p.get("quote_text")
        quote_html = f'<blockquote>「{esc(str(quote))}」</blockquote>' if not p.get("inline_dialogue") and quote else ""
        raw_nar = str(p.get("narration") or "").replace("\r\n", "\n").strip()
        paras = [seg.strip() for seg in re.split(r"\n[ \t　]*\n+", raw_nar) if seg.strip()]
        if len(paras) >= 4 and len(imgs) >= 2:
            # Interleave illustrations with story beats: first frame after the
            # opening paragraph, second frame near the turning/climax beat (~60%).
            mid = max(3, min(len(paras) - 1, (len(paras) * 3) // 5))
            block += quote_html
            for idx_p, seg in enumerate(paras):
                block += f"<p>{esc(seg)}</p>"
                if idx_p == 0:
                    block += imgs[0]
                elif idx_p == mid - 1:
                    block += imgs[1]
        elif len(paras) >= 3 and len(imgs) == 1:
            block += quote_html
            for idx_p, seg in enumerate(paras):
                block += f"<p>{esc(seg)}</p>"
                if idx_p == 0:
                    block += imgs[0]
        else:
            if imgs:
                block += imgs[0]
            block += quote_html
            if paras:
                block += "".join(f"<p>{esc(seg)}</p>" for seg in paras)
            else:
                block += "<p></p>"
            if len(imgs) > 1:
                block += imgs[1]
        blocks.append(block + '<a href="#top" class="back small">回到书首</a></section>')
    toc = '<nav><details><summary>目录</summary><ol>' + "".join(links) + '</ol></details></nav>'
    return header + '</header>' + toc + '<main>' + "".join(blocks) + '</main></body></html>'
