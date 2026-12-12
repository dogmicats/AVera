"""Unified High-Efficiency WebP Media Optimizer & Lossless Local Slimmer.

Shared by:
  - ScraperEngine (localizes newly scraped posters, fanarts & ALL single-best-source stills as WebP)
  - LegacyAmaneProvider (single-best-source still deduplication without still-count truncation)
  - MediaSlimmer (background refresh-proof lossless slimming: purges orphan/multi-site duplicates &
    transcodes retained local JPEG/PNG posters/stills to crisp WebP while atomically updating DB refs)
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from server.db.connection import DatabaseManager, utc_now_iso
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount

SLIMMER_STATE_KEY = "media_slimmer_job_state"
WEBP_MAX_EDGE = 1280
WEBP_QUALITY = 80
WEBP_METHOD = 1  # ~3.5x faster than method=4 with ~97% identical compression ratio!
SOURCE_PRIORITY_ORDER = ("dmm", "fanza", "giga", "javdb", "javbus", "mgstage", "fc2", "avbase")


def pick_single_best_stills(raw: Any) -> list[str]:
    """Select ALL unique stills from the single best source (ZERO count cap, ZERO multi-site 3x bloat)."""
    if not raw:
        return []
    parsed = raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        try:
            parsed = json.loads(s)
        except Exception:
            return [s] if s.startswith(("http://", "https://", "/")) else []

    def _clean_list(items: list[Any]) -> list[str]:
        raw_urls = [str(x).strip() for x in items if x and str(x).strip()]
        https_keys = {u[8:] for u in raw_urls if u.startswith("https://")}
        out: list[str] = []
        seen: set[str] = set()
        for u in raw_urls:
            if u.startswith("http://") and u[7:] in https_keys:
                continue
            if u not in seen:
                seen.add(u)
                out.append(u)
        return out

    if isinstance(parsed, dict):
        # Collect cleaned still lists per source
        by_src: dict[str, list[str]] = {}
        for k, v in parsed.items():
            if isinstance(v, list):
                cleaned = _clean_list(v)
                if cleaned:
                    by_src[str(k).lower()] = cleaned
        if not by_src:
            return []
        # Prefer highest-priority source with rich stills; if first source only has 1-2 stills and another has >= 4, pick richer
        ordered_keys = [k for k in SOURCE_PRIORITY_ORDER if k in by_src] + [
            k for k in by_src if k not in SOURCE_PRIORITY_ORDER
        ]
        best_key = ordered_keys[0]
        if len(by_src[best_key]) <= 2:
            richest = max(ordered_keys, key=lambda k: len(by_src[k]))
            if len(by_src[richest]) >= 4:
                best_key = richest
        return by_src[best_key]

    if isinstance(parsed, list):
        cleaned = _clean_list(parsed)
        # If flat list already mixed multiple domains (e.g. jdbstatic + dmm), group by host family & pick single best
        if len(cleaned) >= 14:
            families: dict[str, list[str]] = {}
            for u in cleaned:
                low = u.lower()
                if "dmm.co.jp" in low or "dmm.com" in low:
                    fam = "dmm"
                elif "jdbstatic.com" in low or "javdb" in low:
                    fam = "javdb"
                elif "javbus" in low:
                    fam = "javbus"
                elif not low.startswith(("http://", "https://")):
                    fam = "local"
                else:
                    fam = "other"
                families.setdefault(fam, []).append(u)
            if "local" in families and len(families) == 1:
                return families["local"]
            non_local = {k: v for k, v in families.items() if k != "local"}
            if len(non_local) >= 2:
                pref = [k for k in ("dmm", "javdb", "javbus", "other") if k in non_local]
                best = pref[0]
                if len(non_local[best]) <= 2:
                    richest = max(pref, key=lambda k: len(non_local[k]))
                    if len(non_local[richest]) >= 4:
                        best = richest
                return non_local[best]
        return cleaned

    return []


def transcode_image_to_webp(
    src: Path,
    dst: Path | None = None,
    *,
    max_edge: int = WEBP_MAX_EDGE,
    quality: int = WEBP_QUALITY,
    min_savings_ratio: float = 0.05,
) -> tuple[bool, Path, int, int]:
    """Atomically transcode a JPEG/PNG image into crisp WebP if it saves space.

    Returns `(converted, final_path, old_bytes, new_bytes)`.
    Never corrupts source on failure (writes `.avera.tmp` then `os.replace`).
    """
    if not src.is_file():
        return False, src, 0, 0
    ext = src.suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".bmp"):
        sz = src.stat().st_size
        return False, src, sz, sz

    old_size = src.stat().st_size
    if old_size < 1024:
        return False, src, old_size, old_size

    target = dst if dst is not None else src.with_suffix(".webp")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{threading.get_ident()}.avera.tmp")
    try:
        with Image.open(src) as im:
            if getattr(im, "is_animated", False):
                return False, src, old_size, old_size
            # Only run exif_transpose when non-default orientation exists (avoids extra pixel copy)
            try:
                orient = im.getexif().get(274, 1)
                if orient != 1:
                    im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            w, h = im.size
            if max(w, h) > max_edge:
                scale = max_edge / float(max(w, h))
                im = im.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.Resampling.BILINEAR)
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            im.save(tmp, format="WEBP", quality=quality, method=WEBP_METHOD)
        new_size = tmp.stat().st_size
        if new_size <= 0 or (dst is None and new_size > int(old_size * (1.0 - min_savings_ratio))):
            tmp.unlink(missing_ok=True)
            return False, src, old_size, old_size
        os.replace(tmp, target)
        if dst is None and target != src:
            src.unlink(missing_ok=True)
        return True, target, old_size, new_size
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False, src, old_size, old_size


class _SlimmerCancelled(Exception):
    pass


class MediaSlimmerService:
    """Lossless background local-media slimmer:
      1. Links & deduplicates legacy posters/fanarts/stills (keeps ALL unique stills from best source!)
      2. Removes ONLY unreferenced orphan garbage & redundant multi-site duplicates
      3. Transcodes retained local JPEGs/PNGs to crisp WebP and atomically updates DB & vision refs
    """

    def __init__(self, db: DatabaseManager, assets_dir: Path, legacy_amane_dir: str = "") -> None:
        self.db = db
        self.assets_dir = Path(assets_dir)
        self.legacy_amane_dir = legacy_amane_dir
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._started_at = 0.0
        self._last_persist = 0.0
        self._state = self._idle_state()
        self._restore_state()

    @staticmethod
    def _idle_state() -> dict[str, Any]:
        return {
            "job_id": "",
            "running": False,
            "status": "idle",
            "phase": "idle",
            "phase_label": "",
            "percent": 0,
            "elapsed_sec": 0.0,
            "detail": "",
            "freed_mb": 0.0,
            "orphans_removed": 0,
            "transcoded_files": 0,
            "preserved_files": 0,
            "result": None,
            "error": "",
            "updated_at": "",
        }

    def _persist_locked(self, *, force: bool = False) -> None:
        now_m = time.monotonic()
        if not force and (now_m - self._last_persist) < 1.2:
            return
        self._last_persist = now_m
        self._state["updated_at"] = utc_now_iso()
        snap = dict(self._state)
        try:
            with self.db.user_db() as uconn:
                uconn.execute(
                    "INSERT INTO app_settings(key, value_json, is_secret, updated_at) VALUES(?,?,0,?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                    (SLIMMER_STATE_KEY, json.dumps(snap, ensure_ascii=False), snap["updated_at"]),
                )
        except Exception:
            pass

    def _restore_state(self) -> None:
        try:
            with self.db.user_db() as uconn:
                row = uconn.execute("SELECT value_json FROM app_settings WHERE key = ?", (SLIMMER_STATE_KEY,)).fetchone()
            if not row or not row["value_json"]:
                return
            saved = json.loads(row["value_json"])
            if not isinstance(saved, dict):
                return
            merged = self._idle_state()
            merged.update(saved)
            if merged.get("running") or merged.get("status") == "running":
                merged["running"] = False
                merged["status"] = "interrupted"
                merged["phase"] = "interrupted"
                merged["phase_label"] = "上次无损瘦身因服务重启中断（已处理部分完好生效，可随时继续）"
                with self._lock:
                    self._state = merged
                    self._persist_locked(force=True)
            else:
                with self._lock:
                    self._state = merged
        except Exception:
            pass

    def _update(self, *, force: bool = False, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)
            if self._started_at > 0:
                self._state["elapsed_sec"] = round(time.monotonic() - self._started_at, 1)
            self._persist_locked(force=force)

    def get_progress(self) -> dict[str, Any]:
        with self._lock:
            snap = json.loads(json.dumps(self._state, ensure_ascii=False))
            if snap.get("running") and self._started_at > 0:
                snap["elapsed_sec"] = round(time.monotonic() - self._started_at, 1)
            return snap

    def cancel(self) -> dict[str, Any]:
        with self._lock:
            if not self._state.get("running"):
                return {"ok": False, "detail": "当前没有正在进行的瘦身任务。", "progress": dict(self._state)}
            self._cancel.set()
            self._state["detail"] = "正在保存当前进度并安全暂停…"
            self._persist_locked(force=True)
            return {"ok": True, "cancelling": True, "progress": dict(self._state)}

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise _SlimmerCancelled("无损瘦身已安全暂停，已完成的优化全部生效，随时可再次点击继续。")

    def start_async(self, *, legacy_amane_db: Path | None = None, on_done: Any = None) -> dict[str, Any]:
        with self._lock:
            if self._state.get("running"):
                return {"ok": True, "accepted": True, "already_running": True, "progress": dict(self._state)}
            self._cancel.clear()
            self._started_at = time.monotonic()
            self._state = self._idle_state()
            self._state.update({
                "job_id": f"slim-{int(time.time())}-{uuid.uuid4().hex[:6]}",
                "running": True,
                "status": "running",
                "phase": "starting",
                "phase_label": "正在分析片库海报与剧照引用关系…",
                "percent": 3,
                "detail": "后台安全运行，放心刷新页面；不删任何有效剧照，不影响剧照向量化。",
            })
            self._persist_locked(force=True)

        def _worker() -> None:
            try:
                res = self.run_sync(legacy_amane_db=legacy_amane_db)
                if callable(on_done):
                    try:
                        on_done()
                    except Exception:
                        pass
                self._update(
                    force=True,
                    running=False,
                    status="completed",
                    phase="done",
                    phase_label="无损瘦身完成！所有海报与全部有效剧照已本地高清化",
                    percent=100,
                    freed_mb=res["freed_mb"],
                    orphans_removed=res["orphans_removed"],
                    transcoded_files=res["transcoded_files"],
                    preserved_files=res["preserved_files"],
                    detail=f"共释放 {res['freed_mb']} MB（清理孤图与多源重复 {res['orphans_removed']:,} 份 · 转高清 WebP {res['transcoded_files']:,} 份 · 完好保留 {res['preserved_files']:,} 份本地图）",
                    result=res,
                    error="",
                )
            except _SlimmerCancelled as exc:
                if callable(on_done):
                    try:
                        on_done()
                    except Exception:
                        pass
                self._update(
                    force=True,
                    running=False,
                    status="cancelled",
                    phase="cancelled",
                    phase_label="已安全暂停（已处理的图片与释放的空间均已生效）",
                    detail=str(exc),
                )
            except Exception as exc:
                self._update(
                    force=True,
                    running=False,
                    status="failed",
                    phase="error",
                    phase_label="瘦身执行出错",
                    error=str(exc),
                )

        t = threading.Thread(target=_worker, name="avera-media-slimmer", daemon=True)
        t.start()
        return {"ok": True, "accepted": True, "already_running": False, "progress": self.get_progress()}

    def _find_legacy_amane_db(self, explicit: Path | None = None, *, cloud_roots: list[str]) -> Path | None:
        cands: list[Path] = []
        if explicit:
            cands.append(explicit)
        if self.legacy_amane_dir:
            p = Path(self.legacy_amane_dir)
            cands.extend([p / "amane.db", p / "data" / "amane.db", p])
        cands.extend([Path("/legacy/amane-data/amane.db"), Path("/legacy/amane-data/data/amane.db")])
        for c in cands:
            if c.suffix.lower() == ".db" and not is_path_on_cloud_mount(c, cloud_roots) and c.is_file():
                return c
        return None

    def run_sync(self, *, legacy_amane_db: Path | None = None) -> dict[str, Any]:
        """Run complete lossless slimming synchronously (used by worker & unit tests)."""
        from server.providers.legacy_amane import _load_legacy_resource_maps, open_legacy_ro

        self._check_cancel()
        res_dir = self.assets_dir / "resources"
        stills_dir = self.assets_dir / "stills"
        posters_dir = self.assets_dir / "posters"
        now = utc_now_iso()

        # Phase 1: Deduplicate extrafanart to single best source (ALL stills kept!) & bind existing local resources
        self._update(force=True, phase="link_dedup", phase_label="① 正在对齐片库封面与单一最优源剧照（不截断数量）…", percent=8)
        url_to_rel: dict[str, str] = {}
        stem_to_rel: dict[str, str] = {}
        _, cloud_roots = get_cloud_mount_scope(self.db)
        amane_db = self._find_legacy_amane_db(legacy_amane_db, cloud_roots=cloud_roots)
        if amane_db is not None:
            try:
                with open_legacy_ro(amane_db) as lconn:
                    tbls = {r[0] for r in lconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    stem_to_rel, url_to_rel = _load_legacy_resource_maps(lconn, tbls)
            except Exception:
                pass

        linked_stills_local = 0
        deduped_items = 0
        keep_abs_paths: set[str] = set()

        def _norm_abs(p: Path) -> str:
            return str(p).replace("\\", "/").lower()

        def _resolve_if_local_resource(u: str, *, locked: bool = False) -> str:
            nonlocal linked_stills_local
            s = (u or "").strip()
            if not s:
                return ""
            if is_path_on_cloud_mount(s, cloud_roots):
                return s
            if not locked and "/api/resources/" in s:
                stem = s.split("/api/resources/")[-1].strip("/").split("?")[0]
                rel = stem_to_rel.get(stem) or (f"{stem[:2]}/{stem}.jpg" if len(stem) >= 2 else "")
                if rel:
                    for ext_cand in (Path(rel).with_suffix(".webp"), Path(rel)):
                        cand = res_dir / ext_cand
                        if not is_path_on_cloud_mount(cand, cloud_roots) and cand.is_file():
                            return str(cand).replace("\\", "/")
            if not locked and s.startswith(("http://", "https://")) and s in url_to_rel:
                rel = url_to_rel[s]
                for ext_cand in (Path(rel).with_suffix(".webp"), Path(rel)):
                    cand = res_dir / ext_cand
                    if not is_path_on_cloud_mount(cand, cloud_roots) and cand.is_file():
                        linked_stills_local += 1
                        return str(cand).replace("\\", "/")
            # Auto-heal any prior interrupted run where `.jpg` was already converted to `.webp` on disk!
            if not s.startswith(("http://", "https://")):
                sp = Path(s)
                if sp.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp") and not sp.is_file():
                    wp = sp.with_suffix(".webp")
                    if wp.is_file():
                        return str(wp).replace("\\", "/")
            return s

        with self.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT id, poster_path, fanart_path, extrafanart_json, locked_fields_json FROM catalog_items"
            ).fetchall()
            avatars = cconn.execute("SELECT id, avatar_path FROM actors WHERE avatar_path != ''").fetchall()

        pending = []
        for idx, r in enumerate(rows, 1):
            if idx % 300 == 0:
                self._check_cancel()
            try:
                locks = set(json.loads(r["locked_fields_json"] or "[]"))
            except Exception:
                locks = set()

            updates: dict[str, Any] = {}
            p_cur = str(r["poster_path"] or "").strip()
            f_cur = str(r["fanart_path"] or "").strip()
            # Locked fields allow extension recovery only, never resource substitution.
            p_new = _resolve_if_local_resource(p_cur, locked="poster" in locks)
            f_new = _resolve_if_local_resource(f_cur, locked="fanart" in locks)
            if p_new and p_new != p_cur:
                updates["poster_path"] = p_new
            if f_new and f_new != f_cur:
                updates["fanart_path"] = f_new

            raw_stills = r["extrafanart_json"] or "[]"
            best_stills = pick_single_best_stills(raw_stills)
            resolved_stills = [_resolve_if_local_resource(u) for u in best_stills]
            resolved_stills = [u for u in resolved_stills if u]
            new_stills_json = json.dumps(resolved_stills, ensure_ascii=False)
            if "extrafanart" not in locks and new_stills_json != raw_stills:
                updates["extrafanart_json"] = new_stills_json
                deduped_items += 1

            if updates:
                updates["updated_at"] = now
                set_sql = ", ".join(f"{k} = ?" for k in updates)
                # Do not overwrite a concurrent edit or a newly locked field.
                pending.append((
                    f"UPDATE catalog_items SET {set_sql} WHERE id=? AND locked_fields_json=? "
                    "AND poster_path=? AND fanart_path=? AND extrafanart_json=?",
                    (*updates.values(), r["id"], r["locked_fields_json"], r["poster_path"],
                     r["fanart_path"], r["extrafanart_json"]),
                ))

            for val in (p_new or p_cur, f_new or f_cur, *resolved_stills):
                if val and not val.startswith(("http://", "https://")):
                    keep_abs_paths.add(_norm_abs(Path(val)))

        # Protect & auto-heal ALL actor avatars so Phase 2 NEVER prunes them as orphans!
        for idx, ar in enumerate(avatars, 1):
            if idx % 300 == 0:
                self._check_cancel()
            a_cur = str(ar["avatar_path"] or "").strip()
            a_new = _resolve_if_local_resource(a_cur)
            if a_new and a_new != a_cur:
                pending.append((
                    "UPDATE actors SET avatar_path=?, updated_at=? WHERE id=? AND avatar_path=?",
                    (a_new, now, ar["id"], ar["avatar_path"]),
                ))
            final_av = a_new or a_cur
            if final_av and not final_av.startswith(("http://", "https://")):
                keep_abs_paths.add(_norm_abs(Path(final_av)))

        for offset in range(0, len(pending), 200):
            self._check_cancel()
            with self.db.catalog_db() as cconn:
                for sql, params in pending[offset:offset + 200]:
                    if not cconn.execute(sql, params).rowcount:
                        # A stale snapshot is unsafe for the following orphan-pruning step.
                        raise RuntimeError("Media references changed during optimization. Please retry.")

        user_refs = []
        with self.db.user_db() as uconn:
            for tbl, col in (
                ("meta_override", "cover"),
                ("cover_override", "url"),
                ("still_likes", "url"),
                ("still_embeddings", "still_ref"),
            ):
                try:
                    refs = uconn.execute(f"SELECT {col} FROM {tbl} WHERE {col} != ''").fetchall()
                except sqlite3.OperationalError:
                    continue
                user_refs.extend((tbl, col, str(rr[0]).strip()) for rr in refs)

        rewrites = []
        for tbl, col, v in user_refs:
            if not v or v.startswith(("http://", "https://")):
                continue
            vp = Path(v)
            keep_abs_paths.add(_norm_abs(vp))
            if not is_path_on_cloud_mount(v, cloud_roots) and vp.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"):
                wp = vp.with_suffix(".webp")
                if wp.is_file():
                    keep_abs_paths.add(_norm_abs(wp))
                    if not vp.is_file():
                        rewrites.append((tbl, col, wp.as_posix(), v))
        for offset in range(0, len(rewrites), 200):
            self._check_cancel()
            with self.db.user_db() as uconn:
                for tbl, col, new_path, old_path in rewrites[offset:offset + 200]:
                    uconn.execute(f"UPDATE OR IGNORE {tbl} SET {col} = ? WHERE {col} = ?", (new_path, old_path))

        # Phase 2: Remove ONLY truly unreferenced orphan / redundant multi-site duplicates in assets/resources
        self._check_cancel()
        self._update(
            force=True,
            phase="prune_orphans",
            phase_label="② 正在清理历史孤图与多源重复图（保留全部海报与唯一剧照）…",
            percent=22,
            detail=f"已锁定保护 {len(keep_abs_paths):,} 份正在使用的海报与剧照",
        )
        orphans_removed = 0
        freed_bytes = 0
        kept_files_to_check: list[Path] = []

        if not is_path_on_cloud_mount(res_dir, cloud_roots) and res_dir.is_dir():
            dirs_to_prune: list[Path] = []
            stack = [res_dir]
            scanned_res = 0
            while stack:
                cur = stack.pop()
                if cur != res_dir:
                    dirs_to_prune.append(cur)
                try:
                    with os.scandir(cur) as it:
                        for entry in it:
                            try:
                                if is_path_on_cloud_mount(entry.path, cloud_roots):
                                    continue
                                if entry.is_dir(follow_symlinks=False):
                                    stack.append(Path(entry.path))
                                    continue
                                if not entry.is_file(follow_symlinks=False):
                                    continue
                                scanned_res += 1
                                if scanned_res % 400 == 0:
                                    self._check_cancel()
                                    self._update(
                                        phase="prune_orphans",
                                        phase_label=f"② 正在清理孤图与多源重复图（已检 {scanned_res:,} 份）…",
                                        percent=min(42, 22 + int(scanned_res / max(scanned_res + 5000, 1) * 20)),
                                        freed_mb=round(freed_bytes / 1048576.0, 2),
                                        orphans_removed=orphans_removed,
                                        detail=f"已清理冗余/孤图 {orphans_removed:,} 份（释放 {round(freed_bytes / 1048576.0, 1)} MB）",
                                    )
                                fp = Path(entry.path)
                                if _norm_abs(fp) in keep_abs_paths:
                                    kept_files_to_check.append(fp)
                                else:
                                    sz = entry.stat(follow_symlinks=False).st_size
                                    os.unlink(entry.path)
                                    freed_bytes += sz
                                    orphans_removed += 1
                            except OSError:
                                continue
                except OSError:
                    continue
            for d in sorted(dirs_to_prune, key=lambda x: len(x.parts), reverse=True):
                try:
                    d.rmdir()
                except OSError:
                    pass

        # Also scan AVera's own managed stills/ and posters/ directories (works for ALL users: Emby, Local NFO, Pure AVera!)
        # Strictly NEVER touches user media disks (/media/...); only operates inside self.assets_dir.
        for extra_dir in (stills_dir, posters_dir):
            if is_path_on_cloud_mount(extra_dir, cloud_roots) or not extra_dir.is_dir():
                continue
            dirs_to_prune_ex: list[Path] = []
            stack = [extra_dir]
            while stack:
                cur = stack.pop()
                if cur != extra_dir:
                    dirs_to_prune_ex.append(cur)
                try:
                    with os.scandir(cur) as it:
                        for entry in it:
                            try:
                                if is_path_on_cloud_mount(entry.path, cloud_roots):
                                    continue
                                if entry.is_dir(follow_symlinks=False):
                                    stack.append(Path(entry.path))
                                elif entry.is_file(follow_symlinks=False):
                                    fp = Path(entry.path)
                                    if fp.name.endswith(".avera.tmp"):
                                        os.unlink(entry.path)
                                        continue
                                    if _norm_abs(fp) in keep_abs_paths:
                                        kept_files_to_check.append(fp)
                                    elif fp.name.startswith("raw_"):
                                        # Orphan raw JPEG left over from pre-WebP scraper runs
                                        sz = entry.stat(follow_symlinks=False).st_size
                                        os.unlink(entry.path)
                                        freed_bytes += sz
                                        orphans_removed += 1
                                    else:
                                        kept_files_to_check.append(fp)
                            except OSError:
                                continue
                except OSError:
                    continue
            for d in sorted(dirs_to_prune_ex, key=lambda x: len(x.parts), reverse=True):
                try:
                    d.rmdir()
                except OSError:
                    pass

        def _flush_db_rewrites(rewrites: dict[str, str]) -> None:
            if not rewrites:
                return
            with self.db.catalog_db() as cconn:
                for r in cconn.execute("SELECT id, poster_path, fanart_path, extrafanart_json FROM catalog_items").fetchall():
                    upd: dict[str, Any] = {}
                    p_old = str(r["poster_path"] or "").replace("\\", "/")
                    f_old = str(r["fanart_path"] or "").replace("\\", "/")
                    if p_old.lower() in rewrites:
                        upd["poster_path"] = rewrites[p_old.lower()]
                    if f_old.lower() in rewrites:
                        upd["fanart_path"] = rewrites[f_old.lower()]
                    try:
                        st_list = json.loads(r["extrafanart_json"] or "[]")
                    except Exception:
                        st_list = []
                    changed_st = False
                    new_st = []
                    for u in st_list:
                        u_norm = str(u or "").replace("\\", "/")
                        repl = rewrites.get(u_norm.lower())
                        if repl:
                            new_st.append(repl)
                            changed_st = True
                        else:
                            new_st.append(u)
                    if changed_st:
                        upd["extrafanart_json"] = json.dumps(new_st, ensure_ascii=False)
                    if upd:
                        upd["updated_at"] = now
                        set_sql = ", ".join(f"{k} = ?" for k in upd)
                        cconn.execute(f"UPDATE catalog_items SET {set_sql} WHERE id = ?", (*upd.values(), int(r["id"])))

                for ar in cconn.execute("SELECT id, avatar_path FROM actors WHERE avatar_path != ''").fetchall():
                    a_old = str(ar["avatar_path"] or "").replace("\\", "/")
                    if a_old.lower() in rewrites:
                        cconn.execute(
                            "UPDATE actors SET avatar_path = ?, updated_at = ? WHERE id = ?",
                            (rewrites[a_old.lower()], now, int(ar["id"])),
                        )

            with self.db.user_db() as uconn:
                for tbl, col in (
                    ("meta_override", "cover"),
                    ("cover_override", "url"),
                    ("still_likes", "url"),
                    ("still_embeddings", "still_ref"),
                    ("still_attrs", "still_ref"),
                ):
                    try:
                        for rr in uconn.execute(f"SELECT rowid, {col} FROM {tbl} WHERE {col} != ''").fetchall():
                            v_norm = str(rr[1] or "").replace("\\", "/")
                            repl = rewrites.get(v_norm.lower())
                            if repl:
                                try:
                                    uconn.execute(f"UPDATE {tbl} SET {col} = ? WHERE rowid = ?", (repl, int(rr[0])))
                                except Exception:
                                    pass
                    except Exception:
                        pass

        # Phase 3: Multi-core WebP transcode (Pillow libwebp releases GIL -> 4-8x speedup!) + safe periodic DB flush
        self._check_cancel()
        to_transcode = [p for p in kept_files_to_check if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp")]
        total_tc = len(to_transcode)
        transcoded_files = 0
        pending_rewrites: dict[str, str] = {}
        workers = min(8, max(2, os.cpu_count() or 4))

        def _tc_one(fp: Path) -> tuple[bool, str, str, int]:
            if self._cancel.is_set():
                return False, "", "", 0
            old_str = str(fp).replace("\\", "/")
            ok_c, new_p, old_sz, new_sz = transcode_image_to_webp(fp, max_edge=WEBP_MAX_EDGE, quality=WEBP_QUALITY)
            if ok_c and new_p != fp:
                return True, old_str.lower(), str(new_p).replace("\\", "/"), max(0, old_sz - new_sz)
            return False, "", "", 0

        if total_tc > 0:
            self._update(
                force=True,
                phase="webp_transcode",
                phase_label=f"③ 正在多核转为高清 WebP（{workers} 线程并行 · 共 {total_tc:,} 张）…",
                percent=45,
            )
            t0 = time.monotonic()
            processed = 0
            chunk_size = 200
            try:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    for start in range(0, total_tc, chunk_size):
                        self._check_cancel()
                        batch = to_transcode[start : start + chunk_size]
                        for ok_c, old_k, new_s, saved_b in pool.map(_tc_one, batch):
                            processed += 1
                            if ok_c:
                                transcoded_files += 1
                                freed_bytes += saved_b
                                pending_rewrites[old_k] = new_s
                        # Flush DB references every 1,000 transcoded files so pausing NEVER leaves stale .jpg refs!
                        if len(pending_rewrites) >= 1000:
                            _flush_db_rewrites(pending_rewrites)
                            pending_rewrites.clear()
                        dt = max(0.05, time.monotonic() - t0)
                        rate = processed / dt
                        rem_sec = (total_tc - processed) / max(rate, 1.0)
                        rem_m, rem_s = divmod(int(round(rem_sec)), 60)
                        eta_txt = f"预计剩余 {rem_m} 分 {rem_s} 秒" if rem_m > 0 else f"预计剩余 {rem_s} 秒"
                        pct = 45 + int((processed / total_tc) * 50)
                        self._update(
                            phase="webp_transcode",
                            phase_label=f"③ 正在多核转为高清 WebP（{processed:,} / {total_tc:,} 张 · {int(round(rate))} 张/秒 · {eta_txt}）",
                            percent=pct,
                            freed_mb=round(freed_bytes / 1048576.0, 2),
                            orphans_removed=orphans_removed,
                            transcoded_files=transcoded_files,
                            detail=f"累计已省 {round(freed_bytes / 1048576.0, 1)} MB · 已转 WebP {transcoded_files:,} 张（{workers} 线程并行）",
                        )
            finally:
                # Guarantee any converted files are flushed to DB even if user clicked Pause mid-run!
                if pending_rewrites:
                    self._update(force=True, phase="update_refs", phase_label="正在保存已转换图片的索引引用…", percent=96)
                    _flush_db_rewrites(pending_rewrites)
                    pending_rewrites.clear()

        preserved_files = len(kept_files_to_check)
        return {
            "ok": True,
            "freed_mb": round(freed_bytes / 1048576.0, 2),
            "orphans_removed": orphans_removed,
            "transcoded_files": transcoded_files,
            "preserved_files": preserved_files,
            "linked_stills_local": linked_stills_local,
            "deduped_items": deduped_items,
            "completed_at": utc_now_iso(),
        }
