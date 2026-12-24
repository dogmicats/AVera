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


def test_translation_excludes_native_and_uses_readable_label(tmp_path):
    db, llm, _, _, tr, _ = _make_services(tmp_path)
    for kind in ("cn_selfie", "cn_studio", "comic_3d", "cn", "clip"):
        _seed_item(db, kind, content_type=kind, with_source=True)
    title = "テスト日本語タイトル" * 4
    _seed_item(db, "FP-123456", with_source=True, title="  " + title + "  ", plot="")
    assert [r["canonical_key"] for r in tr.scan_candidates()] == ["FP-123456"]
    assert tr.estimate_translate_backfill()["pending_total"] == 1
    seen = []
    llm.is_configured = lambda task: True

    def translate(**kwargs):
        seen.append((kwargs["item_key"], tr.get_translate_backfill_status()["current_number"]))
        return {"model": "local", "text": "测试标题", "tok_in": 1, "tok_out": 1}

    llm.chat_complete = translate
    assert tr.save_translate_policy(warm_mode="backfill")["triggered"]
    assert tr._batch_lock.acquire(timeout=5)
    tr._batch_lock.release()
    assert seen == [("FP-123456", title[:24])]
    log = tr.get_translate_backfill_status()["recent_log"]
    assert title[:24] in log[-1] and "FP-" not in log[-1]
    assert not tr.save_translate_policy(warm_mode="backfill")["triggered"]
    assert tr.scan_candidates() == []


def _enable_idle(db, llm):
    llm.is_configured = lambda task: task in ("plot_split", "metadata_translate")
    with db.user_db() as conn:
        for key in ("translate_policy_v1", "chapters_backfill_policy"):
            conn.execute("INSERT OR REPLACE INTO app_settings(key,value_json,updated_at) VALUES(?,?,?)",
                         (key, json.dumps({"warm_mode": "backfill"}), utc_now_iso()))


def test_idle_pending_first_stats_and_playback(tmp_path):
    db, llm, subs, vision, tr, caretaker = _make_services(tmp_path)
    pipeline = caretaker.ingest_pipeline = MagicMock()
    pipeline.playback_active.return_value = True
    _enable_idle(db, llm)
    assert caretaker.run_idle_ai_backfill_tick()["status"] == "yielded_playback"
    pipeline.yield_to_playback.assert_called_once()
    pipeline.playback_active.return_value = False

    still = tmp_path / "shot.jpg"
    still.write_bytes(b"local")
    _seed_item(db, "want", watch_later=True, plot="", extrafanart=[str(still)])
    _seed_item(db, "unknown", content_type="jav", has_sub=1, extrafanart=[str(still)])
    _seed_item(db, "cn", content_type="cn_studio", with_source=True, has_sub=1)
    _seed_item(db, "missing", with_source=True, title="", plot="")
    with db.user_db() as conn:
        conn.execute("INSERT INTO subtitle_owned(canonical_key,filename,created_at) VALUES('want','local.srt',?)",
                     (utc_now_iso(),))
        conn.executemany("INSERT INTO still_attrs(canonical_key,still_ref,attrs_json,updated_at) VALUES(?,?,?,?)",
                         [("old", str(i), "{}", utc_now_iso()) for i in range(30)])
    for status in ("ok", "no_plot", "no_sub"):
        _seed_item(db, status, with_source=True, has_sub=1, title="", plot="")
        with db.user_db() as conn:
            conn.execute("INSERT INTO media_chapters(canonical_key,status,updated_at) VALUES(?,?,?)",
                         (status, status, utc_now_iso()))

    vision.local_encoder.status = MagicMock(return_value={"ready": True, "files_ready": True})
    vision.probe_image_dims = MagicMock()
    vision.index_item_stills = MagicMock(return_value={"ok": True, "indexed": 1})
    subs.analyze_chapters = MagicMock(return_value={"ok": True, "status": "ok"})
    llm.chat_complete = MagicMock(return_value={"text": "中文标题", "model": "local", "tok_in": 1, "tok_out": 1})
    result = caretaker.run_idle_ai_backfill_tick()
    assert result["status"] == "ran"
    subs.analyze_chapters.assert_called_once()
    assert subs.analyze_chapters.call_args.args == ("want",)
    assert subs.analyze_chapters.call_args.kwargs["ignore_window"] is True
    assert vision.index_item_stills.call_args.args == ("want",)
    assert vision.index_item_stills.call_args.kwargs["allow_remote"] is False
    assert llm.chat_complete.call_count == 1
    with db.user_db() as conn:
        stats = json.loads(conn.execute("SELECT value_json FROM app_settings WHERE key='idle_ai_backfill_stats_v1'").fetchone()[0])
        assert conn.execute("SELECT COUNT(*) FROM story_scripts").fetchone()[0] == 0
    assert stats["today_date"] == dt.date.today().isoformat()
    for key in ("vision", "chapters", "translate"):
        assert stats["today_" + key] == 1 and stats["last_" + key + "_at"]
    for response in (vision.vision_status(), subs.get_chapters_backfill_status(), subs.estimate_chapters_backfill(),
                     tr.get_translate_backfill_status(), tr.estimate_translate_backfill()):
        assert response["idle_stats"] == stats


def test_idle_guards_and_mid_batch_fuse(tmp_path, monkeypatch):
    db, llm, subs, vision, tr, caretaker = _make_services(tmp_path)
    for i in range(12):
        _seed_item(db, str(i), with_source=True, has_sub=1)
    vision.get_vision_engine_settings = lambda: {"idle_warmup": False}
    subs.analyze_chapters = MagicMock(return_value={"ok": False, "fuse_tripped": True})
    tr.backfill_batch = MagicMock(return_value={"translated": 0, "cache_hits": 0})
    tick = caretaker.run_idle_ai_backfill_tick
    assert tick()["status"] == "idle"
    _enable_idle(db, llm)
    llm.cfg.paused = True
    assert tick()["status"] == "idle"
    llm.cfg.paused = False
    llm._circuit_tripped = True
    assert tick()["status"] == "idle"
    llm._circuit_tripped = False
    with caretaker._idle_lock:
        assert tick()["status"] == "busy"
    stop = threading.Event()
    stop.set()
    assert tick(stop_event=stop)["status"] == "stopped"
    with monkeypatch.context() as m:
        m.setattr("server.ai.idle.in_time_window", lambda cfg: False)
        for service, name in ((tr, "get_translate_policy"), (subs, "get_chapters_policy")):
            m.setattr(service, name, lambda: {"warm_mode": "backfill", "offpeak_only": True})
        assert tick()["status"] == "offpeak_wait"
    assert tick()["status"] == "fuse_tripped"
    assert subs.analyze_chapters.call_count == 1
    tr.backfill_batch.assert_not_called()
    subs.analyze_chapters.reset_mock()
    subs.analyze_chapters.return_value = {"ok": True, "status": "ok"}
    assert tick()["chapters"] == 10
    assert subs.analyze_chapters.call_count == 10
    assert tr.backfill_batch.call_args.kwargs["limit"] == 20


def test_idle_translation_yields_between_fields_and_preserves_edits(tmp_path):
    db, llm, _, _, tr, caretaker = _make_services(tmp_path)
    _enable_idle(db, llm)
    _seed_item(db, "test", with_source=True)
    pipeline = caretaker.ingest_pipeline = MagicMock()
    pipeline.playback_active.return_value = False

    def during_call(**kwargs):
        pipeline.playback_active.return_value = True
        with db.catalog_db() as conn:
            conn.execute("UPDATE catalog_items SET title='人工编辑' WHERE canonical_key='test'")
        return {"text": "中文标题", "model": "local", "tok_in": 1, "tok_out": 1}

    llm.chat_complete = MagicMock(side_effect=during_call)
    result = caretaker.run_idle_ai_backfill_tick()
    assert result["status"] == "yielded_playback" and not result["translate"]
    assert llm.chat_complete.call_count == 1
    with db.catalog_db() as conn:
        assert conn.execute("SELECT title FROM catalog_items").fetchone()[0] == "人工编辑"


def test_stale_subtitles_cool_down_and_playback_during_read_stops_inference(tmp_path):
    from server.ai.subtitles import SubtitleCue

    db, llm, subs, _, _, caretaker = _make_services(tmp_path)
    _enable_idle(db, llm)
    _seed_item(db, "stale", with_source=True, title="", plot="", has_sub=1)
    subs.load_cues = MagicMock(return_value=([], "", False))
    llm.chat_complete = MagicMock()
    caretaker.run_idle_ai_backfill_tick()
    with db.user_db() as conn:
        assert subs._chapters_cooldown_keys(conn) == (set(), set(), {"stale"})
    _seed_item(db, "play", with_source=True, title="", plot="", has_sub=1)
    pipeline = caretaker.ingest_pipeline = MagicMock()
    pipeline.playback_active.return_value = False

    def start_playback(ck, **kwargs):
        assert ck == "play"
        pipeline.playback_active.return_value = True
        return [SubtitleCue(i, 1000*i, 1000*i+900, "line") for i in range(1, 40)], "sha", False

    subs.load_cues = start_playback
    assert caretaker.run_idle_ai_backfill_tick()["status"] == "yielded_playback"
    llm.chat_complete.assert_not_called()


def test_translation_fuse_prevents_free_fallback_and_resets_daily_counts(tmp_path):
    import httpx
    from server.ai.llm_core import LLMFuseTrippedError

    db, llm, _, _, tr, caretaker = _make_services(tmp_path)
    _enable_idle(db, llm)
    _seed_item(db, "one", with_source=True)
    tr._free_transport = httpx.MockTransport(lambda _: pytest.fail("free transport must not bypass a fuse"))
    llm.chat_complete = MagicMock(side_effect=LLMFuseTrippedError("quota"))
    with db.user_db() as conn:
        conn.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES('idle_ai_backfill_stats_v1',?,'t')",
                     (json.dumps({"today_date": "2001-01-01", "today_translate": 42, "last_translate_at": "old"}),))
    result = caretaker.run_idle_ai_backfill_tick()
    assert result["status"] == "fuse_tripped"
    assert result["idle_stats"]["today_translate"] == 0
    assert result["idle_stats"]["last_translate_at"] == "old"
    llm.chat_complete.assert_called_once()


def test_long_transcript_spans_full_movie_and_fits_prompt(tmp_path):
    from server.ai.llm_core import MAX_INPUT_TOKENS_HARD, estimate_tokens
    from server.ai.subtitles import SubtitleCue, compress_cues_for_llm

    cues = [SubtitleCue(i, i * 3000, i * 3000 + 1000, "对白" * 35) for i in range(1, 3001)]
    # Include an actual transition and verify it is retained.
    cues[1000] = SubtitleCue(1001, cues[999].end_ms + 90000, cues[999].end_ms + 91000, "转场")
    text = compress_cues_for_llm(cues)
    assert len(text) <= 32000
    assert "#1 " in text and "#3000 " in text and "转场/静默" in text
    selected = [int(line.split()[0][1:]) for line in text.splitlines() if line.startswith("#")]
    assert any(1200 < i < 1800 for i in selected)
    db, llm, subs, _, _, _ = _make_services(tmp_path)
    llm.is_configured = lambda _: True
    subs.load_cues = MagicMock(return_value=(cues, "sha", False))
    seen = {}
    def capture(**kwargs):
        seen.update(kwargs)
        raise RuntimeError("test capture")
    llm.chat_complete = capture
    subs.analyze_chapters("sample", force=True)
    assert estimate_tokens(seen["system_prompt"]) + estimate_tokens(seen["user_prompt"]) <= MAX_INPUT_TOKENS_HARD - 1400
    assert "#3000 " in seen["user_prompt"]


def test_input_too_large_skips_item_and_continues(tmp_path):
    from server.ai.llm_core import LLMInputTooLargeError
    from server.ai.subtitles import SubtitleCue

    db, llm, subs, _, _, _ = _make_services(tmp_path)
    _enable_idle(db, llm)
    cues = [SubtitleCue(i, i * 1000, i * 1000 + 900, "dialogue") for i in range(1, 50)]
    subs.load_cues = MagicMock(return_value=(cues, "sha", False))
    llm.chat_complete = MagicMock(side_effect=LLMInputTooLargeError("oversize"))
    result = subs.analyze_chapters("one", force=True)
    assert result["status"] == "input_too_large" and result["fuse_tripped"] is False
    subs._chapter_targets = MagicMock(return_value=([("one", "one"), ("two", "two")], set()))
    subs.analyze_chapters = MagicMock(side_effect=[result, {"ok": True, "status": "ok"}])
    result = subs.start_chapters_backfill(automatic=True, auto_find_subtitles=False, should_stop=lambda: False)
    assert result["skipped"] == 1 and result["ok_count"] == 1 and result["done"] == 2
    assert not result.get("fuse_tripped") and subs.analyze_chapters.call_count == 2


@pytest.mark.parametrize("chapter_result", [
    {"ok_count": 0, "errors": 0, "skipped": 1},
    {"ok_count": 0, "errors": 1, "skipped": 0},
    {"ok_count": 1, "errors": 1, "skipped": 0},
])
def test_idle_tracks_continue_and_persist_status(tmp_path, chapter_result):
    from server.ai.idle import idle_stats

    db, llm, subs, vision, tr, caretaker = _make_services(tmp_path)
    _enable_idle(db, llm)
    vision.idle_vision_batch = MagicMock(return_value=(0, 0))
    subs.start_chapters_backfill = MagicMock(return_value=chapter_result)
    tr.backfill_batch = MagicMock(return_value={"translated": 1, "cache_hits": 0})
    result = caretaker.run_idle_ai_backfill_tick()
    tr.backfill_batch.assert_called_once()
    stats = idle_stats(db)
    assert stats == result["idle_stats"]
    assert stats["track_status"]["chapters"] == ("ran" if chapter_result["ok_count"] else "error" if chapter_result["errors"] else "idle")
    assert stats["track_status"]["translate"] == "ran"
    if chapter_result["errors"] and not chapter_result["ok_count"]:
        assert stats["track_note"]["chapters"] == "本轮执行异常"


def test_idle_partial_success_reports_ran(tmp_path):
    db, llm, subs, vision, tr, caretaker = _make_services(tmp_path)
    _enable_idle(db, llm)
    vision.idle_vision_batch = MagicMock(return_value=(1, 1))
    subs.start_chapters_backfill = MagicMock(return_value={"ok_count": 1, "errors": 1})
    tr.backfill_batch = MagicMock(return_value={"translated": 18, "cache_hits": 0, "failed": 2})
    result = caretaker.run_idle_ai_backfill_tick()
    assert result["status"] == "ran"
    assert result["idle_stats"]["track_status"] == {"vision": "ran", "chapters": "ran", "translate": "ran"}


def test_idle_global_fuse_marks_both_llm_tracks(tmp_path):
    db, llm, subs, vision, tr, caretaker = _make_services(tmp_path)
    _enable_idle(db, llm)
    vision.idle_vision_batch = MagicMock(return_value=(0, 0))
    subs.start_chapters_backfill = MagicMock(return_value={"ok_count": 0, "errors": 0, "fuse_tripped": True})
    tr.backfill_batch = MagicMock()
    stats = caretaker.run_idle_ai_backfill_tick()["idle_stats"]
    assert stats["track_status"]["chapters"] == stats["track_status"]["translate"] == "fuse_tripped"
    assert stats["track_note"]["translate"] == "额度/熔断保护已暂停"
    tr.backfill_batch.assert_not_called()


def test_idle_chapter_exception_does_not_stop_translation(tmp_path):
    db, llm, subs, vision, tr, caretaker = _make_services(tmp_path)
    _enable_idle(db, llm)
    vision.idle_vision_batch = MagicMock(return_value=(0, 0))
    subs.start_chapters_backfill = MagicMock(side_effect=RuntimeError("private detail"))
    tr.backfill_batch = MagicMock(return_value={"translated": 1, "cache_hits": 0})
    stats = caretaker.run_idle_ai_backfill_tick()["idle_stats"]
    assert stats["track_status"]["chapters"] == "error"
    assert stats["track_status"]["translate"] == "ran"
    assert "private detail" not in json.dumps(stats)
    tr.backfill_batch.assert_called_once()


def _save_idle_stats(db, **fields):
    from server.ai.idle import STATS_KEY
    stats = {"today_date": dt.date.today().isoformat(), "today_vision": 3,
             "today_chapters": 4, "today_translate": 5, "last_chapters_at": "earlier",
             **fields}
    with db.user_db() as conn:
        conn.execute("INSERT OR REPLACE INTO app_settings(key,value_json,updated_at) VALUES(?,?,?)",
                     (STATS_KEY, json.dumps(stats), utc_now_iso()))


def test_idle_legacy_fuse_never_applies_to_vision(tmp_path):
    from server.ai.idle import idle_stats
    db, *_ = _make_services(tmp_path)
    _save_idle_stats(db, last_status="fuse_tripped")
    assert idle_stats(db)["track_status"]["vision"] == "idle"
    _save_idle_stats(db, last_status="fuse_tripped", track_status={"vision": "fuse_tripped"})
    assert "vision" not in idle_stats(db)["track_status"]


def test_clear_alert_and_breaker_preserve_idle_counts(tmp_path):
    from server.ai.idle import clear_track_alert, idle_stats
    db, llm, *_ = _make_services(tmp_path)
    _save_idle_stats(db, last_status="fuse_tripped",
                     track_status={"chapters": "fuse_tripped", "translate": "error", "vision": "error"},
                     track_note={"chapters": "old", "translate": "old", "vision": "old"})
    stats = clear_track_alert(db, ("chapters",))
    assert stats["last_status"] == "fuse_tripped" and stats["track_status"]["translate"] == "error"
    llm._circuit_tripped = True
    llm.reset_breaker()
    stats = idle_stats(db)
    assert not llm._circuit_tripped
    assert stats["track_status"] == {"chapters": "idle", "translate": "idle", "vision": "error"}
    assert stats["last_status"] == "fuse_tripped" and stats["track_note"] == {"vision": "old"}
    assert [stats[f"today_{t}"] for t in ("vision", "chapters", "translate")] == [3, 4, 5]
    assert stats["last_chapters_at"] == "earlier"


def test_resume_idle_endpoint_unpauses_and_triggers_tick(tmp_path):
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from server.ai.idle import idle_stats
    from server.api.v1.m2_router import build_m2_router
    from server.api.v1.router import get_ctx, require_admin

    db, llm, _, _, _, caretaker = _make_services(tmp_path)
    llm.set_paused(True)
    llm._circuit_tripped = True
    _save_idle_stats(db, last_status="fuse_tripped", track_status={"chapters": "fuse_tripped"})
    ran = threading.Event()
    caretaker.run_idle_ai_backfill_tick = ran.set
    app = FastAPI()
    app.include_router(build_m2_router())
    app.dependency_overrides[get_ctx] = lambda: SimpleNamespace(llm=llm, db=db, caretaker=caretaker)
    app.dependency_overrides[require_admin] = lambda: object()
    response = TestClient(app).post("/api/v1/llm/resume-idle")
    assert response.status_code == 200
    assert response.json()["triggered"] and ran.wait(2)
    assert not llm.cfg.paused and not llm._circuit_tripped
    assert idle_stats(db)["last_status"] == "idle"
    with caretaker._idle_lock:
        assert caretaker.trigger_idle_ai_backfill_now()["busy"]


def test_startup_clears_fuse_only_below_quota(tmp_path):
    from server.ai.idle import idle_stats
    db, llm, subs, vision, tr, caretaker = _make_services(tmp_path)
    args = dict(db=db, rules=caretaker.rules, quality=caretaker.quality, translator=tr,
                palettes=caretaker.palettes, subtitles=subs, vision=vision)
    _save_idle_stats(db, last_status="fuse_tripped", track_status={"chapters": "fuse_tripped"})
    llm.today_usage = MagicMock(return_value={"tok_total": 10, "token_limit": 10, "items_count": 0, "item_limit": 1})
    CaretakerService(**args)
    assert idle_stats(db)["last_status"] == "fuse_tripped"
    llm.today_usage.return_value["tok_total"] = 9
    CaretakerService(**args)
    assert idle_stats(db)["last_status"] == "idle"


def test_startup_clears_stale_errors_when_llm_healthy(tmp_path):
    from server.ai.idle import idle_stats
    db, llm, subs, vision, tr, caretaker = _make_services(tmp_path)
    _save_idle_stats(db, last_status="error", track_status={"vision": "error", "translate": "error"},
                     track_note={"vision": "old", "translate": "old"})
    llm.today_usage = MagicMock(return_value={"tok_total": 0, "token_limit": 10, "items_count": 0, "item_limit": 10})
    CaretakerService(db=db, rules=caretaker.rules, quality=caretaker.quality, translator=tr,
                     palettes=caretaker.palettes, subtitles=subs, vision=vision)
    stats = idle_stats(db)
    assert stats["last_status"] == "idle"
    assert stats["track_status"] == {"vision": "idle", "translate": "idle"}
    assert stats["track_note"] == {} and stats["today_translate"] == 5
