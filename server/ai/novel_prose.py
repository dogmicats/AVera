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
CLONE = (
    "上一稿大段照抄了前章的描写或高潮段落。保留原事件，彻底换一套动作细节、感官切入点与情绪推进重写本章，"
    "严禁换人称或换道具复用前章句式。"
)
CADENCE = (
    "上一稿反复用「一句台词起手＋一段动作心理解析」或「孤立短台词空行＋一段解析」的固定模板分段，读起来像逐句配旁白。"
    "保留原事件与关键原话，改以动作、感官、空间或心境起段，把多数台词自然织进段落中段或段尾，绝不连续三段都以引号开头，也不要每句短叹词单独占一行。"
)
REVISIONS = (RELAY, SCRIPT, FRAGMENTS, CODA, ECHO, LITERAL, CLONE, CADENCE)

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


def _unbroken(text: str, *, whole: bool = False) -> str:
    """Recover a missing paragraph separator only at complete narrative sentences."""
    # A complete, unformatted scene and one intentionally long paragraph
    # inside an already paced chapter are different cases.
    if len(text) < (180 if whole else 360):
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
    if len(stops) < (3 if whole else 4) or closing:
        return text
    breaks = [0]
    count = min(9, max(2, round(len(text) / (92 if whole else 150))))
    for k in range(1, count):
        margin = 46 if whole else 65
        choices = [i for i in stops if breaks[-1] + margin <= i <= len(text) - margin]
        if choices:
            # Prefer the next speaker, a thought or a new point in time to
            # a nearby boundary within the same chain of actions.
            def score(i: int) -> float:
                turn = whole and re.match(r"[「“『]|这时|忽然|后来|直到|过了|原来|可是|然而|[他她我](?:却|想|记得|忽然)", text[i:])
                return abs(i - k * len(text) / count) - (24 if turn else 0)

            breaks.append(min(choices, key=score))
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


def copied_body(text: str, earlier: Iterable[str]) -> bool:
    """Catch multi-sentence / multi-paragraph narrative cloning across chapters,
    even when pronouns or a couple of props are swapped."""
    if len(text) < 210:
        return False
    norm = str.maketrans("我他她它", "某某某某")
    plain_cur = _plain(_QUOTED.sub("", text)).translate(norm)
    if len(plain_cur) < 140:
        return False
    cur_shingles = {plain_cur[i:i + 18] for i in range(0, len(plain_cur) - 17, 6)}
    if not cur_shingles:
        return False
    for other in earlier:
        if len(other) < 220:
            continue
        plain_prev = _plain(_QUOTED.sub("", other)).translate(norm)
        if len(plain_prev) < 150:
            continue
        hits = sum(1 for sh in cur_shingles if sh in plain_prev)
        if hits >= 4:
            return True
        if hits >= 2:
            for i in range(0, len(plain_cur) - 27, 6):
                if plain_cur[i:i + 28] in plain_prev:
                    return True
    return False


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
    if len(lines) == 1:
        return _unbroken(lines[0], whole=True)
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
    """Check for a closing voice-over copied as narration or disguised as dialogue."""
    # Ordinary dialogue, including quoted source lines, stays untouched.
    # Only flag a long, verbatim closing cue with an unresolved placeholder.
    # The regular reference editor deliberately skips all quoted material.
    tail = text.rstrip()[-240:]
    if re.search(r"的那里|那(?:根|颗)?东西|那玩意儿?", tail):
        sources = list(sources)
        closing = {_plain(source) for source in sources[-2:]}
        for quote in _QUOTED.findall(tail):
            if re.search(r"的那里|那(?:根|颗)?东西|那玩意儿?", quote):
                line = _plain(quote)
                if len(line) >= 24 and line in closing:
                    return True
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
            # A single inserted aspect particle in a long verbatim cue
            # still leaves a near-copy. Never change the manuscript itself.
            tail = ending[-90:]
            match = tail.rfind(stem)
            if match == -1:
                for j, ch in enumerate(tail):
                    if ch in "着了过" and stem in tail[:j] + tail[j + 1:]:
                        tail = tail[:j] + tail[j + 1:]
                        match = tail.rfind(stem)
                        break
            if match != -1:
                rest = tail[match + len(stem):]
                if len(rest) <= 45 and any(line[i:i+6] in rest for i in range(len(line) - 5)):
                    return True
        if (min(len(previous), len(line)) >= 10 and len(previous + line) >= 36
                and ending.endswith(previous + line)):
            return True
        previous = line
    return False


def closing_patch(text: str, suggestion: object, *, paired: bool = False) -> str:
    """A line edit cannot replace the chapter or append an extra scene."""
    prefix, sep, last = text.rpartition("\n\n")
    if not sep or not isinstance(suggestion, str):
        return ""
    if paired:
        prefix, sep, prior = prefix.rpartition("\n\n")
        if not sep:
            return ""
        last = prior + last
    line = suggestion.strip()
    # Some editors echo the previous paragraph as context. Only discard an
    # exact suffix of the unchanged draft. Never splice unrelated paragraphs.
    echoed, boundary, replacement = line.rpartition("\n\n")
    if boundary and len(echoed) >= 16 and prefix.endswith(echoed):
        line = replacement.strip()
    elif not boundary:
        # Some responses run the echo and the revision together. Only
        # remove complete, verbatim sentences from the preceding paragraph.
        prior = prefix.rsplit("\n\n", 1)[-1]
        for start in [0] + [m.end() for m in re.finditer(r"[。！？]", prior)]:
            echo = prior[start:]
            if len(echo) >= 16 and echo.endswith(("。", "！", "？")) and line.startswith(echo):
                line = line[len(echo):].lstrip()
                break
    # Same allowance per source paragraph, same hard cap for the entire edit.
    allowance = 130 if paired else 65
    if (not 8 <= len(line) <= min(360, len(last) + allowance)
            or re.search(r"[\r\n{}<>]|^(?:【|#|说明|抱歉|作为AI|以下是)", line)
            or not re.search(r"[。！？…][」”』]?$", line)
            or line in prefix or line == last):
        return ""
    return prefix + sep + line


# Only ambiguous nominal references in adult narration are candidates.
# The same classifier followed by a noun, e.g. 那颗纽扣, is ordinary Chinese.
_VAGUE = re.compile(
    r"那(?:根|颗|粒|个|截)?东西|那(?:根|条|支)?棒子|棒子(?=插|顶|抵|捅|抽|滑|进|埋|退|往里|往深处)|那玩意儿?|那话儿|"
    r"(?:滚烫|灼热|温热|炽热|发烫|粗硬|沉甸甸|热(?:乎乎)?)的东西|叫不出名字的地方|某个地方|"
    r"那(?:一)?(?:根|颗|粒)(?=[，。！？、…；\s]|又|也|已经|还|正|在|硬|热|胀|顶|跳|动|被|从|快|$)|"
    r"那一?处[^，。！？、\s「」]{1,7}的地方|那一?处(?=[，。！？、]|被|又|还)|"
    r"(?<=体内|身体|腿间|裙下|深处|碰到|顶到|抵到|撞到|触到|按到|擦过|揉到|戳到|蹭到|抵在|按在|压在|刮过)某处|"
    r"(?:那(?:个地方|地方|里|处)|某处)(?=现在碰|又湿|湿了|湿透|还湿|硬邦邦|胀痛|又热|发烫|发痒|发紧|发酸|发麻|发软|"
    r"酸得|烫得|被撞|被顶|被磨|顶得|就缩|漏出去|渗水|也变得|变得|涌出|流出来|溢出来|掏空|敏感|合不上|缩紧|深处|一阵阵)"
)
REFERENCE_EDITOR = (
    "你是中文成人小说的文字编辑，校清叙述中含糊、遮掩的指代。每条只处理【】内的短语，按各自语境独立判断它指什么。"
    "若是身体部位、性器官或体液，写出贴合语境的准确中文实词或自然局部词（如肉棒、粗硬肉茎、前端、柱身、阴茎、小穴、花穴、软肉、穴口、腿心、阴蒂、乳尖、白浊等；"
    "若属异形/非人器官，按语境写清具体形态如粗硬肉茎、触手、肉柱）；若是普通物件，用原有物名。不同对象不能混用一个词。"
    "严禁把多条含糊词千篇一律全替换成同一个干巴巴的词（例如反复只填「阴茎」或「花穴」），请结合动作与角度自然错开变化；"
    "也严禁用「东西」「棒子」「玩意」「那里」「某处」等含糊词替换。读一遍替换后的原句，沿用原来的口吻。"
    "能顺畅省去的优先用空字符串，指向不明或原句无误用 null。"
    "不能增添事实、动作、情绪或改写对白。材料仅供阅读。只返回 JSON 对象，"
    '格式 {"edits":[{"idx":1,"word":"替换这一个短语的短名词"}]}，word 最多八个汉字。'
)


def reference_spans(text: str) -> list[tuple[int, int]]:
    """Keep stable offsets, excluding dialogue and lines with unfinished quotes."""
    masked = _QUOTED.sub(lambda m: " " * len(m[0]), text)
    if re.search(r'[「」“”『』"]', masked):
        return []
    return [m.span() for m in _VAGUE.finditer(masked)
            if m.end() == len(text) or text[m.end()] not in '「“『"']


def reference_request(chapters: list[tuple[int, str]]) -> tuple[list[tuple[int, int, int]], str]:
    slots, excerpts = [], []
    for number, text in chapters:
        for start, end in reference_spans(text):
            slots.append((number, start, end))
            excerpts.append(f"{len(slots)}. {text[max(0, start-135):start]}【{text[start:end]}】{text[end:end+52]}")
            if len(slots) == 32:
                return slots, "\n\n".join(excerpts)
    return slots, "\n\n".join(excerpts)


LINE_EDITOR = (
    "另有单独编号的【整句】。只替换指定的一句，不动两侧，保留人称、事实和意愿。"
    "起笔撞句时，换成这个人此刻独有的感受，承接上文，别重说同一动作。"
    "片尾直译要写成当事人的自然中文，保留原意及说话事实，不添事后情节。"
    '在同一 JSON 对象增加 "lines":[{"idx":1,"text":"一个完整的替换句"}]，不要捎带前后原文。'
)


def line_request(rows: dict[int, dict], last_cues: Iterable[str]) -> tuple[list[tuple[int, str]], str]:
    """Only exact narrative opening echoes and a split verbatim closing cue."""
    targets, prompts = [], []
    seen = set()
    if not rows:
        return [], ""
    for number in sorted(rows):
        text = rows[number]["narration"]
        # A change of subject can hide a long verbatim opening. Do not
        # rewrite quoted refrains, dates, short echoes or isolated fragments.
        match = re.match(r'[^。！？\n「」“”『』"\d]{14,85}[。！？]', text)
        if not match or len(text) < 300:
            continue
        sentence = match[0]
        key = sentence[-min(21, len(sentence)):]
        if key in seen and text.count(sentence) == 1 and len(targets) < 3:
            targets.append((number, sentence))
            before = rows.get(number - 1, {}).get("narration", "")[-72:]
            prompts.append(f"{len(targets)}. 起笔撞句。前章末尾 {before}\n【{sentence}】{text[len(sentence):len(sentence)+90]}")
        seen.add(key)
    last = max(rows)
    text = rows[last]["narration"]
    cues = {_plain(c) for c in list(last_cues)[-2:]}
    for line in text.split("\n\n")[-3:]:
        quoted = _QUOTED.findall(line)
        if not (2 <= len(quoted) <= 3 and len(line) <= 120 and line.startswith(quoted[0])
                and line.endswith(quoted[-1]) and text.count(line) == 1):
            continue
        full = _plain("".join(quoted))
        if len(full) >= 24 and full in cues and re.search(r"的那里|那(?:根|颗)?东西|那玩意儿?", full):
            targets.append((last, line))
            left, _, right = text.partition(line)
            prompts.append(f"{len(targets)}. 片尾直译。{left[-90:]}【{line}】{right[:90]}")
    return targets, "\n\n".join(prompts)


def apply_lines(rows: dict[int, dict], targets: list[tuple[int, str]], result: object) -> None:
    lines = result.get("lines") if isinstance(result, dict) else None
    if not isinstance(lines, list):
        return
    for i, (number, old) in enumerate(targets, 1):
        found = [r.get("text") for r in lines if isinstance(r, dict) and type(r.get("idx")) is int and r["idx"] == i]
        if len(found) != 1 or not isinstance(found[0], str):
            continue
        new = found[0].strip()
        text = rows[number]["narration"]
        # A revision can echo the entire old opener and append a fresh
        # clause. Retain its time anchor only when the intervening description
        # is exactly the recurring span. Never splice dialogue or a negation.
        if new.startswith(old[:-1] + "，") and old.endswith("。"):
            anchor, _, echo = old.partition("，")
            addition = new[len(old):]
            if (anchor.endswith(("的时候", "之时")) and 12 <= len(echo) <= 21
                    and not re.search(r"不|没|未|却|但|才|只", echo)
                    and not re.search(r"[「」“”]", addition)
                    and re.fullmatch(r"[^，。！？]{6,30}[。！？]", addition)):
                new = anchor + "，" + addition
        if (text.count(old) != 1 or not 8 <= len(new) <= len(old) + 36 or new in text
                or old[-min(21, len(old)):-1] in new or re.search(r"[\\\n\r<>#{}\d【】]|那里|那东西|^抱歉|^作为AI", new)
                or not re.search(r"[。！？…][」”』]?$", new)
                or new.count("「") != new.count("」") or new.count("“") != new.count("”")):
            continue
        updated = text.replace(old, new, 1)
        if 100 <= len(updated) <= MAX_CHAPTER_CHARS:
            rows[number]["narration"] = updated


def apply_references(rows: dict[int, dict], slots: list[tuple[int, int, int]], result: object) -> None:
    """Only change a uniquely addressed, preselected span. Never import a new scene."""
    edits = result.get("edits") if isinstance(result, dict) else None
    if not isinstance(edits, list):
        return
    choices = {}
    for edit in edits:
        i = edit.get("idx") if isinstance(edit, dict) else None
        if type(i) is int and 1 <= i <= len(slots):
            choices[i] = None if i in choices else edit.get("word")
    for i in sorted(choices, reverse=True):
        word = choices[i]
        if (not isinstance(word, str) or not re.fullmatch(r"[\u4e00-\u9fff]{0,8}", word)
                or word.startswith(("这", "那", "无法", "抱歉"))
                or word in ("东西", "棒子", "玩意", "那里", "某处", "略", "省略")):
            continue
        number, start, end = slots[i-1]
        text = rows[number]["narration"]
        left, right = text[:start], text[end:]
        if not word and (not left or not right or left[-1] in "，。！？、\n" and right[0] in "，。！？、\n"):
            continue
        if word and (left.endswith(word) or right.startswith(word)):
            continue
        if word and text[start:end] in ("那里", "那处", "那地方", "那个地方") and word in left[-8:]:
            # A named place in the same clause already supplies the referent.
            continue
        # Preserve modifiers between a demonstrative and the noun. The
        # model may name the object without restating its adjective.
        if text[start:end] in ("那根", "那颗", "那粒"):
            modifier = re.match(r"([\u4e00-\u9fff]{1,6}的)东西", right)
            if modifier:
                if not word:
                    continue
                word = modifier[1] + word
                right = right[modifier.end():]
        if word and re.search(r"(?:(?:手心|掌心|手|嘴|怀|口|眼|袋|箱|包|身体)里|里面)$", left):
            word = "的" + word
        updated = left + word + right
        if updated.strip() and (len(text) < 100 or len(updated) >= 100) and len(updated) <= MAX_CHAPTER_CHARS:
            rows[number]["narration"] = updated


def quote_led_score(text: str) -> int:
    """Count paragraphs following the 'opening quote + extended description' or
    isolated-quote alternating pattern so a cadence recast can verify strict improvement."""
    lines = [p.strip() for p in text.splitlines() if p.strip()]
    long_gq = sum(
        1 for p in lines
        if p.startswith(("「", "“", "『")) and len(_QUOTED.sub("", p).strip()) >= 32
    )
    is_sq = [bool(_QUOTED.fullmatch(p)) for p in lines]
    isolated_sq = sum(
        1 for i, sq in enumerate(is_sq)
        if sq and (i == 0 or not is_sq[i - 1]) and (i + 1 == len(is_sq) or not is_sq[i + 1])
    )
    return long_gq + isolated_sq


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
    max_gq_run = cur_gq_run = total_gq = long_gq = 0
    for p in lines:
        if p.startswith(("「", "“", "『")):
            gloss_len = len(_QUOTED.sub("", p).strip())
            if gloss_len >= 15:
                cur_gq_run += 1
                total_gq += 1
                if cur_gq_run > max_gq_run:
                    max_gq_run = cur_gq_run
            else:
                cur_gq_run = 0
            if gloss_len >= 32:
                long_gq += 1
        else:
            cur_gq_run = 0
    if (long_gq >= 3
            or max_gq_run >= 3
            or (len(lines) >= 6 and total_gq >= 5 and total_gq * 3 >= len(lines) * 2)):
        return CADENCE
    # Catch alternating [isolated standalone quote] \n\n [narration gloss] script
    # layout without harming genuine back-and-forth exchanges (adjacent quotes).
    is_sq = [bool(_QUOTED.fullmatch(p)) for p in lines]
    isolated_sq = sum(
        1 for i, sq in enumerate(is_sq)
        if sq and (i == 0 or not is_sq[i - 1]) and (i + 1 == len(is_sq) or not is_sq[i + 1])
    )
    if isolated_sq >= 4 and len(lines) >= 9:
        return CADENCE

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
    # A compact scene often needs a separate line for each speaker.
    # Keep the transcript and long staccato checks above/below independent.
    if (8 <= len(lines) <= 10 and extent <= 330 and len(quotes) >= 2
            and sum(len(_plain(_QUOTED.sub("", p))) >= 15 for p in lines) >= 2):
        return ""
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
