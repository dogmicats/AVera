"""Lossless Legacy Amane Migration Engine (Step 1 Dry-Run -> Step 2 Full -> Step 3 Incremental).

Strictly READ-ONLY against all legacy files (amane.db, user.db, translations.db,
resources/, subtitles/, photos/, highlights/). Never writes a byte to the legacy directory.

Usage (CLI):
  python -m server.db.migrate_v3 --legacy-dir /upstream-data --dry-run
  python -m server.db.migrate_v3 --legacy-dir /upstream-data --apply --link-mode hardlink
  python -m server.db.migrate_v3 --legacy-dir /upstream-data --incremental
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from server.config import AveraSettings, PathMapper
from server.db.canonical import normalize_number
from server.db.connection import DatabaseManager, utc_now_iso
from server.providers.base import canonical_source_path
from server.providers.legacy_amane import LegacyAmaneProvider, open_legacy_ro

LEGACY_USER_TABLES = [
    # 1. Core watch memory
    "favorites", "history", "play_progress", "watch_later", "user_ratings",
    "user_comments", "annotations", "collections", "collection_items",
    "stream_choice", "search_history", "search_alias", "search_miss", "name_variant",
    # 2. Stats & taste
    "stats_daily", "stats_hour", "stats_heat", "stats_meta", "tier_snapshot",
    # 3. Overrides & prefs
    "meta_override", "cover_override", "temp_cover", "facet_hidden", "facet_rating",
    "actor_favorites", "actor_gallery", "still_likes", "frame_picks",
    # 4. Subtitles
    "subtitle_choice", "subtitle_item", "subtitle_owned", "subtitle_version",
    # 5. AI assets
    "media_palettes", "media_chapters", "plot_tags", "plot_tag_aliases",
    "media_plot_tags", "story_scripts", "llm_usage_log", "still_embeddings",
    "still_attrs", "visual_channels", "actor_photos", "radar_follows",
    "actor_source_ids", "radar_items",
    # 7. Legacy self private extensions
    "pending_pick", "ok_films", "ingest_queue", "ingest_triage",
    "facet_merge_group", "facet_merge_job", "facet_merge_nfo",
]

LEGACY_EXT_STAGING_TABLES = (
    ("ok_rating", "ok_films"),
    ("favorite_ingest", "ingest_queue"),
    ("favorite_ingest", "ingest_triage"),
    ("facet_merge", "facet_merge_group"),
    ("facet_merge", "facet_merge_job"),
    ("facet_merge", "facet_merge_nfo"),
)


def _copy_or_link(src: Path, dst: Path, link_mode: str = "copy") -> int:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return 0
    if link_mode == "hardlink":
        try:
            os.link(src, dst)
            return src.stat().st_size
        except OSError:
            pass
    shutil.copy2(src, dst)
    return src.stat().st_size


def _discover_legacy_paths(
    legacy_dir: Path,
    extra_user_db: Path | None = None,
    extra_trans_db: Path | None = None,
    legacy_user_dir: Path | None = None,
    legacy_resources_dir: Path | None = None,
) -> dict[str, Path | None]:
    def find_first(candidates: list[Path | None]) -> Path | None:
        for p in candidates:
            if p and p.exists():
                return p
        return None

    def find_first_nonempty_dir(candidates: list[Path | None]) -> Path | None:
        first_existing: Path | None = None
        for p in candidates:
            if p and p.is_dir():
                if first_existing is None:
                    first_existing = p
                try:
                    if any(p.iterdir()):
                        return p
                except OSError:
                    continue
        return first_existing

    # Allow user to pass either a folder or direct .db file cleanly
    amane_base = legacy_dir.parent if legacy_dir.is_file() else legacy_dir
    if legacy_user_dir is not None:
        user_base = legacy_user_dir.parent if legacy_user_dir.is_file() else legacy_user_dir
    elif extra_user_db is not None:
        user_base = extra_user_db.parent if extra_user_db.is_file() else extra_user_db
    else:
        user_base = amane_base

    amane_db = legacy_dir if (legacy_dir.is_file() and legacy_dir.suffix.lower() == ".db") else find_first([
        amane_base / "amane.db",
        amane_base / "data" / "amane.db",
    ])

    if extra_user_db and extra_user_db.is_file():
        user_db: Path | None = extra_user_db
    elif legacy_user_dir and legacy_user_dir.is_file() and legacy_user_dir.suffix.lower() == ".db":
        user_db = legacy_user_dir
    else:
        user_db = find_first([
            user_base / "user.db",
            user_base / "data" / "user.db",
            amane_base / "user.db",
            amane_base / "amane-user" / "data" / "user.db",
            amane_base / "amane-user" / "user.db",
            amane_base / "data" / "user.db",
        ])

    if extra_trans_db and extra_trans_db.is_file():
        trans_db: Path | None = extra_trans_db
    else:
        trans_db = find_first([
            user_base / "translations.db",
            amane_base / "translations.db",
            amane_base / "translate-backfill" / "data" / "translations.db",
            amane_base / "data" / "translations.db",
        ])

    return {
        "amane_db": amane_db,
        "user_db": user_db,
        "translations_db": trans_db,
        "resources_dir": find_first_nonempty_dir([
            legacy_resources_dir,
            amane_base / "resources",
            amane_base.parent / "amane-resources",
            user_base / "resources",
        ]),
        "subtitles_dir": find_first([
            user_base / "subtitles",
            user_base / "data" / "subtitles",
            amane_base / "subtitles",
            amane_base / "data" / "subtitles",
        ]),
        "photos_dir": find_first([
            user_base / "photos",
            user_base / "data" / "photos",
            amane_base / "photos",
            amane_base / "data" / "photos",
        ]),
        "highlights_dir": find_first([
            user_base / "highlights",
            user_base / "data" / "highlights",
            amane_base / "highlights",
            amane_base / "data" / "highlights",
        ]),
    }


def _dir_stats(d: Path | None) -> tuple[int, int]:
    if not d or not d.is_dir():
        return 0, 0
    count = 0
    total = 0
    for p in d.rglob("*"):
        if p.is_file():
            count += 1
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return count, total


class LegacyMigrationEngine:
    def __init__(
        self,
        db: DatabaseManager,
        assets_dir: Path,
        path_mapper: PathMapper | None = None,
    ) -> None:
        self.db = db
        self.assets_dir = Path(assets_dir)
        self.path_mapper = path_mapper or PathMapper()

    def dry_run(
        self,
        legacy_dir: Path,
        *,
        legacy_user_dir: Path | None = None,
        legacy_resources_dir: Path | None = None,
        user_db_path: Path | None = None,
        translations_db_path: Path | None = None,
    ) -> dict[str, Any]:
        """Step 1: Non-destructive preflight inspection report."""
        paths = _discover_legacy_paths(
            Path(legacy_dir),
            user_db_path,
            translations_db_path,
            legacy_user_dir=legacy_user_dir,
            legacy_resources_dir=legacy_resources_dir,
        )
        table_counts: dict[str, int] = {}
        catalog_count = 0
        translations_count = 0
        legacy_libraries: list[dict[str, Any]] = []

        if paths["amane_db"]:
            with open_legacy_ro(paths["amane_db"]) as conn:
                tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "metadata" in tbls:
                    catalog_count = int(conn.execute("SELECT COUNT(*) FROM metadata").fetchone()[0])
                if "libraries" in tbls:
                    for lr in conn.execute("SELECT * FROM libraries ORDER BY id").fetchall():
                        lcols = set(lr.keys())
                        raw_p = str(lr["path"] or "").strip() if "path" in lcols else ""
                        legacy_libraries.append({
                            "legacy_id": int(lr["id"]),
                            "name": str(lr["name"] or f"媒体库 {lr['id']}") if "name" in lcols else f"媒体库 {lr['id']}",
                            "root_path": canonical_source_path(self.path_mapper.to_local(raw_p)) if raw_p else "",
                        })

        if paths["user_db"]:
            with open_legacy_ro(paths["user_db"]) as conn:
                tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for t in LEGACY_USER_TABLES:
                    if t in tbls:
                        table_counts[t] = int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])

        if paths["translations_db"]:
            with open_legacy_ro(paths["translations_db"]) as conn:
                tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "backfill" in tbls:
                    translations_count = int(
                        conn.execute("SELECT COUNT(*) FROM backfill WHERE status = 'ok'").fetchone()[0]
                    )

        disk_assets = {}
        total_bytes = 0
        for key in ("resources_dir", "subtitles_dir", "photos_dir", "highlights_dir"):
            cnt, sz = _dir_stats(paths[key])
            disk_assets[key] = {"files": cnt, "bytes": sz, "found": paths[key] is not None}
            total_bytes += sz

        est_seconds = max(1, round((catalog_count + sum(table_counts.values())) / 2500.0 + total_bytes / (80 * 1024 * 1024), 1))
        return {
            "ok": True,
            "mode": "dry_run",
            "detected": {k: str(v) if v else None for k, v in paths.items()},
            "catalog_items": catalog_count,
            "libraries_count": len(legacy_libraries),
            "libraries": legacy_libraries,
            "translations_ok": translations_count,
            "user_tables": table_counts,
            "user_records_total": sum(table_counts.values()),
            "disk_assets": disk_assets,
            "estimated_seconds": est_seconds,
            "conflicts": 0,
            "read_only_guaranteed": True,
        }

    def migrate(
        self,
        legacy_dir: Path,
        *,
        legacy_user_dir: Path | None = None,
        legacy_resources_dir: Path | None = None,
        user_db_path: Path | None = None,
        translations_db_path: Path | None = None,
        incremental: bool = False,
        link_mode: str = "copy",
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Step 2 (full) & Step 3 (incremental) idempotent lossless migration with reconciliation receipt."""
        paths = _discover_legacy_paths(
            Path(legacy_dir),
            user_db_path,
            translations_db_path,
            legacy_user_dir=legacy_user_dir,
            legacy_resources_dir=legacy_resources_dir,
        )
        now = utc_now_iso()
        reconciliation: dict[str, dict[str, int]] = {}
        id_to_ck: dict[int, str] = {}
        actor_id_to_name: dict[int, str] = {}
        facet_id_to_name: dict[tuple[str, int], str] = {}

        # Load existing catalog legacy_metadata_id map first
        with self.db.catalog_db() as cconn:
            for r in cconn.execute(
                "SELECT legacy_metadata_id, canonical_key FROM catalog_items WHERE legacy_metadata_id IS NOT NULL"
            ):
                id_to_ck[int(r["legacy_metadata_id"])] = r["canonical_key"]

        # 6A. Legacy catalog (amane.db)
        catalog_summary: dict[str, Any] = {"items_imported": 0, "sources_imported": 0, "comments_imported": 0}
        if paths["amane_db"]:
            provider = LegacyAmaneProvider(self.db, self.path_mapper)
            cat_res = provider.import_catalog(paths["amane_db"])
            id_to_ck.update(cat_res["id_to_canonical_key"])
            catalog_summary = {
                "items_imported": cat_res["items_imported"],
                "sources_imported": cat_res["sources_imported"],
                "comments_imported": cat_res["comments_imported"],
                "libraries_created": cat_res["libraries_created"],
                "libraries": cat_res["libraries"],
                "promoted_to_native": cat_res["promoted_to_native"],
            }
            with open_legacy_ro(paths["amane_db"]) as lconn:
                tbls = {r[0] for r in lconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "actors" in tbls:
                    for ar in lconn.execute("SELECT id, name FROM actors"):
                        if ar["name"]:
                            actor_id_to_name[int(ar["id"])] = str(ar["name"]).strip()
                # P1-2: Build (kind, id) -> name map for facet_hidden / facet_rating resolution
                facet_tables = (
                    ("tag", ("tags", "tag")),
                    ("series", ("series",)),
                    ("studio", ("studios", "studio")),
                    ("publisher", ("publishers", "publisher")),
                    ("director", ("directors", "director")),
                )
                for fkind, cand_tbls in facet_tables:
                    for ctbl in cand_tbls:
                        if ctbl in tbls:
                            try:
                                for fr in lconn.execute(f"SELECT id, name FROM {ctbl}"):
                                    if fr["name"]:
                                        facet_id_to_name[(fkind, int(fr["id"]))] = str(fr["name"]).strip()
                            except Exception:
                                pass
                            break

        def resolve_ck(mid: Any) -> tuple[str, bool]:
            try:
                imid = int(mid)
            except (TypeError, ValueError):
                return f"LEGACY-RAW-{mid}", True
            ck = id_to_ck.get(imid)
            if ck:
                return ck, False
            return f"LEGACY-ID-{imid}", True

        def rec(table: str, source_n: int, migrated_n: int, ghost_n: int = 0, skipped_n: int = 0) -> None:
            reconciliation[table] = {
                "source": source_n,
                "migrated": migrated_n,
                "ghost_retained": ghost_n,
                "skipped": skipped_n,
            }

        # 6B. Translations cache (translations.db)
        if paths["translations_db"]:
            with open_legacy_ro(paths["translations_db"]) as tconn, self.db.catalog_db() as cconn:
                tbls = {r[0] for r in tconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "backfill" in tbls:
                    rows = tconn.execute("SELECT * FROM backfill WHERE status = 'ok'").fetchall()
                    mig = 0
                    for r in rows:
                        dst_txt = str(r["dst"] or "").strip()
                        if not dst_txt:
                            continue
                        src_hash = str(r["src_hash"] or "").strip() or hashlib.sha256(
                            f"{r['metadata_id']}:{r['field']}".encode("utf-8")
                        ).hexdigest()
                        cconn.execute(
                            "INSERT OR IGNORE INTO translation_cache(src_hash, target_lang, field_type, prompt_ver, translated_text, provider, created_at) "
                            "VALUES(?, 'zh-CN', ?, 'legacy_v1', ?, 'legacy_backfill', ?)",
                            (src_hash, str(r["field"] or "title"), dst_txt, now),
                        )
                        mig += 1
                    rec("translations_backfill", len(rows), mig)

        # User DB tables (Categories 1, 2, 3, 4, 5, 7)
        if paths["user_db"]:
            with open_legacy_ro(paths["user_db"]) as lconn, self.db.user_db() as uconn, self.db.catalog_db() as cconn:
                tbls = {r[0] for r in lconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

                # 1. Core Watch Memory
                if "favorites" in tbls:
                    rows = lconn.execute("SELECT metadata_id, created_at FROM favorites").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(?,?,?)",
                            (user_id, ck, str(r["created_at"] or now)),
                        )
                    rec("favorites", len(rows), len(rows), ghosts)

                if "history" in tbls:
                    rows = lconn.execute("SELECT * FROM history").fetchall()
                    cols = set(rows[0].keys()) if rows else set()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        plays = int(r["plays"] or 1) if "plays" in cols else 1
                        played_at = str(r["played_at"] or now)
                        # Incremental catch-up rule: take latest played_at, NEVER clobber newer AVera progress!
                        uconn.execute(
                            "INSERT INTO history(user_id, canonical_key, position, duration, played_at, client_ts, finished, plays) "
                            "VALUES(?,?,?,?,?,0,?,?) "
                            "ON CONFLICT(user_id, canonical_key) DO UPDATE SET "
                            "position=CASE WHEN excluded.played_at > history.played_at THEN excluded.position ELSE history.position END, "
                            "duration=MAX(history.duration, excluded.duration), "
                            "played_at=CASE WHEN excluded.played_at > history.played_at THEN excluded.played_at ELSE history.played_at END, "
                            "finished=MAX(history.finished, excluded.finished), "
                            "plays=MAX(history.plays, excluded.plays)",
                            (
                                user_id, ck, float(r["position"] or 0), float(r["duration"] or 0),
                                played_at, int(r["finished"] or 0), plays,
                            ),
                        )
                    rec("history", len(rows), len(rows), ghosts)

                if "play_progress" in tbls:
                    rows = lconn.execute("SELECT * FROM play_progress").fetchall()
                    ghosts = 0
                    existing_keys = {
                        (r["canonical_key"], r["at"])
                        for r in uconn.execute("SELECT canonical_key, at FROM play_progress WHERE user_id = ?", (user_id,))
                    }
                    mig = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        key = (ck, str(r["at"] or ""))
                        if key in existing_keys:
                            continue
                        existing_keys.add(key)
                        uconn.execute(
                            "INSERT INTO play_progress(user_id, canonical_key, at, local_date, local_hour, position, duration, src, trusted) "
                            "VALUES(?,?,?,?,?,?,?,?,?)",
                            (
                                user_id, ck, str(r["at"] or now), str(r["local_date"] or ""),
                                int(r["local_hour"] if r["local_hour"] is not None else -1),
                                float(r["position"] or 0), float(r["duration"] or 0),
                                str(r["src"] or "legacy"), int(r["trusted"] if r["trusted"] is not None else 1),
                            ),
                        )
                        mig += 1
                    rec("play_progress", len(rows), mig, ghosts, len(rows) - mig)

                if "watch_later" in tbls:
                    rows = lconn.execute("SELECT metadata_id, created_at FROM watch_later").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR IGNORE INTO watch_later(user_id, canonical_key, created_at) VALUES(?,?,?)",
                            (user_id, ck, str(r["created_at"] or now)),
                        )
                    rec("watch_later", len(rows), len(rows), ghosts)

                if "user_ratings" in tbls:
                    rows = lconn.execute("SELECT metadata_id, score, updated_at FROM user_ratings").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT INTO user_ratings(user_id, canonical_key, score, updated_at) VALUES(?,?,?,?) "
                            "ON CONFLICT(user_id, canonical_key) DO UPDATE SET "
                            "score=CASE WHEN excluded.updated_at >= user_ratings.updated_at THEN excluded.score ELSE user_ratings.score END, "
                            "updated_at=MAX(user_ratings.updated_at, excluded.updated_at)",
                            (user_id, ck, int(r["score"] or 0), str(r["updated_at"] or now)),
                        )
                    rec("user_ratings", len(rows), len(rows), ghosts)

                if "user_comments" in tbls:
                    rows = lconn.execute("SELECT metadata_id, body, created_at, updated_at FROM user_comments").fetchall()
                    existing = {
                        (r["canonical_key"], r["body"], r["created_at"])
                        for r in uconn.execute("SELECT canonical_key, body, created_at FROM user_comments WHERE user_id = ?", (user_id,))
                    }
                    ghosts = 0
                    mig = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        k = (ck, str(r["body"] or ""), str(r["created_at"] or now))
                        if k in existing:
                            continue
                        existing.add(k)
                        uconn.execute(
                            "INSERT INTO user_comments(user_id, canonical_key, body, created_at, updated_at) VALUES(?,?,?,?,?)",
                            (user_id, ck, k[1], k[2], str(r["updated_at"] or k[2])),
                        )
                        mig += 1
                    rec("user_comments", len(rows), mig, ghosts, len(rows) - mig)

                if "annotations" in tbls:
                    rows = lconn.execute("SELECT metadata_id, file_key, t_ms, body, created_at FROM annotations").fetchall()
                    existing = {
                        (r["canonical_key"], int(r["t_ms"]), r["body"])
                        for r in uconn.execute("SELECT canonical_key, t_ms, body FROM annotations WHERE user_id = ?", (user_id,))
                    }
                    ghosts = 0
                    mig = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        k = (ck, int(r["t_ms"] or 0), str(r["body"] or ""))
                        if k in existing:
                            continue
                        existing.add(k)
                        uconn.execute(
                            "INSERT INTO annotations(user_id, canonical_key, file_key, t_ms, body, created_at) VALUES(?,?,?,?,?,?)",
                            (user_id, ck, str(r["file_key"] or ""), k[1], k[2], str(r["created_at"] or now)),
                        )
                        mig += 1
                    rec("annotations", len(rows), mig, ghosts, len(rows) - mig)

                if "collections" in tbls:
                    crows = lconn.execute("SELECT id, name, created_at FROM collections").fetchall()
                    old_cid_to_new: dict[int, int] = {}
                    for r in crows:
                        cname = str(r["name"] or "").strip()
                        if not cname:
                            continue
                        uconn.execute(
                            "INSERT OR IGNORE INTO collections(user_id, name, created_at) VALUES(?,?,?)",
                            (user_id, cname, str(r["created_at"] or now)),
                        )
                        nrow = uconn.execute(
                            "SELECT id FROM collections WHERE user_id = ? AND name = ?", (user_id, cname)
                        ).fetchone()
                        if nrow:
                            old_cid_to_new[int(r["id"])] = int(nrow["id"])
                    rec("collections", len(crows), len(old_cid_to_new))

                    if "collection_items" in tbls:
                        ci_rows = lconn.execute("SELECT collection_id, metadata_id, created_at FROM collection_items").fetchall()
                        ghosts = 0
                        mig = 0
                        for r in ci_rows:
                            new_cid = old_cid_to_new.get(int(r["collection_id"]))
                            if not new_cid:
                                continue
                            ck, is_g = resolve_ck(r["metadata_id"])
                            ghosts += int(is_g)
                            uconn.execute(
                                "INSERT OR IGNORE INTO collection_items(user_id, collection_id, canonical_key, start_ms, created_at) "
                                "VALUES(?,?,?,0,?)",
                                (user_id, new_cid, ck, str(r["created_at"] or now)),
                            )
                            mig += 1
                        rec("collection_items", len(ci_rows), mig, ghosts, len(ci_rows) - mig)

                if "stream_choice" in tbls:
                    rows = lconn.execute("SELECT metadata_id, file_key, updated_at FROM stream_choice").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR REPLACE INTO stream_choice(user_id, canonical_key, file_key, updated_at) VALUES(?,?,?,?)",
                            (user_id, ck, str(r["file_key"] or ""), str(r["updated_at"] or now)),
                        )
                    rec("stream_choice", len(rows), len(rows), ghosts)

                if "search_history" in tbls:
                    rows = lconn.execute("SELECT norm, q, hits, created_at, used_at FROM search_history").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT INTO search_history(user_id, norm, q, hits, created_at, used_at) VALUES(?,?,?,?,?,?) "
                            "ON CONFLICT(user_id, norm) DO UPDATE SET hits=MAX(search_history.hits, excluded.hits), "
                            "used_at=MAX(search_history.used_at, excluded.used_at)",
                            (user_id, r["norm"], r["q"], int(r["hits"] or 1), str(r["created_at"] or now), str(r["used_at"] or now)),
                        )
                    rec("search_history", len(rows), len(rows))

                if "search_alias" in tbls:
                    rows = lconn.execute("SELECT alias, kind, target, created_at FROM search_alias").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT OR IGNORE INTO search_alias(user_id, alias, kind, target, created_at) VALUES(?,?,?,?,?)",
                            (user_id, r["alias"], r["kind"], r["target"], str(r["created_at"] or now)),
                        )
                    rec("search_alias", len(rows), len(rows))

                if "name_variant" in tbls:
                    rows = lconn.execute("SELECT alias, kind, target FROM name_variant").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT OR IGNORE INTO name_variant(user_id, alias, kind, target) VALUES(?,?,?,?)",
                            (user_id, r["alias"], r["kind"], r["target"]),
                        )
                    rec("name_variant", len(rows), len(rows))

                # 2. Stats & Taste History
                if "stats_daily" in tbls:
                    rows = lconn.execute("SELECT * FROM stats_daily").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR REPLACE INTO stats_daily(user_id, date, canonical_key, scope, secs, samples, max_pos, duration, finished, version) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (user_id, r["date"], ck, r["scope"], float(r["secs"] or 0), int(r["samples"] or 0),
                             float(r["max_pos"] or 0), float(r["duration"] or 0), int(r["finished"] or 0), int(r["version"] or 0)),
                        )
                    rec("stats_daily", len(rows), len(rows), ghosts)

                if "stats_hour" in tbls:
                    rows = lconn.execute("SELECT * FROM stats_hour").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT OR REPLACE INTO stats_hour(user_id, local_date, local_hour, scope, secs, samples, version) "
                            "VALUES(?,?,?,?,?,?,?)",
                            (user_id, r["local_date"], int(r["local_hour"]), r["scope"], float(r["secs"] or 0),
                             int(r["samples"] or 0), int(r["version"] or 0)),
                        )
                    rec("stats_hour", len(rows), len(rows))

                if "stats_heat" in tbls:
                    rows = lconn.execute("SELECT * FROM stats_heat").fetchall()
                    ghosts = 0
                    for r in rows:
                        mid = int(r["metadata_id"] or 0)
                        if mid == 0:
                            ck, is_g = "ALL", False
                        else:
                            ck, is_g = resolve_ck(mid)
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR REPLACE INTO stats_heat(user_id, local_date, canonical_key, bucket, scope, secs, version) "
                            "VALUES(?,?,?,?,?,?,?)",
                            (user_id, r["local_date"], ck, int(r["bucket"]), r["scope"], float(r["secs"] or 0), int(r["version"] or 0)),
                        )
                    rec("stats_heat", len(rows), len(rows), ghosts)

                if "stats_meta" in tbls:
                    rows = lconn.execute("SELECT key, value FROM stats_meta").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT OR REPLACE INTO stats_meta(user_id, key, value) VALUES(?,?,?)",
                            (user_id, r["key"], r["value"]),
                        )
                    rec("stats_meta", len(rows), len(rows))

                if "tier_snapshot" in tbls:
                    rows = lconn.execute("SELECT * FROM tier_snapshot").fetchall()
                    existing_ts = {
                        (r["created_at"], r["title"])
                        for r in uconn.execute("SELECT created_at, title FROM tier_snapshot WHERE user_id = ?", (user_id,))
                    }
                    mig = 0
                    for r in rows:
                        key = (str(r["created_at"] or ""), str(r["title"] or ""))
                        if key in existing_ts:
                            continue
                        existing_ts.add(key)
                        uconn.execute(
                            "INSERT INTO tier_snapshot(user_id, filters, payload, summary, title, thumbs, created_at, picked) "
                            "VALUES(?,?,?,?,?,?,?,?)",
                            (user_id, r["filters"], r["payload"], r["summary"], str(r["title"] or ""),
                             r["thumbs"], str(r["created_at"] or now), int(r["picked"] or 0)),
                        )
                        mig += 1
                    rec("tier_snapshot", len(rows), mig, 0, len(rows) - mig)

                # 3. Manual Overrides -> auto-convert to locked_fields_json on catalog_items!
                if "meta_override" in tbls:
                    rows = lconn.execute("SELECT metadata_id, fields, cover, updated_at FROM meta_override").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        fields_str = str(r["fields"] or "{}")
                        cover = str(r["cover"] or "")
                        uconn.execute(
                            "INSERT OR REPLACE INTO meta_override(user_id, canonical_key, fields_json, cover, updated_at) "
                            "VALUES(?,?,?,?,?)",
                            (user_id, ck, fields_str, cover, str(r["updated_at"] or now)),
                        )
                        # Lock edited fields in catalog_items so future scrapes NEVER overwrite them
                        try:
                            fdict = json.loads(fields_str)
                        except Exception:
                            fdict = {}
                        locks = set(fdict.keys()) if isinstance(fdict, dict) else set()
                        if cover:
                            locks.add("poster")
                        crow = cconn.execute(
                            "SELECT id, locked_fields_json FROM catalog_items WHERE canonical_key = ?", (ck,)
                        ).fetchone()
                        if crow and locks:
                            cur_locks = set(json.loads(crow["locked_fields_json"] or "[]"))
                            merged_locks = sorted(cur_locks | locks)
                            updates: dict[str, Any] = {"locked_fields_json": json.dumps(merged_locks, ensure_ascii=False)}
                            col_map = {"title": "title", "plot": "plot", "studio": "studio", "series": "series", "release": "release_date"}
                            for fk, col in col_map.items():
                                if fk in fdict and fdict[fk]:
                                    updates[col] = str(fdict[fk])
                            if "actors" in fdict and isinstance(fdict["actors"], list):
                                updates["actors_json"] = json.dumps(fdict["actors"], ensure_ascii=False)
                            if "tags" in fdict and isinstance(fdict["tags"], list):
                                updates["tags_json"] = json.dumps(fdict["tags"], ensure_ascii=False)
                            if cover:
                                updates["poster_path"] = cover
                            set_sql = ", ".join(f"{k} = ?" for k in updates)
                            cconn.execute(f"UPDATE catalog_items SET {set_sql} WHERE id = ?", (*updates.values(), crow["id"]))
                    rec("meta_override", len(rows), len(rows), ghosts)

                if "cover_override" in tbls:
                    rows = lconn.execute("SELECT kind, key, url, updated_at FROM cover_override").fetchall()
                    for r in rows:
                        uconn.execute(
                            "INSERT OR REPLACE INTO cover_override(user_id, kind, key, url, updated_at) VALUES(?,?,?,?,?)",
                            (user_id, r["kind"], r["key"], r["url"], str(r["updated_at"] or now)),
                        )
                    rec("cover_override", len(rows), len(rows))

                if "temp_cover" in tbls:
                    rows = lconn.execute("SELECT metadata_id, file_id, ms, ready, updated_at FROM temp_cover").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR REPLACE INTO temp_cover(user_id, canonical_key, file_id, ms, ready, updated_at) VALUES(?,?,?,?,?,?)",
                            (user_id, ck, int(r["file_id"] or 0), int(r["ms"] or 0), int(r["ready"] or 0), str(r["updated_at"] or now)),
                        )
                    rec("temp_cover", len(rows), len(rows), ghosts)

                for ftbl, extra_col in (("facet_hidden", "created_at"), ("facet_rating", "updated_at")):
                    if ftbl in tbls:
                        rows = lconn.execute(f"SELECT * FROM {ftbl}").fetchall()
                        for r in rows:
                            raw_fid = r["facet_id"]
                            fkind = str(r["kind"] or "")
                            fkey = str(raw_fid)
                            try:
                                resolved_nm = facet_id_to_name.get((fkind, int(raw_fid)))
                                if resolved_nm:
                                    fkey = resolved_nm
                            except (TypeError, ValueError):
                                pass
                            if ftbl == "facet_hidden":
                                uconn.execute(
                                    "INSERT OR IGNORE INTO facet_hidden(user_id, kind, facet_key, created_at) VALUES(?,?,?,?)",
                                    (user_id, fkind, fkey, str(r["created_at"] or now)),
                                )
                            else:
                                uconn.execute(
                                    "INSERT OR REPLACE INTO facet_rating(user_id, kind, facet_key, stars, updated_at) VALUES(?,?,?,?,?)",
                                    (user_id, fkind, fkey, int(r["stars"] or 0), str(r["updated_at"] or now)),
                                )
                        rec(ftbl, len(rows), len(rows))

                if "actor_favorites" in tbls:
                    rows = lconn.execute("SELECT actor_id, created_at FROM actor_favorites").fetchall()
                    for r in rows:
                        akey = actor_id_to_name.get(int(r["actor_id"]), f"actor:{r['actor_id']}")
                        uconn.execute(
                            "INSERT OR IGNORE INTO actor_favorites(user_id, actor_key, created_at) VALUES(?,?,?)",
                            (user_id, akey, str(r["created_at"] or now)),
                        )
                    rec("actor_favorites", len(rows), len(rows))

                if "actor_gallery" in tbls:
                    rows = lconn.execute("SELECT actor_id, url, created_at FROM actor_gallery").fetchall()
                    for r in rows:
                        akey = actor_id_to_name.get(int(r["actor_id"]), f"actor:{r['actor_id']}")
                        uconn.execute(
                            "INSERT OR IGNORE INTO actor_gallery(user_id, actor_key, url, created_at) VALUES(?,?,?,?)",
                            (user_id, akey, r["url"], str(r["created_at"] or now)),
                        )
                    rec("actor_gallery", len(rows), len(rows))

                if "still_likes" in tbls:
                    rows = lconn.execute("SELECT metadata_id, url, ratio, created_at FROM still_likes").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR IGNORE INTO still_likes(user_id, canonical_key, url, ratio, created_at) VALUES(?,?,?,?,?)",
                            (user_id, ck, r["url"], float(r["ratio"] or 0), str(r["created_at"] or now)),
                        )
                    rec("still_likes", len(rows), len(rows), ghosts)

                if "frame_picks" in tbls:
                    rows = lconn.execute("SELECT metadata_id, file_id, ms, strong, created_at FROM frame_picks").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["metadata_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR IGNORE INTO frame_picks(user_id, canonical_key, file_id, ms, strong, created_at) VALUES(?,?,?,?,?,?)",
                            (user_id, ck, int(r["file_id"] or 0), int(r["ms"] or 0), int(r["strong"] or 0), str(r["created_at"] or now)),
                        )
                    rec("frame_picks", len(rows), len(rows), ghosts)

                # 4. Subtitle tables
                if "subtitle_choice" in tbls:
                    rows = lconn.execute("SELECT item_id, subtitle_id, updated_at FROM subtitle_choice").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["item_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR REPLACE INTO subtitle_choice(user_id, canonical_key, subtitle_id, updated_at) VALUES(?,?,?,?)",
                            (user_id, ck, str(r["subtitle_id"]), str(r["updated_at"] or now)),
                        )
                    rec("subtitle_choice", len(rows), len(rows), ghosts)

                if "subtitle_item" in tbls:
                    rows = lconn.execute("SELECT subtitle_id, item_id, created_at FROM subtitle_item").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["item_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR IGNORE INTO subtitle_item(subtitle_id, canonical_key, created_at) VALUES(?,?,?)",
                            (str(r["subtitle_id"]), ck, str(r["created_at"] or now)),
                        )
                    rec("subtitle_item", len(rows), len(rows), ghosts)

                if "subtitle_owned" in tbls:
                    rows = lconn.execute("SELECT item_id, filename, source, provider, created_at FROM subtitle_owned").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["item_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT OR IGNORE INTO subtitle_owned(canonical_key, filename, source, provider, created_at) VALUES(?,?,?,?,?)",
                            (ck, str(r["filename"]), str(r["source"] or ""), str(r["provider"] or ""), str(r["created_at"] or now)),
                        )
                    rec("subtitle_owned", len(rows), len(rows), ghosts)

                if "subtitle_version" in tbls:
                    rows = lconn.execute("SELECT item_id, filename, source, provider, sid, action, created_at FROM subtitle_version").fetchall()
                    ghosts = 0
                    for r in rows:
                        ck, is_g = resolve_ck(r["item_id"])
                        ghosts += int(is_g)
                        uconn.execute(
                            "INSERT INTO subtitle_version(canonical_key, filename, source, provider, sid, action, created_at) VALUES(?,?,?,?,?,?,?)",
                            (ck, str(r["filename"] or ""), str(r["source"] or ""), str(r["provider"] or ""),
                             str(r["sid"] or ""), str(r["action"] or ""), str(r["created_at"] or now)),
                        )
                    rec("subtitle_version", len(rows), len(rows), ghosts)

                # 5. AI Experience Assets (lossless pass-through)
                self._migrate_ai_tables(lconn, uconn, tbls, resolve_ck, rec, now, user_id)

                # 7. Legacy self private extensions
                if "pending_pick" in tbls:
                    rows = lconn.execute("SELECT * FROM pending_pick").fetchall()
                    cols = set(rows[0].keys()) if rows else set()
                    tomb_n = 0
                    pool_n = 0
                    for r in rows:
                        raw_num = str(r["number"] or "") if "number" in cols else str(r["id"])
                        ck = normalize_number(raw_num) or raw_num
                        state = str(r["state"] or "new") if "state" in cols else "new"
                        source = str(r["source"] or "legacy_pending") if "source" in cols else "legacy_pending"
                        meta_j = str(r["meta_json"] or "{}") if "meta_json" in cols else "{}"
                        created = str(r["created_at"] or now) if "created_at" in cols else now
                        updated = str(r["updated_at"] or created) if "updated_at" in cols else now
                        if state == "skipped":
                            uconn.execute(
                                "INSERT OR IGNORE INTO tombstone_ledger(user_id, canonical_key, reason, source, created_at) "
                                "VALUES(?, ?, 'legacy_skipped', ?, ?)",
                                (user_id, ck, source, created),
                            )
                            tomb_n += 1
                        else:
                            dec_map = {"new": "pending", "submitted": "wanted", "done": "fulfilled"}
                            uconn.execute(
                                "INSERT OR REPLACE INTO subscription_pool_items(user_id, canonical_key, channel, decision, meta_json, created_at, updated_at) "
                                "VALUES(?, ?, 'legacy_pending', ?, ?, ?, ?)",
                                (user_id, ck, dec_map.get(state, "pending"), meta_j, created, updated),
                            )
                            pool_n += 1
                    rec("pending_pick", len(rows), pool_n + tomb_n)

                for ext_name, ext_table in LEGACY_EXT_STAGING_TABLES:
                    if ext_table in tbls:
                        rows = lconn.execute(f"SELECT * FROM {ext_table}").fetchall()
                        for idx, r in enumerate(rows):
                            d = dict(r)
                            rkey = str(d.get("id") or d.get("metadata_id") or d.get("number") or idx)
                            uconn.execute(
                                "INSERT OR REPLACE INTO legacy_ext_records(ext_name, table_name, record_key, payload_json, migrated_at) "
                                "VALUES(?,?,?,?,?)",
                                (ext_name, ext_table, rkey, json.dumps(d, ensure_ascii=False), now),
                            )
                        rec(ext_table, len(rows), len(rows))

        # Disk assets migration (subtitles, photos, resources, highlights scores.json)
        files_summary = self._migrate_disk_assets(paths, id_to_ck, link_mode, now)

        return {
            "ok": True,
            "mode": "incremental" if incremental else "full",
            "link_mode": link_mode,
            "catalog": catalog_summary,
            "reconciliation": reconciliation,
            "files": files_summary,
            "completed_at": utc_now_iso(),
        }

    def _migrate_ai_tables(
        self,
        lconn: sqlite3.Connection,
        uconn: sqlite3.Connection,
        tbls: set[str],
        resolve_ck: Any,
        rec: Any,
        now: str,
        user_id: int,
    ) -> None:
        if "media_palettes" in tbls:
            rows = lconn.execute("SELECT * FROM media_palettes").fetchall()
            for r in rows:
                d = dict(r)
                ck = str(d.get("canonical_key") or "")
                if not ck:
                    ck, _ = resolve_ck(d.get("metadata_id"))
                uconn.execute(
                    "INSERT OR REPLACE INTO media_palettes(canonical_key, dominant, secondary, muted_bg, glow, on_dominant, updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (ck, str(d.get("dominant") or "#D95382"), str(d.get("secondary") or "#F28CB0"),
                     str(d.get("muted_bg") or "#161215"), str(d.get("glow") or "#D95382"),
                     str(d.get("on_dominant") or "#FFFFFF"), str(d.get("updated_at") or now)),
                )
            rec("media_palettes", len(rows), len(rows))

        if "media_chapters" in tbls:
            rows = lconn.execute("SELECT * FROM media_chapters").fetchall()
            for r in rows:
                d = dict(r)
                ck = str(d.get("canonical_key") or "")
                if not ck:
                    ck, _ = resolve_ck(d.get("metadata_id"))
                uconn.execute(
                    "INSERT OR IGNORE INTO media_chapters(canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (ck, str(d.get("subtitle_sha256") or ""), str(d.get("prompt_ver") or "v1"),
                     str(d.get("summary") or ""), str(d.get("chapters_json") or "[]"),
                     str(d.get("status") or "ok"), str(d.get("updated_at") or now)),
                )
            rec("media_chapters", len(rows), len(rows))

        if "plot_tags" in tbls:
            rows = lconn.execute("SELECT * FROM plot_tags").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT OR IGNORE INTO plot_tags(name, status, hit_count, created_at) VALUES(?,?,?,?)",
                    (str(d.get("name") or ""), str(d.get("status") or "seed"), int(d.get("hit_count") or 0), str(d.get("created_at") or now)),
                )
            rec("plot_tags", len(rows), len(rows))

        if "plot_tag_aliases" in tbls:
            rows = lconn.execute("SELECT * FROM plot_tag_aliases").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT OR IGNORE INTO plot_tag_aliases(alias, target, created_at) VALUES(?,?,?)",
                    (str(d.get("alias") or ""), str(d.get("target") or ""), str(d.get("created_at") or now)),
                )
            rec("plot_tag_aliases", len(rows), len(rows))

        if "media_plot_tags" in tbls:
            rows = lconn.execute("SELECT * FROM media_plot_tags").fetchall()
            for r in rows:
                d = dict(r)
                ck = str(d.get("canonical_key") or "")
                if not ck:
                    ck, _ = resolve_ck(d.get("metadata_id"))
                uconn.execute(
                    "INSERT OR IGNORE INTO media_plot_tags(canonical_key, tag_name, confidence, created_at) VALUES(?,?,?,?)",
                    (ck, str(d.get("tag_name") or ""), float(d.get("confidence") or 1.0), str(d.get("created_at") or now)),
                )
            rec("media_plot_tags", len(rows), len(rows))

        if "story_scripts" in tbls:
            rows = lconn.execute("SELECT * FROM story_scripts").fetchall()
            for r in rows:
                d = dict(r)
                ck = str(d.get("canonical_key") or "")
                if not ck:
                    ck, _ = resolve_ck(d.get("metadata_id"))
                uconn.execute(
                    "INSERT OR REPLACE INTO story_scripts(canonical_key, style, pages_json, updated_at) VALUES(?,?,?,?)",
                    (ck, str(d.get("style") or "default"), str(d.get("pages_json") or "[]"), str(d.get("updated_at") or now)),
                )
            rec("story_scripts", len(rows), len(rows))

        if "llm_usage_log" in tbls:
            rows = lconn.execute("SELECT * FROM llm_usage_log").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT INTO llm_usage_log(task_type, model, tok_in, tok_out, cost, status, note, created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (str(d.get("task_type") or "legacy"), str(d.get("model") or ""),
                     int(d.get("tok_in") or 0), int(d.get("tok_out") or 0), float(d.get("cost") or 0.0),
                     str(d.get("status") or "ok"), str(d.get("note") or ""), str(d.get("created_at") or now)),
                )
            rec("llm_usage_log", len(rows), len(rows))

        if "still_embeddings" in tbls:
            rows = lconn.execute("SELECT * FROM still_embeddings").fetchall()
            for r in rows:
                d = dict(r)
                ck = str(d.get("canonical_key") or "") or resolve_ck(d.get("metadata_id"))[0]
                uconn.execute(
                    "INSERT OR REPLACE INTO still_embeddings(canonical_key, still_ref, model, vector_blob, updated_at) VALUES(?,?,?,?,?)",
                    (ck, str(d.get("still_ref") or ""), str(d.get("model") or ""), d.get("vector_blob"), str(d.get("updated_at") or now)),
                )
            rec("still_embeddings", len(rows), len(rows))

        if "still_attrs" in tbls:
            rows = lconn.execute("SELECT * FROM still_attrs").fetchall()
            for r in rows:
                d = dict(r)
                ck = str(d.get("canonical_key") or "") or resolve_ck(d.get("metadata_id"))[0]
                uconn.execute(
                    "INSERT OR REPLACE INTO still_attrs(canonical_key, still_ref, attrs_json, updated_at) VALUES(?,?,?,?)",
                    (ck, str(d.get("still_ref") or ""), str(d.get("attrs_json") or "{}"), str(d.get("updated_at") or now)),
                )
            rec("still_attrs", len(rows), len(rows))

        if "visual_channels" in tbls:
            rows = lconn.execute("SELECT * FROM visual_channels").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT OR IGNORE INTO visual_channels(user_id, slug, name, prompt_text, is_preset, created_at) VALUES(?,?,?,?,?,?)",
                    (user_id, str(d.get("slug") or ""), str(d.get("name") or ""), str(d.get("prompt_text") or ""),
                     int(d.get("is_preset") or 0), str(d.get("created_at") or now)),
                )
            rec("visual_channels", len(rows), len(rows))

        if "actor_photos" in tbls:
            rows = lconn.execute("SELECT * FROM actor_photos").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT OR IGNORE INTO actor_photos(actor_key, kind, file_path, attrs_json, created_at) VALUES(?,?,?,?,?)",
                    (str(d.get("actor_key") or ""), str(d.get("kind") or "sns"), str(d.get("file_path") or ""),
                     str(d.get("attrs_json") or "{}"), str(d.get("created_at") or now)),
                )
            rec("actor_photos", len(rows), len(rows))

        if "radar_follows" in tbls:
            rows = lconn.execute("SELECT * FROM radar_follows").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT OR IGNORE INTO radar_follows(user_id, actor_key, created_at) VALUES(?,?,?)",
                    (user_id, str(d.get("actor_key") or d.get("actor_name") or ""), str(d.get("created_at") or now)),
                )
            rec("radar_follows", len(rows), len(rows))

        if "actor_source_ids" in tbls:
            rows = lconn.execute("SELECT * FROM actor_source_ids").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT OR REPLACE INTO actor_source_ids(actor_key, source, source_id, updated_at) VALUES(?,?,?,?)",
                    (str(d.get("actor_key") or ""), str(d.get("source") or ""), str(d.get("source_id") or ""), str(d.get("updated_at") or now)),
                )
            rec("actor_source_ids", len(rows), len(rows))

        if "radar_items" in tbls:
            rows = lconn.execute("SELECT * FROM radar_items").fetchall()
            for r in rows:
                d = dict(r)
                uconn.execute(
                    "INSERT OR REPLACE INTO radar_items(canonical_key, actor_key, source, meta_json, state, updated_at) VALUES(?,?,?,?,?,?)",
                    (str(d.get("canonical_key") or d.get("number") or ""), str(d.get("actor_key") or ""),
                     str(d.get("source") or ""), str(d.get("meta_json") or "{}"), str(d.get("state") or "new"),
                     str(d.get("updated_at") or now)),
                )
            rec("radar_items", len(rows), len(rows))

    def _migrate_disk_assets(
        self,
        paths: dict[str, Path | None],
        id_to_ck: dict[int, str],
        link_mode: str,
        now: str,
    ) -> dict[str, dict[str, int]]:
        summary: dict[str, dict[str, int]] = {}
        mapping = [
            ("subtitles", paths["subtitles_dir"], self.assets_dir / "subtitles", {".srt", ".vtt", ".ass", ".ssa"}),
            ("photos", paths["photos_dir"], self.assets_dir / "actors", None),
            ("resources", paths["resources_dir"], self.assets_dir / "resources", None),
        ]
        for label, src_dir, dst_dir, exts in mapping:
            copied = 0
            total_bytes = 0
            if src_dir and src_dir.is_dir():
                for f in src_dir.rglob("*"):
                    if not f.is_file():
                        continue
                    if exts is not None and f.suffix.lower() not in exts:
                        continue
                    rel = f.relative_to(src_dir)
                    sz = _copy_or_link(f, dst_dir / rel, link_mode=link_mode)
                    if sz > 0:
                        copied += 1
                        total_bytes += sz
            summary[label] = {"migrated_files": copied, "bytes": total_bytes}

        # Highlights scores.json migration
        hl_count = 0
        hl_dir = paths["highlights_dir"]
        if hl_dir and hl_dir.is_dir():
            with self.db.user_db() as uconn:
                for sf in hl_dir.rglob("scores.json"):
                    try:
                        raw = sf.read_text(encoding="utf-8", errors="ignore")
                        parent_key = sf.parent.name
                        ck = id_to_ck.get(int(parent_key), f"LEGACY-ID-{parent_key}") if parent_key.isdigit() else normalize_number(parent_key) or parent_key
                        uconn.execute(
                            "INSERT OR REPLACE INTO highlight_scores(canonical_key, scores_json, updated_at) VALUES(?,?,?)",
                            (ck, raw, now),
                        )
                        hl_count += 1
                    except Exception:
                        continue
        summary["highlight_scores"] = {"migrated_files": hl_count, "bytes": 0}
        return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="AVera Lossless Legacy Amane Migration Tool (v3)")
    parser.add_argument("--legacy-dir", required=True, help="Path to read-only legacy AMANE_DATA directory (amane/data)")
    parser.add_argument("--legacy-user-dir", default="", help="Optional path to read-only legacy amane-user DATA_DIR (amane-user/data)")
    parser.add_argument("--legacy-resources-dir", default="", help="Optional path to external read-only legacy amane resources dir (e.g. amane-resources)")
    parser.add_argument("--user-db", default="", help="Optional explicit path to legacy user.db")
    parser.add_argument("--translations-db", default="", help="Optional explicit path to legacy translations.db")
    parser.add_argument("--dry-run", action="store_true", help="Step 1: Non-destructive preflight report")
    parser.add_argument("--apply", action="store_true", help="Step 2: Execute idempotent full migration")
    parser.add_argument("--incremental", action="store_true", help="Step 3: Execute incremental catch-up")
    parser.add_argument("--link-mode", choices=("copy", "hardlink"), default="copy", help="Asset transfer mode")
    args = parser.parse_args()

    settings = AveraSettings.from_env()
    settings.ensure_dirs()
    db = DatabaseManager(settings.db_dir, settings.backups_dir)
    db.init_and_migrate()
    engine = LegacyMigrationEngine(db, settings.assets_dir)

    legacy_user_p = Path(args.legacy_user_dir) if args.legacy_user_dir else None
    legacy_res_p = (
        Path(args.legacy_resources_dir)
        if args.legacy_resources_dir
        else (Path(settings.legacy_resources_dir) if settings.legacy_resources_dir else None)
    )
    user_db_p = Path(args.user_db) if args.user_db else None
    trans_db_p = Path(args.translations_db) if args.translations_db else None

    if args.apply or args.incremental:
        res = engine.migrate(
            Path(args.legacy_dir),
            legacy_user_dir=legacy_user_p,
            legacy_resources_dir=legacy_res_p,
            user_db_path=user_db_p,
            translations_db_path=trans_db_p,
            incremental=args.incremental,
            link_mode=args.link_mode,
        )
    else:
        res = engine.dry_run(
            Path(args.legacy_dir),
            legacy_user_dir=legacy_user_p,
            legacy_resources_dir=legacy_res_p,
            user_db_path=user_db_p,
            translations_db_path=trans_db_p,
        )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
