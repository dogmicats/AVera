"""Online hot backup, retention pruning, and portable canonical_key export/import/rollback."""

from __future__ import annotations

import datetime as dt
import json
import zipfile
from pathlib import Path
from typing import Any

from server.config import VERSION
from server.db.connection import DatabaseManager, sqlite_hot_copy, utc_now_iso

PORTABLE_BACKUP_FORMAT = "avera.portable.v1"


class BackupManager:
    def __init__(self, db: DatabaseManager, backups_dir: Path, retention: int = 14) -> None:
        self.db = db
        self.backups_dir = Path(backups_dir)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self.retention = max(1, retention)

    def create_hot_backup(self, kind: str = "manual", note: str = "") -> dict[str, Any]:
        """Hot backup user.db (via SQLite Online Backup API) + non-secret config + manual locks into a zip."""
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        tmp_user = self.backups_dir / f".tmp_user_{stamp}.db"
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
        try:
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(tmp_user, arcname="user.db")
                zf.writestr("manifest.json", json.dumps(meta, ensure_ascii=False, indent=2))
        finally:
            tmp_user.unlink(missing_ok=True)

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
        }

    def prune_hot_backups(self) -> int:
        removed = 0
        for pattern in ("avera_hot_*.zip", "pre_import_*.json", "pre_upgrade_*.db"):
            files = sorted(
                self.backups_dir.glob(pattern),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for old in files[self.retention:]:
                old.unlink(missing_ok=True)
                removed += 1
        return removed

    def list_backups(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in sorted(self.backups_dir.glob("avera_hot_*.zip"), key=lambda x: x.stat().st_mtime, reverse=True):
            out.append({
                "filename": p.name,
                "size_bytes": p.stat().st_size,
                "modified_at": dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z"),
            })
        return out

    def export_portable(self, user_id: int = 1) -> dict[str, Any]:
        """Portable canonical_key-anchored JSON export (survives NAS/source switches)."""
        with self.db.user_db() as uconn:
            favs = {
                r["canonical_key"]: r["created_at"]
                for r in uconn.execute("SELECT canonical_key, created_at FROM favorites WHERE user_id = ?", (user_id,))
            }
            hist = {
                r["canonical_key"]: dict(r)
                for r in uconn.execute(
                    "SELECT canonical_key, position, duration, played_at, client_ts, finished, plays "
                    "FROM history WHERE user_id = ?",
                    (user_id,),
                )
            }
            later = {
                r["canonical_key"]: r["created_at"]
                for r in uconn.execute("SELECT canonical_key, created_at FROM watch_later WHERE user_id = ?", (user_id,))
            }
            rates = {
                r["canonical_key"]: int(r["score"])
                for r in uconn.execute("SELECT canonical_key, score FROM user_ratings WHERE user_id = ?", (user_id,))
            }
            colls: dict[str, list[str]] = {}
            for r in uconn.execute(
                "SELECT c.name AS name, i.canonical_key AS ck FROM collection_items i "
                "JOIN collections c ON c.id = i.collection_id WHERE i.user_id = ? ORDER BY c.name",
                (user_id,),
            ):
                colls.setdefault(r["ck"], []).append(r["name"])
            tombstones = [
                dict(r) for r in uconn.execute(
                    "SELECT canonical_key, reason, source, created_at FROM tombstone_ledger WHERE user_id = ?",
                    (user_id,),
                )
            ]

        keys = sorted(set(favs) | set(hist) | set(later) | set(rates) | set(colls))
        snap: dict[str, dict[str, Any]] = {}
        if keys:
            ph = ",".join("?" * len(keys))
            with self.db.catalog_db() as cconn:
                for r in cconn.execute(
                    f"SELECT id, canonical_key, number, title, studio FROM catalog_items WHERE canonical_key IN ({ph})",
                    tuple(keys),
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
                "watch_later_at": later.get(ck, ""),
                "history": None
                if h is None
                else {
                    "position": round(float(h["position"] or 0), 1),
                    "duration": round(float(h["duration"] or 0), 1),
                    "played_at": h["played_at"],
                    "client_ts": float(h.get("client_ts") or 0),
                    "finished": int(h["finished"] or 0),
                    "plays": int(h.get("plays") or 0),
                },
                "collections": colls.get(ck, []),
            })

        return {
            "format": PORTABLE_BACKUP_FORMAT,
            "exported_at": utc_now_iso(),
            "server_version": VERSION,
            "count": len(items),
            "counts": {
                "favorites": len(favs),
                "ratings": len(rates),
                "history": len(hist),
                "watch_later": len(later),
                "collections": len(colls),
                "tombstones": len(tombstones),
            },
            "items": items,
            "tombstones": tombstones,
        }

    def _save_pre_import_snapshot(self, user_id: int = 1) -> str:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        snap = self.export_portable(user_id=user_id)
        snap["taken_at"] = utc_now_iso()
        fname = f"pre_import_{stamp}.json"
        (self.backups_dir / fname).write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
        self.prune_hot_backups()
        return fname

    def latest_rollback_info(self) -> dict[str, Any]:
        files = sorted(
            self.backups_dir.glob("pre_import_*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not files:
            return {"available": False, "file": "", "taken_at": "", "counts": {}}
        latest = files[0]
        data = json.loads(latest.read_text(encoding="utf-8"))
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
    ) -> dict[str, Any]:
        """Import portable backup by canonical_key (ghost-retains entries even if offline)."""
        from server.db.canonical import normalize_number

        items = payload.get("items") or []
        mode = mode if mode in ("merge", "replace") else "merge"
        want = kinds or {"all"}
        do_all = "all" in want

        def on(k: str) -> bool:
            return do_all or k in want

        applied = {"favorites": 0, "ratings": 0, "history": 0, "watch_later": 0, "collections": 0, "tombstones": 0}
        snap_name = ""
        if not dry_run:
            snap_name = self._save_pre_import_snapshot(user_id=user_id)

        now = utc_now_iso()
        matched = 0
        ghost_retained = 0

        with self.db.catalog_db() as cconn:
            known_cks = {
                r["canonical_key"] for r in cconn.execute("SELECT canonical_key FROM catalog_items")
            }

        with self.db.user_db() as uconn:
            if mode == "replace" and not dry_run:
                for t in ("favorites", "user_ratings", "history", "watch_later"):
                    uconn.execute(f"DELETE FROM {t} WHERE user_id = ?", (user_id,))
                uconn.execute("DELETE FROM collection_items WHERE user_id = ?", (user_id,))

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
                    if not dry_run:
                        uconn.execute(
                            "INSERT INTO user_ratings(user_id, canonical_key, score, updated_at) VALUES(?,?,?,?) "
                            "ON CONFLICT(user_id, canonical_key) DO UPDATE SET score=excluded.score, updated_at=excluded.updated_at",
                            (user_id, ck, score, now),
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
                            uconn.execute(
                                "INSERT INTO history(user_id, canonical_key, position, duration, played_at, client_ts, finished, plays) "
                                "VALUES(?,?,?,?,?,?,?,?) "
                                "ON CONFLICT(user_id, canonical_key) DO UPDATE SET "
                                "position=CASE WHEN excluded.played_at >= history.played_at THEN excluded.position ELSE history.position END, "
                                "duration=MAX(history.duration, excluded.duration), "
                                "played_at=MAX(history.played_at, excluded.played_at), "
                                "finished=MAX(history.finished, excluded.finished), "
                                "plays=MAX(history.plays, excluded.plays)",
                                (
                                    user_id,
                                    ck,
                                    pos,
                                    float(h.get("duration") or 0),
                                    str(h.get("played_at") or now),
                                    float(h.get("client_ts") or 0),
                                    fin,
                                    int(h.get("plays") or 1),
                                ),
                            )
                        applied["history"] += 1

                if on("collections"):
                    for cname in it.get("collections") or []:
                        cname_s = str(cname or "").strip()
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
                                    "INSERT OR IGNORE INTO collection_items(user_id, collection_id, canonical_key, start_ms, created_at) "
                                    "VALUES(?,?,?,0,?)",
                                    (user_id, int(crow["id"]), ck, now),
                                )
                        applied["collections"] += 1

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

        return {
            "ok": True,
            "mode": mode,
            "dry_run": dry_run,
            "applied": applied,
            "matched": matched,
            "ghost_retained": ghost_retained,
            "unmatched": [],
            "unmatched_count": 0,
            "snapshot": snap_name,
        }

    def rollback_last_import(self, user_id: int = 1) -> dict[str, Any]:
        info = self.latest_rollback_info()
        if not info["available"]:
            raise FileNotFoundError("No pre-import rollback snapshot available")
        snap_path = self.backups_dir / info["file"]
        snap = json.loads(snap_path.read_text(encoding="utf-8"))
        res = self.import_portable(snap, mode="replace", dry_run=False, user_id=user_id)
        return {
            "ok": True,
            "restored_from": info["file"],
            "taken_at": info["taken_at"],
            "counts": res["applied"],
        }
