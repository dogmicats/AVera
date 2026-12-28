"""Illustrate an existing edition with its own local frames. Never fetch an image or start a rewrite."""
from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from server.domains.local_samples import local_revision
from server.media import scene_art
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.live_portrait import resolve_local_item_video

_MAX_EMBEDDED = 8 * 1024 * 1024
_MAX_SOURCE = 20 * 1024 * 1024
FRAME_VERSION = 3


class NoIllustration(ValueError):
    """An explicitly requested illustrated export has no usable image."""


@dataclass(frozen=True)
class LocalEdition:
    sid: int
    path: Path
    duration: int
    revision: str


def local_edition(ctx, item_id: int, key: str, allowed: set[str] | None, uid: int) -> LocalEdition | None:
    """Match the player's saved file, then its first visible source. Never hunt for a different cut."""
    with ctx.db.catalog_db() as db:
        visible = [int(sid) for sid, lib in db.execute(
            "SELECT id,library_key FROM catalog_sources WHERE item_id=? ORDER BY is_online DESC,id", (item_id,)
        ) if allowed is None or lib in allowed]
    if not visible:
        return None
    choice = ctx.media_exp.get_stream_choice(key, user_id=uid)["file_key"] if key else ""
    selected = next((sid for sid in visible if choice in (str(sid), f"f{sid}")), visible[0])
    video = resolve_local_item_video(ctx.db, item_id, source_id=selected, exact=True, allowed_keys=allowed)
    if not video:
        return None
    sid, path, duration = video
    try:
        return LocalEdition(sid, path, duration, local_revision(sid, path))
    except OSError:
        return None


def chapter_range(page: dict) -> tuple[int, int]:
    def valid(value, default):
        try:
            ms = int(value)
            return ms if 0 <= ms <= 86_400_000 else default
        except (ValueError, TypeError, OverflowError):
            return default

    start = valid(page.get("start_ms"), valid(page.get("quote_ms"), 0))
    end = valid(page.get("end_ms"), 0)
    return start, end if end > start else 0


TIMING_WARNING = "无法核实读本与当前片源的时间对应，部分插图已暂停同步。切回原版本可再核对。"


def story_timing(ctx, key, pages, scope):
    """Return unverified page numbers and whether only an untimed edition preview is possible."""
    if not scope.edition or not pages:
        return set(), False
    from server.ai.chapter_scope import chapter_row

    with ctx.db.user_db() as db:
        row, ambiguous = chapter_row(ctx.db, db, key, scope.uid, source_id=scope.edition.sid, allowed=scope.allowed)
        if not ambiguous:
            return set(), False
        if not row and not db.execute("SELECT 1 FROM media_chapters WHERE canonical_key=?", (key,)).fetchone():
            # Standalone books predate chapter analysis. Keep their edition-local
            # preview, but never apply the manuscript's times to another cut.
            return set(), True
    try:
        chapters = json.loads(row["chapters_json"]) if row and row["status"] == "ok" else []
    except (TypeError, ValueError):
        chapters = []
    anchors = {}
    for chapter in chapters if isinstance(chapters, list) else ():
        if isinstance(chapter, dict) and isinstance(chapter.get("start_ms"), int):
            anchors.setdefault(chapter["start_ms"], []).append(chapter)
    missing = set()
    for pos, page in enumerate(pages, 1):
        start, end = chapter_range(page)
        quote = str(page.get("quote") or page.get("quote_text") or "").strip()
        for chapter in anchors.get(start, ()):
            spoken = str(chapter.get("quote_text") or "").strip()
            when = chapter.get("quote_ms")
            if (isinstance(when, int) and start <= when < end and len(quote) >= 4
                    and (spoken == quote or (spoken.startswith(quote) and spoken[len(quote)] in "，。！？、,.!? "))):
                break
        else:
            missing.add(pos)
    return missing, False


def frame_slots(page: dict, start: int, end: int) -> tuple[int, int, int]:
    """Keep the reader and the offline copy on the same three frames."""
    times = page.get("frame_times")
    if isinstance(times, list) and len(times) >= 3:
        try:
            slots = int(times[0]), int(times[1]), int(times[2])
            if start <= slots[0] <= slots[1] <= slots[2] < (end or 86_400_001):
                return slots
        except (ValueError, TypeError, OverflowError):
            return (start,) * 3
        return (start,) * 3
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


def local_art(ctx, ref: str, roots: list[str], allowed: set[str] | None) -> Path | None:
    """Reject cloud and inaccessible sidecars before asking the filesystem for an image."""
    if (not ref or ref.startswith(("//", "\\", "/api/")) or ".." in Path(ref).parts
            or is_path_on_cloud_mount(ref, roots)):
        return None
    mapped = ctx.path_mapper.to_local(ref)
    path = Path(mapped)
    if (not path.is_absolute() or ".." in path.parts or str(mapped).startswith(("//", "\\"))
            or is_path_on_cloud_mount(path, roots) or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}):
        return None
    try:
        folders: list[Path] = []
        if allowed is not None:
            folders = [ctx.settings.assets_dir]
            with ctx.db.catalog_db() as db:
                folders.extend(Path(ctx.path_mapper.to_local(raw)) for key, raw in db.execute(
                    "SELECT library_key,root_path FROM libraries WHERE root_path!=''"
                ) if key in allowed and not is_path_on_cloud_mount(raw, roots))
            if not any(path.is_relative_to(folder) for folder in folders):
                return None
        path = ctx.resolve_local_media_path(ref)
        if is_path_on_cloud_mount(path, roots):
            return None
        resolved = path.resolve()
        if is_path_on_cloud_mount(resolved, roots):
            return None
        if allowed is not None and not any(resolved.is_relative_to(folder) for folder in folders):
            return None
        if resolved.suffix.lower() != path.suffix.lower():
            return None
        return resolved if scene_art.inspect_file(resolved) else None
    except (OSError, RuntimeError, ValueError):
        return None


def _album_path(ctx, ref: str, roots: list[str], allowed: set[str] | None) -> Path | None:
    """Use the existing image proxy's local cache without invoking its network fallback."""
    if ref.lower().startswith(("https://", "http://")):
        key = hashlib.sha256(ref.encode("utf-8")).hexdigest()[:24]
        base = ctx.settings.assets_dir / "img_proxy_cache"
        for ext in (".jpg", ".webp", ".png", ".gif"):
            candidate = base / f"p_{key}{ext}"
            if candidate.is_file() and not candidate.is_symlink():
                return candidate
        return None
    return local_art(ctx, ref, roots, allowed)


@dataclass
class Illustrations:
    chapters: dict[int, list[str]] = field(default_factory=dict)
    album: list[str] = field(default_factory=list)
    warning: str = ""


def collect(ctx, item_id: int, pages: list[dict], allowed_keys: set[str] | None = None, *,
            edition: LocalEdition | None = None, untimed=False, skip=()) -> Illustrations:
    """One picture per chapter first, then a second if cached. Bound both time and total file size."""
    pictures = Illustrations(warning=TIMING_WARNING if untimed or skip else "")
    with ctx.db.catalog_db() as db:
        item = db.execute(
            "SELECT extrafanart_json,fanart_path,poster_path FROM catalog_items WHERE id=?", (item_id,)
        ).fetchone()
        sources = db.execute(
            "SELECT library_key,created_at,is_online FROM catalog_sources WHERE item_id=? LIMIT 2", (item_id,)
        ).fetchall()
    if not item or (allowed_keys is not None and not allowed_keys):
        return pictures
    try:
        _, roots = get_cloud_mount_scope(ctx.db)
    except (ValueError, TypeError, AttributeError):
        return pictures
    # Only the unrestricted, single-source offline export may inherit old, unbound art.
    legacy = len(sources) == 1 and allowed_keys is None and bool(sources[0]["is_online"])
    if edition and allowed_keys is not None:
        with ctx.db.catalog_db() as db:
            source = db.execute("SELECT library_key FROM catalog_sources WHERE item_id=? AND id=?",
                                (item_id, edition.sid)).fetchone()
        if not source or source[0] not in allowed_keys:
            return pictures
    if not edition and len(sources) == 1:
        edition = local_edition(ctx, item_id, "", allowed_keys, 0)
    legacy_since = 0
    if legacy:
        try:
            born = datetime.fromisoformat(sources[0]["created_at"])
            legacy_since = int(born.timestamp() * 1_000_000_000)
            if edition:
                st = edition.path.stat()
                legacy_since = max(legacy_since, st.st_mtime_ns, st.st_ctime_ns)
        except (ValueError, TypeError, OverflowError):
            legacy = False
        except OSError:
            return pictures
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
        if untimed or pos in skip:
            continue
        try:
            idx = int(page.get("idx") or page.get("page") or pos)
            start, end = chapter_range(page)
            times = frame_slots(page, start, end)
        except (TypeError, ValueError, OverflowError):
            continue
        if idx <= 0 or idx >= 2**31:
            continue
        paths = []
        if edition:
            paths.extend(p for ms in times if (not edition.duration or ms < edition.duration * 1000)
                         and (p := scene_art.cached_frame(ctx, item_id, ms, edition.revision)))
        if legacy:
            for path in _resolve_story_frame_paths(base, idx, times):
                try:
                    if not path.is_symlink() and path.stat().st_mtime_ns >= legacy_since:
                        paths.append(path)
                except OSError:
                    continue
        for k, path in enumerate(paths):
            if uri := take(path):
                pictures.chapters[pos] = [uri]
                pending[pos] = paths[k + 1:]
                break
        else:
            known = (isinstance(page.get("frame_times"), list) and len(page["frame_times"]) >= 3) or (page.get("end_ms") and (
                "start_ms" in page or "quote_ms" in page
            ))
            if edition and known and 0 < times[1] < 2**31 and (end > start or times[1] > start):
                missing.append((pos, times[1]))

    # Reuse the bounded local scene cache. No multi-edition guess, cloud reads or proxy requests.
    # Spend a cold export's budget across the book, including the last chapter.
    if len(missing) > 12:
        missing = [missing[round(i * (len(missing) - 1) / 11)] for i in range(12)]
    for pos, ms in missing:
        if time.monotonic() - start_time > 7 or budget < 512:
            break
        snap = (scene_art.snap_local_frame(ctx, item_id, ms) if legacy else
                scene_art.snap_local_frame(ctx, item_id, ms, edition=edition))
        if uri := take(snap):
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
                if uri := take(_album_path(ctx, str(raw), roots, allowed_keys)):
                    pictures.album.append(uri)
            except (OSError, ValueError, RuntimeError):
                continue
            if len(pictures.album) == (1 if pictures.chapters else 3):
                break
    if untimed and edition and not pictures.album:
        # A standalone manuscript has no chapter anchors. Use one film preview.
        if uri := take(scene_art.snap_local_frame(ctx, item_id, 0, edition=edition)):
            pictures.album.append(uri)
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
    if art.warning:
        header += f'<p class="small">{esc(art.warning)}</p>'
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
