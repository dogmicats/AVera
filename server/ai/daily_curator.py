"""Small, local helpers shared by daily recommendation entry points."""
from __future__ import annotations

import datetime as dt
import json
from collections import Counter, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import hashlib
from heapq import nsmallest
import random
import threading
import weakref
from typing import Any, NamedTuple

from server.cache import TTLCache
from server.db.connection import utc_now_iso
from server.db.packed_rows import packed_rows

_BLAND_ANCHORS = frozenset({"landscape", "portrait", "pair", "alone", "crowd", "half-body", "full-body", "close", "wide", "standing", "seated", "clothed", "long-hair", "black-hair", "brown-hair", "bangs"})

_visual_caches = weakref.WeakKeyDictionary()
_visual_lock = threading.Lock()
_request_evidence = ContextVar("daily_request_evidence", default=None)


_UNSCOPED = object()
_MAX_RANKING_PROOFS = 131072


class _HomeInputs(NamedTuple):
    settings: tuple
    gallery_revision: int
    libraries: bytes


@dataclass
class _HomeEvidence:
    db: Any
    owner: int
    key: tuple | None
    refresh: bool
    stamp: _HomeInputs | None
    verified: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    hinted: dict = field(default_factory=lambda: defaultdict(list))
    strict: bool = False
    plot_postings: dict = field(default_factory=dict)
    plot_version: tuple | None = None
    visual_version: tuple | None = None
    visual_terms: dict = field(default_factory=dict)
    visual_weights: Counter = field(default_factory=Counter)
    visual_seen: set = field(default_factory=set)


def daily_libraries(db):
    """One live read for the home request. Scan timestamps do not affect
    shelves, library selectors, virtual rules, or cloud mount boundaries."""
    scope = _request_evidence.get()
    if scope and scope.db is db and scope.stamp is not None:
        return scope.stamp.libraries
    digest = hashlib.sha256()
    with db.catalog_db() as conn:
        for row in conn.execute(
                "SELECT id,library_key,name,provider,root_path,config_json FROM libraries ORDER BY id"):
            digest.update(repr(tuple(row)).encode())
    return digest.digest()


def home_inputs(db, user_id):
    """Settings are a shared table, including unrelated background writes."""
    from server.ai.gallery import manifest
    with db.user_db() as conn:
        settings = tuple((key, secret, hashlib.sha256(str(value).encode()).digest())
                         for key, secret, value in conn.execute(
            "SELECT key,is_secret,value_json FROM app_settings WHERE key IN (?,?,?) ORDER BY key",
            (f"daily_config:{user_id}", f"daily_dismiss_v1:{user_id}", f"visual_gallery_v1:{user_id}")))
    # Draining changes invalidates prior rankings. Do not open the manifest on
    # the first paint; there is no existing ranking to invalidate at startup.
    active = getattr(db, "_gallery_locations", None)
    revision = manifest.locations(db, active.root).revision if active is not None else 0
    return _HomeInputs(settings, revision, daily_libraries(db))


def daily_inputs(db, user_id):
    scope = _request_evidence.get()
    if scope and scope.db is db and scope.owner == user_id and scope.stamp is not None:
        return scope.stamp
    # A standalone banner/deck request must use the same dependencies as
    # home, or alternating entry points would evict one another's rankings.
    if hasattr(db, "user_db"):
        return home_inputs(db, user_id)
    return db.version("app_settings")


def checked_ranking(db, user_id, compute, *, decks=False):
    """Confirm every hint contributing to a returned work before publishing."""
    result = compute()
    scope = _request_evidence.get()
    if not scope or scope.db is not db or scope.owner != user_id or not scope.pending:
        return result
    from server.ai.gallery import manifest
    from server.ai.gallery.library import StillChecks
    checks = StillChecks(db)
    cards = (card for deck in result for card in deck["items"]) if decks else result
    stale = False
    for card in cards:
        for proof in scope.hinted.get(card["canonical_key"], ()):
            if proof not in scope.pending:
                continue
            review = scope.pending.pop(proof)
            if not ((review and checks.current_review(proof, review)) or checks.valid(proof)):
                manifest.discard(db, proof[0])
                scope.verified[proof] = False
                stale = True
    if not stale:
        return result
    # A changed file may alter the winning cards. Retry once with live
    # locations for the entire remaining candidate pool, including runners-up.
    scope.strict = True
    for proof in scope.pending:
        scope.verified.pop(proof, None)
    scope.pending.clear()
    return compute()


@contextmanager
def daily_evidence_scope(db, user_id, *, allowed_library_keys=_UNSCOPED, refresh=False, stamp=None):
    """Only an explicitly scoped home ranking may reuse recent positive evidence."""
    key = None
    if allowed_library_keys is not _UNSCOPED:
        allowed = None if allowed_library_keys is None else tuple(sorted(allowed_library_keys))
        key = (user_id, allowed)
    token = _request_evidence.set(_HomeEvidence(db, user_id, key, refresh, stamp))
    try:
        yield
    finally:
        _request_evidence.reset(token)


def daily_plot_map(db, user_id, conn, tags):
    """Read the covering index once per requested tag within a home request.

    Decks and single recommendations choose their own top tags and weights.
    Share only raw postings, with the tag order of the (tag_name, canonical_key)
    index so explanations and tie-breaking remain stable.
    """
    scope = _request_evidence.get()
    postings = {}
    if scope and scope.db is db and scope.owner == user_id:
        version = db.version("media_plot_tags")
        if scope.plot_version != version:
            scope.plot_postings.clear()
            scope.plot_version = version
        postings = scope.plot_postings
    ordered = sorted(set(tags))
    missing = [tag for tag in ordered if tag not in postings]
    if missing:
        postings.update((tag, json.loads(keys)) for tag, keys in conn.execute(
            "SELECT tag_name,json_group_array(canonical_key) FROM media_plot_tags "
            "WHERE tag_name IN (SELECT value FROM json_each(?)) GROUP BY tag_name",
            (json.dumps(missing),)))
    result = defaultdict(list)
    for tag in ordered:
        for ck in postings.get(tag, ()):
            result[ck].append(tag)
    return result


def load_visual_signals(db, user_id: int, candidate_cks) -> dict:
    keys = frozenset(candidate_cks)
    with _visual_lock:
        cache = _visual_caches.get(db)
        if cache is None:
            cache = _visual_caches[db] = (TTLCache(600, 1), TTLCache(300, 32), TTLCache(30, 4))
    catalog, preferences, ranking = cache
    proof_version = db.version("still_attrs")
    observations = catalog.get_or_create((), lambda: _parse_observations(db),
                                         version=proof_version, shared=True)
    version = (daily_inputs(db, user_id), db.version("still_likes", "favorites", "user_ratings", "history"))
    signals = preferences.get_or_create((user_id,), lambda: _load_visual_signals(db, user_id),
                                        version=version, shared=True)
    relevant = (keys | signals["_positive_cks"] | signals["liked_cks"]) & observations.keys()
    from server.ai.gallery.library import StillChecks
    scope = _request_evidence.get()
    if scope and (scope.db is not db or scope.owner != user_id):
        scope = None
    verified = scope.verified if scope else {}
    rank_only = bool(scope and scope.key is not None and not scope.refresh)
    weights = signals["user_term_weights"].copy()
    terms = defaultdict(set)
    needed = relevant
    if scope:
        # The banner and deck pools overlap but aren't identical. Every positive
        # and like is part of both passes, so only new unweighted rows remain.
        # Keep this within the request: another owner, proof generation, edit,
        # or the strict retry must never consume a speculative aggregate.
        visual_version = (proof_version, version, scope.strict)
        if scope.visual_version != visual_version:
            if scope.visual_version and scope.visual_version[:2] != visual_version[:2]:
                scope.verified.clear()
                scope.pending.clear()
                scope.hinted.clear()
            scope.visual_version = visual_version
            scope.visual_terms.clear()
            scope.visual_seen.clear()
        else:
            weights = scope.visual_weights.copy()
            needed = relevant.difference(scope.visual_seen)

    def accumulate():
        if not needed:
            return
        checks = StillChecks(db)
        # Cold and warm paths use precisely the same counting rule. A tag is
        # existential for a candidate but every positive photo adds to taste.
        strict = signals["_positive_cks"] | signals["liked_cks"] | signals["_recent_cks"]
        # A shared ref credited to a personal signal needs a live location
        # before the same proof can be reused in candidate scoring.
        for ck in (*strict.intersection(needed), *needed.difference(strict)):
            positive = ck in signals["_positive_cks"]
            summary = bool(rank_only and scope.stamp is not None and not scope.strict and ck not in strict)
            for ref, proof, review, tags in observations.get(ck, ()):
                weighted = positive or (ck, ref) in signals["liked_refs"]
                if rank_only and not weighted and ck in terms and tags <= terms[ck]:
                    continue
                if proof not in verified:
                    current = (rank_only and proof is not None and
                               ((review is not None and checks.current_review(proof, review, summary=summary))
                                or (summary and checks.receipt_hint(proof))))
                    verified[proof] = current or checks.valid(proof)
                    if current and summary and ref not in checks.locations:
                        scope.pending[proof] = review
                if verified[proof]:
                    if summary and proof in scope.pending:
                        scope.hinted[ck].append(proof)
                    terms[ck].update(tags)
                    if weighted:
                        weights.update(tags)

    if scope and scope.key is not None and not verified:
        # Fixed (non-sliding) 30s window for recommendation weights only. Never
        # cache failures, permission decisions, personal weights or image URLs.
        # Interactive searches and all image reads use their original validators.
        evidence_version = (proof_version, scope.stamp.gallery_revision if scope.stamp else 0,
                            daily_libraries(db), db.version(
            "users", "catalog_items", "catalog_sources", "personal_works",
            "smart_groups", "group_members", "personal_hidden_metadata", "removed_review_sources",
        ))

        def accepted():
            from itertools import islice
            valid = (proof for proof, ok in verified.items()
                     if ok and proof is not None and proof not in scope.pending)
            return frozenset(islice(valid, _MAX_RANKING_PROOFS))

        if scope.refresh:
            # A manual refresh must not join a simultaneous fast review.
            accumulate()
            ranking.clear(lambda key: key == scope.key)
            ranking.get_or_create(scope.key, accepted, version=evidence_version, shared=True)
        else:
            built = False

            def build():
                nonlocal built
                accumulate()
                built = True
                return accepted()

            recent = ranking.get_or_create(scope.key, build, version=evidence_version, shared=True)
            if not built:
                verified.update(dict.fromkeys(recent, True))
                accumulate()
    else:
        accumulate()
    if scope:
        scope.visual_seen.update(needed)
        scope.visual_terms.update(terms)
        scope.visual_weights = weights.copy()
        terms = {ck: scope.visual_terms[ck].copy() for ck in relevant if ck in scope.visual_terms}
    return {"ck_terms": dict(terms), "user_term_weights": weights,
            "liked_cks": signals["liked_cks"].copy(), "reduced_terms": signals["reduced_terms"].copy()}


def _parse_observations(db):
    # Only database facts are shared. File validity and personal preferences are not.
    from server.ai.gallery.observations import parsed
    from server.ai.gallery.terms import ACTIVE_ONLY, FIXED, GROUPS, TERMS

    valid = {k for k, term in TERMS.items() if term.group in GROUPS and k not in ACTIVE_ONLY | FIXED}
    observations = defaultdict(list)
    for ck, ref, proof, review, tags, _ in parsed(db):
        terms = tags & valid
        if terms:
            observations[ck].append((ref, proof, review, terms))
    return dict(observations)


def _load_visual_signals(db, user_id: int) -> dict:
    """Load personal positives and preferences separately from the still catalog."""
    from server.ai.gallery.terms import ACTIVE_ONLY, FIXED, GROUPS, TERMS

    valid = {k for k, term in TERMS.items() if term.group in GROUPS and k not in ACTIVE_ONLY | FIXED}
    weights = Counter()
    with db.user_db() as conn:
        likes = list(conn.execute("SELECT canonical_key,url FROM still_likes WHERE user_id=?", (user_id,)))
        liked_cks = {r[0] for r in likes}
        liked_refs = {(r[0], r[1]) for r in likes}
        positives = {r[0] for r in conn.execute("SELECT canonical_key FROM favorites WHERE user_id=? UNION SELECT canonical_key FROM user_ratings WHERE user_id=? AND score>=4 UNION SELECT canonical_key FROM history WHERE user_id=? AND (finished=1 OR (duration>0 AND position>=duration*0.4))", (user_id, user_id, user_id))}
        positives -= {r[0] for r in conn.execute("SELECT canonical_key FROM user_ratings WHERE user_id=? AND score<=2", (user_id,))}
        recent = {r[0] for r in conn.execute(
            "SELECT canonical_key FROM history WHERE user_id=? AND (finished=1 OR "
            "(duration>0 AND position>=duration*0.35))", (user_id,))}
        row = conn.execute("SELECT value_json,is_secret FROM app_settings WHERE key=?", (f"visual_gallery_v1:{user_id}",)).fetchone()
        try:
            state = json.loads(row[0]) if row else {}
            if not isinstance(state, dict) or (row and (row[1] != 1 or state.get("owner") != user_id)):
                state = {}
        except (ValueError, TypeError):
            state = {}
        reduced = state.get("reduced") or {}
        reduced = set(reduced) & valid if isinstance(reduced, dict) else set()
        prefs = state.get("prefs") if isinstance(state.get("prefs"), dict) else {}
        if not prefs.get("paused") and prefs.get("personalized") is not False:
            for bucket in ("visits", "saved"):
                records = state.get(bucket) or {}
                if not isinstance(records, dict):
                    continue
                for record in records.values():
                    if not isinstance(record, dict):
                        continue
                    query = record.get("query") or {}
                    groups = query.get("groups", []) if isinstance(query, dict) else []
                    for group in groups if isinstance(groups, list) else []:
                        if isinstance(group, list):
                            weights.update({v for v in group if isinstance(v, str) and v in valid})
    return {"liked_refs": liked_refs, "_positive_cks": positives, "liked_cks": liked_cks, "_recent_cks": recent,
            "user_term_weights": weights, "reduced_terms": reduced}


def _recent_anchors(rows, ctx, ratings, favorites):
    engaged = favorites | {key for key, rating in ratings.items() if rating >= 4}
    history = ctx.get("hist_rows") or []
    for h in history:
        try:
            if h.get("finished") or (float(h.get("duration") or 0) > 0 and float(h.get("position") or 0) >= float(h["duration"]) * .35):
                engaged.add(h["canonical_key"])
        except (TypeError, ValueError, KeyError):
            continue
    dates = {h["canonical_key"]: str(h.get("played_at") or "") for h in history}
    return sorted((r for r in rows if r["canonical_key"] in engaged),
                  key=lambda r: dates.get(r["canonical_key"], ""), reverse=True)[:4]


def _two_matches(postings):
    """Count each feature once per row, even when the row repeats a credit."""
    once, twice = set(), set()
    for indices in postings:
        twice.update(once & indices)
        once.update(indices)
    return twice


def _deck_credits(db):
    """Shared actor table only. Private cast and all membership decisions stay owner-scoped."""
    from server.db.actor_identity import spelling, words

    with db.catalog_db() as conn:
        profiles = list(packed_rows(conn, "SELECT id,canonical_name,gender,aliases_json FROM actors",
                                    columns=("id", "canonical_name", "gender", "aliases_json")))
    male_names, actress_names = set(), set()
    names_to_ids = {}
    verified_females = {}
    for actor_id, name, gender, aliases in profiles:
        gender = str(gender or "").strip().lower()
        if gender in ("female", "f", "女"):
            verified_females[actor_id] = str(name).strip()
        target = male_names if gender in ("male", "m", "男") else actress_names
        target.add(str(name).strip())
        for credit in ([name, *words(aliases)] if aliases != "[]" else [name]):
            if isinstance(credit, str) and credit.strip():
                key = spelling(credit)
                if names_to_ids.setdefault(key, actor_id) != actor_id:
                    names_to_ids[key] = None  # Ambiguous even when only one profile is female.
    return male_names, actress_names, verified_females, names_to_ids


def build_daily_decks(db, candidates, all_rows, user_ctx, mode, day, user_id, batch, limit_decks=4) -> list[dict[str, Any]]:
    """Build small, explainable decks from already permission-filtered rows."""
    from server.ai.gallery.terms import TERMS
    from server.db.actor_identity import spelling

    male_names, actress_names, verified_females, names_to_ids = user_ctx.get("_credits") or _deck_credits(db)
    female_cache = {}
    def female_id(name):
        if not isinstance(name, str):
            return None
        if name not in female_cache:
            actor_id = names_to_ids.get(spelling(name))
            female_cache[name] = actor_id if actor_id in verified_females else None
        return female_cache[name]
    def non_male(name):
        return bool(name and name.strip() not in male_names)

    with db.user_db() as conn:
        excluded = set(daily_dismissals(conn, user_id))
        excluded.update(r[0] for r in conn.execute("SELECT canonical_key FROM tombstone_ledger WHERE user_id=?", (user_id,)))
    ratings = user_ctx.get("ratings", {})
    excluded.update(k for k, score in ratings.items() if score <= 2)
    def safe(rows):
        return [r for r in rows if r.get("canonical_key") not in excluded and str(r.get("content_type") or "").lower() != "clip" and not r.get("home_hidden")]
    candidates, all_rows = safe(candidates), safe(all_rows)
    vis = user_ctx.get("visual_signals") or {}
    ck_terms = vis.get("ck_terms") or {}
    reduced = set(vis.get("reduced_terms") or ())
    weights = vis.get("user_term_weights") or Counter()
    terms = [t for t, w in sorted(weights.items(), key=lambda x: (-x[1], x[0])) if w > 0 and t in TERMS and t not in reduced and t not in _BLAND_ANCHORS][:24]
    plot_w = user_ctx.get("plot_w") or Counter()
    plots = [t for t, w in sorted(plot_w.items(), key=lambda x: (-x[1], x[0])) if w > 0][:32]
    chapter_counts = user_ctx.get("chapter_counts") or {}
    stories = set(user_ctx.get("story_cks") or ())
    subs = set(user_ctx.get("sub_cks") or ())
    versions = user_ctx.get("version_tags_by_ck") or {}
    ready = {"破解", "无码", "LTX", "4K", "中字"}
    results = []
    def ck(row): return row["canonical_key"]
    def has_term(row, term): return term in ck_terms.get(ck(row), ()) and term not in reduced
    term_set, plot_set = set(terms), set(plots)
    directors = [d for d, w in sorted((user_ctx.get("director_w") or {}).items(), key=lambda x: -x[1]) if w > 0][:20]
    studios = [s for s, w in sorted((user_ctx.get("studio_w") or {}).items(), key=lambda x: -x[1]) if w > 0][:20]
    director_set, studio_set = set(directors), set(studios)
    birthdays = {a for a in user_ctx.get("birthday_actors") or () if non_male(a)}
    actor_w = {a: w for a, w in (user_ctx.get("actor_w") or {}).items() if non_male(a)}
    followed = {a for a in user_ctx.get("followed_actors") or () if non_male(a)}
    spotlights = sorted(set(actor_w) | followed, key=lambda a: (-actor_w.get(a, 0), a))[:3]
    favorites = set(user_ctx.get("favs") or ())
    anchors = _recent_anchors(all_rows, user_ctx, ratings, favorites)
    # Recent echoes use all of the anchor's features, including tags below
    # the regular decks' top-N cutoffs. Only index those needed by a draw.
    actor_set, echo_studios = set(spotlights), set()
    for anchor in anchors:
        term_set.update(ck_terms.get(ck(anchor), ()))
        plot_set.update(anchor.get("ptags", ()))
        actor_set.update(anchor.get("actors", ()))
        if anchor.get("director"):
            director_set.add(anchor["director"])
        if anchor.get("studio"):
            echo_studios.add(anchor["studio"])
    by_actor, by_studio = defaultdict(set), defaultdict(set)
    by_term, by_plot, by_director, by_studio_year = (defaultdict(set) for _ in range(4))
    by_actor_all = defaultdict(list)
    # Integer positions preserve input order even when set intersections are used.
    for i, row in enumerate(candidates):
        for t in set(ck_terms.get(ck(row), ())) & term_set:
            by_term[t].add(i)
        for p in set(row.get("ptags", ())) & plot_set:
            by_plot[p].add(i)
        director, studio = row.get("director"), row.get("studio")
        if director in director_set:
            by_director[director].add(i)
        if studio in echo_studios:
            by_studio[studio].add(i)
        if studio in studio_set:
            year = str(row.get("release_date") or "")[:4]
            if year.isdigit():
                by_studio_year[(studio, int(year))].add(i)
        if actor_set:
            for actor in row.get("actors", ()):
                if actor in actor_set:
                    by_actor[actor].add(i)
    if birthdays:
        for row in all_rows:
            for actor in set(row.get("actors", ())) & birthdays:
                by_actor_all[actor].append(row)
    def indexed(indices):
        if len(indices) < 4:
            return []
        return [candidates[i] for i in sorted(indices)]
    family = {"visual_combo": "visual", "visual_twin": "visual", "visual_plot": "plot", "plot_night": "plot", "story_cinema": "plot", "birthday": "people", "people_universe": "people", "actor_spotlight": "people", "style_showcase": "showcase", "explore_gem": "explore", "cloud_gems": "explore"}
    family["recent_echo"] = "echo"
    descriptions = {
        "visual_combo": ("画面组合", "按剧照画面特征筛选未看作品。"),
        "visual_twin": ("收藏偏好", "根据你收藏的剧照与高分作品筛出的未看片单。"),
        "visual_plot": ("剧情与画面", "按题材与画面特征筛选未看作品。"),
        "plot_night": ("剧情章节", "已生成剧情章节时间轴，可按段落跳看。"),
        "story_cinema": ("伴读小说", "已生成图文视觉小说，可边读边看。"),
        "birthday": ("今日生日", "按评分排列的代表作与未看作品。"),
        "people_universe": ("多人共演", "两位及以上你关注或常看的女优同台出演。"),
        "style_showcase": ("一人一作", "同一画面特征下，每位女优仅选评分最高的一部未看作品。"),
        "explore_gem": ("高分新面孔", "评分较高、且不在你常看名单中的女优作品。"),
        "cloud_gems": ("云端高分", "云盘挂载库中评分较高的未看作品。"),
        "watch_later_ready": ("稍后再看", "你标记稍后再看的作品中，已配齐中文字幕或高清版本。"),
        "high_spec": ("中字高清", "同时带有中文字幕与破解或无码版本的未看作品。"),
        "rewatch": ("旧片重温", "曾标记喜欢或高分、距今较久的作品。"),
        "director_gems": ("导演作品", "这位导演执导、你尚未看过的作品。"),
        "era_capsule": ("厂牌年代", "该厂牌这一时期的未看作品。"),
        "recent_echo": ("相似延伸", "根据最近看过的作品，匹配相近剧情与画面特征。"),
        "actor_spotlight": ("常看演员", "按评分与字幕完整度排列的未看作品。"),
    }
    def explain(row):
        key = ck(row)
        reasons = [next((a for a in row.get("actors") or [] if non_male(a)), "")]
        reasons = [a for a in reasons if a]
        rating = float(row.get("rating_val") or 0)
        if rating:
            reasons.append(f"{rating:g} 分")
        if key in subs:
            reasons.append("中文字幕")
        if chapter_counts.get(key):
            reasons.append(f"含 {chapter_counts[key]} 个剧情章节")
        if key in stories:
            reasons.append("已生成伴读视觉小说")
        if len(reasons) < 2:
            reasons.extend(TERMS[t].name for t in terms if has_term(row, t))
        return " · ".join(reasons[:3]) or "根据你的片库挑选"
    def rank(deck):
        # Selection shuffles every eligible theme before inspecting overlap.
        # Preserve that draw, but rank only themes that reach an overlap check.
        if "_keys" in deck:
            return deck["_keys"]
        pool = deck.pop("_pool")
        kind = deck["kind"]
        if kind in ("actor_spotlight", "birthday"):
            rows = nsmallest(14, pool, key=lambda r: (-float(r.get("rating_val") or 0),
                             -(ck(r) in subs), ck(r)))
        else:
            rows = nsmallest(14, pool, key=lambda r: (-taste_score(r), ck(r)))
        deck["_rows"] = rows
        deck["_keys"] = frozenset(ck(r) for r in rows)
        return deck["_keys"]
    def add(kind, title, rows, save_mode="snapshot", rules=None, tags=None):
        unique = {ck(r): r for r in rows}
        if len(unique) < 4:
            return False
        badge, subtitle = descriptions.get(kind, ("每日灵感", "根据你的片库与偏好挑选。"))
        deck = {"id": kind, "kind": kind, "badge": badge, "title": title,
                "subtitle": subtitle, "formula_tags": tags or [], "_archetype": family.get(kind, "spec_or_classic"),
                "save_mode": save_mode, "save_rules": rules or {}, "count": min(len(unique), 14),
                "_pool": tuple(unique.values())}
        if kind == "people_universe":
            # The title itself is the theme key, so leaders are needed first.
            rank(deck)
            counts = Counter(verified_females[a] for row in deck["_rows"] for a in
                             {female_id(n) for n in row.get("actors") or ()} & people)
            leaders = sorted(counts, key=lambda a: (-counts[a], a))[:2]
            deck["title"] = f"{leaders[0]}、{leaders[1]}等多人共演" if len(leaders) == 2 else "常看女优的多人共演"
        results.append(deck)
        return True
    director_w = user_ctx.get("director_w") or {}
    studio_w = user_ctx.get("studio_w") or {}
    scores = {}
    def taste_score(row):
        # A title can be in dozens of decks. All signals are read-only in
        # this draw. Use row identity to keep separate input records distinct.
        key = id(row)
        if key not in scores:
            scores[key] = score_row(row)
        return scores[key]
    def score_row(row):
        key = ck(row)
        return (sum(weights.get(t, 0) for t in ck_terms.get(key, ()) if t not in reduced and t not in _BLAND_ANCHORS)
                + sum(plot_w.get(t, 0) for t in row.get("ptags", ()))
                + sum(actor_w.get(a, 0) + (1 if a in followed else 0) for a in row.get("actors", ()))
                + director_w.get(row.get("director"), 0) + studio_w.get(row.get("studio"), 0)
                + float(row.get("rating_val") or 0) / 2 + bool(key in subs)
                + len(ready.intersection(versions.get(key, ()))) + bool(chapter_counts.get(key)) + bool(key in stories))
    for actor in spotlights:
        rows = indexed(by_actor[actor])
        add("actor_spotlight", f"{actor} · 未看作品", rows, "dynamic", {"actor": actor, "unwatched": True}, [actor])
    for anchor in anchors:
        visual = set(ck_terms.get(ck(anchor), ())) - reduced - _BLAND_ANCHORS
        plot = set(anchor.get("ptags", ()))
        actors = set(anchor.get("actors", ()))
        postings = [by_plot[p] for p in plot] + [by_term[t] for t in visual] + [by_actor[a] for a in actors]
        if anchor.get("director"):
            postings.append(by_director[anchor["director"]])
        if anchor.get("studio"):
            postings.append(by_studio[anchor["studio"]])
        matches = (r for r in indexed(_two_matches(postings)) if ck(r) != ck(anchor))
        label = anchor.get("number") or anchor.get("title") or ck(anchor)
        add("recent_echo", f"与《{label}》题材相近", matches, tags=[str(label)])
    # Attribute a showcase only when the catalog identifies a single actress.
    showcases = []
    for term in terms:
        info = TERMS[term]
        if not info.person or info.group not in ("outfit", "look", "state"):
            continue
        showcase = {}
        for row in sorted(indexed(by_term[term]), key=lambda r: (-float(r.get("rating_val") or 0), ck(r))):
            names = list(dict.fromkeys(a for a in row.get("actors", []) if non_male(a)))
            if len(names) == 1 and names[0] in actress_names and has_term(row, term):
                showcase.setdefault(names[0], row)
                if len(showcase) == 12:
                    break  # Both showcase priority and its ordered sample cap at 12.
        if len(showcase) >= 4:
            showcases.append((len(showcase), weights[term], term, list(showcase.values())))
    for _, weight, term, rows in sorted(showcases, key=lambda x: (-x[0], -x[1], x[2]))[:4]:
        title = f"{TERMS[term].name} · {len(rows)} 位女优各选一部"
        if add("style_showcase", title, rows, "dynamic", {"visual_terms": [term], "unwatched": True},
               [TERMS[term].name, "\u7fa4\u50cf", "\u672a\u770b"]):
            results[-1]["badge"] = "一人一作"
            results[-1]["_weight"] = weight
    triads = []
    top_terms = terms[:12]
    for a in (t for t in top_terms if TERMS[t].group == "scene"):
        for b in (t for t in top_terms if TERMS[t].group in ("look", "outfit")):
            for c in (t for t in top_terms if TERMS[t].group in ("action", "state")):
                tri_idx = by_term[a] & by_term[b] & by_term[c]
                if len(tri_idx) >= 4:
                    triads.append((weights[a] + weights[b] + weights[c], a, b, c, tri_idx))
    for _, a, b, c, tri_idx in sorted(triads, key=lambda x: (-x[0], x[1], x[2], x[3]))[:2]:
        count = len(tri_idx)
        title = f"{TERMS[a].name} · {TERMS[b].name} · {TERMS[c].name}"
        if add("visual_combo", title, indexed(tri_idx), "dynamic", {"visual_terms": [a, b, c], "unwatched": True}, [TERMS[a].name, TERMS[b].name, TERMS[c].name]):
            results[-1]["subtitle"] = f"剧照同时包含这三项画面特征，共 {count} 部未看作品。"
    combos = []
    for i, t in enumerate(terms):
        for u in terms[i+1:]:
            if TERMS[u].group != TERMS[t].group:
                indices = by_term[t] & by_term[u]
                if len(indices) >= 4:
                    combos.append((weights[t] + weights[u], len(indices), t, u, indices))
    for _, count, t, u, indices in sorted(combos, key=lambda x: (-x[0], -x[1], x[2], x[3]))[:5]:
        title = f"{TERMS[t].name} × {TERMS[u].name}"
        if add("visual_combo", title, indexed(indices), "dynamic", {"visual_terms": [t, u], "unwatched": True}, [TERMS[t].name, TERMS[u].name]):
            results[-1]["subtitle"] = f"剧照同时包含「{TERMS[t].name}」与「{TERMS[u].name}」，共 {count} 部未看作品。"
    for t in terms[:max(0, 6 - min(6, len(combos)))]:
        if add("visual_combo", f"{TERMS[t].name} · 未看作品", indexed(by_term[t]), "dynamic", {"visual_terms": [t], "unwatched": True}, [TERMS[t].name]):
            results[-1]["badge"] = "画面特征"
            results[-1]["subtitle"] = f"剧照包含「{TERMS[t].name}」特征的未看作品。"
    liked = set(vis.get("liked_cks") or ()) | {k for k, v in ratings.items() if v == 5}
    reference = set().union(*(ck_terms.get(k, set()) for k in liked)) - reduced - _BLAND_ANCHORS if liked else set()
    if reference:
        twin = [r for r in candidates if len((ck_terms.get(ck(r), set()) - reduced) & reference) >= 2]
        add("visual_twin", "与收藏剧照画风相近", twin)
    # The count is only a threshold here. Traverse by the original priority
    # and stop at the same first five eligible intersections.
    intersections = sorted((-(weights[t] + plot_w[p]), t, p) for t in terms for p in plots)
    accepted = 0
    for _, t, p in intersections:
        indices = by_term[t] & by_plot[p]
        if len(indices) < 4:
            continue
        accepted += 1
        if add("visual_plot", f"{p} × {TERMS[t].name}", indexed(indices), "dynamic", {"visual_terms": [t], "plot_tags": [p], "unwatched": True}, [TERMS[t].name, p]):
            results[-1]["subtitle"] = f"同时包含「{p}」题材与「{TERMS[t].name}」画面的未看作品。"
        if accepted == 5:
            break
    for p in plots[:4]:
        add("plot_night", f"{p} · 已切分章节", [r for r in indexed(by_plot[p]) if chapter_counts.get(ck(r), 0)], "dynamic", {"plot_tags": [p], "has_chapters": True, "unwatched": True}, [p])
    add("story_cinema", "配有伴读小说的作品", [r for r in all_rows if ck(r) in stories], "dynamic", {"has_story": True})
    for actor in (a for a in user_ctx.get("birthday_actors") or [] if non_male(a)):
        if add("birthday", f"{actor} · 作品集", by_actor_all[actor], "dynamic", {"actor": actor}): break
    people = {female_id(a) for a in followed | set(actor_w)} - {None}
    people_rows = [r for r in candidates if len(r.get("actors", ())) >= 2
                   and len({female_id(a) for a in r["actors"]} & people) >= 2] if len(people) >= 2 else []
    add("people_universe", "常看女优的多人共演", people_rows)
    for director in directors:
        add("director_gems", f"{director}执导 · 未看作品", indexed(by_director[director]), "dynamic", {"director": director, "unwatched": True}, [director])
    later = user_ctx.get("watch_later_dates") or {}
    add("watch_later_ready", "稍后再看 · 已有字幕或高清源", [r for r in candidates if ck(r) in later and (ck(r) in subs or ready.intersection(versions.get(ck(r), ())))])
    high = {"破解", "无码", "LTX"}
    add("high_spec", "中文字幕 · 破解与无码未看", [r for r in candidates if ck(r) in subs and high.intersection(versions.get(ck(r), ()))], "dynamic", {"has_sub": True, "version_tags": list(sorted(high)), "unwatched": True})
    as_of = dt.date.fromisoformat(str(day))
    hist = {r["canonical_key"]: r for r in user_ctx.get("hist_rows", [])}
    def rewatch(r):
        key = ck(r)
        if key not in favorites and ratings.get(key, 0) < 4: return False
        h = hist.get(key)
        if not h: return False
        try:
            progress = float(h["position"] or 0) / float(h["duration"] or 1)
            old = (as_of - dt.date.fromisoformat(str(h["played_at"])[:10])).days >= 45
            return old or (not h["finished"] and .15 <= progress <= .60)
        except (ValueError, TypeError, KeyError): return False
    add("rewatch", "高分已看 · 值得重看", [r for r in all_rows if rewatch(r)])
    for studio in studios:
        years = sorted((y for s, y in by_studio_year if s == studio), reverse=True)
        for y in years:
            indices = set().union(*(by_studio_year.get((studio, year), set()) for year in range(y - 3, y + 1)))
            add("era_capsule", f"{studio} · {y-3}–{y}", indexed(indices), "dynamic", {"studio": studio, "year_from": y-3, "year_to": y, "unwatched": True}, [studio])
    known = {a for a in user_ctx.get("watched_actors") or () if non_male(a)}
    add("explore_gem", "7.5 分以上 · 未看过的演员", [r for r in candidates if float(r.get("rating_val") or 0) >= 7.5 and any(non_male(a) for a in r.get("actors", [])) and not set(r["actors"]) & known])
    add("cloud_gems", "云端片库 · 高分未看", [r for r in candidates if r.get("no_local") and float(r.get("rating_val") or 0) >= 7])
    priority = {"visual": {"style_showcase", "visual_combo", "visual_twin", "visual_plot"}, "plot": {"plot_night", "visual_plot", "story_cinema"}, "explore": {"style_showcase", "explore_gem", "birthday", "era_capsule"}}.get(mode, set())
    # The previous batch is computed from the same immutable candidate pool. A
    # scarce pool may return fewer decks rather than silently repeat a theme.
    previous = set()
    selected = []
    showcase_themes = {str(d["formula_tags"][0]).casefold() for d in results if d["kind"] == "style_showcase"}
    for current in range(max(0, int(batch)) + 1):
        draw = random.Random(int(hashlib.sha256(f"{day}:{user_id}:{mode}:b{current}:decks".encode()).hexdigest(), 16))
        order = list(results)
        draw.shuffle(order)
        order.sort(key=lambda d: (d["kind"] not in priority,
                                  not (mode in ("visual", "all", "explore") and d["kind"] == "style_showcase"),
                                  mode == "visual" and d["kind"] != "visual_combo",
                                  draw.expovariate(max(float(d.get("_weight", 1)), .01))))
        selected, used = [], set()
        families = set()
        for require_new_family in (True, False):
            for deck in order:
                theme = str((deck.get("formula_tags") or [deck["title"]])[0]).casefold()
                if theme in previous or theme in used or (require_new_family and deck["_archetype"] in families):
                    continue
                if deck["kind"] == "style_showcase" and any(d["kind"] == "style_showcase" for d in selected):
                    continue
                if deck["kind"] != "style_showcase" and theme in showcase_themes:
                    continue
                keys = rank(deck)
                if all(len(keys & other["_keys"]) / min(len(keys), other["count"]) <= .45 for other in selected):
                    selected.append(deck)
                    used.add(theme)
                    families.add(deck["_archetype"])
                if len(selected) >= limit_decks:
                    break
            if len(selected) >= limit_decks:
                break
        previous = used
    return [{**{k: v for k, v in deck.items() if not k.startswith("_")},
             "items": [{"canonical_key": ck(r), "id": int(r["id"]), "deck_reason": explain(r)}
                       for r in deck["_rows"]]} for deck in selected]


def daily_dismissals(conn, user_id: int, *, now: dt.datetime | None = None) -> dict[str, str]:
    """Read only valid, unexpired dismissals; malformed data never broadens a filter."""
    now = now or dt.datetime.now(dt.timezone.utc)
    row = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (f"daily_dismiss_v1:{user_id}",)).fetchone()
    try:
        data = json.loads(row[0]) if row else {}
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    valid = []
    for key, value in data.items():
        try:
            stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=dt.timezone.utc)
            age = now - stamp
            if isinstance(key, str) and key and dt.timedelta(0) <= age < dt.timedelta(days=7):
                valid.append((stamp, key, value))
        except (ValueError, TypeError, AttributeError, OverflowError):
            continue
    valid.sort(reverse=True)
    return {key: value for _, key, value in valid[:200]}


def dismiss_item(db, user_id: int, canonical_key: str) -> None:
    with db.user_db() as conn:
        # Serialize the read/modify/write so concurrent dismissals are retained.
        conn.execute("BEGIN IMMEDIATE")
        values = daily_dismissals(conn, user_id)
        values.pop(canonical_key, None)
        values = dict(list(values.items())[:199])
        values[canonical_key] = utc_now_iso()
        conn.execute(
            "INSERT INTO app_settings(key,value_json,is_secret,updated_at) VALUES(?,?,1,?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,is_secret=1,updated_at=excluded.updated_at",
            (f"daily_dismiss_v1:{user_id}", json.dumps(values, ensure_ascii=False), utc_now_iso()),
        )
