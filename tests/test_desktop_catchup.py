import datetime as dt
from types import SimpleNamespace

from server.app import _desktop_radar_catchup
from test_subscription_inventory import api


def test_catchup_waits_for_playback_and_limits_dispatch_after_failure():
    calls = []
    playing = [True]
    window = dt.datetime(2026, 12, 27, 7, tzinfo=dt.timezone.utc)

    def dispatch(**kwargs):
        calls.append(kwargs["user_id"])
        if kwargs["user_id"] == 1:
            raise RuntimeError("temporary")

    ctx = SimpleNamespace(
        ingest_pipeline=SimpleNamespace(playback_active=lambda: playing[0]),
        search_curate=SimpleNamespace(due_radar_users=lambda *a, **kw: [1, 2], start_radar_sync_bg=dispatch),
        pool=object(),
    )
    state = {"window": window, "users": None, "next": 60}
    _desktop_radar_catchup(ctx, state, 59)
    _desktop_radar_catchup(ctx, state, 60)
    assert calls == []
    playing[0] = False
    _desktop_radar_catchup(ctx, state, 61)
    _desktop_radar_catchup(ctx, state, 120)
    assert calls == [1]
    _desktop_radar_catchup(ctx, state, 121)
    _desktop_radar_catchup(ctx, state, 181)
    _desktop_radar_catchup(ctx, state, 241)
    assert calls == [1, 2] and state["window"] is None


def test_catchup_selects_only_existing_due_subscriptions(api):
    _, ctx = api
    radar = ctx.search_curate
    with ctx.db.user_db() as db:
        db.executemany(
            "INSERT INTO radar_subscriptions(user_id,kind,target_value,created_at,updated_at) VALUES(1,'keyword',?,?,?)",
            [("old", "2026-12-26T00:00:00Z", "2026-12-26T00:00:00Z"),
             ("new", "2026-12-27T08:00:00Z", "2026-12-27T08:00:00Z")],
        )
    window = dt.datetime(2026, 12, 27, 7, tzinfo=dt.timezone.utc)
    assert radar._due_targets(window, existing_before=window) == {(1, "keyword", "old")}
    with ctx.db.user_db() as db:
        db.execute("DELETE FROM radar_subscriptions WHERE target_value='old'")
    assert radar._due_targets(window, existing_before=window) == set()


def test_catchup_queues_due_subscription_once_without_resuming_paused_work(api, monkeypatch):
    _, ctx = api
    radar = ctx.search_curate
    with ctx.db.user_db() as db:
        for target, created in (("old", "2026-12-26T00:00:00Z"), ("new", "2026-12-27T08:00:00Z")):
            db.execute("INSERT INTO radar_subscriptions(user_id,kind,target_value,created_at,updated_at) VALUES(1,'keyword',?,?,?)",
                       (target, created, created))
        db.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,created_at,updated_at) "
                   "VALUES(1,'PAUSED-1','actor_radar','deferred','2026-01-01','2026-01-01')")
    monkeypatch.setattr("server.ai.search_and_curate.threading.Thread.start", lambda self: None)
    window = dt.datetime(2026, 12, 27, 7, tzinfo=dt.timezone.utc)
    state = {"window": window, "users": None, "next": 60}
    _desktop_radar_catchup(ctx, state, 60)
    _desktop_radar_catchup(ctx, state, 120)
    assert [job[0] for job in radar._sync_queue] == [(1, "keyword", "old")]
    with ctx.db.user_db() as db:
        assert db.execute("SELECT decision FROM subscription_pool_items WHERE canonical_key='PAUSED-1'").fetchone()[0] == "deferred"
        db.execute("DELETE FROM radar_subscriptions WHERE target_value='old'")
        assert not radar._still_followed(db, radar._sync_queue[0][1], 1)
