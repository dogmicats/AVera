"""Historical delivery provenance is a read-time projection, never a migration of decisions."""
import json

from test_subscription_inventory import api

LIST = "/api/v1/pool/items"


def ed(i: int, name="video"):
    return f"ed2k://|file|{name}{i}.mp4|60000000|{i:032x}|/"


def insert(u, i, *, link=None, channel="manual_mcp", decision="pending", note=""):
    u.execute("INSERT INTO subscription_pool_items(canonical_key,channel,decision,meta_json,ingest_note,"
              "created_at,updated_at) VALUES (?,?,?,?,?,'same','same')",
              (f"FERRY-{i:03d}", channel, decision,
               json.dumps({"title": f"航次{i}", "links": [link or ed(i)]}), note))


def listing(c, channel, **params):
    r = c.get(LIST, params=dict(source_channel=channel, **params))
    assert r.is_success
    return r.json()


def test_wanted_auto_download_intent_is_preserved(api):
    c, ctx = api
    with ctx.db.user_db() as u:
        insert(u, 50)
        item_id = u.execute("SELECT id FROM subscription_pool_items WHERE canonical_key='FERRY-050'").fetchone()[0]
    result = c.post(f"/api/v1/pool/items/{item_id}/decide", json={"decision": "want", "auto_download": True})
    assert result.is_success, result.text
    with ctx.db.user_db() as u:
        assert json.loads(u.execute("SELECT meta_json FROM subscription_pool_items WHERE id=?", (item_id,)).fetchone()[0])["auto_download"] is True
    result = c.put(f"/api/v1/pool/items/{item_id}/target", json={"target": None})
    assert result.is_success, result.text
    with ctx.db.user_db() as u:
        assert json.loads(u.execute("SELECT meta_json FROM subscription_pool_items WHERE id=?", (item_id,)).fetchone()[0])["auto_download"] is True


def _ready_receiver(client, ctx):
    from test_download_center import BASE, LEFT, attach, connect
    attach(ctx)
    connect(client)
    assert client.post(BASE + "/routes", json={"protocol": "ed2k", "provider": LEFT, "previous": ""}).is_success


def test_dispatch_ready_reserves_once(api):
    client, ctx = api
    _ready_receiver(client, ctx)
    with ctx.db.user_db() as u:
        insert(u, 51, link=ed(51, "FERRY-051-"), decision="wanted")
    first = client.post('/api/v1/pool/wanted/dispatch-ready', json={"limit": 50})
    assert first.is_success, first.text
    assert first.json()["dispatched"] == 1, first.json()
    second = client.post('/api/v1/pool/wanted/dispatch-ready', json={})
    assert second.json()["dispatched"] == 0 and second.json()["skipped"] >= 1
    with ctx.db.user_db() as u:
        assert u.execute("SELECT count(*) FROM download_tasks WHERE canonical_key='FERRY-051'").fetchone()[0] == 1


def test_recheck_dispatches_only_opted_in(api, monkeypatch):
    client, ctx = api
    _ready_receiver(client, ctx)
    with ctx.db.user_db() as u:
        insert(u, 52, decision="wanted")
        u.execute("UPDATE subscription_pool_items SET meta_json=? WHERE canonical_key='FERRY-052'",
                  (json.dumps({"title": "FERRY-052", "auto_download": True}),))
    def sniff(ck, **kwargs):
        with ctx.db.user_db() as u:
            u.execute("INSERT INTO sniff_scoped(user_id,canonical_key,uri,source_plugin,created_at) VALUES(1,?,?,?,?)",
                      (ck, ed(52, "FERRY-052-"), "test", "today"))
    monkeypatch.setattr(ctx.sniffer, 'sniff_for_item', sniff)
    response = client.post('/api/v1/pool/wanted/recheck', json={"limit": 6})
    assert response.is_success, response.text
    assert response.json()["newly_matched"] == 1
    assert response.json()["auto_dispatched"] == 1


def test_auto_dispatch_rechecks_opt_in_in_reservation(api, monkeypatch):
    from server.ingest.pool import dispatch_ready_wanted_items
    client, ctx = api
    _ready_receiver(client, ctx)
    with ctx.db.user_db() as u:
        insert(u, 53, link=ed(53, "FERRY-053-"), decision="wanted")
        row = u.execute("SELECT id,meta_json FROM subscription_pool_items WHERE canonical_key='FERRY-053'").fetchone()
        meta = json.loads(row[1]); meta["auto_download"] = True
        u.execute("UPDATE subscription_pool_items SET meta_json=? WHERE id=?", (json.dumps(meta), row[0]))
    original = ctx.downloads.planning.select
    def revoke(uid, **kwargs):
        with ctx.db.user_db() as u:
            meta["auto_download"] = False
            u.execute("UPDATE subscription_pool_items SET meta_json=? WHERE id=?", (json.dumps(meta), row[0]))
        return original(uid, **kwargs)
    monkeypatch.setattr(ctx.downloads.planning, "select", revoke)
    result = dispatch_ready_wanted_items(ctx, 1, item_ids=[row[0]], only_auto_download=True)
    assert result["dispatched"] == 0
    with ctx.db.user_db() as u:
        assert not u.execute("SELECT 1 FROM download_tasks WHERE canonical_key='FERRY-053'").fetchone()


def test_concurrent_dispatch_keeps_one_reservation(api):
    from concurrent.futures import ThreadPoolExecutor
    from server.ingest.pool import dispatch_ready_wanted_items
    client, ctx = api
    _ready_receiver(client, ctx)
    with ctx.db.user_db() as u:
        insert(u, 54, link=ed(54, "FERRY-054-"), decision="wanted")
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: dispatch_ready_wanted_items(ctx, 1), range(2)))
    assert sum(r["dispatched"] for r in results) == 1
    with ctx.db.user_db() as u:
        assert u.execute("SELECT count(*) FROM download_tasks WHERE canonical_key='FERRY-054'").fetchone()[0] == 1


def test_dispatch_skips_nonmatching_target(api):
    client, ctx = api
    _ready_receiver(client, ctx)
    with ctx.db.user_db() as u:
        insert(u, 55, link=ed(55, "FERRY-055-"), decision="wanted")
        u.execute("UPDATE subscription_pool_items SET meta_json=? WHERE canonical_key='FERRY-055'",
                  (json.dumps({"links": [ed(55, "FERRY-055-")], "wait_target": {"subtitled": True}}),))
    result = client.post('/api/v1/pool/wanted/dispatch-ready', json={}).json()
    assert result["dispatched"] == 0 and result["skipped"] == 1
    with ctx.db.user_db() as u:
        assert not u.execute("SELECT 1 FROM download_tasks WHERE canonical_key='FERRY-055'").fetchone()


def test_historical_provenance_never_relabels_from_title_alone(api):
    c, ctx = api
    with ctx.db.user_db() as u:
        for n in range(1, 13):
            insert(u, n, decision="wanted" if n == 1 else "pending")
        insert(u, 14, note="手动记录")
        insert(u, 15, channel="rss_forum")
        for i in range(1, 12):
            uri = ed(i, "new") if i == 7 else ed(i)
            if i == 9:
                uri = uri.replace("60000000", "80000000")
            u.execute("INSERT INTO sniff_scoped(user_id,canonical_key,uri,source_plugin,created_at) "
                      "VALUES(?,?,?,?,'same')",
                      (2 if i == 10 else 1, f"FERRY-{i:03d}", uri, "rss:订阅甲" if i != 11 else "manual"))
        baseline = list(map(tuple, u.execute("SELECT * FROM subscription_pool_items ORDER BY id")))
    part = listing(c, "rss_forum", limit=4)
    assert part["legacy_sources"] == {"matched": 8, "unconfirmed": 4}
    assert part["total"] == 9 and part["has_more"]
    more = listing(c, "rss_forum", limit=5, offset=4)
    assert more["total"] == 9 and not more["has_more"]
    assert [row["canonical_key"] for row in part["items"] + more["items"]] == [
        f"FERRY-{n:03d}" for n in (15, 8, 7, 6, 5, 4, 3, 2, 1)]
    assert "订阅甲" in part["items"][2]["source_label"]
    assert [r["canonical_key"] for r in listing(c, "manual_mcp")["items"]] == ["FERRY-014"]
    assert listing(c, "@history", search="ferry-009")["total"] == 1
    assert listing(c, "@history", search="航次12")["total"] == 1
    assert listing(c, "@history", search="%")["total"] == 0
    assert listing(c, "rss_forum", state="new")["total"] == 8
    stats = {x["channel"]: x for x in c.get("/api/v1/pool/channels").json()["channels"]}
    assert stats["@history"]["read_only"] and stats["@history"]["pending_count"] == 4
    assert stats["manual_mcp"]["pending_count"] == 1
    assert stats["rss_forum"]["wanted_count"] == 1
    assert stats["rss_forum"]["pending_count"] == 8
    with ctx.db.user_db() as u:
        assert list(map(tuple, u.execute("SELECT * FROM subscription_pool_items ORDER BY id"))) == baseline


def test_localized_feed_reuses_historic_row_and_retains_defer(api):
    c, ctx = api
    with ctx.db.user_db() as u:
        insert(u, 11, decision="deferred")
        u.execute("INSERT INTO sniff_scoped(canonical_key,uri,source_plugin,created_at) "
                  "VALUES('FERRY-011',?,'rss:订阅甲','today')", (ed(11),))
    res = c.post("/api/v1/pool/import-batch", json={"source_channel": "rss:订阅甲", "items": [
        {"number": "FERRY-011", "links": [ed(11)]}, {"number": "FERRY-012", "links": [ed(12)]}
    ]})
    assert res.is_success
    assert listing(c, "manual_mcp")["total"] == 0
    rows = listing(c, "rss_forum")["items"]
    assert len(rows) == 2
    old, new = sorted(rows, key=lambda r: r["canonical_key"])
    assert old["state"] == "deferred" and new["source_label"] == "订阅甲"
    assert old["id"] != new["id"] and new["source_channel"] == "rss_forum"
