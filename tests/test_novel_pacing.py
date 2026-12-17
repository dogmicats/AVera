"""Fictional scenes only. Keep every timestamp even on a dense timeline."""
from server.ai import novel, novel_prose


def test_dense_timelines_budget_the_whole_scene_without_dropping_nodes():
    rows = [dict(kind="nsfw", tone="climax") for _ in range(18)]
    plans = {i: {"pace": "linger"} for i in range(1, 19)}
    for style in novel.LONG_STYLES:
        paces = novel.pacing(rows, plans, style)
        assert len(paces) == 18
        assert not any(a == b == "linger" for a, b in zip(paces, paces[1:]))
        assert 1 <= paces.count("linger") <= 6 and "bridge" not in paces
        assert 9000 <= sum(novel.word_target(p, 18) for p in paces) <= 10000
        assert [i for lo, hi in novel.prose_batches(paces) for i in range(lo, hi)] == list(range(18))
    for pace in novel.PACE:
        assert 100 < novel.word_target(pace, 24) <= novel.word_target(pace, 18) < novel.word_target(pace, 10)


def test_chapter_and_batch_targets_agree_in_first_and_repair_requests():
    rows = [dict(kind="plot", pov="third", title="下雨", tone="tension") for _ in range(12)]
    paces = ["scene", "bridge", "linger"] * 4
    for lo, hi, repair in [(0, 3, ""), (1, 2, novel_prose.RELAY)]:
        system, user = novel.prose_request(
            "等信", "ultimate", lo, hi, pages=rows, ch_rows=rows, chapter_lines=[[]] * 12,
            write_briefs=["等到邮局关门"] * 12, paces=paces, bible_block="", timeline="",
            continuation="", repair=repair,
        )
        targets = [novel.word_target(p, len(rows)) for p in paces[lo:hi]]
        assert f"合计约 {sum(targets)} 个汉字" in system and f"合计约 {sum(targets)} 字" in user
        for target in targets:
            assert f"约 {target} 字" in user
        assert ("<<<CHAPTER_" in system) == (not repair)


def test_heading_only_requires_a_complete_clean_consecutive_run():
    scene = ("站台上的雨越下越密，湿了她刚刚擦干的车窗。她朝玻璃呵了口气，把他的名字写在上面。"
             "他在窗外站了许久，像是要把那几个反写的字读懂。她心里偷偷倒数，数到三，他总该抬头了吧。"
             "列车开动的那一刻，他终于从大衣口袋里摸出了眼镜。")
    first = "<<<CHAPTER_4>>>\n" + scene
    second = "<<<CHAPTER_5>>>\n" + scene.replace("车窗", "窗台")
    draft = first + "\n" + second
    assert not novel.marked_pages(draft, normal_stop=False)
    assert [p["idx"] for p in novel.marked_pages(draft, normal_stop=True)] == [4, 5]
    for broken in (draft[:-1], draft.replace("_5", "_7"), draft.replace("_5", "_4"),
                   draft.replace("站台", "抱歉，我不能为你提供。站台"), draft + "<<<END_5>>>"):
        assert len(novel.marked_pages(broken, normal_stop=True)) < 2


def test_short_scene_with_action_between_speakers_keeps_its_breaks():
    scene = "\n\n".join((
        "邮筒已经空了，她把手伸进去，试着探了探最里面的角落。",
        "「今天就这些？」", "「您找谁的信？」", "她收回手，雨水顺着手腕一直淌进大衣袖口。",
        "「没有谁。」", "「那好。」", "邮差背过身去，慢吞吞地拿起了他那把旧锁。", "「等等！」",
    ))
    assert not novel_prose.problem(scene)
    assert novel_prose.problem("\n\n".join(f"「第{i}封。」" for i in range(10))) == novel_prose.SCRIPT


def test_group_for_composition_only_preserve_long_and_mixed_timelines():
    for count in (1, 10, 12, 18, 27):
        pages = [
            dict(idx=7 * i, start_ms=1000 * i, end_ms=1000 * (i + 1),
                 kind="plot" if i < 12 else "nsfw", _intimate=i == 1)
            for i in range(count)
        ]
        grouped = novel.scene_groups(pages)
        assert [id(p) for group in grouped for p in group] == list(map(id, pages))
        for group in grouped:
            assert 1 <= len(group) <= 4
            assert len({(p["kind"], novel.intimate_scene(p)) for p in group}) == 1
        guide, notes = novel.scene_notes(pages)
        assert len(notes) == count and bool(guide) == (count > 10)
        assert not notes[0] and (count < 2 or not notes[1])
        if count > 10:
            assert "心理" in guide and any("连读" in n for n in notes)


def test_inner_life_and_setting_are_independent_of_intimacy():
    for style in novel.LONG_STYLES:
        for intimate in (True, False):
            prompt = novel.prose_prompt("回信", 0, 1, 12, style, has_intimacy=intimate)
            assert "心理描写" in prompt and "环境描写" in prompt
            assert ("明确名称" in prompt) == intimate
        # Ordinary deixis, quoted speech and places must survive formatting.
        text = "她仍站在那里，手里攥着那颗纽扣。"
        assert novel_prose.paragraphs(text) == text


def test_patch_targets_pasted_penultimate_paragraph_and_keeps_afterthought():
    from server.ai.subtitles import SubtitleCue, SubtitlePlotService
    lines = ["她把那本从图书室借来的书放回楼梯口那个红色的还书箱里", "校车已经开走了她只好一个人走回去"]
    first = "她的手摸到了封面上的划痕。借来的时候就有了，她记得。"
    tail = "。".join(lines) + "。"
    last = "脚下的落叶又厚了一层。"
    replacement = "书落下去，箱子里闷闷的一声。末班校车刚走，她把书包换到左肩，慢慢往家走。"
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    calls = []

    def reply(system, user, **kw):
        calls.append(user)
        if kw.get("planning"):
            return {"chapters": [{"idx": 1, "pov": "third"}]}
        if len(calls) == 2:
            return {"pages": [{"narration": "\n\n".join([first, tail, last])}]}
        assert novel_prose.LITERAL in user and "此段之后已有收尾" in user
        return {"ending": replacement}

    svc._call_story_llm_json = reply
    _, _, pages, done = svc._generate_ultimate_novel(
        "A", {}, "", [dict(idx=5, start_ms=100, end_ms=10000, detail="还书，独自走回家。")],
        [SubtitleCue(i, i * 1000, i * 1000 + 500, line) for i, line in enumerate(lines, 1)],
    )
    assert len(calls) == 3 and done
    assert pages[0]["narration"] == "\n\n".join([first, replacement, last])

def test_moving_one_aspect_particle_does_not_hide_a_subtitle_pair():
    lines = ["她静静看车窗后面那个戴旧草帽的年轻人向码头挥手告别", "他已经永远离开了这座城市"]
    text = lines[0].replace("看车", "看着车") + "。\n\n" + lines[1] + "。"
    assert novel_prose.pasted_ending(text, lines)
    assert not novel_prose.pasted_ending(text, lines[::-1])
    assert not novel_prose.pasted_ending(text, lines[:1])


def test_patch_can_echo_a_complete_sentence_but_cannot_extend_the_edit():
    intro = "那年冬天很冷。她看见舞台上的灯从左往右一盏一盏地灭了。"
    echo = intro.split("。")[1] + "。"
    end = "她把捏皱的票根放回了口袋。"
    text = intro + "\n\n散场了。"
    assert novel_prose.closing_patch(text, echo + end) == intro + "\n\n" + end
    assert not novel_prose.closing_patch(text, end, paired=True)
    text += "\n\n车开了。"
    assert novel_prose.closing_patch(text, end, paired=True) == intro + "\n\n" + end
    assert not novel_prose.closing_patch(text, end * 15, paired=True)


def test_references_keep_quotes_concrete_nouns_and_real_locations():
    text = "「那东西呢？」她站在那里。那颗纽扣、那根绳子都在。她手里那东西还热着。"
    spans = novel_prose.reference_spans(text)
    assert len(spans) == 1 and text[slice(*spans[0])] == "那东西"
    assert not novel_prose.reference_spans("「那东西还在。")
    rows = {3: {"narration": text}}
    slots, excerpts = novel_prose.reference_request([(3, text)])
    assert "【那东西】" in excerpts
    novel_prose.apply_references(rows, slots, {"edits": [{"idx": 1, "word": "水杯"}]})
    assert rows[3]["narration"] == text.replace("手里那东西", "手里的水杯")


def test_reference_suggestions_never_rewrite_the_rest_of_a_sentence():
    text = "他拿起那东西放在桌上。她也拿起那东西放在袋子里。"
    slots, _ = novel_prose.reference_request([(1, text)])
    assert len(slots) == 2
    rows = {1: {"narration": text}}
    for bad in [None, [], {"edits": [None, {}, {"idx": 3, "word": "水壶"}]},
                {"edits": [{"idx": 1, "word": "茶壶"}, {"idx": 1, "word": "票根"}]},
                {"edits": [{"idx": 1, "word": "纸条。他走了。"}, {"idx": 2, "word": None}]}]:
        novel_prose.apply_references(rows, slots, bad)
        assert rows[1]["narration"] == text
    novel_prose.apply_references(rows, slots, {"edits": [
        {"idx": 2, "word": "车票"}, {"idx": 1, "word": "报纸"},
    ]})
    assert rows[1]["narration"] == "他拿起报纸放在桌上。她也拿起车票放在袋子里。"


def test_dense_book_expands_scenes_without_changing_the_shorter_book():
    for count in (12, 18):
        pages = [dict(kind="plot", pov="third", title="等渡轮", tone="tension") for _ in range(count)]
        system, user = novel.prose_request(
            "回信", "ultimate", 0, 3, pages=pages, ch_rows=pages, chapter_lines=[[]] * count,
            write_briefs=["站在渡口"] * count, paces=["scene", "linger", "bridge"] * (count // 3),
            bible_block="", timeline="", continuation="",
        )
        if count == 18:
            assert "整章挤成一段" in system and "写成 4–6 个自然段" in user and "6–9 个自然段" in user
            assert "场面，约 450 字" in user and "重场，约 750 字" in user
        else:
            assert "整章挤成一段" not in system and "写成 4–6 个自然段" not in user
            assert "场面，约 480 字" in user and "重场，约 800 字" in user


def test_short_unformatted_pages_keep_every_character_and_respect_dialogue():
    # A run of compressed chapters is easy to miss when testing total length.
    passage = ("站台上的雾比刚才又浓了些。她把车票翻过来，背面的铅笔字只剩一点淡淡的灰。"
               "「你还记得那班船吗？当时我们都没赶上。」他说。他往长椅的另一头挪了挪，给她腾了个地方。"
               "她想起那年冬天，母亲坐在柜台后打盹，膝头还摊着一本记账的簿子。"
               "过了很久，她才说自己记得。风把站牌吹得来回晃，生锈的铁钩发出刺耳的响声。"
               "她低下头，把那张已经揉皱的车票重新夹回书里。"
               "「走吧。」他说。她知道他已经猜到了。")
    assert 180 <= len(passage) < 250
    for i in range(11):
        raw = passage + "汽笛又响了一声。" * i
        result = novel_prose.paragraphs(raw)
        assert len(result.split("\n\n")) >= 2
        assert result.replace("\n", "") == raw
        assert "吗？当时" in result and "。」他说。" in result
        assert novel_prose.paragraphs(result) == result
    # No splitting an intentionally long paragraph in an otherwise paced
    # scene, an interrupted quotation or a genuine short transition.
    for text in ("她坐了下来。\n\n" + passage, "「" + passage.replace("」", ""), passage[:110]):
        assert novel_prose.paragraphs(text) == text


def test_closing_translation_in_quotes_requires_a_long_exact_final_cue():
    line = "这么多年来我一直都没有想过车站里留下来的那东西会属于我"
    quote = "她想起了那天。\n\n「" + line + "。」"
    assert novel_prose.pasted_ending(quote, iter([line, "片尾"]))
    assert not novel_prose.pasted_ending(quote, [line, "其他台词", "片尾"])
    assert not novel_prose.pasted_ending(quote, ["车站里留下来的那东西"])
    normal = line.replace("那东西", "那封信")
    assert not novel_prose.pasted_ending("「" + normal + "。」", [normal])
    assert not novel_prose.pasted_ending("「那东西给你。」", ["那东西给你"])


def test_subtext_is_not_an_instruction_to_skip_an_event():
    # Same mood, different jobs: a quiet conversation can leave its
    # implication open. An event already in the source still happens.
    assert set(novel.INTIMATE_BEATS) == set(novel.BEAT_NOTES) == set(novel.TONES)
    for tone in novel.TONES:
        plain = dict(kind="plot", pov="third", tone=tone)
        assert novel.BEAT_NOTES[tone] in novel.scene_direction(plain)
        for scene in (dict(plain, kind="nsfw"), dict(plain, _intimate=True)):
            direction = novel.scene_direction(scene)
            assert novel.INTIMATE_BEATS[tone] in direction
            assert "具体过程和结果" in direction and "暂不说破" not in direction
    assert "反复的动作一笔带过" not in novel.INTIMACY


def test_writer_and_repair_preserve_interior_voice_across_a_cut():
    previous = "她用指甲刮掉桌上的蜡，才看清底下的字。"
    for style, fixed in novel.LONG_STYLES.items():
        rows = [dict(title="留言", pov=fixed or "female", tone="climax", kind="nsfw")] * 2
        for repair in ("", novel_prose.RELAY):
            system, user = novel.prose_request(
                "关店前", style, 1, 2, pages=rows, ch_rows=rows, chapter_lines=[[], []],
                write_briefs=["看见留言", "认出了笔迹"], paces=["scene", "linger"],
                bible_block="", timeline="", continuation=previous, repair=repair,
            )
            assert previous in user and "认出了笔迹" in user
            assert "最敏锐的感受" in system and "沿着它留下的变化" in system
            assert "不能替人表示同意" in system and "原片中成年人物" in system
            assert "别用近义词照搬前文" in system and "这一次不同" in system
            assert novel.INTIMATE_BEATS["climax"] in user and "感官接管节拍" in user
            assert ("章号由编辑保管" in system) == bool(repair)


def test_editor_finds_repeated_opening_and_split_literal_without_rewriting_other_passages():
    start = "把船票压在手心里的时候，夜班车的灯已经从对面山上转过来了。"
    cue = "我再也不想回到小时候总能听见火车进站的那个车站去拿那东西了"
    first = "他" + start
    second = "售票员" + start
    close = "「我再也不想回到小时候，」她说，「总能听见火车进站的那个车站去拿那东西了。」"
    body = "她守着窗前那盏旧灯，仔细核对手中的收据。下一班车还没有到。"
    rows = {1: {"narration": first + body * 10},
            2: {"narration": second + body * 10},
            3: {"narration": body * 4 + "\n\n" + close + "\n\n门开了。"}}
    targets, notes = novel_prose.line_request(rows, [cue, "片尾"])
    assert targets == [(2, second), (3, close)]
    assert "起笔撞句" in notes and "片尾直译" in notes
    assert novel_prose.line_request(rows, ["无关原话"])[0] == [(2, second)]
    bad = {"lines": [{"idx": 1, "text": second}, {"idx": 2, "text": "前一段。\\n\\n另一段。"}]}
    novel_prose.apply_lines(rows, targets, bad)
    assert rows[2]["narration"].startswith(second) and close in rows[3]["narration"]
    fresh = "售票员已经听见晚班车转弯时那声喇叭。"
    natural = "「我不想再回车站拿那只箱子了。」她说。"
    novel_prose.apply_lines(rows, targets, {"lines": [{"idx": 2, "text": natural}, {"idx": 1, "text": fresh}]})
    assert rows[1]["narration"] == first + body * 10
    assert rows[2]["narration"] == fresh + body * 10
    assert rows[3]["narration"] == body * 4 + "\n\n" + natural + "\n\n门开了。"


def test_appended_opening_keeps_time_and_new_clause_without_copying_the_old_description():
    opener = "她登上最后一班船的时候，岸边的水面很静，远处全是雾。"
    after = "她把票根塞回口袋。" * 15
    rows = {2: {"narration": opener + after}}
    edit = opener[:-1] + "，脚下的木板还在发颤。"
    novel_prose.apply_lines(rows, [(2, opener)], {"lines": [{"idx": 1, "text": edit}]})
    assert rows[2]["narration"] == "她登上最后一班船的时候，脚下的木板还在发颤。" + after


def test_naming_the_object_preserves_its_modifier():
    scene = "她从袋子里抽出那根还带着水的东西，看了看，放在桌上。"
    rows = {1: {"narration": scene}}
    slots, _ = novel_prose.reference_request([(1, scene)])
    novel_prose.apply_references(rows, slots, {"edits": [{"idx": 1, "word": "绳子"}]})
    assert rows[1]["narration"] == "她从袋子里抽出还带着水的绳子，看了看，放在桌上。"
