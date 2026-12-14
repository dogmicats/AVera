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
