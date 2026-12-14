"""Regression suite for Dual-Version Danmaku migration, version ownership & multi-entry consistency."""

from __future__ import annotations

from contextlib import closing
import runpy
import secrets
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings


@pytest.fixture()
def client(tmp_path: Path):
    settings = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret=secrets.token_hex(32),
        cookie_secure=False,
        discovery_enabled=False,
        watchdog_interval_sec=3600,
        sandbox_mode=True,
    )
    api = TestClient(create_app(settings))
    try:
        yield api
    finally:
        api.close()


def login_admin(client: TestClient) -> dict[str, str]:
    data = {"username": "admin", "password": secrets.token_urlsafe(20)}
    setup = client.post("/api/v1/auth/setup", json=data)
    assert setup.status_code in (200, 409)
    res = client.post("/api/v1/auth/login", json={**data, "device_name": "admin", "device_type": "desktop"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['bearer_token']}"}


def test_dual_version_migration_full_incremental_and_unassigned_isolation(client: TestClient, tmp_path: Path):
    """Same film, two versions (f1 & f2) at identical second & text + unassigned empty key:
    full + 2x incremental must preserve all records with zero swallow and zero duplicates."""
    admin = login_admin(client)
    ctx = client.app.state.ctx

    legacy_dir = runpy.run_path("tests/test_migration_v3_and_golden.py")["_build_synthetic_legacy_dir"](tmp_path / "legacy-ro")
    con = sqlite3.connect(legacy_dir / "user.db")
    # Duplicate id=1 onto version f2 at exact same t_ms & body, PLUS add an unassigned empty-file_key legacy record
    con.execute("INSERT INTO annotations SELECT id+1, metadata_id, 'f2', t_ms, body, created_at FROM annotations WHERE id=1")
    con.execute("INSERT INTO annotations SELECT id+2, metadata_id, '', 90000, '老版本无版本标识弹幕', created_at FROM annotations WHERE id=1")
    con.commit()
    con.close()

    # 1. Run full migration + 2x incremental retries
    for action in ("run", "incremental", "incremental"):
        resp = client.post(f"/api/v1/migration/{action}", json={"legacy_dir": str(legacy_dir)}, headers=admin)
        assert resp.status_code == 200, resp.text
        with ctx.db.user_db() as uconn:
            rows = sorted(
                (str(r["file_key"]), int(r["t_ms"]), str(r["body"]))
                for r in uconn.execute("SELECT file_key, t_ms, body FROM annotations")
            )
            assert len(rows) == 3, f"after {action}: expected 3 rows, got {rows}"
            assert ("f1", 45000, rows[1][2]) in rows
            assert ("f2", 45000, rows[1][2]) in rows
            assert ("", 90000, "老版本无版本标识弹幕") in rows


def test_annotation_api_version_validation_dual_fields_and_manual_assign(client: TestClient):
    """Verify dual-field compat, conflict 400, cross-item file_key 400, isolated unassigned_items & manual PATCH assign."""
    admin = login_admin(client)
    ctx = client.app.state.ctx

    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('DUAL-001','DUAL-001','Dual Film','jav','2026-12-14','2026-12-14'),"
            "('OTHER-002','OTHER-002','Other Film','jav','2026-12-14','2026-12-14')"
        )
        iid1 = int(cconn.execute("SELECT id FROM catalog_items WHERE canonical_key='DUAL-001'").fetchone()[0])
        iid2 = int(cconn.execute("SELECT id FROM catalog_items WHERE canonical_key='OTHER-002'").fetchone()[0])
        cconn.execute(
            "INSERT INTO catalog_sources(item_id, provider, library_key, file_path, file_size, version_tags_json, created_at, updated_at) "
            "VALUES(?, 'local', 'lib-1', '/media/DUAL-001-4k.mp4', 4000, '[\"4K\",\"破解\"]', '2026-12-14', '2026-12-14'),"
            "(?, 'local', 'lib-1', '/media/DUAL-001-1080p.mp4', 2000, '[\"1080P\"]', '2026-12-14', '2026-12-14'),"
            "(?, 'local', 'lib-1', '/media/OTHER-002.mp4', 1500, '[\"1080P\"]', '2026-12-14', '2026-12-14')",
            (iid1, iid1, iid2),
        )
        sids1 = [int(r[0]) for r in cconn.execute("SELECT id FROM catalog_sources WHERE item_id=? ORDER BY id ASC", (iid1,))]
        sid_other = int(cconn.execute("SELECT id FROM catalog_sources WHERE item_id=?", (iid2,)).fetchone()[0])
    fk1, fk2, fk_other = f"f{sids1[0]}", f"f{sids1[1]}", f"f{sid_other}"

    # 1. Create same-second same-text annotations on BOTH versions (one via Web text/time_sec, one via body/t)
    r1 = client.post(
        f"/api/user/annotations/{iid1}",
        json={"text": "同一秒精彩画面", "time_sec": 45, "file_key": fk1},
        headers=admin,
    )
    assert r1.status_code == 200, r1.text
    j1 = r1.json()
    assert j1["file_key"] == fk1 and j1["version_status"] == "matched" and j1["t_ms"] == 45000 and j1["text"] == "同一秒精彩画面"

    r2 = client.post(
        f"/api/user/annotations/{iid1}",
        json={"body": "同一秒精彩画面", "t": 45, "file_key": fk2},
        headers=admin,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["file_key"] == fk2 and r2.json()["version_status"] == "matched"

    # 2. Cross-film file_key MUST be rejected with 400!
    r_bad_fk = client.post(
        f"/api/user/annotations/{iid1}",
        json={"body": "串片写入", "t": 12, "file_key": fk_other},
        headers=admin,
    )
    assert r_bad_fk.status_code == 400

    # 3. Conflicting dual fields MUST be rejected with 400!
    r_conflict_txt = client.post(
        f"/api/user/annotations/{iid1}",
        json={"body": "A", "text": "B", "t": 10, "file_key": fk1},
        headers=admin,
    )
    assert r_conflict_txt.status_code == 400
    r_conflict_time = client.post(
        f"/api/user/annotations/{iid1}",
        json={"body": "A", "t": 10, "time_sec": 30, "file_key": fk1},
        headers=admin,
    )
    assert r_conflict_time.status_code == 400

    # 4. Unassigned legacy record stays isolated in unassigned_items and NEVER pollutes fk1 or fk2!
    r_legacy = client.post(
        f"/api/user/annotations/{iid1}",
        json={"body": "未分版本老记录", "t": 88, "file_key": ""},
        headers=admin,
    )
    assert r_legacy.status_code == 200
    legacy_aid = int(r_legacy.json()["id"])
    assert r_legacy.json()["version_status"] == "unassigned"

    q1 = client.get(f"/api/user/annotations/{iid1}", params={"file": fk1}, headers=admin).json()
    assert q1["requested_file_key"] == fk1
    assert len(q1["items"]) == 1 and q1["items"][0]["file_key"] == fk1
    assert len(q1["unassigned_items"]) == 1 and q1["unassigned_items"][0]["id"] == legacy_aid

    q2 = client.get(f"/api/user/annotations/{iid1}", params={"file": fk2}, headers=admin).json()
    assert q2["requested_file_key"] == fk2
    assert len(q2["items"]) == 1 and q2["items"][0]["file_key"] == fk2

    # 5. Explicit manual assignment moves legacy record into fk2 while rejecting foreign fk_other
    bad_assign = client.patch(
        f"/api/user/annotations/{iid1}/{legacy_aid}",
        json={"file_key": fk_other},
        headers=admin,
    )
    assert bad_assign.status_code == 400

    ok_assign = client.patch(
        f"/api/user/annotations/{iid1}/{legacy_aid}",
        json={"file_key": fk2},
        headers=admin,
    )
    assert ok_assign.status_code == 200 and ok_assign.json()["file_key"] == fk2 and ok_assign.json()["version_status"] == "matched"

    q2_after = client.get(f"/api/user/annotations/{iid1}", params={"file": fk2}, headers=admin).json()
    assert len(q2_after["items"]) == 2 and len(q2_after["unassigned_items"]) == 0

    # 6. Global list_all_annotations carries file_key, file_label & version_status for MinePage!
    all_res = client.get("/api/user/annotations", headers=admin).json()
    assert len(all_res["items"]) == 3
    assert all(it.get("file_key") in (fk1, fk2) and it.get("file_label") and it.get("version_status") == "matched" for it in all_res["items"])

    for route in (f"/api/user/annotations/{iid1}", "/api/v1/annotations/DUAL-001"):
        assert client.get(route, params={"file": fk_other}, headers=admin).status_code == 400
        assert client.post(route, json={"body": "x", "t": 3, "t_ms": 3100}, headers=admin).status_code == 400
        assert client.post(route, json={"text": "x", "file_key": fk_other}, headers=admin).status_code == 400
        assert client.post(route, json={"text": "x", "t": "nan"}, headers=admin).status_code == 400
        assert client.get(route, params={"file": str(sids1[0])}, headers=admin).json()["requested_file_key"] == fk1

    # One item spans two libraries. A second user cannot select or name the hidden source.
    with ctx.db.catalog_db() as cconn:
        cconn.execute("UPDATE catalog_sources SET library_key='hidden' WHERE id=?", (sids1[1],))
    auth = {"username": "limited", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**auth, "allowed_library_ids": ["lib-1"]}, headers=admin).is_success
    login = client.post("/api/v1/auth/login", json=auth).json()
    limited = {"Authorization": "Bearer " + login["bearer_token"]}
    route = f"/api/user/annotations/{iid1}"
    assert client.get(route, headers=limited).json()["items"] == []
    assert client.patch(f"{route}/{legacy_aid}", json={"file_key": fk1}, headers=limited).status_code == 400
    assert client.post(route, json={"text": "x", "file_key": fk2}, headers=limited).status_code == 400
    assert client.get(route, params={"file": fk2}, headers=limited).status_code == 400
    assert client.post(route, json={"text": "own", "file_key": fk1}, headers=limited).is_success
    assert len(client.get("/api/v1/annotations", headers=limited).json()["items"]) == 1


def _two_versions(tmp_path: Path) -> Path:
    legacy = runpy.run_path("tests/test_migration_v3_and_golden.py")["_build_synthetic_legacy_dir"](tmp_path / "two")
    with closing(sqlite3.connect(legacy / "amane.db")) as db, db:
        db.execute("UPDATE media_files SET id=81 WHERE id=1")
        db.execute("INSERT INTO media_files VALUES(92,101,'/media/local/SSIS-406-B.mp4',8000,7200,'4K','',0,0,1)")
    with closing(sqlite3.connect(legacy / "user.db")) as db, db:
        db.execute("UPDATE stream_choice SET file_key='f92' WHERE metadata_id=101")
        db.execute("UPDATE annotations SET file_key='f81'")
        for idx, key in [(2, "f92"), (3, "f92"), (4, "f1"), (5, "")]:
            db.execute("INSERT INTO annotations SELECT ?,metadata_id,?,t_ms,body,created_at FROM annotations WHERE id=1",
                       (idx, key))
    return legacy


def test_recover_interrupted_import_and_legacy_number_collision(client: TestClient, tmp_path: Path):
    admin = login_admin(client)
    ctx = client.app.state.ctx
    legacy = _two_versions(tmp_path)
    with ctx.db.user_db() as db:
        db.execute("CREATE TRIGGER interrupt_import BEFORE INSERT ON annotations "
                   "WHEN NEW.legacy_file_key='f92' BEGIN SELECT RAISE(ABORT, 'interrupt'); END")
    with pytest.raises(sqlite3.IntegrityError, match="interrupt"):
        ctx.migration.migrate(legacy)
    with ctx.db.user_db() as db:
        assert db.execute("SELECT COUNT(*) FROM annotations").fetchone()[0] == 0
        db.execute("DROP TRIGGER interrupt_import")
        # Simulate an earlier release that brought over only one record.
        db.execute("INSERT INTO annotations(user_id,canonical_key,file_key,t_ms,body,created_at) "
                   "VALUES(1,'SSIS-406','f81',45000,'精彩转折','2026-11-01T00:00:00Z')")
    result = ctx.migration.migrate(legacy, skip_stages={"catalog"})
    assert "catalog" in result["skipped_stages"]
    assert result["reconciliation"]["annotations"] == {"source": 5, "migrated": 4, "skipped": 1, "ghost_retained": 0}
    with ctx.db.catalog_db() as cat:
        sources = dict(cat.execute("SELECT file_path,id FROM catalog_sources"))
        a = "f" + str(sources["/media/local/SSIS-406-UC.mp4"])
        b = "f" + str(sources["/media/local/SSIS-406-B.mp4"])
    assert a == "f1"  # Same number as the unmapped old record, different file.
    route = "/api/v1/annotations/SSIS-406"

    def timeline(key):
        res = client.get(route, params={"file": key}, headers=admin)
        assert res.is_success, res.text
        return res.json()

    assert ctx.media_exp.get_stream_choice("SSIS-406")["file_key"] == b
    for attempt in range(3):
        if attempt:
            report = ctx.migration.migrate(legacy, incremental=True)
            assert report["reconciliation"]["annotations"]["skipped"] == 5
        aa, bb = timeline(a), timeline(b)
        assert [it["legacy_file_key"] for it in aa["items"]] == ["f81"]
        assert [it["legacy_file_key"] for it in bb["items"]] == ["f92", "f92"]
        assert sorted(it["version_status"] for it in aa["unassigned_items"]) == ["unassigned", "unmatched"]
    orphan = next(it for it in aa["unassigned_items"] if it["version_status"] == "unmatched")
    assigned = client.patch(f"{route}/{orphan['id']}", json={"file_key": b}, headers=admin)
    assert assigned.json()["legacy_file_key"] == "f1"
    ctx.migration.migrate(legacy, incremental=True)
    assert len(timeline(b)["items"]) == 3
    assert len(timeline(a)["items"]) == 1

    doc = client.get("/api/v1/backup/export", headers=admin).json()
    assert len({row["source_uid"] for row in doc["annotations"]}) == 5
    for mode, expected in (("replace", 5), ("merge", 0), ("merge", 0)):
        restored = client.post("/api/v1/backup/import", headers=admin,
                               json={**doc, "tables": ["annotations"], "mode": mode})
        assert restored.json()["applied"]["annotations"] == expected
        assert len(timeline(b)["items"]) == 3
        assert len(timeline(a)["unassigned_items"]) == 1
    ctx.migration.migrate(legacy, incremental=True)
    assert len(timeline("")["items"]) == 5


def test_v9_upgrade_keeps_rows_and_pre_upgrade_snapshot(tmp_path: Path):
    from server.db.connection import DatabaseManager
    from server.db.schema import USER_MIGRATIONS

    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate(user_migrations=[m for m in USER_MIGRATIONS if m[0] <= 9])
    with db.user_db() as conn:
        assert "source_uid" not in {r[1] for r in conn.execute("PRAGMA table_info(annotations)")}
        conn.execute("INSERT INTO annotations(user_id,canonical_key,file_key,t_ms,body,created_at) "
                     "VALUES(1,'X','',321,'记得这里','2026-12-01')")
    db.init_and_migrate()
    db.init_and_migrate()
    assert list(db.backups_dir.glob("pre_upgrade_user_v9_*.db"))
    with db.user_db() as conn:
        assert tuple(conn.execute("SELECT body,t_ms,file_key,source_uid FROM annotations").fetchone()) == (
            "记得这里", 321, "", "",
        )
