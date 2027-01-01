"""Transport-neutral privacy and fail-open assertions for the opt-in performance reader."""
import os
from server import load_metrics as metrics
from test_subscription_inventory import api


def test_metrics_private_bounded_and_reader_disconnect(api, monkeypatch):
    client, _ = api
    assert metrics._label("/api/user/plot-tags/privateTitle/media") == "plotmedia"
    assert metrics._label("/api/user/item/123456") == "detail"
    assert metrics._label("/api/user/item/123456/annotation") is None
    assert metrics._label("/api/v1/catalog/items") == "catalog"
    assert metrics._label("/api/user/secrets") is None
    assert metrics._label("/assets/chunk-no-private-names.js") == "chunk"
    assert metrics._label("/api/v1/media/thumb/123456") == "thumb"
    assert metrics._label("/api/user/history") == "history"
    assert metrics._label("/api/user/stills") == "stills"
    assert metrics._label("/api/user/stills/private") is None
    assert metrics._label("/api/user/favorites/123") is None
    assert metrics._open() is None
    reader, writer = os.pipe()
    try:
        monkeypatch.setattr(metrics, "_open", lambda: os.dup(writer))
        response = client.get("/api/user/browse?q=PRIVATE_QUERY_4&limit=5")
        assert response.status_code == 200
        fields = os.read(reader, 2048).decode("ascii").split()
        assert fields[0] == "browse" and len(fields) == 13
        assert all(num.isdigit() for num in fields[1:])
        assert int(fields[4]) > 0 and int(fields[11]) == 200 and int(fields[12]) > 0
    finally:
        os.close(reader)
        os.close(writer)
    assert metrics._current.get() is None
    monkeypatch.setattr(metrics, "_open", lambda: None)
    assert client.get("/api/user/browse").status_code == 200


def test_only_fixed_labels_and_slow_or_failed_static_responses(monkeypatch):
    import asyncio
    import re
    from types import SimpleNamespace

    assert all(re.fullmatch("[a-z]+", label) for label in metrics._LABELS.values())
    assert metrics._label("/api/v1/downloads/links/list") == "links"
    assert metrics._label("/api/v1/downloads/tasks/private/install") is None
    assert metrics._label("/api/v1/organizer/policies") == "policies"
    assert metrics._label("/api/v1/subtitles/health") == "subhealth"
    assert metrics._label("/api/v1/gallery/images/12/badname") is None
    assert metrics._label("/api/user/chapters/7/thumb/private") is None
    assert metrics._label("/api/user/chapters/7/frame/2/private") is None
    clock = [1000000]
    monkeypatch.setattr(metrics, "time", SimpleNamespace(
        time_ns=lambda: clock[0], perf_counter_ns=lambda: clock[0]))
    reader, writer = os.pipe()
    try:
        monkeypatch.setattr(metrics, "_open", lambda: os.dup(writer))
        async def request(path, status, delay):
            async def endpoint(scope, receive, send):
                clock[0] += delay * 1000000
                await send({"type": "http.response.start", "status": status})
                await send({"type": "http.response.body", "body": b"private"})
            async def consumer(message):
                pass
            await metrics.LoadMetrics(endpoint)(
                {"type": "http", "path": path, "query_string": b"private"}, None, consumer)

        async def exercise():
            for path in ("/api/v1/gallery/images/12/" + "c"*32, "/api/v1/media/proxy",
                         "/api/v1/media/asset", "/assets/chunk-private.js",
                         "/api/user/chapters/7/thumb/0", "/api/user/chapters/7/frame/2"):
                await request(path, 200, 249)
                await request(path, 304, 1)
                await request(path, 200, 250)
                await request(path, 404, 1)
            await request("/api/v1/downloads", 200, 1)
        try:
            asyncio.run(exercise())
        finally:
            os.close(writer)
        lines = os.read(reader, 4096).decode("ascii").splitlines()
        assert [row.split()[0] for row in lines] == [
            "galleryimage", "galleryimage", "proxy", "proxy", "asset", "asset", "chunk", "chunk",
            "scene", "scene", "scene", "scene", "downloads"]
        assert all(len(row.split()) == 13 and "private" not in row for row in lines)
        assert [int(row.split()[11]) for row in lines] == [200, 404] * 6 + [200]
    finally:
        os.close(reader)


def test_same_origin_review_uses_only_preceding_server_stamp_and_numeric_timings(api, monkeypatch):
    client, _ = api
    endpoint = "/api/user/browse?limit=3"
    headers = {"X-AVera-Measure": "1"}
    assert "x-avera-sample" not in client.get(endpoint, headers=headers).headers
    reader, writer = os.pipe()
    try:
        monkeypatch.setattr(metrics, "_open", lambda: os.dup(writer))
        assert "x-avera-sample" not in client.get(endpoint).headers
        stamp = client.get(endpoint, headers=headers).headers["x-avera-sample"]
        assert stamp.isdigit() and len(stamp) == 13
        headers["X-AVera-Measure"] = f"1;{stamp},125,10,8,1;{stamp},a,b,c,d;1234567890000,2,3,4,5;PRIVATE"
        headers["X-AVera-Phases"] = f"{stamp},1,2,3,4,5,6,7,8,9,0,1;1234567890000,1,2,3,4,5,6,7,8,9,0,1;{stamp},PRIVATE"
        assert client.get(endpoint, headers=headers).status_code == 200
        captured = os.read(reader, 4096).decode("ascii")
        assert "PRIVATE" not in captured
        assert [s for s in captured.splitlines() if s.startswith("webphase")] == [
            f"webphase {stamp} 1 2 3 4 5 6 7 8 9 0 1"
        ]
        assert [s for s in captured.splitlines() if s.startswith("webtime")] == [
            f"webtime {stamp} 125 10 8 1 0 0 0 0 0 0 0"
        ]
        reply = client.get("/api/user/private-unlisted?name=PRIVATE", headers=headers)
        assert "x-avera-sample" not in reply.headers
        lines = os.read(reader, 4096).decode("ascii").splitlines()
        assert [line.split()[0] for line in lines] == ["webtime", "webphase"]
        assert all(len(s.split()) == 13 and all(t.isdigit() for t in s.split()[1:]) for s in lines)
    finally:
        os.close(reader)
        os.close(writer)


def test_actor_and_pool_timing_names_are_bounded():
    for route in ("/api/user/actors/", "/api/v1/actors/"):
        assert metrics._label(route + "456") == "profile"
        assert metrics._label(route + "456/wardrobe") == "wardrobe"
        assert metrics._label(route + "456/gallery/upload") is None
        assert metrics._label(route + "456/unlisted") is None
        assert metrics._label(route + "name") is None
    assert metrics._label("/api/v1/pool/summary") == "poolsummary"
    assert metrics._label("/api/v1/pool/intake") == "intake"
    assert metrics._label("/api/v1/pool/items/22") is None


def test_album_rebuild_reasons_are_only_flags():
    from server.ai.gallery import library as lib
    key = (1, None, frozenset())
    old = ((key,), float("inf"), {})
    a = lib._AlbumInputs(((0, 0, 0, 0), 4))
    a.current = a.previous = a.dependencies, b"private"
    assert lib._rebuild_reason(old, {1: True}, a, key) == 2048
    a.current = (((0, 1, 0, 1), 5), b"updated")
    assert lib._rebuild_reason(old, {1: True}, a, key) == 64 + 256 + 512 + 1024
    assert lib._rebuild_reason(old, {}, a, key) == 4
    assert lib._rebuild_reason(old, {}, a, None) == 2
    assert lib._rebuild_reason(None, {}, a, None) == 1
    assert lib._rebuild_reason((old[0], 0, {}), {1: True}, a, key) == 8
    a.previous = None
    assert lib._rebuild_reason(old, {1: True}, a, key) == 16
