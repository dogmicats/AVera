"""Tests for N4: comic_3d local parsing, container tags, smart multi-frame fallback cover & cover_polish wiring."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

from PIL import Image, ImageDraw

from server.ai.llm_core import LLMCore
from server.ai.palette import PaletteService
from server.ai.subtitles import SubtitlePlotService
from server.ai.vision import VisionIntelligenceService
from server.caretaker.service import CaretakerService
from server.config import ProxyRouter
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.local_metadata import LOCAL_TYPES, parse_local_metadata
from server.domains.media_experience import MediaExperienceDomainService
from server.scraper.quality import QualityVersionManager
from server.scraper.rule_packs import RulePackManager
from server.scraper.translator import MetadataTranslator


def test_comic_3d_included_in_local_types_and_parses_studio_series():
    assert "comic_3d" in LOCAL_TYPES
    meta = parse_local_metadata(
        "/media/short_drama/都市短剧合集/【星辰3D工作室】第03集 夜雨重逢.mp4",
        "/media/short_drama",
        "comic_3d",
        probe_container=False,
    )
    assert meta["studio"] == "星辰3D工作室"
    assert meta["series"] == "都市短剧合集"
    assert "夜雨重逢" in meta["title"]


def test_score_cover_frame_prefers_sharp_scene_over_black_frame(tmp_path: Path):
    black = tmp_path / "black.jpg"
    Image.new("RGB", (320, 180), (4, 4, 4)).save(black)

    sharp = tmp_path / "sharp.jpg"
    im = Image.new("RGB", (320, 180), (110, 120, 130))
    draw = ImageDraw.Draw(im)
    for x in range(10, 310, 18):
        draw.rectangle([x, 20, x + 10, 160], fill=(220, 160, 140), outline=(25, 25, 30))
    im.save(sharp)

    sc_black = MediaExperienceDomainService._score_cover_frame(black)
    sc_sharp = MediaExperienceDomainService._score_cover_frame(sharp)
    assert sc_sharp > sc_black
    assert sc_black < 0


def test_ensure_temp_cover_picks_best_frame_and_wires_into_cover_polish(tmp_path: Path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    now = utc_now_iso()

    video = tmp_path / "demo_cn.mp4"
    video.write_bytes(b"fake-video-bytes")

    with db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('local_cn', '国产', 'local', ?, '{}', ?, ?)",
            (str(tmp_path), now, now),
        )
        iid = int(
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, content_type, poster_path, fanart_path, created_at, updated_at) "
                "VALUES('FP-CN-001', 'demo_cn', '国产测试', 'cn_selfie', '', '', ?, ?)",
                (now, now),
            ).lastrowid
        )
        cconn.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, duration_sec, is_online, created_at, updated_at) "
            "VALUES(?, 'local_cn', 'local', ?, 120, 1, ?, ?)",
            (iid, str(video), now, now),
        )

    llm = LLMCore(db, ProxyRouter())
    palettes = PaletteService(db)
    vision = VisionIntelligenceService(db, palettes)
    mexp = MediaExperienceDomainService(db, tmp_path / "assets", vision, MagicMock())

    call_idx = {"n": 0}

    def _fake_extract(_video: Path, ms: int, dst: Path, width: int = 720) -> bool:
        dst.parent.mkdir(parents=True, exist_ok=True)
        idx = call_idx["n"]
        call_idx["n"] += 1
        if idx == 0:
            # First frame: black fade-in
            Image.new("RGB", (320, 180), (2, 2, 2)).save(dst)
        else:
            # Later frames: detailed bright scene
            im = Image.new("RGB", (320, 180), (115, 115, 125))
            draw = ImageDraw.Draw(im)
            for k in range(0, 300, 15):
                draw.line([(k, 0), (k, 180)], fill=(235, 200, 180), width=3)
            im.save(dst)
        return True

    mexp._extract_frame = _fake_extract  # type: ignore[method-assign]

    caretaker = CaretakerService(
        db=db,
        rules=RulePackManager(db),
        quality=QualityVersionManager(db, tmp_path / "assets"),
        translator=MetadataTranslator(db, llm),
        palettes=palettes,
        subtitles=SubtitlePlotService(db, llm, tmp_path / "assets" / "subtitles"),
        vision=vision,
    )
    setattr(caretaker, "media_exp", mexp)
    setattr(caretaker, "assets_dir", tmp_path / "assets")

    res = caretaker.run_job("cover_polish")
    assert res["ok"] is True

    # temp_cover must exist and be readable for BOTH user 1 and user 2
    p1 = mexp.get_temp_cover_path("FP-CN-001", user_id=1)
    p2 = mexp.get_temp_cover_path("FP-CN-001", user_id=2)
    assert p1 is not None and p1.is_file()
    assert p2 == p1
    # Black first frame (15% -> 18000ms) must NOT be chosen!
    assert "18000.cover.jpg" not in p1.name
