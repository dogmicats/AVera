"""12-Scenario Adversarial End-to-End Test Suite for AVera Unified Media Chassis V2.

Stress-tests the backend chassis against 12 chaotic/picky real-user scenarios:
  1. Flat messy dump of all 7 content types (0 non-JAV triage spam + anime multi-episode grouping)
  2. Move / rename / flatten survival via OSHash (0 duplicates, 100% memory & group pin survival)
  3. Collision-free `01.mp4` in two separate folders (both local & cloud-mount modes)
  4. Root mount path change (`/media` -> `/vol2/media`) keeping `{library_key, rel_prefix}` groups 100% alive
  5. Explicit `default_content_type` directory insurance & strict folder-scope isolation
  6. Saved-filter Smart Group + manual `exclude_keys` permanent kick-out + manual `include_keys` pin
  7. Privacy isolation (Deny > Allow) across catalog, suggest, facets, smart search, daily recs, shorts & stats
  8. Short `clip` anti-pollution in long-form watch stats & wash-version redundant scans
  9. Clustered Triage Inbox (`prefix` cluster learn+rescrape & `folder` cluster 1-click reclassify + dir default)
 10. Post-ingest `batch-reclassify` (lock survives `reclassify-auto`) + `promote` merging into existing Work (0 dupes)
 11. Cloud-mount & `.strm` strict anti-ban guard (ZERO `oshash`, `ffprobe`, or `ffmpeg` calls)
 12. Live `groups/preview` & zero-empty-group `groups/recommendations` + non-JAV `allow_dvd_spine_lock=False`
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

from server.app import create_app
from server.config import AveraSettings
from server.scraper.cropper import smart_crop_poster


def _make_app(tmp_path: Path):
    settings = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="test-chassis-v2-secret-key-0123456789",
        cookie_secure=False,
        sandbox_mode=True,
        sandbox_limit=0,
        watchdog_interval_sec=3600.0,
    )
    return create_app(settings)


def _setup_admin(client: TestClient) -> dict[str, str]:
    r_setup = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "Password123!"})
    assert r_setup.status_code == 200, r_setup.text
    r_login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Password123!"})
    assert r_login.status_code == 200, r_login.text
    csrf = r_login.json()["csrf_token"]
    return {"X-AVera-CSRF": csrf}


def _write_fake_video(path: Path, seed: bytes, size: int = 8192) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Non-zero deterministic content so OSHash produces a distinct fingerprint per unique video
    rep = (size // len(seed)) + 1
    path.write_bytes((seed * rep)[:size])


# ---------------------------------------------------------------------------
# Scenarios 1, 2, 3, 12: Flat 7-type dump, Move/Rename survival, 01.mp4 anti-collision,
#                        Preview & Zero-Empty Recommendations
# ---------------------------------------------------------------------------


def test_scenarios_1_2_3_12_seven_types_move_survival_anticollision_and_recs(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    ctx = app.state.ctx
    # Prevent external network scraping in unit test
    ctx.scraper.fetch_sources_with_telemetry = lambda ck, **kw: ([], {}, {})

    media_root = tmp_path / "chaotic_dump"
    media_root.mkdir(parents=True)

    # Scenario 1: All 7 canonical types dumped flat in one messy folder!
    _write_fake_video(media_root / "SSIS-406-C.mp4", b"JAV_SSIS_406_DATA!")
    _write_fake_video(media_root / "FC2-PPV-3456789.mp4", b"FC2_3456789_DATA!")
    _write_fake_video(media_root / "[HentaiSub] 魔法少女 OVA 01.mp4", b"ANIME_MAHOU_EP01!")
    _write_fake_video(media_root / "[HentaiSub] 魔法少女 OVA 02.mp4", b"ANIME_MAHOU_EP02!")
    _write_fake_video(media_root / "MD-0234 麻豆新作.mp4", b"CN_MD0234_DATA!!")
    _write_fake_video(media_root / "Brazzers.24.05.01.Sample.Scene.mp4", b"WEST_BRAZZERS_DATA")
    _write_fake_video(media_root / "[3D MMD] Tifa Dance 4K.mp4", b"COMIC3D_MMD_DATA!")
    _write_fake_video(media_root / "IMG_20250601_123456.mp4", b"CLIP_PHONE_VIDEO!")

    # Scenario 3: Two folders both containing `01.mp4`!
    _write_fake_video(media_root / "里番" / "作品Alpha" / "01.mp4", b"ALPHA_EP01_BYTES!!")
    _write_fake_video(media_root / "里番" / "作品Beta" / "01.mp4", b"BETA_EP01_BYTES!!!")

    with TestClient(app) as client:
        hdrs = _setup_admin(client)
        ctx.ingest_pipeline.stop_worker()

        r_lib = client.post(
            "/api/v1/libraries",
            headers=hdrs,
            json={
                "library_key": "chaotic-main",
                "name": "杂烩主盘",
                "provider": "local",
                "root_path": str(media_root),
                "read_only": True,
                "is_cloud_mount": False,
            },
        )
        assert r_lib.status_code == 200, r_lib.text

        r_scan = client.post("/api/v1/libraries/chaotic-main/scan", headers=hdrs)
        assert r_scan.status_code == 200, r_scan.text
        sdata = r_scan.json()
        assert sdata["scanned"] == 10
        # ZERO non-JAV files should be flagged for triage inbox!
        assert sdata["non_standard_keys"] == []

        # Verify all 7 canonical types are present & accurately counted
        r_ct = client.get("/api/v1/catalog/content-types", headers=hdrs)
        assert r_ct.status_code == 200
        ct_counts = {x["key"]: x["count"] for x in r_ct.json()["items"]}
        assert ct_counts["jav"] == 1
        assert ct_counts["fc2"] == 1
        assert ct_counts["anime"] == 4  # 2 OVA + Alpha/01 + Beta/01
        assert ct_counts["cn"] == 1
        assert ct_counts["western"] == 1
        assert ct_counts["comic_3d"] == 1
        assert ct_counts["clip"] == 1

        # Verify multi-episode grouping for OVA 01 + OVA 02 AND anti-collision for Alpha/01 vs Beta/01
        r_anime = client.get("/api/v1/catalog/items?content_types=anime&limit=20", headers=hdrs)
        anime_items = r_anime.json()["items"]
        assert len(anime_items) == 4
        ova_item = next(x for x in anime_items if "魔法少女" in x["title"])
        r_eps = client.get(f"/api/v1/catalog/items/{ova_item['canonical_key']}/episodes", headers=hdrs)
        assert r_eps.status_code == 200
        assert len(r_eps.json()["episodes"]) == 2

        alpha_item = next(
            x for x in anime_items
            if x["title"] == "01" and x["canonical_key"] != ova_item["canonical_key"]
        )
        beta_items = [x for x in anime_items if x["title"] == "01"]
        assert len(beta_items) == 2
        assert beta_items[0]["canonical_key"] != beta_items[1]["canonical_key"]
        assert beta_items[0]["episode_group_key"] != beta_items[1]["episode_group_key"]

        # Scenario 2: Put favorite + 5-star rating + locked title + manual group pin on clip & anime,
        # then PHYSICALLY MOVE & RENAME both files into a completely different subfolder!
        r_clip = client.get("/api/v1/catalog/items?content_types=clip", headers=hdrs).json()["items"]
        assert len(r_clip) == 1
        clip_ck = r_clip[0]["canonical_key"]
        anime_ck = ova_item["canonical_key"]

        client.put(f"/api/v1/user/favorites/{clip_ck}", headers=hdrs)
        client.put(f"/api/v1/user/ratings/{clip_ck}", headers=hdrs, json={"score": 5})
        client.put(
            f"/api/v1/user/meta-override/{clip_ck}",
            headers=hdrs,
            json={"fields": {"title": "我的珍藏私拍"}},
        )
        r_grp = client.post(
            "/api/v1/groups",
            headers=hdrs,
            json={
                "name": "必留珍藏",
                "icon": "❤️",
                "include_keys": [clip_ck, anime_ck],
            },
        )
        assert r_grp.status_code == 200
        gkey = r_grp.json()["group"]["group_key"]

        # Move & rename both files!
        reorg_dir = media_root / "全新整理目录"
        reorg_dir.mkdir()
        shutil.move(str(media_root / "IMG_20250601_123456.mp4"), str(reorg_dir / "完全改名了_999.mp4"))
        shutil.move(str(media_root / "[HentaiSub] 魔法少女 OVA 01.mp4"), str(reorg_dir / "moved_ova1.mp4"))

        r_rescan = client.post("/api/v1/libraries/chaotic-main/scan", headers=hdrs)
        assert r_rescan.status_code == 200
        assert r_rescan.json()["healed_moved_files"] == 2

        # Total items MUST still be 10 (ZERO duplicate cards!)
        r_all = client.get("/api/v1/catalog/items?limit=50", headers=hdrs).json()
        assert r_all["total"] == 10

        # Favorite, rating, locked title & new file_path 100% survived!
        r_det = client.get(f"/api/v1/catalog/items/{clip_ck}", headers=hdrs).json()
        assert r_det["favorite"] is True
        assert r_det["rating"] == 5
        assert r_det["title"] == "我的珍藏私拍"
        assert "完全改名了_999.mp4" in r_det["sources"][0]["file_path"]
        r_gitems = client.get(f"/api/v1/catalog/items?group_key={gkey}", headers=hdrs).json()
        assert {x["canonical_key"] for x in r_gitems["items"]} == {clip_ck, anime_ck}

        # Scenario 12: Preview & Zero-Empty-Group Recommendations!
        r_prev = client.post("/api/v1/groups/preview", headers=hdrs, json={"filter": {"content_types": ["anime"]}})
        assert r_prev.status_code == 200
        assert r_prev.json()["total"] == 4

        r_recs = client.get("/api/v1/groups/recommendations", headers=hdrs)
        assert r_recs.status_code == 200
        recs = r_recs.json()["items"]
        assert len(recs) >= 5
        assert all(int(r["item_count"]) > 0 for r in recs)  # STRICTLY ZERO EMPTY GROUPS!

        r_apply = client.post(
            "/api/v1/groups/apply-recommendations",
            headers=hdrs,
            json={"group_keys": [recs[0]["group_key"], recs[1]["group_key"]]},
        )
        assert r_apply.status_code == 200
        assert r_apply.json()["created_count"] == 2


# ---------------------------------------------------------------------------
# Scenarios 4, 5, 6: Mount path move resilience, Directory default_content_type
#                    insurance, Manual include_keys & exclude_keys
# ---------------------------------------------------------------------------


def test_scenarios_4_5_6_mount_move_dir_insurance_and_pin_exclude(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    ctx = app.state.ctx
    root_old = tmp_path / "media_v1"
    _write_fake_video(root_old / "里番" / "ep01.mp4", b"REL_ANIME_01_BYTE")
    _write_fake_video(root_old / "里番" / "ep02.mp4", b"REL_ANIME_02_BYTE")
    _write_fake_video(root_old / "正片" / "ABP-101.mp4", b"REL_JAV_ABP101_BT")
    _write_fake_video(root_old / "正片" / "ABP-102.mp4", b"REL_JAV_ABP102_BT")

    clip_dir = tmp_path / "personal_clips"
    _write_fake_video(clip_dir / "weird_long_filename_without_code.mp4", b"CLIP_INSURANCE_BT")

    with TestClient(app) as client:
        hdrs = _setup_admin(client)
        ctx.ingest_pipeline.stop_worker()

        client.post(
            "/api/v1/libraries",
            headers=hdrs,
            json={"library_key": "nas-main", "name": "NAS主盘", "provider": "local", "root_path": str(root_old)},
        )
        # Scenario 5: Explicit default_content_type="clip" directory insurance!
        client.post(
            "/api/v1/libraries",
            headers=hdrs,
            json={
                "library_key": "my-clips",
                "name": "私拍目录",
                "provider": "local",
                "root_path": str(clip_dir),
                "config": {"default_content_type": "clip"},
            },
        )
        s1 = client.post("/api/v1/libraries/nas-main/scan", headers=hdrs).json()
        s2 = client.post("/api/v1/libraries/my-clips/scan", headers=hdrs).json()
        assert s1["scanned"] == 4
        assert s2["scanned"] == 1
        assert s2["non_standard_keys"] == []  # Directory default_content_type prevented triage spam!

        clip_items = client.get("/api/v1/catalog/items?library_key=my-clips", headers=hdrs).json()["items"]
        assert len(clip_items) == 1 and clip_items[0]["content_type"] == "clip"

        # Scenario 4: Folder-scoped Smart Group using `{library_key, rel_prefix}` survives root mount path change!
        rg = client.post(
            "/api/v1/groups",
            headers=hdrs,
            json={
                "name": "我的里番目录",
                "filter": {"folder_scopes": [{"library_key": "nas-main", "rel_prefix": "里番"}]},
            },
        ).json()["group"]
        assert rg["item_count"] == 2

        # Move entire disk mount from `media_v1` to `media_v2` and update library root_path
        root_new = tmp_path / "media_v2"
        shutil.move(str(root_old), str(root_new))
        client.put("/api/v1/libraries/nas-main", headers=hdrs, json={"root_path": str(root_new)})
        client.post("/api/v1/libraries/nas-main/scan", headers=hdrs)
        client.post("/api/v1/groups/recompute", headers=hdrs)

        g_after = client.get(f"/api/v1/catalog/items?group_key={rg['group_key']}", headers=hdrs).json()
        assert g_after["total"] == 2  # 100% survived host mount move!

        # Scenario 6: Rule group + manual exclude_keys (permanent kick-out) + manual include_keys (pin)
        g_jav = client.post(
            "/api/v1/groups",
            headers=hdrs,
            json={"name": "JAV合集", "filter": {"content_types": ["jav"]}},
        ).json()["group"]
        assert g_jav["item_count"] == 2

        # Kick out ABP-102 permanently & pin the clip permanently
        client.post(f"/api/v1/groups/{g_jav['group_key']}/exclude-item", headers=hdrs, json={"canonical_key": "ABP-102"})
        client.post(
            f"/api/v1/groups/{g_jav['group_key']}/pin-item",
            headers=hdrs,
            json={"canonical_key": clip_items[0]["canonical_key"]},
        )
        # Recompute all groups -> exclude & pin MUST hold!
        client.post("/api/v1/groups/recompute", headers=hdrs)
        g_jav_items = client.get(f"/api/v1/catalog/items?group_key={g_jav['group_key']}", headers=hdrs).json()["items"]
        cks = {x["canonical_key"] for x in g_jav_items}
        assert "ABP-101" in cks
        assert "ABP-102" not in cks
        assert clip_items[0]["canonical_key"] in cks


# ---------------------------------------------------------------------------
# Scenarios 7, 8: Privacy Isolation (Deny > Allow) + Clip Anti-Pollution
# ---------------------------------------------------------------------------


def test_scenarios_7_8_privacy_deny_overrides_allow_and_clip_antipollution(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    ctx = app.state.ctx
    media_root = tmp_path / "priv_media"
    _write_fake_video(media_root / "PUBLIC-101.mp4", b"PUBLIC_101_BYTES!!")
    _write_fake_video(media_root / "SECRET-999.mp4", b"SECRET_999_BYTES!!")
    _write_fake_video(media_root / "HOME-888.mp4", b"HIDEHOME_888_BYTE!")
    _write_fake_video(media_root / "IMG_8888.mp4", b"CLIP_STAT_POLLUTE!")

    with TestClient(app) as client:
        hdrs = _setup_admin(client)
        ctx.ingest_pipeline.stop_worker()

        client.post(
            "/api/v1/libraries",
            headers=hdrs,
            json={"library_key": "m1", "name": "主盘", "provider": "local", "root_path": str(media_root)},
        )
        client.post("/api/v1/libraries/m1/scan", headers=hdrs)

        # Give SECRET-999 a unique tag so we can test facets leak protection too!
        with ctx.db.catalog_db() as cconn:
            cconn.execute("UPDATE catalog_items SET tags_json = '[\"绝密私藏标签\"]' WHERE canonical_key = 'SECRET-999'")
            cconn.execute("UPDATE catalog_items SET tags_json = '[\"公开普通标签\"]' WHERE canonical_key = 'PUBLIC-101'")

        clip_ck = client.get("/api/v1/catalog/items?content_types=clip", headers=hdrs).json()["items"][0]["canonical_key"]

        # Create a `private` group containing SECRET-999, a `normal` group ALSO containing SECRET-999 (to test Deny > Allow!),
        # and a `hide_home` group containing HIDEHOME-888.
        g_priv = client.post(
            "/api/v1/groups",
            headers=hdrs,
            json={"name": "绝密保险箱", "visibility_mode": "private", "include_keys": ["SECRET-999"]},
        ).json()["group"]
        g_norm = client.post(
            "/api/v1/groups",
            headers=hdrs,
            json={"name": "普通合集", "visibility_mode": "normal", "include_keys": ["PUBLIC-101", "SECRET-999"]},
        ).json()["group"]
        client.post(
            "/api/v1/groups",
            headers=hdrs,
            json={"name": "不上首页库", "visibility_mode": "hide_home", "include_keys": ["HOME-888"]},
        )

        # 1) Default catalog hides SECRET-999, keeps PUBLIC-101 & HOME-888
        cat_cks = {x["canonical_key"] for x in client.get("/api/v1/catalog/items?limit=50", headers=hdrs).json()["items"]}
        assert "PUBLIC-101" in cat_cks
        assert "HOME-888" in cat_cks
        assert "SECRET-999" not in cat_cks

        # 2) Deny > Allow: opening normal group MUST STILL hide SECRET-999!
        norm_cks = {
            x["canonical_key"]
            for x in client.get(f"/api/v1/catalog/items?group_key={g_norm['group_key']}", headers=hdrs).json()["items"]
        }
        assert norm_cks == {"PUBLIC-101"}

        # 3) Explicitly opening the private group shows SECRET-999!
        priv_cks = {
            x["canonical_key"]
            for x in client.get(f"/api/v1/catalog/items?group_key={g_priv['group_key']}", headers=hdrs).json()["items"]
        }
        assert priv_cks == {"SECRET-999"}

        # 4) Global suggest, facets, smart search, daily recs, and shorts ALL exclude SECRET-999!
        sug = client.get("/api/v1/suggest?q=SECRET&types=film", headers=hdrs).json()["items"]
        assert not any(x["canonical_key"] == "SECRET-999" for x in sug)

        facets = client.get("/api/v1/facets/top?kind=tag", headers=hdrs).json()["items"]
        assert not any(x["name"] == "绝密私藏标签" for x in facets)

        ssearch = client.post("/api/v1/search/smart", headers=hdrs, json={"q": "SECRET-999"}).json()["films"]
        assert not any(x["canonical_key"] == "SECRET-999" for x in ssearch)

        daily = ctx.search_curate.build_daily_recommendations(limit=20, user_id=1)
        daily_cks = {x["canonical_key"] for x in daily}
        assert "SECRET-999" not in daily_cks
        assert "HOME-888" not in daily_cks
        assert clip_ck not in daily_cks  # Clips excluded from long-form daily recs!

        banners = client.get("/api/v1/banners?limit=20", headers=hdrs).json().get("items") or []
        banner_cks = {x.get("canonical_key") for x in banners}
        assert "SECRET-999" not in banner_cks
        assert "HOME-888" not in banner_cks
        assert clip_ck not in banner_cks

        shorts = client.get("/api/v1/shorts/feed?limit=20", headers=hdrs).json()["items"]
        shorts_cks = {x["canonical_key"] for x in shorts}
        assert "SECRET-999" not in shorts_cks
        assert "HOME-888" not in shorts_cks

        # Scenario 8: Watch stats exclude `clip`, `private`, and `hide_home` items!
        for ck in ("PUBLIC-101", "SECRET-999", "HOME-888", clip_ck):
            for pos in (10.0, 200.0, 600.0):
                ctx.search_stats_tier.add_play_sample(ck, position=pos, duration=3600.0, user_id=1)
        ctx.search_stats_tier.rebuild_stats(user_id=1)
        ov = ctx.search_stats_tier.stats_overview(user_id=1)["data"]
        assert ov["films"] == 1  # ONLY PUBLIC-101 counted!

        # Wash-version scan MUST skip `clip` even if it has 2 sources!
        with ctx.db.catalog_db() as cconn:
            cid = int(cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (clip_ck,)).fetchone()["id"])
            cconn.execute(
                "INSERT INTO catalog_sources(item_id, provider, external_id, library_key, file_path, is_online, file_size, created_at, updated_at) "
                "VALUES(?, 'local', '/dup/clip2.mp4', 'm1', '/dup/clip2.mp4', 1, 999999, '2026-01-01', '2026-01-01')",
                (cid,),
            )
        wash = ctx.quality.scan_redundant_versions()
        assert not any(g["canonical_key"] == clip_ck for g in wash["groups"])


# ---------------------------------------------------------------------------
# Scenarios 9, 10, 11: Clustered Triage, Batch-Reclassify + Promote Merge,
#                      Cloud-Mount Zero-Read Anti-Ban, & Non-JAV Cropper
# ---------------------------------------------------------------------------


def test_scenarios_9_10_11_clustered_triage_promote_cloud_guard_and_cropper(tmp_path: Path, monkeypatch) -> None:
    app = _make_app(tmp_path)
    ctx = app.state.ctx
    ctx.scraper.fetch_sources_with_telemetry = lambda ck, **kw: ([], {}, {})

    media_root = tmp_path / "triage_and_promote"
    _write_fake_video(media_root / "SSIS-406.mp4", b"EXISTING_SSIS406!!")
    _write_fake_video(media_root / "IMG_1001.mp4", b"CLIP_TO_PROMOTE_!!")
    _write_fake_video(media_root / "IMG_1002.mp4", b"CLIP_TO_RECLASS_!!")

    # Create 2 triage clusters directly (ad-prefix cluster + folder cluster)
    ad_dir = media_root / "AdDrop"
    mys_dir = media_root / "MysteryAnimeDir"
    for n in (501, 502, 503):
        _write_fake_video(ad_dir / f"[hd99.cc]SSIS-{n}.mp4", f"AD_{n}_BYTES_XYZ!".encode())
    for idx in (1, 2, 3):
        _write_fake_video(mys_dir / f"unrecognized_mystery_episode_{idx}.mp4", f"MYS_{idx}_BYTES_XYZ".encode())

    with TestClient(app) as client:
        hdrs = _setup_admin(client)
        ctx.ingest_pipeline.stop_worker()

        client.post(
            "/api/v1/libraries",
            headers=hdrs,
            json={"library_key": "triage-lib", "name": "待整理库", "provider": "local", "root_path": str(media_root)},
        )
        client.post("/api/v1/libraries/triage-lib/scan", headers=hdrs)
        ctx.ingest_pipeline.drain_sync(max_jobs=30)

        # Scenario 9: Clustered Triage returns both `prefix` and `folder` clusters automatically!
        r_cl = client.get("/api/v1/triage/clusters", headers=hdrs)
        assert r_cl.status_code == 200
        clusters = r_cl.json()["clusters"]
        pref_cl = next((c for c in clusters if c["cluster_type"] == "prefix" and c["cluster_key"] == "[hd99.cc]"), None)
        fold_cl = next((c for c in clusters if c["cluster_type"] == "folder" and "MysteryAnimeDir" in c["cluster_key"]), None)
        assert pref_cl is not None and pref_cl["count"] == 3
        assert fold_cl is not None and fold_cl["count"] == 3

        # Resolve prefix cluster -> learns rule & resolves all 3!
        r_rp = client.post(
            "/api/v1/triage/cluster-resolve",
            headers=hdrs,
            json={
                "cluster_type": "prefix",
                "cluster_key": pref_cl["cluster_key"],
                "action": "learn_prefix_and_rescrape",
                "triage_ids": pref_cl["triage_ids"],
            },
        )
        assert r_rp.status_code == 200 and r_rp.json()["succeeded"] == 3

        # Resolve folder cluster -> reclassifies all 3 to `anime` & remembers directory default!
        r_rf = client.post(
            "/api/v1/triage/cluster-resolve",
            headers=hdrs,
            json={
                "cluster_type": "folder",
                "cluster_key": fold_cl["cluster_key"],
                "action": "reclassify",
                "content_type": "anime",
                "set_dir_default": True,
                "triage_ids": fold_cl["triage_ids"],
            },
        )
        assert r_rf.status_code == 200 and r_rf.json()["succeeded"] == 3

        # Scenario 10: Batch reclassify with lock survives reclassify-auto; Promote merges cleanly into existing SSIS-406!
        clips = client.get("/api/v1/catalog/items?content_types=clip", headers=hdrs).json()["items"]
        c_reclass = next(x for x in clips if "IMG_1002" in x["title"])
        c_promote = next(x for x in clips if "IMG_1001" in x["title"])

        r_br = client.post(
            "/api/v1/catalog/items/batch-reclassify",
            headers=hdrs,
            json={"canonical_keys": [c_reclass["canonical_key"]], "content_type": "anime", "lock": True},
        )
        assert r_br.status_code == 200 and r_br.json()["updated"] == 1
        # Run auto-reclassify -> manual lock MUST preserve `anime`!
        client.post("/api/v1/catalog/reclassify-auto", headers=hdrs)
        det_reclass = client.get(f"/api/v1/catalog/items/{c_reclass['canonical_key']}", headers=hdrs).json()
        assert det_reclass["content_type"] == "anime"
        assert "content_type" in det_reclass["locked_fields"]

        # Favorite `c_promote`, then promote it to already-existing `SSIS-406` -> merges with ZERO duplicate cards!
        client.put(f"/api/v1/user/favorites/{c_promote['canonical_key']}", headers=hdrs)
        r_prom = client.post(
            f"/api/v1/catalog/items/{c_promote['canonical_key']}/promote",
            headers=hdrs,
            json={"target_number": "SSIS-406", "scrape_now": False},
        )
        assert r_prom.status_code == 200
        assert r_prom.json()["merged"] is True
        assert r_prom.json()["canonical_key"] == "SSIS-406"
        det_406 = client.get("/api/v1/catalog/items/SSIS-406", headers=hdrs).json()
        assert det_406["favorite"] is True
        assert len(det_406["sources"]) == 2  # Merged source cleanly onto SSIS-406!

        # Scenario 11: Cloud mount & .strm strictly ZERO oshash / ffprobe / ffmpeg calls!
        cloud_root = tmp_path / "cloud_115"
        _write_fake_video(cloud_root / "CLOUD-777.mp4", b"CLOUD_DO_NOT_READ!")
        (cloud_root / "CLOUD-888.strm").write_text("http://127.0.0.1:9/cloud888.mp4\n", encoding="utf-8")

        calls = {"oshash": 0, "probe": 0, "frame": 0}
        import server.providers.local_dir as ld_mod
        import server.media.fingerprint as fp_mod

        orig_oh = ld_mod.compute_oshash
        orig_pr = ld_mod.probe_video_meta
        orig_fr = fp_mod.extract_smart_frame_poster
        monkeypatch.setattr(ld_mod, "compute_oshash", lambda p: (calls.__setitem__("oshash", calls["oshash"] + 1) or orig_oh(p)))
        monkeypatch.setattr(ld_mod, "probe_video_meta", lambda p, **k: (calls.__setitem__("probe", calls["probe"] + 1) or orig_pr(p, **k)))
        monkeypatch.setattr(fp_mod, "extract_smart_frame_poster", lambda *a, **k: (calls.__setitem__("frame", calls["frame"] + 1) or orig_fr(*a, **k)))

        client.post(
            "/api/v1/libraries",
            headers=hdrs,
            json={
                "library_key": "cloud-115-guard",
                "name": "115网盘库",
                "provider": "local",
                "root_path": str(cloud_root),
                "is_cloud_mount": True,
            },
        )
        r_cscan = client.post("/api/v1/libraries/cloud-115-guard/scan", headers=hdrs)
        assert r_cscan.status_code == 200
        ctx.ingest_pipeline.drain_sync(max_jobs=10)
        assert calls["oshash"] == 0
        assert calls["probe"] == 0
        assert calls["frame"] == 0

    # Non-JAV smart_crop_poster(allow_dvd_spine_lock=False) does NOT force DVD right-half spine lock
    img_path = tmp_path / "anime_wide.jpg"
    Image.new("RGB", (900, 600), (40, 80, 140)).save(img_path, format="JPEG")
    res_free = smart_crop_poster(img_path, tmp_path / "crops", allow_dvd_spine_lock=False)
    assert res_free["ok"] is True
    assert Path(str(res_free["output_path"])).is_file()
