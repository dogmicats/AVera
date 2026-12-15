"""Evidence for long fiction. The plot outline is an index, never the sole source."""
from __future__ import annotations

# Characters after adding line numbers. This comfortably fits a normal chapter.
# Very talkative sources retain turns across the full interval in a bounded window.
CAPTION_LIMIT = 3400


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
