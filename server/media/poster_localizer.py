"""Universal poster localization engine for all AVera users.

Two-phase zero-config localization:
  1. Phase 1 (Zero extra disk usage): Rebind missing / remote / broken / temporary-cropped
     `poster_path` & `fanart_path` to existing local companion art (`*-poster.*`, `poster.*`,
     `folder.*`, `cover.*`, `*-fanart.*`) sitting beside the video file on local disks.
     Strictly read-only on user media dirs, strictly skips cloud mounts (`is_cloud_mount`)
     and `.strm` sources to avoid cloud-drive rate-limit/ban risk, and respects `locked_fields_json`.
  2. Phase 2 (Permanent offline WebP): Download remaining remote-only poster URLs (and remote
     fanart URLs when poster is empty) via AVera's SSRF-guarded, anti-hotlink Referer &
     ProxyRouter pipeline, transcode to compact WebP under `<assets_dir>/posters/`, and
     persist local paths into `catalog_items` so browsing never breaks when offline or
     when remote image hosts expire.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageOps

from server.db.connection import DatabaseManager, utc_now_iso
from server.media.image_proxy import (
    MAX_REMOTE_IMAGE_BYTES,
    _url_matches_origin_base,
    is_safe_public_url,
    referer_for_url,
)
from server.providers.local_dir import _DirSnapshot, find_companion_art_for_file

LOCALIZED_WEBP_MAX_EDGE = 1200
LOCALIZED_WEBP_QUALITY = 84


def _is_http_url(val: str) -> bool:
    return (val or "").strip().lower().startswith(("http://", "https://"))


def _local_image_exists(raw: str) -> bool:
    s = (raw or "").strip()
    if not s or _is_http_url(s):
        return False
    p = Path(s)
    if p.is_file():
        return True
    if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"):
        return p.with_suffix(".webp").is_file()
    return False


def _is_temp_crop_path(raw: str) -> bool:
    s = (raw or "").strip()
    if not s or _is_http_url(s):
        return False
    return "v3_temp_poster_" in Path(s).name


def _parse_locked_fields(raw_json: str) -> set[str]:
    try:
        vals = json.loads(raw_json or "[]")
        if isinstance(vals, list):
            return {str(v).strip().lower() for v in vals if v}
    except Exception:
        pass
    return set()


def _cloud_library_keys(db: DatabaseManager) -> set[str]:
    cloud_keys: set[str] = set()
    with db.catalog_db() as cconn:
        for row in cconn.execute("SELECT library_key, config_json FROM libraries").fetchall():
            try:
                cfg = json.loads(row["config_json"] or "{}")
            except Exception:
                cfg = {}
            if bool(cfg.get("is_cloud_mount", False)):
                cloud_keys.add(str(row["library_key"] or ""))
    return cloud_keys


def _configured_emby_bases(db: DatabaseManager) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    with db.catalog_db() as cconn:
        for lib in cconn.execute(
            "SELECT root_path, config_json FROM libraries WHERE provider IN ('emby', 'jellyfin')"
        ).fetchall():
            try:
                cfg = json.loads(lib["config_json"] or "{}")
            except Exception:
                cfg = {}
            base = str(cfg.get("base_url") or lib["root_path"] or "").rstrip("/")
            if base:
                out.append((base, str(cfg.get("api_key") or "").strip()))
    return out


def rebind_local_companion_posters(
    db: DatabaseManager,
    *,
    path_mapper: Any | None = None,
    limit: int = 0,
    rebind_fanart: bool = True,
) -> dict[str, Any]:
    """Phase 1: Fast zero-copy rebind of local companion posters/fanart sitting next to video files."""
    cloud_keys = _cloud_library_keys(db)
    with db.catalog_db() as cconn:
        rows = cconn.execute(
            """
            SELECT id, canonical_key, poster_path, fanart_path, locked_fields_json
            FROM catalog_items
            WHERE poster_path = '' OR poster_path IS NULL
               OR poster_path LIKE 'http%'
               OR poster_path LIKE '%v3_temp_poster_%'
               OR fanart_path = '' OR fanart_path IS NULL
               OR fanart_path LIKE 'http%'
            ORDER BY id ASC
            """
        ).fetchall()
        src_rows = cconn.execute(
            """
            SELECT item_id, library_key, provider, file_path, is_strm, is_online
            FROM catalog_sources
            WHERE is_online = 1 AND file_path != ''
            ORDER BY id ASC
            """
        ).fetchall()

    sources_by_item: dict[int, list[dict[str, Any]]] = {}
    for sr in src_rows:
        sources_by_item.setdefault(int(sr["item_id"]), []).append(dict(sr))

    dir_cache: dict[Path, _DirSnapshot] = {}
    updates: list[tuple[str, str, str, int]] = []
    rebound_posters = 0
    rebound_fanarts = 0
    upgraded_temp_crops = 0
    skipped_cloud = 0
    skipped_locked = 0
    checked = 0
    now = utc_now_iso()

    for r in rows:
        if limit > 0 and checked >= limit:
            break
        iid = int(r["id"])
        ck = str(r["canonical_key"] or "")
        cur_p = str(r["poster_path"] or "").strip()
        cur_f = str(r["fanart_path"] or "").strip()
        locked = _parse_locked_fields(str(r["locked_fields_json"] or "[]"))

        poster_locked = bool({"poster", "cover", "poster_path"} & locked)
        fanart_locked = bool({"fanart", "fanart_path"} & locked)

        p_is_temp = _is_temp_crop_path(cur_p)
        need_poster = (not poster_locked) and (
            not cur_p or _is_http_url(cur_p) or p_is_temp or not _local_image_exists(cur_p)
        )
        need_fanart = rebind_fanart and (not fanart_locked) and (
            not cur_f or _is_http_url(cur_f) or not _local_image_exists(cur_f)
        )
        if not need_poster and not need_fanart:
            if poster_locked or fanart_locked:
                skipped_locked += 1
            continue

        item_sources = sources_by_item.get(iid) or []
        if not item_sources:
            continue

        local_sources = [
            s
            for s in item_sources
            if not int(s.get("is_strm") or 0)
            and str(s.get("provider") or "") != "strm"
            and str(s.get("library_key") or "") not in cloud_keys
        ]
        if not local_sources:
            skipped_cloud += 1
            continue

        checked += 1
        found_poster = ""
        found_fanart = ""
        for src in local_sources:
            raw_fp = str(src.get("file_path") or "").strip()
            if not raw_fp:
                continue
            mapped_fp = path_mapper.to_local(raw_fp) if path_mapper is not None else raw_fp
            vp = Path(mapped_fp)
            cand_p, cand_f, _stills = find_companion_art_for_file(vp, canonical_key=ck, dir_cache=dir_cache)
            if cand_p and not found_poster:
                found_poster = cand_p
            if cand_f and not found_fanart:
                found_fanart = cand_f
            if (not need_poster or found_poster) and (not need_fanart or found_fanart):
                break

        new_p = cur_p
        new_f = cur_f
        changed = False
        if need_poster and found_poster and found_poster != cur_p:
            new_p = found_poster
            rebound_posters += 1
            if p_is_temp:
                upgraded_temp_crops += 1
            changed = True
        if need_fanart and found_fanart and found_fanart != cur_f:
            new_f = found_fanart
            rebound_fanarts += 1
            changed = True
        if changed:
            updates.append((new_p, new_f, now, iid))

    if updates:
        for offset in range(0, len(updates), 100):
            chunk = updates[offset : offset + 100]
            with db.catalog_db() as cconn:
                cconn.executemany(
                    "UPDATE catalog_items SET poster_path = ?, fanart_path = ?, updated_at = ? WHERE id = ?",
                    chunk,
                )

    return {
        "ok": True,
        "checked": checked,
        "rebound_local_posters": rebound_posters,
        "rebound_local_fanarts": rebound_fanarts,
        "upgraded_temp_crops": upgraded_temp_crops,
        "skipped_cloud": skipped_cloud,
        "skipped_locked": skipped_locked,
    }


def _fetch_remote_bytes_safe(
    url: str,
    *,
    assets_dir: Path,
    proxy_router: Any | None = None,
    emby_bases: tuple[tuple[str, str], ...] = (),
    timeout: float = 15.0,
) -> bytes | None:
    """Download remote image bytes safely using SSRF guard (Fake-IP aware), Referer & ProxyRouter."""
    allowed_bases = tuple(b for b, _k in emby_bases)
    ok, _reason = is_safe_public_url(url, allowed_internal_bases=allowed_bases)
    if not ok:
        return None

    # Reuse already-cached bytes from img_proxy_cache if present (zero redundant network traffic)
    cache_dir = assets_dir / "img_proxy_cache"
    if cache_dir.is_dir():
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        for ext in (".jpg", ".webp", ".png", ".gif", ".avif"):
            cand = cache_dir / f"p_{digest}{ext}"
            if cand.is_file() and cand.stat().st_size > 32:
                try:
                    return cand.read_bytes()
                except OSError:
                    pass

    base_headers: dict[str, str] = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
        ),
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    current_url = url
    for _hop in range(4):
        headers = dict(base_headers)
        channel = "scraper_proxy"
        for base, api_key in emby_bases:
            if _url_matches_origin_base(current_url, base):
                if api_key:
                    headers["X-Emby-Token"] = api_key
                channel = "local_direct"
                break
        if channel != "local_direct":
            ref = referer_for_url(current_url)
            if ref:
                headers["Referer"] = ref

        proxy: str | None = None
        if proxy_router is not None:
            _ch, proxy = proxy_router.resolve(current_url, channel=channel)

        ok_hop, _reason_hop = is_safe_public_url(
            current_url,
            allowed_internal_bases=allowed_bases,
            fail_closed_on_dns=not bool(proxy),
        )
        if not ok_hop:
            return None

        client_kwargs: dict[str, Any] = {
            "timeout": timeout,
            "follow_redirects": False,
            "trust_env": False,
        }
        if proxy:
            client_kwargs["proxy"] = proxy
        try:
            with httpx.Client(**client_kwargs) as client:
                with client.stream("GET", current_url, headers=headers) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location", "").strip()
                        if not loc:
                            return None
                        nxt = urllib.parse.urljoin(current_url, loc)
                        ok_nxt, _ = is_safe_public_url(nxt, allowed_internal_bases=allowed_bases)
                        if not ok_nxt:
                            return None
                        current_url = nxt
                        continue
                    if resp.status_code != 200:
                        return None
                    buf = bytearray()
                    for chunk in resp.iter_bytes():
                        buf.extend(chunk)
                        if len(buf) > MAX_REMOTE_IMAGE_BYTES:
                            return None
                    if len(buf) < 64:
                        return None
                    return bytes(buf)
        except Exception:
            return None
    return None


def _persist_image_bytes_as_webp(
    raw_bytes: bytes,
    *,
    dst_path: Path,
    max_edge: int = LOCALIZED_WEBP_MAX_EDGE,
    quality: int = LOCALIZED_WEBP_QUALITY,
) -> tuple[Path | None, int, int, int]:
    """Validate image bytes (JPEG/PNG/WebP/BMP/GIF), transcode atomically to compact WebP, and return (path, w, h, size_bytes)."""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_webp = dst_path.with_name(f".{dst_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            try:
                orient = im.getexif().get(274, 1)
                if orient != 1:
                    im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            w, h = im.size
            if w < 16 or h < 16:
                return None, 0, 0, 0
            if max(w, h) > max_edge:
                scale = max_edge / float(max(w, h))
                im = im.resize(
                    (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                    Image.Resampling.LANCZOS,
                )
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            im.save(tmp_webp, format="WEBP", quality=quality, method=2)
        if not tmp_webp.is_file() or tmp_webp.stat().st_size <= 32:
            tmp_webp.unlink(missing_ok=True)
            return None, 0, 0, 0
        os.replace(tmp_webp, dst_path)
        return dst_path, w, h, int(dst_path.stat().st_size)
    except Exception:
        return None, 0, 0, 0
    finally:
        tmp_webp.unlink(missing_ok=True)


def localize_remote_posters(
    db: DatabaseManager,
    assets_dir: Path,
    *,
    proxy_router: Any | None = None,
    limit: int = 0,
    max_workers: int = 6,
    smart_crop_landscape: bool = True,
    include_all_remote_fanart: bool = False,
) -> dict[str, Any]:
    """Phase 2: Persist remaining remote-only poster/fanart URLs to permanent local WebP under assets/posters."""
    posters_dir = Path(assets_dir) / "posters"
    posters_dir.mkdir(parents=True, exist_ok=True)
    emby_bases = tuple(_configured_emby_bases(db))

    with db.catalog_db() as cconn:
        if include_all_remote_fanart:
            sql = """
                SELECT id, canonical_key, content_type, poster_path, fanart_path, locked_fields_json
                FROM catalog_items
                WHERE poster_path LIKE 'http%'
                   OR fanart_path LIKE 'http%'
                ORDER BY CASE WHEN poster_path = '' OR poster_path IS NULL OR poster_path LIKE 'http%' THEN 0 ELSE 1 END, id ASC
            """
        else:
            sql = """
                SELECT id, canonical_key, content_type, poster_path, fanart_path, locked_fields_json
                FROM catalog_items
                WHERE poster_path LIKE 'http%'
                   OR ((poster_path = '' OR poster_path IS NULL) AND fanart_path LIKE 'http%')
                ORDER BY id ASC
            """
        rows = [dict(r) for r in cconn.execute(sql).fetchall()]

    if limit > 0:
        rows = rows[:limit]

    if not rows:
        return {
            "ok": True,
            "candidates": 0,
            "localized_remote_posters": 0,
            "localized_remote_fanarts": 0,
            "failed_remote": 0,
            "failed_samples": [],
            "skipped_locked": 0,
            "bytes_written": 0,
        }

    def _process_one(row: dict[str, Any]) -> dict[str, Any]:
        iid = int(row["id"])
        ck = str(row["canonical_key"] or "")
        ct = str(row["content_type"] or "").strip().lower()
        cur_p = str(row["poster_path"] or "").strip()
        cur_f = str(row["fanart_path"] or "").strip()
        locked = _parse_locked_fields(str(row["locked_fields_json"] or "[]"))
        poster_locked = bool({"poster", "cover", "poster_path"} & locked)
        fanart_locked = bool({"fanart", "fanart_path"} & locked)

        new_p = cur_p
        new_f = cur_f
        localized_p = False
        localized_f = False
        bytes_written = 0
        failed_url = ""

        # Case 1: poster_path itself is a remote URL -> persist directly as loc_poster_<hash>.webp
        if _is_http_url(cur_p) and not poster_locked:
            digest = hashlib.sha256(cur_p.encode("utf-8")).hexdigest()[:20]
            dst = posters_dir / f"loc_poster_{digest}.webp"
            if dst.is_file() and dst.stat().st_size > 32:
                new_p = str(dst).replace("\\", "/")
                localized_p = True
            else:
                raw = _fetch_remote_bytes_safe(
                    cur_p, assets_dir=Path(assets_dir), proxy_router=proxy_router, emby_bases=emby_bases
                )
                if raw:
                    saved, _w, _h, sz = _persist_image_bytes_as_webp(raw, dst_path=dst)
                    if saved is not None:
                        new_p = str(saved).replace("\\", "/")
                        localized_p = True
                        bytes_written += sz
                    else:
                        failed_url = cur_p
                else:
                    failed_url = cur_p

        # Case 2: fanart_path is a remote URL (and either poster was empty or fanart localization requested)
        need_fanart_dl = _is_http_url(cur_f) and (
            (not cur_p and not poster_locked) or (include_all_remote_fanart and not fanart_locked)
        )
        if need_fanart_dl:
            digest_f = hashlib.sha256(cur_f.encode("utf-8")).hexdigest()[:20]
            dst_f = posters_dir / f"loc_fanart_{digest_f}.webp"
            saved_f: Path | None = None
            w_f = 0
            h_f = 0
            if dst_f.is_file() and dst_f.stat().st_size > 32:
                saved_f = dst_f
                try:
                    with Image.open(dst_f) as im:
                        w_f, h_f = im.size
                except Exception:
                    w_f, h_f = 0, 0
            else:
                raw_f = _fetch_remote_bytes_safe(
                    cur_f, assets_dir=Path(assets_dir), proxy_router=proxy_router, emby_bases=emby_bases
                )
                if raw_f:
                    saved_f, w_f, h_f, sz_f = _persist_image_bytes_as_webp(raw_f, dst_path=dst_f)
                    if saved_f is not None:
                        bytes_written += sz_f
                if saved_f is None and not failed_url:
                    failed_url = cur_f

            if saved_f is not None:
                local_f_str = str(saved_f).replace("\\", "/")
                if not fanart_locked:
                    new_f = local_f_str
                    localized_f = True
                if not new_p and not poster_locked:
                    chosen_p = local_f_str
                    if smart_crop_landscape and w_f > 0 and h_f > 0 and w_f > h_f * 1.15:
                        try:
                            from server.scraper.cropper import smart_crop_poster

                            cres = smart_crop_poster(
                                saved_f,
                                posters_dir,
                                filename_prefix="v3_temp_poster_",
                                allow_dvd_spine_lock=(ct in ("", "jav")),
                            )
                            cp = Path(str(cres.get("output_path") or ""))
                            if cp.is_file() and cp.stat().st_size > 32:
                                chosen_p = str(cp).replace("\\", "/")
                                bytes_written += cp.stat().st_size
                        except Exception:
                            pass
                    new_p = chosen_p
                    localized_p = True

        return {
            "id": iid,
            "canonical_key": ck,
            "new_p": new_p,
            "new_f": new_f,
            "changed": (new_p != cur_p) or (new_f != cur_f),
            "localized_p": localized_p,
            "localized_f": localized_f,
            "bytes_written": bytes_written,
            "failed_url": failed_url if not (localized_p or localized_f) else "",
            "skipped_locked": poster_locked and fanart_locked,
        }

    workers = max(1, min(int(max_workers or 4), 8, len(rows)))
    if workers == 1:
        results = [_process_one(r) for r in rows]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_process_one, rows))

    now = utc_now_iso()
    db_updates: list[tuple[str, str, str, int]] = []
    localized_p_n = 0
    localized_f_n = 0
    failed_n = 0
    skipped_locked = 0
    total_bytes = 0
    failed_samples: list[dict[str, str]] = []

    for res in results:
        if res["skipped_locked"]:
            skipped_locked += 1
            continue
        if res["changed"]:
            db_updates.append((res["new_p"], res["new_f"], now, int(res["id"])))
        if res["localized_p"]:
            localized_p_n += 1
        if res["localized_f"]:
            localized_f_n += 1
        total_bytes += int(res["bytes_written"] or 0)
        if res["failed_url"]:
            failed_n += 1
            if len(failed_samples) < 12:
                failed_samples.append({"canonical_key": res["canonical_key"], "url": res["failed_url"]})

    if db_updates:
        for offset in range(0, len(db_updates), 100):
            chunk = db_updates[offset : offset + 100]
            with db.catalog_db() as cconn:
                cconn.executemany(
                    "UPDATE catalog_items SET poster_path = ?, fanart_path = ?, updated_at = ? WHERE id = ?",
                    chunk,
                )

    return {
        "ok": True,
        "candidates": len(rows),
        "localized_remote_posters": localized_p_n,
        "localized_remote_fanarts": localized_f_n,
        "failed_remote": failed_n,
        "failed_samples": failed_samples,
        "skipped_locked": skipped_locked,
        "bytes_written": total_bytes,
    }


def localize_all_posters(
    db: DatabaseManager,
    assets_dir: Path,
    *,
    path_mapper: Any | None = None,
    proxy_router: Any | None = None,
    rebind_limit: int = 0,
    remote_limit: int = 0,
    max_workers: int = 6,
    smart_crop_landscape: bool = True,
    include_all_remote_fanart: bool = False,
) -> dict[str, Any]:
    """Run Phase 1 (zero-copy local rebind) + Phase 2 (remote URL -> permanent local WebP) with full reconciliation."""
    p1 = rebind_local_companion_posters(db, path_mapper=path_mapper, limit=rebind_limit)
    p2 = localize_remote_posters(
        db,
        assets_dir,
        proxy_router=proxy_router,
        limit=remote_limit,
        max_workers=max_workers,
        smart_crop_landscape=smart_crop_landscape,
        include_all_remote_fanart=include_all_remote_fanart,
    )
    with db.catalog_db() as cconn:
        remaining_remote = int(
            cconn.execute(
                """
                SELECT COUNT(*) FROM catalog_items
                WHERE poster_path LIKE 'http%'
                   OR ((poster_path = '' OR poster_path IS NULL) AND fanart_path LIKE 'http%')
                """
            ).fetchone()[0]
        )
        local_posters = int(
            cconn.execute(
                "SELECT COUNT(*) FROM catalog_items WHERE poster_path != '' AND poster_path NOT LIKE 'http%'"
            ).fetchone()[0]
        )
        total_items = int(cconn.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0])

    return {
        "ok": True,
        "phase1_local_rebind": p1,
        "phase2_remote_localize": p2,
        "rebound_local_posters": p1["rebound_local_posters"],
        "rebound_local_fanarts": p1["rebound_local_fanarts"],
        "upgraded_temp_crops": p1["upgraded_temp_crops"],
        "localized_remote_posters": p2["localized_remote_posters"],
        "localized_remote_fanarts": p2["localized_remote_fanarts"],
        "failed_remote": p2["failed_remote"],
        "failed_samples": p2["failed_samples"],
        "bytes_written": p2["bytes_written"],
        "local_posters_total": local_posters,
        "remaining_remote_posters": remaining_remote,
        "total_items": total_items,
    }
