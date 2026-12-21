"""Regression tests for N36: r18.dev local actress filmography, alias-aware AVBase, and multi-source union."""
from __future__ import annotations

import gzip
import json
import sqlite3
from urllib.parse import unquote

from server.scraper import r18_index as idx
from test_r18_offline import install, pack
from test_subscription_inventory import api


def _rich_pack() -> bytes:
    rows = {
        "site": [(2, "FANZA")],
        "maker": [(11, "晴天")],
        "label": [(12, "云朵")],
        "series": [(10, "风筝")],
        "actress": [(14, "桃乃木かな"), (15, "共演者")],
        "category": [(16, "単体作品")],
        "director": [(17, "导演甲")],
        "video": [
            ("ipx00101", "IPX-101", "本地独有作品", "local only", "", 120, "2024-03-01",
             11, 12, 10, "digital/video/ipx00101/ipx00101pl", "",
             "digital/video/ipx00101/ipx00101-1", "digital/video/ipx00101/ipx00101-2", "digital", 2),
            ("ipx00202", "IPX-202", "双源共有作品", "shared work", "", 135, "2025-04-02",
             11, 12, 10, "digital/video/ipx00202/ipx00202pl", "",
             "digital/video/ipx00202/ipx00202-1", "digital/video/ipx00202/ipx00202-2", "digital", 2),
        ],
        "video_actress": [("ipx00101", 14), ("ipx00202", 14), ("ipx00202", 15)],
        "video_category": [("ipx00101", 16), ("ipx00202", 16)],
        "video_director": [("ipx00101", 17), ("ipx00202", 17)],
    }
    lines = []
    for table, cols in idx._REQUIRED.items():
        lines.append(f"COPY public.derived_{table} ({', '.join(cols)}) FROM stdin;")
        for values in rows[table]:
            lines.append("\t".join(map(str, values)))
        lines.append("\\.")
    return gzip.compress(("\n".join(lines) + "\n").encode())


def test_r18_offline_works_by_actress_indexed_and_fallback_scan(api):
    client, ctx = api
    r18 = ctx.scraper.r18
    r18.minimum = 1
    st = install(client, r18, _rich_pack())
    assert st["ready"] and st["total"] == 2

    # Indexed lookup via actress_movies table
    works = r18.works_by_actress(["桃乃木香奈", "桃乃木かな"])
    assert [w["dvd_id"] for w in works] == ["IPX-202", "IPX-101"]
    assert works[0]["runtime_mins"] == "135" or int(works[0]["runtime_mins"]) == 135

    # Backward compatibility: drop actress_movies to simulate an older index.db -> streaming scan still works!
    con = sqlite3.connect(r18.index)
    con.execute("DROP TABLE actress_movies")
    con.commit()
    con.close()
    works_legacy = r18.works_by_actress(["桃乃木かな"])
    assert [w["dvd_id"] for w in works_legacy] == ["IPX-202", "IPX-101"]


def test_actor_radar_unions_r18_local_and_avbase_via_catalog_japanese_alias_and_skips_non_dvd(api, monkeypatch):
    client, ctx = api
    r18 = ctx.scraper.r18
    r18.minimum = 1
    assert install(client, r18, _rich_pack())["ready"]

    # Seed catalog actor under Chinese display name with Japanese kana alias
    with ctx.db.catalog_db() as c:
        c.execute(
            "INSERT INTO actors(canonical_name, aliases_json, updated_at) VALUES(?, ?, '2026-01-01T00:00:00Z')",
            ("桃乃木香奈", json.dumps(["Kana Momonogi", "桃乃木かな"], ensure_ascii=False)),
        )

    radar = ctx.search_curate
    radar.follow_actor("桃乃木香奈")

    requested_urls: list[str] = []

    def fake_fetch(url, **kw):
        requested_urls.append(unquote(url))
        if "/search?" in url or "/searchstar/" in url:
            return 200, "No results"
        # Chinese name 404s on AVBase; Japanese kana name returns 200 with 1 non-DVD entry + 2 real works
        if "/talents/桃乃木かな" in unquote(url):
            if "page=2" in url:
                data = {"props": {"pageProps": {"total": 4, "works": [
                    {"work_id": "IPX-303", "title": "AVBase 独有第二页", "min_date": "2026-05-01"},
                    {"work_id": "", "title": "非番号第四条，满足来源给出的总数"},
                ]}}}
            else:
                data = {"props": {"pageProps": {"total": 4, "works": [
                    {"work_id": "", "title": "非番号写真条目"},
                    {"work_id": "IPX-202", "title": "双源共有作品", "min_date": "2025-04-02"},
                ]}}}
            return 200, '<script id="__NEXT_DATA__">' + json.dumps(data, ensure_ascii=False) + "</script>"
        return 404, ""

    monkeypatch.setattr(radar, "_http_fetch", fake_fetch)
    monkeypatch.setattr(radar, "_provider_ok", lambda _: True)

    res = radar.poll_followed_actors(pool_service=ctx.pool)
    assert res["ok"]
    # First URL tried MUST be the Japanese kana alias, NOT Chinese 404 or English romaji!
    assert requested_urls[0].endswith("/talents/桃乃木かな")
    pages = [url for url in requested_urls if "/talents/" in url]
    assert len(pages) == 2 and "page=2" in pages[1]
    assert all("Kana Momonogi" not in u for u in requested_urls)

    # All 3 works discovered across r18dev_local (IPX-101) + shared (IPX-202) + AVBase page 2 (IPX-303)!
    feed = radar.get_radar_feed()["regular_items"]
    got = {it["canonical_key"]: it for it in feed}
    assert set(got) == {"IPX-101", "IPX-202", "IPX-303"}
    # Shared work enriched locally from r18.dev offline index with exact runtime (minutes) & stills!
    assert got["IPX-202"]["runtime"] == 135
    assert len(got["IPX-202"]["stills"]) == 2

    # Subscription list exposes merged catalog aliases and combined sources
    sub = [s for s in radar.list_radar_subscriptions()["items"] if s["target_value"] == "桃乃木香奈"][0]
    assert sub["coverage"]["counts"] == {"avbase": 2, "r18dev_local": 2}
    assert sub["coverage"]["unique"] == 3
    assert "桃乃木かな" in sub["aliases"]
    assert "avbase" in sub["last_sources"] and "r18dev_local" in sub["last_sources"]
