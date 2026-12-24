"""Editorial constraints for illustrated stories. Never call a model from a reader."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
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
        "交织叙事。一章只选一个讲述者：第三人称以轻小说电影感近距贴住一人，女主或男主自述时用第一人称「我」。"
        "换章才可换人，每次切换都要带来上一人看不见的私心、羞耻、掌控欲，或推翻一次误读；没有新信息就不换人讲，不要按固定次序机械轮换。"
        "两章以上全书至少两种视角。"
    ),
    "diary_female": (
        "全书由女主用「我」私密自述。细腻写出她的警惕、羞耻拉扯、呼吸失序、感官颤栗与心理动摇，"
        "让她刻意回避却记住的身体细节和改口的话泄露心事；不能偷读旁人的内心。"
    ),
    "diary_male": (
        "全书由男主用「我」贴身直叙。写出他的侵略目光、步步试探、掌控欲与呼吸压迫，"
        "捕捉表面礼貌克制下气息、指尖与目光的细微破绽；他对别人的猜想不能写成事实。"
    ),
    "light_novel": (
        "全书近距第三人称，固定同一位焦点人物。以轻小说电影感散文写光影、微表情、言外之意与克制留白，"
        "关系贴近后顺着积蓄的张力自然转入正面感官体验。"
    ),
    "erotica": (
        "全书近距第三人称，固定同一位焦点人物。高浓度成人官能笔触，从开篇就贴紧体温、呼吸、衣料与肌肤触感写关系变化；"
        "每一次触碰为什么这一次不同、如何一层层击穿理智，直接写透，不用空洞套话敷衍。"
    ),
}
PLAN_RULES = (
    "通读全片再分轻重，把这部影片策划成起承转合完整、张力层层递进的中短篇小说。相邻章节可以同场、同视点，把篇幅给局面真正改变与情欲爆发的瞬间。"
    "明线是人物眼下要办的事，暗线是两人的性格防线、欲望动机、禁忌张力与各自不肯明说的私心。"
    "给人物各自的用词和观察习惯，并固定全书唯一的人物/组织称谓：原片或字幕中对组织、代号、外来专名或非人/异化种族已出现外文原词或正式专名的，优先保留原词，不用生硬音译替代。没有新信息就不换人讲。"
    "多视角模式（ultimate）下，若男主或对手方有独立行动与博弈，应安排其视角，避免只在女主与第三人称间单调反复。"
    "beat_plan 写出本章的欲念钩子或情感转折、环境中撬动情绪的细节与局面变化；不写心理诊断、虚构台词或新情节。"
    "按原片分清谁做了什么、谁知道什么、意愿与结局，不可改日期、条件和走向。"
    "题记须取自本作独有的具体器物、光影、环境氛围或一声克制的潜台词（10–30字），写法随题材变换（可用短诗句、静物白描、对白碎片或人物私念），严禁使用「她以为……直到/却不知……才发现……」「当……才明白……」这类预告片反转套话。"
    "短过场用 bridge，一般用 scene，真正的高潮与转折用 linger。章名取自本章独有的意象、器物、光影或情绪瞬间。"
    "全书含「的」字的章名至多 1 个，尽量一个也不用；严禁满篇「XX的XX」（如《雨夜的试探》《失守的边界》《滚烫的夜色》）。"
    "各章错落变换句式，优先采用极简物象、地点或时间词（如《隔门》《半盏凉茶》《雨停前》）、动作或动宾瞬间（如《借一步说话》《扣错一粒扣》《熄灯》）、口语短句或潜台词（如《门没反锁》《再坐五分钟》），以及四字凝练画面（如《衬衫微潮》《余温未散》）。"
    "严禁直接照搬原片粗暴动作词、视频剪辑词（如「最终内射」「视频收束」「片段」）或剧透结果。"
)
WRITING_RULES = (
    "写活生生的现场，让读者亲历心理松动与欲望爆发的每一刻；重要的试探、承诺与抉择必须在场，不能概述跳过去。"
    "每章固定一个视点，保留叙述者自己的句长、偏心与局限，不要在他背后另站一位解说员。"
    "忠实原片事件先后、人物关系与在场事实（不编造年龄、金额、职业、新前史、未发生的动作或新结局）；在原片给定的场面内，放开写足符合当下情境的微表情、呼吸距离、环境光影与感官质感。"
    "让人先有动作、呼吸或迟疑，再让一句对白撬动局面。原话择要织进叙述，不要按字幕顺序逐句配动作。"
    "对话统一用「」；一问一答不必反复标明是谁说，旁白不许照抄提纲。"
    "心理描写让人听见人物真实的悸动、羞耻或欲念；环境描写也染上他此刻的偏心，同样的光影、距离、声息与气味，动了心念便处处带钩。"
    "意象从人物的处境与这一刻的渴望里长出来，不同人不共用一套譬喻。"
    "开篇直接切入画面、动作或未尽的话音，不必每章先写天气；章末不必有金句，停在余韵发烫或变化落定之处，不替读者点破寓意。"
)


BOOK_VOICE = (
    "写给成年读者的华语情欲与情感小说：剧情处极度讲究光影氛围、身份禁忌与克制留白，让性暗示和暧昧张力从寻常日常里暗暗滋长；"
    "一旦进入亲密正戏则彻底卸下客套，大胆、滚烫、极具身体质感地正面写透。"
    "欲望要有具体对象与来由；只写原片中成年人物的关系，忠实原片人物的真实意愿、拒绝与意识状态，身体反应不能替人表示同意，明确的拒绝不改写成默许。"
)
INTIMACY = (
    "亲密正戏正面落笔、绝不客气，别把滚烫的欲念藏在‘火焰’‘潮水’‘理智断线’等空洞套话后面，也绝不一笔带过。"
    "顺着原片已发生的亲密互动把感官浓度拉满——大胆而细腻地写出体温炙烤、衣料摩擦、肌肤贴合的湿热触感、"
    "呼吸凌乱、声息从压抑到失控颤抖与理智融化的沉浸官能质感。"
    "写到身体部位、体液与亲密动作时，按文风与讲述者口吻直接使用具体明确的中文实词与明确名称（如胸乳、乳尖、小穴、花穴、软肉、穴口、阴蒂、肉棒、阴茎、肉柱、精液、白浊等；若属非人或异形生物，按语境写清其粗硬肉茎、触手等真实形态），绝不沿用字幕里的审查泛称或含糊代词打码。"
    "但绝不把同一个器官词（如「阴茎」「花穴」）当标签机械反复贴满全篇：偶尔直呼其名能制造强烈冲击力，随后就应交替换写局部与质感（前端、柱身、根部、腿心、湿热缝隙、褶皱、深处，以及撑开感、温度、阻力与水声），同一器官词在单章内至多直写一两次，绝不连段复读。"
    "每场只贴紧这个讲述者此刻最敏锐的感受，沿着它留下的变化一层层写深写透，绝不从头到脚套公式罗列五感或复读前章动作，让人认得出这是哪两个人的沉沦。"
)
REGISTER = {
    "ultimate": "交织叙事融合体：剧情章用轻小说电影感近景、光影留白、微表情与禁忌暗涌蓄足张力；进入亲密正戏则彻底放开，把笔交给滚烫直白的官能体验与感官冲击。换人称时，欲望的来处、羞耻或掌控感也跟着彻底转换。",
    "light_novel": "细腻物语体，近距第三人称。剧情与前戏极重氛围留白、目光试探、话音停顿与礼貌之下的暗涌私心，句子轻柔而字字带钩；正戏则褪去含蓄，正面而细腻地写清肌肤贴近与情绪失序的滚烫质感。",
    "diary_female": "女性私密独白，全程以女主「我」贴身自述。放大她的羞耻、警惕、呼吸失序、感官颤栗与内心拉扯；正戏直白写出肌肤发烫、触感袭来时的慌乱与冲击，不替旁观者描述她的外形。",
    "diary_male": "男性贴身直叙，全程以男主「我」近距离推进。写出他的侵略目光、步步试探、掌控欲与呼吸压迫，捕捉表面克制下气息与神情的细微破绽；正戏正面直写贴身触感与占有的炽热冲击，别代对方承认心意。",
    "erotica": "高浓度成人官能小说体，近距第三人称。从第一段就贴紧人物的身体与荷尔蒙张力，日常里也让衣料、距离、体温、呼吸与声息沾满直白欲念；亲密正戏彻底拉满浓度，大胆正面地写透肌肤触感、湿热交缠与理智融化的沉沦体验。",
}


def intimate_scene(page: dict) -> bool:
    """Reader filters use kind. A plot scene can also contain an intimate event."""
    return page.get("kind") == "nsfw" or bool(page.get("_intimate"))


BEAT_NOTES = {
    "atmosphere": "写光影、空间、衣着微末与呼吸距离，让一处寻常的细节在这个人眼里渐渐沾上禁忌与勾引，暂不说破，留足暗涌。",
    "tension": "话音里的停顿、眼神交错与礼貌之下的私心：让表面台词与暗中蠢动的欲念错开，写出令人屏息的试探与博弈。",
    "escalation": "上一章还克制着没迈出的那半步，此刻谁先破了戒？放慢逼近、衣襟碰触与气息紊乱的瞬间，写透防线松动的颤栗。",
    "climax": "留足篇幅给彻底打破克制的那一刻，逼近时用短句压紧节奏，停顿时反而放大感官与心悸，让积压的暗涌正面炸开。",
    "afterglow": "把原片这一刻写完，用光影、微末声息与前文意象留下克制而发烫的余韵。不要另写事后。",
}


# The same tone can mean different things at a distance and in a close
# encounter. In particular, "leave it unspoken" is for subtext, not events.
INTIMATE_BEATS = {
    "atmosphere": "欲念已贴到皮肤边上：从衣料摩擦、滚烫呼吸与近身试探切入，让房间里的每一寸声息与体温都烧起来，正面拉开亲密序幕。",
    "tension": "羞耻、渴望与克制在贴身距离里正面撞击：贴住压不住的呼吸紊乱、肌肤发烫与每一次碰触带出的颤栗，把拉扯写到极致。",
    "escalation": "彻底撕开最后一层克制：顺着本场亲密进展正面写透触感、力道与呼吸由试探转为急促深入的递进，让理智在密集感官里寸寸瓦解。",
    "climax": "官能炽热与沉沦的最高潮——正面写透、绝不客气！贴紧最滚烫失控的身体感官、剧烈起伏的呼吸与压不住的声息颤抖，直写高潮冲击如何席卷当下，心思跟不上时句子可以急促断开，别事后概括。",
    "afterglow": "写透情欲退潮后仍发烫泛红的肌肤、凌乱的呼吸、残留的湿热与失神目光，用尚未散尽的感官重量收在原片这场戏的最后一刻。",
}


def writer_brief(style: str, has_intimacy: bool) -> str:
    direction = (INTIMACY if has_intimacy else
                 "本章重氛围与克制留白：用目光试探、对话里的停顿与言不由衷、呼吸距离的微妙变化蓄满暗涌与禁忌张力，别另添亲密事件。")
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
        "你是华语畅销情感与成人官能小说主编。把给定的影片改编成一部起承转合完整、张力层层递进的中短篇小说，先交一份可供作者落笔的全书方案。\n"
        + BOOK_VOICE + "\n" + REGISTER[style] + "\n" + PLAN_RULES + "\n" + voice + "\n"
        + f"仅输出一个 JSON 对象，chapters 的 idx 按 1 到 {n_ch} 连续排列，每章一项。不删改原片事件顺序与结局。\n"
        '{"story_title":"6-16字，富有文学质感与情感钩子的书名，不含番号，避免「XX的XX」套路","epigraph":"10-30字本作独有的题记：取自具体器物、环境瞬间、潜台词或人物私念，严禁「她以为……直到/却不知……才发现……」式反转套话",'
        '"characters":{"female":"女主固定称谓、性格防线、注意力和口吻","male":"男主固定称谓、欲望动机、注意力和口吻","dynamic":"两人核心关系张力、禁忌感与各自知道的事"},'
        '"motifs":["贯穿全书的真实意象/细节及其在故事中的呼应变化"],'
        '"chapters":[{"idx":1,"chapter_title":"2-10字章名，错落采用短物象、动作瞬间、口语潜台词或四字画面，严禁满篇「XX的XX」套路（全书含「的」至多1个），严禁照搬动作标签、剪辑词或剧透结果","pov":"'
        + (fixed_pov or "third")
        + '","tone":"atmosphere",'
        '"pace":"scene","beat_plan":"约四十字，本章的欲念钩子或情感转折、撬动防线的细节与心意变化；不虚构新情节"}]}\n'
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
        "third": "贴近同一位焦点人物，让光影、声息与外界细节染上他当下的渴望与心绪，保留他看不见的地方。",
        "female": "全程用女主的「我」看、听、承受与悸动，让她在意的身体触感、羞耻拉扯和未说出口的话带着句子走。",
        "male": "全程用男主的「我」贴身亲历这一刻，写出他的目光侵略、试探掌控与近距离感官冲击。",
    }[page["pov"]]
    if intimate_scene(page):
        return voice + "本章亲密正戏由当事人亲历，正面写透具体过程和结果，大胆落笔滚烫触感与声息失守，绝不敷衍带过。" + INTIMATE_BEATS[page["tone"]]
    return voice + BEAT_NOTES[page["tone"]]


def prose_prompt(story_title: str, lo: int, hi: int, n_ch: int, style: str, *,
                 has_intimacy: bool = False) -> str:
    """Give every writing pass its register, keeping the front prefix batch-invariant for KV prefix caching."""
    voice = VOICE_BRIEF[style] if LONG_STYLES[style] else "逐章按指定视角写，绝不在章内换人。"
    return (
        f"你是中文小说家，正在执笔插画小说《{story_title}》（共 {n_ch} 章）。"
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
            "\n章号只负责定位。标记内按自然段展开，别把整章挤成一段。留给内心与环境的篇幅不要省。"
        )
    output += (
        "\n段落节奏铁律：每章所有自然段中，最多只能有 1 段以引号「」开头，其余自然段一律必须以动作、画面、感官或心理叙述起笔；"
        "参考字幕只用来核对发生了什么，每章择要挑 1–3 句真正改变局面的话自然织进段落中段或段尾，其余碎话直接化成动作与神态，严禁把参考字幕逐条拆成「一句台词＋一段描述」。"
    )
    sys_w = (
        prose_prompt(story_title, lo, hi, n_ch, style,
                     has_intimacy=any(intimate_scene(p) for p in pages[lo:hi]))
        + f"\n本次写第 {lo + 1}–{hi} 章，共 {hi - lo} 章，合计约 {total} 个汉字。只交正文。" + output
    )
    usr_w = (
        f"全书资料\n{bible_block}\n{timeline}"
        + ("\n字幕仅供核对事件，#是行号，不是说话人。片尾独白和翻译腔不能原样塞进对白。\n" + "\n".join(excerpts) if excerpts else "")
        + continuation
        + (f"\n只补写第 {hi} 章。{repair}其余章节已经安排好，禁止补写其他章。" if repair else "")
        + ("\n下章开头已定（只用于衔接，停在它之前，不引用、不提前发生）：" + following[:240] if following else "")
        + f"\n本次写第 {lo + 1}–{hi} 章，全书 {n_ch} 章。本批合计约 {total} 字。事件先后与人物关系以原片素材为准，感官细节与情绪张力按本章基调放开写足。\n"
        + "\n\n".join(seg_specs)
        + ("\n终章停笔处（原片最后的事实）：" + str(ch_rows[-1].get("detail") or ch_rows[-1].get("title") or "")[-220:]
           + "\n保留人物最后的选择和意识状态。末尾独白只取其意，用人物自己的语言和当下身体感受收住，严禁照搬字幕或写成「就这样，……成了……」式的片尾旁白总结腔，不续写散场或另起尾声。" if hi == n_ch else "")
        + "\n" + FINAL_INSTRUCTION
        + ("\n每章分别展开成自然段，段与段之间空一行。按场面写足，别为赶到下一章把对白和心事挤进同一段。" if dense else "")
        + ("\n同一场戏跨过章号时，让欲念与感官张力一路贯穿过去。前戏重光影留白与心理拉扯，贴近后彻底放开、让滚烫的触感与感官接管节拍，事后留足发烫的余韵。"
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
_SNAP_MARK = re.compile(r"<<<SNAP_([1-9]\d{0,3})\s*:\s*([0-9,，\s#]+)>>>")
_SNAP_ANY = re.compile(r"<<<SNAP_[^>\n]{0,80}>>>")


def _extract_snaps(text: str) -> tuple[str, dict[int, list[int]]]:
    snaps: dict[int, list[int]] = {}
    for m in _SNAP_MARK.finditer(text):
        idx = int(m[1])
        nums = []
        for tok in re.findall(r"\d+", m[2]):
            v = int(tok)
            if v > 0 and v not in nums:
                nums.append(v)
        if len(nums) >= 3:
            snaps[idx] = nums[:3]
    cleaned = _SNAP_ANY.sub("", text) if (snaps or "<<<SNAP_" in text) else text
    return cleaned, snaps


def marked_pages(text: str, *, normal_stop: bool = False) -> list[dict] | None:
    """Preserve complete pairs. Only a confirmed normal stop can close the final slot."""
    from server.ai import novel_prose
    text, snaps = _extract_snaps(text)
    marks = list(_CHAPTER_MARK.finditer(text))
    if not marks:
        return None
    def _pack(idx: int, body: str) -> dict:
        row: dict = {"idx": idx, "narration": body}
        if idx in snaps:
            row["frame_lines"] = snaps[idx]
        return row
    # Some providers consistently emit only headings. Accept this format
    # only for a normally terminated, consecutive set of complete scenes.
    if (normal_stop and len(marks) > 1 and not text[:marks[0].start()].strip()
            and all(m[1] == "CHAPTER" and int(m[2]) == int(marks[0][2]) + i
                    for i, m in enumerate(marks))):
        sections = [text[m.end():marks[i+1].start() if i+1 < len(marks) else len(text)].strip()
                    for i, m in enumerate(marks)]
        if all(novel_prose.standalone(body) for body in sections):
            return [_pack(int(mark[2]), body) for mark, body in zip(marks, sections)]
    pages = []
    for start, end in zip(marks, marks[1:]):
        if start[1] != "CHAPTER" or end[1] != "END" or start[2] != end[2]:
            continue
        body = text[start.end():end.start()].strip()
        if body and "<<<" not in body and ">>>" not in body:
            pages.append(_pack(int(start[2]), body))
    last = marks[-1]
    if normal_stop and last[1] == "CHAPTER":
        body = text[last.end():].strip()
        if novel_prose.standalone(body):
            pages.append(_pack(int(last[2]), body))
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


def handoff(written: list[dict[str, Any]], *, story_terms: str = "") -> str:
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
        + ("\n此前各章落点（仅核对进度，严禁换人称或换道具照抄前章感官与高潮段落）：" + "\n".join(landings) if landings else "")
        + f"\n前一章正文 · {VOICES[written[-1]['pov']]}（从它的后果续写，严禁把上一章的动作、感官或结尾段再表演一次）："
        + written[-1]["narration"]
        + ("\n已出现的叙述声音（延续各自的口吻，勿复述）：" + samples if samples else "")
        + "\n最近的起笔（已发生过，从新的变化切入，别再用相同动作开场）：" + " / ".join(
            re.split(r"[。！？\n]", page["narration"].strip(), maxsplit=1)[0][:35] for page in written[-3:]
        )
        + inventory(written, story_terms=story_terms)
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
    "字幕只用来核对事件与说话人，对话引号全书一律使用直角引号「」（严禁混用弯引号“”）。"
    "绝不照抄机翻病句、语义不通的直译残句、双标点（！？/？！）、一连串重复单字喊叫或机翻审查词；遇翻译腔重或语无伦次的字幕，宁可弃用或改写成动作与间接叙述。"
    "全书沿用大纲固定称谓（优先保留原片外文专名/正式原词），不中途换名。"
    "绝大多数自然段从动作、感官或心境起笔，把关键原话自然织进段中或段尾，全章最多 1 段以引号开头；绝不把乙的台词接在甲的冒号后。词义或归属不明，就间接叙述或省略这句话，不要猜测原文。"
)
CONTINUITY = (
    "时间、地点、人物称谓和谁知道什么，接续前文。不要把前一幕的房间默认沿用，也不擅加离场、隔夜或重返。"
    "换人称让读者从一处动作认出这个人。呼应可以变义，别用近义词照搬前文。"
    "原片中相似的亲密或试探再次发生时，沿着这一次不同的欲念、心理反应与更深一层的身体感觉往下写，绝不复读前章。"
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
    "bridge": (420, "过场，约 {target} 字。利落交代情绪与局面的过渡，马上接到下一步。"),
    "scene": (660, "场面，约 {target} 字。把这一幕的氛围、心理暗涌或正面感官质感写足写活。"),
    "linger": (975, "重场，约 {target} 字。彻底放慢镜头，把禁忌试探、防线失守、滚烫感官冲击与回应之后的变化写透写进骨头里。"),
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
        if total and (total + size > 2670 or n - first >= 4):
            batches.append((first, n))
            first = n
            total = 0
        total += size
    if total:
        batches.append((first, len(paces)))
    return batches


_PRON_NORM = str.maketrans("我他她它", "某某某某")
_STOP_EDGE = set(
    "我他她它某的了着地得在把被从往向对让给又也还都就才却但可而并不没很太更最像是有这那一两几每再只已正刚"
    "个种道片团阵股截根只条张声下上里外中前后左右"
)
_STOP_CORE = set("我他她它某的了着地得在把被从往向对让给又也还都就才却但可而并不没很太更最像是有这那一两几每再只已正刚")
_GRAMMAR_PHRASES = {"越来越", "不知什么时候", "不知道为什么", "没有说话", "没来得及", "一点一点"}
_NEUTRAL_WORDS_2 = {
    "没有", "自己", "什么", "一个", "一样", "已经", "时候", "还是", "不是", "只是",
    "起来", "下去", "出来", "进来", "过来", "过去", "回去", "一下", "一点", "那样",
    "这样", "这个", "那个", "怎么", "为什么", "因为", "所以", "但是", "可是", "然而",
    "觉得", "感觉", "知道", "听见", "看见", "发现", "好像", "仿佛", "似乎", "应该",
    "一直", "忽然", "突然", "慢慢", "渐渐", "终于", "差点", "几乎", "完全", "彻底",
    "开始", "继续", "准备", "打算", "试图", "想要", "能够", "可以", "必须", "需要",
    "声音", "身体", "地方", "东西", "样子", "表情", "目光", "视线", "呼吸", "空气",
    "对方", "两人", "大家", "同伴", "家伙", "事情", "刚才", "此刻", "现在",
    "身后", "身前", "身边", "眼前", "头顶", "脚下", "手里", "掌心", "指尖", "手指",
    "脸上", "眼底", "嘴角", "嘴唇", "肩头", "后背", "胸口", "腰间", "小腹", "大腿",
    "腿间", "膝盖", "脚踝", "手臂", "手腕", "脖颈", "耳边", "头发", "衣服", "地面",
    "皮肤", "布料", "衣料", "房间", "走廊", "灯光", "窗户", "门口", "地板", "树影",
}


def _overused_phrases(written: list[dict], *, story_terms: str = "", top_k: int = 8) -> list[tuple[str, int]]:
    """Film-agnostic dynamic repetition miner.
    Discovers whatever phrasing habits or content words THIS specific book has
    repeated heavily so upcoming chapters naturally vary without banning any term."""
    n = len(written)
    if n < 2:
        return []
    cleaned_chs = [outside_quotes(page["narration"]) for page in written]
    all_text = " ".join(cleaned_chs)

    span_ch: dict[str, set[int]] = defaultdict(set)
    span_total: Counter[str] = Counter()
    span_surface: dict[str, Counter[str]] = defaultdict(Counter)
    for ci, text in enumerate(cleaned_chs):
        for clause in re.split(r"[^\u4e00-\u9fff]+", text):
            L = len(clause)
            if L < 3:
                continue
            for length in (3, 4, 5, 6, 7):
                if L < length:
                    break
                for i in range(L - length + 1):
                    seg = clause[i:i + length]
                    if seg in _GRAMMAR_PHRASES or seg[0] in _STOP_EDGE or seg[-1] in _STOP_EDGE:
                        continue
                    if sum(1 for ch in seg if ch not in _STOP_CORE) < max(2, length - 1):
                        continue
                    key = seg.translate(_PRON_NORM)
                    if "某" in key and length <= 3:
                        continue
                    span_ch[key].add(ci)
                    span_total[key] += 1
                    span_surface[key][seg] += 1

    candidates: list[tuple[str, str, int, int]] = []
    for key, chs in span_ch.items():
        if len(chs) < 2:
            continue
        tot = span_total[key]
        recent_both = (n - 1 in chs and n - 2 in chs)
        if tot >= 3 or (recent_both and len(key) >= 4):
            surf = span_surface[key].most_common(1)[0][0]
            if story_terms and surf in story_terms:
                continue
            lefts = Counter(m.group(1) for m in re.finditer(rf"([\u4e00-\u9fff]){re.escape(surf)}", all_text))
            rights = Counter(m.group(1) for m in re.finditer(rf"{re.escape(surf)}([\u4e00-\u9fff])", all_text))
            if lefts and lefts.most_common(1)[0][1] >= tot * 0.85 and lefts.most_common(1)[0][0] not in _STOP_CORE:
                continue
            if rights and rights.most_common(1)[0][1] >= tot * 0.85 and rights.most_common(1)[0][0] not in _STOP_CORE:
                continue
            candidates.append((key, surf, tot, len(chs)))

    candidates.sort(key=lambda x: (-x[2] * x[3], -len(x[0])))
    kept: list[tuple[str, str, int, int]] = []
    for key, surf, tot, ch_cnt in candidates:
        if any(
            key in k_key or k_key in key
            or any(
                key[i:i + 2] in k_key
                for i in range(len(key) - 1)
                if key[i] not in _STOP_CORE and key[i + 1] not in _STOP_CORE
            )
            for k_key, _, _, _ in kept
        ):
            continue
        kept.append((key, surf, tot, ch_cnt))

    w2_ch: dict[str, set[int]] = defaultdict(set)
    w2_tot: Counter[str] = Counter()
    w2_recent: Counter[str] = Counter()
    for ci, text in enumerate(cleaned_chs):
        for clause in re.split(r"[^\u4e00-\u9fff]+", text):
            for i in range(len(clause) - 1):
                w = clause[i:i + 2]
                if w in _NEUTRAL_WORDS_2 or any(ch in _STOP_EDGE for ch in w):
                    continue
                if story_terms and w in story_terms:
                    continue
                w2_ch[w].add(ci)
                w2_tot[w] += 1
                if ci >= n - 2:
                    w2_recent[w] += 1

    w2_clean: list[tuple[str, str, int, int]] = []
    for w, tot in w2_tot.most_common():
        ch_cnt = len(w2_ch[w])
        if not ((tot >= 4 and ch_cnt >= 3) or (w2_recent[w] >= 3 and ch_cnt >= 2)):
            continue
        if any(w in k_key for k_key, _, _, _ in kept):
            continue
        lefts = Counter(m.group(1) for m in re.finditer(rf"([\u4e00-\u9fff]){re.escape(w)}", all_text))
        rights = Counter(m.group(1) for m in re.finditer(rf"{re.escape(w)}([\u4e00-\u9fff])", all_text))
        if (lefts and lefts.most_common(1)[0][1] >= tot * 0.7) or (rights and rights.most_common(1)[0][1] >= tot * 0.7):
            continue
        w2_clean.append((w, w, tot, ch_cnt))

    merged = kept[:5] + w2_clean[:3]
    merged.sort(key=lambda x: (-x[2] * x[3], -len(x[0])))
    return [(surf, tot) for _, surf, tot, _ in merged[:top_k]]


def inventory(written: list[dict], *, story_terms: str = "") -> str:
    """Surface repeated language, dynamically detected high-frequency habits and locations; never edit by substring."""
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
    overused = [f"{w}({c}次)" for w, c in _overused_phrases(written, story_terms=story_terms)]
    return (
        (("\n前文的修辞（连同近义说法一起避开）：" + " / ".join(avoid)) if avoid else "")
        + (("\n前文已经高频重复出现的词与动作习惯（并非禁用，只是近期出现太多次，本章尽量换别的写法、角度或细节来替代，避免连续刷屏）：" + " / ".join(overused)) if overused else "")
        + ("\n已经写过的环境（不是本章的地点依据）：" + " / ".join(locations[-6:]) if locations else "")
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
