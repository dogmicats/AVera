import time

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
