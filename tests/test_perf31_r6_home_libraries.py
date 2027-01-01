"""Scan bookkeeping cannot change home membership or recommendation evidence."""
from types import SimpleNamespace

from server import cache
from server.ai import daily_curator as daily
from server.ai.gallery import library
from server.compat import router
from test_gallery_explorer import sample
from test_subscription_inventory import api


def _library(ctx):
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
                     "VALUES('studio','Studio','local','/sample','today','today')")


def test_home_revisit_keeps_rankings_after_scan_time_update_only(api, monkeypatch):
    client, ctx = api
    _library(ctx)
    iid, _ = sample(ctx, "DAILY-001", ["office"])
    sample(ctx, "DAILY-002", ["hotel"], i=1)
    now = [1000.]
    clock = SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr(cache, "time", clock)
    monkeypatch.setattr(router, "time", clock)
    locations, computes = [], []
    locate = library.StillChecks.locate
    compute = ctx.search_curate._compute_daily_recommendations

    def trace(self, ref):
        locations.append(ref)
        return locate(self, ref)

    def rerank(**kwargs):
        computes.append(kwargs["user_id"])
        return compute(**kwargs)

    monkeypatch.setattr(library.StillChecks, "locate", trace)
    monkeypatch.setattr(ctx.search_curate, "_compute_daily_recommendations", rerank)
    endpoint = "/api/user/home"
    first = client.get(endpoint).raise_for_status().json()
    assert first["daily"] and locations and computes
    original = ctx.search_curate._daily_source_facts(None)
    locations.clear()
    computes.clear()
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE libraries SET last_scan_at='later',updated_at='later'")
    now[0] += 65
    again = client.get(endpoint).raise_for_status().json()
    assert [r["id"] for r in again["daily"]] == [r["id"] for r in first["daily"]]
    assert not locations and not computes
    assert ctx.search_curate._daily_source_facts(None) is original

    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE libraries SET name='Moved', root_path='/new'")
    updated = client.get(endpoint).raise_for_status().json()
    assert updated["libraries"][0]["name"] == "Moved"
    assert computes and locations and ctx.search_curate._daily_source_facts(None) is not original
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO smart_groups(id,group_key,name,visibility_mode,created_at,updated_at) "
                     "VALUES(1,'hide','Hidden','private','now','now')")
        conn.execute("INSERT INTO group_members(group_id,item_id) VALUES(1,?)", (iid,))
    restricted = client.get(endpoint).raise_for_status().json()
    assert all(item["id"] != iid for item in restricted["daily"])
    locations.clear()
    computes.clear()
    client.get(endpoint + "?fresh=1").raise_for_status()
    assert computes and locations


def test_home_inputs_cover_provider_config_and_library_identity(api):
    _, ctx = api
    _library(ctx)
    for field, value in (("config_json", '{"default_content_type":"anime"}'),
                         ("provider", "strm"), ("library_key", "another"), ("id", 9)):
        before = daily.home_inputs(ctx.db, 1)
        with ctx.db.catalog_db() as conn:
            conn.execute(f"UPDATE libraries SET {field}=?", (value,))
        assert before != daily.home_inputs(ctx.db, 1), field


def test_cloud_change_and_library_revocation_cannot_reuse_a_warm_home(api):
    from test_work_library import second
    client, ctx = api
    _library(ctx)
    iid, _ = sample(ctx, "LOCAL-001", ["office"])
    viewer = second(client, admin=False)
    with ctx.db.user_db() as conn:
        conn.execute("""UPDATE users SET allowed_library_ids_json='["studio"]' WHERE username='viewer'""")

    def home():
        return client.get("/api/user/home", headers=viewer).raise_for_status().json()

    assert home()["total_items"] == 1
    assert not ctx.search_curate._daily_source_facts({"studio"})[1]
    with ctx.db.catalog_db() as conn:
        conn.execute("""UPDATE libraries SET config_json='{"is_cloud_mount":true}'""")
    assert home()["libraries"][0]["is_cloud_mount"]
    assert ctx.search_curate._daily_source_facts({"studio"})[1] == {iid}
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
    denied = home()
    assert denied["total_items"] == 0 and not denied["libraries"] and not denied["daily"]
