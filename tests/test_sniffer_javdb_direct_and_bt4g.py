"""Direct JavDB /v/<id> bypass of /search login wall, BT4G DHT RSS, and demosaic tag extraction."""
from __future__ import annotations

import httpx

from server.db.canonical import extract_version_tags
from server.downloads.links import file_marks
from test_subscription_inventory import api


def test_demosaic_and_ltx_version_tags_recognized_cleanly():
    assert "破解" in extract_version_tags("[モザイク破壊] RBD-481 冴島かおり.mp4")
    assert "破解" in extract_version_tags("SSIS-369-decensored-1080p.mp4")
    assert "LTX" in extract_version_tags("+++ [LTX] CAWB-030 伊藤舞雪.mp4")
    # file_marks keeps LTX and 破解 mutually exclusive per downloads/links.py contract
    m_ltx = file_marks("CAWB-030_LTX_4K_CHS.mp4")
    assert "LTX" in m_ltx and "4K" in m_ltx and "中字" in m_ltx and "破解" not in m_ltx
    m_jp = file_marks("[モザイク破壊] RBD-481.mp4")
    assert "破解" in m_jp


def test_javdb_direct_detail_from_jdbstatic_cover_and_bt4g_tracker_compaction(api):
    _client, ctx = api
    # Ingest a zero-link discovery item carrying a jdbstatic cover token (`mXVxY`)
    ctx.pool.ingest_items(
        [{
            "number": "SSIS-369",
            "title": "自插入直到射精",
            "cover": "https://c0.jdbstatic.com/covers/mx/mXVxY.jpg",
            "version_tags": ["破解", "LTX"],
            "links": [],
        }],
        source_channel="rss:破解待下载",
        user_id=1,
    )

    seen_paths: list[str] = []
    many_trackers = "".join(f"&amp;tr=udp%3A%2F%2Ftr{i}.example%3A1337%2Fannounce" for i in range(60))

    def handler(req: httpx.Request) -> httpx.Response:
        seen_paths.append(f"{req.url.host}{req.url.path}")
        if req.url.host == "javdb.com" and req.url.path == "/search":
            # Simulate JavDB's anonymous /search -> /login redirect
            return httpx.Response(302, headers={"Location": "https://javdb.com/login"})
        if req.url.host == "javdb.com" and req.url.path == "/v/mXVxY":
            html = (
                "<html><body><strong>SSIS-369</strong>"
                '<div id="magnets-content">'
                '<div class="item columns"><div class="magnet-name">'
                '<a href="magnet:?xt=urn:btih:' + "1" * 40 + '&amp;dn=SSIS-369-UC.mp4">'
                '<span class="name">SSIS-369-UC.mp4</span>'
                '<span class="tag">破解</span><span class="tag">字幕</span>'
                '<span class="meta">6.20GB, 1 file</span>'
                "</a></div></div></div></body></html>"
            )
            return httpx.Response(200, text=html)
        if "bt4g" in req.url.host:
            rss = (
                '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
                "<item><title>[モザイク破壊] SSIS-369 1080p</title>"
                "<link>magnet:?xt=urn:btih:" + "2" * 40 + "&amp;dn=%5B%E3%83%A2%E3%82%B6%E3%82%A4%E3%82%AF%E7%A0%B4%E5%A3%8A%5D+SSIS-369"
                + many_trackers + "</link>"
                "<description>Size: 5.50 GB</description></item></channel></rss>"
            )
            return httpx.Response(200, text=rss)
        return httpx.Response(200, text="<rss><channel></channel></rss>")

    ctx.sniffer._transport = httpx.MockTransport(handler)
    res = ctx.sniffer.sniff_for_item("SSIS-369", user_id=1)
    assert "javdb.com/v/mXVxY" in seen_paths
    assert "javdb.com/search" not in seen_paths
    assert len(res["items"]) == 2
    for it in res["items"]:
        assert "破解" in it["badges"]
        # Tracker compaction ensures <= 40 query fields so download center accepts it
        assert it["uri"].count("tr=") <= 16


def test_manual_paste_binds_cracked_ed2k_and_blocks_wrong_code(api):
    client, ctx = api
    ctx.pool.ingest_items(
        [{"number": "IPZZ-372", "title": "测试作品", "version_tags": ["LTX"], "links": []}],
        source_channel="rss:破解待下载",
        user_id=1,
    )
    # Existing ordinary magnet
    ctx.sniffer.ingest_links_for_item(
        "IPZZ-372",
        ["magnet:?xt=urn:btih:" + "a" * 40 + "&dn=IPZZ-372.mp4&xl=4500000000"],
        source_plugin="active_sniffer",
        user_id=1,
    )

    # 1) Wrong movie code pasted onto IPZZ-372 -> blocked with explicit conflicting_codes
    bad = client.post(
        "/api/v1/ingest/sniff",
        json={
            "canonical_key": "IPZZ-372",
            "raw_text": "ed2k://|file|www.98T.la@sone-101_restored_wm.mp4|5123456789|" + "b" * 32 + "|/",
            "manual_paste": True,
        },
    )
    assert bad.status_code == 200
    bad_body = bad.json()
    assert bad_body["saved"] == 0
    assert bad_body["conflicting_codes"] == ["SONE-101"]

    # 2) Valid LTX ed2k link copied from external site -> saved, ranked #1 above ordinary magnet, and pool_resource accepts it
    good_uri = "ed2k://|file|www.98T.la@ipzz-372_restored_wm.mp4|5123456789|" + "c" * 32 + "|/"
    ok_res = client.post(
        "/api/v1/ingest/sniff",
        json={
            "canonical_key": "IPZZ-372",
            "raw_text": good_uri,
            "manual_paste": True,
        },
    )
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["saved"] == 1
    assert body["all_items"][0]["uri"] == good_uri
    assert "LTX" in body["all_items"][0]["badges"]

    # 3) Unnumbered filename (no conflicting code) pasted manually -> bound cleanly to IPZZ-372 without download conflict
    unnum_uri = "ed2k://|file|restored_wm_4k.mp4|6123456789|" + "d" * 32 + "|/"
    unnum_res = client.post(
        "/api/v1/ingest/sniff",
        json={
            "canonical_key": "IPZZ-372",
            "raw_text": unnum_uri,
            "manual_paste": True,
        },
    ).json()
    assert unnum_res["saved"] == 1
    from server.downloads.links import pool_resource
    with ctx.db.user_db() as uconn:
        pool_id = uconn.execute(
            "SELECT id FROM subscription_pool_items WHERE user_id=1 AND canonical_key='IPZZ-372'"
        ).fetchone()[0]
        resolved = pool_resource(uconn, 1, pool_id, unnum_uri)
        assert resolved.key == "IPZZ-372" and resolved.conflict is False
