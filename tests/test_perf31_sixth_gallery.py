"""Gallery reuse must not change owner-visible counts, credits or access."""
import json

from server.ai.gallery import explorer, library
from test_gallery_explorer import get, has, sample
from test_perf31_gallery_library_inputs import register
from test_source_clues import viewer
from test_subscription_inventory import api


def test_scan_tick_and_unrestricted_source_status_skip_projection(api, monkeypatch):
    client, ctx = api
    register(ctx)
    for i in range(4):
        sample(ctx, f"TICK-{i}", ["office"], i=i)
    before = get(client, q=has("office"))
    assert before["total"] == 4

    def unexpected(*args):
        raise AssertionError("re-read an unchanged work projection")

    reasons = []
    monkeypatch.setattr("server.load_metrics.album_cause", reasons.append)
    monkeypatch.setattr(library, "_solo_actor", unexpected)
    for update in ("UPDATE libraries SET last_scan_at='now'",
                   "UPDATE catalog_sources SET is_online=0"):
        with ctx.db.catalog_db() as db:
            db.execute(update)
        current = get(client, q=has("office"))
        assert current["revision"] != before["revision"]
        assert current["photos"] == before["photos"]
        before = current
    assert reasons == [4096, 4096]


def test_source_move_removes_restricted_work_even_on_scan_tick(api):
    client, ctx = api
    lid = register(ctx)
    sample(ctx, "RESTRICTED", ["office"])
    reader = viewer(client)
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET allowed_library_ids_json=? WHERE username='viewer'",
                   (json.dumps([str(lid)]),))
    url = get(client, q=has("office"), who=reader)["photos"][0]["url"]
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET last_scan_at='now'")
        db.execute("UPDATE catalog_sources SET library_key='outside'")
    assert get(client, q=has("office"), who=reader)["total"] == 0
    assert client.get(url, headers=reader).status_code == 404


def test_scan_tick_observes_changed_actor_gender(api):
    client, ctx = api
    register(ctx)
    sample(ctx, "CREDIT", ["office"])
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO actors(canonical_name,gender,updated_at) VALUES('B','male','t')")
        db.execute("UPDATE catalog_items SET actors_json=?", (json.dumps(["A", "B"]),))
    assert get(client, q=has("office"))["photos"][0]["solo_actor"] == "A"
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE actors SET gender='female' WHERE canonical_name='B'")
        db.execute("UPDATE libraries SET last_scan_at='now'")
    assert get(client, q=has("office"))["photos"][0]["solo_actor"] == ""


def test_counts_and_tabs_share_the_exact_index_with_mixed_works(api, monkeypatch):
    client, ctx = api
    sample(ctx, "ONE", ["office"])
    sample(ctx, "ONE-SECOND", key="ONE", i=1)
    sample(ctx, "TWO", i=2)
    page = get(client)
    assert page["coverage"] == {"works": 2, "themed": 1, "unthemed": 2}

    def unexpected(*args):
        raise AssertionError("rebuilt the tab union for an unchanged index")

    monkeypatch.setattr(explorer, "_tab_names", unexpected)
    scene = get(client, view="scene")
    assert scene["coverage"] == page["coverage"] and scene["tabs"] == page["tabs"]
    results = get(client, q=has("office"))
    assert results["coverage"] is None and results["tabs"] == page["tabs"]
