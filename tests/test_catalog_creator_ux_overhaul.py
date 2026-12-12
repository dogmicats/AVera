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
