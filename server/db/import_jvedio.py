"""One-Click Read-Only Importer for Legacy Jvedio SQLite Databases (DESIGN_DATA_SCRAPER.md §9.3).

Supports both Jvedio v4 (`info.sqlite` / `movie` table) and Jvedio v5 (`app_databases.sqlite` /
`metadata` + `metadata_video` tables), opened strictly read-only (`mode=ro`, with `immutable=1`
fallback for `:ro` Docker mounts). Imports favorites, personal ratings, custom tags, watched
status, and personal notes idempotently by AVera `canonical_key` (unscanned titles remain as
ghost memory and auto-rebind when scanned later).
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

from server.db.canonical import normalize_number
from server.db.connection import DatabaseManager, utc_now_iso


def _open_readonly_sqlite(db_path: Path) -> sqlite3.Connection:
    p = db_path.resolve()
    if not p.is_file():
        raise FileNotFoundError(f"找不到 Jvedio 数据库文件：{p}")
    uri_base = f"file:{quote(p.as_posix())}"
    for suffix in ("?mode=ro", "?mode=ro&immutable=1"):
        try:
            conn = sqlite3.connect(uri_base + suffix, uri=True, timeout=5.0)
            conn.row_factory = sqlite3.Row
            conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
            return conn
        except sqlite3.OperationalError:
            continue
    raise RuntimeError(f"无法以只读方式打开 SQLite 数据库：{p}")


def _split_jvedio_tags(raw: str) -> list[str]:
    if not raw:
        return []
    parts = re.split(r"[\s,，;；/｜|]+", str(raw).strip())
    return list(dict.fromkeys(p.strip() for p in parts if p.strip()))


def _extract_jvedio_records(conn: sqlite3.Connection) -> tuple[str, list[dict[str, Any]]]:
    tables = {
        str(r["name"]).lower(): str(r["name"])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    records: list[dict[str, Any]] = []

    # Jvedio v5 schema: `metadata` + `metadata_video`
    if "metadata" in tables and "metadata_video" in tables:
        m_tbl = tables["metadata"]
        v_tbl = tables["metadata_video"]
        m_cols = {str(c["name"]).lower() for c in conn.execute(f"PRAGMA table_info({m_tbl})").fetchall()}
        v_cols = {str(c["name"]).lower() for c in conn.execute(f"PRAGMA table_info({v_tbl})").fetchall()}
        grade_expr = "m.Grade" if "grade" in m_cols else "0"
        label_expr = "m.Label" if "label" in m_cols else "''"
        genre_expr = "m.Genre" if "genre" in m_cols else "''"
        view_expr = "m.ViewDate" if "viewdate" in m_cols else "''"
        scan_expr = "m.LastScanDate" if "lastscandate" in m_cols else "''"
        note_expr = "m.Comment" if "comment" in m_cols else "''"
        sql = (
            f"SELECT mv.VID AS vid, m.Title AS title, "
            f"{grade_expr} AS grade, {label_expr} AS label, {genre_expr} AS genre, "
            f"{view_expr} AS view_date, {scan_expr} AS scan_date, {note_expr} AS note "
            f"FROM {v_tbl} mv JOIN {m_tbl} m ON m.DataID = mv.DataID"
        )
        if "vid" in v_cols:
            for r in conn.execute(sql).fetchall():
                raw_code = str(r["vid"] or "").strip()
                ck = normalize_number(raw_code)
                if not ck:
                    continue
                grade = float(r["grade"] or 0.0)
                tags = _split_jvedio_tags(f"{r['label'] or ''} {r['genre'] or ''}")
                watched = bool(str(r["view_date"] or "").strip())
                records.append({
                    "canonical_key": ck,
                    "raw_code": raw_code,
                    "title": str(r["title"] or ""),
                    "favorite": grade >= 4.0,
                    "rating": round(max(0.0, min(5.0, grade)), 1) if grade > 0 else 0.0,
                    "tags": tags,
                    "watched": watched,
                    "note": str(r["note"] or "").strip(),
                })
            return "jvedio_v5", records

    # Jvedio v4 schema: `movie` table (`id` = code, `favorites`, `tag`, `otherinfo`, `scandate`)
    if "movie" in tables:
        mv_tbl = tables["movie"]
        cols = {str(c["name"]).lower(): str(c["name"]) for c in conn.execute(f"PRAGMA table_info({mv_tbl})").fetchall()}
        id_col = cols.get("id") or cols.get("vid") or cols.get("code")
        if id_col:
            for r in conn.execute(f"SELECT * FROM {mv_tbl}").fetchall():
                rd = {k.lower(): r[k] for k in r.keys()}
                raw_code = str(rd.get(id_col.lower()) or "").strip()
                ck = normalize_number(raw_code)
                if not ck:
                    continue
                fav_raw = float(rd.get("favorites") or rd.get("favorite") or rd.get("love") or 0)
                rating_raw = float(rd.get("rating") or rd.get("grade") or fav_raw or 0)
                tags = _split_jvedio_tags(f"{rd.get('label') or ''} {rd.get('tag') or ''} {rd.get('genre') or ''}")
                watched = bool(rd.get("watched") or str(rd.get("viewdate") or "").strip())
                note = str(rd.get("comment") or rd.get("note") or rd.get("otherinfo") or "").strip()
                records.append({
                    "canonical_key": ck,
                    "raw_code": raw_code,
                    "title": str(rd.get("title") or ""),
                    "favorite": fav_raw > 0,
                    "rating": round(max(0.0, min(5.0, rating_raw)), 1) if rating_raw > 0 else 0.0,
                    "tags": tags,
                    "watched": watched,
                    "note": note,
                })
            return "jvedio_v4", records

    raise ValueError("未识别到 Jvedio 标准数据表（期望 metadata+metadata_video 或 movie 表），请确认选择的是 Jvedio 的 .sqlite 文件。")


class JvedioImporter:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def inspect_and_import(
        self,
        db_path: str | Path,
        *,
        user_id: int = 1,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Dry-run preview or idempotent import of Jvedio personal memory into AVera `user.db`."""
        p = Path(str(db_path or "").strip())
        jconn = _open_readonly_sqlite(p)
        try:
            schema_kind, records = _extract_jvedio_records(jconn)
        finally:
            jconn.close()

        with self.db.catalog_db() as cconn:
            owned_cks = {str(r["canonical_key"]).upper() for r in cconn.execute("SELECT canonical_key FROM catalog_items").fetchall()}

        matched_in_catalog = 0
        ghost_records = 0
        fav_n = 0
        rated_n = 0
        tagged_n = 0
        note_n = 0
        for rec in records:
            if rec["canonical_key"].upper() in owned_cks:
                matched_in_catalog += 1
            else:
                ghost_records += 1
            if rec["favorite"]:
                fav_n += 1
            if rec["rating"] > 0:
                rated_n += 1
            if rec["tags"]:
                tagged_n += 1
            if rec["note"]:
                note_n += 1

        summary = {
            "ok": True,
            "dry_run": bool(dry_run),
            "schema_kind": schema_kind,
            "total_records": len(records),
            "matched_in_catalog": matched_in_catalog,
            "ghost_records": ghost_records,
            "favorites": fav_n,
            "rated": rated_n,
            "with_tags": tagged_n,
            "with_notes": note_n,
            "sample": records[:8],
        }
        if dry_run:
            summary["hint"] = (
                f"已只读识别 Jvedio 数据库（{schema_kind}）：共 {len(records)} 条记录，"
                f"其中 {matched_in_catalog} 部已命中当前片库，{ghost_records} 部将按番号幽灵留档（后续扫入自动挂钩）。"
            )
            return summary

        now = utc_now_iso()
        imported_states = 0
        imported_notes = 0
        with self.db.user_db() as uconn:
            for rec in records:
                ck = rec["canonical_key"]
                touched = False
                if rec["favorite"]:
                    uconn.execute(
                        "INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(?,?,?)",
                        (int(user_id), ck, now),
                    )
                    touched = True
                if rec["rating"] > 0:
                    sc_int = max(1, min(5, int(round(float(rec["rating"])))))
                    uconn.execute(
                        "INSERT INTO user_ratings(user_id, canonical_key, score, updated_at) VALUES(?,?,?,?) "
                        "ON CONFLICT(user_id, canonical_key) DO UPDATE SET score=MAX(user_ratings.score, excluded.score), updated_at=excluded.updated_at",
                        (int(user_id), ck, sc_int, now),
                    )
                    touched = True
                if rec["watched"]:
                    uconn.execute(
                        "INSERT INTO history(user_id, canonical_key, position, duration, played_at, client_ts, finished, plays) "
                        "VALUES(?,?,0,0,?,0,1,1) "
                        "ON CONFLICT(user_id, canonical_key) DO UPDATE SET finished=1, plays=MAX(history.plays, 1)",
                        (int(user_id), ck, now),
                    )
                    touched = True
                for tag in rec["tags"][:12]:
                    cname = f"Jvedio · {tag}"
                    uconn.execute(
                        "INSERT OR IGNORE INTO collections(user_id, name, kind, rule_json, created_at) VALUES(?,?, 'static', '{}', ?)",
                        (int(user_id), cname, now),
                    )
                    crow = uconn.execute(
                        "SELECT id FROM collections WHERE user_id = ? AND name = ?",
                        (int(user_id), cname),
                    ).fetchone()
                    if crow:
                        uconn.execute(
                            "INSERT OR IGNORE INTO collection_items(user_id, collection_id, canonical_key, start_ms, end_ms, note, created_at) "
                            "VALUES(?,?,?,0,0,'Jvedio 迁入',?)",
                            (int(user_id), int(crow["id"]), ck, now),
                        )
                        touched = True
                if touched:
                    imported_states += 1

                if rec["note"]:
                    dup = uconn.execute(
                        "SELECT 1 FROM user_comments WHERE user_id = ? AND canonical_key = ? AND body = ? LIMIT 1",
                        (int(user_id), ck, rec["note"]),
                    ).fetchone()
                    if not dup:
                        uconn.execute(
                            "INSERT INTO user_comments(user_id, canonical_key, body, created_at, updated_at) VALUES(?,?,?,?,?)",
                            (int(user_id), ck, rec["note"], now, now),
                        )
                        imported_notes += 1

        summary["imported_states"] = imported_states
        summary["imported_notes"] = imported_notes
        summary["hint"] = f"已无损迁入 {imported_states} 条 Jvedio 个人记录与 {imported_notes} 条笔记（原 Jvedio 文件全程只读未改动）。"
        return summary
