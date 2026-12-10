"""Legacy Amane (amane.db) read-only bridge provider.

Directly inherits the WAL-safe read-only -> retry -> immutable fallback pattern from
legacy amane-user/core/db.py so live upstream WAL checkpoints never cause 500s.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from server.config import PathMapper
from server.db.canonical import normalize_number, parse_media_identity
from server.db.connection import DatabaseManager, utc_now_iso
from server.media.cloud_guard import looks_like_cloud_mount
from server.providers.base import canonical_source_path, upsert_catalog_item, upsert_catalog_source


def _copy_legacy_sqlite_snapshot(db_path: Path, snap_dir: Path) -> Path:
    """Copy a legacy SQLite DB + sibling -wal/-shm into a writable temp dir (zero writes to :ro source)."""
    dst_db = snap_dir / db_path.name
    shutil.copy2(db_path, dst_db)
    for suffix in ("-wal", "-shm"):
        sidecar = db_path.parent / f"{db_path.name}{suffix}"
        if sidecar.is_file():
            try:
                shutil.copy2(sidecar, snap_dir / sidecar.name)
            except OSError:
                pass
    return dst_db


@contextmanager
def open_legacy_ro(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open legacy SQLite DB strictly read-only, resilient to :ro mounts & active WAL mode.

    Strategy:
      1. If a sibling `-wal` exists OR opening `file:...?mode=ro` fails (e.g., `:ro` mount
         without `-shm` on a WAL-mode `user.db`), copy db + `-wal`/`-shm` into a private
         writable temp snapshot directory so SQLite replays `-wal` completely with zero writes
         to the `:ro` mount and zero `unable to open database file` / `immutable=1` staleness.
      2. If temp snapshot copy fails (e.g. disk full), fall back cleanly to `mode=ro&immutable=1`.
    """
    p = Path(db_path).resolve()
    conn: sqlite3.Connection | None = None
    tmp_ctx: tempfile.TemporaryDirectory[str] | None = None

    has_wal = (p.parent / f"{p.name}-wal").is_file()
    if not has_wal:
        uri_ro = f"{p.as_uri()}?mode=ro"
        for attempt in range(2):
            try:
                conn = sqlite3.connect(uri_ro, uri=True, timeout=10)
                conn.row_factory = sqlite3.Row
                conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                break
            except sqlite3.DatabaseError:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    conn = None
                if attempt == 0:
                    time.sleep(0.05)

    if conn is None:
        # WAL-safe temp snapshot copy: handles both active -wal and :ro mounts missing -shm!
        try:
            tmp_ctx = tempfile.TemporaryDirectory(prefix="avera_legacy_snap_")
            snap_db = _copy_legacy_sqlite_snapshot(p, Path(tmp_ctx.name))
            conn = sqlite3.connect(str(snap_db), timeout=10)
            conn.row_factory = sqlite3.Row
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        except Exception:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None
            if tmp_ctx is not None:
                tmp_ctx.cleanup()
                tmp_ctx = None

    if conn is None:
        conn = sqlite3.connect(f"{p.as_uri()}?mode=ro&immutable=1", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row

    try:
        yield conn
    finally:
        try:
            conn.close()
        finally:
            if tmp_ctx is not None:
                tmp_ctx.cleanup()


def _json_list(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    try:
        val = json.loads(str(raw))
        return [str(x) for x in val if x] if isinstance(val, list) else []
    except Exception:
        return []


def _json_dict(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        val = json.loads(str(raw))
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def _pick_first_url(raw: Any) -> str:
    d = _json_dict(raw)
    for v in d.values():
        if isinstance(v, str) and v:
            return v
        if isinstance(v, list) and v:
            return str(v[0])
    if isinstance(raw, str) and (raw.startswith("http") or raw.startswith("/")):
        return raw
    return ""


def _flatten_extrafanart(raw: Any) -> list[str]:
    d = _json_dict(raw)
    urls: list[str] = []
    for v in d.values():
        for u in _json_list(v):
            if u not in urls:
                urls.append(u)
    return urls


class LegacyAmaneProvider:
    def __init__(self, db: DatabaseManager, path_mapper: PathMapper | None = None) -> None:
        self.db = db
        self.path_mapper = path_mapper or PathMapper()

    def import_catalog(
        self,
        amane_db_path: Path,
        *,
        library_key: str = "legacy-amane",
        limit: int = 0,
        promote_to_native: bool = True,
        progress_cb: Any = None,
        cancel_check: Any = None,
    ) -> dict[str, Any]:
        """Read legacy amane.db strictly read-only and absorb into catalog.db.

        In default native promotion mode (`promote_to_native=True`):
          1. Reads legacy `libraries` 1:1, maps paths via PathMapper, and creates matching
             native `local` / `strm` libraries in AVera's `libraries` table.
          2. Writes each file as native `provider="local"` (or `"strm"` for `.strm`) with
             canonicalized `file_path` and identical `external_id`, so future LocalDirProvider
             scans on the same directories hit the exact same source row with ZERO duplicates.
        """
        if not amane_db_path.is_file():
            raise FileNotFoundError(f"Legacy amane.db not found: {amane_db_path}")

        now = utc_now_iso()
        id_to_ck: dict[int, str] = {}
        items_imported = 0
        sources_imported = 0
        comments_imported = 0

        with open_legacy_ro(amane_db_path) as lconn:
            tables = {
                r[0] for r in lconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "metadata" not in tables:
                raise ValueError("Legacy database does not contain 'metadata' table")

            sql = "SELECT * FROM metadata ORDER BY id"
            if limit > 0:
                sql += f" LIMIT {int(limit)}"
            meta_rows = lconn.execute(sql).fetchall()
            meta_cols = set(meta_rows[0].keys()) if meta_rows else set()

            legacy_libs: list[sqlite3.Row] = []
            if "libraries" in tables:
                legacy_libs = lconn.execute("SELECT * FROM libraries ORDER BY id").fetchall()

            media_by_mid: dict[int, list[sqlite3.Row]] = {}
            lib_file_stats: dict[int, list[int]] = {}  # legacy_lib_id -> [total_files, strm_files]
            if "media_files" in tables:
                for mf in lconn.execute("SELECT * FROM media_files WHERE metadata_id IS NOT NULL"):
                    media_by_mid.setdefault(int(mf["metadata_id"]), []).append(mf)
                    mf_cols_tmp = set(mf.keys())
                    lid_raw = mf["library_id"] if "library_id" in mf_cols_tmp else None
                    if lid_raw is not None:
                        st = lib_file_stats.setdefault(int(lid_raw), [0, 0])
                        st[0] += 1
                        if str(mf["path"] or "").strip().lower().endswith(".strm"):
                            st[1] += 1

            comments_by_mid: dict[int, list[sqlite3.Row]] = {}
            if "comments" in tables:
                for cm in lconn.execute("SELECT * FROM comments"):
                    comments_by_mid.setdefault(int(cm["metadata_id"]), []).append(cm)

        legacy_lib_map: dict[int, dict[str, Any]] = {}
        created_libraries: list[dict[str, Any]] = []

        with self.db.catalog_db() as cconn:
            # 1:1 preserve legacy multi-library grouping as native local/strm libraries
            existing_by_root: dict[str, str] = {}
            for erow in cconn.execute("SELECT library_key, root_path, provider FROM libraries"):
                norm_existing = canonical_source_path(erow["root_path"])
                if norm_existing and erow["provider"] in ("local", "strm"):
                    existing_by_root[norm_existing] = str(erow["library_key"])

            for lrow in legacy_libs:
                lcols = set(lrow.keys())
                lid = int(lrow["id"])
                lname = str(lrow["name"] or "").strip() if "name" in lcols else ""
                if not lname:
                    lname = f"媒体库 {lid}"
                raw_root = str(lrow["path"] or "").strip() if "path" in lcols else ""
                mapped_root = canonical_source_path(self.path_mapper.to_local(raw_root)) if raw_root else ""
                link_mode = str(lrow["link_mode"] or "").strip().upper() if "link_mode" in lcols else ""

                total_f, strm_f = lib_file_stats.get(lid, [0, 0])
                if total_f > 0:
                    lib_provider = "strm" if (strm_f * 2 >= total_f) else "local"
                else:
                    lib_provider = "strm" if link_mode == "STRM" else "local"

                target_key = existing_by_root.get(mapped_root) if mapped_root else None
                if not target_key:
                    target_key = f"lib-{lid}"

                is_cloud = lib_provider == "strm" or looks_like_cloud_mount(lname, mapped_root or raw_root)
                cfg_payload = json.dumps(
                    {
                        "migrated_from_legacy_library_id": lid,
                        "legacy_root_path": raw_root,
                        "is_cloud_mount": is_cloud,
                    },
                    ensure_ascii=False,
                )
                cconn.execute(
                    "INSERT INTO libraries(library_key, name, provider, root_path, read_only, writeback_enabled, config_json, created_at, updated_at) "
                    "VALUES(?,?,?,?,1,0,?,?,?) "
                    "ON CONFLICT(library_key) DO UPDATE SET "
                    "name=excluded.name, provider=excluded.provider, "
                    "root_path=CASE WHEN excluded.root_path != '' THEN excluded.root_path ELSE libraries.root_path END, "
                    "updated_at=excluded.updated_at",
                    (target_key, lname, lib_provider, mapped_root, cfg_payload, now, now),
                )
                if mapped_root:
                    existing_by_root[mapped_root] = target_key
                info = {
                    "legacy_id": lid,
                    "library_key": target_key,
                    "name": lname,
                    "provider": lib_provider,
                    "root_path": mapped_root,
                }
                legacy_lib_map[lid] = info
                created_libraries.append(info)

            total_meta = len(meta_rows)
            for r in meta_rows:
                if callable(cancel_check) and (items_imported % 100 == 0):
                    cancel_check()
                mid = int(r["id"])
                raw_num = str(r["number"] or "").strip() if "number" in meta_cols else ""
                ck = normalize_number(raw_num) if raw_num else f"LEGACY-ID-{mid}"
                id_to_ck[mid] = ck

                poster = _pick_first_url(r["poster_urls"]) if "poster_urls" in meta_cols else ""
                fanart = _pick_first_url(r["thumb_urls"]) if "thumb_urls" in meta_cols else ""
                stills = _flatten_extrafanart(r["extrafanart_urls"]) if "extrafanart_urls" in meta_cols else []
                scores = _json_dict(r["scores"]) if "scores" in meta_cols else {}
                runtime = int(r["runtime"] or 0) if "runtime" in meta_cols else 0
                runtime_sec = runtime * 60 if 0 < runtime < 600 else runtime

                item_id = upsert_catalog_item(
                    cconn,
                    canonical_key=ck,
                    number=raw_num or ck,
                    title=str(r["title"] or "") if "title" in meta_cols else "",
                    plot=str(r["plot"] or "") if "plot" in meta_cols else "",
                    actors=_json_list(r["actors"]) if "actors" in meta_cols else [],
                    tags=_json_list(r["tags"]) if "tags" in meta_cols else [],
                    studio=str(r["studio"] or "") if "studio" in meta_cols else "",
                    series=str(r["series"] or "") if "series" in meta_cols else "",
                    publisher=str(r["publisher"] or "") if "publisher" in meta_cols else "",
                    director=str(r["director"] or "") if "director" in meta_cols else "",
                    release_date=str(r["release"] or "") if "release" in meta_cols else "",
                    runtime_sec=runtime_sec,
                    content_type=str(r["content_type"] or "") if "content_type" in meta_cols else "",
                    poster_path=poster,
                    fanart_path=fanart,
                    extrafanart=stills,
                    scores=scores,
                    legacy_metadata_id=mid,
                )
                items_imported += 1
                if items_imported % 500 == 0:
                    cconn.commit()
                if callable(progress_cb) and (items_imported == 1 or items_imported % 150 == 0 or items_imported == total_meta):
                    progress_cb(items_imported, total_meta)

                # Store raw snapshot in scrape_raw_cache for 0-network re-normalization
                raw_snap = {k: r[k] for k in r.keys()}
                cconn.execute(
                    "INSERT OR REPLACE INTO scrape_raw_cache(source_id, canonical_key, payload_json, fetched_at) "
                    "VALUES('legacy_amane', ?, ?, ?)",
                    (ck, json.dumps(raw_snap, ensure_ascii=False), now),
                )

                for mf in media_by_mid.get(mid, []):
                    mf_cols = set(mf.keys())
                    raw_path = str(mf["path"] or "")
                    mapped_path = canonical_source_path(self.path_mapper.to_local(raw_path))
                    is_strm = mapped_path.lower().endswith(".strm")
                    ident = parse_media_identity(mapped_path or raw_path, explicit_number=raw_num)
                    vtags = list(ident.version_tags)
                    mosaic = str(mf["mosaic"] or "").upper() if "mosaic" in mf_cols else ""
                    if mosaic == "UNCENSORED" and "无码" not in vtags:
                        vtags.append("无码")
                    elif mosaic == "CRACKED" and "破解" not in vtags:
                        vtags.append("破解")
                    elif mosaic == "LEAKED" and "无码流出" not in vtags:
                        vtags.append("无码流出")
                    has_sub = bool(
                        (mf["has_subtitle_in_name"] if "has_subtitle_in_name" in mf_cols else 0)
                        or (mf["has_external_subtitle"] if "has_external_subtitle" in mf_cols else 0)
                    )
                    if has_sub and "中字" not in vtags:
                        vtags.append("中字")

                    mf_lib_id = mf["library_id"] if "library_id" in mf_cols else None
                    resolved_lib_key = library_key
                    if mf_lib_id is not None and int(mf_lib_id) in legacy_lib_map:
                        resolved_lib_key = legacy_lib_map[int(mf_lib_id)]["library_key"]

                    if promote_to_native:
                        src_provider = "strm" if is_strm else "local"
                        src_external_id = mapped_path or f"legacy-mf-{mf['id']}"
                        # Upgrade/clean any older pre-promotion legacy_amane stub pointing to the same file
                        if mapped_path:
                            cconn.execute(
                                "DELETE FROM catalog_sources WHERE provider = 'legacy_amane' "
                                "AND (file_path = ? OR file_path = ? OR external_id = ?)",
                                (mapped_path, raw_path, str(mf["id"])),
                            )
                    else:
                        src_provider = "legacy_amane"
                        src_external_id = str(mf["id"])

                    upsert_catalog_source(
                        cconn,
                        item_id=item_id,
                        provider=src_provider,
                        external_id=src_external_id,
                        library_key=resolved_lib_key,
                        file_path=mapped_path,
                        is_online=True,
                        is_strm=is_strm,
                        disc_part=ident.disc_part,
                        file_size=int(mf["size"] or 0) if "size" in mf_cols else 0,
                        duration_sec=int(mf["duration"] or 0) if "duration" in mf_cols else 0,
                        version_tags=vtags,
                        media_info={
                            "definition": str(mf["definition"] or "") if "definition" in mf_cols else "",
                            "mosaic": mosaic,
                            "legacy_library_id": mf_lib_id,
                        },
                        has_external_sub=has_sub,
                    )
                    sources_imported += 1

                for cm in comments_by_mid.get(mid, []):
                    body = str(cm["body"] or "").strip()
                    if not body:
                        continue
                    dup = cconn.execute(
                        "SELECT 1 FROM catalog_comments WHERE canonical_key = ? AND source = 'legacy_amane' AND body = ? LIMIT 1",
                        (ck, body),
                    ).fetchone()
                    if dup:
                        continue
                    cconn.execute(
                        "INSERT INTO catalog_comments(canonical_key, source, body, created_at, updated_at) "
                        "VALUES(?, 'legacy_amane', ?, ?, ?)",
                        (
                            ck,
                            body,
                            str(cm["created_at"] or now),
                            str(cm["updated_at"] or now),
                        ),
                    )
                    comments_imported += 1

        return {
            "ok": True,
            "items_imported": items_imported,
            "sources_imported": sources_imported,
            "comments_imported": comments_imported,
            "libraries_created": len(created_libraries),
            "libraries": created_libraries,
            "promoted_to_native": promote_to_native,
            "id_to_canonical_key": id_to_ck,
        }
