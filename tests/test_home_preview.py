"""Verify the actual file and browser media path, not just 'ok'."""
import json
import secrets
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient
from server.providers.base import upsert_catalog_source
from test_subscription_inventory import api, _catalog, _login


def _library(ctx, root, cloud=False):
    key = "cloud" if cloud else "disk"
    with ctx.db.catalog_db() as c:
        c.execute(
            "INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
            "VALUES(?,?,'local',?,?,'t','t')",
            (key, key, str(root), json.dumps({"is_cloud_mount": cloud})),
        )


def test_home_never_uses_cloud_or_strm_for_previews(api, tmp_path):
    client, ctx = api
    _library(ctx, tmp_path, cloud=True)
    _library(ctx, tmp_path)
    for ix, source in enumerate(("cloud", "strm")):
        iid = _catalog(ctx, f"DEMO-{ix + 120}")
        with ctx.db.catalog_db() as c:
            upsert_catalog_source(
                c, item_id=iid, provider="local", library_key="disk" if ix else "cloud",
                file_path=str(tmp_path / f"film{ix}.mp4"), is_strm=bool(ix),
                stream_ref="https://sample.invalid/film" if ix else "",
            )
        path = f"/api/user/items/{iid}/live-cover/ensure"
        assert client.post(path, json={"variant": "stage"}).json() == {"ok": False, "reason": "no_local"}
    assert not (ctx.discovery.assets_dir / "home-previews").exists()


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="local video tools required")
def test_home_preview_real_file_one_pass_and_no_history(api, tmp_path):
    client, ctx = api
    _library(ctx, tmp_path)
    iid = _catalog(ctx, "RAIN-231")
    _catalog(ctx, "RAIN-322")
    movie = tmp_path / "rain.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=10",
        "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast", str(movie),
    ], check=True)
    with ctx.db.catalog_db() as c:
        upsert_catalog_source(c, item_id=iid, provider="local", library_key="disk", file_path=str(movie), duration_sec=10)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET runtime_sec=7260 WHERE id=?", (iid,))
    hero, = client.get("/api/user/home").json()["hero"]
    assert hero["id"] == iid
    assert hero["runtime_sec"] == 7260 and hero["file_fact"]["seconds"] == 10
    assert str(tmp_path) not in json.dumps(hero["file_fact"])
    path = f"/api/user/items/{iid}/live-cover/ensure"
    ready = client.post(path, json={"variant": "stage"}).json()
    assert ready["ok"] and not ready["cached"]
    assert client.post(path, json={"variant": "stage"}).json()["cached"]
    bare = TestClient(client.app)
    full = bare.get(ready["url"])
    assert full.status_code == 200 and full.headers["content-type"].startswith("video/mp4")
    assert bare.get(ready["url"].split("?")[0]).status_code == 401
    assert bare.get(ready["url"], headers={"Range": "bytes=0-19"}).status_code == 206
    with ctx.db.user_db() as c:
        assert c.execute("SELECT count(*) FROM history").fetchone()[0] == 0
    f = tmp_path / "result.mp4"
    f.write_bytes(full.content)
    info = json.loads(subprocess.check_output([
        "ffprobe", "-loglevel", "error", "-print_format", "json", "-show_streams", str(f),
    ]))
    stream, = info["streams"]
    assert stream["codec_name"] == "h264" and stream["avg_frame_rate"] == "24/1"
    assert 7.9 <= float(stream["duration"]) <= 8.1
    assert stream["width"] * 3 == stream["height"] * 4
    visitor = dict(username="viewer", password=secrets.token_urlsafe(20), allowed_library_ids=["elsewhere"])
    assert client.post("/api/v1/users", json=visitor).is_success
    assert client.post(path, json={"variant": "stage"}, headers=_login(client, visitor)).status_code == 403
