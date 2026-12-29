"""Online hot backup, retention pruning, and portable canonical_key export/import/rollback."""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from collections import Counter
import json
import os
import secrets
import shutil
import sqlite3
import threading
import zipfile
from pathlib import Path
from typing import Any

from server.config import VERSION
from server.domains.storage_usage import linked, trim_zips
from server.domains.playback_history import merge_imported_progress
from server.db.connection import DatabaseManager, sqlite_hot_copy, utc_now_iso

PORTABLE_BACKUP_FORMAT = "avera.portable.v1"
_HOT_BACKUP_LOCK = threading.Lock()


class BackupSpaceError(OSError):
    """There is not enough free space for both backup stages."""

_PORTABLE_SCOPE = {
    "kind": "portable_user_json",
    "included": ["favorites", "ratings", "watch_history_and_progress", "watch_later", "collections", "subtitle_choices", "personal_tags", "annotations", "comments", "frame_picks", "visible_library_chapters", "smart_collections", "moment_playlists", "radar_follows", "manual_metadata_overrides", "tombstones", "tier_snapshots"],
    "excluded": ["original_video_files", "external_subtitle_files", "thumbnail_and_animation_cache"],
}
_HOT_SCOPE = {
    "kind": "server_hot_zip",
    "included": ["user_database", "non_secret_settings_summary", "catalog_locked_fields_summary"],
    "excluded": ["catalog_database", "original_video_files", "external_subtitle_files", "thumbnail_and_animation_cache"],
}


def _import_scope(payload: dict[str, Any], on) -> dict[str, Any]:
    # Describe the supplied package, including older packages with absent sections.
    mapping = {
        "favorites": ("items", "favorites"), "ratings": ("items", "ratings"),
        "watch_history_and_progress": ("items", "history"), "watch_later": ("items", "watch_later"),
        "collections": ("items", "collections"), "subtitle_choices": ("subtitle_choices", "subtitle_choices"),
        "personal_tags": ("personal_tags", "personal_tags"), "annotations": ("annotations", "annotations"),
        "comments": ("user_comments", "user_comments"), "frame_picks": ("frame_picks", "frame_picks"),
        "visible_library_chapters": ("ai_chapters", "ai_chapters"), "smart_collections": ("smart_collections", "smart_collections"),
        "moment_playlists": ("moment_playlists", "moment_playlists"), "radar_follows": ("radar_follows", "radar_follows"),
        "manual_metadata_overrides": ("meta_overrides", "meta_overrides"),
        "tombstones": ("tombstones", "tombstones"), "tier_snapshots": ("tier_snapshots", "tier_snapshots"),
    }
    included = [name for name, (field, kind) in mapping.items() if field in payload and on(kind)]
    if "collection_definitions" in payload and on("collections") and "collections" not in included:
        included.append("collections")
    if "cover_overrides" in payload and on("meta_overrides") and "manual_metadata_overrides" not in included:
        included.append("manual_metadata_overrides")
    return {"kind": _PORTABLE_SCOPE["kind"], "included": included, "excluded": list(_PORTABLE_SCOPE["excluded"])}


# Parent tables precede children so restored rows can satisfy foreign keys.
_JOURNAL_TABLES = (
    "personal_tags", "subtitle_choice", "favorites", "user_ratings", "history", "history_versions", "watch_later",
    "collections", "collection_items", "tombstone_ledger", "tier_snapshot",
    "annotations", "user_comments", "frame_picks", "media_chapters", "smart_collections",
    "moment_playlists", "moment_playlist_items", "radar_follows", "meta_override", "cover_override",
)


def _journal_state(conn, user_id: int) -> dict[str, dict[str, dict]]:
    state = {}
    for table in _JOURNAL_TABLES:
        if table == "media_chapters":
            where, args = "", ()
        elif table == "moment_playlist_items":
            where, args = " WHERE playlist_id IN (SELECT id FROM moment_playlists WHERE user_id=?)", (user_id,)
        else:
            where, args = " WHERE user_id=?", (user_id,)
        state[table] = {str(row["_journal_rowid"]): {k: row[k] for k in row.keys() if k != "_journal_rowid"}
                        for row in conn.execute(f'SELECT rowid AS _journal_rowid,* FROM "{table}"{where}', args)}
    return state


def _journal_diff(before, after):
    return {table: {key: [before[table].get(key), after[table].get(key)]
                    for key in before[table].keys() | after[table].keys()
                    if before[table].get(key) != after[table].get(key)}
            for table in _JOURNAL_TABLES}


def _undo_rows(conn, table, changes):
    """Re-pair both sides of a rowid journal by the table's actual primary key."""
    columns = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")') if r[5]]
    if not columns:
        raise ValueError("无法核实撤销记录的主键。")
    where = " AND ".join(f'"{col}"=?' for col in columns)
    pairs = {}
    for change in changes.values():
        for side, row in enumerate(change):
            if row is not None:
                key = tuple(row[col] for col in columns)
                pairs.setdefault(key, [None, None])[side] = row
    return [(where, key, before, after) for key, (before, after) in pairs.items() if before != after]


def _has_references(conn, table: str, row: dict) -> bool:
    # A later-added child must prevent a cascading delete of its parent.
    for other in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        name = other[0]
        if not name.replace("_", "").isalnum():
            continue
        for fk in conn.execute(f'PRAGMA foreign_key_list("{name}")').fetchall():
            if fk[2] != table or fk[4] not in row:
                continue
            column = str(fk[3]).replace('"', '""')
            if conn.execute(f'SELECT 1 FROM "{name}" WHERE "{column}"=? LIMIT 1', (row[fk[4]],)).fetchone():
                return True
    return False


class BackupManager:
    def __init__(self, db: DatabaseManager, backups_dir: Path, retention: int = 14) -> None:
        self.db = db
        self.backups_dir = Path(backups_dir)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self.retention = max(1, retention)

    def create_hot_backup(self, kind: str = "manual", note: str = "") -> dict[str, Any]:
        """Hot backup user.db (via SQLite Online Backup API) + non-secret config + manual locks into a zip."""
        with _HOT_BACKUP_LOCK:
            return self._create_hot_backup(kind, note)

    def _create_hot_backup(self, kind: str, note: str) -> dict[str, Any]:
        # A hot snapshot and its zip coexist until the zip has been checked.
        # Estimate from SQLite's current pages, including pages still in WAL.
        with self.db.user_db() as conn:
            pages = conn.execute("PRAGMA page_count").fetchone()[0]
            page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        required = 2 * pages * page_size + 64 * 1024 * 1024
        if shutil.disk_usage(self.backups_dir).free < required:
            raise BackupSpaceError("备份位置可用空间不足，请清理空间后重试。")
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "_" + secrets.token_hex(4)
        tmp_user = self.backups_dir / f".tmp_user_{stamp}.db"
        try:
            return self._finish_hot_backup(kind, note, stamp, tmp_user)
        finally:
            tmp_user.unlink(missing_ok=True)

    def _finish_hot_backup(self, kind: str, note: str, stamp: str, tmp_user: Path) -> dict[str, Any]:
        sqlite_hot_copy(self.db.user_path, tmp_user)

        # Collect non-secret settings & manual locked fields summary
        with self.db.user_db() as uconn:
            settings_rows = uconn.execute(
                "SELECT key, value_json FROM app_settings WHERE is_secret = 0"
            ).fetchall()
            tombstones = [
                dict(r) for r in uconn.execute("SELECT * FROM tombstone_ledger").fetchall()
            ]
        with self.db.catalog_db() as cconn:
            locked_rows = [
                {"canonical_key": r["canonical_key"], "locked_fields": json.loads(r["locked_fields_json"] or "[]")}
                for r in cconn.execute(
                    "SELECT canonical_key, locked_fields_json FROM catalog_items WHERE locked_fields_json != '[]'"
                ).fetchall()
            ]

        meta = {
            "scope_manifest": _HOT_SCOPE,
            "format": "avera.hotbackup.v1",
            "version": VERSION,
            "kind": kind,
            "note": note,
            "created_at": utc_now_iso(),
            "settings": {r["key"]: json.loads(r["value_json"]) for r in settings_rows},
            "locked_fields": locked_rows,
            "tombstones_count": len(tombstones),
        }

        zip_name = f"avera_hot_{kind}_{stamp}.zip"
        zip_path = self.backups_dir / zip_name
        tmp_zip = self.backups_dir / f".{zip_name}.tmp"
        try:
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(tmp_user, arcname="user.db")
                zf.writestr("manifest.json", json.dumps(meta, ensure_ascii=False, indent=2))
            with zipfile.ZipFile(tmp_zip) as zf:
                if zf.testzip() is not None:
                    raise ValueError("Invalid backup archive")
            os.replace(tmp_zip, zip_path)
        finally:
            tmp_zip.unlink(missing_ok=True)

        size_bytes = zip_path.stat().st_size
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO backup_history(filename, kind, size_bytes, note, created_at) VALUES(?,?,?,?,?)",
                (zip_name, kind, size_bytes, note, meta["created_at"]),
            )

        pruned = self.prune_hot_backups()
        return {
            "ok": True,
            "filename": zip_name,
            "kind": kind,
            "size_bytes": size_bytes,
            "created_at": meta["created_at"],
            "pruned": pruned,
            "scope_manifest": _HOT_SCOPE,
        }

    def prune_hot_backups(self) -> int:
        # Upgrade snapshots have separate per-database retention in DatabaseManager.
        obsolete, _, _ = trim_zips(self.backups_dir, self.retention, automatic=True)
        removed = 0
        for path in obsolete:
            path.unlink()
            removed += 1
        return removed

    def _prune_imports(self, user_id: int) -> None:
        if linked(self.backups_dir):
            return
        prefix = f"pre_import_u{int(user_id)}_"
        with self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            names = {row[0] for row in conn.execute(
                "SELECT snapshot FROM backup_import_journal WHERE user_id=?", (user_id,)
            )}
            paths = sorted((p for p in self.backups_dir.glob(prefix + "*.json") if not linked(p)),
                           key=lambda p: p.name, reverse=True)
            for old in paths[self.retention:]:
                try:
                    old.unlink()
                except OSError:
                    continue  # Keep the journal until a subsequent rotation succeeds.
            for name in names:
                if not re.fullmatch(prefix + r"[0-9]+T[0-9]+Z(?:_[a-f0-9]+)?\.json", name):
                    continue
                try:
                    (self.backups_dir / name).lstat()
                except FileNotFoundError:
                    conn.execute("DELETE FROM backup_import_journal WHERE snapshot=? AND user_id=?", (name, user_id))
                except OSError:
                    continue

    def list_backups(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in sorted(self.backups_dir.glob("avera_hot_*.zip"), key=lambda x: x.stat().st_mtime, reverse=True):
            out.append({
                "filename": p.name,
                "scope_manifest": _HOT_SCOPE,
                "size_bytes": p.stat().st_size,
                "modified_at": dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z"),
            })
        return out

    def _source_refs(self, keys: set[str]) -> dict[tuple[str, str], tuple[str, str]]:
        """Opaque same-install references. Never serialize source paths or stream URLs."""
        if not keys:
            return {}
        try:
            install = (self.db.db_dir / ".server_id").read_text(encoding="utf-8").strip()
        except OSError:
            install = ""
        refs = {}
        with self.db.catalog_db() as conn:
            for row in conn.execute(
                "SELECT i.canonical_key,s.id,s.provider,s.library_key,s.file_path,s.external_id,s.created_at,"
                "s.oshash,s.file_size FROM catalog_items i JOIN catalog_sources s ON i.id=s.item_id "
                "WHERE i.canonical_key IN (SELECT value FROM json_each(?))", (json.dumps(list(keys)),),
            ):
                h, size = str(row["oshash"] or "").lower(), int(row["file_size"] or 0)
                stamp = f"{h}:{size}" if size and re.fullmatch("[a-f0-9]{16}", h) else ""
                local = json.dumps([install, *tuple(row)[:7]])
                proof = hashlib.sha256(local.encode()).hexdigest() if install else ""
                refs[row["canonical_key"], f'f{row["id"]}'] = (proof, stamp)
        return refs

    def export_portable(self, user_id: int = 1, *, allowed_library_keys: set[str] | None = None) -> dict[str, Any]:
        """Portable canonical_key-anchored JSON export (survives NAS/source switches)."""
        with self.db.user_db() as uconn:
            personal_tags = [dict(r) for r in uconn.execute("SELECT canonical_key,name,origin,removed,updated_at FROM personal_tags WHERE user_id=?", (user_id,))]
            subtitle_choices = [dict(r) for r in uconn.execute(
                "SELECT canonical_key,subtitle_id,updated_at FROM subtitle_choice WHERE user_id=?", (user_id,)
            )]
            for choice in subtitle_choices:
                choice["disabled"] = choice["subtitle_id"] == ""
            favs = {
                r["canonical_key"]: r["created_at"]
                for r in uconn.execute("SELECT canonical_key, created_at FROM favorites WHERE user_id = ?", (user_id,))
            }
            hist = {
                r["canonical_key"]: dict(r)
                for r in uconn.execute(
                    "SELECT canonical_key, position, duration, played_at, client_ts, finished, plays, file_key, source_stamp "
                    "FROM history WHERE user_id = ?",
                    (user_id,),
                )
            }
            for row in uconn.execute(
                "SELECT canonical_key,position,duration,played_at,client_ts,finished,file_key,source_stamp "
                "FROM history_versions WHERE user_id=? ORDER BY canonical_key,file_key", (user_id,),
            ):
                if row["canonical_key"] in hist:
                    hist[row["canonical_key"]].setdefault("versions", []).append(dict(row))
            later = {
                r["canonical_key"]: r["created_at"]
                for r in uconn.execute("SELECT canonical_key, created_at FROM watch_later WHERE user_id = ?", (user_id,))
            }
            ratings = list(uconn.execute(
                "SELECT canonical_key, score, updated_at FROM user_ratings WHERE user_id = ?", (user_id,)
            ))
            rates = {r["canonical_key"]: int(r["score"]) for r in ratings}
            rated_at = {r["canonical_key"]: r["updated_at"] for r in ratings}
            folders = [dict(r) for r in uconn.execute(
                "SELECT name,kind,rule_json,created_at FROM collections WHERE user_id=? ORDER BY id", (user_id,)
            )]
            colls: dict[str, list[str]] = {}
            entries: dict[str, list[dict[str, Any]]] = {}
            for r in uconn.execute(
                "SELECT c.name,i.canonical_key,i.start_ms,i.end_ms,i.note,i.created_at FROM collection_items i "
                "JOIN collections c ON c.id=i.collection_id AND c.user_id=i.user_id "
                "WHERE i.user_id=? ORDER BY c.name,i.start_ms,i.end_ms", (user_id,),
            ):
                entry = dict(r)
                ck = entry.pop("canonical_key")
                entries.setdefault(ck, []).append(entry)
                if not r["start_ms"] and not r["end_ms"]:
                    colls.setdefault(ck, []).append(r["name"])
            cover_overrides = [dict(r) for r in uconn.execute(
                "SELECT kind,key,url,wide,updated_at FROM cover_override WHERE user_id=?", (user_id,)
            )]
            tombstones = [
                dict(r) for r in uconn.execute(
                    "SELECT canonical_key, reason, source, created_at FROM tombstone_ledger WHERE user_id = ?",
                    (user_id,),
                )
            ]
            tier_snapshots = [
                dict(r) for r in uconn.execute(
                    "SELECT filters, payload, summary, title, thumbs, created_at, picked FROM tier_snapshot WHERE user_id = ?",
                    (user_id,),
                )
            ]
            annotations = [
                dict(r) for r in uconn.execute(
                    "SELECT canonical_key, file_key, t_ms, body, created_at, source_uid, legacy_file_key, "
                    "needs_version_match, source_stamp FROM annotations WHERE user_id = ? ORDER BY id",
                    (user_id,),
                )
            ]
            user_comments = [
                dict(r) for r in uconn.execute(
                    "SELECT canonical_key,body,created_at,updated_at, "
                    "CASE WHEN client_id LIKE 'legacy:%' THEN client_id ELSE '' END AS source_uid "
                    "FROM user_comments WHERE user_id = ? ORDER BY id",
                    (user_id,),
                )
            ]
            frame_picks = [
                dict(r) for r in uconn.execute(
                    "SELECT canonical_key, file_id, ms, strong, created_at, source_stamp, file_revision, legacy_file_id FROM frame_picks WHERE user_id = ?",
                    (user_id,),
                )
            ]
            ai_chapters = [
                dict(r) for r in uconn.execute(
                    "SELECT canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at "
                    "FROM media_chapters WHERE status = 'ok'"
                )
            ]
            smart_collections = [
                dict(r) for r in uconn.execute(
                    "SELECT name, description, rules_json, created_at, updated_at FROM smart_collections WHERE user_id = ?",
                    (user_id,),
                )
            ]
            moment_playlists = []
            for pl in uconn.execute(
                "SELECT id, name, description, created_at, updated_at, quick_save FROM moment_playlists WHERE user_id = ?",
                (user_id,),
            ).fetchall():
                pl_d = dict(pl)
                pl_d["items"] = [
                    dict(x)
                    for x in uconn.execute(
                        "SELECT canonical_key, label, start_ms, end_ms, quote_text, sort_order, created_at, file_key, "
                        "source_stamp, moment_kind, file_revision FROM moment_playlist_items WHERE playlist_id = ? ORDER BY sort_order ASC, id ASC",
                        (pl["id"],),
                    ).fetchall()
                ]
                pl_d.pop("id", None)
                moment_playlists.append(pl_d)
            radar_follows = [
                dict(r) for r in uconn.execute(
                    "SELECT actor_key, created_at FROM radar_follows WHERE user_id = ?",
                    (user_id,),
                )
            ]
            meta_overrides = [
                dict(r) for r in uconn.execute(
                    "SELECT canonical_key, fields_json, cover, wide, updated_at FROM meta_override WHERE user_id = ?",
                    (user_id,),
                )
            ]

        if allowed_library_keys is not None:
            with self.db.catalog_db() as cconn:
                visible = {r[0] for r in cconn.execute(
                    "SELECT DISTINCT i.canonical_key FROM catalog_items i JOIN catalog_sources s ON s.item_id=i.id "
                    "WHERE s.library_key IN (SELECT value FROM json_each(?))",
                    (json.dumps(sorted(allowed_library_keys)),),
                )}
            personal_tags = [r for r in personal_tags if r["canonical_key"] in visible]
            subtitle_choices = [r for r in subtitle_choices if r["canonical_key"] in visible]
            favs = {k: v for k, v in favs.items() if k in visible}
            hist = {k: v for k, v in hist.items() if k in visible}
            later = {k: v for k, v in later.items() if k in visible}
            rates = {k: v for k, v in rates.items() if k in visible}
            colls = {k: v for k, v in colls.items() if k in visible}
            entries = {k: v for k, v in entries.items() if k in visible}
            tombstones = [r for r in tombstones if r["canonical_key"] in visible]
            annotations = [r for r in annotations if r["canonical_key"] in visible]
            user_comments = [r for r in user_comments if r["canonical_key"] in visible]
            frame_picks = [r for r in frame_picks if r["canonical_key"] in visible]
            ai_chapters = [r for r in ai_chapters if r["canonical_key"] in visible]
            meta_overrides = [r for r in meta_overrides if r["canonical_key"] in visible]
            # These opaque user-defined payloads can embed arbitrary work details.
            tier_snapshots = []
            cover_overrides = []
            for playlist in moment_playlists:
                playlist["items"] = [r for r in playlist["items"] if r["canonical_key"] in visible]

        events = list(hist.values())
        events.extend(v for h in hist.values() for v in h.get("versions", []))
        events.extend(m for p in moment_playlists for m in p["items"])
        events.extend(annotations)
        for pick in frame_picks:
            pick["file_key"] = f'f{pick["file_id"]}' if pick["file_id"] > 0 else ""
        events.extend(frame_picks)
        refs = self._source_refs({e["canonical_key"] for e in events})
        for event in events:
            proof, stamp = refs.get((event["canonical_key"], event["file_key"]), ("", ""))
            event["source_ref"] = proof
            event["source_stamp"] = event["source_stamp"] or stamp

        keys = sorted(set(favs) | set(hist) | set(later) | set(rates) | set(entries))
        snap: dict[str, dict[str, Any]] = {}
        if keys:
            with self.db.catalog_db() as cconn:
                for i in range(0, len(keys), 500):
                    chunk = keys[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for r in cconn.execute(
                        f"SELECT id, canonical_key, number, title, studio FROM catalog_items WHERE canonical_key IN ({ph})",
                        tuple(chunk),
                    ):
                        snap[r["canonical_key"]] = {
                            "id": int(r["id"]),
                            "number": r["number"] or r["canonical_key"],
                            "title": r["title"] or "",
                            "studio": r["studio"] or "",
                        }

        items: list[dict[str, Any]] = []
        for ck in keys:
            s = snap.get(ck, {})
            h = hist.get(ck)
            items.append({
                "canonical_key": ck,
                "number": s.get("number", ck),
                "metadata_id": s.get("id", 0),
                "title": s.get("title", ""),
                "studio": s.get("studio", ""),
                "favorite_at": favs.get(ck, ""),
                "rating": rates.get(ck, 0),
                "rating_at": rated_at.get(ck, ""),
                "watch_later_at": later.get(ck, ""),
                "history": None
                if h is None
                else {
                    "position": float(h["position"] or 0),
                    "duration": float(h["duration"] or 0),
                    "file_key": h["file_key"],
                    "source_ref": h["source_ref"],
                    "source_stamp": h["source_stamp"],
                    "versions": h.get("versions", []),
                    "played_at": h["played_at"],
                    "client_ts": float(h.get("client_ts") or 0),
                    "finished": int(h["finished"] or 0),
                    "plays": int(h.get("plays") or 0),
                },
                "collections": colls.get(ck, []),
                "collection_entries": entries.get(ck, []),
            })

        return {
            "scope_manifest": _PORTABLE_SCOPE,
            "subtitle_choices": subtitle_choices,
            "personal_tags": personal_tags,
            "format": PORTABLE_BACKUP_FORMAT,
            "exported_at": utc_now_iso(),
            "server_version": VERSION,
            "count": len(items),
            "counts": {
                "subtitle_choices": len(subtitle_choices),
                "personal_tags": len(personal_tags),
                "favorites": len(favs),
                "ratings": len(rates),
                "history": len(hist),
                "watch_later": len(later),
                "collections": len(entries),
                "tombstones": len(tombstones),
                "tier_snapshots": len(tier_snapshots),
                "annotations": len(annotations),
                "user_comments": len(user_comments),
                "frame_picks": len(frame_picks),
                "ai_chapters": len(ai_chapters),
                "smart_collections": len(smart_collections),
                "moment_playlists": len(moment_playlists),
                "radar_follows": len(radar_follows),
                "meta_overrides": len(meta_overrides),
            },
            "items": items,
            "tombstones": tombstones,
            "tier_snapshots": tier_snapshots,
            "annotations": annotations,
            "user_comments": user_comments,
            "frame_picks": frame_picks,
            "ai_chapters": ai_chapters,
            "smart_collections": smart_collections,
            "moment_playlists": moment_playlists,
            "radar_follows": radar_follows,
            "meta_overrides": meta_overrides,
            "cover_overrides": cover_overrides,
            "collection_definitions": folders,
        }

    def _save_pre_import_snapshot(self, user_id: int = 1) -> str:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        snap = self.export_portable(user_id=user_id)
        snap["taken_at"] = utc_now_iso()
        fname = f"pre_import_u{int(user_id)}_{stamp}.json"
        (self.backups_dir / fname).write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
        return fname

    def latest_rollback_info(self, user_id: int = 1) -> dict[str, Any]:
        unavailable = {"available": False, "file": "", "taken_at": "", "counts": {}}
        latest = max(self.backups_dir.glob(f"pre_import_u{int(user_id)}_*.json"), default=None)
        if latest is None or linked(latest) or linked(self.backups_dir):
            return unavailable
        # Never silently fall back to undoing a different import.
        with self.db.user_db() as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='backup_import_journal'").fetchone():
                return unavailable
            journal = conn.execute("SELECT changes_json FROM backup_import_journal WHERE snapshot=? AND user_id=?",
                                   (latest.name, user_id)).fetchone()
        try:
            if not journal or not any(json.loads(journal[0]).values()):
                return unavailable
            data = json.loads(latest.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("format") != PORTABLE_BACKUP_FORMAT or not isinstance(data.get("items"), list):
                return unavailable
        except (OSError, ValueError, AttributeError):
            return unavailable
        return {
            "available": True,
            "file": latest.name,
            "taken_at": data.get("taken_at") or data.get("exported_at") or "",
            "counts": data.get("counts") or {},
        }

    def import_portable(
        self,
        payload: dict[str, Any],
        mode: str = "merge",
        dry_run: bool = False,
        kinds: set[str] | None = None,
        user_id: int = 1,
        *,
        save_snapshot: bool = True,
    ) -> dict[str, Any]:
        """Import portable backup by canonical_key (ghost-retains entries even if offline)."""
        from server.db.canonical import normalize_number

        items = payload.get("items") or []
        mode = mode if mode in ("merge", "replace") else "merge"
        want = {"all"} if kinds is None else kinds
        do_all = "all" in want

        def on(k: str) -> bool:
            return do_all or k in want

        applied = {
            "favorites": 0, "ratings": 0, "history": 0, "watch_later": 0, "collections": 0,
            "tombstones": 0, "tier_snapshots": 0, "annotations": 0, "user_comments": 0,
            "frame_picks": 0, "ai_chapters": 0, "smart_collections": 0, "moment_playlists": 0,
            "radar_follows": 0, "meta_overrides": 0, "subtitle_choices": 0, "personal_tags": 0,
        }
        deleted = {}
        skipped = {"ratings": 0, "smart_collections": 0, "ai_chapters": 0, "meta_overrides": 0, "subtitle_choices": 0, "personal_tags": 0}
        snap_name = ""

        now = utc_now_iso()
        matched = 0
        ghost_retained = 0

        with self.db.catalog_db() as cconn:
            known_cks = {
                r["canonical_key"] for r in cconn.execute("SELECT canonical_key FROM catalog_items")
            }

        progress_keys = {str(i.get("canonical_key") or "") for i in items if isinstance(i, dict) and i.get("history")}
        progress_keys.update(str(m.get("canonical_key") or "") for p in payload.get("moment_playlists") or []
                             for m in p.get("items") or [])
        progress_keys.update(str(r.get("canonical_key") or "") for kind in ("annotations", "frame_picks")
                             for r in payload.get(kind) or [])
        refs = self._source_refs(progress_keys)
        by_stamp: dict[tuple[str, str], list[str]] = {}
        for (key, fk), (_, stamp) in refs.items():
            if stamp:
                by_stamp.setdefault((key, stamp), []).append(fk)

        def remap(ck: str, record: dict) -> dict:
            # "f1" on another NAS says nothing about which file the user watched.
            raw = str(record.get("file_key") or "")
            proof = str(record.get("source_ref") or "")
            stamp = str(record.get("source_stamp") or "")
            if not re.fullmatch(r"[0-9a-f]{16}:[1-9][0-9]*", stamp):
                stamp = ""
            here, current = refs.get((ck, raw), ("", ""))
            matches = by_stamp.get((ck, stamp), [])
            if proof and proof == here and (not stamp or current == stamp):
                fk = raw
            elif len(matches) == 1:
                fk = matches[0]
            elif raw or stamp:
                # Preserve distinct unresolved versions for later matching without binding local IDs.
                fk = raw if re.fullmatch(r"pending:[0-9a-f]{32}", raw) else (
                    "pending:" + hashlib.sha256(json.dumps([ck, raw, stamp, proof]).encode()).hexdigest()[:32]
                )
            else:
                fk = ""
            return {**record, "file_key": fk, "source_stamp": stamp}

        with self.db.user_db() as uconn:
            if not dry_run and save_snapshot:
                uconn.execute("BEGIN IMMEDIATE")
                uconn.execute(
                    "CREATE TABLE IF NOT EXISTS backup_import_journal "
                    "(snapshot TEXT PRIMARY KEY, user_id INTEGER NOT NULL, changes_json TEXT NOT NULL)"
                )
                snap_name = self._save_pre_import_snapshot(user_id=user_id)
                journal_before = _journal_state(uconn, user_id)
            collection_ids = {}
            if mode == "replace":
                # Strictly clear ONLY the kinds selected by the user (never wipe unchecked tables!)
                kind_table_map = [
                    ("favorites", "favorites"),
                    ("ratings", "user_ratings"),
                    ("history", "history_versions"),
                    ("history", "history"),
                    ("watch_later", "watch_later"),
                    ("collections", "collection_items"),
                    ("collections", "collections"),
                    ("tombstones", "tombstone_ledger"),
                    ("tier_snapshots", "tier_snapshot"),
                    ("annotations", "annotations"),
                    ("user_comments", "user_comments"),
                    ("frame_picks", "frame_picks"),
                    ("smart_collections", "smart_collections"),
                    ("moment_playlists", "moment_playlists"),
                    ("radar_follows", "radar_follows"),
                    ("meta_overrides", "meta_override"),
                ]
                # Existing preference records have their own newer-edit protection,
                # even in replace mode. Only an explicit empty list clears them.
                for field, table in (("personal_tags", "personal_tags"), ("subtitle_choices", "subtitle_choice")):
                    if payload.get(field) == []:
                        kind_table_map.append((field, table))
                item_kinds = {"favorites", "ratings", "history", "watch_later", "collections"}
                if on("meta_overrides") and isinstance(payload.get("cover_overrides"), list):
                    kind_table_map.append(("cover_overrides", "cover_override"))
                for kname, tbl in kind_table_map:
                    field = "items" if kname in item_kinds else kname
                    present = isinstance(payload.get(field), list)
                    if kname == "collections":
                        present |= isinstance(payload.get("collection_definitions"), list)
                    if present and (on(kname) or kname == "cover_overrides"):
                        count = uconn.execute(f"SELECT COUNT(*) FROM {tbl} WHERE user_id=?", (user_id,)).fetchone()[0]
                        deleted[kname] = deleted.get(kname, 0) + count
                        if not dry_run:
                            if tbl == "collections":
                                # Reuse only a local ID with the exact exported definition.
                                # Later member edits then refer to the same parent during undo.
                                collection_ids = {tuple(row[1:]): row[0] for row in uconn.execute(
                                    "SELECT id,name,kind,rule_json,created_at FROM collections WHERE user_id=?",
                                    (user_id,))}
                            uconn.execute(f"DELETE FROM {tbl} WHERE user_id=?", (user_id,))

            if on("personal_tags"):
                for tag in payload.get("personal_tags") or []:
                    if not isinstance(tag, dict):
                        continue
                    ck, name = str(tag.get("canonical_key") or "").strip(), str(tag.get("name") or "").strip()
                    if not ck or not name:
                        continue
                    stamp = str(tag.get("updated_at") or "")
                    existing = uconn.execute("SELECT updated_at FROM personal_tags WHERE user_id=? AND canonical_key=? AND name=?", (user_id, ck, name)).fetchone()
                    if existing and (not stamp or str(existing[0] or "") >= stamp):
                        skipped["personal_tags"] += 1
                        continue
                    if not dry_run:
                        uconn.execute("INSERT INTO personal_tags(user_id,canonical_key,name,origin,removed,updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,canonical_key,name) DO UPDATE SET origin=excluded.origin,removed=excluded.removed,updated_at=excluded.updated_at", (user_id, ck, name, str(tag.get("origin") or "manual"), int(bool(tag.get("removed"))), stamp or now))
                    applied["personal_tags"] += 1

            if on("subtitle_choices"):
                for choice in payload.get("subtitle_choices") or []:
                    if not isinstance(choice, dict):
                        continue
                    ck = str(choice.get("canonical_key") or "").strip()
                    if not ck:
                        continue
                    stamp = str(choice.get("updated_at") or "")
                    existing = uconn.execute("SELECT updated_at FROM subtitle_choice WHERE user_id=? AND canonical_key=?", (user_id, ck)).fetchone()
                    if existing and (not stamp or str(existing[0] or "") >= stamp):
                        skipped["subtitle_choices"] += 1
                        continue
                    subtitle_id = "" if choice.get("disabled") is True else str(choice.get("subtitle_id") or "")
                    if not dry_run:
                        uconn.execute("INSERT INTO subtitle_choice(user_id,canonical_key,subtitle_id,updated_at) VALUES(?,?,?,?) ON CONFLICT(user_id,canonical_key) DO UPDATE SET subtitle_id=excluded.subtitle_id,updated_at=excluded.updated_at", (user_id, ck, subtitle_id, stamp or now))
                    applied["subtitle_choices"] += 1

            if on("collections") and not dry_run:
                for folder in payload.get("collection_definitions") or []:
                    name = str(folder.get("name") or "").strip()
                    kind = str(folder.get("kind") or "static")
                    if not name or kind not in {"static", "smart", "moment"}:
                        continue
                    definition = (name, kind, str(folder.get("rule_json") or "{}"), str(folder.get("created_at") or now))
                    existing_id = collection_ids.get(definition) if all(folder.get(field) for field in (
                        "kind", "rule_json", "created_at")) else None
                    uconn.execute(
                        "INSERT OR IGNORE INTO collections(id,user_id,name,kind,rule_json,created_at) VALUES(?,?,?,?,?,?)",
                        (existing_id, user_id, *definition),
                    )

            for it in items:
                if not isinstance(it, dict):
                    continue
                ck = str(it.get("canonical_key") or "").strip()
                if not ck:
                    num = str(it.get("number") or "").strip()
                    ck = normalize_number(num) if num else ""
                if not ck:
                    continue
                if ck in known_cks:
                    matched += 1
                else:
                    ghost_retained += 1

                if on("favorites") and str(it.get("favorite_at") or ""):
                    if not dry_run:
                        uconn.execute(
                            "INSERT INTO favorites(user_id, canonical_key, created_at) VALUES(?,?,?) "
                            "ON CONFLICT(user_id, canonical_key) DO NOTHING",
                            (user_id, ck, str(it["favorite_at"])),
                        )
                    applied["favorites"] += 1

                score = int(it.get("rating") or 0)
                if on("ratings") and score > 0:
                    stamp = str(it.get("rating_at") or "").strip()
                    try:
                        dt.datetime.fromisoformat(stamp)
                    except ValueError:
                        stamp = ""
                    existing = uconn.execute(
                        "SELECT julianday(?) > julianday(updated_at) FROM user_ratings "
                        "WHERE user_id=? AND canonical_key=?", (stamp, user_id, ck),
                    ).fetchone() if mode == "merge" else None
                    if existing and not existing[0]:
                        skipped["ratings"] += 1
                    else:
                        if not dry_run:
                            uconn.execute(
                                "INSERT INTO user_ratings(user_id, canonical_key, score, updated_at) VALUES(?,?,?,?) "
                                "ON CONFLICT(user_id, canonical_key) DO UPDATE SET score=excluded.score, updated_at=excluded.updated_at",
                                (user_id, ck, score, stamp or now),
                            )
                        applied["ratings"] += 1

                if on("watch_later") and str(it.get("watch_later_at") or ""):
                    if not dry_run:
                        uconn.execute(
                            "INSERT INTO watch_later(user_id, canonical_key, created_at) VALUES(?,?,?) "
                            "ON CONFLICT(user_id, canonical_key) DO NOTHING",
                            (user_id, ck, str(it["watch_later_at"])),
                        )
                    applied["watch_later"] += 1

                h = it.get("history")
                if on("history") and isinstance(h, dict):
                    pos = float(h.get("position") or 0)
                    fin = 1 if h.get("finished") else 0
                    if pos > 0 or fin > 0:
                        if not dry_run:
                            merge_imported_progress(uconn, user_id, ck, remap(ck, h), now=now)
                            for event in h.get("versions") or []:
                                if isinstance(event, dict):
                                    merge_imported_progress(
                                        uconn, user_id, ck, remap(ck, event), aggregate=False, now=now,
                                    )
                        applied["history"] += 1

                if on("collections"):
                    memberships = it.get("collection_entries")
                    if not isinstance(memberships, list):
                        memberships = [{"name": name} for name in it.get("collections") or []]
                    for member in memberships:
                        if not isinstance(member, dict):
                            continue
                        cname_s = str(member.get("name") or "").strip()
                        if not cname_s:
                            continue
                        if not dry_run:
                            uconn.execute(
                                "INSERT OR IGNORE INTO collections(user_id, name, created_at) VALUES(?,?,?)",
                                (user_id, cname_s, now),
                            )
                            crow = uconn.execute(
                                "SELECT id FROM collections WHERE user_id = ? AND name = ?",
                                (user_id, cname_s),
                            ).fetchone()
                            if crow:
                                uconn.execute(
                                    "INSERT OR IGNORE INTO collection_items(user_id,collection_id,canonical_key,start_ms,end_ms,note,created_at) "
                                    "VALUES(?,?,?,?,?,?,?)",
                                    (user_id, int(crow["id"]), ck, int(member.get("start_ms") or 0),
                                     int(member.get("end_ms") or 0), str(member.get("note") or ""),
                                     str(member.get("created_at") or now)),
                                )
                        applied["collections"] += 1

            if on("tombstones"):
                for tb in payload.get("tombstones") or []:
                    ck = str(tb.get("canonical_key") or "").strip()
                    if not ck:
                        continue
                    if not dry_run:
                        uconn.execute(
                            "INSERT OR IGNORE INTO tombstone_ledger(user_id, canonical_key, reason, source, created_at) "
                            "VALUES(?,?,?,?,?)",
                            (user_id, ck, str(tb.get("reason") or "skipped"), str(tb.get("source") or ""), str(tb.get("created_at") or now)),
                        )
                    applied["tombstones"] += 1

            if on("tier_snapshots"):
                for ts in payload.get("tier_snapshots") or []:
                    if not dry_run:
                        uconn.execute(
                            "INSERT INTO tier_snapshot(user_id, filters, payload, summary, title, thumbs, created_at, picked) "
                            "VALUES(?,?,?,?,?,?,?,?)",
                            (
                                user_id, str(ts.get("filters") or "{}"), str(ts.get("payload") or "{}"),
                                str(ts.get("summary") or ""), str(ts.get("title") or ""),
                                str(ts.get("thumbs") or "[]"), str(ts.get("created_at") or now), int(ts.get("picked") or 0),
                            ),
                        )
                    applied["tier_snapshots"] += 1

            if on("annotations"):
                # Pre-provenance backups may contain several identical rows. Consume each
                # matching existing copy at most once, including across repeated merges.
                known_uids = set()
                existing = Counter()
                if mode == "merge":
                    for row in uconn.execute(
                        "SELECT source_uid, canonical_key, file_key, t_ms, body, created_at FROM annotations WHERE user_id=?",
                        (user_id,),
                    ):
                        if row[0]:
                            known_uids.add(row[0])
                        else:
                            existing[tuple(row[1:])] += 1

                for an in payload.get("annotations") or []:
                    ck = str(an.get("canonical_key") or "").strip()
                    if not ck:
                        continue
                    t_ms = int(an.get("t_ms") if an.get("t_ms") is not None else (an.get("time_ms") or 0))
                    body = str(an.get("body") or an.get("note") or an.get("label") or "")
                    mapped = remap(ck, an)
                    raw_fk = str(an.get("file_key") or "")
                    unmatched = bool(an.get("needs_version_match")) or mapped["file_key"].startswith("pending:")
                    fkey = "" if unmatched else mapped["file_key"]
                    old_fk = str(an.get("legacy_file_key") or (raw_fk if unmatched else ""))
                    uid = str(an.get("source_uid") or "")
                    key = (ck, fkey, t_ms, body, str(an.get("created_at") or ""))
                    if uid:
                        if uid in known_uids:
                            continue
                        known_uids.add(uid)
                    elif existing[key]:
                        existing[key] -= 1
                        continue
                    if not dry_run:
                        uconn.execute(
                            "INSERT INTO annotations(user_id, canonical_key, file_key, t_ms, body, created_at, "
                            "source_uid, legacy_file_key, needs_version_match, source_stamp) VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (user_id, ck, fkey, t_ms, body, key[-1] or now, uid,
                             old_fk, int(unmatched), mapped["source_stamp"]),
                        )
                    applied["annotations"] += 1

            if on("user_comments"):
                # Count equal notes instead of collapsing all copies by text.
                existing_notes = Counter()
                imported_ids = set()
                for old in uconn.execute(
                    "SELECT canonical_key,body,created_at,client_id FROM user_comments WHERE user_id=?", (user_id,),
                ):
                    if old["client_id"].startswith("legacy:"):
                        imported_ids.add((old["canonical_key"], old["client_id"]))
                    else:
                        existing_notes[old["canonical_key"], old["body"], old["created_at"]] += 1
                for uc in payload.get("user_comments") or []:
                    ck = str(uc.get("canonical_key") or "").strip()
                    body = str(uc.get("body") or "")
                    if not ck or not body:
                        continue
                    created = str(uc.get("created_at") or now)
                    key = (ck, body, created)
                    uid = str(uc.get("source_uid") or "")
                    if not re.fullmatch(r"legacy:[0-9a-f]{12}:note:-?[0-9]{1,20}", uid):
                        uid = ""
                    if uid and (ck, uid) in imported_ids:
                        continue
                    if existing_notes[key]:
                        existing_notes[key] -= 1
                        if uid and not dry_run:
                            uconn.execute(
                                "UPDATE user_comments SET client_id=? WHERE id=(SELECT id FROM user_comments "
                                "WHERE user_id=? AND canonical_key=? AND body=? AND created_at=? AND client_id='' LIMIT 1)",
                                (uid, user_id, ck, body, created),
                            )
                        continue
                    if uid:
                        imported_ids.add((ck, uid))
                    if not dry_run:
                        uconn.execute(
                            "INSERT INTO user_comments(user_id,canonical_key,body,created_at,updated_at,client_id) "
                            "VALUES(?,?,?,?,?,?)",
                            (user_id, ck, body, created, str(uc.get("updated_at") or created), uid),
                        )
                    applied["user_comments"] += 1

            if on("frame_picks"):
                for fp in payload.get("frame_picks") or []:
                    ck = str(fp.get("canonical_key") or "").strip()
                    if not ck:
                        continue
                    raw_id = int(fp.get("file_id") or 0)
                    raw_key = f"f{raw_id}" if raw_id > 0 else ""
                    mapped = remap(ck, {**fp, "file_key": raw_key})
                    proof, current = refs.get((ck, raw_key), ("", ""))
                    same = bool(proof and proof == fp.get("source_ref"))
                    revision = str(fp.get("file_revision") or "") if same else ""
                    matched_key = mapped["file_key"]
                    if raw_id > 0 and same and revision and not current:
                        # The scan had not reached this source at export time. Recheck
                        # the physical revision and bytes again before any jump.
                        matched_key = raw_key
                    if re.fullmatch(r"f[1-9][0-9]*", matched_key):
                        sid = int(matched_key[1:])
                    else:
                        sid = -abs(raw_id)
                    if not dry_run:
                        uconn.execute(
                            "INSERT OR IGNORE INTO frame_picks(user_id, canonical_key, file_id, ms, strong, created_at, source_stamp, file_revision, legacy_file_id) VALUES(?,?,?,?,?,?,?,?,?)",
                            (
                                user_id,
                                ck,
                                sid,
                                int(fp.get("ms") or 0),
                                int(fp.get("strong") or 0),
                                str(fp.get("created_at") or now),
                                mapped["source_stamp"],
                                revision if sid == raw_id else "",
                                int(fp.get("legacy_file_id") or 0) if same else 0,
                            ),
                        )
                    applied["frame_picks"] += 1

            if on("ai_chapters"):
                for ch in payload.get("ai_chapters") or []:
                    ck = str(ch.get("canonical_key") or "").strip()
                    if not ck:
                        continue
                    existing = uconn.execute(
                        "SELECT updated_at FROM media_chapters WHERE canonical_key=? AND subtitle_sha256=? AND prompt_ver=?",
                        (ck, str(ch.get("subtitle_sha256") or ""), str(ch.get("prompt_ver") or "v1")),
                    ).fetchone()
                    if existing and (not ch.get("updated_at") or str(existing[0] or "") >= str(ch["updated_at"])):
                        skipped["ai_chapters"] += 1
                        continue
                    if not dry_run:
                        uconn.execute(
                            "INSERT OR REPLACE INTO media_chapters(canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at) "
                            "VALUES(?,?,?,?,?,?,?)",
                            (
                                ck, str(ch.get("subtitle_sha256") or ""), str(ch.get("prompt_ver") or "v1"),
                                str(ch.get("summary") or ""), str(ch.get("chapters_json") or "[]"),
                                str(ch.get("status") or "ok"), str(ch.get("updated_at") or now),
                            ),
                        )
                    applied["ai_chapters"] += 1

            if on("smart_collections"):
                def smart_key(name, description, rules):
                    try:
                        rules = json.dumps(json.loads(rules), sort_keys=True, ensure_ascii=False)
                    except ValueError:
                        pass
                    return name, description, rules

                seen_rules = {smart_key(*r) for r in uconn.execute(
                    "SELECT name,description,rules_json FROM smart_collections WHERE user_id=?", (user_id,)
                )} if mode == "merge" else set()
                for sc in payload.get("smart_collections") or []:
                    nm = str(sc.get("name") or "").strip()
                    if not nm:
                        continue
                    description = str(sc.get("description") or "")
                    rules = str(sc.get("rules_json") or "{}")
                    identity = smart_key(nm, description, rules)
                    if mode == "merge" and identity in seen_rules:
                        skipped["smart_collections"] += 1
                        continue
                    seen_rules.add(identity)
                    if not dry_run:
                        uconn.execute(
                            "INSERT INTO smart_collections(user_id, name, description, rules_json, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                            (user_id, nm, description, rules, str(sc.get("created_at") or now), str(sc.get("updated_at") or now)),
                        )
                    applied["smart_collections"] += 1

            if on("moment_playlists"):
                lists: dict[tuple[str, str], list[int]] = {}
                quick_pid = None
                if mode == "merge":
                    for row in uconn.execute(
                        "SELECT id,name,created_at,quick_save FROM moment_playlists WHERE user_id=? ORDER BY id",
                        (user_id,),
                    ):
                        if row["quick_save"]:
                            quick_pid = row["id"]
                        else:
                            lists.setdefault((row["name"], row["created_at"]), []).append(row["id"])
                for mp in payload.get("moment_playlists") or []:
                    nm = str(mp.get("name") or "").strip()
                    if not nm:
                        continue
                    created = str(mp.get("created_at") or payload.get("exported_at") or now)
                    quick = int(mp.get("quick_save") == 1)
                    candidates = lists.get((nm, created), [])
                    pid = quick_pid if quick else (candidates.pop(0) if candidates else None)
                    existing = Counter()
                    if pid is not None:
                        existing.update(tuple(row) for row in uconn.execute(
                            "SELECT canonical_key,label,start_ms,end_ms,quote_text,sort_order,created_at,file_key,"
                            "source_stamp,moment_kind,file_revision FROM moment_playlist_items WHERE playlist_id=?", (pid,),
                        ))
                    elif not dry_run:
                        cur = uconn.execute(
                            "INSERT INTO moment_playlists(user_id,name,description,created_at,updated_at,quick_save) "
                            "VALUES(?,?,?,?,?,?)",
                            (user_id, nm, str(mp.get("description") or ""), created, str(mp.get("updated_at") or now), quick),
                        )
                        pid = int(cur.lastrowid)
                        if quick:
                            quick_pid = pid
                    for mi in mp.get("items") or []:
                        ck = str(mi.get("canonical_key") or "")
                        mapped = remap(ck, mi)
                        rev = str(mi.get("file_revision") or "")
                        if not re.fullmatch("[0-9a-f]{24}", rev):
                            rev = ""
                        values = (
                            ck, str(mi.get("label") or ""), int(mi.get("start_ms") or 0), int(mi.get("end_ms") or 0),
                            str(mi.get("quote_text") or ""), int(mi.get("sort_order") or 0),
                            str(mi.get("created_at") or created), mapped["file_key"], mapped["source_stamp"],
                            "chapter" if mi.get("moment_kind") == "chapter" else "segment", rev,
                        )
                        if existing[values]:
                            existing[values] -= 1
                        elif not dry_run:
                            uconn.execute(
                                "INSERT INTO moment_playlist_items(playlist_id,canonical_key,label,start_ms,end_ms,"
                                "quote_text,sort_order,created_at,file_key,source_stamp,moment_kind,file_revision) "
                                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                                (pid, *values),
                            )
                    applied["moment_playlists"] += 1

            if on("radar_follows"):
                for rf in payload.get("radar_follows") or []:
                    ak = str(rf.get("actor_key") or "").strip()
                    if not ak:
                        continue
                    if not dry_run:
                        uconn.execute(
                            "INSERT OR IGNORE INTO radar_follows(user_id, actor_key, created_at) VALUES(?,?,?)",
                            (user_id, ak, str(rf.get("created_at") or now)),
                        )
                    applied["radar_follows"] += 1

            if on("meta_overrides"):
                for co in payload.get("cover_overrides") or []:
                    kind, key = str(co.get("kind") or ""), str(co.get("key") or "")
                    if not kind or not key:
                        continue
                    existing = uconn.execute("SELECT updated_at FROM cover_override WHERE user_id=? AND kind=? AND key=?", (user_id, kind, key)).fetchone()
                    if mode == "merge" and existing and (not co.get("updated_at") or str(existing[0] or "") >= str(co["updated_at"])):
                        skipped["meta_overrides"] += 1
                        continue
                    if not dry_run:
                        uconn.execute(
                            "INSERT OR REPLACE INTO cover_override(user_id,kind,key,url,wide,updated_at) VALUES(?,?,?,?,?,?)",
                            (user_id, kind, key, str(co.get("url") or ""), str(co.get("wide") or ""),
                             str(co.get("updated_at") or now)),
                        )
                    applied["meta_overrides"] += 1
                for mo in payload.get("meta_overrides") or []:
                    ck = str(mo.get("canonical_key") or "").strip()
                    if not ck:
                        continue
                    existing = uconn.execute("SELECT updated_at FROM meta_override WHERE user_id=? AND canonical_key=?", (user_id, ck)).fetchone()
                    if mode == "merge" and existing and (not mo.get("updated_at") or str(existing[0] or "") >= str(mo["updated_at"])):
                        skipped["meta_overrides"] += 1
                        continue
                    if not dry_run:
                        uconn.execute(
                            "INSERT OR REPLACE INTO meta_override(user_id, canonical_key, fields_json, cover, wide, updated_at) VALUES(?,?,?,?,?,?)",
                            (user_id, ck, str(mo.get("fields_json") or "{}"), str(mo.get("cover") or ""),
                             str(mo.get("wide") or ""), str(mo.get("updated_at") or now)),
                        )
                    applied["meta_overrides"] += 1

            if not dry_run and save_snapshot:
                changes = _journal_diff(journal_before, _journal_state(uconn, user_id))
                uconn.execute("INSERT INTO backup_import_journal(snapshot,user_id,changes_json) VALUES(?,?,?)",
                              (snap_name, user_id, json.dumps(changes, ensure_ascii=False)))

        if snap_name:
            self._prune_imports(user_id)

        return {
            "ok": True,
            "mode": mode,
            "dry_run": dry_run,
            "scope_manifest": _import_scope(payload, on),
            "warnings": (["External video, subtitle files and image caches are not included."] + ([f"Skipped {sum(skipped.values())} older or equal records."] if sum(skipped.values()) else [])) if dry_run else [],
            "applied": applied,
            "deleted": deleted,
            "skipped": skipped,
            "matched": matched,
            "ghost_retained": ghost_retained,
            "unmatched": [],
            "unmatched_count": 0,
            "snapshot": snap_name,
        }

    def rollback_last_import(self, user_id: int = 1) -> dict[str, Any]:
        info = self.latest_rollback_info(user_id=user_id)
        if not info["available"]:
            raise FileNotFoundError("No pre-import rollback snapshot available")
        with self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            has_journal = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='backup_import_journal'").fetchone()
            row = conn.execute("SELECT changes_json FROM backup_import_journal WHERE snapshot=? AND user_id=?",
                               (info["file"], user_id)).fetchone() if has_journal else None
            if not row:
                raise ValueError("This import has no change journal; automatic rollback is unavailable.")
            changes = json.loads(row[0])
            restored = skipped = 0

            # A replace may reuse rowids in another order. Materialize one plan
            # before removing any children, including for pre-existing journals.
            plan = {t: _undo_rows(conn, t, changes[t]) for t in _JOURNAL_TABLES if changes.get(t)}

            def current(table, where, key):
                value = conn.execute(f'SELECT * FROM "{table}" WHERE {where}', key).fetchone()
                return dict(value) if value is not None else None

            # Undo inserts first, child before parent. Never cascade over later edits.
            for table in reversed(_JOURNAL_TABLES):
                for where, key, before, after in plan.get(table, ()):
                    if before is not None or after is None:
                        continue
                    if current(table, where, key) != after or _has_references(conn, table, after):
                        skipped += 1
                        continue
                    conn.execute(f'DELETE FROM "{table}" WHERE {where}', key)
                    restored += 1

            # Restore removed rows and updates, parents before children. Changes
            # made since import are left untouched; uniqueness conflicts are skipped.
            for table in _JOURNAL_TABLES:
                for where, key, before, after in plan.get(table, ()):
                    if before is None:
                        continue
                    if current(table, where, key) != after:
                        skipped += 1
                        continue
                    columns = list(before)
                    names = ','.join('"' + c.replace('"', '""') + '"' for c in columns)
                    conn.execute("SAVEPOINT undo_row")
                    try:
                        if after is None:
                            placeholders = ','.join('?' for _ in columns)
                            conn.execute(f'INSERT INTO "{table}" ({names}) VALUES ({placeholders})',
                                         tuple(before[c] for c in columns))
                        else:
                            assigns = ','.join('"' + c.replace('"', '""') + '"=?' for c in columns)
                            conn.execute(f'UPDATE "{table}" SET {assigns} WHERE {where}',
                                         (*(before[c] for c in columns), *key))
                        conn.execute("RELEASE undo_row")
                        restored += 1
                    except sqlite3.IntegrityError:
                        conn.execute("ROLLBACK TO undo_row")
                        conn.execute("RELEASE undo_row")
                        skipped += 1
            # A completed attempt consumes this undo, including protected conflicts.
            conn.execute("DELETE FROM backup_import_journal WHERE snapshot=? AND user_id=?", (info["file"], user_id))
            return {"ok": skipped == 0, "restored_from": info["file"], "taken_at": info["taken_at"],
                    "restored": restored, "skipped": skipped}
