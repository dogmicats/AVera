"""Fictional scenes; no private prose, subtitles, models or network access."""
import re

import pytest

from server.ai import novel
from server.ai.subtitles import SubtitleCue, SubtitlePlotService


def story_beats():
    # Four short opening scenes, then several pairs with intervening changes of kind.
    result = []
    for n in range(1, 19):
        start = result[-1]["end_ms"] if result else 1000
        end = start + (1000 if n <= 4 else 61000 if n < 11 or n in [12, 13, 15, 16] else 170000)
        result.append(dict(idx=n * 2 + 1, start_ms=start, end_ms=end, kind="plot" if n <= 4 or n in (15, 16, 18) else "nsfw",
                           title=f"来信{n}", detail={4: "她没有寄出信", 15: "还剩四天", 17: "最后一天"}.get(n, f"查找地址{n}"),
                           quote_text=f"信箱里第{n}张明信片", quote_ms=start + 75))
    return result


def text(n, pov):
    first = "我" if pov != "third" else "她"
    return (f"{first}从抽屉最底层找到一张写着{n}的纸。字迹洇进纤维，连邮戳都只认得半个角。"
            "在车站等了很久。窗外的路灯也灭了，车票还被攥在手心里。\n\n"
            "车门打开，报站员念出了那个地址。站台上空空的，卖花的人收了摊，剩下几朵零落在铁轨边。"
            f"远处钟声响了{n}次。")


def write(monkeypatch, style="ultimate", mutation=""):
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    beats = story_beats()
    assert len(beats) == 18
    calls = []
    def invoke(system, user, **kw):
        calls.append((system, user))
        assert kw["canonical_key"] == "TEST-01" and kw["user_id"] == 42
        assert kw["max_tokens"] <= 4096
        if len(calls) == 1:
            chs = [dict(idx=i, chapter_title=f"章名{i}", beat_plan=f"第{i}次出发",
                        pov="male" if i % 2 else "female", tone="tension") for i in range(1, 19)]
            if mutation == "duplicate":
                chs[-1]["idx"] = 2
            if mutation == "gap":
                chs.pop(4)
            if mutation == "no_switch":
                for ch in chs:
                    ch["pov"] = "female"
            if mutation == "calendar":
                chs[1].update(chapter_title="最后一天早晨", beat_plan="今天就是最后一天了")
            return {"story_title": "雪地里的邮差", "chapters": chs[::-1]}
        numbers = list(map(int, re.findall(r"▶ 第(\d+)章", user)))
        pages = [dict(idx=i, narration=text(i, novel.LONG_STYLES[style] or ("male" if i % 2 else "female")),
                      quote="模型补写的引语", frame_lines=[1, 2, 3]) for i in numbers]
        if mutation == "prose_gap":
            pages.pop()
        if mutation == "voices":
            pages[0]["narration"] = text(1, "third")
        if mutation == "clock":
            pages[0]["narration"] = "最后一天终于到了。" + pages[0]["narration"]
        if mutation == "bad_text":
            pages[0]["narration"] = ["error"]
        if mutation == "source_index":
            pages[-1]["idx"] = beats[numbers[-1] - 1]["idx"]
        return {"pages": pages[::-1]}

    monkeypatch.setattr(svc, "_call_story_llm_json", invoke)
    cue = [SubtitleCue(n, n*99 + 1100, n*99 + 1120, f"第{n}封平信到了") for n in range(1, 24)]
    title, _, pages, done = svc._generate_ultimate_novel("TEST-01", {}, "", beats, cue, user_id=42, style=style)
    assert done and title == "雪地里的邮差"
    assert len(pages) == 18
    blocks = [list(map(int, re.findall(r"▶ 第(\d+)章", u))) for _, u in calls[1:]]
    assert [n for group in blocks for n in group] == list(range(1, 19))
    assert all(sum(novel.PACE[p][0] + 125 for p in re.findall(r" (场面|过场|重场)，", u)
                   for p in [{"场面":"scene","过场":"bridge","重场":"linger"}[p]]) <= 2670 for _, u in calls[1:])
    assert [p["idx"] for p in pages] == [b["idx"] for b in beats]
    assert [p["page"] for p in pages] == list(range(1, 19))
    assert [p["end_ms"] for p in pages] == [b["end_ms"] for b in beats]
    assert [p["start_ms"] for p in pages] == [b["start_ms"] for b in beats]
    missing = {"gap": {5}, "duplicate": {2, 18}}.get(mutation, set())
    assert [p["title"] for p in pages] == [
        beats[n - 1]["title"] if n in missing or (mutation == "calendar" and n == 2) else f"章名{n}"
        for n in range(1, 19)
    ]
    assert "她没有寄出信" in calls[0][1] and "她没有寄出信" in calls[1][1]
    assert [ns for ns, (_, u) in zip(blocks, calls[1:]) if "第23封平信到了" in u] == [ns for ns in blocks if 3 in ns]
    assert all(f"远处钟声响了{block[-1]}次" in call[1] for block, call in zip(blocks[:-1], calls[2:]))
    assert any("重场，约" in user for _, user in calls[1:])
    assert "说话人" in calls[1][0] and "近义" in calls[1][0]
    assert all("还剩四天" in u and "最后一天" in u for _, u in calls)
    for i, p in enumerate(pages, 1):
        if mutation == "no_switch":
            assert p["pov"] in {"female", "third"}
        elif i in missing:
            assert p["pov"] == "third"
        else:
            assert p["pov"] == (novel.LONG_STYLES[style] or ("male" if i % 2 else "female"))
        assert p["quote"] == f"信箱里第{i}张明信片" and p["quote_ms"] == p["start_ms"] + 75
        assert "frame_times" not in p
    return pages


@pytest.mark.parametrize("style", list(novel.LONG_STYLES))
def test_all_long_stories_have_full_context_and_fixed_voice_when_selected(monkeypatch, style):
    pages = write(monkeypatch, style)
    assert pages[0]["_reading"] == "book"


@pytest.mark.parametrize("mutation", ["gap", "duplicate", "no_switch"])
def test_recover_outline_without_dropping_facts_or_paying_for_a_second_outline(monkeypatch, mutation):
    pages = write(monkeypatch, mutation=mutation)
    assert len({p["pov"] for p in pages}) > 1
    assert all(p["narration"] == text(i, "female") for i, p in enumerate(pages, 1))


@pytest.mark.parametrize("failure", ["clock", "prose_gap", "voices", "bad_text", "source_index"])
def test_never_silently_default_or_store_a_partial_story(monkeypatch, failure):
    with pytest.raises(novel.IncompleteDraft):
        write(monkeypatch, mutation=failure)


def test_respect_later_calendar_and_quoted_dialogue(monkeypatch):
    pages = write(monkeypatch, mutation="calendar")
    assert "最后一天" not in pages[1]["title"]
    assert not novel.premature("「最后一天见。」她抬头。", 2, 9)
    assert not novel.premature("如果今天是最后一天。", 3, 9)
    assert not novel.premature("最后一天到了。", 9, 9)
    assert novel.premature("最后一天到了。", 4, 9)
    assert novel.anchor_quote("乱写", "他问：「是你吗？」", [("外面很冷", 90), ("是你吗", 123)]) == ("是你吗", 123)
    assert novel.anchor_quote("乱写", "晴天", []) is None


def test_writer_handoff_and_review_are_local_and_bounded():
    pages = [{"narration": "她看着窗外，像翻过一本没有页码的日记。", "pov": "third"},
             {"narration": "我回家了。影子像翻过一本没有页码的日记。我终于明白这一切。", "pov": "male"}]
    assert len(novel.editorial_notes(pages)) == 2
    assert "影子" in novel.handoff(pages)
    for n in range(1, 25):
        batches = novel.prose_batches(["scene", "linger", "bridge"] * (n//3) + ["scene"] * (n%3))
        assert max(b-a for a,b in batches) <= 4
        assert [x for a,b in batches for x in range(a,b)] == list(range(n))


def test_variable_pace_and_dialogue_context():
    pages = [dict(kind=k, tone=t) for k, t in [
        ("plot", "atmosphere"), ("plot", "tension"), ("nsfw", "climax"), ("plot", "afterglow"),
    ]]
    paces = novel.pacing(pages, {i+1: {"pace": p} for i, p in enumerate(
        ("scene", "bridge", "linger", "scene"))}, "ultimate")
    assert paces == ["scene", "bridge", "linger", "scene"]
    assert novel.prose_batches(paces) == [(0, 3), (3, 4)]
    assert novel.prose_batches(["linger"] * 4) == [(0, 2), (2, 4)]
    groups = novel.dialogue_clusters(list(range(100)))
    assert groups[0][0] == 0 and groups[-1][-1] == 99
    for cluster in groups:
        assert cluster == list(range(cluster[0], cluster[0] + 3))
    assert "陌生" in novel.inventory([{"narration": "她自己的声音也变得陌生起来。"}])


def test_genuine_refrain_not_repeated_paragraphs():
    para = text(1, "third").replace("\n", "")
    assert novel.stuck_in_loop("\n".join([para] * 3))
    assert novel.stuck_in_loop(para * 6)
    assert not novel.stuck_in_loop(("「回来。」\n" * 3) + text(1, "third"))


def test_numbered_source_dates_outrank_an_inventive_outline():
    anchors = [[]] * 7 + [novel.clock_marks("过去六天，还剩四天。")] + [[]] * 2
    assert anchors[7] == [("passed", 6), ("remaining", 4)]
    assert novel.time_conflict("过了6天，火车来了。", 3, anchors)
    assert novel.time_conflict("只剩三天。", 6, anchors)
    assert novel.time_conflict("还有很多，剩余十天。", 9, anchors)
    assert not novel.time_conflict("过去六天，明明还剩四天。", 8, anchors)
    assert not novel.time_conflict("「过了六天就回来」。如果只剩三天，我会回去。", 1, anchors)
    assert not novel.time_conflict("我想起还剩十二天的那个早晨。", 10, anchors)
    assert not novel.time_conflict("只剩一天。", 1, [[("remaining", 3)], [("remaining", 5)]])
    assert novel.plan_focus("他问「退了没？」她回答「早退了」", "她看见车票。") == "她看见车票。"
    assert novel.plan_focus("没有回答，下一章又见面", "") == "没有回答"
    assert novel.clock_marks("第十二天") == [("day", 12)]
    marks, _ = novel.chronology([{"detail":"过去六天，剩下四天"}])
    assert "过去六天" in marks and "剩下四天" in marks


@pytest.mark.parametrize("style", list(novel.LONG_STYLES))
def test_voice_and_register_travel_to_the_writer_and_repairs(style):
    # A plot beat and an intimate beat in the SAME call. A soft final tone
    # does not erase what was in the source. A climax label cannot add a scene.
    fixed = novel.LONG_STYLES[style]
    pages = [dict(title="相逢", kind="plot", tone="climax", pov=fixed or "male"),
             dict(title="告别", kind="nsfw", tone="afterglow", pov=fixed or "female")]
    def request(lo=0, hi=2, repair=""):
        return novel.prose_request(
            "来信", style, lo, hi, pages=pages,
            ch_rows=[{"detail": "站台上见面。"}, {"detail": "列车关上门。"}],
            chapter_lines=[[], []], write_briefs=["原事件一", "原事件二"],
            paces=["scene", "linger"], bible_block="两位成年人物", timeline="",
            continuation="接上手中那封信", repair=repair,
        )

    for system, user in (request(), request(1, 2, "上一稿对话太杂。")):
        assert system.count(novel.REGISTER[style]) == 1
        assert system.count(novel.INTIMACY) == 1
        assert "只写它之前" not in system and "那一两句" not in system
        assert "不能" in system and "同意" in system and "原片" in system
        assert "接上手中那封信" in user and "列车关上门" in user
        assert "4–6自然段" in system
        last = user.split("▶ 第2章")[1]
        assert novel.VOICES[pages[1]["pov"]] in last and "亲密" in last
        assert "原事件二" in last
    system, user = request(0, 1)
    assert novel.INTIMACY not in system
    assert "原事件二" not in user
