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


def test_snap_lines_resolve_to_exact_frame_times_with_partial_fallback():
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    cues = [SubtitleCue(i, i * 10000, i * 10000 + 3000, f"第{i}句台词内容") for i in range(1, 21)]
    rows = [dict(idx=1, start_ms=10000, end_ms=200000, kind="plot", title="站台", detail="两人在雨夜相遇并道别。")]

    def model(system, user, **kw):
        if kw.get("planning"):
            return {"chapters": [{"idx": 1, "pov": "third", "chapter_title": "雨夜站台"}]}
        assert "<<<SNAP_" in system
        body = (
            "站台上的顶灯在雨雾里晕开一圈冷白。她把衣领竖起来，目光越过空荡的铁轨，停在对面那块褪色的站牌上。"
            "\n\n脚步声从检票口传来的时候，她并没有转身。雨水顺着伞骨滴在鞋尖，溅起细小的水花。"
            "\n\n他站定在两步之外，把那封没贴邮票的信递过来。纸角已经受潮，微微卷着边。"
            "\n\n列车进站的风把站台上的落叶卷上半空。等车门合上，月台又空得只剩雨声。"
        )
        # Include 2 valid line numbers and 1 out-of-range (999) to verify graceful partial fill.
        return {"pages": [{"idx": 1, "narration": body, "frame_lines": [3, 12, 999]}]}

    svc._call_story_llm_json = model
    _, _, pages, ok = svc._generate_ultimate_novel("SNAP-TEST", {}, "", rows, cues, style="light_novel")
    assert ok and len(pages) == 1
    ft = pages[0]["frame_times"]
    assert len(ft) == 3 and ft == sorted(ft) and len(set(ft)) == 3
    assert 30000 in ft and 120000 in ft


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
