"""Authenticated actor gaps, time facets and explicit, non-replayable handoff."""
from concurrent.futures import ThreadPoolExecutor

from server.db.connection import utc_now_iso
from test_subscription_inventory import api, _catalog
from test_work_library import full, feed, second
from test_download_center import BASE, ED, RIGHT, txn
from test_download_selection import scoped, grant, bind, sent, wake

KEY = "PIER-120"
NAME = "测试演员甲"
LINK = ED.replace("sample.mkv", "PIER-120.mkv")


def seed(c, ctx):
    _catalog(ctx, KEY)
    with ctx.db.catalog_db() as db:
        aid = db.execute("INSERT INTO actors(canonical_name,aliases_json,updated_at) VALUES(?,?,?)",
                         (NAME, "[]", utc_now_iso())).lastrowid
    ctx.search_curate.follow_actor(NAME)
    for k in [KEY, "PIER-121", "PIER-122", "PIER-123"]:
        ctx.search_curate.ingest_radar_candidate(NAME, k, "示例作品 " + k, release_date="2020-05-03")
    ctx.search_curate.ingest_radar_candidate("测试演员乙", KEY, "合演")
    feed(c, [dict(full(KEY), release_date="2020-05-03"), full("PIER-121")], historical=True)
    feed(c, [full("PIER-122"), full("PIER-124")], source="rss:同期")
    feed(c, [full(KEY)], source="rss:同期")
    with txn(ctx) as db:
        db.execute("UPDATE subscription_pool_items SET created_at='2020-01-01T00:00:00Z' WHERE canonical_key=?", (KEY,))
        db.execute("UPDATE subscription_pool_items SET decision='wanted' WHERE canonical_key=?", (KEY,))
        db.execute("INSERT INTO radar_items(user_id,actor_key,kind,canonical_key,state,meta_json,updated_at) "
                   "VALUES(1,'测试演员丙','actor','PIER-122','folded_compilation','{}',?)", (utc_now_iso(),))
        db.execute("INSERT INTO sniff_scoped(user_id,canonical_key,protocol,title,uri,created_at) "
                   "VALUES(1,?,'ed2k','测试文件',?,?)", (KEY, LINK, utc_now_iso()))
    return aid


def test_gap_counts_across_actors_and_feeds(api):
    c, ctx = api
    aid = seed(c, ctx)
    def view(**opts):
        r = c.get("/api/v1/pool/items", params={"gap_actor": aid, **opts})
        assert r.status_code == 200
        return r.json()
    data = view(limit=1)
    assert data["scope"] == dict(actor=NAME, total=4, visible=2, folded=1, excluded=1)
    assert data["total"] == data["source_counts"]["all"] == 2 and len(data["items"]) == 1
    assert view(gap_actor=0)["scope"]["total"] == 4
    assert view(gap_actor=99999)["total"] == 0
    assert view(state="folded_compilation")["total"] == 1
    assert view(state="wanted")["items"][0]["canonical_key"] == KEY
    assert view(discovered_after="2021-01-01T00:00:00Z")["total"] == 1
    assert view(release_window="past")["total"] == 1
    radar = c.get("/api/user/radar", params={"actor_id":aid, "include_picks":True}).json()
    assert radar["tab_counts"]["all"] == data["scope"]["total"]
    assert radar["tab_counts"]["wanted"] == 1
    labels = {r["canonical_key"]:r["pick_state"] for r in radar["items"]}
    assert labels["PIER-122"] == "folded_compilation" and labels["PIER-123"] == "unlisted"
    assert view(search="PIER-120")["total"] == 1
    for name, count in data["source_counts"].items():
        if name.startswith("@feed."):
            assert view(source_channel=name)["total"] == count
    headers = second(c)
    assert c.get("/api/v1/pool/items", params={"gap_actor":aid}, headers=headers).json()["total"] == 0
    assert c.get("/api/v1/pool/items?discovered_after=invalid").status_code == 422


def test_exact_ed2k_concurrent_replay_and_isolation(scoped):
    c, ctx, _, iid = scoped
    seed(c, ctx)
    grant(ctx)
    bind(c, RIGHT)
    receiver = ctx.plugins._download_providers[RIGHT]["handler"]
    saved = c.post(BASE+"/links/save", json=dict(origin="sniff", canonical_key=KEY, selected_uri=LINK)).json()
    assert not sent(receiver)
    draft = dict(link_id=saved["id"], provider=RIGHT,
                 selection_revision=c.get(BASE+"/choices").json()["selection"]["revision"])
    plan = c.post(BASE+"/preview", json={"picks":[draft]}).json()["items"][0]
    assert plan["can_confirm"] and plan["number"] == KEY
    body = dict(draft, plan_revision=plan["revision"])
    def click(_):
        return c.post(BASE+"/selections", json=body).status_code
    with ThreadPoolExecutor(2) as workers:
        codes = list(workers.map(click, [1,2]))
    assert sorted(codes) == [200,409]
    assert wake(ctx) == 1
    assert click(0) == 409
    assert [r["uri"] for r in sent(receiver)] == [LINK]
    status = BASE+"/work-status"
    assert c.post(status,json={"number":KEY}).json()["task"]
    with txn(ctx) as db:
        db.execute("UPDATE download_tasks SET state='needs_review' WHERE user_id=1 AND canonical_key=?", (KEY,))
    assert c.post(status,json={"number":KEY}).json()["task"]["state"] == "needs_review"
    assert click(0) == 409 and len(sent(receiver)) == 1
    assert c.post(status,json={"number":KEY},headers=second(c)).json()["task"] is None


def test_discovery_boundary_independent_from_release_and_source_counts(api):
    c, ctx = api
    entries = [dict(full(f"HILL-{n:03d}"), release_date="2020-05-15") for n in range(40)]
    feed(c, entries)
    feed(c, [entries[1],entries[2]], source="rss:另一个来源")
    feed(c, [dict(full("HILL-042"), release_date="")], source="rss:无日期来源")
    with txn(ctx) as db:
        db.execute("UPDATE subscription_pool_items SET created_at='2024-04-08T16:00:00.000Z'")
        db.execute("UPDATE subscription_pool_items SET created_at='2024-04-08T15:59:59Z' WHERE canonical_key='HILL-000'")
    def load(**kw):
        result = c.get("/api/v1/pool/items", params=dict(discovered_after="2024-04-09T00:00:00+08:00",
                                                        release_window="past", limit=3, **kw))
        assert result.is_success
        return result.json()
    result = load()
    assert result["total"] == 39 and result["has_more"]
    assert result["counts"]["all"] == result["source_counts"]["all"] == 39
    assert len(load(offset=36)["items"]) == 3 and not load(offset=36)["has_more"]
    for ch, count in result["source_counts"].items():
        if ch != "all":
            assert load(source_channel=ch)["total"] == count
    assert load(source_channel="@feed.invalid")["total"] == 0
    assert c.get("/api/v1/pool/items?release_window=unknown").json()["total"] == 1
    feed(c,[entries[0]],source="rss:同步补查")
    assert load()["total"] == 39


def test_gap_does_not_include_offline_owned_work_or_bypass_user_permissions(api):
    from test_subscription_inventory import _source
    c, ctx = api
    aid = seed(c,ctx)
    with ctx.db.catalog_db() as db:
        iid = db.execute("SELECT id FROM catalog_items WHERE canonical_key=?", (KEY,)).fetchone()[0]
    _source(ctx, iid, "original", online=False)
    data = c.get("/api/v1/pool/items", params={"gap_actor":aid}).json()
    radar = c.get("/api/user/radar", params={"actor_id":aid, "include_picks":True}).json()
    assert data["scope"]["total"] == radar["tab_counts"]["all"] == 3
    assert all(item["canonical_key"] != KEY for item in data["items"])
    who = second(c,admin=False)
    with txn(ctx) as db:
        db.execute("UPDATE users SET can_download=0 WHERE id=2")
    response = c.post(BASE+"/work-status", json={"number":KEY}, headers=who)
    assert response.status_code == 403 and KEY not in response.text
    assert c.get("/api/v1/pool/items", params={"gap_actor":aid}, headers=who).json()["total"] == 0
