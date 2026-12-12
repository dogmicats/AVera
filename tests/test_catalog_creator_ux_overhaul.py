"""Catalog and Creator Hub regressions through authenticated, isolated app requests."""

import json

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from server.db.connection import utc_now_iso
from server.media.cn_parser import parse_cn_metadata


BASE = "/api/v1"
BATCH = BASE + "/catalog/items/batch"
CREATORS = BASE + "/creators"


@pytest.mark.parametrize("stem,expected", [
    ("fulibl.net (103)", "LoveLolita #103"),
    ("FULIBL.NET 104", "LoveLolita #104"),
    ("fulibl.net（105）", "LoveLolita #105"),
    ("guochan2048.com-旅行HD增强版（x1080x.com）(第一视角)", "旅行 (第一视角)"),
    ("my.club-旅行(abc.site)（下篇）", "旅行 （下篇）"),
    ("旅行HD增强版（下篇）", "旅行HD增强版（下篇）"),
])
def test_cn_cleanup(stem, expected):
    assert parse_cn_metadata(f"LoveLolita/{stem}.mp4")["title"] == expected


def test_cn_cleanup_skips_numeric_subfolder():
    assert parse_cn_metadata("国产/【LoveLolita】/2/fulibl.net (103).mp4", "国产")["title"] == "LoveLolita #103"


@pytest.fixture
def catalog(tmp_path):
    app = create_app(AveraSettings(
        db_dir=tmp_path / "db", assets_dir=tmp_path / "assets", plugins_dir=tmp_path / "plugins",
        signing_secret="test-catalog-creator-ux-isolated-local", cookie_secure=False,
        sandbox_mode=True, sandbox_limit=0, watchdog_interval_sec=3600,
    ))
    client = TestClient(app)
    login = {"username": "admin", "password": "Password123!"}
    assert client.post(BASE + "/auth/setup", json=login).is_success
    client.headers["X-AVera-CSRF"] = client.post(BASE + "/auth/login", json=login).json()["csrf_token"]
    db = app.state.ctx.db
    now = utc_now_iso()
    with db.catalog_db() as conn:
        conn.execute("INSERT INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
                     "VALUES('test','欧美','local','/media/DumpRoot',?,?)", (now, now))
        for i in range(1, 7):
            title = ("The Girl and emp Arbitrary Word [River Lane] 【Orion】 @NorthWind" if i < 5
                     else "fulibl.net guochan2048.com-（x1080x.com） UniqueDomain.icu MOMO The and Girl emp")
            conn.execute("INSERT INTO catalog_items(id,canonical_key,title,content_type,release_date,studio,"
                         "created_at,updated_at,locked_fields_json) VALUES(?,?,?,?,?,?,?,?,?)",
                         (i, f"FP-{i}", title, "western" if i < 5 else "cn_selfie",
                          f"2025-01-0{i}", "Studio", now, now, '["title"]'))
            folder = "Jane Smith/" if i <= 2 else ""
            conn.execute("INSERT INTO catalog_sources(item_id,provider,library_key,file_path,created_at,updated_at) "
                         "VALUES(?,'local','test',?,?,?)", (i, f"/media/DumpRoot/{folder}Arbitrary{i}.mp4", now, now))
    yield client, db
    client.close()


def test_suggestions_and_ignore(catalog):
    client, db = catalog

    def candidates():
        return {s["suggested_key"] for s in client.get(CREATORS + "/suggestions").json()["items"]}

    assert candidates() == {"northwind", "river lane", "orion", "jane smith", "momo"}
    for token in (" @NorthWind ", "northwind"):
        assert client.post(CREATORS + "/dismiss-suggestion", json={"token": token}).is_success
    assert "northwind" not in candidates()
    with db.catalog_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM creator_blocklist WHERE token_norm='northwind'").fetchone()[0] == 1


def batch(client, action, ids=(1, 2), **kwargs):
    res = client.post(BATCH, json=dict(action=action, item_ids=ids, **kwargs))
    assert res.is_success, res.text
    return res.json()["affected"]


def test_assign_unlink_and_index(catalog):
    client, db = catalog
    assert batch(client, "assign_creator", creator_name="River") == 2
    cr = client.get(CREATORS).json()["items"][0]
    cid = cr["id"]
    assert batch(client, "assign_creator", [2, 2], creator_id=cid) == 0
    assert batch(client, "assign_creator", [1], creator_name="Other") == 1
    assert client.get(BASE + f"/catalog/items?actor_id={cid}").json()["total"] == 2
    detail = client.get(f"{CREATORS}/{cid}").json()
    assert [w["id"] for w in detail["works"]] == [2, 1]
    assert detail["works"][0]["release_date"] == "2025-01-02"
    assert detail["works"][0]["studio"] == "Studio"
    with db.catalog_db() as conn:
        assert conn.execute("SELECT actors_text FROM catalog_fts WHERE rowid=1").fetchone()[0] == "River Other"
        conn.execute("UPDATE catalog_items SET actors_json=? WHERE id=1", ('["rIVer","Other"]',))
    res = client.delete(f"{CREATORS}/{cid}/works/1")
    assert res.json() == {"ok": True, "creator_id": cid, "item_id": 1, "remaining_count": 1}
    assert client.get(BASE + f"/catalog/items?actor_id={cid}").json()["total"] == 1
    with db.catalog_db() as conn:
        assert not conn.execute("SELECT 1 FROM item_actors WHERE item_id=1 AND actor_id=?", (cid,)).fetchone()
        assert json.loads(conn.execute("SELECT actors_json FROM catalog_items WHERE id=1").fetchone()[0]) == ["Other"]
        assert conn.execute("SELECT actors_text FROM catalog_fts WHERE rowid=1").fetchone()[0] == "Other"


def test_creator_sort_filter_paging_and_detail_cap(catalog):
    client, db = catalog
    with db.catalog_db() as conn:
        conn.executemany("INSERT INTO actors(id,canonical_name,creator_kind,updated_at) VALUES(?,?,?,?)", [
            (1, "Zed", "western_performer", "2025-02-01"), (2, "Alice", "western_star", "2025-01-01"),
            (3, "Bob", "cn_selfie", "2025-03-01"),
        ])
        conn.executemany("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", [(1, 1), (2, 1), (3, 2)])
    for sort, ids in [("count_desc", [1, 2, 3]), ("name_asc", [2, 3, 1]), ("recent", [3, 1, 2])]:
        data = client.get(CREATORS, params={"sort": sort}).json()
        assert [c["id"] for c in data["items"]] == ids
    for kind in ("western_star", "western_performer"):
        data = client.get(CREATORS, params={"creator_kind": kind, "offset": 1, "limit": 1}).json()
        assert data["total"] == 2 and [c["id"] for c in data["items"]] == [2]
    with db.catalog_db() as conn:
        for i in range(120):
            iid = conn.execute("INSERT INTO catalog_items(canonical_key,created_at,updated_at) VALUES(?,'','')",
                               (f"extra-{i}",)).lastrowid
            conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,1)", (iid,))
    detail = client.get(CREATORS + "/1").json()
    assert detail["creator"]["item_count"] == 122 and len(detail["works"]) == 120


def test_batch_types_collection_group_and_validation(catalog):
    client, db = catalog
    for ids in ([], [1] * 201, [1, 999]):
        assert client.post(BATCH, json=dict(action="assign_creator", item_ids=ids, creator_name="Invalid")).is_error
    assert client.get(CREATORS).json()["total"] == 0
    assert client.post(BATCH, json=dict(action="set_content_type", item_ids=[1], content_type="bogus")).status_code == 400
    assert batch(client, "set_content_type", content_type="anime") == 2
    client.post(BASE + "/collections", json={"name": "Weekend"}).raise_for_status()
    cid = client.get(BASE + "/collections").json()["items"][0]["id"]
    assert batch(client, "add_to_collection", collection_id=cid) == 2
    assert batch(client, "add_to_collection", collection_id=cid) == 0
    with db.user_db() as conn:
        assert {r[0] for r in conn.execute("SELECT canonical_key FROM collection_items WHERE collection_id=?", (cid,))} == {"FP-1", "FP-2"}
    with db.catalog_db() as conn:
        for row in conn.execute("SELECT * FROM catalog_items WHERE id IN (1,2)"):
            assert row["content_type"] == "anime"
            assert set(json.loads(row["locked_fields_json"])) == {"title", "content_type"}
        gid = conn.execute("INSERT INTO smart_groups(group_key,name,created_at,updated_at,exclude_keys_json) "
                           "VALUES('g','Group','','',?)", ('["FP-1"]',)).lastrowid
    assert batch(client, "pin_to_group", group_key="g") == 2
    with db.catalog_db() as conn:
        group = conn.execute("SELECT * FROM smart_groups WHERE id=?", (gid,)).fetchone()
        assert json.loads(group["include_keys_json"]) == ["FP-1", "FP-2"]
        assert json.loads(group["exclude_keys_json"]) == []
        assert {r[0] for r in conn.execute("SELECT item_id FROM group_members WHERE group_id=? AND membership_source='pinned'", (gid,))} == {1, 2}


def test_viewer_cannot_manage(catalog):
    client, _ = catalog
    login = {"username": "viewer", "password": "Password123!"}
    client.post(BASE + "/auth/users", json=login).raise_for_status()
    client.cookies.clear()
    client.headers["X-AVera-CSRF"] = client.post(BASE + "/auth/login", json=login).json()["csrf_token"]
    assert client.get(CREATORS).status_code == 200
    assert client.post(BATCH, json=dict(item_ids=[1], action="assign_creator", creator_name="Jane")).status_code == 403
    assert client.post(CREATORS + "/dismiss-suggestion", json={"token": "Jane"}).status_code == 403
    assert client.delete(CREATORS + "/1/works/1").status_code == 403


def test_creators_exclude_jav_and_merge_twitter_with_selfie(catalog):
    from server.media.western_parser import parse_western_metadata

    client, db = catalog
    with db.catalog_db() as conn:
        conn.executemany(
            "INSERT INTO actors(canonical_name,creator_kind,platform,updated_at) VALUES(?,?,?,'2026-01-01')",
            [
                ("三上悠亜", "jav_actor", ""),
                ("HongKongDoll", "cn_selfie", "onlyfans"),
                ("LoveLolita", "twitter_creator", "twitter"),
                ("Nicole Doshi", "western_star", ""),
            ],
        )
    res_all = client.get(CREATORS, params={"creator_kind": "creators"}).json()
    names_all = {x["name"] for x in res_all["items"]}
    assert "三上悠亜" not in names_all
    assert names_all == {"HongKongDoll", "LoveLolita", "Nicole Doshi"}
    assert res_all["kind_counts"]["creators"] == 3
    assert res_all["kind_counts"]["cn_selfie"] == 2
    assert res_all["kind_counts"]["western_star"] == 1

    res_selfie = client.get(CREATORS, params={"creator_kind": "cn_selfie"}).json()
    assert {x["name"] for x in res_selfie["items"]} == {"HongKongDoll", "LoveLolita"}

    parsed = parse_western_metadata("欧美/Backroom Casting Couch - Veronica - Scene.mp4", "欧美")
    assert "Backroom Casting Couch" not in parsed["actors"]


def test_spam_folder_produces_zero_junk_suggestions_and_cn_extractors(catalog):
    client, db = catalog
    spam_dir = "/media/国产/剧情/小夥愛強推系列6部全套 強行推倒多個美女 精彩絕對引爆妳的眼球～原版高清/【全網推薦】【稀缺資源】小夥愛強推系列6部全套 強行推倒多個美女 精彩絕對引爆妳的眼球～原版高清"
    with db.catalog_db() as conn:
        for idx, name in enumerate(("强推医院宿舍短发妹.mov", "强推大二学生.mp4", "强推少妇.mp4", "强推漂亮大一嫩妹.mov", "强推还假装处女.mp4"), start=10):
            iid = conn.execute(
                "INSERT INTO catalog_items(canonical_key,number,title,content_type,created_at,updated_at) VALUES(?,?,?,'cn_selfie','','')",
                (f"FP-SPAM-{idx}", f"FP-SPAM-{idx}", name.rsplit(".", 1)[0]),
            ).lastrowid
            conn.execute(
                "INSERT INTO catalog_sources(item_id,provider,library_key,file_path,external_id,is_online,created_at,updated_at) "
                "VALUES(?,'local','cn',?,?,1,'','')",
                (iid, f"{spam_dir}/{name}", f"{spam_dir}/{name}"),
            )
    sugs = client.get(CREATORS + "/suggestions").json()["items"]
    names = {s["name"] for s in sugs}
    for junk in ("全網推薦", "全网推荐", "原版高清", "稀缺資源", "眼球", "部全套", "小夥愛強推系列", "強行推倒多個美女"):
        assert junk not in names

    # Real Chinese creators & clean date extraction + no dangling 】 + no 'Com'
    p1 = parse_cn_metadata("国产/剧情/國 際 名 媛 極 品 騷 貨 留 學 生 『 劉 玥 』/【 至 尊 級 推 薦 】 國 際 名 媛 『 劉 玥 』.mp4", "国产")
    assert p1["creator_name"] == "刘玥"
    assert "】" not in p1["title"]
    p2 = parse_cn_metadata("国产/探花/七天极品探花眼镜妹合集/【20201202】七天极品探花加钟无套两场.mp4", "国产")
    assert p2["creator_name"] == "七天探花"
    assert "】" not in p2["title"]
    p3 = parse_cn_metadata("国产/guochan2048.com-韦小宝 21. 12.15号上传HD增强版（x1080x.com）学妹拉着我的衣服.mp4", "国产")
    assert p3["release_date"] == "2021-12-15"
    assert "guochan2048" not in p3["title"] and "x1080x" not in p3["title"]
    p4 = parse_cn_metadata("国产/[Com]foo.mp4", "国产")
    assert p4["creator_name"] == ""


def test_detail_source_includes_library_name_and_stage1_runs_non_jav_first(catalog):
    client, db = catalog
    # Verify GET /catalog/items/{ck} includes library_name & is_cloud_mount for troubleshooting
    det = client.get(BASE + "/catalog/items/FP-1").json()
    assert det["sources"][0]["library_name"] == "欧美"
    assert det["sources"][0]["file_path"] == "/media/DumpRoot/Jane Smith/Arbitrary1.mp4"
    assert "is_cloud_mount" in det["sources"][0]

    # Verify Stage 1 routes non-JAV (is_non_standard=1) to creator_enrichment BEFORE JAV triage
    ctx = client.app.state.ctx
    called = []
    orig = ctx.creator_enrichment.enrich_item_non_jav
    ctx.creator_enrichment.enrich_item_non_jav = lambda iid: (called.append(iid) or {"ok": True, "matched": True, "provider": "tpdb"})
    try:
        with db.catalog_db() as conn:
            wid = conn.execute(
                "INSERT INTO catalog_items(canonical_key,number,title,content_type,is_non_standard,created_at,updated_at) "
                "VALUES('FP-WEST-1','FP-WEST-1','Scene One','western',1,'','')"
            ).lastrowid
        ctx.ingest_pipeline.enqueue_from_scan(
            {"new_entries": [{"canonical_key": "FP-WEST-1", "library_key": "west", "is_non_standard": True}]},
            start_async=False,
        )
        out = ctx.ingest_pipeline.process_job("FP-WEST-1")
        assert wid in called
        assert out.get("ok") is True
        with db.catalog_db() as conn:
            assert conn.execute("SELECT COUNT(*) FROM scrape_triage_inbox").fetchone()[0] == 0
    finally:
        ctx.creator_enrichment.enrich_item_non_jav = orig
