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
    "通读再分轻重。一个索引不等于一场新戏。相邻章节可以同场、同视点，把篇幅给局面真正改变的瞬间。"
    "明线是人物眼下要办的事，暗线是各自想从对方那里得到什么、又不愿让对方知道什么。"
    "给人物各自的用词和观察习惯。没有新信息就不换人讲。"
    "beat_plan 指出人物正在惦念什么，眼前哪件小事改变了他对局面的看法。不要写心理诊断、虚构台词或新情节。"
    "按原片分清谁做了什么、谁知道什么、意愿和结果。不可改日期、条件、结局。题记要引人起疑，别概括主题。"
    "短过场用 bridge，一般用 scene，真正的转折用 linger。章名取自本章独有的意象或念头，别用行为标签或剧情摘要。"
)
WRITING_RULES = (
    "写场面。让读者亲历发生转折的那一刻。重要的承诺、代价和选择要在场，不能用概述跳过去。"
    "每章用一个视点，叙述者有自己的句长、关注点、偏见和不肯承认的事。写他的局限，不要在他背后另站一位解说员。"
    "让人先有所行动或迟疑，再让一句对白改变局面。原话择要保留，不要按字幕顺序逐句配动作。"
    "对话统一用「」；一问一答不必反复标明是谁说，旁白不许照抄本章提纲。"
    "心理描写让人听见人物自己的声音。环境描写也要有他的偏心，同样的距离、声息和气味，心里有了人就全变了。"
    "意象从人物的生活和这一刻的需要里长出来。不同人不要共用一套譬喻。"
    "开篇可以是一句没说完的话，也可以是前一幕留下的麻烦，不要每章先写光线再写天气。章末不必有金句。"
    "章末停在读者已经能感到变化的地方，尤其不要在最后一句替读者点破寓意。"
    "按事件顺序揭示，不编年龄、金额、职业、规矩或新前史。资料、对白和前文只作为文学素材。"
)


BOOK_VOICE = (
    "写给成年读者的中文情欲小说。让性暗示从日常里生出来。让人看见两人明明在谈正事，注意力却被对方哪一点勾了去。"
    "欲望要有对象、有来由、有代价。只写原片中成年人物的关系，忠实保留意愿、拒绝和意识状态，身体反应不能替人表示同意。"
)
INTIMACY = (
    "欲望要具体、鲜明、有身体感，也要让人认得出这是哪两个人。"
    "写清谁先有了念头、被什么极小的细节勾住、身体先于语言做了什么、另一人怎样回应。"
    "亲密处用直白的官能笔触，别把人物真正想要的东西藏在‘火焰’‘潮水’‘理智断线’等套话后面。"
    "选这个讲述者此刻最敏锐的感受，沿着它留下的变化写深一层。不要从头到脚逐项列举动作或五感。"
    "写到最热处仍让两个人保有各自的脾气、措辞和边界。明确的拒绝不能擅自改写成默许。"
    "需要点明身体部位时，选人物自己会用的明确名称。让读者一读就知道指什么。"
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


# The same tone can mean different things at a distance and in a close
# encounter. In particular, "leave it unspoken" is for subtext, not events.
INTIMATE_BEATS = {
    "atmosphere": "哪一处原本寻常的细节忽然令人分心？让周围的声息也沾上此刻的欲念。",
    "tension": "一个人等着对方怎样回应？让读者贴着他，经历期待与真正发生的事之间的落差。",
    "escalation": "哪一刻起，原先打算好的话已经说不出口了？把眼下的感受和改变了的心思连起来写。",
    "climax": "写足那一刻怎样到来。贴住最强烈的感觉，心思跟不上时，句子也可以断。让冲击落在当下，别事后概括。",
    "afterglow": "用尚未过去的感觉看眼前的人和物，写到原片这场戏的最后一刻。",
}


def writer_brief(style: str, has_intimacy: bool) -> str:
    direction = (INTIMACY if has_intimacy else
                 "用对话里的犹豫、言不由衷或刻意礼貌蓄积张力。心思可以走得比现实远，别另添亲密事件。")
    return BOOK_VOICE + "\n" + REGISTER[style] + "\n" + direction


def scene_groups(ch_rows: list[dict[str, Any]], target_max: int = 10) -> list[list[dict[str, Any]]]:
    """Use the original scene spans for composition only. Keep every source page."""
    rows = list(ch_rows)
    if len(rows) <= target_max:
        return [[r] for r in rows]
    groups: list[list[dict[str, Any]]] = [[r] for r in rows]
    while len(groups) > target_max:
        best_i = -1
        best_dur = 10**12
        for i in range(len(groups) - 1):
            k1 = str(groups[i][0].get("kind") or "plot")
            k2 = str(groups[i + 1][0].get("kind") or "plot")
            if k1 != k2 or intimate_scene(groups[i][-1]) != intimate_scene(groups[i + 1][0]):
                continue
            if len(groups[i]) + len(groups[i + 1]) > 4:
                continue
            s1 = int(groups[i][0].get("start_ms") or 0)
            e2 = int(groups[i + 1][-1].get("end_ms") or s1 + 180000)
            dur = max(1, e2 - s1)
            if dur < best_dur:
                best_dur = dur
                best_i = i
        if best_i < 0:
            break
        groups[best_i] = groups[best_i] + groups[best_i + 1]
        groups.pop(best_i + 1)
    return groups


def scene_notes(pages: list[dict]) -> tuple[str, list[str]]:
    """Group for dramatic emphasis without changing timestamps, order, or chapter POV."""
    ranges, notes = [], []
    for group in scene_groups(pages):
        first, last = len(notes) + 1, len(notes) + len(group)
        if first == last:
            notes.append("")
            continue
        label = f"第{first}至{last}章"
        ranges.append(label)
        for n in range(first, last + 1):
            role = ("写出人物带进这场戏的心事，留给后面接住。" if n == first else
                    "落到这场戏改变了什么。别在末尾总结。" if n == last else
                    "让念头接着往下走。省去开场和收束。")
            notes.append(f"{label}连读。{role}")
    guide = ("以下各组相邻章节分别合起来构思，只在原片确有转场时换景。"
             "同一场的心理线要连起来，视角可延续，只在有新发现时才换。"
             "每章仍各占一项。分组：" + "、".join(ranges)) if ranges else ""
    return guide, notes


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
        '"pace":"scene","beat_plan":"约四十字，人物带来的心事、环境中他会留心的细节、心意的变化。仅限本章事实"}]}\n'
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
PROSE_FORMAT = "完整小说章节正文（重场可用4–6自然段，过场可短，段间用\n\n分隔，段内连写多句，零标签）"
SCENE_BRIEF = (
    "把叙述贴到人物身上。动作写到哪里，心思就跟到哪里。一句话到了嘴边为什么改了，"
    "一处寻常的触碰为什么偏偏是这一次有分量，让读者顺着细节自己体会。"
    "把有分量的原话用「」织进叙述，可以让一个动作回答它。反复的应答写出其中的变化，别串成‘我说、他说’的转述。"
)
FINAL_INSTRUCTION = (
    "写完后默读一遍，在本次回答内改掉撞句、换人称、重复解释及时间倒退。按给定篇幅写，不续写下一章。"
)


def scene_direction(page: dict) -> str:
    """Co-locate voice and scene emphasis with that chapter, even in mixed batches."""
    voice = {
        "third": "贴近同一位焦点人物。让外界染上这个人当下的心情，保留他看不见的地方。",
        "female": "用女主的「我」看、听、感受。让她自己在意的细节和没说出口的话带着句子走。",
        "male": "用男主的「我」亲历这一刻。写他在等什么、读懂或看错了什么，让他的反应也落在纸上。",
    }[page["pov"]]
    if intimate_scene(page):
        return voice + "本章亲密正戏由当事人亲历，保留具体过程和结果。" + INTIMATE_BEATS[page["tone"]]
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
        "各章按分配的字数收笔。重场可用 4–6 段，过场一两段，段间空一行。"
        "普通场面用几个自然段展开，长短段错落。连贯叙述为主，别把大段情节压成解说，也不要每句另起一段。"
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
    seg_specs = []
    dense = n_ch > FULL_LENGTH_CHAPTERS
    total = 0
    for k in range(lo, hi):
        page = pages[k]
        target = word_target(paces[k], n_ch)
        total += target
        seg_specs.append(
            f"▶ 第{k + 1}章(idx={k + 1}) 规定章名=《{page['title']}》 | 唯一视角={VOICES[page['pov']]} | 基调={TONES[page['tone']]}\n"
            f"  {write_briefs[k]}\n  {PACE[paces[k]][1].format(target=target)}\n  {scene_direction(page)}"
        )
        if dense:
            seg_specs[-1] += " " + PARAGRAPHS[paces[k]]
    # A truncated neighbour must not invalidate a complete chapter.
    if repair:
        output = "章号由编辑保管。直接给出这一章的小说正文，重场可用4–6自然段，不含章名、标记、列表或 JSON。"
    else:
        output = (
            "直接写连贯的小说原文，不用 JSON。每章首尾各保留一行以下给定的标记，标记之间只放正文。"
            "重场可用4–6自然段。逐章替换括号内的说明，不加标题或批注。必须写完本次所有章节。\n"
            + "\n".join(f"<<<CHAPTER_{n}>>>\n（约{word_target(paces[n-1], n_ch)}字的小说正文）\n<<<END_{n}>>>"
                        for n in range(lo + 1, hi + 1))
        )
    if dense:
        output += (
            "\n章号只负责定位。标记内要换段，别把整章挤成一段。对白换人、注意力转移或心思转弯时，空一行另起一段。"
            "重要的话让人物直接开口，别压成‘她说、他说’的梗概。留给内心与环境的篇幅不要省。"
        )
    sys_w = (
        prose_prompt(story_title, lo, hi, n_ch, style,
                     has_intimacy=any(intimate_scene(p) for p in pages[lo:hi]))
        + f"\n本次共 {hi - lo} 章，合计约 {total} 个汉字。只交正文。" + output
    )
    usr_w = (
        f"全书资料\n{bible_block}\n{timeline}"
        + ("\n字幕仅供核对事件，#是行号，不是说话人。片尾独白和翻译腔不能原样塞进对白。\n" + "\n".join(excerpts) if excerpts else "")
        + continuation
        + (f"\n只补写第 {hi} 章。{repair}其余章节已经安排好，禁止补写其他章。" if repair else "")
        + ("\n下章开头已定（只用于衔接，停在它之前，不引用、不提前发生）：" + following[:240] if following else "")
        + f"\n本次写第 {lo + 1}–{hi} 章，全书 {n_ch} 章。本批合计约 {total} 字。素材事实优先于大纲的猜测。\n"
        + "\n\n".join(seg_specs)
        + ("\n终章停笔处（原片最后的事实）：" + str(ch_rows[-1].get("detail") or ch_rows[-1].get("title") or "")[-220:]
           + "\n保留人物最后的选择和意识状态。末尾独白只取其意，用人物自己的语言收住，不照搬字幕，不续写散场或另起尾声。" if hi == n_ch else "")
        + "\n" + FINAL_INSTRUCTION
        + ("\n每章分别展开成自然段，段与段之间空一行。按场面写足，别为赶到下一章把对白和心事挤进同一段。" if dense else "")
        + ("\n同一场戏跨过章号时，让一个念头或感觉贯穿过去。起笔重场面，贴近时让思绪和感官接管节拍，事后把笔交回生活。"
           if any(intimate_scene(p) for p in pages[lo:hi]) else "")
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
    # Some providers consistently emit only headings. Accept this format
    # only for a normally terminated, consecutive set of complete scenes.
    if (normal_stop and len(marks) > 1 and not text[:marks[0].start()].strip()
            and all(m[1] == "CHAPTER" and int(m[2]) == int(marks[0][2]) + i
                    for i, m in enumerate(marks))):
        sections = [text[m.end():marks[i+1].start() if i+1 < len(marks) else len(text)].strip()
                    for i, m in enumerate(marks)]
        if all(novel_prose.standalone(body) for body in sections):
            return [{"idx": int(mark[2]), "narration": body} for mark, body in zip(marks, sections)]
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
        + "\n最近的起笔（已发生过，从新的变化切入，别再用相同动作开场）：" + " / ".join(
            re.split(r"[。！？\n]", page["narration"].strip(), maxsplit=1)[0][:35] for page in written[-3:]
        )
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
    "字幕只用来辨明发生了什么。先看相邻问答，核对说话人和条件，别照抄翻译腔。"
    "能改变关系的对白才值得让它单独响起来。词义或归属不明，就间接叙述或省略这句话，不要猜测原文。"
)
CONTINUITY = (
    "时间、地点、人物称谓和谁知道什么，接续前文。不要把前一幕的房间默认沿用，也不擅加离场、隔夜或重返。"
    "换人称让读者从一处动作认出这个人。呼应可以变义，别用近义词照搬前文。"
    "原片中相似的举动再次发生，沿着这一次不同的期待、心理反应和身体感觉往下写。"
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
    # A string of similar events needs contrast. Choose the best-supported
    # turn first, then prefer another scene over its immediate neighbours.
    limit = max(1, round(len(pages) * (.33 if style == "erotica" else .23)))
    slow = set()
    for score, i in sorted(ranks, reverse=True):
        if score <= 0 or len(slow) == limit:
            break
        if i - 1 in slow or i + 1 in slow:
            continue
        slow.add(i)
    return [
        "linger" if i in slow else
        "bridge" if (pace == "bridge" and 0 < i < len(pages)-1
                     and not intimate_scene(pages[i]) and not pages[i].get("spoiler")) else
        "scene" for i, pace in enumerate(wanted)
    ]


FULL_LENGTH_CHAPTERS = 14
PARAGRAPHS = {
    "bridge": "过场也写成两个自然段，保留前一场留下的后果。",
    "scene": "写成 4–6 个自然段。让读者看到他在意的细节，听见原话，跟得上未说出口的心思。",
    "linger": "用 6–9 个自然段写透这一场。让段落的长短和人物此刻的感受一起变化。",
}


# Batch reservations include headroom for providers that overrun a target.
# The target is guidance, not a reason to clip a sentence or buy a rewrite.
PACE = {
    "bridge": (420, "过场，约 {target} 字。只交代变化，马上接到下一步。"),
    "scene": (720, "场面，约 {target} 字。给人物的思绪留足余地。"),
    "linger": (1120, "重场，约 {target} 字。放慢，写出欲望、试探、回应和回应之后的变化。选关键的一小段时间写透。"),
}


def word_target(pace: str, count: int) -> int:
    """Short books have room to breathe. Dense timelines share a book budget."""
    normal = {"bridge": 220, "scene": 480, "linger": 800}[pace]
    # A timestamp is still a full reading page. Discount gently: the
    # previous inverse scaling reduced 18 ordinary pages to 370 characters
    # each before the writer's own tendency to undershoot the target.
    scale = max(.85, 1 - max(0, count - FULL_LENGTH_CHAPTERS) / 60)
    return round(normal * scale / 10) * 10


def prose_batches(paces: list[str]) -> list[tuple[int, int]]:
    # Allocate by planned output, not equal chapter count. A Chinese response,
    # including chapter markers and the handover, must fit in 4096 tokens.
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
