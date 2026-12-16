"""Regression fixtures for the long-form writer. No film text or model calls."""
import json
import re

import pytest

from server.ai import novel, novel_prose as prose, novel_source as source
from server.ai.subtitles import SubtitleCue, SubtitlePlotService


def _cue(i, text):
    return SubtitleCue(i, 1000 * i, 1000 * i + 700, text)


def _passage(n):
    return (
        f"他在收据上找到第{n}次投递的日子。纸角有一道新折痕，恰好折去了年份。"
        "他将折痕抚平，才发现那行字是自己写的。\n\n"
        "送信的人还在台阶下等着。早上最后一班船已经开过，邮差竟然不急。"
        "他伸手去拿笔，指尖擦到压在收据底下的那封信，又慢慢把手收了回来。\n\n"
        "「等一等。」他说。\n\n"
        "他把收据翻到背面，找了一处空白，把那个日子重新写了一遍。这回写上了年。"
    )


def _relay():
    return "\n\n".join(
        f"我说这里一共还有第{n}封信要寄。他说邮筒明天才会开。我问赶不赶得上夜航，他说今晚没有夜航。"
        for n in range(1, 7)
    )


def _script():
    return "\n".join(f"「请把第{n}封信交给我。」" for n in range(1, 36))


def test_distinguish_three_faults_and_good_fiction():
    assert prose.problem(_relay()) == prose.RELAY
    assert prose.problem(_script()) == prose.SCRIPT
    assert prose.problem(_passage(3)) == ""
    assert prose.paragraphs(_passage(3)) == _passage(3)
    # A genuine back-and-forth and a repeated refrain survive untouched.
    talk = "「为什么？」\n\n「信被退回来了。」\n\n「谁退的？」\n\n他摇了摇头。"
    assert prose.paragraphs(talk) == talk and not prose.problem(talk)
    refrain = "他在每一张纸上都写着「错过了最后一班车」。" * 7
    assert not prose.problem(refrain, ["错过了最后一班车"] * 100)
    assert not prose.problem(("他说不出话，只能在心里问自己。他说服不了她。" * 6))
    assert prose.problem("他低头。\n\n" + "「他说不急，我说好。」" * 4 + "\n\n他把信递了过去。") == ""


def test_sequential_copy_caught_even_without_speaker_labels_or_quotes():
    cues = [f"我在车站等了第{i}个晚上" for i in range(9)]
    assert prose.problem("。".join(cues) + "。", cues) == prose.SCRIPT
    assert not prose.problem(_passage(4) + cues[0], cues)
    assert not prose.problem(_passage(4), ["我", "你", "他", "邮差", "等一等"] * 24)


def test_keep_explicit_paragraphs_and_fix_soft_wraps_without_joining_speakers():
    words = [f"第{i}张船票也留在了柜台上。" for i in range(24)]
    for sep in ("\n", "\n\n", "\r\n"):
        outcome = prose.paragraphs(sep.join(words))
        assert outcome.replace("\n", "") == "".join(words)
        assert 2 <= len(outcome.split("\n\n")) <= 6
        assert prose.paragraphs(outcome) == outcome
    shape = "【旁白】她站住了。\n鞋跟陷进了泥里。\n\n等他转过来，\n她已经走了。"
    assert prose.paragraphs(shape) == "她站住了。鞋跟陷进了泥里。\n\n等他转过来，她已经走了。"
    assert prose.paragraphs(_script()).count("\n\n") == 34
    assert not prose.problem("船开了。")
    assert not prose.problem("去吗？\n\n她点头。\n\n他转身上了船。")


def test_excerpt_keeps_turns_and_full_timing_without_exposing_a_long_script():
    cues = [_cue(i, f"车站的第{i}班车已经走了。") for i in range(1, 101)]
    cues[40] = _cue(41, "不")
    out = source.writing_evidence(cues, 79000)
    ids = list(map(int, re.findall(r"#(\d+) ", out)))
    assert 0 < len(ids) <= 10 and ids == sorted(set(ids))
    assert {40, 41, 42, 78, 79, 80, 100} <= set(ids)
    assert "#41 不" in out and " … " in out
    assert len(cues) == 100 and "#60 " in source.transcript(cues)
    assert 0 < source.writing_evidence(cues, 79000, condensed=True).count("#") <= 4
    assert source.writing_evidence([_cue(i, "开门") for i in range(25)])
    assert not source.writing_evidence([])
    assert "#52 来" in source.writing_evidence([_cue(52, "来")])


@pytest.mark.parametrize("flaw,reason", [(_relay, prose.RELAY), (_script, prose.SCRIPT)])
def test_repair_only_the_broken_scene_and_continue_from_the_corrected_draft(flaw, reason):
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    rows = [dict(idx=i*3, start_ms=100000*i, end_ms=100000*i+97500,
                 kind="plot", title=f"邮差{i}", detail=f"他第{i}次在收据上补全年份。") for i in range(1, 5)]
    cues = [_cue(i, f"第{i}封信交给邮差了。") for i in range(100, 495)]
    calls = []

    def writer(system, user, **kwargs):
        if kwargs.get("planning"):
            return {"chapters": [dict(idx=n, pov="third", chapter_title=f"以信为凭{n}") for n in range(1, 5)]}
        ids = [int(x) for x in re.findall(r"▶ 第(\d+)章", user)]
        calls.append(ids)
        assert "frame_lines" not in system and '"quote"' not in system
        assert "4–6自然段" in system and "时间、地点" in system
        assert user.endswith(novel.FINAL_INSTRUCTION)
        assert user.index("参考片段") < user.index("▶ 第")
        assert len(re.findall(r"#\d+ ", user)) <= 10 * len(ids)
        assert flaw() not in user
        if ids == [2]:
            assert reason in user and _passage(1) in user and _passage(3)[:25] in user
            assert len(re.findall(r"#\d+ ", user)) <= 4
            return {"narration": _passage(2)}
        if ids == [4]:
            assert _passage(3) in user
        return {"pages": [{"idx": n, "narration": flaw() if n == 2 else _passage(n)} for n in ids]}

    svc._call_story_llm_json = writer
    *_, pages, done = svc._generate_ultimate_novel("TEST", {}, "", rows, cues, style="light_novel")
    assert done and calls == [[1, 2, 3], [2], [4]]
    assert [p["narration"] for p in pages] == [_passage(i) for i in range(1, 5)]
    assert [p["idx"] for p in pages] == [3, 6, 9, 12]


def test_do_not_accept_a_second_script_or_loop_billable_calls():
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    seen = []

    def writer(system, user, **kwargs):
        if kwargs.get("planning"):
            return {"chapters": [dict(idx=1, pov="third", chapter_title="邮差的信")] }
        seen.append(1)
        return {"pages": [dict(idx=1, narration=_script())]}

    svc._call_story_llm_json = writer
    with pytest.raises(novel.IncompleteDraft):
        svc._generate_ultimate_novel("TEST", {}, "", [dict(idx=1, title="邮局", detail="他来看信。")], [])
    assert seen == [1, 1]


def test_regular_output_remains_the_single_string_used_by_all_clients():
    shape = json.dumps({"narration": novel.PROSE_FORMAT}, ensure_ascii=False)
    assert r"\n\n" in shape and r"\\n\\n" not in shape
    assert novel.prose_prompt("信", 0, 1, 1, "ultimate").count("4–6 段") == 1


def test_stop_at_the_final_event_without_requiring_a_verbatim_ending():
    closure = "船刚离岸，身后的码头已渐渐退入雾中。她的手还搭在栏杆上。"
    tail = "晚些时候她走到邮局门前，拿起桌面上的一张新票，又打开手提箱，取出照片放在柜台上，向等候她的人笑了笑。"
    before = _passage(1) + "\n\n" + closure
    assert not prose.extra_ending(before, "她乘船离开。")
    assert prose.extra_ending(before + "\n\n" + tail, "她乘船离开。")
    assert not prose.extra_ending(before + "\n\n" + tail, "下船后她去邮局，桌面有票，手提箱里有照片。")
    assert not prose.extra_ending(before + "\n\n「" + tail + "」", "她乘船离开。")
    assert not prose.extra_ending(before + "\n\n她走到船头。" + closure, "她乘船离开。")


def test_illustration_uses_real_cues_including_ones_not_selected_by_the_writer():
    cues = [_cue(i, f"第{i}封信") for i in range(1, 101)]
    times = source.illustration_times(cues, 0, 100000, 46000)
    assert times == [17000, 46000, 83000]
    assert all(t in {c.start_ms for c in cues} for t in times)
    assert not source.illustration_times(cues, 0, 6000)
    assert not source.illustration_times([], 0, 10000)
    assert not source.illustration_times(cues[:2], 0, 300000)


def test_extra_scene_revises_the_last_chapter_alone():
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    ending = "她在桥头挥别送信的人。"
    rows = [dict(idx=3, title="归途", detail="他还在等她。"),
            dict(idx=7, title="桥头", detail=ending, start_ms=100000)]
    calls = []

    def writer(system, user, **kwargs):
        if kwargs.get("planning"):
            return {"chapters": [dict(idx=i, pov="third", chapter_title=f"风中的信{i}") for i in (1, 2)]}
        assert user.rfind(ending) > user.rfind("▶ 第")
        calls.append(1)
        if len(calls) == 1:
            bad = _passage(2) + "\n\n过了一会儿她走进车站，拿起桌上的信，坐上客车，推开窗子。风把信里那张照片卷出了窗外。"
            return {"pages": [dict(idx=1, narration=_passage(1)), dict(idx=2, narration=bad)]}
        assert prose.CODA in user and "只补写第 2 章" in user and "客车" not in user
        return {"narration": _passage(2)}

    svc._call_story_llm_json = writer
    *_, pages, done = svc._generate_ultimate_novel("TEST", {}, "", rows, [], style="light_novel")
    assert done and len(calls) == 2 and pages[-1]["narration"] == _passage(2)


def test_double_escape_and_per_line_labels_cannot_hide_a_script():
    text = "她等着。\\n\\n雨落了下来。"
    assert prose.paragraphs(text) == "她等着。\n\n雨落了下来。"
    raw = "女主：车还在吗？\n男主：不知道。\n" * 5
    assert prose.problem(prose.paragraphs(raw), raw=raw) == prose.SCRIPT
