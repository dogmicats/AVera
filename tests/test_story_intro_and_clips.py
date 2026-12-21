"""Tests for GIGA/OP intro chapter filtering and bounded Visual Novel animated clips."""
from __future__ import annotations

from pathlib import Path

from server.ai.subtitles import (
    SubtitleCue,
    compress_cues_for_llm,
    filter_non_story_edge_chapters,
)
from server.media.live_portrait import (
    STORY_CLIP_VERSION,
    _story_clip_dest,
    generate_story_clip,
    pick_story_clip_ms,
    select_story_clip_positions,
)


def test_filter_strips_giga_opening_preview_montage_and_op():
    chapters = [
        {
            "idx": 1,
            "start_ms": 5_000,
            "end_ms": 110_000,
            "kind": "nsfw",
            "title": "开场惨叫与受辱片段",
            "detail": "高速剪辑的战败凌辱镜头",
            "quote_text": "住手！",
        },
        {
            "idx": 2,
            "start_ms": 135_000,
            "end_ms": 225_000,
            "kind": "plot",
            "title": "片头主题曲与演职员表",
            "detail": "主题曲 OP 播放，GIGA 出品字幕",
            "quote_text": "♪ 燃烧吧战士 ♪",
        },
        {
            "idx": 3,
            "start_ms": 240_000,
            "end_ms": 780_000,
            "kind": "plot",
            "title": "秘密基地巡逻",
            "detail": "女主接到总部联络，出发调查废弃工厂",
            "quote_text": "收到，立刻前往现场",
        },
        {
            "idx": 4,
            "start_ms": 790_000,
            "end_ms": 1_800_000,
            "kind": "nsfw",
            "title": "陷阱与反噬",
            "detail": "陷入敌方伏击后的正片高潮冲突",
            "quote_text": "怎么会……",
        },
        {
            "idx": 5,
            "start_ms": 1_820_000,
            "end_ms": 2_100_000,
            "kind": "plot",
            "title": "余波与撤离",
            "detail": "决战结束后的收尾",
            "quote_text": "一切结束了",
        },
        {
            "idx": 6,
            "start_ms": 2_110_000,
            "end_ms": 2_210_000,
            "kind": "plot",
            "title": "片尾曲与下期预告",
            "detail": "ED 播放并预告下一部新作",
            "quote_text": "敬请期待",
        },
    ]
    meta = {"number": "GHKO-088", "title": "GIGA 特摄女英雄战败", "studio": "GIGA", "runtime_sec": 3600}
    cleaned = filter_non_story_edge_chapters(chapters, meta=meta, re_index=True)
    assert [c["title"] for c in cleaned] == ["秘密基地巡逻", "陷阱与反噬", "余波与撤离"]
    assert [c["idx"] for c in cleaned] == [1, 2, 3]


def test_filter_strips_lyric_dominant_opening_even_with_generic_title():
    cues = [
        SubtitleCue(1, 10_000, 15_000, "♪ 在暗夜中苏醒的星光 ♪"),
        SubtitleCue(2, 16_000, 22_000, "♪ 守护城市最后的黎明 ♪"),
        SubtitleCue(3, 24_000, 30_000, "GIGA PRESENTS 監督 山田"),
        SubtitleCue(4, 140_000, 145_000, "今天早上的巡逻路线改了吗？"),
        SubtitleCue(5, 146_000, 152_000, "是的，西区出现了异常信号。"),
    ]
    chapters = [
        {"idx": 1, "start_ms": 8_000, "end_ms": 95_000, "kind": "plot", "title": "夜色序幕", "detail": "开场画面"},
        {"idx": 2, "start_ms": 135_000, "end_ms": 600_000, "kind": "plot", "title": "西区异动", "detail": "正式开始调查"},
        {"idx": 3, "start_ms": 610_000, "end_ms": 1_200_000, "kind": "nsfw", "title": "正面交锋", "detail": "冲突爆发"},
        {"idx": 4, "start_ms": 1_210_000, "end_ms": 1_800_000, "kind": "plot", "title": "收尾", "detail": "尾声"},
    ]
    cleaned = filter_non_story_edge_chapters(chapters, cues=cues, re_index=False)
    assert [c["idx"] for c in cleaned] == [2, 3, 4]


def test_filter_strips_giga_anti_piracy_psa_opening():
    chapters = [
        {
            "idx": 1,
            "start_ms": 0,
            "end_ms": 76_000,
            "kind": "plot",
            "title": "开场叮嘱",
            "detail": "演员以第一人称提醒观众通过官方渠道观看作品，勿在违法网站下载，支持正版。",
            "quote_text": "请大家一定要在官方网站支持正版哦",
        },
        {"idx": 2, "start_ms": 130_000, "end_ms": 420_000, "kind": "plot", "title": "圣女初战", "detail": "正式进入剧情"},
        {"idx": 3, "start_ms": 430_000, "end_ms": 1_200_000, "kind": "nsfw", "title": "落入陷阱", "detail": "正片高潮"},
        {"idx": 4, "start_ms": 1_210_000, "end_ms": 1_700_000, "kind": "plot", "title": "黎明撤离", "detail": "结局"},
    ]
    cleaned = filter_non_story_edge_chapters(chapters, re_index=True)
    assert [c["title"] for c in cleaned] == ["圣女初战", "落入陷阱", "黎明撤离"]


def test_filter_preserves_normal_opening_and_short_films():
    normal = [
        {"idx": 1, "start_ms": 5_000, "end_ms": 480_000, "kind": "plot", "title": "雨夜归来", "detail": "男女主在玄关寒暄"},
        {"idx": 2, "start_ms": 485_000, "end_ms": 1_200_000, "kind": "nsfw", "title": "越界时刻", "detail": "情感升温"},
        {"idx": 3, "start_ms": 1_210_000, "end_ms": 1_700_000, "kind": "plot", "title": "次日清晨", "detail": "余韵收束"},
    ]
    assert len(filter_non_story_edge_chapters(normal)) == 3

    short = [
        {"idx": 1, "start_ms": 0, "end_ms": 90_000, "kind": "intro", "title": "片头", "detail": "OP"},
        {"idx": 2, "start_ms": 95_000, "end_ms": 900_000, "kind": "plot", "title": "正片", "detail": "主剧情"},
    ]
    assert len(filter_non_story_edge_chapters(short)) == 2


def test_compress_cues_marks_early_intro_gaps():
    cues = [
        SubtitleCue(1, 5_000, 9_000, "GIGA PRESENTS"),
        SubtitleCue(2, 42_000, 46_000, "欢迎来到正式剧情"),
    ]
    out = compress_cues_for_llm(cues)
    assert "[--- 开场 00:05 ---]" in out
    assert "进入 00:42" in out


def test_select_story_clip_positions_bounded_and_spaced():
    pages_10 = [
        {"idx": i + 1, "start_ms": i * 300_000, "end_ms": (i + 1) * 300_000, "kind": "nsfw" if i in (4, 8) else "plot",
         "tone": "climax" if i == 8 else ("escalation" if i == 4 else "atmosphere")}
        for i in range(10)
    ]
    picked = sorted(select_story_clip_positions(pages_10))
    assert len(picked) == 5
    assert picked[0] == 0
    assert 4 in picked and 8 in picked
    assert all(picked[k + 1] - picked[k] >= 2 for k in range(len(picked) - 1))

    pages_16 = [
        {"idx": i + 1, "start_ms": i * 240_000, "end_ms": (i + 1) * 240_000,
         "kind": "nsfw" if i in (6, 11, 14) else "plot",
         "tone": "climax" if i in (11, 14) else ("escalation" if i == 6 else "atmosphere")}
        for i in range(16)
    ]
    picked_16 = sorted(select_story_clip_positions(pages_16))
    assert 6 <= len(picked_16) <= 8
    assert picked_16[0] == 0
    assert 14 in picked_16
    assert all(picked_16[k + 1] - picked_16[k] >= 2 for k in range(len(picked_16) - 1))

    pages_4 = [{"idx": i + 1, "start_ms": i * 200_000, "end_ms": (i + 1) * 200_000, "kind": "plot"} for i in range(4)]
    picked_4 = sorted(select_story_clip_positions(pages_4))
    assert len(picked_4) == 2
    assert picked_4[1] - picked_4[0] >= 2

    assert len(select_story_clip_positions(pages_4[:2])) == 1
    assert select_story_clip_positions([]) == set()


def test_pick_story_clip_ms_prefers_quote_moment():
    pg = {"start_ms": 60_000, "end_ms": 180_000, "quote_ms": 95_000}
    assert pick_story_clip_ms(pg, (65_000, 110_000, 150_000), duration_sec=600) == 94_500
    # Out-of-range quote_ms falls back cleanly to hero frame slot
    bad_pg = {"start_ms": 60_000, "end_ms": 180_000, "quote_ms": 250_000}
    assert pick_story_clip_ms(bad_pg, (65_000, 110_000, 150_000), duration_sec=600) == 65_000
    # Missing quote_ms uses hero frame slot
    no_q = {"start_ms": 60_000, "end_ms": 180_000}
    assert pick_story_clip_ms(no_q, (65_000, 110_000, 150_000), duration_sec=600) == 65_000


def test_story_clips_respect_bounds_and_bad_legacy_timestamps():
    pg = {"start_ms": 60_000, "end_ms": 180_000}
    for quote in (59_999, 179_000, "unknown", {}, float("inf")):
        assert pick_story_clip_ms(dict(pg, quote_ms=quote), (65_000,)) == 65_000
    assert pick_story_clip_ms(dict(pg, quote_ms=95_000), (65_000,), 97) == 65_000
    pages = [dict(pg, quote_ms="old", start_ms="?", end_ms={})] * 4
    assert len(select_story_clip_positions(pages, max_clips=1)) == 1
    assert select_story_clip_positions(pages)


def test_generate_story_clip_cache_and_guards(tmp_path: Path, monkeypatch):
    # Cache hit returns immediately without touching DB or ffmpeg
    cached_dest = _story_clip_dest(tmp_path, 42, 12000)
    cached_dest.parent.mkdir(parents=True, exist_ok=True)
    cached_dest.write_bytes(b"RIFF" + b"0" * 5000)
    res_hit = generate_story_clip(None, tmp_path, 42, 12000)
    assert res_hit["ok"] is True
    assert res_hit["cached"] is True
    assert f"_v{STORY_CLIP_VERSION}.webp" in res_hit["path"]

    # Cloud / missing local video fails closed cleanly
    monkeypatch.setattr("server.media.live_portrait.resolve_local_item_video", lambda *a, **kw: None)
    res_cloud = generate_story_clip(object(), tmp_path, 99, 5000)
    assert res_cloud["ok"] is False
    assert res_cloud["reason"] == "cloud_skip"

    # Busy heavy ffmpeg fails non-blocking
    fake_vid = tmp_path / "local.mp4"
    fake_vid.write_bytes(b"0" * 1024)
    monkeypatch.setattr("server.media.live_portrait.resolve_local_item_video", lambda *a, **kw: (1, fake_vid, 1200))
    monkeypatch.setattr("server.media.live_portrait.is_heavy_ffmpeg_busy", lambda: True)
    res_busy = generate_story_clip(object(), tmp_path, 99, 5000)
    assert res_busy["ok"] is False
    assert res_busy["reason"] == "busy"
