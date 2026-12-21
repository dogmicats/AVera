"""Tests for N1: ownership/intent queue gate, subtitle-first chapters backfill & caretaker policy wiring."""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from server.ai.llm_core import LLMCore
from server.ai.palette import PaletteService
from server.ai.subtitles import SubtitlePlotService
from server.ai.vision import VisionIntelligenceService
from server.caretaker.service import CaretakerService
from server.config import ProxyRouter
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.queue_scope import auto_queue_eligible_keys
from server.scraper.quality import QualityVersionManager
from server.scraper.rule_packs import RulePackManager
from server.scraper.translator import MetadataTranslator


def _seed_item(
    db: DatabaseManager,
    ck: str,
    *,
    title: str = "テスト日本語タイトル",
    plot: str = "テスト日本語のあらすじ説明文です。",
    content_type: str = "jav",
    with_source: bool = False,
    has_sub: int = 0,
    watch_later: bool = False,
    extrafanart: list[str] | None = None,
) -> int:
    now = utc_now_iso()
    with db.catalog_db() as cconn:
        cur = cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, plot, content_type, extrafanart_json, created_at, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (ck, ck, title, plot, content_type, json.dumps(extrafanart or []), now, now),
        )
        iid = int(cur.lastrowid)
        if with_source:
            cconn.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, has_external_sub, is_online, created_at, updated_at) "
                "VALUES(?, 'local_jav', 'local', ?, ?, 1, ?, ?)",
                (iid, f"/media/{ck}.mp4", has_sub, now, now),
            )
    if watch_later:
        with db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO watch_later(user_id, canonical_key, created_at) VALUES(1, ?, ?)",
                (ck, now),
            )
    return iid


def _make_services(tmp_path: Path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    llm = LLMCore(db, ProxyRouter())
    subs = SubtitlePlotService(db, llm, tmp_path / "assets" / "subtitles")
    palettes = PaletteService(db)
    vision = VisionIntelligenceService(db, palettes)
    translator = MetadataTranslator(db, llm)
    caretaker = CaretakerService(
        db=db,
        subtitles=subs,
        palettes=palettes,
        vision=vision,
        translator=translator,
        quality=QualityVersionManager(db, tmp_path / "assets"),
        rules=RulePackManager(db),
    )
    return db, llm, subs, vision, translator, caretaker


def test_unowned_subscription_items_excluded_from_all_auto_queues(tmp_path: Path):
    db, _llm, subs, vision, translator, _caretaker = _make_services(tmp_path)

    still = tmp_path / "s1.jpg"
    still.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64)

    _seed_item(db, "SUB-001", with_source=False, watch_later=False, extrafanart=[str(still)])
    _seed_item(db, "OWN-001", with_source=True, has_sub=1, extrafanart=[str(still)])
    _seed_item(db, "WANT-001", with_source=False, watch_later=True, extrafanart=[str(still)])

    eligible = auto_queue_eligible_keys(db)
    assert eligible == {"OWN-001", "WANT-001"}

    # 1. Chapters estimate excludes SUB-001
    est = subs._estimate_chapters(20)
    assert est["eligible_total"] == 2
    assert est["pending_total"] == 2
    assert est["excluded_unowned"] == 1

    # 2. Vision automatic queue excludes SUB-001
    selected, _reserve, _skipped = vision._vision_candidates("", 10)
    assert "SUB-001" not in selected
    assert "OWN-001" in selected
    assert "WANT-001" in selected

    # 3. Translator automatic scan & estimate exclude SUB-001
    cands = translator.scan_candidates(limit=20)
    cand_keys = {c["canonical_key"] for c in cands}
    assert cand_keys == {"OWN-001", "WANT-001"}
    test_est = translator._estimate_translate(20)
    assert test_est["pending_total"] == 2
    assert test_est["excluded_unowned"] == 1


def test_chapters_backfill_prioritizes_subtitled_skips_no_sub_cooldown_and_fetches_missing_sub(tmp_path: Path):
    db, _llm, subs, _vision, _translator, _caretaker = _make_services(tmp_path)

    # Newest item has no_sub recently -> must be skipped (cooldown), not looped forever!
    _seed_item(db, "COOL-001", with_source=True, has_sub=0)
    # Middle item has source + no subtitle yet -> should attempt subtitle fetch first
    _seed_item(db, "NOSUB-001", with_source=True, has_sub=0)
    # Older item ALREADY has subtitle -> must be processed FIRST!
    _seed_item(db, "HASUB-001", with_source=True, has_sub=1)
    # Zero-source subscription item -> must NEVER enter queue!
    _seed_item(db, "RADAR-001", with_source=False, has_sub=0)

    now = utc_now_iso()
    with db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO media_chapters(canonical_key, chapters_json, summary, status, updated_at) "
            "VALUES('COOL-001', '[]', '', 'no_sub', ?)",
            (now,),
        )

    call_order: list[str] = []
    matched_calls: list[str] = []

    subs.extract_embedded_soft_sub = MagicMock(return_value={"ok": False})  # type: ignore[method-assign]
    subs.load_cues = MagicMock(return_value=([], "", False))  # type: ignore[method-assign]

    def _fake_auto_match(ck: str, **_kw):
        matched_calls.append(ck)
        return {"ok": True, "saved": True, "provider": "mock"}

    def _fake_analyze(ck: str, **_kw):
        call_order.append(ck)
        return {"ok": True, "status": "ok", "chapters": [{"title": "第一幕"}]}

    subs.auto_match_one = _fake_auto_match  # type: ignore[method-assign]
    subs.analyze_chapters = _fake_analyze  # type: ignore[method-assign]

    subs.start_chapters_backfill(limit=10)
    deadline = time.time() + 5.0
    while subs.get_chapters_backfill_status()["running"] and time.time() < deadline:
        time.sleep(0.02)

    st = subs.get_chapters_backfill_status()
    assert st["running"] is False
    assert call_order == ["HASUB-001", "NOSUB-001"]
    assert matched_calls == ["NOSUB-001"]
    assert st["ok_count"] == 2
    assert st["subtitles_found"] == 1


def test_caretaker_ai_warmup_respects_chapters_policy_and_ownership(tmp_path: Path):
    db, llm, subs, _vision, _translator, caretaker = _make_services(tmp_path)
    _seed_item(db, "RADAR-999", with_source=False)
    _seed_item(db, "OWN-999", with_source=True, has_sub=1)

    llm.is_configured = MagicMock(return_value=True)  # type: ignore[method-assign]
    llm.cfg.paused = False
    llm._circuit_tripped = False
    subs.load_cues = MagicMock(return_value=([MagicMock()] * 35, "sha", False))  # type: ignore[method-assign]
    analyzed: list[tuple[str, bool]] = []

    def _fake_analyze(ck: str, *, ignore_window: bool = False, **_kw):
        analyzed.append((ck, ignore_window))
        return {"ok": True, "status": "ok", "chapters": [{"title": "幕1"}]}

    subs.analyze_chapters = _fake_analyze  # type: ignore[method-assign]

    # 1. Default policy is on_demand -> caretaker ai_warmup must NOT auto-run chapters
    subs.save_chapters_policy(warm_mode="on_demand", offpeak_only=False)
    caretaker.run_job("ai_warmup")
    assert analyzed == []

    # 2. Switch policy to backfill + offpeak_only=False -> caretaker runs ONLY OWN-999 with ignore_window=True
    with db.user_db() as uconn:
        uconn.execute(
            "INSERT OR REPLACE INTO app_settings(key, value_json, updated_at) VALUES('chapters_backfill_policy', ?, ?)",
            (json.dumps({"warm_mode": "backfill", "offpeak_only": False}), utc_now_iso()),
        )
    caretaker.run_job("ai_warmup")
    assert analyzed == [("OWN-999", True)]
