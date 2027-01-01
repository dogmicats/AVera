"""M3.5c Search Intelligence, Full 14-Report Watch Statistics Engine, Tier List Engine, Storage, Cast & Ops.

Inherits exact formulas from legacy `amane-user/api/{search,stats,tier,storage,cast,misc}.py` and
`core/{logic,storage}.py`, centered on AVera's `canonical_key` dual-DB schema.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import secrets
import shutil
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable

from server.config import FINISH_RATIO, VERSION
from server.db.connection import DatabaseManager, utc_now_iso
from server.db.text_norm import DATA_DIR as _DATA_DIR, norm_query
from server.domains import storage_usage as storage
from server.domains.discovery import stable_facet_id
from server.domains.query_builder import UnifiedQueryBuilder, _best_score_of
from server.domains.keyword import words

STATS_VERSION = 2
STATS_KEEP_DAYS = 730
STATS_JUMP_SECS = 1800.0
STATS_HEAT_BUCKETS = 20
STATS_OPEN_SECS = 60.0
STATS_DROP_DAYS = 7

TIER_VERSION = 1
TIER_SLOTS: tuple[tuple[int, str], ...] = ((5, "夯"), (4, "顶级"), (3, "人上人"), (2, "NPC"), (1, "拉完了"))
TIER_KINDS = ("film", "actor", "director", "studio", "tag", "series")
TIER_KIND_CN = {"film": "影片", "actor": "演员", "director": "导演", "studio": "片商", "tag": "标签", "series": "系列"}

SEARCH_HISTORY_KEEP = 30
_MISS_KEEP = 200
_NUMBER_LIKE_RE = re.compile(r"^(?:[a-z]{1,8}-?\d{2,6}|\d{3,})$", re.I)
_BRAND_TAG_RE = re.compile(r"^(?:dmm|fanza|jav|mgstage|sod|prestige|moodyz|ideapocket)$", re.I)
_ASCII_BRAND_RE = re.compile(r"^[A-Za-z0-9_.\-& ]{3,}$")
_LOWER4_RE = re.compile(r"[a-z]{4,}")


def looks_like_number(raw: str) -> bool:
    s = re.sub(r"[\s_]+", "", raw or "")
    return bool(_NUMBER_LIKE_RE.match(s))


def _load_tsv_dict(filename: str) -> list[list[str]]:
    p = _DATA_DIR / filename
    if not p.is_file():
        return []
    rows: list[list[str]] = []
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        ln = line.strip()
        if not ln or ln.startswith("#"):
            continue
        rows.append(ln.split("\t"))
    return rows


def _stats_confidence(films: int, days: int) -> str:
    if films >= 3 and days >= 7:
        return "full"
    if films > 0:
        return "sparse"
    return "estimate"


def _stats_env(
    ok: bool,
    confidence: str,
    data: dict[str, Any],
    *,
    reason: str = "",
    date_from: str | None = None,
    date_to: str | None = None,
    scope: str = "real",
    include_range: bool = True,
) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": ok, "version": STATS_VERSION, "confidence": confidence, "data": data}
    if include_range:
        out["range"] = {"from": date_from, "to": date_to}
        out["scope"] = scope
    if not ok and reason:
        out["reason"] = reason
    return out


def _clean_date(raw: str) -> str | None:
    s = (raw or "").strip()[:10]
    if len(s) == 10:
        try:
            dt.date.fromisoformat(s)
            return s
        except ValueError:
            return None
    return None


def _date_range(date_from: str = "", date_to: str = "") -> tuple[str | None, str | None]:
    f = _clean_date(date_from)
    t = _clean_date(date_to)
    if f and t and f > t:
        f, t = t, f
    return f, t


def _longest_streak(sorted_dates: list[str]) -> tuple[int, int]:
    """Return `(current_streak, longest_streak)` from sorted unique ISO dates."""
    if not sorted_dates:
        return 0, 0
    parsed = [dt.date.fromisoformat(d) for d in sorted_dates]
    longest = 1
    run = 1
    for i in range(1, len(parsed)):
        if (parsed[i] - parsed[i - 1]).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1
    today = dt.date.today()
    current = run if (today - parsed[-1]).days <= 1 else 0
    return current, longest


class SearchStatsTierService:
    """Unified M3.5c domain service for search intelligence, watch stats, tier lists, storage & cast ops."""

    def __init__(self, db: DatabaseManager, assets_dir: Path, backups_dir: Path, play_cache: Any = None) -> None:
        self.db = db
        self.assets_dir = Path(assets_dir)
        self.backups_dir = Path(backups_dir)
        self.play_cache = play_cache
        self._storage_lock = threading.RLock()
        # Readers of the last completed report must never wait for directory walks.
        self._storage_state = threading.Lock()
        self._storage_refreshing = False
        self._storage_failed_until = 0.0
        self._storage_cache_at = float("-inf")
        self._storage_cache_val = storage.load_report(self.db.db_dir)
        self._stats_rebuild_lock = threading.Lock()
        self._pinyin_map: dict[str, tuple[str, str]] = {}
        self._builtin_aliases: list[tuple[str, str, str]] = []
        self.image_url_fn: Callable[[str], str] | None = None
        self.query_builder: UnifiedQueryBuilder | None = None
        self._suggest_sig: dict[bool, tuple[Any, ...]] = {}
        self._suggest_cache: dict[bool, dict[str, Any]] = {}
        self._load_dictionaries()

    def _pub_url(self, raw: str) -> str:
        s = (raw or "").strip()
        if not s:
            return ""
        return str(self.image_url_fn(s)) if callable(self.image_url_fn) else s

    def _suggest_snapshot(self, *, include_films: bool = True) -> dict[str, Any]:
        """P2-1: Version-stamped lightweight suggest index avoiding repeated full-table SQL scans."""
        with self.db.catalog_db() as cconn:
            sig = self.db.version("catalog_items", "catalog_sources", "actors", "item_actors")
            if self._suggest_sig.get(include_films) == sig:
                return self._suggest_cache[include_films]

            item_libs: dict[int, set[str]] = {}
            for sr in cconn.execute("SELECT item_id, library_key FROM catalog_sources").fetchall():
                item_libs.setdefault(int(sr["item_id"]), set()).add(str(sr["library_key"] or ""))

            films: list[dict[str, Any]] = []
            entities: list[dict[str, Any]] = []
            counts_by_kind: dict[str, Counter[str]] = {
                "actor": Counter(),
                "tag": Counter(),
                "series": Counter(),
                "studio": Counter(),
                "director": Counter(),
            }
            for r in cconn.execute(
                "SELECT id, canonical_key, number, title, original_title, release_date, poster_path, "
                "actors_json, tags_json, series, studio, director "
                "FROM catalog_items ORDER BY release_date DESC, id DESC"
            ).fetchall():
                iid = int(r["id"])
                acts = [str(a) for a in json.loads(r["actors_json"] or "[]") if a]
                tags = [str(t) for t in json.loads(r["tags_json"] or "[]") if t]
                for a in acts:
                    counts_by_kind["actor"][a] += 1
                for t in tags:
                    counts_by_kind["tag"][t] += 1
                for col in ("series", "studio", "director"):
                    v = str(r[col] or "").strip()
                    if v:
                        counts_by_kind[col][v] += 1
                if not include_films:
                    entities.append({"id": iid, "actors": acts, "tags": tags,
                                     "series": str(r["series"] or "").strip(),
                                     "studio": str(r["studio"] or "").strip(),
                                     "director": str(r["director"] or "").strip(),
                                     "libs": item_libs.get(iid, set())})
                if include_films:
                    num_u = str(r["number"] or "").upper()
                    films.append({
                        "id": iid,
                        "canonical_key": str(r["canonical_key"]),
                        "number": str(r["number"] or r["canonical_key"]),
                        "num_c": num_u.replace("-", ""),
                        "title": str(r["title"] or ""),
                        "title_l": norm_query(f"{r['title'] or ''} {r['original_title'] or ''}"),
                        "actors": acts,
                        "tags": tags,
                        "series": str(r["series"] or "").strip(),
                        "studio": str(r["studio"] or "").strip(),
                        "director": str(r["director"] or "").strip(),
                        "actors_l": norm_query(" ".join(acts)).lower(),
                        "series_l": norm_query(str(r["series"] or "")).lower(),
                        "studio_l": norm_query(str(r["studio"] or "")).lower(),
                        "tags_l": norm_query(" ".join(tags)).lower(),
                        "release": str(r["release_date"] or ""),
                        "has_poster": bool(r["poster_path"]),
                        "libs": item_libs.get(iid, set()),
                    })
            # P1-11 + Alias Indexing: Real actors primary key, gender, avatar_path & aliases_json map
            actors_by_name: dict[str, dict[str, Any]] = {}
            actor_aliases_index: list[tuple[str, str, str]] = []  # (raw_alias, norm_alias_low, canonical_name)
            for ar in cconn.execute("SELECT id, canonical_name, gender, avatar_path, aliases_json FROM actors").fetchall():
                cname = str(ar["canonical_name"])
                try:
                    als = [str(x).strip() for x in json.loads(ar["aliases_json"] or "[]") if str(x).strip()]
                except Exception:
                    als = []
                actors_by_name[cname] = {
                    "id": int(ar["id"]),
                    "gender": str(ar["gender"] or ""),
                    "avatar_path": str(ar["avatar_path"] or ""),
                    "aliases": als,
                }
                for al in als:
                    al_low = norm_query(al).lower()
                    if al_low and al_low != norm_query(cname).lower():
                        actor_aliases_index.append((al, al_low, cname))
        snap = {
            "films": films,
            "entities": entities,
            "counts": counts_by_kind,
            "actors_by_name": actors_by_name,
            "actor_aliases_index": actor_aliases_index,
        }
        self._suggest_cache[include_films] = snap
        self._suggest_sig[include_films] = sig
        return snap

    def _load_dictionaries(self) -> None:
        for cols in _load_tsv_dict("pinyin.tsv"):
            if len(cols) >= 3:
                self._pinyin_map[cols[0]] = (cols[1].lower(), cols[2].lower())
        for cols in _load_tsv_dict("alias.tsv"):
            if len(cols) >= 3:
                self._builtin_aliases.append((cols[0].strip(), cols[1].strip(), cols[2].strip()))

    def _name_sig(self, name: str) -> tuple[str, str]:
        inits: list[str] = []
        fulls: list[str] = []
        for ch in name:
            if ch in self._pinyin_map:
                i, f = self._pinyin_map[ch]
                inits.append(i)
                fulls.append(f)
            elif ch.isascii() and ch.isalnum():
                lo = ch.lower()
                inits.append(lo)
                fulls.append(lo)
        return "".join(inits), "".join(fulls)

    # ==================================================================
    # 1. Search Intelligence (suggest / history / aliases / misses / expand / reindex / names-check)
    # ==================================================================

    def reindex_pinyin(self, *, user_id: int = 1) -> dict[str, Any]:
        t0 = time.perf_counter()
        entries: dict[tuple[str, str], tuple[str, str]] = {}
        variants: list[tuple[str, str, str]] = []

        with self.db.catalog_db() as cconn:
            for r in cconn.execute("SELECT canonical_name, aliases_json FROM actors"):
                nm = str(r["canonical_name"]).strip()
                if nm:
                    entries[("actor", nm)] = self._name_sig(nm)
                    try:
                        als = json.loads(r["aliases_json"] or "[]")
                    except Exception:
                        als = []
                    for al in als:
                        al_s = str(al or "").strip()
                        if al_s and al_s != nm:
                            variants.append((norm_query(al_s), "actor", nm))
                            entries.setdefault(("actor", al_s), self._name_sig(al_s))
            for r in cconn.execute("SELECT tags_json, series FROM catalog_items"):
                for t in json.loads(r["tags_json"] or "[]"):
                    tn = str(t).strip()
                    if tn:
                        entries[("tag", tn)] = self._name_sig(tn)
                sn = str(r["series"] or "").strip()
                if sn:
                    entries[("series", sn)] = self._name_sig(sn)

        for (kind, nm) in list(entries.keys()):
            if kind == "series" and len(nm) > 12:
                continue
            folded = norm_query(nm)
            if folded and folded != nm:
                variants.append((folded, kind, nm))

        with self.db.user_db() as uconn:
            uconn.execute("DELETE FROM name_pinyin")
            uconn.executemany(
                "INSERT OR REPLACE INTO name_pinyin(kind, name, initials, pinyin) VALUES(?,?,?,?)",
                [(k, nm, sig[0], sig[1]) for (k, nm), sig in entries.items()],
            )
            uconn.execute("DELETE FROM name_variant WHERE user_id = ?", (user_id,))
            uconn.executemany(
                "INSERT OR IGNORE INTO name_variant(user_id, alias, kind, target) VALUES(?,?,?,?)",
                [(user_id, a, k, t) for a, k, t in variants],
            )
        ms = int((time.perf_counter() - t0) * 1000)
        return {"ok": True, "count": len(entries), "variant": len(variants), "ms": ms}

    def reindex_status(self) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            names_n = int(uconn.execute("SELECT COUNT(*) FROM name_pinyin").fetchone()[0])
        return {
            "ok": True,
            "tables": {"t2s": len(_load_tsv_dict("t2s.tsv")), "pinyin": len(self._pinyin_map), "alias": len(self._builtin_aliases)},
            "names": names_n,
            "stale": names_n == 0,
            "src_sig": f"dict:{len(self._pinyin_map)}",
            "stored_sig": f"names:{names_n}",
            "qmode": "and|or（browse 的 qmode 参数）",
        }

    def suggest(
        self,
        q: str,
        *,
        types: list[str] | None = None,
        per: int = 6,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        raw = (q or "").strip()
        if not raw:
            return {"items": [], "q": "", "types": [], "supported": ["film", "actor", "director", "tag", "series", "studio"]}
        kinds = [t for t in (types or ["film"]) if t in ("film", "actor", "director", "tag", "series", "studio")] or ["film"]
        per_n = max(1, min(20, int(per or 6)))
        q_norm = norm_query(raw)
        q_low = q_norm.lower()
        compact = re.sub(r"[\s\-_/]+", "", q_norm).upper()

        # Resolve aliases & pinyin
        alias_targets: list[tuple[str, str, str]] = []
        with self.db.user_db() as uconn:
            for r in uconn.execute(
                "SELECT alias, kind, target FROM search_alias WHERE user_id = ? AND LOWER(alias) = ?",
                (user_id, q_low),
            ):
                alias_targets.append((str(r["alias"]), str(r["kind"]), str(r["target"])))
            py_names: list[str] = []
            if q_low.isascii() and q_low.isalpha() and 2 <= len(q_low) <= 20:
                pat = f"{q_low}%" if len(q_low) == 2 else f"%{q_low}%"
                for r in uconn.execute(
                    "SELECT name FROM name_pinyin WHERE initials LIKE ? OR pinyin LIKE ? LIMIT 6",
                    (pat, pat),
                ):
                    py_names.append(str(r["name"]))
        for a, k, t in self._builtin_aliases:
            if a.lower() == q_low:
                alias_targets.append((a, k, t))

        items_out: list[dict[str, Any]] = []
        totals: dict[str, int] = {}

        snap = self._suggest_snapshot(include_films="film" in kinds)
        actors_by_name = snap["actors_by_name"]
        # Automatically expand actors.aliases_json (both exact match and substring fuzzy match!)
        seen_actor_alias: set[str] = {t for _, k, t in alias_targets if k == "actor"}
        for raw_al, al_low, cname in snap.get("actor_aliases_index") or []:
            if al_low == q_low and cname not in seen_actor_alias:
                alias_targets.append((raw_al, "actor", cname))
                seen_actor_alias.add(cname)
        if len(q_low) >= 1:
            for raw_al, al_low, cname in snap.get("actor_aliases_index") or []:
                if cname in seen_actor_alias:
                    continue
                if q_low in al_low:
                    alias_targets.append((raw_al, "actor", cname))
                    seen_actor_alias.add(cname)
                    if len(seen_actor_alias) >= 16:
                        break
        private_hidden_ids = (
            self.smart_groups.get_hidden_item_ids(scope="catalog", user_id=user_id)
            if getattr(self, "smart_groups", None) is not None
            else set()
        )
        if allowed_library_keys is None and not private_hidden_ids:
            all_films = snap["films"]
            counts_by_kind = snap["counts"]
        else:
            all_films = [
                f for f in (snap["films"] if "film" in kinds else snap["entities"])
                if f["id"] not in private_hidden_ids
                and (allowed_library_keys is None or (f.get("libs") and (f["libs"] & allowed_library_keys)))
            ]
            counts_by_kind = {
                "actor": Counter(),
                "tag": Counter(),
                "series": Counter(),
                "studio": Counter(),
                "director": Counter(),
            }
            for f in all_films:
                for a in f.get("actors") or []:
                    counts_by_kind["actor"][a] += 1
                for t in f.get("tags") or []:
                    counts_by_kind["tag"][t] += 1
                for col in ("series", "studio", "director"):
                    v = f.get(col) or ""
                    if v:
                        counts_by_kind[col][v] += 1

        # The preview and Enter share an intersection and visibility scope.
        # Never cap the pool for one actor before checking the second word.
        if "film" in kinds and self.query_builder and (len(words(raw)) > 1 or
                                                      re.search(r"[a-zA-Z][-_]\d", raw)):
            from server.domains.query_builder import BadFilterError
            try:
                page = self.query_builder.query_items(
                    {"q": raw, "limit": 14 if kinds == ["film"] else 10}, user_id=user_id,
                    allowed_library_keys=allowed_library_keys, sign_fn=sign_fn,
                )
            except BadFilterError:
                page = {"items": [], "total": 0}
            totals["film"] = page["total"]
            for f in page["items"]:
                items_out.append({k: f.get(k) for k in ("id", "canonical_key", "number", "title", "release", "poster")}
                                 | {"type": "film", "tier": 1, "match_reasons": f.get("match_reasons", [])})
        elif "film" in kinds:
            film_lim = 14 if kinds == ["film"] else 10
            seen_ids: set[int] = set()
            film_hits: list[dict[str, Any]] = []
            alias_kw = [t.lower() for _, _, t in alias_targets] + [p.lower() for p in py_names]

            for tier in (1, 2, 3):
                for f in all_films:
                    iid = f["id"]
                    if iid in seen_ids:
                        continue
                    hit = False
                    if tier == 1:
                        hit = (bool(compact) and f["num_c"].startswith(compact)) or f["title_l"].startswith(q_low)
                    elif tier == 2:
                        hit = (bool(compact) and compact in f["num_c"]) or (q_low in f["title_l"]) or (q_low in f["actors_l"])
                    else:
                        hit = (
                            q_low in f["series_l"]
                            or q_low in f["studio_l"]
                            or q_low in f["tags_l"]
                            or any(ak in f"{f['title_l']} {f['actors_l']} {f['tags_l']} {f['series_l']}" for ak in alias_kw)
                        )
                    if hit:
                        seen_ids.add(iid)
                        urls = sign_fn(iid) if sign_fn else {}
                        film_hits.append({
                            "id": iid,
                            "canonical_key": f["canonical_key"],
                            "number": f["number"],
                            "title": f["title"],
                            "release": f["release"],
                            "poster": urls.get("thumb_sm", "") if f["has_poster"] else "",
                            "tier": tier,
                            "type": "film",
                        })
                        if len(film_hits) >= film_lim:
                            break
                if len(film_hits) >= film_lim:
                    break
            totals["film"] = len(film_hits)
            items_out.extend(film_hits)

        # Entity suggestions (P1-11: real actors.id + gender + signed image + both alias & via_alias)
        for ekind in [k for k in kinds if k != "film"]:
            ent_counts = counts_by_kind.get(ekind) or Counter()
            alias_for_kind = {t: a for a, k, t in alias_targets if k == ekind}
            matched_ent = []
            for nm, cnt in sorted(ent_counts.items(), key=lambda kv: (-kv[1], kv[0])):
                nml = norm_query(nm).lower()
                if q_low in nml or nm in alias_for_kind or any(p.lower() == nml for p in py_names):
                    if ekind == "actor":
                        am = actors_by_name.get(nm) or {}
                        eid = int(am.get("id") or stable_facet_id(ekind, nm))
                        entry: dict[str, Any] = {
                            "id": eid,
                            "name": nm,
                            "count": int(cnt),
                            "type": ekind,
                            "gender": str(am.get("gender") or ""),
                            "image": self._pub_url(str(am.get("avatar_path") or "")),
                        }
                    else:
                        entry = {
                            "id": stable_facet_id(ekind, nm),
                            "name": nm,
                            "count": int(cnt),
                            "type": ekind,
                        }
                    if nm in alias_for_kind:
                        entry["alias"] = alias_for_kind[nm]
                        entry["via_alias"] = alias_for_kind[nm]
                    matched_ent.append(entry)
            totals[ekind] = len(matched_ent)
            items_out.extend(matched_ent[:per_n])

        return {
            "items": items_out,
            "q": raw,
            "types": kinds,
            "supported": ["film", "actor", "director", "tag", "series", "studio"],
            "totals": totals,
            "q_pinyin": py_names[:3],
            "q_norm": q_norm,
        }

    def list_search_history(self, *, limit: int = 20, user_id: int = 1) -> dict[str, Any]:
        lim = max(1, min(60, int(limit or 20)))
        with self.db.user_db() as uconn:
            total = int(uconn.execute("SELECT COUNT(*) FROM search_history WHERE user_id = ?", (user_id,)).fetchone()[0])
            rows = uconn.execute(
                "SELECT q, hits, used_at FROM search_history WHERE user_id = ? ORDER BY used_at DESC LIMIT ?",
                (user_id, lim),
            ).fetchall()
        return {
            "items": [{"q": str(r["q"]), "hits": int(r["hits"]), "usedAt": str(r["used_at"])} for r in rows],
            "total": total,
        }

    def add_search_history(self, q: str, *, user_id: int = 1) -> dict[str, Any]:
        text = re.sub(r"\s+", " ", (q or "").strip())[:60]
        if not text:
            raise ValueError("搜索词不能为空")
        norm = text.lower()
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO search_history(user_id, norm, q, hits, created_at, used_at) VALUES(?,?,?,1,?,?) "
                "ON CONFLICT(user_id, norm) DO UPDATE SET q=excluded.q, hits=search_history.hits+1, used_at=excluded.used_at",
                (user_id, norm, text, now, now),
            )
            uconn.execute(
                "DELETE FROM search_history WHERE user_id = ? AND norm NOT IN "
                "(SELECT norm FROM search_history WHERE user_id = ? ORDER BY used_at DESC LIMIT ?)",
                (user_id, user_id, SEARCH_HISTORY_KEEP),
            )
            total = int(uconn.execute("SELECT COUNT(*) FROM search_history WHERE user_id = ?", (user_id,)).fetchone()[0])
        return {"ok": True, "total": total}

    def delete_search_history(self, q: str = "", *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            if q.strip():
                norm = re.sub(r"\s+", " ", q.strip()).lower()
                uconn.execute("DELETE FROM search_history WHERE user_id = ? AND norm = ?", (user_id, norm))
            else:
                uconn.execute("DELETE FROM search_history WHERE user_id = ?", (user_id,))
            total = int(uconn.execute("SELECT COUNT(*) FROM search_history WHERE user_id = ?", (user_id,)).fetchone()[0])
        return {"ok": True, "total": total}

    def record_search_miss(self, raw: str, hits: int, *, user_id: int = 1) -> None:
        q = norm_query(raw).strip().lower()
        if len(q) < 2 or hits > 2 or looks_like_number(raw) or looks_like_number(q):
            return
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO search_miss(user_id, q, raw, hits, times, first_at, last_at) VALUES(?,?,?,?,1,?,?) "
                "ON CONFLICT(user_id, q) DO UPDATE SET hits=excluded.hits, times=search_miss.times+1, last_at=excluded.last_at",
                (user_id, q, raw.strip()[:60], int(hits), now, now),
            )
            uconn.execute(
                "DELETE FROM search_miss WHERE user_id = ? AND q NOT IN "
                "(SELECT q FROM search_miss WHERE user_id = ? ORDER BY last_at DESC LIMIT ?)",
                (user_id, user_id, _MISS_KEEP),
            )

    def list_search_misses(self, *, limit: int = 40, todo: bool = False, user_id: int = 1) -> dict[str, Any]:
        lim = max(1, min(100, int(limit or 40)))
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT q, raw, hits, times, last_at FROM search_miss WHERE user_id = ? ORDER BY last_at DESC LIMIT ?",
                (user_id, lim * 2),
            ).fetchall()
            user_aliases = {str(r["alias"]).lower() for r in uconn.execute("SELECT alias FROM search_alias WHERE user_id = ?", (user_id,))}
        items = []
        with self.db.catalog_db() as cconn:
            actor_rows = cconn.execute(
                "SELECT a.canonical_name, COUNT(ia.item_id) AS n FROM actors a "
                "LEFT JOIN item_actors ia ON ia.actor_id = a.id GROUP BY a.id"
            ).fetchall()
            series_rows = cconn.execute(
                "SELECT series, COUNT(*) AS n FROM catalog_items WHERE series != '' GROUP BY series"
            ).fetchall()
            studio_rows = cconn.execute(
                "SELECT studio, COUNT(*) AS n FROM catalog_items WHERE studio != '' GROUP BY studio"
            ).fetchall()
            tag_cnt: Counter[str] = Counter()
            for tr in cconn.execute("SELECT tags_json FROM catalog_items WHERE tags_json != '[]'"):
                for tg in json.loads(tr[0] or "[]"):
                    ts = str(tg).strip()
                    if ts:
                        tag_cnt[ts] += 1

        for r in rows:
            if looks_like_number(str(r["raw"])) or looks_like_number(str(r["q"])):
                continue
            ql = str(r["q"]).lower()
            handled = ql in user_aliases
            if todo and handled:
                continue
            cands: list[dict[str, Any]] = []
            if len(ql) >= 2:
                for an, n in actor_rows:
                    if ql in str(an).lower():
                        cands.append({"kind": "actor", "target": str(an), "films": int(n or 0)})
                for tg, n in tag_cnt.items():
                    if ql in tg.lower():
                        cands.append({"kind": "tag", "target": tg, "films": int(n)})
                for sr, n in series_rows:
                    if ql in str(sr).lower():
                        cands.append({"kind": "series", "target": str(sr), "films": int(n or 0)})
                for st, n in studio_rows:
                    if ql in str(st).lower():
                        cands.append({"kind": "studio", "target": str(st), "films": int(n or 0)})
                cands.sort(key=lambda c: (-c["films"], c["target"]))
                cands = cands[:5]
            items.append({
                "q": str(r["q"]),
                "raw": str(r["raw"]),
                "hits": int(r["hits"]),
                "times": int(r["times"]),
                "last_at": str(r["last_at"]),
                "candidates": cands,
                "handled": handled,
            })
            if len(items) >= lim:
                break
        return {"items": items, "total": len(items)}

    def delete_search_misses(self, q: str = "", *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            if q.strip():
                uconn.execute("DELETE FROM search_miss WHERE user_id = ? AND q = ?", (user_id, q.strip().lower()))
            else:
                uconn.execute("DELETE FROM search_miss WHERE user_id = ?", (user_id,))
            left = int(uconn.execute("SELECT COUNT(*) FROM search_miss WHERE user_id = ?", (user_id,)).fetchone()[0])
        return {"ok": True, "total": left}

    def _entity_counts(self) -> dict[tuple[str, str], int]:
        counts: Counter[tuple[str, str]] = Counter()
        with self.db.catalog_db() as cconn:
            for r in cconn.execute("SELECT actors_json, tags_json, series FROM catalog_items"):
                for a in json.loads(r["actors_json"] or "[]"):
                    counts[("actor", str(a))] += 1
                for t in json.loads(r["tags_json"] or "[]"):
                    counts[("tag", str(t))] += 1
                if r["series"]:
                    counts[("series", str(r["series"]))] += 1
        return dict(counts)

    def list_search_aliases(self, *, target: str = "", source: str = "", user_id: int = 1) -> dict[str, Any]:
        ecounts = self._entity_counts()
        merged: dict[tuple[str, str, str], str] = {}
        for a, k, t in self._builtin_aliases:
            merged[(a, k, t)] = "builtin"
        with self.db.user_db() as uconn:
            u_rows = uconn.execute("SELECT alias, kind, target FROM search_alias WHERE user_id = ?", (user_id,)).fetchall()
            variants_n = int(uconn.execute("SELECT COUNT(*) FROM name_variant WHERE user_id = ?", (user_id,)).fetchone()[0])
        for r in u_rows:
            merged[(str(r["alias"]), str(r["kind"]), str(r["target"]))] = "user"

        items = []
        builtin_n = 0
        user_n = 0
        for (a, k, t), src in merged.items():
            if src == "user":
                user_n += 1
            else:
                builtin_n += 1
            if target and t != target:
                continue
            if source and src != source:
                continue
            items.append({"alias": a, "kind": k, "target": t, "source": src, "films": ecounts.get((k, t), 0)})
        items.sort(key=lambda x: (-x["films"], x["alias"]))
        return {"items": items, "total": len(items), "variants": variants_n, "builtin_total": builtin_n, "user_total": user_n}

    def add_search_aliases(self, body: dict[str, Any], *, user_id: int = 1) -> dict[str, Any]:
        alias = str(body.get("alias") or "").strip()[:40]
        if not alias:
            raise ValueError("alias 不能为空")
        raw_targets = body.get("targets")
        pairs: list[tuple[str, str]] = []
        if isinstance(raw_targets, list) and raw_targets:
            def_kind = str(body.get("kind") or "tag").strip()
            for item in raw_targets:
                if isinstance(item, dict):
                    pairs.append((str(item.get("kind") or def_kind).strip(), str(item.get("target") or "").strip()[:80]))
                else:
                    pairs.append((def_kind, str(item).strip()[:80]))
        else:
            pairs.append((str(body.get("kind") or "tag").strip(), str(body.get("target") or "").strip()[:80]))

        pairs = [(k, t) for k, t in pairs if k in ("tag", "series", "actor") and t]
        if not pairs:
            raise ValueError("必须提供至少一个合法的目标（tag/series/actor）")

        now = utc_now_iso()
        with self.db.user_db() as uconn:
            for k, t in pairs:
                uconn.execute(
                    "INSERT OR IGNORE INTO search_alias(user_id, alias, kind, target, created_at) VALUES(?,?,?,?,?)",
                    (user_id, alias, k, t, now),
                )
        return {"ok": True, "alias": alias, "targets": [{"kind": k, "target": t} for k, t in pairs], "count": len(pairs)}

    def delete_search_aliases(self, alias: str, target: str = "", *, user_id: int = 1) -> dict[str, Any]:
        a = (alias or "").strip()
        if not a:
            raise ValueError("alias 必填")
        with self.db.user_db() as uconn:
            if target.strip():
                cur = uconn.execute(
                    "DELETE FROM search_alias WHERE user_id = ? AND alias = ? AND target = ?",
                    (user_id, a, target.strip()),
                )
            else:
                cur = uconn.execute("DELETE FROM search_alias WHERE user_id = ? AND alias = ?", (user_id, a))
        builtin_active = any(ba == a and (not target.strip() or bt == target.strip()) for ba, _, bt in self._builtin_aliases)
        return {"ok": True, "removed": cur.rowcount, "builtin_still_active": builtin_active}

    def expand_search(
        self,
        q: str,
        *,
        user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        raw = (q or "").strip()
        if not raw:
            return {"q": "", "matched": [], "missing": [], "total": 0}
        qn = norm_query(raw)
        ql = qn.lower()
        if allowed_library_keys is None:
            ecounts = self._entity_counts()
        else:
            ecounts = Counter()
            if allowed_library_keys:
                snap = self._suggest_snapshot()
                for f in snap["films"]:
                    if not (f.get("libs") and (f["libs"] & allowed_library_keys)):
                        continue
                    for t in f.get("tags") or []:
                        ecounts[("tag", t)] += 1
                    ser = f.get("series") or ""
                    if ser:
                        ecounts[("series", ser)] += 1
        matched = [
            {"kind": k, "target": t, "films": cnt}
            for (k, t), cnt in sorted(ecounts.items(), key=lambda kv: -kv[1])
            if k in ("tag", "series") and ql in norm_query(t).lower()
        ][:6]
        return {"q": raw, "q_norm": qn, "matched": matched, "missing": [], "total": 0}

    def check_names(self, items: list[dict[str, Any]], *, user_id: int = 1) -> dict[str, Any]:
        with self.db.catalog_db() as cconn:
            native_actors = {str(r[0]) for r in cconn.execute("SELECT canonical_name FROM actors")}
            native_series = {str(r[0]) for r in cconn.execute("SELECT DISTINCT series FROM catalog_items WHERE series != ''")}
            native_studios = {str(r[0]) for r in cconn.execute("SELECT DISTINCT studio FROM catalog_items WHERE studio != ''")}
            native_tags: set[str] = set()
            for r in cconn.execute("SELECT tags_json FROM catalog_items"):
                native_tags.update(str(t) for t in json.loads(r["tags_json"] or "[]"))
        with self.db.user_db() as uconn:
            self_set = {(str(r["kind"]), str(r["name"])) for r in uconn.execute("SELECT kind, name FROM self_facets WHERE user_id = ?", (user_id,))}

        out = []
        for it in (items or [])[:60]:
            k = str(it.get("kind") or "").strip().lower()
            nm = str(it.get("name") or "").strip()
            if k == "actor":
                ex = nm in native_actors
            elif k == "studio":
                ex = nm in native_studios
            elif k == "series":
                ex = nm in native_series or ("series", nm) in self_set
            elif k == "tag":
                ex = nm in native_tags or ("tag", nm) in self_set
            else:
                ex = True
            out.append({"kind": k, "name": nm, "exists": ex})
        return {"items": out}

    # ==================================================================
    # 2. Complete Watch Stats Engine (`STATS_VERSION = 2`, 14+ Reports)
    # ==================================================================

    def summary_stats(self, *, user_id: int = 1, allowed_library_keys: set[str] | None = None) -> dict[str, Any]:
        if allowed_library_keys is not None:
            with self.db.catalog_for_user(user_id) as conn:
                visible = "SELECT i.canonical_key FROM catalog_items i WHERE EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=i.id AND cs.library_key IN (SELECT value FROM json_each(?)))"
                keys = json.dumps(sorted(allowed_library_keys))
                args = (user_id, keys)
                favs = conn.execute("SELECT COUNT(*) FROM personal.favorites WHERE user_id=? AND canonical_key IN (" + visible + ")", args).fetchone()[0]
                hist = conn.execute("SELECT COUNT(*) FROM personal.history WHERE user_id=? AND canonical_key IN (" + visible + ")", args).fetchone()[0]
                fin = conn.execute("SELECT COUNT(*) FROM personal.history WHERE user_id=? AND finished=1 AND canonical_key IN (" + visible + ")", args).fetchone()[0]
                lib_n = conn.execute("SELECT COUNT(*) FROM (" + visible + ")", (keys,)).fetchone()[0]
            return {"favorites": int(favs), "history": int(hist), "finished": int(fin), "library_items": int(lib_n)}
        with self.db.user_db() as uconn:
            favs = int(uconn.execute("SELECT COUNT(*) FROM favorites WHERE user_id = ?", (user_id,)).fetchone()[0])
            hist = int(uconn.execute("SELECT COUNT(*) FROM history WHERE user_id = ?", (user_id,)).fetchone()[0])
            fin = int(uconn.execute("SELECT COUNT(*) FROM history WHERE user_id = ? AND finished = 1", (user_id,)).fetchone()[0])
        with self.db.catalog_db() as cconn:
            lib_n = int(cconn.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0])
        return {"favorites": favs, "history": hist, "finished": fin, "library_items": lib_n}

    def add_play_sample(
        self,
        canonical_key: str,
        *,
        position: float,
        duration: float,
        src: str = "app",
        local_date: str = "",
        local_hour: int = -1,
        at: str = "",
        user_id: int = 1,
        conn=None,
    ) -> dict[str, Any]:
        pos = max(0.0, float(position))
        dur = max(0.0, float(duration))
        now_local = dt.datetime.now()
        ldate = _clean_date(local_date) or (_clean_date(at[:10]) if at else None) or now_local.date().isoformat()
        lhour = int(local_hour) if (0 <= int(local_hour) <= 23) else now_local.hour
        at_iso = (at or "").strip() or utc_now_iso()
        trusted = 1 if (dur > 0 and pos >= 0) else 0
        with (nullcontext(conn) if conn is not None else self.db.user_db()) as uconn:
            cur = uconn.execute(
                "INSERT INTO play_progress(user_id, canonical_key, at, local_date, local_hour, position, duration, src, trusted) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (user_id, canonical_key, at_iso, ldate, lhour, pos, dur, (src or "app")[:16], trusted),
            )
            sid = int(cur.lastrowid)
            total = int(uconn.execute("SELECT COUNT(*) FROM play_progress WHERE user_id = ?", (user_id,)).fetchone()[0])
        return {"ok": True, "id": sid, "samples": total, "local_date": ldate, "local_hour": lhour}

    def rebuild_stats(self, *, user_id: int = 1) -> dict[str, Any]:
        """Exact legacy rebuild_stats(): <0.5s dup, >1800s jump, <=0 rewind, 0.95 finish, 20-bucket heat."""
        cutoff = (dt.date.today() - dt.timedelta(days=STATS_KEEP_DAYS)).isoformat()
        hidden_stats_cks = (
            self.smart_groups.get_hidden_canonical_keys(scope="stats", user_id=user_id)
            if getattr(self, "smart_groups", None) is not None
            else set()
        )
        with self.db.catalog_db() as cconn:
            known_cks = {
                str(r["canonical_key"])
                for r in cconn.execute("SELECT canonical_key, content_type FROM catalog_items")
                if str(r["content_type"] or "").strip().lower() != "clip"
                and str(r["canonical_key"]) not in hidden_stats_cks
            }

        quality = {"samples": 0, "dropped": 0, "unknown": 0, "dup": 0, "jump": 0, "rewind": 0}
        daily_acc: dict[tuple[str, str, str], dict[str, Any]] = {}
        hour_acc: dict[tuple[str, int, str], list[float]] = {}
        heat_acc: dict[tuple[str, str, int, str], float] = defaultdict(float)
        prev_pos: dict[tuple[str, str, str], float] = {}

        with self.db.user_db() as uconn:
            uconn.execute("DELETE FROM play_progress WHERE user_id = ? AND local_date < ?", (user_id, cutoff))
            rows = uconn.execute(
                "SELECT id, canonical_key, at, local_date, local_hour, position, duration, src, trusted "
                "FROM play_progress WHERE user_id = ? ORDER BY canonical_key, local_date, at, id",
                (user_id,),
            ).fetchall()
            max_id = max((int(r["id"]) for r in rows), default=0)

            for r in rows:
                quality["samples"] += 1
                day = str(r["local_date"] or "")
                dur = float(r["duration"] or 0)
                if not int(r["trusted"] or 0) or dur <= 0 or not day:
                    quality["dropped"] += 1
                    continue
                ck = str(r["canonical_key"])
                if known_cks and ck not in known_cks:
                    quality["unknown"] += 1
                    continue
                scope = "test" if str(r["src"] or "").lower() == "test" else "real"
                pos = min(max(float(r["position"] or 0), 0.0), dur)
                k = (ck, day, scope)
                if k not in prev_pos:
                    secs = 0.0
                    prev_pos[k] = pos
                else:
                    delta = pos - prev_pos[k]
                    prev_pos[k] = pos
                    if abs(delta) < 0.5:
                        quality["dup"] += 1
                        continue
                    if delta > STATS_JUMP_SECS:
                        quality["jump"] += 1
                        secs = 0.0
                    elif delta <= 0:
                        quality["rewind"] += 1
                        secs = 0.0
                    else:
                        secs = delta

                slot = daily_acc.setdefault(
                    (day, ck, scope),
                    {"secs": 0.0, "samples": 0, "max_pos": 0.0, "dur": dur},
                )
                slot["secs"] += secs
                slot["samples"] += 1
                slot["max_pos"] = max(slot["max_pos"], pos)
                slot["dur"] = max(slot["dur"], dur)

                lh = int(r["local_hour"]) if r["local_hour"] is not None else -1
                hk = (day, lh, scope)
                hslot = hour_acc.setdefault(hk, [0.0, 0.0])
                hslot[0] += secs
                hslot[1] += 1

                if secs > 0 and dur > 0:
                    bkt = min(STATS_HEAT_BUCKETS - 1, max(0, int((pos / dur) * STATS_HEAT_BUCKETS)))
                    heat_acc[(day, ck, bkt, scope)] += secs
                    heat_acc[(day, "ALL", bkt, scope)] += secs

            uconn.execute("DELETE FROM stats_daily WHERE user_id = ?", (user_id,))
            uconn.executemany(
                "INSERT INTO stats_daily(user_id, date, canonical_key, scope, secs, samples, max_pos, duration, finished, version) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        user_id, day, ck, scope, v["secs"], v["samples"], v["max_pos"], v["dur"],
                        1 if (v["dur"] > 0 and v["max_pos"] >= v["dur"] * FINISH_RATIO) else 0,
                        STATS_VERSION,
                    )
                    for (day, ck, scope), v in daily_acc.items()
                ],
            )
            uconn.execute("DELETE FROM stats_hour WHERE user_id = ?", (user_id,))
            uconn.executemany(
                "INSERT INTO stats_hour(user_id, local_date, local_hour, scope, secs, samples, version) VALUES(?,?,?,?,?,?,?)",
                [(user_id, day, lh, scope, val[0], int(val[1]), STATS_VERSION) for (day, lh, scope), val in hour_acc.items()],
            )
            uconn.execute("DELETE FROM stats_heat WHERE user_id = ?", (user_id,))
            uconn.executemany(
                "INSERT INTO stats_heat(user_id, local_date, canonical_key, bucket, scope, secs, version) VALUES(?,?,?,?,?,?,?)",
                [(user_id, day, ck, bkt, scope, secs, STATS_VERSION) for (day, ck, bkt, scope), secs in heat_acc.items()],
            )
            for mk, mv in (("version", str(STATS_VERSION)), ("last_id", str(max_id)), ("quality", json.dumps(quality))):
                uconn.execute(
                    "INSERT OR REPLACE INTO stats_meta(user_id, key, value) VALUES(?,?,?)",
                    (user_id, mk, mv),
                )
        return quality

    def ensure_stats(self, *, user_id: int = 1) -> dict[str, Any]:
        # Recheck the persisted generation inside the lock: concurrent requests
        # should reuse the first rebuild, including across different endpoints.
        with self._stats_rebuild_lock:
            return self._ensure_stats_locked(user_id=user_id)

    def _ensure_stats_locked(self, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            meta = {str(r["key"]): str(r["value"]) for r in uconn.execute("SELECT key, value FROM stats_meta WHERE user_id = ?", (user_id,))}
            max_id = int(uconn.execute("SELECT COALESCE(MAX(id), 0) FROM play_progress WHERE user_id = ?", (user_id,)).fetchone()[0])
        if meta.get("version") != str(STATS_VERSION) or meta.get("last_id") != str(max_id):
            return self.rebuild_stats(user_id=user_id)
        try:
            return json.loads(meta.get("quality") or "{}")
        except Exception:
            return {}

    def _scope_where(self, scope: str, col: str = "scope") -> tuple[str, list[Any]]:
        sc = scope if scope in ("real", "test", "all") else "real"
        if sc == "all":
            return "1=1", []
        return f"{col} = ?", [sc]

    def _date_where(self, date_from: str | None, date_to: str | None, col: str = "date") -> tuple[str, list[Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if date_from:
            clauses.append(f"{col} >= ?")
            params.append(date_from)
        if date_to:
            clauses.append(f"{col} <= ?")
            params.append(date_to)
        return " AND ".join(clauses), params

    def stats_overview(self, *, date_from: str = "", date_to: str = "", scope: str = "real", user_id: int = 1) -> dict[str, Any]:
        qmeta = self.ensure_stats(user_id=user_id)
        f, t = _date_range(date_from, date_to)
        sc = scope if scope in ("real", "test", "all") else "real"
        sw, sp = self._scope_where(sc)
        dw, dp = self._date_where(f, t)
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                f"SELECT date, canonical_key, secs, samples, finished FROM stats_daily WHERE user_id = ? AND {sw} AND {dw}",
                (user_id, *sp, *dp),
            ).fetchall()
            avail = uconn.execute(
                f"SELECT MIN(date) AS a, MAX(date) AS b FROM stats_daily WHERE user_id = ? AND {sw}",
                (user_id, *sp),
            ).fetchone()
            real_s = int(uconn.execute("SELECT COALESCE(SUM(samples),0) FROM stats_daily WHERE user_id = ? AND scope = 'real'", (user_id,)).fetchone()[0])
            test_s = int(uconn.execute("SELECT COALESCE(SUM(samples),0) FROM stats_daily WHERE user_id = ? AND scope = 'test'", (user_id,)).fetchone()[0])

        films = {str(r["canonical_key"]) for r in rows}
        finished = {str(r["canonical_key"]) for r in rows if int(r["finished"]) == 1}
        total_secs = sum(float(r["secs"] or 0) for r in rows)
        day_secs: dict[str, float] = defaultdict(float)
        for r in rows:
            day_secs[str(r["date"])] += float(r["secs"] or 0)
        active_days = sorted(d for d, s in day_secs.items() if s > 0)
        cur_streak, long_streak = _longest_streak(active_days)
        full_real = not f and not t and sc == "real"
        data = {
            "films": len(films),
            "seconds": int(round(total_secs)),
            "hours": round(total_secs / 3600.0, 1),
            "days": len(active_days),
            "streak": cur_streak,
            "longest_streak": long_streak,
            "finished": len(finished),
            "from": active_days[0] if active_days else f,
            "to": active_days[-1] if active_days else t,
            "available_from": avail["a"] if avail else None,
            "available_to": avail["b"] if avail else None,
            "samples": int(qmeta.get("samples", 0)) if full_real else sum(int(r["samples"] or 0) for r in rows),
            "scope_samples": {"real": real_s, "test": test_s},
            "suspicious": (int(qmeta.get("jump", 0)) + int(qmeta.get("rewind", 0))) if full_real else -1,
            "dropped": (int(qmeta.get("dropped", 0)) + int(qmeta.get("unknown", 0))) if full_real else -1,
        }
        return _stats_env(len(films) > 0, _stats_confidence(len(films), len(active_days)), data, reason="暂无观影采样数据", date_from=f, date_to=t, scope=sc)

    def stats_trend(self, *, weeks: int = 12, date_from: str = "", date_to: str = "", scope: str = "real", user_id: int = 1) -> dict[str, Any]:
        self.ensure_stats(user_id=user_id)
        wk = max(4, min(53, int(weeks or 12)))
        f, t = _date_range(date_from, date_to)
        sc = scope if scope in ("real", "test", "all") else "real"
        sw, sp = self._scope_where(sc)
        dw, dp = self._date_where(f, t)
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                f"SELECT date, canonical_key, secs, finished FROM stats_daily WHERE user_id = ? AND {sw} AND {dw}",
                (user_id, *sp, *dp),
            ).fetchall()
        by_wk: dict[dt.date, dict[str, Any]] = {}
        all_films: set[str] = set()
        for r in rows:
            d = dt.date.fromisoformat(str(r["date"]))
            mon = d - dt.timedelta(days=d.weekday())
            slot = by_wk.setdefault(mon, {"films": set(), "fin": set(), "secs": 0.0})
            slot["films"].add(str(r["canonical_key"]))
            all_films.add(str(r["canonical_key"]))
            if int(r["finished"]):
                slot["fin"].add(str(r["canonical_key"]))
            slot["secs"] += float(r["secs"] or 0)

        today = dt.date.today()
        end_d = dt.date.fromisoformat(t) if t else today
        last_mon = end_d - dt.timedelta(days=end_d.weekday())
        if f:
            start_d = dt.date.fromisoformat(f)
            first_mon = start_d - dt.timedelta(days=start_d.weekday())
            min_allowed = last_mon - dt.timedelta(weeks=51)
            if first_mon < min_allowed:
                first_mon = min_allowed
        else:
            first_mon = last_mon - dt.timedelta(weeks=wk - 1)
        out_weeks = []
        cur = first_mon
        while cur <= last_mon:
            slot = by_wk.get(cur) or {"films": set(), "fin": set(), "secs": 0.0}
            iso = cur.isocalendar()
            n_f = len(slot["films"])
            n_fin = len(slot["fin"])
            secs = float(slot["secs"])
            out_weeks.append({
                "week": f"{iso.year}-W{iso.week:02d}",
                "from": cur.isoformat(),
                "to": (cur + dt.timedelta(days=6)).isoformat(),
                "films": n_f,
                "finished": n_fin,
                "rate": round(n_fin / n_f, 3) if n_f else 0.0,
                "seconds": int(round(secs)),
                "hours": round(secs / 3600.0, 1),
            })
            cur += dt.timedelta(days=7)
        return _stats_env(
            len(all_films) > 0,
            _stats_confidence(len(all_films), len(by_wk)),
            {"weeks": out_weeks, "weeks_count": len(out_weeks), "films": len(all_films)},
            reason="暂无周度趋势数据",
            date_from=f,
            date_to=t,
            scope=sc,
        )

    def stats_when(self, *, date_from: str = "", date_to: str = "", scope: str = "real", user_id: int = 1) -> dict[str, Any]:
        self.ensure_stats(user_id=user_id)
        f, t = _date_range(date_from, date_to)
        sc = scope if scope in ("real", "test", "all") else "real"
        sw, sp = self._scope_where(sc)
        dw, dp = self._date_where(f, t, col="local_date")
        hours = [0.0] * 24
        hours_samples = [0] * 24
        weekdays = [0.0] * 7
        weekday_samples = [0] * 7
        unknown = 0
        with self.db.user_db() as uconn:
            for r in uconn.execute(
                f"SELECT local_date, local_hour, secs, samples FROM stats_hour WHERE user_id = ? AND {sw} AND {dw}",
                (user_id, *sp, *dp),
            ):
                lh = int(r["local_hour"])
                secs = float(r["secs"] or 0)
                smp = int(r["samples"] or 0)
                if 0 <= lh <= 23:
                    hours[lh] += secs
                    hours_samples[lh] += smp
                else:
                    unknown += smp
                try:
                    wd = dt.date.fromisoformat(str(r["local_date"])).weekday()
                    weekdays[wd] += secs
                    weekday_samples[wd] += smp
                except ValueError:
                    pass
        h_int = [int(round(x)) for x in hours]
        w_int = [int(round(x)) for x in weekdays]
        total = sum(h_int)
        nz_h = sum(1 for x in h_int if x > 0)
        conf = "full" if (total >= 3600 and nz_h >= 6) else ("sparse" if total > 0 else "estimate")
        data = {
            "hours": h_int,
            "hours_samples": hours_samples,
            "weekdays": w_int,
            "weekday_samples": weekday_samples,
            "peak_hour": h_int.index(max(h_int)) if max(h_int) > 0 else -1,
            "peak_weekday": w_int.index(max(w_int)) if max(w_int) > 0 else -1,
            "unknown_samples": unknown,
        }
        return _stats_env(total >= 60, conf, data, reason="观看时长不足 1 分钟", date_from=f, date_to=t, scope=sc)

    def stats_heat(self, *, canonical_key: str = "ALL", mid: int | None = None, date_from: str = "", date_to: str = "", scope: str = "real", user_id: int = 1) -> dict[str, Any]:
        self.ensure_stats(user_id=user_id)
        f, t = _date_range(date_from, date_to)
        sc = scope if scope in ("real", "test", "all") else "real"
        sw, sp = self._scope_where(sc)
        dw, dp = self._date_where(f, t, col="local_date")
        secs = [0.0] * STATS_HEAT_BUCKETS
        with self.db.user_db() as uconn:
            for r in uconn.execute(
                f"SELECT bucket, SUM(secs) AS s FROM stats_heat WHERE user_id = ? AND canonical_key = ? AND {sw} AND {dw} GROUP BY bucket",
                (user_id, canonical_key or "ALL", *sp, *dp),
            ):
                b = int(r["bucket"])
                if 0 <= b < STATS_HEAT_BUCKETS:
                    secs[b] = float(r["s"] or 0)
        s_int = [int(round(x)) for x in secs]
        peak = max(s_int) if s_int else 0
        total = sum(s_int)
        buckets = [round(x / peak, 3) if peak > 0 else 0.0 for x in s_int]
        data = {
            "mid": mid,
            "canonical_key": canonical_key or "ALL",
            "buckets": buckets,
            "secs": s_int,
            "total_secs": total,
            "peak_bucket": s_int.index(peak) if peak > 0 else -1,
            "bucket_pct": 5.0,
        }
        return _stats_env(total >= 60, "full" if total >= 900 else "sparse", data, reason="热力图采样不足", date_from=f, date_to=t, scope=sc)

    def stats_calendar(self, *, days: int = 371, scope: str = "real", user_id: int = 1) -> dict[str, Any]:
        self.ensure_stats(user_id=user_id)
        span = max(31, min(731, int(days or 371)))
        sc = scope if scope in ("real", "test", "all") else "real"
        sw, sp = self._scope_where(sc)
        today = dt.date.today()
        start = (today - dt.timedelta(days=span - 1)).isoformat()
        end = today.isoformat()
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                f"SELECT date, SUM(secs) AS s, COUNT(DISTINCT canonical_key) AS f FROM stats_daily "
                f"WHERE user_id = ? AND {sw} AND date >= ? AND date <= ? GROUP BY date HAVING SUM(secs) > 0 ORDER BY date ASC",
                (user_id, *sp, start, end),
            ).fetchall()
        day_list = [{"d": str(r["date"]), "s": int(round(float(r["s"]))), "f": int(r["f"])} for r in rows]
        best = max(day_list, key=lambda x: x["s"]) if day_list else None
        _, max_streak = _longest_streak([x["d"] for x in day_list])
        max_f = max((x["f"] for x in day_list), default=0)
        data = {"days": day_list, "from": start, "to": end, "window": span, "active_days": len(day_list), "best": best, "max_streak": max_streak}
        return _stats_env(bool(day_list), _stats_confidence(max_f, len(day_list)), data, reason="区间内无活跃观影记录", date_from=start, date_to=end, scope=sc)

    def stats_top(
        self,
        *,
        kind: str = "actor",
        limit: int = 10,
        date_from: str = "",
        date_to: str = "",
        scope: str = "real",
        ignore_hidden: bool = False,
        user_id: int = 1,
    ) -> dict[str, Any]:
        if kind not in ("actor", "tag", "studio"):
            raise ValueError("kind 仅支持 actor / tag / studio")
        self.ensure_stats(user_id=user_id)
        lim = max(1, min(50, int(limit or 10)))
        f, t = _date_range(date_from, date_to)
        sc = scope if scope in ("real", "test", "all") else "real"
        sw, sp = self._scope_where(sc)
        dw, dp = self._date_where(f, t)
        with self.db.user_db() as uconn:
            film_secs = {
                str(r["canonical_key"]): float(r["s"] or 0)
                for r in uconn.execute(
                    f"SELECT canonical_key, SUM(secs) AS s FROM stats_daily WHERE user_id = ? AND {sw} AND {dw} GROUP BY canonical_key",
                    (user_id, *sp, *dp),
                )
            }
            hidden_tags = (
                set()
                if (ignore_hidden or kind != "tag")
                else {str(r[0]) for r in uconn.execute("SELECT facet_key FROM facet_hidden WHERE user_id = ? AND kind = 'tag'", (user_id,))}
            )
        ent_secs: dict[str, float] = defaultdict(float)
        ent_films: dict[str, set[str]] = defaultdict(set)
        if film_secs:
            cks = list(film_secs.keys())
            with self.db.catalog_db() as cconn:
                for i in range(0, len(cks), 500):
                    chunk = cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for r in cconn.execute(
                        f"SELECT canonical_key, actors_json, tags_json, studio FROM catalog_items WHERE canonical_key IN ({ph})",
                        tuple(chunk),
                    ):
                        ck = str(r["canonical_key"])
                        s = film_secs.get(ck, 0.0)
                        if kind == "actor":
                            vals = json.loads(r["actors_json"] or "[]")
                        elif kind == "tag":
                            vals = [x for x in json.loads(r["tags_json"] or "[]") if str(x) not in hidden_tags]
                        else:
                            vals = [r["studio"]] if r["studio"] else []
                        for v in vals:
                            vs = str(v).strip()
                            if vs:
                                ent_secs[vs] += s
                                ent_films[vs].add(ck)
        ranked = sorted(ent_secs.items(), key=lambda kv: (-kv[1], -len(ent_films[kv[0]]), kv[0]))[:lim]
        actor_id_map: dict[str, int] = {}
        if kind == "actor" and ranked:
            names = [nm for nm, _ in ranked]
            with self.db.catalog_db() as cconn:
                ph = ",".join("?" * len(names))
                for ar in cconn.execute(f"SELECT id, canonical_name FROM actors WHERE canonical_name IN ({ph})", tuple(names)):
                    actor_id_map[str(ar["canonical_name"])] = int(ar["id"])
        items = [
            {
                "name": nm,
                "id": actor_id_map.get(nm, stable_facet_id(kind, nm)) if kind == "actor" else stable_facet_id(kind, nm),
                "films": len(ent_films[nm]),
                "seconds": int(round(sec)),
                "hours": round(sec / 3600.0, 1),
            }
            for nm, sec in ranked
        ]
        return _stats_env(
            bool(items),
            _stats_confidence(len(film_secs), len(film_secs)),
            {"kind": kind, "items": items, "films": len(film_secs), "hidden_tags": len(hidden_tags)},
            reason="暂无排行数据",
            date_from=f,
            date_to=t,
            scope=sc,
        )

    def stats_annual(self, *, year: int = 0, scope: str = "real", user_id: int = 1) -> dict[str, Any]:
        yr = int(year or dt.date.today().year)
        if yr < 2000 or yr > 2100:
            raise ValueError("年份需在 2000–2100 之间")
        self.ensure_stats(user_id=user_id)
        start, end = f"{yr}-01-01", f"{yr}-12-31"
        sc = scope if scope in ("real", "test", "all") else "real"
        sw, sp = self._scope_where(sc)
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                f"SELECT date, canonical_key, secs, finished FROM stats_daily WHERE user_id = ? AND {sw} AND date >= ? AND date <= ?",
                (user_id, *sp, start, end),
            ).fetchall()
            hrows = uconn.execute(
                f"SELECT local_hour, SUM(secs) AS s FROM stats_hour WHERE user_id = ? AND {sw} AND local_date >= ? AND local_date <= ? GROUP BY local_hour",
                (user_id, *sp, start, end),
            ).fetchall()
        months = [0.0] * 12
        hour_secs = [0] * 24
        for hr in hrows:
            lh = int(hr["local_hour"])
            if 0 <= lh <= 23:
                hour_secs[lh] = int(round(float(hr["s"] or 0)))
        day_secs: dict[str, float] = defaultdict(float)
        day_films: dict[str, set[str]] = defaultdict(set)
        fin_days: set[str] = set()
        film_secs: dict[str, float] = defaultdict(float)
        film_days: dict[str, set[str]] = defaultdict(set)
        for r in rows:
            d = str(r["date"])
            ck = str(r["canonical_key"])
            s = float(r["secs"] or 0)
            m_idx = int(d[5:7]) - 1
            if 0 <= m_idx < 12:
                months[m_idx] += s
            day_secs[d] += s
            day_films[d].add(ck)
            if int(r["finished"]):
                fin_days.add(d)
            film_secs[ck] += s
            film_days[ck].add(d)
        active = sorted(d for d, s in day_secs.items() if s > 0)
        _, max_streak = _longest_streak(active)
        best = max(({"d": d, "s": int(round(day_secs[d])), "f": len(day_films[d])} for d in active), key=lambda x: x["s"], default=None)

        top_cks = [ck for ck, _ in sorted(film_secs.items(), key=lambda kv: (-kv[1], -len(film_days[kv[0]])))[:8]]
        top_films = []
        if top_cks:
            with self.db.catalog_db() as cconn:
                ph = ",".join("?" * len(top_cks))
                by_ck = {str(r["canonical_key"]): dict(r) for r in cconn.execute(f"SELECT id, canonical_key, number, title FROM catalog_items WHERE canonical_key IN ({ph})", tuple(top_cks))}
            for ck in top_cks:
                m = by_ck.get(ck) or {}
                top_films.append({"id": int(m.get("id") or 0), "number": str(m.get("number") or ck), "title": str(m.get("title") or ""), "seconds": int(round(film_secs[ck]))})

        top_actors = self.stats_top(kind="actor", limit=5, date_from=start, date_to=end, scope=sc, user_id=user_id)["data"]["items"]
        top_tags = self.stats_top(kind="tag", limit=5, date_from=start, date_to=end, scope=sc, ignore_hidden=True, user_id=user_id)["data"]["items"]
        tot_s = sum(months)
        data = {
            "year": yr,
            "films": len(film_secs),
            "seconds": int(round(tot_s)),
            "hours": round(tot_s / 3600.0, 1),
            "days": len(active),
            "finished_days": len(fin_days),
            "months": [int(round(x)) for x in months],
            "hour_secs": hour_secs,
            "best": best,
            "max_streak": max_streak,
            "from": start,
            "to": end,
            "top_films": top_films,
            "top_actors": top_actors,
            "top_tags": top_tags,
        }
        return _stats_env(len(film_secs) > 0, _stats_confidence(len(film_secs), len(active)), data, reason=f"{yr} 年暂无观影数据", date_from=start, date_to=end, scope=sc)

    def stats_purge(self, *, date_from: str = "", date_to: str = "", scope: str = "test", user_id: int = 1) -> dict[str, Any]:
        sc = scope if scope in ("test", "real", "all") else "test"
        f, t = _date_range(date_from, date_to)
        if sc in ("real", "all") and (not f or not t):
            raise ValueError("清理真实观影统计必须显式指定起止日期 from 与 to")
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if sc == "test":
            clauses.append("LOWER(src) = 'test'")
        elif sc == "real":
            clauses.append("LOWER(src) != 'test'")
        if f:
            clauses.append("local_date >= ?")
            params.append(f)
        if t:
            clauses.append("local_date <= ?")
            params.append(t)
        with self.db.user_db() as uconn:
            cur = uconn.execute(f"DELETE FROM play_progress WHERE {' AND '.join(clauses)}", tuple(params))
            removed = cur.rowcount
        quality = self.rebuild_stats(user_id=user_id)
        return {"ok": True, "removed": removed, "version": STATS_VERSION, "data": quality}

    def stats_testdata(self, *, films: int = 6, days: int = 28, user_id: int = 1) -> dict[str, Any]:
        n_films = max(1, min(20, int(films or 6)))
        n_days = max(1, min(180, int(days or 28)))
        with self.db.catalog_db() as cconn:
            cks = [str(r[0]) for r in cconn.execute("SELECT canonical_key FROM catalog_items ORDER BY RANDOM() LIMIT ?", (n_films,))]
        if not cks:
            raise RuntimeError("片库为空，无法生成测试统计样本")
        with self.db.user_db() as uconn:
            removed = uconn.execute("DELETE FROM play_progress WHERE user_id = ? AND LOWER(src) = 'test'", (user_id,)).rowcount
            samples_added = 0
            today = dt.date.today()
            for idx, ck in enumerate(cks):
                day = (today - dt.timedelta(days=(idx * max(1, n_days // max(1, len(cks)))) % n_days)).isoformat()
                dur = 3600.0
                finish_this = (idx % 3 == 0)
                for step in range(6):
                    pos = round(dur * 0.99, 1) if (finish_this and step == 5) else (step * 500.0 + 30.0)
                    at_iso = f"{day}T{(20 + (idx % 3)):02d}:{step * 8:02d}:00Z"
                    uconn.execute(
                        "INSERT INTO play_progress(user_id, canonical_key, at, local_date, local_hour, position, duration, src, trusted) "
                        "VALUES(?,?,?,?,?,?,?,'test',1)",
                        (user_id, ck, at_iso, day, 20 + (idx % 3), pos, dur),
                    )
                    samples_added += 1
        quality = self.rebuild_stats(user_id=user_id)
        return {"ok": True, "films": len(cks), "samples": samples_added, "removed": removed, "version": STATS_VERSION, "data": quality}

    def stats_tag_hygiene(self, *, limit: int = 12, user_id: int = 1) -> dict[str, Any]:
        lim = max(1, min(50, int(limit or 12)))
        with self.db.user_db() as uconn:
            hidden = {str(r[0]) for r in uconn.execute("SELECT facet_key FROM facet_hidden WHERE user_id = ? AND kind = 'tag'", (user_id,))}
        tag_cnt: Counter[str] = Counter()
        studios: set[str] = set()
        total_films = 0
        with self.db.catalog_db() as cconn:
            for r in cconn.execute("SELECT tags_json, studio FROM catalog_items"):
                total_films += 1
                if r["studio"]:
                    studios.add(str(r["studio"]).strip())
                for t in json.loads(r["tags_json"] or "[]"):
                    ts = str(t).strip()
                    if ts and ts not in hidden:
                        tag_cnt[ts] += 1
        denom = max(1, total_films)
        out = []
        for nm, cnt in tag_cnt.items():
            cov = cnt / float(denom)
            reason = ""
            if cnt >= 50 and cov >= 0.30:
                reason = "near_all"
            elif nm in studios:
                reason = "studio_name"
            elif _BRAND_TAG_RE.match(nm) or (_ASCII_BRAND_RE.match(nm) and not _LOWER4_RE.search(nm)):
                reason = "brand_like"
            if reason:
                out.append({"id": stable_facet_id("tag", nm), "name": nm, "films": cnt, "coverage": round(cov, 3), "reason": reason})
        out.sort(key=lambda x: (-x["coverage"], -x["films"], x["name"]))
        return {"ok": True, "version": STATS_VERSION, "data": {"items": out[:lim], "hidden": len(hidden)}}

    def _film_agg(self, date_from: str | None, date_to: str | None, scope: str, user_id: int) -> dict[str, dict[str, Any]]:
        self.ensure_stats(user_id=user_id)
        sw, sp = self._scope_where(scope)
        dw, dp = self._date_where(date_from, date_to)
        out: dict[str, dict[str, Any]] = {}
        with self.db.user_db() as uconn:
            for r in uconn.execute(
                f"SELECT date, canonical_key, secs, max_pos, duration, finished FROM stats_daily "
                f"WHERE user_id = ? AND {sw} AND {dw} ORDER BY date ASC",
                (user_id, *sp, *dp),
            ):
                ck = str(r["canonical_key"])
                dur = float(r["duration"] or 0)
                ratio = min(1.0, float(r["max_pos"] or 0) / dur) if dur > 0 else 0.0
                slot = out.setdefault(ck, {"secs": 0.0, "max_ratio": 0.0, "last_day": "", "day_ratios": []})
                slot["secs"] += float(r["secs"] or 0)
                slot["max_ratio"] = max(slot["max_ratio"], ratio)
                slot["last_day"] = max(slot["last_day"], str(r["date"]))
                slot["day_ratios"].append(ratio)
        return out

    def stats_dropoff(self, *, kind: str = "actor", limit: int = 10, date_from: str = "", date_to: str = "", scope: str = "real", user_id: int = 1) -> dict[str, Any]:
        if kind not in ("actor", "tag"):
            raise ValueError("kind 仅支持 actor / tag")
        lim = max(1, min(50, int(limit or 10)))
        f, t = _date_range(date_from, date_to)
        sc = scope if scope in ("real", "test", "all") else "real"
        agg = self._film_agg(f, t, sc, user_id)
        cutoff = (dt.date.today() - dt.timedelta(days=STATS_DROP_DAYS)).isoformat()
        opened = {ck: v for ck, v in agg.items() if v["secs"] >= STATS_OPEN_SECS}
        dropped = {ck for ck, v in opened.items() if v["last_day"] <= cutoff and v["max_ratio"] < FINISH_RATIO}
        min_sample = 2 if sc == "test" else 5
        ent_open: Counter[str] = Counter()
        ent_drop: Counter[str] = Counter()
        if opened:
            cks = list(opened.keys())
            with self.db.catalog_db() as cconn:
                for i in range(0, len(cks), 500):
                    chunk = cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    col = "actors_json" if kind == "actor" else "tags_json"
                    for r in cconn.execute(f"SELECT canonical_key, {col} AS j FROM catalog_items WHERE canonical_key IN ({ph})", tuple(chunk)):
                        ck = str(r["canonical_key"])
                        for v in json.loads(r["j"] or "[]"):
                            vs = str(v).strip()
                            if vs:
                                ent_open[vs] += 1
                                if ck in dropped:
                                    ent_drop[vs] += 1
        actor_id_map: dict[str, int] = {}
        if kind == "actor" and ent_open:
            names = [nm for nm, op in ent_open.items() if op >= min_sample]
            if names:
                with self.db.catalog_db() as cconn:
                    for i in range(0, len(names), 500):
                        chunk = names[i : i + 500]
                        ph = ",".join("?" * len(chunk))
                        for ar in cconn.execute(f"SELECT id, canonical_name FROM actors WHERE canonical_name IN ({ph})", tuple(chunk)):
                            actor_id_map[str(ar["canonical_name"])] = int(ar["id"])
        items = [
            {"name": nm, "id": actor_id_map.get(nm, stable_facet_id(kind, nm)) if kind == "actor" else stable_facet_id(kind, nm), "opened": op, "dropped": ent_drop[nm], "rate": round(ent_drop[nm] / op, 3)}
            for nm, op in ent_open.items()
            if op >= min_sample
        ]
        items.sort(key=lambda x: (-x["rate"], -x["opened"], x["name"]))
        conf = "full" if len(opened) >= 10 else ("sparse" if opened else "estimate")
        return _stats_env(bool(opened), conf, {"kind": kind, "items": items[:lim], "opened": len(opened), "dropped": len(dropped), "cutoff": cutoff, "min_sample": min_sample}, date_from=f, date_to=t, scope=sc)

    def stats_dropcurve(self, *, date_from: str = "", date_to: str = "", scope: str = "real", user_id: int = 1) -> dict[str, Any]:
        f, t = _date_range(date_from, date_to)
        sc = scope if scope in ("real", "test", "all") else "real"
        agg = self._film_agg(f, t, sc, user_id)
        opened = {ck: v for ck, v in agg.items() if v["secs"] >= STATS_OPEN_SECS}
        buckets = [0] * 10
        for v in opened.values():
            idx = min(9, max(0, int(v["max_ratio"] * 10)))
            buckets[idx] += 1
        tot = len(opened)
        reached = [round(sum(buckets[i:]) / tot, 3) if tot else 0.0 for i in range(10)]
        avg_rt = 0
        if opened:
            cks = list(opened.keys())
            rts: list[int] = []
            with self.db.catalog_db() as cconn:
                for i in range(0, len(cks), 500):
                    chunk = cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    rts.extend(int(r[0]) for r in cconn.execute(f"SELECT runtime_sec FROM catalog_items WHERE runtime_sec > 0 AND canonical_key IN ({ph})", tuple(chunk)))
            if rts:
                avg_rt = int(round(sum(rts) / len(rts)))
        return _stats_env(tot > 0, "full" if tot >= 10 else ("sparse" if tot else "estimate"), {"buckets": buckets, "reached": reached, "films": tot, "avg_runtime_secs": avg_rt}, date_from=f, date_to=t, scope=sc)

    def stats_idle(self, *, days: int = 30, user_id: int = 1) -> dict[str, Any]:
        d_n = max(1, min(3650, int(days or 30)))
        agg = self._film_agg(None, None, "real", user_id)
        watched_cks = set(agg.keys())
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=d_n)).isoformat().replace("+00:00", "Z")
        with self.db.user_db() as uconn:
            favs = [(str(r["canonical_key"]), str(r["created_at"])) for r in uconn.execute("SELECT canonical_key, created_at FROM favorites WHERE user_id = ?", (user_id,))]
        idle_pairs = [(ck, cat) for ck, cat in favs if cat <= cutoff and ck not in watched_cks]
        all_fav_cks = [ck for ck, _ in favs]
        meta: dict[str, dict[str, Any]] = {}
        watched_actors: set[str] = set()
        cold_actor_cnt: Counter[str] = Counter()
        cold_studio_cnt: Counter[str] = Counter()
        with self.db.catalog_db() as cconn:
            if watched_cks:
                wl = list(watched_cks)
                for i in range(0, len(wl), 500):
                    chunk = wl[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for r in cconn.execute(f"SELECT actors_json FROM catalog_items WHERE canonical_key IN ({ph})", tuple(chunk)):
                        watched_actors.update(str(a) for a in json.loads(r["actors_json"] or "[]"))
            if all_fav_cks:
                for i in range(0, len(all_fav_cks), 500):
                    chunk = all_fav_cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for r in cconn.execute(f"SELECT id, canonical_key, number, title, actors_json, studio FROM catalog_items WHERE canonical_key IN ({ph})", tuple(chunk)):
                        ck = str(r["canonical_key"])
                        meta[ck] = dict(r)
                        if ck not in watched_cks:
                            if r["studio"]:
                                cold_studio_cnt[str(r["studio"])] += 1
                            for a in json.loads(r["actors_json"] or "[]"):
                                if str(a) not in watched_actors:
                                    cold_actor_cnt[str(a)] += 1
            top_cold_names = [a for a, _ in cold_actor_cnt.most_common(10)]
            cold_actor_ids: dict[str, int] = {}
            if top_cold_names:
                ph = ",".join("?" * len(top_cold_names))
                for ar in cconn.execute(f"SELECT id, canonical_name FROM actors WHERE canonical_name IN ({ph})", tuple(top_cold_names)):
                    cold_actor_ids[str(ar["canonical_name"])] = int(ar["id"])
        items = [
            {"id": int((meta.get(ck) or {}).get("id") or 0), "canonical_key": ck, "number": str((meta.get(ck) or {}).get("number") or ck), "title": str((meta.get(ck) or {}).get("title") or ""), "fav_at": cat}
            for ck, cat in idle_pairs[:50]
        ]
        cold_actors = [{"id": cold_actor_ids.get(a, stable_facet_id("actor", a)), "name": a, "films": c} for a, c in cold_actor_cnt.most_common(10)]
        cold_studios = [{"name": s, "films": c} for s, c in cold_studio_cnt.most_common(10)]
        return _stats_env(bool(favs), "full" if len(favs) >= 10 else "sparse", {"items": items, "total": len(idle_pairs), "days": d_n, "cold_actors": cold_actors, "cold_studios": cold_studios}, include_range=False)

    def stats_funnel(self, *, days: int = 90, user_id: int = 1) -> dict[str, Any]:
        d_n = max(1, min(3650, int(days or 90)))
        agg = self._film_agg(None, None, "real", user_id)
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=d_n)).isoformat().replace("+00:00", "Z")
        with self.db.user_db() as uconn:
            fav_cks = [str(r[0]) for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ? AND created_at >= ?", (user_id, cutoff))]
        tot = len(fav_cks)
        opened = [ck for ck in fav_cks if (agg.get(ck) or {}).get("secs", 0.0) >= STATS_OPEN_SECS]
        finished = [ck for ck in opened if (agg.get(ck) or {}).get("max_ratio", 0.0) >= FINISH_RATIO]
        data = {
            "favorited": tot,
            "opened": len(opened),
            "finished": len(finished),
            "open_rate": round(len(opened) / tot, 3) if tot else 0.0,
            "finish_rate": round(len(finished) / len(opened), 3) if opened else 0.0,
            "overall": round(len(finished) / tot, 3) if tot else 0.0,
            "days": d_n,
            "cutoff": cutoff,
        }
        return _stats_env(tot > 0, "full" if tot >= 10 else "sparse", data, include_range=False)

    def stats_conflict(self, *, date_from: str = "", date_to: str = "", scope: str = "real", user_id: int = 1) -> dict[str, Any]:
        f, t = _date_range(date_from, date_to)
        sc = scope if scope in ("real", "test", "all") else "real"
        agg = self._film_agg(f, t, sc, user_id)
        opened = {ck: v for ck, v in agg.items() if v["secs"] >= STATS_OPEN_SECS}
        with self.db.user_db() as uconn:
            ratings = {str(r["canonical_key"]): int(r["score"]) for r in uconn.execute("SELECT canonical_key, score FROM user_ratings WHERE user_id = ?", (user_id,))}
        meta: dict[str, dict[str, Any]] = {}
        if opened:
            cks = list(opened.keys())
            with self.db.catalog_db() as cconn:
                for i in range(0, len(cks), 500):
                    chunk = cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for r in cconn.execute(f"SELECT id, canonical_key, number, title, scores_json FROM catalog_items WHERE canonical_key IN ({ph})", tuple(chunk)):
                        meta[str(r["canonical_key"])] = dict(r)
        high_low = []
        repeats = []
        diffs = []
        for ck, v in opened.items():
            m = meta.get(ck) or {}
            sc_my = ratings.get(ck, 0)
            if sc_my >= 4 and v["max_ratio"] < 0.3:
                high_low.append({"id": int(m.get("id") or 0), "score": sc_my, "ratio": round(v["max_ratio"], 3), "secs": int(round(v["secs"])), "number": str(m.get("number") or ck), "title": str(m.get("title") or "")})
            dr = v["day_ratios"]
            rep_n = sum(1 for i in range(1, len(dr)) if dr[i - 1] >= FINISH_RATIO and dr[i] < 0.2)
            if sc_my == 0 and rep_n >= 2:
                repeats.append({"id": int(m.get("id") or 0), "replays": rep_n, "secs": int(round(v["secs"])), "number": str(m.get("number") or ck), "title": str(m.get("title") or "")})
            if sc_my > 0 and m:
                up = _best_score_of(str(m.get("scores_json") or "{}"))
                if up > 0:
                    diffs.append(sc_my - up)
        high_low.sort(key=lambda x: (x["ratio"], -x["score"]))
        repeats.sort(key=lambda x: (-x["replays"], -x["secs"]))
        n_d = len(diffs)
        vs_up = {
            "count": n_d,
            "mean_diff": round(sum(diffs) / n_d, 2) if n_d else 0.0,
            "harsh": round(sum(1 for d in diffs if d < 0) / n_d, 3) if n_d else 0.0,
            "gap": round(sum(1 for d in diffs if abs(d) > 1.0) / n_d, 3) if n_d else 0.0,
        }
        return _stats_env(bool(opened), "full" if len(opened) >= 10 else "sparse", {"high_low": high_low[:8], "repeats": repeats[:8], "vs_upstream": vs_up, "opened": len(opened)}, date_from=f, date_to=t, scope=sc)

    # ==================================================================
    # 2b. Personal Satisfaction Check-ins ("社保" / Cumulative High-Water Marks)
    # ==================================================================

    def _satisfaction_summary(self, uconn: Any, canonical_key: str, user_id: int) -> dict[str, Any]:
        rows = uconn.execute(
            "SELECT id, marked_date, local_hour, position_sec, duration_sec, source_id, note, created_at "
            "FROM user_satisfactions WHERE user_id = ? AND canonical_key = ? ORDER BY id DESC LIMIT 50",
            (user_id, canonical_key),
        ).fetchall()
        cnt_row = uconn.execute(
            "SELECT COUNT(*) AS cnt, MAX(created_at) AS last_at FROM user_satisfactions WHERE user_id = ? AND canonical_key = ?",
            (user_id, canonical_key),
        ).fetchone()
        return {
            "canonical_key": canonical_key,
            "count": int(cnt_row["cnt"] or 0) if cnt_row else 0,
            "last_at": str(cnt_row["last_at"] or "") if cnt_row else "",
            "events": [
                {
                    "id": int(r["id"]),
                    "marked_date": str(r["marked_date"]),
                    "local_hour": int(r["local_hour"]),
                    "position_sec": round(float(r["position_sec"] or 0.0), 1),
                    "duration_sec": round(float(r["duration_sec"] or 0.0), 1),
                    "source_id": int(r["source_id"] or 0),
                    "note": str(r["note"] or ""),
                    "created_at": str(r["created_at"]),
                }
                for r in rows
            ],
        }

    def get_satisfaction(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        ck = str(canonical_key or "").strip()
        if not ck:
            raise ValueError("canonical_key 不能为空")
        with self.db.user_db() as uconn:
            return {"ok": True, **self._satisfaction_summary(uconn, ck, user_id)}

    def record_satisfaction(
        self,
        canonical_key: str,
        *,
        user_id: int = 1,
        position_sec: float = 0.0,
        duration_sec: float = 0.0,
        source_id: int = 0,
        local_hour: int = -1,
        marked_date: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        ck = str(canonical_key or "").strip()
        if not ck:
            raise ValueError("canonical_key 不能为空")
        now_iso = utc_now_iso()
        md = _clean_date(marked_date) or dt.date.today().isoformat()
        hr = int(local_hour) if local_hour is not None else -1
        if hr < 0 or hr > 23:
            hr = dt.datetime.now().hour
        pos = max(0.0, float(position_sec or 0.0))
        dur = max(0.0, float(duration_sec or 0.0))
        sid = max(0, int(source_id or 0))
        clean_note = str(note or "").strip()[:160]
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "INSERT INTO user_satisfactions "
                "(user_id, canonical_key, marked_date, local_hour, position_sec, duration_sec, source_id, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, ck, md, hr, pos, dur, sid, clean_note, now_iso),
            )
            ev_id = int(cur.lastrowid or 0)
            uconn.commit()
            summary = self._satisfaction_summary(uconn, ck, user_id)
        return {"ok": True, "id": ev_id, **summary}

    def undo_satisfaction(
        self,
        canonical_key: str = "",
        *,
        event_id: int | None = None,
        user_id: int = 1,
    ) -> dict[str, Any]:
        ck = str(canonical_key or "").strip()
        with self.db.user_db() as uconn:
            removed_id = 0
            if event_id is not None and int(event_id) > 0:
                row = uconn.execute(
                    "SELECT id, canonical_key FROM user_satisfactions WHERE id = ? AND user_id = ?",
                    (int(event_id), user_id),
                ).fetchone()
                if row:
                    removed_id = int(row["id"])
                    ck = str(row["canonical_key"])
                    uconn.execute("DELETE FROM user_satisfactions WHERE id = ? AND user_id = ?", (removed_id, user_id))
                    uconn.commit()
            elif ck:
                row = uconn.execute(
                    "SELECT id FROM user_satisfactions WHERE user_id = ? AND canonical_key = ? ORDER BY id DESC LIMIT 1",
                    (user_id, ck),
                ).fetchone()
                if row:
                    removed_id = int(row["id"])
                    uconn.execute("DELETE FROM user_satisfactions WHERE id = ? AND user_id = ?", (removed_id, user_id))
                    uconn.commit()
            else:
                raise ValueError("需要指定 canonical_key 或 event_id")
            summary = self._satisfaction_summary(uconn, ck, user_id) if ck else {"canonical_key": "", "count": 0, "last_at": "", "events": []}
        return {"ok": True, "removed_id": removed_id, **summary}

    def clear_satisfaction(self, canonical_key: str = "", *, user_id: int = 1) -> dict[str, Any]:
        ck = str(canonical_key or "").strip()
        with self.db.user_db() as uconn:
            if ck:
                cur = uconn.execute(
                    "DELETE FROM user_satisfactions WHERE user_id = ? AND canonical_key = ?",
                    (user_id, ck),
                )
            else:
                cur = uconn.execute("DELETE FROM user_satisfactions WHERE user_id = ?", (user_id,))
            deleted = int(cur.rowcount or 0)
            uconn.commit()
        return {"ok": True, "deleted": deleted, "canonical_key": ck, "count": 0}

    def stats_satisfaction(
        self,
        *,
        date_from: str = "",
        date_to: str = "",
        year: int = 0,
        limit: int = 12,
        user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        lim = max(1, min(30, int(limit or 12)))
        f, t = _date_range(date_from, date_to)
        if year and 1990 <= int(year) <= 2100 and not f and not t:
            f = f"{int(year)}-01-01"
            t = f"{int(year)}-12-31"

        sql = (
            "SELECT id, canonical_key, marked_date, local_hour, position_sec, duration_sec, created_at "
            "FROM user_satisfactions WHERE user_id = ?"
        )
        params: list[Any] = [user_id]
        if f:
            sql += " AND marked_date >= ?"
            params.append(f)
        if t:
            sql += " AND marked_date <= ?"
            params.append(t)
        sql += " ORDER BY marked_date ASC, id ASC"

        with self.db.user_db() as uconn:
            raw_rows = [dict(r) for r in uconn.execute(sql, tuple(params)).fetchall()]
            ratings = {
                str(r["canonical_key"]): int(r["score"])
                for r in uconn.execute("SELECT canonical_key, score FROM user_ratings WHERE user_id = ?", (user_id,)).fetchall()
            }

        allowed_cks: set[str] | None = None
        if allowed_library_keys is not None:
            if not allowed_library_keys:
                allowed_cks = set()
            else:
                lkeys = sorted(allowed_library_keys)
                ph = ",".join("?" * len(lkeys))
                with self.db.catalog_db() as cconn:
                    allowed_cks = {
                        str(r["canonical_key"])
                        for r in cconn.execute(
                            f"SELECT DISTINCT ci.canonical_key FROM catalog_items ci "
                            f"JOIN catalog_sources cs ON cs.item_id = ci.id WHERE cs.library_key IN ({ph})",
                            tuple(lkeys),
                        ).fetchall()
                    }

        rows = [r for r in raw_rows if allowed_cks is None or str(r["canonical_key"]) in allowed_cks]
        if not rows:
            empty_data = {
                "total_count": 0,
                "unique_films": 0,
                "active_days": 0,
                "current_streak": 0,
                "longest_streak": 0,
                "best_day": None,
                "months": [0] * 12,
                "hours": [0] * 24,
                "peak_hour": -1,
                "position_buckets": [0] * 10,
                "avg_minute": 0.0,
                "top_films": [],
                "top_actors": [],
                "top_tags": [],
                "top_studios": [],
                "paradox": {"honest_body": [], "paper_five_star": []},
                "daily_calendar": [],
            }
            return _stats_env(False, "estimate", empty_data, reason="还没有留下社保打卡记录", date_from=f, date_to=t)

        by_ck: dict[str, dict[str, Any]] = {}
        day_counts: Counter[str] = Counter()
        months = [0] * 12
        hours = [0] * 24
        pos_buckets = [0] * 10
        pos_minutes: list[float] = []

        for r in rows:
            ck = str(r["canonical_key"])
            md = str(r["marked_date"] or "")[:10]
            if len(md) == 10:
                day_counts[md] += 1
                try:
                    mi = int(md[5:7]) - 1
                    if 0 <= mi < 12:
                        months[mi] += 1
                except ValueError:
                    pass
            hr = int(r["local_hour"] if r["local_hour"] is not None else -1)
            if 0 <= hr < 24:
                hours[hr] += 1
            pos = float(r["position_sec"] or 0.0)
            dur = float(r["duration_sec"] or 0.0)
            if pos > 0:
                pos_minutes.append(pos / 60.0)
                if dur > 0:
                    b = min(9, max(0, int((pos / dur) * 10)))
                    pos_buckets[b] += 1
            ent = by_ck.setdefault(ck, {"count": 0, "last_at": "", "pos_sum": 0.0, "pos_n": 0})
            ent["count"] += 1
            ent["last_at"] = max(ent["last_at"], str(r["created_at"] or ""))
            if pos > 0:
                ent["pos_sum"] += pos
                ent["pos_n"] += 1

        meta_keys = list(set(by_ck.keys()) | {ck for ck, sc in ratings.items() if sc >= 5 and (allowed_cks is None or ck in allowed_cks)})
        meta: dict[str, dict[str, Any]] = {}
        with self.db.catalog_db() as cconn:
            for i in range(0, len(meta_keys), 500):
                chunk = meta_keys[i : i + 500]
                ph = ",".join("?" * len(chunk))
                for mr in cconn.execute(
                    f"SELECT id, canonical_key, number, title, poster_path, actors_json, tags_json, studio "
                    f"FROM catalog_items WHERE canonical_key IN ({ph})",
                    tuple(chunk),
                ).fetchall():
                    meta[str(mr["canonical_key"])] = dict(mr)

        actor_cnt: Counter[str] = Counter()
        actor_films: dict[str, set[str]] = defaultdict(set)
        tag_cnt: Counter[str] = Counter()
        tag_films: dict[str, set[str]] = defaultdict(set)
        studio_cnt: Counter[str] = Counter()
        studio_films: dict[str, set[str]] = defaultdict(set)
        top_films: list[dict[str, Any]] = []
        honest_body: list[dict[str, Any]] = []

        for ck, ent in by_ck.items():
            m = meta.get(ck) or {}
            cnt = int(ent["count"])
            my_rating = int(ratings.get(ck, 0))
            avg_pos = round(ent["pos_sum"] / ent["pos_n"], 1) if ent["pos_n"] else 0.0
            film_obj = {
                "id": int(m.get("id") or 0),
                "canonical_key": ck,
                "number": str(m.get("number") or ck),
                "title": str(m.get("title") or ck),
                "poster_url": self._pub_url(str(m.get("poster_path") or "")),
                "count": cnt,
                "last_at": ent["last_at"],
                "avg_pos_sec": avg_pos,
                "user_rating": my_rating,
            }
            top_films.append(film_obj)
            if cnt >= 2 and my_rating <= 3:
                honest_body.append(film_obj)
            for a in json.loads(m.get("actors_json") or "[]"):
                if a:
                    actor_cnt[a] += cnt
                    actor_films[a].add(ck)
            for tg in json.loads(m.get("tags_json") or "[]"):
                if tg:
                    tag_cnt[tg] += cnt
                    tag_films[tg].add(ck)
            st = str(m.get("studio") or "").strip()
            if st:
                studio_cnt[st] += cnt
                studio_films[st].add(ck)

        paper_five_star: list[dict[str, Any]] = []
        for ck, sc in ratings.items():
            if sc >= 5 and ck not in by_ck and (allowed_cks is None or ck in allowed_cks):
                m = meta.get(ck)
                if m:
                    paper_five_star.append({
                        "id": int(m.get("id") or 0),
                        "canonical_key": ck,
                        "number": str(m.get("number") or ck),
                        "title": str(m.get("title") or ck),
                        "user_rating": sc,
                        "count": 0,
                    })

        top_films.sort(key=lambda x: (-x["count"], x["last_at"]), reverse=False)
        top_films.sort(key=lambda x: (x["count"], x["last_at"]), reverse=True)
        honest_body.sort(key=lambda x: (x["count"], -x["user_rating"]), reverse=True)

        sorted_days = sorted(day_counts.keys())
        cur_streak, max_streak = _longest_streak(sorted_days)
        best_date, best_cnt = max(day_counts.items(), key=lambda kv: (kv[1], kv[0]))
        peak_hour = max(range(24), key=lambda h: hours[h]) if any(hours) else -1

        data = {
            "total_count": len(rows),
            "unique_films": len(by_ck),
            "active_days": len(day_counts),
            "current_streak": cur_streak,
            "longest_streak": max_streak,
            "best_day": {"date": best_date, "count": best_cnt},
            "months": months,
            "hours": hours,
            "peak_hour": peak_hour,
            "position_buckets": pos_buckets,
            "avg_minute": round(sum(pos_minutes) / len(pos_minutes), 1) if pos_minutes else 0.0,
            "top_films": top_films[:lim],
            "top_actors": [{"name": n, "count": c, "films": len(actor_films[n])} for n, c in actor_cnt.most_common(lim)],
            "top_tags": [{"name": n, "count": c, "films": len(tag_films[n])} for n, c in tag_cnt.most_common(lim)],
            "top_studios": [{"name": n, "count": c, "films": len(studio_films[n])} for n, c in studio_cnt.most_common(8)],
            "paradox": {
                "honest_body": honest_body[:6],
                "paper_five_star": paper_five_star[:6],
            },
            "daily_calendar": [{"date": d, "count": day_counts[d]} for d in sorted_days],
        }
        return _stats_env(True, "full" if len(rows) >= 5 else "sparse", data, date_from=f, date_to=t)

    # ==================================================================
    # 3. Tier List Engine (`TIER_VERSION = 1`)
    # ==================================================================

    @staticmethod
    def _auto_tier_title(filters: dict[str, Any], true_counts: dict[int, int]) -> str:
        rated_total = sum(true_counts.get(s, 0) for s in (1, 2, 3, 4, 5))
        if rated_total == 0:
            return "还没打星的座次表"
        kinds = filters.get("kinds") or ["film"]
        noun = TIER_KIND_CN.get(kinds[0], "作品") if len(kinds) == 1 else "混搭"
        if filters.get("favorite_only"):
            noun = f"私藏{noun}"
        df = str(filters.get("date_from") or "")
        dt_s = str(filters.get("date_to") or "")
        rd = int(filters.get("rated_days") or 0)
        if df and len(df) >= 10 and df[5:] == "01-01":
            yr = df[:4]
            window = "今年" if yr == str(dt.date.today().year) else f"{yr} 年"
        elif df and dt_s and df[:7] == dt_s[:7]:
            window = f"{int(df[5:7])} 月"
        elif df or dt_s:
            window = "这段时间"
        elif rd > 0:
            window = f"近 {rd} 天"
        else:
            window = "历代"
        c5 = true_counts.get(5, 0)
        c1 = true_counts.get(1, 0)
        if c5 / rated_total >= 0.5:
            verdict = "神仙打架"
        elif c1 / rated_total >= 0.5:
            verdict = "塌房现场"
        elif c5 and c1:
            verdict = "两极分化"
        elif c5:
            verdict = "一片好评"
        elif c1:
            verdict = "全军覆没"
        else:
            verdict = "都还行"
        return f"{window}的{noun}：{verdict}"

    def tier_generate(
        self,
        body: dict[str, Any],
        *,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        kinds = [k for k in (body.get("kinds") or ["film"]) if k in TIER_KINDS] or ["film"]
        sc_min = max(1, min(5, int(body.get("score_min") or 1)))
        sc_max = max(sc_min, min(5, int(body.get("score_max") or 5)))
        lim = max(1, min(60, int(body.get("limit_per_tier") or 20)))
        rated_days = max(0, min(3650, int(body.get("rated_days") or 0)))
        fav_only = bool(body.get("favorite_only"))
        include_unrated = bool(body.get("include_unrated"))
        cutoff_rated = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=rated_days)).isoformat().replace("+00:00", "Z") if rated_days > 0 else ""

        groups: dict[int, list[dict[str, Any]]] = {s: [] for s, _ in TIER_SLOTS}
        if include_unrated:
            groups[0] = []

        with self.db.user_db() as uconn:
            favs = {str(r[0]) for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (user_id,))}
            film_ratings = {
                str(r["canonical_key"]): (int(r["score"]), str(r["updated_at"]))
                for r in uconn.execute("SELECT canonical_key, score, updated_at FROM user_ratings WHERE user_id = ?", (user_id,))
            }
            facet_ratings = [
                dict(r)
                for r in uconn.execute("SELECT kind, facet_key, stars, updated_at FROM facet_rating WHERE user_id = ?", (user_id,))
            ]

        date_from = str(body.get("date_from") or "").strip()
        date_to = str(body.get("date_to") or "").strip()
        actor_gender = str(body.get("actor_gender") or "").strip().lower()
        studio_filter = str(body.get("studio") or body.get("studio_name") or "").strip()
        tag_filter = str(body.get("tag") or body.get("tag_name") or "").strip()
        series_filter = str(body.get("series") or body.get("series_name") or "").strip()

        actor_meta: dict[str, dict[str, Any]] = {}
        facet_latest_item: dict[tuple[str, str], int] = {}
        eligible_entities: dict[str, set[str]] = {k: set() for k in ("actor", "director", "studio", "tag", "series")}
        has_film_scope = bool(fav_only or date_from or date_to or studio_filter or tag_filter or series_filter)

        with self.db.catalog_db() as cconn:
            for ar in cconn.execute("SELECT id, canonical_name, gender, avatar_path FROM actors"):
                actor_meta[str(ar["canonical_name"])] = {
                    "id": int(ar["id"]),
                    "gender": str(ar["gender"] or "").lower(),
                    "avatar_path": str(ar["avatar_path"] or ""),
                }
            for r in cconn.execute(
                "SELECT id, canonical_key, number, title, poster_path, fanart_path, release_date, actors_json, tags_json, studio, series, director "
                "FROM catalog_items ORDER BY release_date DESC, id DESC"
            ):
                ck = str(r["canonical_key"])
                iid = int(r["id"])
                rel = str(r["release_date"] or "")
                in_scope = True
                if fav_only and ck not in favs:
                    in_scope = False
                if date_from and (not rel or rel < date_from):
                    in_scope = False
                if date_to and (not rel or rel > date_to):
                    in_scope = False
                if studio_filter and str(r["studio"] or "") != studio_filter:
                    in_scope = False
                if series_filter and str(r["series"] or "") != series_filter:
                    in_scope = False
                tags_list = [str(x) for x in json.loads(r["tags_json"] or "[]") if str(x).strip()]
                if tag_filter and tag_filter not in tags_list:
                    in_scope = False
                acts_list = [str(x) for x in json.loads(r["actors_json"] or "[]") if str(x).strip()]
                has_art = bool(r["poster_path"] or r["fanart_path"])
                if has_art:
                    for a in acts_list:
                        facet_latest_item.setdefault(("actor", a), iid)
                    for tg in tags_list:
                        facet_latest_item.setdefault(("tag", tg), iid)
                    if r["director"]:
                        facet_latest_item.setdefault(("director", str(r["director"])), iid)
                    if r["studio"]:
                        facet_latest_item.setdefault(("studio", str(r["studio"])), iid)
                    if r["series"]:
                        facet_latest_item.setdefault(("series", str(r["series"])), iid)
                if not in_scope:
                    continue
                for a in acts_list:
                    eligible_entities["actor"].add(a)
                for tg in tags_list:
                    eligible_entities["tag"].add(tg)
                if r["director"]:
                    eligible_entities["director"].add(str(r["director"]))
                if r["studio"]:
                    eligible_entities["studio"].add(str(r["studio"]))
                if r["series"]:
                    eligible_entities["series"].add(str(r["series"]))
                if "film" in kinds:
                    rating_info = film_ratings.get(ck)
                    img_u = sign_fn(iid).get("thumb_sm", "") if (sign_fn and has_art) else ""
                    if rating_info:
                        sc, rat_at = rating_info
                        if sc < sc_min or sc > sc_max:
                            continue
                        if cutoff_rated and rat_at < cutoff_rated:
                            continue
                        groups[sc].append({
                            "id": iid,
                            "kind": "film",
                            "name": str(r["title"] or r["number"] or ck),
                            "number": str(r["number"] or ck),
                            "image": img_u,
                            "score": sc,
                            "rated_at": rat_at,
                        })
                    elif include_unrated and len(groups[0]) < 900:
                        groups[0].append({
                            "id": iid,
                            "kind": "film",
                            "name": str(r["title"] or r["number"] or ck),
                            "number": str(r["number"] or ck),
                            "image": img_u,
                            "score": 0,
                            "rated_at": "",
                        })

        for fr in facet_ratings:
            fk = str(fr["kind"])
            if fk not in kinds:
                continue
            fname = str(fr["facet_key"])
            if fk == "actor" and actor_gender:
                ag = (actor_meta.get(fname) or {}).get("gender", "")
                if ag and ag != actor_gender:
                    continue
            if has_film_scope and fname not in eligible_entities.get(fk, set()):
                continue
            sc = int(fr["stars"])
            rat_at = str(fr["updated_at"])
            if sc < sc_min or sc > sc_max:
                continue
            if cutoff_rated and rat_at < cutoff_rated:
                continue
            ent_id = int((actor_meta.get(fname) or {}).get("id") or 0) if fk == "actor" else 0
            if not ent_id:
                ent_id = stable_facet_id(fk, fname)
            img_u = ""
            if fk == "actor":
                ap = (actor_meta.get(fname) or {}).get("avatar_path", "")
                if ap and ent_id > 0:
                    img_u = self._pub_url(f"/api/user/actors/{ent_id}/avatar")
            if not img_u:
                fallback_iid = facet_latest_item.get((fk, fname))
                if fallback_iid and sign_fn:
                    img_u = sign_fn(fallback_iid).get("thumb_sm", "")
            groups[sc].append({
                "id": ent_id,
                "kind": fk,
                "name": fname,
                "number": "",
                "image": img_u,
                "score": sc,
                "rated_at": rat_at,
            })

        tiers_out = []
        true_counts: dict[int, int] = {}
        thumbs: list[str] = []
        slots = list(TIER_SLOTS) + ([(0, "未评分")] if include_unrated else [])
        for sc, label in slots:
            arr = sorted(groups.get(sc, []), key=lambda x: (x["rated_at"], x["name"], x["number"]), reverse=True)
            true_counts[sc] = len(arr)
            shown = arr[:lim]
            for it in shown:
                if it["image"] and it["image"] not in thumbs and len(thumbs) < 3:
                    thumbs.append(it["image"])
            tiers_out.append({"score": sc, "title": label, "items": shown, "more": max(0, len(arr) - lim)})

        total = sum(cnt for sc, cnt in true_counts.items() if sc > 0)
        title = str(body.get("title") or "").strip()[:40] or self._auto_tier_title({**body, "kinds": kinds}, true_counts)
        summary = " · ".join(f"{label} {true_counts.get(sc, 0)}" for sc, label in TIER_SLOTS if true_counts.get(sc, 0)) or "暂无评分"
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "INSERT INTO tier_snapshot(user_id, filters, payload, summary, title, thumbs, created_at, picked) VALUES(?,?,?,?,?,?,?,0)",
                (user_id, json.dumps(body, ensure_ascii=False), json.dumps({"tiers": tiers_out, "total": total}, ensure_ascii=False), summary, title, json.dumps(thumbs), now),
            )
            sid = int(cur.lastrowid)
        return {
            "ok": True,
            "version": TIER_VERSION,
            "data": {"id": sid, "created_at": now, "tiers": tiers_out, "total": total, "summary": summary, "title": title, "thumbs": thumbs, "picked": False},
        }

    def _row_to_tier(self, r: Any) -> dict[str, Any]:
        pl = json.loads(r["payload"] or "{}")
        return {
            "id": int(r["id"]),
            "created_at": str(r["created_at"]),
            "tiers": pl.get("tiers") or [],
            "total": int(pl.get("total") or 0),
            "summary": str(r["summary"]),
            "title": str(r["title"]),
            "thumbs": json.loads(r["thumbs"] or "[]"),
            "picked": bool(r["picked"]),
        }

    def tier_current(self, *, user_id: int = 1, sign_fn: Callable[[int], dict[str, Any]] | None = None) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT * FROM tier_snapshot WHERE user_id = ? AND picked = 1 ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
            if not row:
                row = uconn.execute("SELECT * FROM tier_snapshot WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
        if row:
            data = self._row_to_tier(row)
            return {"ok": data["total"] > 0, "version": TIER_VERSION, "data": data}
        gen = self.tier_generate({"kinds": ["film"]}, user_id=user_id, sign_fn=sign_fn)
        if gen["data"]["total"] == 0:
            return {"ok": False, "version": TIER_VERSION, "data": gen["data"], "reason": "还没给片子打过星，先打几部再来"}
        return gen

    def tier_snapshots(self, *, limit: int = 20, offset: int = 0, user_id: int = 1) -> dict[str, Any]:
        lim = max(1, min(100, int(limit or 20)))
        off = max(0, int(offset or 0))
        with self.db.user_db() as uconn:
            total = int(uconn.execute("SELECT COUNT(*) FROM tier_snapshot WHERE user_id = ?", (user_id,)).fetchone()[0])
            rows = uconn.execute(
                "SELECT id, created_at, summary, title, payload, thumbs, picked FROM tier_snapshot "
                "WHERE user_id = ? ORDER BY picked DESC, id DESC LIMIT ? OFFSET ?",
                (user_id, lim, off),
            ).fetchall()
        items = [
            {
                "id": int(r["id"]),
                "created_at": str(r["created_at"]),
                "summary": str(r["summary"]),
                "title": str(r["title"]),
                "total": int(json.loads(r["payload"] or "{}").get("total") or 0),
                "thumbs": json.loads(r["thumbs"] or "[]"),
                "picked": bool(r["picked"]),
            }
            for r in rows
        ]
        return {"ok": True, "version": TIER_VERSION, "data": {"items": items, "total": total}}

    def tier_snapshot_detail(
        self,
        sid: int,
        *,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT * FROM tier_snapshot WHERE id = ? AND user_id = ?", (sid, user_id)).fetchone()
        if not row:
            raise FileNotFoundError(f"天梯快照 #{sid} 不存在")
        data = self._row_to_tier(row)
        if sign_fn:
            for tier in data.get("tiers") or []:
                for it in tier.get("items") or []:
                    if it.get("kind") == "film" and int(it.get("id") or 0) > 0:
                        it["image"] = sign_fn(int(it["id"])).get("thumb_sm", "") or it.get("image", "")
        return {"ok": True, "version": TIER_VERSION, "data": data}

    def tier_snapshot_delete(self, sid: int, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            cur = uconn.execute("DELETE FROM tier_snapshot WHERE id = ? AND user_id = ?", (sid, user_id))
        return {"ok": True, "version": TIER_VERSION, "data": {"removed": cur.rowcount}}

    def tier_pick(self, sid: int, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            ex = uconn.execute("SELECT 1 FROM tier_snapshot WHERE id = ? AND user_id = ?", (sid, user_id)).fetchone()
            if not ex:
                raise FileNotFoundError(f"天梯快照 #{sid} 不存在")
            uconn.execute("UPDATE tier_snapshot SET picked = 0 WHERE user_id = ?", (user_id,))
            uconn.execute("UPDATE tier_snapshot SET picked = 1 WHERE id = ? AND user_id = ?", (sid, user_id))
        return {"ok": True, "version": TIER_VERSION, "data": {"id": sid}}

    # ==================================================================
    # 4. Storage Analysis (Full Assets + Consequence-Aware Safe Cleanup), Cast Tokens, Crash & Manifest
    # ==================================================================

    def invalidate_storage_cache(self) -> None:
        with self._storage_lock, self._storage_state:
            self._storage_cache_at = float("-inf")
            self._storage_cache_val = None
            self._storage_failed_until = 0.0

    @staticmethod
    def _dir_stats(path: Path) -> tuple[int, int]:
        if storage.linked(path):
            return 0, 0
        if path.is_file():
            try:
                return path.stat().st_size, 1
            except OSError:
                return 0, 0
        if not path.is_dir():
            return 0, 0
        total = 0
        cnt = 0
        stack = [path]
        while stack:
            cur = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        try:
                            if entry.is_file(follow_symlinks=False):
                                total += entry.stat(follow_symlinks=False).st_size
                                cnt += 1
                            elif entry.is_dir(follow_symlinks=False):
                                stack.append(Path(entry.path))
                        except OSError:
                            continue
            except OSError:
                continue
        return total, cnt

    def _referenced_resource_keys(self, *, summary_only: bool = False) -> tuple[set[str], set[str]]:
        """Collect EVERY active resource relative path & stem referenced by posters, fanart, stills, actor avatars, or overrides."""
        res_dir = self.assets_dir / "resources"
        prefixes = {
            str(res_dir).replace("\\", "/").rstrip("/") + "/",
            "resources/",
            "/resources/",
        }
        try:
            prefixes.add(str(res_dir.resolve()).replace("\\", "/").rstrip("/") + "/")
        except OSError:
            pass

        ref_rels: set[str] = set()
        ref_stems: set[str] = set()
        prefix_rules = [(prefix.lower(), len(prefix)) for prefix in prefixes]
        # Keep the deletion path on its original pathlib semantics.
        stem_of = storage.report_stem if summary_only else lambda value: Path(value).stem

        def _register(raw: Any) -> None:
            s = str(raw or "").strip().replace("\\", "/")
            if not s or s.startswith(("http://", "https://")):
                return
            if "/api/resources/" in s:
                stem = s.split("/api/resources/")[-1].strip("/").split("?")[0]
                if stem:
                    ref_stems.add(stem_of(stem).lower())
                return
            low = s.lower()
            for prefix, size in prefix_rules:
                if low.startswith(prefix):
                    rel = s[size:].lstrip("/")
                    if rel:
                        ref_rels.add(rel.lower())
                        ref_stems.add(stem_of(rel).lower())
                    return
            if "/resources/" in low:
                rel = low.split("/resources/", 1)[1].lstrip("/")
                if rel:
                    ref_rels.add(rel)
                    ref_stems.add(stem_of(rel))

        with self.db.catalog_db() as cconn:
            for row in cconn.execute("SELECT poster_path, fanart_path, extrafanart_json FROM catalog_items"):
                _register(row["poster_path"])
                _register(row["fanart_path"])
                raw_extra = row["extrafanart_json"]
                if raw_extra and raw_extra != "[]":
                    try:
                        for u in json.loads(raw_extra):
                            _register(u)
                    except Exception:
                        pass
            for row in cconn.execute("SELECT avatar_path FROM actors WHERE avatar_path != ''"):
                _register(row["avatar_path"])
        with self.db.user_db() as uconn:
            for row in uconn.execute("SELECT cover FROM meta_override WHERE cover != ''"):
                _register(row["cover"])
            for row in uconn.execute("SELECT url FROM cover_override WHERE url != ''"):
                _register(row["url"])
            for row in uconn.execute("SELECT url FROM actor_gallery WHERE url != ''"):
                _register(row["url"])
            for row in uconn.execute("SELECT url FROM still_likes WHERE url != ''"):
                _register(row["url"])
        return ref_rels, ref_stems

    def _scan_legacy_resources_split(self) -> dict[str, int]:
        """Split assets/resources into (protected referenced posters) vs (cleanable unreferenced still/orphan cache)."""
        res_dir = self.assets_dir / "resources"
        if storage.linked(res_dir) or not res_dir.is_dir():
            return {"ref_bytes": 0, "ref_files": 0, "cache_bytes": 0, "cache_files": 0}
        return storage.resource_totals(res_dir, *self._referenced_resource_keys(summary_only=True))

    def _storage_budgets(self) -> dict[str, int]:
        defaults = {
            "play": 2048,
            "img": 512,
            "img_proxy": 1024,
            "frames": 2048,
            "backup": 512,
            "legacy_resources_cache": 0,
            "legacy_resources_posters": 0,
            "posters": 0,
            "subtitles": 0,
            "photos": 0,
            "db": 0,
        }
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT value_json FROM app_settings WHERE key = 'storage_budgets'").fetchone()
        if row:
            try:
                saved = json.loads(row["value_json"] or "{}")
                for k in ("play", "img", "img_proxy", "frames", "backup"):
                    if k in saved:
                        defaults[k] = int(saved[k])
            except Exception:
                pass
        return defaults

    def storage_preview(self, *, force_refresh: bool = False) -> dict[str, Any]:
        requested = time.monotonic()
        with self._storage_state:
            snapshot = self._storage_cache_val
            expired = snapshot is None or requested - self._storage_cache_at >= 45.0 or self._storage_failed_until > 0
            if not self._storage_refreshing and (force_refresh or expired):
                if not force_refresh and requested < self._storage_failed_until:
                    raise RuntimeError("空间统计暂时不可用，请稍后重新统计")
                self._storage_refreshing = True
                try:
                    threading.Thread(target=self._refresh_storage, args=(requested,),
                                     daemon=True, name="storage-report").start()
                except RuntimeError:
                    self._storage_refreshing = False
                    raise
            busy = self._storage_refreshing
        result = dict(snapshot) if snapshot else {
            "ok": True, "measured_at": None, "total_mb": None, "blocks": [], "kinds": [], "groups": [],
        }
        if snapshot and (expired or busy):
            # Preserve the last totals, but never offer actions based on stale estimates.
            result["blocks"] = result["kinds"] = [
                {**block, "cleanable": False} for block in snapshot["blocks"]
            ]
            result["groups"] = [{**group, "action": "none",
                                 "sub_items": [{**b, "cleanable": False} for b in group.get("sub_items", [])]}
                                for group in snapshot["groups"]]
        try:
            disk = shutil.disk_usage(self.assets_dir)
            result.update(free_mb=round(disk.free / storage.MIB, 1), disk_total_mb=round(disk.total / storage.MIB, 1))
        except OSError:
            result.pop("free_mb", None)
        return {**result, "refreshing": busy, "stale": expired or busy}

    def _refresh_storage(self, requested: float) -> None:
        try:
            with self._storage_lock:
                # A synchronous legacy caller or cleanup may just have refreshed it.
                if self._storage_cache_at < requested:
                    self._storage_report(force_refresh=True)
        except Exception as exc:
            logging.getLogger(__name__).warning("Storage refresh failed (%s)", type(exc).__name__)
            with self._storage_state:
                self._storage_failed_until = time.monotonic() + 10.0
        finally:
            with self._storage_state:
                self._storage_refreshing = False

    def storage_report(self, *, force_refresh: bool = False) -> dict[str, Any]:
        with self._storage_lock:
            return self._storage_report(force_refresh=force_refresh)

    def _storage_report(self, *, force_refresh: bool) -> dict[str, Any]:
        cached_at = float(getattr(self, "_storage_cache_at", 0.0) or 0.0)
        cached_val = getattr(self, "_storage_cache_val", None)
        if not force_refresh and cached_val is not None and (time.monotonic() - cached_at) < 45.0:
            return cached_val

        budgets = self._storage_budgets()

        def measure(paths):
            sizes = [self._dir_stats(path) for path in paths]
            return sum(b for b, _ in sizes), sum(n for _, n in sizes)

        # Overlap the large artwork tree with one bounded lane for the other directories
        # and database pages. The existing lock still serializes scans and maintenance.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="storage-resources") as worker:
            resources = worker.submit(self._scan_legacy_resources_split)
            # Combine both play-cache (real Settings.play_cache_dir) and legacy play_cache dir
            play_b1, play_n1 = self._dir_stats(self.assets_dir / "play-cache")
            play_b2, play_n2 = self._dir_stats(self.assets_dir / "play_cache")
            photos_b1, photos_n1 = self._dir_stats(self.assets_dir / "photos")
            photos_b2, photos_n2 = self._dir_stats(self.assets_dir / "actors")
            stills_b, stills_n = self._dir_stats(self.assets_dir / "stills")
            posters_b, posters_n = self._dir_stats(self.assets_dir / "posters")
            img_proxy_b, img_proxy_n = self._dir_stats(self.assets_dir / "img_proxy_cache")
            thumbs_b, thumbs_n = self._dir_stats(self.assets_dir / "thumbs")
            frames_b, frames_n = self._dir_stats(self.assets_dir / "frames")
            backup_b, backup_n = self._dir_stats(self.backups_dir)
            sub_b, sub_n = self._dir_stats(self.assets_dir / "subtitles")
            with self.db.catalog_db() as conn:
                catalog, raw_b, raw_rows = storage.breakdown(conn)
            with self.db.user_db() as conn:
                user, _, _ = storage.breakdown(conn)

            stale_b, stale_n = measure(storage.stale_backups(self.db.db_dir))
            derived_b, derived_n = measure(self.assets_dir / name for name in storage.DERIVED)
            models_b, models_n = measure([self.assets_dir / "models", self.db.db_dir / "r18dev"])
            res_split = resources.result()

        # The artwork reader can create temporary SQLite WAL/SHM files. Count
        # after both report readers close, including any sidecars still in use.
        db_b, db_n = measure(storage.active_files(self.db))

        specs: list[dict[str, Any]] = [
            {
                "key": "legacy_resources_cache",
                "label": "残留无效旧图",
                "bytes": res_split["cache_bytes"],
                "files": res_split["cache_files"],
                "cleanable": True,
                "risk_level": "safe",
                "origin": "历史删片或重刮后不再被任何封面、剧照或演员头像引用的残留图片",
                "desc": "确认已无任何影片封面、剧照或演员头像引用的残留旧图，可安全清理",
                "clean_consequence": "仅清理确认无人引用的残留旧图，绝不碰正在使用的海报、剧照与演员头像。",
                "clean_label": "清理无效旧图",
            },
            {
                "key": "img_proxy",
                "label": "在线图片缓存",
                "bytes": img_proxy_b, "files": img_proxy_n,
                "cleanable": True,
                "risk_level": "safe",
                "origin": "浏览剧照和远程封面时临时缓存的图片",
                "desc": "浏览远程剧照与封面产生的临时图片缓存",
                "clean_consequence": "可安全清理，下次查看对应剧照时会自动重新加载。",
                "clean_label": "清理图片缓存",
            },
            {
                "key": "img",
                "label": "封面缩略图缓存",
                "bytes": thumbs_b, "files": thumbs_n,
                "cleanable": True,
                "risk_level": "safe",
                "origin": "加快片库翻页生成的封面小图",
                "desc": "加速列表浏览的封面小图缓存，清理后会按需重建",
                "clean_consequence": "可安全清理，不丢原图，下次浏览时会自动重新生成。",
                "clean_label": "清理缩略图",
            },
            {
                "key": "play",
                "label": "网盘播放缓存",
                "bytes": play_b1 + play_b2,
                "files": play_n1 + play_n2,
                "cleanable": True,
                "risk_level": "safe",
                "origin": "加速网盘影片起播的临时缓冲文件",
                "desc": "播放网盘影片时产生的临时缓冲，可安全清理",
                "clean_consequence": "仅清理临时播放缓冲，绝不改动你的影片原文件。",
                "clean_label": "清理播放缓存",
            },
            {
                "key": "frames",
                "label": "进度条与高光预览图",
                "bytes": frames_b, "files": frames_n,
                "cleanable": True,
                "risk_level": "low",
                "origin": "进度条拖动预览图与自截高光画面",
                "desc": "拖动进度条预览图与高光截帧缓存",
                "clean_consequence": "你的高光时间点记录会保留，预览图会在下次观看时重新生成。",
                "clean_label": "清理预览图",
            },
            {
                "key": "backup",
                "label": "历史自动备份",
                "bytes": backup_b, "files": backup_n,
                "cleanable": True,
                "risk_level": "low",
                "origin": "系统定时生成的备份与恢复前存档",
                "desc": "系统定时留存的历史备份文件",
                "clean_consequence": "清空后将无法恢复到更早的历史备份，不影响当前使用中的数据。",
                "clean_label": "清理旧备份",
            },
            {
                "key": "legacy_resources_posters",
                "label": "迁入海报、剧照与演员头像（受保护）",
                "bytes": res_split["ref_bytes"],
                "files": res_split["ref_files"],
                "cleanable": False,
                "risk_level": "protected",
                "origin": "从旧版迁入且当前正在使用的影片封面、详情剧照与演员头像",
                "desc": "片库正在使用的迁入封面、剧照与演员头像（已保护，不会被误删）",
                "clean_consequence": "已锁定保护，清理缓存时会自动跳过。",
                "clean_label": "受保护",
            },
            {
                "key": "posters",
                "label": "本地海报与剧照",
                "bytes": posters_b + stills_b,
                "files": posters_n + stills_n,
                "cleanable": False,
                "risk_level": "protected",
                "origin": "已刮削保存的本地高清海报与剧照",
                "desc": "已刮削好的本地海报与剧照（已保护，不会被误删）",
                "clean_consequence": "已锁定保护，确保海报墙随时秒开。",
                "clean_label": "受保护",
            },
            {
                "key": "subtitles",
                "label": "字幕文件",
                "bytes": sub_b, "files": sub_n,
                "cleanable": False,
                "risk_level": "protected",
                "origin": "迁入或下载保存的外挂字幕",
                "desc": "已保存的影片外挂字幕（已保护，不会被误删）",
                "clean_consequence": "已锁定保护，避免误删已匹配的字幕。",
                "clean_label": "受保护",
            },
            {
                "key": "photos",
                "label": "自传封面与演员写真",
                "bytes": photos_b1 + photos_b2,
                "files": photos_n1 + photos_n2,
                "cleanable": False,
                "risk_level": "protected",
                "origin": "你手动上传的封面与演员写真",
                "desc": "手动上传的封面与演员写真（已保护，不会被误删）",
                "clean_consequence": "已锁定保护，绝不自动清理。",
                "clean_label": "受保护",
            },
            {
                "key": "db_stale_backups", "label": "部署与维护残留旧库备份",
                "bytes": stale_b, "files": stale_n, "cleanable": True, "risk_level": "safe",
                "origin": "部署和维护时额外保留的旧数据库副本", "desc": "旧库副本，不含当前片库或自动备份压缩包",
                "clean_consequence": "删除后无法再从这些旧副本回滚。", "clean_label": "清理旧库备份",
            },
            {
                "key": "derived_media_cache", "label": "动态封面与预览缓存",
                "bytes": derived_b, "files": derived_n, "cleanable": True, "risk_level": "safe",
                "origin": "本地生成的动态封面、肖像和片段预览", "desc": "动态预览、分析和缩略图缓存",
                "clean_consequence": "下次使用时按需重建，首次加载可能较慢。", "clean_label": "清理预览缓存",
            },
            {
                "key": "ai_models", "label": "离线模型与元数据",
                "bytes": models_b, "files": models_n, "cleanable": False, "risk_level": "protected",
                "origin": "本地分析模型和离线资料库", "desc": "供本地识别与资料匹配使用",
                "clean_consequence": "清理缓存时保留。", "clean_label": "受保护",
            },
            {
                "key": "scrape_raw_cache", "label": "刮削原始网页缓存",
                "bytes": raw_b, "files": 0, "cleanable": True, "risk_level": "safe",
                "origin": "已计入片库的原始网页缓存", "desc": "保留已整理的影片资料，仅清除抓取时暂存的原文",
                "clean_consequence": "清理时会压缩数据库，可能暂时影响写入。", "clean_label": "清理并压缩",
            },
            {
                "key": "db",
                "label": "片库与个人记录",
                "bytes": db_b, "files": db_n,
                "cleanable": False,
                "risk_level": "protected",
                "origin": "全部影片信息、收藏、评分与观看记录",
                "desc": "影片资料、收藏、评分与观看记录（已保护，不会被误删）",
                "clean_consequence": "已锁定保护，保存你的全部片库与观影记录。",
                "clean_label": "受保护",
            },
        ]

        kinds = []
        tot_b = 0
        tot_f = 0
        reclaimable_b = 0
        protected_b = 0
        for sp in specs:
            used_b, files_n = sp["bytes"], sp["files"]
            key = sp["key"]
            # The raw cache is drill-down inside db, not a second file on disk.
            if key != "scrape_raw_cache":
                tot_b += used_b
                tot_f += files_n
            if sp["cleanable"] and sp["risk_level"] == "safe":
                reclaimable_b += used_b
            if not sp["cleanable"]:
                protected_b += max(0, used_b - raw_b) if key == "db" else used_b
            b_mb = budgets.get(key, 0)
            if b_mb <= 0:
                status = "ok"
            elif used_b > b_mb * 1048576:
                status = "over"
            elif used_b >= b_mb * 1048576 * 0.85:
                status = "near"
            else:
                status = "ok"
            kinds.append({
                "key": key,
                **({"included_in": "db", "rows": raw_rows} if key == "scrape_raw_cache" else {}),
                **({"trim_action": "backup_keep3"} if key == "backup" else {}),
                "label": sp["label"],
                "used_mb": round(used_b / 1048576.0, 2),
                "files": files_n,
                "budget_mb": b_mb,
                "status": status,
                "cleanable": sp["cleanable"],
                "risk_level": sp["risk_level"],
                "origin": sp["origin"],
                "desc": sp["desc"],
                "clean_consequence": sp["clean_consequence"],
                "clean_label": sp["clean_label"],
            })
        try:
            free_mb = round(shutil.disk_usage(self.assets_dir).free / 1048576.0, 1)
        except OSError:
            free_mb = 0.0
        # 4 ultra-clean user-facing groups (zero developer folder jargon!)
        media_art_b = res_split["ref_bytes"] + res_split["cache_bytes"] + posters_b + stills_b
        media_art_n = res_split["ref_files"] + res_split["cache_files"] + posters_n + stills_n
        temp_cache_b = (play_b1 + play_b2) + thumbs_b + img_proxy_b + frames_b + derived_b
        temp_cache_n = (play_n1 + play_n2) + thumbs_n + img_proxy_n + frames_n + derived_n
        core_personal_b = db_b + models_b + sub_b + (photos_b1 + photos_b2)
        core_personal_n = db_n + models_n + sub_n + (photos_n1 + photos_n2)
        # Estimate lossless WebP + orphan/dup slimming savings (~70% on uncompressed legacy resources > 50 MB)
        est_slim_save_mb = round((res_split["cache_bytes"] * 0.72 + res_split["ref_bytes"] * 0.55) / 1048576.0, 1)

        by_kind = {k["key"]: k for k in kinds}
        groups = [
            {
                "key": "media_art",
                "icon": "🖼️",
                "label": "影片封面与剧照库",
                "used_mb": round(media_art_b / 1048576.0, 2),
                "files": media_art_n,
                "risk_level": "protected",
                "action": "slim",
                "action_label": "一键无损瘦身（不删有效剧照）",
                "est_save_mb": est_slim_save_mb,
                "desc": "全部影片竖版海报、横版封面与全部唯一剧照统一存放在 AVera 本地目录，详情页 0 毫秒秒开、断网零废图，且直接供剧照向量化本地读取（原影片盘内文件受只读保护绝不改动）。",
                "consequence": "永久受保护防误删；适用于所有来源用户（仅整理 AVera 自管图库，不碰原盘 NFO/封面）；点「一键无损瘦身」自动清理孤图与多源重复图，并将旧 JPEG 原地转为高清 WebP。",
                "sub_items": [
                    by_kind[k] for k in ("legacy_resources_posters", "posters", "legacy_resources_cache") if k in by_kind
                ],
            },
            {
                "key": "temp_cache",
                "icon": "⚡",
                "label": "浏览与播片临时缓存",
                "used_mb": round(temp_cache_b / 1048576.0, 2),
                "files": temp_cache_n,
                "risk_level": "safe",
                "action": "clean_temp",
                "action_label": "清空全部临时缓存",
                "desc": "包含网盘播片预读块、界面小缩略图、远程图片代理缓存与进度条预览帧，全部受容量上限自动管控。",
                "consequence": "随时可安全清空，零数据丢失；清完后下次浏览或播放会自动按需重新生成。",
                "sub_items": [
                    by_kind[k] for k in ("play", "img", "img_proxy", "frames", "derived_media_cache") if k in by_kind
                ],
            },
            {
                "key": "backup",
                "icon": "📦",
                "label": "自动热备快照",
                "used_mb": round((backup_b + stale_b) / 1048576.0, 2),
                "files": backup_n + stale_n,
                "risk_level": "low",
                "action": "clean_backup",
                "action_label": "清理旧热备快照",
                "desc": "系统定时生成的数据库热备与导入前回滚压缩包。",
                "consequence": "清空后不影响当前片库与任何观影记录，仅无法一键回滚到已删旧快照。",
                "sub_items": [by_kind["backup"], by_kind["db_stale_backups"]],
            },
            {
                "key": "core_personal",
                "icon": "🔒",
                "label": "个人核心数据",
                "used_mb": round(core_personal_b / 1048576.0, 2),
                "files": core_personal_n,
                "risk_level": "protected",
                "action": "none",
                "action_label": "永久锁定保护",
                "desc": "影片索引库、收藏、评分、播放进度、AI 剧情章节、外挂字幕与自传写真集。",
                "consequence": "最高级别永久锁定保护，严禁任何清理任务删除。",
                "sub_items": [
                    by_kind[k] for k in ("db", "scrape_raw_cache", "ai_models", "subtitles", "photos") if k in by_kind
                ],
            },
        ]

        report = {
            "ok": True,
            "groups": groups,
            "est_slim_save_mb": est_slim_save_mb,
            "kinds": kinds,
            "blocks": kinds,
            "db_breakdown": {"catalog": catalog, "user": user},
            "total_mb": round(tot_b / 1048576.0, 2),
            "reclaimable_mb": round(reclaimable_b / 1048576.0, 2),
            "protected_mb": round(protected_b / 1048576.0, 2),
            "total_files": tot_f,
            "stale_play_mb": 0.0,
            "stale_play_dirs": [],
            "free_mb": free_mb,
        }
        report["measured_at"] = utc_now_iso()
        with self._storage_state:
            self._storage_cache_at = time.monotonic()
            self._storage_cache_val = report
            self._storage_failed_until = 0.0
        storage.save_report(self.db.db_dir, report)
        return report

    def update_storage_budget(self, key: str, mb: int) -> dict[str, Any]:
        if key in ("db", "photos", "posters", "subtitles", "legacy_resources_posters", "ai_models"):
            raise PermissionError(f"{key} 为受保护数据目录，不支持设置自动淘汰上限")
        if key not in ("play", "img", "img_proxy", "frames", "backup"):
            raise ValueError(f"未知存储类别：{key}")
        if mb < 0 or mb > 204800:
            raise ValueError("上限需在 0–204800 MB 之间")
        budgets = self._storage_budgets()
        budgets[key] = int(mb)
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) VALUES('storage_budgets', ?, 0, ?)",
                (json.dumps(budgets), utc_now_iso()),
            )
        if key == "play" and self.play_cache is not None and mb > 0:
            self.play_cache.max_bytes = mb * 1048576
            self.play_cache.prune()
        self.invalidate_storage_cache()
        return {"ok": True, "key": key, "mb": int(mb), "settings": budgets, "report": self.storage_report(force_refresh=True)}

    def clean_storage(self, key: str, *, age_days: int | None = None, confirm_delete_all: bool = False) -> dict[str, Any]:
        with self._storage_lock:
            self.invalidate_storage_cache()
            return self._clean_storage(key, age_days=age_days, confirm_delete_all=confirm_delete_all)

    def _clean_storage(self, key: str, *, age_days: int | None, confirm_delete_all: bool = False) -> dict[str, Any]:
        if key in ("db", "photos", "posters", "subtitles", "legacy_resources_posters", "ai_models"):
            raise PermissionError(f"{key} 为受保护数据目录，拒绝清理")
        if key not in ("play", "img", "img_proxy", "frames", "backup", "stale-play", "legacy_resources_cache",
                       "temp_cache", "clean_temp", "backup_keep3", "db_stale_backups", "derived_media_cache",
                       "scrape_raw_cache"):
            raise ValueError(f"未知存储类别：{key}")
        if age_days is not None and key != "play":
            raise PermissionError(f"{key} 不支持自定义按天清理参数")

        freed_b = 0
        removed = 0
        preserved_refs = 0
        cutoff_ts = (time.time() - age_days * 86400) if (age_days is not None and age_days > 0) else None

        if key == "legacy_resources_cache":
            res_dir = self.assets_dir / "resources"
            ref_rels, ref_stems = self._referenced_resource_keys()
            if res_dir.is_dir():
                base_str = str(res_dir).replace("\\", "/").rstrip("/") + "/"
                dirs_to_prune: list[Path] = []
                stack = [res_dir]
                while stack:
                    cur = stack.pop()
                    if cur != res_dir:
                        dirs_to_prune.append(cur)
                    try:
                        with os.scandir(cur) as it:
                            for entry in it:
                                try:
                                    if entry.is_dir(follow_symlinks=False):
                                        stack.append(Path(entry.path))
                                        continue
                                    if not entry.is_file(follow_symlinks=False):
                                        continue
                                    ep = entry.path.replace("\\", "/")
                                    rel = ep[len(base_str):].lower() if ep.startswith(base_str) else entry.name.lower()
                                    stem = Path(entry.name).stem.lower()
                                    if rel in ref_rels or stem in ref_stems:
                                        preserved_refs += 1
                                        continue
                                    sz = entry.stat(follow_symlinks=False).st_size
                                    os.unlink(entry.path)
                                    freed_b += sz
                                    removed += 1
                                except OSError:
                                    continue
                    except OSError:
                        continue
                # Clean up empty shard directories bottom-up
                for d in sorted(dirs_to_prune, key=lambda x: len(x.parts), reverse=True):
                    try:
                        d.rmdir()
                    except OSError:
                        pass
            self.invalidate_storage_cache()
            return {
                "ok": True,
                "key": key,
                "freed_mb": round(freed_b / 1048576.0, 2),
                "files": removed,
                "removed": removed,
                "preserved_protected_files": preserved_refs,
                "mode": "unreferenced_only",
                "report": self.storage_report(force_refresh=True),
            }

        if key == "scrape_raw_cache":
            result = storage.clear_scrape_cache(self.db)
            return {**result, "key": key, "files": 0, "removed": result["removed_rows"],
                    "mode": "vacuum", "report": self.storage_report(force_refresh=True)}

        roots: list[Path]
        extra = {}
        if key == "db_stale_backups":
            roots = list(storage.stale_backups(self.db.db_dir))
        elif key == "derived_media_cache":
            roots = [self.assets_dir / name for name in storage.DERIVED]
        elif key == "backup_keep3" or (key == "backup" and not confirm_delete_all):
            roots, extra["kept"], extra["unverified"] = storage.trim_zips(self.backups_dir)
        elif key in ("temp_cache", "clean_temp"):
            roots = [
                self.assets_dir / "play-cache",
                self.assets_dir / "play_cache",
                self.assets_dir / "thumbs",
                self.assets_dir / "img_proxy_cache",
                self.assets_dir / "frames",
            ]
            if key == "clean_temp":
                roots.extend(self.assets_dir / name for name in storage.DERIVED)
        elif key == "play":
            roots = [self.assets_dir / "play-cache", self.assets_dir / "play_cache"]
        elif key == "img":
            roots = [self.assets_dir / "thumbs"]
        elif key == "img_proxy":
            roots = [self.assets_dir / "img_proxy_cache"]
        elif key == "frames":
            roots = [self.assets_dir / "frames"]
        elif key == "backup":
            roots = [self.backups_dir]
        else:
            roots = [self.assets_dir / "play-cache" / "_stale", self.assets_dir / "play_cache" / "_stale"]

        freed_b, removed, failed = storage.remove_files(
            roots, cutoff=cutoff_ts, prune=key == "db_stale_backups",
        )
        return {
            "ok": not failed, "failed": failed, **extra,
            "key": key,
            "freed_mb": round(freed_b / 1048576.0, 2),
            "freed_bytes": freed_b,
            "files": removed,
            "removed": removed,
            "mode": "keep_latest" if key == "backup_keep3" or (key == "backup" and not confirm_delete_all) else "age" if cutoff_ts else "all",
            "report": self.storage_report(force_refresh=True),
        }

    # --- Cast Tokens & Validation ---

    def create_cast_token(self, *, hours: int = 12, user_id: int = 1, base_url: str = "") -> dict[str, Any]:
        ttl_h = max(1, min(72, int(hours or 12)))
        now_dt = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        exp_iso = (now_dt + dt.timedelta(hours=ttl_h)).isoformat().replace("+00:00", "Z")
        tok = secrets.token_hex(16)
        with self.db.user_db() as uconn:
            uconn.execute("DELETE FROM cast_tokens WHERE expires_at < ?", (now_iso,))
            uconn.execute(
                "INSERT INTO cast_tokens(token, user_id, canonical_key, created_at, expires_at) VALUES(?, ?, '*', ?, ?)",
                (tok, user_id, now_iso, exp_iso),
            )
        return {"token": tok, "created_at": now_iso, "expires_at": exp_iso, "ttl_hours": ttl_h, "base": base_url}

    def list_cast_tokens(self, *, user_id: int = 1) -> list[dict[str, Any]]:
        now_iso = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute("DELETE FROM cast_tokens WHERE expires_at < ?", (now_iso,))
            rows = uconn.execute(
                "SELECT token, created_at, expires_at FROM cast_tokens WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_cast_token(self, token: str, *, user_id: int = 1) -> int:
        with self.db.user_db() as uconn:
            cur = uconn.execute("DELETE FROM cast_tokens WHERE token = ? AND user_id = ?", (token, user_id))
            return cur.rowcount

    def validate_cast_token(self, token: str) -> dict[str, Any] | None:
        if not re.fullmatch(r"[0-9a-f]{32}", token or ""):
            return None
        now_iso = utc_now_iso()
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT * FROM cast_tokens WHERE token = ? AND expires_at >= ?", (token, now_iso)).fetchone()
        return dict(row) if row else None

    def record_crash_report(self, text: str, *, max_bytes: int = 5 * 1024 * 1024) -> dict[str, Any]:
        payload = (text or "")[:20000]
        log_dir = self.assets_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "crash-reports.log"
        # P2-2: Enforce 5 MiB atomic rotation (.1) per AGENTS.md §4.5
        if log_path.is_file() and log_path.stat().st_size >= max_bytes:
            rotated = log_dir / "crash-reports.log.1"
            os.replace(log_path, rotated)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n===== {utc_now_iso()} =====\n{payload}\n")
        return {"ok": True, "bytes": len(payload)}

    def harmony_release_dir(self) -> Path:
        override = os.environ.get("AVERA_HARMONY_RELEASE_DIR", "").strip()
        if override:
            return Path(override)
        in_assets = self.assets_dir / "releases" / "harmony"
        if (in_assets / "harmony.json").exists():
            return in_assets
        in_parent = self.db.db_dir.parent / "releases" / "harmony"
        if (in_parent / "harmony.json").exists():
            return in_parent
        return in_assets

    def resolve_harmony_release(self) -> dict[str, Any] | None:
        """Locate and validate a locally staged HarmonyOS (.hap) client package if present."""
        import hashlib
        import stat

        rdir = self.harmony_release_dir()
        meta_path = rdir / "harmony.json"
        if not meta_path.exists():
            return None
        try:
            rdir_real = rdir.resolve(strict=True)
            st_meta = meta_path.lstat()
            if not stat.S_ISREG(st_meta.st_mode) or not (0 < st_meta.st_size <= 32768):
                return None
            if meta_path.resolve(strict=True) != rdir_real / "harmony.json":
                return None
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                return None
            digest = str(meta.get("sha256") or "").strip().lower()
            version = str(meta.get("version") or "").strip()
            size = int(meta.get("size") or 0)
            code = max(0, int(meta.get("code") or 0))
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                return None
            if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][A-Za-z0-9._-]+)?", version) or version == "0.0.0":
                return None
            if not (1 <= size <= 512 * 1024 * 1024):
                return None
            hap_path = rdir / f"{digest}.hap"
            st_hap = hap_path.lstat()
            if not stat.S_ISREG(st_hap.st_mode) or st_hap.st_size != size:
                return None
            if hap_path.resolve(strict=True) != rdir_real / f"{digest}.hap":
                return None
            with hap_path.open("rb") as fh:
                if fh.read(4) != b"PK\x03\x04":
                    return None
            return {
                "version": version,
                "code": code,
                "size": size,
                "sha256": digest,
                "published_at": str(meta.get("published_at") or "").strip()[:40],
                "notes": str(meta.get("notes") or "").strip()[:1600],
                "min_server": str(meta.get("min_server") or "0.3.5").strip()[:40],
                "path": hap_path,
                "mtime_ns": st_hap.st_mtime_ns,
            }
        except (OSError, ValueError, TypeError):
            return None

    def verify_harmony_package(self, digest: str) -> dict[str, Any] | None:
        import hashlib

        if not re.fullmatch(r"[0-9a-f]{64}", (digest or "").strip().lower()):
            return None
        rel = self.resolve_harmony_release()
        if not rel or rel["sha256"] != digest.lower():
            return None
        cache = getattr(self, "_verified_hap_stamp", None)
        stamp = (str(rel["path"]), rel["size"], rel["mtime_ns"], rel["sha256"])
        if cache != stamp:
            with rel["path"].open("rb") as fh:
                actual = hashlib.file_digest(fh, "sha256").hexdigest().lower()
            if actual != rel["sha256"]:
                return None
            self._verified_hap_stamp = stamp
        return rel

    @staticmethod
    def safe_request_origin(scheme: str, host_header: str, fallback_base: str = "") -> str:
        clean_scheme = "https" if (scheme or "").strip().lower() == "https" else "http"
        host = (host_header or "").strip()
        if host and re.fullmatch(r"[A-Za-z0-9._-]+(?::\d{1,5})?|\[[0-9A-Fa-f:]+\](?::\d{1,5})?", host):
            return f"{clean_scheme}://{host}"
        return (fallback_base or "").rstrip("/")

    def get_update_manifest(self, *, origin: str = "", signer: Any = None) -> dict[str, Any]:
        """Read-only version check manifest (NEVER runs host self-upgrade scripts or touches docker.sock)."""
        custom = os.environ.get("AVERA_UPDATE_MANIFEST", "").strip()
        if custom and Path(custom).is_file():
            return json.loads(Path(custom).read_text(encoding="utf-8"))
        rel = self.resolve_harmony_release()
        if rel is not None:
            dl_path = f"/api/user/update/harmony/{rel['sha256']}"
            signed_path = signer.signed_stream_url(dl_path, ttl_sec=7200) if signer is not None else dl_path
            full_url = f"{origin.rstrip('/')}{signed_path}" if origin else signed_path
            out: dict[str, Any] = {
                "server": {"version": VERSION, "channel": "private-milestone"},
                "client": {
                    "available": True,
                    "version": rel["version"],
                    "code": rel["code"],
                    "min_server": rel["min_server"],
                    "url": full_url,
                    "size": rel["size"],
                    "sha256": rel["sha256"],
                    "notes": rel["notes"] or f"鸿蒙客户端 {rel['version']} 安装包已就绪，可直接下载并另存到手机安装。",
                },
                "checked_at": utc_now_iso(),
            }
            if rel["published_at"]:
                out["published_at"] = rel["published_at"]
            return out
        return {
            "server": {"version": VERSION, "channel": "private-milestone"},
            "client": {
                "available": False,
                "version": "0.0.0",
                "min_server": "0.3.5",
                "url": "",
                "size": 0,
                "sha256": "",
                "notes": "当前服务器暂未放入鸿蒙客户端安装包；如需升级客户端请从发布渠道获取。",
            },
            "checked_at": utc_now_iso(),
        }
