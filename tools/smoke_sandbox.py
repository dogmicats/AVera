#!/usr/bin/env python3
"""Live :8780 sandbox seeder and real HTTP smoke acceptance runner (AGENTS.md §5.2).

Modes:
  python tools/smoke_sandbox.py --seed-only   # Prepare isolated .avera-sandbox fixtures (no DB writes)
  python tools/smoke_sandbox.py --run-smoke   # Run real HTTP smoke suite against running http://127.0.0.1:8780
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SANDBOX_ROOT = REPO_ROOT / ".avera-sandbox"


def seed_sandbox(reset_db: bool = False) -> dict[str, str]:
    SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
    db_dir = SANDBOX_ROOT / "db"
    assets_dir = SANDBOX_ROOT / "assets"
    media_dir = SANDBOX_ROOT / "media-ro"
    legacy_dir = SANDBOX_ROOT / "legacy-ro"

    if reset_db:
        shutil.rmtree(db_dir, ignore_errors=True)
        shutil.rmtree(assets_dir, ignore_errors=True)
    db_dir.mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)

    # 1. Seed read-only media fixtures (local NFO + multi-part CD1/CD2 + poster + .strm + real MKV)
    if not media_dir.exists():
        m1 = media_dir / "DEMO-101"
        m1.mkdir(parents=True, exist_ok=True)
        (m1 / "DEMO-101-C-CD1.mp4").write_bytes(b"AVERA_DEMO_STREAM_" * 200)
        (m1 / "DEMO-101-UC-CD2.mp4").write_bytes(b"AVERA_DEMO_PART2__" * 120)
        (m1 / "DEMO-101-C-CD1.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\n演示中文字幕\n", encoding="utf-8")
        (m1 / "movie.nfo").write_text(
            """<movie>
            <num>DEMO-101</num>
            <title>春日暗夜剧场 · 沙盒演示片</title>
            <plot>用于验证本地 NFO 吸收、多版本分片合体与多级 WebP 缩略图的沙盒演示片。</plot>
            <studio>AVera Studio</studio>
            <premiered>2025-04-01</premiered>
            <runtime>118</runtime>
            <rating>4.8</rating>
            <actor><name>星野葵</name></actor>
            <tag>剧情</tag>
            <tag>氛围感</tag>
            </movie>""",
            encoding="utf-8",
        )
        img = Image.new("RGB", (600, 900), color=(217, 83, 130))
        img.save(m1 / "poster.jpg", format="JPEG", quality=90)

        (media_dir / "CLOUD-202.strm").write_text("https://cloud.example.invalid/stream/cloud202.mkv\n", encoding="utf-8")

        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=black:s=160x120:d=1",
                    "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                    "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    str(media_dir / "REMUX-303.mkv"),
                ],
                capture_output=True,
            )

    # 2. Seed read-only legacy Amane snapshot (all 7 asset categories)
    if not legacy_dir.exists():
        legacy_dir.mkdir(parents=True, exist_ok=True)
        adb = sqlite3.connect(str(legacy_dir / "amane.db"))
        adb.executescript(
            """
            CREATE TABLE metadata (
                id INTEGER PRIMARY KEY, number TEXT, title TEXT, plot TEXT,
                actors TEXT, tags TEXT, studio TEXT, series TEXT, publisher TEXT, director TEXT,
                release TEXT, runtime INTEGER, content_type TEXT,
                poster_urls TEXT, thumb_urls TEXT, extrafanart_urls TEXT, scores TEXT, updated_at TEXT
            );
            CREATE TABLE media_files (
                id INTEGER PRIMARY KEY, metadata_id INTEGER, path TEXT, size INTEGER,
                duration INTEGER, definition TEXT, mosaic TEXT,
                has_subtitle_in_name INTEGER, has_external_subtitle INTEGER, library_id INTEGER
            );
            CREATE TABLE comments (id INTEGER PRIMARY KEY, metadata_id INTEGER, body TEXT, created_at TEXT, updated_at TEXT);
            CREATE TABLE actors (id INTEGER PRIMARY KEY, name TEXT);
            INSERT INTO actors VALUES (1, '星野葵'), (2, '白石凛');
            INSERT INTO metadata VALUES
                (101, 'SSIS-406', '旧库经典演示 · 一', '旧版剧情简介一', '["星野葵"]', '["剧情","高分"]', 'S1', '经典系列', 'PubA', 'DirA', '2023-05-10', 125, 'jav', '{}', '{}', '{}', '{"javdb":4.7}', '2026-10-01T00:00:00Z'),
                (102, 'IPZZ-932', '旧库经典演示 · 二', '旧版剧情简介二', '["白石凛"]', '["校园","反转"]', 'IP', '青春系列', 'PubB', 'DirB', '2024-03-18', 132, 'jav', '{}', '{}', '{}', '{"javdb":4.6}', '2026-10-02T00:00:00Z'),
                (103, 'SONE-210', '旧库经典演示 · 三', '旧版剧情简介三', '["星野葵","白石凛"]', '["双人","长片"]', 'S1', '特别企划', 'PubA', 'DirC', '2025-01-20', 150, 'jav', '{}', '{}', '{}', '{"javdb":4.9}', '2026-10-03T00:00:00Z');
            INSERT INTO media_files VALUES
                (1, 101, '/media/SSIS-406-UC.mp4', 4800000000, 7500, '1080p', 'CRACKED', 1, 1, 1),
                (2, 102, '/media/IPZZ-932-C.mp4', 3600000000, 7920, '1080p', '', 1, 0, 1),
                (3, 103, '/media/SONE-210.mp4', 5200000000, 9000, '4K', '', 0, 1, 1);
            INSERT INTO comments VALUES (1, 101, '网友高赞推荐：氛围和叙事都很出色', '2026-09-12T00:00:00Z', '2026-09-12T00:00:00Z');
            """
        )
        adb.commit()
        adb.close()

        udb = sqlite3.connect(str(legacy_dir / "user.db"))
        udb.executescript(
            """
            CREATE TABLE favorites (metadata_id INTEGER PRIMARY KEY, created_at TEXT);
            CREATE TABLE history (metadata_id INTEGER PRIMARY KEY, position REAL, duration REAL, played_at TEXT, finished INTEGER, plays INTEGER);
            CREATE TABLE watch_later (metadata_id INTEGER PRIMARY KEY, created_at TEXT);
            CREATE TABLE user_ratings (metadata_id INTEGER PRIMARY KEY, score INTEGER, updated_at TEXT);
            CREATE TABLE user_comments (id INTEGER PRIMARY KEY, metadata_id INTEGER, body TEXT, created_at TEXT, updated_at TEXT);
            CREATE TABLE annotations (id INTEGER PRIMARY KEY, metadata_id INTEGER, file_key TEXT, t_ms INTEGER, body TEXT, created_at TEXT);
            CREATE TABLE collections (id INTEGER PRIMARY KEY, name TEXT, created_at TEXT);
            CREATE TABLE collection_items (collection_id INTEGER, metadata_id INTEGER, created_at TEXT);
            CREATE TABLE meta_override (metadata_id INTEGER PRIMARY KEY, fields TEXT, cover TEXT, updated_at TEXT);
            CREATE TABLE subtitle_owned (item_id INTEGER, filename TEXT, source TEXT, provider TEXT, created_at TEXT);
            CREATE TABLE media_palettes (metadata_id INTEGER PRIMARY KEY, dominant TEXT, secondary TEXT, muted_bg TEXT, glow TEXT, on_dominant TEXT, updated_at TEXT);
            CREATE TABLE media_chapters (metadata_id INTEGER, subtitle_sha256 TEXT, prompt_ver TEXT, summary TEXT, chapters_json TEXT, status TEXT, updated_at TEXT);
            CREATE TABLE pending_pick (id INTEGER PRIMARY KEY, number TEXT, state TEXT, source TEXT, meta_json TEXT, created_at TEXT, updated_at TEXT);
            INSERT INTO favorites VALUES (101, '2026-10-10T00:00:00Z'), (103, '2026-10-12T00:00:00Z'), (9999, '2026-10-15T00:00:00Z');
            INSERT INTO history VALUES (101, 2100.0, 7500.0, '2026-11-20T14:00:00Z', 0, 3), (102, 7600.0, 7920.0, '2026-11-21T16:00:00Z', 1, 1);
            INSERT INTO watch_later VALUES (103, '2026-11-22T00:00:00Z');
            INSERT INTO user_ratings VALUES (101, 5, '2026-11-20T00:00:00Z'), (103, 5, '2026-11-22T00:00:00Z');
            INSERT INTO user_comments VALUES (1, 101, '画质和字幕都很稳', '2026-11-20T00:00:00Z', '2026-11-20T00:00:00Z');
            INSERT INTO annotations VALUES (1, 101, 'f1', 120000, '关键台词转折点', '2026-11-20T00:00:00Z');
            INSERT INTO collections VALUES (1, '年度精选', '2026-11-01T00:00:00Z');
            INSERT INTO collection_items VALUES (1, 101, '2026-11-01T00:00:00Z'), (1, 103, '2026-11-02T00:00:00Z');
            INSERT INTO meta_override VALUES (101, '{"title":"手工锁定标题 · SSIS-406"}', '', '2026-11-25T00:00:00Z');
            INSERT INTO subtitle_owned VALUES (101, 'SSIS-406.zh.srt', 'online', 'subhd', '2026-11-20T00:00:00Z');
            INSERT INTO media_palettes VALUES (101, '#D95382', '#F28CB0', '#161215', '#FF9EBF', '#FFFFFF', '2026-11-20T00:00:00Z');
            INSERT INTO media_chapters VALUES (101, 'demo_sha', 'v1', '旧版已拆解剧情', '[{"idx":1,"kind":"plot"}]', 'ok', '2026-11-20T00:00:00Z');
            INSERT INTO pending_pick VALUES (1, 'ABP-888', 'skipped', 'ltx', '{}', '2026-11-20T00:00:00Z', '2026-11-20T00:00:00Z');
            INSERT INTO pending_pick VALUES (2, 'STARS-777', 'submitted', 'forum', '{}', '2026-11-20T00:00:00Z', '2026-11-20T00:00:00Z');
            """
        )
        udb.commit()
        udb.close()

        tdb = sqlite3.connect(str(legacy_dir / "translations.db"))
        tdb.executescript(
            """
            CREATE TABLE backfill (
                metadata_id INTEGER, field TEXT, status TEXT, chars INTEGER,
                src_hash TEXT, dst TEXT, at REAL, note TEXT, tok_in INTEGER, tok_out INTEGER,
                PRIMARY KEY(metadata_id, field)
            );
            INSERT INTO backfill VALUES (102, 'title', 'ok', 12, 'sha_102_title', '已缓存译文标题', 1.0, '', 60, 24);
            """
        )
        tdb.commit()
        tdb.close()

        (legacy_dir / "subtitles").mkdir()
        (legacy_dir / "subtitles" / "SSIS-406.zh.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\n旧版迁移字幕\n", encoding="utf-8")
        (legacy_dir / "highlights" / "101").mkdir(parents=True)
        (legacy_dir / "highlights" / "101" / "scores.json").write_text('{"frames":[0.95,0.91]}', encoding="utf-8")

    return {
        "db_dir": str(db_dir),
        "assets_dir": str(assets_dir),
        "media_dir": str(media_dir),
        "legacy_dir": str(legacy_dir),
    }


def run_smoke(base_url: str, admin_user: str, admin_pass: str) -> int:
    paths = seed_sandbox(reset_db=False)
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))
        tag = "PASS" if ok else "FAIL"
        print(f"[{tag}] {name}" + (f" -> {detail}" if detail else ""))

    with httpx.Client(base_url=base_url, timeout=15.0) as client:
        # 1. Health & Web entry
        r = client.get("/api/v1/health")
        check("GET /api/v1/health", r.status_code == 200 and r.json().get("ok") is True, f"v={r.json().get('version')}")
        check("GET / (Web Console)", client.get("/").status_code == 200)
        check("GET /tokens.css", "--bg-root: #0B0B0F;" in client.get("/tokens.css").text)

        # 2. Boundary: unauthenticated & ?token= rejection
        check("Boundary: unauth -> 401", client.get("/api/v1/catalog/items").status_code == 401)
        check("Boundary: ?token= banned -> 401", client.get("/api/v1/auth/me?token=forbidden").status_code == 401)

        # 3. Boundary: first-run setup (if needed) + Session Cookie login + CSRF enforcement
        caps = client.get("/api/v1/capabilities").json()
        if caps.get("setup_required"):
            s = client.post("/api/v1/auth/setup", json={"username": admin_user, "password": admin_pass})
            check("First-run admin setup", s.status_code == 200)

        login = client.post(
            "/api/v1/auth/login",
            json={"username": admin_user, "password": admin_pass, "device_name": "SmokeRunner", "device_type": "cli"},
        )
        check("POST /api/v1/auth/login (Cookie+CSRF)", login.status_code == 200 and "avera_session" in login.cookies)
        csrf = login.json().get("csrf_token", "")
        csrf_hdr = {"X-AVera-CSRF": csrf}

        # Mutating cookie without CSRF must be blocked 403
        check("Boundary: Cookie POST without CSRF -> 403", client.post("/api/v1/backup/hot").status_code == 403)

        # 4. Boundary: empty state catalog & invalid legacy path fallback (400 friendly error)
        cat_empty = client.get("/api/v1/catalog/items")
        check("Boundary: empty catalog returns 200", cat_empty.status_code == 200, f"total={cat_empty.json().get('total')}")
        bad_mig = client.post("/api/v1/migration/dry-run", json={"legacy_dir": "Z:/does-not-exist-999"}, headers=csrf_hdr)
        check("Boundary: invalid migration path -> 400 friendly msg", bad_mig.status_code == 400, bad_mig.json().get("detail", ""))

        # 5. Boundary: viewer RBAC isolation (403 on admin routes)
        client.post(
            "/api/v1/auth/users",
            json={"username": "viewer_smoke", "password": "ViewerPass123!", "role": "viewer"},
            headers=csrf_hdr,
        )
        with httpx.Client(base_url=base_url, timeout=10.0) as vclient:
            vl = vclient.post("/api/v1/auth/login", json={"username": "viewer_smoke", "password": "ViewerPass123!"})
            vhdr = {"Authorization": f"Bearer {vl.json().get('bearer_token', '')}"}
            check("Boundary: viewer allowed catalog", vclient.get("/api/v1/catalog/items", headers=vhdr).status_code == 200)
            check("Boundary: viewer blocked admin proxy -> 403", vclient.get("/api/v1/network/proxies", headers=vhdr).status_code == 403)

        # 6. Legacy Migration Step 1 Dry-Run & Step 2 Full Migration + Reconciliation
        dry = client.post("/api/v1/migration/dry-run", json={"legacy_dir": paths["legacy_dir"]}, headers=csrf_hdr)
        dd = dry.json()
        check(
            "Migration Step 1 Dry-Run",
            dry.status_code == 200 and dd.get("catalog_items") == 3 and dd.get("read_only_guaranteed") is True,
            f"catalog={dd.get('catalog_items')}, user_rows={dd.get('user_records_total')}, trans={dd.get('translations_ok')}",
        )

        mig = client.post("/api/v1/migration/run", json={"legacy_dir": paths["legacy_dir"]}, headers=csrf_hdr)
        md = mig.json()
        rec = md.get("reconciliation", {})
        check(
            "Migration Step 2 Full + Reconciliation",
            mig.status_code == 200
            and md.get("catalog", {}).get("items_imported") == 3
            and rec.get("favorites", {}).get("migrated") == 3
            and rec.get("favorites", {}).get("ghost_retained") == 1,
            f"items={md.get('catalog', {}).get('items_imported')}, fav={rec.get('favorites')}, subs={md.get('files', {}).get('subtitles', {}).get('migrated_files')}",
        )

        inc = client.post("/api/v1/migration/incremental", json={"legacy_dir": paths["legacy_dir"]}, headers=csrf_hdr)
        check("Migration Step 3 Incremental idempotent", inc.status_code == 200 and inc.json().get("mode") == "incremental")

        # 7. LocalDir/NFO/STRM scan + WebP ?v=1 + ETag 304 + Direct Play 206 + Remux
        client.post(
            "/api/v1/libraries",
            json={"library_key": "sandbox-local", "name": "沙盒只读片库", "provider": "local", "root_path": paths["media_dir"], "read_only": True},
            headers=csrf_hdr,
        )
        sc = client.post("/api/v1/libraries/sandbox-local/scan", headers=csrf_hdr)
        check("LocalDir/NFO/STRM scan", sc.status_code == 200 and sc.json().get("strm_count") == 1, str(sc.json()))

        it = client.get("/api/v1/catalog/items/DEMO-101").json()
        thumb_url = it["urls"]["thumb_sm"]
        with httpx.Client(base_url=base_url, timeout=10.0) as anon:
            rt = anon.get(thumb_url)
            check(
                "WebP thumb ?v=1 & X-AVera-Asset-Version",
                rt.status_code == 200 and rt.headers.get("content-type") == "image/webp" and rt.headers.get("x-avera-asset-version") == "1",
                f"bytes={len(rt.content)}, etag={rt.headers.get('etag')}",
            )
            rt304 = anon.get(thumb_url, headers={"If-None-Match": rt.headers["etag"]})
            check("WebP thumb ETag -> 304", rt304.status_code == 304)

            rp = anon.get(it["sources"][0]["play_direct"], headers={"Range": "bytes=0-127"})
            check("Direct Play Range -> 206", rp.status_code == 206 and len(rp.content) == 128)

        # 8. 4-channel Proxy test + Hot Backup + Golden /api/user/* compat
        pt = client.post(
            "/api/v1/network/proxies/test",
            json={"channel": "local_direct", "target_url": f"{base_url}/api/v1/health"},
            headers=csrf_hdr,
        )
        check("Proxy channel local_direct test", pt.status_code == 200 and pt.json().get("ok") is True and pt.json().get("used_proxy") is False)

        bk = client.post("/api/v1/backup/hot", headers=csrf_hdr)
        check("Hot online backup", bk.status_code == 200 and bk.json().get("ok") is True, bk.json().get("filename", ""))

        golden = json.loads((REPO_ROOT / "packages/api-schema/golden/compat_golden.json").read_text(encoding="utf-8"))
        g_ok = True
        for case in golden["cases"]:
            gr = client.request(case["method"], case["path"])
            if gr.status_code != case["expected_status"]:
                g_ok = False
                break
            body = gr.json()
            if any(k not in body for k in case["required_keys"]):
                g_ok = False
                break
        check(f"Golden compat regression ({len(golden['cases'])} endpoints)", g_ok)

    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    print(f"\n=== SMOKE SUMMARY: PASS {passed} / FAIL {failed} ===")
    return 0 if failed == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed-only", action="store_true")
    parser.add_argument("--reset-db", action="store_true")
    parser.add_argument("--run-smoke", action="store_true")
    parser.add_argument("--base-url", default="http://127.0.0.1:8780")
    parser.add_argument("--admin-user", default="admin")
    parser.add_argument("--admin-pass", default="AveraSandbox123!")
    args = parser.parse_args()

    if args.seed_only:
        out = seed_sandbox(reset_db=args.reset_db)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if args.run_smoke:
        return run_smoke(args.base_url, args.admin_user, args.admin_pass)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
