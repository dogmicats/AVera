"""Actor-scoped pool pending filter (canonical name + aliases) & batch local-copy marks/target-local checks."""
from __future__ import annotations

import json
from pathlib import Path

from server.db.connection import utc_now_iso
from server.ingest.copy_queue import preview
from test_subscription_inventory import _catalog, _source, api
from test_work_library import POOL, check, feed, full, listing, second


def test_pool_items_actor_id_matches_catalog_and_aliases_with_isolation(api):
    c, ctx = api
    other = second(c)
    now = utc_now_iso()
    item_cat = _catalog(ctx, "STAR-101")
    with ctx.db.catalog_db() as db:
        cur = db.execute(
            "INSERT INTO actors(canonical_name, aliases_json, updated_at) VALUES(?,?,?)",
            ("星野明", json.dumps(["Hoshino Akira", "星野あきら"], ensure_ascii=False), now),
        )
        aid = int(cur.lastrowid)
        other_act = int(
            db.execute(
                "INSERT INTO actors(canonical_name, aliases_json, updated_at) VALUES(?,?,?)",
                ("其他演员", "[]", now),
            ).lastrowid
        )
        db.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?,?)", (item_cat, aid))

    feed(
        c,
        [
            {"number": "STAR-101", "title": "无演员名但库内已关联"},
            {"number": "STAR-102", "title": "破解版 星野あきら 新片", "version_tags": ["破解"]},
            dict(full("STAR-103"), actors=["Hoshino Akira"]),
            dict(full("OTHER-999"), actors=["其他演员"]),
        ],
        "rss:破解待下载",
    )

    res = listing(c, POOL + "/items", state="review", actor_id=aid)
    keys = {it["canonical_key"] for it in res["items"]}
    assert keys == {"STAR-101", "STAR-102", "STAR-103"}
    assert res["total"] == 3

    # Unrelated actor returns only its own item
    res_other_actor = listing(c, POOL + "/items", state="review", actor_id=other_act)
    assert {it["canonical_key"] for it in res_other_actor["items"]} == {"OTHER-999"}

    # Non-existent actor returns empty cleanly
    assert listing(c, POOL + "/items", state="review", actor_id=999999)["total"] == 0

    # Other account never sees user 1's pool items
    assert listing(c, POOL + "/items", state="review", actor_id=aid, headers=other)["total"] == 0


def test_batch_local_copy_preview_exposes_marks_and_distinguishes_target_local(api, tmp_path):
    c, ctx = api
    now = utc_now_iso()
    cloud_root = tmp_path / "cloud_crack"
    local_jav_root = tmp_path / "local_jav"
    local_crack_root = tmp_path / "local_crack"
    for p in (cloud_root, local_jav_root, local_crack_root):
        p.mkdir(parents=True, exist_ok=True)

    cloud_file = cloud_root / "CRK-501-UC.mp4"
    cloud_file.write_bytes(b"0" * 4096)
    local_normal = local_jav_root / "CRK-501.mp4"
    local_normal.write_bytes(b"1" * 4096)

    for key, name, root, cloud, ro, accept in (
        ("cloud-crack", "网盘破解", cloud_root, True, True, False),
        ("local-jav", "本地JAV", local_jav_root, False, False, False),
        ("local-crack", "本地破解", local_crack_root, False, False, True),
    ):
        resp = c.post(
            "/api/v1/libraries",
            json={
                "name": name,
                "library_key": key,
                "provider": "local",
                "root_path": str(root),
                "is_cloud_mount": cloud,
                "read_only": ro,
                "config": {"accept_local_copies": accept} if accept else {},
            },
        )
        assert resp.is_success, resp.text

    iid = _catalog(ctx, "CRK-501")
    with ctx.db.catalog_db() as db:
        aid = int(
            db.execute(
                "INSERT INTO actors(canonical_name, aliases_json, updated_at) VALUES(?,?,?)",
                ("测试演员", "[]", now),
            ).lastrowid
        )
        db.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?,?)", (iid, aid))
        db.execute(
            "INSERT INTO catalog_sources(item_id,library_key,provider,file_path,file_size,version_tags_json,is_online,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,1,?,?)",
            (iid, "cloud-crack", "local", str(cloud_file), 4096, json.dumps(["破解", "中字"], ensure_ascii=False), now, now),
        )
        db.execute(
            "INSERT INTO catalog_sources(item_id,library_key,provider,file_path,file_size,version_tags_json,is_online,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,1,?,?)",
            (iid, "local-jav", "local", str(local_normal), 4096, "[]", now, now),
        )

    res = preview(ctx.local_copies, 1, actor_id=aid, target_key="local-crack")
    assert res["total"] == 1
    item = res["items"][0]
    assert item["has_local"] is True
    assert item["has_target_local"] is False
    cloud_src = next(s for s in item["sources"] if s["library_key"] == "cloud-crack")
    assert "破解" in cloud_src["marks"] and "中字" in cloud_src["marks"]
