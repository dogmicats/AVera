"""Real-world backend resilience tests: SQLite concurrency, real FFmpeg streaming/remux, dirty files & SIGKILL recovery."""

from __future__ import annotations

import shutil
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from server.db.connection import utc_now_iso
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from tests.conftest import make_isolated_settings


def _make_real_video(dst: Path, *, duration_sec: int = 2) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"testsrc=duration={duration_sec}:size=320x240:rate=15",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration_sec}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
        str(dst),
    ]
    subprocess.run(cmd, check=True, timeout=30)


@pytest.mark.resilience
def test_sqlite_wal_concurrent_writes_auth_and_hot_backup(isolated_app, tmp_path: Path):
    """8-thread concurrent workload: auth reads, favorite/history writes, catalog scans, and hot backup."""
    client, ctx = isolated_app
    r = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AdminPassword!123"})
    assert r.status_code == 200
    r_login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPassword!123"})
    assert r_login.status_code == 200
    hdr = {"Authorization": f"Bearer {r_login.json()['bearer_token']}"}

    media_dir = tmp_path / "media"
    media_dir.mkdir()
    (media_dir / "CONC-001.mp4").write_bytes(b"0" * 4096)
    now = utc_now_iso()
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('conc_lib', 'Concurrent', 'local', ?, '{}', ?, ?)",
            (str(media_dir), now, now),
        )
        iid = upsert_catalog_item(cconn, canonical_key="CONC-001", number="CONC-001", title="Concurrent Test")
        upsert_catalog_source(
            cconn, item_id=iid, provider="local", library_key="conc_lib",
            file_path=str(media_dir / "CONC-001.mp4"), is_online=True,
        )

    errors: list[str] = []

    def worker(idx: int):
        try:
            for step in range(8):
                if idx % 4 == 0:
                    resp = client.get("/api/v1/catalog/items", headers=hdr)
                    assert resp.status_code == 200
                elif idx % 4 == 1:
                    if step % 2 == 0:
                        resp = client.put("/api/v1/user/favorites/CONC-001", headers=hdr)
                    else:
                        resp = client.delete("/api/v1/user/favorites/CONC-001", headers=hdr)
                    assert resp.status_code in (200, 201)
                elif idx % 4 == 2:
                    resp = client.post(
                        "/api/v1/user/history",
                        headers=hdr,
                        json={"canonical_key": "CONC-001", "position": float(step * 10), "duration": 120.0},
                    )
                    assert resp.status_code in (200, 201)
                else:
                    ctx.backup.export_portable(user_id=1)
        except Exception as exc:
            errors.append(f"worker-{idx}: {type(exc).__name__}: {exc}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(worker, i) for i in range(8)]
        for f in futs:
            f.result()

    assert not errors, f"Concurrency errors observed: {errors}"
    with ctx.db.user_db() as uconn:
        assert uconn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    with ctx.db.catalog_db() as cconn:
        assert cconn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.mark.resilience
def test_real_ffmpeg_dual_range_mp4_and_mkv_remux_and_dirty_files(isolated_app, tmp_path: Path):
    """Real FFmpeg MP4 dual-Range 206 + MKV remux + dirty/corrupt files resilience."""
    client, ctx = isolated_app
    r = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AdminPassword!123"})
    assert r.status_code == 200
    r_login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPassword!123"})
    assert r_login.status_code == 200
    hdr = {"Authorization": f"Bearer {r_login.json()['bearer_token']}"}

    media_dir = tmp_path / "dirty_media"
    media_dir.mkdir()
    mp4_path = media_dir / "REAL-001.mp4"
    mkv_path = media_dir / "REAL-002.mkv"
    _make_real_video(mp4_path, duration_sec=2)
    _make_real_video(mkv_path, duration_sec=2)

    # Corrupt & dirty files that exist in real NAS folders
    bad_img = media_dir / "REAL-001-poster.jpg"
    bad_img.write_bytes(b"")  # 0-byte corrupt poster
    trunc_mp4 = media_dir / "DIRTY-003_[特殊字符]超长文件名_测试.mp4"
    trunc_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00")  # truncated header
    gbk_srt = media_dir / "REAL-001.chs.srt"
    gbk_srt.write_bytes("1\r\n00:00:00,100 --> 00:00:01,500\r\n中文 GBK 编码字幕测试\r\n".encode("gbk"))

    now = utc_now_iso()
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('real_lib', 'Real Media', 'local', ?, '{}', ?, ?)",
            (str(media_dir), now, now),
        )
        i1 = upsert_catalog_item(cconn, canonical_key="REAL-001", number="REAL-001", title="Real MP4", poster_path=str(bad_img))
        s1 = upsert_catalog_source(cconn, item_id=i1, provider="local", library_key="real_lib", file_path=str(mp4_path), is_online=True)
        i2 = upsert_catalog_item(cconn, canonical_key="REAL-002", number="REAL-002", title="Real MKV")
        s2 = upsert_catalog_source(cconn, item_id=i2, provider="local", library_key="real_lib", file_path=str(mkv_path), is_online=True)

    # 1. Dual concurrent Range requests on real MP4
    file_sz = mp4_path.stat().st_size
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_head = pool.submit(client.get, f"/api/v1/media/play/{s1}", headers={**hdr, "Range": "bytes=0-1023"})
        f_tail = pool.submit(client.get, f"/api/v1/media/play/{s1}", headers={**hdr, "Range": f"bytes={max(0, file_sz - 1024)}-{file_sz - 1}"})
        r_head, r_tail = f_head.result(), f_tail.result()
    assert r_head.status_code == 206 and len(r_head.content) == 1024
    assert r_tail.status_code == 206 and len(r_tail.content) > 0

    # 2. Real MKV remux streaming returns valid fMP4 bytes
    r_remux = client.get(f"/api/v1/media/play/{s2}?mode=remux", headers=hdr)
    assert r_remux.status_code == 200
    assert len(r_remux.content) > 1024

    # 3. 0-byte corrupt poster does not crash thumbnail endpoint (returns graceful 404/fallback, never 500)
    r_thumb = client.get(f"/api/v1/media/thumb/{i1}", headers=hdr)
    assert r_thumb.status_code != 500

    # 4. GBK subtitle discovery & real HTTP loading succeeds without UnicodeDecodeError
    subs = ctx.subtitles.discover_subtitles("REAL-001", include_cloud=False)
    assert subs and any("REAL-001" in str(s) for s in subs)
    r_sub = client.post(
        "/api/v1/subtitles/local",
        headers=hdr,
        json={"canonical_key": "REAL-001", "filename": "REAL-001.chs.srt", "source_id": s1},
    )
    assert r_sub.status_code == 200
    assert "GBK" in str(r_sub.json())


@pytest.mark.resilience
def test_real_subprocess_crash_and_sending_recovery(tmp_path: Path):
    """Spawn real uvicorn process, simulate abrupt termination with a `sending` row, restart & verify recovery."""
    # Find free local port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    data_dir = tmp_path / "crash_data"
    env = {
        **dict(**__import__("os").environ),
        "AVERA_DATA_DIR": str(data_dir),
        "AVERA_PLUGINS_DIR": str(data_dir / "plugins"),
        "AVERA_DISCOVERY_ENABLED": "0",
    }

    def start_srv():
        return subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "server.app:create_app", "--factory", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def wait_health(timeout: float = 15.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = httpx.get(f"http://127.0.0.1:{port}/api/v1/health", timeout=1.0)
                if r.status_code == 200:
                    return True
            except Exception:
                pass
            time.sleep(0.2)
        return False

    p1 = start_srv()
    try:
        assert wait_health(), "First uvicorn boot failed"
        # Create admin user first so user_id=1 exists for FK on download_tasks
        r_su = httpx.post(
            f"http://127.0.0.1:{port}/api/v1/auth/setup",
            json={"username": "admin", "password": "AdminPassword!123"},
            timeout=5.0,
        )
        assert r_su.status_code == 200
        # Insert a synthetic `sending` download task directly into user.db to simulate mid-dispatch crash
        import sqlite3
        user_db = data_dir / "db" / "user.db"
        now = utc_now_iso()
        conn = sqlite3.connect(str(user_db))
        try:
            conn.execute(
                "INSERT INTO download_tasks("
                "task_id, user_id, work_key, canonical_key, uri, provider, origin, state, created_at, updated_at"
                ") VALUES('crash-task-1', 1, 'CRASH-001', 'CRASH-001', 'magnet:?xt=urn:btih:123', 'demo_cloud', 'manual', 'sending', ?, ?)",
                (now, now),
            )
            conn.commit()
        finally:
            conn.close()
    finally:
        p1.kill()
        p1.wait(timeout=10)

    # Restart against the exact same db_dir and verify clean startup + `sending` recovery
    p2 = start_srv()
    try:
        assert wait_health(), "Recovery uvicorn boot failed after abrupt kill"
        import sqlite3
        conn = sqlite3.connect(str(data_dir / "db" / "user.db"))
        try:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            state = conn.execute("SELECT state FROM download_tasks WHERE task_id='crash-task-1'").fetchone()[0]
            assert state == "needs_review", f"Expected sending->needs_review recovery, got {state!r}"
        finally:
            conn.close()
    finally:
        p2.terminate()
        try:
            p2.wait(timeout=8)
        except subprocess.TimeoutExpired:
            p2.kill()
