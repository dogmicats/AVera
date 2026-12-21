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


def _all_urls(raw: Any) -> list[str]:
    """Extract ordered URL/path candidates from JSON list, JSON dict, or raw string."""
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if x and str(x).strip()]
    if isinstance(raw, dict):
        out: list[str] = []
        for v in raw.values():
            if isinstance(v, str) and v.strip():
                out.append(v.strip())
            elif isinstance(v, list):
                out.extend(str(x).strip() for x in v if x and str(x).strip())
        return out
    s = str(raw).strip()
    if not s:
        return []
    if s[0] in "[{":
        try:
            parsed = json.loads(s)
            return _all_urls(parsed)
        except Exception:
            pass
    if s.startswith(("http://", "https://", "/")):
        return [s]
    return []


def _pick_first_url(raw: Any) -> str:
    urls = _all_urls(raw)
    if not urls:
        return ""
    # Prefer local /api/resources/ or local paths or https:// over plain http://
    for u in urls:
        if u.startswith("/api/resources/") or u.startswith("/media") or u.startswith("https://"):
            return u
    return urls[0]


def _flatten_extrafanart(raw: Any) -> list[str]:
    """Select ALL unique stills from the single best source (no count cap, no 3x multi-site duplication)."""
    from server.media.media_optimizer import pick_single_best_stills

    return pick_single_best_stills(raw)


def _resolve_legacy_image_ref(
    raw_ref: str,
    *,
    assets_dir: Path | None,
    stem_to_rel: dict[str, str],
    url_to_rel: dict[str, str],
    referenced_rels: set[str],
    prefer_local_for_http: bool = False,
) -> str:
    """Resolve legacy `/api/resources/<hash>` (and optionally cached http URLs) into AVera local asset paths."""
    u = (raw_ref or "").strip()
    if not u:
        return ""
    if "/api/resources/" in u:
        stem = u.split("/api/resources/")[-1].strip("/").split("?")[0]
        if stem:
            rel = stem_to_rel.get(stem)
            if not rel:
                ext = "" if "." in stem else ".jpg"
                prefix = stem[:2] if len(stem) >= 2 else "00"
                rel = f"{prefix}/{stem}{ext}"
            referenced_rels.add(rel)
            if assets_dir is not None:
                return str((assets_dir / "resources" / rel)).replace("\\", "/")
            return f"resources/{rel}"
    if prefer_local_for_http and u in url_to_rel:
        rel = url_to_rel[u]
        referenced_rels.add(rel)
        if assets_dir is not None:
            return str((assets_dir / "resources" / rel)).replace("\\", "/")
    return u


def _load_legacy_resource_maps(lconn: sqlite3.Connection, tables: set[str]) -> tuple[dict[str, str], dict[str, str]]:
    stem_to_rel: dict[str, str] = {}
    url_to_rel: dict[str, str] = {}
    if "resources" not in tables:
        return stem_to_rel, url_to_rel
    try:
        cols = {r[1] for r in lconn.execute("PRAGMA table_info(resources)").fetchall()}
        if "file_path" not in cols:
            return stem_to_rel, url_to_rel
        has_url = "url" in cols
        sql = "SELECT url, file_path FROM resources WHERE file_path IS NOT NULL AND file_path != ''" if has_url else "SELECT '' AS url, file_path FROM resources WHERE file_path IS NOT NULL AND file_path != ''"
        for rr in lconn.execute(sql):
            fp = str(rr["file_path"] or "").strip().replace("\\", "/").lstrip("/")
            if not fp:
                continue
            stem = Path(fp).stem
            if stem and stem not in stem_to_rel:
                stem_to_rel[stem] = fp
            if has_url:
                u = str(rr["url"] or "").strip()
                if u and not u.startswith("derived:") and u not in url_to_rel:
                    url_to_rel[u] = fp
    except Exception:
        pass
    return stem_to_rel, url_to_rel


class LegacyAmaneProvider:
    def __init__(
        self,
        db: DatabaseManager,
        path_mapper: PathMapper | None = None,
        assets_dir: Path | None = None,
    ) -> None:
        self.db = db
        self.path_mapper = path_mapper or PathMapper()
        self.assets_dir = Path(assets_dir) if assets_dir is not None else None

    def _sync_legacy_actors(
        self,
        lconn: sqlite3.Connection,
        cconn: sqlite3.Connection,
        tables: set[str],
        stem_to_rel: dict[str, str],
        url_to_rel: dict[str, str],
        referenced_rels: set[str],
        now: str,
    ) -> int:
        """Import full actor profiles (gender, birthday, avatar, aliases, BWH/bio/provider_ids) from legacy amane.db."""
        if "actors" not in tables:
            return 0
        acols = {r[1] for r in lconn.execute("PRAGMA table_info(actors)").fetchall()}
        if "name" not in acols:
            return 0

        aliases_by_aid: dict[int, list[str]] = {}
        if "actor_aliases" in tables:
            try:
                aacols = {r[1] for r in lconn.execute("PRAGMA table_info(actor_aliases)").fetchall()}
                al_col = "alias" if "alias" in aacols else ("name" if "name" in aacols else "")
                if al_col and "actor_id" in aacols:
                    for ar in lconn.execute(f"SELECT actor_id, {al_col} AS al FROM actor_aliases"):
                        if ar["al"]:
                            aliases_by_aid.setdefault(int(ar["actor_id"]), []).append(str(ar["al"]).strip())
            except (sqlite3.Error, ValueError, TypeError):
                # Import of the other profiles is still useful, but an incomplete
                # alias list cannot be taken as proof of identity.
                aliases_by_aid.clear()

        from server.db import actor_identity as identity
        from server.domains.actor_merge import profile_mismatch

        indexed = identity.available(cconn)
        synced = 0
        for ar in lconn.execute("SELECT * FROM actors"):
            name = str(ar["name"] or "").strip()
            if not name:
                continue
            aid = int(ar["id"]) if "id" in acols else 0
            raw_gender = str(ar["gender"] or "").strip().lower() if "gender" in acols else ""
            if raw_gender in ("male", "m", "男"):
                gender = "male"
            elif raw_gender in ("female", "f", "女"):
                gender = "female"
            elif raw_gender in ("unknown", "other", ""):
                gender = "unknown" if raw_gender else "female"
            else:
                gender = raw_gender

            birthday = str(ar["birthday"] or "").strip() if "birthday" in acols else ""
            raw_avatar = _pick_first_url(ar["image_urls"]) if "image_urls" in acols else ""
            avatar_path = _resolve_legacy_image_ref(
                raw_avatar,
                assets_dir=self.assets_dir,
                stem_to_rel=stem_to_rel,
                url_to_rel=url_to_rel,
                referenced_rels=referenced_rels,
                prefer_local_for_http=True,
            )

            bio: dict[str, Any] = {}
            for k in ("birthplace", "height", "bust", "waist", "hip", "cup", "overview", "tagline"):
                if k in acols and ar[k] is not None and str(ar[k]).strip() != "":
                    bio[k] = ar[k]
            if "provider_ids" in acols and ar["provider_ids"]:
                pids = _json_dict(ar["provider_ids"])
                if pids:
                    bio["provider_ids"] = pids

            aliases = sorted(set(aliases_by_aid.get(aid, [])))
            if indexed:
                identity.refresh(cconn)
            existing = identity.resolve(cconn, name, indexed=indexed)
            if existing and (existing["creator_kind"] != "jav_actor" or profile_mismatch(
                    existing, birthday, gender if raw_gender else "", bio.get("provider_ids", {}))):
                if name == existing["canonical_name"]:
                    # This spelling has a unique constraint. Do not overwrite
                    # the profile or inherit aliases from a different person.
                    continue
                existing = None
            if existing and name != existing["canonical_name"]:
                aliases.append(name)
            if existing:
                locks = set(_json_list(existing["locked_fields_json"]))
                old_aliases = set(_json_list(existing["aliases_json"]))
                merged_aliases = [s for s in sorted(old_aliases | set(aliases)) if s != existing["canonical_name"]]
                old_bio = _json_dict(existing["bio_json"])
                merged_bio = {**bio, **old_bio}
                if isinstance(old_bio.get("provider_ids"), dict) and "provider_ids" in bio:
                    merged_bio["provider_ids"] = {**bio["provider_ids"], **old_bio["provider_ids"]}
                avatar = existing["avatar_path"] or avatar_path
                if avatar_path and avatar != avatar_path:
                    existing_images = merged_bio.get("image_urls", [])
                    if isinstance(existing_images, list) and avatar_path not in existing_images:
                        merged_bio["image_urls"] = [*existing_images, avatar_path]
                cconn.execute(
                    "UPDATE actors SET aliases_json = ?, birthday = ?, gender = ?, avatar_path = ?, bio_json = ?, updated_at = ? WHERE id = ?",
                    (
                        existing["aliases_json"] if locks & {"aliases", "aliases_json"} else json.dumps(merged_aliases, ensure_ascii=False),
                        existing["birthday"] if "birthday" in locks else existing["birthday"] or birthday,
                        existing["gender"] if "gender" in locks or not raw_gender else gender,
                        existing["avatar_path"] if "avatar_path" in locks else avatar,
                        existing["bio_json"] if locks & {"bio", "bio_json"} else json.dumps(merged_bio, ensure_ascii=False),
                        now,
                        int(existing["id"]),
                    ),
                )
            else:
                cconn.execute(
                    "INSERT INTO actors(canonical_name, aliases_json, birthday, gender, avatar_path, bio_json, updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (
                        name,
                        json.dumps(aliases, ensure_ascii=False),
                        birthday,
                        gender,
                        avatar_path,
                        json.dumps(bio, ensure_ascii=False),
                        now,
                    ),
                )
            synced += 1
        return synced

    def import_catalog(
        self,
        amane_db_path: Path,
        *,
        library_key: str = "legacy-amane",
        user_id: int = 1,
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
        replaced_sources = 0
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

            directors_by_mid: dict[int, list[str]] = {}
            if "metadata_directors" in tables and "directors" in tables:
                try:
                    for dr in lconn.execute(
                        "SELECT md.metadata_id, d.name FROM metadata_directors md "
                        "JOIN directors d ON d.id = md.director_id ORDER BY md.metadata_id, d.id"
                    ):
                        dn = str(dr["name"] or "").strip()
                        if dn:
                            directors_by_mid.setdefault(int(dr["metadata_id"]), []).append(dn)
                except sqlite3.OperationalError:
                    pass

            user_tags_by_mid: dict[int, list[str]] = {}
            if "metadata_user_tags" in tables and "user_tags" in tables:
                try:
                    for utr in lconn.execute(
                        "SELECT mut.metadata_id, ut.name FROM metadata_user_tags mut "
                        "JOIN user_tags ut ON ut.id = mut.user_tag_id ORDER BY mut.metadata_id, ut.id"
                    ):
                        utn = str(utr["name"] or "").strip()
                        if utn:
                            user_tags_by_mid.setdefault(int(utr["metadata_id"]), []).append(utn)
                except sqlite3.OperationalError:
                    pass

            stem_to_rel, url_to_rel = _load_legacy_resource_maps(lconn, tables)

        legacy_lib_map: dict[int, dict[str, Any]] = {}
        relocated_libraries: set[str] = set()
        created_libraries: list[dict[str, Any]] = []
        referenced_resource_rels: set[str] = set()
        referenced_still_rels: set[str] = set()
        actors_synced = 0

        with self.db.catalog_db() as cconn:
            # Profiles contain negative evidence (birthday and source IDs).
            # Resolve them before assigning even the first batch of works.
            with open_legacy_ro(amane_db_path) as lconn_a:
                actors_synced = self._sync_legacy_actors(
                    lconn_a, cconn, tables, stem_to_rel, url_to_rel, referenced_resource_rels, now
                )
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

                try:
                    legacy_cfg = json.loads(lrow["config_json"] or "{}") if "config_json" in lcols else {}
                except (TypeError, ValueError):
                    legacy_cfg = {}
                cfg = {"migrated_from_legacy_library_id": lid, "legacy_root_path": raw_root}
                for key in ("is_cloud_mount", "auto_scan_interval_sec"):
                    value = lrow[key] if key in lcols else None
                    if value is None and isinstance(legacy_cfg, dict):
                        value = legacy_cfg.get(key)
                    if value is not None:
                        if key == "is_cloud_mount":
                            cfg[key] = str(value).lower() in ("true", "1", "yes")
                        elif str(value).isdigit():
                            cfg[key] = int(value)
                hint = f"{lname} {raw_root} {mapped_root}"
                cfg.setdefault("is_cloud_mount", lib_provider == "strm" or looks_like_cloud_mount(hint)
                               or "归档" in hint or "fuse" in hint.lower())
                existing = cconn.execute(
                    "SELECT config_json,root_path,name,provider FROM libraries WHERE library_key=?", (target_key,),
                ).fetchone()
                if existing:
                    previous = json.loads(existing["config_json"] or "{}")
                    cfg.update(previous)
                    # The user changed this imported library's folder in AVera.
                    # A repeated import of the old path is not a new path mapping.
                    if (previous.get("migrated_from_legacy_library_id") == lid
                            and previous.get("legacy_root_path") == raw_root
                            and mapped_root == canonical_source_path(raw_root)
                            and existing["root_path"] and canonical_source_path(existing["root_path"]) != mapped_root):
                        relocated_libraries.add(target_key)
                        mapped_root = existing["root_path"]
                        lname, lib_provider = existing["name"], existing["provider"]
                if cfg["is_cloud_mount"]:
                    cfg.setdefault("auto_scan_interval_sec", 0)
                cfg_payload = json.dumps(cfg, ensure_ascii=False)
                cconn.execute(
                    "INSERT INTO libraries(library_key, name, provider, root_path, read_only, writeback_enabled, config_json, created_at, updated_at) "
                    "VALUES(?,?,?,?,1,0,?,?,?) "
                    "ON CONFLICT(library_key) DO UPDATE SET "
                    "name=excluded.name, provider=excluded.provider, config_json=excluded.config_json, "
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

                raw_poster = _pick_first_url(r["poster_urls"]) if "poster_urls" in meta_cols else ""
                raw_fanart = _pick_first_url(r["thumb_urls"]) if "thumb_urls" in meta_cols else ""
                poster = _resolve_legacy_image_ref(
                    raw_poster,
                    assets_dir=self.assets_dir,
                    stem_to_rel=stem_to_rel,
                    url_to_rel=url_to_rel,
                    referenced_rels=referenced_resource_rels,
                    prefer_local_for_http=True,
                )
                fanart = _resolve_legacy_image_ref(
                    raw_fanart,
                    assets_dir=self.assets_dir,
                    stem_to_rel=stem_to_rel,
                    url_to_rel=url_to_rel,
                    referenced_rels=referenced_resource_rels,
                    prefer_local_for_http=False,
                )
                stills_raw = _flatten_extrafanart(r["extrafanart_urls"]) if "extrafanart_urls" in meta_cols else []
                stills: list[str] = []
                for su in stills_raw:
                    if su in url_to_rel:
                        rel_s = url_to_rel[su]
                        referenced_still_rels.add(rel_s)
                        if self.assets_dir is not None:
                            stills.append(str((self.assets_dir / "resources" / rel_s)).replace("\\", "/"))
                        else:
                            stills.append(su)
                    else:
                        stills.append(su)
                scores = _json_dict(r["scores"]) if "scores" in meta_cols else {}
                runtime = int(r["runtime"] or 0) if "runtime" in meta_cols else 0
                runtime_sec = runtime * 60 if 0 < runtime < 600 else runtime

                dir_val = ""
                if "director" in meta_cols:
                    dir_val = str(r["director"] or "").strip()
                if not dir_val and "directors" in meta_cols:
                    d_list = [x.strip() for x in _json_list(r["directors"]) if str(x or "").strip()]
                    if d_list:
                        dir_val = " / ".join(dict.fromkeys(d_list))
                if not dir_val and mid in directors_by_mid:
                    dir_val = " / ".join(dict.fromkeys(directors_by_mid[mid]))

                catalog_tags = list(_json_list(r["tags"]) if "tags" in meta_cols else [])
                # Old imports appended personal labels to catalog tags. An empty incoming
                # list normally preserves the previous metadata, so repair only a proven
                # old projection of THIS item. Never infer labels from edits or locked fields.
                private = list(dict.fromkeys(user_tags_by_mid.get(mid, [])))
                if private and not catalog_tags:
                    prev = cconn.execute(
                        "SELECT tags_json,locked_fields_json FROM catalog_items "
                        "WHERE canonical_key=? AND legacy_metadata_id=?", (ck, mid),
                    ).fetchone()
                    if (prev and _json_list(prev["tags_json"]) == private
                            and not {"tags", "tags_json"}.intersection(_json_list(prev["locked_fields_json"]))):
                        cconn.execute("UPDATE catalog_items SET tags_json='[]' WHERE canonical_key=?", (ck,))

                item_id = upsert_catalog_item(
                    cconn,
                    canonical_key=ck,
                    number=raw_num or ck,
                    title=str(r["title"] or "") if "title" in meta_cols else "",
                    plot=str(r["plot"] or "") if "plot" in meta_cols else "",
                    actors=_json_list(r["actors"]) if "actors" in meta_cols else [],
                    tags=catalog_tags,
                    studio=str(r["studio"] or "") if "studio" in meta_cols else "",
                    series=str(r["series"] or "") if "series" in meta_cols else "",
                    publisher=str(r["publisher"] or "") if "publisher" in meta_cols else "",
                    director=dir_val,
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
                    from server.domains.actor_merge import AccountCheck, reconcile
                    with AccountCheck(self.db.user_path) as check:
                        reconcile(cconn, check)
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
                        if is_strm:
                            # Legacy rows carry a path, not the link last read by AVera.
                            # A replay must not erase that evidence or undo a failed read.
                            current = cconn.execute(
                                "SELECT id,item_id,is_online,stream_ref != '' AS linked FROM catalog_sources "
                                "WHERE provider='strm' AND library_key=? AND file_path=? AND external_id=? "
                                "AND is_strm=1", (resolved_lib_key, mapped_path, src_external_id),
                            ).fetchone()
                            if current and current["item_id"] != item_id:
                                replaced_sources += 1
                                continue
                            if current and (current["linked"] or not current["is_online"]):
                                if resolved_lib_key in relocated_libraries and current["is_online"]:
                                    cconn.execute("UPDATE catalog_sources SET is_online=0,updated_at=? WHERE id=?",
                                                  (now, current["id"]))
                                sources_imported += 1
                                continue
                        if mapped_path and not is_strm:
                            # A local scan proved the path was reused. Do not replay
                            # old ownership or edition tags onto the new file.
                            current = cconn.execute(
                                "SELECT file_size,oshash,media_info_json FROM catalog_sources "
                                "WHERE provider='local' AND library_key=? AND file_path=? AND external_id=? "
                                "AND instr(media_info_json,'replaced_legacy_file')>0",
                                (resolved_lib_key, mapped_path, src_external_id),
                            ).fetchone()
                            if current:
                                old = json.loads(current["media_info_json"]).get("replaced_legacy_file")
                                if (isinstance(old, dict) and old.get("metadata_id") == mid
                                        and old.get("library_id") == mf_lib_id
                                        and not (old.get("oshash") and old["oshash"] == current["oshash"]
                                                 and old.get("size") == current["file_size"])):
                                    replaced_sources += 1
                                    continue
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
                        # References on the retired root are historical. Only a scan
                        # of the current location can establish a playable copy.
                        is_online=resolved_lib_key not in relocated_libraries,
                        is_strm=is_strm,
                        disc_part=ident.disc_part,
                        file_size=int(mf["size"] or 0) if "size" in mf_cols else (
                            int(mf["file_size"] or 0) if "file_size" in mf_cols else 0
                        ),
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

        from server.domains.personal_tags import import_labels
        labels_imported = import_labels(self.db, user_id, id_to_ck, user_tags_by_mid, now)
        return {
            "ok": True,
            "personal_tags_imported": labels_imported,
            "items_imported": items_imported,
            "sources_imported": sources_imported,
            "replaced_sources": replaced_sources,
            "comments_imported": comments_imported,
            "actors_synced": actors_synced,
            "libraries_created": len(created_libraries),
            "libraries": created_libraries,
            "promoted_to_native": promote_to_native,
            "id_to_canonical_key": id_to_ck,
            "referenced_resource_rels": sorted(referenced_resource_rels),
            "referenced_all_rels": sorted(referenced_resource_rels | referenced_still_rels),
        }

    def repair_legacy_media_urls(
        self,
        amane_db_path: Path,
        *,
        legacy_resources_dir: Path | None = None,
    ) -> dict[str, Any]:
        """Fast repair of legacy poster_path / fanart_path / deduplicated extrafanart & actor profiles/avatars.

        Strictly respects `locked_fields_json`, heals `.jpg -> .webp` paths, and if `legacy_resources_dir` is mounted,
        automatically restores any missing local actor avatars or posters directly to crisp WebP in parallel.
        """
        if not amane_db_path.is_file():
            raise FileNotFoundError(f"Legacy amane.db not found: {amane_db_path}")

        with open_legacy_ro(amane_db_path) as lconn:
            tables = {r[0] for r in lconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "metadata" not in tables:
                return {"ok": True, "repaired_posters": 0, "repaired_fanart": 0, "referenced_resource_rels": []}
            meta_cols = {r[1] for r in lconn.execute("PRAGMA table_info(metadata)").fetchall()}
            stem_to_rel, url_to_rel = _load_legacy_resource_maps(lconn, tables)
            select_cols = ["id", "number"]
            for col in ("poster_urls", "thumb_urls", "extrafanart_urls"):
                if col in meta_cols:
                    select_cols.append(col)
            meta_rows = lconn.execute(f"SELECT {', '.join(select_cols)} FROM metadata").fetchall()

        referenced_rels: set[str] = set()
        repaired_posters = 0
        repaired_fanart = 0
        repaired_stills = 0
        now = utc_now_iso()

        with self.db.catalog_db() as cconn:
            existing = {
                int(r["legacy_metadata_id"]): dict(r)
                for r in cconn.execute(
                    "SELECT id, canonical_key, legacy_metadata_id, poster_path, fanart_path, extrafanart_json, locked_fields_json "
                    "FROM catalog_items WHERE legacy_metadata_id IS NOT NULL"
                ).fetchall()
            }
            by_ck = {
                str(r["canonical_key"]): dict(r)
                for r in cconn.execute(
                    "SELECT id, canonical_key, legacy_metadata_id, poster_path, fanart_path, extrafanart_json, locked_fields_json "
                    "FROM catalog_items"
                ).fetchall()
            }
            for r in meta_rows:
                mid = int(r["id"])
                raw_num = str(r["number"] or "").strip()
                ck = normalize_number(raw_num) if raw_num else f"LEGACY-ID-{mid}"
                row = existing.get(mid) or by_ck.get(ck)
                if not row:
                    continue
                try:
                    locks = set(json.loads(row["locked_fields_json"] or "[]"))
                except Exception:
                    locks = set()

                updates: dict[str, Any] = {}
                cur_p = str(row["poster_path"] or "").strip()
                if "poster" not in locks and (not cur_p or cur_p.startswith("/api/resources/")):
                    raw_p = _pick_first_url(r["poster_urls"]) if "poster_urls" in meta_cols else ""
                    new_p = _resolve_legacy_image_ref(
                        raw_p,
                        assets_dir=self.assets_dir,
                        stem_to_rel=stem_to_rel,
                        url_to_rel=url_to_rel,
                        referenced_rels=referenced_rels,
                        prefer_local_for_http=True,
                    )
                    if new_p and new_p != cur_p:
                        updates["poster_path"] = new_p
                        repaired_posters += 1

                cur_f = str(row["fanart_path"] or "").strip()
                if "fanart" not in locks and (not cur_f or cur_f.startswith("/api/resources/")):
                    raw_f = _pick_first_url(r["thumb_urls"]) if "thumb_urls" in meta_cols else ""
                    new_f = _resolve_legacy_image_ref(
                        raw_f,
                        assets_dir=self.assets_dir,
                        stem_to_rel=stem_to_rel,
                        url_to_rel=url_to_rel,
                        referenced_rels=referenced_rels,
                        prefer_local_for_http=False,
                    )
                    if new_f and new_f != cur_f:
                        updates["fanart_path"] = new_f
                        repaired_fanart += 1

                if "extrafanart_urls" in meta_cols and "extrafanart" not in locks:
                    # Only backfill if current extrafanart is empty OR still holds raw http URLs;
                    # NEVER downgrade already-localized local .webp/.jpg stills back to remote http URLs!
                    cur_st_list = _json_list(row["extrafanart_json"])
                    already_local = bool(cur_st_list) and all(
                        not str(u).startswith(("http://", "https://")) for u in cur_st_list
                    )
                    if not already_local:
                        clean_stills = _flatten_extrafanart(r["extrafanart_urls"])
                        if clean_stills:
                            resolved_st: list[str] = []
                            for su in clean_stills:
                                if self.assets_dir is not None and su in url_to_rel:
                                    rel = url_to_rel[su]
                                    cand_w = (self.assets_dir / "resources" / Path(rel)).with_suffix(".webp")
                                    cand_j = self.assets_dir / "resources" / Path(rel)
                                    if cand_w.is_file():
                                        resolved_st.append(str(cand_w).replace("\\", "/"))
                                        continue
                                    if cand_j.is_file():
                                        resolved_st.append(str(cand_j).replace("\\", "/"))
                                        continue
                                resolved_st.append(su)
                            new_s_json = json.dumps(resolved_st, ensure_ascii=False)
                            if new_s_json != (row["extrafanart_json"] or "[]"):
                                updates["extrafanart_json"] = new_s_json
                                repaired_stills += 1

                if updates:
                    updates["updated_at"] = now
                    set_sql = ", ".join(f"{k} = ?" for k in updates)
                    cconn.execute(f"UPDATE catalog_items SET {set_sql} WHERE id = ?", (*updates.values(), int(row["id"])))

            with open_legacy_ro(amane_db_path) as lconn_a:
                repaired_actors = self._sync_legacy_actors(
                    lconn_a, cconn, tables, stem_to_rel, url_to_rel, referenced_rels, now
                )

            # Auto-heal .jpg -> .webp on disk AND restore any missing actor avatars / posters from :ro legacy_resources_dir
            restored_files = 0
            healed_refs = 0
            if self.assets_dir is not None:
                from concurrent.futures import ThreadPoolExecutor
                import os as _os
                from server.media.media_optimizer import WEBP_MAX_EDGE, WEBP_QUALITY, transcode_image_to_webp

                res_root = self.assets_dir / "resources"
                res_prefix = str(res_root).replace("\\", "/").rstrip("/") + "/"
                res_src_dir = legacy_resources_dir if (legacy_resources_dir and legacy_resources_dir.is_dir()) else None
                if res_src_dir is None:
                    for cand_d in (amane_db_path.parent / "resources", Path("/legacy/amane-resources")):
                        if cand_d.is_dir():
                            res_src_dir = cand_d
                            break

                missing_tasks: list[tuple[str, Path, Path]] = []  # (orig_str, src_file, dst_webp)
                seen_orig: set[str] = set()
                heal_map: dict[str, str] = {}

                def _inspect_path(raw_val: str) -> None:
                    nonlocal healed_refs
                    s = (raw_val or "").strip().replace("\\", "/")
                    if not s or s.startswith(("http://", "https://")) or s in seen_orig:
                        return
                    seen_orig.add(s)
                    fp = Path(s)
                    if fp.is_file():
                        return
                    wp = fp.with_suffix(".webp")
                    if wp.is_file():
                        heal_map[s] = str(wp).replace("\\", "/")
                        return
                    if res_src_dir is not None and s.lower().startswith(res_prefix.lower()):
                        rel = s[len(res_prefix) :]
                        src_cand = res_src_dir / Path(rel)
                        if not src_cand.is_file() and src_cand.suffix.lower() == ".webp":
                            for ext in (".jpg", ".jpeg", ".png"):
                                alt = src_cand.with_suffix(ext)
                                if alt.is_file():
                                    src_cand = alt
                                    break
                        if src_cand.is_file():
                            missing_tasks.append((s, src_cand, wp))

                for ar in cconn.execute("SELECT avatar_path FROM actors WHERE avatar_path != ''").fetchall():
                    _inspect_path(str(ar["avatar_path"] or ""))
                for ir in cconn.execute("SELECT poster_path, fanart_path FROM catalog_items WHERE poster_path != '' OR fanart_path != ''").fetchall():
                    _inspect_path(str(ir["poster_path"] or ""))
                    _inspect_path(str(ir["fanart_path"] or ""))

                if missing_tasks:
                    workers = min(8, max(2, _os.cpu_count() or 4))

                    def _restore_one(item: tuple[str, Path, Path]) -> tuple[str, str]:
                        orig_s, src_f, dst_w = item
                        ok_w, final_p, _o, _n = transcode_image_to_webp(
                            src_f, dst_w, max_edge=WEBP_MAX_EDGE, quality=WEBP_QUALITY
                        )
                        if ok_w and final_p.is_file():
                            return orig_s, str(final_p).replace("\\", "/")
                        try:
                            dst_orig = Path(orig_s)
                            dst_orig.parent.mkdir(parents=True, exist_ok=True)
                            import shutil as _shutil
                            _shutil.copy2(src_f, dst_orig)
                            return orig_s, orig_s
                        except OSError:
                            return "", ""

                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        for orig_s, new_s in pool.map(_restore_one, missing_tasks):
                            if orig_s and new_s:
                                restored_files += 1
                                if new_s != orig_s:
                                    heal_map[orig_s] = new_s

                if heal_map:
                    for ar in cconn.execute("SELECT id, avatar_path FROM actors WHERE avatar_path != ''").fetchall():
                        cur = str(ar["avatar_path"] or "").replace("\\", "/")
                        if cur in heal_map:
                            cconn.execute("UPDATE actors SET avatar_path = ?, updated_at = ? WHERE id = ?", (heal_map[cur], now, int(ar["id"])))
                            healed_refs += 1
                    for ir in cconn.execute("SELECT id, poster_path, fanart_path FROM catalog_items WHERE poster_path != '' OR fanart_path != ''").fetchall():
                        p_c = str(ir["poster_path"] or "").replace("\\", "/")
                        f_c = str(ir["fanart_path"] or "").replace("\\", "/")
                        upd_i: dict[str, str] = {}
                        if p_c in heal_map:
                            upd_i["poster_path"] = heal_map[p_c]
                        if f_c in heal_map:
                            upd_i["fanart_path"] = heal_map[f_c]
                        if upd_i:
                            upd_i["updated_at"] = now
                            set_s = ", ".join(f"{k} = ?" for k in upd_i)
                            cconn.execute(f"UPDATE catalog_items SET {set_s} WHERE id = ?", (*upd_i.values(), int(ir["id"])))
                            healed_refs += 1

        from server.media.poster_localizer import rebind_local_companion_posters

        local_rebind = rebind_local_companion_posters(self.db, path_mapper=self.path_mapper)
        return {
            "ok": True,
            "repaired_posters": repaired_posters,
            "repaired_fanart": repaired_fanart,
            "repaired_stills": repaired_stills,
            "repaired_actors": repaired_actors,
            "restored_files": restored_files,
            "healed_refs": healed_refs,
            "rebound_local_posters": int(local_rebind.get("rebound_local_posters", 0) or 0),
            "rebound_local_fanarts": int(local_rebind.get("rebound_local_fanarts", 0) or 0),
            "referenced_resource_rels": sorted(referenced_rels),
        }
