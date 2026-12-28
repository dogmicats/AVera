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
    birthdays = set(user_ctx.get("birthday_actors") or ())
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
        "visual_combo": ("审美同频", "从实际剧照中挑选符合你偏好的未看作品。"),
        "visual_twin": ("私密画风", "从你收藏剧照与高分作品里提炼视觉交集。"),
        "visual_plot": ("沉浸剧情", "兼顾你偏好的画面元素与故事情境。"),
        "plot_night": ("慢热好戏", "作品均有剧情章节，可沉浸慢看或跳看。"),
        "story_cinema": ("伴读小说", "这些作品已生成伴读视觉小说。"),
        "birthday": ("今日寿星", "重温与补齐她的代表作。"),
        "people_universe": ("梦幻同框", "汇聚两位以上你关注或常看的女优共演。"),
        "style_showcase": ("一人一作", "每位女优只选口碑最高的一部未看代表作。"),
        "explore_gem": ("高分遗珠", "从尚未熟悉的演员作品中寻找新发现。"),
        "cloud_gems": ("破圈盲盒", "从云端作品中挑选高分未看佳作。"),
        "watch_later_ready": ("心愿就位", "你标记稍后再看，现已配齐字幕或高画质片源。"),
        "high_spec": ("顶配待拆", "挑选带中文字幕及破解或无码版本的未看作品。"),
        "rewatch": ("久别重温", "重温曾经喜欢、许久未看或未看完的作品。"),
        "director_gems": ("名导手笔", "从你偏爱的导演作品中寻找未看佳作。"),
        "era_capsule": ("黄金年代", "从偏爱厂牌的同一时期作品中挑选。"),
        "recent_echo": ("顺着刚看继续", "顺着最近看进去了的作品，寻找同频的未看佳作。"),
        "actor_spotlight": ("熟人私藏", "你常看她的作品，这几部还没点开过。"),
    }
    def explain(row):
        key = ck(row)
        reasons = list(row.get("actors") or [])[:1]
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
        rows = sorted(unique.values(), key=lambda r: (-taste_score(r), ck(r)))[:14]
        badge, subtitle = descriptions.get(kind, ("每日灵感", "根据你的片库与偏好挑选。"))
        results.append({"id": kind, "kind": kind, "badge": badge, "title": title,
                        "subtitle": subtitle, "formula_tags": tags or [], "_archetype": family.get(kind, "spec_or_classic"),
                        "save_mode": save_mode, "save_rules": rules or {}, "count": len(rows),
                        "items": [{"canonical_key": ck(r), "id": int(r["id"]), "deck_reason": explain(r)} for r in rows]})
        return True
    actor_w = user_ctx.get("actor_w") or {}
    director_w = user_ctx.get("director_w") or {}
    studio_w = user_ctx.get("studio_w") or {}
    followed = set(user_ctx.get("followed_actors") or ())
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
        add("actor_spotlight", f"{actor}还没拆封的高分代表作", rows, "dynamic", {"actor": actor, "unwatched": True}, [actor])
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
        add("recent_echo", f"看完《{label}》后的同频延伸", matches, tags=[str(label)])
    # Attribute a showcase only when the catalog identifies a single actress.
    with db.catalog_db() as conn:
        actress_names = {str(name) for name, gender in conn.execute(
            "SELECT canonical_name, gender FROM actors")
            if str(gender or "").strip().lower() not in ("male", "m", "\u7537")}
    showcases = []
    for term in terms:
        info = TERMS[term]
        if not info.person or info.group not in ("outfit", "look", "state"):
            continue
        by_actor = {}
        for row in sorted(indexed(by_term[term]), key=lambda r: (-float(r.get("rating_val") or 0), ck(r))):
            names = list(dict.fromkeys(a for a in row.get("actors", []) if a))
            if len(names) == 1 and names[0] in actress_names and has_term(row, term):
                by_actor.setdefault(names[0], row)
        if len(by_actor) >= 4:
            showcases.append((min(len(by_actor), 12), weights[term], term, list(by_actor.values())[:12]))
    for _, weight, term, rows in sorted(showcases, key=lambda x: (-x[0], -x[1], x[2]))[:4]:
        verb = "穿出灵魂" if TERMS[term].group == "outfit" else "演绎到极致"
        title = f"把「{TERMS[term].name}」{verb}的 {len(rows)} 位代表女优"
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
        title = f"{TERMS[a].name}里的{TERMS[b].name}与{TERMS[c].name}"
        if add("visual_combo", title, indexed(tri_idx), "dynamic", {"visual_terms": [a, b, c], "unwatched": True}, [TERMS[a].name, TERMS[b].name, TERMS[c].name]):
            results[-1]["subtitle"] = f"剧照同时命中「{TERMS[a].name} · {TERMS[b].name} · {TERMS[c].name}」三重偏好，筛出 {count} 部高契合未看作。"
    combos = []
    for i, t in enumerate(terms):
        for u in terms[i+1:]:
            if TERMS[u].group != TERMS[t].group:
                indices = by_term[t] & by_term[u]
                if len(indices) >= 4:
                    combos.append((weights[t] + weights[u], len(indices), t, u, indices))
    for _, count, t, u, indices in sorted(combos, key=lambda x: (-x[0], -x[1], x[2], x[3]))[:5]:
        groups = (TERMS[t].group, TERMS[u].group)
        if "scene" in groups:
            sc, ot = (t, u) if groups[0] == "scene" else (u, t)
            title = f"{TERMS[sc].name}里的{TERMS[ot].name}私密时刻"
        elif "angle" in groups:
            ag, ot = (t, u) if groups[0] == "angle" else (u, t)
            title = f"{TERMS[ag].name}镜头下的{TERMS[ot].name}临场感"
        elif any(group in ("outfit", "look") for group in groups):
            of, ot = (t, u) if groups[0] in ("outfit", "look") else (u, t)
            title = f"当{TERMS[of].name}遇上{TERMS[ot].name}：高契合精选"
        else:
            title = f"偏爱{TERMS[t].name}：{TERMS[u].name}氛围精选"
        if add("visual_combo", title, indexed(indices), "dynamic", {"visual_terms": [t, u], "unwatched": True}, [TERMS[t].name, TERMS[u].name]):
            results[-1]["subtitle"] = f"剧照实测命中「{TERMS[t].name} + {TERMS[u].name}」，筛出 {count} 部未看作品。"
    for t in terms[:max(0, 6 - min(6, len(combos)))]:
        add("visual_combo", f"「{TERMS[t].name}」未拆封精选", indexed(by_term[t]), "dynamic", {"visual_terms": [t], "unwatched": True}, [TERMS[t].name])
    liked = set(vis.get("liked_cks") or ()) | {k for k, v in ratings.items() if v == 5}
    reference = set().union(*(ck_terms.get(k, set()) for k in liked)) - reduced - _BLAND_ANCHORS if liked else set()
    if reference:
        twin = [r for r in candidates if len((ck_terms.get(ck(r), set()) - reduced) & reference) >= 2]
        twin.sort(key=lambda r: (-len((ck_terms.get(ck(r), set()) - reduced) & reference) / len((ck_terms.get(ck(r), set()) - reduced) | reference), ck(r)))
        add("visual_twin", "你收藏过的那类私密画面", twin)
    intersections = [(weights[t] + plot_w[p], t, p, by_term[t] & by_plot[p]) for t in terms for p in plots if len(by_term[t] & by_plot[p]) >= 4]
    for _, t, p, indices in sorted(intersections, key=lambda x: (-x[0], x[1], x[2]))[:5]:
        add("visual_plot", f"当「{p}」撞上{TERMS[t].name}：氛围剧情好片", indexed(indices), "dynamic", {"visual_terms": [t], "plot_tags": [p], "unwatched": True}, [TERMS[t].name, p])
    for p in plots[:4]:
        add("plot_night", f"可跳看剧情段落的「{p}」带章节好片", [r for r in indexed(by_plot[p]) if chapter_counts.get(ck(r), 0)], "dynamic", {"plot_tags": [p], "has_chapters": True, "unwatched": True}, [p])
    add("story_cinema", "适合深夜静下心读的视觉小说佳作", [r for r in all_rows if ck(r) in stories], "dynamic", {"has_story": True})
    for actor in user_ctx.get("birthday_actors") or []:
        if add("birthday", f"{actor} · 今日生日特辑", by_actor_all[actor], "dynamic", {"actor": actor}): break
    people = set(user_ctx.get("followed_actors") or ()) | set((user_ctx.get("actor_w") or {}).keys())
    add("people_universe", "你常看的几位熟面孔，居然在这几部同框了", [r for r in candidates if len(set(r.get("actors", [])) & people) >= 2])
    for director in directors:
        add("director_gems", f"{director}执导 · 未看代表作", indexed(by_director[director]), "dynamic", {"director": director, "unwatched": True}, [director])
    later = user_ctx.get("watch_later_dates") or {}
    add("watch_later_ready", "收进稍后再看的片，这几部片源已就位", [r for r in candidates if ck(r) in later and (ck(r) in subs or ready.intersection(versions.get(ck(r), ())))])
    high = {"破解", "无码", "LTX"}
    add("high_spec", "中字与破解都已配齐的顶配未看档", [r for r in candidates if ck(r) in subs and high.intersection(versions.get(ck(r), ()))], "dynamic", {"has_sub": True, "version_tags": list(sorted(high)), "unwatched": True})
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
    add("rewatch", "曾让你喜欢、值得二刷的旧爱私藏", [r for r in all_rows if rewatch(r)])
    for studio in studios:
        years = sorted((y for s, y in by_studio_year if s == studio), reverse=True)
        for y in years:
            indices = set().union(*(by_studio_year.get((studio, year), set()) for year in range(y - 3, y + 1)))
            add("era_capsule", f"{studio} {y-3}–{y}", indexed(indices), "dynamic", {"studio": studio, "year_from": y-3, "year_to": y, "unwatched": True}, [studio])
    known = set(user_ctx.get("watched_actors") or ())
    add("explore_gem", "评分过硬、却一直没点开过的宝藏生面孔", [r for r in candidates if float(r.get("rating_val") or 0) >= 7.5 and r.get("actors") and not set(r["actors"]) & known])
    add("cloud_gems", "云端高分未看", [r for r in candidates if r.get("no_local") and float(r.get("rating_val") or 0) >= 7])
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
