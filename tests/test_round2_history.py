import time
from concurrent.futures import ThreadPoolExecutor

from server.domains.playback_history import save_progress
from test_subscription_inventory import _catalog, _source, api


def test_cleared_progress_and_device_takeover(api):
    client, ctx = api
    key = "HIST-100"
    iid = _catalog(ctx, key)
    fk = f"f{_source(ctx, iid, 'first')}"
    route = "/api/user/history"

    def report(pos, stamp):
        response = client.post(route, json=dict(metadata_id=iid, position=pos, duration=300,
                                                client_ts_ms=stamp, file_key=fk))
        assert response.is_success
        return response.json()

    now = int(time.time() * 1000)
    assert report(55, now + 50000)["position"] == 55
    assert report(112, now)["position"] == 112
    assert report(40, now - 30000)["stale_ignored"]
    assert report(11, int(time.time() * 1000))["position"] == 11
    for path in (f"{route}/{iid}", route):
        future = int(time.time() * 1000) + 50000
        assert report(15, future)["position"] == 15
        assert client.delete(path).json()["removed"] == 1
        assert report(15, future)["stale_ignored"]
        assert report(40, now - 30000)["stale_ignored"]
        assert not client.get(route).json()["items"]
        with ctx.db.user_db() as db:
            for table in ("history", "history_versions", "play_progress"):
                assert db.execute(f"SELECT count(*) FROM {table} WHERE user_id=1").fetchone()[0] == 0
        assert save_progress(ctx.db, 2, key, 90, 300, False, now / 1000, 0, fk, None)["position"] == 90
        assert report(6, 0)["position"] == 6
        assert report(15, future)["stale_ignored"]
        assert report(16, future + 5000)["position"] == 16


def test_fast_replay_after_clock_catches_up_and_normal_report_across_second(api, monkeypatch):
    from types import SimpleNamespace
    from server.domains import playback_history

    _, ctx = api
    key = "HIST-101"
    iid = _catalog(ctx, key)
    fk = f"f{_source(ctx, iid, 'second')}"
    clock = [1001.025]
    monkeypatch.setattr(playback_history, "time", SimpleNamespace(time=lambda: clock[0]))

    def report(pos, stamp):
        return save_progress(ctx.db, 1, key, pos, 300, False, 0, stamp, fk, None)

    assert report(15, 1050939)["position"] == 15
    assert report(214, 1000939)["position"] == 214
    ctx.discovery.clear_history(user_id=1)
    clock[0] = 1061
    assert report(15, 1050939)["stale_ignored"]
    assert report(16, 1061000)["position"] == 16


def test_fast_retry_after_takeover_keeps_active_version_and_sample_count(api):
    client, ctx = api
    key = "HIST-115"
    iid = _catalog(ctx, key)
    fk = f"f{_source(ctx, iid, 'first')}"
    other = f"f{_source(ctx, iid, 'second')}"
    route = "/api/user/history"
    future = int(time.time() * 1000) + 50000
    original = dict(metadata_id=iid, file_key=fk, position=122, duration=300, client_ts_ms=future)
    assert client.post(route, json=original).json()["position"] == 122
    takeover = dict(canonical_key=key, file_key=fk, position=214, duration=300, client_ts_ms=int(time.time() * 1000))
    assert client.post("/api/v1/user/history", json=takeover).json()["position"] == 214

    def snapshot():
        with ctx.db.user_db() as db:
            return tuple(tuple(r) for r in (
                db.execute("SELECT position,client_ts FROM history WHERE user_id=1").fetchone(),
                db.execute("SELECT position,client_ts FROM history_versions WHERE user_id=1").fetchone(),
                db.execute("SELECT count(*) FROM play_progress WHERE user_id=1").fetchone(),
                db.execute("SELECT value_json FROM app_settings WHERE key='history_fast:1'").fetchone(),
            ))

    before = snapshot()
    assert before[0][0] == before[1][0] == 214 and before[2] == (2,)
    with ThreadPoolExecutor(max_workers=2) as workers:
        replies = list(workers.map(lambda payload: client.post(route, json=payload).json(), [original, original]))
    assert all(r["stale_ignored"] and r["position"] == 214 for r in replies)
    assert snapshot() == before
    assert client.get(route).json()["items"][0]["position"] == 214
    assert client.post(route, json=dict(original, position=37, client_ts_ms=future + 1)).json()["position"] == 37
    assert client.post(route, json=dict(original, position=42)).json()["position"] == 42
    assert client.post(route, json=dict(original, file_key=other)).json()["position"] == 122
    assert save_progress(ctx.db, 2, key, 122, 300, False, 0, future, fk, None)["position"] == 122
    assert client.post(route, json=dict(original, position=57, client_ts_ms=0)).json()["position"] == 57


def test_fast_retry_after_clock_catches_up_keeps_active_progress(api, monkeypatch):
    from types import SimpleNamespace
    from server.domains import playback_history

    _, ctx = api
    key = "HIST-116"
    iid = _catalog(ctx, key)
    fk = f"f{_source(ctx, iid, 'first')}"
    clock = [1001.025]
    monkeypatch.setattr(playback_history, "time", SimpleNamespace(time=lambda: clock[0]))

    def report(pos, stamp):
        return save_progress(ctx.db, 1, key, pos, 300, False, 0, stamp, fk, None)

    assert report(15, 1050939)["position"] == 15
    assert report(214, 1000939)["position"] == 214
    assert report(180, 1000900)["stale_ignored"]
    clock[0] = 1061
    late = report(15, 1050939)
    assert late["stale_ignored"] and late["position"] == 214
    with ctx.db.user_db() as db:
        for table in ("history", "history_versions"):
            assert tuple(db.execute(f"SELECT position,client_ts FROM {table} WHERE user_id=1").fetchone()) == (214, 1000.939)


def test_fast_handoff_requires_a_gap_strictly_under_one_second(api, monkeypatch):
    from types import SimpleNamespace
    from server.domains import playback_history

    _, ctx = api
    key = "HIST-117"
    fk = f"f{_source(ctx, _catalog(ctx, key), 'first')}"
    monkeypatch.setattr(playback_history, "time", SimpleNamespace(time=lambda: 1001.750))

    def report(pos, stamp):
        return save_progress(ctx.db, 1, key, pos, 300, False, 0, stamp, fk, None)

    assert report(122, 1051750)["client_ts"] == 1001.750
    assert report(80, 1000750)["stale_ignored"]
    assert report(214, 1000751)["position"] == 214
    assert report(99, 1000750)["stale_ignored"]
    assert report(122, 1051750)["stale_ignored"]
    with ctx.db.user_db() as db:
        for table in ("history", "history_versions"):
            row = db.execute(f"SELECT position,client_ts FROM {table} WHERE user_id=1").fetchone()
            assert tuple(row) == (214, 1000.751)
