"""Integration tests for Smart Media-Path Auto-Matching in Migration Wizard & Post-Migration Auto-Reconnect."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings


def _make_settings(tmp_path: Path) -> AveraSettings:
    return AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="smart-mig-path-test-secret",
        cookie_secure=False,
        watchdog_interval_sec=3600.0,
        discovery_enabled=False,
        sandbox_mode=True,
        sandbox_limit=100,
    )


def _create_legacy_amane_db(
    legacy_dir: Path,
    *,
    lib_root_in_db: str,
    rel_files: list[str],
    direct_lib_root: str = "",
    direct_rel_files: list[str] | None = None,
) -> Path:
    legacy_dir.mkdir(parents=True, exist_ok=True)
    db_path = legacy_dir / "amane.db"
    con = sqlite3.connect(str(db_path))
    con.executescript(
        """
        CREATE TABLE libraries (id INTEGER PRIMARY KEY, name TEXT, path TEXT);
        CREATE TABLE metadata (
            id INTEGER PRIMARY KEY,
            number TEXT,
            title TEXT,
            plot TEXT DEFAULT '',
            studio TEXT DEFAULT '',
            series TEXT DEFAULT '',
            release_date TEXT DEFAULT ''
        );
        CREATE TABLE media_files (
            id INTEGER PRIMARY KEY,
            metadata_id INTEGER,
            library_id INTEGER,
            path TEXT,
            file_size INTEGER DEFAULT 1024
        );
        """
    )
    con.execute("INSERT INTO libraries(id, name, path) VALUES(1, '网盘搬家测试库', ?)", (lib_root_in_db,))
    mid = 100
    fid = 1
    for rel in rel_files:
        num = Path(rel).stem.upper()
        con.execute("INSERT INTO metadata(id, number, title) VALUES(?,?,?)", (mid, num, f"Title {num}"))
        full = f"{lib_root_in_db.rstrip('/')}/{rel}"
        con.execute(
            "INSERT INTO media_files(id, metadata_id, library_id, path, file_size) VALUES(?,?,?,?,2048)",
            (fid, mid, 1, full),
        )
        mid += 1
        fid += 1

    if direct_lib_root and direct_rel_files:
        con.execute("INSERT INTO libraries(id, name, path) VALUES(2, '本地直通库', ?)", (direct_lib_root,))
        for rel in direct_rel_files:
            num = Path(rel).stem.upper()
            con.execute("INSERT INTO metadata(id, number, title) VALUES(?,?,?)", (mid, num, f"Direct {num}"))
            full = f"{direct_lib_root.rstrip('/')}/{rel}"
            con.execute(
                "INSERT INTO media_files(id, metadata_id, library_id, path, file_size) VALUES(?,?,?,?,2048)",
                (fid, mid, 2, full),
            )
            mid += 1
            fid += 1
    con.commit()
    con.close()
    return db_path


def _login_admin(client: TestClient) -> dict[str, str]:
    assert client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AdminPassword1!"}).status_code in (200, 409)
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPassword1!"})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['bearer_token']}"}


def test_step1_auto_matches_remounted_library_and_step2_plays_immediately(tmp_path: Path) -> None:
    """Step 1 automatically discovers remounted folder via real sample files; Step 2 applies mapping & plays immediately."""
    # Real disk locations in current container/host
    mount_root = tmp_path / "container_media"
    remounted_jav = mount_root / "jav"
    (remounted_jav / "actorA").mkdir(parents=True)
    (remounted_jav / "actorA" / "SSIS-101.mp4").write_bytes(b"REAL-VIDEO-SSIS-101")
    (remounted_jav / "actorB").mkdir(parents=True)
    (remounted_jav / "actorB" / "IPZZ-202.mp4").write_bytes(b"REAL-VIDEO-IPZZ-202")

    direct_dir = tmp_path / "direct_local"
    direct_dir.mkdir()
    (direct_dir / "MIDV-303.mp4").write_bytes(b"REAL-VIDEO-MIDV-303")

    legacy_dir = tmp_path / "legacy_amane"
    _create_legacy_amane_db(
        legacy_dir,
        lib_root_in_db="/old_nas_host/vol1/jav",
        rel_files=["actorA/SSIS-101.mp4", "actorB/IPZZ-202.mp4"],
        direct_lib_root=str(direct_dir).replace("\\", "/"),
        direct_rel_files=["MIDV-303.mp4"],
    )

    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        hdrs = _login_admin(client)

        # Step 1: dry-run probes both libraries automatically
        r_dry = client.post(
            "/api/v1/migration/dry-run",
            json={"legacy_dir": str(legacy_dir), "media_search_roots": [str(mount_root)]},
            headers=hdrs,
        )
        assert r_dry.status_code == 200, r_dry.text
        dry = r_dry.json()
        assert dry["media_path_summary"] == {"direct": 1, "auto_matched": 1, "unmounted": 0}
        libs_by_id = {lb["legacy_id"]: lb for lb in dry["libraries"]}
        assert libs_by_id[2]["status"] == "direct"
        assert libs_by_id[2]["verified_samples"] == 1
        assert libs_by_id[1]["status"] == "auto_matched"
        assert libs_by_id[1]["verified_samples"] == 2
        assert Path(libs_by_id[1]["suggested_target"]).resolve() == remounted_jav.resolve()
        assert len(dry["auto_path_mappings"]) == 1

        # Step 2: pass confirmed auto_path_mappings -> saves rule & maps sources immediately!
        r_run = client.post(
            "/api/v1/migration/run",
            json={"legacy_dir": str(legacy_dir), "path_mappings": dry["auto_path_mappings"]},
            headers=hdrs,
        )
        assert r_run.status_code == 200, r_run.text
        run_data = r_run.json()
        assert run_data["applied_path_mappings"]["saved_count"] == 1

        # Verify SSIS-101 is IMMEDIATELY playable without visiting Path Mappings tab!
        item = client.get("/api/v1/catalog/items/SSIS-101", headers=hdrs).json()
        src_id = int(item["sources"][0]["id"])
        r_play = client.get(f"/api/v1/media/play/{src_id}", headers=hdrs)
        assert r_play.status_code == 200
        assert r_play.content == b"REAL-VIDEO-SSIS-101"


def test_verify_media_path_smart_child_and_post_migration_auto_reconnect(tmp_path: Path) -> None:
    """Manual folder verification handles parent-folder input, and post-migration auto-detect reconnects mounted disks."""
    legacy_dir = tmp_path / "legacy_amane"
    _create_legacy_amane_db(
        legacy_dir,
        lib_root_in_db="/old_server/media/jav",
        rel_files=["sub/ABP-777.mp4"],
    )

    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        hdrs = _login_admin(client)

        # Before disk is mounted: dry-run reports unmounted
        dry1 = client.post("/api/v1/migration/dry-run", json={"legacy_dir": str(legacy_dir)}, headers=hdrs).json()
        assert dry1["media_path_summary"]["unmounted"] == 1
        lb = dry1["libraries"][0]
        assert lb["status"] == "unmounted"

        # User migrates personal data FIRST while disk is not yet mounted
        assert client.post("/api/v1/migration/run", json={"legacy_dir": str(legacy_dir)}, headers=hdrs).status_code == 200

        # Later, disk is mounted at tmp_path/later_mount/jav/sub/ABP-777.mp4
        later_mount = tmp_path / "later_mount"
        (later_mount / "jav" / "sub").mkdir(parents=True)
        (later_mount / "jav" / "sub" / "ABP-777.mp4").write_bytes(b"LATER-MOUNTED-ABP-777")

        # Verify endpoint even works when user inputs parent folder `later_mount` instead of `later_mount/jav`!
        v_ok = client.post(
            "/api/v1/migration/verify-media-path",
            json={
                "legacy_root": "/old_server/media/jav",
                "candidate_dir": str(later_mount),
                "sample_rels": lb["sample_rels"],
            },
            headers=hdrs,
        ).json()
        assert v_ok["matched"] is True
        assert v_ok["verified_samples"] == 1
        assert Path(v_ok["resolved_target"]).resolve() == (later_mount / "jav").resolve()

        # Wrong empty folder returns matched=False cleanly
        empty_dir = tmp_path / "wrong_empty"
        empty_dir.mkdir()
        v_bad = client.post(
            "/api/v1/migration/verify-media-path",
            json={
                "legacy_root": "/old_server/media/jav",
                "candidate_dir": str(empty_dir),
                "sample_rels": lb["sample_rels"],
            },
            headers=hdrs,
        ).json()
        assert v_bad["matched"] is False

        # Post-migration one-click auto-detect & apply reconnects existing catalog_sources immediately!
        r_auto = client.post(
            "/api/v1/path-mappings/auto-detect",
            json={"search_roots": [str(later_mount)], "apply": True},
            headers=hdrs,
        )
        assert r_auto.status_code == 200, r_auto.text
        auto_res = r_auto.json()
        assert len(auto_res["suggestions"]) == 1
        assert auto_res["applied"]["remapped_sources"] == 1

        item = client.get("/api/v1/catalog/items/ABP-777", headers=hdrs).json()
        src_id = int(item["sources"][0]["id"])
        r_play = client.get(f"/api/v1/media/play/{src_id}", headers=hdrs)
        assert r_play.status_code == 200
        assert r_play.content == b"LATER-MOUNTED-ABP-777"


def test_legacy_versions_survive_renamed_files_and_repeated_scans(tmp_path: Path) -> None:
    """A short nonstandard filename must not steal a migrated source from an old favourite."""
    from server.db.connection import DatabaseManager
    from server.db.migrate_v3 import LegacyMigrationEngine
    from server.providers.local_dir import LocalDirProvider

    root = tmp_path / "小视频"
    root.mkdir()
    first, second = root / "剪辑一.mp4", root / "剪辑二.mp4"
    first.write_bytes(b"a" * 2048)
    second.write_bytes(b"b" * 2048)
    legacy = tmp_path / "old"
    old = _create_legacy_amane_db(legacy, lib_root_in_db=root.as_posix(), rel_files=[first.name, second.name])
    conn = sqlite3.connect(old)
    try:
        conn.executescript("""
            UPDATE libraries SET name='本地';
            UPDATE media_files SET metadata_id=100;
            DELETE FROM metadata WHERE id=101;
            UPDATE metadata SET number='DEMO-701',title='旧库名称';
        """)
        conn.commit()
    finally:
        conn.close()
    conn = sqlite3.connect(legacy / "user.db")
    try:
        conn.executescript("""
            CREATE TABLE favorites(metadata_id INTEGER PRIMARY KEY,created_at TEXT);
            INSERT INTO favorites VALUES(100,'2026-01-01');
            CREATE TABLE history(metadata_id INTEGER PRIMARY KEY,position REAL,duration REAL,
                                 played_at TEXT,finished INTEGER,file_key TEXT);
            INSERT INTO history VALUES(100,39,157,'2026-01-02',0,'f2');
        """)
        conn.commit()
    finally:
        conn.close()
    originals = {p: p.read_bytes() for p in legacy.glob("*.db")}
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    migrate = LegacyMigrationEngine(db, tmp_path / "assets")
    scanner = LocalDirProvider(db)
    def rows():
        with db.catalog_db() as c:
            return [tuple(row) for row in c.execute(
                "SELECT s.id,s.item_id,i.canonical_key,s.is_online,s.file_size,s.oshash FROM catalog_sources s "
                "JOIN catalog_items i ON i.id=s.item_id ORDER BY s.id")]
    dry = migrate.dry_run(legacy)
    receipts = [migrate.migrate(legacy)]
    with db.catalog_db() as c:
        key = c.execute("SELECT library_key FROM libraries").fetchone()[0]
    original = [r[:4] for r in rows()]
    assert len(original) == 2 and {r[2] for r in original} == {"DEMO-701"}
    for i in range(3):
        if i:
            receipts.append(migrate.migrate(legacy, incremental=True))
        assert scanner.scan_library(key, root)["scanned"] == 2
        assert [r[:4] for r in rows()] == original
        assert all(r[4] == 2048 and r[5] for r in rows())
        with db.catalog_db() as c:
            assert c.execute("SELECT count(*) FROM catalog_items").fetchone()[0] == 1
        with db.user_db() as u:
            assert u.execute("SELECT canonical_key FROM favorites").fetchone()[0] == "DEMO-701"
            assert tuple(u.execute("SELECT canonical_key,file_key,position FROM history").fetchone()) == (
                "DEMO-701", f"f{original[1][0]}", 39)
    assert all(r["catalog_items"] == r["catalog"]["items_imported"] == dry["catalog_items"] == 1 for r in receipts)
    assert dry["tables"]["favorites"] == dry["user_tables"]["favorites"] == 1
    assert all(p.read_bytes() == data for p, data in originals.items())
    # Same filename and same length but a different fingerprint. The other cut is unchanged.
    second.write_bytes(b"c" * 2048)
    scanner.scan_library(key, root)
    assert rows()[0][:4] == original[0]
    assert rows()[1][1] != original[1][1]
    assert rows()[1][2] != "DEMO-701"
    replaced = rows()
    with db.user_db() as c:
        c.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,?,'2026-02-01')",
                  (replaced[1][2],))
    for _ in range(2):
        scanner.scan_library(key, root)
        receipt = migrate.migrate(legacy, incremental=True)
        assert receipt["catalog"]["replaced_sources"] == 1
        assert receipt["catalog"]["sources_imported"] == 1
        assert rows() == replaced
    # The original edition can be reconnected once its actual bytes return.
    second.write_bytes(b"b" * 2048)
    scanner.scan_library(key, root)
    assert not migrate.migrate(legacy, incremental=True)["catalog"]["replaced_sources"]
    assert [r[:4] for r in rows()] == original
    with db.user_db() as c:
        assert {r[0] for r in c.execute("SELECT canonical_key FROM favorites")} == {"DEMO-701", replaced[1][2]}
    assert all(p.read_bytes() == data for p, data in originals.items())


def test_migrated_edition_copy_stays_with_original_after_remount(tmp_path: Path) -> None:
    import json
    import shutil
    from contextlib import closing

    from server.db.connection import DatabaseManager
    from server.db.migrate_v3 import LegacyMigrationEngine
    from server.providers.local_dir import LocalDirProvider

    old, first, second = tmp_path / "legacy", tmp_path / "first", tmp_path / "second"
    first.mkdir()
    names = ["BAY-701 第一版.mp4", "BAY-701 另一版.mp4"]
    for index, name in enumerate(names):
        (first / name).write_bytes(bytes([70 + index]) * 2048)
    source = _create_legacy_amane_db(old, lib_root_in_db=first.as_posix(), rel_files=names)
    with closing(sqlite3.connect(source)) as conn:
        conn.executescript("""
            UPDATE libraries SET name='本地';
            UPDATE media_files SET metadata_id=100;
            DELETE FROM metadata WHERE id=101;
            UPDATE metadata SET number='BAY-701',title='旧版片名';
        """)
    source_bytes = source.read_bytes()
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    migrate = LegacyMigrationEngine(db, tmp_path / "assets")
    scan = LocalDirProvider(db)
    migrate.migrate(old)
    with db.catalog_db() as c:
        key, config = c.execute("SELECT library_key,config_json FROM libraries").fetchone()
        config = {**json.loads(config), "default_content_type": "clip"}
        c.execute("UPDATE libraries SET config_json=?", (json.dumps(config),))
        work = tuple(c.execute("SELECT id,canonical_key,number,title,content_type,is_non_standard FROM catalog_items").fetchone())
    assert scan.scan_library(key, first)["scanned"] == 2
    shutil.copytree(first, second)
    first.rename(tmp_path / "disconnected")
    scan.scan_library(key, first)
    with db.catalog_db() as c:
        assert c.execute("SELECT COUNT(*) FROM catalog_sources WHERE is_online=0 AND oshash!=''").fetchone()[0] == 2
        c.execute("UPDATE libraries SET root_path=?,name='换盘之后' WHERE library_key=?", (second.as_posix(), key))

    def verify():
        with db.catalog_db() as c:
            works = [tuple(row) for row in c.execute(
                "SELECT id,canonical_key,number,title,content_type,is_non_standard FROM catalog_items")]
            assert works == [work]
            assert tuple(c.execute("SELECT root_path,name FROM libraries WHERE library_key=?", (key,)).fetchone()) == (
                second.as_posix(), "换盘之后")
            return [tuple(r) for r in c.execute(
                "SELECT id,item_id,is_online,oshash FROM catalog_sources ORDER BY id")]

    scan.scan_library(key, second)
    matched = verify()
    assert len(matched) == 4 and [s[2] for s in matched] == [0, 0, 1, 1]
    assert all(s[1] == work[0] for s in matched)
    assert sorted(s[3] for s in matched[:2]) == sorted(s[3] for s in matched[2:])
    for _ in range(2):
        scan.scan_library(key, second)
        assert verify() == matched
        migrate.migrate(old, incremental=True)
        assert verify() == matched
    # Identical path and size, but the bytes have changed. Do not keep the old association.
    (second / names[1]).write_bytes(b"X" * 2048)
    for _ in range(2):
        scan.scan_library(key, second)
        with db.catalog_db() as c:
            assert c.execute("SELECT COUNT(*) FROM catalog_sources WHERE item_id=? AND is_online=1",
                             (work[0],)).fetchone()[0] == 1
            assert tuple(c.execute("SELECT number,title FROM catalog_items WHERE id=?", (work[0],)).fetchone()) == work[2:4]
    assert source.read_bytes() == source_bytes


def test_async_migration_progress_polling(tmp_path: Path) -> None:
    """Async dry-run & full run expose live percentage & phase progress via GET /api/v1/migration/progress."""
    import time

    direct_dir = tmp_path / "media_fast"
    direct_dir.mkdir()
    (direct_dir / "FAST-001.mp4").write_bytes(b"FAST-VIDEO")

    legacy_dir = tmp_path / "legacy_async"
    _create_legacy_amane_db(
        legacy_dir,
        lib_root_in_db=str(direct_dir).replace("\\", "/"),
        rel_files=["FAST-001.mp4"],
    )

    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        hdrs = _login_admin(client)
        r_start = client.post(
            "/api/v1/migration/dry-run",
            json={"legacy_dir": str(legacy_dir), "async_mode": True},
            headers=hdrs,
        )
        assert r_start.status_code == 200, r_start.text
        assert r_start.json()["accepted"] is True

        final_prog = None
        for _ in range(50):
            p = client.get("/api/v1/migration/progress", headers=hdrs).json()["progress"]
            if not p["running"]:
                final_prog = p
                break
            time.sleep(0.05)
        assert final_prog is not None
        assert final_prog["status"] == "completed"
        assert final_prog["phase"] == "done"
        assert final_prog["percent"] == 100
        assert final_prog["result"]["catalog_items"] == 1
        assert final_prog["result"]["media_path_summary"]["direct"] == 1
        assert len(final_prog["stages"]) == 4

    # Simulate browser refresh + full server restart: persisted completed result MUST survive!
    app2 = create_app(_make_settings(tmp_path))
    with TestClient(app2) as client2:
        hdrs2 = _login_admin(client2)
        p2 = client2.get("/api/v1/migration/progress", headers=hdrs2).json()["progress"]
        assert p2["status"] == "completed"
        assert p2["percent"] == 100
        assert p2["result"]["catalog_items"] == 1
        # A stale resume click after a dry run must never start a real migration.
        assert client2.post("/api/v1/migration/resume", json={}, headers=hdrs2).status_code == 409


def test_resume_keeps_the_original_counts_after_two_restarts(tmp_path: Path, monkeypatch) -> None:
    import threading
    import time
    from contextlib import closing

    old = tmp_path / "prior"
    root = tmp_path / "media"
    root.mkdir()
    (root / "BAY-100.mp4").write_bytes(b"m" * 2048)
    _create_legacy_amane_db(old, lib_root_in_db=root.as_posix(), rel_files=["BAY-100.mp4"])
    with closing(sqlite3.connect(old / "user.db")) as db:
        db.executescript("""
            CREATE TABLE favorites(metadata_id INTEGER, created_at TEXT);
            INSERT INTO favorites VALUES(100,'2026-01-01');
        """)
    with closing(sqlite3.connect(old / "translations.db")) as db:
        db.executescript("""
            CREATE TABLE backfill(src_hash TEXT, field TEXT, dst TEXT, status TEXT);
            INSERT INTO backfill VALUES('one','title','测试','ok');
        """)
    original = {p: p.read_bytes() for p in old.iterdir() if p.is_file()}
    url = "/api/v1/migration/"
    request = {"legacy_dir": str(old), "translations_db_path": str(old / "translations.db"), "async_mode": True}

    def wait_for_job() -> dict:
        for _ in range(200):
            state = client.get(url + "progress", headers=auth).json()["progress"]
            if not state["running"]:
                return state
            time.sleep(0.05)
        raise AssertionError("migration did not finish")

    for turn in range(3):
        app = create_app(_make_settings(tmp_path))
        with TestClient(app) as client:
            auth = _login_admin(client)
            ctx = app.state.ctx
            entered, release = threading.Event(), threading.Event()

            def pause_before_files(*args, **kwargs):
                entered.set()
                assert release.wait(8)
                ctx.migration._check_cancelled()
                raise AssertionError("pause was ignored")

            if turn < 2:
                monkeypatch.setattr(ctx.migration, "_migrate_disk_assets", pause_before_files)
            endpoint, body = ("resume", {}) if turn else ("run", request)
            try:
                response = client.post(url + endpoint, json=body, headers=auth)
                assert response.status_code == 200, response.text
                if turn < 2:
                    assert entered.wait(8)
                    repeat = client.post(url + "resume", json={}, headers=auth).json()
                    assert repeat["already_running"]
                    assert client.post(url + "cancel", headers=auth).json()["cancelling"]
            finally:
                release.set()
            state = wait_for_job()
            if turn < 2:
                assert state["status"] == "cancelled" and state["can_resume"]
                assert state["stage_receipts"]["user_db"]["favorites"]["migrated"] == 1
                if not turn:
                    assert client.post(url + "dry-run", json={"legacy_dir": str(old)}, headers=auth).status_code == 200
                    preserved = ctx.migration.get_progress()
                    assert preserved["job_id"] == state["job_id"] and preserved["status"] == "cancelled"
                    assert preserved["stage_receipts"] == state["stage_receipts"]
                    assert preserved["completed_stages"] == state["completed_stages"]
                    with ctx.db.catalog_db() as c:
                        c.execute("INSERT INTO catalog_items(canonical_key, title, created_at, updated_at) "
                                  "VALUES('UNRELATED-201','Other','t','t')")
            else:
                assert state["status"] == "completed", state.get("error")
                result = state["result"]
                assert result["catalog_items"] == 1
                assert set(result["skipped_stages"]) == {"catalog", "translations", "user_db"}
                assert "missing_receipt_stages" not in result
                assert result["reconciliation"]["favorites"]["migrated"] == 1
                assert result["reconciliation"]["translations_backfill"]["migrated"] == 1
                assert client.post(url + "resume", json={}, headers=auth).status_code == 409
            with ctx.db.user_db() as db:
                assert db.execute("SELECT COUNT(*) FROM favorites").fetchone()[0] == 1
            assert all(p.read_bytes() == data for p, data in original.items())


def test_resume_cannot_cross_accounts_or_reuse_a_different_personal_database(tmp_path: Path):
    import json
    import time
    from contextlib import closing
    from server.db.migrate_v3 import MIGRATION_STATE_SETTING_KEY

    old = tmp_path / "input"
    _create_legacy_amane_db(old, lib_root_in_db=tmp_path.as_posix(), rel_files=["BOX-123.mp4"])
    personal = tmp_path / "personal.db"
    with closing(sqlite3.connect(personal)) as u:
        u.executescript("CREATE TABLE favorites(metadata_id INTEGER,created_at TEXT);"
                        "INSERT INTO favorites VALUES(100,'test')")
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        auth = _login_admin(client)
        engine = app.state.ctx.migration
        checkpoint = dict(
            job_id="interrupted", mode="full", owner_id=2, status="running", running=True,
            completed_stages=["user_db"], request_params={"legacy_dir": str(old)},
            stage_receipts={"user_db": {"favorites": {"migrated": 900}}},
        )
        for owner in (2, 1):
            checkpoint["owner_id"] = owner
            with app.state.ctx.db.user_db() as u:
                u.execute("INSERT OR REPLACE INTO app_settings(key,value_json,is_secret,updated_at) VALUES(?,?,0,'t')",
                          (MIGRATION_STATE_SETTING_KEY, json.dumps(checkpoint)))
            engine._restore_persisted_state()
            response = client.post("/api/v1/migration/resume", headers=auth, json={"user_db_path": str(personal)})
            if owner == 2:
                assert response.status_code == 403
                assert engine.get_progress()["job_id"] == "interrupted"
                continue
            assert response.status_code == 200
            for _ in range(160):
                state = engine.get_progress()
                if not state["running"]:
                    break
                time.sleep(0.05)
            assert state["status"] == "completed"
            assert state["result"]["skipped_stages"] == []
            assert state["result"]["reconciliation"]["favorites"]["migrated"] == 1


def test_migration_restart_recovery_atomic_resume_and_fast_mode(tmp_path: Path) -> None:
    """Verify server-restart recovery -> interrupted state -> one-click resume + atomic corrupted-file repair + fast mode."""
    import json
    import time
    from server.db.migrate_v3 import MIGRATION_STATE_SETTING_KEY

    direct_dir = tmp_path / "media_res"
    direct_dir.mkdir()
    (direct_dir / "RES-001.mp4").write_bytes(b"RES-VIDEO")

    legacy_dir = tmp_path / "legacy_res"
    _create_legacy_amane_db(
        legacy_dir,
        lib_root_in_db=str(direct_dir).replace("\\", "/"),
        rel_files=["RES-001.mp4"],
    )
    # Create sharded legacy resources (00, 01) + subtitle
    res_dir = legacy_dir / "resources"
    (res_dir / "00").mkdir(parents=True)
    (res_dir / "01").mkdir(parents=True)
    (res_dir / "00" / "a.jpg").write_bytes(b"VALID-A-12345")
    (res_dir / "01" / "b.jpg").write_bytes(b"VALID-B-67890")
    sub_dir = legacy_dir / "subtitles"
    sub_dir.mkdir(parents=True)
    (sub_dir / "RES-001.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\nhello\n", encoding="utf-8")

    # Pre-seed destination assets with 1 intact file (should be skipped) and 1 half-written corrupt file (MUST be repaired!)
    settings = _make_settings(tmp_path)
    dst_00 = settings.assets_dir / "resources" / "00"
    dst_01 = settings.assets_dir / "resources" / "01"
    dst_00.mkdir(parents=True, exist_ok=True)
    dst_01.mkdir(parents=True, exist_ok=True)
    (dst_00 / "a.jpg").write_bytes(b"VALID-A-12345")  # exact same size -> skipped
    (dst_01 / "b.jpg").write_bytes(b"HALF")           # truncated -> MUST be repaired atomically!

    # First run fast mode (include_resources=False): skips resources, migrates catalog & subtitles cleanly
    app1 = create_app(settings)
    with TestClient(app1) as client1:
        hdrs1 = _login_admin(client1)
        r_fast = client1.post(
            "/api/v1/migration/run",
            json={"legacy_dir": str(legacy_dir), "include_resources": False, "async_mode": False},
            headers=hdrs1,
        )
        assert r_fast.status_code == 200, r_fast.text
        fast_data = r_fast.json()
        assert fast_data["include_resources"] is False
        assert fast_data["files"]["resources"]["skipped_by_option"] is True
        assert fast_data["files"]["subtitles"]["migrated_files"] == 1
        assert (dst_01 / "b.jpg").read_bytes() == b"HALF"  # untouched in fast mode

        # Inject a simulated crash/restart mid-run state into user.db (stages 1-3 + shard "00" already finished!)
        ctx = app1.state.ctx
        fake_running = {
            "job_id": "mig-crashed-test",
            "status": "running",
            "running": True,
            "mode": "full",
            "phase": "disk_assets",
            "phase_label": "正在搬运缩略图与剧照缓存（分片 1/2）",
            "percent": 78,
            "stages": [
                {"key": "catalog", "label": "① 旧片库", "status": "done", "detail": ""},
                {"key": "translations", "label": "② 翻译缓存", "status": "done", "detail": ""},
                {"key": "user_db", "label": "③ 个人数据", "status": "done", "detail": ""},
                {"key": "disk_assets", "label": "④ 资源", "status": "running", "detail": ""},
            ],
            "completed_stages": ["catalog", "translations", "user_db"],
            "completed_shards": ["00"],
            "request_params": {
                "legacy_dir": str(legacy_dir),
                "link_mode": "copy",
                "include_resources": True,
            },
        }
        with ctx.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO app_settings(key, value_json, is_secret, updated_at) VALUES(?,?,0,'2026-12-10T00:00:00Z') "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                (MIGRATION_STATE_SETTING_KEY, json.dumps(fake_running, ensure_ascii=False)),
            )

    # Reboot server -> engine MUST detect crash & expose resumable `interrupted` state!
    app2 = create_app(settings)
    with TestClient(app2) as client2:
        hdrs2 = _login_admin(client2)
        p_int = client2.get("/api/v1/migration/progress", headers=hdrs2).json()["progress"]
        assert p_int["running"] is False
        assert p_int["status"] == "interrupted"
        assert p_int["can_resume"] is True
        assert any(s["status"] == "interrupted" for s in p_int["stages"])

        # One-click resume via POST /api/v1/migration/resume -> skips stages 1-3 + shard "00" instantaneously!
        r_res = client2.post("/api/v1/migration/resume", json={}, headers=hdrs2)
        assert r_res.status_code == 200, r_res.text
        assert r_res.json()["accepted"] is True

        final_p = None
        for _ in range(80):
            p = client2.get("/api/v1/migration/progress", headers=hdrs2).json()["progress"]
            if not p["running"]:
                final_p = p
                break
            time.sleep(0.05)
        assert final_p is not None
        assert final_p["status"] == "completed", final_p
        assert set(final_p["result"]["skipped_stages"]) == {"catalog", "translations", "user_db"}
        assert final_p["result"]["catalog"]["skipped_by_resume"] is True
        assert set(final_p["result"]["missing_receipt_stages"]) == {"user_db", "translations"}
        res_files = final_p["result"]["files"]["resources"]
        assert res_files["skipped_shards"] == 1    # shard 00 skipped instantaneously without stat!
        assert res_files["migrated_files"] == 1    # shard 01 b.jpg repaired atomically!
        assert (dst_01 / "b.jpg").read_bytes() == b"VALID-B-67890"


def test_migration_log_tables_zero_duplicates_on_rerun(tmp_path: Path) -> None:
    """Re-running full migration twice must produce zero duplicate rows in subtitle_version and llm_usage_log."""
    legacy_dir = tmp_path / "legacy_dedup"
    _create_legacy_amane_db(legacy_dir, lib_root_in_db="/m", rel_files=["DD-001.mp4"])
    user_db = legacy_dir / "user.db"
    uconn = sqlite3.connect(str(user_db))
    uconn.executescript(
        """
        CREATE TABLE subtitle_version (
            item_id INTEGER, filename TEXT, source TEXT, provider TEXT, sid TEXT, action TEXT, created_at TEXT
        );
        CREATE TABLE llm_usage_log (
            task_type TEXT, model TEXT, tok_in INTEGER, tok_out INTEGER, cost REAL, status TEXT, note TEXT, created_at TEXT
        );
        """
    )
    uconn.execute(
        "INSERT INTO subtitle_version VALUES (1, 'DD-001.srt', 'xunlei', 'xunlei', 's1', 'download', '2026-01-01T00:00:00Z')"
    )
    uconn.execute(
        "INSERT INTO llm_usage_log VALUES ('translate', 'deepseek-chat', 100, 50, 0.001, 'ok', 'n1', '2026-01-01T00:00:00Z')"
    )
    uconn.commit()
    uconn.close()

    settings = _make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        hdrs = _login_admin(client)
        r1 = client.post("/api/v1/migration/run", json={"legacy_dir": str(legacy_dir)}, headers=hdrs)
        assert r1.status_code == 200
        r2 = client.post("/api/v1/migration/run", json={"legacy_dir": str(legacy_dir)}, headers=hdrs)
        assert r2.status_code == 200
        with app.state.ctx.db.user_db() as conn:
            assert conn.execute("SELECT COUNT(*) FROM subtitle_version").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM llm_usage_log").fetchone()[0] == 1


def test_legacy_list_posters_smart_slim_migration_and_consequence_storage_cleanup(tmp_path: Path) -> None:
    """Verify JSON-list /api/resources/ posters, referenced_only slim copy, poster repair, and protected storage cleanup."""
    import json

    legacy_dir = tmp_path / "legacy_list_posters"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    db_path = legacy_dir / "amane.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE libraries (id INTEGER PRIMARY KEY, name TEXT, path TEXT, link_mode TEXT);
        CREATE TABLE metadata (
            id INTEGER PRIMARY KEY,
            number TEXT,
            title TEXT,
            plot TEXT,
            actors TEXT,
            tags TEXT,
            poster_urls TEXT,
            thumb_urls TEXT,
            extrafanart_urls TEXT,
            scores TEXT,
            release TEXT,
            runtime INTEGER
        );
        CREATE TABLE media_files (
            id INTEGER PRIMARY KEY,
            metadata_id INTEGER,
            library_id INTEGER,
            path TEXT,
            size INTEGER,
            duration INTEGER,
            definition TEXT,
            mosaic TEXT,
            has_subtitle_in_name INTEGER,
            has_external_subtitle INTEGER
        );
        CREATE TABLE resources (
            id INTEGER PRIMARY KEY,
            url TEXT,
            file_path TEXT,
            size INTEGER
        );
        """
    )
    conn.execute("INSERT INTO libraries VALUES (1, '本地库', '/m', 'LOCAL')")
    conn.execute(
        "INSERT INTO metadata VALUES (1, 'IPZZ-037', '测试片', '', '[]', '[]', ?, ?, ?, '{}', '2023-05-10', 120)",
        (
            json.dumps(["/api/resources/1aba3e53ae8f6180"]),
            json.dumps(["https://c0.jdbstatic.com/covers/65/65G8DK.jpg"]),
            json.dumps({
                "dmm": [
                    "https://pics.dmm.co.jp/digital/video/ipzz00037/ipzz00037jp-1.jpg",
                    "http://pics.dmm.co.jp/digital/video/ipzz00037/ipzz00037jp-1.jpg",
                ]
            }),
        ),
    )
    conn.execute("INSERT INTO media_files VALUES (1, 1, 1, '/m/IPZZ-037.mp4', 1000, 7200, '1080p', 'CENSORED', 0, 0)")
    conn.execute("INSERT INTO resources VALUES (1, 'derived:crop', '1a/1aba3e53ae8f6180.jpg', 1000)")
    conn.execute("INSERT INTO resources VALUES (2, 'https://pics.dmm.co.jp/still1.jpg', 'bb/bb00112233445566.jpg', 5000)")
    conn.commit()
    conn.close()

    res_src = legacy_dir / "resources"
    (res_src / "1a").mkdir(parents=True)
    (res_src / "bb").mkdir(parents=True)
    (res_src / "1a" / "1aba3e53ae8f6180.jpg").write_bytes(b"CORE-POSTER-BYTES")
    (res_src / "bb" / "bb00112233445566.jpg").write_bytes(b"X" * 4096)

    settings = _make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        hdrs = _login_admin(client)

        # 1. Smart slim mode (`referenced_only`): copies ONLY the referenced poster, skips unreferenced still cache!
        r_slim = client.post(
            "/api/v1/migration/run",
            json={"legacy_dir": str(legacy_dir), "resources_mode": "referenced_only", "async_mode": False},
            headers=hdrs,
        )
        assert r_slim.status_code == 200, r_slim.text
        slim_data = r_slim.json()
        assert slim_data["resources_mode"] == "referenced_only"
        assert slim_data["files"]["resources"]["migrated_files"] == 1
        assert (settings.assets_dir / "resources" / "1a" / "1aba3e53ae8f6180.jpg").is_file()
        assert not (settings.assets_dir / "resources" / "bb" / "bb00112233445566.jpg").exists()

        # Verify poster_path resolved to local migrated file, fanart resolved to https, and http/https duplicate still deduped!
        with app.state.ctx.db.catalog_db() as cconn:
            row = cconn.execute("SELECT poster_path, fanart_path, extrafanart_json FROM catalog_items WHERE canonical_key = 'IPZZ-037'").fetchone()
            assert row["poster_path"].endswith("resources/1a/1aba3e53ae8f6180.jpg")
            assert row["fanart_path"] == "https://c0.jdbstatic.com/covers/65/65G8DK.jpg"
            assert json.loads(row["extrafanart_json"]) == ["https://pics.dmm.co.jp/digital/video/ipzz00037/ipzz00037jp-1.jpg"]

            # Simulate an older migrated DB where poster_path was blank -> repair-posters fixes it in 1 call!
            cconn.execute("UPDATE catalog_items SET poster_path = '', fanart_path = '' WHERE canonical_key = 'IPZZ-037'")

        r_rep = client.post("/api/v1/migration/repair-posters", json={"legacy_dir": str(legacy_dir)}, headers=hdrs)
        assert r_rep.status_code == 200, r_rep.text
        assert r_rep.json()["repaired_posters"] == 1
        assert r_rep.json()["repaired_fanart"] == 1

        # 2. Drop an unreferenced legacy still into assets/resources & verify consequence-aware storage split + safe cleanup!
        orphan_dir = settings.assets_dir / "resources" / "bb"
        orphan_dir.mkdir(parents=True, exist_ok=True)
        orphan_file = orphan_dir / "bb00112233445566.jpg"
        orphan_file.write_bytes(b"O" * 8192)
        app.state.ctx.search_stats_tier.invalidate_storage_cache()

        st_rep = client.get("/api/v1/storage", headers=hdrs).json()
        by_key = {k["key"]: k for k in st_rep["kinds"]}
        assert by_key["legacy_resources_posters"]["files"] == 1
        assert by_key["legacy_resources_posters"]["cleanable"] is False
        assert by_key["legacy_resources_cache"]["files"] == 1
        assert by_key["legacy_resources_cache"]["cleanable"] is True
        assert by_key["legacy_resources_cache"]["origin"]
        assert by_key["legacy_resources_cache"]["clean_consequence"]

        # Protected poster bucket refuses cleanup (409)
        assert client.post("/api/v1/storage/clean", json={"key": "legacy_resources_posters"}, headers=hdrs).status_code == 409

        # Safe cleanup deletes ONLY the unreferenced still and preserves the referenced poster 100%!
        r_clean = client.post("/api/v1/storage/clean", json={"key": "legacy_resources_cache"}, headers=hdrs)
        assert r_clean.status_code == 200, r_clean.text
        cdata = r_clean.json()
        assert cdata["removed"] == 1
        assert cdata["preserved_protected_files"] == 1
        assert not orphan_file.exists()
        assert (settings.assets_dir / "resources" / "1a" / "1aba3e53ae8f6180.jpg").is_file()


def test_sidecar_exclusion_cloud_skip_actor_gender_triage_batch_and_webp_slimmer(tmp_path: Path) -> None:
    """Verify: (1) behind the scenes/fanart1.mp4 excluded + batch purge; (2) cloud scan skips known files;
    (3) actor gender/birthday/aliases migrated; (4) lossless WebP slimmer keeps ALL unique stills & updates refs."""
    import json
    import time
    from PIL import Image

    # 1. Media folder with real movie + Emby behind the scenes/fanart1.mp4 + *-trailer.mp4
    media_root = tmp_path / "media_cloud"
    (media_root / "SSIS-555" / "behind the scenes").mkdir(parents=True)
    (media_root / "SSIS-555" / "SSIS-555.mp4").write_bytes(b"MAIN-MOVIE")
    (media_root / "SSIS-555" / "behind the scenes" / "fanart1.mp4").write_bytes(b"SIDECAR-CLIP")
    (media_root / "SSIS-555" / "SSIS-555-trailer.mp4").write_bytes(b"TRAILER-CLIP")

    # 2. Legacy DB with actors (male/female/unknown + birthday + aliases) & real JPEG resources
    legacy_dir = tmp_path / "legacy_full_check"
    legacy_dir.mkdir(parents=True)
    db_path = legacy_dir / "amane.db"
    lconn = sqlite3.connect(str(db_path))
    lconn.executescript(
        """
        CREATE TABLE libraries (id INTEGER PRIMARY KEY, name TEXT, path TEXT, link_mode TEXT);
        CREATE TABLE metadata (
            id INTEGER PRIMARY KEY, number TEXT, title TEXT, plot TEXT, actors TEXT, tags TEXT,
            poster_urls TEXT, thumb_urls TEXT, extrafanart_urls TEXT, scores TEXT, release TEXT, runtime INTEGER
        );
        CREATE TABLE media_files (
            id INTEGER PRIMARY KEY, metadata_id INTEGER, library_id INTEGER, path TEXT, size INTEGER,
            duration INTEGER, definition TEXT, mosaic TEXT, has_subtitle_in_name INTEGER, has_external_subtitle INTEGER
        );
        CREATE TABLE actors (
            id INTEGER PRIMARY KEY, name TEXT, gender TEXT, birthday TEXT, height INTEGER, cup TEXT, image_urls TEXT, provider_ids TEXT
        );
        CREATE TABLE actor_aliases (id INTEGER PRIMARY KEY, actor_id INTEGER, alias TEXT);
        CREATE TABLE resources (id INTEGER PRIMARY KEY, url TEXT, file_path TEXT, size INTEGER);
        """
    )
    lconn.execute("INSERT INTO libraries VALUES (1, '网盘库', ?, 'LOCAL')", (str(media_root).replace("\\", "/"),))
    lconn.execute(
        "INSERT INTO metadata VALUES (1, 'SSIS-555', '测试电影', '', ?, '[]', ?, ?, ?, '{}', '2024-01-01', 120)",
        (
            json.dumps(["女优甲", "男优乙"]),
            json.dumps(["/api/resources/11aa22bb33cc44dd"]),
            json.dumps(["https://pics.dmm.co.jp/cover.jpg"]),
            json.dumps({
                "dmm": ["https://pics.dmm.co.jp/s1.jpg", "https://pics.dmm.co.jp/s2.jpg"],
                "javdb": ["https://c0.jdbstatic.com/dup1.jpg", "https://c0.jdbstatic.com/dup2.jpg"],
            }),
        ),
    )
    lconn.execute("INSERT INTO media_files VALUES (1, 1, 1, ?, 1000, 7200, '1080p', 'CENSORED', 0, 0)", (str(media_root / "SSIS-555" / "SSIS-555.mp4").replace("\\", "/"),))
    lconn.execute("INSERT INTO actors VALUES (1, '女优甲', 'FEMALE', '1999-05-01', 160, 'E', '[]', '{}')")
    lconn.execute("INSERT INTO actors VALUES (2, '男优乙', 'MALE', '1988-02-02', 175, '', '[]', '{}')")
    lconn.execute("INSERT INTO actors VALUES (3, '神秘丙', 'UNKNOWN', '', 0, '', '[]', '{}')")
    lconn.execute("INSERT INTO actor_aliases VALUES (1, 1, '甲别名')")
    lconn.execute("INSERT INTO resources VALUES (1, 'derived:crop', '11/11aa22bb33cc44dd.jpg', 50000)")
    lconn.execute("INSERT INTO resources VALUES (2, 'https://pics.dmm.co.jp/s1.jpg', '22/2200112233445566.jpg', 50000)")
    lconn.execute("INSERT INTO resources VALUES (3, 'https://pics.dmm.co.jp/s2.jpg', '33/3300112233445566.jpg', 50000)")
    lconn.execute("INSERT INTO resources VALUES (4, 'https://c0.jdbstatic.com/dup1.jpg', '44/4400112233445566.jpg', 50000)")
    lconn.commit()
    lconn.close()

    # Create real high-entropy uncompressed JPEGs so WebP transcoding genuinely shrinks them!
    res_src = legacy_dir / "resources"
    for rel, col in (
        ("11/11aa22bb33cc44dd.jpg", (210, 80, 120)),
        ("22/2200112233445566.jpg", (60, 140, 200)),
        ("33/3300112233445566.jpg", (100, 180, 90)),
        ("44/4400112233445566.jpg", (240, 200, 40)),  # redundant duplicate from 2nd site -> must be pruned!
    ):
        fp = res_src / Path(rel)
        fp.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (1600, 1200), col)
        img.save(fp, format="JPEG", quality=98)

    settings = _make_settings(tmp_path)
    settings.legacy_amane_dir = str(legacy_dir)
    app = create_app(settings)
    with TestClient(app) as client:
        hdrs = _login_admin(client)

        # Full migration imports actors with real genders + all resources
        r_mig = client.post(
            "/api/v1/migration/run",
            json={"legacy_dir": str(legacy_dir), "resources_mode": "all", "async_mode": False},
            headers=hdrs,
        )
        assert r_mig.status_code == 200, r_mig.text
        with app.state.ctx.db.catalog_db() as cconn:
            gmap = {r["canonical_name"]: (r["gender"], r["birthday"]) for r in cconn.execute("SELECT canonical_name, gender, birthday FROM actors").fetchall()}
            assert gmap["女优甲"] == ("female", "1999-05-01")
            assert gmap["男优乙"] == ("male", "1988-02-02")
            assert gmap["神秘丙"] == ("unknown", "")

        # Scan the cloud library -> sidecar clips skipped, known file skipped without re-opening NFO!
        r_scan = client.post("/api/v1/libraries/lib-1/scan", headers=hdrs)
        assert r_scan.status_code == 200, r_scan.text
        sdata = r_scan.json()
        assert sdata["is_cloud_mount"] is True
        assert sdata["skipped_sidecar_files"] >= 1
        assert sdata["skipped_existing_cloud"] == 1
        with app.state.ctx.db.catalog_db() as cconn:
            assert cconn.execute("SELECT COUNT(*) FROM catalog_items WHERE canonical_key LIKE 'FANART%'").fetchone()[0] == 0

        # Triage batch ignore & purge_sidecars
        with app.state.ctx.db.catalog_db() as cconn:
            cconn.execute(
                "INSERT INTO scrape_triage_inbox(file_path, library_key, status, reason_code, reason_human, impact_scope, created_at, updated_at) "
                "VALUES('/m/behind the scenes/fanart9.mp4', 'lib-1', 'red', 'no_num', 'no', 'item', '2026-12-10T00:00:00Z', '2026-12-10T00:00:00Z'), "
                "('/m/mystery_video.mp4', 'lib-1', 'red', 'no_num', 'no', 'item', '2026-12-10T00:00:00Z', '2026-12-10T00:00:00Z')"
            )
            tids = [int(r[0]) for r in cconn.execute("SELECT id FROM scrape_triage_inbox ORDER BY id").fetchall()]
        r_ps = client.post("/api/v1/triage/batch", json={"ids": [], "action": "purge_sidecars"}, headers=hdrs)
        assert r_ps.status_code == 200 and r_ps.json()["purged_inbox"] == 1
        r_ig = client.post("/api/v1/triage/batch", json={"ids": [tids[1]], "action": "ignore"}, headers=hdrs)
        assert r_ig.status_code == 200 and r_ig.json()["succeeded"] == 1

        # Lossless WebP Slimmer: keeps poster + ALL 2 unique DMM stills (converted to .webp), removes redundant 2nd-site dup!
        r_slim = client.post("/api/v1/storage/slim/start", headers=hdrs)
        assert r_slim.status_code == 200, r_slim.text
        slim_done = None
        for _ in range(100):
            p = client.get("/api/v1/storage/slim/progress", headers=hdrs).json()["progress"]
            if not p["running"]:
                slim_done = p
                break
            time.sleep(0.05)
        assert slim_done is not None and slim_done["status"] == "completed", slim_done
        assert slim_done["orphans_removed"] == 1  # redundant 44/ dup removed
        assert slim_done["transcoded_files"] == 3  # poster + s1 + s2 converted to crisp WebP!
        assert (settings.assets_dir / "resources" / "11" / "11aa22bb33cc44dd.webp").is_file()
        assert (settings.assets_dir / "resources" / "22" / "2200112233445566.webp").is_file()
        assert (settings.assets_dir / "resources" / "33" / "3300112233445566.webp").is_file()
        assert not (settings.assets_dir / "resources" / "44" / "4400112233445566.jpg").exists()

        with app.state.ctx.db.catalog_db() as cconn:
            row = cconn.execute("SELECT poster_path, extrafanart_json FROM catalog_items WHERE canonical_key = 'SSIS-555'").fetchone()
            assert row["poster_path"].endswith("11aa22bb33cc44dd.webp")
            stills = json.loads(row["extrafanart_json"])
            assert len(stills) == 2 and all(s.endswith(".webp") for s in stills)

        # Storage 4 clean groups + sub_items drill-down + temp_cache clean
        st_rep = client.get("/api/v1/storage", headers=hdrs).json()
        assert [g["key"] for g in st_rep["groups"]] == ["media_art", "temp_cache", "backup", "core_personal"]
        assert all(isinstance(g.get("sub_items"), list) for g in st_rep["groups"])
        media_grp = next(g for g in st_rep["groups"] if g["key"] == "media_art")
        assert len(media_grp["sub_items"]) >= 1
        assert client.post("/api/v1/storage/clean", json={"key": "temp_cache"}, headers=hdrs).status_code == 200


def test_single_pass_smart_webp_migration_and_universal_slimmer_autoheal(tmp_path: Path) -> None:
    """Verify single-pass direct-to-WebP migration (dedup + transcode in one pass, zero double write)
    and MediaSlimmer auto-healing stale .jpg refs + covering AVera native assets/posters."""
    import json
    import time
    from PIL import Image

    legacy_dir = tmp_path / "legacy_smart_webp"
    legacy_dir.mkdir(parents=True)
    db_path = legacy_dir / "amane.db"
    lconn = sqlite3.connect(str(db_path))
    lconn.executescript(
        """
        CREATE TABLE libraries (id INTEGER PRIMARY KEY, name TEXT, path TEXT, link_mode TEXT);
        CREATE TABLE metadata (
            id INTEGER PRIMARY KEY, number TEXT, title TEXT, plot TEXT, actors TEXT, tags TEXT,
            poster_urls TEXT, thumb_urls TEXT, extrafanart_urls TEXT, scores TEXT, release TEXT, runtime INTEGER
        );
        CREATE TABLE media_files (
            id INTEGER PRIMARY KEY, metadata_id INTEGER, library_id INTEGER, path TEXT, size INTEGER,
            duration INTEGER, definition TEXT, mosaic TEXT, has_subtitle_in_name INTEGER, has_external_subtitle INTEGER
        );
        CREATE TABLE resources (id INTEGER PRIMARY KEY, url TEXT, file_path TEXT, size INTEGER);
        """
    )
    lconn.execute("INSERT INTO libraries VALUES (1, '本地片库', '/m', 'LOCAL')")
    lconn.execute(
        "INSERT INTO metadata VALUES (1, 'IPZZ-888', '单趟WebP测试', '', '[]', '[]', ?, ?, ?, '{}', '2024-06-01', 120)",
        (
            json.dumps(["/api/resources/aa11bb22cc33dd44"]),
            json.dumps(["https://pics.dmm.co.jp/fanart888.jpg"]),
            json.dumps({
                "dmm": ["https://pics.dmm.co.jp/st1.jpg", "https://pics.dmm.co.jp/st2.jpg"],
                "javbus": ["https://www.javbus.com/dup_st1.jpg"],
            }),
        ),
    )
    lconn.execute("INSERT INTO media_files VALUES (1, 1, 1, '/m/IPZZ-888.mp4', 1000, 7200, '1080p', 'CENSORED', 0, 0)")
    lconn.execute("INSERT INTO resources VALUES (1, 'derived:crop', 'aa/aa11bb22cc33dd44.jpg', 50000)")
    lconn.execute("INSERT INTO resources VALUES (2, 'https://pics.dmm.co.jp/st1.jpg', 'bb/bb11223344556677.jpg', 50000)")
    lconn.execute("INSERT INTO resources VALUES (3, 'https://pics.dmm.co.jp/st2.jpg', 'cc/cc11223344556677.jpg', 50000)")
    lconn.execute("INSERT INTO resources VALUES (4, 'https://www.javbus.com/dup_st1.jpg', 'dd/dd11223344556677.jpg', 50000)")
    lconn.execute("INSERT INTO resources VALUES (5, 'https://orphan.example/unused.jpg', 'ee/ee11223344556677.jpg', 50000)")
    lconn.commit()
    lconn.close()

    res_src = legacy_dir / "resources"
    for rel, col in (
        ("aa/aa11bb22cc33dd44.jpg", (200, 90, 120)),
        ("bb/bb11223344556677.jpg", (80, 150, 210)),
        ("cc/cc11223344556677.jpg", (90, 190, 100)),
        ("dd/dd11223344556677.jpg", (230, 180, 50)),  # 2nd-site dup -> skipped in single-pass!
        ("ee/ee11223344556677.jpg", (120, 120, 120)),  # unreferenced orphan -> skipped in single-pass!
    ):
        fp = res_src / Path(rel)
        fp.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1400, 1000), col).save(fp, format="JPEG", quality=96)

    settings = _make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        hdrs = _login_admin(client)
        r_mig = client.post(
            "/api/v1/migration/run",
            json={"legacy_dir": str(legacy_dir), "resources_mode": "smart_webp", "async_mode": False},
            headers=hdrs,
        )
        assert r_mig.status_code == 200, r_mig.text
        mdata = r_mig.json()
        assert mdata["resources_mode"] == "smart_webp"
        res_info = mdata["files"]["resources"]
        assert res_info["mode"] == "smart_webp"
        assert res_info["migrated_files"] == 3
        assert res_info["saved_bytes"] > 0
        assert (settings.assets_dir / "resources" / "aa" / "aa11bb22cc33dd44.webp").is_file()
        assert (settings.assets_dir / "resources" / "bb" / "bb11223344556677.webp").is_file()
        assert (settings.assets_dir / "resources" / "cc" / "cc11223344556677.webp").is_file()
        assert not (settings.assets_dir / "resources" / "dd" / "dd11223344556677.webp").exists()
        assert not (settings.assets_dir / "resources" / "dd" / "dd11223344556677.jpg").exists()
        assert not (settings.assets_dir / "resources" / "ee" / "ee11223344556677.webp").exists()

        with app.state.ctx.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT poster_path, extrafanart_json FROM catalog_items WHERE canonical_key = 'IPZZ-888'"
            ).fetchone()
            assert row["poster_path"].endswith("aa11bb22cc33dd44.webp")
            stills = json.loads(row["extrafanart_json"])
            assert len(stills) == 2 and all(s.endswith(".webp") for s in stills)

            # Simulate an interrupted legacy run where DB still points to .jpg while .webp already sits on disk,
            # PLUS add a native AVera poster in assets/posters/ for a non-Amane item!
            native_dir = settings.assets_dir / "posters"
            native_dir.mkdir(parents=True, exist_ok=True)
            native_jpg = native_dir / "emby_native_poster.jpg"
            Image.new("RGB", (1200, 1600), (140, 100, 200)).save(native_jpg, format="JPEG", quality=96)
            cconn.execute(
                "UPDATE catalog_items SET poster_path = ? WHERE canonical_key = 'IPZZ-888'",
                (str(settings.assets_dir / "resources" / "aa" / "aa11bb22cc33dd44.jpg").replace("\\", "/"),),
            )
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, poster_path, created_at, updated_at) "
                "VALUES('EMBY-001', 'EMBY-001', 'EmbyNative', ?, '2026-12-10T00:00:00Z', '2026-12-10T00:00:00Z')",
                (str(native_jpg).replace("\\", "/"),),
            )

        # Post-migration slimmer auto-heals stale .jpg -> .webp AND slims native AVera assets/posters!
        assert client.post("/api/v1/storage/slim/start", headers=hdrs).status_code == 200
        slim_done = None
        for _ in range(100):
            p = client.get("/api/v1/storage/slim/progress", headers=hdrs).json()["progress"]
            if not p["running"]:
                slim_done = p
                break
            time.sleep(0.05)
        assert slim_done is not None and slim_done["status"] == "completed", slim_done
        assert (settings.assets_dir / "posters" / "emby_native_poster.webp").is_file()
        assert not native_jpg.exists()
        with app.state.ctx.db.catalog_db() as cconn:
            p1 = cconn.execute("SELECT poster_path FROM catalog_items WHERE canonical_key = 'IPZZ-888'").fetchone()["poster_path"]
            p2 = cconn.execute("SELECT poster_path FROM catalog_items WHERE canonical_key = 'EMBY-001'").fetchone()["poster_path"]
            assert p1.endswith("aa11bb22cc33dd44.webp")
            assert p2.endswith("emby_native_poster.webp")


def test_actor_avatar_signing_slimmer_protection_fanart_fallback_emby_views_and_library_crud(tmp_path: Path) -> None:
    """Verify: (1) actor avatars are signed & NEVER pruned by MediaSlimmer; (2) empty poster falls back to fanart
    & .jpg -> .webp fallback serves HTTP 200; (3) Emby list_views classifies NSFW vs mainstream + memory_only dedup;
    (4) Library edit & safe delete never touch disk files or user favorites."""
    import httpx
    import json
    import time
    from PIL import Image
    from server.providers.emby_jellyfin import EmbyJellyfinProvider

    settings = _make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        hdrs = _login_admin(client)
        ctx = app.state.ctx

        # Prepare local files: 1 actor avatar, 1 fanart-only item (empty poster_path!), 1 webp-only item whose DB points to .jpg
        res_dir = settings.assets_dir / "resources"
        (res_dir / "aa").mkdir(parents=True, exist_ok=True)
        (res_dir / "bb").mkdir(parents=True, exist_ok=True)
        (res_dir / "cc").mkdir(parents=True, exist_ok=True)
        av_jpg = res_dir / "aa" / "actor_av.jpg"
        fan_jpg = res_dir / "bb" / "fanart_only.jpg"
        webp_only = res_dir / "cc" / "already_webp.webp"
        Image.new("RGB", (600, 600), (220, 110, 140)).save(av_jpg, format="JPEG", quality=95)
        Image.new("RGB", (1200, 800), (90, 150, 210)).save(fan_jpg, format="JPEG", quality=95)
        Image.new("RGB", (800, 1100), (120, 190, 100)).save(webp_only, format="WEBP", quality=85)

        media_dir = tmp_path / "disk_movies"
        media_dir.mkdir()
        real_vid = media_dir / "SSIS-900.mp4"
        real_vid.write_bytes(b"KEEP-THIS-VIDEO-ON-DISK")

        # Create library via API
        r_lib = client.post(
            "/api/v1/libraries",
            json={"library_key": "lib-local-test", "name": "旧名字库", "provider": "local", "root_path": str(media_dir)},
            headers=hdrs,
        )
        assert r_lib.status_code == 200

        now = "2026-12-10T00:00:00Z"
        with ctx.db.catalog_db() as cconn:
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, poster_path, fanart_path, created_at, updated_at) "
                "VALUES('SSIS-900', 'SSIS-900', '只有横图的片', '', ?, ?, ?)",
                (str(fan_jpg).replace("\\", "/"), now, now),
            )
            iid1 = int(cconn.execute("SELECT id FROM catalog_items WHERE canonical_key='SSIS-900'").fetchone()["id"])
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, poster_path, fanart_path, created_at, updated_at) "
                "VALUES('IPZZ-901', 'IPZZ-901', '已转WebP的片', ?, '', ?, ?)",
                (str(webp_only.with_suffix(".jpg")).replace("\\", "/"), now, now),
            )
            iid2 = int(cconn.execute("SELECT id FROM catalog_items WHERE canonical_key='IPZZ-901'").fetchone()["id"])
            cconn.execute(
                "INSERT INTO catalog_sources(item_id, provider, external_id, library_key, file_path, is_online, created_at, updated_at) "
                "VALUES(?, 'local', ?, 'lib-local-test', ?, 1, ?, ?)",
                (iid1, str(real_vid).replace("\\", "/"), str(real_vid).replace("\\", "/"), now, now),
            )
            cconn.execute(
                "INSERT INTO actors(canonical_name, gender, avatar_path, updated_at) VALUES('桃乃木かな', 'female', ?, ?)",
                (str(av_jpg).replace("\\", "/"), now),
            )
            aid = int(cconn.execute("SELECT id FROM actors WHERE canonical_name='桃乃木かな'").fetchone()["id"])
            cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?)", (iid1, aid))

        # 1. Verify fanart-only item gets a non-empty signed poster & thumb auto-crops to portrait (h > w); .jpg->.webp renders 200!
        cat_list = client.get("/api/v1/catalog/items", headers=hdrs).json()["items"]
        by_ck = {x["canonical_key"]: x for x in cat_list}
        assert by_ck["SSIS-900"]["poster"], "Empty poster_path MUST fall back to fanart_path!"
        r_fan_thumb = client.get(by_ck["SSIS-900"]["poster"])
        assert r_fan_thumb.status_code == 200
        import io
        with Image.open(io.BytesIO(r_fan_thumb.content)) as im_t:
            assert im_t.height > im_t.width, f"Fanart fallback thumb must be cropped portrait, got {im_t.size}"
        assert client.get(by_ck["IPZZ-901"]["poster"]).status_code == 200
        det2 = client.get("/api/v1/catalog/items/IPZZ-901", headers=hdrs).json()
        assert client.get(det2["poster"]).status_code == 200

        # 2. Verify actor avatar is signed (NEVER raw disk path) & serves HTTP 200 across list / detail / cast!
        actors_res = client.get("/api/v1/actors", headers=hdrs).json()["items"]
        assert actors_res[0]["avatar"].startswith("/api/v1/media/asset?")
        assert client.get(actors_res[0]["avatar"]).status_code == 200
        adet = client.get(f"/api/v1/actors/{aid}", headers=hdrs).json()
        assert adet["avatar"].startswith("/api/v1/media/asset?")
        cast_res = client.get("/api/v1/catalog/items/SSIS-900/cast", headers=hdrs).json()["items"]
        assert cast_res[0]["avatar"].startswith("/api/v1/media/asset?")

        # 3. Verify MediaSlimmer PROTECTS actor avatar (transcodes to WebP, NEVER deletes it!)
        assert client.post("/api/v1/storage/slim/start", headers=hdrs).status_code == 200
        for _ in range(80):
            p = client.get("/api/v1/storage/slim/progress", headers=hdrs).json()["progress"]
            if not p["running"]:
                break
            time.sleep(0.05)
        assert av_jpg.with_suffix(".webp").is_file(), "MediaSlimmer MUST keep & convert actor avatar!"
        adet_after = client.get(f"/api/v1/actors/{aid}", headers=hdrs).json()
        assert client.get(adet_after["avatar"]).status_code == 200

        # 4. Verify Emby list_views NSFW classification & memory_only hybrid sync (zero dupes, zero mainstream movies!)
        def _mock_emby(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/System/Info/Public"):
                return httpx.Response(200, json={"Id": "migration-server"})
            if path.endswith("/Users"):
                return httpx.Response(200, json=[{"Id": "u1", "Name": "owner"}])
            if path.endswith("/Views"):
                return httpx.Response(200, json={"Items": [
                    {"Id": "v-movies", "Name": "欧美正经电影", "CollectionType": "movies", "ChildCount": 1},
                    {"Id": "v-tv", "Name": "美剧", "CollectionType": "tvshows", "ChildCount": 1},
                    {"Id": "v-jav", "Name": "旧JAV", "CollectionType": "movies", "ChildCount": 1},
                ]})
            if path.endswith("/Items"):
                pid = request.url.params.get("ParentId")
                lim = request.url.params.get("Limit")
                if lim == "0":
                    cnt_map = {"v-movies": 500, "v-tv": 80, "v-jav": 3210}
                    return httpx.Response(200, json={"TotalRecordCount": cnt_map.get(pid, 0), "Items": []})
                assert pid == "v-jav", f"Must ONLY query selected view, got ParentId={pid}"
                return httpx.Response(200, json={"TotalRecordCount": 2, "Items": [
                    {
                        "Id": "e1", "Name": "SSIS-900", "Path": "/old_emby/SSIS-900.mp4",
                        "Overview": "Emby 补充简介", "Studios": [{"Name": "S1"}],
                        "RunTimeTicks": 7200 * 10_000_000,
                        "UserData": {"IsFavorite": True, "Played": True, "PlayCount": 3, "PlaybackPositionTicks": 1800 * 10_000_000, "Rating": 9.0},
                    },
                    {
                        "Id": "e2", "Name": "Inception (2010)", "Path": "/old_emby/Inception.mp4",
                        "UserData": {"IsFavorite": True},
                    },
                ]})
            return httpx.Response(404)

        emby_p = EmbyJellyfinProvider(ctx.db, ctx.proxy_router, ctx.path_mapper, transport=httpx.MockTransport(_mock_emby))
        vinfo = emby_p.list_views(base_url="http://emby.local:8096", api_key="k1")
        assert (vinfo["selected_server_id"], vinfo["selected_user_id"]) == ("migration-server", "u1")
        vmap = {v["id"]: v for v in vinfo["views"]}
        assert vmap["v-jav"]["suggested_nsfw"] is True
        assert vmap["v-jav"]["item_count"] == 3210
        assert vmap["v-movies"]["suggested_nsfw"] is False
        assert vmap["v-movies"]["item_count"] == 500
        assert vmap["v-tv"]["suggested_nsfw"] is False

        mres = emby_p.sync_library(
            library_key="",
            base_url="http://emby.local:8096",
            api_key="k1",
            selected_view_ids=["v-jav"],
            sync_mode="memory_only",
            only_jav_pattern=True,
        )
        assert mres["matched_existing"] == 1
        assert mres["metadata_enriched"] == 1
        assert mres["filtered_non_jav"] == 1
        assert mres["favorites_imported"] == 1
        assert mres["history_imported"] == 1
        assert mres["ratings_imported"] == 1
        # Zero duplicate Emby sources created, AND missing plot/studio backfilled non-destructively!
        with ctx.db.catalog_db() as cconn:
            assert cconn.execute("SELECT COUNT(*) FROM catalog_sources WHERE provider='emby'").fetchone()[0] == 0
            rr = cconn.execute("SELECT plot, studio FROM catalog_items WHERE canonical_key='SSIS-900'").fetchone()
            assert rr["plot"] == "Emby 补充简介" and rr["studio"] == "S1"

        # 5. Verify Library Edit (rename) + Safe Delete (removes record, NEVER deletes disk video OR user favorites!)
        r_upd = client.put("/api/v1/libraries/lib-local-test", json={"name": "改名后的本地媒体库"}, headers=hdrs)
        assert r_upd.status_code == 200 and r_upd.json()["name"] == "改名后的本地媒体库"
        r_del = client.delete("/api/v1/libraries/lib-local-test?remove_orphan_items=true", headers=hdrs)
        assert r_del.status_code == 200
        ddata = r_del.json()
        assert ddata["removed_sources"] == 1
        assert ddata["removed_orphan_items"] == 1
        assert ddata["disk_untouched"] is True
        assert real_vid.is_file()  # Disk file 100% untouched!
        with ctx.db.user_db() as uconn:
            assert uconn.execute("SELECT COUNT(*) FROM favorites WHERE canonical_key='SSIS-900'").fetchone()[0] == 1


def test_custom_emby_style_folder_and_rule_media_libraries(tmp_path: Path) -> None:
    """Verify 4-layer model: Resource Libraries + Emby-style strict folder-bound Media Libraries + rule-based Media Libraries."""
    root = tmp_path / "media_pool"
    giga_dir = root / "GIGA"
    giga2_dir = root / "GIGA2"
    other_dir = root / "OTHER"
    (root / "behind the scenes").mkdir(parents=True)
    for d in (giga_dir, giga2_dir, other_dir):
        d.mkdir(parents=True)
    f_giga = giga_dir / "GIGP-001.mp4"
    f_giga2 = giga2_dir / "GIGP-002.mp4"
    f_other = other_dir / "SSIS-501-UC.mp4"
    for f in (f_giga, f_giga2, f_other):
        f.write_bytes(b"VID")

    settings = _make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        hdrs = _login_admin(client)

        # 1. Inspect subfolders ignores `behind the scenes` and returns GIGA / GIGA2 / OTHER
        r_sub = client.post("/api/v1/libraries/inspect-subfolders", json={"root_path": str(root)}, headers=hdrs)
        assert r_sub.status_code == 200, r_sub.text
        sub_names = [x["name"] for x in r_sub.json()["subfolders"]]
        assert sub_names == ["GIGA", "GIGA2", "OTHER"]

        # 2. Register ONE pure Resource Library (show_as_media_library=False) covering the whole root
        assert client.post(
            "/api/v1/libraries",
            json={
                "library_key": "res-root",
                "name": "底层总资源盘",
                "provider": "local",
                "root_path": str(root),
                "config": {"show_as_media_library": False},
            },
            headers=hdrs,
        ).status_code == 200
        assert client.post("/api/v1/libraries/res-root/scan", headers=hdrs).status_code == 200

        # Pure resource library appears in role=resource, hidden from role=media
        assert len(client.get("/api/v1/libraries?role=media", headers=hdrs).json()["items"]) == 0
        assert len(client.get("/api/v1/libraries?role=resource", headers=hdrs).json()["items"]) == 1

        # 3. Create strict Emby-style folder-bound Media Library (ONLY `/GIGA`, MUST NOT leak `/GIGA2` or `/OTHER`!)
        r_v1 = client.post(
            "/api/v1/libraries",
            json={
                "library_key": "vlib-giga-only",
                "name": "GIGA 专属媒体库",
                "provider": "virtual",
                "config": {"folder_prefixes": [str(giga_dir)]},
            },
            headers=hdrs,
        )
        assert r_v1.status_code == 200, r_v1.text

        # 4. Create rule-based Media Library (cracked/UC version tag across resource pool)
        r_v2 = client.post(
            "/api/v1/libraries",
            json={
                "library_key": "vlib-cracked",
                "name": "破解专区",
                "provider": "virtual",
                "config": {"source_library_keys": ["res-root"], "rules": {"version_tags": ["破解"]}},
            },
            headers=hdrs,
        )
        assert r_v2.status_code == 200, r_v2.text

        # Verify real-time item_count & query filtering!
        media_libs = {x["library_key"]: x for x in client.get("/api/v1/libraries?role=media", headers=hdrs).json()["items"]}
        assert media_libs["vlib-giga-only"]["item_count"] == 1
        assert media_libs["vlib-cracked"]["item_count"] == 1

        giga_items = client.get("/api/v1/catalog/items?library_key=vlib-giga-only", headers=hdrs).json()["items"]
        assert [x["canonical_key"] for x in giga_items] == ["GIGP-001"]

        cracked_items = client.get("/api/v1/catalog/items?library_key=vlib-cracked", headers=hdrs).json()["items"]
        assert [x["canonical_key"] for x in cracked_items] == ["SSIS-501"]








