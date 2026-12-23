"""Lossless Legacy Amane v3 Migration (Dry-Run -> Full -> Incremental) & Golden Compat Regression."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import REPO_ROOT, AveraSettings


def _build_synthetic_legacy_dir(root: Path) -> Path:
    """Create a realistic read-only legacy Amane directory covering all 7 asset categories."""
    root.mkdir(parents=True, exist_ok=True)

    # 1. Legacy amane.db
    adb = sqlite3.connect(str(root / "amane.db"))
    adb.executescript(
        """
        CREATE TABLE libraries (
            id INTEGER PRIMARY KEY, name TEXT, path TEXT, link_mode TEXT
        );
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
        INSERT INTO libraries VALUES (1, '本地库', '/media/local', 'MOVE');
        INSERT INTO libraries VALUES (2, '网盘JAV', '/media/cloud_jav', 'STRM');
        INSERT INTO libraries VALUES (3, '网盘破解', '/media/cloud_uc', 'STRM');
        INSERT INTO actors VALUES (10, '三上悠亜');
        INSERT INTO metadata VALUES (
            101, 'SSIS-406', 'Legacy Title 101', 'Legacy Plot',
            '["三上悠亜"]', '["剧情"]', 'S1', 'SeriesA', 'PubA', 'DirA',
            '2023-01-01', 120, 'jav', '{"javdb":"https://img/p1.jpg"}', '{}', '{}', '{"javdb":4.5}', '2026-10-01T00:00:00Z'
        );
        INSERT INTO metadata VALUES (
            102, 'IPZZ-932', 'Legacy Title 102', 'Legacy Plot 2',
            '["三上悠亜"]', '["校园"]', 'IP', 'SeriesB', 'PubB', 'DirB',
            '2024-02-01', 130, 'jav', '{}', '{}', '{}', '{"javdb":4.7}', '2026-10-02T00:00:00Z'
        );
        INSERT INTO media_files VALUES (1, 101, '/media/local/SSIS-406-UC.mp4', 4200000000, 7200, '1080p', 'CRACKED', 1, 1, 1);
        INSERT INTO media_files VALUES (2, 102, '/media/cloud_jav/IPZZ-932.strm', 0, 7800, '1080p', '', 0, 0, 2);
        INSERT INTO comments VALUES (1, 101, '网友强烈推荐', '2026-09-01T00:00:00Z', '2026-09-01T00:00:00Z');
        """
    )
    adb.commit()
    adb.close()

    # 2. Legacy user.db with all 7 categories of tables
    udb = sqlite3.connect(str(root / "user.db"))
    udb.executescript(
        """
        CREATE TABLE favorites (metadata_id INTEGER PRIMARY KEY, created_at TEXT);
        CREATE TABLE history (metadata_id INTEGER PRIMARY KEY, position REAL, duration REAL, played_at TEXT, finished INTEGER, plays INTEGER);
        CREATE TABLE play_progress (id INTEGER PRIMARY KEY, metadata_id INTEGER, at TEXT, local_date TEXT, local_hour INTEGER, position REAL, duration REAL, src TEXT, trusted INTEGER);
        CREATE TABLE watch_later (metadata_id INTEGER PRIMARY KEY, created_at TEXT);
        CREATE TABLE user_ratings (metadata_id INTEGER PRIMARY KEY, score INTEGER, updated_at TEXT);
        CREATE TABLE user_comments (id INTEGER PRIMARY KEY, metadata_id INTEGER, body TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE annotations (id INTEGER PRIMARY KEY, metadata_id INTEGER, file_key TEXT, t_ms INTEGER, body TEXT, created_at TEXT);
        CREATE TABLE collections (id INTEGER PRIMARY KEY, name TEXT, created_at TEXT);
        CREATE TABLE collection_items (collection_id INTEGER, metadata_id INTEGER, created_at TEXT);
        CREATE TABLE stream_choice (metadata_id INTEGER PRIMARY KEY, file_key TEXT, updated_at TEXT);
        CREATE TABLE search_history (norm TEXT PRIMARY KEY, q TEXT, hits INTEGER, created_at TEXT, used_at TEXT);
        CREATE TABLE search_alias (alias TEXT, kind TEXT, target TEXT, created_at TEXT);
        CREATE TABLE name_variant (alias TEXT, kind TEXT, target TEXT);
        CREATE TABLE stats_daily (date TEXT, metadata_id INTEGER, scope TEXT, secs REAL, samples INTEGER, max_pos REAL, duration REAL, finished INTEGER, version INTEGER);
        CREATE TABLE stats_hour (local_date TEXT, local_hour INTEGER, scope TEXT, secs REAL, samples INTEGER, version INTEGER);
        CREATE TABLE stats_heat (local_date TEXT, metadata_id INTEGER, bucket INTEGER, scope TEXT, secs REAL, version INTEGER);
        CREATE TABLE stats_meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE tier_snapshot (id INTEGER PRIMARY KEY, filters TEXT, payload TEXT, summary TEXT, title TEXT, thumbs TEXT, created_at TEXT, picked INTEGER);
        CREATE TABLE meta_override (metadata_id INTEGER PRIMARY KEY, fields TEXT, cover TEXT, updated_at TEXT);
        CREATE TABLE cover_override (kind TEXT, key TEXT, url TEXT, updated_at TEXT);
        CREATE TABLE temp_cover (metadata_id INTEGER PRIMARY KEY, file_id INTEGER, ms INTEGER, ready INTEGER, updated_at TEXT);
        CREATE TABLE facet_hidden (kind TEXT, facet_id INTEGER, created_at TEXT);
        CREATE TABLE facet_rating (kind TEXT, facet_id INTEGER, stars INTEGER, updated_at TEXT);
        CREATE TABLE actor_favorites (actor_id INTEGER PRIMARY KEY, created_at TEXT);
        CREATE TABLE actor_gallery (id INTEGER PRIMARY KEY, actor_id INTEGER, url TEXT, created_at TEXT);
        CREATE TABLE still_likes (metadata_id INTEGER, url TEXT, ratio REAL, created_at TEXT);
        CREATE TABLE frame_picks (metadata_id INTEGER, file_id INTEGER, ms INTEGER, strong INTEGER, created_at TEXT);
        CREATE TABLE subtitle_choice (item_id INTEGER PRIMARY KEY, subtitle_id TEXT, updated_at TEXT);
        CREATE TABLE subtitle_item (subtitle_id TEXT, item_id INTEGER, created_at TEXT);
        CREATE TABLE subtitle_owned (item_id INTEGER, filename TEXT, source TEXT, provider TEXT, created_at TEXT);
        CREATE TABLE subtitle_version (id INTEGER PRIMARY KEY, item_id INTEGER, filename TEXT, source TEXT, provider TEXT, sid TEXT, action TEXT, created_at TEXT);
        CREATE TABLE media_palettes (metadata_id INTEGER PRIMARY KEY, dominant TEXT, secondary TEXT, muted_bg TEXT, glow TEXT, on_dominant TEXT, updated_at TEXT);
        CREATE TABLE media_chapters (metadata_id INTEGER, subtitle_sha256 TEXT, prompt_ver TEXT, summary TEXT, chapters_json TEXT, status TEXT, updated_at TEXT);
        CREATE TABLE story_scripts (metadata_id INTEGER, style TEXT, pages_json TEXT, updated_at TEXT);
        CREATE TABLE llm_usage_log (id INTEGER PRIMARY KEY, task_type TEXT, model TEXT, tok_in INTEGER, tok_out INTEGER, cost REAL, status TEXT, note TEXT, created_at TEXT);
        CREATE TABLE radar_follows (actor_key TEXT, created_at TEXT);
        CREATE TABLE pending_pick (id INTEGER PRIMARY KEY, number TEXT, state TEXT, source TEXT, meta_json TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE ok_films (metadata_id INTEGER PRIMARY KEY, created_at TEXT);

        INSERT INTO favorites VALUES (101, '2026-10-05T00:00:00Z');
        INSERT INTO favorites VALUES (9999, '2026-10-06T00:00:00Z'); -- ghost unresolvable id!
        INSERT INTO history VALUES (101, 1200.0, 7200.0, '2026-11-01T10:00:00Z', 0, 2);
        INSERT INTO history VALUES (102, 500.0, 7800.0, '2026-11-01T10:00:00Z', 0, 1);
        INSERT INTO play_progress VALUES (1, 101, '2026-11-01T10:00:00Z', '2026-11-01', 22, 1200.0, 7200.0, 'app', 1);
        INSERT INTO watch_later VALUES (102, '2026-11-01T00:00:00Z');
        INSERT INTO user_ratings VALUES (101, 5, '2026-11-01T00:00:00Z');
        INSERT INTO user_comments VALUES (1, 101, '个人五星收藏', '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z');
        INSERT INTO annotations VALUES (1, 101, 'f1', 45000, '精彩转折', '2026-11-01T00:00:00Z');
        INSERT INTO collections VALUES (1, '神作合集', '2026-11-01T00:00:00Z');
        INSERT INTO collection_items VALUES (1, 101, '2026-11-01T00:00:00Z');
        INSERT INTO stream_choice VALUES (101, 'f1', '2026-11-01T00:00:00Z');
        INSERT INTO search_history VALUES ('ssis406', 'SSIS-406', 3, '2026-11-01T00:00:00Z', '2026-11-02T00:00:00Z');
        INSERT INTO search_alias VALUES ('三上', 'actor', '三上悠亜', '2026-11-01T00:00:00Z');
        INSERT INTO name_variant VALUES ('yua', 'actor', '三上悠亜');
        INSERT INTO stats_daily VALUES ('2026-11-01', 101, 'real', 1200.0, 10, 1200.0, 7200.0, 0, 1);
        INSERT INTO stats_hour VALUES ('2026-11-01', 22, 'real', 1200.0, 10, 1);
        INSERT INTO stats_heat VALUES ('2026-11-01', 101, 2, 'real', 300.0, 1);
        INSERT INTO stats_meta VALUES ('schema', '3');
        INSERT INTO tier_snapshot VALUES (1, '{}', '[]', 'S:1', '年度天梯', '[]', '2026-11-01T00:00:00Z', 1);
        INSERT INTO meta_override VALUES (101, '{"title":"手工精修标题"}', '/api/user/photo/custom.jpg', '2026-11-01T00:00:00Z');
        INSERT INTO cover_override VALUES ('actor', '三上悠亜', '/api/user/photo/a1.jpg', '2026-11-01T00:00:00Z');
        INSERT INTO temp_cover VALUES (102, 2, 12000, 1, '2026-11-01T00:00:00Z');
        INSERT INTO facet_hidden VALUES ('tag', 99, '2026-11-01T00:00:00Z');
        INSERT INTO facet_rating VALUES ('actor', 10, 5, '2026-11-01T00:00:00Z');
        INSERT INTO actor_favorites VALUES (10, '2026-11-01T00:00:00Z');
        INSERT INTO actor_gallery VALUES (1, 10, '/photo/g1.jpg', '2026-11-01T00:00:00Z');
        INSERT INTO still_likes VALUES (101, 'https://img/s1.jpg', 1.77, '2026-11-01T00:00:00Z');
        INSERT INTO frame_picks VALUES (101, 1, 60000, 1, '2026-11-01T00:00:00Z');
        INSERT INTO subtitle_choice VALUES (101, 'sub-1', '2026-11-01T00:00:00Z');
        INSERT INTO subtitle_item VALUES ('sub-1', 101, '2026-11-01T00:00:00Z');
        INSERT INTO subtitle_owned VALUES (101, 'SSIS-406.zh.srt', 'online', 'subhd', '2026-11-01T00:00:00Z');
        INSERT INTO subtitle_version VALUES (1, 101, 'SSIS-406.zh.srt', 'online', 'subhd', 'sub-1', 'download', '2026-11-01T00:00:00Z');
        INSERT INTO media_palettes VALUES (101, '#D95382', '#F28CB0', '#161215', '#FF9EBF', '#FFFFFF', '2026-11-01T00:00:00Z');
        INSERT INTO media_chapters VALUES (101, 'sha123', 'v1', '剧情梗概', '[{"idx":1,"kind":"plot"}]', 'ok', '2026-11-01T00:00:00Z');
        INSERT INTO story_scripts VALUES (101, 'default', '[{"page":1}]', '2026-11-01T00:00:00Z');
        INSERT INTO llm_usage_log VALUES (1, 'plot_split', 'deepseek-chat', 5000, 800, 0.01, 'ok', '', '2026-11-01T00:00:00Z');
        INSERT INTO radar_follows VALUES ('三上悠亜', '2026-11-01T00:00:00Z');
        INSERT INTO pending_pick VALUES (1, 'ABP-123', 'skipped', 'ltx', '{}', '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z');
        INSERT INTO pending_pick VALUES (2, 'STARS-888', 'submitted', 'forum', '{"note":"推荐"}', '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z');
        INSERT INTO ok_films VALUES (101, '2026-11-01T00:00:00Z');
        """
    )
    udb.commit()
    udb.close()

    # 3. Legacy translations.db
    tdb = sqlite3.connect(str(root / "translations.db"))
    tdb.executescript(
        """
        CREATE TABLE backfill (
            metadata_id INTEGER, field TEXT, status TEXT, chars INTEGER,
            src_hash TEXT, dst TEXT, at REAL, note TEXT, tok_in INTEGER, tok_out INTEGER,
            PRIMARY KEY(metadata_id, field)
        );
        INSERT INTO backfill VALUES (101, 'title', 'ok', 10, 'hash_101_title', '已译中文标题', 1.0, '', 50, 20);
        """
    )
    tdb.commit()
    tdb.close()

    # 4. Disk assets
    (root / "subtitles").mkdir()
    (root / "subtitles" / "SSIS-406.zh.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\n台词\n", encoding="utf-8")
    (root / "highlights" / "101").mkdir(parents=True)
    (root / "highlights" / "101" / "scores.json").write_text('{"frames":[0.92,0.88]}', encoding="utf-8")
    (root / "photos").mkdir()
    (root / "photos" / "actor1.jpg").write_bytes(b"\xff\xd8\xff\xd9")

    return root


def test_full_lossless_migration_incremental_catchup_and_golden(tmp_path: Path) -> None:
    legacy_dir = _build_synthetic_legacy_dir(tmp_path / "legacy-ro")
    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        signing_secret="mig-test-secret",
        admin_password_init="AdminPass123!",
    )
    app = create_app(cfg)
    client = TestClient(app)

    login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPass123!"})
    hdr = {"Authorization": f"Bearer {login.json()['bearer_token']}"}

    # Step 1: Dry-Run writes NOTHING
    dry = client.post("/api/v1/migration/dry-run", json={"legacy_dir": str(legacy_dir)}, headers=hdr)
    assert dry.status_code == 200
    ddata = dry.json()
    assert ddata["catalog_items"] == 2
    assert ddata["libraries_count"] == 3
    assert [x["name"] for x in ddata["libraries"]] == ["本地库", "网盘JAV", "网盘破解"]
    assert ddata["translations_ok"] == 1
    assert ddata["user_tables"]["favorites"] == 2
    assert ddata["read_only_guaranteed"] is True
    assert client.get("/api/v1/catalog/items", headers=hdr).json()["total"] == 0

    # Set PathMapper rule to map legacy '/media/local' -> real local dir on disk before migration
    real_local_dir = tmp_path / "real_local"
    real_local_dir.mkdir(parents=True)
    (real_local_dir / "SSIS-406-UC.mp4").write_bytes(b"0" * 4096)
    assert client.post(
        "/api/v1/path-mappings",
        json={"name": "local-map", "source_prefix": "/media/local", "target_prefix": str(real_local_dir)},
        headers=hdr,
    ).status_code == 200

    # Step 2: Full Migration
    run = client.post("/api/v1/migration/run", json={"legacy_dir": str(legacy_dir)}, headers=hdr)
    assert run.status_code == 200
    rdata = run.json()
    assert rdata["catalog"]["items_imported"] == 2
    assert rdata["catalog"]["libraries_created"] == 3
    assert rdata["catalog"]["promoted_to_native"] is True

    # Verify Gap 1 fix: 3 native AVera libraries created 1:1 with original names & providers
    libs = client.get("/api/v1/libraries", headers=hdr).json()["items"]
    by_key = {x["library_key"]: x for x in libs}
    assert set(by_key.keys()) == {"lib-1", "lib-2", "lib-3"}
    assert by_key["lib-1"]["name"] == "本地库" and by_key["lib-1"]["provider"] == "local"
    assert by_key["lib-2"]["name"] == "网盘JAV" and by_key["lib-2"]["provider"] == "strm"
    assert by_key["lib-3"]["name"] == "网盘破解" and by_key["lib-3"]["provider"] == "strm"

    # Verify Gap 2 fix: sources promoted to native local/strm with exact LocalDirProvider external_id,
    # and subsequent LocalDirProvider scan on lib-1 produces ZERO duplicate versions!
    it101_pre = client.get("/api/v1/catalog/items/SSIS-406", headers=hdr).json()
    assert len(it101_pre["sources"]) == 1
    assert it101_pre["sources"][0]["provider"] == "local"
    assert it101_pre["sources"][0]["library_key"] == "lib-1"
    pre_source_id = it101_pre["sources"][0]["id"]

    it102_pre = client.get("/api/v1/catalog/items/IPZZ-932", headers=hdr).json()
    assert len(it102_pre["sources"]) == 1
    assert it102_pre["sources"][0]["provider"] == "strm"
    assert it102_pre["sources"][0]["library_key"] == "lib-2"

    rescan = client.post("/api/v1/libraries/lib-1/scan", headers=hdr)
    assert rescan.status_code == 200 and rescan.json()["scanned"] == 1
    it101_post = client.get("/api/v1/catalog/items/SSIS-406", headers=hdr).json()
    assert len(it101_post["sources"]) == 1  # ZERO duplicate versions!
    assert it101_post["sources"][0]["id"] == pre_source_id
    assert rdata["reconciliation"]["favorites"]["migrated"] == 2
    assert rdata["reconciliation"]["favorites"]["ghost_retained"] == 1
    assert rdata["reconciliation"]["meta_override"]["migrated"] == 1
    assert rdata["reconciliation"]["translations_backfill"]["migrated"] == 1
    assert rdata["files"]["subtitles"]["migrated_files"] == 1
    assert rdata["files"]["highlight_scores"]["migrated_files"] == 1
    assert (tmp_path / "assets" / "subtitles" / "SSIS-406.zh.srt").is_file()

    # Verify manual override was auto-locked onto SSIS-406 & AI palette inherited
    it101 = client.get("/api/v1/catalog/items/SSIS-406", headers=hdr).json()
    assert it101["title"] == "手工精修标题"
    assert "title" in it101["locked_fields"]
    assert it101["palette"]["dominant"] == "#D95382"
    assert it101["favorite"] is True

    # Verify pending_pick split cleanly into tombstone_ledger + subscription_pool_items
    chk = client.post(
        "/api/v1/catalog/check-batch",
        json={"numbers": ["SSIS-406", "ABP-123", "STARS-888", "UNKNOWN-001"]},
        headers=hdr,
    ).json()["results"]
    assert chk["SSIS-406"]["status"] == "owned"
    assert chk["ABP-123"]["status"] == "tombstoned"
    assert chk["STARS-888"]["status"] == "pool:wanted"
    assert chk["UNKNOWN-001"]["status"] == "missing"

    # Step 3: Parallel-period Incremental Catch-Up
    # AVera gets newer progress on IPZZ-932 (2026-12-09), while Legacy gets newer progress on SSIS-406 (2026-12-08)
    with app.state.ctx.db.user_db() as uconn:
        uconn.execute(
            "UPDATE history SET position = 4000.0, played_at = '2026-12-09T12:00:00Z' WHERE canonical_key = 'IPZZ-932'"
        )
    ludb = sqlite3.connect(str(legacy_dir / "user.db"))
    ludb.execute("UPDATE history SET position = 3600.0, played_at = '2026-12-08T12:00:00Z' WHERE metadata_id = 101")
    ludb.execute("UPDATE history SET position = 900.0, played_at = '2026-11-15T12:00:00Z' WHERE metadata_id = 102")
    ludb.execute("INSERT OR IGNORE INTO favorites VALUES (102, '2026-12-08T12:00:00Z')")
    ludb.commit()
    ludb.close()

    inc = client.post("/api/v1/migration/incremental", json={"legacy_dir": str(legacy_dir)}, headers=hdr)
    assert inc.status_code == 200

    # SSIS-406 caught up to 3600.0; IPZZ-932 kept AVera's newer 4000.0 AND caught up favorite!
    it101_after = client.get("/api/v1/catalog/items/SSIS-406", headers=hdr).json()
    it102_after = client.get("/api/v1/catalog/items/IPZZ-932", headers=hdr).json()
    assert it101_after["history"]["position"] == 3600.0
    assert it102_after["history"]["position"] == 4000.0
    assert it102_after["favorite"] is True

    # Golden Compat Regression across /api/v1/* and /api/user/*
    golden = json.loads((REPO_ROOT / "packages/api-schema/golden/compat_golden.json").read_text(encoding="utf-8"))
    for case in golden["cases"]:
        resp = client.request(case["method"], case["path"], headers=hdr)
        assert resp.status_code == case["expected_status"], f"Golden {case['name']} failed: {resp.text}"
        body = resp.json()
        for key in case["required_keys"]:
            assert key in body, f"Golden {case['name']} missing key {key}"

    # Verify official Web app, temporary /legacy-dev console & generated tokens.css are served cleanly
    assert client.get("/").status_code == 200
    assert client.get("/legacy-dev").status_code == 200
    assert client.get("/legacy-dev/app.js").status_code == 200
    assert client.get("/legacy-dev/styles.css").status_code == 200
    assert "--bg-root: #0B0B0F;" in client.get("/tokens.css").text


def test_two_directory_real_legacy_layout(tmp_path: Path) -> None:
    """Verify real deployment split: amane/data (AMANE_DATA) separate from amane-user/data (DATA_DIR)."""
    src = _build_synthetic_legacy_dir(tmp_path / "all")
    amane_data = tmp_path / "amane" / "data"
    user_data = tmp_path / "amane-user" / "data"
    amane_data.mkdir(parents=True)
    user_data.mkdir(parents=True)
    (src / "amane.db").replace(amane_data / "amane.db")
    (src / "user.db").replace(user_data / "user.db")
    (src / "translations.db").replace(user_data / "translations.db")
    (src / "subtitles").replace(user_data / "subtitles")

    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        signing_secret="split-dir-secret",
        admin_password_init="AdminPass123!",
    )
    app = create_app(cfg)
    client = TestClient(app)
    hdr = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'admin', 'password': 'AdminPass123!'}).json()['bearer_token']}"}

    dry = client.post(
        "/api/v1/migration/dry-run",
        json={"legacy_dir": str(amane_data), "legacy_user_dir": str(user_data)},
        headers=hdr,
    )
    assert dry.status_code == 200
    d = dry.json()
    assert d["catalog_items"] == 2
    assert d["user_tables"]["favorites"] == 2
    assert d["translations_ok"] == 1
    assert d["disk_assets"]["subtitles_dir"]["files"] == 1


def test_pyproject_dockerfile_flat_layout_builds_cleanly(tmp_path: Path) -> None:
    """Ensure pyproject.toml restricts setuptools to server* and Dockerfile copies all build metadata."""
    import importlib.util
    import shutil
    import subprocess
    import sys
    import tomllib

    pyproj = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    find_cfg = ((pyproj.get("tool") or {}).get("setuptools") or {}).get("packages", {}).get("find") or {}
    assert find_cfg.get("include") == ["server*"], f"Missing server* package filter: {find_cfg}"

    dockerfile_txt = (REPO_ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
    readme_file = str((pyproj.get("project") or {}).get("readme") or "")
    assert readme_file == "README.md"
    assert readme_file in dockerfile_txt, f"Dockerfile must COPY {readme_file} referenced by pyproject.toml"

    if importlib.util.find_spec("setuptools") is not None:
        stage = tmp_path / "docker_app"
        stage.mkdir()
        for fname in ("pyproject.toml", "VERSION", readme_file):
            shutil.copy2(REPO_ROOT / fname, stage / fname)
        for drel in ("server", "packages", "apps/web", "apps/userscript", "plugins-examples"):
            shutil.copytree(
                REPO_ROOT / drel,
                stage / drel,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "node_modules", "dist"),
            )

        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import os; os.chdir(r'" + str(stage) + "'); "
                    "from setuptools.config.pyprojecttoml import apply_configuration; "
                    "from setuptools import Distribution; "
                    "dist = Distribution(); "
                    "apply_configuration(dist, 'pyproject.toml'); "
                    "pkgs = sorted(dist.packages or []); "
                    "assert pkgs and all(p == 'server' or p.startswith('server.') for p in pkgs), pkgs; "
                    "print('OK', len(pkgs))"
                ),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert proc.returncode == 0, f"setuptools flat-layout build failed:\n{proc.stdout}\n{proc.stderr}"


def test_legacy_wal_snapshot_and_external_resources_dir_migration(tmp_path: Path) -> None:
    """Verify WAL-mode user.db with uncheckpointed -wal reads cleanly via snapshot copy & external amane-resources migrates."""
    from server.providers.legacy_amane import open_legacy_ro

    src = _build_synthetic_legacy_dir(tmp_path / "all")
    amane_data = tmp_path / "nas" / "amane" / "data"
    user_data = tmp_path / "nas" / "amane-user" / "data"
    ext_resources = tmp_path / "nas" / "amane-resources"
    amane_data.mkdir(parents=True)
    user_data.mkdir(parents=True)
    (ext_resources / "thumbs").mkdir(parents=True)
    (ext_resources / "thumbs" / "101_cover.jpg").write_bytes(b"\xff\xd8\xff\xe0dummy-jpeg")
    (ext_resources / "thumbs" / "102_still.jpg").write_bytes(b"\xff\xd8\xff\xe0dummy-still")

    (src / "amane.db").replace(amane_data / "amane.db")
    (src / "user.db").replace(user_data / "user.db")

    # Put user.db into WAL mode and leave an uncheckpointed transaction in user.db-wal!
    wconn = sqlite3.connect(str(user_data / "user.db"))
    wconn.execute("PRAGMA journal_mode=WAL")
    wconn.execute("PRAGMA wal_autocheckpoint=0")
    wconn.execute("INSERT OR REPLACE INTO favorites VALUES (888, '2026-12-09T23:00:00Z')")
    wconn.commit()
    assert (user_data / "user.db-wal").is_file()
    # Keep reader holding WAL so it stays uncheckpointed while open_legacy_ro reads via temp snapshot
    rhold = sqlite3.connect(str(user_data / "user.db"))
    rhold.execute("SELECT COUNT(*) FROM favorites").fetchone()
    try:
        with open_legacy_ro(user_data / "user.db") as ro:
            fav_ids = {int(r[0]) for r in ro.execute("SELECT metadata_id FROM favorites").fetchall()}
            assert 888 in fav_ids, "Temp snapshot reader must replay uncheckpointed -wal transactions!"

        cfg = AveraSettings(
            db_dir=tmp_path / "db",
            assets_dir=tmp_path / "assets",
            signing_secret="ext-res-secret",
            admin_password_init="AdminPass123!",
            legacy_amane_dir=str(amane_data),
            legacy_user_dir=str(user_data),
            legacy_resources_dir=str(ext_resources),
        )
        app = create_app(cfg)
        with TestClient(app) as client:
            tok = client.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPass123!"}).json()["bearer_token"]
            hdr = {"Authorization": f"Bearer {tok}"}

            # Auto-detect endpoint recognizes all 3 mounted dirs with zero manual path input!
            auto = client.get("/api/v1/migration/auto-detect", headers=hdr)
            assert auto.status_code == 200, auto.text
            ad = auto.json()
            assert ad["ready"] is True
            assert ad["found"]["amane_db"] is True
            assert ad["found"]["user_db"] is True
            assert ad["found"]["resources_files"] == 2

            # Dry-run works with EMPTY payload (zero manual container path typing!)
            dry = client.post("/api/v1/migration/dry-run", json={}, headers=hdr)
            assert dry.status_code == 200, dry.text
            d = dry.json()
            assert d["disk_assets"]["resources_dir"]["found"] is True
            assert d["disk_assets"]["resources_dir"]["files"] == 2
            assert d["user_tables"]["favorites"] == 3  # includes uncheckpointed WAL row 888!

            # Apply also works with EMPTY payload and migrates external amane-resources files
            run = client.post("/api/v1/migration/run", json={}, headers=hdr)
            assert run.status_code == 200, run.text
            assert run.json()["files"]["resources"]["migrated_files"] == 2
            assert (tmp_path / "assets" / "resources" / "thumbs" / "101_cover.jpg").is_file()
    finally:
        rhold.close()
        wconn.close()


