"""Cross-category inventory chronology, with independent permissions for each cut."""
from server.providers.base import upsert_catalog_item
from test_subscription_inventory import api
from test_file_facts import library, media, browse


def titles(ctx, n=5):
    with ctx.db.catalog_db() as c:
        library(c,"home")
        library(c,"other")
        c.executemany(
            "INSERT INTO actors(id,canonical_name,aliases_json,creator_kind,updated_at) VALUES(?,?,?,?,?)",
            [(1, "青山", '["晴嵐"]',"cn_selfie","2024-01-01"),
             (2, "North Shore", '["Northwind"]',"western_star","2025-01-02"),
             (3, "小舟", "[]","cn_selfie","2025-01-03")],
        )
        for i in range(n):
            mid = upsert_catalog_item(c,canonical_key=f"LNS-{i:03}",title=f"山间旅行 · 第 {i+1} 天",
              release_date=f"{2025-i%10}-01-02",content_type="cn_selfie",runtime_sec=7260)
            c.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,1)",(mid,))
            sid = media(c,mid,f"/home/山间旅行{i}.mp4",4000000+i,25+i)
            c.execute("UPDATE catalog_sources SET created_at=? WHERE id=?",(f"2024-01-{1+i%28:02}T12:00:00Z",sid))
            if i==0:
                media(c,mid,"/copy/[搬运]旅行.mp4",4000010,24,lib="other")
                c.execute("UPDATE catalog_sources SET created_at='2025-01-02T07:10:00Z' WHERE library_key='other'")
                c.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,3)", (mid,))
            if i==1:
                c.execute("UPDATE catalog_sources SET created_at='2026-05-03T08:00:00Z' WHERE id=?", (sid,))
        for i, (name, file) in enumerate([("海边公路","North.Scene.02"), ("冬日来信","North.Full.Movie"),
                                          ("傍晚散步","North.Dusk"), ("雾天","North.Scene.03.FULL_MOVIE")]):
            mid=upsert_catalog_item(c,canonical_key=f"NOR-{i:03}",title=name,content_type="western",
                                    studio="日出影业",release_date=f"2020-0{i+1}-03",runtime_sec=9600)
            c.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,2)", (mid,))
            media(c,mid,f"/full movie/{file}.mkv",4200000+i,[91,210,195,150][i])
    return n


def test_alias_real_arrival_release_and_no_private_version_leak(api):
    client,ctx=api
    titles(ctx)
    def creators(**kw):
        res=client.get("/api/v1/creators",params=dict(creator_kind="cn_selfie",owned_only=True,**kw))
        assert res.is_success
        return res.json()["items"]
    assert [c["name"] for c in creators(q="晴岚")]==["青山"]
    assert [c["name"] for c in creators(sort="latest_source")]==["青山","小舟"]
    assert [c["name"] for c in creators(sort="recent")]==["小舟","青山"]
    all_rows = []
    for offset in (0,2,4):
        page=client.get("/api/v1/creators/1",params=dict(order="latest_source",limit=2,offset=offset)).json()
        assert len(page["works"])<=2 and page["total"]==5
        all_rows.extend(page["works"])
    assert len({w["id"] for w in all_rows})==5
    assert [w["canonical_key"] for w in all_rows[:2]]==["LNS-001","LNS-000"]
    rep=all_rows[1]
    assert "标注转载" in rep["source_summary"] and "2 份片源" in rep["source_summary"]
    assert rep["file_fact"]["seconds"]==24
    narrow = ctx.creators.get_creator_detail(1,order="latest_source",allowed_library_keys={"home"})
    separate=next(w for w in narrow["works"] if w["canonical_key"]=="LNS-000")
    assert "转载" not in separate["source_summary"] and separate["source_count"]==1
    assert separate["file_fact"]["seconds"]==25 and separate["latest_source_at"].startswith("2024-")
    release=client.get("/api/v1/creators/1?order=release").json()
    assert release["works"][0]["canonical_key"]=="LNS-000"
    assert "搬运" not in str(all_rows)
    assert client.get("/api/v1/creators/1?order=wrong").status_code==422


def test_scene_only_when_explicit_and_studio_follows_private_visibility(api):
    client,ctx=api
    titles(ctx)
    works=client.get("/api/v1/creators/2?order=release").json()["works"]
    by_key={w["canonical_key"]:w["source_summary"] for w in works}
    assert by_key["NOR-000"]=="场景 2 · 1:31"
    assert by_key["NOR-001"]=="整片 · 3:30"
    assert by_key["NOR-002"]=="3:15" and by_key["NOR-003"]=="2:30"
    assert len(browse(client,content_types="western",studio="日出影业"))==4
    private=client.post("/api/v1/groups",json={"name":"Only mine","visibility_mode":"private",
                        "include_keys":["NOR-000"]})
    assert private.is_success
    studios=client.get("/api/v1/creators/studios?content_type=western").json()["items"]
    assert len(studios)==1 and studios[0]["item_count"]==3
    assert len(client.get("/api/v1/creators/2").json()["works"])==3


def test_saved_filter_uses_one_real_matching_version_after_recompute(api):
    client,ctx=api
    titles(ctx)
    params=dict(content_types="cn_selfie",file_min_bytes="4000001",file_max_seconds="25")
    req=client.post("/api/v1/groups",json={"name":"保存实测短片","filter":{"library_query":params}})
    assert req.is_success,req.text[:150]
    group=req.json()["group"]["group_key"]
    assert client.post("/api/v1/groups/recompute").is_success
    assert [r["canonical_key"] for r in browse(client,group_key=group)]==["LNS-000"]
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET duration_sec=31 WHERE library_key='other'")
    assert client.post("/api/v1/groups/recompute").is_success
    assert not browse(client,group_key=group)
    assert not browse(client,**params)


def test_actor_cards_only_linked_cast_and_aliases_match_detail_across_pages(api):
    c, ctx = api
    titles(ctx, 38)
    endpoint = "/api/v1/catalog/items"
    def page(**values):
        reply = c.get(endpoint, params={"limit": 30, **values})
        assert reply.is_success
        data = reply.json()
        return data["total"], [s["id"] for s in data["items"]]

    first = page(actor_id=1)
    assert first[0] == 38 and len(first[1]) == 30
    assert first == page(actor="青山") == page(actor="晴岚") == page(actor="晴嵐")
    remaining = page(actor_id=1, offset=30)
    assert len(remaining[1]) == 8 and set(remaining[1]).isdisjoint(first[1])
    assert page(actor="North Shore") == page(actor="Northwind") == page(actor_id=2)
    assert page(actor="North Shore")[0] == 4
    assert not ctx.query_builder.query_items(dict(actor="Northwind"), user_id=1,
                                             allowed_library_keys={"other"})["items"]
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE actors SET aliases_json='[\"Northwind\"]' WHERE id=3")
    assert page(actor="Northwind")[0] == 0
    assert page(actor_id=2)[0] == 4
