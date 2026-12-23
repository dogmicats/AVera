"""Non-Mock Integration Tests for Auto-Ingest Flywheel (DESIGN_CARETAKER_ECOSYSTEM.md §1.5).

Verifies the real end-to-end 4-stage pipeline over real temp directories, real SQLite
catalog/user DBs, real FastAPI endpoints, and deterministic HTTP transports ONLY at
external network boundaries:
  1. Auto-discovery (mtime diff scan + /notify webhook) -> bare video Tier 0 scrape,
     dirty filename -> Triage Inbox, NFO instant absorb (`tier0_status='complete'`);
  2. Lifecycle events (`on_ingest`, `on_scrape_done`), Subscription Pool auto-fulfill
     with `ingest_note` inheritance, multi-version upgrade candidate detection;
  3. Stage 2 zero-cost warmup: OKLCH palette + 128KB image dims/`banner_ok` + local sub;
  4. Stage 3 online subtitle auto-match (`xunlei`, v3 >= 75) + `-C` hardsub `analysis_only=1`;
  5. Stage 4 budget/fuse-protected LLM translation + FTS5 refresh + `analyze_chapters`
     (with strict invariant: Visual Light-Novel Story Mode is NEVER pre-run!);
  6. Caretaker Digest integration (`flywheel_today` + `flywheel_queue`) and historical
     `ai_warmup` chapter backfill cursor;
  7. Anti-ban cloud mount (`is_cloud_mount=1` / `.strm`): zero background polling,
     zero `ffmpeg` embedded extraction, targeted `/notify` + scoped token auth;
  8. Per-stage policy (`immediate | night_only | off`), restart recovery, and graceful
     zero-crash skip when LLM is unconfigured or circuit-tripped.
"""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from server.ai.llm_core import LLMConfig
from server.app import create_app
from server.config import AveraSettings
from server.scraper.adapters import ScrapedRawRecord


def _make_app(tmp_path: Path):
    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="flywheel-test-secret",
        cookie_secure=False,
        sandbox_mode=False,
        sandbox_limit=0,
        watchdog_interval_sec=3600.0,
    )
    return create_app(cfg)


def _setup_admin(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AveraFlywheel1!"})
    assert r.status_code == 200, r.text
    lr = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "AveraFlywheel1!", "device_name": "FlywheelTest", "device_type": "cli"},
    )
    assert lr.status_code == 200, lr.text
    return {"Authorization": f"Bearer {lr.json()['bearer_token']}"}


def _build_srt(num_lines: int = 36, *, step: int = 10) -> bytes:
    def clock(total: int) -> str:
        return f"{total // 3600:02d}:{total // 60 % 60:02d}:{total % 60:02d},000"

    lines: list[str] = []
    for i in range(1, num_lines + 1):
        s_sec = i * step
        e_sec = s_sec + 6
        txt = (
            f"第{i}句：今天加班留在公司一起整理文件，窗外下着细雨。"
            if i < num_lines - 8
            else f"第{i}句：好舒服不要停，太喜欢今晚的氛围了。"
        )
        lines.append(
            f"{i}\n{clock(s_sec)} --> {clock(e_sec)}\n{txt}\n"
        )
    return "\n".join(lines).encode("utf-8")


def _write_nfo(path: Path, *, number: str, title: str, plot: str, actors: list[str]) -> None:
    actor_xml = "\n".join(f"  <actor><name>{a}</name></actor>" for a in actors)
    path.write_text(
        f"""<?xml version="1.0" encoding="utf-8"?>
<movie>
  <num>{number}</num>
  <title>{title}</title>
  <plot>{plot}</plot>
  <studio>S1 NO.1 STYLE</studio>
  <premiered>2025-02-14</premiered>
  <runtime>120</runtime>
{actor_xml}
</movie>
""",
        encoding="utf-8",
    )


def _install_fake_external_transports(ctx, tmp_path: Path, srt_bytes: bytes) -> None:
    """Attach deterministic fake network responders ONLY at external scraper / subtitle / LLM boundaries."""
    poster_img = tmp_path / "scraped_pred777_poster.jpg"
    fanart_img = tmp_path / "scraped_pred777_fanart.jpg"
    Image.new("RGB", (400, 600), (210, 65, 110)).save(poster_img, format="JPEG")
    Image.new("RGB", (800, 450), (195, 70, 120)).save(fanart_img, format="JPEG")

    # 1. Deterministic external Tier 0 scraper responder for PRED-777
    def _fake_fetch(ck: str, *, use_cache: bool = True, only_sources: list[str] | None = None,
                    hint_sources: set[str] | None = None):
        if ck == "PRED-777":
            rec = ScrapedRawRecord(
                source_id="javdb",
                canonical_key="PRED-777",
                number="PRED-777",
                title="PRED-777 雨夜重逢的温柔物语",
                plot="在东京雨夜重逢后展开的细腻故事。",
                actors=["三上悠亚"],
                tags=["剧情", "治愈", "雨夜"],
                studio="PREMIUM",
                release_date="2025-03-01",
                runtime_sec=7200,
                poster_url=str(poster_img),
                fanart_url=str(fanart_img),
                extrafanart=[str(fanart_img)],
                community_score=4.5,
            )
            return {"javdb": rec}, {}, [{"source_id": "javdb", "status": "hit", "latency_ms": 1}]
        return {}, {"javdb": "未命中该番号"}, [{"source_id": "javdb", "status": "miss", "latency_ms": 1}]

    ctx.scraper.fetch_sources_with_telemetry = _fake_fetch

    # 2. A complete, sparse 120-minute online cut alongside the short local fixture.
    def _sub_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api-shoulei-ssl.xunlei.com/oracle/subtitle" in url:
            if "PRED-777" in url.upper():
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": [
                            {
                                "name": "PRED-777.chs.srt",
                                "ext": "srt",
                                "languages": ["简体中文"],
                                "url": "https://sub.example.test/PRED-777.chs.srt",
                                "duration": 7200,
                            }
                        ],
                    },
                )
            return httpx.Response(200, json={"code": 0, "data": []})
        if "sub.example.test/PRED-777.chs.srt" in url:
            return httpx.Response(200, content=srt_bytes)
        return httpx.Response(404, json={"detail": "not found"})

    sub_transport = httpx.MockTransport(_sub_handler)
    xunlei = ctx.subtitles.providers.get("xunlei")
    assert xunlei is not None
    xunlei._transport = sub_transport
    javzimu = ctx.subtitles.providers.get("javzimu")
    if javzimu is not None:
        javzimu._transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"data": []}))

    for provider in ctx.subtitles.providers.all():
        if provider.provider_id not in ("xunlei", "javzimu"):
            provider._transport = httpx.MockTransport(lambda req: httpx.Response(404))

    # 3. Configure LLM + deterministic chat_complete transport (translation + chapter analysis)
    ctx.llm.save_config(
        LLMConfig(
            base_url="http://127.0.0.1:9/v1",
            model="test-chat",
            api_key="sk-test-flywheel",
            daily_backfill_item_limit=50,
            window_start_hour=0,
            window_end_hour=0,
            paused=False,
        )
    )

    def _llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        msgs = body.get("messages") or []
        sys_txt = str(msgs[0].get("content") or "") if msgs else ""
        if "场记" in sys_txt or "chapters" in sys_txt:
            payload = {
                "summary": "雨夜加班独处的细腻情感升温故事。",
                "ai_tags": ["加班独处", "雨夜避雨"],
                "candidate_tags": ["窗外细雨"],
                "chapters": [
                    {
                        "start_line": 1,
                        "end_line": 15,
                        "quote_line": 5,
                        "kind": "plot",
                        "title": "雨夜独处铺陈",
                        "detail": "两人加班整理文件，窗外细雨渐密。",
                    },
                    {
                        "start_line": 16,
                        "end_line": 34,
                        "quote_line": 28,
                        "kind": "nsfw",
                        "title": "情感爆发正戏",
                        "detail": "氛围升温后自然过渡到高潮片段。",
                    },
                ],
            }
            content = json.dumps(payload, ensure_ascii=False)
        else:
            content = "雨夜办公室 温柔治愈 故事"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 80},
            },
        )

    ctx.llm._transport = httpx.MockTransport(_llm_handler)


def test_flywheel_end_to_end_four_stages(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    ctx = app.state.ctx
    srt_bytes = _build_srt(36)
    _install_fake_external_transports(ctx, tmp_path, _build_srt(36, step=195))

    # Create real local media directory with 3 real test cases:
    # 1) Bare standard-number -C hardsub video (no NFO) -> Tier 0 scrape + pool fulfill + online sub (analysis_only=1) + chapters
    # 2) Dirty non-standard video -> Triage Inbox
    # 3) NFO (Japanese title) + landscape fanart + companion 36-cue SRT -> instant NFO absorb + palette + banner_ok + translate/FTS + chapters
    media_root = tmp_path / "local_media"
    (media_root / "sub_a").mkdir(parents=True)
    (media_root / "sub_b").mkdir(parents=True)

    (media_root / "sub_a" / "PRED-777-C.mp4").write_bytes(b"\x00" * 4096)
    (media_root / "sub_a" / "random_vacation_clip_no_code.mp4").write_bytes(b"\x00" * 2048)

    ssis_dir = media_root / "sub_b"
    (ssis_dir / "SSIS-900.mp4").write_bytes(b"\x00" * 4096)
    _write_nfo(
        ssis_dir / "SSIS-900.nfo",
        number="SSIS-900",
        title="雨の日のオフィスで優しく癒される物語",
        plot="残業中に二人きりで過ごす静かな夜。",
        actors=["葵司"],
    )
    Image.new("RGB", (800, 450), (60, 120, 195)).save(ssis_dir / "SSIS-900-fanart.png", format="PNG")
    Image.new("RGB", (320, 480), (65, 130, 200)).save(ssis_dir / "SSIS-900-poster.png", format="PNG")
    (ssis_dir / "SSIS-900.chs.srt").write_bytes(srt_bytes)

    # Record plugin lifecycle events
    emitted_events: list[tuple[str, dict[str, Any]]] = []
    orig_emit = ctx.plugins.emit_event

    def _spy_emit(event_name: str, payload: dict[str, Any]):
        emitted_events.append((event_name, dict(payload)))
        return orig_emit(event_name, payload)

    ctx.plugins.emit_event = _spy_emit

    with TestClient(app) as client:
        hdrs = _setup_admin(client)

        # Register local physical library (is_cloud_mount=False)
        r_lib = client.post(
            "/api/v1/libraries",
            headers=hdrs,
            json={
                "library_key": "local-flywheel",
                "name": "本地飞轮测试库",
                "provider": "local",
                "root_path": str(media_root),
                "read_only": False,
                "is_cloud_mount": False,
            },
        )
        assert r_lib.status_code == 200, r_lib.text

        # Pre-seed Subscription Pool wish for PRED-777 with ingest_note
        r_pool = client.post(
            "/api/v1/pool/import-batch",
            headers=hdrs,
            json={
                "source_channel": "userscript_import",
                "items": [
                    {
                        "number": "PRED-777",
                        "title": "PRED-777 预置心愿单",
                        "ingest_note": "网友强推：雨夜氛围感极佳",
                    }
                ],
            },
        )
        assert r_pool.status_code == 200, r_pool.text
        pool_items = client.get("/api/v1/pool/items", headers=hdrs).json()["items"]
        pred_wish = next(x for x in pool_items if x["canonical_key"] == "PRED-777")
        r_want = client.post(
            f"/api/v1/pool/items/{pred_wish['id']}/decide",
            headers=hdrs,
            json={"decision": "want"},
        )
        assert r_want.status_code == 200

        # Stop background worker before deterministic drain_sync() so it cannot race and steal jobs under parallel load
        ctx.ingest_pipeline.stop_worker()

        # Trigger automatic incremental local scan (synchronously drained for deterministic assertions)
        scan_out = ctx.ingest_pipeline.run_incremental_local_scans(force=True, start_async=False)
        assert scan_out["ok"] is True
        assert scan_out["libraries_scanned"] == 1
        assert scan_out["enqueued"] == 3

        processed = ctx.ingest_pipeline.drain_sync(max_jobs=20)
        assert processed == 3

        # 1) Verify Stage 1: Tier 0 scrape (PRED-777), instant NFO (SSIS-900), triage inbox (dirty video)
        with ctx.db.catalog_db() as cconn:
            pred_row = cconn.execute(
                "SELECT id, title, poster_path FROM catalog_items WHERE canonical_key = 'PRED-777'"
            ).fetchone()
            assert pred_row is not None
            assert "雨夜重逢" in str(pred_row["title"])
            pred_comp = cconn.execute(
                "SELECT tier0_status FROM item_completeness WHERE item_id = ?", (int(pred_row["id"]),)
            ).fetchone()
            assert pred_comp is not None and pred_comp["tier0_status"] in ("ok", "complete")

            ssis_row = cconn.execute(
                "SELECT id, title, plot FROM catalog_items WHERE canonical_key = 'SSIS-900'"
            ).fetchone()
            assert ssis_row is not None
            # Japanese title was translated by Stage 4 AND refreshed into catalog_fts!
            assert "温柔治愈" in str(ssis_row["title"])
            fts_hit = cconn.execute(
                "SELECT canonical_key FROM catalog_fts WHERE catalog_fts MATCH '温柔治愈'"
            ).fetchall()
            assert any(str(r["canonical_key"]) == "SSIS-900" for r in fts_hit)

            triage_rows = cconn.execute(
                "SELECT reason_code, file_path FROM scrape_triage_inbox"
            ).fetchall()
            assert any(r["reason_code"] == "NON_STANDARD_FILENAME" for r in triage_rows)

            # The note is visible in the owner's comments without a shared copy.
            inherited = cconn.execute(
                "SELECT body FROM catalog_comments WHERE canonical_key = 'PRED-777' AND source = 'subscription_pool'"
            ).fetchone()
            assert inherited is None
        personal = ctx.media_exp.list_catalog_comments("PRED-777", user_id=1)
        assert any("雨夜氛围感极佳" in note["body"] for note in personal)

        # Pool wish reconciled to fulfilled
        with ctx.db.user_db() as uconn:
            p_after = uconn.execute(
                "SELECT decision FROM subscription_pool_items WHERE canonical_key = 'PRED-777'"
            ).fetchone()
            assert p_after is not None and p_after["decision"] == "fulfilled"

            # 2) Verify Stage 2: OKLCH palette + 128KB banner_ok
            pal_ssis = uconn.execute("SELECT dominant FROM media_palettes WHERE canonical_key = 'SSIS-900'").fetchone()
            assert pal_ssis is not None and str(pal_ssis["dominant"]).startswith("#")
            banner_ssis = uconn.execute("SELECT ratio FROM banner_ok WHERE canonical_key = 'SSIS-900'").fetchone()
            assert banner_ssis is not None and float(banner_ssis["ratio"]) >= 1.25

            # 3) Verify Stage 3: PRED-777-C online subtitle auto-matched & marked analysis_only=1!
            sub_pred = uconn.execute(
                "SELECT provider, analysis_only FROM subtitle_owned WHERE canonical_key = 'PRED-777'"
            ).fetchone()
            assert sub_pred is not None
            assert sub_pred["provider"] == "xunlei"
            assert int(sub_pred["analysis_only"]) == 1

            # 4) Verify Stage 4: analyze_chapters ran for both SSIS-900 & PRED-777; Story Mode NEVER pre-run!
            ch_ssis = uconn.execute("SELECT status, chapters_json FROM media_chapters WHERE canonical_key = 'SSIS-900'").fetchone()
            ch_pred = uconn.execute("SELECT status, chapters_json FROM media_chapters WHERE canonical_key = 'PRED-777'").fetchone()
            assert ch_ssis is not None and ch_ssis["status"] == "ok"
            assert ch_pred is not None and ch_pred["status"] == "ok"
            assert len(json.loads(ch_ssis["chapters_json"])) >= 2
            story_cnt = int(uconn.execute("SELECT COUNT(*) FROM story_scripts").fetchone()[0])
            assert story_cnt == 0, "Visual Light-Novel Story Mode must stay strictly lazy and NEVER pre-run!"

        # Verify plugin lifecycle events fired
        ev_names = [e[0] for e in emitted_events]
        assert ev_names.count("on_ingest") >= 3
        assert any(name == "on_scrape_done" and pl.get("canonical_key") == "PRED-777" and pl.get("ok") for name, pl in emitted_events)

        # 5) Drop a 2nd higher-quality version (PRED-777-4K.mp4) -> verify mtime diff skips sub_b, detects upgrade candidate!
        # Bump sub_a mtime explicitly to guarantee cross-platform mtime_ns delta
        pred_4k = media_root / "sub_a" / "PRED-777-4K.mp4"
        pred_4k.write_bytes(b"\x00" * 16384)
        st_a = (media_root / "sub_a").stat()
        os.utime(media_root / "sub_a", ns=(st_a.st_atime_ns, st_a.st_mtime_ns + 2_000_000_000))

        scan2 = ctx.ingest_pipeline.run_incremental_local_scans(force=True, start_async=False)
        assert scan2["details"][0]["skipped_unchanged_dirs"] >= 1
        assert scan2["enqueued"] == 1
        assert ctx.ingest_pipeline.drain_sync(max_jobs=10) == 1

        # 6) Verify Caretaker Digest merges flywheel_today + flywheel_queue + headline
        dig = client.get("/api/v1/caretaker/digest", headers=hdrs)
        assert dig.status_code == 200, dig.text
        ddata = dig.json()
        fw = ddata["flywheel_today"]
        assert fw["new_ingested"] >= 4
        assert fw["auto_scraped"] >= 1
        assert fw["auto_subtitled"] == 1
        assert not list((media_root / "sub_a").glob("PRED-777*.srt"))
        assert fw["auto_chapters"] >= 2
        assert fw["auto_translated"] >= 1
        assert fw["upgrade_candidates"] >= 1
        assert fw["triage_routed"] >= 1
        assert fw["open_triage_count"] >= 1
        assert "今天" in ddata["headline"] and "找到字幕" in ddata["headline"]

        # Pipeline status endpoint reflects completed queue
        st_resp = client.get("/api/v1/ingest/pipeline/status", headers=hdrs)
        assert st_resp.status_code == 200
        assert st_resp.json()["queue"]["done"] >= 3
        assert ddata["flywheel_queue"]["done"] >= 3


def test_nightly_subtitle_before_ingest_is_managed_and_counted_once(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    ctx = app.state.ctx
    _install_fake_external_transports(ctx, tmp_path, _build_srt(36, step=195))
    folder = tmp_path / "writable"
    folder.mkdir()
    video = folder / "PRED-777-C.mp4"
    video.write_bytes(b"\x00" * 4096)
    client = TestClient(app)
    try:
        headers = _setup_admin(client)
        assert client.post("/api/v1/libraries", headers=headers, json={
            "library_key": "example", "name": "Test", "provider": "local",
            "root_path": str(folder), "read_only": False, "is_cloud_mount": False,
        }).is_success
        ctx.local_provider.scan_library("example", folder, is_cloud_mount=False)
        with ctx.db.catalog_db() as c:
            c.execute("UPDATE catalog_items SET runtime_sec=7200 WHERE canonical_key='PRED-777'")
        assert ctx.caretaker.run_job("subtitle_backfill")["ok"]
        with ctx.db.user_db() as c:
            rows = c.execute("SELECT source,analysis_only FROM subtitle_owned WHERE canonical_key='PRED-777'").fetchall()
            assert [tuple(r) for r in rows] == [("online", 1)]
        assert ctx.ingest_pipeline._run_stage3({"canonical_key": "PRED-777"}, {})["reason"] == "subtitle_already_present"
        assert ctx.ingest_pipeline.today_metrics()["auto_subtitled"] == 1
        assert ctx.subtitles.auto_match_one("PRED-777")["saved"]
        assert ctx.ingest_pipeline.today_metrics()["auto_subtitled"] == 1
        assert list(folder.iterdir()) == [video]
        pick = ctx.subtitles.search_online(canonical_key="PRED-777")["items"][0]
        manual = ctx.subtitles.save_online_subtitle(
            canonical_key="PRED-777", provider=pick["provider"], ref=pick["ref"], lang="chs",
        )
        assert manual["kind"] == "library" and len(list(folder.glob("*.srt"))) == 1
        assert ctx.ingest_pipeline.today_metrics()["auto_subtitled"] == 1
    finally:
        client.close()


def test_automatic_subtitle_credit_requires_a_committed_file(tmp_path: Path, monkeypatch) -> None:
    ctx = _make_app(tmp_path).state.ctx
    service = ctx.subtitles

    def save(n):
        return service._store_cached_subtitle(
            _build_srt(36, step=10+n), canonical_key="TEST-123", source="online",
            filename="example.chs.srt", provider="example", analysis_only=True, auto_match=True,
        )

    def fail(*_):
        raise OSError("failed write")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_publish_track", fail)
        with pytest.raises(OSError, match="failed write"):
            save(0)
    assert ctx.ingest_pipeline.today_metrics()["auto_subtitled"] == 0
    with ctx.db.user_db() as c:
        assert not c.execute("SELECT 1 FROM subtitle_owned").fetchone()
        assert not c.execute("SELECT 1 FROM subtitle_version").fetchone()

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(save, [0, 1, 0]))
    assert len({r["subtitle_id"] for r in results}) == 2
    with ctx.db.user_db() as c:
        assert c.execute("SELECT COUNT(*) FROM subtitle_version").fetchone()[0] == 2
    assert ctx.ingest_pipeline.today_metrics()["auto_subtitled"] == 1


def test_cloud_mount_anti_ban_and_notify_webhook(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    ctx = app.state.ctx

    cloud_root = tmp_path / "cloud115_mount"
    (cloud_root / "drop_a").mkdir(parents=True)
    (cloud_root / "drop_b").mkdir(parents=True)
    (cloud_root / "drop_a" / "IPZZ-333.strm").write_text("http://127.0.0.1:9/stream/ipzz333.mp4\n", encoding="utf-8")
    (cloud_root / "drop_b" / "IPZZ-444.mp4").write_bytes(b"\x00" * 4096)

    # Spy on embedded subtitle extraction to assert ZERO ffmpeg invocations on cloud mount / .strm
    ffmpeg_calls = {"count": 0}
    orig_extract = ctx.subtitles.extract_embedded_subtitle

    def _spy_extract(video_path: Path) -> str:
        ffmpeg_calls["count"] += 1
        return orig_extract(video_path)

    ctx.subtitles.extract_embedded_subtitle = _spy_extract
    # Prevent external network calls during Stage 1/3
    ctx.scraper.fetch_sources_with_telemetry = lambda ck, **kw: ([], {"javdb": "未命中该番号"}, {})
    for prov in ctx.subtitles.providers.all():
        prov._transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"code": 0, "data": []}))

    with TestClient(app) as client:
        hdrs = _setup_admin(client)
        r_lib = client.post(
            "/api/v1/libraries",
            headers=hdrs,
            json={
                "library_key": "cloud-115",
                "name": "115网盘挂载库",
                "provider": "local",
                "root_path": str(cloud_root),
                "read_only": True,
                "is_cloud_mount": True,
            },
        )
        assert r_lib.status_code == 200 and r_lib.json()["is_cloud_mount"] is True

        # Background incremental scanner MUST strictly skip cloud_mount libraries!
        bg = ctx.ingest_pipeline.run_incremental_local_scans(force=True, start_async=False)
        assert bg["libraries_scanned"] == 0
        assert bg["skipped_cloud_libraries"] == 1
        assert bg["enqueued"] == 0

        # Mint scoped tokens: mcp:read MUST be blocked (403); curate MUST succeed (200)
        tok_read = client.post(
            "/api/v1/auth/tokens", headers=hdrs, json={"name": "ro-bot", "scope": "mcp:read"}
        ).json()["token"]
        tok_curate = client.post(
            "/api/v1/auth/tokens", headers=hdrs, json={"name": "cd2-hook", "scope": "curate"}
        ).json()["token"]

        r_denied = client.post(
            "/api/v1/libraries/cloud-115/notify",
            headers={"Authorization": f"Bearer {tok_read}"},
            json={"subpath": "drop_a", "sync": True},
        )
        assert r_denied.status_code == 403

        # Path traversal guard
        r_trav = client.post(
            "/api/v1/libraries/cloud-115/notify",
            headers={"Authorization": f"Bearer {tok_curate}"},
            json={"subpath": "../../outside", "sync": True},
        )
        assert r_trav.status_code == 400

        # Targeted notify on drop_a discovers ONLY IPZZ-333 (ignores drop_b) with ZERO ffmpeg calls!
        r_ok = client.post(
            "/api/v1/libraries/cloud-115/notify",
            headers={"Authorization": f"Bearer {tok_curate}"},
            json={"subpath": "drop_a", "sync": True},
        )
        assert r_ok.status_code == 200, r_ok.text
        ndata = r_ok.json()
        assert ndata["new_canonical_keys"] == ["IPZZ-333"]
        assert ndata["enqueued"] == 1
        assert ndata["processed_sync"] == 1
        assert ffmpeg_calls["count"] == 0

        with ctx.db.user_db() as uconn:
            jrow = uconn.execute(
                "SELECT state, stage_results_json FROM ingest_pipeline_jobs WHERE canonical_key = 'IPZZ-333'"
            ).fetchone()
            assert jrow is not None and jrow["state"] == "done"
            s2 = json.loads(jrow["stage_results_json"]).get("stage2") or {}
            assert s2.get("cloud_guarded") is True
            assert s2.get("embedded_sub_extracted") is False


def test_llm_graceful_skip_stage_policies_restart_and_ai_warmup(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    ctx = app.state.ctx
    srt_bytes = _build_srt(36)

    media_root = tmp_path / "policy_media"
    media_root.mkdir(parents=True)
    (media_root / "MIDE-101.mp4").write_bytes(b"\x00" * 4096)
    _write_nfo(media_root / "MIDE-101.nfo", number="MIDE-101", title="测试片一", plot="简介一", actors=["三上悠亚"])
    (media_root / "MIDE-101.chs.srt").write_bytes(srt_bytes)

    (media_root / "MIDE-102.mp4").write_bytes(b"\x00" * 4096)
    _write_nfo(media_root / "MIDE-102.nfo", number="MIDE-102", title="测试片二", plot="简介二", actors=["葵司"])
    (media_root / "MIDE-102.chs.srt").write_bytes(srt_bytes)

    with TestClient(app) as client:
        hdrs = _setup_admin(client)
        client.post(
            "/api/v1/libraries",
            headers=hdrs,
            json={
                "library_key": "local-pol",
                "name": "策略测试库",
                "provider": "local",
                "root_path": str(media_root),
                "read_only": True,
                "is_cloud_mount": False,
            },
        )

        # 1) Configure stage policies via GET/PUT /api/v1/ingest/pipeline/config
        c_get = client.get("/api/v1/ingest/pipeline/config", headers=hdrs)
        assert c_get.status_code == 200
        assert c_get.json()["config"]["stage1_scrape"] == "immediate"

        # Set a 1-hour night window guaranteed NOT to contain current hour, and stage4_ai='night_only'
        cur_h = time.localtime().tm_hour
        non_cur_h = (cur_h + 3) % 24
        non_cur_end = (cur_h + 4) % 24
        c_put = client.put(
            "/api/v1/ingest/pipeline/config",
            headers=hdrs,
            json={
                "stage3_subtitle": "off",
                "stage4_ai": "night_only",
                "night_start_hour": non_cur_h,
                "night_end_hour": non_cur_end,
            },
        )
        assert c_put.status_code == 200
        assert c_put.json()["config"]["stage3_subtitle"] == "off"
        assert c_put.json()["config"]["stage4_ai"] == "night_only"

        # Scan & drain during daytime -> jobs complete stage 1..3 and defer at stage 4!
        sres = ctx.ingest_pipeline.run_incremental_local_scans(force=True, start_async=False)
        assert sres["enqueued"] == 2
        ctx.ingest_pipeline.drain_sync(max_jobs=10, force_night=False)

        with ctx.db.user_db() as uconn:
            r1 = uconn.execute("SELECT stage, state FROM ingest_pipeline_jobs WHERE canonical_key = 'MIDE-101'").fetchone()
            assert r1["stage"] == 3 and r1["state"] == "deferred_night"

        # 2) LLM unconfigured (base_url="") + force_night=True -> graceful zero-crash skip!
        ctx.ingest_pipeline.process_job("MIDE-101", force_night=True)
        with ctx.db.user_db() as uconn:
            r1_after = uconn.execute(
                "SELECT stage, state, stage_results_json FROM ingest_pipeline_jobs WHERE canonical_key = 'MIDE-101'"
            ).fetchone()
            assert r1_after["state"] == "done" and r1_after["stage"] == 4
            s4 = json.loads(r1_after["stage_results_json"])["stage4"]
            assert s4["chapters_status"] == "llm_unconfigured"

        # 3) Simulate crash mid-flight (state='running', stage=1) + LLM circuit tripped -> restart recovery resumes cleanly!
        ctx.llm.save_config(LLMConfig(base_url="http://127.0.0.1:9/v1", model="test-chat", api_key="sk-fuse"))
        ctx.llm._circuit_tripped = True
        with ctx.db.user_db() as uconn:
            uconn.execute(
                "UPDATE ingest_pipeline_jobs SET stage = 1, state = 'running' WHERE canonical_key = 'MIDE-102'"
            )
        ctx.ingest_pipeline.start_worker()
        ctx.ingest_pipeline.stop_worker()
        with ctx.db.user_db() as uconn:
            # Either worker already processed or reset to pending/deferred_night
            r2_mid = uconn.execute("SELECT state FROM ingest_pipeline_jobs WHERE canonical_key = 'MIDE-102'").fetchone()
            assert r2_mid["state"] in ("pending", "deferred_night", "done")
        ctx.ingest_pipeline.process_job("MIDE-102", force_night=True)
        with ctx.db.user_db() as uconn:
            r2_after = uconn.execute(
                "SELECT stage, state, stage_results_json FROM ingest_pipeline_jobs WHERE canonical_key = 'MIDE-102'"
            ).fetchone()
            assert r2_after["state"] == "done" and r2_after["stage"] == 4
            s4_2 = json.loads(r2_after["stage_results_json"])["stage4"]
            assert s4_2["chapters_status"] in ("fuse_skipped", "fuse_tripped")

        # 4) Restoring a model must not opt the user into historical backfill.
        ctx.llm._circuit_tripped = False
        ctx.llm.save_config(
            LLMConfig(
                base_url="http://127.0.0.1:9/v1",
                model="test-chat",
                api_key="sk-fuse",
                window_start_hour=0,
                window_end_hour=0,
                paused=False,
            )
        )
        ctx.llm._transport = httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "summary": "历史老片夜间自动补齐章节梗概。",
                                        "ai_tags": ["加班独处"],
                                        "candidate_tags": [],
                                        "chapters": [
                                            {
                                                "start_line": 1,
                                                "end_line": 20,
                                                "quote_line": 6,
                                                "kind": "plot",
                                                "title": "历史补齐第一章",
                                                "detail": "自动补齐的剧情章节。",
                                            }
                                        ],
                                    },
                                    ensure_ascii=False,
                                )
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 90, "completion_tokens": 60},
                },
            )
        )
        assert ctx.subtitles.get_chapters_policy()["warm_mode"] == "on_demand"
        cold = ctx.caretaker.run_job("ai_warmup")
        assert cold["ok"] and cold["stats"]["chapters_analyzed"] == 0
        # Save the opt-in while the automatic starter is gated, so its
        # separate worker cannot race this deterministic caretaker run.
        ctx.llm._circuit_tripped = True
        try:
            assert ctx.subtitles.save_chapters_policy(warm_mode="backfill")["warm_mode"] == "backfill"
        finally:
            ctx.llm._circuit_tripped = False
        warm = ctx.caretaker.run_job("ai_warmup")
        assert warm["ok"] is True
        assert int(warm["stats"]["chapters_analyzed"]) >= 2
        with ctx.db.user_db() as uconn:
            ok_cnt = int(uconn.execute("SELECT COUNT(*) FROM media_chapters WHERE status = 'ok'").fetchone()[0])
            story_cnt = int(uconn.execute("SELECT COUNT(*) FROM story_scripts").fetchone()[0])
            assert ok_cnt >= 2
            assert story_cnt == 0


def test_stage1_optional_auto_organize_on_tier0(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    ctx = app.state.ctx
    media_root = tmp_path / "org_media"
    media_root.mkdir(parents=True)
    src_vid = media_root / "JUQ-888.mp4"
    src_vid.write_bytes(b"\x00" * 4096)
    _write_nfo(media_root / "JUQ-888.nfo", number="JUQ-888", title="整理测试影片", plot="简介", actors=["三上悠亚"])

    for prov in ctx.subtitles.providers.all():
        prov._transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"code": 0, "data": []}))

    with TestClient(app) as client:
        hdrs = _setup_admin(client)
        client.post(
            "/api/v1/libraries",
            headers=hdrs,
            json={
                "library_key": "local-org",
                "writeback_enabled": True,
                "name": "可整理本地库",
                "provider": "local",
                "root_path": str(media_root),
                "read_only": False,
                "is_cloud_mount": False,
            },
        )
        # Explicitly enable organizer + auto_on_tier0 on writable non-cloud local library
        r_pol = client.put(
            "/api/v1/organizer/policies/local-org",
            headers=hdrs,
            json={"enabled": True, "auto_on_tier0": True, "mode": "move", "target_root": str(media_root)},
        )
        assert r_pol.status_code == 200, r_pol.text

        sres = ctx.ingest_pipeline.run_incremental_local_scans(force=True, start_async=False)
        assert sres["enqueued"] == 1
        assert ctx.ingest_pipeline.drain_sync(max_jobs=5) == 1

        # Verify file was organized into normalized target folder & daily counter recorded
        assert not src_vid.exists()
        moved_files = list(media_root.rglob("JUQ-888*.mp4"))
        assert len(moved_files) == 1
        assert moved_files[0] != src_vid and moved_files[0].parent.name == "JUQ-888"
        assert ctx.ingest_pipeline.today_metrics()["auto_organized"] >= 1


def test_watchdog_backfills_existing_library_without_daily_job(tmp_path):
    """Force just the 900-second deadline due, with no caretaker job due and no UI warmup."""
    app = _make_app(tmp_path)
    ctx = app.state.ctx
    media = tmp_path / "demo.mp4"
    media.write_bytes(b"local")
    media.with_suffix(".chs.srt").write_bytes(_build_srt(36))
    still = tmp_path / "still.jpg"
    Image.effect_noise((720, 480), 80).convert("RGB").save(still)
    with ctx.db.catalog_db() as conn:
        iid = conn.execute(
            "INSERT INTO catalog_items(canonical_key,number,title,content_type,extrafanart_json,created_at,updated_at) "
            "VALUES('DEMO-1','DEMO-1','テスト日本語タイトル','jav',?,'t','t')", (json.dumps([str(still)]),)
        ).lastrowid
        conn.execute(
            "INSERT INTO catalog_sources(item_id,library_key,provider,file_path,has_external_sub,created_at,updated_at) "
            "VALUES(?,'demo','local',?,1,'t','t')", (iid, str(media)),
        )
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE caretaker_jobs SET schedule_mode='manual'")
        for key in ("chapters_backfill_policy", "translate_policy_v1"):
            conn.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,'t')",
                         (key, json.dumps({"warm_mode": "backfill"})))
    ctx.vision.save_ml_config(ml_base_url="https://vision.test", protocol="openai")
    ctx.vision._transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"embedding": [0.1, 0.9]}))
    ctx.llm.save_config(LLMConfig(base_url="https://model.test/v1", model="test"))
    responses = iter([json.dumps({"summary": "章节摘要", "chapters": [
        {"start_line": 1, "end_line": 36, "quote_line": 3, "kind": "plot", "title": "见面"},
    ]}), "测试标题"])
    ctx.llm._transport = httpx.MockTransport(lambda req: httpx.Response(
        200, json={"choices": [{"message": {"content": next(responses)}}],
                   "usage": {"prompt_tokens": 10, "completion_tokens": 10}},
    ))
    ctx.caretaker._idle_due = 0
    with TestClient(app):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            stats = ctx.translator.get_translate_backfill_status()["idle_stats"]
            if stats["last_tick_at"]:
                break
            time.sleep(0.05)
        assert stats["last_status"] == "ran", stats
        assert (stats["today_vision"], stats["today_chapters"], stats["today_translate"]) == (1, 1, 1)
        assert not ctx.caretaker.idle_ai_due()
        with ctx.db.user_db() as conn:
            assert conn.execute("SELECT status FROM media_chapters").fetchone()[0] == "ok"
            assert conn.execute("SELECT COUNT(*) FROM still_embeddings").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM story_scripts").fetchone()[0] == 0
        with ctx.db.catalog_db() as conn:
            assert conn.execute("SELECT title FROM catalog_items").fetchone()[0] == "测试标题"
            assert conn.execute("SELECT title FROM catalog_fts").fetchone()[0] == "测试标题"
