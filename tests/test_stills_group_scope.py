"""Regression tests for group-scoped and filtered stills gacha (/api/user/stills & /api/v1/stills)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.media_experience import MediaExperienceDomainService, resolve_stills_filter_scope
from server.domains.query_builder import UnifiedQueryBuilder
from server.domains.smart_groups import SmartGroupService


class _StubVision:
    def probe_image_dims(self, url: str, *, allow_remote: bool = False):
        return (1280, 720)


def _seed_group_catalog(tmp_path: Path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    now = utc_now_iso()
    with db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, created_at, updated_at) "
            "VALUES('lib_local', 'Local', 'local', ?, ?, ?)",
            (str(tmp_path), now, now),
        )
        for iid, num, ct in (
            (1, "GIGA-001", "jav"),
            (2, "GIGA-002", "jav"),
            (3, "OUT-999", "jav"),
            (4, "ANIME-001", "anime"),
        ):
            stills = json.dumps([f"https://example.invalid/{num}_1.jpg", f"https://example.invalid/{num}_2.jpg"])
            cconn.execute(
                "INSERT INTO catalog_items(id, canonical_key, number, title, content_type, extrafanart_json, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (iid, num, num, f"Title {num}", ct, stills, now, now),
            )
            cconn.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, is_online, is_strm, created_at, updated_at) "
                "VALUES(?, 'lib_local', 'local', ?, 1, 0, ?, ?)",
                (iid, str(tmp_path / f"{num}.mp4"), now, now),
            )
        cconn.execute(
            "INSERT INTO smart_groups(id, group_key, name, visibility_mode, item_count, created_at, updated_at) "
            "VALUES(10, 'grp_giga', 'GIGA 精选', 'normal', 2, ?, ?)",
            (now, now),
        )
        cconn.execute(
            "INSERT INTO smart_groups(id, group_key, name, visibility_mode, item_count, created_at, updated_at) "
            "VALUES(11, 'grp_empty', '空分组', 'normal', 0, ?, ?)",
            (now, now),
        )
        cconn.execute(
            "INSERT INTO smart_groups(id, group_key, name, visibility_mode, item_count, created_at, updated_at) "
            "VALUES(12, 'grp_secret', '私密分组', 'private', 1, ?, ?)",
            (now, now),
        )
        cconn.execute("INSERT INTO group_members(group_id, item_id, membership_source) VALUES(10, 1, 'pinned')")
        cconn.execute("INSERT INTO group_members(group_id, item_id, membership_source) VALUES(10, 2, 'pinned')")
        cconn.execute("INSERT INTO group_members(group_id, item_id, membership_source) VALUES(12, 3, 'pinned')")

    sg = SmartGroupService(db)
    qb = UnifiedQueryBuilder(db, smart_groups=sg)
    mexp = MediaExperienceDomainService(db, tmp_path / "assets", _StubVision(), None)
    ctx = SimpleNamespace(db=db, query_builder=qb, smart_groups=sg, discovery=SimpleNamespace(resolve_facet_name=lambda *a: ""))
    principal = SimpleNamespace(user_id=1, role="admin", is_admin=True, allowed_library_ids=None)
    return ctx, principal, mexp


def test_stills_gacha_respects_group_key_and_never_leaks_outside_group(tmp_path: Path):
    ctx, principal, mexp = _seed_group_catalog(tmp_path)

    # 1. group_key passed via extra query string (exactly how HarmonyOS BrowseGrid calls /api/user/stills)
    allowed_ids, exclude_ids = resolve_stills_filter_scope(
        ctx, principal, {"scope": "all", "id": "0", "limit": "36", "group_key": "grp_giga", "stock": "all"},
        scope="all", scope_id=0,
    )
    assert allowed_ids == {1, 2}
    res = mexp.get_stills_gacha(scope="all", scope_id=0, limit=36, user_id=1, allowed_item_ids=allowed_ids, exclude_item_ids=exclude_ids)
    assert len(res["items"]) > 0
    assert {it["id"] for it in res["items"]}.issubset({1, 2})

    # 2. Empty group fails closed (never falls back to global catalog)
    allowed_empty, _ = resolve_stills_filter_scope(
        ctx, principal, {"group_key": "grp_empty"}, scope="all", scope_id=0,
    )
    assert allowed_empty == set()
    res_empty = mexp.get_stills_gacha(scope="all", limit=12, user_id=1, allowed_item_ids=allowed_empty)
    assert res_empty["items"] == []
    assert res_empty["candidates"] == 0

    # 3. Unknown group_key fails closed
    allowed_missing, _ = resolve_stills_filter_scope(
        ctx, principal, {"group_key": "does_not_exist"}, scope="all", scope_id=0,
    )
    assert allowed_missing == set()
    assert mexp.get_stills_gacha(scope="all", limit=12, user_id=1, allowed_item_ids=allowed_missing)["items"] == []

    # 4. Content type category filter (e.g. anime) only draws from that category
    allowed_anime, _ = resolve_stills_filter_scope(
        ctx, principal, {"content_type": "anime"}, scope="all", scope_id=0,
    )
    assert allowed_anime == {4}
    res_anime = mexp.get_stills_gacha(scope="all", limit=12, user_id=1, allowed_item_ids=allowed_anime)
    assert {it["id"] for it in res_anime["items"]} == {4}

    # 5. Global scope="all" excludes private-group items (item 3)
    allowed_all, exclude_all = resolve_stills_filter_scope(ctx, principal, {}, scope="all", scope_id=0)
    assert allowed_all is None
    assert exclude_all and 3 in exclude_all
    res_all = mexp.get_stills_gacha(scope="all", limit=36, user_id=1, allowed_item_ids=allowed_all, exclude_item_ids=exclude_all)
    assert 3 not in {it["id"] for it in res_all["items"]}

    # 6. Direct scope="group" with scope_id=10 also scopes strictly to group 10
    res_direct = mexp.get_stills_gacha(scope="group", scope_id=10, limit=36, user_id=1)
    assert {it["id"] for it in res_direct["items"]}.issubset({1, 2})


def test_gacha_prefers_crisp_stills_and_excludes_placeholders_and_clips(tmp_path):
    ctx, _, mexp = _seed_group_catalog(tmp_path)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id=1", (json.dumps([
            "https://example.invalid/portrait.jpg", "https://example.invalid/tiny.jpg",
            "https://example.invalid/now_printing.jpg", "https://example.invalid/crisp.jpg",
        ]),))
        conn.execute("UPDATE catalog_items SET content_type='clip' WHERE id=2")
        conn.execute("UPDATE catalog_items SET extrafanart_json='[]' WHERE id IN (3,4)")
    sizes = {"portrait.jpg": (400, 800), "tiny.jpg": (160, 90), "crisp.jpg": (1280, 720)}
    with ctx.db.user_db() as conn:
        for name, (width, height) in sizes.items():
            conn.execute("INSERT INTO still_attrs(canonical_key,still_ref,attrs_json,updated_at) VALUES(?,?,?,?)",
                         ("GIGA-001", "https://example.invalid/" + name, json.dumps({"w": width, "h": height}), utc_now_iso()))
    def no_disk_probe(*args, **kwargs):
        raise AssertionError("gacha must use cached dimensions")
    mexp.vision.probe_image_dims = no_disk_probe
    result = mexp.get_stills_gacha(limit=1)
    assert len(result["items"]) == 1
    assert "crisp.jpg" in result["items"][0]["url"]
    result = mexp.get_stills_gacha(limit=10)
    assert len(result["items"]) == 3
    assert result["items"][0]["ratio"] == 1.778
    assert {item["id"] for item in result["items"]} == {1}
