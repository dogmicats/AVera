"""Tests for N7: 4-layer zero-burden cover & cloud-safe drip system."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import MagicMock

from PIL import Image, ImageDraw

from server.ai.palette import PaletteService
from server.ai.vision import VisionIntelligenceService
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.library_art import resolve_fallback_covers
from server.domains.media_experience import MediaExperienceDomainService
from server.media.cloud_cover_drip import CloudCoverDripWorker


def _jpeg_bytes(color=(120, 140, 160), detailed: bool = True) -> bytes:
    im = Image.new("RGB", (320, 180), color)
    if detailed:
        draw = ImageDraw.Draw(im)
        for x in range(10, 300, 20):
            draw.rectangle([x, 20, x + 12, 160], fill=(220, 180, 150), outline=(30, 30, 40))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _make_mexp(tmp_path: Path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    pal = PaletteService(db)
    vis = VisionIntelligenceService(db, pal)
    mexp = MediaExperienceDomainService(db, tmp_path / "assets", vis, MagicMock())
    return db, mexp


def test_layer1_series_and_creator_fallback_covers(tmp_path: Path):
    db, _mexp = _make_mexp(tmp_path)
    now = utc_now_iso()
    with db.catalog_db() as cconn:
        # Series sibling: EP1 has temp_cover, EP2 has nothing -> EP2 inherits EP1!
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, series, poster_path, fanart_path, created_at, updated_at) "
            "VALUES('SER-EP1', 'EP1', '狼人游戏1', 'comic_3d', '【AI短剧】狼人游戏1-6', '', '', ?, ?)",
            (now, now),
        )
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, series, poster_path, fanart_path, created_at, updated_at) "
            "VALUES('SER-EP2', 'EP2', '狼人游戏2', 'comic_3d', '【AI短剧】狼人游戏1-6', '', '', ?, ?)",
            (now, now),
        )
        # Creator fallback: actor has avatar_path -> coverless cn_selfie inherits creator avatar!
        cconn.execute(
            "INSERT INTO actors(canonical_name, avatar_path, updated_at) VALUES('小鹿酱', '/api/v1/media/photo/av1.webp', ?)",
            (now,),
        )
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, poster_path, fanart_path, created_at, updated_at) "
            "VALUES('CN-001', 'CN1', '自拍1', 'cn_selfie', ?, '', '', ?, ?)",
            (json.dumps(["小鹿酱"], ensure_ascii=False), now, now),
        )
    with db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO temp_cover(user_id, canonical_key, file_id, ms, ready, updated_at) VALUES(1, 'SER-EP1', 10, 5000, 1, ?)",
            (now,),
        )

    fb = resolve_fallback_covers(
        db,
        [
            {"canonical_key": "SER-EP2", "series": "【AI短剧】狼人游戏1-6", "actors": [], "content_type": "comic_3d"},
            {"canonical_key": "CN-001", "series": "", "actors": ["小鹿酱"], "content_type": "cn_selfie"},
        ],
        user_id=1,
        pub_url_fn=lambda u: f"PUB:{u}",
    )
    assert fb["SER-EP2"][1] == "series"
    assert "SER-EP1.jpg" in fb["SER-EP2"][0]
    assert fb["CN-001"] == ("PUB:/api/v1/media/photo/av1.webp", "creator")


def test_layer2_player_capture_rejects_black_and_saves_valid_frame(tmp_path: Path):
    db, mexp = _make_mexp(tmp_path)
    now = utc_now_iso()
    with db.catalog_db() as cconn:
        iid = int(
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, content_type, poster_path, fanart_path, created_at, updated_at) "
                "VALUES('PLAY-001', 'P1', '播放测试', 'cn_selfie', '', '', ?, ?)",
                (now, now),
            ).lastrowid
        )
        cconn.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, is_online, created_at, updated_at) "
            "VALUES(?, 'cloud_cn', 'local', '/cloud/p1.mp4', 1, ?, ?)",
            (iid, now, now),
        )

    bad = mexp.save_captured_temp_cover("PLAY-001", _jpeg_bytes((2, 2, 2), detailed=False))
    assert bad["ok"] is False and bad["reason"] == "blank_frame"

    good = mexp.save_captured_temp_cover("PLAY-001", _jpeg_bytes((120, 130, 140), detailed=True))
    assert good["ok"] is True and good["saved"] is True
    p = mexp.get_temp_cover_path("PLAY-001", user_id=2)
    assert p is not None and p.is_file()


def test_layer3_cloud_cover_drip_priority_cap_yield_and_circuit_breaker(tmp_path: Path):
    db, mexp = _make_mexp(tmp_path)
    now = utc_now_iso()
    v1 = tmp_path / "ep1.mp4"
    v2 = tmp_path / "cn1.mp4"
    v3 = tmp_path / "cn2.mp4"
    for vp in (v1, v2, v3):
        vp.write_bytes(b"video")

    with db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('cloud_lib', '云盘', 'local', ?, ?, ?, ?)",
            (str(tmp_path), json.dumps({"is_cloud_mount": True}), now, now),
        )
        for ck, ct, ser, vp in [
            ("CN-OLD", "cn_selfie", "", v2),
            ("CN-NEW", "cn_selfie", "", v3),
            ("COMIC-1", "comic_3d", "狼人游戏", v1),
        ]:
            iid = int(
                cconn.execute(
                    "INSERT INTO catalog_items(canonical_key, number, title, content_type, series, poster_path, fanart_path, created_at, updated_at) "
                    "VALUES(?, ?, ?, ?, ?, '', '', ?, ?)",
                    (ck, ck, ck, ct, ser, now, now),
                ).lastrowid
            )
            cconn.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, duration_sec, is_online, is_strm, created_at, updated_at) "
                "VALUES(?, 'cloud_lib', 'local', ?, 120, 1, 0, ?, ?)",
                (iid, str(vp), now, now),
            )

    def _ok_extract(_video: Path, _ms: int, dst: Path, width: int = 720) -> bool:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(_jpeg_bytes())
        return True

    mexp._extract_frame = _ok_extract  # type: ignore[method-assign]
    drip = CloudCoverDripWorker(db, mexp, daily_cap=2, interval_range=(0.01, 0.02), initial_delay_sec=0)

    # 1. Yields when user playback is active!
    with db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO history(user_id, canonical_key, position, duration, played_at) VALUES(1, 'CN-OLD', 10, 100, ?)",
            (now,),
        )
    assert drip.run_one_step()["action"] == "yield_busy"

    # Clear busy -> picks uncovered comic_3d series FIRST!
    with db.user_db() as uconn:
        uconn.execute("DELETE FROM history")
    r1 = drip.run_one_step()
    assert r1["action"] == "extracted" and r1["canonical_key"] == "COMIC-1"

    # 2nd step picks newest cn_selfie (CN-NEW) -> hits daily_cap=2
    r2 = drip.run_one_step()
    assert r2["action"] == "extracted" and r2["canonical_key"] == "CN-NEW"
    assert drip.run_one_step()["action"] == "daily_cap_reached"

    # 3. Circuit breaker trips after 2 consecutive failures
    drip2 = CloudCoverDripWorker(db, mexp, daily_cap=10, interval_range=(0.01, 0.02), initial_delay_sec=0)
    mexp._extract_frame = MagicMock(return_value=False)  # type: ignore[method-assign]
    # Add 2 more uncovered cloud items
    v4 = tmp_path / "f1.mp4"
    v5 = tmp_path / "f2.mp4"
    v4.write_bytes(b"x")
    v5.write_bytes(b"x")
    with db.catalog_db() as cconn:
        for ck, vp in [("FAIL-1", v4), ("FAIL-2", v5)]:
            iid = int(
                cconn.execute(
                    "INSERT INTO catalog_items(canonical_key, number, title, content_type, poster_path, fanart_path, created_at, updated_at) "
                    "VALUES(?, ?, ?, 'cn_selfie', '', '', ?, ?)",
                    (ck, ck, ck, now, now),
                ).lastrowid
            )
            cconn.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, duration_sec, is_online, is_strm, created_at, updated_at) "
                "VALUES(?, 'cloud_lib', 'local', ?, 120, 1, 0, ?, ?)",
                (iid, str(vp), now, now),
            )
    assert drip2.run_one_step()["action"] == "extract_failed"
    assert drip2.run_one_step()["action"] == "extract_failed"
    assert drip2.run_one_step()["action"] == "circuit_open"
