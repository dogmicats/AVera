"""M3 end-to-end test suite: Full-Scenario AI, Caretaker & SLA Watchdog, Subscription Pool, Sniffer, Plugins & MCP."""

from __future__ import annotations

import io
import json
import os
import shutil
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image, ImageOps

from server.ai.palette import extract_oklch_palette
from server.ai.subtitles import decode_subtitle_bytes
from server.app import create_app
from server.config import AveraSettings
from server.db.connection import utc_now_iso
from server.ingest.pool import extract_all_numbers
from server.ingest.sniffer import parse_resource_links
from server.scraper.adapters import BaseScraperAdapter, SourceBlockedError
from server.scraper.engine import ScraperEngine
from server.scraper.organizer import format_actor_dir, render_target_relpath, sanitize_segment


def _make_app(tmp_path: Path):
    settings = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        sandbox_mode=True,
        sandbox_limit=100,
    )
    return create_app(settings)


def _setup_admin(client: TestClient) -> dict[str, str]:
    r = client.post(
        "/api/v1/auth/setup",
        json={"username": "admin", "password": "AveraM3Password1!"},
    )
    assert r.status_code == 200, r.text
    lr = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "AveraM3Password1!", "device_name": "M3Test", "device_type": "cli"},
    )
    assert lr.status_code == 200, lr.text
    token = lr.json()["bearer_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_sample_catalog(app, tmp_path: Path) -> None:
    """Seed realistic sample films + local posters + stills for M3 tests."""
    ctx = app.state.ctx
    assets = ctx.settings.assets_dir
    assets.mkdir(parents=True, exist_ok=True)

    # Create two vivid test images (warm crimson & cool cobalt) for OKLCH & blindbox
    p1 = assets / "poster_ssis406.webp"
    Image.new("RGB", (300, 450), (195, 58, 92)).save(p1, format="WEBP")
    p2 = assets / "poster_ipx999.webp"
    Image.new("RGB", (300, 450), (42, 96, 178)).save(p2, format="WEBP")
    s1 = assets / "still_1.webp"
    ImageOps.colorize(Image.linear_gradient("L").resize((640, 360)), (220, 140, 90), "white").save(s1, format="WEBP")
    s2 = assets / "still_2.webp"
    ImageOps.colorize(Image.linear_gradient("L").resize((640, 360)), (30, 50, 95), "white").save(s2, format="WEBP")

    now = utc_now_iso()
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT OR IGNORE INTO libraries(library_key, name, provider, root_path, read_only, created_at, updated_at) "
            "VALUES('local-m3', 'M3测试库', 'local', ?, 1, ?, ?)",
            (str(tmp_path / "media"), now, now),
        )
        films = [
            (
                "SSIS-406",
                "SSIS-406",
                "SSIS-406 三上悠亚 职场出差暖光治愈物语",
                "出差雨夜留宿酒店的温柔互动故事",
                "2023-06-15",
                7200,
                "S1 NO.1 STYLE",
                "S1",
                json.dumps(["三上悠亚", "葵司"], ensure_ascii=False),
                json.dumps(["制服诱惑", "黑丝", "剧情", "职场"], ensure_ascii=False),
                str(p1),
                json.dumps([str(s1), str(s2)], ensure_ascii=False),
            ),
            (
                "SSIS-407",
                "SSIS-407",
                "SSIS-407 三上悠亚 办公室OL反差日常",
                "白天干练女上司晚上温柔反转",
                "2024-02-10",
                7500,
                "S1 NO.1 STYLE",
                "S1",
                json.dumps(["三上悠亞"], ensure_ascii=False),  # Traditional Chinese duplicate for actor_dedupe!
                json.dumps(["制服诱惑", "眼镜", "女上司"], ensure_ascii=False),
                str(p2),
                json.dumps([str(s2)], ensure_ascii=False),
            ),
            (
                "IPX-999",
                "IPX-999",
                "IPX-999 葵司 温泉旅馆独处夜",
                "日式温泉旅馆和服浴衣氛围",
                "2022-11-20",
                6800,
                "IDEA POCKET",
                "IP",
                json.dumps(["葵司"], ensure_ascii=False),
                json.dumps(["温泉", "浴衣", "治愈"], ensure_ascii=False),
                str(p2),
                json.dumps([str(s1)], ensure_ascii=False),
            ),
        ]
        for f in films:
            cur = cconn.execute(
                "INSERT INTO catalog_items("
                "canonical_key, number, title, plot, release_date, runtime_sec, studio, publisher, "
                "actors_json, tags_json, poster_path, extrafanart_json, created_at, updated_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (*f, now, now),
            )
            item_id = int(cur.lastrowid)
            # SSIS-406 starts as plain 1080P (no 4K/sub) so an incoming 4K+中字 triggers upgrade_available!
            vtags = ["1080P"] if f[0] == "SSIS-406" else ["4K", "中字", "破解"]
            fsize = 2 * 1024**3 if f[0] == "SSIS-406" else 12 * 1024**3
            cconn.execute(
                "INSERT INTO catalog_sources("
                "item_id, library_key, provider, external_id, file_path, file_size, "
                "version_tags_json, has_external_sub, is_online, created_at, updated_at"
                ") VALUES(?,?,?,?,?,?,?,?,1,?,?)",
                (
                    item_id,
                    "local-m3",
                    "local",
                    f"/media/{f[0]}.mp4",
                    f"/media/{f[0]}.mp4",
                    fsize,
                    json.dumps(vtags, ensure_ascii=False),
                    0 if f[0] == "SSIS-406" else 1,
                    now,
                    now,
                ),
            )


def _build_srt(lines: int) -> bytes:
    blocks = []
    for i in range(1, lines + 1):
        s_sec = i * 5
        e_sec = s_sec + 3
        sh, sm, ss = s_sec // 3600, (s_sec % 3600) // 60, s_sec % 60
        eh, em, es = e_sec // 3600, (e_sec % 3600) // 60, e_sec % 60
        if i == 5:
            txt = "今晚加班出差只有我们两个人在办公室，雨越下越大了。"
        elif i == 25:
            txt = "其实从以前我就一直很欣赏前辈的温柔。"
        elif i == 35:
            txt = "啊啊 不要停 太舒服了 快一点"
        else:
            txt = f"第 {i} 句职场日常对话推进剧情发展。"
        blocks.append(f"{i}\n{sh:02d}:{sm:02d}:{ss:02d},000 --> {eh:02d}:{em:02d}:{es:02d},000\n{txt}\n")
    return "\n".join(blocks).encode("utf-8")


# ---------------------------------------------------------------------------
# 1. OKLCH Palette & Subtitle Encoding / Plot Chapters / Story Mode
# ---------------------------------------------------------------------------


def test_oklch_palette_and_wcag_contrast(tmp_path: Path) -> None:
    img = tmp_path / "crimson.png"
    Image.new("RGB", (200, 300), (196, 48, 86)).save(img)
    pal = extract_oklch_palette([img])
    assert pal["dominant"].startswith("#")
    assert pal["secondary"].startswith("#")
    assert pal["muted_bg"].startswith("#")
    assert pal["glow"].startswith("#")
    assert pal["on_dominant"] in ("#FFFFFF", "#0B0B0F")


def test_subtitle_encoding_scorer_and_plot_chapters_and_story(tmp_path: Path) -> None:
    # Encoding scorer: UTF-16LE + GBK vs Shift-JIS
    gbk_raw = "1\n00:00:01,000 --> 00:00:03,000\n今晚加班留在公司一起整理文件。\n".encode("gb18030")
    txt_gbk, enc_gbk = decode_subtitle_bytes(gbk_raw)
    assert "今晚加班" in txt_gbk and enc_gbk == "GBK"

    sjis_raw = "1\n00:00:01,000 --> 00:00:03,000\nおはようございます、今日もよろしくね。\n".encode("shift_jis")
    txt_sjis, enc_sjis = decode_subtitle_bytes(sjis_raw)
    assert "おはようございます" in txt_sjis and enc_sjis == "Shift-JIS"

    u16_raw = "1\n00:00:01,000 --> 00:00:03,000\n温柔治愈的雨夜故事\n".encode("utf-16")
    txt_u16, enc_u16 = decode_subtitle_bytes(u16_raw)
    assert "雨夜故事" in txt_u16 and "UTF-16" in enc_u16

    app = _make_app(tmp_path)
    _seed_sample_catalog(app, tmp_path)
    with TestClient(app) as client:
        hdrs = _setup_admin(client)

        # Short subtitle (<30 lines) -> 0-token no_plot short-circuit
        short_srt = _build_srt(12)
        up1 = client.post(
            "/api/v1/ai/subtitles/IPX-999/upload?analysis_only=true",
            headers=hdrs,
            files={"file": ("IPX-999.srt", io.BytesIO(short_srt), "text/plain")},
        )
        assert up1.status_code == 200, up1.text
        assert up1.json()["analysis_only"] is True
        ch_short = client.post("/api/v1/ai/chapters/IPX-999/analyze", headers=hdrs)
        assert ch_short.status_code == 200
        assert ch_short.json()["status"] == "no_plot"

        # Rich subtitle (>=30 lines) -> deterministic chapter split + plot tags + lazy Story Mode
        rich_srt = _build_srt(45)
        up2 = client.post(
            "/api/v1/ai/subtitles/SSIS-406/upload",
            headers=hdrs,
            files={"file": ("SSIS-406.srt", io.BytesIO(rich_srt), "text/plain")},
        )
        assert up2.status_code == 200, up2.text
        ch_rich = client.post("/api/v1/ai/chapters/SSIS-406/analyze", headers=hdrs)
        assert ch_rich.status_code == 200, ch_rich.text
        ch_data = ch_rich.json()
        assert ch_data["status"] == "ok"
        assert len(ch_data["chapters"]) >= 2

        # Lazy Visual Light-Novel Story Mode + cache hit on 2nd call
        st1 = client.post("/api/v1/ai/story/SSIS-406", headers=hdrs, json={"style": "cinematic"})
        assert st1.status_code == 200, st1.text
        assert st1.json()["cached"] is False
        assert len(st1.json()["pages"]) >= 2

        st2 = client.post("/api/v1/ai/story/SSIS-406", headers=hdrs, json={"style": "cinematic"})
        assert st2.status_code == 200
        assert st2.json()["cached"] is True

        # Controlled plot_tags auto-promotion at >= 3 hits
        ctx = app.state.ctx
        ctx.subtitles._record_plot_tags(["全新独创剧情"])
        ctx.subtitles._record_plot_tags(["全新独创剧情"])
        with ctx.db.user_db() as uconn:
            r_before = uconn.execute("SELECT status FROM plot_tags WHERE name = '全新独创剧情'").fetchone()
            assert r_before["status"] == "candidate"
        ctx.subtitles._record_plot_tags(["全新独创剧情"])
        with ctx.db.user_db() as uconn:
            r_after = uconn.execute("SELECT status FROM plot_tags WHERE name = '全新独创剧情'").fetchone()
            assert r_after["status"] == "promoted"


# ---------------------------------------------------------------------------
# 2. Shorts Invisible 4-Tier Wave, Vision Channels, Actor Universe & Blindbox
# ---------------------------------------------------------------------------


def test_shorts_vision_actor_universe_and_3d_search(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    _seed_sample_catalog(app, tmp_path)
    with TestClient(app) as client:
        hdrs = _setup_admin(client)

        # Upload a hardsub-marked subtitle to IPX-999 and regular subtitle to SSIS-406, then analyze SSIS-406 chapters
        client.post(
            "/api/v1/ai/subtitles/IPX-999/upload?analysis_only=true",
            headers=hdrs,
            files={"file": ("IPX-999.srt", io.BytesIO(_build_srt(35)), "text/plain")},
        )
        client.post(
            "/api/v1/ai/subtitles/SSIS-406/upload?analysis_only=false",
            headers=hdrs,
            files={"file": ("SSIS-406.srt", io.BytesIO(_build_srt(35)), "text/plain")},
        )
        client.post("/api/v1/ai/chapters/SSIS-406/analyze", headers=hdrs)

        # Shorts feed: strictly invisible wave (show_heat_ui is False), hardsub guard suppresses cues for IPX-999
        sf = client.get("/api/v1/shorts/feed?limit=5&pace=balanced", headers=hdrs)
        assert sf.status_code == 200, sf.text
        sf_data = sf.json()
        assert sf_data["show_heat_ui"] is False
        assert len(sf_data["items"]) >= 3
        ipx_card = next(x for x in sf_data["items"] if x["canonical_key"] == "IPX-999")
        assert ipx_card["hardsub"] is True and ipx_card["cues"] == []
        ssis_card = next(x for x in sf_data["items"] if x["canonical_key"] == "SSIS-406")
        assert ssis_card["hardsub"] is False and len(ssis_card["cues"]) >= 1

        # Feedback adapts bias
        fb = client.post(
            "/api/v1/shorts/feedback",
            headers=hdrs,
            json={"canonical_key": "SSIS-406", "action": "skip_fast", "heat_level": 1, "watch_ms": 800},
        )
        assert fb.status_code == 200

        # 14 preset Visual Channels + custom channel creation
        vc = client.get("/api/v1/ai/visual-channels", headers=hdrs)
        assert vc.status_code == 200
        assert len(vc.json()["items"]) >= 14
        vc_new = client.post(
            "/api/v1/ai/visual-channels",
            headers=hdrs,
            json={"name": "暖光制服频道", "prompt": "制服 职场 暖光"},
        )
        assert vc_new.status_code == 200
        vc_q = client.get("/api/v1/ai/visual-channels/query?q=制服", headers=hdrs)
        assert vc_q.status_code == 200 and vc_q.json()["total"] >= 1

        # Living Actor Universe (wardrobe hides groups with <2 items)
        au = client.get("/api/v1/actors/三上悠亚/universe", headers=hdrs)
        assert au.status_code == 200
        au_data = au.json()
        assert au_data["film_count"] >= 1
        for g in au_data["wardrobe"]:
            assert g["count"] >= 2

        # Contrast Blindbox {front, back}
        bb = client.get("/api/v1/ai/contrast-blindbox?limit=6", headers=hdrs)
        assert bb.status_code == 200
        assert len(bb.json()["items"]) >= 1
        card0 = bb.json()["items"][0]
        assert "front" in card0 and "back" in card0

        # 3D Hybrid Search + Smart Collections + Moment Playlists + Actor Radar compilation folding
        s3 = client.get("/api/v1/search/smart?q=2023年后 制服 未看过", headers=hdrs)
        assert s3.status_code == 200
        assert s3.json()["query"]["min_year"] == 2023
        assert s3.json()["total"] >= 1

        sc = client.post(
            "/api/v1/collections/smart",
            headers=hdrs,
            json={"name": "2023后制服精选", "rules": {"year_from": 2023, "tag": "制服"}},
        )
        assert sc.status_code == 200
        mp = client.post("/api/v1/collections/moments", headers=hdrs, json={"name": "心动片段"})
        pid = mp.json()["id"]
        mi = client.post(
            f"/api/v1/collections/moments/{pid}/items",
            headers=hdrs,
            json={"canonical_key": "SSIS-406", "start_ms": 15000, "end_ms": 45000, "label": "雨夜开场"},
        )
        assert mi.status_code == 200

        # Actor Radar with compilation denoising & folding
        client.post("/api/v1/radar/follows", headers=hdrs, json={"actor_key": "三上悠亚"})
        client.post(
            "/api/v1/radar/candidates",
            headers=hdrs,
            json={
                "actor_key": "三上悠亚",
                "canonical_key": "SSIS-888",
                "title": "三上悠亚 最新单体新作",
                "release_date": "2026-11-01",
                "runtime_sec": 7200,
                "actors": ["三上悠亚"],
            },
        )
        client.post(
            "/api/v1/radar/candidates",
            headers=hdrs,
            json={
                "actor_key": "三上悠亚",
                "canonical_key": "OFJE-999",
                "title": "S1 12時間 BEST 総集編 精选合集",
                "release_date": "2026-11-02",
                "runtime_sec": 43200,
                "actors": ["三上悠亚", "葵司", "桥本有菜", "天使萌", "明里䌷", "相泽南", "枫可怜"],
            },
        )
        rad = client.get("/api/v1/radar", headers=hdrs).json()
        assert len(rad["regular_items"]) == 1 and rad["regular_items"][0]["canonical_key"] == "SSIS-888"
        assert len(rad["folded_compilations"]) == 1 and rad["folded_compilations"][0]["canonical_key"] == "OFJE-999"


# ---------------------------------------------------------------------------
# 3. Library Caretaker, 4-State SLA Watchdog & Reversible Actor Merge
# ---------------------------------------------------------------------------


def test_caretaker_builtin_jobs_sla_watchdog_and_actor_merge(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    _seed_sample_catalog(app, tmp_path)
    with TestClient(app) as client:
        hdrs = _setup_admin(client)

        # All 7 built-in jobs run cleanly (file_organizer defaults to enabled=False)
        for jid in (
            "subtitle_backfill",
            "metadata_enrich",
            "cover_polish",
            "actor_dedupe",
            "quality_scan",
            "ai_warmup",
            "file_organizer",
        ):
            rr = client.post(f"/api/v1/caretaker/jobs/{jid}/run", headers=hdrs)
            assert rr.status_code == 200, f"{jid}: {rr.text}"
            assert rr.json()["ok"] is True

        # External heartbeat + consecutive failures escalate to needs_attention + open sanitized incident
        for _ in range(3):
            hb = client.post(
                "/api/v1/caretaker/heartbeat",
                headers=hdrs,
                json={
                    "job_id": "nas_daily_sync",
                    "name": "NAS 每日同步",
                    "status": "failed",
                    "error": "Proxy error http://user:secretpass@127.0.0.1:7890 token=sk-secret-1234567890",
                    "fix_hint": "检查代理密码与网络连接",
                },
            )
            assert hb.status_code == 200
        dig = client.get("/api/v1/caretaker/digest", headers=hdrs).json()
        assert dig["open_incidents"]
        inc_id = dig["open_incidents"][0]["id"]
        san = client.get(f"/api/v1/caretaker/incidents/{inc_id}/diagnostics", headers=hdrs).json()
        raw_dump = json.dumps(san, ensure_ascii=False)
        assert "secretpass" not in raw_dump
        assert "sk-secret-1234567890" not in raw_dump

        # Force stale heartbeat -> SLA Watchdog marks stalled
        with app.state.ctx.db.user_db() as uconn:
            uconn.execute(
                "UPDATE caretaker_jobs SET last_run_at = '2020-01-01T00:00:00Z', last_ok_at = '2020-01-01T00:00:00Z', "
                "state = 'healthy', sla_minutes = 60, enabled = 1 WHERE job_id = 'nas_daily_sync'"
            )
        dig2 = client.get("/api/v1/caretaker/digest", headers=hdrs).json()
        nas_job = next(j for j in dig2["jobs"] if j["job_id"] == "nas_daily_sync")
        assert nas_job["state"] == "stalled"

        # Reversible actor merge: 三上悠亞 -> 三上悠亚
        mg = client.post(
            "/api/v1/caretaker/actors/merge",
            headers=hdrs,
            json={"source_name": "三上悠亞", "target_name": "三上悠亚"},
        )
        assert mg.status_code == 200 and mg.json()["updated_films"] == 1


# ---------------------------------------------------------------------------
# 4. Subscription Pool, Permanent Tombstone Ledger & Magnet/ED2K Sniffer
# ---------------------------------------------------------------------------


def test_subscription_pool_tombstone_fulfill_and_sniffer(tmp_path: Path) -> None:
    assert extract_all_numbers("本周推荐 SSIS-101、IPX-202 还有 FC2-PPV-1234567 必看") == [
        "SSIS-101",
        "IPX-202",
        "FC2-PPV-1234567",
    ]
    assert len(parse_resource_links("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=ABW-100.4K.mp4", "ABW-100")) == 1

    app = _make_app(tmp_path)
    _seed_sample_catalog(app, tmp_path)
    with TestClient(app) as client:
        hdrs = _setup_admin(client)

        # Multi-number post splitting + keyword blocklist + upgrade_available vs owned_sufficient
        imp = client.post(
            "/api/v1/pool/import-batch",
            headers=hdrs,
            json={
                "source_channel": "rss_forum",
                "blocked_keywords": ["赌博广告"],
                "items": [
                    {
                        "title": "本周精选三部曲",
                        "body": "强推 ABW-101 还有 MIDV-202 以及 MIDE-303，剧情神作",
                        "ingest_note": "来自老哥神评：开头10分钟封神",
                    },
                    {
                        "title": "包含赌博广告的垃圾帖",
                        "body": "SPAM-999",
                    },
                    {
                        # SSIS-406 is owned as 1080P -> incoming 4K+中字 must classify as upgrade_available!
                        "number": "SSIS-406",
                        "title": "SSIS-406 4K 中字洗版源",
                        "version_tags": ["4K", "中字"],
                        "file_size": 10 * 1024**3,
                    },
                    {
                        # IPX-999 is already 4K+中字+破解 -> incoming plain 720P is owned_sufficient & skipped!
                        "number": "IPX-999",
                        "title": "IPX-999 普通版",
                        "version_tags": ["720P"],
                    },
                ],
            },
        )
        assert imp.status_code == 200, imp.text
        im = imp.json()
        assert im["inserted_new"] == 3
        assert im["upgrade_available"] == 1
        assert im["skipped_filtered"] == 1
        assert im["skipped_owned"] == 1

        # Swipe Triage: tombstone ABW-101 -> permanently blocks re-ingest until restored!
        pool = client.get("/api/v1/pool/items", headers=hdrs).json()["items"]
        abw = next(x for x in pool if x["canonical_key"] == "ABW-101")
        midv = next(x for x in pool if x["canonical_key"] == "MIDV-202")
        client.post(f"/api/v1/pool/items/{abw['id']}/decide", headers=hdrs, json={"decision": "tombstone"})
        client.post(f"/api/v1/pool/items/{midv['id']}/decide", headers=hdrs, json={"decision": "want"})

        re_imp = client.post(
            "/api/v1/pool/import-batch",
            headers=hdrs,
            json={"source_channel": "userscript_import", "items": [{"number": "ABW-101", "title": "再次推来"}]},
        ).json()
        assert re_imp["skipped_tombstone"] == 1

        # Restore tombstone works
        rest = client.post("/api/v1/pool/tombstones/ABW-101/restore", headers=hdrs).json()
        assert rest["restored"] is True

        # Auto-fulfillment surfaces the note only in its owner's comments.
        with app.state.ctx.db.catalog_db() as cconn:
            now = utc_now_iso()
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, created_at, updated_at) VALUES('MIDV-202','MIDV-202','MIDV-202',?,?)",
                (now, now),
            )
        # A metadata record alone cannot deliver the wish or inherit the note.
        app.state.ctx.pool.reconcile_fulfilled()
        waiting = client.get("/api/v1/pool/items?state=wanted", headers=hdrs).json()["items"]
        assert any(r["canonical_key"] == "MIDV-202" for r in waiting)
        with app.state.ctx.db.catalog_db() as cconn:
            assert not cconn.execute("SELECT 1 FROM catalog_comments WHERE canonical_key='MIDV-202'").fetchone()
            cconn.execute(
                "INSERT INTO catalog_sources(item_id, provider, library_key, file_path, created_at, updated_at) "
                "SELECT id,'local','local','/media/MIDV-202.mp4',?,? FROM catalog_items WHERE canonical_key='MIDV-202'",
                (now, now),
            )
        promoted_n = app.state.ctx.pool.reconcile_fulfilled()
        assert promoted_n >= 1
        assert app.state.ctx.pool.reconcile_fulfilled() == 0
        with app.state.ctx.db.catalog_db() as cconn:
            cmt = cconn.execute("SELECT body FROM catalog_comments WHERE canonical_key='MIDV-202'").fetchone()
            assert cmt is None
        personal = app.state.ctx.media_exp.list_catalog_comments("MIDV-202", user_id=1)
        assert any("开头10分钟封神" in r["body"] for r in personal)

        # Magnet/ED2K light sniffer: rejects <50MB spam & filename mismatch, accepts valid MIDV-202 & renders Wanted RSS
        sn = client.post(
            "/api/v1/ingest/sniff",
            headers=hdrs,
            json={
                "canonical_key": "MIDE-303",
                "links": [
                    "magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa&dn=MIDE-303-UC-4K.mp4&xl=8500000000",
                    "magnet:?xt=urn:btih:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb&dn=MIDE-303-fake.exe&xl=1024000",
                    "magnet:?xt=urn:btih:cccccccccccccccccccccccccccccccccccccccc&dn=OTHER-999.mp4&xl=5000000000",
                ],
            },
        )
        assert sn.status_code == 200, sn.text
        sd = sn.json()
        assert sd["saved"] == 1
        assert len(sd["top_resources"]) == 1

        # Mark MIDE-303 wanted -> appears in /api/v1/ingest/wanted.xml RSS!
        mide = next(x for x in pool if x["canonical_key"] == "MIDE-303")
        client.post(f"/api/v1/pool/items/{mide['id']}/decide", headers=hdrs, json={"decision": "want"})
        rss = client.get("/api/v1/ingest/wanted.xml", headers=hdrs)
        assert rss.status_code == 200
        assert "MIDE-303" in rss.text and "magnet:?xt=urn:btih:aaaa" in rss.text


# ---------------------------------------------------------------------------
# 5. Six-Slot Plugin Engine (Fault Isolation) + Native MCP Server + Userscript
# ---------------------------------------------------------------------------


def test_plugins_fault_isolation_mcp_rbac_and_userscript(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    _seed_sample_catalog(app, tmp_path)

    # Exercise an explicitly installed optional action, not a fresh-install default.
    shutil.copytree(Path("plugins-examples/ok_rating"), tmp_path / "plugins" / "ok_rating")
    app.state.ctx.plugins.update_plugin("caretaker_notify", enabled=True)

    # Plant a deliberately broken plugin in /plugins to prove fault isolation never crashes AVera
    bad_dir = tmp_path / "plugins" / "broken_sample"
    bad_dir.mkdir(parents=True, exist_ok=True)
    (bad_dir / "manifest.json").write_text(
        json.dumps({"id": "broken_sample", "name": "故意崩溃插件", "slot": "actions", "entry": "plugin.py"}),
        encoding="utf-8",
    )
    (bad_dir / "plugin.py").write_text("raise RuntimeError('intentional crash')", encoding="utf-8")

    with TestClient(app) as client:
        hdrs = _setup_admin(client)

        rel = client.post("/api/v1/plugins/reload", headers=hdrs)
        assert rel.status_code == 200, rel.text
        assert rel.json()["loaded"] >= 2
        assert rel.json()["failed"] >= 1

        plist = client.get("/api/v1/plugins", headers=hdrs).json()["items"]
        by_id = {p["plugin_id"]: p for p in plist}
        assert by_id["ok_rating"]["status"] == "loaded"
        assert by_id["caretaker_notify"]["status"] == "loaded"
        assert by_id["broken_sample"]["status"] == "error"

        # Invoke external ok_rating action
        act = client.post(
            "/api/v1/plugins/ok_rating/actions/mark_ok",
            headers=hdrs,
            json={"payload": {"canonical_key": "SSIS-406"}},
        )
        assert act.status_code == 200 and act.json()["ok"] is True
        assert act.json()["result"]["ok_count"] == 1

        # Issue scoped MCP tokens (read / curate / admin) and verify 3-tier RBAC + mandatory dry_run!
        t_read = client.post("/api/v1/auth/tokens", headers=hdrs, json={"name": "mcp-read", "scope": "read"}).json()["token"]
        t_curate = client.post("/api/v1/auth/tokens", headers=hdrs, json={"name": "mcp-curate", "scope": "curate"}).json()["token"]
        t_admin = client.post("/api/v1/auth/tokens", headers=hdrs, json={"name": "mcp-admin", "scope": "admin"}).json()["token"]

        # Read token: initialize + tools/list (read tools including get_plugin_sdk_spec) + search_smart succeeds + trigger_caretaker_job denied!
        m_init = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {t_read}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        ).json()
        assert m_init["result"]["grantedScope"] == "read"

        m_list_read = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {t_read}"},
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ).json()
        read_names = {item["name"] for item in m_list_read["result"]["tools"]}
        from server.mcp.capabilities import NEW
        assert len(read_names) == len(m_list_read["result"]["tools"]) == 34
        assert "list_plugins" in read_names and len(read_names - {"list_plugins"} - NEW.keys()) == 13
        assert read_names & NEW.keys() == {k for k, v in NEW.items() if v["scope"] == "read"}
        assert not read_names.intersection({"configure_plugin", "invoke_plugin_action"})

        m_deny = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {t_read}"},
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "trigger_caretaker_job", "arguments": {"job_id": "ai_warmup"}}},
        ).json()
        assert "error" in m_deny and m_deny["error"]["code"] == -32003

        # Curate token: can trigger_caretaker_job, denied admin update_scraper_config
        m_cur_ok = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {t_curate}"},
            json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "trigger_caretaker_job", "arguments": {"job_id": "ai_warmup"}}},
        ).json()
        assert m_cur_ok["result"]["structuredContent"]["ok"] is True
        assert m_cur_ok["result"]["structuredContent"]["executed"] is False

        m_cur_deny = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {t_curate}"},
            json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "update_scraper_config", "arguments": {"action": "add_affix", "value": "test.com@"}}},
        ).json()
        assert "error" in m_cur_deny and m_cur_deny["error"]["code"] == -32003

        # Admin token: update_scraper_config MUST dry-run first unless dry_run=false & confirm=true
        m_dry = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {t_admin}"},
            json={"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "update_scraper_config", "arguments": {"action": "add_affix", "value": "mcp-ad.com@"}}},
        ).json()
        assert m_dry["result"]["structuredContent"]["dry_run"] is True
        assert m_dry["result"]["structuredContent"]["requires_confirm"] is True

        m_apply = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {t_admin}"},
            json={
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "update_scraper_config", "arguments": {"action": "add_affix", "value": "mcp-ad.com@", "dry_run": False, "confirm": True}},
            },
        ).json()
        assert m_apply["result"]["structuredContent"]["applied"] is True

        # Tampermonkey userscript served cleanly
        us = client.get("/userscript/avera-companion.user.js")
        assert us.status_code == 200
        assert "==UserScript==" in us.text and "/pool/import-batch" in us.text


# ---------------------------------------------------------------------------
# 6. Triage Wording Fix Verification (IPZZ-200 ALL_SOURCES_MISS vs SOURCES_BLOCKED)
# ---------------------------------------------------------------------------


class _Fake403Source(BaseScraperAdapter):
    source_id = "fake_blocked"
    display_name = "Fake Blocked"
    tier = 1
    priority = 10

    def fetch(self, number: str, client: Any):
        raise SourceBlockedError(self.source_id, 403, "HTTP 403 Forbidden")


class _FakeMissSource(BaseScraperAdapter):
    source_id = "fake_miss"
    display_name = "Fake Healthy Miss"
    tier = 1
    priority = 20

    def fetch(self, number: str, client: Any):
        return None


def test_triage_distinguishes_all_sources_miss_when_healthy_sources_404(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    ctx = app.state.ctx
    eng = ScraperEngine(
        ctx.db,
        ctx.rule_packs,
        ctx.proxy_router,
        assets_dir=ctx.settings.assets_dir,
        adapters=[_Fake403Source(ctx.rule_packs, ctx.proxy_router), _FakeMissSource(ctx.rule_packs, ctx.proxy_router)],
    )
    out = eng.scrape_number("IPZZ-200", persist=False)
    assert out["ok"] is False
    assert out["reason_code"] == "ALL_SOURCES_MISS"
    assert "未收录" in out["reason_human"]


# ---------------------------------------------------------------------------
# 7. Post-Scrape Local File Organizer (§12): Master Switch, UTF-8 Limit, Sidecars, Hardlink & Rollback
# ---------------------------------------------------------------------------


def test_organizer_templates_safety_move_sidecars_hardlink_and_rollback(tmp_path: Path) -> None:
    # 1. Cross-platform sanitization + UTF-8 <= 180 byte truncation + actor_dir rules + mandatory version/disc tail
    long_cjk = "超长中文标题测试" * 30
    seg = sanitize_segment(long_cjk, max_bytes=180)
    assert len(seg.encode("utf-8")) <= 180
    assert format_actor_dir([]) == "未知演员"
    assert format_actor_dir(["三上悠亚"]) == "三上悠亚"
    assert format_actor_dir(["A", "B", "C", "D"]) == "多人合演"

    # Even if custom template omits {version_suffix} / {disc_part}, mandatory tails are preserved!
    rel = render_target_relpath(
        "{actor_dir}/{number}",
        number="SSIS-406",
        actors=["三上悠亚"],
        version_tags=["破解", "中字", "4K"],
        src_path="dirty/SSIS-406-CD2.mp4",
    )
    assert str(rel).replace("\\", "/") == "三上悠亚/SSIS-406-UC-4K-CD2"

    # Dotted studio/title segments must NEVER be truncated by Path.with_suffix
    rel_dot = render_target_relpath(
        "{studio}/{number} {title}",
        number="SSIS-406",
        title="Vol.2 特别篇",
        studio="S1 NO.1 STYLE",
        src_path="SSIS-406.mp4",
    )
    assert f"{rel_dot.name}.mp4" == "SSIS-406 Vol.2 特别篇.mp4"

    # 2. Full API workflow on real temp local media library
    app = _make_app(tmp_path)
    media_root = tmp_path / "media"
    inbox_dir = media_root / "unsorted_pack"
    inbox_dir.mkdir(parents=True, exist_ok=True)
    vid = inbox_dir / "ad.com@SSIS-406-CD1.mp4"
    vid.write_bytes(b"FAKE_VIDEO_PAYLOAD_1234567890")
    sub = inbox_dir / "ad.com@SSIS-406-CD1.zh.srt"
    sub.write_text("1\n00:00:01,000 --> 00:00:03,000\n中文字幕测试\n", encoding="utf-8")
    junk = inbox_dir / "最新地址宣传.txt"
    junk.write_text("spam link", encoding="utf-8")

    # Seed catalog pointing to vid
    now = utc_now_iso()
    with app.state.ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, read_only, writeback_enabled, created_at, updated_at) "
            "VALUES('org-local', '可整理本地库', 'local', ?, 0, 1, ?, ?)",
            (str(media_root), now, now),
        )
        cur = cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, actors_json, studio, release_date, created_at, updated_at) "
            "VALUES('SSIS-406', 'SSIS-406', '三上悠亚 精选作品', ?, 'S1', '2023-06-15', ?, ?)",
            (json.dumps(["三上悠亚"], ensure_ascii=False), now, now),
        )
        item_id = int(cur.lastrowid)
        cconn.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, external_id, file_path, version_tags_json, is_online, created_at, updated_at) "
            "VALUES(?, 'org-local', 'local', ?, ?, ?, 1, ?, ?)",
            (item_id, str(vid), str(vid), json.dumps(["破解", "中字"], ensure_ascii=False), now, now),
        )

    with TestClient(app) as client:
        hdrs = _setup_admin(client)

        # Default master switch is OFF -> execute MUST be blocked with 403!
        ex_blocked = client.post("/api/v1/organizer/execute", headers=hdrs, json={"library_key": "org-local"})
        assert ex_blocked.status_code == 403

        # Preview works even when disabled (shows can_execute=False)
        pv0 = client.post("/api/v1/organizer/preview", headers=hdrs, json={"library_key": "org-local"}).json()
        assert pv0["can_execute"] is False
        assert pv0["summary"]["ready"] == 1
        assert pv0["summary"]["sidecars"] == 1
        assert vid.exists()  # Dry-run never touches disk!

        # Enable policy with move + write_nfo
        up = client.put(
            "/api/v1/organizer/policies/org-local",
            headers=hdrs,
            json={"enabled": True, "preset": "flat_number", "mode": "move", "write_nfo": True},
        )
        assert up.status_code == 200 and up.json()["policy"]["enabled"] is True

        # The exact reviewed batch is mandatory. Even suspected advertising is user data.
        def confirmed():
            args = {"library_key": "org-local"}
            preview = client.post("/api/v1/organizer/preview", headers=hdrs, json=args).json()
            return {**args, "token": preview["token"]}
        ex = client.post("/api/v1/organizer/execute", headers=hdrs, json=confirmed()).json()
        assert ex["ok"] is True and ex["executed"] == 1 and ex["sidecars_moved"] == 1 and ex["cleaned_dirs"] == 0
        batch_id = ex["batch_id"]
        expected_vid = media_root / "SSIS-406" / "SSIS-406-UC-CD1.mp4"
        expected_sub = media_root / "SSIS-406" / "SSIS-406-UC-CD1.zh.srt"
        expected_nfo = media_root / "SSIS-406" / "SSIS-406-UC-CD1.nfo"
        assert expected_vid.is_file()
        assert expected_sub.is_file()
        assert expected_nfo.is_file()
        assert not vid.exists()
        assert inbox_dir.exists() and junk.read_text(encoding="utf-8") == "spam link"

        # Anti-churn: second preview sees already_organized (0 to move!)
        pv_after = client.post("/api/v1/organizer/preview", headers=hdrs, json={"library_key": "org-local"}).json()
        assert pv_after["summary"]["already_organized"] == 1
        assert pv_after["summary"]["ready"] == 0

        # One-click Batch Rollback -> restores original video & sidecar & DB path, removes generated .nfo!
        rb = client.post(f"/api/v1/organizer/batches/{batch_id}/rollback", headers=hdrs).json()
        assert rb["ok"] is True and rb["restored"] == 1
        assert vid.is_file()
        assert sub.is_file()
        assert not expected_vid.exists()
        assert not expected_nfo.exists()

        # Hardlink mode (PT seeding): original file stays untouched while organized hardlink exists; rollback removes only link!
        client.put(
            "/api/v1/organizer/policies/org-local",
            headers=hdrs,
            json={"enabled": True, "preset": "actor_hierarchy", "mode": "hardlink", "write_nfo": False},
        )
        ex_hl = client.post("/api/v1/organizer/execute", headers=hdrs, json=confirmed()).json()
        assert ex_hl["ok"] is True and ex_hl["executed"] == 1
        hl_vid = media_root / "三上悠亚" / "SSIS-406" / "SSIS-406-UC-CD1.mp4"
        assert vid.is_file() and hl_vid.is_file()
        assert os.path.samefile(vid, hl_vid)
        rb_hl = client.post(f"/api/v1/organizer/batches/{ex_hl['batch_id']}/rollback", headers=hdrs).json()
        assert rb_hl["ok"] is True and vid.is_file() and not hl_vid.exists()


# ---------------------------------------------------------------------------
# 8. M3 Red-Team Closeout Tests (P0-1, P0-2, P0-3, P1)
# ---------------------------------------------------------------------------


def test_p0_1_background_watchdog_lifespan_and_real_webhook(tmp_path: Path) -> None:
    import http.server
    import threading
    import time

    received: list[dict[str, Any]] = []

    class _HookHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode("utf-8", errors="ignore")
            received.append(json.loads(body))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HookHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    try:
        settings = AveraSettings(
            db_dir=tmp_path / "db",
            assets_dir=tmp_path / "assets",
            plugins_dir=tmp_path / "plugins",
            sandbox_mode=True,
            watchdog_interval_sec=0.15,
        )
        app = create_app(settings)
        # Configure real Webhook URL on caretaker_notify & plant a 1-minute SLA expired job BEFORE lifespan ticks!
        app.state.ctx.plugins.update_plugin("caretaker_notify", enabled=True, config={"webhook_url": f"http://127.0.0.1:{port}/hook"})
        app.state.ctx.caretaker.record_external_heartbeat(
            job_id="fast_sla_worker",
            name="1分钟SLA守护测试",
            status="ok",
            sla_minutes=1,
        )
        with app.state.ctx.db.user_db() as uconn:
            uconn.execute(
                "UPDATE caretaker_jobs SET last_ok_at = '2020-01-01T00:00:00Z', state = 'healthy', "
                "sla_minutes = 1, enabled = 1, webhook_notified_at = '' WHERE job_id = 'fast_sla_worker'"
            )

        with TestClient(app) as client:
            # Wait up to 2.5s for the REAL FastAPI lifespan background watchdog loop to escalate & POST webhook!
            deadline = time.time() + 2.5
            while not received and time.time() < deadline:
                time.sleep(0.1)
            assert len(received) == 1, f"Expected 1 real HTTP webhook POST, got {len(received)}"
            assert received[0]["event"] == "on_caretaker_alert"
            assert received[0]["payload"]["job_id"] == "fast_sla_worker"
            assert received[0]["payload"]["severity"] == "stalled"

            # Wait two more watchdog intervals -> deduplication MUST prevent duplicate webhooks!
            time.sleep(0.4)
            assert len(received) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_p0_2_vision_no_hash_false_positive_and_external_ml_client(tmp_path: Path) -> None:
    import httpx

    app = _make_app(tmp_path)
    _seed_sample_catalog(app, tmp_path)
    # Seed an unrelated empty-shell film like REMUX-303 (zero tags, zero plot)
    now = utc_now_iso()
    with app.state.ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, plot, actors_json, tags_json, created_at, updated_at) "
            "VALUES('REMUX-303', 'REMUX-303', 'REMUX-303', '', '[]', '[]', ?, ?)",
            (now, now),
        )

    with TestClient(app) as client:
        hdrs = _setup_admin(client)
        # 1. Zero-ML deterministic mode: searching '眼镜 白衬衫' MUST NOT falsely recall empty-shell REMUX-303!
        res = client.get("/api/v1/ai/visual-channels/query?q=眼镜 白衬衫", headers=hdrs).json()
        assert res["mode"] == "keyword_deterministic"
        cks = [x["canonical_key"] for x in res["items"]]
        assert "REMUX-303" not in cks
        assert "SSIS-407" in cks

        # 2. Optional External Multimodal ML Container (OpenAI-compatible /v1/embeddings)
        requests = []

        def _ml_handler(req: httpx.Request) -> httpx.Response:
            requests.append(req.method)
            body = json.loads(req.content.decode("utf-8"))
            inp = body.get("input")
            # Return orthogonal real unit vectors: image still_2 -> [0, 1, 0, 0], query '眼镜' -> [0, 1, 0, 0]
            if isinstance(inp, str):
                vec = [0.0, 1.0, 0.0, 0.0] if "眼镜" in inp else [1.0, 0.0, 0.0, 0.0]
            else:
                vec = [0.0, 1.0, 0.0, 0.0]
            return httpx.Response(200, json={"data": [{"embedding": vec}]})

        app.state.ctx.vision._transport = httpx.MockTransport(_ml_handler)
        cfg_res = client.put(
            "/api/v1/ai/ml/config",
            headers=hdrs,
            json={"ml_base_url": "http://ml-container.local:3003", "protocol": "openai", "model": "ViT-B-32"},
        )
        assert cfg_res.status_code == 200 and cfg_res.json()["enabled"] is True

        # Solid-color swatches are ineligible even if the external API accepts them.
        before = app.state.ctx.vision.index_item_stills("SSIS-407")
        assert before["placeholders"] == 1 and not requests
        # Preserve the external encoder contract on an eligible picture.
        sample = Image.new("RGB", (640, 360))
        sample.putdata([((x * 7) % 256, (y * 5) % 256, (x + y) % 256)
                        for y in range(360) for x in range(640)])
        sample.save(app.state.ctx.settings.assets_dir / "still_2.webp", format="WEBP", quality=96)
        idx_res = app.state.ctx.vision.index_item_stills("SSIS-407")
        assert requests == ["POST"]
        assert idx_res["mode"] == "ml_embeddings" and idx_res["embedded"] >= 1

        ml_q = client.get("/api/v1/ai/visual-channels/query?q=眼镜", headers=hdrs).json()
        assert ml_q["mode"] == "ml_embeddings"
        hit = next(x for x in ml_q["items"] if x["canonical_key"] == "SSIS-407")
        assert hit["ml_similarity"] >= 0.99
        assert "REMUX-303" not in [x["canonical_key"] for x in ml_q["items"]]


def test_p0_3_local_delete_and_favorite_ingest_starter_plugins(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    for name in ("ok_rating", "favorite_ingest"):
        shutil.copytree(Path("plugins-examples") / name, tmp_path / "plugins" / name)
    for name in ("caretaker_notify", "local_delete"):
        app.state.ctx.plugins.update_plugin(name, enabled=True)
    media_root = tmp_path / "writable_media"
    sub_dir = media_root / "SSIS-406"
    sub_dir.mkdir(parents=True, exist_ok=True)
    dup_file = sub_dir / "SSIS-406-720p.mp4"
    dup_file.write_bytes(b"DUPLICATE_COPY")

    now = utc_now_iso()
    with app.state.ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, read_only, created_at, updated_at) "
            "VALUES('loc-del', '本地盘', 'local', ?, 0, ?, ?)",
            (str(media_root), now, now),
        )
        cur = cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, created_at, updated_at) VALUES('SSIS-406','SSIS-406','SSIS-406',?,?)",
            (now, now),
        )
        item_id = int(cur.lastrowid)
        scur = cconn.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, external_id, file_path, file_size, is_online, created_at, updated_at) "
            "VALUES(?, 'loc-del', 'local', ?, ?, 14, 1, ?, ?)",
            (item_id, str(dup_file), str(dup_file), now, now),
        )
        src_id = int(scur.lastrowid)

    with TestClient(app) as client:
        hdrs = _setup_admin(client)
        plist = {p["plugin_id"]: p for p in client.get("/api/v1/plugins", headers=hdrs).json()["items"]}
        for expected_pid in ("ok_rating", "caretaker_notify", "local_delete", "favorite_ingest"):
            assert expected_pid in plist and plist[expected_pid]["status"] == "loaded"
            assert plist[expected_pid]["manifest"]["config_schema"]["properties"]

        # Configure local_delete whitelist via PUT /api/v1/plugins/{id}
        client.put(
            "/api/v1/plugins/local_delete",
            headers=hdrs,
            json={"config": {"writable_roots": str(media_root), "use_recycle_bin": True}},
        )
        pv = client.post(
            "/api/v1/plugins/local_delete/actions/preview_delete",
            headers=hdrs,
            json={"payload": {"canonical_key": "SSIS-406"}},
        ).json()
        assert pv["ok"] is True and pv["result"]["sources"][0]["can_delete_file"] is True
        preview_token = pv["result"]["sources"][0]["preview_token"]
        assert "文件与版本" in pv["summary"]
        menu = app.state.ctx.plugins.capabilities_summary()["actions"]
        assert [a["id"] for a in menu if a["plugin_id"] == "local_delete"] == ["preview_delete"]

        # Without confirm=true -> refuses deletion
        no_cf = client.post(
            "/api/v1/plugins/local_delete/actions/delete_source",
            headers=hdrs,
            json={"payload": {"source_id": src_id}},
        ).json()
        assert no_cf["result"]["requires_confirm"] is True and dup_file.is_file()

        refused = client.post(
            "/api/v1/plugins/local_delete/actions/delete_source", headers=hdrs,
            json={"payload": {"source_id": src_id, "confirm": "false"}},
        ).json()
        assert refused["result"]["requires_confirm"] and dup_file.is_file()
        with app.state.ctx.db.catalog_db() as cconn:
            cconn.execute("UPDATE libraries SET read_only=1 WHERE library_key='loc-del'")
        preview = client.post("/api/v1/plugins/local_delete/actions/preview_delete", headers=hdrs,
                              json={"payload": {"canonical_key": "SSIS-406"}}).json()
        assert not preview["result"]["sources"][0]["can_delete_file"]
        blocked = client.post("/api/v1/plugins/local_delete/actions/delete_source", headers=hdrs,
                              json={"payload": {"source_id": src_id, "confirm": True, "preview_token": preview_token}})
        assert (blocked.status_code >= 400 or not blocked.json()["ok"]) and dup_file.is_file()
        with app.state.ctx.db.catalog_db() as cconn:
            cconn.execute("UPDATE libraries SET read_only=0 WHERE library_key='loc-del'")
        recycle = media_root / ".avera_recycle"
        recycle.mkdir()
        earlier = recycle / f"SSIS-406_{src_id}_{dup_file.name}"
        earlier.write_bytes(b"EARLIER")
        # A blocked attempt consumes its preview; obtain a fresh one.
        pv = client.post("/api/v1/plugins/local_delete/actions/preview_delete", headers=hdrs,
                         json={"payload": {"canonical_key": "SSIS-406"}}).json()
        preview_token = pv["result"]["sources"][0]["preview_token"]
        # With confirm=true -> moves safely to .avera_recycle/
        yes_cf = client.post(
            "/api/v1/plugins/local_delete/actions/delete_source",
            headers=hdrs,
            json={"payload": {"source_id": src_id, "confirm": True, "preview_token": preview_token}},
        ).json()
        assert yes_cf["ok"] is True and yes_cf["result"]["applied"] is True
        assert not dup_file.exists() and Path(yes_cf["result"]["recycled_to"]).read_bytes() == b"DUPLICATE_COPY"
        assert earlier.read_bytes() == b"EARLIER"

        # Test favorite_ingest on_favorite hook + list_queue action
        app.state.ctx.plugins.emit_event("on_favorite", {"canonical_key": "SSIS-406"})
        qres = client.post(
            "/api/v1/plugins/favorite_ingest/actions/list_queue",
            headers=hdrs,
            json={"payload": {}},
        ).json()
        assert qres["ok"] is True and any(x["canonical_key"] == "SSIS-406" for x in qres["result"]["items"])


def test_p1_active_sniffer_and_userscript_enhancements(tmp_path: Path) -> None:
    import httpx

    app = _make_app(tmp_path)
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss xmlns:nyaa="https://sukebei.nyaa.si/xmlns/nyaa" version="2.0"><channel>
      <item><title>ABW-777-UC 4K.mp4</title><nyaa:infoHash>aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</nyaa:infoHash><nyaa:size>6.5 GiB</nyaa:size></item>
      <item><title>ABW-777-fake.exe</title><nyaa:infoHash>bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb</nyaa:infoHash><nyaa:size>2.0 MiB</nyaa:size></item>
      <item><title>OTHER-999.mp4</title><nyaa:infoHash>cccccccccccccccccccccccccccccccccccccccc</nyaa:infoHash><nyaa:size>5.0 GiB</nyaa:size></item>
    </channel></rss>"""

    hits = {"n": 0}

    def _sniff_handler(req: httpx.Request) -> httpx.Response:
        hits["n"] += 1
        if "sukebei" in str(req.url):
            return httpx.Response(200, text=rss_xml)
        return httpx.Response(404, text="")

    app.state.ctx.sniffer._transport = httpx.MockTransport(_sniff_handler)

    with TestClient(app) as client:
        hdrs = _setup_admin(client)
        # 1. Future unreleased film -> skipped with ZERO network calls!
        fut = client.post("/api/v1/ingest/sniff/ABW-777/active?release_date=2099-01-01", headers=hdrs).json()
        assert fut["skipped_unreleased"] is True and hits["n"] == 0

        # 2. Released film -> active sniffer fetches RSS, denoises <50MB/.exe/wrong-number, saves 1 valid 4K magnet!
        act = client.post("/api/v1/ingest/sniff/ABW-777/active?release_date=2024-01-01", headers=hdrs).json()
        assert act["ok"] is True and act["saved"] == 1 and hits["n"] >= 1
        assert "aaaa" in act["top_resources"][0]["uri"]

        # 3. Exercise the served userscript on a synthetic two-page site.
        script = client.get("/userscript/avera-companion.user.js")
        assert script.is_success
        body = _companion_import(script.text)
        assert body["source_channel"] == "userscript_import"
        assert [(it["number"], it["state"]) for it in body["items"]] == [
            ("DOC-101", "wanted"), ("DOC-102", "wanted"), ("DOC-103", "wanted")]
        token = app.state.ctx.auth.create_scoped_token(1, "userscript", "userscript")["token"]
        imported = client.post("/api/v1/pool/import-batch", json=body,
                               headers={"Authorization": "Bearer " + token})
        assert imported.is_success and imported.json()["inserted_new"] == 3
        with app.state.ctx.db.user_db() as db:
            assert not db.execute("SELECT 1 FROM download_tasks").fetchone()


def _companion_import(script):
    import re
    from playwright.sync_api import sync_playwright

    def listing(*codes):
        return "".join(f'<a class="movie-box"><date>{code}</date></a>' for code in codes)

    first = listing("DOC-101", "DOC-102") + '<a id="next" href="/second">Next</a>'
    second = listing("DOC-102", "DOC-103")
    with sync_playwright() as pw:
        options = {} if Path(pw.chromium.executable_path).is_file() else {"channel": "msedge"}
        browser = pw.chromium.launch(headless=True, **options)
        page = browser.new_page()
        page.set_default_timeout(6000)
        page.route("**/*", lambda route: route.abort())
        page.route("https://fixture.invalid/first", lambda r: r.fulfill(content_type="text/html", body=first))
        page.route("https://fixture.invalid/second", lambda r: r.fulfill(content_type="text/html", body=second))
        page.goto("https://fixture.invalid/first")
        page.evaluate("""() => {
            window.GM_getValue = (k, d) => k === "avera_token" ? "fixture" : d;
            window.GM_registerMenuCommand = () => {};
            window.GM_xmlhttpRequest = req => {
                if (req.url.endsWith("/pool/import-batch")) window.batch = JSON.parse(req.data);
                req.onload({status: 200, responseText: "{}"});
            };
            window.prompt = () => "2";
        }""")
        page.add_script_tag(content=script)
        page.get_by_role("button", name=re.compile("翻页导入")).click()
        page.wait_for_function("!!window.batch")
        body = page.evaluate("window.batch")
        browser.close()
        return body


def test_cloud_mount_anti_ban_warmup_and_4m_block_cache_playback(tmp_path: Path, monkeypatch) -> None:
    from server.media.streaming import build_remux_command

    app = _make_app(tmp_path)
    cloud_root = tmp_path / "cd2_115_mount"
    film_dir = cloud_root / "MIDE-776"
    film_dir.mkdir(parents=True, exist_ok=True)
    # Create a 6 MB synthetic MP4 file on simulated CD2 cloud mount + sidecar subtitle + poster
    vid_bytes = bytes((i % 251) for i in range(6 * 1024 * 1024))
    vid = film_dir / "MIDE-776.mp4"
    vid.write_bytes(vid_bytes)
    (film_dir / "MIDE-776.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\n网盘外挂字幕\n", encoding="utf-8")
    poster = film_dir / "poster.jpg"
    Image.new("RGB", (200, 300), (20, 180, 120)).save(poster)

    with TestClient(app) as client:
        hdrs = _setup_admin(client)

        # 1. Auto-detects cloud mount by name/path ('115 网盘挂载')
        lr = client.post(
            "/api/v1/libraries",
            headers=hdrs,
            json={"library_key": "cd2-115", "name": "115 网盘挂载", "provider": "local", "root_path": str(cloud_root)},
        )
        assert lr.status_code == 200 and lr.json()["is_cloud_mount"] is True

        now = utc_now_iso()
        with app.state.ctx.db.catalog_db() as cconn:
            cur = cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, poster_path, extrafanart_json, created_at, updated_at) "
                "VALUES('MIDE-776','MIDE-776','MIDE-776',?,?,?,?)",
                (str(poster), json.dumps([str(poster)]), now, now),
            )
            item_id = int(cur.lastrowid)
            scur = cconn.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, external_id, file_path, file_size, is_online, is_strm, created_at, updated_at) "
                "VALUES(?, 'cd2-115', 'local', ?, ?, ?, 1, 0, ?, ?)",
                (item_id, str(vid), str(vid), len(vid_bytes), now, now),
            )
            src_id = int(scur.lastrowid)
            scur_strm = cconn.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, external_id, file_path, stream_ref, is_online, is_strm, created_at, updated_at) "
                "VALUES(?, 'cd2-115', 'strm', '/strm/MIDE-776.strm', '/strm/MIDE-776.strm', 'https://cdn.example.invalid/mide776.mp4', 1, 1, ?, ?)",
                (item_id, now, now),
            )
            strm_id = int(scur_strm.lastrowid)

        # 2. Subtitles: skips cloud mount scandir by default AND NEVER invokes ffmpeg embedded extraction!
        called_ffmpeg = {"n": 0}
        monkeypatch.setattr(
            app.state.ctx.subtitles,
            "extract_embedded_subtitle",
            lambda _p: (called_ffmpeg.__setitem__("n", called_ffmpeg["n"] + 1) or ""),
        )
        assert app.state.ctx.subtitles.discover_subtitles("MIDE-776", include_cloud=False) == []
        cues, _sha, _ao = app.state.ctx.subtitles.load_cues("MIDE-776")
        assert cues == [] and called_ffmpeg["n"] == 0

        # 3. Palette warmup NEVER reads poster.jpg from cloud mount (falls back cleanly to default palette)
        pal = app.state.ctx.palettes.get_or_extract("MIDE-776", force=True)
        assert pal["dominant"] == "#D95382"

        # 4. Vision ML client NEVER reads still bytes from cloud mount
        assert app.state.ctx.vision.embed_image_via_ml(str(poster)) == []

        # 5. Caretaker subtitle_backfill skips cloud library cleanly
        ct = client.post("/api/v1/caretaker/jobs/subtitle_backfill/run", headers=hdrs).json()
        assert ct["stats"]["skipped_cloud_libraries"] >= 1

        # 6. Organizer refuses bulk moves on cloud-mount library
        client.put("/api/v1/organizer/policies/cd2-115", headers=hdrs, json={"enabled": True})
        pv = client.post("/api/v1/organizer/preview", headers=hdrs, json={"library_key": "cd2-115"}).json()
        assert pv["can_execute"] is False and any("网盘挂载" in r for r in pv["block_reasons"])

        # 7. A short probe must never force a 4 MiB read. The stream-through
        # path fills the cache passively only after consuming the whole block.
        app.state.ctx.play_cache.upstream_reads = 0
        app.state.ctx.play_cache.cache_hits = 0
        ranges = [
            (0, 65535),
            (65536, 131071),
            (262144, 327679),
            (0, 1023),
            (500000, 600000),
        ]
        for s_pos, e_pos in ranges:
            resp = client.get(
                f"/api/v1/media/play/{src_id}?mode=direct",
                headers={**hdrs, "Range": f"bytes={s_pos}-{e_pos}"},
            )
            assert resp.status_code == 206
            assert resp.headers.get("X-AVera-Play-Cache") == "cloud-4m-block"
            assert resp.content == vid_bytes[s_pos : e_pos + 1]
        cache = app.state.ctx.play_cache
        assert cache.upstream_reads == len(ranges) and cache.cache_hits == 0
        assert not list(cache.cache_dir.rglob("*.bin"))
        cache.upstream_reads = 0
        # A complete opening range followed by four offset reads needs one upstream read.
        for start, end in [(0, 4 * 1024 * 1024 - 1), *ranges[1:]]:
            resp = client.get(
                f"/api/v1/media/play/{src_id}?mode=direct",
                headers={**hdrs, "Range": f"bytes={start}-{end}"},
            )
            assert resp.status_code == 206
            assert resp.content == vid_bytes[start:end + 1]
        assert app.state.ctx.play_cache.upstream_reads == 1
        assert app.state.ctx.play_cache.cache_hits == 4

        # 8. Reject an out-of-library placeholder even with a stored URL, then exercise
        # the original direct redirect with a real reference inside this library.
        blocked = client.get(f"/api/v1/media/play/{strm_id}?mode=direct", headers=hdrs, follow_redirects=False)
        assert blocked.status_code == 409 and "location" not in blocked.headers
        placeholder = film_dir / "MIDE-776.strm"
        placeholder.write_text("https://cdn.example.invalid/mide776.mp4", encoding="utf-8")
        with app.state.ctx.db.catalog_db() as cconn:
            cconn.execute("UPDATE catalog_sources SET file_path=? WHERE id=?", (str(placeholder), strm_id))
        r_strm = client.get(f"/api/v1/media/play/{strm_id}?mode=direct", headers=hdrs, follow_redirects=False)
        assert r_strm.status_code == 302
        assert r_strm.headers["location"] == "https://cdn.example.invalid/mide776.mp4"

        # 9. Cloud remux caps ffmpeg probe size to 2s / 4MB
        if shutil.which("ffmpeg"):
            cmd = build_remux_command(vid, is_cloud_mount=True)
            assert "-analyzeduration" in cmd and "-probesize" in cmd



