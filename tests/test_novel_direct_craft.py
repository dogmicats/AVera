"""Regression tests for v14 direct craft: SNAP frame anchors, anti-clone,
expanded vague-reference cleanup, cliché tracking and interleaved export art."""
from __future__ import annotations

import re

from server.ai import novel, novel_prose
from server.ai.subtitles import SubtitleCue, SubtitlePlotService
from server.media import story_art


def test_marked_pages_extracts_and_strips_snap_anchors():
    body1 = (
        "窗外的雨斜斜打在铁皮屋檐上。她把钥匙攥在掌心，金属边缘已经捂得发烫。"
        "走廊尽头的灯闪烁了两下，脚步声在楼梯转角停住。她没有回头，只把门栓往里推了一寸，"
        "听着门外那阵极轻的停顿，连呼吸都跟着收紧了半拍，直到阴影从门缝前缓缓退开。"
    )
    body2 = (
        "楼下的门禁滴了一声，雨声跟着灌进楼道。他收起黑伞，顺着墙根往二楼看了一眼。"
        "灯已经灭了，只有门缝底下漏出一道细光。他把手里的信封对折，塞进外套内袋，"
        "转身沿着湿滑的石阶慢慢走回巷口，把那串钥匙留在了信箱边上。"
    )
    raw = (
        f"<<<CHAPTER_3>>>\n{body1}\n<<<END_3>>>\n<<<SNAP_3: 12, 28, 45>>>\n"
        f"<<<CHAPTER_4>>>\n{body2}\n<<<END_4>>>\n"
    )
    pages = novel.marked_pages(raw)
    assert len(pages) == 2
    assert pages[0] == {"idx": 3, "narration": body1, "frame_lines": [12, 28, 45]}
    assert pages[1] == {"idx": 4, "narration": body2}
    assert "SNAP" not in pages[0]["narration"]

    # Heading-only fallback also strips SNAP tags cleanly.
    heading_only = (
        f"<<<CHAPTER_3>>>\n{body1}\n<<<SNAP_3: 12,28,45>>>\n"
        f"<<<CHAPTER_4>>>\n{body2}\n<<<SNAP_4: 55,68,81>>>"
    )
    hp = novel.marked_pages(heading_only, normal_stop=True)
    assert [p["idx"] for p in hp] == [3, 4]
    assert hp[0]["frame_lines"] == [12, 28, 45]
    assert hp[1]["frame_lines"] == [55, 68, 81]
    assert all("SNAP" not in p["narration"] for p in hp)


def test_prose_aligned_illustration_times_without_writer_snap_distraction():
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    cues = [
        SubtitleCue(1, 15000, 18000, "站台顶灯在雨雾里亮起"),
        SubtitleCue(2, 35000, 38000, "随便一句无关寒暄"),
        SubtitleCue(3, 60000, 63000, "检票口传来一阵急促脚步声"),
        SubtitleCue(4, 100000, 103000, "他递过来那封没贴邮票的旧信"),
        SubtitleCue(5, 140000, 143000, "广播播报下一班车晚点"),
        SubtitleCue(6, 170000, 173000, "列车进站的风卷起满地落叶"),
    ]
    rows = [dict(idx=1, start_ms=10000, end_ms=200000, kind="plot", title="站台", detail="两人在雨夜相遇并道别。")]

    def model(system, user, **kw):
        if kw.get("planning"):
            return {"chapters": [{"idx": 1, "pov": "third", "chapter_title": "雨夜站台"}]}
        # Writer prompt must NOT distract the prose writer with <<<SNAP_ tags
        assert "<<<SNAP_" not in system and "最多只能有 1 段以引号" in system
        body = (
            "站台顶灯在雨雾里亮起，晕开一圈冷白。她把衣领竖起来，目光越过空荡的铁轨，停在对面褪色的站牌上。"
            "\n\n他站定在两步之外，递过来那封没贴邮票的旧信，纸角已经受潮微微卷起。"
            "\n\n列车进站的风卷起满地落叶，等车门合上，月台又空得只剩雨声。"
        )
        return {"pages": [{"idx": 1, "narration": body}]}

    svc._call_story_llm_json = model
    _, _, pages, ok = svc._generate_ultimate_novel("ALIGN-TEST", {}, "", rows, cues, style="light_novel")
    assert ok and len(pages) == 1
    ft = pages[0]["frame_times"]
    assert ft == [15000, 100000, 170000]


def test_recast_cadence_rewrites_quote_led_draft_without_subtitle_list():
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    cues = [SubtitleCue(i, i * 5000, i * 5000 + 2000, f"台词第{i}句") for i in range(1, 8)]
    rows = [dict(idx=1, start_ms=0, end_ms=60000, kind="plot", title="走廊", detail="两人在走廊对峙后分道扬镳。")]
    bad_draft = "\n\n".join([
        "「第一句台词。」她往后退了半步，后背贴上冰凉的墙壁，指节因为过度用力而微微发白，呼吸也跟着急促起来。",
        "「第二句台词。」他没有再往前逼近，只是把手里折好的信封在掌心轻轻敲了两下，目光始终停在她垂下的眉眼上。",
        "「第三句台词。」走廊尽头的白灯忽然闪烁了一下，把两人的影子拉得很长，空气里弥漫着雨夜潮湿的铁锈气息。",
        "「第四句台词。」她终于抬起头来，喉咙干得发紧，却还是强撑着没有移开视线，看着他把钥匙慢慢放回桌面。",
    ])
    good_draft = "\n\n".join([
        "她往后退了半步，后背贴上冰凉的墙壁，指节因为过度用力而微微发白，呼吸跟着急促起来，只从齿缝里挤出一句「第一句台词」。",
        "他没有再往前逼近，只把手里的信封在掌心轻轻敲了两下，目光始终停在她垂下的眉眼上，声音压得很低：「第二句台词。」",
        "走廊尽头的白灯忽然闪烁了一下，把两人的影子拉得很长，空气里弥漫着雨夜潮湿的铁锈气息。",
        "她终于抬起头来，喉咙干得发紧，却还是强撑着没有移开视线，看着他把钥匙慢慢放回桌面，转身推开了楼道铁门。",
    ])
    recast_calls = []

    def model(system, user, **kw):
        if kw.get("planning"):
            return {"chapters": [{"idx": 1, "pov": "third", "chapter_title": "白灯走廊"}]}
        if "重排分段与段首起笔" in system:
            recast_calls.append((system, user))
            assert "#1 " not in user  # Must NOT feed raw subtitle list back into recast!
            assert "本章原稿" in user
            return {"narration": good_draft}
        return {"pages": [{"idx": 1, "narration": bad_draft}]}

    svc._call_story_llm_json = model
    _, _, pages, ok = svc._generate_ultimate_novel("RECAST-TEST", {}, "", rows, cues, style="light_novel")
    assert ok and len(recast_calls) == 1
    assert pages[0]["narration"] == good_draft


def test_copied_body_catches_pronoun_and_prop_swapped_cloning_and_rewrites_whole_chapter():
    ch1 = (
        "走廊尽头的白灯晃了一下，她靠在潮湿的砖墙上喘气，指尖因为用力过度而发冷。"
        "耳鸣一阵一阵压过来，把远处的脚步声都推得很远，只剩下胸口剧烈起伏的声响。\n\n"
        "视野忽然发白，不是黑暗，是过曝的白光，把视线里所有的边角都吃掉了，只剩下一片嗡嗡作响的空。"
        "力气像是从骨缝里被抽走，膝盖彻底软了下去，整个人顺着那股下坠的劲慢慢滑落，后背擦过冰凉的铁皮，发出一声闷响。\n\n"
        "她张了张嘴，想喊出那个名字，喉咙却干得发不出半点完整的音节，只有滚烫的呼吸扑在锁骨上。"
        "天花板上的水渍在眼前晃成两团模糊的灰影，谁的手扶住她肩膀时，她已经分不清自己还站没站着。"
    )
    # Swap pronouns (她->我) and prop (铁皮->铁栏杆) across the middle/closing paragraphs.
    ch2_clone = (
        "楼道里的风顺着破窗灌进来，我扶着墙角勉强站稳，手心全是冷汗。"
        "头顶那盏坏掉的灯泡嗡嗡作响，光影在水泥地上抖个不停。\n\n"
        "视野忽然发白，不是黑暗，是过曝的白光，把视线里所有的边角都吃掉了，只剩下一片嗡嗡作响的空。"
        "力气像是从骨缝里被抽走，膝盖彻底软了下去，整个人顺着那股下坠的劲慢慢滑落，后背擦过冰凉的铁栏杆，发出一声闷响。\n\n"
        "我张了张嘴，想喊出那个名字，喉咙却干得发不出半点完整的音节，只有滚烫的呼吸扑在锁骨上。"
        "天花板上的水渍在眼前晃成两团模糊的灰影，谁的手扶住我肩膀时，我已经分不清自己还站没站着。"
    )
    ch2_fresh = (
        "楼道里的风顺着破窗灌进来，我背靠铁门把呼吸压低，听着楼下卷帘门缓缓合拢的金属摩擦声。"
        "手电筒的光柱在台阶上扫过一圈，停在半截断裂的粉笔上。\n\n"
        "我没有立刻下楼，而是蹲下身把散落的钥匙一把把收进口袋。凉意从鞋底透上来，反而让混沌的脑子清醒了几分。"
        "远处巷口亮起一辆夜班车的车灯，橘黄色的光擦过玻璃窗，把墙上的影子拉得很长。\n\n"
        "推开铁门时，空气里全是雨后的铁锈味。我把衣领拉紧，迈过门槛，没有再回头看那条亮着灯的走廊。"
    )
    assert novel_prose.copied_body(ch2_clone, [ch1])
    assert not novel_prose.copied_body(ch2_fresh, [ch1])

    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    rows = [
        dict(idx=1, start_ms=0, end_ms=50000, kind="plot", title="走廊", detail="她在走廊力竭倒下。"),
        dict(idx=2, start_ms=50000, end_ms=100000, kind="plot", title="楼道", detail="我穿过楼道离开。"),
    ]
    repair_prompts = []

    def model(system, user, **kw):
        if kw.get("planning"):
            return {"chapters": [{"idx": 1, "pov": "third"}, {"idx": 2, "pov": "female"}]}
        if "只补写第 2 章" in user:
            repair_prompts.append(user)
            return {"narration": ch2_fresh}
        return {"pages": [{"idx": 1, "narration": ch1}, {"idx": 2, "narration": ch2_clone}]}

    svc._call_story_llm_json = model
    _, _, pages, ok = svc._generate_ultimate_novel("CLONE-TEST", {}, "", rows, [], style="ultimate")
    assert ok and len(repair_prompts) == 1
    assert novel_prose.CLONE in repair_prompts[0]
    assert pages[1]["narration"] == ch2_fresh


def test_expanded_vague_references_preserve_verbs_and_run_even_without_repairs_left():
    sample = (
        "她站在那里。走廊某处传来脚步声。那颗纽扣掉了。"
        "指尖碰到某处时她一颤，那根棒子抵上来，热的东西跟着落下来，"
        "能量从那里涌出去，叫不出名字的地方发烫，那里也变得很敏感了。"
    )
    spans = novel_prose.reference_spans(sample)
    matched = [sample[s:e] for s, e in spans]
    assert matched == ["某处", "那根棒子", "热的东西", "那里", "叫不出名字的地方", "那里"]

    # apply_references must reject vague substitutes like "棒子" / "那里" / "某处"
    rows = {1: {"narration": "他握着那根棒子，指尖碰到某处。"}}
    slots, _ = novel_prose.reference_request([(1, rows[1]["narration"])])
    assert len(slots) == 2
    novel_prose.apply_references(rows, slots, {"edits": [{"idx": 1, "word": "棒子"}, {"idx": 2, "word": "那里"}]})
    assert rows[1]["narration"] == "他握着那根棒子，指尖碰到某处。"
    novel_prose.apply_references(rows, slots, {"edits": [{"idx": 1, "word": "粗硬肉茎"}, {"idx": 2, "word": "花核"}]})
    assert rows[1]["narration"] == "他握着粗硬肉茎，指尖碰到花核。"

    # Independent REFERENCE_EDITOR pass runs even on non-intimate chapters and when repairs_left == 0.
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    body_with_vague = (
        "雨停以后，仓库里依然闷热潮湿。他把门闩挂上，顺手摸了摸兜里那东西，指节在金属壳上停了片刻。"
        "\n\n窗外的路灯隔着铁丝网投下一道斜影，照在积水的地面上。她没有往前走，只把外衣裹紧了些。"
        "\n\n两人沉默着听完了远处最后一班货运列车驶过的轰鸣，空气里弥漫着湿透的木料气味。"
    )
    editor_called = []

    def model(system, user, **kw):
        if kw.get("planning"):
            return {"chapters": [{"idx": 1, "pov": "third"}]}
        if system.startswith("你是中文成人小说的文字编辑"):
            editor_called.append(user)
            return {"edits": [{"idx": 1, "word": "旧打火机"}]}
        return {"pages": [{"idx": 1, "narration": body_with_vague}]}

    svc._call_story_llm_json = model
    _, _, pages, ok = svc._generate_ultimate_novel(
        "REF-TEST", {}, "", [dict(idx=1, start_ms=0, end_ms=50000, kind="plot", detail="两人在仓库避雨。")], [],
    )
    assert ok and len(editor_called) == 1
    assert "旧打火机" in pages[0]["narration"] and "那东西" not in pages[0]["narration"]


def test_inventory_dynamically_detects_film_agnostic_repetitions_without_banning():
    # Office/hotel genre — zero hardcoded film words, yet repeated phrasing is caught automatically.
    office_chapters = [
        {"narration": "会议室百叶窗斜斜切进一道光，他推了推眼镜，指尖扣紧桌沿。衬衫领口微微敞开，她听见他轻笑一声。"},
        {"narration": "茶水间水汽氤氲，他又推了推眼镜，手指搭上她的腕骨。她的衬衫领口歪了一寸，他轻笑一声压低声音。"},
        {"narration": "电梯门合拢，他再次推了推眼镜，指尖擦过她微敞的衬衫领口，听见一声极轻的叹息，轻笑一声没有退开。"},
    ]
    note = novel.inventory(office_chapters, story_terms="会议室 电梯")
    assert "前文已经高频重复出现的词与动作习惯（并非禁用" in note
    assert "推了推眼镜(3次)" in note
    assert "衬衫领口(3次)" in note
    assert "会议室" not in note  # story_terms must be excluded
    assert "严禁复用" not in note  # soft moderation, never permanent ban

    # Infrequent 1-2x usage of any concrete word must NOT trigger premature warnings.
    mild_chapters = [
        {"narration": "夜风灌进车厢，她咬住下唇，指尖按在滚烫的皮肤上，花穴微颤。"},
        {"narration": "走廊灯灭了一盏，她推开玻璃门，掌心还留着刚才的余温。"},
    ]
    mild_note = novel.inventory(mild_chapters)
    assert "咬住下唇" not in mild_note and "花穴" not in mild_note


def test_story_art_render_interleaves_illustrations_between_paragraphs():
    art = story_art.Illustrations(chapters={
        1: ["data:image/jpeg;base64,FIRST", "data:image/jpeg;base64,SECOND"],
        2: ["data:image/jpeg;base64,ONLYONE"],
    })
    pages = [
        {"title": "长章", "narration": "第一段。\n\n第二段。\n\n第三段。\n\n第四段。\n\n第五段。", "inline_dialogue": True},
        {"title": "单图章", "narration": "甲段。\n\n乙段。\n\n丙段。", "inline_dialogue": True},
    ]
    doc = story_art.render("ART-01", "插画集", "", pages, ["第三人称", "女主第一人称"], art, required=True)
    ch1 = doc.split('id="ch-1"')[1].split('id="ch-2"')[0]
    order1 = re.findall(r"<p>[^<]+</p>|FIRST|SECOND", ch1)
    assert order1 == ["<p>第一段。</p>", "FIRST", "<p>第二段。</p>", "<p>第三段。</p>", "SECOND", "<p>第四段。</p>", "<p>第五段。</p>"]

    ch2 = doc.split('id="ch-2"')[1]
    order2 = re.findall(r"<p>[^<]+</p>|ONLYONE", ch2)
    assert order2 == ["<p>甲段。</p>", "ONLYONE", "<p>乙段。</p>", "<p>丙段。</p>"]

    # Edge cases: short chapters (<4 paras), single newline preservation, HTML escaping, empty narration.
    edge_art = story_art.Illustrations(chapters={1: ["data:image/jpeg;base64,TOP", "data:image/jpeg;base64,BOT"]})
    edge_pages = [
        {"title": "短章<1>", "narration": "第一行\n第二行 & <tag>\n\n第二段。", "inline_dialogue": True},
        {"title": "空章", "narration": "", "inline_dialogue": True},
    ]
    edge_doc = story_art.render("ART-02", "边界<集>", "", edge_pages, ["", ""], edge_art, required=False)
    e1 = edge_doc.split('id="ch-1"')[1].split('id="ch-2"')[0]
    assert e1.index("TOP") < e1.index("第一行\n第二行 &amp; &lt;tag&gt;") < e1.index("BOT")
    assert "<tag>" not in edge_doc


def test_malformed_snap_tags_never_leak_and_quote_led_guard_avoids_false_positives():
    body = (
        "窗外的雨斜斜打在铁皮屋檐上。她把钥匙攥在掌心，金属边缘已经捂得发烫。"
        "走廊尽头的灯闪烁了两下，脚步声在楼梯转角停住。她没有回头，只把门栓往里推了一寸。"
    )
    raw = f"<<<CHAPTER_2>>>\n{body}\n<<<SNAP_2: bad,data>>>\n<<<END_2>>>"
    pages = novel.marked_pages(raw)
    assert pages == [{"idx": 2, "narration": body}]
    assert "SNAP" not in pages[0]["narration"]

    # Robotic quote-led transcript expansion (3+ consecutive or >=50% quote-led with gloss) triggers CADENCE.
    robotic = "\n\n".join(
        f"「第{i}句台词。」她低头看了一眼桌角，又把手指慢慢收紧，心里盘算着下一句话怎么接。"
        for i in range(1, 5)
    )
    assert novel_prose.problem(robotic) == novel_prose.CADENCE

    # Alternating [isolated quote] \n\n [narration gloss] script layout also triggers CADENCE.
    alternating = "\n\n".join(
        f"「第{i}句。」\n\n她往后退了半步，听着走廊尽头的脚步声慢慢停在门外，掌心全是冷汗。"
        for i in range(1, 6)
    )
    assert novel_prose.problem(alternating) == novel_prose.CADENCE

    # Newly expanded _VAGUE contexts catch remaining '那里' leaks while ignoring real spatial locations.
    vague_probe = (
        "她站在那里。肩胛骨上那里还残留着翅膀的轮廓。"
        "能量从那里漏出去，那里还湿着，那里酸得厉害，那里被撞得发麻，那个地方被撞得发颤，那里就缩一下。"
    )
    assert [vague_probe[s:e] for s, e in novel_prose.reference_spans(vague_probe)] == [
        "那里", "那里", "那里", "那里", "那个地方", "那里",
    ]

    # Natural dialogue scene with narrative paragraphs interleaved must NOT be falsely flagged.
    natural = "\n\n".join([
        "走廊尽头的白灯晃了一下，她站在门边，听见屋里传来收椅子时木腿摩擦地砖的声响。",
        "「进来吧。」他没有抬头，只把手里的报表往桌角推开半寸。",
        "「这份单子签错了日期。」她走过去，把折好的纸按在台灯照亮的那一块桌面。",
        "桌上的水杯还冒着热气，水雾在玻璃内壁挂了一层细珠，顺着杯身缓慢往下滑。",
        "「改过来就行。」他拿起钢笔，在页尾重新落了字。",
        "「明天一早要交。」她盯着笔尖划过纸面的声音，没有立刻挪步。",
        "窗外最后一班电车驶过路口，车厢的暖光在天花板上掠过一道斜影，很快又暗了下去。",
    ])
    assert novel_prose.problem(natural) == ""


def test_v18_epigraph_decliche_kv_prefix_cache_and_long_book_batches():
    plan_p = novel.plan_prompt("ultimate", 12)
    assert "她以为……直到/却不知……才发现……" in plan_p
    assert "视频剪辑词" in plan_p
    assert "直角引号「」" in novel.DIALOGUE_BRIEF
    assert "语无伦次" in novel.DIALOGUE_BRIEF

    # KV prefix cache: prose_prompt must stay byte-identical across batches with the same intimacy flag.
    p1 = novel.prose_prompt("夜班渡轮", 0, 3, 16, "ultimate", has_intimacy=True)
    p2 = novel.prose_prompt("夜班渡轮", 3, 6, 16, "ultimate", has_intimacy=True)
    assert p1 == p2

    rows = [dict(kind="nsfw", pov="third", title=f"第{i}幕", tone="climax") for i in range(1, 17)]
    paces16 = ["scene", "linger", "scene", "scene"] * 4
    sys1, _ = novel.prose_request(
        "夜班渡轮", "ultimate", 0, 3, pages=rows, ch_rows=rows, chapter_lines=[[]] * 16,
        write_briefs=["夜里码头。"] * 16, paces=paces16, bible_block="大纲", timeline="", continuation="",
    )
    sys2, _ = novel.prose_request(
        "夜班渡轮", "ultimate", 3, 6, pages=rows, ch_rows=rows, chapter_lines=[[]] * 16,
        write_briefs=["夜里码头。"] * 16, paces=paces16, bible_block="大纲", timeline="", continuation="",
    )
    assert sys1.startswith(p1) and sys2.startswith(p2)
    assert len(p1) >= 800  # long static prefix before batch-specific tail

    # Calibrated PACE allows scene+linger+scene in 1 batch (<=2670) without wasteful 2-ch splits,
    # while preserving <=4 ch/batch and all existing scene/linger batching invariants.
    assert novel.prose_batches(["scene", "linger", "scene"]) == [(0, 3)]
    batches16 = novel.prose_batches(paces16)
    assert len(batches16) <= 6
    assert max(hi - lo for lo, hi in batches16) <= 4
    assert [i for lo, hi in batches16 for i in range(lo, hi)] == list(range(16))
    assert novel.prose_batches(["scene"] * 10) == [(0, 3), (3, 6), (6, 9), (9, 10)]


def test_v18_concurrent_intrabatch_cadence_recast_and_progressive_preview():
    import threading
    from server.ai import story_jobs
    from server.ai.subtitles import SubtitleCue, SubtitlePlotService

    robotic = "\n\n".join(
        f"「第{i}句台词。」她抬手扶住桌沿，低头盯着杯口慢慢晃动的涟漪，心里盘算着要不要现在开口。"
        for i in range(1, 5)
    )
    clean_ch = lambda n: "\n\n".join([
        f"第{n}段开场没有急着说话，走廊尽头的旧灯泡滋滋作响，把两人的影子斜斜拉长在潮湿的水泥地上。",
        f"她把雨伞靠在墙边，听见门外风声掠过屋檐。「进来把外套脱了。」他侧过身让开半步，指尖搭在门把手上。",
        f"屋里飘着淡淡的茶香，她把捏皱的票根摊开在桌上，指腹来回摩挲着已经模糊的日期，久久没有抬头。",
        f"墙上的挂钟敲过十一点，窗外最后一班电车拖着光带驶过桥面，屋里的安静才算真正落定下来。",
    ])

    barrier = threading.Barrier(2)
    concurrent_hits = []
    svc = SubtitlePlotService.__new__(SubtitlePlotService)

    def reply(system, user, **kw):
        if kw.get("planning"):
            return {
                "story_title": "渡口旧票",
                "epigraph": "票根上的油墨遇潮便化开半边。",
                "chapters": [
                    {"idx": 1, "chapter_title": "湿雨伞", "pov": "third", "tone": "atmosphere", "pace": "scene"},
                    {"idx": 2, "chapter_title": "旧票根", "pov": "female", "tone": "tension", "pace": "scene"},
                    {"idx": 3, "chapter_title": "末班车", "pov": "third", "tone": "afterglow", "pace": "scene"},
                ],
            }
        if "资深文字编辑" in system:
            # Both chapter 1 and chapter 2 CADENCE recasts must arrive at the barrier concurrently.
            barrier.wait(timeout=3.0)
            m = re.search(r"第 (\d+) 章", user)
            n = int(m.group(1))
            concurrent_hits.append(n)
            body = clean_ch(n)
            if n == 2:
                body = body.replace("她把雨伞", "我把雨伞").replace("她把捏皱", "我把捏皱")
            return {"narration": body}
        # Initial batch 1..3 returns CADENCE drafts for ch1 & ch2 and a clean ch3.
        return {
            "pages": [
                {"idx": 1, "narration": robotic},
                {"idx": 2, "narration": robotic.replace("她", "我")},
                {"idx": 3, "narration": clean_ch(3)},
            ],
        }

    svc._call_story_llm_json = reply
    ch_rows = [
        {"idx": i, "start_ms": (i - 1) * 60000, "end_ms": i * 60000, "detail": f"第{i}幕经过。", "kind": "plot"}
        for i in range(1, 4)
    ]
    cues = [SubtitleCue(i, i * 15000, i * 15000 + 3000, f"台词{i}") for i in range(1, 11)]

    snapshots = []
    jobs = story_jobs.StoryJobs()
    done_ev = threading.Event()

    def write(prog):
        def wrapped(done, total, *, preview=None):
            prog(done, total, preview=preview)
            if preview is not None:
                snapshots.append((done, total, len(preview.get("pages") or []), preview.get("story_title")))
        title, epi, pgs, ok = svc._generate_ultimate_novel("K-18", {"number": "K-18"}, "", ch_rows, cues, progress=wrapped)
        done_ev.set()
        return {"ok": True, "novelized": ok, "style": "ultimate", "story_title": title, "epigraph": epi, "pages": pgs}

    st = jobs.start("K-18", "ultimate", 1, write)
    assert st["pending"] and done_ev.wait(5)
    assert sorted(concurrent_hits) == [1, 2]
    assert any(cnt == 1 and title == "渡口旧票" for _, _, cnt, title in snapshots)
    assert snapshots[-1] == (3, 3, 3, "渡口旧票")

    # Legacy 2-arg progress callback must remain 100% compatible without TypeError.
    legacy_calls = []
    barrier = threading.Barrier(2)
    title, epi, pages, ok = svc._generate_ultimate_novel(
        "K-18B", {"number": "K-18B"}, "", ch_rows, cues,
        progress=lambda done, total: legacy_calls.append((done, total)),
    )
    assert ok and len(pages) == 3 and legacy_calls[-1] == (3, 3)
