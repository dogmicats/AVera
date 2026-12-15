"""Saving a subscription should not depend on an external alias lookup."""
import json
import threading

import httpx
import pytest

from test_subscription_inventory import api

NAME = "渡船甲"


def _actor(ctx):
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO actors(canonical_name,aliases_json,updated_at) VALUES(?,?,datetime('now'))",
                     (NAME, '["旧名甲"]'))


def _names(ctx):
    with ctx.db.catalog_db() as conn:
        return json.loads(conn.execute("SELECT aliases_json FROM actors WHERE canonical_name=?", (NAME,)).fetchone()[0])


@pytest.mark.parametrize("change", ["keep", "cancel", "optout", "refollow", "disabled"])
def test_delayed_alias_must_only_update_the_still_active_rule(change, api, monkeypatch):
    client, ctx = api
    _actor(ctx)
    service = ctx.search_curate
    called = threading.Event()
    finish = threading.Event()

    def delay(request):
        called.set()
        if not finish.wait(5):
            raise TimeoutError
        return httpx.Response(200, text="<article><b>渡船甲</b>（别名：补充甲）</article>")

    lookup = service.lookup_avwiki_aliases
    monkeypatch.setattr(service, "lookup_avwiki_aliases",
                        lambda *a, **kw: lookup(*a, **kw, transport=httpx.MockTransport(delay)))
    def follow(remote=True):
        return service.upsert_radar_subscription(kind="actor", target_value=NAME, defer_aliases=True,
                                                 fetch_avwiki=remote)["subscription"]
    rule = follow()
    assert rule["aliases"] == ["旧名甲"] and not called.is_set()
    t = threading.Thread(target=service.refresh_subscription_aliases, args=(rule,))
    t.start()
    try:
        assert called.wait(3)
        if change in ("cancel", "refollow"):
            service.delete_radar_subscription(rule["id"])
        if change in ("optout", "refollow"):
            follow(False)
        if change == "disabled":
            with ctx.db.user_db() as conn:
                conn.execute("UPDATE users SET is_disabled=1 WHERE id=?", (rule["user_id"],))
    finally:
        finish.set()
        t.join(5)
    assert not t.is_alive()
    followups = service.list_radar_subscriptions()["items"]
    if change == "cancel":
        assert not followups
    else:
        only, = followups
        assert ("补充甲" in only["aliases"]) == (change == "keep")
        assert not only["last_sync"] and only["last_status"] == "never"
    assert ("补充甲" in _names(ctx)) == (change == "keep")


def test_lookup_disabled_and_offline_repeated_save_keep_available_aliases(api, monkeypatch):
    client, ctx = api
    _actor(ctx)
    service = ctx.search_curate
    lookup = service.lookup_avwiki_aliases
    requests = []

    def respond(request):
        requests.append(1)
        if len(requests) == 1:
            return httpx.Response(200, text="<article><b>渡船甲</b>（别名：补充甲）</article>")
        raise httpx.ReadTimeout("synthetic offline")

    monkeypatch.setattr(service, "lookup_avwiki_aliases",
                        lambda *a, **kw: lookup(*a, **kw, transport=httpx.MockTransport(respond)))
    endpoint = "/api/v1/radar/subscriptions"
    assert client.post(endpoint, json={"kind":"actor", "target_value":"渡船乙", "fetch_avwiki":False}).is_success
    assert not requests
    first = client.post(endpoint, json={"kind":"actor", "target_value":NAME})
    assert first.is_success and first.json()["subscription"]["aliases"] == ["旧名甲"]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE actors SET aliases_json='[]' WHERE canonical_name=?", (NAME,))
    again = client.post(endpoint, json={"kind":"actor", "target_value":NAME, "mode":"full_backfill"})
    assert again.is_success
    assert set(again.json()["subscription"]["aliases"]) == {"旧名甲","补充甲"}
    assert len(requests) == 2


@pytest.mark.parametrize("legacy", [True, False])
def test_partial_actor_results_keep_attempt_in_both_feeds(api, legacy):
    client, ctx = api
    service = ctx.search_curate
    if legacy:
        service.follow_actor(NAME)
    else:
        service.upsert_radar_subscription(kind="actor", target_value=NAME, fetch_avwiki=False)
    rule = service.list_radar_subscriptions()["items"][0]
    assert not rule["last_attempt"]
    service._record_radar_poll(rule, 1, 0, "", 0, set())
    date = "2026-04-04T05:00:00Z"
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE radar_follows SET last_sync=?", (date,))
        conn.execute("UPDATE radar_checks SET last_sync=?", (date,))
        conn.execute("INSERT INTO radar_checks(user_id,kind,target_value,last_attempt,last_sources) "
                     "VALUES(1,'keyword',?,'','keyword-only')", (NAME,))
    service._record_radar_poll(rule, 1, 3, "暂时离线", 1, {"渠道甲"})
    for endpoint, key in (("/api/user/radar", "follows"), ("/api/v1/radar/subscriptions", "items")):
        res = client.get(endpoint)
        assert res.status_code == 200
        row, = res.json()[key]
        assert row["last_attempt"] and row["last_sync"] == date != row["last_attempt"]
        assert (row["last_status"], row["last_fetched"], row["last_added"]) == ("error", 3, 1)
        assert row["last_sources"] == "渠道甲"


def test_feed_refetch_when_unfollowed_during_reads(api, monkeypatch):
    client, ctx = api
    service = ctx.search_curate
    service.follow_actor(NAME)
    previous = service.get_radar_feed

    def unfollow_during_read(**kwargs):
        result = previous(**kwargs)
        service.unfollow_actor(NAME)
        return result

    monkeypatch.setattr(service, "get_radar_feed", unfollow_during_read)
    assert client.get("/api/user/radar").json()["follows"] == []
