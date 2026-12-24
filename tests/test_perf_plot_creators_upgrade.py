from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.ai.subtitles import (
    CANONICAL_PLOT_SYNONYMS,
    PLOT_TAG_FALSE_FRIENDS,
    are_plot_tags_false_friends,
    consolidate_plot_tag_synonyms,
)
from server.app import create_app
from server.config import AveraSettings


@pytest.fixture()
def client(tmp_path: Path):
    settings = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="test-secret-perf-plot-creators",
        cookie_secure=False,
        discovery_enabled=False,
        watchdog_interval_sec=3600,
        sandbox_mode=True,
    )
    api = TestClient(create_app(settings))
    try:
        yield api
    finally:
        api.close()


def login_admin(client: TestClient) -> dict[str, str]:
    data = {"username": "admin", "password": "TestPassword1!"}
    setup = client.post("/api/v1/auth/setup", json=data)
    assert setup.status_code in (200, 409)
    res = client.post("/api/v1/auth/login", json={**data, "device_name": "admin", "device_type": "desktop"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['bearer_token']}"}


def test_plot_tag_actor_alias_and_numeric_fallback(client, monkeypatch):
    from server.domains.discovery import stable_facet_id

    admin = login_admin(client)
    ctx = client.app.state.ctx
    with ctx.db.catalog_db() as conn:
        actor_id = conn.execute("INSERT INTO actors(canonical_name,aliases_json,updated_at) VALUES(?,?,?)",
                                ("Alice", json.dumps(["Alias Name"]), "now")).lastrowid
        for key, name in (("PLOT-1", "Alice"), ("PLOT-2", "Bob")):
            iid = conn.execute("INSERT INTO catalog_items(canonical_key,number,title,content_type,actors_json,created_at,updated_at) "
                               "VALUES(?,?,?,?,?,'now','now')", (key, key, key, "jav", json.dumps([name]))).lastrowid
            if name == "Alice":
                conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (iid, actor_id))
    with ctx.db.user_db() as conn:
        for key in ("PLOT-1", "PLOT-2"):
            conn.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES(?,?,?)", (key, "Example", "now"))
    monkeypatch.setattr(ctx.subtitles, "list_plot_tags_summary", lambda **kwargs: {"items": [], "has_more": False})
    fid = stable_facet_id("plot_tag", "Example")
    response = client.get(f"/api/user/plot-tags/{fid}/media", headers=admin, params={"actor": " alias   name "})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["tag"]["count"] == 1
    assert [x["canonical_key"] for x in result["items"]] == ["PLOT-1"]
    assert all(x["metadata_id"] == result["items"][0]["id"] for x in result["scenes"])


def test_plot_tag_synonym_consolidation_and_false_friends_guard(client: TestClient):
    ctx = client.app.state.ctx

    # 1. Explicit false friends must NEVER be merged or treated as equivalent
    for grp in PLOT_TAG_FALSE_FRIENDS:
        members = sorted(grp)
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = members[i], members[j]
                if CANONICAL_PLOT_SYNONYMS.get(a, a) == CANONICAL_PLOT_SYNONYMS.get(b, b):
                    continue
                assert are_plot_tags_false_friends(a, b) is True, f"{a} vs {b} must be false-friends"

    assert are_plot_tags_false_friends("人妻出轨", "新婚人妻") is True
    assert are_plot_tags_false_friends("人妻出轨", "未亡人") is True
    assert are_plot_tags_false_friends("家庭教师", "家庭聚会") is True
    assert are_plot_tags_false_friends("假装熟睡", "假戏真做") is True
    assert are_plot_tags_false_friends("青梅竹马", "初体验") is True
    assert are_plot_tags_false_friends("秘密曝光", "把柄胁迫") is True
    assert are_plot_tags_false_friends("久别重逢", "前任重逢") is True

    # 2. Seed catalog + raw synonym & noise plot tags, then run consolidate_plot_tag_synonyms
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('SYN-001','SYN-001','T1','jav','2026-12-14','2026-12-14'),"
            "('SYN-002','SYN-002','T2','jav','2026-12-14','2026-12-14'),"
            "('SYN-003','SYN-003','T3','jav','2026-12-14','2026-12-14')"
        )

    with ctx.db.user_db() as uconn:
        for ck, tn in [
            ("SYN-001", "秘密要挟"),
            ("SYN-002", "秘密把柄"),
            ("SYN-001", "独处加班"),
            ("SYN-002", "初次体验"),
            ("SYN-003", "雨夜避雨"),
            ("SYN-001", "接吻"),
            ("SYN-002", "后入"),
            # False friends that MUST stay distinct!
            ("SYN-001", "人妻出轨"),
            ("SYN-002", "新婚人妻"),
            ("SYN-003", "秘密曝光"),
            ("SYN-003", "久别重逢"),
            ("SYN-001", "前任重逢"),
        ]:
            uconn.execute(
                "INSERT OR IGNORE INTO plot_tags(name, status, hit_count, created_at) VALUES(?, 'promoted', 200, '2026-12-14')",
                (tn,),
            )
            uconn.execute(
                "INSERT OR IGNORE INTO media_plot_tags(canonical_key, tag_name, confidence, created_at) VALUES(?,?,1.0,'2026-12-14')",
                (ck, tn),
            )
        stats = consolidate_plot_tag_synonyms(uconn)
        assert stats["moved"] >= 5

        tags_by_ck: dict[str, set[str]] = {}
        for r in uconn.execute("SELECT canonical_key, tag_name FROM media_plot_tags"):
            tags_by_ck.setdefault(r["canonical_key"], set()).add(r["tag_name"])

        # True synonyms merged cleanly into canonical targets
        assert "把柄胁迫" in tags_by_ck["SYN-001"] and "秘密要挟" not in tags_by_ck["SYN-001"]
        assert "把柄胁迫" in tags_by_ck["SYN-002"] and "秘密把柄" not in tags_by_ck["SYN-002"]
        assert "加班独处" in tags_by_ck["SYN-001"] and "独处加班" not in tags_by_ck["SYN-001"]
        assert "初体验" in tags_by_ck["SYN-002"] and "初次体验" not in tags_by_ck["SYN-002"]
        assert "雨夜共处" in tags_by_ck["SYN-003"] and "雨夜避雨" not in tags_by_ck["SYN-003"]

        # False friends remain 100% separate
        assert "人妻出轨" in tags_by_ck["SYN-001"]
        assert "新婚人妻" in tags_by_ck["SYN-002"]
        assert "秘密曝光" in tags_by_ck["SYN-003"]
        assert "久别重逢" in tags_by_ck["SYN-003"]
        assert "前任重逢" in tags_by_ck["SYN-001"]

        # Pure-act non-plot noise demoted out of active promoted tags
        st_map = {r["name"]: r["status"] for r in uconn.execute("SELECT name, status FROM plot_tags WHERE name IN ('接吻','后入')")}
        assert st_map.get("接吻") == "candidate"
        assert st_map.get("后入") == "candidate"


def test_popular_creators_discover_taste_match_sniff_and_subscribe(client: TestClient, monkeypatch):
    admin = login_admin(client)
    ctx = client.app.state.ctx

    # Seed user taste (likes 黑丝 + 制服 + 剧情 films)
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, tags_json, content_type, created_at, updated_at) "
            "VALUES('TASTE-1','TASTE-1','黑丝制服剧情片','[\"黑丝\",\"制服\",\"剧情\"]','jav','2026-12-14','2026-12-14')"
        )
    with ctx.db.user_db() as uconn:
        uconn.execute("INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(1, 'TASTE-1', '2026-12-14')")

    res = client.get("/api/v1/creators/discover", headers=admin)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["total"] >= 50
    assert len(body["styles"]) >= 5
    assert len(body["user_taste_tags"]) >= 1
    first = body["items"][0]
    assert first["display_name"] and first["bio"] and len(first["style_tags"]) >= 3
    assert len(first["signature_works"]) >= 2 and len(first["search_keywords"]) >= 2
    assert first["match_reason"]

    # Filter by category & only_unowned
    res_of = client.get("/api/v1/creators/discover", params={"category": "onlyfans", "only_unowned": "true"}, headers=admin).json()
    assert res_of["ok"] is True and all(it["kind"] == "onlyfans" and it["owned_count"] == 0 for it in res_of["items"])

    # Sniff for an UNOWNED discovered creator works directly!
    monkeypatch.setattr(
        ctx.sniffer,
        "sniff_creator_resources",
        lambda name, **kw: {
            "ok": True,
            "creator_name": name,
            "queries": [name],
            "items": [{"uri": "magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "title": f"{name} 4K合集"}],
            "note": "",
        },
    )
    sr = client.post(
        "/api/v1/creators/discover/sniff",
        json={"name": "HongKongDoll", "aliases": ["玩偶姐姐"], "handles": ["@hongkongdoll"], "limit": 10},
        headers=admin,
    )
    assert sr.status_code == 200 and sr.json()["ok"] is True and len(sr.json()["items"]) == 1

    # Subscribe to an UNOWNED discovered creator creates actor card & persists subscription!
    sub = client.post(
        "/api/v1/creators/discover/subscribe",
        json={
            "canonical_name": "HongKongDoll",
            "display_name": "玩偶姐姐 · HongKongDoll",
            "kind": "onlyfans",
            "platform": "OnlyFans",
            "aliases": ["玩偶姐姐"],
            "handles": ["@hongkongdoll"],
            "bio": "纯欲口罩风格代表",
            "subscribed": True,
        },
        headers=admin,
    )
    assert sub.status_code == 200 and sub.json()["subscribed"] is True and sub.json()["creator_id"] > 0

    # Re-fetching discover shows subscribed=True
    after = client.get("/api/v1/creators/discover", params={"q": "HongKongDoll"}, headers=admin).json()
    hkd = next(x for x in after["items"] if x["canonical_name"] == "HongKongDoll")
    assert hkd["subscribed"] is True and hkd["creator_id"] == sub.json()["creator_id"]


def test_creator_discover_unlimited_ingest_scope_dismiss_and_visual_asset(client: TestClient):
    admin = login_admin(client)
    ctx = client.app.state.ctx

    # 1. Ingest 75 external plugin trend items (proves NO arbitrary 60-item cap!)
    batch = [
        {
            "canonical_name": f"TrendStar_{i:03d}",
            "display_name": f"热榜达人 {i:03d}",
            "kind": "twitter_creator",
            "platform": "X / Twitter",
            "tier": "顶流热门",
            "handles": [f"@trendstar_{i:03d}"],
            "style_tags": ["纯欲氛围", "黑丝御姐", "第一视角"],
            "bio": f"来自实时社区榜单的创作者 #{i}",
            "recent_highlights": [f"本周热议新作 #{i}"],
            "trend_score": 90.0 - (i * 0.1),
            "trend_badge": "本周热议",
        }
        for i in range(75)
    ]
    ing = client.post(
        "/api/v1/creators/discover/ingest",
        json={"source_name": "社区周榜", "source_plugin": "test_board", "items": batch},
        headers=admin,
    )
    assert ing.status_code == 200, ing.text
    assert ing.json()["ok"] is True and ing.json()["ingested"] == 75

    # 2. Pagination returns all > 60 entries cleanly with zero overlap
    p1 = client.get("/api/v1/creators/discover", params={"scope": "unowned", "source": "plugin", "limit": 40, "offset": 0}, headers=admin).json()
    p2 = client.get("/api/v1/creators/discover", params={"scope": "unowned", "source": "plugin", "limit": 40, "offset": 40}, headers=admin).json()
    assert p1["total"] == 75 and p1["has_more"] is True and len(p1["items"]) == 40
    assert len(p2["items"]) == 35 and p2["has_more"] is False
    keys1 = {x["canonical_key"] for x in p1["items"]}
    keys2 = {x["canonical_key"] for x in p2["items"]}
    assert len(keys1 & keys2) == 0

    # 3. Scope isolation: owned vs unowned never cross-contaminate
    owned_res = client.get("/api/v1/creators/discover", params={"scope": "owned"}, headers=admin).json()
    assert owned_res["ok"] is True and all(x["owned_count"] > 0 for x in owned_res["items"])

    # 4. Dismiss hides entry permanently until restored
    target_key = p1["items"][0]["canonical_key"]
    dm = client.post(f"/api/v1/creators/discover/{target_key}/dismiss", json={"dismissed": True}, headers=admin)
    assert dm.status_code == 200 and dm.json()["dismissed"] is True
    after_dm = client.get("/api/v1/creators/discover", params={"scope": "unowned", "source": "plugin", "limit": 100}, headers=admin).json()
    assert after_dm["total"] == 74 and all(x["canonical_key"] != target_key for x in after_dm["items"])

    # 5. Visual WebP asset endpoint serves valid cached file & blocks traversal
    sample_file = ctx.creator_visuals.cache_dir / "abcdef0123456789abcdef01.webp"
    sample_file.write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
    ok_asset = client.get("/api/v1/creators/discover/asset/abcdef0123456789abcdef01.webp")
    assert ok_asset.status_code == 200 and ok_asset.content.startswith(b"RIFF")
    bad_asset = client.get("/api/v1/creators/discover/asset/..%2Fsecret.txt")
    assert bad_asset.status_code in (400, 404)

    # 6. Sources endpoint & graceful ai-expand deprecation (no 404, no hallucinated names)
    src = client.get("/api/v1/creators/discover/sources", headers=admin).json()
    assert src["ok"] is True and src["total_entries"] >= 130
    old_ai = client.post("/api/v1/creators/discover/ai-expand", json={"style": "纯欲"}, headers=admin)
    assert old_ai.status_code == 200 and old_ai.json()["ok"] is False and old_ai.json()["added"] == 0


def test_home_hero_actor_details_and_cache_invalidation_on_write(client: TestClient):
    admin = login_admin(client)
    ctx = client.app.state.ctx
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO actors(canonical_name, avatar_path, updated_at) VALUES('石川澪', 'https://img.example/mio.jpg', '2026-12-14')"
        )
        aid = cconn.execute("SELECT id FROM actors WHERE canonical_name='石川澪'").fetchone()[0]
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, actors_json, poster_path, fanart_path, content_type, created_at, updated_at) "
            "VALUES('HERO-001','HERO-001','Hero Title','[\"石川澪\"]','https://img.example/p.jpg','https://img.example/f.jpg','jav','2026-12-14','2026-12-14')"
        )
        iid = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key='HERO-001'").fetchone()[0]
        cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?)", (iid, aid))

    h1 = client.get("/api/user/home", headers=admin).json()
    assert len(h1["hero"]) >= 1
    hero0 = h1["hero"][0]
    assert hero0["actor_details"] and hero0["actor_details"][0]["name"] == "石川澪"
    assert hero0["actor_details"][0]["id"] == aid
    assert hero0["actor_details"][0]["avatar"]
    assert h1["continue"] == []

    # Writing watch history invalidates Home cache immediately!
    hp = client.post(
        "/api/user/history",
        json={"metadata_id": iid, "position": 120, "duration": 3600},
        headers=admin,
    )
    assert hp.status_code == 200
    h2 = client.get("/api/user/home", headers=admin).json()
    assert len(h2["continue"]) == 1 and h2["continue"][0]["id"] == iid


def test_plot_tags_discover_variety_modes_and_stable_pagination(client: TestClient):
    admin = login_admin(client)
    ctx = client.app.state.ctx

    # Seed 80 catalog items + 30 varied curated plot tags (huge popular, mid-tier, niche gems, freshly updated)
    with ctx.db.catalog_db() as cconn:
        for i in range(1, 81):
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
                "VALUES(?,?,?,'jav','2026-12-01','2026-12-01')",
                (f"PLT-{i:03d}", f"PLT-{i:03d}", f"Plot Film {i}"),
            )

    with ctx.db.user_db() as uconn:
        tag_specs = [
            # 6 huge popular tags (50..75 films), older timestamps
            *[(f"热门招牌{i:02d}", 75 - i * 4, "2026-11-01T00:00:00Z") for i in range(6)],
            # 12 mid-tier tags (14..36 films)
            *[(f"精选剧情{i:02d}", 36 - i * 2, "2026-11-15T00:00:00Z") for i in range(12)],
            # 8 curated smaller tags (5..12 films)
            *[(f"宝藏设定{i:02d}", 12 - i, "2026-11-20T00:00:00Z") for i in range(8)],
            # 2 freshly arrived tags (newest timestamp!)
            ("刚上新雨夜独处", 8, "2026-12-21T10:00:00Z"),
            ("刚上新温泉偶遇", 6, "2026-12-21T09:00:00Z"),
            # 2 extra small niche tags (3 films — unlocked by hidden mode & search)
            ("小众深夜电车", 3, "2026-12-10T00:00:00Z"),
            ("小众旧书店邂逅", 2, "2026-12-10T00:00:00Z"),
        ]
        for tname, cnt, ts in tag_specs:
            uconn.execute(
                "INSERT OR IGNORE INTO plot_tags(name, status, hit_count, created_at) VALUES(?, 'promoted', ?, ?)",
                (tname, cnt, ts),
            )
            for f_idx in range(1, cnt + 1):
                uconn.execute(
                    "INSERT OR IGNORE INTO media_plot_tags(canonical_key, tag_name, confidence, created_at) VALUES(?,?,1.0,?)",
                    (f"PLT-{f_idx:03d}", tname, ts),
                )

    # 1. popular mode strictly preserves descending film_count order
    pop = client.get("/api/user/plot-tags", params={"sort": "popular", "limit": 50}, headers=admin).json()
    assert pop["ok"] is True and pop["sort"] == "popular"
    pop_counts = [it["count"] for it in pop["items"]]
    assert pop_counts == sorted(pop_counts, reverse=True)
    assert pop["items"][0]["name"] == "热门招牌00"

    # 2. default discover mode breaks monotonic descending order & varies with seed
    d1 = client.get("/api/user/plot-tags", params={"sort": "discover", "seed": 101, "limit": 50}, headers=admin).json()
    d2 = client.get("/api/user/plot-tags", params={"sort": "discover", "seed": 202, "limit": 50}, headers=admin).json()
    assert d1["ok"] is True and d1["sort"] == "discover" and d1["seed"] == 101
    names1 = [it["name"] for it in d1["items"]]
    names2 = [it["name"] for it in d2["items"]]
    counts1 = [it["count"] for it in d1["items"]]
    assert counts1 != sorted(counts1, reverse=True), "discover mode should not be a static descending wall"
    assert names1 != names2, "different seeds must yield fresh discovery orders"
    assert set(names1) == set(names2)

    # 3. Seeded pagination has ZERO duplicates and covers 100% of items
    p1 = client.get("/api/user/plot-tags", params={"sort": "discover", "seed": 303, "limit": 10, "offset": 0}, headers=admin).json()
    p2 = client.get("/api/user/plot-tags", params={"sort": "discover", "seed": 303, "limit": 10, "offset": 10}, headers=admin).json()
    p3 = client.get("/api/user/plot-tags", params={"sort": "discover", "seed": 303, "limit": 20, "offset": 20}, headers=admin).json()
    paged_names = [it["name"] for pg in (p1, p2, p3) for it in pg["items"]]
    assert len(paged_names) == len(set(paged_names)) == p1["total"]

    # 4. fresh mode brings newest tagged plots straight to the top
    fresh = client.get("/api/user/plot-tags", params={"sort": "fresh", "limit": 10}, headers=admin).json()
    assert fresh["sort"] == "fresh"
    assert [it["name"] for it in fresh["items"][:2]] == ["刚上新雨夜独处", "刚上新温泉偶遇"]

    # 5. hidden mode unlocks small niche tags (2..25 films) ahead of 70-film giants
    hid = client.get("/api/user/plot-tags", params={"sort": "hidden", "seed": 404, "limit": 50}, headers=admin).json()
    assert hid["sort"] == "hidden"
    hid_names = [it["name"] for it in hid["items"]]
    assert "小众深夜电车" in hid_names and "小众旧书店邂逅" in hid_names
    assert all(it["count"] <= 25 for it in hid["items"][:10])

    # 6. random mode shuffles deterministically by seed
    r1 = client.get("/api/user/plot-tags", params={"sort": "random", "seed": 505, "limit": 50}, headers=admin).json()
    r1_again = client.get("/api/user/plot-tags", params={"sort": "random", "seed": 505, "limit": 50}, headers=admin).json()
    r2 = client.get("/api/user/plot-tags", params={"sort": "random", "seed": 606, "limit": 50}, headers=admin).json()
    assert [x["name"] for x in r1["items"]] == [x["name"] for x in r1_again["items"]]
    assert [x["name"] for x in r1["items"]] != [x["name"] for x in r2["items"]]

    # 7. explicit search still finds niche tags and orders by relevance
    sq = client.get("/api/user/plot-tags", params={"q": "小众深夜电车", "sort": "random", "limit": 20}, headers=admin).json()
    assert sq["items"] and sq["items"][0]["name"] == "小众深夜电车"


def test_plot_tag_random_spotlight_and_pin_first_in_detail(client: TestClient):
    admin = login_admin(client)
    ctx = client.app.state.ctx

    with ctx.db.catalog_db() as cconn:
        mids: list[int] = []
        for i in range(1, 13):
            ck = f"PIN-{i:03d}"
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, poster_path, fanart_path, content_type, created_at, updated_at) "
                "VALUES(?,?,?,?,?,'jav',?,?)",
                (ck, ck, f"Pin Film {i}", f"/p/{i}.jpg", f"/f/{i}.jpg", f"2026-12-{i:02d}", f"2026-12-{i:02d}"),
            )
            mids.append(int(cconn.execute("SELECT id FROM catalog_items WHERE canonical_key=?", (ck,)).fetchone()[0]))

    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT OR IGNORE INTO plot_tags(name, status, hit_count, created_at) VALUES('雨夜共处', 'seed', 12, '2026-12-01')"
        )
        for i in range(1, 13):
            ck = f"PIN-{i:03d}"
            uconn.execute(
                "INSERT OR IGNORE INTO media_plot_tags(canonical_key, tag_name, confidence, created_at) VALUES(?,?,1.0,?)",
                (ck, "雨夜共处", f"2026-12-{i:02d}"),
            )
            chapters = [
                {
                    "idx": 1,
                    "title": f"开场铺垫 #{i}",
                    "start_ms": 60_000,
                    "end_ms": 240_000,
                    "quote_ms": 90_000,
                    "quote_text": f"外面雨下得真大啊 #{i}",
                    "tags": ["雨夜共处"],
                },
                {
                    "idx": 2,
                    "title": f"深夜重逢高潮 #{i}",
                    "start_ms": 600_000,
                    "end_ms": 900_000,
                    "quote_ms": 640_000,
                    "quote_text": f"今晚别回去了好吗 #{i}",
                    "tags": ["雨夜共处"],
                },
            ]
            uconn.execute(
                "INSERT OR REPLACE INTO media_chapters(canonical_key, status, chapters_json, updated_at) VALUES(?, 'ok', ?, '2026-12-12')",
                (ck, json.dumps(chapters, ensure_ascii=False)),
            )

    # 1. Across multiple seeds, featured_mid / featured_chapter_idx varies (not frozen on 1 film!)
    seen_mids: set[int] = set()
    sample_tag = None
    for s in (11, 22, 33, 44, 55, 66):
        res = client.get("/api/user/plot-tags", params={"sort": "discover", "seed": s, "limit": 20}, headers=admin).json()
        it = next(x for x in res["items"] if x["name"] == "雨夜共处")
        if it.get("featured_mid"):
            seen_mids.add(int(it["featured_mid"]))
            sample_tag = it
    assert len(seen_mids) >= 2, f"expected varying featured_mid across seeds, got {seen_mids}"
    assert sample_tag is not None

    # 2. Pinning a specific film + chapter (#10, chapter 2) puts it FIRST in both scenes AND items!
    target_mid = mids[9]  # PIN-010 (would NOT naturally be #1)
    detail = client.get(
        f"/api/user/plot-tags/{sample_tag['id']}/media",
        params={"page": 1, "page_size": 40, "pin_mid": target_mid, "pin_chapter": 2},
        headers=admin,
    ).json()
    assert detail["ok"] is True
    assert detail["items"][0]["id"] == target_mid
    assert detail["scenes"][0]["metadata_id"] == target_mid
    assert detail["scenes"][0]["chapter_idx"] == 2
    assert detail["scenes"][0]["is_pinned"] is True
    assert "今晚别回去了好吗 #10" in detail["scenes"][0]["quote_text"]


def test_story_bookshelf_metadata_sorting_and_unwritten_moods(client: TestClient):
    admin = login_admin(client)
    ctx = client.app.state.ctx

    with ctx.db.catalog_db() as cconn:
        for i in range(1, 7):
            ck = f"BK-{i:03d}"
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
                "VALUES(?,?,?,'jav',?,?)",
                (ck, ck, f"{ck} 原片标题 #{i}", f"2026-12-{i:02d}", f"2026-12-{i:02d}"),
            )

    with ctx.db.user_db() as uconn:
        for i in range(1, 7):
            ck = f"BK-{i:03d}"
            n_ch = 12 if i in (2, 4, 5) else 5
            chs = [
                {
                    "idx": c + 1,
                    "title": f"第{c+1}幕",
                    "quote": f"这是一句很有张力的测试台词 #{i}-{c+1}",
                    "summary": "情绪张力拉满的一幕对手戏，适合改编成长篇视觉轻小说。",
                }
                for c in range(n_ch)
            ]
            uconn.execute(
                "INSERT OR REPLACE INTO media_chapters(canonical_key, status, chapters_json, summary, updated_at) "
                "VALUES(?, 'ok', ?, ?, ?)",
                (ck, json.dumps(chs, ensure_ascii=False), f"梗概 #{i}", f"2026-12-{10 + i:02d}T10:00:00Z"),
            )
            if i <= 3:
                pages = [
                    {
                        "idx": 1,
                        "_story_title": f"午夜书名第{i}卷",
                        "_epigraph": f"这是第{i}卷的题记",
                        "title": "第一章",
                        "narration": "雨声敲打着落地窗，灯光昏暖。",
                    },
                ]
                uconn.execute(
                    "INSERT OR REPLACE INTO story_scripts(canonical_key, style, pages_json, updated_at) "
                    "VALUES(?, 'ultimate', ?, ?)",
                    (ck, json.dumps(pages, ensure_ascii=False), f"2026-12-{15 + i:02d}T12:00:00Z"),
                )
        uconn.execute("INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(1, 'BK-005', '2026-12-18')")

    # 1. Written bookshelf returns real story_title, story_epigraph, story_total, unwritten_total & mood_counts
    res_written = client.get(
        "/api/v1/ai/analyzed",
        params={"story_only": "1", "include_counts": "1", "limit": 20},
        headers=admin,
    ).json()
    assert res_written["ok"] is True
    assert res_written["story_total"] == 3
    assert res_written["unwritten_total"] == 3
    assert res_written["mood_counts"]["long"] == 2
    assert res_written["mood_counts"]["favorite"] == 1
    assert res_written["mood_counts"]["dialogue"] >= 2
    assert [it["story_title"] for it in res_written["items"]] == ["午夜书名第3卷", "午夜书名第2卷", "午夜书名第1卷"]
    assert res_written["items"][0]["story_epigraph"] == "这是第3卷的题记"

    # 2. Sort by chapters puts the 12-chapter book (BK-002) first
    res_ch = client.get(
        "/api/v1/ai/analyzed",
        params={"story_only": "1", "sort": "chapters", "limit": 20},
        headers=admin,
    ).json()
    assert res_ch["items"][0]["number"] == "BK-002"

    # 3. Unwritten mood filter ('favorite') returns ONLY BK-005 with real hook_quote
    res_fav = client.get(
        "/api/v1/ai/analyzed",
        params={"exclude_story": "1", "mood": "favorite", "limit": 20},
        headers=admin,
    ).json()
    assert res_fav["total"] == 1
    assert res_fav["items"][0]["number"] == "BK-005"
    assert res_fav["items"][0]["has_story"] is False
    assert "很有张力的测试台词 #5-1" in res_fav["items"][0]["hook_quote"]
