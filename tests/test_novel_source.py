"""Only invented scenes. No user texts, network, private files or paid calls."""
import hashlib
import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from server.ai import novel_source as source
from server.ai.subtitles import SubtitleCue, SubtitlePlotService


def cue(n, text):
    return SubtitleCue(n, n * 1000, n * 1000 + 760, text)


def test_keep_a_dense_scene_short_replies_and_real_line_numbers():
    data = [cue(i, "不" if i == 56 else f"今天请收下第{i}封信") for i in range(1, 110)]
    first = source.chapter_cues(data, 1000, 109000, 109000)
    second = source.chapter_cues(data, 109000, 112000, None)
    assert first + second == data and len(first) == 108
    lines = source.transcript(first)
    assert "#56 不" in lines
    assert all(lines.count(f"#{c.line_no} ") == 1 for c in first)
    assert "#109 " not in lines


def test_bound_abnormal_transcripts_without_cutting_off_the_last_turn():
    cues = [cue(i, f"第{i}道题，翻到课本第{i}页。" * 4) for i in range(1, 880)]
    text = source.transcript(cues, quote_ms=412000)
    assert len(text) <= source.CAPTION_LIMIT
    assert text.index("#1 ") < text.index("#411 ") < text.index("#412 ") < text.index("#413 ") < text.index("#879 ")
    assert "（节选）" in text


def test_actual_continuity_uses_fiction_and_not_a_generated_synopsis():
    from server.ai.novel import handoff
    scene = "他站在去南方的站台上。" + "雨落下来。" * 151 + "敲窗声还没停。"
    context = handoff([{"pov": "third", "narration": scene, "handover": "虚假的落点"}])
    assert scene in context and "虚假的落点" not in context
    assert "站台" in context and "第三人称" in context


@pytest.mark.parametrize("damaged", [True, False])
def test_real_material_reaches_writer_and_a_missing_chapter_can_return_its_id(monkeypatch, damaged):
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    requests = []
    def invoke(system, user, **kw):
        if kw.get("planning"):
            assert "6-16字" in system and "2-10字章名" in system and "XX的XX" in system
            assert "只作衔接" in system and "bridge" in system and "linger" in system
            return {"story_title": "邮差最后的投递", "epigraph": "邮差站在门口等了好久。",
                    "chapters": [dict(idx=1, pov="third", tone="tension", beat_plan="犹豫", chapter_title="门口的邮差"),
                                 dict(idx=2, pov="female", tone="afterglow", beat_plan="迟疑", chapter_title="改了名字的收件人")]}
        assert "邮差前来退信" in user and "这是最后一次投递" in user
        assert "本章原节点《退信归来》" in user and "确定收件人改了名字" in user
        assert "#56 不" in user and "#104 最后一趟车" in user
        assert "4–6 段" in system and "官能" in system and "邮差最后的投递" in system
        assert "时间、地点、人物称谓和谁知道什么" in system
        assert "间接叙述" in system and "不要猜测原文" in system and "省略这句话" in system
        assert "呼应" in system and "心理反应" in system and "不要把前一幕的房间" in system
        assert not any(field in system for field in ("source_event", "witness", "book_heading", "handover"))
        requests.append(user)
        essay = "。".join(f"第{i}盏灯灭了以后，天台上的人全都离开了" for i in range(9))
        first = dict(idx=1, narration="她签署了回执，邮差站在门口等了好久。" + essay)
        second = dict(idx=2, narration="我看过那张单子，确定收件人改了名字。" + essay)
        if damaged and len(requests) == 1:
            return dict(pages=[first])
        if len(requests) > 1:
            assert "只补写第 2 章" in user and "▶ 第1章" not in user
            return second
        return dict(pages=[first, second])

    monkeypatch.setattr(svc, "_call_story_llm_json", invoke)
    cues = [cue(i, "不" if i == 56 else "最后一趟车" if i == 104 else "请进") for i in range(1, 110)]
    chapters = [
        dict(idx=3, start_ms=1000, end_ms=4000, kind="plot", title="门前", detail="签署回执。"),
        dict(idx=8, start_ms=4000, end_ms=110000, kind="nsfw", title="退信归来", detail="她确定收件人改了名字。"),
    ]
    title, epigraph, pages, ok = svc._generate_ultimate_novel("FOO", {"plot": "邮差前来退信"}, "这是最后一次投递", chapters, cues)
    assert ok and title == "邮差最后的投递" and epigraph == "邮差站在门口等了好久。"
    assert [p["title"] for p in pages] == ["门口的邮差", "改了名字的收件人"]
    assert [p["idx"] for p in pages] == [3, 8] and "改了名字" in pages[1]["narration"]
    assert len(requests) == 1 + damaged


def test_changed_translation_never_blended_into_a_different_cut(tmp_path, monkeypatch):
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    actual = "1\n00:00:01,000 --> 00:00:03,000\n请在这里等。\n"
    original = tmp_path / "sidecar.srt"
    original.write_bytes(actual.encode())
    row = {"subtitle_sha256": hashlib.sha256(actual.encode()).hexdigest(), "chapters_json": "[{}]"}
    svc.db = SimpleNamespace(user_db=lambda: nullcontext(SimpleNamespace(execute=lambda *a: SimpleNamespace(fetchone=lambda: row))))
    def selected(key, *, user_id):
        assert user_id == 7
        return [cue(1, "别的剪辑")], "0"*64, False, {}
    monkeypatch.setattr(svc, "load_cues_with_source", selected)
    monkeypatch.setattr(svc, "discover_subtitles", lambda key: [dict(path=original)])
    data = {"chapters": [{}], "updated_at": "today"}
    assert svc._story_cues("FILM", data, 7)[0].text == "请在这里等。"
    original.write_bytes(b"other")
    assert not svc._story_cues("FILM", data, 7)


def test_broken_titles_fall_back_without_manufacturing_a_summary():
    from server.ai.subtitles import _fallback_story_title, _literary_title
    assert not _literary_title("颜色", "AB-1")
    assert not _literary_title("还没说完的，", "AB-1")
    assert not _literary_title(["不是书名"], "AB-1", book=True)
    assert _literary_title("《十日之约》", "AB-1", book=True) == "十日之约"
    assert _literary_title("第2章：迟到的邮差", "AB-1") == "迟到的邮差"
    assert _fallback_story_title({}, "", [{"title": "没人敲门"}, {"title": "最后的逃走"}]) == "没人敲门"


def test_timing_conditions_survive_filler_without_turning_into_a_script():
    # The event is specified by several adjacent lines, far from the selected
    # illustration. Sampling every other line changes both its rule and result.
    fragments = ["喂", "猜到没有", "什么题啊", "一分钟以内", "你先数十下", "他就会回来",
                 "他要是回来了就是我输", "从头开始"] + list("123456789") + [
                     "再来十秒", "还有几次", "下次一定"] + list("54321") + [
                     "快了", "等一下", "不太清楚", "怎么了", "还好吗", "你听见了吗", "是车吗", "快听", "进站了"]
    cues = [cue(i, s) for i, s in enumerate(fragments, 1)]
    sample = source.writing_evidence(cues, 30000)
    assert "#4 一分钟以内 | #5 你先数十下 | #6 他就会回来 | #7 他要是回来了就是我输" in sample
    assert "#30 " in sample and "#34 进站了" in sample
    assert sample.count("#") <= 10
    short = source.writing_evidence(cues, 30000, condensed=True)
    assert "#5 你先数十下" in short and "#30 " in short and short.count("#") <= 4


def test_clue_window_never_presents_separate_turns_as_one_exchange():
    cues = [cue(i, f"第{i}段开场") for i in range(1, 8)] + [cue(8, "三秒之内"),
            cue(9, "数到二十"), cue(66, "如果他来了就开门"), cue(67, "我会等他")]
    sample = source.writing_evidence(cues, 8000)
    assert "#9 数到二十 | #66" not in sample and "#8 三秒之内" in sample
