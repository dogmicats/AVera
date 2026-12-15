"""Forced bad model envelopes. All content and timings are synthetic."""
import json
import re

import pytest

from server.ai import novel
from server.ai.subtitles import SubtitlePlotService


def _outline(count):
    return [{"idx": n, "chapter_title": f"渡轮{n}", "pov": "third", "tone": "atmosphere",
             "pace": "scene", "beat_plan": "到售票处交班"} for n in range(1, count + 1)]


def _source():
    return [dict(idx=n, start_ms=n * 50000, end_ms=n * 50000 + 45000, kind="plot",
                 title=f"船票{n}", detail="他装作忘了买票。" if n == 6 else f"她在第{n}个路口准备交班。")
            for n in range(1, 11)]


def _run(mistake, service=None, source=None):
    svc = service or SubtitlePlotService.__new__(SubtitlePlotService)
    rows = source or _source()
    calls = []
    progress = []

    def model(system, user, **kw):
        if kw.get("planning"):
            assert f"全书 {len(rows)} 章原始事件" in user
            return {"chapters": _outline(len(rows)), "characters": {"female": "林澄", "male": "许舟"}}
        numbers = [int(n) for n in re.findall(r"▶ 第(\d+)章", user)]
        assert numbers
        calls.append((numbers, user))
        batch = []
        for n in numbers:
            focus = re.search(f"▶ 第{n}章.*唯一视角=([^|]+)", user)[1]
            narrator = "我" if "第一人称" in focus else "她"
            prose = narrator + f"在第{n}处留下了记号。" + (
                "许舟推开玻璃窗，看了看远处的船，又将窗户掩上。报纸折了三折，留在原处。"
                "桌上的钢笔没有人动过，只有笔尖挂了一滴将落未落的墨。他等着，直到行李箱的滚轮从门外一直响到楼梯口。"
                "站在楼梯口的那个人开口了。"
            )
            batch.append(dict(idx=n, narration=prose))
        if len(calls) == 2:
            assert numbers == [4, 5, 6]
            if mistake == "missing":
                del batch[1]
            if mistake == "repeat":
                batch.append(dict(batch[1], narration="另一段冲突的正文"))
            if mistake == "relative":
                for i, item in enumerate(batch, 1):
                    item["idx"] = i
            if mistake == "zero":
                for i, item in enumerate(batch):
                    item["idx"] = i
            if mistake == "identical":
                batch.append(dict(batch[1]))
        if len(rows) in numbers and mistake == "last" and "只补写" not in user:
            return {"pages": [*batch[:-1], {"idx": 1, "narration": "错误的尾章"}]}
        if "只补写" in user:
            assert len(numbers) == 1 and "章号由编辑保管" in system
            return {"narration": batch[0]["narration"]}
        return {"pages": batch[::-1]}

    svc._call_story_llm_json = model
    _, _, pages, ok = svc._generate_ultimate_novel(
        "TEST-MARINA", {}, "", rows, [], progress=lambda a, b: progress.append((a, b)))
    assert ok and len(pages) == len(rows)
    assert len({p["pov"] for p in pages}) >= min(2, len(rows))
    assert [p["idx"] for p in pages] == [row["idx"] for row in rows]
    assert progress == [(i, len(rows)) for i in range(len(rows) + 1)]
    assert all(f"在第{i}处" in p["narration"] for i, p in enumerate(pages, 1))
    return calls


@pytest.mark.parametrize("mistake", ["missing", "repeat", "last", "relative", "zero", "identical"])
def test_only_damaged_chapter_is_repaired_with_verified_neighbors(mistake):
    calls = _run(mistake)
    repairs = [(ns, prompt) for ns, prompt in calls if "只补写" in prompt]
    if mistake in ("relative", "zero", "identical"):
        assert not repairs and len(calls) == 4
    elif mistake == "last":
        assert len(repairs) == 1 and repairs[0][0] == [10]
        assert "在第9处留下了记号" in repairs[0][1] and "下章开头已定" not in repairs[0][1]
    else:
        assert len(repairs) == 1 and repairs[0][0] == [5]
        assert "在第4处留下了记号" in repairs[0][1] and "在第6处留下了记号" in repairs[0][1]
        assert [ns for ns, _ in calls[3:]] == [[7, 8, 9], [10]]


def test_unambiguous_rows_only_and_strict_manuscript_gate():
    parts = [{"idx": "第4章"}, {"idx": 6}, {"idx": "6", "narration": "冲突"}, {"idx": "1"}, {"idx": "五"}]
    assert novel.numbered_parts(parts, 4, 6) == {4: {"idx": 4}}
    for plan in [True, False]:
        with pytest.raises(novel.IncompleteDraft):
            novel.indexed(parts, 4, 6, plan=plan)
    assert novel.numbered_parts([{"idx": 1}], 10, 10) == {}


def test_truncated_response_keeps_only_closed_chapters():
    svc = SubtitlePlotService.__new__(SubtitlePlotService)
    complete = {"idx": 4, "narration": '他抄下了“灯”，删掉了中间的 }]，又加上一个 "。”'}
    raw = '{"pages":[' + json.dumps(complete, ensure_ascii=False) + ',{"idx":5,"narration":"未写'
    class Model:
        def chat_complete(self, **kwargs):
            return {"text": raw}
    svc.llm = Model()
    event = svc._call_story_llm_json("brief", "素材", canonical_key="LOCAL", max_tokens=100)
    assert event == {"pages": [complete]}


def test_choose_first_person_from_on_stage_participant_and_never_alter_fixed_styles():
    pages = [dict(p, narration=p["detail"]) for p in _source()]
    for fixed in ["male", "female", "third", ""]:
        result = novel.resolve_outline(_outline(len(pages)), pages, fixed, {})
        if fixed:
            assert {v["pov"] for v in result.values()} == {fixed}
        else:
            assert result[6]["pov"] == "male" and "他装作忘了买票" in result[6]["beat_plan"]
            assert any(r["pov"] == "third" for r in result.values())


@pytest.mark.parametrize("count", [1, 3, 7, 10, 11, 12, 16, 18, 22, 24, 27])
def test_scene_count_is_independent_of_request_size_and_shot_duration(count):
    # Even an imported sequence with sparse IDs and adjacent same-kind beats
    # keeps its first and last scene, in particular the denouement past #24.
    source = [dict(idx=n * 5 + 3, start_ms=n * 3000, end_ms=n * 3000 + 3000, kind="plot",
                   title=f"渡口{n}", detail=f"渡口第{n}张纸条")
              for n in range(1, count + 1)]
    calls = _run("", source=source)
    assert [n for batch, _ in calls for n in batch] == list(range(1, count + 1))
    assert f"原事件（按发生顺序，保留因果）=渡口第{count}张纸条" in calls[-1][1]
    assert all("换章不等于散场" not in user for _, user in calls)  # system instruction, never a supplied event
