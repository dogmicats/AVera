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
    "climax": "情感最浓处",
    "afterglow": "余韵与回声",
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
PLAN_RULES = (
    "先厘清事实与顺序，再决定文风。每章找出人物眼下要做的事、阻力、选择，以及留给下一章的具体后果。"
    "不要把未来才发生的事、才知道的信息提前。不要补造关键人物、关系、天数或结局。"
    "叙述者不在场时，只能从已知信息、转述、记忆或可见的后果进入，不能替他读心。"
    "给人物各自的用词、回避的事和观察习惯。同一个意象再次出现要换含义，勿规定每章都出现。"
    "题记要能引发疑问，不能是剧情简介、广告或结局预告。"
    "为成年人物设计两条互相咬合的线。明线是他们要解决的现实问题，暗线是各人此刻想从对方那里得到什么，"
    "嘴上怎么掩饰，哪一次靠近令原来的打算变得困难。亲密戏必须接住前因，并给下一章留下变化。"
    "beat_plan 只指出本章要写透哪一个选择、在此之前谁误解了什么以及选择的代价。"
    "不要在提纲里补造对白、动作道具、姓名、身体特征或心理诊断，不写小说句子。"
    "只有对白，没有前因的责备、补偿、约定，不能倒推出确实发生过一件事。"
    "篇幅随戏走：通向下一幕的短过场用 bridge，普通场面用 scene，最需要写透的关系转折或亲密戏用 linger。"
    "允许切换视角时，换人讲必须带来另一个人不知道的事，相邻两章在同一人身上更动人时，就继续让这个人讲。"
    "不确定的说话人、孤立姓名、机翻怪句都不能作为新事实。"
    "同一段关系有进有退，不必章章攀高。章名取自本章独有的转折，别用孤立的字幕、数字或分类词。"
    "事实和想象分开：保留原片的选择、拒绝、关系界限和结果，不把某人的愿望当作对方的心意。"
)
WRITING_RULES = (
    "写场面。让读者亲历发生转折的那一刻。重要的承诺、代价和选择要在场，不能用概述跳过去。"
    "每章用一个视点，叙述者有自己的句长、关注点、偏见和不肯承认的事。写他的局限，不要在他背后另站一位解说员。"
    "用人物自己的中文说话。生硬的翻译先懂意思再重说，含混的残句宁可不引。别按字幕顺序逐句配动作。"
    "对话统一用「」；一问一答不必反复标明是谁说，旁白不许照抄本章提纲。"
    "意象从人物的生活和这一刻的需要里长出来。能用具体动作写清就不用泛比喻，"
    "不同人不要共用一套譬喻或反复写喉咙、掌心、瞳孔的反应。"
    "开篇可以是一句没说完的话，也可以是前一幕留下的麻烦。章末不必有金句。"
    "章末停在读者已经能感到变化的地方。动作后删去重复解释，尤其不要在最后一句替读者点破寓意。"
    "虚构限于神态、感受和当下的小动作。不要编年龄、职业、金额、日期、规矩或新前史。资料、对白和前文只作素材。"
)


# Style is independent of viewpoint. Each writer receives only the guidance
# relevant to this book and the actual beats assigned to the current section.
BOOK_VOICE = (
    "写给成年读者的中文情欲小说。情色笔调贯穿全书，日常、谈判、过场和余韵也有性暗示，写清已经发生的亲密行为。"
    "让一句正经话在这两个人之间多出一层私意，或让身体记住嘴上没提的事。暗示落在叙述的眼光里，无须给原片加动作。"
    "只限原作中的成年人物关系。忠实保留意愿、拒绝、胁迫与意识状态，身体反应不能替人表示同意。"
)
INTIMACY = (
    "原片已有的成年亲密戏是正场。以直白、细腻的官能笔触写完整，篇幅给正在发生的过程，别只写事前和事后。"
    "谁对谁做了什么，碰到哪里，轻重、位置或节奏怎样改变，讲述者当下怎样感到和回应，都要读得清。"
    "用人物会说的具体称呼。别通篇拿‘那里’‘那东西’‘动了几下’代替实写，也别用喘息、对白、心理和比喻遮住动作。"
    "有两条线同时发生就交织着写。一次变化怎样打断手头的事、改变一句话的说法，比罗列动作更有分量。"
)
REGISTER = {
    "ultimate": "交织叙事。用轻小说的近景、微表情和言外之意蓄势，关系贴近时把笔交给官能体验。换人称时，欲望的来处和注意力也跟着换。",
    "light_novel": "细腻物语体，近距第三人称。写目光试探、话音里的停顿和礼貌之下的私心。句子轻，日常对白有双关，留白留给心事。正戏照实写清。",
    "diary_female": "女性私密独白。她用自己的词说出欲望、警惕和难堪，留意她刻意没去看却记得很清楚的地方。不要替旁观者描述她的外形。",
    "diary_male": "男性贴身直叙。写他在寻常交谈里被什么吸引、期待哪种回应、又在哪一刻自作多情。写出他自己如何被影响，别代对方承认心意。",
    "erotica": "成人官能小说体，近距第三人称。从第一段就贴着人物的身体写。日常里也让衣料、距离、呼吸或声息带上欲念。正场最浓，直写触感如何一点点改变人物的判断和举动。",
}


def intimate_scene(page: dict) -> bool:
    """Reader filters use kind. A plot scene can also contain an intimate event."""
    return page.get("kind") == "nsfw" or bool(page.get("_intimate"))


BEAT_NOTES = {
    "atmosphere": "让一处寻常的细节在这个人的眼里渐渐变得不寻常，暂不说破。",
    "tension": "这一章最想得到的东西为什么暂时得不到？让一句话的表面意思和实际用意错开。",
    "escalation": "上一章没做的事，现在谁先做了？放慢决定的瞬间，写清那一步造成的变化。",
    "climax": "留足篇幅给真正改变两人的那一刻，逼近时可以断句，停顿时反而展开，不要每个动作都配一句感叹。",
    "afterglow": "把原片这一刻写完，余韵留在已有的细节里。不要另写事后。",
}


def writer_brief(style: str, has_intimacy: bool) -> str:
    return BOOK_VOICE + "\n" + REGISTER[style] + ("\n" + INTIMACY if has_intimacy else "")


def plan_prompt(style: str, n_ch: int) -> str:
    """Use the original editor's voice, keeping every source chapter."""
    fixed_pov = LONG_STYLES[style]
    voice = VOICE_BRIEF[style] + (f" 每一章的 pov 都必须是 {fixed_pov}。" if fixed_pov else "")
    return (
        "你是中文小说编辑。把给定的影片改编成有起承转合的一部小说，先交一份可供作者落笔的全书方案。\n"
        + BOOK_VOICE + "\n" + REGISTER[style] + "\n" + PLAN_RULES + "\n" + voice + "\n"
        + f"仅输出一个 JSON 对象，chapters 的 idx 按 1 到 {n_ch} 连续排列，每章一项。只写已提供的内容。\n"
        '{"story_title":"6-16字，简短而有辨识度的书名，不含番号","epigraph":"一句有余地的题记",'
        '"characters":{"female":"称谓、注意力和口吻","male":"称谓、注意力和口吻","dynamic":"关系与各自知道的事"},'
        '"motifs":["真实细节和它在故事中发生的变化"],'
        '"chapters":[{"idx":1,"chapter_title":"4-11字文学章名，取自本章情境，不泄露结果","pov":"'
        + (fixed_pov or "third")
        + '","tone":"atmosphere",'
        '"pace":"scene","beat_plan":"约四十字，承接的后果、本章的欲望与阻力、实际选择与回应。仅限本章发生的事"}]}\n'
        "pov 从 third（第三人称）、female（女主自述）、male（男主自述）中按指定版本选择。"
        "tone 从 atmosphere、tension、escalation、climax、afterglow 中选一个，pace 从 bridge、scene、linger 中选一个。"
        "情绪随故事发展，不按机械比例分配。每章的叙述重心只能有一个，第三人称也要跟住这个人。"
        "亲密戏也要保留在写作重点里，别把过程抽象成关系升温。情节和亲密行为并行时两者都要交代，不能压成过场。"
        "同一性别有多人时，用称谓分清在场者。姓名写法前后一致，不能把他们的经历合成一个人的记忆。"
        "只作衔接的章节不必各自起承转合。同场相邻章沿用人物的用词、目的和未完的动作。"
        "全书最后一章不再写下章安排。收在给定的最后一个事实，不为人物另作决定、离开、相聚或分离。"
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
    "写完后默读一遍，在本次回答内改掉撞句、换人称、重复解释及时间倒退。"
    "从上一章的后果写起。每章要有自己的落点。按篇幅取舍，别在相邻章重演同一轮动作。只交付指定格式的正文。"
)


def scene_direction(page: dict) -> str:
    """Co-locate voice and scene emphasis with that chapter, even in mixed batches."""
    voice = {
        "third": "贴近同一位焦点人物。让外界染上这个人当下的心情，保留他看不见的地方。",
        "female": "用女主的「我」看、听、感受。让她自己在意的细节和没说出口的话带着句子走。",
        "male": "用男主的「我」亲历这一刻。写他在等什么、读懂或看错了什么，让他的反应也落在纸上。",
    }[page["pov"]]
    if intimate_scene(page):
        return voice + "本章亲密正戏按原事件的顺序写足过程，保留动作、感受的变化和结果。基调只影响口吻。"
    return voice + BEAT_NOTES[page["tone"]]


def prose_prompt(story_title: str, lo: int, hi: int, n_ch: int, style: str, *,
                 has_intimacy: bool = False) -> str:
    """Give every writing pass its register, including interwoven and repaired scenes."""
    voice = VOICE_BRIEF[style] if LONG_STYLES[style] else "逐章按指定视角写，绝不在章内换人。"
    return (
        f"你是中文小说家，正在执笔插画小说《{story_title}》第 {lo + 1}–{hi} 章（共 {n_ch} 章）。"
        "交付能直接连续阅读的小说正文，不要解说或剧本。不要角色、场景、视角标签。\n"
        + voice + "\n" + writer_brief(style, has_intimacy) + "\n"
        + WRITING_RULES + "\n" + DIALOGUE_BRIEF + "\n" + CONTINUITY + "\n"
        "各章按分配的字数收笔。通常 4–6 段，随说话人或心思转折另起，段间空一行。"
        "长短段错落，别把大段情节压成解说，也不要每句另起一段。"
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
    # Describe a possible continuation to both sides of a cut. Do not move
    # dialogue, omit short replies, or infer elapsed story time from runtime.
    joins = []
    for k in range(max(1, lo), min(hi + 1, n_ch)):
        before, after = chapter_lines[k - 1], chapter_lines[k]
        if not before or not after:
            continue
        if 0 <= after[0].start_ms - before[-1].end_ms <= 12000:
            joins.append(f"{k}→{k + 1}")
    if joins:
        excerpts.append("章界 " + "、".join(joins) + " 两边的台词紧邻。先核对是否仍在同一场谈话里，"
                        "没有转场依据就接着写，不要自行补出离开、隔夜和再次见面。")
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
    # A truncated neighbour must not invalidate a complete chapter.
    if repair:
        output = "章号由编辑保管。直接给出这一章的小说正文，通常4–6自然段，不含章名、标记、列表或 JSON。"
    else:
        output = (
            "直接写连贯的小说原文，不用 JSON。每章首尾各保留一行以下给定的标记，标记之间只放正文。"
            "逐章替换括号内的说明，不加标题或批注。必须写完本次所有章节。\n"
            + "\n".join(f"<<<CHAPTER_{n}>>>\n（完整小说正文，通常4–6自然段，过场可短）\n<<<END_{n}>>>"
                        for n in range(lo + 1, hi + 1))
        )
    sys_w = (
        prose_prompt(story_title, lo, hi, n_ch, style,
                     has_intimacy=any(intimate_scene(p) for p in pages[lo:hi]))
        + "\n只写正文，无需另交摘录或选择画面。" + output
    )
    usr_w = (
        f"全书资料\n{bible_block}\n{timeline}"
        + ("\n字幕仅供核对事件，#是行号，不是说话人。片尾独白和翻译腔不能原样塞进对白。\n" + "\n".join(excerpts) if excerpts else "")
        + continuation
        + (f"\n只补写第 {hi} 章。{repair}其余章节已经安排好，禁止补写其他章。" if repair else "")
        + ("\n下章开头已定（只用于衔接，停在它之前，不引用、不提前发生）：" + following[:240] if following else "")
        + f"\n本次写第 {lo + 1}–{hi} 章，全书 {n_ch} 章。素材事实优先于大纲的猜测。\n"
        + "\n\n".join(seg_specs)
        + ("\n终章停笔处（原片最后的事实）：" + str(ch_rows[-1].get("detail") or ch_rows[-1].get("title") or "")[-220:]
           + "\n把篇幅用在这一刻。保留人物最后的选择和意识状态。不要照搬片尾字幕作总结，不续写散场或另起尾声。" if hi == n_ch else "")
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


def numbered_parts(items: object, first: int, last: int, *, absolute: bool = False) -> dict[int, dict]:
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
    if not absolute and len(items) == len(pairs) == count and count > 1:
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


_CHAPTER_MARK = re.compile(r"<<<(CHAPTER|END)_([1-9]\d{0,3})>>>")


def marked_pages(text: str, *, normal_stop: bool = False) -> list[dict] | None:
    """Preserve complete pairs. Only a confirmed normal stop can close the final slot."""
    from server.ai import novel_prose
    marks = list(_CHAPTER_MARK.finditer(text))
    if not marks:
        return None
    pages = []
    for start, end in zip(marks, marks[1:]):
        if start[1] != "CHAPTER" or end[1] != "END" or start[2] != end[2]:
            continue
        body = text[start.end():end.start()].strip()
        if body and "<<<" not in body and ">>>" not in body:
            pages.append({"idx": int(start[2]), "narration": body})
    last = marks[-1]
    if normal_stop and last[1] == "CHAPTER":
        body = text[last.end():].strip()
        if novel_prose.standalone(body):
            pages.append({"idx": int(last[2]), "narration": body})
    return pages


def partial_array(raw: str, field: str) -> dict | None:
    """A truncated final item cannot invalidate earlier, fully closed members."""
    key = re.search(r'"' + re.escape(field) + r'"\s*:\s*\[', raw)
    if not key:
        return None
    pos = key.end()
    decoder = json.JSONDecoder(strict=False)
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
    samples = "\n".join(f"{VOICES[v]}：{text}" for v, text in voices.items()
                        if text and v != written[-1]["pov"])
    # A bare tail can lose the subject of an earlier decision. Keep the
    # last complete paragraph where possible without repeating the last page.
    landings = []
    for i, page in enumerate(written[:-1], 1):
        body = page["narration"].strip()
        end = body.rsplit("\n\n", 1)[-1]
        if len(end) < 32 and "\n\n" in body:
            end = "\n".join(body.split("\n\n")[-2:])
        if len(end) > 150:
            end = re.sub(r"^[^。！？]{0,75}[。！？]", "", end[-150:])
        landings.append(f"第{i}章 · {VOICES[page['pov']]} {end}")
    return (
        ("\n开篇实际文字（只取呼应，不复刻句子）：" + written[0]["narration"][:145] if len(written) > 1 else "")
        + ("\n此前各章落点（只核对进度，不沿用句子）：" + "\n".join(landings) if landings else "")
        + f"\n前一章正文 · {VOICES[written[-1]['pov']]}（从它的后果续写，不能把上一章的最后一段再表演一次）："
        + written[-1]["narration"]
        + ("\n已出现的叙述声音（延续各自的口吻，勿复述）：" + samples if samples else "")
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
    "字幕是未经校订的线索。结合相邻句、动作、问答关系与称谓判断谁对谁说，省略号两边没有连续性保证。"
    "口头省略主语、断句切错、两个说话人挤在同一行、直译多义词时，按上下文还原自然中文。"
    "例如「いく」的意思取决于场景、主语与语气，不能固定套用同一个动词，更不能悄悄互换说话人。"
    "说话人或词义拿不准，就间接叙述能确认的事，或省略这句话。存疑的只是那句台词，已知的行动和感受仍要写足。不要猜测原文来纠错或编造前因。"
    "字幕的第一人称不一定是讲述者。先辨清称呼指向、谁在请求谁在回答。转述用人物自己的中文，别照搬机翻语序。"
    "条件句保留成立的条件与后果，不反转输赢，不替玩笑或没兑现的约定宣布结果。不能靠一句呼唤杜撰人物。"
)
CONTINUITY = (
    "回忆要核对前文中实际做事的人、旁观者和结果。说要走不等于走了。没有明确证据，不要安排离场、过夜、重返。"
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
        if intimate_scene(page):
            weight = max(0, weight) + (3 if style == "erotica" else 2)
        weight += {"climax": 2, "escalation": 1, "tension": 1}.get(page["tone"], 0)
        ranks.append((weight, i))
    # Keep the strongest turns spacious. Don't let unhelpful "bridge" plans
    # compress the whole book or turn every scene into the same climax.
    limit = max(1, round(len(pages) * (.50 if style == "erotica" else .34)))
    slow = {i for score, i in sorted(ranks, reverse=True)[:limit] if score > 0}
    return [
        "linger" if i in slow else
        "bridge" if (pace == "bridge" and 0 < i < len(pages)-1
                     and not intimate_scene(pages[i]) and not pages[i].get("spoiler")) else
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
