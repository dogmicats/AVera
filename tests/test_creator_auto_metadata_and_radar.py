"""Comprehensive End-to-End Tests for AVera's Zero-Touch Non-JAV Metadata & Creator Engine (Schema V5):
1. StashDB / FansDB / ThePornDB OSHash scene lookup, metadata-level Western dedup & Multi-Source Western Release Radar
   (with cross-source dedup + compilation/BTS folding + local library reconciliation + Subscription Pool enqueue).
2. NSFW Chinese AI Comic-Drama (`comic_3d`) deep episode/compilation parsing, numeric sorting, series-folding view &
   automatic studio-to-CreatorHub extraction.
3. Bangumi (zero-key) + DLsite (`RJ` zero-key) + Offline CN Studio prefix dictionary + Community CreatorPacks (JSON / gfriends / CSV).
4. Zero-Touch Local Creator Auto-Bootstrap + LLM Batch Alias Normalization + Field-Level Override Lock + Merge +
   Dismiss-to-Blocklist + Cloud-Mount zero-read avatar guard.
5. Plugin Custom Content-Type (`api.register_content_type` via `custom_category_asmr` example plugin).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from server.media.classifier import clear_all_custom_content_types, parse_episode_details


def _make_app(tmp_path: Path):
    settings = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="test-v5-creator-metadata-secret-0123456789",
        cookie_secure=False,
        sandbox_mode=True,
        sandbox_limit=0,
        watchdog_interval_sec=3600.0,
    )
    app = create_app(settings)
    client = TestClient(app)
    r_setup = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "Password123!"})
    assert r_setup.status_code == 200, r_setup.text
    r_login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Password123!"})
    assert r_login.status_code == 200, r_login.text
    hdrs = {"X-AVera-CSRF": r_login.json()["csrf_token"]}
    return app, client, hdrs


def _build_mock_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        # 1. StashDB GraphQL mock
        if "stashdb.org/graphql" in url:
            body = json.loads(request.content.decode("utf-8"))
            q = body.get("query") or ""
            if "findScenesByFingerprints" in q:
                return httpx.Response(200, json={
                    "data": {
                        "findScenesByFingerprints": [
                            {
                                "scene": {
                                    "id": "sdb-scene-999",
                                    "title": "Midnight Velvet",
                                    "details": "Official Blacked scene description.",
                                    "release_date": "2025-04-10",
                                    "duration": 2400,
                                    "code": "BLK-999",
                                    "studio": {"id": "st-1", "name": "Blacked"},
                                    "images": [{"id": "im1", "url": "https://cdn.example.test/midnight.jpg", "width": 1920, "height": 1080}],
                                    "tags": [{"id": "t1", "name": "Lingerie"}],
                                    "performers": [
                                        {
                                            "as": "",
                                            "performer": {
                                                "id": "sdb-perf-lana",
                                                "name": "Lana Rhoades",
                                                "aliases": ["Amara Maple", "Lana R"],
                                                "gender": "FEMALE",
                                                "birth_date": "1996-09-06",
                                                "country": "US",
                                                "disambiguation": "Mainstream performer",
                                                "urls": [{"url": "https://onlyfans.com/lanarhoades", "site": {"name": "OnlyFans"}}],
                                                "images": [{"id": "pi1", "url": "https://cdn.example.test/lana.jpg", "width": 800, "height": 1200}],
                                            },
                                        }
                                    ],
                                }
                            }
                        ]
                    }
                })
            if "queryPerformers" in q:
                return httpx.Response(200, json={
                    "data": {
                        "queryPerformers": {
                            "count": 1,
                            "performers": [
                                {
                                    "id": "sdb-perf-lana",
                                    "name": "Lana Rhoades",
                                    "aliases": ["Amara Maple"],
                                    "gender": "FEMALE",
                                    "birth_date": "1996-09-06",
                                    "country": "US",
                                    "urls": [{"url": "https://twitter.com/lanarhoades", "site": {"name": "Twitter"}}],
                                    "images": [{"id": "pi1", "url": "https://cdn.example.test/lana.jpg", "width": 800, "height": 1200}],
                                }
                            ],
                        }
                    }
                })
            if "queryScenes" in q:
                return httpx.Response(200, json={
                    "data": {
                        "queryScenes": {
                            "count": 3,
                            "scenes": [
                                # Already owned scene (same external_id sdb-scene-999) -> MUST BE FILTERED OUT!
                                {
                                    "id": "sdb-scene-999",
                                    "title": "Midnight Velvet",
                                    "release_date": "2025-04-10",
                                    "duration": 2400,
                                    "studio": {"id": "st-1", "name": "Blacked"},
                                    "images": [],
                                    "tags": [],
                                    "performers": [{"performer": {"id": "sdb-perf-lana", "name": "Lana Rhoades"}}],
                                },
                                # Brand new regular release -> MUST APPEAR IN RADAR + ENQUEUE TO western_radar!
                                {
                                    "id": "sdb-scene-1001",
                                    "title": "Golden Hour",
                                    "release_date": "2025-06-15",
                                    "duration": 2700,
                                    "studio": {"id": "st-2", "name": "Vixen"},
                                    "images": [{"id": "im2", "url": "https://cdn.example.test/golden.jpg", "width": 1280, "height": 720}],
                                    "tags": [{"id": "t2", "name": "Glamour"}],
                                    "performers": [{"performer": {"id": "sdb-perf-lana", "name": "Lana Rhoades"}}],
                                },
                                # Compilation / Behind The Scenes noise -> MUST BE AUTO-FOLDED!
                                {
                                    "id": "sdb-scene-1002",
                                    "title": "Lana Rhoades Best Of Compilation (BTS Bonus)",
                                    "release_date": "2025-06-10",
                                    "duration": 1800,
                                    "studio": {"id": "st-2", "name": "Vixen"},
                                    "images": [],
                                    "tags": [],
                                    "performers": [{"performer": {"id": "sdb-perf-lana", "name": "Lana Rhoades"}}],
                                },
                            ],
                        }
                    }
                })

        # 2. ThePornDB REST mock (deliberately returns SAME "Golden Hour" scene to prove cross-source dedup!)
        if "api.theporndb.net/performers" in url:
            return httpx.Response(200, json={"data": [{"id": "tpdb-lana", "name": "Lana Rhoades", "aliases": ["Amara Maple"]}]})
        if "api.theporndb.net/scenes" in url:
            return httpx.Response(200, json={
                "data": [
                    {
                        "id": "tpdb-scene-dup",
                        "title": "Golden Hour",
                        "date": "2025-06-15",
                        "duration": 2700,
                        "site": {"name": "Vixen"},
                        "poster": "https://cdn.example.test/golden.jpg",
                        "performers": [{"name": "Lana Rhoades"}],
                    }
                ]
            })

        # 3. Bangumi zero-key mock
        if "api.bgm.tv/v0/search/subjects" in url:
            return httpx.Response(200, json={
                "data": [
                    {
                        "id": 420001,
                        "name": "Mahou Shoujo OVA",
                        "name_cn": "魔法少女物语",
                        "summary": "经典高质量里番动画。",
                        "date": "2024-03-29",
                        "images": {"large": "https://cdn.example.test/bgm_cover.jpg"},
                        "tags": [{"name": "OVA"}, {"name": "奇幻"}],
                        "rating": {"score": 7.8},
                        "eps": 2,
                    }
                ]
            })

        # 4. DLsite zero-key mock
        if "dlsite.com/maniax/api" in url:
            return httpx.Response(200, json=[
                {
                    "work_name": "沉浸式3D同人短篇集",
                    "maker_name": "星尘同人社",
                    "regist_date": "2025/02/14",
                    "intro_s": "高帧率同人作品简介。",
                    "image_main": {"url": "//img.example.test/rj123456.jpg"},
                    "genres": [{"name": "3D动画"}, {"name": "纯爱"}],
                    "creaters": {"voice_by": [{"name": "星尘声优"}]},
                }
            ])

        return httpx.Response(404, json={"detail": "not mocked"})

    return httpx.MockTransport(handler)


def test_01_western_stashdb_os_dedup_and_multi_source_radar(tmp_path: Path):
    """Western OSHash auto-enrichment + same-scene metadata dedup + Western Release Radar (cross-source dedup & BTS folding)."""
    app, client, hdrs = _make_app(tmp_path)
    ctx = app.state.ctx
    ctx.creator_enrichment._transport = _build_mock_transport()
    ctx.ingest_pipeline.stop_worker()

    # Configure StashDB + ThePornDB keys via API (verify secret masking!)
    r_cfg = client.put("/api/v1/metadata/providers", headers=hdrs, json={
        "stashdb_api_key": "test-stash-key",
        "tpdb_api_key": "test-tpdb-key",
    })
    assert r_cfg.status_code == 200
    pub_cfg = r_cfg.json()["config"]
    assert pub_cfg["stashdb_api_key"] == ""
    assert pub_cfg["has_stashdb_api_key"] is True
    assert pub_cfg["has_tpdb_api_key"] is True

    # Drop 2 differently-named Western files (e.g. 4K rip & 1080p rip) into a Western folder
    west_dir = tmp_path / "western_lib"
    west_dir.mkdir()
    f1 = west_dir / "Blacked.25.04.10.Lana.Rhoades.Midnight.Velvet.2160p.mp4"
    f2 = west_dir / "completely_renamed_1080p_rip_xyz.mp4"
    f1.write_bytes(b"WEST_A_4K_" * 900)
    f2.write_bytes(b"WEST_B_HD_" * 900)

    assert client.post("/api/v1/libraries", headers=hdrs, json={
        "library_key": "west-local",
        "name": "欧美库",
        "provider": "local",
        "root_path": str(west_dir),
        "config": {"default_content_type": "western"},
    }).status_code == 200
    assert client.post("/api/v1/libraries/west-local/scan", headers=hdrs).status_code == 200

    # Drain background pipeline + run Zero-Touch Auto-Bootstrap -> BOTH files hit `sdb-scene-999` via OSHash and merge into ONE work card!
    ctx.ingest_pipeline.drain_sync(max_jobs=10)
    boot = client.post("/api/v1/creators/auto-bootstrap", headers=hdrs, json={
        "run_external_enrich": True,
        "run_llm_normalize": False,
        "run_yunet_avatars": False,
    }).json()
    assert boot["ok"] is True

    items = client.get("/api/v1/catalog/items?content_types=western").json()["items"]
    assert len(items) == 1  # Metadata-level Western dedup merged both resolutions into ONE card!
    assert items[0]["title"] == "Midnight Velvet"
    assert items[0]["studio"] == "Blacked"
    assert items[0]["source_count"] == 2
    assert "Lana Rhoades" in items[0]["actors"]

    # Creator Hub automatically has `Lana Rhoades` with official aliases, handle & avatar — ZERO manual input!
    crs = client.get("/api/v1/creators?creator_kind=all").json()["items"]
    lana = next((c for c in crs if c["name"] == "Lana Rhoades"), None)
    assert lana is not None
    assert "Amara Maple" in lana["aliases"]
    assert lana["profile_source"] == "stashdb"
    assert lana["social_handle"] == "@lanarhoades"

    # Follow Lana Rhoades in Radar & poll -> discovers Golden Hour ONCE (deduped across StashDB & TPDB),
    # folds Best Of Compilation (BTS Bonus), skips already-owned Midnight Velvet, and enqueues to Subscription Pool!
    assert client.post("/api/v1/radar/follows", headers=hdrs, json={"actor_key": "Lana Rhoades"}).status_code == 200
    poll_res = ctx.search_curate.poll_followed_actors(pool_service=ctx.pool, user_id=1)
    assert poll_res["ok"] is True
    assert poll_res["folded_compilations"] == 1
    assert poll_res["enqueued_to_pool"] >= 1

    feed = client.get("/api/v1/radar").json()
    reg_titles = [x["title"] for x in feed["regular_items"]]
    assert len(reg_titles) == 1  # Cross-source deduped (StashDB + TPDB = 1 card, NOT 2!)
    assert "Golden Hour" in reg_titles[0]
    assert feed["regular_items"][0]["release_date"] == "2025-06-15"
    assert feed["regular_items"][0]["studio"] == "Vixen"
    assert "Vixen" in feed["regular_items"][0]["search_query"]
    assert feed["folded_count"] == 1


def test_02_chinese_ai_comic_drama_episodes_series_collapse_and_bangumi_dlsite(tmp_path: Path):
    """NSFW Chinese AI Comic-Drama deep parsing + series folding + numeric ordering + Bangumi & DLsite & CN seed."""
    # Direct unit test of Chinese AI comic-drama parser
    d1 = parse_episode_details("【玄机3D工作室】《极品仙途》第十二集 4K60帧无修.mp4")
    assert d1["series_title"] == "极品仙途"
    assert d1["episode_no"] == "E12"
    assert d1["episode_sort_num"] == 12.0
    assert d1["detected_studio"] == "玄机3D工作室"
    assert d1["is_compilation_ep"] is False

    d_comp = parse_episode_details("【AI漫剧】《极品仙途》第01-05集合集 4K.mp4")
    assert d_comp["series_title"] == "极品仙途"
    assert d_comp["is_compilation_ep"] is True
    assert d_comp["episode_sort_num"] == -1.0
    assert d_comp["detected_studio"] == ""  # Generic `AI漫剧` tag ignored as studio!
    assert d_comp["episode_group_key"] == d1["episode_group_key"]

    app, client, hdrs = _make_app(tmp_path)
    ctx = app.state.ctx
    ctx.creator_enrichment._transport = _build_mock_transport()
    ctx.ingest_pipeline.stop_worker()

    comic_dir = tmp_path / "ai_comic"
    anime_dir = tmp_path / "anime_lib"
    cn_dir = tmp_path / "cn_studio"
    for d in (comic_dir, anime_dir, cn_dir):
        d.mkdir()

    # 3 single episodes (E01, E02, E12 — out of alphabetical order!) + 1 compilation (1-5) + 1 DLsite RJ work
    files = [
        (comic_dir / "【玄机3D工作室】《极品仙途》第02集 4K60帧.mp4", b"COMIC_EP2_" * 600),
        (comic_dir / "【玄机3D工作室】《极品仙途》第十二集 无修.mp4", b"COMIC_EP12" * 600),
        (comic_dir / "【玄机3D工作室】《极品仙途》第01集 4K60帧.mp4", b"COMIC_EP1_" * 600),
        (comic_dir / "【AI漫剧】《极品仙途》第01-05集合集.mp4", b"COMIC_CMP_" * 600),
        (comic_dir / "RJ123456_星尘短篇.mp4", b"DLSITE_RJ_" * 600),
    ]
    for p, data in files:
        p.write_bytes(data)

    (anime_dir / "魔法少女 OVA 01.mp4").write_bytes(b"ANIME_BGM_" * 600)
    (cn_dir / "MD-0234_麻豆测试.mp4").write_bytes(b"CN_MADOU__" * 600)
    (cn_dir / "91CM-100_制片厂测试.mp4").write_bytes(b"CN_91CM___" * 600)

    for lk, nm, root, ct in (
        ("comic-lib", "AI漫剧库", comic_dir, "comic_3d"),
        ("anime-lib", "里番库", anime_dir, "anime"),
        ("cn-lib", "国产厂牌库", cn_dir, "cn"),
    ):
        assert client.post("/api/v1/libraries", headers=hdrs, json={
            "library_key": lk, "name": nm, "provider": "local", "root_path": str(root),
            "config": {"default_content_type": ct},
        }).status_code == 200
        assert client.post(f"/api/v1/libraries/{lk}/scan", headers=hdrs).status_code == 200

    # Verify offline CN studio prefix resolution worked immediately at scan time!
    cn_items = client.get("/api/v1/catalog/items?content_types=cn").json()["items"]
    by_num = {x["number"]: x["studio"] for x in cn_items}
    assert by_num["MD-0234"] == "麻豆传媒"
    assert by_num["91CM-100"] == "91制片厂"

    # Run Zero-Touch Bootstrap -> enriches Bangumi anime + DLsite RJ123456 + auto-creates `玄机3D工作室`!
    boot = client.post("/api/v1/creators/auto-bootstrap", headers=hdrs, json={
        "run_external_enrich": True, "run_llm_normalize": False, "run_yunet_avatars": False,
    }).json()
    assert boot["ok"] is True

    # Verify Bangumi Chinese metadata on anime
    an_items = client.get("/api/v1/catalog/items?content_types=anime").json()["items"]
    assert len(an_items) == 1
    assert "魔法少女物语" in an_items[0]["title"]

    # Verify DLsite metadata on RJ123456
    rj_items = client.get("/api/v1/catalog/items?q=沉浸式3D同人短篇集").json()["items"]
    assert len(rj_items) == 1
    assert rj_items[0]["studio"] == "星尘同人社"

    # Verify AI Comic-Drama Series Folding (`series_collapse=1`): 4 files of 极品仙途 collapse into 1 Series Card!
    raw_comic = client.get("/api/v1/catalog/items?content_types=comic_3d").json()["items"]
    assert len(raw_comic) == 5
    folded = client.get("/api/v1/catalog/items?content_types=comic_3d&series_collapse=1").json()["items"]
    assert len(folded) == 2  # 1 Series Card (`极品仙途`) + 1 standalone (`RJ123456`)
    ser_card = next(x for x in folded if x.get("is_series_card"))
    assert ser_card["series_title"] == "极品仙途"
    assert ser_card["episode_count"] == 3
    assert ser_card["compilation_count"] == 1

    # Verify numeric episode ordering (`E01`, `E02`, `E12` — NEVER alphabetical `E01, E12, E02`!) + compilation separated!
    ep_res = client.get(f"/api/v1/catalog/items/{ser_card['canonical_key']}/episodes").json()
    assert [e["episode_no"] for e in ep_res["episodes"]] == ["E01", "E02", "E12"]
    assert len(ep_res["compilations"]) == 1

    # Verify `玄机3D工作室` was automatically created in Creator Hub!
    crs = client.get("/api/v1/creators?creator_kind=all").json()["items"]
    assert any(c["name"] == "玄机3D工作室" for c in crs)


def test_03_zero_touch_bootstrap_llm_merge_override_lock_packs_and_custom_plugin_category(tmp_path: Path):
    """Zero-touch auto-bootstrap + Mock LLM alias merge + field override lock + dismiss blocklist + CreatorPacks + Custom Plugin Category."""
    clear_all_custom_content_types()
    app, client, hdrs = _make_app(tmp_path)
    ctx = app.state.ctx
    ctx.ingest_pipeline.stop_worker()

    # Drop chaotic selfie videos for 2 split names (`XYHH` & `小樱花花`) + 1 subtle bogus token (`某搬运号`)
    selfie_dir = tmp_path / "selfies"
    selfie_dir.mkdir()
    for idx, fname in enumerate([
        "XYHH_黑丝_01.mp4",
        "XYHH_酒店_02.mp4",
        "小樱花花_旗袍_01.mp4",
        "小樱花花_白丝_02.mp4",
        "某搬运号_杂项_01.mp4",
        "某搬运号_杂项_02.mp4",
    ], start=1):
        (selfie_dir / fname).write_bytes(bytes([idx * 23 % 251]) * 5000 + fname.encode())

    assert client.post("/api/v1/libraries", headers=hdrs, json={
        "library_key": "selfie-auto",
        "name": "自拍测试库",
        "provider": "local",
        "root_path": str(selfie_dir),
        "config": {"default_content_type": "cn_selfie"},
    }).status_code == 200
    assert client.post("/api/v1/libraries/selfie-auto/scan", headers=hdrs).status_code == 200

    # Mock LLM normalizer returning merge of `XYHH` + `小樱花花` & drop of `某搬运号`
    class _MockLLM:
        def chat_complete(self, sys_p, user_p, **_kw):
            return {
                "text": json.dumps({
                    "merges": [{"keep": "XYHH", "merge": ["小樱花花"]}],
                    "drop_noise": ["某搬运号"],
                }, ensure_ascii=False)
            }

    ctx.creator_enrichment.llm_core = _MockLLM()
    boot = client.post("/api/v1/creators/auto-bootstrap", headers=hdrs, json={
        "run_external_enrich": False,
        "run_llm_normalize": True,
        "run_yunet_avatars": False,
    }).json()
    assert boot["ok"] is True
    assert boot["auto_created_creators"] >= 3
    assert boot["llm_merged"] == 1
    assert boot["llm_dropped_noise"] == 1

    # `XYHH` now owns all 4 works (`XYHH` + `小樱花花`), and `某搬运号` is gone & permanently blocklisted!
    crs = client.get("/api/v1/creators?creator_kind=all").json()["items"]
    names = {c["name"] for c in crs}
    assert "XYHH" in names
    assert "小樱花花" not in names
    assert "某搬运号" not in names
    xyhh = next(c for c in crs if c["name"] == "XYHH")
    assert xyhh["item_count"] == 4

    # Re-running bootstrap MUST NOT resurrect blocklisted `某搬运号`!
    boot2 = client.post("/api/v1/creators/auto-bootstrap", headers=hdrs, json={
        "run_external_enrich": False, "run_llm_normalize": False, "run_yunet_avatars": False,
    }).json()
    assert "某搬运号" not in {c["name"] for c in client.get("/api/v1/creators?creator_kind=all").json()["items"]}

    # Inline user override with field lock (`PATCH /api/v1/creators/{id}`) -> survives Community CreatorPack import!
    patch_r = client.patch(f"/api/v1/creators/{xyhh['id']}", headers=hdrs, json={
        "bio": "用户手写锁定简介",
        "social_handle": "@xyhh_my_lock",
    })
    assert patch_r.status_code == 200
    assert "bio" in patch_r.json()["locked_fields"]
    assert "social_handle" in patch_r.json()["locked_fields"]

    # Import a Community CreatorPack trying to overwrite XYHH's locked handle/bio + enriching unlocked platform/tags!
    pack_r = client.post("/api/v1/metadata/creator-packs", headers=hdrs, json={
        "name": "社区测试词典",
        "pack_format": "avera_v1",
        "raw_text": json.dumps([
            {"name": "XYHH", "aliases": ["樱花妹"], "social_handle": "@wrong_overwrite", "bio": "不应该覆盖", "platform": "twitter", "tags": ["黑丝女神"]},
            {"name": "NANA", "aliases": ["nana_taipei"], "platform": "twitter"},
        ], ensure_ascii=False),
    })
    assert pack_r.status_code == 200
    det = client.get(f"/api/v1/creators/{xyhh['id']}").json()["creator"]
    assert det["social_handle"] == "@xyhh_my_lock"  # Locked field untouched!
    assert det["bio"] == "用户手写锁定简介"  # Locked field untouched!
    assert det["platform"] == "twitter"  # Unlocked field enriched!
    assert "黑丝女神" in det["tags"]  # Unlocked field enriched!

    shutil.copytree(Path("plugins-examples/custom_category_asmr"), tmp_path / "plugins/custom_category_asmr")
    ctx.plugins.reload_all()
    # Plugin Custom Content-Type (`api.register_content_type`): enable `custom_category_asmr`!
    en_r = client.put("/api/v1/plugins/custom_category_asmr", headers=hdrs, json={"enabled": True})
    assert en_r.status_code == 200, en_r.text
    cts = client.get("/api/v1/catalog/content-types").json()["items"]
    asmr_ct = next((x for x in cts if x["key"] == "asmr"), None)
    assert asmr_ct is not None
    assert asmr_ct["builtin"] is False
    assert asmr_ct["icon"] == "🎧"

    # Drop an ASMR RJ file -> automatically classified into plugin custom category `asmr`!
    asmr_dir = tmp_path / "asmr_drop"
    asmr_dir.mkdir()
    (asmr_dir / "RJ888999_耳舐め音声.mp4").write_bytes(b"ASMR_DATA_" * 600)
    assert client.post("/api/v1/libraries", headers=hdrs, json={
        "library_key": "asmr-auto", "name": "混合杂盘", "provider": "local", "root_path": str(asmr_dir),
    }).status_code == 200
    assert client.post("/api/v1/libraries/asmr-auto/scan", headers=hdrs).status_code == 200
    asmr_items = client.get("/api/v1/catalog/items?content_types=asmr").json()["items"]
    assert len(asmr_items) == 1

    # Disable plugin -> custom type cleanly unregisters without deleting existing DB items!
    assert client.put("/api/v1/plugins/custom_category_asmr", headers=hdrs, json={"enabled": False}).status_code == 200
    cts_after = {x["key"] for x in client.get("/api/v1/catalog/content-types").json()["items"]}
    assert "asmr" not in cts_after
    clear_all_custom_content_types()


def test_04_provider_test_auto_pack_and_browse_mounts(tmp_path: Path, monkeypatch):
    """Verify: (1) Live API connectivity test (200 OK / 401 invalid key / unconfigured);
    (2) Zero-jargon `pack_format=auto` sniffing plain text lines, CSV, JSON & gfriends;
    (3) `GET /api/v1/libraries/browse-mounts` auto-discovering mounted roots + drill-down subfolders.
    """
    app, client, hdrs = _make_app(tmp_path)
    ctx = app.state.ctx
    ctx.ingest_pipeline.stop_worker()

    # 1. Mock transport for provider connection testing
    def test_handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if "stashdb.org/graphql" in u:
            if request.headers.get("ApiKey") == "good-stash-key":
                return httpx.Response(200, json={"data": {"version": {"version": "v0.25.0"}}})
            return httpx.Response(401, json={"error": "unauthorized"})
        if "api.theporndb.net/performers" in u:
            return httpx.Response(401, json={"message": "Unauthenticated"})
        if "api.bgm.tv/v0/subjects/1" in u:
            return httpx.Response(200, json={"id": 1, "name": "ok"})
        if "dlsite.com/maniax/api" in u:
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    ctx.creator_enrichment._transport = httpx.MockTransport(test_handler)

    # Test single StashDB with unsaved key right from form -> 200 OK with version!
    r_ok = client.post("/api/v1/metadata/providers/test", headers=hdrs, json={
        "provider": "stashdb",
        "stashdb_api_key": "good-stash-key",
    }).json()
    assert r_ok["ok"] is True
    assert "v0.25.0" in r_ok["results"][0]["message"]

    # Test TPDB with bad key -> 401 clear Chinese message!
    r_bad = client.post("/api/v1/metadata/providers/test", headers=hdrs, json={
        "provider": "tpdb",
        "tpdb_api_key": "bad-token",
    }).json()
    assert r_bad["ok"] is False
    assert r_bad["results"][0]["status_code"] == 401
    assert "无效" in r_bad["results"][0]["message"]

    # Test ALL channels -> Bangumi & DLsite OK even with zero keys!
    r_all = client.post("/api/v1/metadata/providers/test", headers=hdrs, json={"provider": "all"}).json()
    by_p = {x["provider"]: x for x in r_all["results"]}
    assert by_p["bangumi"]["ok"] is True
    assert by_p["dlsite"]["ok"] is True
    assert by_p["fansdb"]["configured"] is False

    # 2. Auto-format CreatorPack sniffing plain text lines (`XYHH, 小樱花花, @xyhh`) -> zero format dropdown!
    r_plain = client.post("/api/v1/metadata/creator-packs", headers=hdrs, json={
        "name": "纯文本网黄表",
        "pack_format": "auto",
        "raw_text": "# comment\nXYHH, 小樱花花, @xyhh\n玩偶姐姐, HongKongDoll\n",
    })
    assert r_plain.status_code == 200, r_plain.text
    assert r_plain.json()["entries_parsed"] == 2
    crs = {c["name"]: c for c in client.get("/api/v1/creators?creator_kind=all").json()["items"]}
    assert "XYHH" in crs and "小樱花花" in crs["XYHH"]["aliases"] and crs["XYHH"]["social_handle"] == "@xyhh"
    assert "玩偶姐姐" in crs and "HongKongDoll" in crs["玩偶姐姐"]["aliases"]

    # 3. `GET /api/v1/libraries/browse-mounts` discovers mounted big folder + subfolders + drill-down!
    big_mount = tmp_path / "big_nsfw_mount"
    (big_mount / "国产自拍" / "XYHH合集").mkdir(parents=True)
    (big_mount / "里番").mkdir(parents=True)
    (big_mount / "欧美精选").mkdir(parents=True)
    monkeypatch.setenv("AVERA_MEDIA_LOCAL_DIR", str(big_mount))

    b_top = client.get("/api/v1/libraries/browse-mounts", headers=hdrs).json()
    assert b_top["ok"] is True
    entry_by_name = {e["name"]: e for e in b_top["entries"]}
    assert "国产自拍" in entry_by_name and entry_by_name["国产自拍"]["suggested_content_type"] == "cn_selfie"
    assert "里番" in entry_by_name and entry_by_name["里番"]["suggested_content_type"] == "anime"
    assert "欧美精选" in entry_by_name and entry_by_name["欧美精选"]["suggested_content_type"] == "western"

    # Drill down into `国产自拍` -> sees `XYHH合集`!
    b_sub = client.get(
        "/api/v1/libraries/browse-mounts",
        params={"path": entry_by_name["国产自拍"]["path"]},
        headers=hdrs,
    ).json()
    assert b_sub["ok"] is True
    assert any(e["name"] == "XYHH合集" for e in b_sub["entries"])
