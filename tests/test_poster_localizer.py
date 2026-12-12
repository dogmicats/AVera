"""Regression tests for universal local companion poster rebinding & remote poster localization."""

from __future__ import annotations

import io
import json
import socket
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from server.app import create_app
from server.config import AveraSettings
from server.media import image_proxy, poster_localizer
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from server.providers.local_dir import find_companion_art_for_file


def _make_jpeg_bytes(w: int, h: int, color: tuple[int, int, int] = (200, 80, 120)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color=color).save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def test_find_companion_art_handles_cd_suffix_and_avoids_multi_work_collision(tmp_path: Path):
    # 1) Single-work directory with slightly different poster name (e.g. GIGA / MDC / CD1)
    single_dir = tmp_path / "SPSF-79"
    single_dir.mkdir()
    vid = single_dir / "SPSF-79-C-CD1.mp4"
    vid.write_bytes(b"video")
    poster = single_dir / "SPSF-79-C-poster.jpg"
    poster.write_bytes(_make_jpeg_bytes(400, 600))
    fanart = single_dir / "SPSF-79-C-thumb.jpg"
    fanart.write_bytes(_make_jpeg_bytes(800, 500))

    p, f, _ = find_companion_art_for_file(vid, canonical_key="SPSF-079")
    assert Path(p) == poster
    assert Path(f) == fanart

    # 2) Multi-work shared directory: NEVER cross-bind Movie B's poster onto Movie A
    shared_dir = tmp_path / "mixed"
    shared_dir.mkdir()
    vid_a = shared_dir / "AAAA-001.mp4"
    vid_b = shared_dir / "BBBB-002.mp4"
    vid_a.write_bytes(b"a")
    vid_b.write_bytes(b"b")
    poster_b = shared_dir / "BBBB-002-special-poster.jpg"
    poster_b.write_bytes(_make_jpeg_bytes(400, 600))

    p_a, _, _ = find_companion_art_for_file(vid_a, canonical_key="AAAA-001")
    p_b, _, _ = find_companion_art_for_file(vid_b, canonical_key="BBBB-002")
    assert p_a == ""
    assert Path(p_b) == poster_b


def test_localize_all_posters_rebinds_local_skips_cloud_and_persists_remote_webp(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    media_local = tmp_path / "media_local"
    media_cloud = tmp_path / "media_cloud"
    media_local.mkdir()
    media_cloud.mkdir()

    # Local item 1: GIGA-style dir with native *-poster.jpg & remote fanart
    d1 = media_local / "GHMT-36"
    d1.mkdir()
    v1 = d1 / "GHMT-36-C.mp4"
    v1.write_bytes(b"v1")
    p1 = d1 / "GHMT-36-C-poster.jpg"
    p1.write_bytes(_make_jpeg_bytes(420, 600))
    f1 = d1 / "GHMT-36-C-fanart.jpg"
    f1.write_bytes(_make_jpeg_bytes(900, 600))

    # Local item 2: locked poster must NOT be overwritten
    d2 = media_local / "LOCK-001"
    d2.mkdir()
    v2 = d2 / "LOCK-001.mp4"
    v2.write_bytes(b"v2")
    (d2 / "LOCK-001-poster.jpg").write_bytes(_make_jpeg_bytes(420, 600))

    # Cloud item 3: on cloud mount -> Phase 1 must NOT touch its filesystem directory
    d3 = media_cloud / "CLOUD-001"
    d3.mkdir()
    v3 = d3 / "CLOUD-001.mp4"
    v3.write_bytes(b"v3")
    (d3 / "CLOUD-001-poster.jpg").write_bytes(_make_jpeg_bytes(420, 600))

    # Remote-only item 4: no local poster, remote poster_path
    # Remote-only item 5: empty poster_path, remote landscape fanart_path -> localized fanart + portrait poster
    settings = AveraSettings(
        db_dir=data_dir / "db",
        assets_dir=data_dir / "assets",
        plugins_dir=data_dir / "plugins",
        sandbox_mode=True,
        sandbox_limit=0,
        signing_secret="poster-localizer-test-secret-0123456789",
        cookie_secure=False,
        watchdog_interval_sec=3600,
        discovery_enabled=False,
    )
    app = create_app(settings)
    ctx = app.state.ctx

    with ctx.db.catalog_db() as conn:
        conn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES (?, ?, 'local', ?, ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
            ("lib-local", "Local", str(media_local), json.dumps({"is_cloud_mount": False})),
        )
        conn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES (?, ?, 'local', ?, ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
            ("lib-cloud", "Cloud", str(media_cloud), json.dumps({"is_cloud_mount": True})),
        )
        id1 = upsert_catalog_item(
            conn, canonical_key="GHMT-036", title="GIGA Test",
            poster_path="", fanart_path="https://www.giga-web.jp/db_titles/ghmt/ghmt36/pac_s.jpg",
        )
        upsert_catalog_source(conn, item_id=id1, provider="local", library_key="lib-local", file_path=str(v1))

        id2 = upsert_catalog_item(
            conn, canonical_key="LOCK-001", title="Locked",
            poster_path="https://img.example.com/locked.jpg",
        )
        conn.execute("UPDATE catalog_items SET locked_fields_json = ? WHERE id = ?", (json.dumps(["poster"]), id2))
        upsert_catalog_source(conn, item_id=id2, provider="local", library_key="lib-local", file_path=str(v2))

        id3 = upsert_catalog_item(
            conn, canonical_key="CLOUD-001", title="Cloud Item",
            poster_path="", fanart_path="",
        )
        upsert_catalog_source(conn, item_id=id3, provider="local", library_key="lib-cloud", file_path=str(v3))

        id4 = upsert_catalog_item(
            conn, canonical_key="REM-001", title="Remote Portrait",
            poster_path="https://thumb.example.com/portrait.jpg",
        )
        id5 = upsert_catalog_item(
            conn, canonical_key="REM-002", title="Remote Landscape Fanart",
            poster_path="", fanart_path="https://www.giga-web.jp/db_titles/rem/rem2/pac_s.jpg",
        )

    # Simulate Clash/Mihomo transparent proxy Fake-IP DNS + mocked remote HTTP responses
    monkeypatch.setattr(image_proxy.socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.23", 443)),
    ])
    portrait_bytes = _make_jpeg_bytes(450, 650, (80, 120, 220))
    landscape_bytes = _make_jpeg_bytes(960, 540, (220, 140, 60))

    def _mock_handler(req: httpx.Request) -> httpx.Response:
        if "portrait.jpg" in str(req.url):
            return httpx.Response(200, content=portrait_bytes, headers={"content-type": "image/jpeg"})
        return httpx.Response(200, content=landscape_bytes, headers={"content-type": "image/jpeg"})

    orig_client = httpx.Client
    monkeypatch.setattr(
        poster_localizer.httpx,
        "Client",
        lambda **kw: orig_client(transport=httpx.MockTransport(_mock_handler), follow_redirects=False),
    )

    with TestClient(app) as client:
        creds = {"username": "admin", "password": "LocalizerPassword123!"}
        assert client.post("/api/v1/auth/setup", json=creds).status_code == 200
        login = client.post("/api/v1/auth/login", json=creds)
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['bearer_token']}"}

        resp = client.post("/api/v1/caretaker/localize-posters", json={}, headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["rebound_local_posters"] == 1
        assert data["rebound_local_fanarts"] == 1
        assert data["localized_remote_posters"] == 2
        assert data["localized_remote_fanarts"] == 1
        assert data["failed_remote"] == 0

    with ctx.db.catalog_db() as conn:
        r1 = conn.execute("SELECT poster_path, fanart_path FROM catalog_items WHERE id = ?", (id1,)).fetchone()
        assert Path(r1["poster_path"]) == p1
        assert Path(r1["fanart_path"]) == f1

        r2 = conn.execute("SELECT poster_path FROM catalog_items WHERE id = ?", (id2,)).fetchone()
        assert r2["poster_path"] == "https://img.example.com/locked.jpg"

        r3 = conn.execute("SELECT poster_path FROM catalog_items WHERE id = ?", (id3,)).fetchone()
        assert r3["poster_path"] == ""

        r4 = conn.execute("SELECT poster_path FROM catalog_items WHERE id = ?", (id4,)).fetchone()
        assert not r4["poster_path"].startswith("http")
        assert Path(r4["poster_path"]).is_file()
        assert Path(r4["poster_path"]).suffix == ".webp"

        r5 = conn.execute("SELECT poster_path, fanart_path FROM catalog_items WHERE id = ?", (id5,)).fetchone()
        assert not r5["poster_path"].startswith("http")
        assert not r5["fanart_path"].startswith("http")
        assert Path(r5["poster_path"]).is_file()
        assert Path(r5["fanart_path"]).is_file()
        with Image.open(r5["poster_path"]) as im5:
            assert im5.height >= im5.width  # landscape fanart smart-cropped into portrait poster

    # Verify caretaker cover_polish Step 0 also auto-rebinds a newly added local poster without manual trigger
    d6 = media_local / "AUTO-006"
    d6.mkdir()
    v6 = d6 / "AUTO-006.mp4"
    v6.write_bytes(b"v6")
    p6 = d6 / "AUTO-006-poster.jpg"
    p6.write_bytes(_make_jpeg_bytes(400, 600))
    with ctx.db.catalog_db() as conn:
        id6 = upsert_catalog_item(conn, canonical_key="AUTO-006", title="Auto Caretaker", poster_path="")
        upsert_catalog_source(conn, item_id=id6, provider="local", library_key="lib-local", file_path=str(v6))
    run_res = ctx.caretaker.run_job("cover_polish")
    assert run_res["stats"]["rebound_local_posters"] == 1
    with ctx.db.catalog_db() as conn:
        r6 = conn.execute("SELECT poster_path FROM catalog_items WHERE id = ?", (id6,)).fetchone()
        assert Path(r6["poster_path"]) == p6
