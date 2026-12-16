"""Narrow, local checks for fiction that has degenerated into a transcript.

A short dramatic paragraph, a direct exchange and an intentional echo are all
legitimate. Never rewrite the words or run these on retrieval of an edition.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

RELAY = (
    "上一稿只是逐句转述。把这一串问答放下，用人物此刻的行动、感觉和判断重写同一场戏。"
    "保留已经发生的事和界限。只在一句话真的改变下一步行动时让它响起。"
)
SCRIPT = (
    "上一稿读起来像字幕。删去无变化的来回应答，别给它们轮流配解说。"
    "用连贯叙述带出人物关系和处境的变化，保留有后果的那一刻。"
)
FRAGMENTS = (
    "上一稿每句话都另起一行。让同一个念头、行动与后果在一段内自然展开，"
    "在意思真正转弯时再分段。通常写成四至六个连贯的自然段，过场可更短。"
)
CODA = "上次把结尾写过了。留在原片的最后一件事里，写清它发生时人物所能经历的变化，停在当时。不要添加事后的去向、道具和动作。"
REVISIONS = (RELAY, SCRIPT, FRAGMENTS, CODA)

_QUOTED = re.compile(r'「[^」]*」|“[^”]*”|『[^』]*』|"[^"]*"')
_REPORTED = re.compile(
    r"(?:我|他|她|对方)(?:又|还|再|便|就|低声|继续|接着|轻声)?"
    r"(?:说(?!不出|不上|不准|服|明|法|话)|问(?!题|路|心)|回答|答道|说道|喊道|回道)"
)
_TAIL = re.compile(r"[。！？!?…]+")
_LABEL = re.compile(r"^(?:【(?:她|他|女主|男主|旁白|场景|视角[^】]*)】|(?:女主|男主|旁白)\s*[：:])\s*")


def _line(value: str) -> str:
    return _LABEL.sub("", value.strip()).strip()


def paragraphs(raw: str) -> str:
    """Treat explicit blank lines as paragraphs. Preserve dialogue boundaries.

    Some providers insert a newline after every sentence even within blank-line
    delimited paragraphs. Rejoin only mechanical breaks in ordinary narration.
    An unattributed exchange must never be glued into one speaker's utterance.
    """
    text = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""
    # Some JSON providers double-escape line breaks in a single string.
    if "\n" not in text and r"\n\n" in text:
        text = text.replace(r"\n", "\n")
    groups = [[s for line in block.splitlines() if (s := _line(line))]
              for block in re.split(r"\n[ \t　]*\n+", text)]
    groups = [g for g in groups if g]
    lines = [s for group in groups for s in group]
    if not lines:
        return ""
    # Explicit boundaries have priority over soft wrapping inside each block.
    if 1 < len(groups) <= 6 and len(groups) != len(lines):
        if all(not _QUOTED.search(line) for g in groups if len(g) > 1 for line in g):
            return "\n\n".join("".join(g) for g in groups)
    if len(lines) > 6 and not _QUOTED.search(text) and sum(
        len(_TAIL.findall(s)) <= 1 for s in lines
    ) >= len(lines) * .8:
        # Unambiguous all-narration hard wraps. Keep sentence order, punctuation,
        # every character and any deliberate isolated last beat. No network call.
        count = min(6, max(2, round(sum(map(len, lines)) / 115)), len(lines) // 2)
        bounds = [round(i * len(lines) / count) for i in range(count + 1)]
        return "\n\n".join("".join(lines[a:b]) for a, b in zip(bounds, bounds[1:]))
    return "\n\n".join(lines)


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def problem(text: str, sources: Iterable[str] = (), *, raw: str = "") -> str:
    """Look for a sustained pattern rather than the occurrence of a word."""
    lines = [p.strip() for p in text.splitlines() if p.strip()]
    extent = len(re.sub(r"\s+", "", text))
    if not extent:
        return ""
    if raw and sum(bool(_LABEL.match(p.strip())) for p in raw.splitlines()) >= 5:
        return SCRIPT
    narrative = _QUOTED.sub("", text)
    attributions = len(_REPORTED.findall(narrative))
    if attributions >= 6 and attributions * 100 >= extent:
        return RELAY
    # Quoted cues or rephrased lines can form a script without speaker tags.
    quotes = _QUOTED.findall(text)
    quoted = sum(len(q) - 2 for q in quotes)
    standalones = sum(bool(_QUOTED.fullmatch(p)) for p in lines)
    if ((len(quotes) >= 10 and quoted * 2 >= extent)
            or (len(quotes) >= 16 and quoted * 4 >= extent)
            or (standalones >= 7 and standalones * 2 >= len(lines))):
        return SCRIPT

    # Count different whole utterances in source order. Common interjections
    # and a genuine repeated refrain cannot qualify on their own.
    prose = _plain(text)
    seen: set[str] = set()
    cursor = copied = 0
    for source in sources:
        line = _plain(source)
        if len(line) < 4 or line in seen:
            continue
        at = prose.find(line, cursor)
        if at < 0:
            continue
        seen.add(line)
        cursor = at + len(line)
        copied += len(line)
        if len(seen) >= 8 and copied * 4 >= len(prose):
            return SCRIPT
    if len(lines) >= 8 and ((len(lines) >= 14 and extent < len(lines) * 52) or sum(
            len(p) <= 36 or len(_TAIL.findall(p)) <= 1 for p in lines
    ) >= .7 * len(lines)):
        return FRAGMENTS
    return ""


# An isolated closing scene is different from enriching a stated event.
# Look for several *new, connected concrete actions*, never for absence of
# exact paraphrases of an outline, individual adjectives or a film-specific
# blacklist of props. Quoted plans and comparisons do not constitute actions.
_MOVE = re.compile(r"(?:走|跑|转|去|来|赶|溜|回|进|退|冲|拐|驶|骑|钻|追|登)(?:到|进|向|往|入|出|上|下|了)")
_HANDLE = re.compile(r"拿起|拿了|取出|摸出|掏出|递给|捡起|端起|端来|拨通|买了|提起|翻出|打开|拧开|推开|拉开|启动|登上|坐上|点燃|点了|放下|穿上|穿好|按下|拆开|关上")
_MODIFIER = re.compile(r"^(?:那|一|这|两|另|了|他|她|自己|身边的|旁边的|个|只|把|本|张|辆|条|件|支|杯|罐|瓶|包|盒|扇|台|部|枚|双|块|颗|根)+")


def extra_ending(text: str, evidence: str) -> bool:
    """High-confidence new errand after the last narrated scene, not a fact checker."""
    paras = [p.strip() for p in text.splitlines() if p.strip()]
    if len(paras) < 3:
        return False
    ending = _QUOTED.sub("", paras[-1])
    if len(ending) < 30:
        return False
    earlier = evidence + "\n" + "\n".join(paras[:-1])
    moves = actions = 0
    additions = set()
    for phrase in re.split(r"[，。！？、；…：\n]", ending):
        if re.search("仿佛|好像|要是|假如|如果|想起|记得|从前|以为|似乎|没有|并没|没再|本想", phrase):
            continue
        for pattern in (_MOVE, _HANDLE):
            for match in pattern.finditer(phrase):
                obj = _MODIFIER.sub("", phrase[match.end():])
                if len(obj) < 2 or obj[:2] in earlier:
                    continue
                # A route alone or a single act of handling something is weak
                # evidence. Require independent details and both kinds of act.
                additions.add(obj[:2])
                if pattern is _MOVE:
                    moves += 1
                else:
                    actions += 1
    return bool(moves and actions >= 2 and len(additions) >= 3)
