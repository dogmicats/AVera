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
        assert client.delete(path).json()["removed"] == 1
        assert report(40, now - 30000)["stale_ignored"]
        assert not client.get(route).json()["items"]
        with ctx.db.user_db() as db:
            for table in ("history", "history_versions", "play_progress"):
                assert db.execute(f"SELECT count(*) FROM {table} WHERE user_id=1").fetchone()[0] == 0
        assert save_progress(ctx.db, 2, key, 90, 300, False, now / 1000, 0, fk, None)["position"] == 90
        assert report(6, 0)["position"] == 6
