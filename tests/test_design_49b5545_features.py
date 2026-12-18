"""Comprehensive non-mock integration tests for all 5 master-design (49b5545) capabilities
plus zero-click gfriends auto-enable & creator alias UX."""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from server.ai.subtitle_providers import AvsubtitlesSubtitleProvider, content_score, lang_rank
from server.ai.subtitles import parse_subtitle_cues
from server.app import create_app
from server.config import AveraSettings
from server.db.canonical import parse_media_identity
from server.providers.base import MARK_ORDER, compute_marks
from server.scraper.mirrors import MirrorPoolManager
from server.scraper.quality import quality_score_of


def _make_app(tmp_path: Path):
    settings = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="test-49b5545-features-secret-0123456789",
        cookie_secure=False,
        sandbox_mode=True,
        sandbox_limit=0,
        watchdog_interval_sec=3600.0,
    )
    app = create_app(settings)
    client = TestClient(app)
    r_setup = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "Password123!"})
    assert r_setup.status_code == 200, r_setup.text
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Password123!"})
    assert r.status_code == 200, r.text
    csrf = r.json()["csrf_token"]
    headers = {"X-AVera-CSRF": csrf}
    return app, client, headers


def test_01_gfriends_auto_enabled_csv_template_and_yunet_portrait_crop(tmp_path: Path):
    app, client, headers = _make_app(tmp_path)

    # gfriends is enabled out-of-the-box with zero user clicks
    r_cfg = client.get("/api/v1/metadata/providers")
    assert r_cfg.status_code == 200
    assert r_cfg.json()["config"]["gfriends_enabled"] is True

    # Downloadable sample CSV template & export work out of the box
    r_tpl = client.get("/api/v1/metadata/creator-packs/template")
    assert r_tpl.status_code == 200
    assert "XYHH" in r_tpl.text

    # Create a creator and test YuNet portrait-to-avatar 1:1 400x400 WebP smart crop
    portrait = tmp_path / "full_body.png"
    Image.new("RGB", (600, 900), color=(190, 150, 130)).save(portrait)
    c_res = client.post(
        "/api/v1/creators",
        headers=headers,
        json={"name": "SakuraTest", "creator_kind": "cn_selfie", "aliases": ["樱花测试"]},
    )
    assert c_res.status_code == 200
    cid = c_res.json()["creator_id"]

    r_exp = client.get("/api/v1/metadata/creator-packs/export")
    assert r_exp.status_code == 200
    assert "SakuraTest" in r_exp.text

    r_crop = client.post(f"/api/v1/creators/{cid}/crop-avatar?image_path={portrait}", headers=headers)
    assert r_crop.status_code == 200
    data = r_crop.json()
    assert data["ok"] is True
    out_p = Path(data["avatar_path"])
    assert out_p.is_file()
    with Image.open(out_p) as im:
        assert im.size == (400, 400)


def test_02_avsubtitles_jp_scoring_ai_translate_and_ltx_ladder(tmp_path: Path):
    app, client, headers = _make_app(tmp_path)
    ctx = app.state.ctx

    # 1. All 3 default subtitle providers are pre-installed & enabled
    provs = [p["id"] for p in ctx.subtitles.list_providers()["providers"]]
    assert provs[:3] == ["xunlei", "javzimu", "avsubtitles"]

    # 2. Language rank order: chs < chs&eng < cht < jpn < eng
    assert lang_rank("简体") < lang_rank("双语") < lang_rank("繁体") < lang_rank("日语") < lang_rank("英文")

    # 3. Japanese original timeline scores >= 75 via _jp_ratio (not penalized for kana!)
    jp_srt = "\n".join(
        f"{i}\n00:{i:02d}:00,000 --> 00:{i:02d}:05,000\n今日はとても楽しいですね、ありがとう。\n"
        for i in range(1, 21)
    )
    cues = parse_subtitle_cues(jp_srt)
    cs_jp = content_score(cues, 0.9, film_sec=1200.0, lang_tag="jpn")
    assert cs_jp["content"] >= 80
    assert any("日文原轴" in r for r in cs_jp["reasons"])

    # 4. Avsubtitles HTML parser extracts downloadable subtitle candidates
    sample_html = '<a href="/download/ssis-406.jpn.srt">Download SRT</a>'
    cands = AvsubtitlesSubtitleProvider._extract_links_from_html(sample_html, "SSIS-406")
    assert len(cands) == 1
    assert cands[0].provider == "avsubtitles"
    assert cands[0].lang == "日语"

    # 5. On-demand AI subtitle translation + permanent sha256 cache
    sub_dir = ctx.subtitles.subtitles_dir
    sub_dir.mkdir(parents=True, exist_ok=True)
    source_track = ctx.subtitles._store_cached_subtitle(
        jp_srt.encode("utf-8"),
        canonical_key="SSIS-406",
        filename="SSIS-406.jpn.srt",
        source="online",
        provider="avsubtitles",
        lang="日语",
    )
    # Seed item in catalog so assert_item_allowed passes
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, created_at, updated_at) "
            "VALUES('SSIS-406', 'SSIS-406', 'Test JP Sub', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )

    calls = {"n": 0}

    class _StubLLM:
        def is_configured(self) -> bool:
            return True

        def chat_complete(self, sys_p: str, user_p: str, **kw):
            assert kw["task_type"] == "subtitle_translate"
            requested = json.loads(user_p)
            assert set(requested) == {str(i) for i in range(20)}
            calls["n"] += 1
            return {"text": json.dumps({str(i): f"今天非常开心，谢谢你({i})。" for i in range(20)}, ensure_ascii=False)}

    ctx.subtitles.llm = _StubLLM()
    # The public request must pin the actual source before any model invocation.
    missing = client.post("/api/v1/subtitles/translate", headers=headers,
                          json={"canonical_key": "SSIS-406", "mode": "bilingual"})
    assert missing.status_code == 400 and not calls["n"]
    r1 = client.post(
        "/api/v1/subtitles/translate",
        headers=headers,
        json={"canonical_key": "SSIS-406", "source_sid": source_track["id"], "mode": "bilingual"},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["ok"] is True and d1["cached"] is False and d1["cues_translated"] == 20
    assert calls["n"] == 1

    # 2nd call hits permanent sha256 cache with 0 LLM calls!
    r2 = client.post(
        "/api/v1/subtitles/translate",
        headers=headers,
        json={"canonical_key": "SSIS-406", "source_sid": source_track["id"], "mode": "bilingual"},
    )
    assert r2.status_code == 200
    assert r2.json()["cached"] is True
    assert calls["n"] == 1

    # 6. LTX first-class badge & quality upgrade ladder
    assert MARK_ORDER == ("无码", "流出", "LTX", "破解", "中字", "4K")
    ident = parse_media_identity("SSIS-406-LTX-C-4K.mp4")
    assert "LTX" in ident.version_tags
    marks = compute_marks(ident.version_tags)
    assert marks == ["LTX", "中字", "4K"]

    sc_leak, _ = quality_score_of(["无码流出", "中字"])
    sc_ltx, _ = quality_score_of(["LTX", "中字"])
    sc_crack, _ = quality_score_of(["破解", "中字"])
    sc_std, _ = quality_score_of(["中字"])
    assert sc_leak > sc_ltx > sc_crack > sc_std


def test_03_5d_follow_radar_avwiki_noise_preset_and_federated_search(tmp_path: Path):
    app, client, headers = _make_app(tmp_path)
    ctx = app.state.ctx

    # Create 5D actor subscription with AVWIKI former-name discovery + new_only + noise preset
    r_sub = client.post(
        "/api/v1/radar/subscriptions",
        headers=headers,
        json={
            "kind": "actor",
            "target_value": "河北彩伽",
            "mode": "new_only",
            "noise_preset_enabled": True,
            "baseline_date": "2026-01-01",
            "fetch_avwiki": True,
        },
    )
    assert r_sub.status_code == 200
    sub = r_sub.json()["subscription"]
    assert sub["kind"] == "actor"
    assert "河北彩花" in sub["aliases"]

    # Add a studio subscription too
    r_sub2 = client.post(
        "/api/v1/radar/subscriptions",
        headers=headers,
        json={"kind": "studio", "target_value": "S1", "mode": "full_backfill", "noise_preset_enabled": True},
    )
    assert r_sub2.status_code == 200

    # Filter checks: old release blocked by new_only, BEST/VR noise blocked by preset, fresh normal passes!
    ok_old, _ = ctx.search_curate.matches_subscription_filters(sub, title="新作", release_date="2023-05-01")
    ok_noise, _ = ctx.search_curate.matches_subscription_filters(sub, title="河北彩伽 BEST 8時間合集", release_date="2026-06-01")
    ok_good, _ = ctx.search_curate.matches_subscription_filters(sub, title="河北彩伽 最新单体新作", release_date="2026-06-01")
    assert ok_old is False
    assert ok_noise is False
    assert ok_good is True

    # Federated discovery search tags owned items with `in_library` + `can_upgrade_ltx`
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, studio, created_at, updated_at) "
            "VALUES('SONE-100', 'SONE-100', '河北彩伽 S1 精选', 'S1', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
    metadata_only = client.get("/api/v1/discover/federated?q=SONE-100&sources=local").json()["items"]
    assert len(metadata_only) == 1 and metadata_only[0]["status"] == "new"
    assert metadata_only[0]["can_upgrade_ltx"] is False
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_sources(item_id, provider, library_key, file_path, created_at, updated_at) "
            "SELECT id,'local','local','/media/SONE-100.mp4',created_at,updated_at "
            "FROM catalog_items WHERE canonical_key='SONE-100'"
        )
    r_fed = client.get("/api/v1/discover/federated?q=SONE-100&sources=local")
    assert r_fed.status_code == 200
    items = r_fed.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "in_library"
    assert items[0]["can_upgrade_ltx"] is True


def test_04_mcp_25_tools_sse_present_to_client_and_onboarding(tmp_path: Path):
    app, client, headers = _make_app(tmp_path)
    ctx = app.state.ctx

    # Preserve all original 28 operations, including plugin co-creation.
    admin_tools = ctx.mcp.allowed_tools("admin")
    plugins = {"list_plugins", "configure_plugin", "invoke_plugin_action"}
    names = {item["name"] for item in admin_tools}
    from server.mcp.capabilities import NEW
    assert len(names) == len(admin_tools) == 52
    assert plugins <= names and len(names - plugins - NEW.keys()) == 25
    assert len(NEW) == 24 and NEW.keys() <= names
    assert plugins.intersection(t["name"] for t in ctx.mcp.allowed_tools("curate")) == {"list_plugins"}

    # Sync live client context
    r_ctx = client.put(
        "/api/v1/client-context",
        headers=headers,
        json={"page": "detail", "canonical_key": "SSIS-406", "playback_ms": 123000},
    )
    assert r_ctx.status_code == 200

    # Issue admin token and call MCP `get_client_context` + `present_to_client` + `list_libraries_and_groups`
    r_tok = client.post("/api/v1/auth/tokens", headers=headers, json={"name": "test-mcp", "scope": "admin"})
    assert r_tok.status_code == 200
    tok = r_tok.json()["token"]
    mcp_hdrs = {"Authorization": f"Bearer {tok}"}

    r_list = client.post("/mcp", headers=mcp_hdrs, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r_list.status_code == 200
    assert r_list.json()["result"]["tools"] == admin_tools
    assert ctx.mcp.call_tool("list_plugins", {}, scope="read")["ok"]

    r_gc = client.post(
        "/mcp",
        headers=mcp_hdrs,
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_client_context", "arguments": {}}},
    )
    assert r_gc.status_code == 200
    assert r_gc.json()["result"]["structuredContent"]["context"]["canonical_key"] == "SSIS-406"

    r_pres = client.post(
        "/mcp",
        headers=mcp_hdrs,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "present_to_client",
                "arguments": {
                    "view_type": "curated_stage",
                    "title": "今晚精选",
                    "payload": {"sections": [{"name": "暖光氛围", "items": ["SSIS-406"]}]},
                },
            },
        },
    )
    assert r_pres.status_code == 200
    st_out = r_pres.json()["result"]["structuredContent"]
    assert st_out["ok"] is True
    assert st_out["deep_link"].startswith("avera://ai-stage/")

    # 7-day snapshot readable via REST
    r_st = client.get(f"/api/v1/ai-stage/{st_out['stage_id']}")
    assert r_st.status_code == 200
    assert r_st.json()["stage"]["view_type"] == "curated_stage"

    # 30-second onboarding endpoint returns configs + prompt cards
    r_ob = client.get("/api/v1/mcp/onboarding")
    assert r_ob.status_code == 200
    assert r_ob.json()["tools_count"] == len(admin_tools)
    assert len(r_ob.json()["prompt_cards"]) >= 6


def test_05_mirrors_jvedio_housekeeping_and_gif_export(tmp_path: Path):
    app, client, headers = _make_app(tmp_path)
    ctx = app.state.ctx

    # 1. Mirror pool concurrent speed-test & auto-failover
    def _mirror_handler(req: httpx.Request) -> httpx.Response:
        if "busjav.blog" in str(req.url):
            return httpx.Response(200, text="ok")
        return httpx.Response(503, text="blocked")

    mgr = MirrorPoolManager(ctx.db, transport=httpx.MockTransport(_mirror_handler))
    st = mgr.speed_test_and_select(source="javbus", auto_switch=True)
    assert st["ok"] is True
    assert st["active"]["javbus"] == "https://www.busjav.blog"

    # 2. Jvedio v5 SQLite read-only dry-run & idempotent import
    jdb = tmp_path / "app_databases.sqlite"
    jconn = sqlite3.connect(jdb)
    jconn.execute("CREATE TABLE metadata (DataID INTEGER PRIMARY KEY, Title TEXT, Grade REAL, Label TEXT, Genre TEXT, ViewDate TEXT, Comment TEXT)")
    jconn.execute("CREATE TABLE metadata_video (DataID INTEGER PRIMARY KEY, VID TEXT)")
    jconn.execute("INSERT INTO metadata VALUES (1, 'Jvedio Sample', 4.5, '职场 剧情', '单体', '2026-01-05', '经典必看')")
    jconn.execute("INSERT INTO metadata_video VALUES (1, 'ipx-123')")
    jconn.commit()
    jconn.close()

    r_jdry = client.post("/api/v1/migration/jvedio/dry-run", headers=headers, json={"db_path": str(jdb)})
    assert r_jdry.status_code == 200
    assert r_jdry.json()["schema_kind"] == "jvedio_v5"
    assert r_jdry.json()["total_records"] == 1

    r_jrun = client.post("/api/v1/migration/jvedio/run", headers=headers, json={"db_path": str(jdb)})
    assert r_jrun.status_code == 200
    assert r_jrun.json()["imported_states"] == 1
    assert r_jrun.json()["imported_notes"] == 1
    with ctx.db.user_db() as uconn:
        assert uconn.execute("SELECT 1 FROM favorites WHERE canonical_key = 'IPX-123'").fetchone() is not None
        r_row = uconn.execute("SELECT score FROM user_ratings WHERE canonical_key = 'IPX-123'").fetchone()
        assert r_row is not None and int(r_row["score"]) == 4
        assert uconn.execute("SELECT 1 FROM history WHERE canonical_key = 'IPX-123' AND finished = 1").fetchone() is not None
        assert uconn.execute("SELECT 1 FROM collections WHERE name = 'Jvedio · 职场'").fetchone() is not None

    # 3. Empty dir & orphan .nfo cleanup (dry-run preview -> same-volume .avera_recycle)
    lib_root = tmp_path / "media_lib"
    good_dir = lib_root / "SSIS-500"
    empty_dir = lib_root / "EMPTY_FOLDER"
    orphan_dir = lib_root / "ORPHAN_FOLDER"
    good_dir.mkdir(parents=True)
    empty_dir.mkdir(parents=True)
    orphan_dir.mkdir(parents=True)
    (good_dir / "SSIS-500.mp4").write_bytes(b"fake-video")
    (orphan_dir / "OLD-999.nfo").write_text("<movie/>", encoding="utf-8")

    r_lib = client.post(
        "/api/v1/libraries",
        headers=headers,
        json={"library_key": "test-local", "name": "TestLocal", "provider": "local", "root_path": str(lib_root)},
    )
    assert r_lib.status_code == 200

    r_hk = client.get("/api/v1/housekeeping/preview")
    assert r_hk.status_code == 200
    hk_data = r_hk.json()
    assert hk_data["empty_dir_count"] == 1
    assert hk_data["orphan_file_count"] == 1

    paths_to_clean = [x["path"] for x in hk_data["empty_dirs"] + hk_data["orphan_files"]]
    r_exec = client.post("/api/v1/housekeeping/execute", headers=headers, json={"paths": paths_to_clean, "dry_run": False})
    assert r_exec.status_code == 200
    assert r_exec.json()["moved_count"] == 2
    assert (good_dir / "SSIS-500.mp4").is_file()
    assert not empty_dir.exists()
    assert (lib_root / ".avera_recycle").is_dir()

    # 4. 720p HD GIF clip export (real ffmpeg test if ffmpeg installed)
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        real_mp4 = good_dir / "REAL-GIF-001.mp4"
        subprocess.run(
            [ffmpeg_bin, "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(real_mp4)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        with ctx.db.catalog_db() as cconn:
            cur = cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, created_at, updated_at) "
                "VALUES('GIF-001', 'GIF-001', 'GIF Test', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
            )
            iid = cur.lastrowid
            cconn.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, external_id, file_path, is_online, created_at, updated_at) "
                "VALUES(?, ?, 'local', ?, ?, 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
                (iid, r_lib.json()["library_key"], str(real_mp4), str(real_mp4)),
            )
        r_gif = client.post(f"/api/v1/items/{iid}/gif", headers=headers, json={"start_sec": 0, "duration_sec": 3})
        assert r_gif.status_code == 200
        gdata = r_gif.json()
        assert gdata["ok"] is True
        assert gdata["size_bytes"] > 100
        r_dl = client.get(gdata["download_url"])
        assert r_dl.status_code == 200
        assert r_dl.headers["content-type"].startswith("image/gif")
