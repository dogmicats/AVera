"""Comprehensive regression tests for the Pre-M3.5 Full-Repo 18-Item Audit Zero-Out."""

from __future__ import annotations

import datetime as dt
import errno
import io
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from server.ai.llm_core import LLMFuseTrippedError
from server.ai.subtitles import _parse_ass_cues
from server.ai.vision import VisionIntelligenceService
from server.app import create_app
from server.config import AveraSettings, PathMapper, ProxyRouter
from server.db.backup import BackupManager
from server.db.canonical import parse_media_identity
from server.db.connection import DatabaseManager, SchemaUpgradeError, utc_now_iso
from server.media.streaming import direct_play_response
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from server.providers.emby_jellyfin import EmbyJellyfinProvider
from server.providers.fs_probe import PathState, ProbeResult
from server.providers.legacy_amane import LegacyAmaneProvider
from server.providers.local_dir import LocalDirProvider
from server.scraper.organizer import extract_disc_part


def _make_png_bytes(w: int, h: int, color: tuple[int, int, int] = (200, 80, 120)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_app_client(tmp_path: Path) -> tuple[TestClient, Any]:
    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        signing_secret="audit-test-secret",
        admin_password_init="AdminPass123!",
        watchdog_interval_sec=3600.0,
    )
    app = create_app(cfg)
    return TestClient(app), app.state.ctx


def _login_headers(client: TestClient, username: str = "admin", password: str = "AdminPass123!") -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['bearer_token']}"}


# ---------------------------------------------------------------------------
# Item #1: list_sessions omits plaintext session_id; revoke_session blocks short/wildcard prefixes
# ---------------------------------------------------------------------------
def test_item1_session_ref_no_plaintext_and_short_prefix_blocked(tmp_path: Path) -> None:
    client, ctx = _make_app_client(tmp_path)
    r1 = client.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPass123!", "device_name": "Dev1"})
    r2 = client.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPass123!", "device_name": "Dev2"})
    hdr1 = {"Authorization": f"Bearer {r1.json()['bearer_token']}"}

    sessions = client.get("/api/v1/auth/sessions", headers=hdr1).json()["items"]
    assert len(sessions) == 2
    for s in sessions:
        assert "session_id" not in s
        assert len(s["session_ref"]) == 12

    # Short / empty / wildcard prefixes MUST be rejected and revoke zero sessions
    assert ctx.auth.revoke_session("") is False
    assert ctx.auth.revoke_session("abc") is False
    assert ctx.auth.revoke_session("abcdef%12345") is False
    assert len(client.get("/api/v1/auth/sessions", headers=hdr1).json()["items"]) == 2

    # Exact 12-char session_ref revokes ONLY the targeted session
    target_ref = next(s["session_ref"] for s in sessions if s["device_name"] == "Dev2")
    assert client.delete(f"/api/v1/auth/sessions/{target_ref}", headers=hdr1).status_code == 200
    all_after = client.get("/api/v1/auth/sessions", headers=hdr1).json()["items"]
    active = [s for s in all_after if not s.get("revoked_at")]
    assert len(active) == 1
    assert active[0]["device_name"] == "Dev1"
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {r2.json()['bearer_token']}"}).status_code == 401


# ---------------------------------------------------------------------------
# Item #2: RBAC meta-override, thumbnail path whitelist, dangerous plugin admin guard
# ---------------------------------------------------------------------------
def test_item2_rbac_meta_override_thumb_whitelist_and_dangerous_plugin(tmp_path: Path) -> None:
    client, ctx = _make_app_client(tmp_path)
    admin_hdr = _login_headers(client)

    # Create viewer account
    ctx.auth.create_user("viewer1", "ViewerPass123!", role="viewer")
    viewer_hdr = _login_headers(client, "viewer1", "ViewerPass123!")

    with ctx.db.catalog_db() as cconn:
        item_id = upsert_catalog_item(cconn, canonical_key="SSIS-406", number="SSIS-406", title="Demo")

    # Viewer cannot override global catalog metadata; admin can
    r_v = client.put("/api/v1/user/meta-override/SSIS-406", json={"title": "Hacked"}, headers=viewer_hdr)
    assert r_v.status_code == 403
    r_a = client.put("/api/v1/user/meta-override/SSIS-406", json={"title": "Curated"}, headers=admin_hdr)
    assert r_a.status_code == 200

    # Thumbnail path outside allowed roots or non-image extension MUST return 403
    secret_txt = tmp_path / "secret.txt"
    secret_txt.write_text("top-secret", encoding="utf-8")
    outside_png = tmp_path / "outside.png"
    outside_png.write_bytes(_make_png_bytes(64, 64))

    for bad_path in (str(secret_txt), str(outside_png)):
        with ctx.db.catalog_db() as cconn:
            cconn.execute("UPDATE catalog_items SET poster_path = ? WHERE id = ?", (bad_path, item_id))
        r_thumb = client.get(f"/api/v1/media/thumb/{item_id}", headers=admin_hdr)
        assert r_thumb.status_code == 403

    # Dangerous plugin (local_delete) action MUST reject viewer with 403
    r_plug = client.post(
        "/api/v1/plugins/local_delete/actions/delete_source",
        json={"source_id": 1},
        headers=viewer_hdr,
    )
    assert r_plug.status_code == 403


# ---------------------------------------------------------------------------
# Item #3: LLM subtitles signature, return key, fuse propagation & plot_split backfill pool
# ---------------------------------------------------------------------------
def test_item3_llm_subtitles_signature_fuse_and_plot_split_pool(tmp_path: Path, monkeypatch) -> None:
    _client, ctx = _make_app_client(tmp_path)
    with ctx.db.catalog_db() as cconn:
        upsert_catalog_item(cconn, canonical_key="IPZZ-301", number="IPZZ-301", title="Sub Test")

    sub_file = ctx.settings.subtitles_dir / "IPZZ-301.srt"
    # Provide >= 30 cues so MIN_PLOT_LINES is satisfied and real LLM path triggers
    srt_lines = []
    for i in range(1, 36):
        srt_lines.append(f"{i}\n00:{i:02d}:01,000 --> 00:{i:02d}:05,000\n办公室加班的第{i}段真实对白内容\n")
    sub_file.write_text("\n".join(srt_lines), encoding="utf-8")

    # Configure non-empty base_url so LLM path activates
    ctx.llm.cfg.base_url = "http://mock-llm.local/v1"
    ctx.llm.cfg.model = "mock-chat"

    seen_calls: list[dict[str, Any]] = []

    def fake_chat_complete(
        *,
        task_type: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        ignore_window: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        seen_calls.append({"task_type": task_type, "system": system_prompt, "user": user_prompt})
        if task_type == "plot_split":
            payload = {
                "summary": "真实LLM剧情摘要",
                "ai_tags": ["职场"],
                "chapters": [{"title": "加班相遇", "kind": "plot", "start_line": 1, "end_line": 8, "quote_line": 2, "detail": "办公室加班剧情"}],
            }
            return {"ok": True, "text": json.dumps(payload, ensure_ascii=False)}
        payload = {"pages": [{"page": 1, "scene_title": "开场", "narration": "LLM视觉小说段落", "quote": "办公室加班", "start_ms": 61000}]}
        return {"ok": True, "text": json.dumps(payload, ensure_ascii=False)}

    monkeypatch.setattr(ctx.llm, "chat_complete", fake_chat_complete)

    res = ctx.subtitles.analyze_chapters("IPZZ-301", force=True)
    assert res["ok"] is True
    assert res["summary"] == "真实LLM剧情摘要"
    assert res["chapters"][0]["title"] == "加班相遇"

    story = ctx.subtitles.get_or_generate_story("IPZZ-301", regenerate=True)
    assert story["ok"] is True
    assert story["pages"][0]["narration"] == "LLM视觉小说段落"
    assert len(seen_calls) >= 2  # plot_split + ultimate Stage A bible & Stage B writer

    # LLMFuseTrippedError MUST NOT be silently swallowed
    def tripped(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise LLMFuseTrippedError("今日预算已达上限")

    monkeypatch.setattr(ctx.llm, "chat_complete", tripped)
    res_fuse = ctx.subtitles.analyze_chapters("IPZZ-301", force=True)
    assert res_fuse["ok"] is False
    assert res_fuse["fuse_tripped"] is True

    # plot_split counted in backfill budget pool
    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO llm_usage_log(task_type, model, tok_in, tok_out, cost, status, note, created_at) "
            "VALUES('plot_split', 'test', 100, 50, 0.0, 'ok', '', ?)",
            (utc_now_iso(),),
        )
    usage_backfill = ctx.llm.today_usage(pool="backfill")
    usage_light = ctx.llm.today_usage(pool="light")
    assert usage_backfill["calls"] >= 1
    assert usage_light["calls"] == 0


# ---------------------------------------------------------------------------
# Item #4: -C Chinese subtitle suffix NEVER misclassified as CD3
# ---------------------------------------------------------------------------
def test_item4_dash_c_never_cd3() -> None:
    id_c = parse_media_identity("SSIS-406-C.mp4")
    assert id_c.canonical_key == "SSIS-406"
    assert id_c.disc_part == ""
    assert "中字" in id_c.version_tags
    assert extract_disc_part("SSIS-406-C.mp4") == ""

    id_uc = parse_media_identity("SSIS-406-UC.mp4")
    assert id_uc.disc_part == ""
    assert "中字" in id_uc.version_tags and "破解" in id_uc.version_tags

    id_cd2 = parse_media_identity("SSIS-406-CD2-C.mp4")
    assert id_cd2.disc_part == "CD2"
    assert extract_disc_part("SSIS-406-CD2-C.mp4") == "-CD2"

    id_b = parse_media_identity("SSIS-406-B.mp4")
    assert id_b.disc_part == "CD2"


# ---------------------------------------------------------------------------
# Item #5: Dockerfile completeness
# ---------------------------------------------------------------------------
def test_item5_dockerfile_hardening() -> None:
    df = (Path(__file__).resolve().parents[1] / "deploy" / "Dockerfile").read_text(encoding="utf-8")
    for required in ("tzdata", "apps/userscript", "plugins-examples", "AVERA_PLUGINS_DIR=/plugins", ".[vision]"):
        assert required in df, f"Missing {required!r} in deploy/Dockerfile"


# ---------------------------------------------------------------------------
# Item #6 & #7: Real legacy-fused daily recommender + zero 10k-catalog LIMIT truncations
# ---------------------------------------------------------------------------
def test_item6_and_item7_daily_recommender_and_full_catalog_search(tmp_path: Path) -> None:
    _client, ctx = _make_app_client(tmp_path)
    with ctx.db.catalog_db() as cconn:
        # Insert 230 items; target needle is item #1 (would be dropped by any LIMIT 200!)
        upsert_catalog_item(
            cconn,
            canonical_key="NEEDLE-001",
            number="NEEDLE-001",
            title="绝密星辰办公室",
            actors=["三上悠亚"],
            tags=["职场", "剧情"],
            release_date="2025-05-01",
            fanart_path="fanart.jpg",
        )
        for i in range(2, 231):
            upsert_catalog_item(
                cconn,
                canonical_key=f"DEMO-{i:03d}",
                number=f"DEMO-{i:03d}",
                title=f"普通测试片 {i}",
                actors=["演员甲" if i % 2 == 0 else "演员乙"],
                tags=["日常"],
                release_date="2024-01-01",
            )
    with ctx.db.user_db() as uconn:
        now = utc_now_iso()
        uconn.execute("INSERT INTO favorites(user_id, canonical_key, created_at) VALUES(1, 'DEMO-002', ?)", (now,))
        uconn.execute(
            "INSERT INTO history(user_id, canonical_key, position, duration, played_at, client_ts, finished, plays) "
            "VALUES(1, 'DEMO-003', 500, 1000, ?, 0, 1, 2)",
            (now,),
        )
        uconn.execute(
            "INSERT INTO tombstone_ledger(user_id, canonical_key, reason, source, created_at) "
            "VALUES(1, 'DEMO-004', 'skipped', 'test', ?)",
            (now,),
        )

    # Item #6: Date-fixed determinism + watched/tombstone exclusion + reason_text + explore_ratio
    d1 = ctx.search_curate.build_daily_recommendations(limit=12, date_iso="2026-12-09", preset="balanced")
    d2 = ctx.search_curate.build_daily_recommendations(limit=12, date_iso="2026-12-09", preset="balanced")
    assert len(d1) == 12
    assert [x["canonical_key"] for x in d1] == [x["canonical_key"] for x in d2]
    cks = {x["canonical_key"] for x in d1}
    assert "DEMO-003" not in cks and "DEMO-004" not in cks
    assert all(x.get("reason") and x.get("reason_text") for x in d1)

    # Item #7: FTS5 3D search reaches item #1 beyond 200 items
    sr = ctx.search_curate.search_3d("绝密星辰办公室", limit=10)
    assert any(it["canonical_key"] == "NEEDLE-001" for it in sr["films"])

    # Item #7: Caretaker cover_polish advances cursor_id across runs
    r1 = ctx.caretaker.run_job("cover_polish")
    r2 = ctx.caretaker.run_job("cover_polish")
    assert r2["stats"]["cursor_id"] > r1["stats"]["cursor_id"]


# ---------------------------------------------------------------------------
# Item #8: 128KB header image_dims + blindbox forbids single-image self-pairing & ratio mismatch
# ---------------------------------------------------------------------------
def test_item8_image_dims_and_blindbox_no_self_pairing(tmp_path: Path) -> None:
    portrait_p = tmp_path / "portrait.png"
    landscape_p = tmp_path / "landscape.png"
    portrait_p.write_bytes(_make_png_bytes(180, 270))
    landscape_p.write_bytes(_make_png_bytes(480, 270))

    assert VisionIntelligenceService.parse_image_size(portrait_p.read_bytes()) == (180, 270)
    assert VisionIntelligenceService.parse_image_size(landscape_p.read_bytes()) == (480, 270)

    _client, ctx = _make_app_client(tmp_path)
    # Single still MUST NOT self-pair
    with ctx.db.catalog_db() as cconn:
        upsert_catalog_item(
            cconn,
            canonical_key="SINGLE-01",
            number="SINGLE-01",
            title="Only One Still",
            actors=["solo"],
            extrafanart=[str(portrait_p)],
        )
    bb_single = ctx.vision.build_contrast_blindbox(limit=5)
    assert all(x["canonical_key"] != "SINGLE-01" for x in bb_single["items"])

    # Mismatched portrait vs landscape MUST NOT pair!
    with ctx.db.catalog_db() as cconn:
        upsert_catalog_item(
            cconn,
            canonical_key="MISMATCH-01",
            number="MISMATCH-01",
            title="Portrait vs Landscape",
            actors=["mis"],
            poster_path=str(portrait_p),
            extrafanart=[str(landscape_p)],
        )
    bb_mis = ctx.vision.build_contrast_blindbox(limit=5)
    assert all(x["canonical_key"] != "MISMATCH-01" for x in bb_mis["items"])

    # Two matching-aspect stills DO pair cleanly!
    portrait_p2 = tmp_path / "portrait2.png"
    portrait_p2.write_bytes(_make_png_bytes(200, 300, color=(40, 120, 210)))
    with ctx.db.catalog_db() as cconn:
        upsert_catalog_item(
            cconn,
            canonical_key="PAIR-OK",
            number="PAIR-OK",
            title="Matched Pair",
            actors=["pair"],
            extrafanart=[str(portrait_p), str(portrait_p2)],
        )
    bb = ctx.vision.build_contrast_blindbox(limit=5)
    hit = next((x for x in bb["items"] if x["canonical_key"] == "PAIR-OK"), None)
    assert hit is not None
    assert hit["front"]["url"] != hit["back"]["url"]
    assert hit["front"]["dims"] == [180, 270]
    assert hit["back"]["dims"] == [200, 300]


# ---------------------------------------------------------------------------
# Item #9: CSRF exact netloc check & MCP Cookie CSRF enforcement
# ---------------------------------------------------------------------------
def test_item9_csrf_exact_netloc_and_mcp_cookie_csrf(tmp_path: Path) -> None:
    client, _ctx = _make_app_client(tmp_path)
    login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPass123!"})
    csrf = login.json()["csrf_token"]

    # Prefix-spoofed Origin MUST be rejected with 403
    r_spoof = client.put(
        "/api/v1/user/favorites/SSIS-406",
        headers={"X-AVera-CSRF": csrf, "Origin": "http://testserver.evil.com"},
    )
    assert r_spoof.status_code == 403

    # POST /mcp via Cookie WITHOUT CSRF MUST fail 403; WITH CSRF MUST pass 200
    mcp_body = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    r_no_csrf = client.post("/mcp", json=mcp_body)
    assert r_no_csrf.status_code == 403

    r_ok = client.post("/mcp", json=mcp_body, headers={"X-AVera-CSRF": csrf})
    assert r_ok.status_code == 200
    assert r_ok.json()["result"]["serverInfo"]["name"] == "avera-mcp"


# ---------------------------------------------------------------------------
# Item #10: Full portable backup kinds, selective replace & non-destructive rollback slot
# ---------------------------------------------------------------------------
def test_item10_portable_backup_full_kinds_selective_replace_and_rollback(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    bm = BackupManager(db, tmp_path / "backups", retention=5)
    now = utc_now_iso()

    with db.user_db() as uconn:
        uconn.execute("INSERT INTO favorites(user_id, canonical_key, created_at) VALUES(1, 'SSIS-101', ?)", (now,))
        uconn.execute("INSERT INTO annotations(user_id, canonical_key, file_key, t_ms, body, created_at) VALUES(1, 'SSIS-101', '', 12000, '高光台词', ?)", (now,))
        uconn.execute("INSERT INTO user_comments(user_id, canonical_key, body, created_at, updated_at) VALUES(1, 'SSIS-101', '神作影评', ?, ?)", (now, now))
        uconn.execute("INSERT INTO frame_picks(user_id, canonical_key, file_id, ms, strong, created_at) VALUES(1, 'SSIS-101', 0, 45000, 1, ?)", (now,))
        uconn.execute("INSERT INTO tier_snapshot(user_id, filters, payload, summary, title, thumbs, created_at, picked) VALUES(1, '{}', '{}', 'S级', '年度榜', '[]', ?, 1)", (now,))
        uconn.execute("INSERT INTO media_chapters(canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at) VALUES('SSIS-101', 'abc', 'v1', '摘要', '[]', 'ok', ?)", (now,))
        uconn.execute("INSERT INTO smart_collections(user_id, name, description, rules_json, created_at, updated_at) VALUES(1, '高分', '', '{}', ?, ?)", (now, now))
        cur = uconn.execute("INSERT INTO moment_playlists(user_id, name, description, created_at, updated_at) VALUES(1, '精选集', '', ?, ?)", (now, now))
        uconn.execute("INSERT INTO moment_playlist_items(playlist_id, canonical_key, label, start_ms, end_ms, quote_text, sort_order, created_at) VALUES(?, 'SSIS-101', '开场', 0, 5000, 'hi', 0, ?)", (cur.lastrowid, now))
        uconn.execute("INSERT INTO radar_follows(user_id, actor_key, created_at) VALUES(1, '三上悠亚', ?)", (now,))
        uconn.execute("INSERT INTO meta_override(user_id, canonical_key, fields_json, cover, updated_at) VALUES(1, 'SSIS-101', '{\"title\":\"锁定标题\"}', '', ?)", (now,))

    exported = bm.export_portable(user_id=1)
    for k in ("favorites", "annotations", "user_comments", "frame_picks", "tier_snapshots", "ai_chapters", "smart_collections", "moment_playlists", "radar_follows", "meta_overrides"):
        assert exported["counts"][k] == 1, f"Expected 1 for {k}"

    # Selective replace of ONLY favorites MUST preserve annotations & user_comments!
    partial_payload = {"format": exported["format"], "items": [{"canonical_key": "NEW-999", "favorite_at": now}]}
    bm.import_portable(partial_payload, mode="replace", dry_run=False, kinds={"favorites"}, user_id=1)
    with db.user_db() as uconn:
        favs = [r[0] for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id=1").fetchall()]
        ann_n = uconn.execute("SELECT COUNT(*) FROM annotations WHERE user_id=1").fetchone()[0]
        cm_n = uconn.execute("SELECT COUNT(*) FROM user_comments WHERE user_id=1").fetchone()[0]
    assert favs == ["NEW-999"]
    assert ann_n == 1 and cm_n == 1

    # Rollback MUST restore SSIS-101 WITHOUT creating/overwriting a new pre_import snapshot
    snaps_before = sorted(bm.backups_dir.glob("pre_import_*.json"))
    rb = bm.rollback_last_import(user_id=1)
    snaps_after = sorted(bm.backups_dir.glob("pre_import_*.json"))
    assert rb["ok"] is True
    assert snaps_before == snaps_after
    with db.user_db() as uconn:
        favs2 = [r[0] for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id=1").fetchall()]
    assert favs2 == ["SSIS-101"]


# ---------------------------------------------------------------------------
# Item #11: Emby user_id param, remote HTTP poster cache, and remote stream fallback
# ---------------------------------------------------------------------------
def test_item11_emby_user_id_remote_thumb_and_stream_fallback(tmp_path: Path, monkeypatch) -> None:
    client, ctx = _make_app_client(tmp_path)
    admin_hdr = _login_headers(client)

    def emby_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/Users"):
            return httpx.Response(200, json=[{"Id": "u1", "Name": "alice"}])
        if request.url.path.endswith("/Items"):
            return httpx.Response(200, json={
                "TotalRecordCount": 1,
                "Items": [{
                    "Id": "emby-99",
                    "Name": "EMBY-099",
                    "Path": "/nonexistent/nas/EMBY-099.mp4",
                    "UserData": {"IsFavorite": True, "PlaybackPositionTicks": 600_000_000, "Played": False},
                }],
            })
        return httpx.Response(404)

    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('emby-lan', 'LAN Emby', 'emby', 'http://emby.lan:8096', ?, ?, ?)",
            (json.dumps({"base_url": "http://emby.lan:8096", "api_key": "emby-secret-key"}), utc_now_iso(), utc_now_iso()),
        )

    prov = EmbyJellyfinProvider(ctx.db, ctx.proxy_router, ctx.path_mapper, transport=httpx.MockTransport(emby_handler))
    res = prov.sync_library(
        library_key="emby-lan",
        base_url="http://emby.lan:8096",
        api_key="emby-secret-key",
        user_id=2,
    )
    assert res["ok"] is True and res["items_synced"] == 1
    with ctx.db.user_db() as uconn:
        assert uconn.execute("SELECT COUNT(*) FROM favorites WHERE user_id = 2 AND canonical_key = 'EMBY-099'").fetchone()[0] == 1
        assert uconn.execute("SELECT COUNT(*) FROM history WHERE user_id = 2 AND canonical_key = 'EMBY-099'").fetchone()[0] == 1

    with ctx.db.catalog_db() as cconn:
        item = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = 'EMBY-099'").fetchone()
        src = cconn.execute("SELECT id FROM catalog_sources WHERE item_id = ?", (item["id"],)).fetchone()

    # Remote fallback keeps credentials on the server while serving the synced stream.
    original_async_client = httpx.AsyncClient

    def playback(req: httpx.Request) -> httpx.Response:
        assert str(req.url) == "http://emby.lan:8096/Videos/emby-99/stream?static=true"
        assert req.headers["X-Emby-Token"] == "emby-secret-key"
        return httpx.Response(200, content=b"video", headers={"Content-Type": "video/mp4"})

    with monkeypatch.context() as patch:
        patch.setattr(httpx, "AsyncClient", lambda **kw: original_async_client(
            transport=httpx.MockTransport(playback), **kw,
        ))
        r_play = client.get(f"/api/v1/media/play/{src['id']}", headers=admin_hdr, follow_redirects=False)
    assert r_play.status_code == 200 and r_play.content == b"video"
    assert "location" not in r_play.headers and "emby-secret-key" not in str(r_play.headers)

    # Remote HTTP poster cached into assets_dir/posters/remote_*.png and rendered as WebP
    png_bytes = _make_png_bytes(120, 180)
    orig_client_cls = httpx.Client

    def mock_client_factory(*args: Any, **kwargs: Any) -> httpx.Client:
        def _img_handler(req: httpx.Request) -> httpx.Response:
            assert req.headers.get("X-Emby-Token") == "emby-secret-key"
            return httpx.Response(200, content=png_bytes, headers={"content-type": "image/png"})
        kwargs["transport"] = httpx.MockTransport(_img_handler)
        return orig_client_cls(**kwargs)

    monkeypatch.setattr("server.api.v1.router.httpx.Client", mock_client_factory)
    r_thumb = client.get(f"/api/v1/media/thumb/{item['id']}", headers=admin_hdr)
    assert r_thumb.status_code == 200
    assert r_thumb.headers["content-type"] == "image/webp"


# ---------------------------------------------------------------------------
# Item #12: Caretaker scheduled dispatcher + periodic maintenance (hot backup & housekeeping)
# ---------------------------------------------------------------------------
def test_item12_scheduled_caretaker_and_periodic_maintenance(tmp_path: Path) -> None:
    _client, ctx = _make_app_client(tmp_path)

    # Daytime local time (14:00): only 'immediate' job (ai_warmup) runs; 'night_only' & 'manual' skipped
    day_local = dt.datetime(2026, 12, 9, 14, 0, tzinfo=dt.datetime.now().astimezone().tzinfo)
    ran_day = ctx.caretaker.run_due_scheduled_jobs(now=day_local.astimezone(dt.timezone.utc))
    ran_day_ids = {x["job_id"] for x in ran_day}
    assert "ai_warmup" in ran_day_ids
    assert "subtitle_backfill" not in ran_day_ids
    assert "file_organizer" not in ran_day_ids

    # Nighttime local time (03:00): night_only jobs also run
    night_local = dt.datetime(2026, 12, 10, 3, 0, tzinfo=dt.datetime.now().astimezone().tzinfo)
    ran_night = ctx.caretaker.run_due_scheduled_jobs(now=night_local.astimezone(dt.timezone.utc))
    ran_night_ids = {x["job_id"] for x in ran_night}
    assert "subtitle_backfill" in ran_night_ids
    assert "quality_scan" in ran_night_ids

    # Periodic maintenance runs once, then skips within 24h
    m1 = ctx.run_periodic_maintenance(now=dt.datetime(2026, 12, 9, 2, 0, tzinfo=dt.timezone.utc))
    assert m1["ok"] is True and m1["skipped"] is False and m1["backup_file"]
    m2 = ctx.run_periodic_maintenance(now=dt.datetime(2026, 12, 9, 10, 0, tzinfo=dt.timezone.utc))
    assert m2["ok"] is True and m2["skipped"] is True


# ---------------------------------------------------------------------------
# Item #13: ASS/SSA dynamic [Events] Format: column parsing
# ---------------------------------------------------------------------------
def test_item13_ass_dynamic_format_columns() -> None:
    # Deliberately reordered Format: Text before End, Start at index 3!
    ass_text = (
        "[Script Info]\nTitle: Reordered\n\n"
        "[Events]\n"
        "Format: Layer, End, Style, Start, Text\n"
        "Dialogue: 0,0:01:05.50,Default,0:01:00.00,{\\i1}第一句台词,带逗号\n"
    )
    cues = _parse_ass_cues(ass_text)
    assert len(cues) == 1
    assert cues[0].start_ms == 60000
    assert cues[0].end_ms == 65500
    assert cues[0].text == "第一句台词,带逗号"


# ---------------------------------------------------------------------------
# Item #14: FUSE ENOTCONN -> 503 vs ENOENT -> 404 + LocalDir single scandir per parent
# ---------------------------------------------------------------------------
def test_item14_fuse_probe_503_vs_404_and_scandir_cache(tmp_path: Path, monkeypatch) -> None:
    _client, ctx = _make_app_client(tmp_path)

    class _DummyReq:
        method = "GET"
        headers: dict[str, str] = {}

    monkeypatch.setattr(
        "server.media.streaming.probe_path",
        lambda _p: ProbeResult(state=PathState.MOUNT_UNAVAILABLE, errno_code=errno.ENOTCONN, detail="ENOTCONN"),
    )
    with pytest.raises(HTTPException) as ei503:
        direct_play_response(tmp_path / "x.mp4", _DummyReq())  # type: ignore[arg-type]
    assert ei503.value.status_code == 503

    monkeypatch.setattr(
        "server.media.streaming.probe_path",
        lambda _p: ProbeResult(state=PathState.MISSING, errno_code=errno.ENOENT, detail="ENOENT"),
    )
    with pytest.raises(HTTPException) as ei404:
        direct_play_response(tmp_path / "x.mp4", _DummyReq())  # type: ignore[arg-type]
    assert ei404.value.status_code == 404

    # Quality recycle bin respects MOUNT_UNAVAILABLE without marking offline
    with ctx.db.catalog_db() as cconn:
        iid = upsert_catalog_item(cconn, canonical_key="FUSE-001", number="FUSE-001", title="Fuse")
        sid = upsert_catalog_source(
            cconn,
            item_id=iid,
            provider="local",
            external_id=str(tmp_path / "fuse.mp4"),
            library_key="lib-fuse",
            file_path=str(tmp_path / "fuse.mp4"),
            is_online=True,
        )
    monkeypatch.setattr(
        "server.scraper.quality.probe_path",
        lambda _p: ProbeResult(state=PathState.MOUNT_UNAVAILABLE, errno_code=errno.ENOTCONN, detail="ENOTCONN"),
    )
    qres = ctx.quality.move_to_recycle_bin(sid, confirmed=True)
    assert qres["ok"] is False and qres["mount_unavailable"] is True
    with ctx.db.catalog_db() as cconn:
        assert int(cconn.execute("SELECT is_online FROM catalog_sources WHERE id = ?", (sid,)).fetchone()[0]) == 1

    # LocalDirProvider per-parent scandir cache: 15 files in 1 flat dir => O(1) scandir calls (not O(N))!
    flat = tmp_path / "flat_lib"
    flat.mkdir()
    for i in range(15):
        (flat / f"SCAN-{i:03d}.mp4").write_bytes(b"0" * 16)
    (flat / "SCAN-001.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n", encoding="utf-8")

    scandir_calls = 0
    real_scandir = os.scandir

    def counting_scandir(path: Any = "."):
        nonlocal scandir_calls
        if Path(path).resolve() == flat.resolve():
            scandir_calls += 1
        return real_scandir(path)

    monkeypatch.setattr("server.providers.local_dir.os.scandir", counting_scandir)
    lp = LocalDirProvider(ctx.db)
    sres = lp.scan_library("flat-lib", flat)
    assert sres["scanned"] == 15
    # rglob uses 1-2 scandirs + _scan_dir_once uses strictly 1 (never 15+!)
    assert scandir_calls <= 3


# ---------------------------------------------------------------------------
# Item #15: PRAGMA quick_check corruption interception
# ---------------------------------------------------------------------------
def test_item15_quick_check_corruption_interception(tmp_path: Path) -> None:
    db_dir = tmp_path / "corrupt_db"
    db_dir.mkdir()
    (db_dir / "catalog.db").write_bytes(b"NOT A VALID SQLITE DATABASE FILE" * 100)
    db = DatabaseManager(db_dir, tmp_path / "backups")
    with pytest.raises(SchemaUpgradeError, match="损坏|quick_check"):
        db.init_and_migrate()


# ---------------------------------------------------------------------------
# Item #16: Legacy comment dedupe, translator FTS refresh, and stale actor link cleanup
# ---------------------------------------------------------------------------
def test_item16_data_hygiene_comments_fts_and_stale_actors(tmp_path: Path, monkeypatch) -> None:
    _client, ctx = _make_app_client(tmp_path)

    # 1. Legacy comments dedupe across repeated imports
    leg_db = tmp_path / "legacy_amane.db"
    with sqlite3.connect(leg_db) as lc:
        lc.execute("CREATE TABLE libraries (id INTEGER PRIMARY KEY, name TEXT, root_path TEXT)")
        lc.execute("INSERT INTO libraries VALUES(1, '本地库', '/media')")
        lc.execute("CREATE TABLE metadata (id INTEGER PRIMARY KEY, number TEXT, title TEXT, original_title TEXT, plot TEXT, actors TEXT, tags TEXT, studio TEXT, series TEXT, release TEXT, runtime INTEGER, score REAL, cover TEXT, fanart TEXT)")
        lc.execute("INSERT INTO metadata VALUES(1, 'HYG-001', 'Title', '', '', '[]', '[]', '', '', '2025-01-01', 100, 4.5, '', '')")
        lc.execute("CREATE TABLE media_files (id INTEGER PRIMARY KEY, metadata_id INTEGER, library_id INTEGER, path TEXT, size INTEGER, duration INTEGER)")
        lc.execute("INSERT INTO media_files VALUES(1, 1, 1, '/media/HYG-001.mp4', 100, 100)")
        lc.execute("CREATE TABLE comments (id INTEGER PRIMARY KEY, metadata_id INTEGER, body TEXT, created_at TEXT, updated_at TEXT)")
        lc.execute("INSERT INTO comments VALUES(1, 1, '唯一旧评论', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z')")

    lp = LegacyAmaneProvider(ctx.db, PathMapper())
    lp.import_catalog(leg_db)
    lp.import_catalog(leg_db)
    with ctx.db.catalog_db() as cconn:
        cnt = cconn.execute("SELECT COUNT(*) FROM catalog_comments WHERE canonical_key = 'HYG-001'").fetchone()[0]
    assert cnt == 1

    # 2. Translator backfill refreshes catalog_fts so Chinese title becomes searchable
    with ctx.db.catalog_db() as cconn:
        upsert_catalog_item(cconn, canonical_key="TR-001", number="TR-001", title="新人デビュー秘密の物語")
    monkeypatch.setattr(
        ctx.translator,
        "translate_field",
        lambda _txt, _f, ignore_window=False, **_kw: {"ok": True, "status": "translated", "text": "新人出道秘密物语", "cached": False},
    )
    assert not any(r["canonical_key"] == "TR-001" for r in ctx.translator.scan_candidates())
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO watch_later(user_id,canonical_key,created_at) VALUES(1,'TR-001',?)", (utc_now_iso(),))
    tres = ctx.translator.backfill_batch(limit=5, ignore_window=True)
    assert tres["translated"] >= 1
    with ctx.db.catalog_db() as cconn:
        fts_hits = cconn.execute("SELECT canonical_key FROM catalog_fts WHERE catalog_fts MATCH ?", ("新人出道秘密物语",)).fetchall()
    assert any(r["canonical_key"] == "TR-001" for r in fts_hits)

    # 3. Updating actors cleans up stale item_actors links
    with ctx.db.catalog_db() as cconn:
        iid = upsert_catalog_item(cconn, canonical_key="ACT-001", number="ACT-001", title="Actors", actors=["旧演员", "保留演员"])
        upsert_catalog_item(cconn, canonical_key="ACT-001", number="ACT-001", title="Actors", actors=["新演员", "保留演员"])
        linked = {
            r[0]
            for r in cconn.execute(
                "SELECT a.canonical_name FROM item_actors ia JOIN actors a ON a.id = ia.actor_id WHERE ia.item_id = ?",
                (iid,),
            ).fetchall()
        }
    assert linked == {"新演员", "保留演员"}


# ---------------------------------------------------------------------------
# Item #17: Compat marks/daily/client_ts & MCP get_item_detail / normalized tombstone / 7 jobs copy
# ---------------------------------------------------------------------------
def test_item17_compat_and_mcp_fixes(tmp_path: Path) -> None:
    client, ctx = _make_app_client(tmp_path)
    hdr = _login_headers(client)

    with ctx.db.catalog_db() as cconn:
        iid = upsert_catalog_item(cconn, canonical_key="CMP-100", number="CMP-100", title="Compat Film", actors=["三上悠亚"])
        upsert_catalog_source(
            cconn,
            item_id=iid,
            provider="local",
            external_id="/v/CMP-100-C.mp4",
            library_key="lib-1",
            file_path="/v/CMP-100-C.mp4",
            version_tags=["中字", "4K"],
            has_external_sub=True,
        )

    # Compat browse & home include unified marks and real daily recs with reason_text
    br = client.get("/api/user/browse", headers=hdr).json()
    assert "中字" in br["items"][0]["marks"] and "4K" in br["items"][0]["marks"]
    hm = client.get("/api/user/home", headers=hdr).json()
    assert hm["daily"] and hm["daily"][0].get("reason_text")
    assert "中字" in hm["daily"][0]["marks"]

    # Compat history preserves client_ts and prevents stale older timestamp from overwriting newer progress
    r_h1 = client.post(
        "/api/user/history",
        json={"metadata_id": iid, "position": 120.0, "duration": 600.0, "client_ts": 2000},
        headers=hdr,
    )
    assert r_h1.status_code == 200 and r_h1.json()["client_ts"] == 2000
    r_h2 = client.post(
        "/api/user/history",
        json={"metadata_id": iid, "position": 30.0, "duration": 600.0, "client_ts": 1000},
        headers=hdr,
    )
    assert r_h2.status_code == 200 and r_h2.json()["position"] == 120.0 and r_h2.json()["client_ts"] == 2000

    # MCP: get_item_detail includes sources & completeness; tombstone normalizes number; job access and cost boundaries
    det = ctx.mcp.call_tool("get_item_detail", {"canonical_key": "CMP-100"}, scope="read")
    assert det["ok"] is True
    assert len(det["item"]["sources"]) == 1
    assert "completeness" in det["item"]

    tb = ctx.mcp.call_tool("manage_wanted", {"action": "tombstone", "number": "ssis406"}, scope="curate")
    assert tb["ok"] is True
    with ctx.db.user_db() as uconn:
        assert uconn.execute("SELECT COUNT(*) FROM tombstone_ledger WHERE canonical_key = 'SSIS-406'").fetchone()[0] == 1

    tools = ctx.mcp.allowed_tools("admin")
    trig = next(t for t in tools if t["name"] == "trigger_caretaker_job")
    assert "Preview" in trig["description"] and "No external schedulers" in trig["description"]
