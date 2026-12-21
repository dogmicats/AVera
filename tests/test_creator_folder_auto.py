"""Regression tests for generalized CN creator parsing, folder claim workflow and folder auto-binding."""
from __future__ import annotations

import json

from server.db.connection import utc_now_iso
from server.domains.creators import CREATOR_FOLDER_RULES_KEY
from server.media.cn_parser import parse_cn_metadata
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from test_subscription_inventory import api  # noqa: F401  (pytest fixture)


ROOT = "/迅雷云盘/国产"


def _make_library(ctx, key: str = "cn-local", root: str = ROOT, content_type: str = "cn_selfie") -> None:
    now = utc_now_iso()
    with ctx.db.catalog_db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES(?, ?, 'local', ?, ?, ?, ?)",
            (key, "国产自拍", root, json.dumps({"default_content_type": content_type}, ensure_ascii=False), now, now),
        )


def _add_item(
    ctx, ck: str, rel_path: str, *, root: str = ROOT, library_key: str = "cn-local",
    content_type: str = "cn_selfie", title: str = "",
) -> int:
    path = f"{root.rstrip('/')}/{rel_path.lstrip('/')}"
    with ctx.db.catalog_db() as conn:
        iid = upsert_catalog_item(
            conn, canonical_key=ck, number=ck, title=title or ck,
            content_type=content_type, is_non_standard=True,
        )
        upsert_catalog_source(
            conn, item_id=iid, provider="local", external_id=path,
            library_key=library_key, file_path=path, is_online=True,
        )
    return iid


def _creator_names(ctx, item_id: int) -> list[str]:
    with ctx.db.catalog_db() as conn:
        row = conn.execute("SELECT actors_json FROM catalog_items WHERE id=?", (item_id,)).fetchone()
    return json.loads(row["actors_json"] or "[]") if row else []


def _actor(ctx, name: str):
    with ctx.db.catalog_db() as conn:
        return conn.execute("SELECT * FROM actors WHERE canonical_name=?", (name,)).fetchone()


def test_generalized_cn_creator_parsing() -> None:
    meta = parse_cn_metadata(
        "/迅雷云盘/国产/瘦子探花眼镜妹合集/瘦子探花 眼镜学妹01.mp4", ROOT,
    )
    assert meta["creator_name"] == "瘦子探花"
    assert meta["actors"] == ["瘦子探花"]

    generic = parse_cn_metadata("/迅雷云盘/国产/合集/极品探花 01.mp4", ROOT)
    assert generic["creator_name"] == ""
    assert "极品探花" not in generic["actors"]

    generic_91 = parse_cn_metadata("/迅雷云盘/国产/91大神 01.mp4", ROOT)
    assert generic_91["creator_name"] == ""
    assert "91大神" not in generic_91["actors"]


def test_folder_prefix_consensus_auto_creates_creator(api) -> None:
    _client, ctx = api
    _make_library(ctx)
    for i in range(1, 4):
        _add_item(ctx, f"TESTX-0{i}", f"测试新星合集/测试新星 0{i}.mp4", title=f"测试新星 0{i}")
    res = ctx.creator_enrichment.auto_bind_creator_folders()
    assert res["ok"] and res["creators_created"] == 1
    assert res["consensus_bound"] == 3
    row = _actor(ctx, "测试新星")
    assert row is not None
    assert row["creator_kind"] == "cn_selfie"
    assert row["profile_source"] == "folder_consensus"
    assert int(row["auto_match_enabled"]) == 1
    with ctx.db.catalog_db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM item_actors WHERE actor_id=?", (row["id"],)).fetchone()[0]
    assert count == 3


def test_short_ambiguous_folder_not_guessed_and_listed(api) -> None:
    client, ctx = api
    _make_library(ctx)
    ids = [
        _add_item(ctx, f"SHOU-0{i}", f"瘦2/2023-10-25良家0{i}.mp4", title=f"良家0{i}")
        for i in range(1, 4)
    ]
    res = ctx.creator_enrichment.auto_bind_creator_folders()
    assert res["consensus_bound"] == 0 and res["creators_created"] == 0
    assert all(not _creator_names(ctx, iid) for iid in ids)
    r = client.get("/api/v1/creators/unassigned-folders")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] and data["total"] == 1
    folder = data["folders"][0]
    assert folder["library_key"] == "cn-local"
    assert folder["folder"] == "瘦2"
    assert folder["item_count"] == 3
    assert len(folder["sample_titles"]) <= 3
    assert len(folder["item_ids"]) == 3


def test_claim_folder_and_remembered_rule_auto_bind_new_items(api) -> None:
    client, ctx = api
    _make_library(ctx)
    for i in range(1, 4):
        _add_item(ctx, f"CLAIM-0{i}", f"瘦2/2023-10-25良家0{i}.mp4", title=f"良家0{i}")
    r = client.post("/api/v1/creators/claim-folder", json={
        "library_key": "cn-local", "folder": "瘦2", "creator_name": "瘦子探花",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["claimed"] == 3 and body["remembered"] is True
    assert body["creator_name"] == "瘦子探花" and body["folder"] == "瘦2"
    cid = body["creator_id"]
    with ctx.db.catalog_db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM item_actors WHERE actor_id=?", (cid,)).fetchone()[0]
    assert count == 3
    with ctx.db.user_db() as conn:
        row = conn.execute(
            "SELECT value_json FROM app_settings WHERE key=?", (CREATOR_FOLDER_RULES_KEY,)
        ).fetchone()
    assert row and "cn-local::瘦2" in json.loads(row[0])

    iid4 = _add_item(ctx, "CLAIM-004", "瘦2/2023-11-01新人.mp4", title="新人")
    res = ctx.creator_enrichment.auto_bind_creator_folders()
    assert res["rule_bound"] >= 1
    assert _creator_names(ctx, iid4) == ["瘦子探花"]

    iid5 = _add_item(ctx, "CLAIM-005", "瘦2/2023-12-02另一个.mp4", title="另一个")
    ctx.creator_enrichment.enrich_item_non_jav(iid5)
    assert "瘦子探花" in _creator_names(ctx, iid5)


def test_unassigned_folders_and_claim_folder_require_admin_or_curate(api) -> None:
    client, ctx = api
    _make_library(ctx)
    _add_item(ctx, "RBAC-01", "瘦2/2023-10-25良家01.mp4", title="良家01")
    admin_headers = {"Authorization": client.headers.get("Authorization", "")}
    r_u = client.post(
        "/api/v1/users",
        json={"username": "folder_viewer", "password": "ViewerPassword1!", "role": "viewer"},
        headers=admin_headers,
    )
    assert r_u.status_code == 200, r_u.text
    r_login = client.post(
        "/api/v1/auth/login",
        json={"username": "folder_viewer", "password": "ViewerPassword1!", "device_name": "Test", "device_type": "web"},
    )
    assert r_login.status_code == 200, r_login.text
    viewer_headers = {"Authorization": "Bearer " + r_login.json()["bearer_token"]}
    assert client.get("/api/v1/creators/unassigned-folders", headers=viewer_headers).status_code == 403
    r_claim = client.post(
        "/api/v1/creators/claim-folder",
        json={"library_key": "cn-local", "folder": "瘦2", "creator_name": "瘦子探花"},
        headers=viewer_headers,
    )
    assert r_claim.status_code == 403
