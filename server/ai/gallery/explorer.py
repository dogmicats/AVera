"""Queries over permitted stills. A card and its detail share exactly the same predicate."""
from __future__ import annotations

from collections import defaultdict, OrderedDict
from dataclasses import replace
from datetime import datetime
import hashlib
import json
import random
import stat
import threading
from itertools import islice
import time

from fastapi import HTTPException

from . import curation, library, personal
from .match import Query, aggregate, order, refine, select, term_info
from .similarity import Neighbours
from .terms import ACTIVE_ONLY, ALL_PICTURES, CLASSICS, FIXED, GROUPS, PARENTS, TERMS, UNTHEMED

_LAYOUT = curation.LAYOUT
_MIN_WORKS = 2
_INDEX_LOCK = threading.RLock()
_INDEX_CACHE = OrderedDict()


def _epoch(value):
    if not isinstance(value, str) or not value:
        return 0
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except (TypeError, ValueError, OSError, OverflowError):
        return 0


def _profile(ctx, user):
    with ctx.db.user_db() as c:
        state = personal.read(c, user.user_id)
        favourites = {(key, url): created for key, url, created in c.execute(
            "SELECT canonical_key,url,created_at FROM still_likes WHERE user_id=?", (user.user_id,))}
    return state, favourites


def _photo_row(p, hit, q, marks, likes):
    # Show the evidence for a *single* satisfying subject, not everybody's outfit.
    labels = hit.tags.witness(q.groups, q.exclude)
    if labels is None:
        labels = frozenset()
    mine = [{"id": word, "subject": int(slot[5:])} for slot, words in marks.get(p.id, {}).items()
            if slot.startswith("mine-") and slot[5:].isdecimal() for word in words if word in TERMS]
    return dict(id=p.id, metadata_id=p.iid, number=p.number, title=p.title,
                url=p.url, tags=sorted(labels - (ACTIVE_ONLY - q.words)), marks=mine,
                liked=(p.key, p.original) in likes, solo_actor=getattr(p, "solo_actor", ""))


def _term(t, singles):
    return dict(**term_info(t, len(singles.get(t, ()))), person=TERMS[t].person,
                aliases=list(TERMS[t].aliases), markable=t not in FIXED)


def _tab_names(singles):
    counts = defaultdict(set)
    for label, ids in singles.items():
        counts[TERMS[label].group].update(ids)
    tabs = [{"id": "featured", "name": "精选"}]
    for group, name in GROUPS.items():
        if len(counts[group]) >= (_MIN_WORKS if group == "state" else 1):
            tabs.append({"id": group, "name": name})
    return tabs + [{"id": "mine", "name": "我的"}]


def _channel_name(q):
    if q.included == {"wet-hair", "bathrobe", "towel"} and len(q.groups) == 2:
        return "浴后湿发"
    if not q.groups and q.refs:
        return "相似画面"
    return q.name or "已有画面"


def _allowed_query(q, photos):
    return q.words <= TERMS.keys() and not q.included & q.exclude and all(
        pid in photos and photos[pid].current() for pid in q.refs)


class _ChangedProof(HTTPException):
    """The current file no longer confirms a previously indexed observation."""


class Gallery:
    def __init__(self, ctx, user, *, incognito):
        self.ctx = ctx
        self.user = user
        self.incognito = incognito
        self._ok_dirs = {}
        self._ok_current = {}
        self.membership = library._scope(ctx, user), ctx.db.version(*library._MEMBERSHIP)
        self.photos = library.visible(ctx, user, membership=self.membership)
        self.state, self.likes = _profile(ctx, user)
        personal_sig = json.dumps([self.state["marks"], self.state["corrections"]], sort_keys=True, ensure_ascii=False)
        versions = (self.membership[1], ctx.db.version("still_attrs", "still_embeddings"))
        cache_key = (id(self.photos), user.user_id, personal_sig, str(versions))
        with _INDEX_LOCK:
            index = _INDEX_CACHE.get(cache_key)
            if index is None or index[0] is not self.photos:
                hits = library.hits(self.photos, self.state["marks"], self.state["corrections"])
                unthemed = {h.id for h in hits if not any(
                    bundle - ACTIVE_ONLY - _LAYOUT for bundle in h.tags.bundles())}
                by_id = {h.id: h for h in hits}
                singles, pairs = aggregate(hits, Query())
                postings = defaultdict(list)
                for hit in hits:
                    for t in frozenset().union(*hit.tags.bundles()):
                        postings[t].append(hit)
                stamp = hashlib.sha256()
                for pid in sorted(self.photos):
                    stamp.update(pid.encode("ascii"))
                stamp.update(str(versions[0]).encode("ascii"))
                stamp.update(str(versions[1]).encode("ascii"))
                for key in ("marks", "corrections"):
                    stamp.update(str(self.state[key]).encode())
                index = (self.photos, hits, by_id, unthemed, singles, pairs, postings,
                         curation.initial_batch(self.photos), stamp.hexdigest()[:24])
                _INDEX_CACHE[cache_key] = index
                if len(_INDEX_CACHE) > 8:
                    _INDEX_CACHE.popitem(last=False)
            _INDEX_CACHE.move_to_end(cache_key)
        (_, self.hits, self.by_id, self.unthemed, self.singles, self.pairs,
         self.postings, self.initial_batch, self._revision) = index
        self.covers = curation.Covers(self.photos)
        self.neighbours = Neighbours(ctx, self.photos, self.hits)
        self.personalized = self.state["prefs"]["personalized"] and not incognito
        self.reduced = frozenset(self.state["reduced"]) if self.personalized else frozenset()
        self._affinity = None
        self._affinity_positive = None
        self.exposed = set()
        self.declared = {}
        self._matches = {}
        self._selected = set()
        self._unavailable = set()

    def revision(self):
        return self._revision

    def _current(self, hit):
        p = self.photos[hit.id]
        if self._ok_current.get(hit.id):
            return p
        try:
            parent = p.path.parent
            if parent not in self._ok_dirs:
                self._ok_dirs[parent] = (not parent.is_symlink() and
                                         not getattr(parent, "is_junction", lambda: False)() and
                                         parent.resolve(strict=True) == parent)
            if self._ok_dirs[parent]:
                st = p.path.lstat()
                ok = not stat.S_ISLNK(st.st_mode) and library._stamp(st) == p.stamp
            else:
                ok = p.current()
        except (ValueError, RuntimeError, OSError):
            ok = False
        if not ok:
            self.ctx.vision._picture_observations = None
            raise HTTPException(409, "画面已变化，请刷新再看。")
        self._ok_current[hit.id] = True
        return p

    def _displayable(self, hit, *, focused=False):
        p = self._current(hit)
        # A cold catalogue without an index can be listed without opening it.
        # Personal favourites may be present even without any current geometry.
        if not (focused or p.indexed or (p.key, p.original) in self.likes):
            return True
        if library._dimensions(p.path, p.stamp):
            return True
        self._unavailable.add(hit.id)
        return False

    def photo(self, hit, q):
        p = self._current(hit)
        try:
            if not library.confirm(self.ctx, self.photos, p):
                raise _ChangedProof(409, "已排除不再匹配的画面标签，请刷新再看。")
        except OSError as exc:
            self.ctx.vision._picture_observations = None
            raise HTTPException(409, "画面已变化，请刷新再看。") from exc
        return _photo_row(p, hit, q, self.state["marks"], self.likes)

    def matches(self, q):
        if q in self._matches:
            return self._matches[q]
        if q.actor and q.exclude_actor and q.actor == q.exclude_actor:
            return [], "不能同时要求并排除同一位演员。"
        query, rest = q.expand()
        if not _allowed_query(query, self.photos):
            return [], "参考图已移除，或你已无权查看。请更换参考图。"
        text_scores, text_msg = {}, ""
        if rest:
            text_scores, text_msg = self.neighbours.search_text(q.text)
            if not text_scores:
                return [], text_msg or "还有词语无法从画面确认。可以改用标签或选一张参考图。"
        if query.included & query.exclude:
            return [], "有个条件也在排除项中，请去掉其中一个。"
        key = min((next(iter(g)) for g in query.groups if len(g) == 1),
                  key=lambda s: len(self.postings[s]), default=None)
        pool = self.postings[key] if key else self.hits
        if UNTHEMED in query.words:
            # A virtual collection; recompute after marks and corrections.
            pool = [replace(h, tags=replace(h.tags, common=h.tags.common | {UNTHEMED}))
                    if h.id in self.unthemed else h for h in self.hits]
        similarity, explanation = self.neighbours.rank(query.refs)
        if query.refs:
            pool = [h for h in pool if h.id in similarity]
        if rest:
            pool = [h for h in pool if h.id in text_scores]
            explanation = " ".join(p for p in (explanation, text_msg) if p)
        found = select(pool, query) if query.words else pool
        if query.actor:
            found = [h for h in found if self.photos[h.id].solo_actor == query.actor]
        if query.exclude_actor:
            found = [h for h in found if self.photos[h.id].solo_actor != query.exclude_actor]
        if len(self._matches) < 120:
            self._matches[q] = found, explanation
        return found, explanation

    def actors(self, options):
        gallery = self
        try:
            result = gallery._actor_page(options)
        except _ChangedProof:
            library.check_access(self.ctx, self.user, self.membership)
            gallery = Gallery(self.ctx, self.user, incognito=self.incognito)
            result = gallery._actor_page(options)
        library.check_access(self.ctx, self.user, self.membership)
        return result

    def _actor_page(self, options):
        q = Query.read(options.query.model_dump())
        hits, _ = self.matches(q)
        grouped = defaultdict(list)
        unattributed = 0
        for hit in hits:
            photo = self.photos[hit.id]
            if not photo.solo_actor:
                unattributed += 1
            else:
                grouped[photo.solo_actor].append(hit)
        with self.ctx.db.user_db() as conn:
            watched = {r[0] for r in conn.execute(
                "SELECT canonical_key FROM history WHERE user_id=? UNION SELECT canonical_key FROM favorites WHERE user_id=?",
                (self.user.user_id, self.user.user_id))}
        with self.ctx.db.catalog_db() as conn:
            male_names = {r[0] for r in conn.execute("SELECT canonical_name,gender FROM actors")
                          if str(r[1] or "").strip().lower() in ("male", "m", "\u7537")}
        ranked = []
        for name, group in grouped.items():
            if name in male_names:
                unattributed += len(group)
                continue
            ranked.append(dict(name=name, group=group,
                               works=len({self.photos[h.id].iid for h in group}),
                               photo_count=len(group),
                               watched_works=len({self.photos[h.id].key for h in group} & watched)))
        def key(item):
            base = (-item["works"], -item["photo_count"], item["name"])
            if options.sort == "favorite":
                return (-item["watched_works"], *base)
            if options.sort == "fresh":
                return (item["watched_works"] > 0, *base)
            return base
        ranked.sort(key=key)
        total = len(ranked)
        page_groups = ranked[options.offset:options.offset + options.limit]
        actors = {}
        if page_groups:
            names = [item["name"] for item in page_groups]
            with self.ctx.db.catalog_db() as conn:
                actors = {r[1]: (r[0], r[2], r[3]) for r in conn.execute(
                    "SELECT id,canonical_name,avatar_path,gender FROM actors WHERE canonical_name IN ("
                    + ",".join("?" for _ in names) + ")", names)}
        page = []
        for item in page_groups:
            name, group = item.pop("name"), item.pop("group")
            actor_id, avatar, gender = actors.get(name, (0, "", ""))
            if str(gender or "").strip().lower() in ("male", "m", "\u7537"):
                continue
            group.sort(key=lambda h: (self.photos[h.id].iid, h.id))
            picked, seen, deferred = [], set(), []
            for hit in group:
                iid = self.photos[hit.id].iid
                if iid in seen:
                    deferred.append(hit)
                elif self._displayable(hit, focused=False):
                    picked.append(hit)
                    seen.add(iid)
                    if len(picked) == 3:
                        break
            if len(picked) < 3:
                for hit in deferred:
                    if self._displayable(hit, focused=False):
                        picked.append(hit)
                        if len(picked) == 3:
                            break
            photos = [self.photo(h, q) for h in picked]
            page.append(dict(actor_id=int(actor_id), name=name,
                             avatar=self.ctx.vision._pub_url(str(avatar or "")), **item,
                             covers=[p["url"] for p in photos], photos=photos))
        return dict(ok=True, sort=options.sort, total_actors=total,
                    unattributed_photos=unattributed, items=page,
                    has_more=options.offset + len(page) < total)

    def _affinity_positive_weights(self):
        if self._affinity_positive is not None:
            return self._affinity_positive
        weights = {}
        if not self.personalized:
            self._affinity_positive = weights
            return weights
        ignored = ACTIVE_ONLY | FIXED | _LAYOUT
        since = self.state.get("cleared_at", "")
        liked = defaultdict(float)
        for hit in self.hits:
            p = self.photos[hit.id]
            if self.likes.get((p.key, p.original), "") > since:
                tags = frozenset().union(*hit.tags.bundles()) - ignored
                for tag in tags:
                    liked[tag] = min(.36, liked[tag] + .12)
        visited = defaultdict(float)
        cleared = _epoch(since)
        for row in self.state["visits"].values():
            if int(row.get("times", 0) or 0) < 2:
                continue
            if cleared and int(row.get("at", 0) or 0) <= cleared:
                continue
            q = Query.read(row.get("query") or {})
            for tag in q.included - ignored:
                visited[tag] = min(.24, visited[tag] + .08)
        for source in (liked, visited):
            for tag, value in source.items():
                weights[tag] = weights.get(tag, 0.0) + value
        self._affinity_positive = weights
        return weights

    def _affinity_for(self, hit, explicit=frozenset()):
        positive = self._affinity_positive_weights()
        tags = frozenset().union(*hit.tags.bundles())
        score = sum(positive.get(tag, 0.0) for tag in tags)
        score -= .20 * len(tags & (self.reduced - explicit))
        return max(-.35, min(.45, score))

    def _personal_affinity(self):
        if not self.personalized:
            return {}
        if self._affinity is not None:
            return self._affinity
        self._affinity = {hit.id: self._affinity_for(hit) for hit in self.hits}
        return self._affinity

    def ranking(self, q, hits, focus=""):
        effective, rest = q.expand()
        preferences = self.neighbours.feedback(effective, self.state["corrections"])
        if q.refs:
            similarity, _ = self.neighbours.rank(q.refs)
            for pid, val in similarity.items():
                preferences[pid] += val
        if rest:
            text_scores, _ = self.neighbours.search_text(q.text)
            for pid, val in text_scores.items():
                preferences[pid] += val
        if self.personalized:
            explicit = effective.words
            if explicit & self.reduced:
                for hit in hits:
                    preferences[hit.id] += self._affinity_for(hit, explicit)
            else:
                affinity = self._personal_affinity()
                for hit in hits:
                    preferences[hit.id] += affinity.get(hit.id, 0.0)
        return order(hits, focus=focus, affinity=preferences)

    def card(self, query, *, cid=None, name="", keep=False, hidden=False):
        cid = cid or personal.card_id(query)
        saved = self.state["saved"].get(cid)
        if cid in self.exposed or (not hidden and cid in self.state["hidden"]):
            return
        q, _ = query.expand()
        allowed = _allowed_query(q, self.photos)
        matches, msg = self.matches(query)
        if not matches and not keep:
            return
        if not allowed:
            # Keep an opaque handle so that the owner can remove it, but no old
            # picture, prompt, name, counts or reference is returned.
            title = "需要重新选图"
        else:
            title = (saved or {}).get("name") or name or _channel_name(query)
        focus = query.refs[0] if query.refs else ""
        ranked = self.ranking(query, matches, focus)
        rotate = not (focus or q.text or q.words & self.state["corrections"].keys()
                      or self.reduced or self._affinity_positive_weights())
        best = self.covers.select(ranked, cid, q.included, focus, rotate=rotate)
        covers = [self.photo(p, q) for p in best if self._displayable(p, focused=bool(focus))]
        if best and not covers and not keep:
            return
        self.exposed.add(cid)
        self._selected.add(q)
        return dict(id=cid, name=title, works=len({p.iid for p in matches}), photos=covers,
                    query=(query if allowed else Query()).data(), pinned=cid in self.state["pins"],
                    personal=bool(saved), hidden=cid in self.state["hidden"],
                    fresh=self._is_new(matches, cid), message=msg if not matches else "")

    def _is_new(self, hits, cid):
        if cid in self.state["visits"] or len(hits) < _MIN_WORKS:
            return False
        # Use only first verifications, never file mtime or last rescan as a discovery date.
        dates = {}
        for hit in hits:
            observed = self.photos[hit.id].observed
            dates[hit.iid] = min(dates.get(hit.iid, observed), observed)
        now = int(time.time())
        if len(dates) < _MIN_WORKS:
            return False
        opened = sorted(dates.values())[_MIN_WORKS - 1]
        return now - 7*86400 <= opened <= now and opened // 86400 != self.initial_batch

    def _records(self, category, *, keep=False, include_hidden=False):
        records = self.state[category]
        for cid, row in sorted(records.items(), key=lambda x: -int(x[1].get("at", 0))):
            if category == "visits" and row.get("times", 0) < 2:
                continue
            q = Query.read(row.get("query") or self.state["saved"].get(cid, {}).get("query"))
            if not q.words and not q.refs and not q.text and not q.actor and not q.exclude_actor:
                q = self.declared.get(cid)
            if not q:
                continue
            if category in ("visits", "saved") and not keep and q.expand()[0].words & (self.reduced | ACTIVE_ONLY):
                continue
            card = self.card(q, cid=cid, keep=keep, hidden=include_hidden)
            if card:
                yield card

    def _themes(self):
        eligible = {t: works for t, works in self.singles.items()
                    if len(works) >= _MIN_WORKS and t not in _LAYOUT}
        # Use per-picture postings rather than intersecting film-level tags.
        groups = []
        if "wet-hair" in eligible:
            groups.append(Query((frozenset({"wet-hair"}), frozenset({"bathrobe", "towel"}))))
        for (a, b), keys in sorted(self.pairs.items(), key=lambda pair: (-len(pair[1]), pair[0])):
            if len(keys) < _MIN_WORKS:
                break
            if a in PARENTS.values() or b in PARENTS.values():
                continue
            groups.append(Query.all_of(a, b))
        singles = [Query.all_of(t) for t in sorted(
            eligible, key=lambda t: (t not in CLASSICS, -len(eligible[t]), t))]
        return groups, singles

    def _featured(self, combos, single, *, seed=0):
        if seed:
            combos, single = list(combos), list(single)
            rng = random.Random(f"{self._revision}:{seed}")
            rng.shuffle(combos)
            rng.shuffle(single)
        # Reject redundant combinations by comparing their actual photo sets.
        # The category tabs always retain their independent, rare entries.
        shown = []
        candidates = [q for pair in zip(combos, single) for q in pair]
        candidates += combos[len(single):] + single[len(combos):]
        candidates = list(curation.spread(candidates))
        if len(candidates) < 4:
            candidates.extend(Query(refs=(pid,)) for pid in self.neighbours.starters())
        if not candidates:
            candidates += [Query.all_of(t) for t in sorted(_LAYOUT & self.singles.keys())]
        if not candidates:
            candidates = [Query.all_of(t) for t in sorted(self.singles)]
        if self.hits and len(self.unthemed) == len(self.hits):
            candidates.insert(0, Query.all_of(ALL_PICTURES))
        for q in sorted(candidates, key=lambda q: bool(q.words & self.reduced)):
            if q in self._selected:
                continue
            hits, _ = self.matches(q)
            if not hits or (len(q.groups) > 1 and len({p.iid for p in hits}) < _MIN_WORKS):
                continue
            content = {p.id for p in hits}
            if q.included != {ALL_PICTURES} and any(
                    len(content & old) > .72 * len(content | old) for old in shown):
                continue
            title = "相似画面 · " + self.photos[q.refs[0]].number if q.refs else ""
            card = self.card(q, name=title)
            if card:
                yield card
                shown.append(content)
                if len(shown) >= 15:
                    return

        if self.hits and not shown:
            fallback = self.card(Query.all_of(ALL_PICTURES))
            if fallback:
                yield fallback

    def _common(self):
        liked = []
        since = self.state.get("cleared_at", "")
        for hit in self.hits:
            p = self.photos[hit.id]
            if self.likes.get((p.key, p.original), "") > since:
                liked.append(hit)
        if len(liked) < 2:
            return
        counts, _ = aggregate(liked, Query())
        for t in sorted(counts, key=lambda key: (-len(counts[key]), key)):
            if len(counts[t]) >= 2 and t not in _LAYOUT | self.reduced:
                q = Query.all_of(t)
                if q not in self._selected:
                    card = self.card(q)
                    if card:
                        yield card

    def _alternatives(self, frequent, *, seed=0):
        if seed:
            frequent = list(frequent)
            random.Random(f"{self._revision}:{seed}:alternatives").shuffle(frequent)
        for source in frequent:
            original, rest = Query.read(source["query"]).expand()
            if (rest or len(original.groups) < 2 or original.refs or original.words & ACTIVE_ONLY
                    or not _allowed_query(original, self.photos)):
                continue
            # Preserve every other required and excluded term. The proposed
            # replacement must have independent evidence without the removed one.
            for i, group in enumerate(original.groups):
                if len(group) != 1:
                    continue
                without = replace(original, groups=original.groups[:i] + original.groups[i+1:])
                remaining, _ = self.matches(without)
                remainder = [p for p in remaining if not p.tags.witness(original.groups, original.exclude)]
                singles, _ = aggregate(remainder, without)
                for label in sorted(singles, key=lambda t: (-len(singles[t]), t)):
                    if (label in original.words | self.reduced | ACTIVE_ONLY | _LAYOUT
                            or TERMS[label].group != TERMS[next(iter(group))].group):
                        continue
                    changed = replace(original, groups=without.groups + (frozenset({label}),))
                    if changed not in self._selected:
                        card = self.card(changed)
                        if card:
                            yield card
                            break

    def sections(self, view, *, seed=0):
        self.covers.view = view
        self.covers.seed = seed
        rows = []
        def add(name, title, cards):
            if group := list(cards):
                rows.append(dict(id=name, title=title, cards=group))

        if view in GROUPS:
            labels = [t for t in self.singles if TERMS[t].group == view]
            labels.sort(key=lambda t: (-len(self.singles[t]), t))
            for section, title, part in curation.subsections(view, labels):
                add(section, title, filter(None, (self.card(Query.all_of(t)) for t in part)))
            return rows

        combos, single = self._themes()
        if view == "mine":
            for q in combos + single + [Query.all_of(t) for t in (*self.singles, ALL_PICTURES)]:
                self.declared[personal.card_id(q)] = q
            add("pins", "已固定", self._records("pins", keep=True))
            add("saved", "我的标签与频道", self._records("saved", keep=True))
            if not self.incognito and self.state["prefs"]["recent"]:
                add("recent", "最近浏览", self._records("recent"))
            add("hidden", "已隐藏", self._records("hidden", keep=True, include_hidden=True))
            return rows

        # Explicit pins take priority even with personalization disabled.
        frequent = list(self._records("pins"))
        if self.personalized:
            for record in ("saved", "visits"):
                frequent.extend(islice(self._records(record), 6))
            frequent.extend(islice(self._common(), 3))
        add("featured", "精选画面", self._featured(combos, single, seed=seed))
        add("frequent", "你常看的方向" if self.personalized else "已固定", frequent)
        if self.personalized:
            add("alternate", "换个口味", islice(self._alternatives(frequent, seed=seed), 6))
        return rows

    def browse(self, options):
        gallery = self
        try:
            result = gallery._page(options)
        except _ChangedProof:
            # One retry with the corrected observation; never loop on a corrupt import.
            library.check_access(self.ctx, self.user, self.membership)
            gallery = Gallery(self.ctx, self.user, incognito=self.incognito)
            result = gallery._page(options)
        if gallery._unavailable:
            # Recompute counts and refill this page once. Never walk the whole
            # archive searching for a replacement for a broken cover.
            library.check_access(self.ctx, self.user, self.membership)
            library.exclude_unavailable(self.ctx, gallery.photos, gallery._unavailable)
            gallery = Gallery(self.ctx, self.user, incognito=self.incognito)
            result = gallery._page(options)
            if gallery._unavailable:
                library.exclude_unavailable(self.ctx, gallery.photos, gallery._unavailable)
        library.check_access(self.ctx, self.user, self.membership)
        return result

    def _page(self, options):
        q = Query.read(options.query.model_dump())
        effective, rest = q.expand()
        exploring = bool(q.words or q.refs or q.text or q.actor or q.exclude_actor or options.focus)
        has_refs = _allowed_query(effective, self.photos)
        if has_refs and any(not self._displayable(self.by_id[r], focused=True) for r in effective.refs):
            has_refs = False
        conflict = bool(effective.included & effective.exclude)
        if conflict:
            results, message = [], "同一条件也在排除项中，请先去掉其中一个。"
        elif not has_refs and effective.refs:
            results, message = [], "参考图已移除，或你已无权查看。请更换参考图。"
        elif exploring:
            results, message = self.matches(q)
        else:
            results, message = [], ""
        if not message and exploring and not results:
            message = "目前没有经核实同时符合这些条件的画面。可以去掉一项再看。"
        if effective.included == {ALL_PICTURES} and results:
            message = "展示已整理的剧照。尚未分析的图片也可以手动标记。"
        if effective.included == {UNTHEMED} and results:
            message = "这些画面暂时没有主题。可以从一张图找相似画面，也可以自己标记。"
        if not self.photos:
            message = "还没有可用的剧照。已有剧照可在作品详情查看，分析完成后会出现在这里。"
        if not exploring and options.view == "mine":
            message = "你固定、创建和最近打开的主题会显示在这里。"
        if options.focus and not any(h.id == options.focus for h in results) and not message:
            message = "原图已变化或不再符合这些条件。"
        ranked = self.ranking(q, results, options.focus) if results else []
        limit = options.offset + options.limit
        selected = [p for p in ranked[options.offset:limit] if self._displayable(p, focused=bool(options.focus))]
        if self._unavailable:
            ranked = [p for p in ranked if p.id not in self._unavailable]
        terms = [_term(k, self.singles) for k in TERMS if k not in ACTIVE_ONLY - effective.words]
        return dict(
            coverage=None if exploring else {
                "works": len({h.iid for h in self.hits}),
                "themed": len({h.iid for h in self.hits if h.id not in self.unthemed}),
                "unthemed": len(self.unthemed),
            },
            revision=self.revision(), preferences=self.state["prefs"], tabs=_tab_names(self.singles),
            terms=terms, sections=[] if exploring else self.sections(options.view, seed=options.seed),
            photos=[self.photo(p, effective) for p in selected],
            total=len(ranked), works=len({p.iid for p in ranked}), more=limit < len(ranked),
            suggestions=refine(ranked, effective) if ranked else [],
            message=message, suggested_name=q.name if q.text else effective.name,
            references=[self.photo(self.by_id[ref], Query()) for ref in q.refs] if has_refs else [],
            reduced=[_term(k, self.singles) for k in self.state["reduced"] if k in TERMS],
            edited=[label for label, rows in self.state["corrections"].items()
                    if label in TERMS and any(pid in self.photos for pid, _ in rows)])


def similar(ctx, user, raw, iid, limit):
    match = library.WALL.fullmatch(raw)
    if not match or int(match[1]) != iid:
        raise HTTPException(404, "请重新选一张有权查看的剧照。")
    gallery = Gallery(ctx, user, incognito=True)
    pid = match[2]
    if pid not in gallery.photos or gallery.photos[pid].iid != iid or not gallery.photos[pid].current():
        raise HTTPException(404, "这张剧照已不可用。")
    scores, reason = gallery.neighbours.rank((pid,))
    matches = [h for h in gallery.hits if h.id in scores and h.id != pid]
    result = [dict(**gallery.photo(hit, Query()), score=round(scores[hit.id], 4))
              for hit in order(matches, affinity=scores)[:max(1, min(limit, 100))]]
    library.check_access(ctx, user, gallery.membership)
    return dict(ok=True, items=result, total=len(matches), message=reason)
