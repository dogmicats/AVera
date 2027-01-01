"""Unified Cross-DB Query Builder, Filter Engine & Card Enricher (M3.5a).

Inherits legacy `amane-user/core/filters.py` semantics (`browse_where`, `browse_sort`,
`marks_extra`, `override_ids_for`, `libs` multi-select AND, search relevance prefix,
Top-20 high-frequency facet suggestions) cleanly on AVera's `canonical_key` dual-DB schema.
Drives `/api/v1/catalog/items`, `/api/user/browse`, and `/api/user/cast/find`.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import threading
import time
from collections import Counter, OrderedDict
from contextlib import nullcontext
from functools import lru_cache
from typing import Any, Callable

from server.ai.gallery.terms import TERMS, ACTIVE_ONLY
from server.ai.gallery.curation import LAYOUT
from server.cache import TTLCache
from server.db.connection import DatabaseManager
from server.db.packed_rows import packed_rows
from server.db.release_year import matches_release_year, year_bounds
from server.db.text_norm import load_builtin_aliases, norm_query
from server.domains import keyword
from server.media.classifier import catalog_content_type, content_type_filter
from server.media.fingerprint import compute_rel_path
from server.media.cloud_guard import get_cloud_mount_scope
from server.domains.catalog_origin import attach_origins
from server.media.creator_titles import locked_title, presentation_title
from server.ingest.inventory import source_condition
from server.domains.library_traits import STOCK, DETAIL_FLAGS, stock_matches, file_kind, detail_flags
from server.domains.library_art import cached_stills, cover_hint
from server.domains import file_facts
from server.providers.base import accumulate_source_tags, compute_marks, display_duration, matches_ltx_edition

_SQLITE_IN_BATCH = 500
_PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9]{1,11}$")

def _number_family(number: str) -> str:
    value = number.strip().upper()
    match = re.match(r"^([A-Z][A-Z0-9]{1,11})[\s_-]", value) or re.match(r"^([A-Z]{2,8})\d", value)
    return match.group(1) if match else ""



def _director_matches(raw, name):
    credit = str(raw or "").strip()
    return credit == name or any(part.strip() == name for part in re.split(r"[/,、]", credit))


def visible_categories(conn, allowed_library_keys: set[str] | None, hidden_ids: set[int] | None = None):
    """Yield each visible item once, even when several authorized sources point to it."""
    if allowed_library_keys == set():
        return
    sql = "SELECT id, canonical_key, content_type FROM catalog_items"
    params = tuple(allowed_library_keys or ())
    if params:
        marks = ",".join("?" * len(params))
        sql += f" WHERE id IN (SELECT item_id FROM catalog_sources WHERE library_key IN ({marks}))"
    for iid, ck, raw in conn.execute(sql, params):
        if not hidden_ids or iid not in hidden_ids:
            yield ck, catalog_content_type(raw)


CORE_SORTS: dict[str, tuple[str, str]] = {
    **{s: (key, "desc") for s, key in file_facts.SORTS.items()},
    "recent": ("m.created_at", "desc"),
    "release": ("m.release_date", "desc"),
    "number": ("m.number", "asc"),
    "score": ("_best_score", "desc"),
    "title": ("m.title COLLATE NOCASE", "asc"),
    "runtime": ("m.runtime_sec", "desc"),
    "length": ("display_length", "desc"),
    "cast_age": ("_cast_age", "asc"),
    "random": ("RANDOM()", "desc"),
    "versions": ("_versions", "desc"),
    "myrating": ("_myrating", "desc"),
    "rated_at": ("_rated_at", "desc"),
    "updated_at": ("m.updated_at", "desc"),
    "created_at": ("m.created_at", "desc"),
    "file_count": ("_versions", "desc"),
}


class BadFilterError(ValueError):
    """Raised when a query filter parameter is malformed (mapped to HTTP 400)."""


def _parse_int_csv(raw: str, *, max_items: int = 20, lo: int | None = None, hi: int | None = None) -> list[int]:
    if not raw or not raw.strip():
        return []
    out: list[int] = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        try:
            v = int(p)
        except ValueError as exc:
            raise BadFilterError(f"无效的数字参数：{p!r}") from exc
        if lo is not None and v < lo:
            v = lo
        if hi is not None and v > hi:
            v = hi
        if v not in out:
            out.append(v)
        if len(out) >= max_items:
            break
    return out


def _parse_str_csv(raw: str, *, max_items: int = 20) -> list[str]:
    if not raw or not raw.strip():
        return []
    out: list[str] = []
    for part in raw.split(","):
        p = part.strip()
        if p and p not in out:
            out.append(p)
        if len(out) >= max_items:
            break
    return out


def _best_score_of(scores_json: str) -> float:
    try:
        scores = json.loads(scores_json or "{}")
    except Exception:
        return 0.0
    if not isinstance(scores, dict):
        return 0.0
    for key in ("javdb", "r18dev", "javbus", "emby", "nfo", "avg", "score"):
        try:
            val = float(scores.get(key) or 0)
        except (TypeError, ValueError):
            val = 0.0
        if val > 0:
            return round(val, 2)
    return 0.0


def _age_at_release(release: str, birthday: str) -> int:
    if len(release) < 10 or len(birthday) < 10:
        return 0
    try:
        ry, rm, rd = int(release[:4]), int(release[5:7]), int(release[8:10])
        by, bm, bd = int(birthday[:4]), int(birthday[5:7]), int(birthday[8:10])
    except ValueError:
        return 0
    age = ry - by - (1 if (rm, rd) < (bm, bd) else 0)
    return age if 18 <= age <= 90 else 0


def _cast_stats(actors, release, actor_by_name):
    male = 0
    ages = {"female": [], "male": []}
    for name in actors:
        meta = actor_by_name.get(str(name))
        if meta:
            gender = (meta["gender"] or "female").lower()
            male += gender == "male"
            age = _age_at_release(release, meta["birthday"] or "")
            if age and gender in ages:
                ages[gender].append(age)
    return male, {gender: tuple(values) for gender, values in ages.items()}


def _effective_tags(row, fields):
    tags = fields.get("tags")
    return tags if isinstance(tags, list) and tags else row["_tags"]


def _cast_and_tags(row, fields, actor_by_name):
    actors, tags = fields.get("actors"), _effective_tags(row, fields)
    if isinstance(actors, list) and actors:
        # Never cache an account's edits on the shared catalog row.
        release = str(fields.get("release") or row["release_date"] or "")
        male, ages = _cast_stats(actors, release, actor_by_name)
        return actors, tags, male, ages
    return row["_actors"], tags, row["_male"], row["_ages"]


def _norm_folder_prefix(raw: str) -> str:
    s = (raw or "").strip().replace("\\", "/")
    while "//" in s:
        s = s.replace("//", "/")
    return s.rstrip("/").lower()


def _matches_virtual_library(row: dict[str, Any], sinfo: dict[str, Any], cfg: dict[str, Any]) -> bool:
    """Evaluate an Emby-style custom Media Library (strict folder/resource binding + optional rules)."""
    folder_prefixes = [_norm_folder_prefix(p) for p in (cfg.get("folder_prefixes") or []) if str(p or "").strip()]
    folder_prefixes = [p for p in folder_prefixes if p]
    source_lib_keys = {str(k).strip() for k in (cfg.get("source_library_keys") or []) if str(k or "").strip()}
    rules = cfg.get("rules") if isinstance(cfg.get("rules"), dict) else {}

    r_prefixes = [str(x).strip().upper() for x in (rules.get("prefixes") or []) if str(x or "").strip()]
    r_vtags = [str(x).strip().upper() for x in (rules.get("version_tags") or []) if str(x or "").strip()]
    r_studios = [str(x).strip().lower() for x in (rules.get("studios") or []) if str(x or "").strip()]
    r_tags = [str(x).strip().lower() for x in (rules.get("tags") or []) if str(x or "").strip()]
    r_path_kw = [str(x).strip().lower() for x in (rules.get("path_keywords") or []) if str(x or "").strip()]
    has_rules = bool(r_prefixes or r_vtags or r_studios or r_tags or r_path_kw)

    # Empty custom library (neither folders/resources nor rules) matches nothing by design
    if not folder_prefixes and not source_lib_keys and not has_rules:
        return False

    paths: set[str] = sinfo.get("paths") or set()
    base_libs: set[str] = sinfo.get("base_libs") or sinfo.get("libs") or set()

    # Strict Emby-style folder / resource scope: when user specifies folders or resource libraries,
    # ONLY items with a physical/remote source inside those exact folders/resources may enter!
    if folder_prefixes or source_lib_keys:
        in_scope = False
        if source_lib_keys and (base_libs & source_lib_keys):
            in_scope = True
        if not in_scope and folder_prefixes and paths:
            for fp in paths:
                for pref in folder_prefixes:
                    if fp == pref or fp.startswith(pref + "/"):
                        in_scope = True
                        break
                if in_scope:
                    break
        if not in_scope:
            return False

    if not has_rules:
        return True

    if r_prefixes:
        num_u = str(row.get("number") or row.get("canonical_key") or "").upper()
        if not any(num_u.startswith(p) for p in r_prefixes):
            return False

    if r_vtags:
        have_v = {str(t).upper() for t in (sinfo.get("vtags") or set())} | {
            str(m).upper() for m in (sinfo.get("mosaics") or set())
        }
        if sinfo.get("has_sub"):
            have_v.add("中字")
            have_v.add("SUB")
        if not any(vt in have_v for vt in r_vtags):
            return False

    if r_studios:
        st_l = str(row.get("studio") or "").lower()
        if not st_l or not any(rs in st_l for rs in r_studios):
            return False

    if r_tags:
        try:
            tags = row["_tags"] if "_tags" in row else json.loads(row.get("tags_json") or "[]")
            itags = {str(t).strip().lower() for t in tags}
        except Exception:
            itags = set()
        if not any(rt in itags for rt in r_tags):
            return False

    if r_path_kw:
        if not any(any(kw in fp for kw in r_path_kw) for fp in paths):
            return False

    return True


_ORDER_TABLES = ("catalog_items", "catalog_sources", "libraries", "item_actors", "actors",
                 "source_observations", "catalog_metadata_changes", "local_copy_proofs",
                 "smart_groups", "group_members", "meta_override", "search_alias", "name_pinyin",
                 "name_variant", "personal_hidden_metadata", "personal_works", "personal_cast", "users",
                 "removed_review_sources")


def _fold_rows(conn, sql, args, columns, *, collections):
    """Keep sorted IDs scalar unless the existing fold needs episode or creator fields."""
    from server.db.packed_rows import _MAX_BATCH_BYTES
    # SQLite's JSON printer can round a REAL across an episode tie. Fall
    # back to the scalar reader on lossy values, blobs or oversized batches.
    fields = ",".join(
        f"CASE WHEN typeof({v})='real' AND json_extract(json_array({v}),'$[0]') IS NOT {v} "
        f"THEN zeroblob(0) ELSE {v} END" for v in columns
    )
    creator = ("WHEN content_type='cn_selfie' THEN json_array(id,canonical_key,content_type,NULL) "
               if collections else "")
    query = (f"SELECT json_group_array(CASE WHEN episode_group_key!='' THEN json_array({fields}) "
             f"{creator}ELSE id END) FROM ({sql})")
    limit = conn.getlimit(sqlite3.SQLITE_LIMIT_LENGTH)
    try:
        if limit > _MAX_BATCH_BYTES:
            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _MAX_BATCH_BYTES)
        rows = json.loads(conn.execute(query, args).fetchone()[0])
        if all(type(r) is int or (isinstance(r, list) and len(r) in (4, len(columns))
                                  and all(type(v) in (int, str, float, type(None)) for v in r)) for r in rows):
            return rows
    except (json.JSONDecodeError, sqlite3.DataError):
        pass
    except sqlite3.OperationalError as exc:
        if not any(reason in str(exc).lower() for reason in (
            "json cannot hold blob", "no such function: json_", "malformed json",
            "too many arguments on function json_array",
        )):
            raise
    finally:
        if limit > _MAX_BATCH_BYTES:
            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, limit)
    return conn.execute(sql, args)


class _QueryEntries(OrderedDict):
    """TTLCache publishes under its lock. Only committed DB counters may replace a query."""

    def __init__(self, common_tables):
        super().__init__()
        self.common_tables = common_tables

    def __setitem__(self, key, entry):
        previous = self.get(key)
        version = entry[1]
        # Counters are read atomically and only increase within one DatabaseManager.
        # A slow old reader still receives its own result, never replaces the new one.
        if previous and (len(previous[1]) != len(version)
                         or any(a > b for a, b in zip(previous[1], version))):
            return
        now = time.monotonic()
        common = version[:self.common_tables]
        for other, (expires, stamp, _) in list(self.items()):
            # Different filters can hold the same whole catalog alive. Compare
            # only the fixed dependency prefix, never filter-specific suffixes.
            if expires <= now or stamp[:self.common_tables] < common:
                del self[other]
        super().__setitem__(key, entry)


class _QueryCache(TTLCache):
    def __init__(self, ttl, maxsize, *, common_tables=0):
        super().__init__(ttl, maxsize)
        self._entries = _QueryEntries(common_tables)

    def discard_version(self, key, version):
        with self._lock:
            entry = self._entries.get(key)
            if entry and entry[1] == version:
                del self._entries[key]


class UnifiedQueryBuilder:
    """Shared filter/sort/overlay engine for AVera `/api/v1/*` and `/api/user/*`."""

    def __init__(self, db: DatabaseManager, smart_groups: Any = None) -> None:
        self.db = db
        self.smart_groups = smart_groups
        self.image_url_fn: Callable[[str], str] | None = None
        self._snapshots = _QueryCache(300, 16)
        self._results = _QueryCache(20, 128, common_tables=len(_ORDER_TABLES))
        self._ordered = _QueryCache(45, 64, common_tables=len(_ORDER_TABLES))
        self._library_counts = TTLCache(60, 2)
        self._tag_postings = TTLCache(600, 3)
        self._actor_snapshots = _QueryCache(45, 4)
        self._card_cast = _QueryCache(300, 4)
        self._folded_ids = _QueryCache(45, 8, common_tables=len(_ORDER_TABLES))
        self._visual_index_cache = None
        self._visual_index_lock = threading.Lock()

    def _pub_url(self, raw: str, *, cache_v: str = "") -> str:
        s = (raw or "").strip()
        if not s:
            return ""
        if cache_v and s.startswith("/") and "sig=" not in s:
            sep = "&" if "?" in s else "?"
            s = f"{s}{sep}cv={cache_v}"
        return str(self.image_url_fn(s)) if callable(self.image_url_fn) else s

    def invalidate_snapshot(self) -> None:
        self._snapshots.clear()
        self._tag_postings.clear()
        self._actor_snapshots.clear()
        self._card_cast.clear()
        self._folded_ids.clear()
        self._results.clear()
        self._ordered.clear()
        self._library_counts.clear()

    invalidate_catalog = invalidate_snapshot

    def _visual_term_index(self, wanted=None, *, visible=None, owner=None, counts_only=False):
        """Share overlapping reads only. A changed file need not change any DB table."""
        from concurrent.futures import Future
        from server.ai.gallery.library import StillChecks
        if visible is not None and not visible:
            return {}, frozenset()
        ticket = (self.db.version("still_attrs"), owner, visible, frozenset(wanted or ()), counts_only)
        with self._visual_index_lock:
            flights = self.__dict__.setdefault("_visual_flights", {})
            pending = flights.get(ticket)
            if pending is None:
                flights[ticket] = future = Future()
        if pending is not None:
            return pending.result()
        try:
            checks = StillChecks(self.db)
            found = {}
            for ck, observations in self._visual_candidates().items():
                if visible is not None and ck not in visible:
                    continue
                # One valid witness per work and term suffices. A failed witness must
                # not suppress later observations of that term on the same work.
                confirmed = set()
                candidates = observations.items()
                if counts_only and len(observations) > 1:
                    # Prefer one picture supporting several terms to opening a
                    # separate file per term. Keep all fallback witnesses.
                    candidates = sorted(candidates, key=lambda row: len(row[1]), reverse=True)
                for (proof, review), labels in candidates:
                    missing = (labels & wanted if wanted else labels) - confirmed
                    if not missing:
                        continue
                    reviewed = counts_only and review and checks.current_review(proof, review, summary=True)
                    if reviewed or checks.valid(proof):
                        confirmed.update(missing)
                        if wanted and confirmed.issuperset(wanted):
                            break
                for term in confirmed:
                    found.setdefault(term, set()).add(ck)
            result = ({term: frozenset(cks) for term, cks in found.items()},
                      frozenset().union(*found.values()))
            future.set_result(result)
            return result
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self._visual_index_lock:
                flights.pop(ticket)

    def _visual_candidates(self):
        from server.ai.gallery.observations import visual_candidates
        version = self.db.version("still_attrs")
        with self._visual_index_lock:
            cached = self._visual_index_cache
            if cached is not None and cached[0] == version:
                return cached[1]
            works = visual_candidates(self.db, TERMS, ACTIVE_ONLY, LAYOUT)
            self._visual_index_cache = (version, works)
            return works

    def _catalog_ver_token(self) -> tuple[int, ...]:
        return self.db.version(
            *_ORDER_TABLES,
            "still_attrs", "media_plot_tags", "story_scripts", "media_chapters", "user_satisfactions", "frame_picks",
            "favorites", "collection_items", "history", "user_ratings", "watch_later",
            "cover_override", "temp_cover", "personal_tags", "scrape_raw_cache",
        )

    def _ordered_ver_token(self, params: dict[str, Any]) -> tuple[int, ...]:
        # Dependencies which can change membership, order, or collapsed metadata.
        tables = list(_ORDER_TABLES)
        def has(*names):
            return any(params.get(name) not in (None, "", False) for name in names)
        state = str(params.get("state") or "").strip().lower()
        collection = str(params.get("collection") or "").strip()
        sort = str(params.get("sort") or params.get("sort_by") or "").strip().lower()
        if collection in ("any", "none") or state == "fav": tables.append("favorites")
        if collection and collection != "any": tables.append("collection_items")
        if state in ("watched", "unfinished", "unwatched") or str(params.get("series_collapse") or "").strip().lower() in ("1", "true", "yes"):
            tables.append("history")
        if has("myrating") or state == "rated" or sort in ("myrating", "rated_at"): tables.append("user_ratings")
        if has("watchlater"): tables.append("watch_later")
        if has("visual_terms", "exclude_visual_terms", "has_visual"): tables.append("still_attrs")
        if has("plot_tags", "exclude_plot_tags"): tables.append("media_plot_tags")
        if has("has_story"): tables.append("story_scripts")
        if has("has_chapters"): tables.append("media_chapters")
        if has("satisfied", "min_satisfaction"): tables.append("user_satisfactions")
        if has("has_picks"): tables.append("frame_picks")
        if str(params.get("facet_kind") or "").strip().lower() in ("user_tag", "user_tag_id"): tables.append("personal_tags")
        # Source metadata may be consulted by file predicates.
        if has("source", "provider"): tables.append("scrape_raw_cache")
        return self.db.version(*tables)

    def _snapshot_ver_token(self):
        return self.db.version("catalog_items", "catalog_sources", "libraries", "item_actors", "actors",
                               "source_observations", "catalog_metadata_changes", "local_copy_proofs",
                               "personal_works", "personal_cast", "users")

    def patch_item_online(self, item_id: int, online_source_ids: set[int], *, previous_version=None) -> None:
        """Refresh a single source slot only when no other catalog write intervened."""
        self._results.clear()
        self._ordered.clear()
        self._library_counts.clear()
        current = self._snapshot_ver_token()
        if (previous_version is None
                or any(current[i] != previous_version[i] for i in range(len(current)) if i not in (1, 5))
                or current[1] != previous_version[1] + 1
                or current[5] != previous_version[5] + 1):
            self._snapshots.clear()
            return
        with self._snapshots._lock:
            entries = [(key, entry) for key, entry in self._snapshots._entries.items() if entry[1] == previous_version]
        refreshed = {}
        for key, entry in entries:
            scope, owner, lazy = key
            allowed = set(scope) if scope is not None else None
            if owner is None:
                fresh = self._load_snapshot(focus=item_id, allowed=allowed, lazy=lazy)
            else:
                with self.db.catalog_for_user(owner) as conn:
                    fresh = self._load_snapshot(connection=conn, focus=item_id, allowed=allowed, lazy=lazy)
            slot = fresh["src_info"].get(item_id)
            if slot is not None and lazy:
                fresh["hydrate_sources"](slot)
            refreshed[key] = slot
        with self._snapshots._lock:
            if self._snapshot_ver_token() != current:
                self._snapshots._generation += 1
                self._snapshots._entries.clear()
                return
            self._snapshots._generation += 1
            for key, entry in entries:
                if self._snapshots._entries.get(key) is not entry:
                    continue
                snap = entry[2]
                old = snap["src_info"].get(item_id)
                new = refreshed[key]
                counts = snap["lib_item_counts"]
                for lib in (old or {}).get("libs", set()) - (new or {}).get("libs", set()):
                    counts[lib] -= 1
                    if not counts[lib]:
                        counts.pop(lib)
                for lib in (new or {}).get("libs", set()) - (old or {}).get("libs", set()):
                    counts[lib] = counts.get(lib, 0) + 1
                if new is None:
                    snap["src_info"].pop(item_id, None)
                else:
                    snap["src_info"][item_id] = new
                self._snapshots._entries[key] = (entry[0], current, snap)

    def _catalog_snapshot(self, excluded_directors: tuple[str, ...] = (), allowed: set[str] | None = None,
                          *, owner: int | None = None, lazy: bool = False) -> dict[str, Any]:
        version = self._snapshot_ver_token()
        scope = tuple(sorted(allowed)) if allowed is not None else None

        def load():
            if owner is not None:
                with self.db.catalog_for_user(owner) as reader:
                    return self._load_snapshot(connection=reader, allowed=allowed, lazy=lazy)
            return self._load_snapshot(allowed=allowed, lazy=lazy)

        snap = self._snapshots.get_or_create((scope, owner, lazy), load, version=version, shared=True)
        if not excluded_directors:
            return snap
        excluded = set(excluded_directors)
        return {**snap, "rows": [r for r in snap["rows"] if excluded.isdisjoint(r["_directors"])]}

    def _focused_browse(self, owner, allowed, facet_kind, facet_name, actor_ids, *, lazy):
        """Only narrow with complete candidates. Authoritative checks still run below."""
        with self.db.catalog_for_user(owner) as conn:
            ids = None
            if actor_ids:
                ids = {r[0] for r in conn.execute(
                    "SELECT item_id FROM item_actors WHERE actor_id=?", (actor_ids[0],))}
            elif facet_kind == "tag":
                def build():
                    postings = {}
                    for iid, raw in conn.execute("SELECT id,tags_json FROM catalog_items"):
                        try:
                            names = json.loads(raw or "[]")
                        except (ValueError, TypeError):
                            continue
                        if isinstance(names, list):
                            for name in names:
                                if isinstance(name, str):
                                    postings.setdefault(name, []).append(iid)
                    return postings
                postings = self._tag_postings.get_or_create(
                    (owner,), build, shared=True, version=self.db.version(
                        "catalog_items", "personal_works", "users", "personal_hidden_metadata"))
                ids = set(postings.get(facet_name, ()))
            elif facet_kind in ("series", "studio", "publisher"):
                ids = {r[0] for r in conn.execute(
                    f"SELECT id FROM catalog_items WHERE {facet_kind}=?", (facet_name,))}
            if ids is None:
                raise ValueError("Missing browse constraint")
            if not actor_ids:
                # Include *all* edited records, even removals or legacy scalar
                # values. The effective field check below decides membership.
                with self.db.user_db() as db:
                    edited = [r[0] for r in db.execute(
                        "SELECT canonical_key FROM meta_override WHERE user_id=?", (owner,))]
                if edited:
                    ids.update(r[0] for r in conn.execute(
                        "SELECT id FROM catalog_items WHERE canonical_key IN (SELECT value FROM json_each(?))",
                        (json.dumps(edited),)))
            return self._load_snapshot(connection=conn, focus=sorted(ids), allowed=allowed, lazy=lazy)

    @staticmethod
    def _read_card_cast(conn):
        # The account's cast view is independent of page IDs. Include unlinked
        # names too: a metadata override can refer to any actor in that view.
        columns = ("id", "canonical_name", "gender", "birthday")
        rows = packed_rows(conn, "SELECT id, canonical_name, gender, birthday FROM actors",
                           columns=columns)
        by_id = {int(row[0]): dict(zip(columns, row)) for row in rows}
        return by_id, {str(r["canonical_name"]): r for r in by_id.values()}

    def _load_snapshot(self, *, connection=None, focus: int | list[int] | None = None,
                       allowed: set[str] | None = None, lazy: bool = False, card_cast=None) -> dict[str, Any]:
        cloud_keys, roots = get_cloud_mount_scope(self.db)
        if isinstance(focus, list):
            arg = (json.dumps(focus),)
            predicate = " IN (SELECT value FROM json_each(?))"
        else:
            arg = (focus,) if focus is not None else ()
            predicate = "=?"
        only = " WHERE item_id" + predicate if arg else ""
        with (nullcontext(connection) if connection is not None else self.db.catalog_db()) as cconn:
            lib_rows = [dict(r) for r in cconn.execute("SELECT id, library_key, name, provider, root_path, config_json FROM libraries")]
            lib_id_to_key = {int(r["id"]): str(r["library_key"]) for r in lib_rows}
            lib_roots = {str(r["library_key"]): str(r.get("root_path") or "") for r in lib_rows}
            virtual_libs: list[tuple[str, dict[str, Any]]] = []
            for lr in lib_rows:
                if str(lr.get("provider") or "") == "virtual":
                    try:
                        vcfg = json.loads(lr.get("config_json") or "{}")
                    except Exception:
                        vcfg = {}
                    virtual_libs.append((str(lr["library_key"]), vcfg))

            # Virtual library rules can inspect any item metadata.
            lazy = lazy and not virtual_libs
            if card_cast is None:
                actor_rows = cconn.execute(
                    "SELECT id, canonical_name, gender, birthday, aliases_json, bio_json FROM actors").fetchall()
                actor_by_id = {int(r["id"]): dict(r) for r in actor_rows}
                actor_by_name = {str(r["canonical_name"]): r for r in actor_by_id.values()}
            else:
                actor_by_id, actor_by_name = card_cast
                actor_rows = ()
            actor_alias_pairs: list[tuple[str, str]] = []
            for r in actor_rows:
                cname = str(r["canonical_name"] or "").strip()
                if not cname:
                    continue
                try:
                    als = json.loads(r["aliases_json"] or "[]")
                except Exception:
                    als = []
                for al in als:
                    als_s = str(al or "").strip()
                    if als_s and als_s.lower() != cname.lower():
                        actor_alias_pairs.append((norm_query(als_s).lower(), cname))

            src_info: dict[int, dict[str, Any]] = {}
            measurements = file_facts.Evidence(cconn, focus)
            names = {v["library_key"]: v["name"] for v in lib_rows}
            # Build flags from authorized catalog references, never by opening media.
            owned, _ = source_condition(None)
            via_virtual = allowed is not None and any(key in allowed for key, _ in virtual_libs)
            for s in cconn.execute(
                "SELECT id,item_id, library_key, file_path, rel_path, duration_sec, file_size, is_online, version_tags_json, "
                "created_at, disc_part, oshash, stream_ref, video_width, video_height, "
                f"has_external_sub, media_info_json, provider, is_strm, {owned} AS owned FROM catalog_sources cs" + only,
                arg,
            ):
                if allowed is not None and not via_virtual and s["library_key"] not in allowed:
                    continue
                iid = int(s["item_id"])
                slot = src_info.setdefault(
                    iid,
                    {"libs": set(), "base_libs": set(), "paths": set(), "lib_rels": [], "max_duration": 0, "count": 0, "online": False, "vtags": set(), "has_sub": False, "mosaics": set()},
                )
                lk_s = str(s["library_key"] or "")
                if lk_s:
                    slot["libs"].add(lk_s)
                    slot["base_libs"].add(lk_s)
                fp_norm = _norm_folder_prefix(str(s["file_path"] or ""))
                if fp_norm:
                    slot["paths"].add(fp_norm)
                rp_s = str(s["rel_path"] or "").strip().replace("\\", "/").strip("/").lower()
                if not rp_s and lk_s in lib_roots and s["file_path"]:
                    rp_s = compute_rel_path(str(s["file_path"]), lib_roots[lk_s]).strip("/").lower()
                slot["lib_rels"].append((lk_s, rp_s))
                kind = file_kind(s, cloud_keys, roots)
                if not kind:
                    continue
                slot.setdefault("kinds", set()).add(kind)
                slot["count"] += 1
                if kind == "remote" and s["provider"] in ("local", "legacy_amane"):
                    slot["mounted_bytes"] = int(s["file_size"] or 0)
                slot["max_duration"] = max(slot["max_duration"], display_duration(s))
                if s["is_online"]:
                    slot["online"] = True
                if not lazy:
                    accumulate_source_tags(slot, s, location=(lk_s, rp_s), kind=kind)
                if allowed is None or lk_s in allowed:
                    if lazy:
                        slot.setdefault("_raw_files", []).append((s, kind, names.get(lk_s, ""), rp_s))
                    else:
                        slot.setdefault("files", []).append(measurements.measure(s, kind, names.get(lk_s, ""), rp_s, allowed))

            for iid, slot in src_info.items():
                if lazy:
                    continue
                files = slot.pop("files", ())
                slot["editions"] = file_facts.editions(files)
                slot["first_source_at"] = min((e["fact"]["first_at"] for e in files if e["fact"]["first_at"]), default="")
                slot["latest_source_at"] = max((e["fact"]["added_at"] for e in files), default="")

            item_actor_ids: dict[int, list[int]] = {}
            for ia in cconn.execute("SELECT item_id, actor_id FROM item_actors" + only, arg):
                item_actor_ids.setdefault(int(ia["item_id"]), []).append(int(ia["actor_id"]))

            rows = [dict(r) for r in cconn.execute(
                "SELECT id,canonical_key,number,title,original_title,plot,actors_json,tags_json,studio,series,"
                "publisher,director,release_date,runtime_sec,content_type,poster_path,fanart_path,scores_json,"
                "is_non_standard,created_at,updated_at,media_orientation,episode_group_key,episode_no,"
                "episode_sort_num,series_title,has_metadata,locked_fields_json,"
                "extrafanart_json NOT IN ('','[]','null','{}') AS has_stills,"
                "trailer_urls_json NOT IN ('','[]','null','{}') AS has_trailer "
                "FROM catalog_items" + (" WHERE id" + predicate if arg else ""), arg,
            )]

        hydration_lock = threading.RLock()

        def _hydrate_names(r):
            for field in ("actors", "tags"):
                try:
                    values = json.loads(r.pop(field + "_json") or "[]")
                except (ValueError, TypeError):
                    values = []
                r["_" + field] = tuple(v for v in values if isinstance(v, str)) if isinstance(values, list) else ()
            actors = r["_actors"]
            # Some imported/assigned works have only a verified actor link.
            # Keep the same cast visible in actor detail as in the directory,
            # without rewriting the user's denormalized metadata.
            if not actors and int(r["id"]) in item_actor_ids:
                r["_actors"] = tuple(dict.fromkeys(
                    actor_by_id[aid]["canonical_name"] for aid in item_actor_ids[int(r["id"])]
                    if aid in actor_by_id and actor_by_id[aid]["canonical_name"]
                ))

        def hydrate_row(r, *, names_only=False):
            with hydration_lock:
                if "_actors" not in r:
                    _hydrate_names(r)
                if names_only or "_flags" in r:
                    return
                r["_flags"] = detail_flags(r)
                r["_score"] = _best_score_of(r["scores_json"] or "{}")
                r["_directors"] = tuple(part.strip() for part in re.split(r"[/,、]", r["director"] or ""))
                r["_male"], r["_ages"] = _cast_stats(r["_actors"], r["release_date"] or "", actor_by_name)

        if not lazy:
            for r in rows:
                hydrate_row(r)

        def hydrate_sources(slot):
            with hydration_lock:
                _hydrate_sources(slot)

        def _hydrate_sources(slot):
            if "_raw_files" not in slot:
                return
            for row, kind, _name, rel in slot["_raw_files"]:
                accumulate_source_tags(slot, row, location=(str(row["library_key"] or ""), rel), kind=kind)
            files = [measurements.measure(row, kind, name, rel, allowed)
                     for row, kind, name, rel in slot["_raw_files"]]
            slot.pop("_raw_files")
            slot["editions"] = file_facts.editions(files)
            slot["first_source_at"] = min((e["fact"]["first_at"] for e in files if e["fact"]["first_at"]), default="")
            slot["latest_source_at"] = max((e["fact"]["added_at"] for e in files), default="")

        # Attach matching custom/virtual Media Library keys onto each item's `libs` set
        if virtual_libs:
            empty_slot: dict[str, Any] = {
                "libs": set(), "base_libs": set(), "paths": set(), "count": 0,
                "online": False, "vtags": set(), "has_sub": False, "mosaics": set(),
            }
            for r in rows:
                iid = int(r["id"])
                slot = src_info.get(iid)
                if slot is None:
                    slot = {k: (set() if isinstance(v, set) else v) for k, v in empty_slot.items()}
                    src_info[iid] = slot
                for vkey, vcfg in virtual_libs:
                    if _matches_virtual_library(r, slot, vcfg):
                        slot["libs"].add(vkey)

        lib_item_counts: dict[str, int] = {}
        for slot in src_info.values():
            for lk in slot["libs"]:
                lib_item_counts[lk] = lib_item_counts.get(lk, 0) + 1

        snap = {
            "lazy": lazy, "hydrate_row": hydrate_row, "hydrate_sources": hydrate_sources,
            "metadata_changes": measurements.metadata,
            "lib_id_to_key": lib_id_to_key,
            "lib_item_counts": lib_item_counts,
            "actor_by_id": actor_by_id,
            "actor_by_name": actor_by_name,
            "actor_alias_pairs": actor_alias_pairs,
            "src_info": src_info,
            "item_actor_ids": item_actor_ids,
            "rows": rows,
        }
        return snap

    def library_item_counts(self) -> dict[str, int]:
        """Return exact item count per library_key (including virtual folder/rule Media Libraries)."""
        version = self.db.version("catalog_items", "catalog_sources", "libraries", "item_actors", "actors",
                                  "source_observations", "catalog_metadata_changes", "local_copy_proofs",
                                  "personal_works", "personal_cast", "users")

        def load():
            with self.db.catalog_db() as conn:
                if conn.execute("SELECT 1 FROM libraries WHERE provider = 'virtual' LIMIT 1").fetchone():
                    return dict(self._catalog_snapshot().get("lib_item_counts") or {})
                return {str(row[0]): int(row[1]) for row in conn.execute(
                    "SELECT library_key, COUNT(DISTINCT item_id) FROM catalog_sources "
                    "WHERE library_key != '' GROUP BY library_key"
                )}

        return dict(self._library_counts.get_or_create("counts", load, version=version))

    # ------------------------------------------------------------------
    # Override overlay helpers (`meta_override` in user.db)
    # ------------------------------------------------------------------

    def override_keys_for(self, kind: str, name: str, user_id: int = 1, limit: int = 800) -> set[str]:
        """Return canonical_keys whose `meta_override` matches `(kind, name)` (virtual facet union)."""
        field_map = {"tag": "tags", "actor": "actors", "series": "series", "studio": "studio"}
        field = field_map.get(kind, kind)
        target = name.strip()
        if not target:
            return set()
        hits: set[str] = set()
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT canonical_key, fields_json FROM meta_override WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        for r in rows:
            try:
                fields = json.loads(r["fields_json"] or "{}")
            except Exception:
                continue
            val = fields.get(field)
            if isinstance(val, list):
                if any(str(x).strip() == target for x in val):
                    hits.add(str(r["canonical_key"]))
            elif isinstance(val, str) and val.strip() == target:
                hits.add(str(r["canonical_key"]))
            if len(hits) >= limit:
                break
        return hits

    def override_keys_matching_tokens(self, tokens: list[str], user_id: int = 1, limit: int = 20) -> list[str]:
        if not tokens:
            return []
        lows = [t.lower() for t in tokens if t]
        out: list[str] = []
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT canonical_key, fields_json FROM meta_override WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        for r in rows:
            blob = (r["fields_json"] or "").lower()
            if all(t in blob for t in lows):
                out.append(str(r["canonical_key"]))
                if len(out) >= limit:
                    break
        return out

    def load_overrides_map(self, canonical_keys: list[str], user_id: int = 1) -> dict[str, dict[str, Any]]:
        if not canonical_keys:
            return {}
        out: dict[str, dict[str, Any]] = {}
        uniq = list(dict.fromkeys(canonical_keys))
        with self.db.user_db() as uconn:
            for i in range(0, len(uniq), _SQLITE_IN_BATCH):
                chunk = uniq[i : i + _SQLITE_IN_BATCH]
                ph = ",".join("?" * len(chunk))
                for r in uconn.execute(
                    f"SELECT canonical_key, fields_json, cover, wide, updated_at FROM meta_override "
                    f"WHERE user_id = ? AND canonical_key IN ({ph})",
                    (user_id, *chunk),
                ):
                    try:
                        fields = json.loads(r["fields_json"] or "{}")
                    except Exception:
                        fields = {}
                    out[str(r["canonical_key"])] = {
                        "fields": fields,
                        "cover": str(r["cover"] or ""),
                        "wide": str(r["wide"] or ""),
                        "updated_at": str(r["updated_at"] or ""),
                    }
        return out

    def apply_overrides_to_card(self, card: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]:
        if not override:
            return card
        fields = override.get("fields") or {}
        if fields:
            card["overridden"] = True
            for k in ("number", "title", "plot", "series", "studio", "note"):
                if fields.get(k):
                    card[k] = fields[k]
            if fields.get("release"):
                card["release"] = fields["release"]
                if "release_date" in card:
                    card["release_date"] = fields["release"]
            if isinstance(fields.get("actors"), list) and fields["actors"]:
                card["actors"] = fields["actors"][:8]
            if isinstance(fields.get("tags"), list) and fields["tags"]:
                card["tags"] = fields["tags"][:12]
        cover = override.get("cover") or ""
        if cover:
            cv = re.sub(r"[^0-9]", "", str(override.get("updated_at") or ""))[-10:]
            pub_cover = self._pub_url(cover, cache_v=cv)
            pub_wide = self._pub_url(override.get("wide") or cover, cache_v=cv)
            card["poster"] = pub_cover
            card["fanart"] = pub_wide
            card["poster_is_custom"] = True
        return card

    # ------------------------------------------------------------------
    # High-frequency Top-20 Facet Suggestions (Advanced Filter Drawer)
    # ------------------------------------------------------------------

    def top_facet_suggestions(
        self,
        kind: str = "tag",
        *,
        q: str = "",
        limit: int = 20,
        offset: int = 0,
        user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
        return_meta: bool = False,
    ) -> Any:
        """Return top-N high-frequency facet suggestions (with optional offset pagination) excluding hidden facets."""
        if kind not in ("tag", "actor", "series", "studio", "publisher", "director", "prefix"):
            raise BadFilterError(f"不支持的分类维度：{kind}")
        if allowed_library_keys is not None and len(allowed_library_keys) == 0:
            return {"items": [], "total": 0, "offset": 0, "limit": int(limit or 20), "has_more": False} if return_meta else []
        lim = max(1, min(int(limit or 20), 200))
        off = max(0, int(offset or 0))
        q_low = norm_query(q).lower() if q else ""
        with self.db.user_db() as uconn:
            hidden = {
                str(r["facet_key"])
                for r in uconn.execute(
                    "SELECT facet_key FROM facet_hidden WHERE user_id = ? AND kind = ?",
                    (user_id, kind),
                )
            }
        counts: Counter[str] = Counter()
        private_hidden_ids = (
            self.smart_groups.get_hidden_item_ids(scope="catalog", user_id=user_id)
            if self.smart_groups is not None
            else set()
        )
        with self.db.catalog_for_user(user_id) as cconn:
            allowed_ids: set[int] | None = None
            if allowed_library_keys is not None:
                lkeys = sorted(allowed_library_keys)
                ph = ",".join("?" * len(lkeys))
                allowed_ids = {
                    int(r["item_id"])
                    for r in cconn.execute(
                        f"SELECT DISTINCT item_id FROM catalog_sources WHERE library_key IN ({ph})",
                        tuple(lkeys),
                    ).fetchall()
                }
            if kind == "tag":
                for r in cconn.execute("SELECT id, tags_json FROM catalog_items"):
                    if int(r["id"]) in private_hidden_ids:
                        continue
                    if allowed_ids is not None and int(r["id"]) not in allowed_ids:
                        continue
                    for t in json.loads(r["tags_json"] or "[]"):
                        ts = str(t).strip()
                        if ts:
                            counts[ts] += 1
            elif kind == "actor":
                for r in cconn.execute("SELECT id, actors_json FROM catalog_items"):
                    if int(r["id"]) in private_hidden_ids:
                        continue
                    if allowed_ids is not None and int(r["id"]) not in allowed_ids:
                        continue
                    for a in json.loads(r["actors_json"] or "[]"):
                        as_ = str(a).strip()
                        if as_:
                            counts[as_] += 1
            elif kind in ("series", "studio", "publisher", "director"):
                for r in cconn.execute(f"SELECT id, {kind} AS v FROM catalog_items WHERE {kind} != ''"):
                    if int(r["id"]) in private_hidden_ids:
                        continue
                    if allowed_ids is not None and int(r["id"]) not in allowed_ids:
                        continue
                    vs = str(r["v"]).strip()
                    if vs:
                        counts[vs] += 1
            elif kind == "prefix":
                for r in cconn.execute("SELECT id, number FROM catalog_items WHERE number != ''"):
                    if int(r["id"]) in private_hidden_ids:
                        continue
                    if allowed_ids is not None and int(r["id"]) not in allowed_ids:
                        continue
                    family = _number_family(str(r["number"]))
                    if family:
                        counts[family] += 1

        # Union virtual facets (meta_override + self_facets) for series & tag
        if kind in ("series", "tag"):
            with self.db.user_db() as uconn:
                for r in uconn.execute(
                    "SELECT name FROM self_facets WHERE user_id = ? AND kind = ?",
                    (user_id, kind),
                ):
                    counts.setdefault(str(r["name"]), 0)
                for r in uconn.execute(
                    "SELECT fields_json FROM meta_override WHERE user_id = ?",
                    (user_id,),
                ):
                    try:
                        f = json.loads(r["fields_json"] or "{}")
                    except Exception:
                        continue
                    if kind == "series" and f.get("series"):
                        counts[str(f["series"]).strip()] += 1
                    elif kind == "tag" and isinstance(f.get("tags"), list):
                        for t in f["tags"]:
                            ts = str(t).strip()
                            if ts:
                                counts[ts] += 1

        matched_all: list[dict[str, Any]] = []
        for name, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            if name in hidden:
                continue
            if q_low and q_low not in norm_query(name).lower() and q_low not in name.lower():
                continue
            matched_all.append({"kind": kind, "name": name, "count": int(cnt)})
        total = len(matched_all)
        page = matched_all[off : off + lim]
        if return_meta:
            return {
                "items": page,
                "total": total,
                "offset": off,
                "limit": lim,
                "has_more": (off + len(page)) < total,
            }
        return page

    # ------------------------------------------------------------------
    # Alias & Pinyin Expansion for Search Tokens
    # ------------------------------------------------------------------

    def _expand_token_targets(self, tok: str, user_id: int = 1, *, snapshot=None) -> list[str]:
        targets: list[str] = []
        tok_low = norm_query(tok).lower()
        if not tok_low:
            return targets
        # Hand-curated aliases have priority over pinyin suggestions.
        targets.extend(v for _, v in load_builtin_aliases().get(tok_low, []) if v.strip())
        snap = snapshot or self._catalog_snapshot()
        alias_pairs: list[tuple[str, str]] = snap.get("actor_alias_pairs") or []
        for al_low, cname in alias_pairs:
            if al_low == tok_low and cname not in targets:
                targets.append(cname)
        if len(targets) < 6:
            for al_low, cname in alias_pairs:
                if tok_low in al_low and cname not in targets:
                    targets.append(cname)
                    if len(targets) >= 6:
                        break
        with self.db.user_db() as uconn:
            for r in uconn.execute(
                "SELECT target FROM search_alias WHERE user_id = ? AND LOWER(alias) = ?",
                (user_id, tok_low),
            ):
                if r["target"] not in targets:
                    targets.append(str(r["target"]))
            for r in uconn.execute(
                "SELECT target FROM name_variant WHERE user_id = ? AND LOWER(alias) = ? LIMIT 12",
                (user_id, tok_low),
            ):
                if r["target"] not in targets:
                    targets.append(str(r["target"]))
            if tok_low.isascii() and tok_low.isalpha() and 2 <= len(tok_low) <= 20:
                pat = f"{tok_low}%" if len(tok_low) == 2 else f"%{tok_low}%"
                for r in uconn.execute(
                    "SELECT name FROM name_pinyin WHERE initials LIKE ? OR pinyin LIKE ? "
                    "ORDER BY CASE WHEN initials = ? THEN 0 WHEN initials LIKE ? THEN 1 ELSE 2 END, LENGTH(name) ASC LIMIT 6",
                    (pat, pat, tok_low, f"{tok_low}%"),
                ):
                    if r["name"] not in targets:
                        targets.append(str(r["name"]))
        return targets[:8]

    # ------------------------------------------------------------------
    # Unified Browse / Catalog / CastFinder Query Executor
    # ------------------------------------------------------------------

    def _facet_scope(self, user_id, allowed, *, stock):
        """Project the empty browse predicate without constructing every film card."""
        counts = {"local": 0, "no_local": 0}
        if allowed == set():
            return frozenset(), counts
        with self.db.catalog_for_user(user_id) as conn:
            # Virtual membership uses the full predicate (paths, editions and metadata).
            virtual = allowed and any(key in allowed for key, in conn.execute(
                "SELECT library_key FROM libraries WHERE provider='virtual'"))
            if not virtual:
                hidden = self.smart_groups.get_hidden_item_ids(
                    scope="catalog", user_id=user_id) if self.smart_groups is not None else set()
                sql = "SELECT id,canonical_key FROM catalog_items"
                args = ()
                if allowed is not None:
                    sql += (" WHERE id IN (SELECT item_id FROM catalog_sources WHERE library_key != '' "
                            "AND library_key IN (SELECT value FROM json_each(?)))")
                    args = (json.dumps(sorted(allowed)),)
                # Always project the live owner view, including newly hidden
                # IDs. Batch the narrow rows so a busy interpreter cannot stall
                # an SQLite reader on each work as the GIL changes hands.
                rows = packed_rows(conn, sql, args, columns=("id", "canonical_key"))
                visible = {iid: ck for iid, ck in rows if iid not in hidden}
                if stock and visible:
                    clouds, roots = get_cloud_mount_scope(self.db)
                    predicate, args = source_condition(allowed)
                    owned, local = set(), set()
                    for row in conn.execute(
                        "SELECT item_id,provider,library_key,file_path,is_strm,1 AS owned "
                        "FROM catalog_sources cs WHERE " + predicate, args):
                        iid = row["item_id"]
                        if iid in visible and iid not in local:
                            owned.add(iid)
                            if file_kind(row, clouds, roots) == "local":
                                local.add(iid)
                    counts = {"local": len(local), "no_local": len(owned) - len(local)}
                return frozenset(visible.values()), counts
        snap = self._catalog_snapshot(allowed=allowed, owner=user_id)
        ids = set(self._query_items_uncached({}, user_id=user_id, allowed_library_keys=allowed,
                                             card_style="membership", snapshot=snap)["items"])
        if stock:
            for key in counts:
                counts[key] = sum(stock_matches(key, snap["src_info"].get(iid) or {}) for iid in ids)
        return frozenset(row["canonical_key"] for row in snap["rows"] if row["id"] in ids), counts

    def filter_facets(self, *, user_id: int, allowed_library_keys: set[str] | None, section=None):
        if section not in (None, "counts", "visual", "plot"):
            raise BadFilterError("未知的筛选分区")
        result = {"ok": True}
        needs_counts = section in (None, "counts")
        visible, counts = self._facet_scope(user_id, allowed_library_keys, stock=needs_counts)
        if section in (None, "visual"):
            index, all_visual = self._visual_term_index(visible=visible, owner=user_id, counts_only=True)
            visual = {group: [] for group in ("outfit", "look", "state", "scene")}
            for term, cks in index.items():
                spec = TERMS[term]
                if cks and spec.group in visual:
                    visual[spec.group].append({"id": term, "name": spec.name, "count": len(cks)})
            for items in visual.values():
                items.sort(key=lambda item: (-item["count"], item["name"]))
            result["visual"] = visual
            result["counts"] = {"has_visual": len(all_visual)}
        if section in (None, "plot"):
            from server.ai.plot_read import filter_tags
            with self.db.user_db() as conn:
                result["plot_tags"] = filter_tags(conn, visible)
        if needs_counts:
            with self.db.user_db() as conn:
                for name, sql, args in (
                    ("has_story", "SELECT DISTINCT canonical_key FROM story_scripts WHERE pages_json NOT IN ('', '[]')", ()),
                    ("has_chapters", "SELECT DISTINCT canonical_key FROM media_chapters WHERE status = 'ok' AND chapters_json NOT IN ('', '[]')", ()),
                    ("satisfied", "SELECT DISTINCT canonical_key FROM user_satisfactions WHERE user_id = ?", (user_id,)),
                    ("has_picks", "SELECT DISTINCT canonical_key FROM frame_picks WHERE user_id = ?", (user_id,)),
                ):
                    counts[name] = len(visible.intersection(r[0] for r in conn.execute(sql, args)))
            result.setdefault("counts", {}).update(counts)
        return result

    def query_items(
        self,
        params: dict[str, Any],
        *,
        user_id: int = 1,
        exclude_director: str = "",
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        card_style: str = "compat",  # "compat" | "v1"
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        def load():
            return self._query_items_uncached(
                params, user_id=user_id, exclude_director=exclude_director, sign_fn=sign_fn,
                card_style=card_style, allowed_library_keys=allowed_library_keys,
            )

        sort = str(params.get("sort") or params.get("sort_by") or "").strip().lower()
        if any(params.get(k) for k in ("visual_terms", "exclude_visual_terms", "has_visual")):
            return load()
        if sort == "random" and not params.get("random_seed"):
            return load()
        libs = None if allowed_library_keys is None else tuple(sorted(allowed_library_keys))
        options = tuple(sorted((k, repr(v)) for k, v in params.items()))
        key = (user_id, card_style, libs, exclude_director, options, sign_fn is not None)
        return self._results.get_or_create(key, load, version=self._catalog_ver_token())

    def _build_ordered(self, params, *, user_id, exclude_director, card_style,
                       allowed_library_keys, snapshot, q_raw, q_norm, qmode, sort_key,
                       order, cast_age_gender, limit, offset):
        # 1. Cross-DB user filters (collection / watchlater / myrating / state)
        allowed_cks: set[str] | None = None
        excluded_cks: set[str] = set()
        user_ratings_map: dict[str, int] = {}
        rated_at: dict[str, str] = {}

        def _intersect_cks(s: set[str]) -> None:
            nonlocal allowed_cks
            allowed_cks = s if allowed_cks is None else (allowed_cks & s)

        visual = _parse_str_csv(str(params.get("visual_terms") or ""), max_items=12)
        excluded_visual = _parse_str_csv(str(params.get("exclude_visual_terms") or ""), max_items=12)
        has_visual = str(params.get("has_visual") or "").lower()
        if visual or excluded_visual or has_visual in ("1", "true", "0", "false"):
            wanted = None if has_visual else set(visual) | set(excluded_visual)
            index, all_visual = self._visual_term_index(wanted)
            if visual:
                sets = [set(index.get(t, ())) for t in visual]
                _intersect_cks(set.union(*sets) if str(params.get("visual_mode") or "").lower() == "or" else set.intersection(*sets))
            for term in excluded_visual:
                excluded_cks.update(index.get(term, ()))
            if has_visual in ("1", "true"):
                _intersect_cks(set(all_visual))
            elif has_visual in ("0", "false"):
                excluded_cks.update(all_visual)

        with self.db.user_db() as uconn:
            plot = _parse_str_csv(str(params.get("plot_tags") or ""), max_items=12)
            excluded_plot = _parse_str_csv(str(params.get("exclude_plot_tags") or ""), max_items=12)
            if plot:
                marks = ",".join("?" for _ in plot)
                sql = f"SELECT canonical_key FROM media_plot_tags WHERE tag_name IN ({marks})"
                values = tuple(plot)
                if str(params.get("plot_mode") or "").lower() != "or":
                    sql += " GROUP BY canonical_key HAVING COUNT(DISTINCT tag_name) = ?"
                    values += (len(plot),)
                _intersect_cks({r[0] for r in uconn.execute(sql, values)})
            if excluded_plot:
                marks = ",".join("?" for _ in excluded_plot)
                excluded_cks.update(r[0] for r in uconn.execute(f"SELECT DISTINCT canonical_key FROM media_plot_tags WHERE tag_name IN ({marks})", tuple(excluded_plot)))
            for name, sql in (("has_story", "SELECT DISTINCT canonical_key FROM story_scripts WHERE pages_json NOT IN ('', '[]')"),
                              ("has_chapters", "SELECT DISTINCT canonical_key FROM media_chapters WHERE status = 'ok' AND chapters_json NOT IN ('', '[]')")):
                value = str(params.get(name) or "").lower()
                if value in ("1", "true", "0", "false"):
                    found = {r[0] for r in uconn.execute(sql)}
                    if value in ("1", "true"):
                        _intersect_cks(found)
                    else:
                        excluded_cks.update(found)
            sat = str(params.get("satisfied") or "").lower()
            min_raw = str(params.get("min_satisfaction") or "").strip()
            if min_raw or sat in ("1", "true", "0", "false"):
                try:
                    minimum = int(min_raw) if min_raw else 1
                    if not 1 <= minimum <= 20:
                        raise ValueError()
                except ValueError as exc:
                    raise BadFilterError("min_satisfaction 必须为 1-20") from exc
                found = {r[0] for r in uconn.execute("SELECT canonical_key, COUNT(*) FROM user_satisfactions WHERE user_id = ? GROUP BY canonical_key HAVING COUNT(*) >= ?", (user_id, minimum))}
                if min_raw or sat in ("1", "true"):
                    _intersect_cks(found)
                else:
                    excluded_cks.update(found)
            if str(params.get("has_picks") or "").lower() in ("1", "true"):
                _intersect_cks({r[0] for r in uconn.execute("SELECT DISTINCT canonical_key FROM frame_picks WHERE user_id = ?", (user_id,))})
            facet = str(params.get("facet_kind") or "").strip().lower()
            if facet in ("user_tag", "user_tag_id"):
                name = str(params.get("facet_name") or "").strip()
                if facet == "user_tag_id":
                    from server.domains.discovery import stable_facet_id
                    matches = [v for v, in uconn.execute(
                        "SELECT DISTINCT name FROM personal_tags WHERE user_id=? AND removed=0", (user_id,),
                    ) if str(stable_facet_id("user_tag", v)) == name]
                    name = matches[0] if len(matches) == 1 else ""
                _intersect_cks({row[0] for row in uconn.execute(
                    "SELECT canonical_key FROM personal_tags WHERE user_id=? AND name=? AND removed=0",
                    (user_id, name),
                )})
            if (params.get("myrating") or str(params.get("state") or "").strip().lower() == "rated"
                    or sort_key in ("myrating", "rated_at") or card_style == "membership"):
                for r in uconn.execute("SELECT canonical_key, score, updated_at FROM user_ratings WHERE user_id = ?", (user_id,)):
                    rated_at[str(r["canonical_key"])] = str(r["updated_at"] or "")
                    user_ratings_map[str(r["canonical_key"])] = int(r["score"])

            coll_raw = str(params.get("collection") or "").strip()
            if coll_raw:
                if coll_raw == "any":
                    fav_set = {
                        str(r["canonical_key"])
                        for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (user_id,))
                    }
                    _intersect_cks(fav_set)
                elif coll_raw == "none":
                    fav_set = {
                        str(r["canonical_key"])
                        for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (user_id,))
                    }
                    placed = {
                        str(r["canonical_key"])
                        for r in uconn.execute("SELECT DISTINCT canonical_key FROM collection_items WHERE user_id = ?", (user_id,))
                    }
                    _intersect_cks(fav_set - placed)
                else:
                    cids = _parse_int_csv(coll_raw, max_items=12)
                    for cid in cids:
                        cset = {
                            str(r["canonical_key"])
                            for r in uconn.execute(
                                "SELECT canonical_key FROM collection_items WHERE user_id = ? AND collection_id = ?",
                                (user_id, cid),
                            )
                        }
                        _intersect_cks(cset)

            wl_raw = str(params.get("watchlater") or "").strip().lower()
            if wl_raw in ("1", "true", "yes"):
                wl_set = {
                    str(r["canonical_key"])
                    for r in uconn.execute("SELECT canonical_key FROM watch_later WHERE user_id = ?", (user_id,))
                }
                _intersect_cks(wl_set)

            mr_raw = str(params.get("myrating") or "").strip().lower()
            if mr_raw:
                if mr_raw == "none":
                    excluded_cks |= set(user_ratings_map.keys())
                else:
                    try:
                        min_stars = max(1, min(5, int(mr_raw)))
                    except ValueError as exc:
                        raise BadFilterError("myrating 必须为 1-5 或 none") from exc
                    _intersect_cks({ck for ck, sc in user_ratings_map.items() if sc >= min_stars})

            state_raw = str(params.get("state") or "").strip().lower()
            if state_raw and state_raw != "any":
                if state_raw == "fav":
                    _intersect_cks({
                        str(r["canonical_key"])
                        for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (user_id,))
                    })
                elif state_raw == "rated":
                    _intersect_cks({ck for ck, sc in user_ratings_map.items() if sc >= 4})
                elif state_raw == "watched":
                    _intersect_cks({
                        str(r["canonical_key"])
                        for r in uconn.execute("SELECT canonical_key FROM history WHERE user_id = ? AND position > 0", (user_id,))
                    })
                elif state_raw == "unfinished":
                    _intersect_cks({str(r[0]) for r in uconn.execute(
                        "SELECT canonical_key FROM history WHERE user_id = ? AND position > 10 AND finished = 0", (user_id,))})
                elif state_raw == "unwatched":
                    excluded_cks |= {
                        str(r["canonical_key"])
                        for r in uconn.execute("SELECT canonical_key FROM history WHERE user_id = ? AND position > 0", (user_id,))
                    }

        # Short-circuit if cross-DB intersection or user library scope is already empty
        if (allowed_cks is not None and len(allowed_cks) == 0) or (
            allowed_library_keys is not None and len(allowed_library_keys) == 0
        ):
            return {
                "items": [],
                "total": 0,
                "offset": offset,
                "limit": limit,
                "sort": sort_key,
                "order": order,
                "cast_age_gender": cast_age_gender,
                "qmode": qmode,
                "q_norm": q_norm,
            }

        # 2. Load catalog base pool + source stats + actor metadata in bulk (fast & avoids N+1!)
        excluded = exclude_director or str(params.get("exclude_director") or "")
        directors = tuple(dict.fromkeys(name.strip() for name in excluded.split(",") if name.strip()))
        # These filters only need inventory, episode keys or searchable metadata.
        # Any filter inspecting a particular file still takes the full path.
        facet_kind = str(params.get("facet_kind") or "").strip().lower()
        facet_name = str(params.get("facet_name") or "").strip()
        req_actor_ids = _parse_int_csv(str(params.get("actor_id") or ""), max_items=20)
        # Harmony sends the numeric IDs from /facets/tag. All selected tags
        # must match, including those after the first page of the picker.
        raw_tag_ids = str(params.get("tag_id") or "").strip()
        try:
            req_tag_ids = {int(part) for part in raw_tag_ids.split(",")} if raw_tag_ids else set()
        except ValueError as exc:
            raise BadFilterError("标签 ID 必须是用逗号分隔的整数") from exc
        if req_tag_ids:
            from server.domains.discovery import stable_facet_id

            @lru_cache(maxsize=1024)
            def tag_key(name):
                return stable_facet_id("tag", name)

        simple_keys = {"limit", "offset", "sort", "sort_by", "order", "stock", "series_collapse",
                       "library_key", "online_only", "q", "search", "qmode", "tag", "tag_id"}
        simple_facet = facet_kind in ("tag", "series", "studio", "publisher") and bool(facet_name)
        if simple_facet:
            simple_keys.update(("facet_kind", "facet_name"))
        if req_actor_ids:
            simple_keys.add("actor_id")
        lazy = (snapshot is None and not directors and card_style != "membership"
                and sort_key in {"recent", "created_at", "updated_at", "release", "number", "title", "runtime", "random", "versions", "file_count", "myrating", "rated_at"}
                and not any(k not in simple_keys and v not in (None, "") for k, v in params.items()))
        if (snapshot is None and not directors and card_style != "membership" and not q_raw
                and sort_key != "random" and allowed_cks is not None and len(allowed_cks) <= 2048):
            # Ratings, favourites and watch-later already have an exact per-account
            # candidate set. Resolve their current IDs within this user's view.
            with self.db.catalog_for_user(user_id) as conn:
                conn.execute("BEGIN")
                ids = [row[0] for row in conn.execute(
                    "SELECT id FROM catalog_items WHERE canonical_key IN (SELECT value FROM json_each(?))",
                    (json.dumps(sorted(allowed_cks)),))]
                snap = self._load_snapshot(connection=conn, focus=ids, allowed=allowed_library_keys, lazy=lazy)
        elif (snapshot is None and not directors and card_style != "membership"
                and sort_key != "random" and (req_actor_ids or (simple_facet and not q_raw))):
            def focus():
                return self._focused_browse(user_id, allowed_library_keys, facet_kind, facet_name,
                                            req_actor_ids, lazy=lazy)
            if req_actor_ids:
                # The first actor is mandatory even for OR keyword searches.
                # Reuse the complete candidate set across keystrokes. Each read
                # still applies all actor, text, privacy and file filters below.
                scope = None if allowed_library_keys is None else tuple(sorted(allowed_library_keys))
                snap = self._actor_snapshots.get_or_create(
                    (user_id, scope, req_actor_ids[0], lazy), focus, shared=True,
                    version=self._snapshot_ver_token())
            else:
                snap = focus()
        else:
            snap = snapshot or self._catalog_snapshot(directors, allowed_library_keys, owner=user_id, lazy=lazy)
        lazy = snap.get("lazy", False)
        lib_id_to_key = snap["lib_id_to_key"]
        src_info = snap["src_info"]
        item_actor_ids = snap["item_actor_ids"]
        rows = snap["rows"]

        # 3. Parse all filter specs once
        req_lib_keys: list[str] = []
        libs_raw = str(params.get("libs") or "").strip()
        if libs_raw:
            for tok in _parse_str_csv(libs_raw, max_items=12):
                if tok.isdigit() and int(tok) in lib_id_to_key:
                    req_lib_keys.append(lib_id_to_key[int(tok)])
                else:
                    req_lib_keys.append(tok)
        elif params.get("library_id") or params.get("library_key"):
            raw_lk = str(params.get("library_key") or params.get("library_id") or "").strip()
            if raw_lk.isdigit() and int(raw_lk) in lib_id_to_key:
                req_lib_keys.append(lib_id_to_key[int(raw_lk)])
            elif raw_lk:
                req_lib_keys.append(raw_lk)


        # Direct named filters (used by v1 & cast/find)
        series_name = str(params.get("series_name") or params.get("series") or "").strip()
        studio_name = str(params.get("studio_name") or params.get("studio") or "").strip()
        excluded_studios = tuple(norm_query(x.strip()) for x in str(params.get("exclude_studio") or "").split(",") if x.strip())
        excluded_series = tuple(norm_query(x.strip()) for x in str(params.get("exclude_series") or "").split(",") if x.strip())
        director_name = str(params.get("director_name") or params.get("director") or "").strip()
        publisher_name = str(params.get("publisher_name") or params.get("publisher") or "").strip()
        actor_filter = str(params.get("actor") or "").strip()
        linked_filter: set[int] = set()
        if actor_filter:
            query_name = norm_query(actor_filter).lower()
            direct = {aid for aid, meta in snap["actor_by_id"].items()
                      if actor_filter.lower() in meta["canonical_name"].lower()}
            linked_filter.update(direct)
            if query_name and not direct:
                aliases = {canonical for alias, canonical in snap["actor_alias_pairs"] if alias == query_name}
                exact = {aid for aid, meta in snap["actor_by_id"].items()
                         if norm_query(meta["canonical_name"]).lower() == query_name
                         or meta["canonical_name"] in aliases}
                if len(exact) == 1:
                    linked_filter.update(exact)
        tag_filter = str(params.get("tag") or "").strip()

        req_tag_names = _parse_str_csv(str(params.get("tag_names") or ""), max_items=12)
        exclude_actor_ids = set(_parse_int_csv(str(params.get("exclude_actor_id") or ""), max_items=20))
        exclude_tag_names = {v.casefold() for v in _parse_str_csv(str(params.get("exclude_tag_names") or ""), max_items=12)}

        mosaic_vals = [m.upper() for m in _parse_str_csv(str(params.get("mosaic") or ""), max_items=6)]
        ctype_vals = [c.upper() for c in _parse_str_csv(str(params.get("ctype") or ""), max_items=10)]
        content_types_filter = content_type_filter(str(params.get("content_types") or params.get("content_type") or ""))
        try:
            facts_limits = file_facts.bounds(params)
        except ValueError as exc:
            raise BadFilterError(str(exc)) from exc
        req_marks_filter = _parse_str_csv(str(params.get("marks") or ""), max_items=8)
        orientation_filter = str(params.get("orientation") or "").strip().lower()
        duration_bucket = str(params.get("duration_bucket") or "").strip().lower()
        if duration_bucket not in ("", "short", "medium", "feature", "long", "under_30m", "30_90m", "90_150m", "over_150m", "epic"):
            raise BadFilterError("无效的时长分段参数")
        has_metadata_raw = params.get("has_metadata")
        stock = str(params.get("stock") or "all").strip()
        if stock not in STOCK:
            raise BadFilterError("请选择有效的片源状态。")
        flags = {}
        for key in DETAIL_FLAGS:
            value = str(params.get(key, "")).strip().lower()
            if not value:
                continue
            if value not in ("0", "1", "true", "false"):
                raise BadFilterError("请重新选择资料条件。")
            flags[key] = value in ("true", "1")
        ep_group_filter = str(params.get("episode_group_key") or "").strip()

        # Folder scopes (JSON array or CSV `lib_key:rel_prefix`) — immune to host mount path moves
        folder_scopes_parsed: list[tuple[str, str]] = []
        raw_fscopes = params.get("folder_scopes")
        if raw_fscopes:
            fscope_items: list[Any] = []
            if isinstance(raw_fscopes, str):
                s_fs = raw_fscopes.strip()
                if s_fs.startswith("["):
                    try:
                        fscope_items = json.loads(s_fs)
                    except Exception:
                        fscope_items = []
                else:
                    fscope_items = [x.strip() for x in s_fs.split(",") if x.strip()]
            elif isinstance(raw_fscopes, list):
                fscope_items = raw_fscopes
            for sc in fscope_items:
                if isinstance(sc, dict):
                    lk = str(sc.get("library_key") or "").strip()
                    rp = str(sc.get("rel_prefix") or "").strip().replace("\\", "/").strip("/").lower()
                    if lk or rp:
                        folder_scopes_parsed.append((lk, rp))
                elif isinstance(sc, str) and sc.strip():
                    if ":" in sc:
                        lk, rp = sc.split(":", 1)
                        folder_scopes_parsed.append((lk.strip(), rp.strip().replace("\\", "/").strip("/").lower()))
                    else:
                        folder_scopes_parsed.append((sc.strip(), ""))

        # Smart Group materialized membership & Deny > Allow privacy isolation
        active_group_key = str(params.get("group_key") or "").strip()
        group_member_ids: set[int] | None = None
        if active_group_key and self.smart_groups is not None:
            grp_meta, g_ids = self.smart_groups.get_group_member_ids(active_group_key)
            if grp_meta is None:
                group_member_ids = set()
            else:
                group_member_ids = g_ids
        exclude_home_hidden = str(params.get("exclude_home_hidden") or "").strip().lower() in ("1", "true", "yes")
        privacy_hidden_ids: set[int] = set()
        if self.smart_groups is not None:
            privacy_hidden_ids = self.smart_groups.get_hidden_item_ids(
                scope="home" if exclude_home_hidden else "catalog",
                active_group_key=active_group_key, user_id=user_id,
            )

        sub_raw = str(params.get("sub") or params.get("has_subtitle") or "").strip().lower()
        multi_raw = str(params.get("multi") or "").strip()
        online_only = str(params.get("online_only") or "").strip().lower() in ("1", "true", "yes")
        scoped_online = ((bool(req_lib_keys) and (online_only or stock == "online"))
                         or (online_only and stock in ("local", "strm", "remote")))
        non_std_raw = params.get("non_standard")
        year_from, year_to = year_bounds(params.get("year_from"), params.get("year_to"))
        min_score = 0.0
        if str(params.get("min_score") or "").strip():
            try:
                min_score = float(params["min_score"])
            except ValueError as exc:
                raise BadFilterError("min_score 必须为数字") from exc

        prefix_raw = str(params.get("prefix") or "").strip().upper()
        prefix_invalid = bool(prefix_raw and not _PREFIX_RE.match(prefix_raw))

        cast_age_min = None
        cast_age_max = None
        if str(params.get("cast_age_min") or "").strip():
            cast_age_min = max(18, min(90, int(params["cast_age_min"])))
        if str(params.get("cast_age_max") or "").strip():
            cast_age_max = max(18, min(90, int(params["cast_age_max"])))
        if cast_age_min is not None and cast_age_max is not None and cast_age_min > cast_age_max:
            cast_age_min, cast_age_max = cast_age_max, cast_age_min

        female_n = _parse_int_csv(str(params.get("female_n") or ""), max_items=8, lo=0, hi=99)
        male_n = _parse_int_csv(str(params.get("male_n") or ""), max_items=8, lo=0, hi=99)
        female_min = int(params["female_min"]) if str(params.get("female_min") or "").strip().isdigit() else None
        female_max = int(params["female_max"]) if str(params.get("female_max") or "").strip().isdigit() else None
        male_min = int(params["male_min"]) if str(params.get("male_min") or "").strip().isdigit() else None
        male_max = int(params["male_max"]) if str(params.get("male_max") or "").strip().isdigit() else None
        cast_min = int(params["cast_min"]) if str(params.get("cast_min") or "").strip().isdigit() else None
        cast_max = int(params["cast_max"]) if str(params.get("cast_max") or "").strip().isdigit() else None

        # Search tokens + alias/pinyin expansion
        tokens = keyword.words(q_norm)
        if q_raw and not tokens:
            tokens = [q_norm]
        if len(tokens) > 64:
            raise BadFilterError("搜索词太多，请保留 64 个以内的关键词。")
        tok_expansions = {t: self._expand_token_targets(t, user_id=user_id, snapshot=snap) for t in tokens}
        search = keyword.KeywordMatch(tokens, tok_expansions, any_word=qmode == "or")
        overrides = {}
        user_override_fields: dict[str, dict[str, Any]] = {}
        with self.db.user_db() as uconn:
            for ck0, fields in uconn.execute(
                "SELECT canonical_key, fields_json FROM meta_override WHERE user_id = ?", (user_id,)
            ):
                try:
                    obj = json.loads(fields or "{}")
                except (ValueError, TypeError):
                    continue
                if isinstance(obj, dict):
                    user_override_fields[str(ck0)] = obj
                    if tokens:
                        overrides[ck0] = keyword.override_text(obj)

        # 4. Filter rows deterministically
        matched: list[dict[str, Any]] = []
        if not prefix_invalid:
            for r in rows:
                ck = str(r["canonical_key"])
                iid = int(r["id"])
                # Privacy Deny > Allow hard exclusion (unless explicitly viewing that exact private group)
                if iid in privacy_hidden_ids:
                    continue
                if group_member_ids is not None and iid not in group_member_ids:
                    continue
                if allowed_cks is not None and ck not in allowed_cks:
                    continue
                if ck in excluded_cks:
                    continue

                sinfo = src_info.get(iid) or {
                    "libs": set(), "base_libs": set(), "lib_rels": [], "max_duration": 0, "count": 0, "online": False, "vtags": set(), "has_sub": False, "mosaics": set()
                }
                if not stock_matches(stock, sinfo):
                    continue
                if flags and any((key in r["_flags"]) != value for key, value in flags.items()):
                    continue
                if online_only and not sinfo["online"]:
                    continue
                if non_std_raw is not None and str(non_std_raw) != "":
                    want_ns = 1 if str(non_std_raw).lower() in ("1", "true", "yes") else 0
                    if int(r["is_non_standard"] or 0) != want_ns:
                        continue

                # User-level library RBAC hard scope (server-side enforcement)
                if allowed_library_keys is not None and not (sinfo["libs"] & allowed_library_keys):
                    continue

                # Multi-library AND semantics (inherits core/filters.py)
                if req_lib_keys and not all(lk in sinfo["libs"] for lk in req_lib_keys):
                    continue

                if req_actor_ids and not all(aid in item_actor_ids.get(iid, ()) for aid in req_actor_ids):
                    continue
                if lazy and (tokens or tag_filter or req_tag_ids or facet_kind == "tag"):
                    snap["hydrate_row"](r, names_only=True)
                if tag_filter or req_tag_ids:
                    effective = _effective_tags(r, user_override_fields.get(ck, {}))
                    if tag_filter and tag_filter not in effective:
                        continue
                    if req_tag_ids and not req_tag_ids.issubset(
                            tag_key(name) for t in effective if (name := str(t).strip())):
                        continue

                rel_rank, reasons = 4, ()
                if tokens:
                    linked = () if "_keywords" in r else [
                        snap["actor_by_id"][aid]["canonical_name"] for aid in item_actor_ids.get(iid, [])
                        if aid in snap["actor_by_id"]
                    ]
                    if not search.possible(r, linked, overrides.get(ck)):
                        continue
                    match = search.match(keyword.index(r, linked), overrides.get(ck))
                    if match is None:
                        continue
                    rel_rank, reasons = match

                if lazy:
                    if simple_facet:
                        fields = user_override_fields.get(ck, {})
                        value = fields.get("tags" if facet_kind == "tag" else facet_kind)
                        overridden = (facet_name in value if isinstance(value, list) else value == facet_name)
                        if not overridden:
                            if facet_kind == "tag":
                                if facet_name not in _effective_tags(r, fields):
                                    continue
                            elif facet_kind == "publisher":
                                if str(r["publisher"] or "") != facet_name:
                                    continue
                            elif str(value or r[facet_kind] or "") != facet_name:
                                continue
                    # One visible file cannot borrow availability from another library or source type.
                    # Resolve ambiguous candidates before counting or slicing the page.
                    if scoped_online and (sinfo["count"] > 1 or len(sinfo["base_libs"]) > 1):
                        snap["hydrate_sources"](sinfo)
                        if not file_facts.choose(sinfo, facts_limits, sort_key, stock=stock,
                                                 online=True, libs=req_lib_keys):
                            continue
                    # Sort and fold visible candidates before expanding just the requested page.
                    matched.append({"row": r, "sinfo": sinfo, "my_rating": user_ratings_map.get(ck, 0),
                                    "rel_rank": rel_rank, "match_reasons": reasons})
                    continue

                # Relative Folder Scopes (OR across scopes — immune to mount path moves)
                if folder_scopes_parsed:
                    src_pairs = sinfo.get("lib_rels") or []
                    base_libs = sinfo.get("base_libs") or sinfo.get("libs") or set()
                    hit_fs = False
                    for req_lk, req_rp in folder_scopes_parsed:
                        if not req_rp:
                            if req_lk and req_lk in base_libs:
                                hit_fs = True
                                break
                        else:
                            for s_lk, s_rp in src_pairs:
                                if req_lk and s_lk != req_lk:
                                    continue
                                if s_rp == req_rp or s_rp.startswith(req_rp + "/"):
                                    hit_fs = True
                                    break
                            if hit_fs:
                                break
                    if not hit_fs:
                        continue

                # Canonical Content Types (7-type taxonomy)
                if content_types_filter:
                    item_ct = catalog_content_type(r.get("content_type"))
                    if item_ct not in content_types_filter:
                        continue

                # Marks filter (ALL required: 中字 / 4K / 破解 / 流出 / 无码)
                if req_marks_filter:
                    have_marks = set(compute_marks(sinfo["vtags"], has_external_sub=sinfo["has_sub"]))
                    if not all(m in have_marks for m in req_marks_filter):
                        continue

                # Orientation / Duration bucket / Has metadata / Episode group
                if orientation_filter and str(r.get("media_orientation") or "").strip().lower() != orientation_filter:
                    continue
                if duration_bucket:
                    rt_s = int(r.get("runtime_sec") or sinfo.get("max_duration") or 0)
                    if duration_bucket == "short" and not (0 < rt_s < 600):
                        continue
                    elif duration_bucket == "medium" and not (600 <= rt_s < 2700):
                        continue
                    elif duration_bucket == "feature" and not (2700 <= rt_s <= 9000):
                        continue
                    elif duration_bucket == "under_30m" and not (0 < rt_s < 1800):
                        continue
                    elif duration_bucket == "30_90m" and not (1800 <= rt_s < 5400):
                        continue
                    elif duration_bucket == "90_150m" and not (5400 <= rt_s <= 9000):
                        continue
                    elif duration_bucket in ("long", "over_150m", "epic") and not (rt_s > 9000):
                        continue
                if has_metadata_raw is not None and str(has_metadata_raw).strip() != "":
                    want_hm = str(has_metadata_raw).strip().lower() in ("1", "true", "yes")
                    item_hm = bool(r.get("has_metadata")) or bool(
                        r.get("plot") or r.get("studio") or r.get("release_date")
                    )
                    if item_hm != want_hm:
                        continue
                if ep_group_filter and str(r.get("episode_group_key") or "").strip() != ep_group_filter:
                    continue

                if prefix_raw:
                    number = str(r["number"] or "").strip().upper()
                    if not number.startswith(prefix_raw):
                        continue
                    if str(params.get("prefix_exact")) == "1" and _number_family(number) != prefix_raw:
                        continue

                fields = user_override_fields.get(ck, {})
                actors, tags, m_cnt, ages = _cast_and_tags(r, fields, snap["actor_by_name"])
                score_val = r["_score"]
                studio = fields.get("studio") or r["studio"] or ""
                series = fields.get("series") or r["series"] or ""
                release = fields.get("release") or r["release_date"]

                if facet_kind and facet_name:
                    facet_field = {"tag": "tags", "actor": "actors"}.get(facet_kind, facet_kind)
                    facet_value = fields.get(facet_field)
                    in_override = (facet_name in facet_value if isinstance(facet_value, list) else facet_value == facet_name)
                    if not in_override:
                        if facet_kind == "series" and str(series) != facet_name:
                            continue
                        if facet_kind == "studio" and str(studio) != facet_name:
                            continue
                        if facet_kind == "publisher" and str(r["publisher"] or "") != facet_name:
                            continue
                        if facet_kind == "director" and not _director_matches(r["director"], facet_name):
                            continue
                        if facet_kind == "actor" and not any(facet_name in str(a) for a in actors):
                            continue
                        if facet_kind == "tag" and facet_name not in tags:
                            continue

                if series_name and norm_query(series_name) not in norm_query(str(series)):
                    continue
                if studio_name and norm_query(studio_name) not in norm_query(str(studio)):
                    continue
                if any(term in norm_query(str(studio)) for term in excluded_studios):
                    continue
                if any(term in norm_query(str(series)) for term in excluded_series):
                    continue
                if director_name:
                    dir_raw = str(r["director"] or "").strip()
                    dir_parts = [p.strip() for p in re.split(r"[/,、]", dir_raw) if p.strip()]
                    if dir_raw != director_name and director_name not in dir_parts:
                        continue
                if publisher_name and str(r["publisher"] or "") != publisher_name:
                    continue
                if (actor_filter and (bool(fields.get("actors")) or linked_filter.isdisjoint(item_actor_ids.get(iid, ())))
                        and not any(actor_filter.lower() in str(a).lower() for a in actors)):
                    continue
                if exclude_actor_ids.intersection(item_actor_ids.get(iid, ())):
                    continue
                if exclude_tag_names.intersection(str(t).casefold() for t in tags):
                    continue
                if req_tag_names and not all(tn in tags for tn in req_tag_names):
                    continue


                if mosaic_vals:
                    ok_m = False
                    for mv in mosaic_vals:
                        if mv == "NONE" and not sinfo["mosaics"]:
                            ok_m = True
                        elif mv in sinfo["mosaics"]:
                            ok_m = True
                    if not ok_m:
                        continue

                if ctype_vals and str(r["content_type"] or "").upper() not in ctype_vals:
                    continue
                if "LTX" in req_marks_filter or mosaic_vals == ["LTX"]:
                    subtitles = (True if sub_raw in ("1", "true", "yes", "zh", "any") else
                                 False if sub_raw in ("0", "false", "no", "none") else None)
                    if not matches_ltx_edition(
                        sinfo, req_marks_filter, subtitles, online=online_only, stock=stock,
                        folders=folder_scopes_parsed, libraries=tuple(req_lib_keys),
                    ):
                        continue
                elif sub_raw in ("zh", "any") and not (sinfo["has_sub"] or "中字" in compute_marks(sinfo["vtags"], has_external_sub=sinfo["has_sub"])):
                    continue
                elif sub_raw == "none" and not facts_limits and (sinfo["has_sub"] or "中字" in compute_marks(sinfo["vtags"], has_external_sub=sinfo["has_sub"])):
                    continue
                elif sub_raw in ("1", "true", "yes") and not sinfo["has_sub"]:
                    continue
                elif sub_raw in ("0", "false", "no") and sinfo["has_sub"] and not facts_limits:
                    continue
                if multi_raw == "1" and sinfo["count"] < 2:
                    continue
                if multi_raw == "0" and sinfo["count"] != 1:
                    continue

                if not matches_release_year(release, year_from, year_to):
                    continue
                if min_score > 0 and score_val < min_score:
                    continue

                total_cast = len(actors)
                f_cnt = total_cast - m_cnt
                ages_gender = ages[cast_age_gender]

                if female_n and f_cnt not in female_n:
                    continue
                if male_n and m_cnt not in male_n:
                    continue
                if female_min is not None and f_cnt < female_min:
                    continue
                if female_max is not None and f_cnt > female_max:
                    continue
                if male_min is not None and m_cnt < male_min:
                    continue
                if male_max is not None and m_cnt > male_max:
                    continue
                if cast_min is not None and total_cast < cast_min:
                    continue
                if cast_max is not None and total_cast > cast_max:
                    continue
                if cast_age_min is not None or cast_age_max is not None:
                    lo_a = cast_age_min if cast_age_min is not None else 18
                    hi_a = cast_age_max if cast_age_max is not None else 90
                    if not any(lo_a <= a <= hi_a for a in ages_gender):
                        continue

                selected = file_facts.choose(
                    sinfo, facts_limits, "file_duration" if sort_key == "length" else sort_key,
                    marks=req_marks_filter, sub=sub_raw, stock=stock,
                    online=online_only, libs=req_lib_keys, folders=folder_scopes_parsed,
                )
                # Combined badges describe the work, not a playable edition.
                wants_sub = sub_raw in ("zh", "any", "1", "true", "yes")
                if (facts_limits or req_marks_filter or wants_sub or scoped_online) and not selected:
                    continue
                dates = dict(first_source_at=sinfo.get("first_source_at", ""),
                             latest_source_at=sinfo.get("latest_source_at", ""),
                             metadata_updated_at=snap.get("metadata_changes", {}).get(iid, ""))
                if selected and sort_key in ("first_source", "latest_source"):
                    dates[file_facts.SORTS[sort_key]] = selected["first_at" if sort_key == "first_source" else "added_at"]
                matched.append({
                    "fact": selected, "dates": dates,
                    "match_reasons": reasons,
                    "row": r,
                    "actors": actors,
                    "tags": tags,
                    "score": score_val,
                    "sinfo": sinfo,
                    "rel_rank": rel_rank,
                    "female_count": f_cnt,
                    "male_count": m_cnt,
                    "cast_total": total_cast,
                    "age_min": min(ages_gender) if ages_gender else None,
                    "age_max": max(ages_gender) if ages_gender else None,
                    "my_rating": user_ratings_map.get(ck, 0),
                })

        if card_style == "membership":
            # Same predicate as browse. Grouping needs the full set, not one
            # page, decorated cards, or a collapsed representative episode.
            ids = [int(entry["row"]["id"]) for entry in matched]
            return {"items": ids, "total": len(ids)}

        # 5. Deterministic sorting (matching legacy SORTS + search relevance prefix)
        if sort_key == "random":
            import random
            seed = str(params.get("random_seed") or "")[:64]
            if seed:
                random.Random(seed).shuffle(matched)
            else:
                random.shuffle(matched)
        else:
            rev = order == "desc"

            def _sort_val(entry: dict[str, Any]) -> Any:
                r = entry["row"]
                if sort_key in file_facts.SORTS:
                    metric = file_facts.SORTS[sort_key]
                    val = entry["dates"].get(metric) if metric.endswith("_at") else (entry["fact"] or {}).get(metric)
                    return (bool(val) == rev, val or 0)
                if sort_key in ("recent", "created_at"):
                    return str(r["created_at"] or r["updated_at"] or "")
                if sort_key == "updated_at":
                    return str(r["updated_at"] or "")
                if sort_key == "release":
                    return str(r["release_date"] or "")
                if sort_key == "number":
                    return str(r["number"] or "")
                if sort_key == "score":
                    return float(entry["score"])
                if sort_key == "title":
                    return str(r["title"] or "").lower()
                if sort_key == "length":
                    # Only the sort may fall back. A measurement range has
                    # already been checked on a single matching edition.
                    seconds = (entry["fact"] or {}).get("seconds") or max(0, int(r["runtime_sec"] or 0))
                    return (bool(seconds) == rev, seconds)
                if sort_key == "runtime":
                    return int(r["runtime_sec"] or 0)
                if sort_key in ("versions", "file_count"):
                    return int(entry["sinfo"]["count"])
                if sort_key == "rated_at":
                    return rated_at.get(entry["row"]["canonical_key"], "")
                if sort_key == "myrating":
                    return int(entry["my_rating"])
                if sort_key == "cast_age":
                    val = entry["age_max"] if rev else entry["age_min"]
                    return val if val is not None else (-1 if rev else 999)
                return str(r["updated_at"] or "")

            # Primary tie-breaker: id DESC, then primary sort key, then search relevance rank ASC
            matched.sort(key=lambda e: int(e["row"]["id"]), reverse=True)
            matched.sort(key=_sort_val, reverse=rev)
            if tokens:
                matched.sort(key=lambda e: e["rel_rank"])

        series_collapse = str(params.get("series_collapse") or "").strip().lower() in ("1", "true", "yes")
        matched, series_meta_by_ck, collection_info = self._fold_cards(
            matched, user_id, series_collapse,
            series_collapse and not content_types_filter and not q_raw and not ep_group_filter,
            params.get("unfiled") == "1")
        total = len(matched)
        return (matched, total, series_meta_by_ck, collection_info, user_override_fields,
                snap, lazy, facts_limits, req_marks_filter, sub_raw, stock, online_only,
                req_lib_keys, folder_scopes_parsed)

    def _fold_cards(self, matched, user_id, series_collapse, collapse_collections, unfiled):
        series_meta_by_ck: dict[str, dict[str, Any]] = {}
        if series_collapse and matched:
            # Collapse multi-episode AI comic-drama / anime items sharing `episode_group_key` into ONE clean Series Card!
            by_group: dict[str, list[dict[str, Any]]] = {}
            collapsed: list[dict[str, Any]] = []
            seen_groups: set[str] = set()
            for e in matched:
                egk = str(e["row"].get("episode_group_key") or "").strip()
                if egk:
                    by_group.setdefault(egk, []).append(e)
            # Load user watched status for all grouped episodes in one batch
            all_ep_cks = [str(x["row"]["canonical_key"]) for grp in by_group.values() if len(grp) >= 2 for x in grp]
            watched_ep_cks: set[str] = set()
            if all_ep_cks:
                with self.db.user_db() as uconn:
                    for i in range(0, len(all_ep_cks), _SQLITE_IN_BATCH):
                        chunk = all_ep_cks[i : i + _SQLITE_IN_BATCH]
                        ph = ",".join("?" * len(chunk))
                        for hr in uconn.execute(
                            f"SELECT canonical_key FROM history WHERE user_id = ? AND finished = 1 AND canonical_key IN ({ph})",
                            (user_id, *chunk),
                        ).fetchall():
                            watched_ep_cks.add(str(hr["canonical_key"]))

            for e in matched:
                egk = str(e["row"].get("episode_group_key") or "").strip()
                if not egk or len(by_group.get(egk, [])) < 2:
                    collapsed.append(e)
                    continue
                if egk in seen_groups:
                    continue
                seen_groups.add(egk)
                grp = by_group[egk]
                regular_eps = sorted(
                    [x for x in grp if float(x["row"].get("episode_sort_num") or 0.0) >= 0.0],
                    key=lambda x: (float(x["row"].get("episode_sort_num") or 0.0), str(x["row"].get("episode_no") or ""), int(x["row"]["id"])),
                )
                comp_eps = [x for x in grp if float(x["row"].get("episode_sort_num") or 0.0) < 0.0]
                ordered_all = regular_eps + comp_eps
                # Pick best representative cover (prefer first regular episode with poster)
                rep = next((x for x in ordered_all if x["row"].get("poster_path") or x["row"].get("fanart_path")), ordered_all[0])
                watched_n = sum(1 for x in regular_eps if str(x["row"]["canonical_key"]) in watched_ep_cks)
                next_ep = next((x for x in regular_eps if str(x["row"]["canonical_key"]) not in watched_ep_cks), ordered_all[0])
                latest_ep = regular_eps[-1] if regular_eps else ordered_all[-1]
                s_title = (
                    str(rep["row"].get("series_title") or "").strip()
                    or str(rep["row"].get("series") or "").strip()
                    or str(rep["row"].get("title") or "").strip()
                )
                numbers = [str(x["row"].get("episode_no") or "").strip() for x in regular_eps]
                # Only report internal gaps in a single, unambiguous sequence. Never infer the finale.
                gaps = []
                if numbers and all(re.fullmatch(r"[0-9]{1,4}", n) for n in numbers):
                    seen = {int(n) for n in numbers}
                    if len(seen) == len(numbers) and min(seen) > 0:
                        gaps = [n for n in range(min(seen), max(seen)) if n not in seen][:4]
                series_meta_by_ck[str(rep["row"]["canonical_key"])] = {
                    "series_gaps": gaps,
                    "series_numbers": numbers if numbers and len(numbers) <= 3 and all(n.isdecimal() for n in numbers) else [],
                    "is_series_card": True,
                    "series_title": s_title,
                    "episode_count": len(regular_eps) or len(ordered_all),
                    "compilation_count": len(comp_eps),
                    "total_files_in_series": len(ordered_all),
                    "watched_episodes": watched_n,
                    "latest_episode_no": str(latest_ep["row"].get("episode_no") or ""),
                    "next_episode_ck": str(next_ep["row"]["canonical_key"]),
                    "next_episode_no": str(next_ep["row"].get("episode_no") or ""),
                }
                collapsed.append(rep)
            matched = collapsed

        collection_info = {}
        if unfiled or collapse_collections:
            from server.domains.collection_cards import index
            selected = [e["row"]["canonical_key"] for e in matched if e["row"]["content_type"] == "cn_selfie"]
            if selected or unfiled:
                with self.db.catalog_db() as conn:
                    collection_info = index(conn, selected)
                seen_people, result = set(), []
                for entry in matched:
                    info = collection_info.get(entry["row"]["canonical_key"])
                    if unfiled:
                        if info and info["collection_kind"] == "unfiled":
                            result.append(entry)
                        continue
                    if info:
                        if info["collection_id"] in seen_people:
                            continue
                        seen_people.add(info["collection_id"])
                    result.append(entry)
                matched = result
                if unfiled:
                    collection_info = {}

        return matched, series_meta_by_ck, collection_info

    def _ordinary_page(self, params, user_id, allowed, sort, order, limit, offset):
        """Order small projections, then open the owner's view for this page only."""
        simple = {"qmode", "limit", "offset", "sort", "sort_by", "order", "series_collapse",
                  "library_key", "library_id", "libs", "stock", "group_key", "content_type",
                  "content_types", "facet_kind", "facet_name"}
        stock = str(params.get("stock") or "all").strip()
        facet = str(params.get("facet_kind") or "").strip().lower()
        name = str(params.get("facet_name") or "").strip()
        group = str(params.get("group_key") or "").strip()
        if (type(user_id) is not int or user_id < 1
                or sort not in {"recent", "created_at", "updated_at", "release", "number"}
                or stock not in {"all", "owned", "missing"}
                or (facet and facet != "director") or (name and not facet)
                or (group and self.smart_groups is None)
                or any(k not in simple and v not in ("", None) for k, v in params.items())):
            return None
        folded = str(params.get("series_collapse") or "").strip().lower() in ("1", "true", "yes")
        channels = content_type_filter(str(params.get("content_types") or params.get("content_type") or ""))
        version = self._ordered_ver_token(params)
        scope = None if allowed is None else tuple(sorted(allowed))
        options = tuple(sorted((k, repr(v)) for k, v in params.items() if k not in ("offset", "limit")))
        key = (user_id, scope, options)

        def load():
            hidden = (self.smart_groups.get_hidden_item_ids(scope="catalog", active_group_key=group,
                                                           user_id=user_id) if self.smart_groups else set())
            members = None
            if group:
                meta, ids = self.smart_groups.get_group_member_ids(group)
                members = sorted(ids) if meta is not None else []
            with self.db.catalog_for_user(user_id, item_ids=members) as conn:
                conn.execute("BEGIN")
                libraries = list(conn.execute("SELECT id,library_key,provider FROM libraries"))
                if any(lib[2] == "virtual" for lib in libraries):
                    return None
                names = {lib[0]: lib[1] for lib in libraries}
                raw = str(params.get("libs") or "").strip()
                requested = (_parse_str_csv(raw, max_items=12) if raw else
                             [str(params.get("library_key") or params.get("library_id") or "").strip()])
                libs = [names.get(int(s), s) if s.isdigit() else s for s in requested if s]
                clauses, args = [], []
                if members is not None:
                    clauses.append("id IN (SELECT value FROM json_each(?))")
                    args.append(json.dumps(members))
                if hidden:
                    clauses.append("id NOT IN (SELECT value FROM json_each(?))")
                    args.append(json.dumps(sorted(hidden)))
                if allowed is not None:
                    if not allowed or "" in allowed or not set(libs).issubset(allowed):
                        return None
                    # Missing inventory is not a permission grant. Even metadata-only
                    # works need a source reference in the viewer's library scope.
                    if stock != "owned":
                        clauses.append("id IN (SELECT item_id FROM catalog_sources WHERE library_key IN "
                                       "(SELECT value FROM json_each(?)))")
                        args.append(json.dumps(scope))
                for lib in libs:
                    clauses.append("id IN (SELECT item_id FROM catalog_sources WHERE library_key=?)")
                    args.append(lib)
                if stock != "all":
                    owned, values = source_condition(allowed)
                    op = "IN" if stock == "owned" else "NOT IN"
                    clauses.append(f"id {op} (SELECT cs.item_id FROM catalog_sources cs WHERE {owned})")
                    args.extend(values)
                if channels:
                    conn.create_function("in_channel", 1, lambda raw: catalog_content_type(raw) in channels)
                    clauses.append("in_channel(content_type)")
                if facet == "director" and name:
                    # Director overrides are additive, including legacy lists. The
                    # original complete string and each trimmed credit still match.
                    overrides = []
                    for ck, raw in conn.execute(
                            "SELECT canonical_key,fields_json FROM personal.meta_override WHERE user_id=?",
                            (user_id,)):
                        try:
                            value = json.loads(raw or "{}").get("director")
                        except (ValueError, TypeError, AttributeError):
                            continue
                        if (name in value if isinstance(value, list) else name == value):
                            overrides.append(ck)
                    conn.create_function("director_matches", 1, lambda raw: _director_matches(raw, name))
                    clauses.append("((instr(director, ?) > 0 AND director_matches(director)) OR "
                                   "canonical_key IN (SELECT value FROM json_each(?)))")
                    args.extend((name, json.dumps(overrides)))
                where = " WHERE " + " AND ".join(clauses) if clauses else ""
                expr = {"updated_at": "coalesce(updated_at,'')", "release": "coalesce(release_date,'')",
                        "number": "coalesce(number,'')"}.get(sort, "coalesce(nullif(created_at,''),updated_at,'')")
                ordering = " ORDER BY " + expr + (" ASC" if order == "asc" else " DESC") + ",id DESC"
                if not folded:
                    ids = packed_rows(conn, "SELECT id FROM catalog_items" + where + ordering,
                                      args, columns=("id",))
                    ordered = tuple(i for i, in ids)
                    return ordered, {}, {}, libs
                # Preserve the first slot of each visible group. Only actual
                # episode or collection candidates need a dict and card folding.
                sql = ("SELECT id,canonical_key,content_type,episode_group_key,episode_sort_num,episode_no,"
                       "CASE WHEN episode_group_key!='' THEN poster_path END AS poster_path,"
                       "CASE WHEN episode_group_key!='' THEN fanart_path END AS fanart_path,"
                       "CASE WHEN episode_group_key!='' THEN title END AS title,series_title,"
                       "CASE WHEN episode_group_key!='' THEN series END AS series FROM catalog_items")
                columns = ("id", "canonical_key", "content_type", "episode_group_key", "episode_sort_num",
                           "episode_no", "poster_path", "fanart_path", "title", "series_title", "series")
                ordered, seeds, slots = [], [], {}
                for row in _fold_rows(conn, sql + where + ordering, args, columns, collections=not channels):
                    if type(row) is int:
                        ordered.append(row)
                        continue
                    group_key = str(row[3] or "").strip()
                    if group_key or (not channels and row[2] == "cn_selfie"):
                        slots.setdefault(group_key or row[0], len(ordered))
                        seeds.append({"row": dict(zip(columns, row))})
                        ordered.append(None)
                    else:
                        ordered.append(row[0])
                entries, meta, groups = self._fold_cards(seeds, user_id, True, not channels, False)
                for entry in entries:
                    row = entry["row"]
                    slot = str(row["episode_group_key"] or "").strip() or row["id"]
                    ordered[slots[slot]] = row["id"]
                return tuple(i for i in ordered if i is not None), meta, groups, libs

        page_order = self._folded_ids.get_or_create(key, load, version=version, shared=True)
        if page_order is None:
            return None
        ordered, series, collections, libs = page_order
        ids = list(ordered[offset:offset + limit])
        # Limiting the outer SELECT alone does not limit the UNION over
        # personal cast. Bind both branches to the exact requested IDs.
        cast_version = self.db.version("actors", "personal_cast", "personal_works", "users")
        with self.db.catalog_for_user(user_id, item_ids=ids) as conn:
            conn.execute("BEGIN")
            cast = self._card_cast.get_or_create(
                (user_id, scope), lambda: self._read_card_cast(conn), version=cast_version, shared=True)
            snap = self._load_snapshot(connection=conn, focus=ids, allowed=allowed, lazy=True, card_cast=cast)
        by_id = {r["id"]: r for r in snap["rows"]}
        if len(by_id) != len(ids) or self._ordered_ver_token(params) != version:
            self._folded_ids.discard_version(key, version)
            return None
        items = []
        for iid in ids:
            slot = snap["src_info"].get(iid) or dict(libs=set(), base_libs=set(), lib_rels=[], max_duration=0,
                                                     count=0, online=False, vtags=set(), has_sub=False, mosaics=set())
            items.append({"row": by_id[iid], "sinfo": slot})
        return (items, len(ordered), series, collections, {}, snap, True, file_facts.bounds(params),
                [], "", stock, False, libs, [])

    def _query_items_uncached(
        self,
        params: dict[str, Any],
        *,
        user_id: int = 1,
        exclude_director: str = "",
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        card_style: str = "compat",  # "compat" | "v1"
        allowed_library_keys: set[str] | None = None,
        snapshot: dict | None = None,
    ) -> dict[str, Any]:
        """Execute unified multi-dimensional catalog query across catalog.db + user.db."""
        q_raw = str(params.get("q") or params.get("search") or "").strip()
        q_norm = norm_query(q_raw) if q_raw else ""
        qmode = "or" if str(params.get("qmode") or "and").lower() == "or" else "and"
        sort_key = str(params.get("sort") or params.get("sort_by") or "recent").strip().lower()
        if sort_key not in CORE_SORTS:
            sort_key = "recent"
        default_order = CORE_SORTS[sort_key][1]
        order = str(params.get("order") or default_order).strip().lower()
        order = "asc" if order == "asc" else "desc"
        cast_age_gender = "male" if str(params.get("cast_age_gender") or "female").lower() == "male" else "female"

        try:
            limit = max(1, min(int(params.get("limit") or 40), 200))
            offset = max(0, int(params.get("offset") or 0))
        except (TypeError, ValueError) as exc:
            raise BadFilterError("limit/offset 必须为整数") from exc

        def build_ordered():
            return self._build_ordered(
                params, user_id=user_id, exclude_director=exclude_director, card_style=card_style,
                allowed_library_keys=allowed_library_keys, snapshot=snapshot, q_raw=q_raw, q_norm=q_norm,
                qmode=qmode, sort_key=sort_key, order=order, cast_age_gender=cast_age_gender,
                limit=limit, offset=offset)

        can_cache = (snapshot is None and card_style != "membership"
                     and not (sort_key == "random" and not params.get("random_seed"))
                     and not any(params.get(k) for k in ("visual_terms", "exclude_visual_terms", "has_visual")))
        direct = None
        if can_cache and not exclude_director:
            direct = self._ordinary_page(params, user_id, allowed_library_keys, sort_key, order, limit, offset)
        if direct is not None:
            result = direct
        elif can_cache:
            libs = None if allowed_library_keys is None else tuple(sorted(allowed_library_keys))
            options = tuple(sorted((k, repr(v)) for k, v in params.items() if k not in ("offset", "limit")))
            key = (user_id, card_style, libs, exclude_director, options)
            result = self._ordered.get_or_create(key, build_ordered, version=self._ordered_ver_token(params), shared=True)
        else:
            result = build_ordered()
        if isinstance(result, dict):
            return {**result, "offset": offset, "limit": limit}
        (matched, total, series_meta_by_ck, collection_info, user_override_fields,
         snap, lazy, facts_limits, req_marks_filter, sub_raw, stock, online_only,
         req_lib_keys, folder_scopes_parsed) = result
        # Page entries are request-local; lazy hydration must not mutate cached entries.
        page = matched if direct is not None else [dict(entry) for entry in matched[offset : offset + limit]]
        page_cks = [str(e["row"]["canonical_key"]) for e in page]
        overrides = self.load_overrides_map(page_cks, user_id=user_id)
        if direct is not None:
            user_override_fields = {k: v["fields"] for k, v in overrides.items() if isinstance(v["fields"], dict)}

        if lazy:
            for e in page:
                r, sinfo = e["row"], e["sinfo"]
                snap["hydrate_row"](r)
                snap["hydrate_sources"](sinfo)
                e["actors"], e["tags"], e["male_count"], _ = _cast_and_tags(
                    r, user_override_fields.get(r["canonical_key"], {}), snap["actor_by_name"])
                e["score"] = r["_score"]
                e["cast_total"] = len(e["actors"])
                e["female_count"] = e["cast_total"] - e["male_count"]
                e["fact"] = file_facts.choose(sinfo, facts_limits, sort_key, marks=req_marks_filter,
                    sub=sub_raw, stock=stock, online=online_only, libs=req_lib_keys, folders=folder_scopes_parsed)
                e["dates"] = dict(first_source_at=sinfo.get("first_source_at", ""),
                                  latest_source_at=sinfo.get("latest_source_at", ""),
                                  metadata_updated_at=snap["metadata_changes"].get(r["id"], ""))

        # 6. Enrich page cards with overrides, cover_override, temp_cover, marks, collections, history progress (P1-8)
        coll_map: dict[str, list[int]] = {}
        hist_map: dict[str, dict[str, Any]] = {}
        cover_ov_map: dict[str, tuple[str, str, str]] = {}
        temp_cov_map: dict[str, str] = {}
        rated_at = {}
        if page_cks:
            with self.db.user_db() as uconn:
                for i in range(0, len(page_cks), _SQLITE_IN_BATCH):
                    chunk = page_cks[i : i + _SQLITE_IN_BATCH]
                    ph = ",".join("?" * len(chunk))
                    ratings = {str(r["canonical_key"]): (int(r["score"]), str(r["updated_at"] or ""))
                               for r in uconn.execute(
                                   f"SELECT canonical_key, score, updated_at FROM user_ratings WHERE user_id = ? AND canonical_key IN ({ph})",
                                   (user_id, *chunk))}
                    for e in page:
                        ck = str(e["row"]["canonical_key"])
                        if ck in chunk:
                            e["my_rating"], rated_at[ck] = ratings.get(ck, (0, ""))
                    for cr in uconn.execute(
                        f"SELECT DISTINCT canonical_key, collection_id FROM collection_items "
                        f"WHERE user_id = ? AND canonical_key IN ({ph})",
                        (user_id, *chunk),
                    ):
                        coll_map.setdefault(str(cr["canonical_key"]), []).append(int(cr["collection_id"]))
                    for hr in uconn.execute(
                        f"SELECT canonical_key, position, duration, finished FROM history "
                        f"WHERE user_id = ? AND canonical_key IN ({ph})",
                        (user_id, *chunk),
                    ):
                        hist_map[str(hr["canonical_key"])] = dict(hr)
                    for cvr in uconn.execute(
                        f"SELECT key, url, wide, updated_at FROM cover_override "
                        f"WHERE user_id = ? AND kind IN ('film', 'item') AND key IN ({ph})",
                        (user_id, *chunk),
                    ):
                        cover_ov_map[str(cvr["key"])] = (
                            str(cvr["url"] or ""),
                            str(cvr["wide"] or ""),
                            str(cvr["updated_at"] or ""),
                        )
                    for tcr in uconn.execute(
                        f"SELECT canonical_key, updated_at FROM temp_cover "
                        f"WHERE user_id IN (?, 1) AND ready = 1 AND canonical_key IN ({ph}) "
                        f"ORDER BY CASE WHEN user_id = ? THEN 1 ELSE 0 END ASC",
                        (user_id, *chunk, user_id),
                    ):
                        temp_cov_map[str(tcr["canonical_key"])] = str(tcr["updated_at"] or "")

        stills = cached_stills(self.db, [
            int(r["id"]) for e in page if (r := e["row"]).get("has_stills")
            and not (r["poster_path"] or r["fanart_path"] or r["canonical_key"] in temp_cov_map)
            and r["content_type"] in {"cn", "cn_selfie", "cn_studio", "comic_3d"}
        ])
        from server.domains.library_art import resolve_fallback_covers

        missing_for_fb = [
            {
                "canonical_key": str(e["row"]["canonical_key"]),
                "series": str(e["row"]["series"] or ""),
                "actors": list(e["actors"]),
                "content_type": str(e["row"].get("content_type") or ""),
            }
            for e in page
            if not (
                cover_ov_map.get(str(e["row"]["canonical_key"]))
                or e["row"]["poster_path"]
                or e["row"]["fanart_path"]
                or str(e["row"]["canonical_key"]) in temp_cov_map
                or int(e["row"]["id"]) in stills
            )
        ]
        fallback_covers = resolve_fallback_covers(
            self.db,
            missing_for_fb,
            user_id=user_id,
            sign_fn=sign_fn,
            pub_url_fn=self._pub_url,
        ) if missing_for_fb else {}
        items_out: list[dict[str, Any]] = []
        for e in page:
            r = e["row"]
            iid = int(r["id"])
            ck = str(r["canonical_key"])
            sinfo = e["sinfo"]
            marks = compute_marks(sinfo["vtags"], has_external_sub=sinfo["has_sub"])
            from server.media.thumbs import revised_urls
            urls = revised_urls(sign_fn(iid), r) if sign_fn else {}
            h = hist_map.get(ck)
            # P1-8 cover priority: cover_override > meta_override.cover > poster_path > temp_cover > series/creator fallback
            cov_ov = cover_ov_map.get(ck)
            cover_fb_kind = ""
            if cov_ov and cov_ov[0]:
                cv_tag = re.sub(r"[^0-9]", "", cov_ov[2])[-10:]
                poster_url = self._pub_url(cov_ov[0], cache_v=cv_tag)
                fanart_url = self._pub_url(cov_ov[1] or cov_ov[0], cache_v=cv_tag)
            elif (r["poster_path"] or "").startswith("/api/v1/pool/art/"):
                # Caller-specific works do not exist on the shared thumbnail endpoint.
                poster_url = r["poster_path"]
                fanart_url = urls.get("thumb_orig", "") if r["fanart_path"] else ""
            elif r["poster_path"] or r["fanart_path"]:
                poster_url = urls.get("thumb_md", "")
                fanart_url = urls.get("thumb_orig", "") if r["fanart_path"] else ""
            elif ck in temp_cov_map:
                tc_tag = re.sub(r"[^0-9]", "", temp_cov_map[ck])[-10:]
                poster_url = self._pub_url(f"/api/v1/media/tempcover/{ck}.jpg", cache_v=tc_tag)
                fanart_url = urls.get("thumb_orig", "") if r["fanart_path"] else poster_url
            elif ck in fallback_covers:
                poster_url, cover_fb_kind = fallback_covers[ck]
                fanart_url = urls.get("thumb_orig", "") if r["fanart_path"] else poster_url
            else:
                poster_url = ""
                fanart_url = urls.get("thumb_orig", "") if r["fanart_path"] else ""

            if card_style == "v1":
                card: dict[str, Any] = {
                    "id": iid,
                    "canonical_key": ck,
                    "number": r["number"] or ck,
                    "title": r["title"] or "",
                    "original_title": r["original_title"] or "",
                    "actors": list(e["actors"]),
                    "tags": list(e["tags"]),
                    "studio": r["studio"] or "",
                    "series": r["series"] or "",
                    "release_date": r["release_date"] or "",
                    "runtime_sec": int(r["runtime_sec"] or sinfo.get("max_duration") or 0),
                    "content_type": catalog_content_type(r.get("content_type")),
                    "media_orientation": str(r.get("media_orientation") or ""),
                    "episode_group_key": str(r.get("episode_group_key") or ""),
                    "episode_no": str(r.get("episode_no") or ""),
                    "series_title": str(r.get("series_title") or r.get("series") or ""),
                    "episode_sort_num": float(r.get("episode_sort_num") or 0.0),
                    **(series_meta_by_ck.get(ck) or {}),
                    **(collection_info.get(ck) or {}),
                    "has_metadata": bool(r.get("has_metadata")) or bool(r.get("plot") or r.get("studio") or r.get("release_date")),
                    "scores": json.loads(r["scores_json"] or "{}"),
                    "score": e["score"],
                    "is_non_standard": bool(r["is_non_standard"]),
                    "marks": marks,
                    "versions": sinfo["count"],
                    "my_rating": e["my_rating"],
                    "collection_ids": sorted(set(coll_map.get(ck, []))),
                    "female_count": e["female_count"],
                    "male_count": e["male_count"],
                    "cast_total": e["cast_total"],
                    "poster": poster_url,
                    "fanart": fanart_url,
                    **({"cover_fallback": cover_fb_kind} if cover_fb_kind else {}),
                    "urls": urls,
                    "updated_at": r["updated_at"] or "",
                }
            else:
                card = {
                    "id": iid,
                    "canonical_key": ck,
                    "number": r["number"] or ck,
                    "title": r["title"] or "",
                    "plot": r["plot"] or "",
                    "actors": list(e["actors"][:8]),
                    "tags": list(e["tags"][:12]),
                    "studio": r["studio"] or "",
                    "series": r["series"] or "",
                    "release": r["release_date"] or "",
                    "runtime": int(r["runtime_sec"] or 0),
                    "runtime_sec": int(r["runtime_sec"] or 0),
                    "content_type": r["content_type"] or "",
                    "score": e["score"],
                    "poster": poster_url,
                    "fanart": fanart_url,
                    **({"cover_fallback": cover_fb_kind} if cover_fb_kind else {}),
                    "updated_at": r["updated_at"] or "",
                    "marks": marks,
                    "versions": sinfo["count"],
                    "my_rating": e["my_rating"],
                    "collection_ids": sorted(set(coll_map.get(ck, []))),
                    "position": round(float(h["position"]), 1) if h else 0.0,
                    "duration": round(float(h["duration"]), 1) if h else 0.0,
                    "female_count": e["female_count"],
                    "male_count": e["male_count"],
                    "cast_total": e["cast_total"],
                }
            card.update(e["dates"], file_fact=e["fact"])
            if sort_key == "length" and not (e["fact"] or {}).get("seconds"):
                card["catalog_length_sec"] = max(0, int(r["runtime_sec"] or 0))
            card["source_count"] = sinfo["count"]
            card["is_online"] = bool(sinfo["online"])
            card["has_metadata"] = bool(r.get("has_metadata") or r.get("plot") or r.get("studio") or r.get("release_date"))
            if e["my_rating"]:
                card["rated_at"] = rated_at.get(ck, "")
            self.apply_overrides_to_card(card, overrides.get(ck))
            if cov_ov and cov_ov[0]:
                # cover_override takes highest precedence per P1-8
                cv_tag = re.sub(r"[^0-9]", "", cov_ov[2])[-10:]
                card["poster"] = self._pub_url(cov_ov[0], cache_v=cv_tag)
                card["fanart"] = self._pub_url(cov_ov[1] or cov_ov[0], cache_v=cv_tag)
                card["poster_is_custom"] = True
            kinds = sinfo.get("kinds") or set()
            mounted_only = kinds == {"remote"} and "mounted_bytes" in sinfo
            size = sinfo.get("mounted_bytes", 0) if sinfo["count"] == 1 else 0
            if not (card.get("poster") or card.get("fanart")) and iid in stills:
                card["poster"] = card["fanart"] = self._pub_url(stills[iid])
            if (card["content_type"] == "cn_selfie" and not locked_title(r["locked_fields_json"])
                    and not (overrides.get(ck, {}).get("fields") or {}).get("title")):
                card["title"] = presentation_title(card["title"], card["actors"]) or card["title"]
            if hint := cover_hint(card, cloud=mounted_only, size=size):
                card["cover_hint"] = hint
            from server.media.live_portrait import get_live_cover_path, poster_revision

            _assets_dir = self.db.db_dir.parent / "assets"
            lc_p = get_live_cover_path(_assets_dir, iid, wide=False)
            lc_w = get_live_cover_path(_assets_dir, iid, wide=True)
            if lc_p:
                card["live_cover"] = self._pub_url(
                    f"/api/user/items/{iid}/live-cover",
                    cache_v=poster_revision(lc_p),
                )
            if lc_w:
                card["live_cover_wide"] = self._pub_url(
                    f"/api/user/items/{iid}/live-cover?variant=wide",
                    cache_v=str(int(lc_w.stat().st_mtime)),
                )
            if e.get("match_reasons"):
                card["match_reasons"] = list(e["match_reasons"])
            items_out.append(card)

        unowned = [int(c["id"]) for c in items_out if c["source_count"] == 0]
        if unowned:
            with self.db.catalog_for_user(user_id, item_ids=unowned) as conn:
                attach_origins(conn, items_out)

        return {
            "items": items_out,
            "total": total,
            "offset": offset,
            "limit": limit,
            "sort": sort_key,
            "order": order,
            "cast_age_gender": cast_age_gender,
            "qmode": qmode,
            "q_norm": q_norm,
        }
