"""Tests for the upgraded Hot Influencers (热门网黄) live trend, real visual & ready-release pipeline."""
from __future__ import annotations

import io
import json

import httpx
from PIL import Image

from server.domains import creator_trends_live as live_mod
from server.domains.creators import discover_popular_creators, ingest_creator_trends
from server.domains.creator_visuals import qualified_image
from server.ingest import creator_public
from test_subscription_inventory import api


def test_clean_candidate_name_filters_noise_and_keeps_real_influencers():
    for bad in (
        "AI增强",
        "11月",
        "2026",
        "全球首发",
        "精品自拍",
        "萝莉猎手",
        "我吃得这么好，她们肯定羡慕死我了",
        "Yui Xin Tw and gattouz0",
        "BunnyUmi & Gattouz",
        "糖心Vlog",
        "公鸡俱乐部",
    ):
        assert live_mod._clean_candidate_name(bad) == "", f"should reject noise: {bad}"

    for good in (
        "林千夜",
        "姚宛儿",
        "香香鲨",
        "yuumeilyn",
        "Kianna Dior",
        "lilim_azra",
        "何美绪",
    ):
        assert live_mod._clean_candidate_name(good), f"should accept clean creator: {good}"


def test_dirty_live_names_and_two_dimensional_titles_are_filtered():
    for name in ('fantia-4208396', '同人アキバ出版', 'SexSyndRome', 'COSPLAYTALES🦄', 'ブルームーン-BLUE MOON'):
        assert not live_mod._clean_candidate_name(name)
    assert all(query[0] != 'Fantia' for query in live_mod._LIVE_QUERIES)
    rss = '<rss><channel><item><title>3DCG anime collection</title></item><item><title>Fansly - Example - portrait</title></item></channel></rss>'
    assert len(live_mod.parse_sukebei_rss_items(rss)) == 1


def test_visuals_rank_before_pagination_and_directory_state(api, monkeypatch):
    from server.ingest import cn_directory, cn_identity
    _, ctx = api
    ingest_creator_trends(ctx.db, [
        {'canonical_name': 'AlphaCreator', 'kind': 'onlyfans', 'trend_score': 99},
        {'canonical_name': 'BetaCreator', 'kind': 'onlyfans', 'trend_score': 50},
    ], source_kind='plugin', source_plugin='test_ranking')
    monkeypatch.setattr(cn_identity, 'image_map', lambda conn, visuals, items: {
        p['canonical_key']: '/api/example-image' for p in items if p['canonical_name'] == 'BetaCreator'})
    with ctx.db.user_db() as conn:
        cn_directory.put(conn, 'cn_public_portraits_enabled', True)
    result = discover_popular_creators(ctx.db, source='test_ranking', mode='hot', limit=1)
    assert result['items'][0]['canonical_name'] == 'BetaCreator'
    assert result['directory_sources']['portraits'] is True


def test_sukebei_rss_and_view_image_extraction_and_fansly_api():
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0" xmlns:nyaa="https://sukebei.nyaa.si/xmlns/nyaa">
      <channel>
        <item>
          <title>【AI增强】糖心Vlog【全球首发】福利姬【香香鲨】户外露出合集</title>
          <guid isPermaLink="true">https://sukebei.nyaa.si/view/4123456</guid>
          <nyaa:seeders>32</nyaa:seeders>
          <nyaa:downloads>120</nyaa:downloads>
          <nyaa:infoHash>aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</nyaa:infoHash>
          <nyaa:size>1.4 GiB</nyaa:size>
          <pubDate>Tue, 22 Dec 2026 10:00:00 -0000</pubDate>
        </item>
        <item>
          <title>Fansly - yuumeilyn - Late Night Portrait 4K</title>
          <guid isPermaLink="true">https://sukebei.nyaa.si/view/4123457</guid>
          <nyaa:seeders>28</nyaa:seeders>
          <nyaa:downloads>90</nyaa:downloads>
          <nyaa:infoHash>bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb</nyaa:infoHash>
          <nyaa:size>2.1 GiB</nyaa:size>
          <pubDate>Tue, 22 Dec 2026 11:00:00 -0000</pubDate>
        </item>
      </channel>
    </rss>"""

    items = live_mod.parse_sukebei_rss_items(rss_xml)
    assert len(items) == 2
    assert items[0]["view_url"] == "https://sukebei.nyaa.si/view/4123456"

    name0, _, _, _ = live_mod._extract_creator_from_release(items[0]["title"], "cn_selfie", "糖心Vlog")
    assert name0 == "香香鲨"  # Must skip 【AI增强】 and 【全球首发】!

    name1, _, kind1, plat1 = live_mod._extract_creator_from_release(items[1]["title"], "onlyfans", "Fansly")
    assert name1 == "yuumeilyn" and kind1 == "onlyfans" and plat1 == "Fansly"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "sukebei.nyaa.si/view/4123456" in url:
            return httpx.Response(
                200,
                text='<div id="torrent-description">preview https://imagetwist.com/abc123/shot.jpg</div>',
                headers={"content-type": "text/html"},
            )
        if "imagetwist.com/abc123/shot.jpg" in url:
            return httpx.Response(
                200,
                text='<html><body><img class="pic img-responsive" src="https://i3b.imagetwist.com/i/99/abc123.jpg" /></body></html>',
                headers={"content-type": "text/html"},
            )
        if "apiv3.fansly.com/api/v1/account" in url:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "response": [{
                        "username": "yuumeilyn",
                        "displayName": "Yuumeilyn",
                        "followCount": 70432,
                        "about": "Cosplayer & creator",
                        "avatar": {"locations": [{"location": "https://cdn.fansly.test/av.jpg"}]},
                        "banner": {"locations": [{"location": "https://cdn.fansly.test/bn.jpg"}]},
                    }],
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    imgs = live_mod.extract_sukebei_view_images(
        "https://sukebei.nyaa.si/view/4123456", transport=transport,
    )
    assert imgs == [("https://i3b.imagetwist.com/i/99/abc123.jpg", "https://imagetwist.com/abc123/shot.jpg")]

    fp = live_mod.fetch_fansly_public_profile("yuumeilyn", transport=transport)
    assert fp is not None
    assert fp["avatar_url"] == "https://cdn.fansly.test/av.jpg"
    assert fp["banner_url"] == "https://cdn.fansly.test/bn.jpg"
    assert fp["followers"] == 70432


def test_purge_invalid_live_trends_and_hot_random_ready_releases(api, monkeypatch):
    client, ctx = api
    # Insert both a garbage legacy live_trend row and a clean one
    ingest_creator_trends(
        ctx.db,
        [
            {"canonical_name": "AI增强", "kind": "onlyfans", "trend_score": 98, "trend_badge": "发布热度 #1"},
            {"canonical_name": "11月", "kind": "cn_selfie", "trend_score": 72, "trend_badge": "发布热度 #2"},
            {"canonical_name": "yuumeilyn", "kind": "onlyfans", "platform": "Fansly", "trend_score": 88,
             "style_tags": ["Fansly", "Cosplay"], "trend_badge": "热榜 #1 · 近期 3 部新发布"},
            {"canonical_name": "香香鲨", "kind": "cn_selfie", "platform": "福利姬", "trend_score": 81,
             "style_tags": ["纯欲氛围"], "trend_badge": "热榜 #2 · 近期 2 部新发布"},
        ],
        source_kind="live_trend",
        source_plugin="builtin_live_trends",
    )
    purged = live_mod.purge_invalid_live_trends(ctx.db)
    assert purged == 2

    # Remember a public release matching yuumeilyn
    creator_public.remember(ctx.db, [{
        "hash": "c" * 40,
        "title": "Fansly - yuumeilyn - New Studio Clip 4K",
        "size_text": "1.8 GiB",
        "pub_date": "Tue, 22 Dec 2026 12:00:00 -0000",
    }])

    # Test API mode=hot and ready_release_count + download_ticket
    resp_hot = client.get("/api/v1/creators/discover", params={"mode": "hot", "scope": "all"})
    assert resp_hot.status_code == 200
    data = resp_hot.json()
    names = [it["canonical_name"] for it in data["items"]]
    assert "AI增强" not in names and "11月" not in names
    assert "yuumeilyn" in names
    ym = next(it for it in data["items"] if it["canonical_name"] == "yuumeilyn")
    assert ym["ready_release_count"] == 1
    assert ym["sample_releases"][0]["download_ticket"]

    # Test mode=random works cleanly
    resp_rand = client.get("/api/v1/creators/discover", params={"mode": "random", "scope": "all"})
    assert resp_rand.status_code == 200
    assert len(resp_rand.json()["items"]) == len(data["items"])

    # Test allow_scene_previews caches masked/non-face release stills when explicitly authorized
    img_buf = io.BytesIO()
    Image.new("RGB", (320, 240), "#cc4488").save(img_buf, format="JPEG")
    seen_referers: list[str] = []

    def fake_fetch(url, limit, *, referer=""):
        seen_referers.append(referer)
        return 200, {"content-type": "image/jpeg"}, img_buf.getvalue()

    monkeypatch.setattr(ctx.creator_visuals, "_fetch", fake_fetch)
    res = ctx.creator_visuals.fetch_visuals_for_entry(
        "yuumeilyn",
        plugin_previews=["https://i3b.imagetwist.com/i/1/shot.jpg"],
        allow_scene_previews=True,
        referers={"https://i3b.imagetwist.com/i/1/shot.jpg": "https://imagetwist.com/1/shot.jpg"},
    )
    assert res["ok"] and qualified_image(res["avatar_url"], "yuumeilyn")
    assert seen_referers and seen_referers[0] == "https://imagetwist.com/1/shot.jpg"
