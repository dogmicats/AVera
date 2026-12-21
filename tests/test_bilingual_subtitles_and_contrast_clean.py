"""Tests for N3: multi-line bilingual subtitle preservation (SRT/ASS/VTT) and Contrast Flip without live_cover."""

from __future__ import annotations

import json
from pathlib import Path

from server.ai.palette import PaletteService
from server.ai.subtitle_providers import cues_to_vtt
from server.ai.subtitle_translation import inspect_track
from server.ai.subtitles import compress_cues_for_llm, parse_subtitle_cues
from server.ai.vision import VisionIntelligenceService
from server.db.connection import DatabaseManager, utc_now_iso


def test_parse_subtitle_cues_and_vtt_preserve_bilingual_newlines():
    srt = (
        "1\n"
        "00:00:01,000 --> 00:00:04,000\n"
        "今天天气真好\n"
        "今日はいい天気ですね\n\n"
        "2\n"
        "00:00:05,000 --> 00:00:08,000\n"
        "我们出去走走吧\n"
        "外を散歩しましょう\n"
    )
    cues = parse_subtitle_cues(srt)
    assert len(cues) == 2
    assert cues[0].text == "今天天气真好\n今日はいい天気ですね"
    assert inspect_track(cues) == "中日混合"

    vtt = cues_to_vtt(cues)
    assert "今天天气真好\n今日はいい天気ですね" in vtt
    assert "今天天气真好 今日はいい天気ですね" not in vtt

    # LLM transcript stays single-line per cue
    llm_txt = compress_cues_for_llm(cues)
    assert "#1 今天天气真好 / 今日はいい天気ですね" in llm_txt


def test_parse_ass_cues_preserves_bilingual_newlines():
    ass = (
        "[Script Info]\nTitle: test\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:04.00,Default,,0,0,0,,{\\an2}中文第一行\\N日本語の第二行\n"
    )
    cues = parse_subtitle_cues(ass)
    assert len(cues) == 1
    assert cues[0].text == "中文第一行\n日本語の第二行"
    vtt = cues_to_vtt(cues)
    assert "中文第一行\n日本語の第二行" in vtt


def test_contrast_blindbox_never_attaches_unrelated_live_cover(tmp_path: Path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    palettes = PaletteService(db)
    vision = VisionIntelligenceService(db, palettes)

    # Create 2 valid small JPEG images of matching aspect ratio
    from PIL import Image

    front = tmp_path / "front.jpg"
    back = tmp_path / "back.jpg"
    Image.new("RGB", (300, 200), (120, 80, 90)).save(front)
    Image.new("RGB", (300, 200), (40, 20, 60)).save(back)

    now = utc_now_iso()
    with db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, actors_json, poster_path, fanart_path, extrafanart_json, created_at, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("TEST-101", "TEST-101", "Test", json.dumps(["测试演员"]), str(front), str(front), json.dumps([str(back)]), now, now),
        )

    res = vision.build_contrast_blindbox(limit=5)
    assert res["ok"] is True
    assert len(res["items"]) == 1
    item = res["items"][0]
    assert "live_cover" not in item
    assert "live_cover_wide" not in item
