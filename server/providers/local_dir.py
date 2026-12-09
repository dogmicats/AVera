"""LocalDir / SMB / NFO / .strm read-only provider.

Guardrails enforced:
  - Strictly read-only on user media directories (writes zero bytes).
  - .strm files NEVER trigger ffprobe or remote stream reads (zero cloud-drive ban risk).
  - Cold-drive unmount flips sources to is_online=0 without deleting catalog_items or user memory.
  - Multi-part CD1/CD2 and multi-version files merge cleanly under one canonical_key.
"""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from server.db.canonical import parse_media_identity
from server.db.connection import DatabaseManager, utc_now_iso
from server.providers.base import canonical_source_path, upsert_catalog_item, upsert_catalog_source
from server.providers.fs_probe import PathState, probe_path
from server.scraper.affix_learner import AffixLearner

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".ts", ".m2ts", ".flv", ".webm", ".m4v", ".strm"}
SUBTITLE_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sub"}
POSTER_CANDIDATES = ("poster.jpg", "poster.png", "poster.webp", "folder.jpg")
FANART_CANDIDATES = ("fanart.jpg", "fanart.png", "fanart.webp", "backdrop.jpg")


def parse_nfo_file(nfo_path: Path) -> dict[str, Any]:
    """Parse Kodi/Emby-compatible .nfo XML safely."""
    try:
        raw = nfo_path.read_text(encoding="utf-8", errors="ignore").strip()
        if not raw:
            return {}
        root = ET.fromstring(raw)
    except Exception:
        return {}

    def text_of(*tags: str) -> str:
        for tag in tags:
            el = root.find(tag)
            if el is not None and el.text and el.text.strip():
                return el.text.strip()
        return ""

    actors: list[str] = []
    for a in root.findall("actor"):
        name_el = a.find("name")
        if name_el is not None and name_el.text and name_el.text.strip():
            actors.append(name_el.text.strip())

    tags: list[str] = []
    for tag_name in ("tag", "genre"):
        for el in root.findall(tag_name):
            if el.text and el.text.strip():
                tags.append(el.text.strip())

    runtime_raw = text_of("runtime")
    runtime_sec = 0
    if runtime_raw:
        digits = "".join(ch for ch in runtime_raw if ch.isdigit())
        if digits:
            val = int(digits)
            runtime_sec = val * 60 if val < 1000 else val

    scores: dict[str, float] = {}
    rating_txt = text_of("rating", "criticrating")
    if rating_txt:
        try:
            scores["nfo"] = round(float(rating_txt), 2)
        except ValueError:
            pass

    set_name = ""
    set_el = root.find("set")
    if set_el is not None:
        name_el = set_el.find("name")
        set_name = (name_el.text if name_el is not None and name_el.text else set_el.text or "").strip()

    return {
        "number": text_of("num", "id", "uniqueid"),
        "title": text_of("title"),
        "original_title": text_of("originaltitle"),
        "plot": text_of("plot", "outline"),
        "actors": list(dict.fromkeys(actors)),
        "tags": list(dict.fromkeys(tags)),
        "studio": text_of("studio", "maker"),
        "series": text_of("series") or set_name,
        "publisher": text_of("label", "publisher"),
        "director": text_of("director"),
        "release_date": text_of("premiered", "releasedate", "release"),
        "runtime_sec": runtime_sec,
        "scores": scores,
    }


@dataclass
class _DirSnapshot:
    files_lower: dict[str, Path] = field(default_factory=dict)
    subtitle_stems: list[str] = field(default_factory=list)
    extrafanart: list[str] = field(default_factory=list)


def _scan_dir_once(parent: Path, cache: dict[Path, _DirSnapshot]) -> _DirSnapshot:
    snap = cache.get(parent)
    if snap is not None:
        return snap
    snap = _DirSnapshot()
    has_extrafanart = False
    try:
        with os.scandir(parent) as it:
            for entry in it:
                name_low = entry.name.lower()
                try:
                    if entry.is_file(follow_symlinks=False):
                        p = Path(entry.path)
                        snap.files_lower[name_low] = p
                        if p.suffix.lower() in SUBTITLE_EXTS:
                            snap.subtitle_stems.append(p.stem.lower())
                    elif name_low == "extrafanart" and entry.is_dir(follow_symlinks=False):
                        has_extrafanart = True
                except OSError:
                    continue
    except OSError:
        pass
    if has_extrafanart:
        ex_dir = parent / "extrafanart"
        try:
            with os.scandir(ex_dir) as it:
                imgs = [
                    entry.path
                    for entry in it
                    if entry.is_file(follow_symlinks=False)
                    and Path(entry.name).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
                ]
            snap.extrafanart = sorted(imgs)
        except OSError:
            pass
    cache[parent] = snap
    return snap


def _find_companion_nfo(video_path: Path, snap: _DirSnapshot | None = None) -> Path | None:
    if snap is not None:
        same_key = f"{video_path.stem.lower()}.nfo"
        if same_key in snap.files_lower:
            return snap.files_lower[same_key]
        if "movie.nfo" in snap.files_lower:
            return snap.files_lower["movie.nfo"]
        return None
    same_stem = video_path.with_suffix(".nfo")
    if same_stem.is_file():
        return same_stem
    movie_nfo = video_path.parent / "movie.nfo"
    if movie_nfo.is_file():
        return movie_nfo
    return None


def _find_companion_art(video_path: Path, snap: _DirSnapshot | None = None) -> tuple[str, str, list[str]]:
    stem_low = video_path.stem.lower()
    if snap is not None:
        poster = ""
        fanart = ""
        for cand in (f"{stem_low}-poster.jpg", f"{stem_low}-poster.png", f"{stem_low}-poster.webp", *POSTER_CANDIDATES):
            hit = snap.files_lower.get(cand)
            if hit is not None:
                poster = str(hit)
                break
        for cand in (f"{stem_low}-fanart.jpg", f"{stem_low}-fanart.png", f"{stem_low}-fanart.webp", *FANART_CANDIDATES):
            hit = snap.files_lower.get(cand)
            if hit is not None:
                fanart = str(hit)
                break
        return poster, fanart, list(snap.extrafanart)

    parent = video_path.parent
    stem = video_path.stem
    poster = ""
    fanart = ""
    for cand in (f"{stem}-poster.jpg", f"{stem}-poster.png", f"{stem}-poster.webp", *POSTER_CANDIDATES):
        p = parent / cand
        if p.is_file():
            poster = str(p)
            break
    for cand in (f"{stem}-fanart.jpg", f"{stem}-fanart.png", f"{stem}-fanart.webp", *FANART_CANDIDATES):
        p = parent / cand
        if p.is_file():
            fanart = str(p)
            break
    stills: list[str] = []
    extrafanart_dir = parent / "extrafanart"
    if extrafanart_dir.is_dir():
        for img in sorted(extrafanart_dir.iterdir()):
            if img.is_file() and img.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                stills.append(str(img))
    return poster, fanart, stills


def _has_companion_subtitle(video_path: Path, snap: _DirSnapshot | None = None) -> bool:
    stem_lower = video_path.stem.lower()
    if snap is not None:
        return any(s.startswith(stem_lower) for s in snap.subtitle_stems)
    try:
        for child in video_path.parent.iterdir():
            if child.is_file() and child.suffix.lower() in SUBTITLE_EXTS:
                if child.stem.lower().startswith(stem_lower):
                    return True
    except OSError:
        pass
    return False


class LocalDirProvider:
    """Scans local directories, SMB mounts, and .strm virtual libraries read-only."""

    def __init__(self, db: DatabaseManager, sandbox_limit: int = 0) -> None:
        self.db = db
        self.sandbox_limit = max(0, int(sandbox_limit or 0))
        self.affix = AffixLearner(db)

    def scan_library(
        self,
        library_key: str,
        root_path: str | Path,
        *,
        provider_name: str = "local",
        limit: int | None = None,
        subpath: str = "",
        prev_dir_mtimes: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        root = Path(root_path)
        effective_limit = limit if limit is not None else self.sandbox_limit
        now = utc_now_iso()

        # FUSE / SMB mount-safe probe (DESIGN_ENGINEERING_GOVERNANCE.md §5.1):
        # Transient ENOTCONN/EIO MUST abort safely without altering existing online state!
        root_probe = probe_path(root)
        if root_probe.state == PathState.MOUNT_UNAVAILABLE:
            return {
                "ok": False,
                "library_key": library_key,
                "root_online": False,
                "mount_status": "unavailable",
                "scanned": 0,
                "items_upserted": 0,
                "marked_offline": 0,
                "strm_count": 0,
                "new_canonical_keys": [],
                "non_standard_keys": [],
                "new_entries": [],
                "note": f"挂载通道暂不可用，已保护原库存状态不动：{root_probe.detail}",
            }

        # Cold-drive ghost retention: only confirmed ENOENT marks library sources offline (zero deletions!)
        if root_probe.state != PathState.PRESENT_DIR:
            with self.db.catalog_db() as conn:
                cur = conn.execute(
                    "UPDATE catalog_sources SET is_online = 0, updated_at = ? WHERE library_key = ?",
                    (now, library_key),
                )
                offline_count = cur.rowcount
            return {
                "ok": True,
                "library_key": library_key,
                "root_online": False,
                "mount_status": "missing_enoent",
                "scanned": 0,
                "items_upserted": 0,
                "marked_offline": offline_count,
                "strm_count": 0,
                "new_canonical_keys": [],
                "non_standard_keys": [],
                "new_entries": [],
                "note": "Root directory offline (ENOENT); preserved all metadata and user memory as ghost entries.",
            }

        # Optional targeted subpath (e.g. POST /api/v1/libraries/{key}/notify)
        scan_root = root
        is_targeted = False
        if (subpath or "").strip():
            raw_sub = subpath.strip().replace("\\", "/")
            cand = Path(raw_sub) if Path(raw_sub).is_absolute() else (root / raw_sub.lstrip("/"))
            try:
                root_res = root.resolve()
                cand_res = cand.resolve()
            except OSError as exc:
                raise ValueError(f"无效的 subpath：{exc}") from exc
            if cand_res != root_res and root_res not in cand_res.parents:
                raise PermissionError("subpath 越出媒体库根目录范围")
            scan_root = cand_res
            is_targeted = True

        # Collect candidate video files (with optional directory mtime diff acceleration)
        dir_mtimes: dict[str, int] = {}
        skipped_unchanged_dirs = 0
        video_files: list[Path] = []
        if is_targeted and scan_root.is_file():
            if scan_root.suffix.lower() in VIDEO_EXTS:
                video_files = [scan_root]
        elif scan_root.is_dir():
            for cur_dir, subdirs, files in os.walk(scan_root):
                subdirs[:] = sorted(d for d in subdirs if d != ".avera_recycle")
                dp = Path(cur_dir)
                norm_dir = canonical_source_path(dp)
                try:
                    cur_mtime = int(dp.stat().st_mtime_ns)
                except OSError:
                    cur_mtime = 0
                dir_mtimes[norm_dir] = cur_mtime
                if prev_dir_mtimes is not None and not is_targeted:
                    prev_mt = prev_dir_mtimes.get(norm_dir)
                    if prev_mt is not None and prev_mt == cur_mtime:
                        skipped_unchanged_dirs += 1
                        continue
                for fname in sorted(files):
                    fp = dp / fname
                    if fp.suffix.lower() in VIDEO_EXTS:
                        video_files.append(fp)

        seen_paths: set[str] = set()
        scanned = 0
        strm_count = 0
        affix_rule_hits = 0
        items_seen: set[int] = set()
        new_canonical_keys: list[str] = []
        non_standard_keys: list[str] = []
        new_entries: list[dict[str, Any]] = []
        seen_new_cks: set[str] = set()
        # Per-parent-directory os.scandir cache eliminates O(N^2) cloud-mount directory enumeration
        dir_cache: dict[Path, _DirSnapshot] = {}

        with self.db.catalog_db() as conn:
            for file_path in video_files:
                if ".avera_recycle" in file_path.parts:
                    continue
                if not file_path.is_file():
                    continue
                ext = file_path.suffix.lower()
                if ext not in VIDEO_EXTS:
                    continue
                if effective_limit > 0 and scanned >= effective_limit:
                    break

                is_strm = ext == ".strm"
                if is_strm:
                    strm_count += 1
                    try:
                        stream_ref = file_path.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[0]
                    except Exception:
                        stream_ref = ""
                    # Strict zero-risk policy: NEVER ffprobe or fetch remote bytes for .strm
                    file_size = 0
                    media_info: dict[str, Any] = {"strm_zero_probe": True}
                else:
                    stream_ref = ""
                    try:
                        file_size = file_path.stat().st_size
                    except OSError:
                        file_size = 0
                    media_info = {"container": ext.lstrip(".")}

                parent_snap = _scan_dir_once(file_path.parent, dir_cache)
                nfo_path = _find_companion_nfo(file_path, parent_snap)
                nfo = parse_nfo_file(nfo_path) if nfo_path else {}
                has_nfo = bool(nfo)
                identity, affix_hits = self.affix.parse_with_learned_rules(
                    file_path,
                    explicit_number=nfo.get("number", ""),
                    conn=conn,
                )
                if affix_hits:
                    affix_rule_hits += len(affix_hits)
                    media_info["affix_hits"] = affix_hits
                poster, fanart, stills = _find_companion_art(file_path, parent_snap)
                has_sub = _has_companion_subtitle(file_path, parent_snap)
                vtags = list(identity.version_tags)
                if has_sub and "中字" not in vtags:
                    vtags.append("中字")

                norm_path = canonical_source_path(file_path)
                source_provider = "strm" if is_strm else ("local" if provider_name in ("local", "strm") else provider_name)

                existing_row = conn.execute(
                    "SELECT id, title FROM catalog_items WHERE canonical_key = ?",
                    (identity.canonical_key,),
                ).fetchone()
                existing_source = conn.execute(
                    "SELECT id FROM catalog_sources WHERE provider = ? AND external_id = ?",
                    (source_provider, norm_path),
                ).fetchone()
                is_new_item = existing_row is None
                is_new_source = existing_source is None

                # Distinguish NFO instant absorb (complete) vs bare video (pending_scrape) vs dirty filename (triage)
                if identity.is_non_standard:
                    t0_status = "triage"
                elif has_nfo:
                    t0_status = "complete"
                else:
                    t0_status = "pending_scrape"

                # Never overwrite an already-scraped title with a raw filename stem when no NFO exists
                resolved_title = nfo.get("title") or (
                    "" if (existing_row and str(existing_row["title"] or "").strip()) else file_path.stem
                )
                item_id = upsert_catalog_item(
                    conn,
                    canonical_key=identity.canonical_key,
                    number=identity.number,
                    title=resolved_title,
                    original_title=nfo.get("original_title", ""),
                    plot=nfo.get("plot", ""),
                    actors=nfo.get("actors") or [],
                    tags=nfo.get("tags") or [],
                    studio=nfo.get("studio", ""),
                    series=nfo.get("series", ""),
                    publisher=nfo.get("publisher", ""),
                    director=nfo.get("director", ""),
                    release_date=nfo.get("release_date", ""),
                    runtime_sec=int(nfo.get("runtime_sec") or 0),
                    poster_path=poster,
                    fanart_path=fanart,
                    extrafanart=stills,
                    scores=nfo.get("scores") or {},
                    is_non_standard=identity.is_non_standard,
                    tier0_status=t0_status,
                )

                seen_paths.add(norm_path)
                upsert_catalog_source(
                    conn,
                    item_id=item_id,
                    provider=source_provider,
                    external_id=norm_path,
                    library_key=library_key,
                    file_path=norm_path,
                    stream_ref=stream_ref,
                    is_online=True,
                    is_strm=is_strm,
                    disc_part=identity.disc_part,
                    file_size=file_size,
                    duration_sec=int(nfo.get("runtime_sec") or 0),
                    version_tags=vtags,
                    media_info=media_info,
                    has_external_sub=has_sub,
                )
                if is_new_item or is_new_source:
                    ck = identity.canonical_key
                    if ck not in seen_new_cks:
                        seen_new_cks.add(ck)
                        new_canonical_keys.append(ck)
                        if identity.is_non_standard:
                            non_standard_keys.append(ck)
                        src_cnt = int(
                            conn.execute("SELECT COUNT(*) FROM catalog_sources WHERE item_id = ?", (item_id,)).fetchone()[0]
                        )
                        new_entries.append({
                            "canonical_key": ck,
                            "item_id": item_id,
                            "library_key": library_key,
                            "file_path": norm_path,
                            "has_nfo": has_nfo,
                            "is_non_standard": bool(identity.is_non_standard),
                            "is_strm": is_strm,
                            "source_count": src_cnt,
                        })
                items_seen.add(item_id)
                scanned += 1

            # Mark previously known files offline ONLY on full non-targeted, non-mtime-skipped scans
            marked_offline = 0
            mount_protected = 0
            if effective_limit == 0 and not is_targeted and prev_dir_mtimes is None:
                existing_rows = conn.execute(
                    "SELECT id, file_path FROM catalog_sources WHERE library_key = ? AND is_online = 1",
                    (library_key,),
                ).fetchall()
                for r in existing_rows:
                    if canonical_source_path(r["file_path"]) not in seen_paths:
                        fp = probe_path(r["file_path"])
                        if fp.state == PathState.MISSING:
                            conn.execute(
                                "UPDATE catalog_sources SET is_online = 0, updated_at = ? WHERE id = ?",
                                (now, r["id"]),
                            )
                            marked_offline += 1
                        elif fp.state == PathState.MOUNT_UNAVAILABLE:
                            mount_protected += 1

            conn.execute(
                "UPDATE libraries SET last_scan_at = ?, updated_at = ? WHERE library_key = ?",
                (now, now, library_key),
            )

        return {
            "ok": True,
            "library_key": library_key,
            "root_online": True,
            "mount_status": "healthy",
            "scanned": scanned,
            "items_upserted": len(items_seen),
            "marked_offline": marked_offline,
            "mount_protected": mount_protected,
            "strm_count": strm_count,
            "affix_rule_hits": affix_rule_hits,
            "new_canonical_keys": new_canonical_keys,
            "non_standard_keys": non_standard_keys,
            "new_entries": new_entries,
            "dir_mtimes": dir_mtimes,
            "skipped_unchanged_dirs": skipped_unchanged_dirs,
        }
