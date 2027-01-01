"""Legacy /api/user/* compatibility router.

Bridges legacy Amane-Harmony / Amane-Desktop client contracts cleanly onto AVera's
dual-DB canonical_key brain so existing clients & Golden regressions pass with zero rework.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
import time
from collections import Counter
from copy import deepcopy
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from server.domains import playback_history
from server.domains.catalog_origin import attach_origins
from server.domains.library_art import apply_detail_art, stills_pending
from server.media.creator_titles import folder_label
from server.domains.catalog_removal import removal_revision, retired
from server.domains.source_parts import order_parts, part_fields
from server.ai.search_and_curate import era_and_prefix, watch_weight
from server.api.v1.router import assert_memory_item, get_ctx, require_user
from server.auth import AuthPrincipal
from server.cache import TTLCache
from server.compat.m35_compat import mount_m35_compat_routes, resolve_ck_by_id
from server.config import FINISH_RATIO, VERSION
from server.context import AppContext
from server.db.canonical import parse_media_identity
from server.db.connection import utc_now_iso
from server.db.text_norm import norm_query
from server.domains.query_builder import BadFilterError, _best_score_of, visible_categories
from server.media.classifier import catalog_content_type, get_all_content_type_meta
from server.media.cloud_guard import configured_cloud_mount
from server.providers.base import compute_marks, display_duration, display_tags, source_filename, source_edition_marks
from server.rbac import assert_item_allowed, resolve_allowed_library_keys


# Shelf posters never render synopsis, trailers or still lists.
_SHELF_COLUMNS = (
    "id,canonical_key,number,title,'' AS plot,actors_json,tags_json,studio,series,director,publisher,"
    "release_date,runtime_sec,content_type,scores_json,poster_path,fanart_path,updated_at"
)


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
    from server.media.thumbs import revised_urls
    urls = revised_urls(ctx.sign_media_urls(iid), row)
    from server.media.live_portrait import get_live_cover_path, poster_revision

    lc_p = get_live_cover_path(ctx.discovery.assets_dir, iid, wide=False)
    lc_w = get_live_cover_path(ctx.discovery.assets_dir, iid, wide=True)
    card = {
        "id": iid,
        "canonical_key": row["canonical_key"],
        "number": row["number"] or row["canonical_key"],
        "title": row["title"] or "",
        "plot": row["plot"] or "",
        "actors": json.loads(row["actors_json"] or "[]")[:8],
        "tags": json.loads(row["tags_json"] or "[]")[:12],
        "studio": row["studio"] or "",
        "series": row["series"] or "",
        "director": row["director"] or "",
        "publisher": row["publisher"] or "",
        "release": row["release_date"] or "",
        "runtime": int(row["runtime_sec"] or 0),
        "runtime_sec": int(row["runtime_sec"] or 0),
        "content_type": row["content_type"] or "",
        "score": round(score, 2),
        "poster": (row["poster_path"] if str(row["poster_path"] or "").startswith("/api/v1/pool/art/")
                   else urls["thumb_md"] if row["poster_path"] else ""),
        "fanart": urls["thumb_orig"] if row["fanart_path"] else "",
        "updated_at": row["updated_at"] or "",
        "marks": marks or [],
    }
    if lc_p:
        card["live_cover"] = ctx.signer.signed_image_url(
            f"/api/user/items/{iid}/live-cover?v={poster_revision(lc_p)}"
        )
    if lc_w:
        card["live_cover_wide"] = ctx.signer.signed_image_url(
            f"/api/user/items/{iid}/live-cover?variant=wide&v={int(lc_w.stat().st_mtime)}"
        )
    return card


_SQLITE_IN_BATCH = 500


def _marks_map_for_ids(cconn: sqlite3.Connection, item_ids: list[int]) -> dict[int, list[str]]:
    if not item_ids:
        return {}
    by_id_marks: dict[int, set[str]] = {}
    for i in range(0, len(item_ids), _SQLITE_IN_BATCH):
        chunk = item_ids[i : i + _SQLITE_IN_BATCH]
        ph = ",".join("?" * len(chunk))
        for s in cconn.execute(
            f"SELECT item_id, provider, file_path, media_info_json, version_tags_json, has_external_sub FROM catalog_sources WHERE item_id IN ({ph})",
            tuple(chunk),
        ):
            iid = int(s["item_id"])
            by_id_marks.setdefault(iid, set()).update(source_edition_marks(s, display=True))
    return {
        iid: compute_marks(by_id_marks.get(iid, set()))
        for iid in item_ids
    }


def _fetch_cards_by_cks(cconn: sqlite3.Connection, cks: list[str], ctx: AppContext) -> dict[str, dict[str, Any]]:
    if not cks:
        return {}
    rows: list[sqlite3.Row] = []
    uniq = list(dict.fromkeys(cks))
    for i in range(0, len(uniq), _SQLITE_IN_BATCH):
        chunk = uniq[i : i + _SQLITE_IN_BATCH]
        ph = ",".join("?" * len(chunk))
        rows.extend(
            cconn.execute(f"SELECT * FROM catalog_items WHERE canonical_key IN ({ph})", tuple(chunk)).fetchall()
        )
    marks_map = _marks_map_for_ids(cconn, [int(r["id"]) for r in rows])
    return {r["canonical_key"]: _item_card(r, ctx, marks=marks_map.get(int(r["id"]), [])) for r in rows}


def hydrate_daily(ctx, decks, recommendations):
    keys = [x["canonical_key"] for deck in decks for x in deck["items"]] + [x["canonical_key"] for x in recommendations]
    with ctx.db.catalog_db() as conn:
        cards = _fetch_cards_by_cks(conn, keys, ctx)
    hydrated = []
    for deck in decks:
        items = [{**cards[x["canonical_key"]], "deck_reason": x["deck_reason"]} for x in deck["items"] if x["canonical_key"] in cards]
        covers = list(dict.fromkeys(url for item in items for url in (item.get("poster"), item.get("fanart")) if url))[:3]
        if len(items) >= 4:
            hydrated.append({**deck, "items": items, "count": len(items), "covers": covers})
    recs = [{**cards[x["canonical_key"]], **{k: x.get(k) for k in ("reason", "reason_text", "banner_ok")}, "reason_kind": x.get("reason", "")} for x in recommendations if x["canonical_key"] in cards]
    return hydrated, recs


def _visible_personal_page(conn, user_id, allowed, *, history=False, unfinished=False,
                           order="recent", keyword="", limit, offset, count=True):
    """Count and slice the same visible set, before materializing cards or playback details."""
    table = "history" if history else "favorites"
    # The owner overlay is a UNION ALL. A join alone builds a temporary index
    # over the entire catalog. Push the exact owner keys into both branches
    # before computing visibility, keyword matches, counts and pagination.
    where = ["u.user_id = ?", f"i.canonical_key IN (SELECT canonical_key FROM personal.{table} WHERE user_id=?)"]
    args = [user_id, user_id]
    if allowed is not None:
        where.append("EXISTS (SELECT 1 FROM catalog_sources src WHERE src.item_id = i.id "
                     "AND src.library_key IN (SELECT value FROM json_each(?)))")
        args.append(json.dumps(sorted(allowed)))
    if history and unfinished:
        where.append("u.finished = 0")
    if keyword.strip():
        conn.create_function("fold_text", 1, lambda v: str(v or "").casefold(), deterministic=True)
        where.append("(instr(fold_text(coalesce(nullif(i.number,''),i.canonical_key)), ?) "
                     "OR instr(fold_text(i.title), ?) OR EXISTS "
                     "(SELECT 1 FROM json_each(i.actors_json) WHERE instr(fold_text(value), ?)))")
        args.extend([keyword.strip().casefold()] * 3)
    source = f"FROM personal.{table} u JOIN catalog_items i ON i.canonical_key=u.canonical_key WHERE " + " AND ".join(where)
    sorting = "u.created_at DESC"
    if history:
        sorting = ("u.plays DESC, " if order == "plays" else "") + "u.played_at DESC"
    total = conn.execute("SELECT count(*) " + source, args).fetchone()[0] if count else None
    rows = conn.execute(f"SELECT u.* {source} ORDER BY {sorting}, u.canonical_key LIMIT ? OFFSET ?",
                        (*args, limit, offset)).fetchall()
    return total, rows


def _resolve_item_row(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row | None:
    """Resolve item by exact catalog_items.id first; fall back to legacy_metadata_id ONLY if absent (fixes dual-ID collision)."""
    row = conn.execute("SELECT * FROM catalog_items WHERE id = ?", (item_id,)).fetchone()
    if row is None and not retired(conn, item_id):
        row = conn.execute(
            "SELECT * FROM catalog_items WHERE legacy_metadata_id = ? ORDER BY id ASC LIMIT 1",
            (item_id,),
        ).fetchone()
    return row


def _home_posters(
    ctx: AppContext, rows: list[sqlite3.Row], used_ids: set[int], *, allow_reuse: bool = False,
) -> list[str]:
    """Prefer fresh, well-described portrait art. Only overlapping libraries may reuse titles."""
    cover_candidates = [
        r for r in rows if (r["poster_path"] or r["fanart_path"]) and (allow_reuse or r["id"] not in used_ids)
    ]
    # Stable ties within each priority tier go to the most recently updated title.
    cover_candidates.sort(key=lambda r: (r["updated_at"] or "", r["id"]), reverse=True)

    def priority(row: sqlite3.Row) -> tuple[bool, bool, bool]:
        has_actors = (row["actors_json"] or "").strip() not in ("", "[]", "null")
        has_metadata = has_actors or _best_score_of(row["scores_json"]) > 0
        return row["id"] in used_ids, not row["poster_path"], not has_metadata

    cover_candidates.sort(key=priority)
    posters: list[str] = []
    picked: set[int] = set()
    from server.media.thumbs import revised_urls
    for row in cover_candidates:
        cid = int(row["id"])
        if cid in picked:
            continue
        urls = revised_urls(ctx.sign_media_urls(cid), row)
        url = urls["thumb_md"] if row["poster_path"] else urls["thumb_orig"]
        if url and url not in posters:
            posters.append(url)
            picked.add(cid)
            if len(posters) == 3:
                break
    used_ids.update(picked)
    return posters


def build_compat_router() -> APIRouter:
    router = APIRouter(prefix="/api/user", tags=["compat-legacy"])
    config_cache = TTLCache(45, 64)
    shelf_cache = TTLCache(240, 8)

    def _list_libraries_with_counts(cconn, allowed_libs: set[str] | None = None) -> list[dict[str, Any]]:
        ct_map: dict[str, Counter[str]] = {}
        for row in cconn.execute(
            "SELECT cs.library_key, ci.content_type, COUNT(DISTINCT cs.item_id) AS cnt "
            "FROM catalog_sources cs JOIN catalog_items ci ON ci.id = cs.item_id "
            "GROUP BY cs.library_key, ci.content_type"
        ):
            counts = ct_map.setdefault(row["library_key"], Counter())
            counts[catalog_content_type(row["content_type"])] += row["cnt"]
        # Count each work once before expanding the legacy cn channel.
        cnt_map = {key: sum(counts.values()) for key, counts in ct_map.items()}
        for counts in ct_map.values():
            if counts["cn"]:
                counts["cn"] += counts["cn_studio"]
        libraries = []
        groups = {}
        for r in cconn.execute("SELECT id, library_key, name, provider, config_json, root_path FROM libraries ORDER BY id"):
            if allowed_libs is not None and r["library_key"] not in allowed_libs:
                continue
            try:
                config = json.loads(r["config_json"] or "{}")
            except ValueError:
                config = {}
            if not isinstance(config, dict):
                config = {}
            provider = r["provider"]
            cloud = configured_cloud_mount(provider, r["name"], r["root_path"], config)
            lib = {
                "id": int(r["id"]), "key": r["library_key"], "name": r["name"],
                "provider": provider, "count": cnt_map.get(r["library_key"], 0),
                "content_type_counts": ct_map.get(r["library_key"], {}),
                "is_cloud_mount": bool(cloud),
                "default_content_type": str(config.get("default_content_type") or ""),
                "disambiguator": "",
            }
            libraries.append(lib)
            label = {"emby": "Emby", "jellyfin": "Jellyfin"}.get(provider, "网盘" if cloud else "本地")
            groups.setdefault(r["name"], []).append((lib, label))
        for group in groups.values():
            if len(group) < 2:
                continue
            counts = Counter(label for _, label in group)
            for lib, label in group:
                # Stable ids also work for shared parents and remote URLs without exposing paths.
                lib["disambiguator"] = label if counts[label] == 1 else f"{label} #{lib['id']}"
        return libraries

    @router.get("/config")
    def compat_config(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        scope = None if allowed_libs is None else tuple(sorted(allowed_libs))
        key = (ctx.db, principal.user_id, principal.auth_mode in ("bearer", "cookie"), scope)
        version = ctx.db.version("catalog_items", "catalog_sources", "libraries", "smart_groups",
                                 "group_members", "personal_hidden_metadata", "personal_works")
        def load():
            with ctx.db.catalog_db() as cconn:
                libs = _list_libraries_with_counts(cconn, allowed_libs)
                hidden = ctx.smart_groups.get_hidden_item_ids(scope="catalog")
                hidden_records = ctx.smart_groups.hidden_metadata_ids(principal.user_id) - hidden
                hidden.update(hidden_records)
                from server.ingest.inventory import source_condition
                visibility, args = source_condition(allowed_libs)
                ids = {r[0] for r in cconn.execute(
                    "SELECT DISTINCT ci.canonical_key FROM catalog_sources cs JOIN catalog_items ci ON ci.id=cs.item_id "
                    f"WHERE {visibility}", args,
                )}
                counts, owned_counts = Counter(), Counter()
                for ck, category in visible_categories(cconn, allowed_libs, hidden):
                    counts[category] += 1
                    if ck in ids:
                        owned_counts[category] += 1
            labels = {
                "jav": "JAV", "cn_selfie": "国产自拍/网黄", "western": "欧美", "anime": "里番",
                "comic_3d": "3D/AI漫剧", "cn_studio": "国产厂牌", "cn": "国产", "fc2": "FC2", "clip": "小视频",
            }
            meta = get_all_content_type_meta()
            for key in sorted(counts.keys() - labels.keys()):
                labels[key] = meta.get(key, {}).get("label") or key
            if counts["cn"]:
                counts["cn"] += counts["cn_studio"]  # Legacy cn filter includes studio titles.
                owned_counts["cn"] += owned_counts["cn_studio"]
            return {
                "hidden_metadata_count": len(hidden_records) if allowed_libs is None and principal.auth_mode in ("bearer", "cookie") else 0,
                "owned_counts": dict(owned_counts),
                "content_types": [{"key": k, "label": label, "count": counts[k]} for k, label in labels.items() if counts[k]],
                "version": VERSION,
                "playback_source": "avera.local",
                "image_token": "",
                "libraries": libs,
                "generated_at": utc_now_iso(),
            }

        return config_cache.get_or_create(key, load, version=version)

    @router.get("/libraries")
    def compat_libraries(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        with ctx.db.catalog_db() as cconn:
            libs = _list_libraries_with_counts(cconn, allowed_libs)
        return {"items": libs}

    @router.get("/home")
    def compat_home(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        qp = dict(request.query_params)
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        cache_key = (principal.user_id, None if allowed_libs is None else tuple(sorted(allowed_libs)))
        refresh = any(v.strip().lower() in {"1", "true", "yes"} for v in (qp.pop("fresh", ""), qp.pop("refresh", "")))
        # Opt in only. Old clients and explicit refreshes always get the full payload.
        first = qp.pop("stage", "") == "first" and not refresh
        if qp.get("daily_mode", "all") not in {"all", "plot", "visual", "explore"}:
            raise HTTPException(status_code=422, detail="无效的每日推荐模式")
        cache = ctx._home_snapshot_cache
        snapshot_key = (cache_key, tuple(sorted(qp.items())))
        first_key = (*snapshot_key, "first")
        from server.ai.daily_curator import daily_evidence_scope, home_inputs
        inputs = home_inputs(ctx.db, principal.user_id)
        shelf_version = (inputs.libraries, ctx.db.version(
            "personal_hidden_metadata", "catalog_items", "catalog_sources", "actors", "item_actors",
            "source_observations", "local_copy_proofs", "removed_review_sources", "personal_works",
            "smart_groups", "group_members", "cover_override", "meta_override", "temp_cover",
        ))
        version = (shelf_version, inputs, ctx.db.version(
            "favorites", "history", "user_ratings", "watch_later", "story_scripts",
            "media_plot_tags", "tombstone_ledger", "collection_items", "still_likes", "collections",
            "still_attrs", "media_chapters", "user_satisfactions", "radar_follows", "personal_cast", "users",
        ))
        day = dt.date.today().isoformat()
        flight_key = (snapshot_key, first, version, refresh, day)
        preview = None
        with ctx._home_snapshot_lock:
            if not refresh:
                for lookup in (snapshot_key, first_key):
                    entry = cache.get(lookup)
                    if (entry and entry[0] > time.monotonic() and entry[1] == qp
                            and entry[3] == version and entry[2]["home_date"] == day):
                        cache[lookup] = cache.pop(lookup)
                        if lookup == snapshot_key or first:
                            return entry[2]
                        preview = entry[2]
            flights = getattr(ctx, "_home_snapshot_flights", None)
            if flights is None:
                flights = ctx._home_snapshot_flights = {}
            flight = flights.get(flight_key)
            leader = flight is None
            if leader:
                flight = flights[flight_key] = {"event": threading.Event()}
        if not leader:
            flight["event"].wait()
            if "error" in flight:
                raise flight["error"]
            return flight["result"]

        try:
            with daily_evidence_scope(ctx.db, principal.user_id, allowed_library_keys=allowed_libs,
                                      refresh=refresh, stamp=inputs):
                result = _build_compat_home(principal, ctx, qp, allowed_libs, cache_key, refresh, shelf_version,
                                             first, preview)
            with ctx._home_snapshot_lock:
                key = first_key if first else snapshot_key
                if not first:
                    cache.pop(first_key, None)
                cache.pop(key, None)
                if len(cache) >= 32:
                    cache.pop(next(iter(cache)), None)
                cache[key] = (time.monotonic() + 60, qp, result, version)
            flight["result"] = result
            return result
        except BaseException as exc:
            flight["error"] = exc
            raise
        finally:
            with ctx._home_snapshot_lock:
                flights.pop(flight_key, None)
                flight["event"].set()

    def _catalog_shelves(principal, ctx, allowed_libs):
        # No history, daily recommendations or user ranking in this snapshot.
        with ctx.db.user_db() as uconn:
            overrides = dict(uconn.execute(
                "SELECT key, url FROM cover_override WHERE user_id = ? AND kind = 'library' AND url != ''",
                (principal.user_id,),
            ))
        with ctx.db.catalog_db() as cconn:
            libs = _list_libraries_with_counts(cconn, allowed_libs)
            if allowed_libs is None:
                total_items = cconn.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0]
                latest = cconn.execute("SELECT * FROM catalog_items ORDER BY updated_at DESC, id DESC LIMIT 12").fetchall()
            elif len(allowed_libs) == 0:
                total_items = 0
                latest = []
            else:
                lkeys = sorted(allowed_libs)
                ph = ",".join("?" * len(lkeys))
                latest = cconn.execute(
                    "SELECT ci.* FROM catalog_items ci WHERE EXISTS ("
                    "SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ci.id "
                    f"AND cs.library_key IN ({ph})) ORDER BY ci.updated_at DESC, ci.id DESC LIMIT 12",
                    tuple(lkeys),
                ).fetchall()
                total_items = cconn.execute(
                    f"SELECT COUNT(DISTINCT item_id) FROM catalog_sources WHERE library_key IN ({ph})", tuple(lkeys),
                ).fetchone()[0]
            # Start from each library's indexed membership. Repeatedly probing
            # every recent item for a sparse library scales with library count.
            # IN also prevents multiple editions consuming multiple slots.
            shelves: dict[str, list] = {}
            extras: dict[str, list] = {}
            for lib in libs:
                key = lib["key"]
                if not lib["count"]:
                    continue
                recent = cconn.execute(
                    f"SELECT {_SHELF_COLUMNS} FROM catalog_items WHERE id IN ("
                    "SELECT ci.id FROM catalog_items ci WHERE ci.id IN "
                    "(SELECT cs.item_id FROM catalog_sources cs WHERE cs.library_key=?) "
                    "ORDER BY ci.updated_at DESC,ci.id DESC LIMIT 12) ORDER BY updated_at DESC,id DESC", (key,),
                ).fetchall()
                shelves[key] = recent
                if lib["count"] > len(recent) and sum(bool(r["poster_path"]) for r in recent) < 3:
                    # Reach older portrait art before considering landscape fallbacks.
                    for condition in ("ci.poster_path!=''", "ci.poster_path='' AND ci.fanart_path!=''"):
                        extra = cconn.execute(
                            "SELECT ci.id, ci.poster_path, ci.fanart_path, ci.updated_at, ci.actors_json, ci.scores_json "
                            f"FROM catalog_items ci WHERE {condition} AND ci.id IN ("
                            "SELECT cs.item_id FROM catalog_sources cs WHERE cs.library_key=?) "
                            "ORDER BY ci.updated_at DESC, ci.id DESC LIMIT 12", (key,),
                        ).fetchall()
                        extras.setdefault(key, []).extend(extra)
                        if len(extra) >= 3:
                            break
            card_ids = {int(r["id"]) for r in latest}
            card_ids.update(int(r["id"]) for rows in shelves.values() for r in rows[:8])
            latest_marks = _marks_map_for_ids(cconn, list(card_ids))
            # P1-11: Per-library latest shelf rows + distinct real covers per library (NEVER identical fallback!)
            lib_rows: list[dict[str, Any]] = []
            used_lib_cover_ids: set[int] = set()
            for lib in libs:
                l_items = shelves.get(lib["key"], [])
                l_cards = [_item_card(r, ctx, marks=latest_marks.get(int(r["id"]), [])) for r in l_items[:8]]
                lib_rows.append({
                    "id": str(lib["id"]),
                    "kind": "library",
                    "library_id": lib["id"],
                    "library_key": lib["key"],
                    "name": lib["name"],
                    "title": lib["name"],
                    "count": lib["count"],
                    "items": l_cards,
                })
                lib_posters = _home_posters(
                    ctx, l_items + extras.get(lib["key"], []), used_lib_cover_ids, allow_reuse=True,
                )
                custom = overrides.get(f"lib-{lib['id']}") or overrides.get(lib["key"])
                lib["has_custom_cover"] = bool(custom)
                lib["cover"] = ctx.public_image_url(custom) if custom else next(iter(lib_posters), "")
                lib["posters"] = lib_posters

            # Modern Home View: Non-empty Content Categories with distinct real covers
            hidden_ids = ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=principal.user_id)
            cat_cks_map: dict[str, list[str]] = {}
            for ck_v, ct_v in visible_categories(cconn, allowed_libs, hidden_ids):
                cat_cks_map.setdefault(ct_v, []).append(str(ck_v))
            if cat_cks_map.get("cn") and cat_cks_map.get("cn_studio"):
                cat_cks_map["cn"] = list(dict.fromkeys(cat_cks_map["cn"] + cat_cks_map["cn_studio"]))
            elif cat_cks_map.get("cn_studio") and not cat_cks_map.get("cn"):
                cat_cks_map["cn"] = list(cat_cks_map["cn_studio"])
            cat_labels = {
                "jav": "日本影片（JAV）",
                "fc2": "FC2",
                "cn_selfie": "国产自拍 / 网黄",
                "cn": "国产厂牌",
                "western": "欧美影片",
                "anime": "里番动漫",
                "comic_3d": "AI 漫剧 / 3D",
                "clip": "小视频",
            }
            all_ct_meta = get_all_content_type_meta()
            for ck_extra in sorted(cat_cks_map.keys() - set(cat_labels.keys()) - {"cn_studio"}):
                cat_labels[ck_extra] = str(all_ct_meta.get(ck_extra, {}).get("label") or ck_extra)
            content_categories: list[dict[str, Any]] = []
            category_rows: list[dict[str, Any]] = []
            used_cat_cover_ids: set[int] = set()
            from server.domains import collection_cards
            special = [*cat_cks_map.get("cn_selfie", []), *cat_cks_map.get("comic_3d", [])]
            collections = collection_cards.index(cconn, special)
            # Select across the whole visible category before limiting the shelf.
            shelf_keys = {}
            for kind, keys in cat_cks_map.items():
                if kind not in ("cn_selfie", "comic_3d"):
                    shelf_keys[kind] = keys[-60:]
                    continue
                ordered = cconn.execute(
                    "SELECT ci.canonical_key,ci.content_type,ci.poster_path FROM json_each(?) k "
                    "CROSS JOIN catalog_items ci ON ci.canonical_key=k.value ORDER BY ci.updated_at DESC,ci.id DESC",
                    (json.dumps(keys),))
                shelf_keys[kind] = [r["canonical_key"] for r in collection_cards.shelf(ordered, collections, diverse=True)]
            samples = list({ck for values in cat_cks_map.values() for ck in values[-120:]} |
                           {ck for keys in shelf_keys.values() for ck in keys})
            covers = {}
            for start in range(0, len(samples), 800):
                batch = samples[start:start + 800]
                ph = ",".join("?" * len(batch))
                for row in cconn.execute(
                    f"SELECT {_SHELF_COLUMNS} FROM catalog_items WHERE canonical_key IN ({ph})", batch,
                ):
                    covers[row["canonical_key"]] = row
            cat_card_ids = {
                int(covers[ck]["id"])
                for values in shelf_keys.values()
                for ck in values
                if ck in covers
            }
            extra_cat_ids = list(cat_card_ids - set(latest_marks.keys()))
            if extra_cat_ids:
                latest_marks.update(_marks_map_for_ids(cconn, extra_cat_ids))
            for ct_key, ct_lbl in cat_labels.items():
                cks_list = cat_cks_map.get(ct_key) or []
                if not cks_list:
                    continue
                c_posters = _home_posters(
                    ctx, [covers[ck] for ck in cks_list[-120:] if ck in covers], used_cat_cover_ids,
                )
                custom_cat = overrides.get(f"cat-{ct_key}")
                # Keep the wider cover pool independent of the existing recent shelf.
                all_cat_rows = sorted(
                    (covers[ck] for ck in shelf_keys[ct_key] if ck in covers),
                    key=lambda r: (r["updated_at"] or "", r["id"]), reverse=True,
                )
                content_categories.append({
                    "key": ct_key,
                    "label": ct_lbl,
                    "count": len(cks_list),
                    "has_custom_cover": bool(custom_cat),
                    "cover": ctx.public_image_url(custom_cat) if custom_cat else (c_posters[0] if c_posters else ""),
                    "posters": c_posters,
                })
                shelf_items = all_cat_rows[:8]
                if shelf_items:
                    category_rows.append({
                        "id": f"cat:{ct_key}",
                        "kind": "category",
                        "content_type": ct_key,
                        "name": ct_lbl,
                        "title": ct_lbl,
                        "count": len(cks_list),
                        "items": [_item_card(r, ctx, marks=latest_marks.get(int(r["id"]), [])) for r in shelf_items],
                    })

        cards = [_item_card(r, ctx, marks=latest_marks.get(int(r["id"]), [])) for r in latest]

        return libs, total_items, cards, lib_rows, content_categories, category_rows, collections

    def _append_pinned(principal, ctx, allowed_libs, category_rows):
        # Append pinned non-private smart-group shelves to modern category_rows (cap at 6)
        try:
            pinned_groups = [
                g for g in ctx.smart_groups.list_groups(
                    user_id=principal.user_id, allowed_library_keys=allowed_libs, include_previews=False,
                )
                if g.get("pinned", True) is not False and g.get("visibility_mode") != "private"
            ][:6]
            for grp in pinned_groups:
                gkey = str(grp.get("group_key") or "").strip()
                if not gkey:
                    continue
                gres = ctx.query_builder.query_items(
                    {"group_key": gkey, "limit": "6", "sort": "recent"},
                    user_id=principal.user_id,
                    sign_fn=lambda iid: ctx.sign_media_urls(iid),
                    card_style="compat",
                    allowed_library_keys=allowed_libs,
                )
                g_items = [{**item, "plot": ""} for item in (gres.get("items") or [])[:8]]
                if g_items:
                    category_rows.append({
                        "id": f"group:{gkey}",
                        "kind": "group",
                        "group_key": gkey,
                        "name": str(grp.get("name") or gkey),
                        "title": str(grp.get("name") or gkey),
                        "count": int(gres.get("total") or len(g_items)),
                        "items": g_items,
                    })
        except Exception:
            pass

    def _build_compat_home(principal, ctx, qp, allowed_libs, cache_key, refresh, shelf_version, first, preview):
        from server.domains import collection_cards

        if first:
            # Avoid the catalog aggregation, global tag/visual work and per-group
            # queries here. Only the complete response is a source of shelf rows.
            libs, cards, lib_rows, content_categories, category_rows, collections = [], [], [], [], [], {}
            total_items = None
        else:
            if refresh:
                ctx.search_curate.invalidate_daily_recommendations_cache(principal.user_id)
                shelf_cache.clear(lambda k: k == (ctx.db, cache_key))
            base = shelf_cache.get_or_create(
                (ctx.db, cache_key), lambda: _catalog_shelves(principal, ctx, allowed_libs),
                version=shelf_version, shared=True,
            )
            # The large collection lookup is read-only. Card decoration is request-local.
            libs, total_items, cards, lib_rows, content_categories, category_rows = deepcopy(base[:-1])
            collections = base[-1]
            _append_pinned(principal, ctx, allowed_libs, category_rows)
        with ctx.db.catalog_for_user(principal.user_id) as cconn:
            _, cw_rows = _visible_personal_page(
                cconn, principal.user_id, allowed_libs, history=True, unfinished=True,
                limit=12, offset=0, count=False,
            )
            by_ck = _fetch_cards_by_cks(cconn, [r["canonical_key"] for r in cw_rows], ctx)
        cw_items: list[dict[str, Any]] = []
        if cw_rows:
            cks = [r["canonical_key"] for r in cw_rows]
            versions = playback_history.sources_for(ctx.db, cks, allowed_libs)
            for hr in cw_rows:
                base = by_ck.get(hr["canonical_key"])
                if base:
                    cw_items.append({
                        **base,
                        **playback_history.resume_fields(hr, versions[hr["canonical_key"]]),
                        "position": round(float(hr["position"]), 1),
                        "duration": round(float(hr["duration"]), 1),
                        "client_ts": int(hr["client_ts"] or 0),
                    })

        if first:
            banners_res = {"items": [], "day": dt.date.today().isoformat()}
        else:
            # Verified daily banners + real daily recommendations (respecting saved preset & explore_ratio)
            dcfg = ctx.discovery.get_daily_config(user_id=principal.user_id)
            banners_res = ctx.discovery.build_banners(
                limit=12,
                user_id=principal.user_id,
                sign_fn=lambda iid: ctx.sign_media_urls(iid),
                allowed_library_keys=allowed_libs,
            )
        banners = banners_res["items"]
        hidden_home = ctx.smart_groups.get_hidden_canonical_keys(scope="home", user_id=principal.user_id)
        banner_cks = {str(b["canonical_key"]) for b in banners} | hidden_home

        # Keep the first image stable across the two replies when it is also
        # eligible for the full view. Banners still take precedence on overlap.
        if preview and preview["hero"] and all(h["canonical_key"] not in banner_cks for h in preview["hero"]):
            hero_pool = deepcopy(preview["hero"])
        else:
            hero_pool = ctx.discovery.build_hero_free_pool(
                qp,
                exclude_cks=banner_cks,
                limit=6,
                user_id=principal.user_id,
                sign_fn=lambda iid: ctx.sign_media_urls(iid),
                allowed_library_keys=allowed_libs,
            )

        hero_filter_active = any(
            str(qp.get(k) or "").strip() for k in ("pstate", "pyear_from", "ptag", "pmin_score")
        )
        if not hero_pool and not hero_filter_active:
            # A small library can fit entirely in the banner row.
            hero_pool = [dict(card) for card in cards if card["canonical_key"] not in hidden_home][:5]
            ctx.discovery.attach_history_progress(hero_pool, user_id=principal.user_id)
        from server.media.live_portrait import LIVE_WIDE_VERSION, get_live_cover_path, poster_revision
        for hero in hero_pool:
            hero["palette"] = ctx.palettes.get_or_extract(hero["canonical_key"])
            # v1 wides may be manual selections. Keep those frames and request
            # one pass for the hero without changing their use in the library.
            for wide, key in ((True, "live_cover_wide"), (False, "live_cover")):
                iid = int(hero["id"])
                path = get_live_cover_path(ctx.discovery.assets_dir, iid, wide=wide)
                if not path:
                    continue
                try:
                    revision = f"{LIVE_WIDE_VERSION}-{path.stat().st_mtime_ns}" if wide else poster_revision(path)
                except OSError:
                    continue
                variant = "wide" if wide else "poster"
                hero[key] = ctx.signer.signed_image_url(
                    f"/api/user/items/{iid}/live-cover?variant={variant}&once=1&v={revision}"
                )

        try:
            daily_batch = max(0, min(999, int(qp.get("daily_batch") or 0)))
        except (TypeError, ValueError):
            daily_batch = 0
        daily_mode = qp.get("daily_mode", "all")
        if first:
            daily_recs, daily_decks, daily_cards = [], [], []
        else:
            daily_recs = ctx.search_curate.build_daily_recommendations(
                user_id=principal.user_id,
                limit=12,
                preset=dcfg["preset"],
                explore_ratio=dcfg["explore_ratio"],
                allowed_library_keys=allowed_libs,
                batch=daily_batch,
                mode=daily_mode,
            )
            decks = ctx.search_curate.build_daily_decks(user_id=principal.user_id, mode=daily_mode, batch=daily_batch, allowed_library_keys=allowed_libs)
            daily_decks, _ = hydrate_daily(ctx, decks, [])
            daily_cards: list[dict[str, Any]] = []
            if daily_recs:
                rec_cks = [str(x["canonical_key"]) for x in daily_recs]
                with ctx.db.catalog_db() as cconn:
                    rec_by_ck = _fetch_cards_by_cks(cconn, rec_cks, ctx)
                for rec in daily_recs:
                    base = rec_by_ck.get(str(rec["canonical_key"]))
                    if base:
                        rk = str(rec.get("reason") or "")
                        daily_cards.append({
                            **base,
                            "reason": rk,
                            "reason_kind": rk,
                            "reason_text": rec.get("reason_text", ""),
                            "banner_ok": bool(rec.get("banner_ok", False)),
                        })

            # The legacy fallback must not reintroduce items explicitly rejected
            # by the daily recommender when the remaining candidate pool is empty.
            from server.ai.daily_curator import daily_dismissals
            with ctx.db.user_db() as conn:
                rejected = set(daily_dismissals(conn, principal.user_id))
                rejected.update(r[0] for r in conn.execute(
                    "SELECT canonical_key FROM tombstone_ledger WHERE user_id=? UNION "
                    "SELECT canonical_key FROM user_ratings WHERE user_id=? AND score<=2",
                    (principal.user_id, principal.user_id),
                ))
            recommendations = daily_cards or [c for c in cards if c["canonical_key"] not in rejected and c["canonical_key"] not in hidden_home]
            daily_cards = [dict(card, **collections.get(card["canonical_key"], {}))
                           for card in collection_cards.shelf(recommendations, collections,
                                                              limit=len(recommendations), diverse=True)]
        for row in [*category_rows, *lib_rows]:
            row["items"] = collection_cards.shelf(row.get("items", []), collections)
            for item in row["items"]:
                if item["canonical_key"] in collections:
                    item.update(collections[item["canonical_key"]])
        reasons = {rec["canonical_key"]: rec["reason_text"] for rec in daily_recs}
        names = {name for card in hero_pool for name in card.get("actors", [])[:3] if name}
        chips = {}
        linked: dict[int, list[str]] = {}
        if hero_pool:
            with ctx.db.catalog_db() as cconn:
                for iid, aid, name, avatar in cconn.execute(
                    "SELECT ia.item_id,a.id,a.canonical_name,a.avatar_path FROM item_actors ia "
                    "JOIN actors a ON a.id=ia.actor_id WHERE ia.item_id IN (SELECT value FROM json_each(?)) "
                    "UNION ALL SELECT NULL,id,canonical_name,avatar_path FROM actors "
                    "WHERE canonical_name IN (SELECT value FROM json_each(?))",
                    (json.dumps([card["id"] for card in hero_pool]), json.dumps(sorted(names))),
                ):
                    if iid is not None:
                        linked.setdefault(iid, []).append(name)
                    if name not in chips:
                        chips[name] = {"id": aid, "name": name, "avatar": ctx.public_image_url(avatar)}
        for card in hero_pool:
            cast = dict.fromkeys([*card.get("actors", []), *linked.get(card["id"], [])])
            card["actor_details"] = [chips[n] for n in cast if n in chips][:3]
            card["reason_text"] = card.get("reason_text") or reasons.get(card["canonical_key"], "")

        from server.ingest.inventory import source_condition
        predicate, scoped = source_condition(allowed_libs)
        on_home = [*hero_pool, *cards, *daily_cards, *cw_items]
        for row in [*category_rows, *lib_rows]:
            on_home.extend(row.get("items", []))
        from server.domains.library_art import style_domestic_cards
        style_domestic_cards(ctx.db, ctx.query_builder, on_home, user_id=principal.user_id,
                             allowed_library_keys=allowed_libs)
        # Banners are also served independently. Their presentation is applied there.
        on_home.extend(banners)
        with ctx.db.catalog_db() as conn:
            inventory = {int(s[0]): (s[1], bool(s[2])) for s in conn.execute(
                "SELECT cs.item_id,count(*),max(cs.is_online) FROM catalog_sources cs "
                f"WHERE cs.item_id IN (SELECT value FROM json_each(?)) AND {predicate} GROUP BY cs.item_id",
                (json.dumps(list({v["id"] for v in on_home})), *scoped),
            )}
            # Only the small set of spotlight cards needs the same edition
            # measurement as browse. Never probe a mounted file for a caption.
            from server.domains.file_facts import creator_works
            spotlight = creator_works(conn, {v["id"] for v in [*hero_pool, *banners]}, allowed_libs, "recent")
        for v in on_home:
            v["source_count"], v["is_online"] = inventory.get(v["id"], (0, False))
        for v in [*hero_pool, *banners]:
            v["file_fact"] = spotlight.get(v["id"], {}).get("file_fact")
        def prioritize(rows):
            return [v for v in rows if v.get("is_online")] or rows

        hero_pool = prioritize(hero_pool)
        snapshot = {
            "total_items": total_items,
            "is_empty_setup": len(libs) == 0 and total_items == 0,
            "hero": hero_pool,
            "continue": cw_items,
            "continue_watching": cw_items,
            "banners": banners,
            "recommend": daily_cards,
            "daily": daily_cards,
            "daily_decks": daily_decks,
            "daily_mode": daily_mode,
            "libraries": libs,
            "content_categories": content_categories,
            "category_rows": category_rows,
            "rows": lib_rows,
            "home_date": banners_res["day"],
            "generated_at": utc_now_iso(),
        }
        if first:
            snapshot["partial"] = True
            # No count query on the first stage. Only the full reply can tell
            # an empty catalog from an empty set of filtered hero candidates.
            snapshot.pop("total_items")
        return snapshot

    @router.get("/browse")
    def compat_browse(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        qp = dict(request.query_params)
        # Only the v1 projection carries the query builder's folded episode counts.
        folded = qp.get("series_collapse") == "1"
        try:
            res = ctx.query_builder.query_items(
                qp,
                user_id=principal.user_id,
                sign_fn=lambda iid: ctx.sign_media_urls(iid),
                card_style="v1" if folded else "compat",
                allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            )
        except BadFilterError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # Before artwork arrives, let the person who added these folders
        # distinguish local files. Never return a mount path or remote URL.
        if principal.role == "admin":
            bare = {c["id"]: c for c in res["items"] if not (c.get("poster") or c.get("fanart"))
                    or not (c.get("actors") or c.get("studio"))}
            if bare:
                ph = ",".join("?" for _ in bare)
                with ctx.db.catalog_db() as conn:
                    for source in conn.execute(
                        f"SELECT s.id,s.item_id, s.rel_path, s.file_size, s.duration_sec, l.name "
                        "FROM catalog_sources s JOIN libraries l ON l.library_key=s.library_key "
                        f"WHERE s.item_id IN ({ph}) AND s.provider='local' AND s.is_online=1 "
                        "AND s.is_strm=0 AND s.rel_path!='' ORDER BY s.id", tuple(bare),
                    ):
                        fact = bare[source["item_id"]].get("file_fact")
                        if fact and fact["source_id"] != source["id"]:
                            continue
                        parts = source["rel_path"].split("/")
                        bare[source["item_id"]].setdefault("local_hint", {
                            "filename": parts[-1],
                            "folder": parts[-2] if len(parts) > 1 else source["name"].replace(chr(92), "/").split("/")[-1],
                            "size": (fact["bytes"] or 0) if fact else source["file_size"],
                            "seconds": (fact["seconds"] or 0) if fact else display_duration(source),
                        })
                        card = bare[source["item_id"]]
                        hint = card.get("cover_hint")
                        # Only the administrator already sees this relative folder.
                        # Never attach it to the shared card or infer a cast credit from it.
                        if (hint and hint["cloud"] and not hint["group"]
                                and card.get("source_count") == 1 and len(parts) > 1):
                            folder = folder_label(parts, {hint["title"], hint["creator"]})
                            if folder:
                                card["cover_hint"] = {**hint, "group": folder}
        if folded and res["items"]:
            keys = [card["canonical_key"] for card in res["items"]]
            with ctx.db.user_db() as uconn:
                history = {row["canonical_key"]: row for row in uconn.execute(
                    "SELECT canonical_key, position, duration FROM history WHERE user_id = ? "
                    f"AND canonical_key IN ({','.join('?' for _ in keys)})", (principal.user_id, *keys),
                )}
            for card in res["items"]:
                h = history.get(card["canonical_key"])
                card.update(release=card["release_date"], runtime=card["runtime_sec"],
                            position=h["position"] if h else 0, duration=h["duration"] if h else 0)
                if card.get("is_series_card"):
                    card["series_episode_count"] = card["episode_count"]
                    card["series_watched_count"] = card["watched_episodes"]
        if qp.get("q") and qp.get("qmode", "and").lower() != "or":
            ctx.search_stats_tier.record_search_miss(str(qp["q"]), int(res["total"]), user_id=principal.user_id)
        return res

    @router.get("/item/{item_id}")
    def compat_item(
        item_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.db.personal_catalog import resolve_id
        with ctx.db.catalog_for_user(principal.user_id, item_ids=(item_id,)) as cconn:
            resolved = resolve_id(cconn, principal.user_id, item_id)
            row = cconn.execute("SELECT * FROM catalog_items WHERE id=?", (resolved,)).fetchone()
        if not row:
            # Legacy metadata IDs can refer to a different row. Keep the full
            # exact-ID-first lookup, retired-ID guard and old bookmark mapping.
            with ctx.db.catalog_for_user(principal.user_id) as cconn:
                row = _resolve_item_row(cconn, resolve_id(cconn, principal.user_id, item_id))
                if not row:
                    raise HTTPException(status_code=404, detail="条目不存在")
        detail_ids = (int(row["id"]),)
        assert_item_allowed(ctx, principal, item_id=int(row["id"]))
        from server.ingest.inventory import heal_item_offline_sources
        heal_item_offline_sources(ctx, int(row["id"]))
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        from server.ingest.inventory import source_condition
        owned, _ = source_condition(None)
        with ctx.db.catalog_for_user(principal.user_id, item_ids=detail_ids) as cconn:
            srcs = [
                s
                for s in cconn.execute(
                    "SELECT cs.*, "
                    f"{owned} AS owned FROM catalog_sources cs WHERE item_id = ? ORDER BY id ASC",
                    (row["id"],),
                ).fetchall()
                if allowed_libs is None or str(s["library_key"] or "") in allowed_libs
            ]
            from server.scraper.recycle_state import visible_sources
            srcs = visible_sources(cconn, row["canonical_key"], srcs)
            awaiting_stills = stills_pending(cconn, row, srcs, principal.user_id)
            from server.domains.file_facts import details as file_details
            facts = file_details(
                cconn, int(row["id"]), srcs, allowed_libs, db=ctx.db,
                preview=principal.is_admin and principal.auth_mode in ("cookie", "bearer"),
            )
            paths = [s["file_path"] for s in srcs if s["file_path"]]
            triage_reason = ""
            if paths:
                triage = cconn.execute(
                    "SELECT reason_human FROM scrape_triage_inbox WHERE status IN ('red', 'yellow') "
                    f"AND file_path IN ({','.join('?' for _ in paths)}) AND reason_human != '' "
                    "ORDER BY updated_at DESC, id DESC LIMIT 1",
                    paths,
                ).fetchone()
                if triage:
                    triage_reason = triage["reason_human"]
        ck = row["canonical_key"]
        raw_vtags = {t for s in srcs for t in display_tags(s)}
        marks = compute_marks({mark for s in srcs for mark in source_edition_marks(s, display=True)})
        data = _item_card(row, ctx, marks=marks)
        is_non_std = bool(row["is_non_standard"]) or str(ck).startswith("NONSTD-")
        has_media_meta = bool(row["poster_path"] or row["fanart_path"] or row["plot"] or data.get("actors"))
        needs_scrape = is_non_std or not has_media_meta or bool(triage_reason)
        suggested_number = "" if is_non_std else str(row["number"] or ck)
        if srcs and srcs[0]["file_path"]:
            ident = parse_media_identity(srcs[0]["file_path"])
            if not ident.is_non_standard and ident.number and (
                is_non_std or (needs_scrape and ident.number != str(row["number"] or ""))
            ):
                suggested_number = ident.number
        data["source_count"] = sum(bool(s["owned"]) for s in srcs)
        if not data["source_count"]:
            with ctx.db.catalog_for_user(principal.user_id, item_ids=detail_ids) as cconn:
                attach_origins(cconn, [data])
            from server.db.personal_catalog import FIRST_PERSONAL_ID
            if not srcs and int(row["id"]) < FIRST_PERSONAL_ID and principal.is_admin and principal.auth_mode in ("bearer", "cookie"):
                data["removal_revision"] = removal_revision(row)
        data["is_online"] = any(s["owned"] and s["is_online"] for s in srcs)
        data["needs_scrape"] = needs_scrape
        data["suggested_number"] = suggested_number
        data["triage_reason"] = triage_reason
        parts = part_fields(srcs)
        data["files"] = [
            {
                "id": int(s["id"]),
                **parts.get(s["id"], {}),
                "path": s["file_path"] if principal.role == "admin" else source_filename(s["file_path"]),
                "file_fact": facts[s["id"]],
                "size": facts[s["id"]]["bytes"] or 0,
                "duration": facts[s["id"]]["seconds"] or 0,
                "is_online": bool(s["is_online"]),
                "has_external_subtitle": bool(s["has_external_sub"]),
            }
            for s in srcs
        ]
        order_parts(data["files"])
        data["parts_resolved"] = True
        with ctx.db.user_db() as uconn:
            fav = uconn.execute(
                "SELECT 1 FROM favorites WHERE user_id = ? AND canonical_key = ?", (principal.user_id, ck)
            ).fetchone()
            hist = uconn.execute(
                "SELECT position, duration, finished, file_key, source_stamp FROM history WHERE user_id = ? AND canonical_key = ?",
                (principal.user_id, ck),
            ).fetchone()
        data["favorite"] = bool(fav)
        data["position"] = round(float(hist["position"]), 1) if hist else 0
        data["duration"] = round(float(hist["duration"]), 1) if hist else 0
        data["finished"] = bool(hist["finished"]) if hist else False
        data.update(playback_history.detail_fields(ctx.db, principal.user_id, ck, hist, allowed_libs))
        # M3.5 full item enrichment: stills, trailers, comments, ratings, collections, watch_later, meta_override
        raw_stills = [str(u) for u in json.loads(row["extrafanart_json"] or "[]") if u][:12]
        stills = [ctx.public_image_url(u) for u in raw_stills]
        data["stills"] = stills
        from server.domains.still_exploration import item_still_gallery_terms
        data["still_terms"] = item_still_gallery_terms(ctx.db, ck, raw_stills, vision=ctx.vision)
        if awaiting_stills:
            data["stills_pending"] = True
        data["still_ratios"] = [0.0] * len(stills)
        raw_trailers = [str(u) for u in json.loads(row["trailer_urls_json"] or "[]") if u]
        data["trailers"] = ctx.sign_trailer_urls(ck, raw_trailers)
        data["trailer_sources_raw"] = raw_trailers if ctx.settings.trailers_enabled else []
        comments = ctx.media_exp.list_item_comments(ck, user_id=principal.user_id)
        mine_comments = [c for c in comments if c.get("mine")]
        data["comments"] = comments
        data["my_comment"] = mine_comments[0]["body"] if mine_comments else ""
        data["my_comment_count"] = len(mine_comments)
        data["my_rating"] = ctx.discovery.get_rating(ck, user_id=principal.user_id)["score"]
        data["collection_ids"] = ctx.discovery.get_item_collections(ck, user_id=principal.user_id)["ids"]
        ov = ctx.query_builder.load_overrides_map([ck], user_id=principal.user_id).get(ck)
        ctx.query_builder.apply_overrides_to_card(data, ov)
        cast_rows = ctx.discovery.get_item_cast(
            ck, user_id=principal.user_id, item_id=int(row["id"]),
        ).get("items") or []
        cast_by_name = {str(c.get("name") or ""): c for c in cast_rows if c.get("name")}
        ordered_cast: list[dict[str, Any]] = []
        seen_cast_names: set[str] = set()
        for nm in data.get("actors") or []:
            nms = str(nm or "").strip()
            if not nms or nms in seen_cast_names:
                continue
            seen_cast_names.add(nms)
            if nms in cast_by_name:
                ordered_cast.append(cast_by_name[nms])
            else:
                ordered_cast.append({"id": 0, "name": nms, "gender": "female", "age": None, "avatar": ""})
        for c in ([] if (ov or {}).get("fields", {}).get("actors") else cast_rows):
            nms = str(c.get("name") or "").strip()
            if nms and nms not in seen_cast_names:
                seen_cast_names.add(nms)
                ordered_cast.append(c)
        data["actor_details"] = ordered_cast
        with ctx.db.user_db() as uconn:
            data["watch_later"] = bool(
                uconn.execute("SELECT 1 FROM watch_later WHERE user_id = ? AND canonical_key = ?", (principal.user_id, ck)).fetchone()
            )
            from server.domains.media_experience import still_url_identity
            current_stills = {still_url_identity(url): url for url in stills}
            data["still_likes"] = [
                current_stills.get(still_url_identity(ctx.public_image_url(str(r["url"]))), ctx.public_image_url(str(r["url"])))
                for r in uconn.execute(
                    "SELECT url FROM still_likes WHERE user_id = ? AND canonical_key = ? ORDER BY created_at DESC",
                    (principal.user_id, ck),
                )
            ]
            from server.ai.chapter_scope import chapter_row
            ch_row, _ = chapter_row(ctx.db, uconn, ck, principal.user_id)
            if ch_row and str(ch_row["status"] or "") == "ok":
                try:
                    ch_list = json.loads(ch_row["chapters_json"] or "[]")
                except Exception:
                    ch_list = []
                data["has_chapters"] = len(ch_list) > 0
                data["chapter_count"] = len(ch_list)
                if ch_row["summary"]:
                    data["plot_summary"] = str(ch_row["summary"])
            else:
                data["has_chapters"] = False
                data["chapter_count"] = 0
            from server.ai.subtitles import novel_styles_by_key
            data["has_story"] = ck in novel_styles_by_key(uconn, [ck])
        from server.scraper.source_checks import review_display
        manual = (ov or {}).get("fields") or {}
        if not any(field in manual for field in ("title", "plot")):
            review_display(data, dict(row), ck)
        apply_detail_art(ctx, data, row, srcs, principal.user_id, ov, bool(raw_stills))
        return data

    @router.get("/favorites")
    def compat_favorites(
        limit: int = Query(default=60, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        visible: bool = False,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed = resolve_allowed_library_keys(ctx, principal)
        if visible or allowed is not None:
            with ctx.db.catalog_for_user(principal.user_id) as conn:
                total, rows = _visible_personal_page(conn, principal.user_id, allowed, limit=limit, offset=offset)
                keys = [row["canonical_key"] for row in rows]
                cards = _fetch_cards_by_cks(conn, keys, ctx)
                return {"items": [cards[k] for k in keys if k in cards], "total": total}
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
            with ctx.db.catalog_for_user(principal.user_id) as cconn:
                by_ck = _fetch_cards_by_cks(cconn, cks, ctx)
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
        allowed = resolve_allowed_library_keys(ctx, principal)
        visible_cks: set[str] = set()
        if cks:
            with ctx.db.catalog_for_user(principal.user_id) as cconn:
                for i in range(0, len(cks), _SQLITE_IN_BATCH):
                    chunk = cks[i : i + _SQLITE_IN_BATCH]
                    ph = ",".join("?" * len(chunk))
                    sql = f"SELECT id, canonical_key FROM catalog_items WHERE canonical_key IN ({ph})"
                    args = list(chunk)
                    if allowed is not None:
                        sql += " AND EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id = catalog_items.id AND cs.library_key IN (SELECT value FROM json_each(?)))"
                        args.append(json.dumps(sorted(allowed)))
                    for r in cconn.execute(sql, args):
                        ids.append(int(r["id"]))
                        visible_cks.add(r["canonical_key"])
        if allowed is not None:
            cks = [ck for ck in cks if ck in visible_cks]
        return {"ids": ids, "canonical_keys": cks}

    @router.put("/favorites/{item_id}")
    def compat_fav_add(
        item_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_for_user(principal.user_id) as cconn:
            from server.db.personal_catalog import FIRST_PERSONAL_ID, resolve_id
            row = _resolve_item_row(cconn, resolve_id(cconn, principal.user_id, item_id))
            if row is None and item_id >= FIRST_PERSONAL_ID:
                raise HTTPException(404, "未找到这部作品。")
        ck = row["canonical_key"] if row else f"LEGACY-ID-{item_id}"
        assert_memory_item(ctx, principal, ck)
        with ctx.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(?,?,?)",
                (principal.user_id, ck, utc_now_iso()),
            )
            total = ctx.discovery.memory_total(uconn, principal.user_id, favorites=True)
        return {"ok": True, "favorite": True, "total": total}

    @router.delete("/favorites/{item_id}")
    def compat_fav_del(
        item_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_for_user(principal.user_id) as cconn:
            from server.db.personal_catalog import FIRST_PERSONAL_ID, resolve_id
            row = _resolve_item_row(cconn, resolve_id(cconn, principal.user_id, item_id))
            if row is None and item_id >= FIRST_PERSONAL_ID:
                raise HTTPException(404, "未找到这部作品。")
        ck = row["canonical_key"] if row else f"LEGACY-ID-{item_id}"
        assert_memory_item(ctx, principal, ck)
        with ctx.db.user_db() as uconn:
            uconn.execute("DELETE FROM favorites WHERE user_id = ? AND canonical_key = ?", (principal.user_id, ck))
            # Inherited legacy rule: removing favorite cascades out of static collections
            uconn.execute("DELETE FROM collection_items WHERE user_id = ? AND canonical_key = ?", (principal.user_id, ck))
            total = ctx.discovery.memory_total(uconn, principal.user_id, favorites=True)
        return {"ok": True, "favorite": False, "total": total}

    @router.get("/history")
    def compat_history(
        limit: int = Query(default=60, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        unfinished: str = "",
        order: str = "recent",
        q: str = Query(default="", max_length=512),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed = resolve_allowed_library_keys(ctx, principal)
        with ctx.db.catalog_for_user(principal.user_id) as conn:
            total, rows = _visible_personal_page(
                conn, principal.user_id, allowed, history=True, order=order,
                unfinished=unfinished in ("1", "true"), keyword=q, limit=limit, offset=offset,
            )
        with ctx.db.user_db() as uconn:
            cks = [r["canonical_key"] for r in rows]
            ratings: dict[str, int] = {}
            collections: dict[str, list[int]] = {}
            if cks:
                ph = ",".join("?" * len(cks))
                ratings = dict(uconn.execute(
                    f"SELECT canonical_key, score FROM user_ratings WHERE user_id = ? AND canonical_key IN ({ph})",
                    (principal.user_id, *cks),
                ))
                for ck, cid in uconn.execute(
                    "SELECT DISTINCT canonical_key, collection_id FROM collection_items "
                    f"WHERE user_id = ? AND canonical_key IN ({ph}) ORDER BY collection_id",
                    (principal.user_id, *cks),
                ):
                    collections.setdefault(ck, []).append(cid)
        by_ck: dict[str, dict[str, Any]] = {}
        if cks:
            with ctx.db.catalog_for_user(principal.user_id) as cconn:
                by_ck = _fetch_cards_by_cks(cconn, cks, ctx)
        versions = playback_history.sources_for(ctx.db, cks, allowed)
        items = []
        for r in rows:
            base = by_ck.get(r["canonical_key"])
            if not base or (allowed is not None and not versions[r["canonical_key"]]):
                continue
            items.append({
                **base,
                **playback_history.resume_fields(r, versions[r["canonical_key"]]),
                "position": round(float(r["position"]), 1),
                "duration": round(float(r["duration"]), 1),
                "played_at": r["played_at"],
                "client_ts": int(r["client_ts"] or 0),
                "finished": bool(r["finished"]),
                "plays": int(r["plays"] or 0),
                "my_rating": ratings.get(r["canonical_key"], 0),
                "collection_ids": collections.get(r["canonical_key"], []),
            })
        return {"items": items, "total": total}

    @router.post("/history")
    def compat_history_upsert(
        body: dict[str, Any],
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            mid = int(body.get("metadata_id"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="metadata_id 必填")
        with ctx.db.catalog_db() as cconn:
            row = _resolve_item_row(cconn, mid)
        ck = row["canonical_key"] if row else f"LEGACY-ID-{mid}"
        assert_item_allowed(ctx, principal, canonical_key=ck)
        try:
            pos = max(0.0, float(body.get("position") or 0))
            dur = max(0.0, float(body.get("duration") or 0))
            finished = bool(body.get("finished") or (dur and pos >= dur * FINISH_RATIO))
            local_hour = int(body["local_hour"]) if body.get("local_hour") is not None else -1
            h = playback_history.save_progress(
                ctx.db, principal.user_id, ck, pos, dur, finished, body.get("client_ts"), body.get("client_ts_ms") or body.get("updated_ms"),
                body.get("file_key"), resolve_allowed_library_keys(ctx, principal),
                sample=lambda conn: ctx.search_stats_tier.add_play_sample(
                    ck,
                    position=pos,
                    duration=dur,
                    src="legacy",
                    local_date=str(body.get("local_date") or ""),
                    local_hour=local_hour,
                    user_id=principal.user_id, conn=conn,
                ),
            )
        except (ValueError, TypeError, OverflowError) as exc:
            raise HTTPException(status_code=422, detail="此版本或进度无效，请重新打开影片。") from exc
        if h.get("skipped") or h.get("stale_ignored"):
            return h
        return {
            "ok": True,
            "position": h["position"],
            "duration": h["duration"],
            "finished": bool(h["finished"]),
            "client_ts": int(h["client_ts"] or 0),
        }

    @router.get("/backup/export")
    def compat_backup_export(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.backup.export_portable(user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal))

    @router.post("/backup/import")
    async def compat_backup_import(
        request: Request,
        mode: str = "merge",
        dry_run: str = "",
        kinds: str = "all",
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        import asyncio
        if principal.role != "admin":
            raise HTTPException(status_code=403, detail="Admin privilege required")
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="请求体不是合法 JSON")
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="请求体必须为 JSON 对象")
        raw_tables = body.get("tables", body.get("kinds"))
        want = set(raw_tables) if isinstance(raw_tables, list) else ({k.strip() for k in kinds.split(",") if k.strip()} or {"all"})
        return await asyncio.to_thread(
            ctx.backup.import_portable,
            body,
            mode=str(body.get("mode") or mode or "merge"),
            dry_run=dry_run.lower() in ("1", "true", "yes") or bool(body.get("dry_run")),
            kinds=want,
            user_id=principal.user_id,
        )

    @router.get("/backup/rollback-info")
    def compat_rollback_info(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if principal.role != "admin":
            raise HTTPException(status_code=403, detail="Admin privilege required")
        return ctx.backup.latest_rollback_info(user_id=principal.user_id)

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
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/taste")
    def compat_taste(
        limit: int = Query(default=10, ge=3, le=30),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.user_db() as uconn:
            fav_cks = [r["canonical_key"] for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (principal.user_id,))]
            rated_rows = uconn.execute("SELECT canonical_key, score FROM user_ratings WHERE user_id = ?", (principal.user_id,)).fetchall()
            history = uconn.execute(
                "SELECT canonical_key, position, duration, finished, plays, played_at FROM history WHERE user_id = ?",
                (principal.user_id,),
            ).fetchall()
        allowed = resolve_allowed_library_keys(ctx, principal)
        if allowed is not None:
            with ctx.db.catalog_for_user(principal.user_id) as cconn:
                visible = {r[0] for r in cconn.execute(
                    "SELECT canonical_key FROM catalog_items WHERE EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id = catalog_items.id AND cs.library_key IN (SELECT value FROM json_each(?)))",
                    (json.dumps(sorted(allowed)),))}
            fav_cks = [ck for ck in fav_cks if ck in visible]
            rated_rows = [r for r in rated_rows if r["canonical_key"] in visible]
            history = [r for r in history if r["canonical_key"] in visible]
        today = dt.date.today()
        implicit = {r["canonical_key"]: watch_weight(r, today) for r in history}
        disliked = {r["canonical_key"] for r in rated_rows if r["score"] <= 2}
        seeds = (set(fav_cks) | {r["canonical_key"] for r in rated_rows if r["score"] >= 4}) - disliked
        weights = Counter(implicit)
        weights.update(seeds)
        for ck in set(fav_cks) - disliked:
            weights[ck] = max(0.85, weights[ck])
        for ck in disliked:
            weights[ck] = -1.0
        counts: dict[str, Counter[str]] = {
            key: Counter() for key in ("actors", "tags", "series", "studios", "eras", "prefixes")
        }
        keys = [ck for ck, w in weights.items() if w]
        with ctx.db.catalog_db() as cconn:
            for i in range(0, len(keys), _SQLITE_IN_BATCH):
                chunk = keys[i:i + _SQLITE_IN_BATCH]
                ph = ",".join("?" * len(chunk))
                for r in cconn.execute(
                    "SELECT canonical_key, actors_json, tags_json, series, studio, release_date, number "
                    f"FROM catalog_items WHERE canonical_key IN ({ph})", chunk,
                ):
                    w = weights[r["canonical_key"]]
                    era, prefix = era_and_prefix(r["release_date"], r["number"])
                    for key, values in (
                        ("actors", json.loads(r["actors_json"])), ("tags", json.loads(r["tags_json"])),
                        ("series", [r["series"]]), ("studios", [r["studio"]]), ("eras", [era]), ("prefixes", [prefix]),
                    ):
                        for name in values:
                            if name:
                                counts[key][name] += w

        def rank(d: Counter[str]) -> list[dict[str, Any]]:
            pairs = [(k, v) for k, v in d.most_common(limit) if v > 0]
            total = sum(v for _, v in pairs) or 1.0
            return [{"name": k, "count": round(v, 4), "ratio": round(v / total, 3)} for k, v in pairs]

        return {
            **ctx.discovery.get_daily_config(user_id=principal.user_id),
            "samples": {
                "rated": len(rated_rows),
                "favorites": len(fav_cks),
                "watched": len(history),
                "seeds": len(seeds),
                "implicit": sum(w != 0 for w in implicit.values()),
                "disliked": len(disliked),
            },
            **{key: rank(d) for key, d in counts.items()},
        }

    # Mount full M3.5a / M3.5b / M3.5c `/api/user/*` compat routes
    mount_m35_compat_routes(router)

    # Short aliases share the legacy handlers and their visibility checks.
    routes = APIRouter()
    routes.include_router(router)
    routes.add_api_route("/api/home", compat_home, methods=["GET"], tags=["compat-legacy"])
    routes.add_api_route("/api/item/{item_id}", compat_item, methods=["GET"], tags=["compat-legacy"])
    return routes
