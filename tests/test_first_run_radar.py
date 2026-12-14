"""Radar checks must distinguish silence from an unavailable provider."""
from server.app import create_app
from test_multi_user_rbac import _make_settings


def test_failed_poll_keeps_watermark_then_recovers_once(tmp_path, monkeypatch):
    ctx = create_app(_make_settings(tmp_path)).state.ctx
    radar = ctx.search_curate
    radar.follow_actor("sample")
    with ctx.db.user_db() as db:
        db.execute("UPDATE radar_follows SET last_sync='2025-01-01' WHERE actor_key='sample'")
    def check():
        return radar.poll_followed_actors(pool_service=ctx.pool)
    def status():
        with ctx.db.user_db() as db:
            return tuple(db.execute("SELECT last_sync,last_status FROM radar_follows WHERE actor_key='sample'").fetchone())
    monkeypatch.setattr(radar, "_actor_releases", lambda *args: ([], "connection failed private detail"))
    result = check()
    assert not result["ok"] and result["failed_checks"] == 1 and "private" not in result["error"]
    assert status() == ("2025-01-01", "error")
    records = [{"number": f"DEMO-{n:03d}", "title": f"Sample {n}"} for n in range(15)]
    def recover(aid, actor, owned, full, limit, cursor, known):
        assert full and limit >= len(records)
        return records, ""
    monkeypatch.setattr(radar, "_actor_releases", recover)
    result = check()
    assert result["ok"] and result["enqueued_to_pool"] == len(records)
    assert status()[0] != "2025-01-01" and status()[1] == "ok"
    again = radar.poll_followed_actors(pool_service=ctx.pool, fetcher=lambda _: records)
    assert again["ok"] and again["enqueued_to_pool"] == 0
    partial = radar.poll_followed_actors(pool_service=ctx.pool, fetcher=lambda _: (_ for _ in ()).throw(OSError()))
    assert not partial["ok"] and status()[1] == "error"


def test_unfollow_during_fetch_does_not_deliver(tmp_path):
    ctx = create_app(_make_settings(tmp_path)).state.ctx
    radar = ctx.search_curate
    radar.follow_actor("sample")
    def fetch(name):
        radar.unfollow_actor(name)
        return [{"number": "TEST-901", "title": "Example"}]
    result = radar.poll_followed_actors(fetcher=fetch, pool_service=ctx.pool)
    assert result["discovered"] == result["enqueued_to_pool"] == 0
