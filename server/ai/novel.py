"""Editorial constraints for illustrated stories. Never call a model from a reader."""
from __future__ import annotations

import json
import re
from typing import Any

LONG_STYLES = {
    "ultimate": "",
    "light_novel": "third",
    "diary_female": "female",
    "diary_male": "male",
    "erotica": "third",
}
VOICES = {"third": "近距第三人称", "female": "女主第一人称「我」", "male": "男主第一人称「我」"}
TONES = {
    "atmosphere": "氛围铺陈与暗涌",
    "tension": "心理试探与博弈",
    "escalation": "防线动摇与失守",
    "climax": "官能炽热与沉沦",
    "afterglow": "余韵收束与意象回扣",
}
VOICE_BRIEF = {
    "ultimate": (
        "交织叙事。一章只选一个讲述者。第三人称贴近一个人，女主或男主自己讲时用第一人称。"
        "换章才可换人，换一次要带来上一人不可能知道的东西，或推翻一次误读。"
        "两章以上全书至少两种视角，不要按固定次序轮流出场。"
    ),
    "diary_female": (
        "全书由女主用「我」讲。她不是自己的解说员。让她在意的细节、想说又改口的话、"
        "误听和自我辩解泄露心事。不能直接知道旁人的内心。"
    ),
    "diary_male": (
        "全书由男主用「我」讲。他看见什么，又把什么看错了？让他的措辞、避而不谈的事和他做的事互相印证或拆台。"
        "他对别人的猜想不能写成事实。"
    ),
    "light_novel": (
        "全书近距第三人称，选定同一位焦点人物一路跟随。用该人物才会注意到的具体事物、"
        "言外之意、细碎的生活质地写出轻小说的亲近感与留白。"
    ),
    "erotica": (
        "全书近距第三人称，固定同一位焦点人物。以感官经验写关系的变化；"
        "同一感觉为什么这次不同？不用堆叠形容词代替人物的感受。"
    ),
}
WRITING_RULES = (
    "同一件事到了不同人嘴里，连动词和停顿都会变。让讲述者的偏心、误读和难以启齿的部分藏在选词里。"
    "落笔用眼前能碰到的东西。比喻要有这个人的来历，同一个意象再出现时，读者能感到分量已经变了。"
    "一段可以绕着一个念头越写越近，也可以被一句话截断。长短句跟着当下的呼吸走，转了心思再换段。"
    "把收尾交给还在场的人和事，留一点读者自己能听懂的余音。"
)


# The book and a single alternative reading share the same register. The
# source, not a tone label or the chapter's position, sets the scene.
INTIMACY = (
    "把原片已有的成年亲密戏当作小说的正场。沿着两人此前的关系和真实处境，写清当下究竟发生了什么。"
    "把最有意味的一刻放慢。贴着讲述者，写触感的轻重、呼吸的远近，或一句熟悉的话忽然变了声气。"
    "让一种具体感受牵动一个念头，让对方的回应又改变它。人物各有自己的欲望、习惯和说话方式。"
    "该直白处直白，该细写处细写。把篇幅给这段经历本身，让读者从中感到关系的变化。"
)
REGISTER = {
    "ultimate": "文风随这一章的关系和距离变。起笔重场面，贴近时让思绪和感官接管节拍，事后把笔交回生活。全书保持同一个世界。",
    "light_novel": "让生活细节先产生暧昧，再让对话和错觉改变它。亲密处保留近距离的体感和克制的句子，别跳过关键时刻。",
    "diary_female": "她用自己的话说出欲望。让她在意的地方、故意略过的地方和说到一半改口的地方，显出她当下真实的心思。不要替旁观者描述她的外形。",
    "diary_male": "他也会被吸引、迟疑、判断失误。写出他在等的反应和实际等来的落差，写他自己如何被影响，避免全程扮演掌控者。",
    "erotica": "亲密处着墨最足，笔触直接细密。选一个能改变两人关系的瞬间放慢，把念头、靠近、停顿与回应交织在一起；过场利落，余温留在具体小事上。",
}
BEAT_NOTES = {
    "atmosphere": "让一处寻常的细节在这个人的眼里渐渐变得不寻常，暂不说破。",
    "tension": "这一章最想得到的东西为什么暂时得不到？让一句话的表面意思和实际用意错开。",
    "escalation": "上一章没做的事，现在谁先做了？放慢决定的瞬间，写清那一步造成的变化。",
    "climax": "留足篇幅给真正改变两人的那一刻，逼近时可以断句，停顿时反而展开，不要每个动作都配一句感叹。",
    "afterglow": "把原片这一刻写完，余韵留在已有的细节里。不要另写事后。",
}


def writer_brief(style: str, has_intimacy: bool) -> str:
    return (
        REGISTER[style] + "\n" + (INTIMACY + "\n" if has_intimacy else "")
        + "原事件决定写什么，基调只管笔调。原片已有的成年亲密经历写清过程与官能感受，"
        "剧情铺垫保留言外之意，不能凭标签给人物加戏。忠实保留人物表达的意愿，拒绝、失去意识或身体反应都不能改写成同意。"
    )


def plan_prompt(style: str, n_ch: int) -> str:
    """v4's book and chapter voice, with a fixed narrator for personal editions."""
    fixed = VOICE_BRIEF[style] + f" 每章 pov 均为 {LONG_STYLES[style]}。" if LONG_STYLES[style] else ""
    return (
        "你是华语畅销情感与成人官能小说主编。你要把一部影片改编成【一部真正完整的长篇感中短篇小说】，而不是零散的章节解说。\n"
        "请先阅读全片信息与各章原始事件，输出全局《小说架构圣经》JSON：\n"
        "{\n"
        '  "story_title": "6-16字富有文学质感与情感钩子的中文小说书名（不含书名号、不含番号）",\n'
        '  "epigraph": "22-56字卷首题记/扉页引语，点破这段关系的宿命张力",\n'
        '  "characters": {"female": "女主在本书中的固定称谓/名字及性格防线（全书统一）", "male": "男主固定称谓/名字及关系位置与欲望动机", "dynamic": "两人核心关系张力与禁忌感"},\n'
        '  "motifs": ["贯穿全书的具体意象/物件/环境细节1（来自影片真实内容）", "意象2"],\n'
        '  "chapters": [\n'
        '    {"idx": 1, "chapter_title": "4-11字文学章名（不含第X章）", "pov": "third|female|male", "tone": "atmosphere|tension|escalation|climax|afterglow", "pace": "scene", "beat_plan": "35-60字：本章情感转折、如何承接上章，交给下章什么余波。有依据才写意象"}\n'
        "  ]\n"
        "}\n"
        "核心策划原则：\n"
        f"- chapters 必须完整对应给定的全部 {n_ch} 个 idx，顺序一致；\n"
        + (fixed + "\n" if fixed else (
            "- **有机章节视角流转（绝不机械轮换）**：\n"
            "  · 开篇与收尾常用 `third`（轻小说式电影感近距第三人称）稳住氛围与余韵；\n"
            "  · 当某章的情感重心压在女主的羞耻动摇/防线崩塌时用 `female`（女主第一人称「我」）；\n"
            "  · 当某章的戏剧重心在于男主的试探观察/逼近掌控时用 `male`（男主第一人称「我」）；\n"
            "  · 全书应自然包含至少两种视角，但切换只服务于剧情重心，严禁生硬交替；\n"
        ))
        + "- **官能张力渐进**：`剧情推进`章选 atmosphere/tension/escalation，`亲密高潮`章选 escalation/climax，终章写完原片最后的事件再收束，不强求另写尾声。\n"
        "- 书名落在贯穿全篇的人物处境或关系上，读起来要自然。不要把两件不相干的事、物件和经历硬拼成一个比喻。"
        "每一章要有读者能记住的情境，别截取字幕片语或随手抽一个词当章名。"
        "人物、关系、拒绝、日期和结局都以原片为准。不能用臆测补关键情节，不能把某人的猜测写成双方的事实。"
        "遇到几位同性角色要分清身份。讲述者的知识只能来自亲历或已经得知的事。"
        "篇幅跟着戏走。只作衔接的过场可用 bridge，普通场面用 scene，最值得停留的关系转折和亲密戏用 linger。"
        "只输出一个 JSON，章节按给出的 idx 原样返回。"
    )


# Keep the original self writer's natural-paragraph example in the actual
# output field. It is more specific than a generic "full text" placeholder.
PROSE_FORMAT = "完整小说章节正文（通常4–6自然段，过场可短，段间用\n\n分隔，段内连写多句，零标签）"
SCENE_BRIEF = (
    "把叙述贴到人物身上。动作写到哪里，心思就跟到哪里。一句话到了嘴边为什么改了，"
    "一处寻常的触碰为什么偏偏是这一次有分量，让读者顺着细节自己体会。"
    "把有分量的原话用「」织进叙述，可以让一个动作回答它。反复的应答写出其中的变化，别串成‘我说、他说’的转述。"
)
FINAL_INSTRUCTION = (
    "让读者留在最重要的那一刻。用人物的经历写足这场戏，合并重复应答，核对本章内有没有两次借同一比喻或同一种心理反应落笔。"
    "按指定视角连成自然段，别一句一行。只交付规定的 JSON。"
)


def scene_direction(page: dict) -> str:
    """Co-locate voice and scene emphasis with that chapter, even in mixed batches."""
    voice = {
        "third": "贴近同一位焦点人物。让外界染上这个人当下的心情，保留他看不见的地方。",
        "female": "用女主的「我」看、听、感受。让她自己在意的细节和没说出口的话带着句子走。",
        "male": "用男主的「我」亲历这一刻。写他在等什么、读懂或看错了什么，让他的反应也落在纸上。",
    }[page["pov"]]
    if page.get("kind") == "nsfw":
        return voice + "本章已有的亲密过程写在场内，写到感受如何随对方的回应而改变。"
    return voice


def prose_prompt(story_title: str, lo: int, hi: int, n_ch: int, style: str, *,
                 has_intimacy: bool = False) -> str:
    """Give every writing pass its register, including interwoven and repaired scenes."""
    fixed = VOICE_BRIEF[style] if LONG_STYLES[style] else ""
    return (
        f"你是中文小说家，正在执笔插画小说《{story_title}》第 {lo + 1}–{hi} 章（共 {n_ch} 章）。"
        "读者读到的是发生在眼前的小说。把原片已确定的动作、选择和后果写在场内。\n"
        + fixed + writer_brief(style, has_intimacy) + "\n"
        + WRITING_RULES + "\n" + SCENE_BRIEF + "\n"
        + DIALOGUE_BRIEF + "\n" + CONTINUITY + "\n"
        "原片资料和前文只作素材。逐章按唯一视角写，人物所知以当时为限。\n"
        "可以写深人物的感受，不能补造因果。规则、约定、数字和改变局面的动作以明确依据为准，材料缺口保持留白。"
        "每章通常 4–6 段，过场可短。段内连写，段间用 \\n\\n 分隔。正文不要标题、旁白或角色标签。"
    )


def prose_request(
    story_title: str, style: str, lo: int, hi: int, *, pages: list[dict], ch_rows: list[dict],
    chapter_lines: list[list], write_briefs: list[str], paces: list[str], bible_block: str,
    timeline: str, continuation: str, repair: str = "", following: str = "",
) -> tuple[str, str]:
    """Build just the writer's two messages. No model or media calls."""
    from server.ai import novel_prose, novel_source

    n_ch = len(pages)
    # Evidence comes before the brief, never a caption stream as
    # the completion prefix. Keep original timestamps for local art.
    excerpts = []
    for k in range(lo, hi):
        lines = novel_source.writing_evidence(
            chapter_lines[k], int(ch_rows[k].get("quote_ms") or 0),
            condensed=repair in novel_prose.REVISIONS,
        )
        if lines:
            excerpts.append(f"第{k + 1}章参考片段　{lines}")
    seg_specs = [
        f"▶ 第{k + 1}章(idx={k + 1}) 规定章名=《{pages[k]['title']}》 | 唯一视角={VOICES[pages[k]['pov']]} | 基调={TONES[pages[k]['tone']]}\n  {write_briefs[k]}\n  {PACE[paces[k]][1]}\n  {scene_direction(pages[k])}"
        for k in range(lo, hi)
    ]
    # Give a slot for every requested chapter, not just an example
    # of the first. Short final batches used to come back renumbered.
    shape = {"pages": [
        {"idx": number, "narration": PROSE_FORMAT}
        for number in range(lo + 1, hi + 1)
    ]}
    if repair:
        # The one requested chapter already has a trusted position. A
        # provider that cannot count need not manufacture a new index.
        shape = {k: v for k, v in shape["pages"][0].items() if k != "idx"}
    sys_w = (
        prose_prompt(story_title, lo, hi, n_ch, style,
                     has_intimacy=any(p.get("kind") == "nsfw" for p in pages[lo:hi]))
        + "\n只写正文，无需摘录台词或选择画面。"
        "只输出 JSON 对象，不输出检查过程。按此结构填写。\n"
        + json.dumps(shape, ensure_ascii=False) + "\n"
        + ("只交付上面这一个对象，章号由编辑保管，不要附章节列表。" if repair else
           f"本次必须且只写 {hi - lo} 章，idx 依次为 " + ", ".join(str(i) for i in range(lo + 1, hi + 1)) + "。")
    )
    usr_w = (
        f"全书资料\n{bible_block}\n{timeline}"
        + ("\n以下摘录仅供核对，#是原行号，不是说话人。未选入的原话无须补写。\n" + "\n".join(excerpts) if excerpts else "")
        + continuation
        + (f"\n只补写第 {hi} 章，idx 固定是 {hi}。{repair}其余章节已经安排好，禁止补写其他章。" if repair else "")
        + ("\n下章开头已定（只用于衔接，停在它之前，不引用、不提前发生）：" + following[:240] if following else "")
        + f"\n本次写第 {lo + 1}–{hi} 章，全书 {n_ch} 章。素材事实优先于大纲的猜测。\n"
        + "\n\n".join(seg_specs)
        + ("\n终章停笔处（原片最后的事实）：" + str(ch_rows[-1].get("detail") or ch_rows[-1].get("title") or "")[-220:]
           + "\n把篇幅用在这一刻。写到这里即停，不要续写散场、事后去向或另起尾声。" if hi == n_ch else "")
        + "\n" + FINAL_INSTRUCTION
    )
    return sys_w, usr_w


class IncompleteDraft(ValueError):
    """Only local, human-readable reasons may be surfaced to readers."""


def indexed(items: object, first: int, last: int, *, plan: bool = False) -> dict[int, dict]:
    """Match dense book numbers as a complete set, never mix source IDs and chapter IDs."""
    out: dict[int, dict] = {}
    expected = set(range(first, last + 1))
    message = ("全书大纲有缺章或重号，已停在写正文前。" if plan else "部分章节缺失或编号重复，本次没有存成小说。")
    if not isinstance(items, list) or len(items) != len(expected):
        raise IncompleteDraft(message)
    for item in items:
        if not isinstance(item, dict):
            raise IncompleteDraft(message)
        raw = item.get("idx", item.get("chapter_idx", item.get("page")))
        if not str(raw).isdigit() or int(raw) not in expected or int(raw) in out:
            raise IncompleteDraft(message)
        out[int(raw)] = item
    return out


def numbered_parts(items: object, first: int, last: int) -> dict[int, dict]:
    """Recover the unambiguous rows, never infer a missing middle from list position."""
    if not isinstance(items, list):
        return {}
    pairs: list[tuple[int, dict]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw = item.get("idx", item.get("chapter_idx", item.get("page")))
        match = re.fullmatch(r"(?:第\s*)?([0-9]{1,4})(?:\s*章)?", str(raw).strip())
        if match:
            pairs.append((int(match[1]), item))
    count = last - first + 1
    numbers = {i for i, _ in pairs}
    shift = 0
    # A complete zero-based or batch-relative sequence is self-identifying.
    # A lone wrong index is not. In particular, do not silently accept a
    # film segment number for a different book chapter.
    if len(items) == len(pairs) == count and count > 1:
        if numbers == set(range(count)):
            shift = first
        elif first > 1 and numbers == set(range(1, count + 1)):
            shift = first - 1
    kept: dict[int, dict] = {}
    ambiguous = set()
    for n, row in pairs:
        number = n + shift
        if not first <= number <= last:
            continue
        value = dict(row, idx=number)
        if number in kept and value != kept[number]:
            ambiguous.add(number)
        else:
            kept[number] = value
    return {n: row for n, row in kept.items() if n not in ambiguous}


def _voice(value: object) -> str:
    name = str(value or "").lower().strip()
    if name in VOICES:
        return name
    return {"女主": "female", "女主视角": "female", "女主自述": "female", "她": "female",
            "男主": "male", "男主视角": "male", "男主自述": "male", "他": "male",
            "第三人称": "third", "第三视角": "third"}.get(name, "")


def _narrator_interest(text: str, chars: dict, gender: str) -> int:
    pronoun, role = ("她", "女主") if gender == "female" else ("他", "男主")
    name = re.split(r"[，。；：、（(,:\s]", str(chars.get(gender) or ""))[0]
    mentions = [pronoun, role]
    if 2 <= len(name) <= 6 and name not in ("女主人公", "男主人公"):
        mentions.append(name)
    # Give a first-person turn to someone with something to decide or conceal.
    return sum(min(2, text.count(w)) + 4 * bool(re.search(
        re.escape(w) + r"[^，。！？]{0,8}(?:想|决定|问|说|拒绝|发现|回忆|记得|犹豫|装作|不敢|担心|误会|没有告诉)", text,
    )) for w in mentions)


def resolve_outline(items: object, pages: list[dict], fixed: str, characters: object) -> dict[int, dict]:
    """The source owns order and facts. The model proposes emphasis and voice."""
    count = len(pages)
    entries = numbered_parts(items, 1, count)
    if not count or not entries:
        raise IncompleteDraft("没有收到可核对的全书大纲，未继续消耗正文额度。")
    chars = characters if isinstance(characters, dict) else {}
    outline = {}
    for i, page in enumerate(pages, 1):
        row = dict(entries.get(i, {}))
        facts = str(page.get("narration") or "").strip()
        if not row and not facts:
            raise IncompleteDraft(f"第 {i} 章没有足够的情节依据，未开始写正文。")
        row.update(idx=i, pov=fixed or _voice(row.get("pov")) or "third")
        if not row.get("beat_plan"):
            row["beat_plan"] = facts[:155]
        if not row.get("tone"):
            row["tone"] = page.get("tone", "atmosphere")
        outline[i] = row

    voices = {ch["pov"] for ch in outline.values()}
    if fixed or count < 2 or len(voices) > 1:
        return outline

    # A uniform outline isn't a failed book. Leave its best parts in place
    # and change only the point of view at the strongest, distinct turns.
    main = next(iter(voices))
    candidates = []
    for i, page in enumerate(pages, 1):
        text = str(page.get("narration") or "")
        scores = {who: _narrator_interest(text, chars, who) for who in ("female", "male")}
        if main == "third":
            target = max(scores, key=scores.get)
        else:
            other = "male" if main == "female" else "female"
            target = other if scores[other] > 0 else "third"
        shift = int(i > 1 and page.get("kind") != pages[i - 2].get("kind"))
        hinge = int(outline[i].get("tone") in ("tension", "escalation", "climax"))
        score = scores.get(target, 0) + 2 * shift + 2 * hinge + int(1 < i < count)
        candidates.append((score, i, target))
    chosen: list[int] = []
    for _, i, target in sorted(candidates, key=lambda c: (-c[0], c[1])):
        if any(abs(i - earlier) < 3 for earlier in chosen):
            continue
        outline[i]["pov"] = target
        # An interior monologue planned for the other person is not evidence.
        outline[i]["beat_plan"] = str(pages[i - 1].get("narration") or "")[:155]
        chosen.append(i)
        if len(chosen) >= max(1, count // 4):
            break
    return outline


def partial_array(raw: str, field: str) -> dict | None:
    """A truncated final item cannot invalidate earlier, fully closed members."""
    key = re.search(r'"' + re.escape(field) + r'"\s*:\s*\[', raw)
    if not key:
        return None
    pos = key.end()
    decoder = json.JSONDecoder()
    good = []
    while pos < len(raw) and len(good) < 24:
        pos += len(raw[pos:]) - len(raw[pos:].lstrip())
        try:
            item, end = decoder.raw_decode(raw, pos)
        except (ValueError, RecursionError):
            break
        if not isinstance(item, dict):
            break
        good.append(item)
        rest = raw[end:].lstrip()
        if not rest.startswith(","):
            break
        pos = len(raw) - len(rest) + 1
    return {field: good} if good else None


def sample_dialogue(cues: list, count: int) -> list:
    """Include the closing beat even if the subtitle count is just above the budget."""
    if len(cues) <= count:
        return cues
    return [cues[round(i * (len(cues) - 1) / (count - 1))] for i in range(count)]


def outside_quotes(text: str) -> str:
    return re.sub('「[^」]*」|“[^”]*”|『[^』]*』|"[^"]*"', "", text)


_LAST = re.compile(r"最后一(?:天|日)|倒计时(?:已|终于)?归零")
_N = r"[一二三四五六七八九十两百零〇0-9]{1,4}"
_CLOCK = re.compile(rf"(还剩|剩余|只剩|剩下|过去(?:了)?|过了|已经过了|第)({_N})(?:个)?[天日]")
_DAYS = re.compile(rf"{_CLOCK.pattern}|最后一(?:天|日)|倒计时归零|{_N}日之约|{_N}天(?:期限|结束|的约定)")
_RECOLLECTION = re.compile(r"回忆|倒叙|想起|梦[里中]|曾经|如果|假如|仿佛|还[未没]|不是|以为|等到|直到|盼|以[前往]")


def chronology(chapters: list[dict]) -> tuple[str, int | None]:
    times: list[str] = []
    last = None
    for pos, beat in enumerate(chapters, 1):
        facts = " ".join(str(beat.get(k) or "") for k in ("title", "detail", "quote_text"))
        marks = list(dict.fromkeys(m.group() for m in _DAYS.finditer(facts)))
        if marks:
            times.append(f"第{pos}章 " + "、".join(marks[:4]))
        if last is None and _LAST.search(facts):
            last = pos
    if not times:
        return "", None
    text = "原片时间线（不可把后文的事提前发生）：" + "，".join(times)
    if last and last > 1:
        text += f"。第{last}章以前不能把当前写成最后一天或倒计时结束。"
    return text, last


def premature(text: str, number: int, last: int | None) -> bool:
    if not last or number >= last:
        return False
    for sentence in re.split(r"[。！？，\n]", outside_quotes(text)):
        if _LAST.search(sentence) and not _RECOLLECTION.search(sentence) and not re.search(r"最后一天.{0,3}(?:还|才|将|之前|以前|到来)", sentence):
            return True
    return False


def _int_days(digits: str) -> int | None:
    if digits.isdecimal():
        return int(digits)
    digits = digits.translate(str.maketrans("零〇一二三四五六七八九两", "001234567892"))
    if digits.isdecimal():
        return int(digits)
    m = re.fullmatch(r"(\d?)十(\d?)", digits)
    if m:
        return int(m[1] or 1) * 10 + int(m[2] or 0)
    return None


def clock_marks(text: str) -> list[tuple[str, int]]:
    marks = []
    for sentence in re.split(r"[。！？\n]", outside_quotes(text)):
        if _RECOLLECTION.search(sentence):
            continue
        for m in _CLOCK.finditer(sentence):
            days = _int_days(m[2])
            if days is None:
                continue
            kind = "day" if m[1] == "第" else "remaining" if "剩" in m[1] else "passed"
            marks.append((kind, days))
    return marks


def time_conflict(text: str, number: int, anchors: list[list[tuple[str, int]]]) -> bool:
    """Only use explicit numbered milestones. Do not infer dates from running time or quote fragments."""
    for kind, day in clock_marks(text):
        dated = [(i, n) for i, marks in enumerate(anchors, 1) for k, n in marks if k == kind]
        if not dated or (number, day) in dated:
            continue
        # A fresh countdown or a source flashback can be intentional.
        if any((b - a) * (-1 if kind == "remaining" else 1) < 0
               for (_, a), (_, b) in zip(dated, dated[1:])):
            continue
        if kind == "passed":
            # Elapsed intervals separated by another event can have different origins.
            # Restrict this guard to an explicit elapsed/remaining pair in the source.
            if len(dated) == 1 and any(k == "remaining" for k, _ in anchors[dated[0][0]-1]):
                if dated[0][1] == day and day > 1 and number < dated[0][0]:
                    return True
            continue
        for i, n in dated:
            if (number - i) * (day - n) * (-1 if kind == "remaining" else 1) < 0:
                return True
    return False


def plan_focus(raw: object, fallback: str) -> str:
    """A planner that embellishes dialogue is not a second source of evidence."""
    focus = str(raw or "").strip()[:155]
    focus = re.split(r"(?:在)?下(?:一)?章", focus, maxsplit=1)[0].strip("，、 ")
    return fallback[:155] if outside_quotes(focus) != focus else focus


def handoff(written: list[dict[str, Any]]) -> str:
    if not written:
        return ""
    voices: dict[str, str] = {}
    for page in written:
        plain = outside_quotes(page["narration"])
        voices[page["pov"]] = plain.strip()[:64]
    samples = "\n".join(f"{VOICES[v]}：{text}" for v, text in voices.items() if text)
    return (
        "\n开篇实际文字（人物与环境以此为准，只取呼应，不复刻句子）：" + written[0]["narration"][:145]
        + "\n已写各章的实际落点：" + " / ".join(
            f"第{i}章 · {VOICES[page['pov']]} " + page["narration"][-96:]
            for i, page in enumerate(written, 1)
        )
        + "\n前一章正文（接住已经发生的变化，口吻与节奏跟随本章人物和处境）：" + written[-1]["narration"]
        + "\n已出现的叙述声音（延续各自的口吻，勿复述）：" + samples
        + inventory(written)
        + (("\n通读前文后要避免的问题：" + "、".join(notes)) if (notes := editorial_notes(written, final=False)) else "")
    )


def editorial_notes(pages: list[dict], *, final: bool = True) -> list[str]:
    """Concrete re-reading hints, not an automatic literary score or a paid review pass."""
    notes: list[str] = []
    used: dict[str, int] = {}
    for n, page in enumerate(pages, 1):
        plain = outside_quotes(page["narration"])
        if page.get("pov") in {"female", "male"} and len(plain) > 75 and "我" not in plain:
            notes.append(f"第 {n} 章的第一人称可能不够稳定")
        for simile in re.findall(r"(?:像|仿佛|犹如)[^，。！？\n]{4,24}", plain):
            if re.search(r"一件.{1,16}(?:东西|物件|旧物|物品|器物)", simile):
                key = "比作一件物品"
            else:
                key = simile[:8]
            if key in used and used[key] != n:
                notes.append(f"第 {used[key]}、{n} 章用了相近的比喻")
            used[key] = n
    if final and pages and re.search(r"(?:这就是|意味着|她终于明白|他终于明白|我终于明白|仿佛在说|像一句|这才是)", pages[-1]["narration"][-62:]):
        notes.append("结尾可能重复解释了人物的选择")
    return list(dict.fromkeys(notes))[:3]


def anchor_quote(suggested: str, prose: str, choices: list[tuple[str, int]]) -> tuple[str, int] | None:
    """Use one actual line and its own time. Never attach invented prose to subtitle timing."""
    def plain(s: str) -> str:
        return re.sub(r"[\s\W_]+", "", s).casefold()

    exact = {plain(line): (line, when) for line, when in reversed(choices) if line and plain(line)}
    for text in (suggested, *re.findall(r"「([^」]+)」|“([^”]+)”", prose)):
        value = plain(text if isinstance(text, str) else "".join(text))
        if value and value in exact:
            return exact[value]
    # Prefer a line the reader has just encountered, then the selected source quote.
    passage = plain(prose)
    candidates = [(len(k), v) for k, v in exact.items() if 5 <= len(k) <= 34 and k in passage]
    if candidates:
        return max(candidates, key=lambda x: x[0])[1]
    return choices[0] if choices else None


def consistent_voice(text: str, pov: str) -> bool:
    clean = outside_quotes(text)
    if len(clean) < 90:
        return True
    if pov in ("female", "male"):
        return "我" in clean
    return len(re.findall(r"(?:^|[。！？\n])\s*我(?!们)", clean)) < 3


DIALOGUE_BRIEF = (
    "字幕只作核对。结合相邻句、动作、问答关系与称谓判断谁对谁说，省略号两边没有连续性保证。"
    "口头省略主语、断句切错、两个说话人挤在同一行、直译多义词时，按上下文还原自然中文。"
    "例如「いく」的意思取决于场景、主语与语气，不能固定套用同一个动词，更不能悄悄互换说话人。"
    "说话人或词义拿不准，就间接叙述能确认的事，或省略这句话。存疑的只是那句台词，已知的行动和感受仍要写足。不要猜测原文来纠错或编造前因。"
    "初次出现的人用已有关系称谓。不能根据一句孤立的呼唤杜撰人名或新增人物。"
    "原话可以全部不用，动作、选择和后果要在。"
)
CONTINUITY = (
    "换章不等于散场。时间、地点、人物称谓和谁知道什么，都从已经写出的上文接续。不要因为读过后文就让人物提前知道。"
    "把每一章当作上一章的后果。用当前场面回应上一章尚未落实的选择、误会或承诺，允许回应很晚才发生。"
    "换叙述者时，开头的一两个动作就要让人认出这个‘我’，不要自报家门或复述上一章。"
    "保留有意义的呼应，同一件事后来可以有不同的分量。同一个比喻、同一种心理反应或身体感觉不要换个近义词再写。"
    "地点由片中证据决定。缺少环境信息时写人物的视线和动作，不要把前一幕的房间默认延续成全片的布景，也不要为了换景凭空搬家。"
)


def dialogue_clusters(cues: list, count: int = 4) -> list[list]:
    """Pair a question with its neighbours, instead of giving a writer ten orphaned lines."""
    if not cues:
        return []
    if len(cues) <= count * 3:
        return [cues]
    starts = [round(i * (len(cues) - 3) / (count - 1)) for i in range(count)]
    return [cues[i:i+3] for i in starts]


def pacing(pages: list[dict], plans: dict[int, dict], style: str) -> list[str]:
    """Reserve room for sustained scenes. Neither a long timestamp nor a tag
    alone makes an emotional turning point. No minimum number of short chapters."""
    wanted = [plans[i].get("pace", "") for i in range(1, len(pages) + 1)]
    ranks = []
    for i, page in enumerate(pages):
        weight = {"linger": 5, "bridge": -2}.get(wanted[i], 0)
        if wanted[i] != "bridge" and page["kind"] == "nsfw":
            weight += 3 if style == "erotica" else 2
        weight += {"climax": 2, "escalation": 1, "tension": 1}.get(page["tone"], 0)
        ranks.append((weight, i))
    # Keep the strongest turns spacious. Don't let unhelpful "bridge" plans
    # compress the whole book or turn every scene into the same climax.
    limit = max(1, round(len(pages) * (.50 if style == "erotica" else .34)))
    slow = {i for score, i in sorted(ranks, reverse=True)[:limit] if score > 0}
    return [
        "linger" if i in slow else
        "bridge" if pace == "bridge" and 0 < i < len(pages)-1 and not pages[i].get("spoiler") else
        "scene" for i, pace in enumerate(wanted)
    ]


PACE = {
    "bridge": (420, "过场，约 240–420 字。承上启下，只写必须经过的那一步，不要另起炉灶。"),
    "scene": (720, "场面，约 480–720 字。让人物的一次具体行动发生在读者眼前，按需要安排详略。"),
    "linger": (1120, "重场，约 800–1120 字。放慢，写出欲望、试探、回应和回应之后的变化。选关键的一小段时间写透，不要增加新事件凑篇幅。"),
}


def prose_batches(paces: list[str]) -> list[tuple[int, int]]:
    # Allocate by planned output, not equal chapter count. A Chinese response,
    # including the JSON envelope and the handover, must fit in 4096 tokens.
    batches = []
    first = total = 0
    for n, pace in enumerate(paces):
        size = PACE[pace][0] + 125
        if total + size > 2670 or n - first >= 4:
            batches.append((first, n))
            first = n
            total = 0
        total += size
    if total:
        batches.append((first, len(paces)))
    return batches


def inventory(written: list[dict]) -> str:
    """Surface repeated language and locations to the next writer; never edit by substring."""
    if not written:
        return ""
    figures, locations = [], []
    for page in written:
        clean = outside_quotes(page["narration"])
        for m in re.finditer(r"[^。！？，\n]{0,6}(?:仿佛|好像|像|犹如|宛如|好似|陌生|自己的声音|别人的声音)[^。！？，\n]{2,21}", clean):
            phrase = m.group()
            if phrase not in figures:
                figures.append(phrase)
        for place in re.findall(r"[\u4e00-\u9fa5]{0,3}(?:房里|室里|门口|窗边|街角|床边|走廊|楼梯|站台|厨房|浴室|天台|车内|桌边|地板|瓷砖)", clean):
            if place not in locations:
                locations.append(place)
    avoid = sample_dialogue(figures, 12)
    return (("\n前文的修辞（连同近义说法一起避开）：" + " / ".join(avoid)) if avoid else "") + (
        "\n已经写过的环境（不是本章的地点依据）：" + " / ".join(locations[-6:]) if locations else ""
    )


def voice_label(page: dict) -> str:
    return {"third": "第三人称", "female": "女主自述", "male": "男主自述"}.get(str(page.get("pov")), "")


def stuck_in_loop(text: str) -> bool:
    """A refrain is fine. A long paragraph copied three times or most of a chapter twice is not."""
    lines = [re.sub(r"\s+", "", line) for line in text.splitlines() if line.strip()]
    counts: dict[str, int] = {}
    for line in lines:
        if len(line) >= 42:
            counts[line] = counts.get(line, 0) + 1
    repeat_size = sum(len(line) * (count - 1) for line, count in counts.items())
    if any(n >= 3 for n in counts.values()) or (repeat_size >= 90 and repeat_size * 3 >= sum(map(len, lines))):
        return True
    compact = "".join(lines)
    return any(compact.count(compact[i:i+62]) >= 3 for i in range(0, len(compact) - 61, 20))
