"""First-Principles Materialized Smart Groups, Privacy Isolation & Post-Ingest Classification Service.

Architecture:
  - Underlying truth: Works (`catalog_items`) × Files (`catalog_sources`).
  - User-facing organization: 1 universal concept — Saved-Filter `分组` (`smart_groups`).
  - Folder scopes are stored as `{library_key, rel_prefix}` (relative to library root) so
    changing host mount paths (`/media` -> `/vol2/media`) keeps 100% of folder groups intact.
  - Materialized SQLite index (`group_members`) provides <10ms counts & switching at 100k+ scale.
  - Strict Deny > Allow privacy isolation: `private` groups stay hidden everywhere unless
    explicitly opened; `hide_home` groups stay out of daily recommendations & watch stats.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import nullcontext
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from server.db.canonical import normalize_number, parse_media_identity
from server.db.canonical_merge import migrate_user_canonical_key
from server.db.connection import DatabaseManager, utc_now_iso
from server.db.release_year import matches_release_year, year_bounds
from server.domains.library_traits import saved_params
from server.media.classifier import (
    CONTENT_TYPE_META,
    classify_media_item,
    infer_dir_default_content_type,
    normalize_content_type,
    parse_episode_info,
)
from server.media.fingerprint import compute_rel_path
from server.providers.base import accumulate_source_tags, canonical_source_path, compute_marks, matches_ltx_edition

VALID_VISIBILITY_MODES = ("normal", "hide_home", "private")
VALID_VIEW_MODES = ("auto", "poster_2x3", "landscape_16x9", "shorts_9x16")

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


def _slugify_group_key(name: str, fallback_idx: int = 1) -> str:
    raw = _SLUG_RE.sub("-", (name or "").strip().lower()).strip("-_")
    if raw:
        return f"grp-{raw[:40]}"
    return f"grp-{fallback_idx}"


def _check_group_reference(conn, key, params):
    seen = {key}
    while ref := (params or {}).get("group_key", "").strip():
        if ref in seen:
            raise ValueError("分组条件不能循环引用。")
        seen.add(ref)
        row = conn.execute("SELECT filter_json FROM smart_groups WHERE group_key=? AND visibility_mode!='private'",
                           (ref,)).fetchone()
        if not row:
            raise ValueError("引用的分组不可用，请重新选择。")
        params = json.loads(row[0] or "{}").get("library_query")


def _norm_rel(raw: str) -> str:
    s = str(raw or "").strip().replace("\\", "/")
    while "//" in s:
        s = s.replace("//", "/")
    return s.strip("/").lower()


def _duration_matches(runtime_sec: int, bucket: str) -> bool:
    b = (bucket or "").strip().lower()
    if not b:
        return True
    if b == "short":
        return 0 < runtime_sec < 600
    if b == "medium":
        return 600 <= runtime_sec < 2700
    if b == "feature":
        return 2700 <= runtime_sec <= 9000
    if b == "under_30m":
        return 0 < runtime_sec < 1800
    if b == "30_90m":
        return 1800 <= runtime_sec < 5400
    if b == "90_150m":
        return 5400 <= runtime_sec <= 9000
    if b in ("long", "over_150m", "epic"):
        return runtime_sec > 9000
    return True


def has_active_filter(flt: dict[str, Any]) -> bool:
    if not isinstance(flt, dict):
        return False
    for k, v in flt.items():
        if k in ("sort", "order"):
            continue
        if isinstance(v, (list, set, tuple)) and len(v) > 0:
            return True
        if isinstance(v, bool) and v is True:
            return True
        if k in ("has_sub", "has_metadata", "multi_version") and v is not None:
            return True
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return True
        if isinstance(v, str) and v.strip():
            return True
    return False


def evaluate_filter_on_item(
    row: dict[str, Any],
    sinfo: dict[str, Any],
    flt: dict[str, Any],
    *,
    user_ctx: dict[str, Any] | None = None,
) -> bool:
    """Evaluate a saved-filter JSON specification against a single item + its aggregated source info."""
    if not has_active_filter(flt):
        return False

    if flt.get("year_from") or flt.get("year_to"):
        start, end = year_bounds(flt.get("year_from"), flt.get("year_to"))
        if not matches_release_year(row.get("release_date"), start, end):
            return False

    ck = str(row.get("canonical_key") or "")
    uctx = user_ctx or {}

    # 1. Content Types (OR within list)
    cts = [normalize_content_type(c) for c in (flt.get("content_types") or []) if normalize_content_type(c)]
    if "cn" in cts:
        cts.append("cn_studio")
    if cts:
        item_ct = normalize_content_type(row.get("content_type") or "") or "jav"
        if item_ct not in cts:
            return False

    # 2. Folder Scopes: [{library_key, rel_prefix}] (OR across scopes — immune to mount root moves!)
    raw_scopes = flt.get("folder_scopes") or []
    libs_shorthand = [str(k).strip() for k in (flt.get("libraries") or []) if str(k or "").strip()]
    scopes: list[tuple[str, str]] = []
    for sc in raw_scopes:
        if isinstance(sc, dict):
            lk = str(sc.get("library_key") or "").strip()
            rp = _norm_rel(str(sc.get("rel_prefix") or ""))
            if lk or rp:
                scopes.append((lk, rp))
        elif isinstance(sc, str) and sc.strip():
            if ":" in sc:
                lk, rp = sc.split(":", 1)
                scopes.append((lk.strip(), _norm_rel(rp)))
            else:
                scopes.append((sc.strip(), ""))
    for lk in libs_shorthand:
        scopes.append((lk, ""))

    if scopes:
        src_pairs: list[tuple[str, str]] = sinfo.get("lib_rels") or []
        base_libs: set[str] = sinfo.get("base_libs") or sinfo.get("libs") or set()
        hit_scope = False
        for req_lk, req_rp in scopes:
            if not req_rp:
                if req_lk and req_lk in base_libs:
                    hit_scope = True
                    break
            else:
                for s_lk, s_rp in src_pairs:
                    if req_lk and s_lk != req_lk:
                        continue
                    if s_rp == req_rp or s_rp.startswith(req_rp + "/"):
                        hit_scope = True
                        break
                if hit_scope:
                    break
        if not hit_scope:
            return False

    # 3. Online only / Multi-version
    if flt.get("online_only") and not sinfo.get("online"):
        return False
    mv = flt.get("multi_version")
    if mv is True and int(sinfo.get("count") or 0) < 2:
        return False
    if mv is False and int(sinfo.get("count") or 0) != 1:
        return False

    # 4. Marks (ALL required: 中字 / 4K / 破解 / 流出 / 无码)
    req_marks = [str(m).strip() for m in (flt.get("marks") or []) if str(m or "").strip()]
    if req_marks:
        have_marks = set(compute_marks(sinfo.get("vtags") or set(), has_external_sub=bool(sinfo.get("has_sub"))))
        if not all(m in have_marks for m in req_marks):
            return False

    # 5. Mosaics (ANY match: UNCENSORED / CRACKED / LEAKED / NONE)
    req_mosaics = [str(m).strip().upper() for m in (flt.get("mosaics") or []) if str(m or "").strip()]
    if req_mosaics:
        have_mos = set(sinfo.get("mosaics") or set())
        ok_m = any((mv == "NONE" and not have_mos) or (mv in have_mos) for mv in req_mosaics)
        if not ok_m:
            return False

    # 6. Subtitles
    has_sub_flt = flt.get("has_sub")
    if "LTX" in req_marks or req_mosaics == ["LTX"]:
        if not matches_ltx_edition(
            sinfo, req_marks, has_sub_flt if isinstance(has_sub_flt, bool) else None,
            online=bool(flt.get("online_only")), folders=scopes,
        ):
            return False
    elif has_sub_flt is True and not sinfo.get("has_sub"):
        return False
    elif has_sub_flt is False and sinfo.get("has_sub"):
        return False

    # 7. Duration bucket & orientation & has_metadata
    dur_bucket = str(flt.get("duration_bucket") or "").strip().lower()
    if dur_bucket:
        rt = int(row.get("runtime_sec") or sinfo.get("max_duration") or 0)
        if not _duration_matches(rt, dur_bucket):
            return False

    orient = str(flt.get("orientation") or "").strip().lower()
    if orient:
        item_orient = str(row.get("media_orientation") or "").strip().lower()
        if item_orient != orient:
            return False

    has_meta_flt = flt.get("has_metadata")
    if has_meta_flt is not None:
        item_has_meta = bool(row.get("has_metadata")) or bool(
            row.get("plot") or row.get("studio") or row.get("release_date")
        )
        if bool(has_meta_flt) != item_has_meta:
            return False

    # 8. Text / Facets (tags, actor, studio, series, prefix, q)
    req_tags = [str(t).strip() for t in (flt.get("tags") or []) if str(t or "").strip()]
    if req_tags:
        itags = set(json.loads(row.get("tags_json") or "[]"))
        if not all(t in itags for t in req_tags):
            return False

    req_tags_any = [str(t).strip() for t in (flt.get("tags_any") or []) if str(t or "").strip()]
    if req_tags_any:
        itags = set(json.loads(row.get("tags_json") or "[]"))
        if not any(t in itags for t in req_tags_any):
            return False

    actor_q = str(flt.get("actor") or "").strip().lower()
    if actor_q:
        iactors = [str(a).lower() for a in json.loads(row.get("actors_json") or "[]")]
        if not any(actor_q in a for a in iactors):
            return False

    studio_q = str(flt.get("studio") or "").strip().lower()
    if studio_q and studio_q not in str(row.get("studio") or "").lower():
        return False

    series_q = str(flt.get("series") or "").strip().lower()
    if series_q and series_q not in str(row.get("series") or "").lower():
        return False

    prefix_q = str(flt.get("prefix") or "").strip().upper()
    if prefix_q and not str(row.get("number") or "").upper().startswith(prefix_q):
        return False

    q_txt = str(flt.get("q") or "").strip().lower()
    if q_txt:
        hay = (
            f"{ck} {row.get('number') or ''} {row.get('title') or ''} "
            f"{row.get('actors_json') or ''} {row.get('tags_json') or ''} "
            f"{row.get('studio') or ''} {row.get('series') or ''}"
        ).lower()
        if q_txt not in hay:
            return False

    # 9. Score / Personal State / Min Rating
    min_score = float(flt.get("min_score") or 0)
    if min_score > 0:
        scores = json.loads(row.get("scores_json") or "{}")
        best_sc = 0.0
        for v in (scores.values() if isinstance(scores, dict) else []):
            try:
                best_sc = max(best_sc, float(v))
            except (TypeError, ValueError):
                pass
        if best_sc < min_score:
            return False

    min_rating = int(flt.get("min_rating") or 0)
    if min_rating > 0:
        ratings_map: dict[str, int] = uctx.get("ratings") or {}
        if ratings_map.get(ck, 0) < min_rating:
            return False

    state_q = str(flt.get("state") or "").strip().lower()
    if state_q and state_q != "any":
        favs: set[str] = uctx.get("favs") or set()
        watched: set[str] = uctx.get("watched") or set()
        ratings_map = uctx.get("ratings") or {}
        if state_q == "fav" and ck not in favs:
            return False
        if state_q == "rated" and ratings_map.get(ck, 0) < 4:
            return False
        if state_q == "watched" and ck not in watched:
            return False
        if state_q == "unwatched" and ck in watched:
            return False

    return True


class SmartGroupService:
    """Manages materialized saved-filter Smart Groups, privacy isolation, & auto-reclassification."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.image_url_fn: Callable[[str], str] | None = None
        from server.cache import TTLCache
        self._unowned_hidden = TTLCache(60, 16)

    def hidden_metadata_ids(self, user_id: int | None):
        from server.domains.catalog_visibility import active_ids
        if user_id is None:
            return frozenset()
        ver = self.db.version("catalog_items", "catalog_sources", "personal_hidden_metadata")
        return self._unowned_hidden.get_or_create(
            user_id, lambda: frozenset(active_ids(self.db, user_id)), version=ver, shared=True,
        )

    def _pub_url(self, raw: str) -> str:
        s = str(raw or "").strip()
        if not s:
            return ""
        return str(self.image_url_fn(s)) if callable(self.image_url_fn) else s

    def _load_user_ctx(self, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            favs = {
                str(r["canonical_key"])
                for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (user_id,))
            }
            watched = {
                str(r["canonical_key"])
                for r in uconn.execute("SELECT canonical_key FROM history WHERE user_id = ? AND position > 0", (user_id,))
            }
            ratings = {
                str(r["canonical_key"]): int(r["score"])
                for r in uconn.execute("SELECT canonical_key, score FROM user_ratings WHERE user_id = ?", (user_id,))
            }
        return {"favs": favs, "watched": watched, "ratings": ratings}

    def _load_item_pool(self, cconn) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
        lib_roots = {
            str(r["library_key"]): str(r["root_path"] or "")
            for r in cconn.execute("SELECT library_key, root_path FROM libraries").fetchall()
        }
        src_info: dict[int, dict[str, Any]] = {}
        for s in cconn.execute(
            "SELECT item_id, library_key, file_path, rel_path, is_online, duration_sec, "
            "version_tags_json, has_external_sub, media_info_json FROM catalog_sources"
        ).fetchall():
            iid = int(s["item_id"])
            slot = src_info.setdefault(
                iid,
                {
                    "libs": set(),
                    "base_libs": set(),
                    "lib_rels": [],
                    "count": 0,
                    "online": False,
                    "max_duration": 0,
                    "vtags": set(),
                    "has_sub": False,
                    "mosaics": set(),
                },
            )
            slot["count"] += 1
            lk = str(s["library_key"] or "")
            if lk:
                slot["libs"].add(lk)
                slot["base_libs"].add(lk)
            rp = _norm_rel(str(s["rel_path"] or ""))
            if not rp and lk in lib_roots and s["file_path"]:
                rp = _norm_rel(compute_rel_path(str(s["file_path"]), lib_roots[lk]))
            slot["lib_rels"].append((lk, rp))
            if s["is_online"]:
                slot["online"] = True
            slot["max_duration"] = max(slot["max_duration"], int(s["duration_sec"] or 0))
            accumulate_source_tags(slot, s, location=(lk, rp))

        rows = [dict(r) for r in cconn.execute("SELECT * FROM catalog_items").fetchall()]
        return rows, src_info

    # ------------------------------------------------------------------
    # Materialization Engine (<10ms group queries)
    # ------------------------------------------------------------------

    def _library_rules(self, conn, user_id: int, *, focus: int | None = None,
                       allowed: set[str] | None = None):
        """One unpaged browse snapshot shared by all new groups in this transaction.

        Legacy rules (including OR folders and explicit inclusions) keep their
        original meaning. Membership is computed before the separate visibility
        check so a private group cannot make itself empty during recomputation.
        """
        from server.domains.query_builder import UnifiedQueryBuilder

        engine = UnifiedQueryBuilder(self.db)
        snap = None

        def resolve(flt: dict) -> set[int] | None:
            nonlocal snap
            params = saved_params(flt)
            if params is None:
                return None
            if snap is None:
                snap = engine._load_snapshot(connection=conn, focus=focus, allowed=allowed)
            matches = set(engine._query_items_uncached(
                params, user_id=user_id, allowed_library_keys=allowed, card_style="membership", snapshot=snap,
            )["items"])
            # The membership engine has no group service. Use materialized members
            # in this transaction without recursively evaluating another filter.
            if ref := params.get("group_key", "").strip():
                matches.intersection_update(r[0] for r in conn.execute(
                    "SELECT m.item_id FROM group_members m JOIN smart_groups g ON g.id=m.group_id "
                    "WHERE g.group_key=? AND g.visibility_mode!='private'", (ref,)))
            return matches

        return resolve

    def recompute_group(self, group_id: int, *, user_id: int = 1,
                        connection: sqlite3.Connection | None = None) -> int:
        uctx = self._load_user_ctx(user_id=user_id)
        now = utc_now_iso()
        with (nullcontext(connection) if connection is not None else self.db.catalog_db()) as cconn:
            grow = cconn.execute("SELECT * FROM smart_groups WHERE id = ?", (group_id,)).fetchone()
            if not grow:
                return 0
            flt = json.loads(grow["filter_json"] or "{}")
            inc_keys = set(json.loads(grow["include_keys_json"] or "[]"))
            exc_keys = set(json.loads(grow["exclude_keys_json"] or "[]"))
            exact = self._library_rules(cconn, user_id)(flt)
            if exact is not None:
                rows = cconn.execute("SELECT id, canonical_key FROM catalog_items")
                src_info = {}
            else:
                rows, src_info = self._load_item_pool(cconn)

            members: list[tuple[int, int, str]] = []
            for r in rows:
                ck = str(r["canonical_key"])
                iid = int(r["id"])
                if ck in exc_keys:
                    continue
                if ck in inc_keys:
                    members.append((group_id, iid, "pinned"))
                    continue
                sinfo = src_info.get(iid) or {}
                if (iid in exact if exact is not None else evaluate_filter_on_item(r, sinfo, flt, user_ctx=uctx)):
                    members.append((group_id, iid, "rule"))

            cconn.execute("DELETE FROM group_members WHERE group_id = ?", (group_id,))
            if members:
                cconn.executemany(
                    "INSERT OR REPLACE INTO group_members(group_id, item_id, membership_source) VALUES(?,?,?)",
                    members,
                )
            cconn.execute(
                "UPDATE smart_groups SET item_count = ?, updated_at = ? WHERE id = ?",
                (len(members), now, group_id),
            )
            return len(members)

    def recompute_all(self, *, user_id: int = 1) -> dict[str, Any]:
        uctx = self._load_user_ctx(user_id=user_id)
        now = utc_now_iso()
        updated = 0
        with self.db.catalog_db() as cconn:
            groups = [dict(g) for g in cconn.execute("SELECT * FROM smart_groups ORDER BY id ASC").fetchall()]
            if not groups:
                return {"ok": True, "groups_recomputed": 0}
            rows, src_info = self._load_item_pool(cconn)
            resolve = self._library_rules(cconn, user_id)
            for g in groups:
                gid = int(g["id"])
                flt = json.loads(g["filter_json"] or "{}")
                exact = resolve(flt)
                inc_keys = set(json.loads(g["include_keys_json"] or "[]"))
                exc_keys = set(json.loads(g["exclude_keys_json"] or "[]"))
                members: list[tuple[int, int, str]] = []
                for r in rows:
                    ck = str(r["canonical_key"])
                    iid = int(r["id"])
                    if ck in exc_keys:
                        continue
                    if ck in inc_keys:
                        members.append((gid, iid, "pinned"))
                        continue
                    if (iid in exact if exact is not None else
                            evaluate_filter_on_item(r, src_info.get(iid) or {}, flt, user_ctx=uctx)):
                        members.append((gid, iid, "rule"))
                cconn.execute("DELETE FROM group_members WHERE group_id = ?", (gid,))
                if members:
                    cconn.executemany(
                        "INSERT OR REPLACE INTO group_members(group_id, item_id, membership_source) VALUES(?,?,?)",
                        members,
                    )
                cconn.execute(
                    "UPDATE smart_groups SET item_count = ?, updated_at = ? WHERE id = ?",
                    (len(members), now, gid),
                )
                updated += 1
        return {"ok": True, "groups_recomputed": updated}

    def recompute_item(self, item_id: int, *, user_id: int = 1,
                       connection: sqlite3.Connection | None = None) -> int:
        """Incrementally update `group_members` for a single item across all smart_groups (<2ms)."""
        uctx = self._load_user_ctx(user_id=user_id)
        now = utc_now_iso()
        with (nullcontext(connection) if connection is not None else self.db.catalog_db()) as cconn:
            groups = [dict(g) for g in cconn.execute("SELECT * FROM smart_groups").fetchall()]
            if not groups:
                return 0
            r = cconn.execute("SELECT * FROM catalog_items WHERE id = ?", (item_id,)).fetchone()
            if not r:
                cconn.execute("DELETE FROM group_members WHERE item_id = ?", (item_id,))
                return 0
            row = dict(r)
            ck = str(row["canonical_key"])
            lib_roots = {
                str(lr["library_key"]): str(lr["root_path"] or "")
                for lr in cconn.execute("SELECT library_key, root_path FROM libraries").fetchall()
            }
            sinfo: dict[str, Any] = {
                "libs": set(), "base_libs": set(), "lib_rels": [], "count": 0,
                "online": False, "max_duration": 0, "vtags": set(), "has_sub": False, "mosaics": set(),
            }
            for s in cconn.execute("SELECT * FROM catalog_sources WHERE item_id = ?", (item_id,)).fetchall():
                sinfo["count"] += 1
                lk = str(s["library_key"] or "")
                if lk:
                    sinfo["libs"].add(lk)
                    sinfo["base_libs"].add(lk)
                rp = _norm_rel(str(s["rel_path"] or ""))
                if not rp and lk in lib_roots and s["file_path"]:
                    rp = _norm_rel(compute_rel_path(str(s["file_path"]), lib_roots[lk]))
                sinfo["lib_rels"].append((lk, rp))
                if s["is_online"]:
                    sinfo["online"] = True
                sinfo["max_duration"] = max(sinfo["max_duration"], int(s["duration_sec"] or 0))
                accumulate_source_tags(sinfo, s, location=(lk, rp))

            changed = 0
            resolve = self._library_rules(cconn, user_id, focus=item_id)
            for g in groups:
                gid = int(g["id"])
                flt = json.loads(g["filter_json"] or "{}")
                exact = resolve(flt)
                inc_keys = set(json.loads(g["include_keys_json"] or "[]"))
                exc_keys = set(json.loads(g["exclude_keys_json"] or "[]"))
                reason = ""
                if ck not in exc_keys:
                    if ck in inc_keys:
                        reason = "pinned"
                    elif (item_id in exact if exact is not None else evaluate_filter_on_item(row, sinfo, flt, user_ctx=uctx)):
                        reason = "rule"
                if reason:
                    cconn.execute(
                        "INSERT OR REPLACE INTO group_members(group_id, item_id, membership_source) VALUES(?,?,?)",
                        (gid, item_id, reason),
                    )
                else:
                    cconn.execute(
                        "DELETE FROM group_members WHERE group_id = ? AND item_id = ?",
                        (gid, item_id),
                    )
                cnt = int(cconn.execute("SELECT COUNT(*) FROM group_members WHERE group_id = ?", (gid,)).fetchone()[0])
                cconn.execute("UPDATE smart_groups SET item_count = ? WHERE id = ?", (cnt, gid))
                changed += 1
            return changed

    def recompute_item_by_ck(self, canonical_key: str, *, user_id: int = 1) -> int:
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
        if not row:
            return 0
        return self.recompute_item(int(row["id"]), user_id=user_id)

    # ------------------------------------------------------------------
    # Privacy Isolation Helpers (Deny > Allow)
    # ------------------------------------------------------------------

    def get_hidden_item_ids(
        self,
        *,
        scope: str = "catalog",  # "catalog" | "home" | "stats"
        active_group_key: str = "",
        user_id: int | None = None,
        include_removed: bool = False,
    ) -> set[int]:
        """Return item_ids that MUST be excluded under Deny > Allow privacy rules."""
        with self.db.catalog_db() as cconn:
            if scope in ("home", "stats"):
                rows = cconn.execute(
                    "SELECT DISTINCT gm.item_id FROM group_members gm "
                    "JOIN smart_groups sg ON sg.id = gm.group_id "
                    "WHERE sg.visibility_mode IN ('private', 'hide_home')"
                ).fetchall()
            else:
                if active_group_key:
                    rows = cconn.execute(
                        "SELECT DISTINCT gm.item_id FROM group_members gm "
                        "JOIN smart_groups sg ON sg.id = gm.group_id "
                        "WHERE sg.visibility_mode = 'private' AND sg.group_key != ?",
                        (active_group_key,),
                    ).fetchall()
                else:
                    rows = cconn.execute(
                        "SELECT DISTINCT gm.item_id FROM group_members gm "
                        "JOIN smart_groups sg ON sg.id = gm.group_id "
                        "WHERE sg.visibility_mode = 'private'"
                    ).fetchall()
            removed = {} if include_removed else dict(cconn.execute(
                "SELECT DISTINCT r.item_id,i.canonical_key FROM removed_review_sources r "
                "JOIN catalog_items i ON i.id=r.item_id WHERE NOT EXISTS "
                "(SELECT 1 FROM catalog_sources s WHERE s.item_id=r.item_id)"
            ))
        # A personal subscription survives losing the last file of the shared work.
        if removed and user_id:
            with self.db.user_db() as u:
                # Probe the owner's unique (user_id, canonical_key) index
                # only for actual removal candidates, not every subscription.
                personal = set()
                keys = list(removed.values())
                if len(keys) > 500:
                    u.execute("BEGIN")
                for start in range(0, len(keys), 500):
                    batch = keys[start:start + 500]
                    marks = ",".join("?" for _ in batch)
                    personal.update(r[0] for r in u.execute(
                        "SELECT canonical_key FROM personal_works WHERE user_id=? "
                        f"AND canonical_key IN ({marks})", (user_id, *batch)))
            removed = {iid for iid, key in removed.items() if key not in personal}
        return {int(r["item_id"]) for r in rows} | self.hidden_metadata_ids(user_id) | set(removed)

    def get_hidden_canonical_keys(self, *, scope: str = "home", active_group_key: str = "",
                                  user_id: int | None = None) -> set[str]:
        hidden_ids = self.get_hidden_item_ids(scope=scope, active_group_key=active_group_key, user_id=user_id)
        if not hidden_ids:
            return set()
        out: set[str] = set()
        id_list = sorted(hidden_ids)
        with self.db.catalog_db() as cconn:
            for i in range(0, len(id_list), 500):
                chunk = id_list[i : i + 500]
                ph = ",".join("?" * len(chunk))
                for r in cconn.execute(
                    f"SELECT canonical_key FROM catalog_items WHERE id IN ({ph})", tuple(chunk)
                ).fetchall():
                    out.add(str(r["canonical_key"]))
        return out

    def get_group_member_ids(self, group_key: str) -> tuple[dict[str, Any] | None, set[int]]:
        with self.db.catalog_db() as cconn:
            g = cconn.execute("SELECT * FROM smart_groups WHERE group_key = ?", (group_key,)).fetchone()
            if not g:
                return None, set()
            ids = {
                int(r["item_id"])
                for r in cconn.execute("SELECT item_id FROM group_members WHERE group_id = ?", (int(g["id"]),)).fetchall()
            }
        return self._format_group_row(dict(g)), ids

    # ------------------------------------------------------------------
    # CRUD, Live Preview & Zero-Empty-Group Recommendations
    # ------------------------------------------------------------------

    def _format_group_row(self, r: dict[str, Any], previews: list[str] | None = None) -> dict[str, Any]:
        return {
            "id": int(r["id"]),
            "group_key": str(r["group_key"]),
            "name": str(r["name"]),
            "icon": str(r.get("icon") or "📁"),
            "pinned": bool(r.get("pinned", 1)),
            "sort_order": int(r.get("sort_order") or 0),
            "visibility_mode": str(r.get("visibility_mode") or "normal"),
            "view_mode": str(r.get("view_mode") or "auto"),
            "default_sort": str(r.get("default_sort") or "recent"),
            "filter": json.loads(r.get("filter_json") or "{}"),
            "include_keys": json.loads(r.get("include_keys_json") or "[]"),
            "exclude_keys": json.loads(r.get("exclude_keys_json") or "[]"),
            "item_count": int(r.get("item_count") or 0),
            "preview_posters": previews if previews is not None else [],
            "created_at": str(r.get("created_at") or ""),
            "updated_at": str(r.get("updated_at") or ""),
        }

    def list_groups(
        self,
        *,
        include_previews: bool = True,
        user_id: int | None = None,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        with self.db.catalog_db() as cconn:
            rows = [
                dict(r)
                for r in cconn.execute(
                    "SELECT * FROM smart_groups ORDER BY pinned DESC, sort_order ASC, id ASC"
                ).fetchall()
            ]
            allowed_iids: set[int] | None = None
            if allowed_library_keys is not None:
                if not allowed_library_keys:
                    allowed_iids = set()
                else:
                    lks = sorted(allowed_library_keys)
                    ph = ",".join("?" * len(lks))
                    allowed_iids = {
                        int(x["item_id"])
                        for x in cconn.execute(
                            f"SELECT DISTINCT item_id FROM catalog_sources WHERE library_key IN ({ph})",
                            tuple(lks),
                        ).fetchall()
                    }
            out: list[dict[str, Any]] = []
            hidden = self.hidden_metadata_ids(user_id)
            for g in rows:
                gid = int(g["id"])
                if allowed_iids is not None or hidden:
                    m_ids = [
                        int(x["item_id"])
                        for x in cconn.execute("SELECT item_id FROM group_members WHERE group_id = ?", (gid,)).fetchall()
                        if (allowed_iids is None or int(x["item_id"]) in allowed_iids) and int(x["item_id"]) not in hidden
                    ]
                    g["item_count"] = len(m_ids)
                previews: list[str] = []
                if include_previews and int(g.get("item_count") or 0) > 0:
                    p_rows = cconn.execute(
                        "SELECT ci.id, ci.poster_path, ci.fanart_path FROM group_members gm "
                        "JOIN catalog_items ci ON ci.id = gm.item_id "
                        "WHERE gm.group_id = ? AND (ci.poster_path != '' OR ci.fanart_path != '') "
                        "ORDER BY ci.updated_at DESC LIMIT 6",
                        (gid,),
                    ).fetchall()
                    for pr in p_rows:
                        if int(pr["id"]) in hidden or (allowed_iids is not None and int(pr["id"]) not in allowed_iids):
                            continue
                        if sign_fn:
                            u = sign_fn(int(pr["id"])).get("thumb_sm") or sign_fn(int(pr["id"])).get("thumb_md") or ""
                        else:
                            u = self._pub_url(str(pr["poster_path"] or pr["fanart_path"] or ""))
                        if u:
                            previews.append(u)
                        if len(previews) >= 4:
                            break
                out.append(self._format_group_row(g, previews=previews))
        return out

    def create_group(
        self,
        *,
        name: str,
        group_key: str = "",
        icon: str = "📁",
        pinned: bool = True,
        sort_order: int = 0,
        visibility_mode: str = "normal",
        view_mode: str = "auto",
        default_sort: str = "recent",
        filter_spec: dict[str, Any] | None = None,
        include_keys: list[str] | None = None,
        exclude_keys: list[str] | None = None,
        user_id: int = 1,
    ) -> dict[str, Any]:
        params = saved_params(filter_spec or {})
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("分组名称不能为空")
        vis = visibility_mode if visibility_mode in VALID_VISIBILITY_MODES else "normal"
        vm = view_mode if view_mode in VALID_VIEW_MODES else "auto"
        now = utc_now_iso()

        with self.db.catalog_db() as cconn:
            cnt = int(cconn.execute("SELECT COUNT(*) FROM smart_groups").fetchone()[0])
            gkey = (group_key or "").strip() or _slugify_group_key(clean_name, cnt + 1)
            # Ensure unique key on auto-generated slug
            if not group_key and cconn.execute("SELECT 1 FROM smart_groups WHERE group_key = ?", (gkey,)).fetchone():
                gkey = f"{gkey}-{cnt + 1}"
            _check_group_reference(cconn, gkey, params)
            cconn.execute(
                "INSERT INTO smart_groups("
                "group_key, name, icon, pinned, sort_order, visibility_mode, view_mode, default_sort, "
                "filter_json, include_keys_json, exclude_keys_json, item_count, created_at, updated_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,0,?,?) "
                "ON CONFLICT(group_key) DO UPDATE SET "
                "name=excluded.name, icon=excluded.icon, pinned=excluded.pinned, sort_order=excluded.sort_order, "
                "visibility_mode=excluded.visibility_mode, view_mode=excluded.view_mode, "
                "default_sort=excluded.default_sort, filter_json=excluded.filter_json, "
                "include_keys_json=excluded.include_keys_json, exclude_keys_json=excluded.exclude_keys_json, "
                "updated_at=excluded.updated_at",
                (
                    gkey,
                    clean_name,
                    (icon or "📁")[:8],
                    1 if pinned else 0,
                    int(sort_order or 0),
                    vis,
                    vm,
                    default_sort or "recent",
                    json.dumps(filter_spec or {}, ensure_ascii=False),
                    json.dumps(sorted(set(include_keys or [])), ensure_ascii=False),
                    json.dumps(sorted(set(exclude_keys or [])), ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = cconn.execute("SELECT * FROM smart_groups WHERE group_key = ?", (gkey,)).fetchone()
            gid = int(row["id"])

            # Roll back the definition as well as membership if any condition is invalid.
            item_count = self.recompute_group(gid, user_id=user_id, connection=cconn)
            final_row = dict(cconn.execute("SELECT * FROM smart_groups WHERE id = ?", (gid,)).fetchone())
        final_row["item_count"] = item_count
        return self._format_group_row(final_row)

    def update_group(
        self,
        group_key: str,
        *,
        name: str | None = None,
        icon: str | None = None,
        pinned: bool | None = None,
        sort_order: int | None = None,
        visibility_mode: str | None = None,
        view_mode: str | None = None,
        default_sort: str | None = None,
        filter_spec: dict[str, Any] | None = None,
        include_keys: list[str] | None = None,
        exclude_keys: list[str] | None = None,
        user_id: int = 1,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT * FROM smart_groups WHERE group_key = ?", (group_key,)).fetchone()
            if not row:
                raise FileNotFoundError(f"分组不存在：{group_key}")
            gid = int(row["id"])
            updates: dict[str, Any] = {"updated_at": now}
            if name is not None and name.strip():
                updates["name"] = name.strip()
            if icon is not None:
                updates["icon"] = (icon or "📁")[:8]
            if pinned is not None:
                updates["pinned"] = 1 if pinned else 0
            if sort_order is not None:
                updates["sort_order"] = int(sort_order)
            if visibility_mode is not None:
                if visibility_mode not in VALID_VISIBILITY_MODES:
                    raise ValueError(f"无效的隐身模式：{visibility_mode}")
                updates["visibility_mode"] = visibility_mode
            if view_mode is not None:
                if view_mode not in VALID_VIEW_MODES:
                    raise ValueError(f"无效的展示比例：{view_mode}")
                updates["view_mode"] = view_mode
            if default_sort is not None and default_sort.strip():
                updates["default_sort"] = default_sort.strip()
            need_recompute = False
            if filter_spec is not None:
                _check_group_reference(cconn, group_key, saved_params(filter_spec))
                updates["filter_json"] = json.dumps(filter_spec, ensure_ascii=False)
                need_recompute = True
            if include_keys is not None:
                updates["include_keys_json"] = json.dumps(sorted(set(include_keys)), ensure_ascii=False)
                need_recompute = True
            if exclude_keys is not None:
                updates["exclude_keys_json"] = json.dumps(sorted(set(exclude_keys)), ensure_ascii=False)
                need_recompute = True

            set_sql = ", ".join(f"{k} = ?" for k in updates)
            cconn.execute(f"UPDATE smart_groups SET {set_sql} WHERE id = ?", (*updates.values(), gid))

            if need_recompute:
                self.recompute_group(gid, user_id=user_id, connection=cconn)
            final_row = dict(cconn.execute("SELECT * FROM smart_groups WHERE id = ?", (gid,)).fetchone())
        return self._format_group_row(final_row)

    def delete_group(self, group_key: str) -> dict[str, Any]:
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id, name FROM smart_groups WHERE group_key = ?", (group_key,)).fetchone()
            if not row:
                raise FileNotFoundError(f"分组不存在：{group_key}")
            cconn.execute("DELETE FROM group_members WHERE group_id = ?", (int(row["id"]),))
            cconn.execute("DELETE FROM smart_groups WHERE id = ?", (int(row["id"]),))
        return {"ok": True, "group_key": group_key, "name": str(row["name"])}

    def pin_or_exclude_item(
        self,
        group_key: str,
        canonical_key: str,
        *,
        mode: str,  # "pin" | "unpin" | "exclude" | "unexclude"
        user_id: int = 1,
    ) -> dict[str, Any]:
        ck = (canonical_key or "").strip()
        if not ck:
            raise ValueError("canonical_key 不能为空")
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT * FROM smart_groups WHERE group_key = ?", (group_key,)).fetchone()
            if not row:
                raise FileNotFoundError(f"分组不存在：{group_key}")
            gid = int(row["id"])
            inc = set(json.loads(row["include_keys_json"] or "[]"))
            exc = set(json.loads(row["exclude_keys_json"] or "[]"))
            if mode == "pin":
                inc.add(ck)
                exc.discard(ck)
            elif mode == "unpin":
                inc.discard(ck)
            elif mode == "exclude":
                exc.add(ck)
                inc.discard(ck)
            elif mode == "unexclude":
                exc.discard(ck)
            else:
                raise ValueError(f"无效模式：{mode}")
            cconn.execute(
                "UPDATE smart_groups SET include_keys_json = ?, exclude_keys_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(sorted(inc), ensure_ascii=False), json.dumps(sorted(exc), ensure_ascii=False), utc_now_iso(), gid),
            )
        cnt = self.recompute_group(gid, user_id=user_id)
        return {"ok": True, "group_key": group_key, "canonical_key": ck, "mode": mode, "item_count": cnt}

    def preview_filter(
        self,
        filter_spec: dict[str, Any],
        *,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        """Real-time preview for dyslexia-friendly '💾 存为分组' dialog (live count + 4 sample posters)."""
        uctx = self._load_user_ctx(user_id=user_id)
        with self.db.catalog_db() as cconn:
            exact = self._library_rules(cconn, user_id, allowed=allowed_library_keys)(filter_spec)
            if exact is not None:
                rows = [dict(r) for r in cconn.execute(
                    "SELECT id,canonical_key,number,title,content_type,poster_path,fanart_path,updated_at "
                    "FROM catalog_items WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(list(exact)),),
                )]
                src_info = {}
            else:
                rows, src_info = self._load_item_pool(cconn)
        hidden = self.get_hidden_item_ids(user_id=user_id)
        matched_rows: list[dict[str, Any]] = []
        for r in rows:
            iid = int(r["id"])
            sinfo = src_info.get(iid) or {}
            if iid in hidden:
                continue
            if exact is None and allowed_library_keys is not None and not ((sinfo.get("libs") or set()) & allowed_library_keys):
                continue
            if exact is not None or evaluate_filter_on_item(r, sinfo, filter_spec, user_ctx=uctx):
                matched_rows.append(r)

        matched_rows.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
        posters: list[str] = []
        samples: list[dict[str, Any]] = []
        for r in matched_rows[:8]:
            iid = int(r["id"])
            if sign_fn:
                p = sign_fn(iid).get("thumb_sm") or sign_fn(iid).get("thumb_md") or ""
            else:
                p = self._pub_url(str(r.get("poster_path") or r.get("fanart_path") or ""))
            if p and len(posters) < 4:
                posters.append(p)
            if len(samples) < 4:
                samples.append({
                    "id": iid,
                    "canonical_key": str(r["canonical_key"]),
                    "number": str(r.get("number") or r["canonical_key"]),
                    "title": str(r.get("title") or ""),
                    "content_type": str(r.get("content_type") or "jav"),
                    "poster": p,
                })
        return {
            "ok": True,
            "total": len(matched_rows),
            "sample_posters": posters,
            "sample_items": samples,
        }

    def recommend_starter_groups(
        self,
        *,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Propose 1-click starter Smart Groups based on actual library contents (STRICTLY ZERO empty groups!)."""
        uctx = self._load_user_ctx(user_id=user_id)
        with self.db.catalog_db() as cconn:
            existing_keys = {
                str(r["group_key"]) for r in cconn.execute("SELECT group_key FROM smart_groups").fetchall()
            }
            existing_names = {
                str(r["name"]) for r in cconn.execute("SELECT name FROM smart_groups").fetchall()
            }
            libs = [
                dict(r)
                for r in cconn.execute(
                    "SELECT library_key, name, provider FROM libraries WHERE provider IN ('local', 'strm', 'emby', 'jellyfin')"
                ).fetchall()
            ]
            rows, src_info = self._load_item_pool(cconn)

        candidates: list[dict[str, Any]] = []

        # 1. Per content_type groups (only types that actually have >= 1 item!)
        ct_order = ["jav", "fc2", "anime", "cn", "cn_selfie", "western", "comic_3d", "clip"]
        for ct in ct_order:
            meta = CONTENT_TYPE_META[ct]
            candidates.append({
                "group_key": f"auto-type-{ct}",
                "name": meta["label"],
                "icon": meta["icon"],
                "view_mode": meta.get("default_view") or "auto",
                "visibility_mode": "hide_home" if ct == "clip" else "normal",
                "filter": {"content_types": [ct]},
                "reason": meta.get("hint") or "按内容类型自动归类",
            })

        # 2. High-value feature groups
        candidates.extend([
            {
                "group_key": "auto-sub-cn",
                "name": "中字精选",
                "icon": "💬",
                "view_mode": "poster_2x3",
                "visibility_mode": "normal",
                "filter": {"marks": ["中字"]},
                "reason": "自动汇聚带中文字幕的影片",
            },
            {
                "group_key": "auto-cracked",
                "name": "无码 / 破解",
                "icon": "🔓",
                "view_mode": "poster_2x3",
                "visibility_mode": "normal",
                "filter": {"mosaics": ["CRACKED", "UNCENSORED", "LEAKED"]},
                "reason": "自动汇聚破解、无码流出与无码影片",
            },
            {
                "group_key": "auto-4k",
                "name": "4K 超清",
                "icon": "✨",
                "view_mode": "poster_2x3",
                "visibility_mode": "normal",
                "filter": {"marks": ["4K"]},
                "reason": "自动汇聚 4K 高画质版本",
            },
            {
                "group_key": "auto-fav",
                "name": "我的收藏",
                "icon": "❤️",
                "view_mode": "auto",
                "visibility_mode": "normal",
                "filter": {"state": "fav"},
                "reason": "你标记过收藏的全部影片",
            },
        ])

        # 3. Per-library folder groups (for users who already organized folders on NAS)
        for lib in libs[:10]:
            lk = str(lib["library_key"])
            nm = str(lib["name"] or lk).strip()
            candidates.append({
                "group_key": f"auto-lib-{_SLUG_RE.sub('-', lk.lower()).strip('-') or lk}",
                "name": nm,
                "icon": "📂",
                "view_mode": "auto",
                "visibility_mode": "normal",
                "filter": {"folder_scopes": [{"library_key": lk, "rel_prefix": ""}]},
                "reason": "沿用你现有的文件夹目录习惯",
            })

        recs: list[dict[str, Any]] = []
        seen_names: set[str] = set(existing_names)
        for cand in candidates:
            if cand["group_key"] in existing_keys or cand["name"] in seen_names:
                continue
            matched = [
                r for r in rows if evaluate_filter_on_item(r, src_info.get(int(r["id"])) or {}, cand["filter"], user_ctx=uctx)
            ]
            # STRICT ZERO EMPTY GROUPS!
            if not matched:
                continue
            previews: list[str] = []
            for r in matched[:6]:
                iid = int(r["id"])
                u = (
                    (sign_fn(iid).get("thumb_sm") or sign_fn(iid).get("thumb_md") or "")
                    if sign_fn
                    else self._pub_url(str(r.get("poster_path") or r.get("fanart_path") or ""))
                )
                if u:
                    previews.append(u)
                if len(previews) >= 4:
                    break
            recs.append({
                **cand,
                "item_count": len(matched),
                "preview_posters": previews,
            })
            seen_names.add(cand["name"])

        return recs

    def apply_recommendations(self, group_keys: list[str], *, user_id: int = 1) -> dict[str, Any]:
        recs = {r["group_key"]: r for r in self.recommend_starter_groups(user_id=user_id)}
        created: list[dict[str, Any]] = []
        for idx, gk in enumerate(group_keys):
            rec = recs.get(gk)
            if not rec:
                continue
            g = self.create_group(
                name=rec["name"],
                group_key=rec["group_key"],
                icon=rec["icon"],
                pinned=True,
                sort_order=idx,
                visibility_mode=rec["visibility_mode"],
                view_mode=rec["view_mode"],
                filter_spec=rec["filter"],
                user_id=user_id,
            )
            created.append(g)
        return {"ok": True, "created_count": len(created), "created": created}

    # ------------------------------------------------------------------
    # Backfill Auto-Reclassification, Post-Ingest Correction & Promotion
    # ------------------------------------------------------------------

    def reclassify_auto(self, *, user_id: int = 1) -> dict[str, Any]:
        """Fast backfill for existing / migrated catalogs:
        populates `catalog_sources.rel_path` & `catalog_items.content_type` (respecting locked_fields!),
        sets `episode_group_key`/`episode_no`/`has_metadata`, and recomputes all Smart Groups.
        """
        now = utc_now_iso()
        by_type: Counter[str] = Counter()
        updated_items = 0
        updated_rel_paths = 0

        with self.db.catalog_db() as cconn:
            lib_meta: dict[str, dict[str, str]] = {}
            for lr in cconn.execute("SELECT library_key, name, root_path, config_json FROM libraries").fetchall():
                try:
                    cfg = json.loads(lr["config_json"] or "{}")
                except Exception:
                    cfg = {}
                dct = normalize_content_type(cfg.get("default_content_type", ""))
                if not dct:
                    dct = infer_dir_default_content_type(str(lr["root_path"] or ""), str(lr["name"] or ""))
                lib_meta[str(lr["library_key"])] = {
                    "name": str(lr["name"] or ""),
                    "root_path": str(lr["root_path"] or ""),
                    "default_ct": dct,
                }

            # 1. Backfill missing rel_path on catalog_sources
            src_by_item: dict[int, list[dict[str, Any]]] = {}
            rel_updates: list[tuple[str, int]] = []
            for s in cconn.execute("SELECT id, item_id, library_key, file_path, rel_path, duration_sec FROM catalog_sources").fetchall():
                sd = dict(s)
                lk = str(sd["library_key"] or "")
                fp = str(sd["file_path"] or "")
                rp = str(sd["rel_path"] or "")
                if not rp and fp and lk in lib_meta and lib_meta[lk]["root_path"]:
                    rp = compute_rel_path(fp, lib_meta[lk]["root_path"])
                    if rp:
                        sd["rel_path"] = rp
                        rel_updates.append((rp, int(sd["id"])))
                src_by_item.setdefault(int(sd["item_id"]), []).append(sd)

            if rel_updates:
                cconn.executemany("UPDATE catalog_sources SET rel_path = ? WHERE id = ?", rel_updates)
                updated_rel_paths = len(rel_updates)

            # 2. Classify every item (respecting manual locks)
            item_updates: list[tuple[str, str, str, int, str, str, str, int]] = []
            for r in cconn.execute(
                "SELECT id, canonical_key, number, title, plot, actors_json, tags_json, studio, "
                "release_date, runtime_sec, content_type, is_non_standard, locked_fields_json, "
                "media_orientation, episode_group_key, episode_no FROM catalog_items"
            ).fetchall():
                iid = int(r["id"])
                locked = set(json.loads(r["locked_fields_json"] or "[]"))
                has_meta = 1 if (
                    str(r["plot"] or "").strip()
                    or str(r["studio"] or "").strip()
                    or str(r["release_date"] or "").strip()
                    or bool(json.loads(r["actors_json"] or "[]"))
                ) else 0
                if "content_type" in locked and normalize_content_type(r["content_type"] or ""):
                    by_type[normalize_content_type(r["content_type"] or "")] += 1
                    continue

                srcs = src_by_item.get(iid) or []
                first_fp = str(srcs[0]["file_path"]) if srcs else ""
                first_lk = str(srcs[0]["library_key"]) if srcs else ""
                dir_ct = lib_meta.get(first_lk, {}).get("default_ct", "")
                probe_path_str = first_fp or f"{r['number'] or r['canonical_key']}.mp4"
                ident = parse_media_identity(probe_path_str, explicit_number=str(r["number"] or ""))
                rt = int(r["runtime_sec"] or 0) or (int(srcs[0]["duration_sec"] or 0) if srcs else 0)
                cls = classify_media_item(
                    file_path=probe_path_str,
                    filename=Path(probe_path_str).name,
                    number=str(r["number"] or ident.number),
                    is_non_standard=bool(r["is_non_standard"] or ident.is_non_standard),
                    dir_default_type=dir_ct,
                    duration_sec=rt,
                    orientation=str(r["media_orientation"] or ""),
                    studio=str(r["studio"] or ""),
                    tags=json.loads(r["tags_json"] or "[]"),
                    has_nfo=bool(has_meta),
                )
                ep_key = str(r["episode_group_key"] or "") or cls.episode_group_key
                ep_no = str(r["episode_no"] or "") or cls.episode_no
                if not ep_key and cls.content_type in ("anime", "comic_3d", "cn", "western") and first_fp:
                    _st, ep_no, ep_key = parse_episode_info(Path(first_fp).name, str(Path(first_fp).parent))

                by_type[cls.content_type] += 1
                item_updates.append((
                    cls.content_type,
                    cls.confidence,
                    cls.reason,
                    has_meta,
                    ep_key,
                    ep_no,
                    now,
                    iid,
                ))

            if item_updates:
                cconn.executemany(
                    "UPDATE catalog_items SET content_type = ?, classification_confidence = ?, "
                    "classification_reason = ?, has_metadata = ?, episode_group_key = ?, episode_no = ?, "
                    "updated_at = ? WHERE id = ?",
                    item_updates,
                )
                updated_items = len(item_updates)

        recomp = self.recompute_all(user_id=user_id)
        return {
            "ok": True,
            "updated_items": updated_items,
            "updated_rel_paths": updated_rel_paths,
            "by_content_type": dict(by_type),
            "groups_recomputed": int(recomp.get("groups_recomputed") or 0),
        }

    def batch_reclassify(
        self,
        canonical_keys: list[str],
        content_type: str,
        *,
        lock: bool = True,
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Post-ingest manual reclassification (locks `content_type` so future scans NEVER overwrite!)."""
        norm_ct = normalize_content_type(content_type)
        if not norm_ct:
            raise ValueError(f"不支持的内容类型：{content_type}")
        clean_cks = [str(k).strip() for k in canonical_keys if str(k or "").strip()]
        if not clean_cks:
            return {"ok": True, "updated": 0, "content_type": norm_ct}

        now = utc_now_iso()
        updated_ids: list[int] = []
        with self.db.catalog_db() as cconn:
            for ck in clean_cks:
                row = cconn.execute(
                    "SELECT id, locked_fields_json FROM catalog_items WHERE canonical_key = ?", (ck,)
                ).fetchone()
                if not row:
                    continue
                iid = int(row["id"])
                locked = set(json.loads(row["locked_fields_json"] or "[]"))
                if lock:
                    locked.add("content_type")
                cconn.execute(
                    "UPDATE catalog_items SET content_type = ?, locked_fields_json = ?, "
                    "classification_confidence = 'high', classification_reason = 'user_manual_lock', "
                    "updated_at = ? WHERE id = ?",
                    (norm_ct, json.dumps(sorted(locked)), now, iid),
                )
                updated_ids.append(iid)

        for iid in updated_ids:
            self.recompute_item(iid, user_id=user_id)
        return {"ok": True, "updated": len(updated_ids), "content_type": norm_ct, "locked": bool(lock)}

    def promote_item_to_number(
        self,
        source_ck: str,
        target_number: str,
        *,
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Promote a misclassified clip/non-standard item into a real normalized JAV number.

        If `target_number` ALREADY exists in catalog_items, merges all sources & user memory cleanly
        into the existing Work and deletes the orphan source card (ZERO duplicate cards!).
        """
        src_ck = (source_ck or "").strip()
        target_ck = normalize_number(target_number)
        if not target_ck:
            raise ValueError(f"无法识别有效番号：{target_number}")
        if src_ck == target_ck:
            return {"ok": True, "merged": False, "canonical_key": target_ck}

        now = utc_now_iso()
        merged = False
        target_item_id = 0

        with self.db.catalog_db() as cconn:
            src_row = cconn.execute("SELECT * FROM catalog_items WHERE canonical_key = ?", (src_ck,)).fetchone()
            if not src_row:
                raise FileNotFoundError(f"源影片不存在：{src_ck}")
            src_iid = int(src_row["id"])
            dst_row = cconn.execute("SELECT * FROM catalog_items WHERE canonical_key = ?", (target_ck,)).fetchone()

            migrate_user_canonical_key(self.db, src_ck, target_ck)

            if dst_row:
                # Merge into existing Work -> zero duplicate cards!
                merged = True
                target_item_id = int(dst_row["id"])
                cconn.execute(
                    "UPDATE catalog_sources SET item_id = ?, updated_at = ? WHERE item_id = ?",
                    (target_item_id, now, src_iid),
                )
                cconn.execute("DELETE FROM group_members WHERE item_id = ?", (src_iid,))
                cconn.execute("DELETE FROM item_actors WHERE item_id = ?", (src_iid,))
                cconn.execute("DELETE FROM item_completeness WHERE item_id = ?", (src_iid,))
                cconn.execute("DELETE FROM catalog_fts WHERE rowid = ?", (src_iid,))
                cconn.execute("DELETE FROM catalog_items WHERE id = ?", (src_iid,))
            else:
                # Promote in-place
                target_item_id = src_iid
                locked = set(json.loads(src_row["locked_fields_json"] or "[]"))
                locked.add("content_type")
                new_ct = "fc2" if target_ck.startswith("FC2-") else "jav"
                cconn.execute(
                    "UPDATE catalog_items SET canonical_key = ?, number = ?, content_type = ?, "
                    "is_non_standard = 0, locked_fields_json = ?, classification_confidence = 'high', "
                    "classification_reason = 'user_promoted', updated_at = ? WHERE id = ?",
                    (target_ck, target_ck, new_ct, json.dumps(sorted(locked)), now, src_iid),
                )
                cconn.execute("DELETE FROM catalog_fts WHERE rowid = ?", (src_iid,))
                cconn.execute(
                    "INSERT INTO catalog_fts(rowid, canonical_key, number, title, plot, actors_text, tags_text, studio, series) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        src_iid,
                        target_ck,
                        target_ck,
                        src_row["title"],
                        src_row["plot"],
                        " ".join(json.loads(src_row["actors_json"] or "[]")),
                        " ".join(json.loads(src_row["tags_json"] or "[]")),
                        src_row["studio"],
                        src_row["series"],
                    ),
                )

            # Update any manual include_keys / exclude_keys references in smart_groups
            for g in cconn.execute("SELECT id, include_keys_json, exclude_keys_json FROM smart_groups").fetchall():
                inc = json.loads(g["include_keys_json"] or "[]")
                exc = json.loads(g["exclude_keys_json"] or "[]")
                dirty = False
                if src_ck in inc:
                    inc = sorted({target_ck if x == src_ck else x for x in inc})
                    dirty = True
                if src_ck in exc:
                    exc = sorted({target_ck if x == src_ck else x for x in exc})
                    dirty = True
                if dirty:
                    cconn.execute(
                        "UPDATE smart_groups SET include_keys_json = ?, exclude_keys_json = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(inc, ensure_ascii=False), json.dumps(exc, ensure_ascii=False), now, int(g["id"])),
                    )

        self.recompute_item(target_item_id, user_id=user_id)
        return {
            "ok": True,
            "merged": merged,
            "source_canonical_key": src_ck,
            "canonical_key": target_ck,
            "item_id": target_item_id,
        }

    def list_episodes(
        self,
        canonical_key: str,
        *,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT id, episode_group_key, series_title, series FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
            if not row:
                return {"ok": True, "episode_group_key": "", "series_title": "", "episodes": [], "compilations": []}
            egk = str(row["episode_group_key"] or "").strip()
            if not egk:
                return {"ok": True, "episode_group_key": "", "series_title": "", "episodes": [], "compilations": []}
            s_title = str(row["series_title"] or row["series"] or "").strip()
            eps = [
                dict(r)
                for r in cconn.execute(
                    "SELECT id, canonical_key, number, title, episode_no, episode_sort_num, series_title, runtime_sec, poster_path "
                    "FROM catalog_items WHERE episode_group_key = ? "
                    "ORDER BY CASE WHEN episode_sort_num < 0 THEN 1 ELSE 0 END ASC, episode_sort_num ASC, episode_no ASC, id ASC",
                    (egk,),
                ).fetchall()
            ]

        ep_cks = [str(e["canonical_key"]) for e in eps]
        hist_by_ck: dict[str, dict[str, Any]] = {}
        if ep_cks:
            ph = ",".join("?" * len(ep_cks))
            with self.db.user_db() as uconn:
                for hr in uconn.execute(
                    f"SELECT canonical_key, position, duration, finished FROM history WHERE user_id = ? AND canonical_key IN ({ph})",
                    (user_id, *ep_cks),
                ).fetchall():
                    hist_by_ck[str(hr["canonical_key"])] = dict(hr)

        out = []
        compilations = []
        cur_idx = -1
        for e in eps:
            iid = int(e["id"])
            ck = str(e["canonical_key"])
            snum = float(e.get("episode_sort_num") or 0.0)
            is_comp = snum < 0.0
            poster = (
                (sign_fn(iid).get("thumb_sm") or "")
                if sign_fn
                else self._pub_url(str(e.get("poster_path") or ""))
            )
            h = hist_by_ck.get(ck)
            entry = {
                "id": iid,
                "canonical_key": ck,
                "number": str(e["number"]),
                "title": str(e["title"]),
                "episode_no": str(e["episode_no"] or ""),
                "episode_sort_num": snum,
                "is_compilation": is_comp,
                "runtime_sec": int(e["runtime_sec"] or 0),
                "poster": poster,
                "is_current": ck == canonical_key,
                "finished": bool(h and h.get("finished")),
                "position": float(h.get("position") or 0.0) if h else 0.0,
            }
            if is_comp:
                compilations.append(entry)
            else:
                if entry["is_current"]:
                    cur_idx = len(out)
                out.append(entry)
            if not s_title and e.get("series_title"):
                s_title = str(e["series_title"])

        next_ep_ck = ""
        if cur_idx >= 0 and cur_idx + 1 < len(out):
            next_ep_ck = out[cur_idx + 1]["canonical_key"]
        else:
            unwatched = next((x for x in out if not x["finished"]), None)
            if unwatched:
                next_ep_ck = unwatched["canonical_key"]

        return {
            "ok": True,
            "episode_group_key": egk,
            "series_title": s_title,
            "episodes": out,
            "compilations": compilations,
            "watched_count": sum(1 for x in out if x["finished"]),
            "total_episodes": len(out),
            "next_episode_ck": next_ep_ck,
        }
