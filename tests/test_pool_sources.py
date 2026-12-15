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
