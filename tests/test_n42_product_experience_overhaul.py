"""Regression & contract tests for N42 Product Experience Overhaul.

Covers:
1. Live creator trends aggregation (`server/domains/creator_trends_live.py`)
2. Universal subfolder-to-creator unification (`clean_creator_folder_name` + Stage 2A alias merge)
3. Sniffer `allow_public_fallback` security boundary (`False` silent for background jobs, `True` active for explicit public search, explicit `"[]"` opt-out honored)
4. Curated default plot tags browse vs. full long-tail search (`list_plot_tags_summary`)
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from server.ai.subtitles import SubtitlePlotService
from server.config import ProxyRouter
from server.db.connection import DatabaseManager
from server.domains.creator_enrichment import (
    AutoCreatorBootstrapService,
    MetadataProvidersConfigService,
    clean_creator_folder_name,
)
from server.domains.creators import CreatorHubService, discover_popular_creators, ingest_creator_trends
from server.domains.creator_trends_live import fetch_live_creator_trends, parse_sukebei_rss_items
from server.ingest.sniffer import ResourceSnifferService


SAMPLE_SUKEBEI_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:nyaa="https://sukebei.nyaa.si/xmlns/nyaa">
  <channel>
    <title>Sukebei RSS</title>
    <item>
      <title>[OnlyFans] LunaStar - 2026 Collection 4K cosplay</title>
      <link>https://sukebei.nyaa.si/download/1.torrent</link>
      <nyaa:seeders>140</nyaa:seeders>
      <nyaa:downloads>850</nyaa:downloads>
      <nyaa:infoHash>aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</nyaa:infoHash>
    </item>
    <item>
      <title>OnlyFans - LunaStar Latest Bundle HD</title>
      <link>https://sukebei.nyaa.si/download/2.torrent</link>
      <nyaa:seeders>65</nyaa:seeders>
      <nyaa:downloads>300</nyaa:downloads>
      <nyaa:infoHash>bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb</nyaa:infoHash>
    </item>
    <item>
      <title>【小鹿酱】最新定制私拍无水印合集</title>
      <link>https://sukebei.nyaa.si/download/3.torrent</link>
      <nyaa:seeders>92</nyaa:seeders>
      <nyaa:downloads>410</nyaa:downloads>
      <nyaa:infoHash>cccccccccccccccccccccccccccccccccccccccc</nyaa:infoHash>
    </item>
    <item>
      <title>国产自拍 1080P 合集 2026</title>
      <link>https://sukebei.nyaa.si/download/4.torrent</link>
      <nyaa:seeders>500</nyaa:seeders>
      <nyaa:downloads>2000</nyaa:downloads>
      <nyaa:infoHash>dddddddddddddddddddddddddddddddddddddddd</nyaa:infoHash>
    </item>
  </channel>
</rss>
"""


def test_live_creator_trends_parses_real_rss_and_filters_generic_noise(tmp_path: Path) -> None:
    parsed = parse_sukebei_rss_items(SAMPLE_SUKEBEI_RSS)
    assert len(parsed) == 4
    assert parsed[0]["seeders"] == 140
    assert parsed[0]["downloads"] == 850

    def _handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=SAMPLE_SUKEBEI_RSS, headers={"content-type": "application/xml"})

    transport = httpx.MockTransport(_handler)
    res = fetch_live_creator_trends(ProxyRouter(), transport=transport, max_creators=20)
    assert res["ok"] is True
    rows = res["items"]

    names = [r["canonical_name"] for r in rows]
    assert "LunaStar" in names
    assert "小鹿酱" in names
    # Generic noise title must never become a creator
    assert "国产自拍" not in names
    assert "合集" not in names

    luna = next(r for r in rows if r["canonical_name"] == "LunaStar")
    assert luna["trend_score"] > 0
    assert luna["trend_badge"]
    assert luna["signature_works"]
    assert luna["platform"] in ("OnlyFans", "Fansly")

    # End-to-end ingest & discovery contract for source_kind="live_trend"
    db = DatabaseManager(tmp_path / "data", tmp_path / "backups")
    db.init_and_migrate()
    ing = ingest_creator_trends(
        db,
        rows,
        source_name="全网实时热度",
        source_kind="live_trend",
        source_plugin="builtin_live_trends",
    )
    assert ing["ok"] is True
    assert ing["ingested"] >= 2
    disc = discover_popular_creators(db, scope="all", limit=20)
    live_items = [it for it in disc["items"] if it.get("source_kind") == "live_trend"]
    assert len(live_items) >= 2
    assert any(opt["key"] == "live_trend" for opt in disc.get("sources") or [])


def test_clean_creator_folder_name_and_stage2a_unification(tmp_path: Path) -> None:
    assert clean_creator_folder_name("[OnlyFans] 玩偶姐姐 合集 2025") == "玩偶姐姐"
    assert clean_creator_folder_name("小鹿姐姐_无水印_1080p") == "小鹿姐姐"
    assert clean_creator_folder_name("国产自拍") == ""
    assert clean_creator_folder_name("2025") == ""

    db = DatabaseManager(tmp_path / "data", tmp_path / "backups")
    db.init_and_migrate()
    with db.catalog_db() as cconn:
        cconn.execute(
            """
            INSERT INTO libraries (library_key, name, provider, root_path, created_at, updated_at)
            VALUES ('lib1', 'Test Lib', 'local', ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """,
            (str(tmp_path),),
        )
        # Existing creator with simplified canonical name and alias
        cconn.execute(
            """
            INSERT INTO actors (
                canonical_name, aliases_json, bio_json, updated_at
            ) VALUES (?, '["HongKongDoll"]', '{"kind":"cn_selfie","platform":"OnlyFans"}', '2026-01-01T00:00:00Z')
            """,
            ("玩偶姐姐",),
        )
        item_ids: dict[int, int] = {}
        # Unassigned cn_selfie items in noisy subfolder belonging to the same creator
        for idx, rel in enumerate(
            [
                "玩偶姐姐_2025合集/video_1.mp4",
                "玩偶姐姐_2025合集/video_2.mp4",
                "新发现创作者/clip_a.mp4",
                "新发现创作者/clip_b.mp4",
                "国产自拍/misc_1.mp4",
            ],
            start=1,
        ):
            cur = cconn.execute(
                """
                INSERT INTO catalog_items (
                    canonical_key, number, title, content_type, created_at, updated_at
                ) VALUES (?, ?, ?, 'cn_selfie', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
                """,
                (f"cn:test-{idx}", f"CN-{idx:03d}", f"Clip {idx}"),
            )
            item_id = int(cur.lastrowid)
            item_ids[idx] = item_id
            cconn.execute(
                """
                INSERT INTO catalog_sources (
                    item_id, provider, library_key, file_path, is_online, created_at, updated_at
                ) VALUES (?, 'local', 'lib1', ?, 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
                """,
                (item_id, str(tmp_path / rel)),
            )

    svc = AutoCreatorBootstrapService(
        db,
        CreatorHubService(db),
        MetadataProvidersConfigService(db),
        tmp_path / "assets",
        proxy_router=ProxyRouter(),
    )
    res = svc.auto_bootstrap_creators(
        run_external_enrich=False,
        run_llm_normalize=False,
        run_yunet_avatars=False,
    )
    assert res["ok"] is True

    with db.catalog_db() as cconn:
        rows = {
            int(r["id"]): r["actors_json"]
            for r in cconn.execute("SELECT id, actors_json FROM catalog_items").fetchall()
        }
        actor_names = {r["canonical_name"] for r in cconn.execute("SELECT canonical_name FROM actors").fetchall()}

    # Both clips under noisy subfolder unified into existing creator "玩偶姐姐" without duplicating
    assert "玩偶姐姐" in rows[item_ids[1]]
    assert "玩偶姐姐" in rows[item_ids[2]]
    assert "玩偶姐姐_2025合集" not in actor_names
    # Meaningful new subfolder auto-bootstrapped as a creator
    assert "新发现创作者" in rows[item_ids[3]]
    assert "新发现创作者" in rows[item_ids[4]]
    # Generic folder ignored
    assert rows[item_ids[5]] in ("", "[]", None)


def test_sniffer_allow_public_fallback_boundary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = DatabaseManager(tmp_path / "data", tmp_path / "backups")
    db.init_and_migrate()
    monkeypatch.delenv("AVERA_CREATOR_SNIFF_INDEXERS", raising=False)

    called_urls: list[str] = []

    def _handler(req: httpx.Request) -> httpx.Response:
        called_urls.append(str(req.url))
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0" xmlns:nyaa="https://sukebei.nyaa.si/xmlns/nyaa">
          <channel>
            <item>
              <title>热门短剧测试 EP01-10 1080P</title>
              <link>https://sukebei.nyaa.si/download/999.torrent</link>
              <nyaa:seeders>12</nyaa:seeders>
              <nyaa:size>500 MiB</nyaa:size>
              <nyaa:infoHash>1111111111111111111111111111111111111111</nyaa:infoHash>
            </item>
          </channel>
        </rss>"""
        return httpx.Response(200, text=xml, headers={"content-type": "application/xml"})

    transport = httpx.MockTransport(_handler)
    sniffer = ResourceSnifferService(db, proxy_router=ProxyRouter(), transport=transport)

    # 1. Background default (allow_public_fallback=False): must NOT contact any external host
    bg = sniffer.sniff_creator_resources("测试作者", allow_public_fallback=False)
    assert bg["ok"] is True
    assert bg["items"] == []
    assert called_urls == []

    # 2. Explicit user-clicked search (allow_public_fallback=True): falls back to sukebei
    pub = sniffer.sniff_creator_resources(
        "热门短剧测试",
        kind="short_drama",
        allow_public_fallback=True,
    )
    assert pub["ok"] is True
    assert len(pub["items"]) == 1
    assert len(called_urls) == 1
    assert "sukebei" in called_urls[0]

    # 3. Explicit opt-out via env "[]": must stay silent even with allow_public_fallback=True
    called_urls.clear()
    monkeypatch.setenv("AVERA_CREATOR_SNIFF_INDEXERS", "[]")
    optout = sniffer.sniff_creator_resources(
        "热门短剧测试",
        kind="short_drama",
        allow_public_fallback=True,
    )
    assert optout["items"] == []
    assert called_urls == []


def test_plot_tags_curated_browse_vs_longtail_search(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "data", tmp_path / "backups")
    db.init_and_migrate()
    with db.catalog_db() as cconn:
        for i in range(1, 31):
            cconn.execute(
                """
                INSERT INTO catalog_items (canonical_key, number, title, content_type, created_at, updated_at)
                VALUES (?, ?, ?, 'jav', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
                """,
                (f"jav:T-{i:03d}", f"T-{i:03d}", f"Film {i}"),
            )

    with db.user_db() as uconn:
        # 25 strong promoted tags (>= 5 films each) so strict curation activates
        for idx in range(25):
            tname = f"精选桥段{idx:02d}"
            uconn.execute(
                "INSERT INTO plot_tags (name, status, hit_count, created_at) VALUES (?, 'promoted', 6, '2026-01-01T00:00:00Z')",
                (tname,),
            )
            for f in range(1, 7):
                uconn.execute(
                    "INSERT INTO media_plot_tags (canonical_key, tag_name, created_at) VALUES (?, ?, '2026-01-01T00:00:00Z')",
                    (f"jav:T-{f:03d}", tname),
                )
        # 1 low-count promoted tag (only 2 films) — hidden in curated default, found via search
        uconn.execute("INSERT INTO plot_tags (name, status, hit_count, created_at) VALUES ('小众桥段', 'promoted', 2, '2026-01-01T00:00:00Z')")
        uconn.execute("INSERT INTO media_plot_tags (canonical_key, tag_name, created_at) VALUES ('jav:T-001', '小众桥段', '2026-01-01T00:00:00Z')")
        uconn.execute("INSERT INTO media_plot_tags (canonical_key, tag_name, created_at) VALUES ('jav:T-002', '小众桥段', '2026-01-01T00:00:00Z')")
        # 1 long-tail candidate tag (1 film) — hidden in curated default, found via search
        uconn.execute("INSERT INTO plot_tags (name, status, hit_count, created_at) VALUES ('隐藏彩蛋', 'candidate', 1, '2026-01-01T00:00:00Z')")
        uconn.execute("INSERT INTO media_plot_tags (canonical_key, tag_name, created_at) VALUES ('jav:T-003', '隐藏彩蛋', '2026-01-01T00:00:00Z')")

    svc = SubtitlePlotService(db, None, tmp_path / "subs")
    default_res = svc.list_plot_tags_summary(limit=120)
    default_names = {it["tag"] for it in default_res["items"]}
    assert "精选桥段00" in default_names
    assert "小众桥段" not in default_names
    assert "隐藏彩蛋" not in default_names

    # Explicit search finds BOTH low-count promoted AND long-tail candidate tags!
    search_low = svc.list_plot_tags_summary(q="小众桥段", limit=50)
    assert any(it["tag"] == "小众桥段" for it in search_low["items"])

    search_cand = svc.list_plot_tags_summary(q="隐藏彩蛋", limit=50)
    assert any(it["tag"] == "隐藏彩蛋" for it in search_cand["items"])
