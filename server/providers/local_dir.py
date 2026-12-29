"""LocalDir / SMB / NFO / .strm read-only provider.

Guardrails enforced:
  - Strictly read-only on user media directories (writes zero bytes).
  - .strm files NEVER trigger ffprobe or remote stream reads (zero cloud-drive ban risk).
  - Cold-drive unmount flips sources to is_online=0 without deleting catalog_items or user memory.
  - Multi-part CD1/CD2 and multi-version files merge cleanly under one canonical_key.
"""

from __future__ import annotations

import json
import os
import re
import time
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from server.db.canonical import is_domain_companion, is_junk_ad_video, parse_media_identity
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.creator_enrichment import resolve_cn_studio_by_code
from server.domains.local_metadata import match_creator_folder, parse_local_metadata, register_local_creators, rekey_local_item
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.metadata_common import fingerprint_key
from server.domains.creator_profiles import Directory
from server.domains.creators import (
    clean_selfie_filename,
    CreatorMatchIndex,
    match_creators_for_path,
    match_cn_seeds,
    parse_sidecar_social_meta,
)
from server.media.classifier import (
    build_non_standard_canonical_key,
    classify_media_item,
    extract_cn_code,
    infer_dir_default_content_type,
    normalize_content_type,
    parse_episode_details,
    parse_episode_info,
    parse_short_episode,
    short_drama_folder,
)
from server.media.fingerprint import compute_oshash, compute_rel_path, probe_video_meta
from server.providers.base import canonical_source_path, upsert_catalog_item, upsert_catalog_source
from server.ingest.edition_alerts import FavouriteChanges
from server.providers.fs_probe import PathState, probe_path
from server.providers.local_evidence import LocalScanEvidence
from server.providers.promotions import promotion_names
from server.providers.strm import compatible_reference, read_reference
from server.scraper.affix_learner import AffixLearner

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".ts", ".m2ts", ".flv", ".webm", ".m4v", ".strm"}
SUBTITLE_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sub"}
ART_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
POSTER_CANDIDATES = ("poster.jpg", "poster.jpeg", "poster.png", "poster.webp", "folder.jpg", "folder.jpeg", "folder.png", "folder.webp", "cover.jpg", "cover.jpeg", "cover.png", "cover.webp")
FANART_CANDIDATES = ("fanart.jpg", "fanart.jpeg", "fanart.png", "fanart.webp", "backdrop.jpg", "backdrop.jpeg", "backdrop.png", "backdrop.webp")
_DISC_SUFFIX_RE = re.compile(r"(?:[-_\s.]?(?:cd|disc|disk|part)\s*\d+|[-_\s.](?:[a-d]))$", re.I)

# Standard Emby/Jellyfin/Kodi/NAS sidecar & system directories that NEVER contain main feature films
_SYSTEM_DIR_NAMES = {
    ".avera_recycle",
    "@eadir",
    "#recycle",
    "$recycle.bin",
    ".trash",
    ".trash-1000",
    ".git",
    "bdmv",
    "certificate",
}
IGNORED_SUBDIR_NAMES = _SYSTEM_DIR_NAMES | {
    "behind the scenes",
    "extrafanart",
    "extrathumbs",
    "trailers",
    "trailer",
    "extras",
    "extra",
    "featurettes",
    "interviews",
    "deleted scenes",
    "scenes",
    "shorts",
    "backdrops",
    "theme-music",
    "theme-video",
    "sample",
    "samples",
    "metadata",
}

_SIDECAR_VIDEO_STEM_RE = re.compile(
    r"^(?:fanart\d*|backdrop\d*|trailer\d*|.*[-_\s]trailer\d*|sample\d*|.*[-_\s]sample\d*|theme\d*|preview\d*)$",
    re.I,
)


def is_ignored_subdir(dirname: str) -> bool:
    low = (dirname or "").strip().lower()
    return not low or low.startswith(".") or low in IGNORED_SUBDIR_NAMES


def safe_monitor_path(rel: str) -> bool:
    return bool(rel and len(rel) <= 512 and rel.isprintable() and not any(c in rel for c in "\\:?#")
                and all(part == part.strip() and not is_ignored_subdir(part) for part in rel.split("/")))


def is_sidecar_video_file(file_path: Path, library_root: Path | str | None = None) -> bool:
    """Treat bonus folders as relative to the selected library, never a mount's display name."""
    # Only compare components. A cleanup or watch check must not touch the mount.
    # Unknown ownership and paths outside the library retain the conservative rule.
    start = 0
    if library_root and ".." not in file_path.parts and file_path.is_relative_to(library_root):
        start = len(Path(library_root).parts)
    for index, part in enumerate(file_path.parts[:-1]):
        if part.strip().lower() in (_SYSTEM_DIR_NAMES if index < start else IGNORED_SUBDIR_NAMES):
            return True
    stem = file_path.stem.strip()
    if stem and _SIDECAR_VIDEO_STEM_RE.match(stem):
        return True
    return False


def _same_excluded_source(saved, size, oshash, info):
    # Match a specific administrator decision at this path. A replacement can be admitted.
    if not saved or saved["file_size"] != size:
        return False
    if saved["oshash"] and oshash and saved["oshash"] != oshash:
        return False
    stamp = info.get("mount_stamp_ns")
    return not (saved["mount_stamp_ns"] and stamp and saved["mount_stamp_ns"] != stamp)


def purge_misclassified_sidecar_items(db: DatabaseManager) -> dict[str, int]:
    """Safely remove bogus sources/items previously scanned from behind-the-scenes / trailers / fanart*.mp4."""
    # A user who deliberately kept a file must be able to find it after a rescan.
    with db.user_db() as conn:
        preserved = {r[0] for r in conn.execute(
            "SELECT DISTINCT source_id FROM personal_source_checks WHERE choice='kept'"
        )}
    removed_sources = 0
    removed_items = 0
    with db.catalog_db() as conn:
        rows = conn.execute(
            "SELECT s.id,s.item_id,s.file_path,s.file_size,s.library_key,l.root_path FROM catalog_sources s "
            "LEFT JOIN libraries l ON l.library_key=s.library_key AND l.provider IN ('local','strm') "
            "WHERE s.provider IN ('local', 'strm', 'legacy_amane') AND s.file_path != ''"
        ).fetchall()
        bad_src_ids: list[int] = []
        affected_item_ids: set[int] = set()
        for r in rows:
            fp = str(r["file_path"] or "")
            if r["id"] in preserved or not fp:
                continue
            p = Path(fp)
            fsize = int(r["file_size"] or 0)
            # A keyword alone must not remove a standalone title. Require
            # a small attachment alongside a larger, playable sibling.
            ad = 0 < fsize <= 64 * 1024**2 and (is_junk_ad_video(p.name) or is_domain_companion(fp, fsize))
            if ad:
                ad = any(
                    Path(sibling[0]).parent == p.parent
                    and not is_junk_ad_video(Path(sibling[0]).name)
                    and not is_sidecar_video_file(Path(sibling[0]), r["root_path"])
                    for sibling in conn.execute(
                        "SELECT file_path FROM catalog_sources WHERE item_id=? AND library_key=? "
                        "AND is_online=1 AND is_strm=0 AND file_size>?",
                        (r["item_id"], r["library_key"], 64 * 1024**2),
                    )
                )
            if is_sidecar_video_file(p, r["root_path"]) or ad:
                bad_src_ids.append(int(r["id"]))
                affected_item_ids.add(int(r["item_id"]))
        for sid in bad_src_ids:
            conn.execute("DELETE FROM catalog_sources WHERE id = ?", (sid,))
            removed_sources += 1
        for iid in affected_item_ids:
            rem = conn.execute("SELECT COUNT(*) FROM catalog_sources WHERE item_id = ?", (iid,)).fetchone()[0]
            if rem == 0:
                cur = conn.execute(
                    "DELETE FROM catalog_items WHERE id = ? AND legacy_metadata_id IS NULL "
                    "AND NOT EXISTS (SELECT 1 FROM removed_review_sources WHERE item_id=catalog_items.id)",
                    (iid,),
                )
                if cur.rowcount > 0:
                    removed_items += 1
                    conn.execute("DELETE FROM item_actors WHERE item_id = ?", (iid,))
                    conn.execute("DELETE FROM item_completeness WHERE item_id = ?", (iid,))
                    conn.execute("DELETE FROM catalog_fts WHERE rowid = ?", (iid,))
    return {"removed_sources": removed_sources, "removed_items": removed_items}


def _runtime_seconds(value: str) -> int:
    """Keep the legacy integer convention. Only parse complete explicit formats."""
    value = value.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    if re.fullmatch(r"[0-9]{1,12}", value):
        number = int(value)
        return number * 60 if number < 1000 else number
    if re.fullmatch(r"[0-9]{1,9}\.[0-9]{1,9}", value):
        return round(float(value) * 60)
    clock = re.fullmatch(r"([0-9]{1,6}):([0-5][0-9]):([0-5][0-9])", value)
    if clock:
        hours, minutes, seconds = map(int, clock.groups())
        return hours * 3600 + minutes * 60 + seconds
    minute_unit = r"(?:m|min\.?|minutes?|mins|分钟?)"
    second_unit = r"(?:s|sec(?:ond)?s?|秒)"
    hours = re.fullmatch(
        rf"([0-9]{{1,6}})\s*(?:h|hrs?|hours?|小时)"
        rf"(?:\s*([0-5]?[0-9])\s*{minute_unit})?(?:\s*([0-5]?[0-9])\s*{second_unit})?", value, re.I,
    )
    if hours:
        return int(hours[1]) * 3600 + int(hours[2] or 0) * 60 + int(hours[3] or 0)
    minutes = re.fullmatch(rf"([0-9]{{1,9}}(?:\.[0-9]{{1,9}})?)\s*{minute_unit}", value, re.I)
    if minutes:
        return round(float(minutes[1]) * 60)
    seconds = re.fullmatch(rf"([0-9]{{1,12}})\s*{second_unit}", value, re.I)
    return int(seconds[1]) if seconds else 0


def parse_nfo_file(nfo_path: Path, *, reference: str = "") -> dict[str, Any]:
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

    runtime_sec = _runtime_seconds(text_of("runtime"))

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

    target = {}
    if reference and text_of("filenameandpath") == reference:
        # Ordinary <runtime>, <id> and the name of a movie never identify a file.
        videos = root.findall("fileinfo/streamdetails/video")
        if len(videos) == 1:
            v = videos[0]
            from server.providers.source_facts import source_record
            record = source_record(
                "sidecar", "local", text_of("fileinfo/fileid"), text_of("fileinfo/revision"),
                dict(bytes=text_of("fileinfo/size"), seconds=v.findtext("durationinseconds"),
                     width=v.findtext("width"), height=v.findtext("height"), codec=v.findtext("codec"),
                     bitrate=v.findtext("bitrate")), parts=text_of("fileinfo/partcount"))
            if record:
                target["source_facts"] = record

    return {
        **target,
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
    main_video_stems: list[str] = field(default_factory=list)
    promotions: set[str] = field(default_factory=set)

    def classify_promotions(self) -> None:
        # An exact sidecar is work-specific. A shared movie.nfo is not.
        self.promotions = promotion_names(
            name for name, path in self.files_lower.items()
            if path.suffix.lower() in VIDEO_EXTS and f"{path.stem.lower()}.nfo" not in self.files_lower
        )
        if self.promotions:
            ignored = {Path(name).stem for name in self.promotions}
            self.main_video_stems = [name for name in self.main_video_stems if name not in ignored]


def _scan_dir_once(parent: Path, cache: dict[Path, _DirSnapshot], library_root: Path | None = None) -> _DirSnapshot:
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
                        suf = p.suffix.lower()
                        if suf in SUBTITLE_EXTS:
                            snap.subtitle_stems.append(p.stem.lower())
                        elif (suf in VIDEO_EXTS and not is_junk_ad_video(entry.name)
                              and not is_sidecar_video_file(p, library_root)):
                            snap.main_video_stems.append(p.stem.lower())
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
    snap.classify_promotions()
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


def _is_single_work_dir(main_video_stems: list[str]) -> bool:
    """Return True when all non-sidecar video files in a directory belong to one work (e.g. single file or CD1/CD2)."""
    if len(main_video_stems) <= 1:
        return True
    bases = {_DISC_SUFFIX_RE.sub("", s).strip() for s in main_video_stems if s}
    return len(bases) <= 1


def _canonical_prefixes(canonical_key: str) -> tuple[str, ...]:
    ck = (canonical_key or "").strip().lower()
    if not ck or ck.startswith(("file-", "legacy-", "nonstd-")):
        return ()
    out = [ck]
    m = re.match(r"^([a-z0-9]+)-0+(\d+)$", ck)
    if m:
        out.append(f"{m.group(1)}-{m.group(2)}")
        out.append(f"{m.group(1)}{m.group(2)}")
    elif "-" in ck:
        out.append(ck.replace("-", ""))
    return tuple(dict.fromkeys(out))


def _match_wildcard_art(
    files_lower: dict[str, Path],
    *,
    role: str,
    stem_low: str,
    base_stem_low: str,
    single_work: bool,
    ck_prefixes: tuple[str, ...] = (),
) -> str:
    """Safely match `*-poster.*` / `*-fanart.*` / `*-thumb.*` without cross-binding in multi-work folders."""
    suffixes = tuple(f"-{role}{ext}" for ext in ART_IMAGE_EXTS) + tuple(f"_{role}{ext}" for ext in ART_IMAGE_EXTS)
    cands = [
        (name, path)
        for name, path in sorted(files_lower.items())
        if any(name.endswith(sfx) for sfx in suffixes)
    ]
    if not cands:
        return ""
    # 1) Stem / stripped-disc-stem prefix match (safe even in multi-movie folders)
    prefixes = [p for p in (stem_low, base_stem_low) if p and len(p) >= 3]
    for pref in prefixes:
        for name, path in cands:
            if name.startswith(pref + "-") or name.startswith(pref + "_"):
                return str(path)
    # 2) Canonical key prefix match (safe even in multi-movie folders, requires token boundary)
    for ckp in ck_prefixes:
        if len(ckp) < 3:
            continue
        for name, path in cands:
            if name.startswith(ckp) and (len(name) == len(ckp) or not name[len(ckp)].isalnum()):
                return str(path)
    # 3) Single-work directory fallback: safe to claim the folder's own *-poster / *-fanart
    if single_work:
        return str(cands[0][1])
    return ""


def _find_companion_art(
    video_path: Path,
    snap: _DirSnapshot | None = None,
    *,
    canonical_key: str = "",
) -> tuple[str, str, list[str]]:
    stem_low = video_path.stem.lower()
    base_stem_low = _DISC_SUFFIX_RE.sub("", stem_low).strip()
    if snap is None:
        snap = _scan_dir_once(video_path.parent, {})
    single_work = _is_single_work_dir(snap.main_video_stems)
    ck_prefixes = _canonical_prefixes(canonical_key)

    poster = ""
    fanart = ""
    exact_poster_cands = [f"{stem_low}-poster{ext}" for ext in ART_IMAGE_EXTS]
    if base_stem_low and base_stem_low != stem_low:
        exact_poster_cands.extend(f"{base_stem_low}-poster{ext}" for ext in ART_IMAGE_EXTS)
    exact_poster_cands.extend(POSTER_CANDIDATES)
    for cand in exact_poster_cands:
        hit = snap.files_lower.get(cand)
        if hit is not None:
            poster = str(hit)
            break
    if not poster:
        poster = _match_wildcard_art(
            snap.files_lower,
            role="poster",
            stem_low=stem_low,
            base_stem_low=base_stem_low,
            single_work=single_work,
            ck_prefixes=ck_prefixes,
        )

    exact_fanart_cands = [f"{stem_low}-fanart{ext}" for ext in ART_IMAGE_EXTS]
    if base_stem_low and base_stem_low != stem_low:
        exact_fanart_cands.extend(f"{base_stem_low}-fanart{ext}" for ext in ART_IMAGE_EXTS)
    exact_fanart_cands.extend(FANART_CANDIDATES)
    for cand in exact_fanart_cands:
        hit = snap.files_lower.get(cand)
        if hit is not None:
            fanart = str(hit)
            break
    if not fanart:
        fanart = _match_wildcard_art(
            snap.files_lower,
            role="fanart",
            stem_low=stem_low,
            base_stem_low=base_stem_low,
            single_work=single_work,
            ck_prefixes=ck_prefixes,
        )
    if not fanart:
        fanart = _match_wildcard_art(
            snap.files_lower,
            role="thumb",
            stem_low=stem_low,
            base_stem_low=base_stem_low,
            single_work=single_work,
            ck_prefixes=ck_prefixes,
        )
    return poster, fanart, list(snap.extrafanart)


def find_companion_art_for_file(
    video_path: Path,
    *,
    canonical_key: str = "",
    dir_cache: dict[Path, _DirSnapshot] | None = None,
) -> tuple[str, str, list[str]]:
    """Public helper for rebinding local companion poster/fanart/stills for an existing video file."""
    parent = video_path.parent
    if not parent.is_dir():
        return "", "", []
    snap = _scan_dir_once(parent, dir_cache if dir_cache is not None else {})
    return _find_companion_art(video_path, snap, canonical_key=canonical_key)


_RESTORE_VARIANT_SUFFIX_RE = re.compile(
    r"(?:[._\- ]+(?:restored?|decensored|uncensored|cracked|ltx))+$",
    re.I,
)


def _companion_stem_candidates(stem: str) -> list[str]:
    low = (stem or "").lower()
    out = [low] if low else []
    base = _RESTORE_VARIANT_SUFFIX_RE.sub("", low).strip()
    if base and base != low:
        out.append(base)
    return out


def _companion_suffixes(stem: str, stems: list[str]):
    candidates = _companion_stem_candidates(stem)
    for name in stems:
        for candidate in candidates:
            if name == candidate or name.startswith((
                candidate + ".", candidate + "_", candidate + "-zh", candidate + "-chs",
                candidate + "-cht", candidate + "-cn",
            )):
                yield name[len(candidate):]
                break


def _has_companion_subtitle(video_path: Path, snap: _DirSnapshot | None = None) -> bool:
    if snap is None:
        snap = _scan_dir_once(video_path.parent, {})
    return next(_companion_suffixes(video_path.stem, snap.subtitle_stems), None) is not None


def has_zh_companion(stem: str, stems: list[str]) -> bool:
    """A different cut or an English-only subtitle cannot meet a Chinese-language wish."""
    for cand in _companion_stem_candidates(stem):
        prefix = re.escape(cand)
        if any(re.fullmatch(prefix + r"[._-](?:zh(?:[-_](?:cn|tw|hans|hant))?|chs|cht|chi|chinese|zho|cn|简体|繁体|中文|中字)"
                            r"(?:[._-](?:forced|default|sdh))?", name, re.I) for name in stems):
            return True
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
        is_cloud_mount: bool = False,
        default_content_type: str = "",
        watch_files: list[str] | None = None,
        publish: Callable[[list[dict[str, Any]]], None] | None = None,
        before_read: Callable[[], None] | None = None,
        stop_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        root = Path(root_path)
        effective_limit = limit if limit is not None else self.sandbox_limit
        now = utc_now_iso()

        # A nested cloud directory always belongs to the guarded scanner. In particular
        # a local "all media" parent must not turn it into a normal background target.
        cloud_keys, cloud_paths = get_cloud_mount_scope(self.db)
        is_cloud_mount = (is_cloud_mount or library_key in cloud_keys
                          or is_path_on_cloud_mount(root, cloud_paths))
        excluded_mounts = [] if is_cloud_mount else cloud_paths

        # FUSE / SMB mount-safe probe (DESIGN_ENGINEERING_GOVERNANCE.md §5.1):
        # Transient ENOTCONN/EIO MUST abort safely without altering existing online state!
        root_probe = probe_path(root)
        # A drive letter can be reused by another disk. Never scan that disk as
        # the old library; preserve catalog and online state for later review.
        if root_probe.state == PathState.PRESENT_DIR:
            from server.providers.volume_identity import CONFIG_KEY, identify
            with self.db.catalog_db() as conn:
                saved = conn.execute("SELECT root_path,config_json FROM libraries WHERE library_key=?", (library_key,)).fetchone()
            if saved:
                config = json.loads(saved["config_json"] or "{}")
                expected = config.get(CONFIG_KEY)
                if expected:
                    try:
                        matches = canonical_source_path(root) == canonical_source_path(saved["root_path"]) and identify(root) == expected
                    except OSError:
                        matches = False
                    if not matches:
                        return {"ok": False, "library_key": library_key, "root_online": False,
                                "mount_status": "identity_mismatch", "scanned": 0,
                                "items_upserted": 0, "marked_offline": 0, "dir_mtimes": {},
                                "new_entries": [], "new_canonical_keys": [],
                                "note": "磁盘身份与原片库不一致，已停止扫描并保留原记录。"}
        if root_probe.state == PathState.MOUNT_UNAVAILABLE or (is_cloud_mount and root_probe.state != PathState.PRESENT_DIR) or (
            watch_files is not None and root_probe.state != PathState.PRESENT_DIR
        ):
            return {
                "ok": False,
                "library_key": library_key,
                "root_online": False,
                "truncated": False,
                "dir_mtimes": {},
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
                "truncated": False,
                "dir_mtimes": {},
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
            if is_path_on_cloud_mount(cand, excluded_mounts):
                raise PermissionError("请从对应的挂载库刷新这个目录")
            try:
                root_res = root.resolve()
                cand_res = cand.resolve()
            except OSError as exc:
                raise ValueError(f"无效的 subpath：{exc}") from exc
            if cand_res != root_res and root_res not in cand_res.parents:
                raise PermissionError("subpath 越出媒体库根目录范围")
            scan_root = cand_res
            is_targeted = True

        # Collect candidate video files (with optional directory mtime diff acceleration & cloud-safe throttling)
        dir_mtimes: dict[str, int] = {}
        last_file_index: dict[str, int] = {}
        incomplete_dirs: set[str] = set()
        truncated = False
        skipped_unchanged_dirs = 0
        skipped_sidecar_files = 0
        video_files: list[Path] = []
        # A paced watch has already enumerated this exact directory. Reuse that snapshot
        # for both video discovery and sidecars, even for a changed library root.
        watch_snapshot = _DirSnapshot()
        if watch_files is not None:
            is_targeted = True
            for name in sorted(watch_files):
                if Path(name).name != name or name in ("", ".", ".."):
                    raise ValueError("无效的目录快照")
                fp = scan_root / name
                watch_snapshot.files_lower[name.lower()] = fp
                if fp.suffix.lower() in SUBTITLE_EXTS:
                    watch_snapshot.subtitle_stems.append(fp.stem.lower())
                elif (fp.suffix.lower() in VIDEO_EXTS and not is_junk_ad_video(name)
                      and not is_sidecar_video_file(fp, root)):
                    video_files.append(fp)
                    watch_snapshot.main_video_stems.append(fp.stem.lower())
            watch_snapshot.classify_promotions()
        elif is_targeted and scan_root.is_file():
            if (scan_root.suffix.lower() in VIDEO_EXTS and not is_junk_ad_video(scan_root.name)
                    and not is_sidecar_video_file(scan_root, root)):
                video_files = [scan_root]

        # stat() may succeed even when opening a directory is denied. os.walk
        # silently drops such directories unless an error callback is supplied.
        evidence = LocalScanEvidence(root, not is_cloud_mount and not is_targeted)
        failed_dirs: set[str] = set()
        unreadable_paths = []
        unchanged: set[str] = set()
        root_failure = False

        def walk_error(exc: OSError) -> None:
            nonlocal root_failure
            path = Path(exc.filename) if exc.filename else scan_root
            if path == scan_root:
                root_failure = True
            failed_dirs.add(canonical_source_path(path))
            if len(unreadable_paths) < 10 and path.is_relative_to(root):
                rel = path.relative_to(root).as_posix()
                if safe_monitor_path(rel) and rel not in unreadable_paths:
                    unreadable_paths.append(rel)

        def candidates():
            nonlocal skipped_unchanged_dirs, skipped_sidecar_files
            if watch_files is not None or (is_targeted and video_files):
                yield from video_files
                return
            if is_targeted and scan_root.is_file():
                return
            # Finish each file before asking for another directory. A slow
            # sibling must not hold back playback of an already discovered file.
            walked_dirs = 0
            candidate_index = 0
            for cur_dir, subdirs, files in os.walk(scan_root, onerror=walk_error):
                if stop_event is not None and stop_event.is_set():
                    return
                dp = Path(cur_dir)
                subdirs[:] = sorted(d for d in subdirs if not is_ignored_subdir(d)
                                    and not is_path_on_cloud_mount(dp / d, excluded_mounts))
                if ".avera-awaiting-index" in files and re.fullmatch(r"AVera-[0-9a-f]{32}", dp.name):
                    # A completed transfer is still private until the original item is linked.
                    subdirs.clear()
                    continue
                norm_dir = canonical_source_path(dp)
                try:
                    observed_dir = dp.stat()
                    evidence.directory(dp, observed_dir)
                    cur_mtime = int(observed_dir.st_mtime_ns)
                except OSError:
                    incomplete_dirs.add(norm_dir)
                    cur_mtime = 0
                dir_mtimes[norm_dir] = cur_mtime
                if prev_dir_mtimes is not None and not is_targeted:
                    prev_mt = prev_dir_mtimes.get(norm_dir)
                    if prev_mt is not None and prev_mt == cur_mtime:
                        skipped_unchanged_dirs += 1
                        if is_cloud_mount:
                            continue
                        # A small text file can change without changing the parent mtime.
                        # Revisit placeholders, confirmed copies, offline rows, AND any valid video
                        # missing from catalog_sources (zero extra disk I/O since os.walk already read `files`).
                        seen_paths.update(canonical_source_path(dp / name) for name in files
                                          if Path(name).suffix.lower() in VIDEO_EXTS)
                        files = [
                            fn for fn in files
                            if fn.lower().endswith(".strm")
                            or canonical_source_path(dp / fn) in confirmed_copies
                            or canonical_source_path(dp / fn) in needs_revisit
                            or (
                                Path(fn).suffix.lower() in VIDEO_EXTS
                                and not is_junk_ad_video(fn)
                                and not is_sidecar_video_file(dp / fn, root)
                                and canonical_source_path(dp / fn) not in known_local_paths
                            )
                        ]
                        if not files:
                            continue
                        unchanged.add(norm_dir)
                walked_dirs += 1
                if is_cloud_mount and walked_dirs > 1 and walked_dirs % 25 == 0:
                    # Gentle anti-ban pacing on rclone / CloudDrive2 FUSE mounts
                    time.sleep(0.02)
                for fname in sorted(files):
                    if stop_event is not None and stop_event.is_set():
                        return
                    fp = dp / fname
                    if fp.suffix.lower() in VIDEO_EXTS:
                        if is_junk_ad_video(fname) or is_sidecar_video_file(fp, root):
                            skipped_sidecar_files += 1
                            continue
                        candidate_index += 1
                        last_file_index[norm_dir] = candidate_index
                        yield fp

        seen_paths: set[str] = set()
        scanned = 0
        strm_count = 0
        affix_rule_hits = 0
        skipped_existing_cloud = 0
        healed_moved_files = 0
        deduped_oshash_copies = 0
        items_seen: set[int] = set()
        new_canonical_keys: list[str] = []
        non_standard_keys: list[str] = []
        new_entries: list[dict[str, Any]] = []
        seen_new_cks: set[str] = set()
        # Per-parent-directory os.scandir cache eliminates O(N^2) cloud-mount directory enumeration
        dir_cache: dict[Path, _DirSnapshot] = {scan_root: watch_snapshot} if watch_files is not None else {}

        with self.db.catalog_db() as conn:
            # Resolve library-level default_content_type if caller did not explicitly pass one
            lib_default_ct = normalize_content_type(default_content_type)
            if not lib_default_ct:
                lrow = conn.execute(
                    "SELECT name, config_json FROM libraries WHERE library_key = ?",
                    (library_key,),
                ).fetchone()
                if lrow:
                    try:
                        import json as _json
                        lcfg = _json.loads(lrow["config_json"] or "{}")
                        lib_default_ct = normalize_content_type(lcfg.get("default_content_type", ""))
                    except Exception:
                        lib_default_ct = ""
                    if not lib_default_ct:
                        lib_default_ct = infer_dir_default_content_type(str(root), str(lrow["name"] or ""))

            creator_index = CreatorMatchIndex(conn)
            # Read the same approved feed as the wall once, not once per file.
            # Other libraries keep their existing classification and scan cost.
            directory = Directory.read(self.db) if lib_default_ct == "cn_selfie" else None
            placeholders = {
                r["file_path"]: r for r in conn.execute(
                    "SELECT id,item_id,file_path,stream_ref,is_online,updated_at,media_info_json FROM catalog_sources "
                    "WHERE library_key=? AND is_strm=1 AND provider='strm'", (library_key,),
                )
            }
            needs_revisit = {
                r[0] for r in conn.execute(
                    "SELECT cs.file_path FROM catalog_sources cs WHERE cs.library_key=? AND cs.is_online=0",
                    (library_key,),
                )
            } if prev_dir_mtimes and not is_cloud_mount else set()
            known_local_paths = {
                str(r[0]) for r in conn.execute(
                    "SELECT file_path FROM catalog_sources WHERE library_key=?",
                    (library_key,),
                )
            } if prev_dir_mtimes and not is_cloud_mount else set()
            removed_paths = {r["file_path"]: r for r in conn.execute(
                "SELECT file_path,file_size,oshash,mount_stamp_ns FROM removed_review_sources WHERE library_key=?",
                (library_key,),
            )}
            confirmed_copies = {
                r["file_path"]: r for r in conn.execute(
                    "SELECT s.id,s.item_id,s.file_path,s.is_online,p.bytes,p.mtime_ns,p.sha256 "
                    "FROM catalog_sources s JOIN local_copy_proofs p ON p.local_source_id=s.id "
                    "WHERE s.library_key=?", (library_key,),
                )
            } if not is_cloud_mount else {}
            known_cloud_sources: dict[str, tuple[int, int, int]] = {}
            if is_cloud_mount:
                for kr in conn.execute(
                    "SELECT id, item_id, external_id, is_online FROM catalog_sources WHERE library_key = ?",
                    (library_key,),
                ).fetchall():
                    known_cloud_sources[str(kr["external_id"] or "")] = (
                        int(kr["id"]),
                        int(kr["item_id"]),
                        int(kr["is_online"] or 0),
                    )

        favourites = FavouriteChanges(self.db)
        published = 0
        processed = 0
        seen_filenames: list[str] = []
        for file_path in candidates():
            if stop_event is not None and stop_event.is_set():
                break
            if before_read:
                before_read()
            norm_path = canonical_source_path(file_path)
            rel_path = compute_rel_path(file_path, root)
            # Cloud-mount zero-risk fast path: NEVER open .nfo or stat() already-known files!
            if any(p.startswith(".avera-incoming-") for p in file_path.parts):
                continue
            if is_targeted and re.fullmatch(r"AVera-[0-9a-f]{32}", file_path.parent.name) and (
                file_path.parent / ".avera-awaiting-index"
            ).is_file():
                continue
            previous = placeholders.get(norm_path)
            saved = confirmed_copies.get(norm_path)
            if saved:
                st = None
                # These copies have a durable, explicit work binding (including unnumbered
                # clips). Never re-infer it from the exported file name or a sidecar.
                from server.ingest.copy_files import digest_file, regular
                try:
                    st = file_path.stat()
                    ok = (regular(file_path) and st.st_size == saved["bytes"] and
                          (st.st_mtime_ns == saved["mtime_ns"] and saved["is_online"]
                           or digest_file(file_path) == saved["sha256"]))
                except OSError:
                    incomplete_dirs.add(canonical_source_path(file_path.parent))
                    # Do not invalidate a verified copy for a transient I/O error.
                    ok = saved["is_online"] if probe_path(file_path).state != PathState.MISSING else False
                if bool(ok) != bool(saved["is_online"]):
                    with self.db.catalog_db() as conn:
                        conn.execute("UPDATE catalog_sources SET is_online=?,updated_at=? WHERE id=? AND file_path=?",
                                     (int(ok), now, saved["id"], norm_path))
                if ok and st is not None and evidence.disk:
                    with self.db.catalog_db() as conn:
                        evidence.remember(conn, saved["id"], file_path, st)
                seen_paths.add(norm_path)
                items_seen.add(saved["item_id"])
                scanned += 1
                continue
            if (is_cloud_mount and norm_path in known_cloud_sources
                    and not (previous and is_targeted and watch_files is None)):
                src_id, known_iid, was_online = known_cloud_sources[norm_path]
                seen_paths.add(norm_path)
                items_seen.add(known_iid)
                skipped_existing_cloud += 1
                scanned += 1
                if not was_online and not previous:
                    with self.db.catalog_db() as conn:
                        conn.execute(
                            "UPDATE catalog_sources SET is_online = 1, updated_at = ? WHERE id = ?",
                            (now, src_id),
                        )
                processed += 1
                continue

            if effective_limit > 0 and scanned - skipped_existing_cloud >= effective_limit:
                truncated = True
                break
            processed += 1
            if not file_path.is_file():
                incomplete_dirs.add(canonical_source_path(file_path.parent))
                continue
            ext = file_path.suffix.lower()

            is_strm = ext == ".strm"
            file_stat = None
            oshash = ""
            video_width = 0
            video_height = 0
            probed_duration = 0
            probed_orientation = ""
            if is_strm:
                strm_count += 1
                try:
                    stream_ref = read_reference(file_path, raise_io=True)
                except OSError:
                    incomplete_dirs.add(canonical_source_path(file_path.parent))
                    continue
                if previous:
                    before = previous["stream_ref"]
                    if not compatible_reference(before, stream_ref, norm_path):
                        stream_ref = ""
                    # Preserve the work and the last valid identity through replacement
                    # windows. Never make a failed read fall back to playing the text.
                    conflict = json.loads(previous["media_info_json"] or "{}").get("strm_identity_conflict")
                    if not stream_ref or (not conflict and canonical_source_path(file_path.parent) in unchanged):
                        seen_paths.add(norm_path)
                        items_seen.add(previous["item_id"])
                        if stream_ref != before or bool(previous["is_online"]) != bool(stream_ref):
                            with self.db.catalog_db() as conn:
                                conn.execute(
                                    "UPDATE catalog_sources SET stream_ref=?,is_online=?,updated_at=? "
                                    "WHERE id=? AND item_id=? AND stream_ref=? AND is_online=? AND updated_at=?",
                                    (stream_ref or before, int(bool(stream_ref)), now, previous["id"],
                                     previous["item_id"], before, previous["is_online"], previous["updated_at"]),
                                )
                        scanned += 1
                        continue
                # Strict zero-risk policy: NEVER compute OSHash, ffprobe, or fetch remote bytes for .strm
                file_size = 0
                media_info: dict[str, Any] = {"strm_zero_probe": True}
                parent_snap = _scan_dir_once(file_path.parent, dir_cache, root)
            else:
                stream_ref = ""
                try:
                    file_stat = file_path.stat()
                    file_size = file_stat.st_size
                except OSError:
                    incomplete_dirs.add(canonical_source_path(file_path.parent))
                    continue
                if is_domain_companion(file_path, file_size):
                    # The parent number identifies the package, not this clip.
                    # Decide from the existing stat before opening any video.
                    skipped_sidecar_files += 1
                    seen_paths.add(norm_path)
                    continue
                # Use the existing directory snapshot, including paced watch scans.
                # No video reads, inherited NFO, affix learning or item writes before admission.
                parent_snap = _scan_dir_once(file_path.parent, dir_cache, root)
                leaf = file_path.name.lower()
                if leaf in parent_snap.promotions or (
                    leaf not in parent_snap.files_lower and promotion_names([leaf])
                ):
                    skipped_sidecar_files += 1
                    seen_paths.add(norm_path)
                    continue
                media_info = {"container": ext.lstrip(".")}
                if file_stat and is_cloud_mount:
                    media_info["mount_stamp_ns"] = file_stat.st_mtime_ns
                # OSHash fast fingerprint ONLY on local physical drives (STRICTLY skipped on cloud mounts!)
                if not is_cloud_mount:
                    oshash = compute_oshash(file_path)
                if _same_excluded_source(removed_paths.get(norm_path), file_size, oshash, media_info):
                    skipped_sidecar_files += 1
                    seen_paths.add(norm_path)
                    continue

            if len(seen_filenames) < 4000:
                seen_filenames.append(file_path.name)
            nfo_path = _find_companion_nfo(file_path, parent_snap)
            exact_nfo = (is_strm and not is_cloud_mount and nfo_path and nfo_path.stem == file_path.stem)
            nfo = (parse_nfo_file(nfo_path, reference=stream_ref) if exact_nfo else
                   parse_nfo_file(nfo_path) if nfo_path else {})
            original_facts = nfo.pop("source_facts", None)
            has_nfo = bool(nfo)
            if has_nfo:
                media_info["metadata_source"] = "nfo"
            # Absorb yt-dlp / gallery-dl `.info.json` or `.txt` tweet sidecars for UGC/selfie files (local only!)
            social_meta: dict[str, Any] = {}
            if not has_nfo and not is_cloud_mount and not is_strm:
                social_meta = parse_sidecar_social_meta(file_path)
                if social_meta:
                    sc_name = str(social_meta.get("creator_name") or social_meta.get("creator") or "").strip()
                    nfo = {
                        "title": social_meta.get("title") or "",
                        "plot": social_meta.get("plot") or "",
                        "actors": [sc_name] if sc_name else [],
                        "tags": list(social_meta.get("tags") or []),
                        "release_date": social_meta.get("release_date") or "",
                        "runtime_sec": int(social_meta.get("duration_sec") or 0),
                    }
            if social_meta and sc_name:
                with self.db.catalog_db() as conn:
                    # Ensure sidecar creator is registered in actors as creator_kind='cn_selfie'/'twitter_creator'
                    sc_handle = str(social_meta.get("social_handle") or "").strip()
                    sc_plat = str(social_meta.get("platform") or "").strip()
                    sc_kind = "twitter_creator" if sc_plat == "twitter" else "cn_selfie"
                    init_aliases = [x for x in (sc_handle, sc_handle.lstrip("@")) if x]
                    conn.execute(
                        "INSERT OR IGNORE INTO actors(canonical_name, aliases_json, creator_kind, social_handle, platform, auto_match_enabled, updated_at) "
                        "VALUES(?,?,?,?,?,1,?)",
                        (sc_name, json.dumps(init_aliases, ensure_ascii=False), sc_kind, sc_handle, sc_plat, now),
                    )
                    if init_aliases:
                        arow = conn.execute(
                            "SELECT id, aliases_json FROM actors WHERE canonical_name = ?",
                            (sc_name,),
                        ).fetchone()
                        if arow:
                            try:
                                cur_al = list(json.loads(arow["aliases_json"] or "[]"))
                            except Exception:
                                cur_al = []
                            merged_al = list(dict.fromkeys([*cur_al, *init_aliases]))
                            conn.execute(
                                "UPDATE actors SET aliases_json = ?, updated_at = ? WHERE id = ?",
                                (json.dumps(merged_al, ensure_ascii=False), now, int(arow["id"])),
                            )
                    creator_index.refresh(conn, sc_name)
            with self.db.catalog_db() as conn:
                identity, affix_hits = self.affix.parse_with_learned_rules(
                    file_path,
                    explicit_number=nfo.get("number", ""),
                    conn=conn,
                )
            if affix_hits:
                affix_rule_hits += len(affix_hits)
                media_info["affix_hits"] = affix_hits
            # Resolve the library/type BEFORE identity-based deduplication: generic
            # JAV regex matches such as HAD-010 or EMMA-1080 are not scene IDs.
            preliminary = classify_media_item(
                file_path=str(file_path), filename=file_path.name, number=identity.number,
                is_non_standard=identity.is_non_standard, dir_default_type=lib_default_ct,
                studio=str(nfo.get("studio") or ""), has_nfo=has_nfo,
            )
            seed_hint = (
                identity.is_non_standard and not has_nfo and lib_default_ct not in ("jav", "fc2")
                and preliminary.content_type not in ("anime", "western", "comic_3d", "fc2")
                and bool(match_cn_seeds(f"{file_path.stem} / {file_path.parent.name}", creator_index.blocked))
            )
            if seed_hint:
                preliminary = replace(preliminary, content_type="cn_selfie")
            explicit_credits = bool((has_nfo or social_meta) and nfo.get("actors"))
            if explicit_credits and social_meta:
                media_info["metadata_source"] = "social"
            structured = parse_local_metadata(str(file_path), str(root), preliminary.content_type)
            parsed_cn_code = str(structured.get("cn_code") or "")
            non_jav_identity = preliminary.content_type in ("western", "cn", "cn_studio", "cn_selfie", "anime", "comic_3d", "clip") or lib_default_ct in ("western", "cn_selfie", "anime", "comic_3d", "clip")
            if non_jav_identity:
                identity.is_non_standard = True
                identity.canonical_key = parsed_cn_code or fingerprint_key(file_path, oshash)
                identity.number = parsed_cn_code or file_path.stem[:64]
            if not has_nfo:
                # Sidecars override filename heuristics when they supply a field.
                for key in ("title", "studio", "actors", "release_date", "tags", "series"):
                    if structured.get(key) and not nfo.get(key):
                        nfo[key] = structured[key]
            poster, fanart, stills = _find_companion_art(file_path, parent_snap, canonical_key=identity.canonical_key)
            suffixes = list(_companion_suffixes(file_path.stem, parent_snap.subtitle_stems))
            has_sub = bool(suffixes)
            vtags = list(identity.version_tags)
            if has_sub:
                zh = ("中字" in vtags or "SUB" in vtags or
                      has_zh_companion(file_path.stem, parent_snap.subtitle_stems))
                if zh:
                    media_info["zh_subtitle"] = True
                    if "中字" not in vtags:
                        vtags.append("中字")
                elif all(re.fullmatch(r"[._](?:en|eng|ja|jpn|ko|kor)(?:[._-](?:forced|default|sdh))?", suffix)
                         for suffix in suffixes):
                    # A single unlabelled companion makes the language uncertain.
                    media_info["zh_subtitle"] = False
                    media_info["sidecar_languages_known"] = True

            source_provider = "strm" if is_strm else ("local" if provider_name in ("local", "strm") else provider_name)

            # --- Directory-independent Move / Rename Survival via OSHash (local files only) ---
            # If this exact local file (same oshash) already existed under another path that is now gone,
            # heal catalog_sources.file_path in-place so ALL favorites/history/ratings/locks/group pins survive 100%!
            moved_source_id: int | None = None
            healed_item_id: int | None = None
            healed_ck: str = ""
            with self.db.catalog_db() as conn:
                existing_source = conn.execute(
                    "SELECT catalog_sources.id, item_id, ci.canonical_key, ci.legacy_metadata_id, "
                    "file_size, oshash, media_info_json, version_tags_json, catalog_sources.updated_at "
                    "FROM catalog_sources "
                    "JOIN catalog_items ci ON ci.id = catalog_sources.item_id "
                    "WHERE provider = ? AND library_key = ? AND file_path = ? AND external_id = ?",
                    (source_provider, library_key, norm_path, norm_path),
                ).fetchone()
                prior_info = json.loads(existing_source["media_info_json"] or "{}") if existing_source else {}
                if not isinstance(prior_info, dict):
                    prior_info = {}
                prior_replacement = prior_info.get("replaced_legacy_file")
                if isinstance(prior_replacement, dict) and source_provider == "local" and not is_cloud_mount:
                    media_info["replaced_legacy_file"] = prior_replacement
                assignment = prior_info.get("manual_assignment")
                replaced = bool(existing_source and (
                    (oshash and existing_source["oshash"] and oshash != existing_source["oshash"])
                    or (file_size and existing_source["file_size"] and file_size != existing_source["file_size"])
                ))
                if isinstance(assignment, dict) and assignment.get("to") == existing_source["item_id"]:
                    if not replaced:
                        # A manual file match authorises the file, not the old
                        # NFO, artwork or actors. Keep the target metadata intact.
                        conn.execute(
                            "UPDATE catalog_sources SET is_online=?,stream_ref=?,updated_at=?,"
                            "version_tags_json=?,has_external_sub=? WHERE id=? AND item_id=? AND file_path=?",
                            (int(not is_strm or bool(stream_ref)), stream_ref, now, json.dumps(sorted(set(vtags))),
                             int(has_sub), existing_source["id"], existing_source["item_id"], norm_path),
                        )
                        seen_paths.add(norm_path)
                        evidence.remember(conn, existing_source["id"], file_path, file_stat)
                        items_seen.add(int(existing_source["item_id"]))
                        scanned += 1
                        continue
                    # A replacement must never rename the manually selected work.
                    existing_source = None
                if replaced and "replaced_legacy_file" in media_info:
                    # Returning an old cut must not rename the intervening work
                    # or move that work's new personal records.
                    existing_source = None
                # A promoted source records an explicit old-library relationship.
                # Never re-key that work (and its other cuts) based on a short
                # duration, a generic filename or a folder classification.
                # Another verified copy of a migrated edition has its own source
                # row. Later scans must not turn its filename into a new work.
                migrated = (existing_source is not None and source_provider == "local" and not is_cloud_mount
                            and existing_source["legacy_metadata_id"] is not None
                            and ("legacy_library_id" in prior_info
                                 or prior_info.get("matched_legacy_id") == existing_source["legacy_metadata_id"]))
                if migrated:
                    old_hash = existing_source["oshash"]
                    old_size = existing_source["file_size"]
                    if replaced:
                        # Re-identify a replacement without renaming the previous work.
                        # Keep the old evidence across rescans. A later incremental
                        # import knows the path, but that no longer proves identity.
                        if "legacy_library_id" in prior_info:
                            media_info["replaced_legacy_file"] = {
                                "metadata_id": existing_source["legacy_metadata_id"],
                                "library_id": prior_info["legacy_library_id"],
                                "size": old_size, "oshash": old_hash,
                            }
                        migrated = False
                        existing_source = None
                    else:
                        media_info = {**prior_info, **media_info}
                        vtags.extend(json.loads(existing_source["version_tags_json"] or "[]"))
                prev_srcs = []
                if not existing_source and oshash and not is_cloud_mount and not is_strm:
                    prev_srcs = conn.execute(
                        "SELECT cs.id,cs.item_id,cs.file_path,cs.file_size,cs.updated_at,cs.library_key,"
                        "ci.canonical_key,ci.is_non_standard,ci.legacy_metadata_id,sl.root_identity,sl.file_identity,"
                        "EXISTS(SELECT 1 FROM local_copy_proofs WHERE local_source_id=cs.id) AS verified_copy "
                        "FROM catalog_sources cs JOIN catalog_items ci ON ci.id = cs.item_id "
                        "LEFT JOIN source_locations sl ON sl.source_id=cs.id "
                        "WHERE cs.oshash=? AND cs.provider=? AND cs.file_size=? ORDER BY cs.id",
                        (oshash, source_provider, file_size),
                    ).fetchall()
            if prev_srcs:
                one_work = len({row["item_id"] for row in prev_srcs}) == 1
                for ps in prev_srcs:
                    if ps["legacy_metadata_id"] is not None and (
                        not one_work or ps["library_key"] != library_key
                    ):
                        continue
                    old_fp = str(ps["file_path"] or "")
                    ps_ck = str(ps["canonical_key"] or "")
                    ps_ns = int(ps["is_non_standard"] or 0)
                    if parsed_cn_code and ps_ck != parsed_cn_code:
                        continue
                    # Never merge two distinct explicit standard JAV numbers even if test/stub bytes match
                    if not identity.is_non_standard and ps_ns == 0 and ps_ck != identity.canonical_key:
                        continue
                    if old_fp and canonical_source_path(old_fp) != norm_path:
                        if (not is_path_on_cloud_mount(old_fp, excluded_mounts)
                                and evidence.can_move(ps, file_path, file_stat, library_key)
                                and probe_path(old_fp).state == PathState.MISSING):
                            moved_source_id = int(ps["id"])
                            healed_item_id = int(ps["item_id"])
                            healed_ck = str(ps["canonical_key"])
                            break
                        # Keep separate source rows when a volume is unavailable
                        # or the evidence only establishes a second copy.
                        if healed_item_id is None:
                            healed_item_id = int(ps["item_id"])
                            healed_ck = str(ps["canonical_key"])

            if moved_source_id is not None:
                with self.db.catalog_db() as conn:
                    moved = conn.execute(
                        "UPDATE catalog_sources SET file_path=?,external_id=?,rel_path=?,is_online=1,updated_at=? "
                        "WHERE id=? AND library_key=? AND file_path=? AND updated_at=? AND oshash=? AND item_id=?",
                        (norm_path, norm_path, rel_path, now, moved_source_id, library_key, ps["file_path"],
                         ps["updated_at"], oshash, healed_item_id),
                    )
                    if not moved.rowcount:
                        incomplete_dirs.add(canonical_source_path(file_path.parent))
                        continue
                    evidence.remember(conn, moved_source_id, file_path, file_stat)
                    healed_moved_files += 1
                seen_paths.add(norm_path)
                items_seen.add(healed_item_id)
                scanned += 1
                continue

            if healed_item_id is not None:
                deduped_oshash_copies += 1

            # Lightweight local ffprobe ONLY for local non-cloud unscraped non-standard files (gets duration & portrait/landscape!)
            if not is_cloud_mount and not is_strm and identity.is_non_standard and not has_nfo and file_size >= 16_384:
                pmeta = probe_video_meta(file_path, timeout_sec=3.0)
                probed_duration = int(pmeta.get("duration_sec") or 0)
                video_width = int(pmeta.get("width") or 0)
                video_height = int(pmeta.get("height") or 0)
                probed_orientation = str(pmeta.get("orientation") or "")
                if video_width and video_height:
                    media_info["width"] = video_width
                    media_info["height"] = video_height

            duration_sec = int(nfo.get("runtime_sec") or 0) or probed_duration

            # 4-Level Content-Type Classifier (7 canonical types + 3-lane anti-inbox-flood routing)
            cls = classify_media_item(
                file_path=str(file_path),
                filename=file_path.name,
                number=identity.number,
                is_non_standard=identity.is_non_standard,
                dir_default_type=lib_default_ct,
                duration_sec=duration_sec,
                orientation=probed_orientation,
                studio=str(nfo.get("studio") or ""),
                tags=list(nfo.get("tags") or []),
                has_nfo=has_nfo,
            )
            if seed_hint:
                cls = replace(cls, content_type="cn_selfie", should_scrape_jav=False, should_triage=False)
            if structured.get("upgraded_content_type"):
                cls = replace(cls, content_type="cn_studio", should_scrape_jav=False, should_triage=False)
            cn_code = parsed_cn_code or (extract_cn_code(file_path.stem) if cls.content_type in ("cn", "cn_studio") else "")

            # Determine canonical_key (anti-collision for non-standard files; reuse healed Work if byte-identical copy)
            if healed_item_id is not None and healed_ck:
                eff_ck = healed_ck
                eff_number = identity.number
            elif non_jav_identity:
                eff_ck = cn_code or fingerprint_key(file_path, oshash)
                eff_number = cn_code or file_path.stem[:64]
            elif identity.is_non_standard:
                eff_ck = build_non_standard_canonical_key(
                    filename=file_path.name,
                    parent_dir=str(file_path.parent),
                    oshash=oshash,
                    content_type=cls.content_type,
                    cn_code=cn_code,
                )
                eff_number = cn_code or file_path.stem[:64]
            else:
                eff_ck = identity.canonical_key
                eff_number = identity.number

            # Parse anime/comic multi-episode grouping when applicable
            ep_group_key = cls.episode_group_key
            ep_no = cls.episode_no
            ep_sort_num = float(cls.episode_sort_num or 0.0)
            ep_series_title = str(cls.series_title or "")
            ep_studio = str(cls.detected_studio or "")
            if not ep_group_key and cls.content_type in ("anime", "comic_3d", "cn", "western") and (identity.is_non_standard or cls.content_type in ("anime", "comic_3d")):
                epd = parse_episode_details(file_path.name, str(file_path.parent))
                ep_series_title = epd["series_title"] or ep_series_title
                ep_no = epd["episode_no"] or ep_no
                ep_group_key = epd["episode_group_key"] or ep_group_key
                ep_sort_num = float(epd["episode_sort_num"] or ep_sort_num)
                ep_studio = epd["detected_studio"] or ep_studio

            short_ep = None
            if cls.content_type == "comic_3d" and (lib_default_ct == "comic_3d" or short_drama_folder(str(file_path.parent))):
                short_ep = parse_short_episode(file_path.name, str(file_path.parent))
                if short_ep:
                    ep_series_title = short_ep["series_title"]
                    ep_no = short_ep["episode_no"]
                    ep_group_key = short_ep["episode_group_key"]
                    ep_sort_num = short_ep["episode_sort_num"]

            offline_cn_studio = resolve_cn_studio_by_code(cn_code) if (cls.content_type in ("cn", "cn_studio") and cn_code) else ""
            if previous and existing_source and existing_source["canonical_key"] != eff_ck:
                # A replacement with conflicting companion identity requires reconciliation.
                seen_paths.add(norm_path)
                with self.db.catalog_db() as conn:
                    conn.execute(
                        "UPDATE catalog_sources SET is_online=0,updated_at=?,media_info_json=json_set("
                        "COALESCE(NULLIF(media_info_json,''),'{}'),'$.strm_identity_conflict',json('true')) "
                        "WHERE id=? AND updated_at=? AND item_id=? AND stream_ref=?",
                        (now, previous["id"], previous["updated_at"], previous["item_id"], previous["stream_ref"]),
                    )
                continue
            if migrated and (existing_source["canonical_key"] != eff_ck or "matched_legacy_id" in prior_info):
                # Keep the imported edition and metadata. Do record the physical
                # identity so future replacements at the same path are observable.
                with self.db.catalog_db() as conn:
                    updated = conn.execute(
                        "UPDATE catalog_sources SET is_online=1,updated_at=?,rel_path=?,"
                        "oshash=COALESCE(NULLIF(?,''),oshash),file_size=COALESCE(NULLIF(?,0),file_size),"
                        "version_tags_json=?,has_external_sub=? "
                        "WHERE id=? AND item_id=? AND library_key=? AND file_path=? AND updated_at=? "
                        "AND oshash=? AND file_size=? AND media_info_json=?",
                        (now, rel_path, oshash, file_size, json.dumps(sorted(set(vtags))), int(has_sub),
                         existing_source["id"], existing_source["item_id"], library_key, norm_path,
                         existing_source["updated_at"], existing_source["oshash"], existing_source["file_size"],
                         existing_source["media_info_json"]),
                    )
                    if not updated.rowcount:
                        incomplete_dirs.add(canonical_source_path(file_path.parent))
                        continue
                    evidence.remember(conn, existing_source["id"], file_path, file_stat)
                seen_paths.add(norm_path)
                items_seen.add(int(existing_source["item_id"]))
                scanned += 1
                continue
            if non_jav_identity and existing_source and existing_source["canonical_key"] != eff_ck:
                if not rekey_local_item(self.db, int(existing_source["item_id"]), eff_ck):
                    eff_ck = existing_source["canonical_key"]
            # One file per transaction bounds writer hold time; all filesystem I/O
            # above is complete before acquiring SQLite's writer lock.
            with self.db.catalog_db() as conn:
                # A review can finish after enumeration but before this file is written.
                conn.execute("BEGIN IMMEDIATE")
                if not is_strm and _same_excluded_source(conn.execute(
                    "SELECT file_size,oshash,mount_stamp_ns FROM removed_review_sources "
                    "WHERE library_key=? AND file_path=?", (library_key, norm_path),
                ).fetchone(), file_size, oshash, media_info):
                    skipped_sidecar_files += 1
                    seen_paths.add(norm_path)
                    continue
                if previous and not conn.execute(
                    "SELECT 1 FROM catalog_sources WHERE id=? AND item_id=? AND stream_ref=? AND updated_at=? AND is_online=?",
                    (previous["id"], previous["item_id"], previous["stream_ref"], previous["updated_at"], previous["is_online"]),
                ).fetchone():
                    seen_paths.add(norm_path)
                    continue
                existing_row = conn.execute(
                    "SELECT * FROM catalog_items WHERE canonical_key = ?",
                    (eff_ck,),
                ).fetchone()
                padding_match = None
                if (existing_row is None and not has_nfo and not social_meta and not is_strm
                        and not cls.should_triage and not healed_item_id and not identity.is_non_standard
                        and not ep_no and cls.content_type == "jav" and eff_ck == eff_number):
                    from server.db.number_alias import catalog_pairs
                    alt = catalog_pairs(conn, [eff_ck]).get(eff_ck)
                    if alt and (not existing_source or existing_source["canonical_key"] == alt):
                        padding_match = conn.execute(
                            "SELECT ci.* FROM catalog_items ci WHERE ci.canonical_key=? AND "
                            "EXISTS(SELECT 1 FROM catalog_sources WHERE item_id=ci.id AND library_key=?) "
                            "AND NOT EXISTS(SELECT 1 FROM group_members gm JOIN smart_groups gr ON gr.id=gm.group_id "
                            "WHERE gm.item_id=ci.id AND gr.visibility_mode='private')", (alt, library_key)).fetchone()
                        if padding_match:
                            existing_row = padding_match
                            eff_ck = eff_number = alt
                is_new_item = existing_row is None
                is_new_source = existing_source is None
                authoritative = bool(existing_row and json.loads(existing_row["external_ids_json"] or "{}")) and not has_nfo and not social_meta
                if authoritative:
                    nfo = {}

                # 3-Lane Ingest Routing:
                # - Lane A: Standard JAV/FC2 with NFO -> complete
                # - Lane B: Standard JAV/FC2 without NFO -> pending_scrape
                # - Lane C: Clear non-JAV (anime/cn/western/comic_3d/clip) -> complete (NO JAV scrape, NO triage spam!)
                # - Only genuine ambiguous / dirty-named JAV suspects (cls.should_triage=True) -> triage!
                if cls.should_triage:
                    t0_status = "triage"
                elif has_nfo or not cls.should_scrape_jav:
                    t0_status = "complete"
                else:
                    t0_status = "pending_scrape"

                # Never overwrite an already-scraped title with a raw filename stem when no NFO exists
                ugc_clean = (
                    clean_selfie_filename(file_path.stem, file_path.parent.name if file_path.parent else "")
                    if cls.content_type in ("cn_selfie", "cn", "cn_studio", "clip", "comic_3d")
                    else {}
                )
                existing_locks = set(json.loads(existing_row["locked_fields_json"] or "[]")) if existing_row else set()
                # Auto-claim known Creators / 网黄 via filename OR parent-folder alias matching!
                # In a creator folder, explicit local credits take precedence. A folder
                # or release-group label must not add a guessed second performer.
                trusted_credits = explicit_credits or authoritative or bool({"actors", "actors_json"} & existing_locks)
                creator_title = str(nfo.get("title") or ugc_clean.get("clean_title") or "")
                sidecar_actors = (nfo.get("actors") or []) if explicit_credits or (not directory and social_meta) else []
                if directory and cls.content_type in ("cn_selfie", "cn", "cn_studio", "clip"):
                    # A rescan must not undo manual links made after the first import
                    # (e.g. a separate canonical creator linked to a sidecar alias).
                    pinned = []
                    if existing_row and not authoritative:
                        pinned = [r[0] for r in conn.execute(
                            "SELECT a.canonical_name FROM item_actors ia JOIN actors a ON a.id=ia.actor_id "
                            "WHERE ia.item_id=? AND a.creator_kind!='jav_actor' AND a.profile_source='manual' "
                            "ORDER BY a.id", (existing_row["id"],),
                        )]
                    inferred = sidecar_actors if trusted_credits else match_creator_folder(
                        conn, structured, file_path.relative_to(root), directory, creator_index, creator_title,
                    )
                    merged_actors = list(dict.fromkeys([*pinned, *inferred]))
                else:
                    can_parse = not authoritative and not ({"actors", "actors_json"} & existing_locks)
                    matched_creators = (
                        match_creators_for_path(
                            conn, file_path.relative_to(root), creator_index=creator_index, title=creator_title,
                            claim_seeds=cls.content_type in ("cn_selfie", "cn", "cn_studio", "clip") and can_parse,
                        )
                        if cls.content_type in ("cn_selfie", "cn", "cn_studio", "clip", "comic_3d", "western", "fc2")
                        else []
                    )
                    local_actors = register_local_creators(
                        conn, structured, cls.content_type, actor_cache=creator_index
                    ) if can_parse else []
                    merged_actors = list(dict.fromkeys([*sidecar_actors, *local_actors, *matched_creators]))
                merged_tags = list(dict.fromkeys([*(nfo.get("tags") or []), *(ugc_clean.get("tags") or [])]))
                if authoritative:
                    merged_actors = json.loads(existing_row["actors_json"] or "[]")
                    merged_tags = json.loads(existing_row["tags_json"] or "[]")
                if ugc_clean.get("watermark_penalty"):
                    media_info["watermark_penalty"] = 1

                fallback_title = ugc_clean.get("clean_title") or file_path.stem
                if short_ep and short_drama_folder(str(file_path.parent)) and ep_series_title not in file_path.stem:
                    fallback_title = f"{ep_series_title} {file_path.stem}"
                resolved_title = nfo.get("title") or (
                    "" if (existing_row and str(existing_row["title"] or "").strip()) else fallback_title
                )
                resolved_studio = "" if authoritative else (nfo.get("studio") or offline_cn_studio or ep_studio)
                resolved_series = "" if authoritative else (nfo.get("series") or ep_series_title)
                has_meta_flag = bool(
                    nfo.get("plot") or merged_actors or resolved_studio or nfo.get("release_date") or bool(social_meta)
                    or structured.get("title") or structured.get("tags")
                )
                # A spelling variant or another copy may add a source, not rename
                # the imported work, change its type or inherit another cut's progress.
                imported_copy = (existing_row is not None and healed_item_id == existing_row["id"]
                                 and existing_row["legacy_metadata_id"] is not None)
                if imported_copy:
                    media_info["matched_legacy_id"] = existing_row["legacy_metadata_id"]
                item_id = int(existing_row["id"]) if padding_match or imported_copy else upsert_catalog_item(
                    conn,
                    canonical_key=eff_ck,
                    number=eff_number,
                    title=resolved_title,
                    original_title=nfo.get("original_title", ""),
                    plot=nfo.get("plot", ""),
                    actors=merged_actors,
                    tags=merged_tags,
                    studio=resolved_studio,
                    series=resolved_series,
                    publisher=nfo.get("publisher", ""),
                    director=nfo.get("director", ""),
                    release_date=nfo.get("release_date", ""),
                    runtime_sec=duration_sec,
                    content_type=cls.content_type,
                    poster_path=poster,
                    fanart_path=fanart,
                    extrafanart=stills,
                    scores=nfo.get("scores") or {},
                    is_non_standard=identity.is_non_standard,
                    tier0_status=t0_status,
                    media_orientation=probed_orientation,
                    episode_group_key=ep_group_key,
                    episode_no=ep_no,
                    series_title=ep_series_title,
                    episode_sort_num=ep_sort_num,
                    classification_confidence=cls.confidence,
                    classification_reason=cls.reason,
                    has_metadata=has_meta_flag,
                )

                for name in sidecar_actors:
                    if creator_index.lookup(name, set()) is None:
                        creator_index.refresh(conn, name)
                seen_paths.add(norm_path)
                prior = favourites.before(conn, item_id, eff_ck)
                source_id = upsert_catalog_source(
                    conn,
                    item_id=item_id,
                    provider=source_provider,
                    external_id=norm_path,
                    library_key=library_key,
                    file_path=norm_path,
                    stream_ref=stream_ref,
                    is_online=not is_strm or bool(stream_ref),
                    is_strm=is_strm,
                    disc_part=identity.disc_part,
                    file_size=file_size,
                    duration_sec=duration_sec,
                    version_tags=vtags,
                    media_info=media_info,
                    has_external_sub=has_sub,
                    oshash=oshash,
                    rel_path=rel_path,
                    video_width=video_width,
                    video_height=video_height,
                    original_facts=original_facts,
                )
                if cls.content_type == "anime" and "content_type" not in existing_locks:
                    # Retire only open JAV failures for this exact, now classified source.
                    conn.execute(
                        "UPDATE scrape_triage_inbox SET status='resolved',resolved_canonical_key=?,updated_at=? "
                        "WHERE library_key=? AND file_path=? AND status IN ('red','yellow')",
                        (eff_ck, now, library_key, norm_path),
                    )
                evidence.remember(conn, source_id, file_path, file_stat)
                if probed_duration and file_stat is not None:
                    from server.domains.file_facts import record
                    record(conn, source_id, pmeta, file_stat.st_mtime_ns)
                change = favourites.after(conn, prior, item_id, source_id, eff_ck)
                if is_new_item or is_new_source:
                    ck = eff_ck
                    if ck not in seen_new_cks:
                        seen_new_cks.add(ck)
                        new_canonical_keys.append(ck)
                        if cls.should_triage:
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
                            "is_non_standard": bool(cls.should_triage),
                            "content_type": cls.content_type,
                            "needs_jav_scrape": bool(cls.should_scrape_jav and not padding_match and not imported_copy),
                            "is_strm": is_strm,
                            "source_count": src_cnt,
                        })
                items_seen.add(item_id)
                scanned += 1

            favourites.publish(change)
            # The catalog transaction above has committed. Never wake a worker
            # inside the SQLite writer or make a small first batch wait for a slow sibling.
            if publish and len(new_entries) - published >= (1 if published < 12 else 24):
                publish(new_entries[published:])
                published = len(new_entries)

        if publish and len(new_entries) > published:
            publish(new_entries[published:])
        if root_failure:
            return {
                "ok": False, "library_key": library_key, "root_online": False,
                "mount_status": "unavailable", "truncated": False, "dir_mtimes": {},
                "scanned": scanned, "items_upserted": len(items_seen), "marked_offline": 0,
                "strm_count": strm_count, "new_canonical_keys": new_canonical_keys,
                "non_standard_keys": non_standard_keys, "new_entries": new_entries,
                "note": "无法读取片库目录，已保留原有影片。请检查挂载和目录读取权限后重试。",
            }

        def interrupted():
            # Rows for fully read files are already committed. Return them so the
            # pipeline can queue just those rows before the process exits. Do not
            # mark missing files or publish the partial directory as complete.
            return dict(ok=True, interrupted=True, partial=True, library_key=library_key, root_online=True,
                        is_cloud_mount=is_cloud_mount, dir_mtimes={}, scanned=scanned, marked_offline=0,
                        new_entries=new_entries, new_canonical_keys=new_canonical_keys, non_standard_keys=non_standard_keys)

        if stop_event is not None and stop_event.is_set():
            return interrupted()

        # A partially visited directory must remain dirty for the next incremental pass.
        completed_dir_mtimes = {}
        for directory, mtime in dir_mtimes.items():
            if last_file_index.get(directory, 0) <= processed and directory not in incomplete_dirs:
                completed_dir_mtimes[directory] = mtime
            elif directory in incomplete_dirs:
                completed_dir_mtimes[directory] = 0
            elif prev_dir_mtimes and directory in prev_dir_mtimes:
                completed_dir_mtimes[directory] = prev_dir_mtimes[directory]

        # Probe missing paths without holding a SQLite writer across slow mounts.
        marked_offline = 0
        mount_protected = 0
        offline_ids = []
        if not failed_dirs and not incomplete_dirs and effective_limit == 0 and not is_targeted and not is_cloud_mount and not truncated:
            with self.db.catalog_db() as conn:
                existing_rows = conn.execute(
                    "SELECT cs.id,cs.file_path,cs.updated_at,cs.is_online,sl.root_identity,sl.file_identity,sl.folder_identity "
                    "FROM catalog_sources cs LEFT JOIN source_locations sl ON sl.source_id=cs.id "
                    "WHERE cs.library_key=? AND (cs.is_online=1 OR sl.source_id IS NOT NULL)",
                    (library_key,),
                ).fetchall()
            absent = []
            for r in existing_rows:
                if stop_event is not None and stop_event.is_set():
                    return interrupted()
                if (canonical_source_path(r["file_path"]) not in seen_paths
                        and not is_path_on_cloud_mount(r["file_path"], excluded_mounts)):
                    fp = probe_path(r["file_path"])
                    if fp.state == PathState.MISSING:
                        if r["is_online"]:
                            offline_ids.append((now, r["id"], r["file_path"], r["updated_at"]))
                        if r["root_identity"]:
                            absent.append(r)
                    elif fp.state == PathState.MOUNT_UNAVAILABLE:
                        mount_protected += 1
            for offset in range(0, len(offline_ids), 50):
                if stop_event is not None and stop_event.is_set():
                    return interrupted()
                with self.db.catalog_db() as conn:
                    marked_offline += conn.executemany(
                        "UPDATE catalog_sources SET is_online = 0, updated_at = ? "
                        "WHERE id = ? AND file_path=? AND updated_at=? AND is_online=1",
                        offline_ids[offset:offset + 50],
                    ).rowcount

            if absent and not mount_protected and evidence.same_volume():
                evidence.witness(existing_rows, seen_paths)
                verified = []
                for r in absent:
                    if stop_event is not None and stop_event.is_set():
                        return interrupted()
                    if evidence.location_missing(r):
                        verified.append((now, r["id"], r["file_path"], now if r["is_online"] else r["updated_at"]))
                if verified and evidence.same_volume():
                    if stop_event is not None and stop_event.is_set():
                        return interrupted()
                    with self.db.catalog_db() as conn:
                        conn.executemany(
                            "INSERT INTO source_observations(source_id,missing_at) "
                            "SELECT id,? FROM catalog_sources WHERE id=? AND file_path=? AND updated_at=? AND is_online=0 "
                            "ON CONFLICT(source_id) DO UPDATE SET missing_at=excluded.missing_at "
                            "WHERE source_observations.missing_at=''", verified,
                        )

        if not failed_dirs and not incomplete_dirs and not truncated:
            with self.db.catalog_db() as conn:
                conn.execute(
                    "UPDATE libraries SET last_scan_at = ?, updated_at = ? WHERE library_key = ?",
                    (now, now, library_key),
                )

        if scanned >= 5:
            try:
                self.affix.auto_discover_affixes(seen_filenames)
            except Exception:
                pass  # Optional discovery must not fail an already persisted scan.

        failures = failed_dirs | incomplete_dirs
        return {
            "ok": True,
            "library_key": library_key,
            "root_online": True,
            "mount_status": "partial" if failures else "healthy",
            **({
                "partial": True, "unreadable_dirs": len(failures),
                "unreadable_paths": unreadable_paths,
                "note": f"\u90e8\u5206\u76ee\u5f55/\u6587\u4ef6\u8bfb\u53d6\u5931\u8d25\uff08{len(failures)} \u5904\uff09\uff0c\u539f\u5e93\u5b58\u5df2\u4fdd\u7559\u3002",
            } if failures else {}),
            "is_cloud_mount": is_cloud_mount,
            "scanned": scanned,
            "items_upserted": len(items_seen),
            "marked_offline": marked_offline,
            "mount_protected": mount_protected,
            "strm_count": strm_count,
            "affix_rule_hits": affix_rule_hits,
            "new_canonical_keys": new_canonical_keys,
            "non_standard_keys": non_standard_keys,
            "new_entries": new_entries,
            "dir_mtimes": completed_dir_mtimes,
            "truncated": truncated,
            "skipped_unchanged_dirs": skipped_unchanged_dirs,
            "skipped_sidecar_files": skipped_sidecar_files,
            "skipped_existing_cloud": skipped_existing_cloud,
            "healed_moved_files": healed_moved_files,
            "deduped_oshash_copies": deduped_oshash_copies,
        }
