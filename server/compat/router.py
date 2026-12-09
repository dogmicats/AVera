"""Legacy /api/user/* compatibility router.

Bridges legacy Amane-Harmony / Amane-Desktop client contracts cleanly onto AVera's
dual-DB canonical_key brain so existing clients & Golden regressions pass with zero rework.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from server.api.v1.router import get_ctx, require_user
from server.auth import AuthPrincipal
from server.config import FINISH_RATIO, VERSION
from server.context import AppContext
from server.db.connection import utc_now_iso
from server.db.text_norm import norm_query
from server.providers.base import compute_marks


def _item_card(row: sqlite3.Row, ctx: AppContext, marks: list[str] | None = None) -> dict[str, Any]:
    iid = int(row["id"])
    scores = json.loads(row["scores_json"] or "{}")
    score = 0.0
    for key in ("javdb", "r18dev", "javbus", "emby", "nfo", "avg"):
        try:
            val = float(scores.get(key) or 0)
        except (TypeError, ValueError):
            val = 0.0
        if val:
            score = val
            break
    urls = ctx.sign_media_urls(iid)
    return {
        "id": iid,
        "canonical_key": row["canonical_key"],
        "number": row["number"] or row["canonical_key"],
        "title": row["title"] or "",
        "plot": row["plot"] or "",
        "actors": json.loads(row["actors_json"] or "[]")[:8],
        "tags": json.loads(row["tags_json"] or "[]")[:12],
        "studio": row["studio"] or "",
        "series": row["series"] or "",
        "release": row["release_date"] or "",
        "runtime": int(row["runtime_sec"] or 0),
        "content_type": row["content_type"] or "",
        "score": round(score, 2),
        "poster": urls["thumb_md"] if row["poster_path"] else "",
        "fanart": urls["thumb_orig"] if row["fanart_path"] else "",
        "updated_at": row["updated_at"] or "",
        "marks": marks or [],
    }


def _resolve_item_row(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row | None:
    row = conn.execute("SELECT * FROM catalog_items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        row = conn.execute("SELECT * FROM catalog_items WHERE legacy_metadata_id = ?", (item_id,)).fetchone()
    return row


def build_compat_router() -> APIRouter:
    router = APIRouter(prefix="/api/user", tags=["compat-legacy"])

    @router.get("/config")
    def compat_config(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_db() as cconn:
            libs = [
                {"id": int(r["id"]), "key": r["library_key"], "name": r["name"], "provider": r["provider"]}
                for r in cconn.execute("SELECT id, library_key, name, provider FROM libraries ORDER BY id")
            ]
        return {
            "version": VERSION,
            "playback_source": "avera.local",
            "libraries": libs,
            "generated_at": utc_now_iso(),
        }

    @router.get("/libraries")
    def compat_libraries(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_db() as cconn:
            libs = [
                {"id": int(r["id"]), "key": r["library_key"], "name": r["name"], "provider": r["provider"]}
                for r in cconn.execute("SELECT id, library_key, name, provider FROM libraries ORDER BY id")
            ]
        return {"items": libs}

    @router.get("/home")
    def compat_home(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_db() as cconn:
            latest = cconn.execute("SELECT * FROM catalog_items ORDER BY updated_at DESC, id DESC LIMIT 12").fetchall()
            libs = [
                {"id": int(r["id"]), "key": r["library_key"], "name": r["name"], "provider": r["provider"]}
                for r in cconn.execute("SELECT id, library_key, name, provider FROM libraries ORDER BY id")
            ]
        with ctx.db.user_db() as uconn:
            cw_rows = uconn.execute(
                "SELECT canonical_key, position, duration, played_at FROM history "
                "WHERE user_id = ? AND finished = 0 ORDER BY played_at DESC LIMIT 12",
                (principal.user_id,),
            ).fetchall()
        cw_items: list[dict[str, Any]] = []
        if cw_rows:
            cks = [r["canonical_key"] for r in cw_rows]
            ph = ",".join("?" * len(cks))
            with ctx.db.catalog_db() as cconn:
                by_ck = {
                    r["canonical_key"]: _item_card(r, ctx)
                    for r in cconn.execute(f"SELECT * FROM catalog_items WHERE canonical_key IN ({ph})", tuple(cks))
                }
            for hr in cw_rows:
                base = by_ck.get(hr["canonical_key"])
                if base:
                    cw_items.append({**base, "position": round(float(hr["position"]), 1), "duration": round(float(hr["duration"]), 1)})

        cards = [_item_card(r, ctx) for r in latest]
        return {
            "hero": cards[:5],
            "continue_watching": cw_items,
            "daily": cards,
            "libraries": libs,
            "generated_at": utc_now_iso(),
        }

    @router.get("/browse")
    def compat_browse(
        q: str = "",
        sort: str = "recent",
        order: str = "desc",
        qmode: str = "and",
        limit: int = Query(default=40, ge=1, le=120),
        offset: int = Query(default=0, ge=0),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        q_norm = norm_query(q)
        where = ["1=1"]
        params: list[Any] = []
        if q_norm:
            where.append(
                "(avera_rel(m.number, ?) IS NOT NULL OR avera_rel(m.title, ?) IS NOT NULL "
                "OR avera_rel(m.actors_json, ?) IS NOT NULL OR avera_rel(m.tags_json, ?) IS NOT NULL "
                "OR avera_rel(m.series, ?) IS NOT NULL)"
            )
            params.extend([q_norm] * 5)

        sort_map = {
            "recent": "m.updated_at",
            "release": "m.release_date",
            "runtime": "m.runtime_sec",
            "number": "m.number",
        }
        col = sort_map.get(sort.lower(), "m.updated_at")
        direction = "ASC" if order.lower() == "asc" else "DESC"
        clause = " AND ".join(where)

        with ctx.db.catalog_db() as cconn:
            total = int(cconn.execute(f"SELECT COUNT(*) FROM catalog_items m WHERE {clause}", tuple(params)).fetchone()[0])
            rows = cconn.execute(
                f"SELECT m.* FROM catalog_items m WHERE {clause} ORDER BY {col} {direction}, m.id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()

        items = [_item_card(r, ctx) for r in rows]
        return {
            "items": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "sort": sort,
            "order": direction.lower(),
            "qmode": qmode,
            "q_norm": q_norm if q else "",
        }

    @router.get("/item/{item_id}")
    def compat_item(
        item_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_db() as cconn:
            row = _resolve_item_row(cconn, item_id)
            if not row:
                raise HTTPException(status_code=404, detail="条目不存在")
            srcs = cconn.execute(
                "SELECT id, file_path, file_size, duration_sec, version_tags_json, has_external_sub, is_online "
                "FROM catalog_sources WHERE item_id = ? ORDER BY id ASC",
                (row["id"],),
            ).fetchall()
        ck = row["canonical_key"]
        raw_vtags = {t for s in srcs for t in json.loads(s["version_tags_json"] or "[]")}
        marks = compute_marks(raw_vtags, has_external_sub=any(bool(s["has_external_sub"]) for s in srcs))
        data = _item_card(row, ctx, marks=marks)
        data["files"] = [
            {
                "id": int(s["id"]),
                "path": s["file_path"],
                "size": int(s["file_size"]),
                "duration": int(s["duration_sec"]),
                "is_online": bool(s["is_online"]),
                "has_external_subtitle": bool(s["has_external_sub"]),
            }
            for s in srcs
        ]
        with ctx.db.user_db() as uconn:
            fav = uconn.execute(
                "SELECT 1 FROM favorites WHERE user_id = ? AND canonical_key = ?", (principal.user_id, ck)
            ).fetchone()
            hist = uconn.execute(
                "SELECT position, duration, finished FROM history WHERE user_id = ? AND canonical_key = ?",
                (principal.user_id, ck),
            ).fetchone()
        data["favorite"] = bool(fav)
        data["position"] = round(float(hist["position"]), 1) if hist else 0
        data["duration"] = round(float(hist["duration"]), 1) if hist else 0
        data["finished"] = bool(hist["finished"]) if hist else False
        return data

    @router.get("/favorites")
    def compat_favorites(
        limit: int = Query(default=60, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.user_db() as uconn:
            total = int(uconn.execute("SELECT COUNT(*) FROM favorites WHERE user_id = ?", (principal.user_id,)).fetchone()[0])
            cks = [
                r["canonical_key"]
                for r in uconn.execute(
                    "SELECT canonical_key FROM favorites WHERE user_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                    (principal.user_id, limit, offset),
                )
            ]
        items: list[dict[str, Any]] = []
        if cks:
            ph = ",".join("?" * len(cks))
            with ctx.db.catalog_db() as cconn:
                by_ck = {
                    r["canonical_key"]: _item_card(r, ctx)
                    for r in cconn.execute(f"SELECT * FROM catalog_items WHERE canonical_key IN ({ph})", tuple(cks))
                }
            items = [by_ck[ck] for ck in cks if ck in by_ck]
        return {"items": items, "total": total}

    @router.get("/favorites/ids")
    def compat_favorite_ids(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.user_db() as uconn:
            cks = [r["canonical_key"] for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (principal.user_id,))]
        ids: list[int] = []
        if cks:
            ph = ",".join("?" * len(cks))
            with ctx.db.catalog_db() as cconn:
                ids = [int(r["id"]) for r in cconn.execute(f"SELECT id FROM catalog_items WHERE canonical_key IN ({ph})", tuple(cks))]
        return {"ids": ids, "canonical_keys": cks}

    @router.put("/favorites/{item_id}")
    def compat_fav_add(
        item_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_db() as cconn:
            row = _resolve_item_row(cconn, item_id)
        ck = row["canonical_key"] if row else f"LEGACY-ID-{item_id}"
        with ctx.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(?,?,?)",
                (principal.user_id, ck, utc_now_iso()),
            )
            total = int(uconn.execute("SELECT COUNT(*) FROM favorites WHERE user_id = ?", (principal.user_id,)).fetchone()[0])
        return {"ok": True, "favorite": True, "total": total}

    @router.delete("/favorites/{item_id}")
    def compat_fav_del(
        item_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_db() as cconn:
            row = _resolve_item_row(cconn, item_id)
        ck = row["canonical_key"] if row else f"LEGACY-ID-{item_id}"
        with ctx.db.user_db() as uconn:
            uconn.execute("DELETE FROM favorites WHERE user_id = ? AND canonical_key = ?", (principal.user_id, ck))
            total = int(uconn.execute("SELECT COUNT(*) FROM favorites WHERE user_id = ?", (principal.user_id,)).fetchone()[0])
        return {"ok": True, "favorite": False, "total": total}

    @router.get("/history")
    def compat_history(
        limit: int = Query(default=60, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        unfinished: str = "",
        order: str = "recent",
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        clause = "WHERE user_id = ? AND finished = 0" if unfinished in ("1", "true") else "WHERE user_id = ?"
        order_sql = "plays DESC, played_at DESC" if order == "plays" else "played_at DESC"
        with ctx.db.user_db() as uconn:
            total = int(uconn.execute(f"SELECT COUNT(*) FROM history {clause}", (principal.user_id,)).fetchone()[0])
            rows = uconn.execute(
                f"SELECT canonical_key, position, duration, played_at, finished, plays FROM history {clause} "
                f"ORDER BY {order_sql} LIMIT ? OFFSET ?",
                (principal.user_id, limit, offset),
            ).fetchall()
        cks = [r["canonical_key"] for r in rows]
        by_ck: dict[str, dict[str, Any]] = {}
        if cks:
            ph = ",".join("?" * len(cks))
            with ctx.db.catalog_db() as cconn:
                by_ck = {
                    r["canonical_key"]: _item_card(r, ctx)
                    for r in cconn.execute(f"SELECT * FROM catalog_items WHERE canonical_key IN ({ph})", tuple(cks))
                }
        items = []
        for r in rows:
            base = by_ck.get(r["canonical_key"])
            if not base:
                continue
            items.append({
                **base,
                "position": round(float(r["position"]), 1),
                "duration": round(float(r["duration"]), 1),
                "played_at": r["played_at"],
                "finished": bool(r["finished"]),
                "plays": int(r["plays"] or 0),
            })
        return {"items": items, "total": total}

    @router.post("/history")
    async def compat_history_upsert(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        try:
            mid = int(body.get("metadata_id"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="metadata_id 必填")
        with ctx.db.catalog_db() as cconn:
            row = _resolve_item_row(cconn, mid)
        ck = row["canonical_key"] if row else f"LEGACY-ID-{mid}"
        pos = max(0.0, float(body.get("position") or 0))
        dur = max(0.0, float(body.get("duration") or 0))
        finished = 1 if (body.get("finished") or (dur and pos >= dur * FINISH_RATIO)) else 0
        if not finished and pos < 5:
            return {"ok": True, "skipped": True}
        now = utc_now_iso()
        with ctx.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO history(user_id, canonical_key, position, duration, played_at, client_ts, finished, plays) "
                "VALUES(?,?,?,?,?,0,?,1) "
                "ON CONFLICT(user_id, canonical_key) DO UPDATE SET position=excluded.position, "
                "duration=excluded.duration, played_at=excluded.played_at, "
                "finished=MAX(history.finished, excluded.finished), "
                "plays=history.plays + (CASE WHEN julianday(excluded.played_at) - julianday(history.played_at) >= 0.020833 THEN 1 ELSE 0 END)",
                (principal.user_id, ck, pos, dur, now, finished),
            )
            h = uconn.execute(
                "SELECT position, duration, finished FROM history WHERE user_id = ? AND canonical_key = ?",
                (principal.user_id, ck),
            ).fetchone()
        return {"ok": True, "position": h["position"], "duration": h["duration"], "finished": bool(h["finished"])}

    @router.get("/backup/export")
    def compat_backup_export(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.backup.export_portable(user_id=principal.user_id)

    @router.post("/backup/import")
    async def compat_backup_import(
        request: Request,
        mode: str = "merge",
        dry_run: str = "",
        kinds: str = "all",
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if principal.role != "admin":
            raise HTTPException(status_code=403, detail="Admin privilege required")
        body = await request.json()
        want = {k.strip() for k in kinds.split(",") if k.strip()} or {"all"}
        return ctx.backup.import_portable(
            body,
            mode=mode,
            dry_run=dry_run.lower() in ("1", "true", "yes") or bool(body.get("dry_run")),
            kinds=want,
            user_id=principal.user_id,
        )

    @router.get("/backup/rollback-info")
    def compat_rollback_info(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.backup.latest_rollback_info()

    @router.post("/backup/rollback")
    def compat_rollback(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if principal.role != "admin":
            raise HTTPException(status_code=403, detail="Admin privilege required")
        try:
            return ctx.backup.rollback_last_import(user_id=principal.user_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/taste")
    def compat_taste(
        limit: int = Query(default=10, ge=3, le=30),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.user_db() as uconn:
            fav_cks = [r["canonical_key"] for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (principal.user_id,))]
            rated_rows = uconn.execute("SELECT canonical_key, score FROM user_ratings WHERE user_id = ?", (principal.user_id,)).fetchall()
            watched_n = int(uconn.execute("SELECT COUNT(*) FROM history WHERE user_id = ?", (principal.user_id,)).fetchone()[0])
        seed_cks = list(set(fav_cks) | {r["canonical_key"] for r in rated_rows if int(r["score"]) >= 4})
        counts: dict[str, dict[str, float]] = {"actors": {}, "tags": {}, "series": {}, "studios": {}}
        if seed_cks:
            ph = ",".join("?" * len(seed_cks))
            with ctx.db.catalog_db() as cconn:
                for r in cconn.execute(
                    f"SELECT actors_json, tags_json, series, studio FROM catalog_items WHERE canonical_key IN ({ph})",
                    tuple(seed_cks),
                ):
                    for a in json.loads(r["actors_json"] or "[]"):
                        counts["actors"][a] = counts["actors"].get(a, 0.0) + 1.0
                    for t in json.loads(r["tags_json"] or "[]"):
                        counts["tags"][t] = counts["tags"].get(t, 0.0) + 1.0
                    if r["series"]:
                        counts["series"][r["series"]] = counts["series"].get(r["series"], 0.0) + 1.0
                    if r["studio"]:
                        counts["studios"][r["studio"]] = counts["studios"].get(r["studio"], 0.0) + 1.0

        def rank(d: dict[str, float]) -> list[dict[str, Any]]:
            pairs = sorted(d.items(), key=lambda kv: -kv[1])[:limit]
            total = sum(v for _, v in pairs) or 1.0
            return [{"name": k, "count": v, "ratio": round(v / total, 3)} for k, v in pairs]

        return {
            "preset": "balanced",
            "explore_ratio": 0.25,
            "presets": [
                {"key": "taste", "label": "更懂我", "desc": "多一点你熟悉的口味"},
                {"key": "balanced", "label": "均衡", "desc": "老口味和新发现各来一些"},
                {"key": "explore", "label": "多惊喜", "desc": "多推你还没碰过的"},
            ],
            "samples": {
                "rated": len(rated_rows),
                "favorites": len(fav_cks),
                "watched": watched_n,
                "seeds": len(seed_cks),
            },
            "actors": rank(counts["actors"]),
            "tags": rank(counts["tags"]),
            "series": rank(counts["series"]),
            "studios": rank(counts["studios"]),
        }

    return router
