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
ECHO = "上次照搬了前章的收尾。保留原事件，把笔停在本章才发生的变化上。"
LITERAL = "结尾把连续的字幕直接当成了旁白。保留最后的事实和选择，用讲述者自己的话收住，别抄译文。"
REVISIONS = (RELAY, SCRIPT, FRAGMENTS, CODA, ECHO, LITERAL)

_QUOTED = re.compile(r'「[^」]*」|“[^”]*”|『[^』]*』|"[^"]*"')
_REPORTED = re.compile(
    r"(?:我|他|她|对方)(?:又|还|再|便|就|低声|继续|接着|轻声)?"
    r"(?:说(?!不出|不上|不准|服|明|法|话)|问(?!题|路|心)|回答|答道|说道|喊道|回道)"
)
_TAIL = re.compile(r"[。！？!?…]+")
_LABEL = re.compile(r"^(?:【(?:她|他|女主|男主|旁白|场景|视角[^】]*)】|(?:女主|男主|旁白)\s*[：:])\s*")


def _line(value: str) -> str:
    return _LABEL.sub("", value.strip()).strip()


# One complete scene may take most of a normal response. Keep the same
# sanity bound for marked pages and prose-only repairs, independent of the
# target length given to the writer. The provider limit remains unchanged.
MAX_CHAPTER_CHARS = 2670


def standalone(text: str) -> bool:
    """A writer may return only the requested chapter, without the JSON wrapper."""
    if not 100 <= len(text) <= MAX_CHAPTER_CHARS or not re.search(r"[。！？…][」”』]?$", text):
        return False
    if re.search(r"[{}\[\]<>]|^\s*(?:#{1,6}|```|第.{1,6}[章幕]|【|(?:idx|page|narration)\b)", text, re.M | re.I):
        return False
    narrative = _QUOTED.sub("", text)
    if re.search(r"抱歉|对不起[，, ]*我(?:不能|无法)|作为(?:一个)?(?:AI|语言模型)|"
                 r"(?:无法|不能)(?:为你|为您|提供|满足|生成|创作|继续撰写)|以下是|内容政策|安全策略|"
                 r"(?:^|\n)\s*(?:思考|说明|正文|分析|提示|改写)[：:]", narrative, re.I):
        return False
    return len(_TAIL.findall(narrative)) >= 3 and len(re.findall(r"[\u4e00-\u9fff]", text)) >= 70


def _unbroken(text: str) -> str:
    """Recover a missing paragraph separator only at complete narrative sentences."""
    if len(text) < 360:
        return text
    # A quote and its attribution belong together. An unmatched quote makes
    # the remaining boundaries uncertain, so leave them alone.
    stops = []
    delimiters = {'「': '」', '“': '”', '『': '』', '"': '"'}
    closing = ""
    for i, char in enumerate(text):
        if closing:
            if char == closing:
                closing = ""
                # Dialogue-heavy chapters may have almost no stops outside
                # quotes. Keep a trailing attribution with its speaker.
                if (i and text[i - 1] in "。！？" and not re.match(
                        r"[，。！？、…：；]|.{0,8}(?:说|问|道|答|喊|叫|回了|补了)", text[i + 1:i + 12])):
                    stops.append(i + 1)
        elif char in delimiters:
            closing = delimiters[char]
        elif char in "。！？" and (i + 1 == len(text) or text[i+1] not in "。！？"):
            stops.append(i + 1)
    if len(stops) < 4 or closing:
        return text
    breaks = [0]
    count = min(9, max(2, round(len(text) / 150)))
    for k in range(1, count):
        choices = [i for i in stops if breaks[-1] + 65 <= i <= len(text) - 65]
        if choices:
            breaks.append(min(choices, key=lambda i: abs(i - k * len(text) / count)))
    return "\n\n".join(text[a:b] for a, b in zip(breaks, breaks[1:] + [len(text)]))


def without_epigraph(text: str, epigraph: str, pov: str) -> str:
    """Only drop an isolated duplicate of the separately displayed front matter."""
    first, sep, rest = text.partition("\n\n")
    if not sep or len(rest) < 100 or len(epigraph) < 10 or _QUOTED.search(first):
        return text
    variants = {epigraph}
    if pov in {"female", "male"}:
        variants.add(epigraph.replace("她" if pov == "female" else "他", "我"))
    return rest if first in variants else text


def copied_close(text: str, earlier: Iterable[str]) -> bool:
    """Catch a recycled narrative ending, not borrowed dialogue or a short refrain."""
    if len(text) < 300:
        return False
    # A full repeated exchange embedded in narration can span quotes.
    body = text.rstrip()
    passage = body[-48:]
    tail = body[-26:]
    # Mask whole quotes before slicing, even if one crosses the window.
    plain = _QUOTED.sub(lambda m: " " * len(m[0]), body)
    if len(plain[-48:].replace(" ", "")) < 30:
        return False
    normalize = str.maketrans("我他她", "某某某")
    for other in earlier:
        previous = other.rstrip()[-120:]
        if passage in previous:
            return True
        if (tail.translate(normalize) in previous.translate(normalize) and not re.search(r'[「」“”『』"\n]', tail)
                and re.search(r"[，。！？：]", tail[:-1])):
            return True
    return False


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
            return "\n\n".join(_unbroken("".join(g)) for g in groups)
    if len(lines) > 6 and not _QUOTED.search(text) and sum(
        len(_TAIL.findall(s)) <= 1 for s in lines
    ) >= len(lines) * .8:
        # Unambiguous all-narration hard wraps. Keep sentence order, punctuation,
        # every character and any deliberate isolated last beat. No network call.
        count = min(6, max(2, round(sum(map(len, lines)) / 115)), len(lines) // 2)
        bounds = [round(i * len(lines) / count) for i in range(count + 1)]
        return "\n\n".join("".join(lines[a:b]) for a, b in zip(bounds, bounds[1:]))
    return "\n\n".join(_unbroken(line) for line in lines)


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def pasted_ending(text: str, sources: Iterable[str]) -> bool:
    """Look for two adjacent, substantial cues pasted as the closing narration."""
    if text.rstrip().endswith(("」", "”", "』", '"')):
        return False
    ending = _plain(_QUOTED.sub("", text)[-240:])
    # A long, untranslated penultimate cue may be followed by a
    # paraphrase of the last one. Require a second distinct source match.
    previous = ""
    for source in sources:
        line = _plain(source)
        if len(previous) >= 22 and len(line) >= 10:
            stem = previous[:max(22, len(previous) - 5)]
            if stem in ending[-90:]:
                rest = ending.rsplit(stem, 1)[-1]
                if len(rest) <= 45 and any(line[i:i+6] in rest for i in range(len(line) - 5)):
                    return True
        if (min(len(previous), len(line)) >= 10 and len(previous + line) >= 36
                and ending.endswith(previous + line)):
            return True
        previous = line
    return False


def closing_patch(text: str, suggestion: object) -> str:
    """A line edit cannot replace the chapter or append an extra scene."""
    prefix, sep, last = text.rpartition("\n\n")
    if not sep or not isinstance(suggestion, str):
        return ""
    line = suggestion.strip()
    # Some editors echo the previous paragraph as context. Only discard an
    # exact suffix of the unchanged draft. Never splice unrelated paragraphs.
    echoed, boundary, replacement = line.rpartition("\n\n")
    if boundary and len(echoed) >= 16 and prefix.endswith(echoed):
        line = replacement.strip()
    if (not 8 <= len(line) <= min(360, len(last) + 65)
            or re.search(r"[\r\n{}<>]|^(?:【|#|说明|抱歉|作为AI|以下是)", line)
            or not re.search(r"[。！？…][」”』]?$", line)
            or line in prefix or line == last):
        return ""
    return prefix + sep + line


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
    # Count sustained narration, not the line breaks needed by dialogue.
    # A genuine exchange can make the *average* paragraph very short.
    developed = [p for line in lines if len(p := _QUOTED.sub("", line)) >= 25
                 and len(_TAIL.findall(p)) >= 2]
    scene = len(developed) >= 3 and sum(map(len, developed)) * 3 >= extent
    if ((len(quotes) >= 10 and quoted * 2 >= extent)
            or (not scene and len(quotes) >= 16 and quoted * 4 >= extent)
            or (not scene and standalones >= 7 and standalones * 2 >= len(lines))):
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
    if not scene and len(lines) >= 8 and ((len(lines) >= 14 and extent < len(lines) * 52) or sum(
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
