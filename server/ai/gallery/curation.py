"""Request-local selection for theme cards. Never change query membership."""
from collections import Counter, defaultdict
import hashlib
import heapq

from .terms import GROUPS, TERMS

LAYOUT = frozenset({"portrait", "landscape"})
BUSINESS = frozenset({"ol", "uniform", "suit"})
_BUCKETS = {
    "scene": (("场所", ""), ("特殊布景", "effects effects-set fantasy")),
    "look": (("发型与发色", "long-hair short-hair medium-hair straight-hair curly-hair ponytail updo pigtails bangs black-hair brown-hair blonde silver-hair dyed-hair"),
             ("妆容", "light-makeup heavy-makeup red-lips smokey"),
             ("体态与细节", "slim tall petite full curves athletic bust waist long-legs hips abs tan tattoo piercing"),
             ("风格与气质", "")),
    "action": (("动作与互动", ""), ("人数与组合", "alone pair crowd threesome group women"),
               ("姿态", "lying standing seated")),
    "angle": (("镜头与视点", ""), ("景别", "close half-body full-body wide expression detail leg-detail foot-detail chest-detail hip-detail"),
              ("画幅", "landscape portrait")),
}


def subsections(view, labels):
    buckets = _BUCKETS.get(view, ((GROUPS[view], ""),))
    index = {word: title for title, words in buckets for word in words.split()}
    fallback = next(title for title, words in buckets if not words)
    for i, (title, _) in enumerate(buckets):
        part = [t for t in labels if index.get(t, fallback) == title]
        if part:
            yield view if i == 0 else f"{view}-{i}", title, part


def spread(candidates):
    """Keep original order within each direction, alternating directions."""
    lanes = defaultdict(list)
    for q in candidates:
        if len(q.words & BUSINESS) > 1:
            continue
        groups = {TERMS[t].group for t in q.words}
        lane = next(iter(groups)) if len(groups) == 1 else "mix"
        lanes[lane].append(q)
    for i in range(max(map(len, lanes.values()), default=0)):
        for lane in lanes.values():
            if i < len(lane):
                yield lane[i]


def initial_batch(photos):
    # When a large collection gets its first labels together the date describes
    # the indexing run, not the discovery of hundreds of independent themes.
    days = Counter(p.observed // 86400 for p in photos.values() if p.observed > 0)
    return min(days) if days and days[min(days)] >= 100 else None


def ambiguity(words, tags):
    # Distractors found during cover review. Never infer or reject a match
    # from these cues; they only break ties when selecting illustrations.
    costume = tags & {"armor", "battlesuit", "mask", "effects"}
    if words & BUSINESS:
        return 2 if costume else int(not tags & {"office", "meeting", "tie", "white-shirt"})
    if words & {"short-hair", "long-hair", "updo", "ponytail", "red-lips"}:
        return 2 if costume else int(not tags & {"close", "expression", "half-body", "selfie"})
    if "effects" in words:
        return int(not tags & {"battlesuit", "armor", "effects-set", "warrior", "cosplay"})
    return 0


class Covers:
    def __init__(self, photos, labels=None):
        self.labels = labels
        self.photos = photos
        self.view = ""
        self.seed = 0
        self.used = set()
        self.works = Counter()

    def select(self, ranked, cid, words, focus="", *, rotate=True):
        rotate = rotate or bool(self.seed)
        diversify = rotate and len(ranked) >= (4 if self.seed else 12)
        candidates = []
        for rank, h in enumerate(ranked):
            p = self.photos[h.id]
            identity = p.cover_digest or p.path
            # Rotate only among close neighbours. Explicit preferences and
            # reference matches retain their relative priority.
            risk = 0
            if rotate:
                risk = ambiguity(words, self.labels[h.id] if self.labels is not None else frozenset().union(*h.tags.bundles()))
            key = (h.id != focus, identity in self.used, risk, self.works[h.iid],
                   -int(h.quality * 5) if diversify else 0, rank // 8 if diversify else rank)
            candidates.append((key, rank, h, identity))
        chosen, works, images = [], set(), set()
        # Only three distinct covers are shown. Extract the same ordered
        # prefix lazily, including as many duplicates as must be skipped.
        heapq.heapify(candidates)
        def tie(item):
            raw = self.view + cid + item[2].id + (str(self.seed) if self.seed else "")
            return hashlib.blake2s(raw.encode(), digest_size=4).digest(), item[1]

        while candidates and len(chosen) < 3:
            group = [heapq.heappop(candidates)]
            # Rank is unique unless diversity groups up to eight adjacent
            # pictures. Hash only members of a tied group we actually visit.
            while candidates and candidates[0][0] == group[0][0]:
                group.append(heapq.heappop(candidates))
            if len(group) > 1:
                group.sort(key=tie)
            for _, _, h, identity in group:
                if h.iid in works or identity in images:
                    continue
                if chosen and identity in self.used:
                    continue
                chosen.append(h)
                works.add(h.iid)
                images.add(identity)
                if len(chosen) == 3:
                    break
        self.used.update(images)
        self.works.update(works)
        return chosen
