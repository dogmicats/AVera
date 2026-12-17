"""Catalog and discovery share a visible per-version inventory."""
import json
from test_subscription_inventory import api, upsert_catalog_item, upsert_catalog_source
from test_drama_watching import add, library, inventory
from test_drama_library import _board, _data


def fixture(ctx):
    with ctx.db.catalog_db() as c:
        library(c, "home")
        library(c, "cloud", "/mounted", True)
    _board(ctx, title="通勤", numbers=range(1, 9))
    add(ctx, 1, mounted=True)
    iid, sid = add(ctx, 2, mounted=True)
    add(ctx, 4, mounted=True)
    return iid, sid


def test_same_episode_two_copies_one_position(api):
    c, ctx = api
    iid, sid = fixture(ctx)
    assert c.post("/api/user/history", json=dict(metadata_id=iid, position=26, duration=150, file_key=f"f{sid}")).is_success
    for count in [1, 2]:
        group, = inventory(c)
        catalog = _data(c)["shelf"]
        assert group["total"] == 3 and group["listed"] == 8 and group["key"] == catalog["key"]
        assert catalog["episodes"] == group["episodes"]
        assert len(catalog["episodes"][0]["versions"]) == count
        assert "00:26" in catalog["summary"] and group["resume"]["position"] == 26
        assert [ep["number"] for ep in group["episodes"] if ep["missing"]] == [3, 5, 6, 7, 8]
        if count == 1:
            add(ctx, 1, edition=" HD")
    assert {v["where"] for v in catalog["episodes"][0]["versions"]} == {"网盘", "本地"}


def wall(ctx, art, size):
    with ctx.db.catalog_db() as c:
        actor = c.execute("INSERT INTO actors(canonical_name,creator_kind,updated_at) VALUES('旅行日志','cn_selfie','')").lastrowid
        for n in range(size):
            iid = upsert_catalog_item(c, canonical_key=f"WALL-{n}", content_type="cn_selfie",title=f"散步 {n}")
            c.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (iid,actor))
            upsert_catalog_source(c,item_id=iid,provider="local",library_key="home",file_path=f"/sample/{n}.mp4",
                                  duration_sec=300,is_online=True)
            if n == 0:
                c.execute("UPDATE catalog_items SET extrafanart_json=?,updated_at='2001' WHERE id=?", (json.dumps([str(art)]),iid))
        return actor


def test_only_oldest_work_has_art(api,tmp_path):
    c,ctx = api
    art = tmp_path / "sample.jpg"
    art.write_bytes(b"available")
    actor = wall(ctx,art,121)
    card, = ctx.creators.list_creators(creator_kind="cn_selfie",owned_only=True)["items"]
    assert card["preview_images"] and card["measured_count"] == 121
    assert card["measured_seconds"] == 36300
    assert not ctx.creators.list_creators(creator_kind="cn_selfie",owned_only=True,allowed_library_keys={"other"})["items"]
