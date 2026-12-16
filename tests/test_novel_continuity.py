"""Regression scenes written for this test. No user prose, metadata or network."""
import json
import re
from types import SimpleNamespace

from server.ai import novel, novel_prose as prose
from server.ai.subtitles import SubtitlePlotService


def test_a_scene_can_have_many_short_dialogue_paragraphs():
    scene = "\n\n".join(
        f"邮车开走以后，她还在数第{i}摞信。每翻一封，她就把手里的铅笔在桌边磕一下。"
        "\n\n「还有吗？」\n\n「等等。」"
        for i in range(1, 7)
    )
    assert prose.paragraphs(scene) == scene
    assert not prose.problem(scene)
    broken = "\n\n".join(f"「来吗？」他看了第{i}次表。" for i in range(15))
    assert prose.problem(broken) == prose.FRAGMENTS
    assert prose.problem("\n".join(f"「只剩第{i}张车票。」" for i in range(20))) == prose.SCRIPT


def test_missing_paragraphs_split_only_after_complete_narrative_sentences():
    raw = "".join(f"车开过第{i}座桥。「会停吗？还要多久？」她问。车窗上那点雾又凝了起来。" for i in range(13))
    result = prose.paragraphs(raw)
    assert result.replace("\n", "") == raw
    assert 2 <= len(result.split("\n\n")) <= 6
    assert all(part.endswith("。") and part.count("「") == part.count("」") for part in result.split("\n\n"))
    assert prose.paragraphs(result) == result
    assert prose.paragraphs("「" + raw.replace("」", "")) == "「" + raw.replace("」", "")
    assert prose.paragraphs(raw[:80]) == raw[:80]


def test_actual_ending_copy_distinguished_from_a_motif_or_a_line_of_dialogue():
    lead = "她数着雨点，邮车在门外按了一声喇叭。" * 20
    end = "她把剩下的邮票倒扣在桌角，等到那辆车的尾灯消失才抽出最底下的一张。"
    assert prose.copied_close(lead + end, ["上一次。" + end])
    assert not prose.copied_close(lead + "「" + end + "」", ["「" + end + "」"])
    assert not prose.copied_close(lead + "她把剩下的邮票倒扣在桌角。这一次她没有等。", [end])


def test_real_writer_json_keeps_zero_and_never_guesses_a_missing_middle():
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    def read(raw, **kwargs):
        svc.llm = SimpleNamespace(chat_complete=lambda **_: {"text": raw})
        return svc._call_story_llm_json("作者", "车站", canonical_key="TEST", max_tokens=600, **kwargs)
    data = [{"idx": 0, "narration": "门开了。\n\n她等着。"}, {"idx": 1, "narration": "没人进来。"}]
    raw = json.dumps(data, ensure_ascii=False).replace("\\n", "\n")
    result = read(raw)
    assert result["pages"] == data
    assert novel.numbered_parts(result["pages"], 4, 5)[4]["narration"] == data[0]["narration"]
    assert read(raw, planning=True)["chapters"][0]["idx"] == 0
    result = read('[{"idx":1},{"narration":"不知道是第几章"},{"idx":3}]')
    assert set(novel.numbered_parts(result["pages"], 1, 3)) == {1, 3}
    assert read('[{"narration":"短篇"}]', short_form=True)["pages"][0]["idx"] == 1


def test_planned_voice_and_actual_previous_prose_reach_repair():
    first = "经理去追末班车了。"
    previous = "我把售票窗重新推开了一半。" + "门外有个孩子在等人。" * 10 + "火车走了，还没见他要等的人。"
    link = novel.handoff([dict(pov="third", narration=first), dict(pov="male", narration=previous)])
    assert previous in link and link.count("火车走了，还没见他要等的人。") == 1
    assert "人物各自的用词" in novel.plan_prompt("ultimate", 4)
    page = dict(title="站台", kind="plot", tone="tension", pov="female")
    system, user = novel.prose_request(
        "回程", "ultimate", 2, 3, pages=[page] * 4, ch_rows=[{}] * 4, chapter_lines=[[]] * 4,
        write_briefs=["等车"] * 4, paces=["scene"] * 4, bible_block="邮局", timeline="",
        continuation=link, repair=prose.ECHO, following="车票还在。",
    )
    assert novel.BEAT_NOTES["tension"] in user
    assert previous in user and "车票还在。" in user and prose.ECHO in user
    assert "章末不必有金句" in system and "说话人" in system
    assert "章号由编辑保管" in system and "idx 固定" not in user



def test_register_is_a_book_choice_not_a_scene_flag():
    from server.ai import chapter_voice
    for style in novel.LONG_STYLES:
        for prompt in (novel.plan_prompt(style, 5), novel.prose_prompt("雨天", 0, 1, 5, style)):
            assert novel.REGISTER[style] in prompt and "性暗示" in prompt
            assert "身体反应不能替人表示同意" in prompt
    assert novel.REGISTER["light_novel"] != novel.REGISTER["erotica"]
    page = {"kind": "plot", "title": "来电", "narration": "两人正在亲热，电话响了。", "pov": "third"}
    prompt, _ = chapter_voice.prompts([page], [page], 1, "female", "ultimate")
    assert novel.BOOK_VOICE in prompt and novel.INTIMACY in prompt


def test_mixed_scene_keeps_reader_kind_and_full_writer_guidance():
    from server.ai import novel_source
    assert novel_source.mixed_event("两人有了亲密接触，听见有人敲门。")
    assert not novel_source.mixed_event("两人谈论性行为。她拒绝发生关系。")
    assert not novel_source.mixed_event("他认为报道正在侵犯隐私。")
    assert not novel_source.mixed_event("电话响了。")
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    def write(system, user, **kwargs):
        if kwargs.get("planning"):
            assert "剧情与亲密正戏并行" in user
            return {"chapters": [dict(idx=i, tone="atmosphere", pace="bridge") for i in range(1, 4)]}
        numbers = [int(n) for n in re.findall(r"▶ 第(\d+)章", user)]
        assert novel.BOOK_VOICE in system
        assert (novel.INTIMACY in system) == (2 in numbers)
        if 2 in numbers:
            segment = user.split("▶ 第2章")[1].split("▶ 第3章")[0]
            assert "本章亲密正戏" in segment and "过场，约" not in segment
        return {"pages": [dict(idx=i, narration="她" + "".join(
            f"第{n}个路口，坐在第{i}排的乘客朝窗外看了一眼。" for n in range(7)
        )) for i in numbers]}
    svc._call_story_llm_json = write
    source = [dict(idx=i * 2, start_ms=i*10000, end_ms=i*10000+5000, kind="plot", detail=t)
              for i, t in enumerate(["上车。", "两人正在亲热时，电话响了。", "她下车了。"], 1)]
    _, _, pages, done = svc._generate_ultimate_novel("A", {}, "", source, [], style="light_novel")
    assert done and [p["idx"] for p in pages] == [2, 4, 6]
    assert all(p["kind"] == "plot" and "_intimate" not in p for p in pages)


def test_keep_actor_of_prior_choice_and_signal_adjacent_exchange():
    from server.ai.subtitles import SubtitleCue
    choice = "她提起笔来，在纸上签下自己的名字。" + "门外传来了阵阵脚步声。" * 6
    context = novel.handoff([{"pov": "third", "narration": "前文。\n\n" + choice},
                             {"pov": "male", "narration": "我还在等。"}])
    assert choice in context
    rows = [dict(kind="plot", title="来信", pov="third", tone="tension")] * 2
    for gap, joined in [(4500, True), (80000, False)]:
        _, prompt = novel.prose_request(
            "来信", "light_novel", 1, 2, pages=rows, ch_rows=rows,
            chapter_lines=[[SubtitleCue(1, 1500, 2300, "我先走了")],
                           [SubtitleCue(2, gap, gap + 100, "再等一下")]],
            write_briefs=["出站", "停步"], paces=["scene", "scene"],
            bible_block="", timeline="", continuation=context,
        )
        assert ("章界 1→2" in prompt) == joined
        assert "#1 我先走了" not in prompt and "#2 再等一下" in prompt


def test_pasted_final_narration_and_failed_polish_do_not_lose_the_book():
    from server.ai.subtitles import SubtitleCue
    lines = ["放在车站值班室抽屉里那封没有收件人的信一直等着他来取", "第二天早班车开走的时候我终于把信交给了他"]
    tail = "。".join(lines) + "。"
    assert prose.pasted_ending(tail, lines)
    assert not prose.pasted_ending("「" + tail + "」", lines)
    assert not prose.pasted_ending(tail, lines[::-1])
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    calls = []
    def reply(system, user, **kw):
        calls.append(user)
        if kw.get("planning"):
            return {"chapters": [{"idx": 1, "pov": "female"}]}
        if len(calls) == 2:
            return {"pages": [{"narration": tail}]}
        assert prose.LITERAL in user
        return {"pages": []}
    svc._call_story_llm_json = reply
    _, _, pages, done = svc._generate_ultimate_novel(
        "A", {}, "", [dict(idx=5, start_ms=100, end_ms=10000, detail="交信。")],
        [SubtitleCue(i, i * 1000, i * 1000 + 500, line) for i, line in enumerate(lines, 1)],
    )
    assert len(calls) == 3 and done and pages[0]["narration"] == tail



def test_marked_pages_never_guess_neighbours_or_repair_broken_quotes_as_json():
    raw = (
        '<<<CHAPTER_8>>>\n信上写着 "回家"。\n\n她笑了。\n<<<END_8>>>\n'
        '<<<CHAPTER_9>>>缺最后一段。\n'
        '<<<CHAPTER_10>>>门开了。<<<END_10>>>\n'
        '<<<CHAPTER_11>>>错位。<<<END_12>>>'
    )
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    svc.llm = SimpleNamespace(chat_complete=lambda **_: {"text": raw})
    result = svc._call_story_llm_json("作者", "素材", canonical_key="TEST", max_tokens=600)
    assert result["_marked"]
    assert result["pages"] == [
        {"idx": 8, "narration": '信上写着 "回家"。\n\n她笑了。'},
        {"idx": 10, "narration": "门开了。"},
    ]
    duplicate = raw + '<<<CHAPTER_10>>>门没开。<<<END_10>>>'
    kept = novel.numbered_parts(novel.marked_pages(duplicate), 8, 11, absolute=True)
    assert set(kept) == {8}
    assert not novel.numbered_parts([{"idx": 1}, {"idx": 2}], 8, 9, absolute=True)


def test_echo_can_span_dialogue_but_not_just_a_repeated_line():
    tail = "她把票据放回抽屉，伸手把锁扣按到底，回过头来说，「明天来吧。」他看她一眼，把自己的伞留在了邮局门后。"
    lead = "门外有雨声。" * 60
    assert prose.copied_close(lead + tail, [tail])
    quote = "「" + "今晚赶不上最后一班车了，" * 6 + "明天来吧。」"
    assert not prose.copied_close(lead + quote, [quote])



def test_plain_repair_is_restricted_to_one_complete_unambiguous_chapter():
    body = "雨歇了。她等的人没有来。她把车票放在口袋里，顺着路往回走。" + (
        "路两旁的商店都关了门。一辆邮车停在拐角处，车窗里映出她的脸。"
        "她走近了看，前排空着，正要转身，后门却开了。有人把一封信递了出来。"
        "信封上的收件人一栏空着，她认得那个歪歪扭扭的邮戳。"
    )
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    def read(text, single=True, truncated=False, planning=False):
        svc.llm = SimpleNamespace(chat_complete=lambda **_: {"text": text, "truncated": truncated})
        return svc._call_story_llm_json("小说", "资料", canonical_key="A", max_tokens=4096,
                                        single_prose=single, planning=planning)
    assert read(body) == {"narration": body}
    assert not read(body, single=False)
    assert not read(body, planning=True)
    assert not read(body, truncated=True)
    for malformed in (body[:-1], "第3章\n" + body, "抱歉，我无法继续撰写。" + body,
                      '{"narration": "' + body, "说明：" + body):
        assert not read(malformed)


def test_partial_marked_response_plus_plain_repair_uses_only_the_missing_slot():
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    def prose_for(n):
        return "".join(f"她把第{i}封信放回第{n}个抽屉，想了想，又拉开来看。" for i in range(1, 8))
    calls = []
    def writer(**kw):
        calls.append(kw)
        if len(calls) == 1:
            return {"text": '{"chapters":[{"idx":1},{"idx":2}]}'}
        if len(calls) == 2:
            return {"text": "<<<CHAPTER_1>>>" + prose_for(1) + "<<<END_1>>>\n<<<CHAPTER_2>>>还没写完"}
        assert "只补写第 2 章" in kw["user_prompt"]
        return {"text": prose_for(2)}
    svc.llm = SimpleNamespace(chat_complete=writer)
    _, _, pages, done = svc._generate_ultimate_novel(
        "BOOK", {}, "", [dict(idx=n, detail="退回旧信。") for n in (4, 7)], [], style="light_novel")
    assert done and len(calls) == 3
    assert [p["idx"] for p in pages] == [4, 7]
    assert [p["narration"] for p in pages] == [prose_for(1), prose_for(2)]



def test_confirmed_stop_recovers_last_mark_only_and_never_a_cut_response():
    story = "".join(f"窗外的第{i}盏灯熄灭了。她把票根折起来，收好。" for i in range(1, 8))
    raw = "<<<CHAPTER_1>>>中断\n<<<CHAPTER_2>>>也中断\n<<<CHAPTER_3>>>" + story
    assert novel.marked_pages(raw) == []
    assert novel.marked_pages(raw, normal_stop=True) == [{"idx": 3, "narration": story}]
    assert not novel.marked_pages(raw[:-1], normal_stop=True)
    assert not novel.marked_pages(raw + "<<<END_4>>>", normal_stop=True)
    assert not novel.marked_pages(raw.replace(story, "抱歉，我无法继续撰写。" + story), normal_stop=True)


def test_multiple_broken_slots_use_single_repairs_and_leave_existing_text_in_place():
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    calls = []
    def passage(n):
        return "".join(f"她捡起第{i}张票据，在第{n}班车的名单上找到了自己的名字。" for i in range(1, 6))
    def generate(**kw):
        prompt = kw["user_prompt"]
        calls.append(prompt)
        if kw["task_type"] == "story_plan":
            return {"text": json.dumps({"chapters": [dict(idx=i) for i in range(1, 4)]})}
        if len(calls) == 2:
            return {"text": "<<<CHAPTER_1>>>没有结尾<<<CHAPTER_2>>>仍未完成<<<CHAPTER_3>>>"
                            + passage(3) + "<<<END_3>>>"}
        slot = len(calls) - 2
        assert f"只补写第 {slot} 章" in prompt
        if slot == 2:
            assert passage(1) in prompt and passage(3) in prompt
        return {"text": passage(slot)}
    svc.llm = SimpleNamespace(chat_complete=generate)
    _, _, pages, ok = svc._generate_ultimate_novel(
        "DEMO", {}, "", [dict(idx=n, detail="找到自己的名字。") for n in (1, 4, 7)], [], style="light_novel",
    )
    assert ok and len(calls) == 4
    assert [p["narration"] for p in pages] == [passage(n) for n in range(1, 4)]


def test_long_block_inside_other_paragraphs_keeps_every_word_and_original_breaks():
    body = "".join(f"雨声里响起第{i}次汽笛。「最后一班吗？」她把手里的票攥紧了。" for i in range(34))
    text = "天黑了。\n\n" + body + "\n\n没人回答。"
    result = prose.paragraphs(text)
    assert result.startswith("天黑了。\n\n") and result.endswith("\n\n没人回答。")
    assert result.replace("\n", "") == text.replace("\n", "")
    assert max(map(len, result.split("\n\n"))) < 360
    assert result == prose.paragraphs(result)



def test_long_complete_scene_is_not_a_truncated_answer():
    body = "「抱歉。」她说。" + "".join(
        f"她核对第{i}张车票，车站的钟走得很慢。她换了一支铅笔，把那个名字圈了起来。"
        for i in range(55)
    )
    assert 1800 < len(body) < prose.MAX_CHAPTER_CHARS
    assert prose.standalone(body)
    assert not prose.standalone(body * 2)
    assert not prose.standalone(body[:-1])
    assert not novel.stuck_in_loop(body)


def test_long_dialogue_with_only_quoted_sentence_ends_and_translated_coda():
    text = "".join(f"他又把第{i}封信放上桌子，低声说：「这封也是你的。」" for i in range(24))
    result = prose.paragraphs(text)
    assert result.replace("\n", "") == text and "\n\n" in result
    assert all(p.count("「") == p.count("」") for p in result.split("\n\n"))
    lines = ["等到钟楼里最后一声钟响过以后站台上的人都已经走光了", "我原本以为他不会再回来找我了"]
    assert prose.pasted_ending(lines[0] + "。我以为他不会再回来找我了。", lines)
    assert not prose.pasted_ending(lines[0] + "。她没有看表。", lines)
    assert prose.pasted_ending(lines[0][:-2] + "远了。后来他不会再回来找我了。", lines)


def test_pronoun_substitution_does_not_disguise_a_copied_ending():
    first = "我在厨房里收拾碗筷，听见门口的自行车响了两声，等我追到楼下，巷子里只剩一地落叶。"
    assert prose.copied_close("窗子开着。" * 70 + first.replace("我", "她"), [first])


def test_copy_edit_is_limited_to_the_final_paragraph():
    text = "她把最后一张车票从箱底翻出来。\n\n柜台已经关门。"
    assert prose.closing_patch(text, "柜台里的灯灭了。") == "她把最后一张车票从箱底翻出来。\n\n柜台里的灯灭了。"
    for invalid in ("", None, "另一个开场。\n\n再添一幕。", text, "她把最后一张车票从箱底翻出来。"):
        assert not prose.closing_patch(text, invalid)


def test_close_can_echo_existing_context_but_cannot_replace_it():
    prior = "她把车票翻过来，在背面看到一行小字。她知道是谁写的。"
    body = "车站里。" + prior + "\n\n她想起了从前的事。"
    new = "她把票又翻了过去。"
    assert prose.closing_patch(body, prior + "\n\n" + new) == "车站里。" + prior + "\n\n" + new
    assert not prose.closing_patch(body, "她看了一眼窗外，那里没有人在等她。" + "\n\n" + new)


def test_only_remove_standalone_front_matter_echo_never_a_line_of_dialogue():
    motto = "她在河的这头，等一艘不再靠岸的船。"
    first = motto.replace("她", "我")
    rest = "雨停以后，邮车又来了。" * 12
    assert prose.without_epigraph(first + "\n\n" + rest, motto, "female") == rest
    for other in ("「" + first + "」", first + "雨没有停。", "她还在岸边。"):
        text = other + "\n\n" + rest
        assert prose.without_epigraph(text, motto, "female") == text
    assert prose.without_epigraph(first, motto, "female") == first
