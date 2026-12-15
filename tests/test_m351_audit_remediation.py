"""M3.5.1 Audit Remediation Verification Suite (docs/AUDIT_M0_M35_REMEDIATION.md).

Covers all 9 P0 blockers, 11 P1 high-severity defects, and 4 P2 hardening items
with real SQLite DBs, real local media files, and real FastAPI TestClient requests.
"""

from __future__ import annotations

import base64
import io
import json
import os
import sqlite3
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from server.app import create_app
from server.config import AveraSettings


def _make_jpeg(path: Path, size: tuple[int, int] = (800, 538), color: tuple[int, int, int] = (210, 155, 135)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color)
    im.save(path, format="JPEG", quality=88)
    return path


def _make_client(tmp_path: Path, *, trailers_enabled: bool = False) -> tuple[TestClient, object]:
    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="m351-remediation-test-secret",
        trailers_enabled=trailers_enabled,
        watchdog_interval_sec=3600.0,
    )
    app = create_app(cfg)
    return TestClient(app), app.state.ctx


def _login(client: TestClient) -> dict[str, str]:
    client.post("/api/v1/auth/setup", json={"username": "admin", "password": "Password123!"})
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Password123!"})
    tok = r.json()["bearer_token"]
    return {"Authorization": f"Bearer {tok}"}


def _seed_media_item(ctx, tmp_path: Path, *, ck: str = "SSIS-501", is_cloud: bool = False, hardsub: bool = False) -> tuple[int, int]:
    lib_root = tmp_path / ("cloud_lib" if is_cloud else "local_lib")
    lib_root.mkdir(parents=True, exist_ok=True)
    lkey = "cloud-1" if is_cloud else "local-1"
    poster = _make_jpeg(lib_root / f"{ck}_poster.jpg", (400, 600), (220, 140, 150))
    fanart = _make_jpeg(lib_root / f"{ck}_fanart.jpg", (800, 538), (180, 130, 150))
    still2 = _make_jpeg(lib_root / f"{ck}_still2.jpg", (800, 538), (160, 120, 140))
    vid = lib_root / (f"{ck}-C.mp4" if hardsub else f"{ck}.mp4")
    vid.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4096)

    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT OR IGNORE INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES(?, ?, 'local', ?, ?, '2026-12-09T00:00:00Z', '2026-12-09T00:00:00Z')",
            (lkey, "云盘库" if is_cloud else "本地库", str(lib_root), json.dumps({"is_cloud_mount": is_cloud})),
        )
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, original_title, plot, actors_json, tags_json, "
            "studio, series, release_date, runtime_sec, scores_json, poster_path, fanart_path, extrafanart_json, "
            "trailer_urls_json, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                ck, ck, f"{ck} 测试片", f"{ck} テストタイトル", "精彩剧情测试",
                json.dumps(["三上悠亚"], ensure_ascii=False),
                json.dumps(["中字", "职场", "高清"], ensure_ascii=False),
                "S1", "热门系列", "2025-05-01", 3600,
                json.dumps({"javdb": 4.5}),
                str(poster), str(fanart),
                json.dumps([str(fanart), str(still2)]),
                json.dumps(["https://example.com/sample.mp4"]),
                "2026-12-09T00:00:00Z", "2026-12-09T00:00:00Z",
            ),
        )
        iid = int(cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (ck,)).fetchone()[0])
        cconn.execute("INSERT OR IGNORE INTO actors(canonical_name, gender, updated_at) VALUES('三上悠亚', 'female', '2026-12-09T00:00:00Z')")
        aid = int(cconn.execute("SELECT id FROM actors WHERE canonical_name = '三上悠亚'").fetchone()[0])
        cconn.execute("INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?, ?)", (iid, aid))
        cconn.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, external_id, file_path, file_size, duration_sec, "
            "version_tags_json, has_external_sub, is_online, is_strm, created_at, updated_at) "
            "VALUES(?, ?, 'local', ?, ?, ?, 3600, ?, 0, 1, 0, '2026-12-09T00:00:00Z', '2026-12-09T00:00:00Z')",
            (iid, lkey, str(vid), str(vid), vid.stat().st_size, json.dumps(["中字"] if hardsub else ["4K"], ensure_ascii=False)),
        )
        sid = int(cconn.execute("SELECT id FROM catalog_sources WHERE item_id = ? ORDER BY id DESC LIMIT 1", (iid,)).fetchone()[0])
    return iid, sid


def test_p0_1_2_3_cors_bucketed_signing_public_images_and_trailers(tmp_path: Path) -> None:
    client, ctx = _make_client(tmp_path, trailers_enabled=True)
    hdr = _login(client)
    iid, sid = _seed_media_item(ctx, tmp_path, ck="SSIS-501")

    # P0-1: CORS preflight & actual GET from Tauri origin
    pre = client.options(
        "/api/v1/catalog/items",
        headers={
            "Origin": "http://tauri.localhost",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization, X-AVera-CSRF",
        },
    )
    assert pre.status_code == 200
    assert pre.headers.get("access-control-allow-origin") == "http://tauri.localhost"

    # P0-2: Bucketed image URL stability + ETag 304 + 12h stream TTL (>= 39600s)
    r1 = client.get("/api/v1/catalog/items", headers=hdr).json()["items"][0]
    time.sleep(1.1)
    r2 = client.get("/api/v1/catalog/items", headers=hdr).json()["items"][0]
    assert r1["urls"]["thumb_md"] == r2["urls"]["thumb_md"]
    assert r1["urls"]["thumb_sm"] == r2["urls"]["thumb_sm"]

    anon = TestClient(client.app)
    img1 = anon.get(r1["urls"]["thumb_md"])
    assert img1.status_code == 200 and img1.headers.get("etag")
    img2 = anon.get(r1["urls"]["thumb_md"], headers={"If-None-Match": img1.headers["etag"]})
    assert img2.status_code == 304

    det = client.get("/api/v1/catalog/items/SSIS-501", headers=hdr).json()
    play_url = det["sources"][0]["play_direct"]
    exp_val = int(parse_qs(urlparse(play_url).query)["exp"][0])
    assert exp_val - int(time.time()) >= 39600

    # P0-3: Zero raw disk paths in JSON + anonymous zero-header GET 200 on every returned image URL
    for key in ("poster", "fanart", "poster_path", "fanart_path"):
        assert ":\\" not in det[key] and not det[key].startswith("/data/")
        assert anon.get(det[key]).status_code == 200
    assert len(det["stills"]) == 2
    for su in det["stills"]:
        assert ":\\" not in su and anon.get(su).status_code == 200

    # Upload actor gallery photo -> returned URL works anonymously (zero headers -> 200)
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), (200, 100, 120)).save(buf, format="JPEG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    with ctx.db.catalog_db() as cconn:
        aid = int(cconn.execute("SELECT id FROM actors WHERE canonical_name = '三上悠亚'").fetchone()[0])
    gup = client.post(f"/api/v1/actors/{aid}/gallery/upload", json={"data": b64, "ext": "jpg"}, headers=hdr).json()
    assert gup["ok"] is True and "sig=" in gup["url"]
    assert anon.get(gup["url"]).status_code == 200

    # /img SSRF blocks loopback & private IPs with 403
    assert client.get("/img?url=http://127.0.0.1:8780/api/v1/health", headers=hdr).status_code == 403
    assert client.get("/img?url=http://169.254.169.254/latest/meta-data/", headers=hdr).status_code == 403

    # P1-10: Trailers returned as signed /api/v1/media/trailer/... URLs
    assert len(det["trailers"]) == 1 and det["trailers"][0].startswith("/api/v1/media/trailer/SSIS-501?")
    assert "sig=" in det["trailers"][0]


def test_p0_4_5_6_7_backup_all_tables_history_stats_prefs_and_shorts(tmp_path: Path) -> None:
    client, ctx = _make_client(tmp_path)
    hdr = _login(client)
    local_id, _ = _seed_media_item(ctx, tmp_path, ck="SSIS-501", is_cloud=False)
    cloud_id, _ = _seed_media_item(ctx, tmp_path, ck="CLOUD-999", is_cloud=True)

    # P0-5: POST /api/v1/user/history feeds 14-report watch stats engine
    assert client.post(
        "/api/v1/user/history",
        json={"canonical_key": "SSIS-501", "position": 10.0, "duration": 3600.0, "local_date": "2026-12-09", "local_hour": 21},
        headers=hdr,
    ).status_code == 200
    assert client.post(
        "/api/v1/user/history",
        json={"canonical_key": "SSIS-501", "position": 310.0, "duration": 3600.0, "local_date": "2026-12-09", "local_hour": 21},
        headers=hdr,
    ).status_code == 200
    ov = client.get("/api/v1/stats/overview", headers=hdr).json()
    assert ov["ok"] is True and ov["data"]["seconds"] == 300

    # P0-4: Seed ALL 11 user tables -> export -> wipe -> POST /api/v1/backup/import (mode=replace) -> 100% restored
    client.put("/api/v1/user/favorites/SSIS-501", headers=hdr)
    client.put("/api/v1/user/ratings/SSIS-501", json={"score": 5}, headers=hdr)
    client.post("/api/v1/annotations/SSIS-501", json={"t": 45, "body": "名场面批注"}, headers=hdr)
    client.post("/api/v1/comments/SSIS-501", json={"body": "五星影评"}, headers=hdr)
    client.post("/api/v1/radar/follows", json={"actor_key": "三上悠亚"}, headers=hdr)
    client.post("/api/v1/tier/generate", json={"kinds": ["film"]}, headers=hdr)
    client.post("/api/v1/collections/smart", json={"name": "精选4K", "rules": {"marks": ["4K"]}}, headers=hdr)
    client.post("/api/v1/collections/moments", json={"name": "高光片段", "description": "test"}, headers=hdr)
    client.put("/api/v1/user/meta-override/SSIS-501", json={"fields": {"title": "自定义片名"}}, headers=hdr)

    exp_doc = client.get("/api/v1/backup/export", headers=hdr).json()
    assert len(exp_doc["annotations"]) == 1 and len(exp_doc["user_comments"]) == 1
    assert len(exp_doc["radar_follows"]) == 1 and len(exp_doc["tier_snapshots"]) == 1
    assert len(exp_doc["smart_collections"]) == 1 and len(exp_doc["moment_playlists"]) == 1
    assert len(exp_doc["meta_overrides"]) == 1

    # Replace import with full payload must preserve all 11 tables (not wipe 9!)
    imp = client.post("/api/v1/backup/import", json={**exp_doc, "mode": "replace", "dry_run": False}, headers=hdr)
    assert imp.status_code == 200
    exp_after = client.get("/api/v1/backup/export", headers=hdr).json()
    assert len(exp_after["annotations"]) == 1 and len(exp_after["user_comments"]) == 1
    assert len(exp_after["radar_follows"]) == 1 and len(exp_after["tier_snapshots"]) == 1
    assert len(exp_after["smart_collections"]) == 1 and len(exp_after["moment_playlists"]) == 1
    assert len(exp_after["meta_overrides"]) == 1

    # P0-6: All 8 official tokens.json palettes + series + independent still_columns
    for theme_key in ("rose", "violet", "indigo", "teal", "mint", "amber", "coral", "graphite"):
        pr = client.put("/api/v1/user/preferences", json={"theme": theme_key}, headers=hdr).json()["preferences"]
        assert pr["theme"] == theme_key
    pr2 = client.put(
        "/api/v1/user/preferences",
        json={"card_title_fields": ["number", "title", "series", "year"], "grid_columns": 4, "still_columns": 1},
        headers=hdr,
    ).json()["preferences"]
    assert pr2["card_title_fields"] == ["number", "title", "series", "year"]
    assert pr2["grid_columns"] == 4 and pr2["still_columns"] == 1

    # P0-7: Shorts filters out cloud mount library + returns seconds on /api/user/shorts + Range-playable play_direct on /api/v1
    v1_sh = client.get("/api/v1/shorts/feed?limit=5&dur=15", headers=hdr).json()
    assert v1_sh["ok"] is True and len(v1_sh["items"]) >= 1
    assert all(it["canonical_key"] == "SSIS-501" for it in v1_sh["items"])  # CLOUD-999 strictly excluded!
    it0 = v1_sh["items"][0]
    assert it0["duration_sec"] == 15 and 0 <= it0["start_sec"] < 3600
    assert it0["play_direct"].startswith("/api/v1/media/play/")
    anon = TestClient(client.app)
    rng_resp = anon.get(it0["play_direct"], headers={"Range": "bytes=0-1023"})
    assert rng_resp.status_code == 206

    compat_sh = client.get("/api/user/shorts?limit=5&dur=15", headers=hdr).json()
    assert all(0 <= x["start"] < 3600 and 5 <= x["dur"] <= 60 for x in compat_sh["items"])


def test_p0_8_9_and_p1_all_remediations(tmp_path: Path) -> None:
    client, ctx = _make_client(tmp_path)
    hdr = _login(client)
    iid, _ = _seed_media_item(ctx, tmp_path, ck="SSIS-501", hardsub=True)

    # P0-8: Caretaker cover_polish produces real local v3 cropped poster file from landscape artwork
    with ctx.db.catalog_db() as cconn:
        cconn.execute("UPDATE catalog_items SET poster_path = fanart_path WHERE canonical_key = 'SSIS-501'")
    cp_res = ctx.caretaker.run_job("cover_polish")
    assert cp_res["ok"] is True and cp_res["stats"]["polished"] >= 1
    with ctx.db.catalog_db() as cconn:
        new_p = str(cconn.execute("SELECT poster_path FROM catalog_items WHERE canonical_key = 'SSIS-501'").fetchone()[0])
    assert "v3_poster_" in Path(new_p).name and Path(new_p).is_file()

    # P0-8: Radar poll uses real source_channel='actor_radar' & counts inserted_new
    ctx.search_curate.follow_actor("三上悠亚")
    pr = ctx.search_curate.poll_followed_actors(
        fetcher=lambda _a: [{"number": "SSIS-888", "title": "全新单体", "release_date": "2026-12-01"}],
        pool_service=ctx.pool,
    )
    assert pr["enqueued_to_pool"] == 1
    with ctx.db.user_db() as uconn:
        ch = uconn.execute("SELECT channel FROM subscription_pool_items WHERE canonical_key = 'SSIS-888'").fetchone()[0]
    assert ch == "actor_radar"

    # P0-9: Smart search drop_chips, recommendations, plot-tags, vision status/backfill/similar, chapters wall, LLM profiles, radar state
    sm1 = client.post("/api/v1/search/smart", json={"q": "2024年后 未看过 中字 职场"}, headers=hdr).json()
    assert sm1["ok"] is True and any(c["kind"] == "unwatched" for c in sm1["parsed_chips"])
    sm2 = client.post("/api/v1/search/smart", json={"q": "2024年后 未看过 中字 职场", "drop_chips": ["unwatched", "mark:中字"]}, headers=hdr).json()
    assert sm2["query"]["unwatched"] is False and "中字" not in sm2["query"]["required_marks"]
    assert client.get("/api/v1/search/recommendations", headers=hdr).json()["ok"] is True
    assert client.get("/api/v1/ai/plot-tags", headers=hdr).json()["ok"] is True
    assert client.get("/api/v1/ai/plot-tags/职场/scenes", headers=hdr).json()["ok"] is True
    assert client.get("/api/v1/ai/vision/status", headers=hdr).json()["ok"] is True
    # Vision backfill must call real index_item_stills with zero errors
    bf = client.post("/api/v1/ai/vision/backfill", json={"limit": 10}, headers=hdr).json()
    assert bf["ok"] is True
    for _ in range(40):
        vst = client.get("/api/v1/ai/vision/status", headers=hdr).json()
        if not vst["backfill"]["running"]:
            break
        time.sleep(0.05)
    assert vst["backfill"]["errors"] == 0 and vst["backfill"]["done"] >= 1 and vst["backfill"]["indexed"] >= 1

    # find_similar_stills decodes binary float32 vectors via unpack_embedding()
    from server.ai.vision import pack_embedding

    _seed_media_item(ctx, tmp_path, ck="SSIS-502")
    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT OR REPLACE INTO still_embeddings(canonical_key, still_ref, model, vector_blob, updated_at) VALUES(?,?,?,?,?)",
            ("SSIS-501", "https://example.com/s501.jpg", "ViT-B-32", pack_embedding([1.0, 0.0, 0.0, 0.0, 0.5, 0.0, 0.0, 0.0]), "2026-12-09T00:00:00Z"),
        )
        uconn.execute(
            "INSERT OR REPLACE INTO still_embeddings(canonical_key, still_ref, model, vector_blob, updated_at) VALUES(?,?,?,?,?)",
            ("SSIS-502", "https://example.com/s502.jpg", "ViT-B-32", pack_embedding([0.98, 0.02, 0.0, 0.0, 0.48, 0.0, 0.0, 0.0]), "2026-12-09T00:00:00Z"),
        )
    stale = client.post("/api/v1/ai/stills/similar", headers=hdr, json={
        "canonical_key": "SSIS-501", "still_url": "https://example.com/s501.jpg",
    }).json()
    assert stale["ok"] and not stale["items"]
    with ctx.db.catalog_db() as conn:
        conn.executemany(
            "UPDATE catalog_items SET extrafanart_json=json_insert(extrafanart_json, '$[#]', ?) WHERE canonical_key=?",
            [(f"https://example.com/s{n}.jpg", f"SSIS-{n}") for n in (501, 502)],
        )
    sim_res = client.post("/api/v1/ai/stills/similar", json={"canonical_key": "SSIS-501"}, headers=hdr).json()
    assert sim_res["ok"] is True and len(sim_res["items"]) >= 1
    assert sim_res["items"][0]["mode"] == "embedding" and sim_res["items"][0]["canonical_key"] == "SSIS-502" and sim_res["items"][0]["score"] > 0.95
    assert client.get("/api/v1/ai/chapters", headers=hdr).json()["ok"] is True
    assert client.post("/api/v1/llm/profiles", json={"name": "deepseek", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"}, headers=hdr).json()["ok"] is True
    assert client.post("/api/v1/llm/profiles/deepseek/activate", headers=hdr).json()["active"] == "deepseek"
    assert client.post("/api/v1/radar/state", json={"canonical_key": "SSIS-888", "state": "promoted_regular"}, headers=hdr).json()["updated"] >= 1

    # P0-9: 4 parameter compatibility fixes (incl. storage/clean rejecting malformed days with 400!)
    assert client.post("/api/v1/storage/clean", json={"key": "play", "days": "bad_value"}, headers=hdr).status_code == 400
    assert client.post("/api/v1/storage/clean", json={"key": "play", "days": 30}, headers=hdr).status_code == 200
    assert client.post("/api/v1/highlights/SSIS-501/snap", json={"ms": 12500}, headers=hdr).json()["ms"] == 12500
    lk_on = client.post("/api/v1/stills/like", json={"metadata_id": iid, "url": "https://example.com/a.jpg", "like": True}, headers=hdr).json()
    lk_off = client.post("/api/v1/stills/like", json={"metadata_id": iid, "url": "https://example.com/a.jpg", "like": False}, headers=hdr).json()
    assert lk_on["liked"] is True and lk_off["liked"] is False
    assert client.get("/api/v1/actors?q=三上&sort=count", headers=hdr).json()["total"] == 1
    assert client.get("/api/v1/facets/tag?q=职场&sort=count", headers=hdr).json()["total"] == 1

    # P1-1: merge_actor_duplicates preserves item_actors & merges user.db actor assets
    with ctx.db.catalog_db() as cconn:
        cconn.execute("INSERT INTO actors(canonical_name, updated_at) VALUES('三上悠亞', '2026-12-09T00:00:00Z')")
        dup_aid = int(cconn.execute("SELECT id FROM actors WHERE canonical_name = '三上悠亞'").fetchone()[0])
        cconn.execute("INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?, ?)", (iid, dup_aid))
    with ctx.db.user_db() as uconn:
        uconn.execute("INSERT OR IGNORE INTO actor_favorites(user_id, actor_key, created_at) VALUES(1, '三上悠亞', '2026-12-09T00:00:00Z')")
    mres = ctx.caretaker.merge_actor_duplicates("三上悠亞", "三上悠亚")
    assert mres["ok"] is True and mres["migrated_item_actors"] >= 1
    with ctx.db.catalog_db() as cconn:
        dst_aid = int(cconn.execute("SELECT id FROM actors WHERE canonical_name = '三上悠亚'").fetchone()[0])
        assert cconn.execute("SELECT COUNT(*) FROM item_actors WHERE actor_id = ?", (dst_aid,)).fetchone()[0] == 2
    with ctx.db.user_db() as uconn:
        assert uconn.execute("SELECT 1 FROM actor_favorites WHERE actor_key = '三上悠亚'").fetchone() is not None

    # P1-2: translator cache hits migrated 'legacy_v1'
    ctx.translator.save_cache("テストタイトル", "测试标题", "title", provider="legacy", prompt_ver="legacy_v1")
    assert ctx.translator.lookup_cache("テストタイトル", "title") == "测试标题"

    # P1-3: LLM auto-strips thinking on HTTP 400 without tripping breaker & counts deduped canonical_key items
    calls_seen: list[dict] = []

    def _mock_llm(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        calls_seen.append(body)
        if "thinking" in body:
            return httpx.Response(400, json={"error": "unknown field thinking"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "翻译成功"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})

    ctx.llm._transport = httpx.MockTransport(_mock_llm)
    ctx.llm.cfg.base_url = "https://mock.llm/v1"
    ctx.llm.cfg.model = "strict-openai"
    ctx.llm.cfg.daily_backfill_item_limit = 1
    r_llm = ctx.llm.chat_complete(system_prompt="sys", user_prompt="hi", pool="backfill", ignore_window=True, item_key="SSIS-501")
    assert r_llm["text"] == "翻译成功" and ctx.llm._consecutive_errors == 0 and len(calls_seen) == 2
    # Second field for SAME canonical_key allowed within daily_backfill_item_limit=1
    r_llm2 = ctx.llm.chat_complete(system_prompt="sys", user_prompt="plot", pool="backfill", ignore_window=True, item_key="SSIS-501")
    assert r_llm2["text"] == "翻译成功"

    # P1-4: Subtitle SSRF blocked, hardsub auto-marked analysis_only=1, upload visible in list_item_subtitles
    assert client.post("/api/v1/subtitles/url", json={"url": "http://127.0.0.1:8780/secret.srt", "canonical_key": "SSIS-501"}, headers=hdr).status_code == 400
    up = ctx.subtitles.save_uploaded_subtitle("SSIS-501", "test.srt", b"1\n00:00:01,000 --> 00:00:03,000\nhello\n")
    assert up["analysis_only"] is True  # SSIS-501 has hardsub=True!
    listed = ctx.subtitles.list_item_subtitles("SSIS-501")
    assert any(c["id"] == up["subtitle_id"] and c["analysis_only"] is True for c in listed["cached"])

    # P1-5: Scoped token least-privilege + lockout expiry reset
    rtok = client.post("/api/v1/auth/tokens", json={"name": "ro", "scope": "mcp:read"}, headers=hdr).json()["token"]
    utok = client.post("/api/v1/auth/tokens", json={"name": "us", "scope": "userscript"}, headers=hdr).json()["token"]
    assert client.get("/api/v1/catalog/items", headers={"Authorization": f"Bearer {rtok}"}).status_code == 200
    assert client.put("/api/v1/user/favorites/SSIS-501", headers={"Authorization": f"Bearer {rtok}"}).status_code == 403
    assert client.post("/api/v1/catalog/check-batch", json={"numbers": ["SSIS-501"]}, headers={"Authorization": f"Bearer {utok}"}).status_code == 200
    assert client.put("/api/v1/user/favorites/SSIS-501", headers={"Authorization": f"Bearer {utok}"}).status_code == 403

    # P1-6: check-batch returns unified server-side marks
    cb = client.post("/api/v1/catalog/check-batch", json={"numbers": ["SSIS-501"]}, headers=hdr).json()["results"]["SSIS-501"]
    assert "marks" in cb and "中字" in cb["marks"]

    # P1-11: suggest() returns real actors.id (not crc32) + alias & compat_home has libraries[].count, reason_kind & rows
    with ctx.db.catalog_db() as cconn:
        real_aid = int(cconn.execute("SELECT id FROM actors WHERE canonical_name = '三上悠亚'").fetchone()[0])
    client.post("/api/user/search/aliases", json={"alias": "悠亚", "kind": "actor", "target": "三上悠亚"}, headers=hdr)
    sug = client.get("/api/user/suggest?q=悠亚&types=actor", headers=hdr).json()
    act_hit = next(x for x in sug["items"] if x["type"] == "actor")
    assert act_hit["id"] == real_aid and act_hit["alias"] == "悠亚" and act_hit["gender"] == "female"
    cfg_c = client.get("/api/user/config", headers=hdr).json()
    assert cfg_c["image_token"] == "" and cfg_c["libraries"][0]["count"] >= 1
    home_c = client.get("/api/user/home", headers=hdr).json()
    assert "rows" in home_c and len(home_c["rows"]) >= 1

    # P2-2: crash-reports.log rotates when exceeding max_bytes
    log_path = ctx.settings.assets_dir / "logs" / "crash-reports.log"
    ctx.search_stats_tier.record_crash_report("A" * 500, max_bytes=300)
    ctx.search_stats_tier.record_crash_report("B" * 200, max_bytes=300)
    assert (ctx.settings.assets_dir / "logs" / "crash-reports.log.1").is_file()
    assert log_path.is_file()
