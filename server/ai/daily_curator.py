"""Small, local helpers shared by daily recommendation entry points."""
from __future__ import annotations

import datetime as dt
import json
from collections import Counter, defaultdict
import hashlib
import random
import threading
import weakref
from typing import Any

from server.cache import TTLCache
from server.db.connection import utc_now_iso

_BLAND_ANCHORS = frozenset({"landscape", "portrait", "pair", "alone", "crowd", "half-body", "full-body", "close", "wide", "standing", "seated", "clothed", "long-hair", "black-hair", "brown-hair", "bangs"})

_visual_caches = weakref.WeakKeyDictionary()
_visual_lock = threading.Lock()

def load_visual_signals(db, user_id: int, candidate_cks) -> dict:
    keys = frozenset(candidate_cks)
    with _visual_lock:
        cache = _visual_caches.get(db)
        if cache is None:
            cache = _visual_caches[db] = TTLCache(300, 32)
    version = db.version("still_attrs", "still_likes", "favorites", "user_ratings", "history", "app_settings")
    signals = cache.get_or_create((user_id,), lambda: _load_visual_signals(db, user_id, None), version=version, shared=True)
    relevant = keys | signals["_positive_cks"] | signals["liked_cks"]
    from server.ai.gallery.library import StillChecks
    checks = StillChecks(db)
    weights = signals["user_term_weights"].copy()
    terms = defaultdict(set)
    for ck in relevant:
        for proof, tags, positive in signals["observations"].get(ck, ()):
            if checks.valid(proof):
                terms[ck].update(tags)
                if positive:
                    weights.update(tags)
    return {"ck_terms": dict(terms), "user_term_weights": weights,
            "liked_cks": signals["liked_cks"].copy(), "reduced_terms": signals["reduced_terms"].copy()}


def _load_visual_signals(db, user_id: int, candidate_cks) -> dict:
    """Read observed gallery concepts and owner-scoped positive signals."""
    from server.ai.gallery.terms import ACTIVE_ONLY, FIXED, GROUPS, TERMS

    valid = {k for k, term in TERMS.items() if term.group in GROUPS and k not in ACTIVE_ONLY | FIXED}
    from server.ai.gallery.library import still_proof
    observations = defaultdict(list)
    weights = Counter()
    with db.user_db() as conn:
        likes = list(conn.execute("SELECT canonical_key,url FROM still_likes WHERE user_id=?", (user_id,)))
        liked_cks = {r[0] for r in likes}
        liked_refs = {(r[0], r[1]) for r in likes}
        positives = {r[0] for r in conn.execute("SELECT canonical_key FROM favorites WHERE user_id=? UNION SELECT canonical_key FROM user_ratings WHERE user_id=? AND score>=4 UNION SELECT canonical_key FROM history WHERE user_id=? AND (finished=1 OR (duration>0 AND position>=duration*0.4))", (user_id, user_id, user_id))}
        positives -= {r[0] for r in conn.execute("SELECT canonical_key FROM user_ratings WHERE user_id=? AND score<=2", (user_id,))}
        for ck, ref, raw in conn.execute("SELECT canonical_key,still_ref,attrs_json FROM still_attrs"):
            try:
                data = json.loads(raw)
                proof = data.get("gallery_v1", {})
                labels = proof.get("labels", [])
                subjects = proof.get("subjects", [])
                values = list(labels) if isinstance(labels, list) else []
                if isinstance(subjects, list):
                    for subject in subjects:
                        if isinstance(subject, list):
                            values.extend(subject)
                terms = {v for v in values if isinstance(v, str) and v in valid}
            except (ValueError, TypeError, AttributeError):
                continue
            if terms:
                observations[ck].append((still_proof(ref, data), terms, ck in positives or (ck, ref) in liked_refs))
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
    return {"observations": observations, "_positive_cks": positives, "liked_cks": liked_cks,
            "user_term_weights": weights, "reduced_terms": reduced}


def build_daily_decks(db, candidates, all_rows, user_ctx, mode, day, user_id, batch, limit_decks=4) -> list[dict[str, Any]]:
    """Build small, explainable decks from already permission-filtered rows."""
    from server.ai.gallery.terms import TERMS
    from server.db.actor_identity import spelling, words

    with db.catalog_db() as conn:
        profiles = list(conn.execute("SELECT id, canonical_name, gender, aliases_json FROM actors"))
    male_names = {str(name).strip() for _, name, gender, _ in profiles
                  if str(gender or "").strip().lower() in ("male", "m", "男")}
    actress_names = {str(name).strip() for _, name, gender, _ in profiles
                     if str(gender or "").strip().lower() not in ("male", "m", "男")}
    names_to_ids = defaultdict(set)
    verified_females = {}
    for actor_id, name, gender, aliases in profiles:
        if str(gender or "").strip().lower() in ("female", "f", "女"):
            verified_females[actor_id] = str(name).strip()
        for credit in [name, *words(aliases)]:
            if isinstance(credit, str) and credit.strip():
                names_to_ids[spelling(credit)].add(actor_id)
    def female_id(name):
        ids = names_to_ids.get(spelling(name), set()) if isinstance(name, str) else set()
        if len(ids) == 1:
            actor_id = next(iter(ids))
            if actor_id in verified_females:
                return actor_id
        return None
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
    def has_term(row, term): return term in ck_terms.get(ck(row), set()) and term not in reduced
    term_set, plot_set = set(terms), set(plots)
    directors = [d for d, w in sorted((user_ctx.get("director_w") or {}).items(), key=lambda x: -x[1]) if w > 0][:20]
    studios = [s for s, w in sorted((user_ctx.get("studio_w") or {}).items(), key=lambda x: -x[1]) if w > 0][:20]
    director_set, studio_set = set(directors), set(studios)
    birthdays = {a for a in user_ctx.get("birthday_actors") or () if non_male(a)}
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
        year = str(row.get("release_date") or "")[:4]
        if studio in studio_set and year.isdigit():
            by_studio_year[(studio, int(year))].add(i)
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
    def add(kind, title, rows, save_mode="snapshot", rules=None, tags=None):
        unique = {ck(r): r for r in rows}
        if len(unique) < 4:
            return False
        if kind in ("actor_spotlight", "birthday"):
            rows = sorted(unique.values(), key=lambda r: (-float(r.get("rating_val") or 0),
                                                           -(ck(r) in subs), ck(r)))[:14]
        else:
            rows = sorted(unique.values(), key=lambda r: (-taste_score(r), ck(r)))[:14]
        if kind == "people_universe":
            counts = Counter(verified_females[a] for row in rows for a in
                             {female_id(n) for n in row.get("actors") or ()} & people)
            leaders = sorted(counts, key=lambda a: (-counts[a], a))[:2]
            title = f"{leaders[0]}、{leaders[1]}等多人共演" if len(leaders) == 2 else "常看女优的多人共演"
        badge, subtitle = descriptions.get(kind, ("每日灵感", "根据你的片库与偏好挑选。"))
        results.append({"id": kind, "kind": kind, "badge": badge, "title": title,
                        "subtitle": subtitle, "formula_tags": tags or [], "_archetype": family.get(kind, "spec_or_classic"),
                        "save_mode": save_mode, "save_rules": rules or {}, "count": len(rows),
                        "items": [{"canonical_key": ck(r), "id": int(r["id"]), "deck_reason": explain(r)} for r in rows]})
        return True
    actor_w = {a: w for a, w in (user_ctx.get("actor_w") or {}).items() if non_male(a)}
    director_w = user_ctx.get("director_w") or {}
    studio_w = user_ctx.get("studio_w") or {}
    followed = {a for a in user_ctx.get("followed_actors") or () if non_male(a)}
    def taste_score(row):
        key = ck(row)
        return (sum(weights.get(t, 0) for t in ck_terms.get(key, ()) if t not in reduced and t not in _BLAND_ANCHORS)
                + sum(plot_w.get(t, 0) for t in row.get("ptags", ()))
                + sum(actor_w.get(a, 0) + (1 if a in followed else 0) for a in row.get("actors", ()))
                + director_w.get(row.get("director"), 0) + studio_w.get(row.get("studio"), 0)
                + float(row.get("rating_val") or 0) / 2 + bool(key in subs)
                + len(ready.intersection(versions.get(key, ()))) + bool(chapter_counts.get(key)) + bool(key in stories))
    for actor in sorted(set(actor_w) | followed, key=lambda a: (-actor_w.get(a, 0), a))[:3]:
        rows = sorted((r for r in candidates if actor in r.get("actors", ())), key=lambda r: (-taste_score(r), ck(r)))
        add("actor_spotlight", f"{actor} · 未看作品", rows, "dynamic", {"actor": actor, "unwatched": True}, [actor])
    engaged = set(user_ctx.get("favs") or ()) | {key for key, rating in ratings.items() if rating >= 4}
    history = user_ctx.get("hist_rows") or []
    for h in history:
        try:
            if h.get("finished") or (float(h.get("duration") or 0) > 0 and float(h.get("position") or 0) >= float(h["duration"]) * .35):
                engaged.add(h["canonical_key"])
        except (TypeError, ValueError, KeyError):
            continue
    history_dates = {h["canonical_key"]: str(h.get("played_at") or "") for h in history}
    anchors = sorted((r for r in all_rows if ck(r) in engaged),
                     key=lambda r: history_dates.get(ck(r), ""), reverse=True)[:4]
    for anchor in anchors:
        def shared(row):
            visual = (set(ck_terms.get(ck(anchor), ())) & set(ck_terms.get(ck(row), ()))) - reduced - _BLAND_ANCHORS
            plot = set(anchor.get("ptags", ())) & set(row.get("ptags", ()))
            actors = set(anchor.get("actors", ())) & set(row.get("actors", ()))
            return len(visual) + len(plot) + len(actors) + bool(anchor.get("director") and anchor.get("director") == row.get("director")) + bool(anchor.get("studio") and anchor.get("studio") == row.get("studio"))
        matches = sorted((r for r in candidates if ck(r) != ck(anchor) and shared(r) >= 2), key=lambda r: (-shared(r), -taste_score(r), ck(r)))
        label = anchor.get("number") or anchor.get("title") or ck(anchor)
        add("recent_echo", f"与《{label}》题材相近", matches, tags=[str(label)])
    # Attribute a showcase only when the catalog identifies a single actress.
    showcases = []
    for term in terms:
        info = TERMS[term]
        if not info.person or info.group not in ("outfit", "look", "state"):
            continue
        by_actor = {}
        for row in sorted(indexed(by_term[term]), key=lambda r: (-float(r.get("rating_val") or 0), ck(r))):
            names = list(dict.fromkeys(a for a in row.get("actors", []) if non_male(a)))
            if len(names) == 1 and names[0] in actress_names and has_term(row, term):
                by_actor.setdefault(names[0], row)
        if len(by_actor) >= 4:
            showcases.append((min(len(by_actor), 12), weights[term], term, list(by_actor.values())[:12]))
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
        twin.sort(key=lambda r: (-len((ck_terms.get(ck(r), set()) - reduced) & reference) / len((ck_terms.get(ck(r), set()) - reduced) | reference), ck(r)))
        add("visual_twin", "与收藏剧照画风相近", twin)
    intersections = [(weights[t] + plot_w[p], t, p, by_term[t] & by_plot[p]) for t in terms for p in plots if len(by_term[t] & by_plot[p]) >= 4]
    for _, t, p, indices in sorted(intersections, key=lambda x: (-x[0], x[1], x[2]))[:5]:
        if add("visual_plot", f"{p} × {TERMS[t].name}", indexed(indices), "dynamic", {"visual_terms": [t], "plot_tags": [p], "unwatched": True}, [TERMS[t].name, p]):
            results[-1]["subtitle"] = f"同时包含「{p}」题材与「{TERMS[t].name}」画面的未看作品。"
    for p in plots[:4]:
        add("plot_night", f"{p} · 已切分章节", [r for r in indexed(by_plot[p]) if chapter_counts.get(ck(r), 0)], "dynamic", {"plot_tags": [p], "has_chapters": True, "unwatched": True}, [p])
    add("story_cinema", "配有伴读小说的作品", [r for r in all_rows if ck(r) in stories], "dynamic", {"has_story": True})
    for actor in (a for a in user_ctx.get("birthday_actors") or [] if non_male(a)):
        if add("birthday", f"{actor} · 作品集", by_actor_all[actor], "dynamic", {"actor": actor}): break
    people = {female_id(a) for a in followed | set(actor_w)} - {None}
    people_rows = [r for r in candidates if len({female_id(a) for a in r.get("actors", [])} & people) >= 2]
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
        if key not in set(user_ctx.get("favs") or ()) and ratings.get(key, 0) < 4: return False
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
                keys = {x["canonical_key"] for x in deck["items"]}
                if all(len(keys & {x["canonical_key"] for x in other["items"]}) / min(len(keys), other["count"]) <= .45 for other in selected):
                    selected.append(deck)
                    used.add(theme)
                    families.add(deck["_archetype"])
                if len(selected) >= limit_decks:
                    break
            if len(selected) >= limit_decks:
                break
        previous = used
    return [{k: v for k, v in deck.items() if not k.startswith("_")} for deck in selected]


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
