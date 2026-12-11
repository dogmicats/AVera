"""Regressions for Backend Hardening Batch A, using isolated SQLite databases."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from server.db.canonical_merge import migrate_user_canonical_key
from server.db.connection import DatabaseManager
from server.domains.smart_groups import SmartGroupService
from server.media.streaming import CHUNK_SIZE, _terminate_proc
from server.media.vhash import PerceptualDedupService
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from server.providers.local_dir import LocalDirProvider


@pytest.fixture
def db(tmp_path):
    manager = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    manager.init_and_migrate()
    return manager


@pytest.fixture
def api(tmp_path):
    app = create_app(AveraSettings(
        db_dir=tmp_path / "db", assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins", sandbox_mode=True, sandbox_limit=0,
        signing_secret="batch-a-regression-secret-0123456789", cookie_secure=False,
        watchdog_interval_sec=3600,
    ))
    with TestClient(app) as client:
        credentials = {"username": "admin", "password": "Password123!"}
        assert client.post("/api/v1/auth/setup", json=credentials).status_code == 200
        login = client.post("/api/v1/auth/login", json=credentials)
        assert login.status_code == 200
        yield app.state.ctx, client, {"X-AVera-CSRF": login.json()["csrf_token"]}


def test_fts_upserts_rebuild_and_plot_only_search(api):
    ctx, _, _ = api
    with ctx.db.catalog_db() as conn:
        # Force a gap so accidentally allocated FTS rowids cannot pass.
        conn.execute("INSERT INTO catalog_items(id, canonical_key, created_at, updated_at) VALUES(100, 'gap', '', '')")
        conn.execute("DELETE FROM catalog_items WHERE id = 100")
        for _ in range(5):
            iid = upsert_catalog_item(conn, canonical_key="TEST-101", title="Plain title", plot="quasarneedle")
        row = conn.execute("SELECT rowid, canonical_key FROM catalog_fts").fetchall()
        assert [(r[0], r[1]) for r in row] == [(iid, "TEST-101")]
    assert [f["canonical_key"] for f in ctx.search_curate.search_3d("quasarneedle")["films"]] == ["TEST-101"]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_fts SET rowid = 1")
    ctx.db.init_and_migrate()
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT rowid FROM catalog_fts WHERE catalog_fts MATCH 'quasarneedle'").fetchone()[0] == iid
    assert ctx.db.rebuild_fts() == 1
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT rowid FROM catalog_fts").fetchone()[0] == iid


def test_remux_termination_unblocks_stdout_reader():
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", "import sys,time; sys.stdout.write('ready'); sys.stdout.flush(); time.sleep(60)"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    started = threading.Event()

    def read():
        started.set()
        proc.stdout.read(CHUNK_SIZE)

    assert proc.stdout.peek(1)  # Child has started and holds the pipe open.
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    assert started.wait(5)
    terminator = threading.Thread(target=_terminate_proc, args=(proc,), daemon=True)
    try:
        terminator.start()
        terminator.join(5)
        assert not terminator.is_alive(), "termination deadlocked on BufferedReader.close()"
        reader.join(2)
        assert not reader.is_alive()
        assert proc.poll() is not None and proc.stdout.closed
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
        reader.join(2)
        terminator.join(2)
        proc.stdout.close()


@pytest.mark.parametrize("source_kind", ["cloud", "strm", "extension"])
def test_gif_guard_and_local_preference(api, monkeypatch, source_kind):
    ctx, client, headers = api
    with ctx.db.catalog_db() as conn:
        conn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('guard', 'Guard', 'local', '/cloud', ?, '', '')", (json.dumps({"is_cloud_mount": source_kind == "cloud"}),),
        )
        iid = upsert_catalog_item(conn, canonical_key="TEST-102")
        unsafe = upsert_catalog_source(
            conn, item_id=iid, library_key="guard", provider="strm" if source_kind == "strm" else "local",
            file_path="/cloud/test.strm" if source_kind != "cloud" else "/cloud/test.mp4",
            is_strm=source_kind == "strm",
        )
    def exported(path, *args, **kwargs):
        assert str(path).endswith("safe.mp4")
        return {"filename": "gif_safe.gif"}

    monkeypatch.setattr("server.media.streaming.export_gif_clip", exported)
    monkeypatch.setattr(ctx, "resolve_local_media_path", Path)
    for payload in ({}, {"source_id": unsafe}):
        response = client.post(f"/api/v1/items/{iid}/gif", headers=headers, json=payload)
        assert response.status_code == 400
        assert response.json()["detail"] == "为防网盘触发风控，暂不支持直接对网盘/STRM 源截取 GIF，请选择本地硬盘版本"
    with ctx.db.catalog_db() as conn:
        upsert_catalog_source(conn, item_id=iid, provider="local", library_key="", file_path="/media/safe.mp4")
    assert client.post(f"/api/v1/items/{iid}/gif", headers=headers, json={}).status_code == 200


@pytest.mark.parametrize("via", ["helper", "promotion", "vhash"])
def test_canonical_merge_preserves_user_memory(db, tmp_path, via):
    with db.catalog_db() as conn:
        old = upsert_catalog_item(conn, canonical_key="old-clip")
        new = upsert_catalog_item(conn, canonical_key="TEST-103")
        sa = upsert_catalog_source(conn, item_id=new, provider="local", library_key="", file_path="a.mp4")
        sb = upsert_catalog_source(conn, item_id=old, provider="local", library_key="", file_path="b.mp4")
        candidate = conn.execute(
            "INSERT INTO duplicate_candidates(source_a_id, source_b_id, item_a_id, item_b_id, created_at, updated_at) "
            "VALUES(?,?,?,?, '', '')", (sa, sb, new, old),
        ).lastrowid
    with db.user_db() as conn:
        for ck, position, score, date in [("old-clip", 900, 9, "2026-12-01"), ("TEST-103", 10, 3, "2026-12-02")]:
            conn.execute("INSERT INTO history(canonical_key, position, finished, plays, played_at) VALUES(?,?,?,2,?)", (ck, position, int(position == 900), date))
            conn.execute("INSERT INTO user_ratings(canonical_key, score, updated_at) VALUES(?,?,?)", (ck, score, date))
            conn.execute("INSERT INTO still_likes(canonical_key, url, created_at) VALUES(?,?,?)", (ck, ck + ".jpg", date))
        # Optional/legacy table names must migrate as well as the current still_likes.
        conn.execute("CREATE TABLE liked_stills(canonical_key TEXT, url TEXT, PRIMARY KEY(canonical_key, url))")
        conn.execute("INSERT INTO liked_stills VALUES('old-clip', 'liked.jpg')")
    if via == "promotion":
        SmartGroupService(db).promote_item_to_number("old-clip", "TEST-103")
    elif via == "vhash":
        PerceptualDedupService(db, tmp_path).resolve_candidate(candidate, action="merge_fold", keep_side="a")
    else:
        migrate_user_canonical_key(db, "old-clip", "TEST-103")
        migrate_user_canonical_key(db, "old-clip", "TEST-103")  # Idempotent plays merge.
    with db.user_db() as conn:
        history = conn.execute("SELECT * FROM history WHERE canonical_key = 'TEST-103'").fetchone()
        assert (history["position"], history["finished"], history["plays"], history["played_at"]) == (900, 1, 4, "2026-12-02")
        assert conn.execute("SELECT score FROM user_ratings").fetchone()[0] == 9
        assert conn.execute("SELECT COUNT(*) FROM still_likes WHERE canonical_key = 'TEST-103'").fetchone()[0] == 2
        assert conn.execute("SELECT canonical_key FROM liked_stills").fetchone()[0] == "TEST-103"
        for table in ("history", "user_ratings", "still_likes", "liked_stills"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE canonical_key = 'old-clip'").fetchone()[0] == 0


def test_scan_disk_io_occurs_outside_catalog_context(db, tmp_path, monkeypatch):
    from server.providers import local_dir

    media = tmp_path / "media"
    media.mkdir()
    for name in ("SSIS-104.mp4", "SSIS-105.mp4"):
        (media / name).write_bytes(b"test")
    active = 0
    catalog_db = db.catalog_db

    @contextmanager
    def tracked():
        nonlocal active
        with catalog_db() as conn:
            active += 1
            try:
                yield conn
            finally:
                active -= 1

    def guard(fn):
        def checked(*args, **kwargs):
            assert active == 0, "filesystem I/O inside catalog transaction"
            return fn(*args, **kwargs)
        return checked

    monkeypatch.setattr(db, "catalog_db", tracked)
    for name in ("probe_path", "compute_oshash", "parse_sidecar_social_meta", "_scan_dir_once", "probe_video_meta"):
        monkeypatch.setattr(local_dir, name, guard(getattr(local_dir, name)))
    result = LocalDirProvider(db).scan_library("scan", media, limit=0)
    assert result["scanned"] == result["items_upserted"] == 2
