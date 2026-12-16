"""Shared, read-only creator display data and conservative identity matching."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from functools import lru_cache

from server.media.cn_parser import strip_ad_domains, to_simplified_zh

PEOPLE = frozenset(("cn_selfie", "onlyfans", "onlyfans_creator", "twitter_creator"))
CATALOG_KINDS = PEOPLE | {"cn_studio"}


def key(text):
    return to_simplified_zh(str(text or "").strip().lstrip("@")).casefold()


def _kind(value):
    return "person" if value in PEOPLE else value


def _identity_terms(entry):
    return {key(v) for v in [entry["canonical_name"], *entry["aliases"], *entry["handles"]]} - {""}


@lru_cache(maxsize=1)
def _stock():
    from server.domains.creators import load_cn_creators_seed
    return {key(p["canonical_name"]): p for p in load_cn_creators_seed()}


def display_bio(name: str, bio: str) -> str:
    """Only project the exact former bundled text. No writes to user or plugin data."""
    bundled = _stock().get(key(name))
    if bundled and (not bio or hashlib.sha256(bio.encode()).hexdigest() == bundled.get("previous_bio_sha256")):
        return bundled["bio"]
    return bio


def project_builtin(profile):
    if profile["source_kind"] == "curated":
        profile["bio"] = display_bio(profile["canonical_name"], profile["bio"])
        profile["source_name"] = "内置资料"
    return profile


def actor_terms(data):
    return {key(v) for v in [data["name"], *data["aliases"], data["social_handle"]]} - {""}


def profile_match(profile, actor):
    """Rank exact handles and canonical names above a shared alias."""
    if _kind(profile["kind"]) != _kind(actor["creator_kind"]):
        return 0
    name = key(actor["name"])
    handle = key(actor["social_handle"])
    handles = {key(h) for h in profile["handles"]} - {""}
    if handle and handles and handle not in handles:
        return 0
    if handle and handle in handles:
        return 4
    if key(profile["canonical_name"]) == name:
        return 3
    if name and name in _identity_terms(profile):
        return 2
    if key(profile["canonical_name"]) in actor_terms(actor):
        return 2
    return 1 if _identity_terms(profile) & actor_terms(actor) else 0


def strongest(pairs):
    ranked = [(score, obj) for score, obj in pairs if score]
    highest = max((score for score, _ in ranked), default=0)
    best = [obj for score, obj in ranked if score == highest]
    return best[0] if len(best) == 1 else None


class Directory:
    """One snapshot per scan or returned page. The discovery store stays independent."""

    def __init__(self, profiles):
        self.entries = {}
        self.by_term = defaultdict(set)
        self.lengths = set()
        for p in profiles:
            if p["kind"] not in CATALOG_KINDS:
                continue
            identity = p["canonical_key"]
            self.entries[identity] = p
            for term in _identity_terms(p):
                if len(term) < 2 or not any(ch.isalpha() for ch in term):
                    continue
                self.by_term[term].add(identity)
                self.lengths.add(len(term))

    @classmethod
    def read(cls, db):
        from server.domains.creators import _discovery_row
        with db.user_db() as conn:
            rows = conn.execute("SELECT * FROM creator_discover_entries WHERE dismissed=0").fetchall()
        return cls(_discovery_row(r) for r in rows)

    def from_text(self, text, blocked):
        from server.domains.creators import _alias_matches_text
        value = to_simplified_zh(strip_ad_domains(text)).casefold()
        hits = set()
        for width in self.lengths:
            for i in range(len(value) - width + 1):
                term = value[i:i+width]
                owners = self.by_term.get(term)
                if not owners or len(owners) != 1 or term in blocked:
                    continue
                if _alias_matches_text(term, value):
                    hits.update(owners)
        return [self.entries[k] for k in sorted(hits)
                if not _identity_terms(self.entries[k]) & blocked]

    def ambiguous(self, term):
        return len(self.by_term.get(key(term), ())) > 1

    def find(self, actor):
        candidates = {k for term in actor_terms(actor) for k in self.by_term.get(term, ())}
        return strongest((profile_match(self.entries[k], actor), self.entries[k]) for k in candidates)

    def decorate(self, actor):
        if actor["creator_kind"] not in CATALOG_KINDS:
            return
        p = self.find(actor)
        locked = set(actor["locked_fields"])
        bio = actor["bio"]
        platform = actor["platform"]
        tags = list(actor["tags"])
        signature = []
        source = ""
        if p:
            if not {"bio", "bio_json"} & locked:
                if bio and actor["profile_source"] == "discover":
                    bio = display_bio(p["canonical_name"], bio)
                bio = bio or p["bio"]
            if "platform" not in locked:
                platform = platform or p["platform"]
            if not {"tags", "tags_json", "style_tags"} & locked:
                tags = list(dict.fromkeys([*tags, *p["style_tags"]]))
            signature = p["signature_works"]
            source = p["source_name"]
            if "preview_images" in actor:
                from server.domains.creator_visuals import qualified_image
                verified = [u for u in p.get("preview_images", []) if qualified_image(u, p["canonical_key"])]
                actor["preview_images"] = list(dict.fromkeys([*actor["preview_images"], *verified]))[:3]
        # A missing profile is not permission to invent a biography. Use the
        # same visible works as the count, never write these facts into actors.
        facts = actor.pop("_library_facts", "")
        if facts and not bio and not {"bio", "bio_json"} & locked:
            bio, source = facts, "片库记录"
        actor.update(display_bio=bio, display_platform=platform, style_tags=tags,
                     signature_works=signature, profile_label=source)
