"""Manual per-version deletion for multi-version works (record-only & same-volume recycle file)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from server.db.connection import utc_now_iso
from server.providers.base import upsert_catalog_item, upsert_catalog_source


def _make_client(tmp_path: Path) -> TestClient:
    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="item-source-remove-test-secret",
        cookie_secure=False,
        trusted_proxies=["127.0.0.1", "::1", "testclient"],
        watchdog_interval_sec=3600.0,
        discovery_enabled=False,
        sandbox_mode=True,
        sandbox_limit=100,
        admin_password_init="AdminPass123!",
    )
    return TestClient(create_app(cfg))


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['bearer_token']}"}


def _admin_headers(client: TestClient) -> dict[str, str]:
    return _login(client, "admin", "AdminPass123!")


def _seed_versions(
    client: TestClient,
    tmp_path: Path,
    *,
    library_key: str = "lib1",
    read_only: bool = False,
) -> dict[str, Any]:
    ctx = client.app.state.ctx
    lib_dir = tmp_path / "library"
    lib_dir.mkdir(exist_ok=True)
    hi = lib_dir / "SSIS-406-UC-1080P.mp4"
    lo = lib_dir / "SSIS-406-720P.mp4"
    hi.write_bytes(b"H" * 4000)
    lo.write_bytes(b"L" * 2000)
    now = utc_now_iso()

    with ctx.db.catalog_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO libraries("
            "library_key, name, provider, root_path, read_only, writeback_enabled, "
            "config_json, created_at, updated_at"
            ") VALUES(?,?,?,?,?,?,?,?,?)",
            (library_key, "Test Library", "local", str(lib_dir), 1 if read_only else 0, 1, "{}", now, now),
        )
        item_id = upsert_catalog_item(
            conn,
            canonical_key="SSIS-406",
            title="Multi Version Demo",
            tags=["剧情"],
        )
        hi_sid = upsert_catalog_source(
            conn,
            item_id=item_id,
            provider="local",
            library_key=library_key,
            file_path=str(hi),
            file_size=len(hi.read_bytes()),
            version_tags=["破解", "中字", "1080P"],
        )
        lo_sid = upsert_catalog_source(
            conn,
            item_id=item_id,
            provider="local",
            library_key=library_key,
            file_path=str(lo),
            file_size=len(lo.read_bytes()),
            version_tags=["720P"],
        )

    with ctx.db.user_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO stream_choice(user_id, canonical_key, file_key, updated_at) "
            "VALUES(1, 'SSIS-406', ?, ?)",
            (f"f{lo_sid}", now),
        )

    return {
        "ctx": ctx,
        "item_id": item_id,
        "hi_sid": hi_sid,
        "lo_sid": lo_sid,
        "hi_path": hi,
        "lo_path": lo,
        "library_key": library_key,
    }


def test_remove_source_permissions_confirmation_and_missing_item(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    admin_hdr = _admin_headers(client)
    seed = _seed_versions(client, tmp_path)
    item_id, lo_sid = seed["item_id"], seed["lo_sid"]

    # Create a viewer account -> non-admin gets 403
    created = client.post(
        "/api/v1/users",
        json={"username": "viewer", "password": "ViewerPass123!"},
        headers=admin_hdr,
    )
    assert created.status_code == 200, created.text
    viewer_hdr = _login(client, "viewer", "ViewerPass123!")

    url = f"/api/v1/items/{item_id}/sources/{lo_sid}/remove"
    r_viewer = client.post(url, json={"mode": "record_only", "confirmed": True}, headers=viewer_hdr)
    assert r_viewer.status_code == 403, r_viewer.text

    # Missing explicit confirmation -> 400
    r_unconfirmed = client.post(url, json={"mode": "record_only", "confirmed": False}, headers=admin_hdr)
    assert r_unconfirmed.status_code == 400, r_unconfirmed.text

    # Wrong item_id -> 404
    wrong_url = f"/api/v1/items/{item_id + 9999}/sources/{lo_sid}/remove"
    r_wrong = client.post(wrong_url, json={"mode": "record_only", "confirmed": True}, headers=admin_hdr)
    assert r_wrong.status_code == 404, r_wrong.text

    # Nothing was removed by the rejected requests
    with seed["ctx"].db.catalog_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM catalog_sources").fetchone()[0] == 2


def test_record_only_removes_selected_version_and_preserves_work_and_file(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    admin_hdr = _admin_headers(client)
    seed = _seed_versions(client, tmp_path)
    item_id, lo_sid, hi_sid = seed["item_id"], seed["lo_sid"], seed["hi_sid"]
    ctx = seed["ctx"]

    url = f"/api/v1/items/{item_id}/sources/{lo_sid}/remove"
    res = client.post(url, json={"mode": "record_only", "confirmed": True}, headers=admin_hdr)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["mode"] == "record_only"
    assert body["removed"] is True
    assert body["remaining_sources"] == 1
    assert body["original_path"] == str(seed["lo_path"])
    assert body["file_untouched"] is True

    # Physical files untouched
    assert seed["lo_path"].is_file() and seed["lo_path"].read_bytes() == b"L" * 2000
    assert seed["hi_path"].is_file() and seed["hi_path"].read_bytes() == b"H" * 4000

    # Only chosen source removed; remaining version & work archive preserved
    with ctx.db.catalog_db() as conn:
        src_ids = [r[0] for r in conn.execute("SELECT id FROM catalog_sources WHERE item_id = ?", (item_id,))]
        assert src_ids == [hi_sid]
        item_row = conn.execute("SELECT title, tags_json FROM catalog_items WHERE id = ?", (item_id,)).fetchone()
        assert item_row is not None
        assert item_row["title"] == "Multi Version Demo"
        assert json.loads(item_row["tags_json"]) == ["剧情"]

    # Stale stream_choice pointing at removed source is cleared
    with ctx.db.user_db() as conn:
        row = conn.execute(
            "SELECT file_key FROM stream_choice WHERE canonical_key = 'SSIS-406' AND file_key = ?",
            (f"f{lo_sid}",),
        ).fetchone()
        assert row is None


def test_recycle_file_moves_to_recycle_bin_and_restore_reattaches_source(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    admin_hdr = _admin_headers(client)
    seed = _seed_versions(client, tmp_path)
    item_id, lo_sid = seed["item_id"], seed["lo_sid"]
    ctx = seed["ctx"]

    url = f"/api/v1/items/{item_id}/sources/{lo_sid}/remove"
    res = client.post(url, json={"mode": "recycle_file", "confirmed": True}, headers=admin_hdr)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["mode"] == "recycle_file"
    assert body["removed"] is True
    assert body["remaining_sources"] == 1
    recycle_id = int(body["recycle_id"])
    assert ".avera_recycle" in body["recycled_path"]

    # File moved into same-volume recycle bin; source row deleted; work remains
    assert not seed["lo_path"].exists()
    assert Path(body["recycled_path"]).is_file()
    assert seed["hi_path"].is_file()
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM catalog_sources WHERE item_id = ?", (item_id,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM catalog_items WHERE id = ?", (item_id,)).fetchone()[0] == 1

    # Restore restores both the file on disk AND re-attaches the catalog_sources row
    restored = client.post(f"/api/v1/quality/recycle-bin/{recycle_id}/restore", headers=admin_hdr)
    assert restored.status_code == 200, restored.text
    assert restored.json()["ok"] is True
    assert seed["lo_path"].is_file()
    assert seed["lo_path"].read_bytes() == b"L" * 2000

    with ctx.db.catalog_db() as conn:
        rows = conn.execute(
            "SELECT * FROM catalog_sources WHERE item_id = ? AND file_path = ?",
            (item_id, str(seed["lo_path"])),
        ).fetchall()
        assert len(rows) == 1
        row = rows[0]
        assert row["library_key"] == seed["library_key"]
        assert row["provider"] == "local"
        assert row["is_online"] == 1
        assert row["file_size"] == 2000
        assert "720P" in json.loads(row["version_tags_json"])
        assert conn.execute("SELECT COUNT(*) FROM catalog_sources WHERE item_id = ?", (item_id,)).fetchone()[0] == 2


def test_recycle_file_on_read_only_library_leaves_file_and_row_untouched(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    admin_hdr = _admin_headers(client)
    seed = _seed_versions(client, tmp_path, read_only=True)
    item_id, lo_sid = seed["item_id"], seed["lo_sid"]
    ctx = seed["ctx"]

    url = f"/api/v1/items/{item_id}/sources/{lo_sid}/remove"
    res = client.post(url, json={"mode": "recycle_file", "confirmed": True}, headers=admin_hdr)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is False
    assert body["read_only_blocked"] is True
    assert body["removed"] is False
    assert body["mode"] == "recycle_file"

    assert seed["lo_path"].is_file() and seed["lo_path"].read_bytes() == b"L" * 2000
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM catalog_sources WHERE item_id = ?", (item_id,)).fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM recycle_bin_records").fetchone()[0] == 0
