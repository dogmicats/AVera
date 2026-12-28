from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from server.media import streaming
from test_subscription_inventory import api, _catalog, _item, _source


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
