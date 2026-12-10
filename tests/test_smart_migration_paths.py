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
    assert client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AdminPassword1!"}).status_code == 200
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
        assert final_prog["phase"] == "done"
        assert final_prog["percent"] == 100
        assert final_prog["result"]["catalog_items"] == 1
        assert final_prog["result"]["media_path_summary"]["direct"] == 1

