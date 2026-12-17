"""Evidence for long fiction. The plot outline is an index, never the sole source."""
from __future__ import annotations

import re

# Characters after adding line numbers. This comfortably fits a normal chapter.
# Very talkative sources retain turns across the full interval in a bounded window.
CAPTION_LIMIT = 3400


# A mixed scene can advance the plot and include a physical encounter.
# Only source descriptions are evidence. Do not infer one from a cast name,
# a tone, an ambiguous subtitle, a planner's embellishment or the book style.
_INTIMATE_EVENT = re.compile(
    r"性行为|性交|交合|做爱|口交|亲热|爱抚|抚摸.{0,5}(?:胸|乳|下体)|"
    r"发生(?:了)?(?:性|亲密)关系|亲密(?:接触|行为|戏)|性侵|强奸|"
    r"(?:遭到|强行|继续|在旁|轮番|正在|趁机|持续)侵犯|"
    r"插入(?:她|他|体内)|射精|性爱"
)


def mixed_event(detail: str) -> bool:
    """Guide emphasis only. Never change chapter kind or reader visibility."""
    return any(_INTIMATE_EVENT.search(part) and not re.search(
        r"拒绝|没有|并未|尚未|未遂|差点|险些|避免|阻止|谈及|谈论|提起|打算|假如|如果|回忆|想起|梦见|担心|试图|企图|隐私|版权|性侵犯案", part,
    ) for part in re.split(r"[。！？；\n]", detail))


def chapter_cues(cues: list, start: int, end: int, next_start: int | None) -> list:
    """Keep even one-character replies. A shared boundary belongs to the new scene."""
    stop = end + 1
    if next_start is not None and start < next_start <= end:
        stop = next_start
    return [c for c in cues if start <= int(c.start_ms) < stop and str(c.text).strip()]


def _turns(cues: list) -> list[str]:
    turns = []
    for c in cues:
        text = " ".join(str(c.text).split())
        if len(text) > 340:
            text = text[:225] + "…" + text[-110:]
        turns.append(f"#{int(c.line_no)} {text}")
    return turns


def transcript(cues: list, quote_ms: int = 0, *, budget: int = CAPTION_LIMIT) -> str:
    """Full ordered dialogue, with explicit gaps. Oversized scenes use adjacent turns,
    not the first N lines or isolated quotes. Never renumber evidence for film stills.
    """
    if not cues or budget < 1:
        return ""
    turns = _turns(cues)

    def render(indices: list[int]) -> str:
        result = []
        previous = -1
        for i in indices:
            if previous >= 0:
                if i != previous + 1:
                    result.append("\n…（节选）\n")
                elif int(cues[i].start_ms) - int(cues[previous].end_ms) > 12000:
                    result.append("\n…（停顿）\n")
                else:
                    result.append(" | ")
            result.append(turns[i])
            previous = i
        return "".join(result)

    size = len(turns)
    if sum(map(len, turns)) <= budget:
        text = render(list(range(size)))
        if len(text) <= budget:
            return text

    # Reserve opening, ending and the chosen exchange, then spread anchors across
    # the scene. Expand their neighbourhoods outwards instead of chopping a sentence.
    seeds = [0, size - 1]
    if quote_ms:
        seeds.append(min(range(size), key=lambda i: abs(int(cues[i].start_ms) - quote_ms)))
    sections = min(10, max(2, budget // 330))
    seeds.extend(round((size - 1) * n / sections) for n in range(1, sections))
    chosen: set[int] = set()
    room = budget
    for radius in range(size):
        for seed in seeds:
            for i in ((seed,) if not radius else (seed - radius, seed + radius)):
                if i < 0 or i >= size or i in chosen:
                    continue
                cost = len(turns[i]) + 10
                if cost <= room:
                    chosen.add(i)
                    room -= cost
        if room < 16 or radius > size // sections + 1:
            break
    return render(sorted(chosen))


# The original self writer used at most ten short lines. The full cue list
# remains the source of truth for timing, analysis and dialogue attribution.
_WRITE_LIMIT = 10
_BOUNDARY = re.compile(r"^(?:不|别|停|不要|住手|不行|等等|不可以|我不愿意|放开|算了|やめて|いや|だめ|no|stop)$", re.I)


# A quantity or deadline and its consequence often span adjacent cues.
# Picking isolated lines from such an exchange can change the event itself.
_QUANTITY = r"[0-9０-９一二三四五六七八九十百两半]{1,8}"
_TERMS = re.compile(
    rf"(?:数到?|等到?|再来|限时|还剩|最多|至少){_QUANTITY}(?:下|次|遍|秒|分钟|小时|天)?"
    rf"|{_QUANTITY}(?:下|秒钟?|分钟|小时|点钟?|天)(?:之内|以内|以前|之前|之后|为止|就|再|后)"
    r"|(?:如果|要是|只要|除非|否则|不然|答应|约好|说好|约定|轮到|算我|算你)"
)


def _turn(cues: list, texts: list[str], room: int) -> list[int]:
    """Densest short, continuous exchange around explicit terms, never a guessed summary."""
    width = min(4, room)
    if width < 1:
        return []
    marks = {i for i, s in enumerate(texts) if _TERMS.search(s)}
    if not marks:
        return []
    best: list[int] = []
    score = (0, 0)
    for first in sorted(marks):
        window = [first]
        for i in range(first + 1, min(first + width, len(cues))):
            if cues[i].start_ms - cues[i-1].end_ms > 12000:
                break
            window.append(i)
        # Prefer the action AND its consequence, not a lone number.
        rank = (len(marks.intersection(window)), sum(len(texts[i]) > 2 for i in window))
        if rank > score:
            best, score = window, rank
    return best


def writing_evidence(cues: list, quote_ms: int = 0, *, condensed: bool = False) -> str:
    """Small adjacent excerpts, separated at gaps. Preserve pivotal short replies.

    Never hand prose generation a caption stream to imitate. Keep the original
    line numbers available for optional illustration hints. On revision let
    the writer see the underlying event and only the most relevant exchange.
    """
    if not cues:
        return ""
    limit = 4 if condensed else _WRITE_LIMIT
    texts = [re.sub(r"[\W_]+", "", str(c.text)).casefold() for c in cues]
    chosen: set[int] = set()

    def add(i: int) -> None:
        if 0 <= i < len(cues) and len(chosen) < limit and texts[i]:
            chosen.add(i)

    def beside(i: int) -> None:
        for j in (i - 1, i + 1):
            if 0 <= j < len(cues) and abs(cues[j].start_ms - cues[i].start_ms) <= 12000:
                add(j)

    if len(cues) <= limit:
        chosen.update(range(len(cues)))
    else:
        pivot = min(range(len(cues)), key=lambda i: abs(cues[i].start_ms - quote_ms)) if quote_ms else None
        if pivot is not None:
            add(pivot)
        boundary = next((i for i, s in enumerate(texts) if _BOUNDARY.fullmatch(s)), None)
        if boundary is not None:
            add(boundary)
            beside(boundary)
        turn = _turn(cues, texts, limit - len(chosen))
        for i in turn:
            add(i)
        if pivot is not None:
            beside(pivot)
        if turn and not condensed:
            add(len(cues) - 1)
            # Preserve secondary conditions before spending space on filler.
            for i, text in enumerate(texts):
                if _TERMS.search(text):
                    add(i)
                    if len(chosen) >= limit:
                        break

        # Sample across the entire scene like the original writer, but do
        # not let frequent filler crowd out distinct statements or the end.
        unique = {}
        for i, s in enumerate(texts):
            if len(s) >= 3:
                unique.setdefault(s, i)
        if not unique:
            for i, s in enumerate(texts):
                if s:
                    unique.setdefault(s, i)
        covered = {texts[i] for i in chosen}
        pool = [i for s, i in unique.items() if s not in covered]
        room = limit - len(chosen)
        if len(pool) > room > 0:
            # Keep some space to give at least one exchange its context.
            count = max(1, room - (min(3, room // 2) if not chosen else 0))
            stride = max(1, len(pool) // count)
            picks = pool[::stride][:count]
            picks[-1] = pool[-1]
        else:
            picks = pool[:room]
        for i in picks:
            add(i)
        for i in picks:
            beside(i)
            if len(chosen) >= limit:
                break

    excerpts: list[str] = []
    previous = None
    for i in sorted(chosen):
        text = " ".join(str(cues[i].text).split())
        if len(text) > 60:
            text = text[:36] + "…" + text[-20:]
        if previous is not None:
            excerpts.append(" | " if i == previous + 1 and cues[i].start_ms - cues[previous].end_ms <= 12000 else " … ")
        excerpts.append(f"#{int(cues[i].line_no)} {text}")
        previous = i
    return "".join(excerpts)


def illustration_times(cues: list, start: int, end: int, anchor: int = 0) -> list[int]:
    """Use actual local timestamps. Never ask the writer to reconstruct a video."""
    times = sorted({int(c.start_ms) for c in cues if start <= c.start_ms < end})
    span = end - start
    gap = max(3500, span // 5)
    if len(times) < 3 or times[-1] - times[0] < 2 * gap:
        return []
    # The middle frame is also used for an offline edition. Prefer a verified
    # cue close to the centre, leaving room on both sides of the same scene.
    centre = anchor if start + span // 3 <= anchor <= end - span // 3 else start + span // 2
    middle = [ms for ms in times if times[0] + gap <= ms <= times[-1] - gap]
    if not middle:
        return []
    mid = min(middle, key=lambda ms: abs(ms - centre))
    first = min((ms for ms in times if ms <= mid - gap), key=lambda ms: abs(ms - (start + span // 6)))
    last = min((ms for ms in times if ms >= mid + gap), key=lambda ms: abs(ms - (start + span * 5 // 6)))
    return [first, mid, last]


def align_illustration_times(narration: str, cues: list, start: int, end: int, anchor: int = 0) -> list[int]:
    """Deterministically align 3 chapter frames to the opening, turning, and closing
    thirds of the written prose via subtitle lexical overlap—without distracting the
    prose writer with subtitle line numbers."""
    base = illustration_times(cues, start, end, anchor)
    if not cues or not narration or end <= start:
        return base
    span = end - start
    gap = max(3500, span // 5)
    margin = min(3000, span // 12)
    usable = [c for c in cues if start + margin <= int(c.start_ms) < end - margin]
    if len(usable) < 3:
        usable = [c for c in cues if start <= int(c.start_ms) < end]
    if len(usable) < 3:
        return base

    paras = [p.strip() for p in re.split(r"\n\s*\n+", narration.strip()) if p.strip()]
    if len(paras) >= 3:
        cut1 = max(1, len(paras) // 3)
        cut2 = max(cut1 + 1, (len(paras) * 2) // 3)
        thirds = [" ".join(paras[:cut1]), " ".join(paras[cut1:cut2]), " ".join(paras[cut2:])]
    else:
        n = len(narration)
        thirds = [narration[: n // 3], narration[n // 3 : (n * 2) // 3], narration[(n * 2) // 3 :]]

    def _bigrams(text: str) -> set[str]:
        plain = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", "", text).casefold()
        return {plain[i:i + 2] for i in range(len(plain) - 1)} if len(plain) >= 2 else set()

    zone_grams = [_bigrams(t) for t in thirds]
    zone_bounds = [
        (start, start + int(span * 0.42)),
        (start + int(span * 0.28), start + int(span * 0.72)),
        (start + int(span * 0.58), end - margin),
    ]
    picked: list[int | None] = [None, None, None]
    for z, (lo_ms, hi_ms) in enumerate(zone_bounds):
        grams = zone_grams[z]
        if not grams:
            continue
        best_score = 0
        best_ms: int | None = None
        target_ms = start + int(span * (0.18 if z == 0 else 0.52 if z == 1 else 0.82))
        for c in usable:
            ms = int(c.start_ms)
            if not (lo_ms <= ms <= hi_ms):
                continue
            cg = _bigrams(str(c.text))
            score = len(grams & cg)
            if score > best_score or (
                score == best_score and score > 0 and best_ms is not None
                and abs(ms - target_ms) < abs(best_ms - target_ms)
            ):
                best_score = score
                best_ms = ms
        if best_score >= 2:
            picked[z] = best_ms

    if not any(picked):
        return base
    fallback = base if len(base) == 3 else [start + span // 6, start + span // 2, start + span * 5 // 6]
    pts = [picked[i] if picked[i] is not None else fallback[i] for i in range(3)]
    pts.sort()
    end_cap = max(start + 2, end - margin)
    for k in range(1, 3):
        if pts[k] - pts[k - 1] < gap:
            pts[k] = min(end_cap, pts[k - 1] + gap)
    if pts[-1] < end and len(set(pts)) == 3:
        return pts
    return base
