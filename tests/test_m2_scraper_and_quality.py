"""M2 comprehensive tests: 403 fault injection, circuit breaker, GIGA routing, hot-reload rules,
affix self-learning, smart poster cropping, LLM 7 hard fuses + kana translator, trailers, and quality recycle bin.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from server.ai.llm_core import LLMConfig, LLMCore, LLMFuseTrippedError
from server.app import create_app
from server.config import AveraSettings, ProxyRouter
from server.db.connection import DatabaseManager, utc_now_iso
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from server.scraper.cropper import smart_crop_poster
from server.scraper.engine import ScraperEngine, sanitize_diagnostics
from server.scraper.quality import QualityVersionManager, quality_score_of
from server.scraper.rule_packs import RulePackManager, RulePackValidationError
from server.scraper.trailers import TrailerProxyService, sort_trailer_urls
from server.scraper.translator import MetadataTranslator, needs_translation
from server.scraper.triage import TriageInboxService


def _mock_scraper_transport(call_log: list[str]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        call_log.append(url)
        # Fault injection: JavDB returns HTTP 403 Cloudflare!
        if "javdb.com" in url:
            return httpx.Response(403, text="<html><title>Just a moment... Cloudflare</title></html>")
        # R18Dev returns structured JSON for SSIS-406 and GIGA-123
        if "r18.dev" in url and "SSIS-406" in url:
            return httpx.Response(
                200,
                json={
                    "dvd_id": "SSIS-406",
                    "title_ja": "SSIS-406 原生タイトル 三上悠亜",
                    "comment_ja": "公式あらすじテスト",
                    "actresses": [{"name_kanji": "三上悠亜"}, {"name_kanji": "Arina Hashimoto"}],
                    "categories": [{"name_ja": "ハイビジョン"}, {"name_ja": "ドラマ"}, {"name_ja": "黒パンスト"}],
                    "maker_name_ja": "S1",
                    "release_date": "2023/05/10",
                    "runtime_mins": 120,
                    "jacket_thumb_url": "https://img.example/now_printing.jpg",  # placeholder -> filtered!
                    "jacket_full_url": "https://img.example/ssis406_full.jpg",
                    "sample_url": "https://cc3001.dmm.co.jp/litevideo/ssis406.mp4",
                    "score": 4.4,
                },
            )
        if "javbus.com" in url and "SSIS-406" in url:
            return httpx.Response(
                200,
                text="""
                <html><h3>SSIS-406 优质中文标题 三上悠亚</h3>
                <span>發行日期:</span> 2023-05-10
                <span>長度:</span> 120
                <span>製作商:</span> <a href="#">S1 NO.1 STYLE</a>
                <a class="bigImage" href="https://img.javbus.example/ssis406_hd.jpg"></a>
                <div class="star-name"><a href="#">三上悠亞</a></div>
                <span class="genre"><label><a href="#">4K</a></label></span>
                <span class="genre"><label><a href="#">美少女</a></label></span>
                </html>
                """,
            )
        if "giga-web.jp" in url and "GIGA-123" in url:
            return httpx.Response(
                200,
                text='<div class="giga-plot">GIGA特摄剧情</div><span class="giga-tag">特摄</span><div data-trailer="https://giga.example/sample.mp4"></div>',
            )
        return httpx.Response(404, text="Not Found")

    return httpx.MockTransport(handler)


def test_403_fault_injection_circuit_breaker_giga_routing_and_hot_reload(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    rules = RulePackManager(db)
    # R18.dev is optional T1 disabled by default; explicitly enable it for this mock fault-injection test
    rules.active["sources"]["r18dev"]["enabled"] = True
    calls: list[str] = []
    engine = ScraperEngine(db, rules, ProxyRouter(), transport=_mock_scraper_transport(calls))

    # 1. Single source (javdb) returns 403 -> trips breaker, but r18dev + javbus still succeed cleanly!
    res = engine.scrape_number("SSIS-406", persist=True)
    assert res["ok"] is True
    assert "r18dev" in res["sources_hit"] and "javbus" in res["sources_hit"]
    assert "javdb" in res["source_errors"]
    # Fallback recorded because javdb was head of title priority chain
    assert "title" in res["fallback_substituted"]
    # Stage 4 Actor Canonicalization: 三上悠亜/三上悠亞 -> 三上悠亚, Arina Hashimoto -> 桥本有菜
    assert res["metadata"]["actors"] == ["三上悠亚", "桥本有菜"]
    # Stage 2 Title cleanup: leading SSIS-406 & trailing actor name stripped
    assert not res["metadata"]["title"].startswith("SSIS-406")
    # Stage 5 Tag denoising + synonym merge: ハイビジョン & 4K removed; ドラマ -> 剧情; 黒パンスト -> 黑丝
    tags = res["metadata"]["tags"]
    assert "ハイビジョン" not in tags and "4K" not in tags
    assert "剧情" in tags and "黑丝" in tags and "美少女" in tags
    # Brand routing check: GIGA adapter MUST NOT be called for SSIS-406!
    assert not any("giga-web.jp" in u for u in calls)

    # 2. Verify javdb circuit breaker is tripped -> second scrape skips javdb network request completely
    calls_before = len(calls)
    res2 = engine.scrape_number("GIGA-123", persist=True)
    new_calls = calls[calls_before:]
    assert not any("javdb.com" in u for u in new_calls)  # skipped while tripped!
    assert any("giga-web.jp" in u for u in new_calls)    # GIGA routed accurately!
    assert res2["ok"] is True and "特摄" in res2["metadata"]["tags"]

    # 3. Rule pack hot-reload + 0-network recompute from scrape_raw_cache + auto-rollback on invalid pack
    # Verify recompute_from_cache(persist=True) NEVER overwrites an existing local cropped poster!
    fake_local_poster = tmp_path / "v3_poster_keepme.webp"
    fake_local_poster.write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
    with db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET poster_path = ? WHERE canonical_key = 'SSIS-406'", (str(fake_local_poster),))

    calls_before_recompute = len(calls)
    recomp = engine.recompute_from_cache("SSIS-406", persist=True)
    assert recomp["ok"] is True and recomp["zero_network"] is True
    assert len(calls) == calls_before_recompute  # literally ZERO network calls!
    with db.catalog_db() as conn:
        kept_poster = conn.execute("SELECT poster_path FROM catalog_items WHERE canonical_key = 'SSIS-406'").fetchone()["poster_path"]
    assert kept_poster == str(fake_local_poster)  # Local cropped poster preserved!

    # Verify normalize_iso_date rejects placeholder 0000-00-00 and falls through priority chain
    from server.scraper.adapters import ScrapedRawRecord
    from server.scraper.normalizer import normalize_iso_date
    assert normalize_iso_date("0000-00-00") == ""
    assert normalize_iso_date("2023-02-30") == ""
    assert normalize_iso_date("1969-12-31") == ""
    assert normalize_iso_date("2023/01/29") == "2023-01-29"
    merged_siro = engine.normalizer.merge_records(
        "SIRO-5000",
        {
            "javbus": ScrapedRawRecord(source_id="javbus", canonical_key="SIRO-5000", title="SIRO-5000", release_date="0000-00-00"),
            "jav321": ScrapedRawRecord(source_id="jav321", canonical_key="SIRO-5000", title="SIRO-5000", release_date="2023-01-29"),
        },
    )
    assert merged_siro.release_date == "2023-01-29"

    bad_pack = {"schema_version": 1, "pack_name": "broken"}  # missing required keys
    initial_version = rules.active["version"]
    with pytest.raises(RulePackValidationError):
        rules.hot_reload(bad_pack)
    assert rules.active["version"] == initial_version  # old pack untouched!

    good_pack = dict(rules.active)
    good_pack["version"] = "2026.12.14.2"
    upd = rules.hot_reload(good_pack)
    assert upd["ok"] is True and rules.active["version"] == "2026.12.14.2"
    rb = rules.rollback_previous()
    assert rb["rolled_back_to"] == initial_version


def test_triage_inbox_affix_self_learning_and_sanitized_diagnostics(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    rules = RulePackManager(db)
    # R18.dev is optional T1 disabled by default; explicitly enable it for this mock fault-injection test
    rules.active["sources"]["r18dev"]["enabled"] = True
    calls: list[str] = []
    engine = ScraperEngine(db, rules, ProxyRouter(), transport=_mock_scraper_transport(calls))
    triage = TriageInboxService(db, engine)

    # Unrecognized filename enters red triage inbox with 4-tuple
    fail_res = engine.scrape_number("", file_path="/media/zz99site_ad@SSIS-406.mp4", library_key="local-1")
    assert fail_res["ok"] is False and fail_res["triage_state"] == "red"
    tid = fail_res["triage_id"]

    # Diagnostics bundle strips secrets cleanly
    san = sanitize_diagnostics({"Authorization": "Bearer secret_token_1234567890", "proxy": "http://u:p@1.2.3.4:7890"})
    assert "secret_token" not in json.dumps(san) and ":p@" not in json.dumps(san)
    bundle = triage.get_sanitized_bundle(tid)
    assert bundle["bundle_format"] == "avera.diagnostic.v1"

    # 3-second fix with learn_affix=True -> learns "zz99site_ad@" prefix & resolves inbox item!
    fix = triage.fix_with_number(tid, "SSIS-406", learn_affix=True)
    assert fix["ok"] is True
    assert len(fix["learned_rules"]) >= 1
    assert any(r["pattern"] == "zz99site_ad@" for r in fix["learned_rules"])
    assert triage.list_items(status="open") == []

    # Subsequent dirty file with same site prefix parses automatically AND LocalDirProvider increments hit_count!
    ident, hits = engine.affix.parse_with_learned_rules("/media/zz99site_ad@IPZZ-932-UC.mp4")
    assert ident.canonical_key == "IPZZ-932"
    assert "zz99site_ad@" in hits

    scan_dir = tmp_path / "affix_scan"
    scan_dir.mkdir(parents=True)
    (scan_dir / "zz99site_ad@SONE-777.mp4").write_bytes(b"0" * 128)
    from server.providers.local_dir import LocalDirProvider
    before_hits = {r["pattern"]: r["hit_count"] for r in engine.affix.list_rules()}["zz99site_ad@"]
    sres = LocalDirProvider(db).scan_library("affix-lib", scan_dir)
    assert sres["affix_rule_hits"] >= 1
    after_hits = {r["pattern"]: r["hit_count"] for r in engine.affix.list_rules()}["zz99site_ad@"]
    assert after_hits == before_hits + 1
    with db.catalog_db() as conn:
        found = conn.execute("SELECT canonical_key FROM catalog_items WHERE canonical_key = 'SONE-777'").fetchone()
    assert found is not None


def test_face_subject_aware_smart_poster_cropper(tmp_path: Path) -> None:
    # Build 900x600 landscape image with a skin-tone subject centered on the LEFT (x=210)
    src = tmp_path / "landscape_left_face.jpg"
    img = Image.new("RGB", (900, 600), color=(18, 22, 30))
    draw = ImageDraw.Draw(img)
    draw.ellipse((140, 80, 280, 260), fill=(224, 172, 140), outline=(255, 220, 195), width=4)
    img.save(src, format="JPEG", quality=92)

    res = smart_crop_poster(src, tmp_path / "posters")
    assert res["ok"] is True
    assert res["crop_version"] >= 2
    # Subject is on left (~0.23); naive right-half crop would have started at x=500 and missed it!
    assert res["subject_center_x"] < 0.45
    assert res["crop_box"][0] < 150
    assert Path(res["output_path"]).is_file()


def test_llm_7_hard_fuses_kana_translator_and_trailers(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()

    # Kana density accuracy: JP actor name inside Chinese title does NOT false-trigger!
    assert needs_translation("春日暗夜剧场 葵つかさ 特别版", "title") is False
    assert needs_translation("新人デビュー 初めてのドラマ撮影を完全収録", "title") is True

    attempt_counter = {"n": 0}

    def llm_handler(request: httpx.Request) -> httpx.Response:
        attempt_counter["n"] += 1
        body = json.loads(request.content.decode("utf-8"))
        # Fuse #2 verification: thinking explicitly disabled and max_tokens capped <= 2048
        assert body.get("thinking") == {"type": "disabled"}
        assert body["max_tokens"] <= 2048
        src = body["messages"][1]["content"]
        if attempt_counter["n"] == 1:
            # Attempt 1 repeats Japanese source -> anti-repetition gate rejects & retries with Sakura prompt!
            return httpx.Response(200, json={"choices": [{"message": {"content": src}}], "usage": {"prompt_tokens": 40, "completion_tokens": 30}})
        if attempt_counter["n"] == 2:
            return httpx.Response(200, json={"choices": [{"message": {"content": "<think>internal</think>新人出道 首次剧情拍摄完整收录"}}], "usage": {"prompt_tokens": 45, "completion_tokens": 18}})
        # Attempt 3 simulates 401 auth failure -> Fuse #3 MUST trip immediately on strike 1!
        return httpx.Response(401, text="Unauthorized")

    llm = LLMCore(db, ProxyRouter(), transport=httpx.MockTransport(llm_handler))
    llm.save_config(LLMConfig(base_url="https://llm.example/v1", api_key="sk-test-dummy-key", model="deepseek-chat"))
    tr = MetadataTranslator(db, llm)

    r1 = tr.translate_field("新人デビュー 初めてのドラマ撮影を完全収録", "title")
    assert r1["ok"] is True and r1["status"] == "translated_retry"
    assert r1["text"] == "新人出道 首次剧情拍摄完整收录"

    # Second call for identical text hits permanent sha256 cache (0 LLM calls!)
    before = attempt_counter["n"]
    r2 = tr.translate_field("新人デビュー 初めてのドラマ撮影を完全収録", "title")
    assert r2["ok"] is True and r2["status"] == "cache_hit" and attempt_counter["n"] == before

    # 401 trips Fuse #3 immediately (0 retries)
    with pytest.raises(LLMFuseTrippedError):
        tr.translate_field("もう一つの日本語タイトルを翻訳してください", "title")
    assert llm.usage_summary()["circuit_tripped"] is True

    # Trailer URL priority: non-DMM before DMM; disabled by default
    ordered = sort_trailer_urls(["https://cc3001.dmm.co.jp/a.mp4", "https://javdb.example/preview.mp4"])
    assert ordered[0].startswith("https://javdb.example")


def test_quality_upgrade_ladder_and_recoverable_recycle_bin(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    qm = QualityVersionManager(db, tmp_path / "assets")

    # Ladder verification: cracked+subbed > 4K censored > 720p censored
    s_cracked, _ = quality_score_of(["破解", "中字", "1080P"], 5 * 1024 ** 3)
    s_4k, _ = quality_score_of(["4K", "中字"], 8 * 1024 ** 3)
    s_low, _ = quality_score_of(["720P"], 1 * 1024 ** 3)
    assert s_cracked > s_4k > s_low

    # Create two real files under same canonical_key (1080P cracked+subbed vs 720P low)
    hi_file = tmp_path / "SSIS-406-UC-1080P.mp4"
    lo_file = tmp_path / "SSIS-406-720P.mp4"
    hi_file.write_bytes(b"H" * 4000)
    lo_file.write_bytes(b"L" * 2000)

    with db.catalog_db() as conn:
        iid = upsert_catalog_item(conn, canonical_key="SSIS-406", title="Demo Quality")
        upsert_catalog_source(conn, item_id=iid, provider="local", library_key="l1", file_path=str(hi_file), file_size=4000, version_tags=["破解", "中字", "1080P"])
        lo_sid = upsert_catalog_source(conn, item_id=iid, provider="local", library_key="l1", file_path=str(lo_file), file_size=2000, version_tags=["720P"])

        # Also add a CD1 + CD2 pair -> MUST NOT be flagged as duplicate!
        iid2 = upsert_catalog_item(conn, canonical_key="IPZZ-932", title="Multi Disc")
        upsert_catalog_source(conn, item_id=iid2, provider="local", library_key="l1", file_path="/m/IPZZ-932-CD1.mp4", disc_part="CD1", file_size=2000)
        upsert_catalog_source(conn, item_id=iid2, provider="local", library_key="l1", file_path="/m/IPZZ-932-CD2.mp4", disc_part="CD2", file_size=2000)

    scan = qm.scan_redundant_versions()
    assert scan["duplicate_groups"] == 1
    assert scan["groups"][0]["canonical_key"] == "SSIS-406"
    assert scan["groups"][0]["redundant"][0]["source_id"] == lo_sid

    # Explicit confirmation required
    with pytest.raises(ValueError):
        qm.move_to_recycle_bin(lo_sid, confirmed=False)

    # Move low-res file safely to SAME-VOLUME `.avera_recycle/`, then restore it 100% back!
    rec = qm.move_to_recycle_bin(lo_sid, confirmed=True)
    assert rec["ok"] is True and rec["atomic_same_volume"] is True and not lo_file.exists()
    assert ".avera_recycle" in rec["recycled_path"]
    assert Path(rec["recycled_path"]).is_file()
    assert Path(rec["recycled_path"]).parent.parent == tmp_path  # Same volume, NOT assets_dir/recycle_bin!

    # LocalDirProvider MUST ignore `.avera_recycle/` when rescanning the library directory!
    from server.providers.local_dir import LocalDirProvider
    lp = LocalDirProvider(db)
    scan_after = lp.scan_library("l1", tmp_path)
    assert scan_after["scanned"] == 1  # Only hi_file scanned, recycled lo_file ignored!

    restored = qm.restore_from_recycle_bin(rec["recycle_id"])
    assert restored["ok"] is True and lo_file.is_file()
    assert lo_file.read_bytes() == b"L" * 2000

    # Read-only (:ro) EROFS graceful handling: NEVER crashes with naked OSError!
    import errno as _errno
    from unittest.mock import patch
    with patch("server.scraper.quality.os.replace", side_effect=OSError(_errno.EROFS, "Read-only file system")):
        ro_res = qm.move_to_recycle_bin(lo_sid, confirmed=True)
    assert ro_res["ok"] is False and ro_res["read_only_blocked"] is True
    assert ro_res["error_code"] == "MEDIA_VOLUME_READ_ONLY"
    assert ro_res["export_url"] == "/api/v1/quality/redundant/export"
    assert lo_file.is_file()  # Untouched!
    assert "SSIS-406" in qm.export_redundant_text()


def test_m2_api_endpoints_and_trailer_hidden_default(tmp_path: Path) -> None:
    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        signing_secret="m2-api-secret",
        admin_password_init="AdminPass123!",
    )
    app = create_app(cfg)
    client = TestClient(app)
    hdr = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'admin', 'password': 'AdminPass123!'}).json()['bearer_token']}"}

    assert client.get("/api/v1/scraper/sources/health", headers=hdr).status_code == 200
    assert client.get("/api/v1/triage/inbox", headers=hdr).status_code == 200
    assert client.get("/api/v1/quality/redundant", headers=hdr).status_code == 200
    assert client.get("/api/v1/llm/usage", headers=hdr).status_code == 200
    llm_cfg = client.get("/api/v1/llm/config", headers=hdr)
    assert llm_cfg.status_code == 200
    preset_ids = {p["id"] for p in llm_cfg.json()["presets"]}
    assert {"deepseek", "ollama", "litellm", "siliconflow", "openai", "custom"}.issubset(preset_ids)
    # Connectivity test cleanly rejects missing base_url without crashing
    t_empty = client.post("/api/v1/llm/test", json={"base_url": ""}, headers=hdr)
    assert t_empty.status_code == 200 and t_empty.json()["ok"] is False
    # Export redundant deletion list endpoint
    exp = client.get("/api/v1/quality/redundant/export", headers=hdr)
    assert exp.status_code == 200 and "AVera" in exp.text
    # Streaming remux pipe-deadlock invariant: stderr must be DEVNULL, never unread PIPE
    import inspect
    from server.media import streaming as _streaming_mod
    src_remux = inspect.getsource(_streaming_mod.web_remux_response)
    assert "stderr=subprocess.DEVNULL" in src_remux
    # Trailers hidden by default in V1.0 -> 404
    assert client.get("/api/v1/media/trailer/SSIS-406", headers=hdr).status_code == 404
