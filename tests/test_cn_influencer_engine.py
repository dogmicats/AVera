"""Unit tests for general-purpose CN/Influencer extraction, self-growing dictionary, and feed."""
from __future__ import annotations

import json

import pytest

from server.domains.cn_influencer_engine import (
    extract_influencer_signal,
    is_clean_influencer_name,
    strip_noise_shells,
)
from test_delivery_radar import ctx


@pytest.mark.parametrize("raw,expected_type,expected_name", [
    ("delight_0077-23.8.24/稀缺 Onlyfans 大學學生妹delight 超級大禮包 完整收藏/1.mp4", "creator", "delight_0077"),
    ("与高三抖M反差小母狗@LoveLolita的激情搏斗 大合集 [181V12.7G/01.mp4", "creator", "LoveLolita"),
    ("349-被18cm的大肉棒插到白浆都跑出来了『小宅酱』被爸爸牵着狗链挨操(79V)/01.mp4", "creator", "小宅酱"),
    ("464-【极品航空空姐女神】专操空姐推特大神『宝马神』空姐制服/01.mp4", "creator", "宝马神"),
    ("【究极核弹】万人求档 超级女神【ChloePussy69】高价付费福利/01.mp4", "creator", "ChloePussy69"),
    ("《强烈推荐✅小女神》露脸邻家乖乖清纯美少女【罗利布林】私拍完结/01.mp4", "creator", "罗利布林"),
    ("青春无敌 推特高颜双马尾萝莉大奶粉鲍少女福利姬Asuku私拍/01.mp4", "creator", "Asuku"),
    ("大神凋零调教06年母狗 mini咪妮【75P 56V 50.4G】/1.mp4", "creator", "mini咪妮"),
    ("最新6月无水福利！人肉飞机杯，推特极品小母狗肉便器【咪妮】口爆/1.mp4", "creator", "咪妮"),
    ("人人社区地址2048.cc@调教大神约炮调教各种少妇学生妹~精选全国优质探花大合集【281V63.8G磁链种子】2048制作/1.mp4", "compilation", ""),
    ("469-【顶级女神网红摄影】超多极品『萌妹私拍 二次元萌妹 孙曼 少女纯欲』等12位女神激情绽放/BurningMan/v/1.mp4", "compilation", ""),
    ("490-【史诗级猎奇】各种社S翻车现场各种意想不到的有趣性场景307V/1.mp4", "compilation", ""),
    ("534.【U6A6.SU】全網網紅國產資源最快更新301/【U6A6.SU】影片/1.mp4", "ad_or_none", ""),
    ("扫码添加客服微信】私房猛药，助勃增硬，延时不射！无依赖！无效可退！/1.mp4", "ad_or_none", ""),
    ("刚刚结婚的美少妇和健身教练之间的偷情记录被曝光/V/V (10).mp4", "ad_or_none", ""),
])
def test_track_a_wild_chinese_folder_extraction(raw, expected_type, expected_name):
    sig = extract_influencer_signal(raw)
    assert sig["type"] == expected_type, f"got {sig} for {raw}"
    if expected_name:
        assert sig["name"] == expected_name


def test_clean_name_gatekeeper():
    for good in ("HongKongDoll", "LoveLolita", "AKAGUCCI7", "小宅酱", "91D先生", "Asuku", "咪妮MINI", "delight_0077", "瘦子探花"):
        assert is_clean_influencer_name(good), f"expected clean: {good}"
    for bad in (
        "281V63.8G磁链种子",
        "全国优质探花",
        "U6A6.SU】影片",
        "auto_create@2022.6.21 上午12.15.35 (349",
        "上午 (349",
        "极品稀缺大开眼界",
        "最强寸止 游戏挑战",
        "萌妹私拍二次元萌妹孙曼少女纯欲",
        "稀缺 Onlyfans 大学学生妹delight 超级大禮包 完整收藏",
        "扫码添加客服微信】私房猛药，助勃增硬，延时不射！",
        "刚刚结婚的美少妇和健身教练之间的偷情记录被曝光",
        "国产精品",
        "最近更新",
        "4V",
        "SBDQJDC11.16",
        "TGXMQ11.25",
        "sis001",
    ):
        assert not is_clean_influencer_name(bad), f"expected rejected: {bad}"


def test_reorganize_rescues_buried_creators_cleans_garbage_merges_variants_and_serves_feed(ctx):
    now = "2026-01-01T00:00:00Z"
    with ctx.db.user_db() as u:
        u.execute(
            "INSERT INTO creator_discover_entries("
            "canonical_key, canonical_name, kind, aliases_json, handles_json, avatar_url, bio, platform, style_tags_json, source_kind, source_name, dismissed, updated_at"
            ") VALUES('curated:yuzukitty','柚子猫','cn_selfie','[\"YuzuKitty\"]','[\"@yuzukitty\"]','/api/v1/creators/discover/asset/yuzu.webp','高人气福利姬','twitter','[\"Cosplay\",\"黑丝\"]','curated','站内精选',0,?)",
            (now,),
        )
    with ctx.db.catalog_db() as c:
        def add_actor(name, kind="cn_selfie"):
            c.execute(
                "INSERT INTO actors(canonical_name, creator_kind, profile_source, updated_at) VALUES(?,?,'auto_folder',?)",
                (name, kind, now),
            )
            return int(c.execute("SELECT id FROM actors WHERE canonical_name=?", (name,)).fetchone()[0])

        def add_item(key, title, rel_path, actor_id=0, dur=900):
            acts = []
            if actor_id:
                acts = [c.execute("SELECT canonical_name FROM actors WHERE id=?", (actor_id,)).fetchone()[0]]
            c.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, content_type, runtime_sec, actors_json, created_at, updated_at) "
                "VALUES(?,?,?,'cn_selfie',?,?,?,?)",
                (key, key, title, dur, json.dumps(acts, ensure_ascii=False), now, now),
            )
            iid = int(c.execute("SELECT id FROM catalog_items WHERE canonical_key=?", (key,)).fetchone()[0])
            c.execute(
                "INSERT INTO catalog_sources(item_id, provider, external_id, library_key, file_path, rel_path, duration_sec, is_online, is_strm, created_at, updated_at) "
                "VALUES(?,'local',?,'cn_lib',?, ?, ?, 1, 0, ?, ?)",
                (iid, key, f"/media/{rel_path}", rel_path, dur, now, now),
            )
            if actor_id:
                c.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?,?)", (iid, actor_id))
            return iid

        # 1) Dirty garbage actor that hides real creator `delight_0077`
        dirty_delight = add_actor("稀缺 Onlyfans 大学学生妹delight 超级大禮包 完整收藏")
        add_item("CN-1", "1", "delight_0077-23.8.24/稀缺 Onlyfans 大學學生妹delight 超級大禮包 完整收藏/1.mp4", dirty_delight, dur=1200)
        # 2) Pure spam garbage actor -> unlinked to unassigned, video preserved!
        dirty_spam = add_actor("281V63.8G磁链种子")
        spam_item = add_item("CN-2", "探花合集1", "人人社区地址2048.cc@精选全国优质探花大合集【281V63.8G磁链种子】/1.mp4", dirty_spam, dur=300)
        # 2b) Pure ad-spam actor -> unlinked AND recorded in creator_blocklist(token_norm)
        dirty_ad = add_actor("U6A6.SU】影片")
        add_item("CN-2B", "广告1", "534.【U6A6.SU】全網網紅國產資源最快更新301/【U6A6.SU】影片/1.mp4", dirty_ad, dur=240)
        # 3) Variant duplicate: LovELolita7 -> LoveLolita
        main_ll = add_actor("LoveLolita", kind="twitter_creator")
        dup_ll = add_actor("LovELolita7")
        add_item("CN-3", "ll1", "LoveLolita/1.mp4", main_ll, dur=800)
        add_item("CN-4", "ll2", "LovELolita7/2.mp4", dup_ll, dur=400)
        # 4) Local creator matching discover entry (`YuzuKitty` <-> `柚子猫`)
        yuzu = add_actor("YuzuKitty")
        add_item("CN-5", "cos", "YuzuKitty/1.mp4", yuzu, dur=1500)
        # 5) Unassigned long folder hiding `Asuku`
        add_item("CN-6", "a1", "青春无敌 推特高颜双马尾萝莉福利姬Asuku私拍/1.mp4", 0, dur=700)
        add_item("CN-7", "a2", "青春无敌 推特高颜双马尾萝莉福利姬Asuku私拍/2.mp4", 0, dur=200)

    res = ctx.cn_influencer.reorganize_cn_influencers(dry_run=False, use_llm=False, backfill_visuals=False)
    assert res["ok"] is True
    assert res["summary"]["discover_synced"] >= 1
    assert any(r["rescued_name"] == "delight_0077" for r in res["rescued_creators"])
    assert any(r["rescued_name"] == "Asuku" for r in res["rescued_creators"])
    assert any(g["name"] == "281V63.8G磁链种子" for g in res["removed_garbage"])
    assert any(m["source_name"] == "LovELolita7" and m["target_name"] == "LoveLolita" for m in res["merged_variants"])

    with ctx.db.catalog_db() as c:
        # Video from garbage actor is NEVER deleted, just cleanly unassigned!
        assert c.execute("SELECT 1 FROM catalog_items WHERE id=?", (spam_item,)).fetchone() is not None
        assert c.execute("SELECT 1 FROM item_actors WHERE item_id=?", (spam_item,)).fetchone() is None
        # YuzuKitty received avatar from discover entry `柚子猫`
        yrow = c.execute("SELECT avatar_path, aliases_json FROM actors WHERE id=?", (yuzu,)).fetchone()
        assert yrow["avatar_path"] == "/api/v1/creators/discover/asset/yuzu.webp"
        assert "柚子猫" in json.loads(yrow["aliases_json"])

    # Dedicated cn-feed endpoint filters cleanly by length & unassigned scope!
    feed_all = ctx.cn_influencer.list_cn_feed(scope="all", length="all", sort="duration_desc")
    assert feed_all["total"] == 8
    assert feed_all["items"][0]["duration_sec"] == 1500
    feed_long = ctx.cn_influencer.list_cn_feed(scope="all", length="long")
    assert all(x["duration_sec"] >= 600 for x in feed_long["items"])
    feed_unassigned = ctx.cn_influencer.list_cn_feed(scope="unassigned", length="all")
    assert feed_unassigned["total"] == 2 and any(x["id"] == spam_item for x in feed_unassigned["items"])
