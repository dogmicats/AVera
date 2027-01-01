"""Picture-level predicates. People are anonymous, scoped to one picture only."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import combinations

from .terms import ACTIVE_ONLY, CONTEXT, GROUPS, PARENTS, SEQUENCE, TERMS, parse


def inherited(values):
    return frozenset(tag for tag in values if tag in TERMS) | frozenset(
        PARENTS[t] for t in values if t in PARENTS)


@lru_cache(maxsize=2048)
def _checked_words(words, person):
    # Only known vocabulary enters the cache. No picture, proof, identity,
    # user correction or combination of different people's labels is shared.
    tags = inherited(words)
    return tags if person else tags - SEQUENCE - CONTEXT


@dataclass(frozen=True, slots=True)
class Observation:
    common: frozenset[str]
    subjects: tuple[frozenset[str], ...] = ()

    @classmethod
    def checked(cls, labels, people):
        """Only a trusted, per-image review can supply these sets, never a film title."""
        common = tuple(t for t in labels if isinstance(t, str) and t in TERMS and not TERMS[t].person)
        subjects = tuple(_checked_words(tuple(t for t in row if isinstance(t, str) and t in TERMS
                                               and TERMS[t].person), True) for row in people)
        return cls(_checked_words(common, False), subjects)

    def amend(self, personal: dict, refused: frozenset[str]):
        # With no assigned subject the user's picture mark is a separate observation.
        # Never combine it with an automatically located stranger on the same picture.
        if not personal and not refused:
            return self
        slots = {str(i): set(values) for i, values in enumerate(self.subjects)}
        common = set(self.common)
        for label, tags in personal.items():
            for term in tags:
                if term not in TERMS or term in SEQUENCE | CONTEXT:
                    continue
                if TERMS[term].person:
                    slots.setdefault(label, set()).add(term)
                else:
                    common.add(term)

        def playable(tags):
            return inherited(tags) - refused
        return Observation(playable(common), tuple(playable(s) for s in slots.values() if s))

    def bundles(self):
        if not self.subjects:
            yield self.common
            return
        for subject in self.subjects:
            yield self.common | subject

    def witness(self, groups, exclude):
        # An exclusion removes the matching photo only. It never removes another
        # frame of the same film, and is not a universal statement about the film.
        if not self.common.isdisjoint(exclude) or any(not p.isdisjoint(exclude) for p in self.subjects):
            return None
        return next((b for b in self.bundles() if all(not b.isdisjoint(g) for g in groups)), None)


@dataclass(frozen=True, slots=True)
class Query:
    groups: tuple[frozenset[str], ...] = ()
    exclude: frozenset[str] = frozenset()
    refs: tuple[str, ...] = ()
    text: str = ""
    actor: str = ""
    exclude_actor: str = ""

    @classmethod
    def read(cls, raw):
        raw = raw or {}
        return cls(tuple(dict.fromkeys(frozenset(g) for g in raw.get("groups", []) if g)),
                   frozenset(raw.get("exclude", [])), tuple(dict.fromkeys(raw.get("refs", []))),
                   str(raw.get("text", "")).strip(),
                   str(raw.get("actor", "")).strip()[:80],
                   str(raw.get("exclude_actor", "")).strip()[:80])

    @classmethod
    def all_of(cls, *tags):
        return cls(tuple(frozenset({tag}) for tag in tags))

    def data(self):
        data = dict(groups=[sorted(g) for g in self.groups], exclude=sorted(self.exclude),
                    refs=list(self.refs), text=self.text)
        if self.actor:
            data["actor"] = self.actor
        if self.exclude_actor:
            data["exclude_actor"] = self.exclude_actor
        return data

    def expand(self):
        if not self.text:
            return self, ""
        found, rest = parse(self.text)
        groups = self.groups + tuple(frozenset({t}) for t in found)
        return replace(self, groups=tuple(dict.fromkeys(groups)), text=""), rest

    @property
    def included(self):
        return frozenset().union(*self.groups)

    @property
    def words(self):
        return self.included | self.exclude

    @property
    def name(self):
        parts = ["或".join(TERMS[t].name for t in sorted(g) if t in TERMS)
                 for g in self.groups]
        if self.text:
            parts.append(self.text)
        if self.exclude:
            parts.append("不含" + "、".join(TERMS[t].name for t in sorted(self.exclude) if t in TERMS))
        if self.refs:
            parts.append("参考图")
        if self.actor:
            parts.append(self.actor)
        if self.exclude_actor:
            parts.append("换人")
        return "与".join(s for s in parts if s)[:48]


@dataclass(frozen=True, slots=True)
class Hit:
    id: str
    iid: int
    tags: Observation
    quality: float = .5


def select(pictures, query):
    return [p for p in pictures if p.tags.witness(query.groups, query.exclude) is not None]


@lru_cache(maxsize=1024)
def _eligible_pairs(labels):
    # Content-independent vocabulary rules. Never cache a work, owner or query here.
    return tuple((a, b) for a, b in combinations(sorted(labels), 2)
                 if PARENTS.get(a) != b and PARENTS.get(b) != a
                 and TERMS[a].group != "angle" and TERMS[b].group != "angle")


def aggregate(matches, query):
    """Count distinct works, considering only subjects that can extend every current group."""
    singles, pairs = defaultdict(set), defaultdict(set)
    words = query.words
    # A work's stills are usually adjacent. Repeated observations count just once.
    # Bound temporary memory to one work and never merge two people's labels.
    previous, observed = None, set()
    for hit in matches:
        if previous != hit.iid:
            previous = hit.iid
            observed.clear()
        for bundle in hit.tags.bundles():
            if bundle in observed:
                continue
            observed.add(bundle)
            if query.groups and not all(not bundle.isdisjoint(group) for group in query.groups):
                continue
            eligible = bundle - words - ACTIVE_ONLY
            for label in eligible:
                singles[label].add(hit.iid)
            if not words and 2 <= len(eligible) <= 32:
                for pair in _eligible_pairs(eligible):
                    pairs[pair].add(hit.iid)
    return dict(singles), dict(pairs)


def term_info(uid, count):
    term = TERMS[uid]
    return dict(id=uid, name=term.name, group=term.group, count=count)


def refine(matches, query):
    singles, _ = aggregate(matches, query)
    buckets = {}
    for uid in sorted(singles, key=lambda t: (-len(singles[t]), t)):
        kind = TERMS[uid].group
        if any(PARENTS.get(t) == uid for t in query.included):
            continue
        buckets.setdefault(kind, []).append(term_info(uid, len(singles[uid])))
    titles = {"state": "穿着与状态", "outfit": "常见搭配", "scene": "常见场景"}
    return [dict(title=titles.get(k, GROUPS[k]), terms=buckets[k][:12])
            for k in ("state", "outfit", "scene", "look", "action", "angle") if k in buckets]


def order(matches, *, focus="", affinity=None):
    """One result per work before its second result. Keep the clicked photo first."""
    affinity = affinity or {}
    ranking = sorted(matches, key=lambda p: (p.id != focus, -affinity.get(p.id, 0), -p.quality, p.id))
    # Equivalent to the previous stable second sort by occurrence number.
    # Preserve the exact first-pass order inside each round, including ties.
    seen = {}
    rounds = []
    for hit in ranking:
        occurrence = seen.get(hit.iid, 0)
        if occurrence == len(rounds):
            rounds.append([])
        rounds[occurrence].append(hit)
        seen[hit.iid] = occurrence + 1
    return [hit for group in rounds for hit in group]
