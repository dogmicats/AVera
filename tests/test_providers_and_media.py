"""Providers (LocalDir/NFO/STRM, Emby, offline ghost), ProxyRouter, PathMapper, WebP thumbs, Direct/Remux tests."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from server.app import create_app
from server.config import AveraSettings, PathMapper, PathMappingRule, ProxyChannelsConfig, ProxyRouter
from server.providers.emby_jellyfin import EmbyJellyfinProvider


def _make_sample_poster(path: Path) -> None:
    img = Image.new("RGB", (800, 1200), color=(217, 83, 130))
    img.save(path, format="JPEG", quality=90)


def _make_sample_video(path: Path) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=black:s=160x120:d=1",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(path),
        ],
        capture_output=True,
    )
    return proc.returncode == 0 and path.is_file()


def test_proxy_router_and_path_mapper() -> None:
    router = ProxyRouter(
        ProxyChannelsConfig(
            scraper_proxy="http://127.0.0.1:7890",
            site_proxies={"dmm.co.jp": "http://127.0.0.1:7891"},
            ai_proxy="",
        )
    )
    # Local/LAN always forced direct
    assert router.resolve("http://192.168.1.50:8096/Users", channel="scraper_proxy") == ("local_direct", None)
    assert router.resolve("http://localhost:11434/api/tags", channel="ai_proxy") == ("local_direct", None)
    # Regular external uses scraper_proxy
    assert router.resolve("https://javdb.com/v/abc", channel="scraper_proxy") == ("scraper_proxy", "http://127.0.0.1:7890")
    # Per-site override for DMM subdomain
    assert router.resolve("https://cc3001.dmm.co.jp/litevideo/sample.mp4", channel="scraper_proxy") == (
        "site_proxy", "http://127.0.0.1:7891"
    )
    # Independent AI channel stays direct when ai_proxy is blank
    assert router.resolve("https://api.deepseek.com/v1/chat/completions", channel="ai_proxy") == ("ai_proxy", None)

    mapper = PathMapper([
        PathMappingRule(
            name="emby-local",
            source_prefix="/storage/media/",
            target_prefix="/media/",
            desktop_smb_prefix="//nas/media/",
        )
    ])
    assert mapper.to_local("/storage/media/SSIS-406/SSIS-406.mp4") == "/media/SSIS-406/SSIS-406.mp4"
    assert mapper.to_desktop_smb("/media/SSIS-406/SSIS-406.mp4") == "//nas/media/SSIS-406/SSIS-406.mp4"


def test_local_nfo_strm_cold_drive_locked_fields_thumbs_and_streaming(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    movie_dir = media_root / "SSIS-406"
    movie_dir.mkdir(parents=True)

    # Multi-part CD1/CD2 + .nfo + poster + .strm virtual file + non-standard file
    mp4_cd1 = movie_dir / "SSIS-406-C-CD1.mp4"
    mp4_cd2 = movie_dir / "SSIS-406-UC-CD2.mp4"
    mp4_cd1.write_bytes(b"0123456789" * 100)  # 1000 bytes
    mp4_cd2.write_bytes(b"abcdefghij" * 50)
    (movie_dir / "SSIS-406-C-CD1.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\nHello\n", encoding="utf-8")
    (movie_dir / "movie.nfo").write_text(
        """<movie>
        <num>SSIS-406</num>
        <title>Original NFO Title</title>
        <plot>Sample NFO plot</plot>
        <studio>S1 NO.1 STYLE</studio>
        <premiered>2023-05-10</premiered>
        <runtime>120</runtime>
        <rating>4.6</rating>
        <actor><name>三上悠亜</name></actor>
        <tag>剧情</tag>
        </movie>""",
        encoding="utf-8",
    )
    _make_sample_poster(movie_dir / "poster.jpg")

    strm_file = media_root / "IPZZ-932.strm"
    strm_file.write_text("https://cloud.example.invalid/stream/ipzz932.mkv\n", encoding="utf-8")

    # Optional real MKV for live ffmpeg remux check
    mkv_file = media_root / "MIDE-100.mkv"
    has_real_mkv = _make_sample_video(mkv_file)

    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        signing_secret="media-test-secret",
        admin_password_init="AdminPass123!",
    )
    app = create_app(cfg)
    client = TestClient(app)

    login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPass123!"})
    hdr = {"Authorization": f"Bearer {login.json()['bearer_token']}"}

    # Register & scan local library
    assert client.post(
        "/api/v1/libraries",
        json={"library_key": "local-test", "name": "Local Test", "provider": "local", "root_path": str(media_root)},
        headers=hdr,
    ).status_code == 200

    scan = client.post("/api/v1/libraries/local-test/scan", headers=hdr)
    assert scan.status_code == 200
    sdata = scan.json()
    assert sdata["strm_count"] == 1
    assert sdata["items_upserted"] >= 2

    # SSIS-406 merged both CD1 & CD2 under ONE canonical_key
    detail = client.get("/api/v1/catalog/items/SSIS-406", headers=hdr).json()
    assert detail["title"] == "Original NFO Title"
    assert len(detail["sources"]) == 2
    assert detail["trailers"] == []  # trailers hidden by default in V1.0

    # Manual override auto-locks 'title'; re-scanning MUST NOT overwrite it!
    ov = client.put(
        "/api/v1/user/meta-override/SSIS-406",
        json={"fields": {"title": "My Custom Locked Title"}},
        headers=hdr,
    )
    assert ov.status_code == 200
    assert "title" in ov.json()["locked_fields"]

    client.post("/api/v1/libraries/local-test/scan", headers=hdr)
    detail2 = client.get("/api/v1/catalog/items/SSIS-406", headers=hdr).json()
    assert detail2["title"] == "My Custom Locked Title"

    # Favorite item then simulate cold-drive unmount (rename media_root)
    client.put("/api/v1/user/favorites/SSIS-406", headers=hdr)
    unmounted_path = tmp_path / "media_unmounted"
    media_root.rename(unmounted_path)

    scan_off = client.post("/api/v1/libraries/local-test/scan", headers=hdr).json()
    assert scan_off["root_online"] is False
    assert scan_off["marked_offline"] >= 3

    # Item & favorite MUST survive as ghost entry!
    ghost_detail = client.get("/api/v1/catalog/items/SSIS-406", headers=hdr).json()
    assert ghost_detail["favorite"] is True
    assert all(s["is_online"] == 0 for s in ghost_detail["sources"])

    # Re-mount cold drive -> sources recover online immediately
    unmounted_path.rename(media_root)
    client.post("/api/v1/libraries/local-test/scan", headers=hdr)
    online_detail = client.get("/api/v1/catalog/items/SSIS-406", headers=hdr).json()
    assert all(s["is_online"] == 1 for s in online_detail["sources"])

    # Multi-level WebP thumbnails with ?v=1 version contract, strong ETag & 304 Not Modified
    thumb_sm_url = online_detail["urls"]["thumb_sm"]
    thumb_md_url = online_detail["urls"]["thumb_md"]
    assert "&v=1" in thumb_sm_url or "?v=1" in thumb_sm_url
    anon = TestClient(app)
    r_sm = anon.get(thumb_sm_url)
    r_md = anon.get(thumb_md_url)
    assert r_sm.status_code == 200 and r_sm.headers["content-type"] == "image/webp"
    assert r_sm.headers.get("x-avera-asset-version") == "1"
    assert r_md.status_code == 200 and len(r_sm.content) <= len(r_md.content)
    etag = r_sm.headers["etag"]
    r_304 = anon.get(thumb_sm_url, headers={"If-None-Match": etag})
    assert r_304.status_code == 304

    # Tampered signature rejected 403
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    parts = urlsplit(thumb_sm_url)
    query = [(key, value + "bad" if key == "sig" else value) for key, value in parse_qsl(parts.query)]
    assert anon.get(urlunsplit(parts._replace(query=urlencode(query)))).status_code == 403

    # Direct Play Range / 206 Partial Content via signed URL
    play_url = online_detail["sources"][0]["play_direct"]
    r_206 = anon.get(play_url, headers={"Range": "bytes=0-99"})
    assert r_206.status_code == 206
    assert len(r_206.content) == 100
    assert r_206.headers["content-range"] == "bytes 0-99/1000"

    # Web Direct Stream Remux test on real MKV if ffmpeg is available
    if has_real_mkv:
        mkv_detail = client.get("/api/v1/catalog/items/MIDE-100", headers=hdr).json()
        remux_url = mkv_detail["sources"][0]["play_remux"]
        r_remux = anon.get(remux_url)
        assert r_remux.status_code == 200
        assert r_remux.headers.get("x-avera-play-mode") == "direct-stream-remux"
        assert b"ftyp" in r_remux.content[:64]

    # Housekeeping run (LRU + WAL checkpoint)
    hk = client.post("/api/v1/housekeeping/run", headers=hdr)
    assert hk.status_code == 200 and hk.json()["ok"] is True


def test_emby_bridge_provider_with_mock_transport(tmp_path: Path) -> None:
    cfg = AveraSettings(db_dir=tmp_path / "db", assets_dir=tmp_path / "assets", signing_secret="s")
    app = create_app(cfg)
    ctx = app.state.ctx

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/Users":
            return httpx.Response(200, json=[{"Id": "u1", "Name": "owner"}])
        if request.url.path == "/Users/u1/Items":
            return httpx.Response(
                200,
                json={
                    "TotalRecordCount": 1,
                    "Items": [
                        {
                            "Id": "emby-99",
                            "Name": "PRED-500 Demo Movie",
                            "Path": "/vol1/media/PRED-500.mp4",
                            "Overview": "Emby bridged overview",
                            "PremiereDate": "2024-02-01T00:00:00Z",
                            "RunTimeTicks": 7200 * 10_000_000,
                            "CommunityRating": 8.4,
                            "People": [{"Name": "Actor A", "Type": "Actor"}],
                            "Genres": ["Drama"],
                            "Studios": [{"Name": "Premium"}],
                            "UserData": {"IsFavorite": True, "PlaybackPositionTicks": 600 * 10_000_000, "Played": False},
                        }
                    ],
                },
            )
        return httpx.Response(404)

    ctx.path_mapper.set_rules([PathMappingRule("emby", "/vol1/media/", "/media/")])
    provider = EmbyJellyfinProvider(
        ctx.db, ctx.proxy_router, ctx.path_mapper, transport=httpx.MockTransport(handler)
    )
    res = provider.sync_library(
        library_key="emby-main",
        base_url="http://192.168.1.10:8096",
        api_key="dummy-key",
        username="owner",
    )
    assert res["items_synced"] == 1
    assert res["favorites_imported"] == 1
    assert res["history_imported"] == 1

    with ctx.db.catalog_db() as cconn:
        src = cconn.execute("SELECT file_path FROM catalog_sources WHERE external_id = 'emby-99'").fetchone()
        assert src["file_path"] == "/media/PRED-500.mp4"
