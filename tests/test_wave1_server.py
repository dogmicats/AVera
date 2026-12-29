from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from server.media import streaming
from test_subscription_inventory import api, _catalog, _item, _source


def test_companion_receipts(api):
    client, ctx = api
    url = "/api/v1/pool/import-batch"

    def send(key, **fields):
        response = client.post(url, json={"source_channel": "userscript_import", "items": [
            {"number": key, "state": "wanted", **fields},
        ]})
        assert response.is_success, response.text
        data = response.json()
        result, = data["results"]
        assert result["number"] == key and result["message"]
        return data, result["outcome"]

    key = "STUDY-610"
    data, outcome = send(key)
    assert outcome == "inserted_new" and data["inserted_new"] == 1
    data, outcome = send(key)
    assert outcome == "already_wanted" and data["already_wanted"] == 1
    link = "magnet:?xt=urn:btih:" + "1" * 40 + "&dn=" + key
    data, outcome = send(key, links=[link])
    assert outcome == "merged_links" and data["merged_links"] == 1
    row = _item(client, key)
    assert client.post(f"/api/v1/pool/items/{row['id']}/decide", json={"decision": "defer"}).is_success
    data, outcome = send(key)
    assert outcome == "skipped_deferred" and data["skipped_deferred"] == 1
    assert client.post(f"/api/v1/pool/items/{row['id']}/decide", json={"decision": "tombstone"}).is_success
    data, outcome = send(key)
    assert outcome == "skipped_tombstoned" and data["skipped_tombstoned"] == 1

    owned = "STUDY-611"
    _source(ctx, _catalog(ctx, owned), owned)
    data, outcome = send(owned)
    assert outcome == "skipped_owned" and data["skipped_owned"] == 1
    upgrade = "STUDY-612"
    _source(ctx, _catalog(ctx, upgrade), upgrade, ["1080P"])
    data, outcome = send(upgrade, version_tags=["4K"], file_size=10 * 1024**3)
    assert outcome == "upgrade_available" and data["upgrade_available"] == 1
    response = client.post(url, json={"source_channel": "userscript_import", "blocked_keywords": ["blocked"],
                                      "items": [{"number": "STUDY-613", "title": "blocked", "state": "wanted"}]})
    data = response.json()
    assert data["filtered_items"] == 1 and data["results"][0]["outcome"] == "skipped_filtered"


class FakeProc:
    def __init__(self, *args, **kwargs):
        self.stdout = BytesIO(b"sample")
        self.running = True

    def poll(self):
        return None if self.running else 0

    def terminate(self):
        self.running = False

    def wait(self, timeout=None):
        return 0


def test_cloud_cap_is_atomic_under_concurrent_sessions(monkeypatch):
    monkeypatch.setattr(streaming.subprocess, "Popen", FakeProc)
    streaming._ACTIVE_CLOUD_REMUX.clear()
    barrier = Barrier(5)

    def start(index):
        barrier.wait()
        try:
            return streaming._start_cloud_stream(["ffmpeg"], 42, str(index))
        except HTTPException as exc:
            assert exc.status_code == 429
            return None

    with ThreadPoolExecutor(max_workers=5) as workers:
        streams = list(workers.map(start, range(5)))
    live = [entry for entry in streams if entry is not None]
    assert len(live) == 4 and len(streaming._ACTIVE_CLOUD_REMUX) == 4
    for proc, key in live:
        streaming._end_cloud_stream(key, proc)
    assert not streaming._ACTIVE_CLOUD_REMUX


def request(session):
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": b"",
                    "headers": [(b"x-avera-play-session", session.encode())], "client": ("127.0.0.1", 123)})


@pytest.mark.anyio
async def test_cloud_stream_sessions_cap_and_cleanup(tmp_path, monkeypatch):
    path = tmp_path / "movie.mkv"
    path.write_bytes(b"x")
    monkeypatch.setattr(streaming.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(streaming, "build_remux_command", lambda *a, **k: ["ffmpeg"])
    monkeypatch.setattr(streaming, "build_transcode_command", lambda *a, **k: ["ffmpeg"])
    streaming._ACTIVE_CLOUD_REMUX.clear()
    opts = {"source_id": 7, "is_cloud_mount": True, "principal_id": "1"}
    first = streaming.web_remux_response(path, request("a"), **opts)
    old = next(iter(streaming._ACTIVE_CLOUD_REMUX.values()))
    second = streaming.web_transcode_response(path, request("b"), **opts)
    assert old.running and len(streaming._ACTIVE_CLOUD_REMUX) == 2
    replacement = streaming.web_transcode_response(path, request("a"), **opts)
    assert not old.running and len(streaming._ACTIVE_CLOUD_REMUX) == 2
    third = streaming.web_remux_response(path, request("c"), **opts)
    fourth = streaming.web_remux_response(path, request("d"), **opts)
    live = list(streaming._ACTIVE_CLOUD_REMUX.values())
    with pytest.raises(HTTPException) as error:
        streaming.web_remux_response(path, request("e"), **opts)
    assert error.value.status_code == 429 and all(proc.running for proc in live)
    # Cleanup also works when the response body was never entered.
    for response in (first, second, replacement, third, fourth):
        await response.background()
    assert not streaming._ACTIVE_CLOUD_REMUX and not any(proc.running for proc in live)


@pytest.mark.anyio
async def test_cloud_stream_read_failure_cleans_up(tmp_path, monkeypatch):
    class BrokenPipe(BytesIO):
        def read(self, size=-1):
            raise OSError("read failed")

    class BrokenProc(FakeProc):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.stdout = BrokenPipe()

    path = tmp_path / "movie.mkv"
    path.write_bytes(b"x")
    monkeypatch.setattr(streaming.subprocess, "Popen", BrokenProc)
    monkeypatch.setattr(streaming, "build_remux_command", lambda *a, **k: ["ffmpeg"])
    streaming._ACTIVE_CLOUD_REMUX.clear()
    response = streaming.web_remux_response(path, request("a"), source_id=7, is_cloud_mount=True)
    proc = next(iter(streaming._ACTIVE_CLOUD_REMUX.values()))
    with pytest.raises(OSError):
        async for _ in response.body_iterator:
            pass
    assert not proc.running and not streaming._ACTIVE_CLOUD_REMUX


def test_scan_endpoint_propagates_truncation(api, tmp_path):
    client, ctx = api
    ctx.ingest_pipeline.update_config({"auto_scan_enabled": False})
    root = tmp_path / "scan"
    root.mkdir()
    for i in range(3):
        (root / f"STUDY-{700+i}.mp4").write_bytes(b"video")
    assert client.post("/api/v1/libraries", json={"library_key": "wave", "name": "Wave", "provider": "local",
                       "root_path": str(root), "read_only": True, "is_cloud_mount": False}).is_success
    result = client.post("/api/v1/libraries/wave/scan?limit=1").json()
    assert result["ok"] and result["truncated"] and result["scanned"] == 1


def test_signed_media_url_accepts_session_and_seek(api, tmp_path, monkeypatch):
    import importlib
    from server.providers.base import upsert_catalog_source

    client, ctx = api
    path = tmp_path / "sample.mkv"
    path.write_bytes(b"video")
    iid = _catalog(ctx, "STUDY-721")
    with ctx.db.catalog_db() as db:
        sid = upsert_catalog_source(db, item_id=iid, provider="local", library_key="sample",
                                    file_path=str(path), is_online=True)
    seen = []
    def capture(file_path, request, **kwargs):
        seen.append((request.query_params.get("play_session"), kwargs["start_sec"]))
        return Response(content=b"stream")
    monkeypatch.setattr(importlib.import_module("server.api.v1.router"), "web_transcode_response", capture)
    url = ctx.signer.signed_stream_url(f"/api/v1/media/play/{sid}?mode=transcode")
    for offset in (0, 30):
        result = client.get(url + f"&play_session=stable&start={offset}")
        assert result.status_code == 200 and result.content == b"stream"
    assert seen == [("stable", 0), ("stable", 30)]
