"""DB versions do not change when a file is replaced in place."""
from server.ai.daily_curator import load_visual_signals
from test_gallery_explorer import sample
from test_subscription_inventory import api
from test_wardrobe_gallery_bridge import actor, credit


def test_only_changed_visual_proof_is_invalidated_and_restored(api, monkeypatch):
    client, ctx = api
    monkeypatch.setattr(ctx.vision, "_kick_actor_wardrobe_bg", lambda *args: None)
    aid = actor(ctx, "周晴")
    iid, first = sample(ctx, "SHOT-1", people=[["short-hair"]])
    other, second = sample(ctx, "SHOT-2", people=[["long-hair"]], i=2)
    credit(ctx, iid, ["周晴"])
    credit(ctx, other, ["周晴"])
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'SHOT-1','today')")
    before = first.read_bytes()
    version = ctx.db.version("still_attrs")

    def check(present):
        signals = load_visual_signals(ctx.db, 1, ["SHOT-1", "SHOT-2"])
        assert bool(signals["user_term_weights"].get("short-hair")) == present
        assert "long-hair" in signals["ck_terms"]["SHOT-2"]
        assert ("short-hair" in signals["ck_terms"].get("SHOT-1", ())) == present
        terms = client.get(f"/api/user/actors/{aid}/wardrobe").json()["dimensions"]["look"]
        tags = {tag for group in terms for tag in group["term_ids"]}
        assert "long-hair" in tags and ("short-hair" in tags) == present
        assert client.get("/api/v1/filter/facets").json()["counts"]["has_visual"] == 1 + present
        items = client.get("/api/user/browse", params={"visual_terms": "short-hair"}).json()["items"]
        assert [r["number"] for r in items] == (["SHOT-1"] if present else [])
        assert ctx.db.version("still_attrs") == version

    check(True)
    first.write_bytes(second.read_bytes())
    check(False)
    first.write_bytes(before)
    check(True)
