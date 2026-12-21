"""Tests for leading-zero code equivalence (e.g. GIGA GHMT-036 <-> GHMT-36) across search, subtitles, and sniffer."""
from __future__ import annotations

import httpx

from server.ai import avsubtitles_site as site
from server.ai.subtitle_providers import SubtitleCandidate, match_confidence
from server.db.canonical import code_equivalence_key, code_matches_text, code_search_variants, codes_equivalent
from server.domains.keyword import KeywordMatch, index as kw_index, words as kw_words
from server.ingest.sniffer import parse_resource_links
from test_subtitle_review import URL, archive, body, poll, start
from test_subscription_inventory import _catalog, _source, api


def test_canonical_leading_zero_helpers():
    assert code_equivalence_key("GHMT-036") == "GHMT:36"
    assert code_equivalence_key("ghmt-36") == "GHMT:36"
    assert code_equivalence_key("GHMT0036") == "GHMT:36"
    assert codes_equivalent("GHMT-036", "GHMT-36")
    assert codes_equivalent("GHMT-36", "GHMT-036")
    assert codes_equivalent("ZEAA-005", "ZEAA-05")
    assert not codes_equivalent("GHMT-036", "GHMT-360")
    assert not codes_equivalent("GHMT-036", "GHMT-037")
    assert not codes_equivalent("GHMT-036", "SSIS-036")

    assert code_search_variants("GHMT-036") == ["GHMT-036", "GHMT-36"]
    assert code_search_variants("GHMT-36") == ["GHMT-36", "GHMT-036"]
    assert code_search_variants("GHMT-005") == ["GHMT-005", "GHMT-05"]
    assert code_search_variants("ABF-403") == ["ABF-403"]
    assert code_search_variants("FC2-PPV-1234567") == ["FC2-PPV-1234567"]

    assert code_matches_text("GHMT-036", "GHMT-36.chs.srt")
    assert code_matches_text("GHMT-36", "[GIGA] GHMT-036 Heroine.mp4")
    assert not code_matches_text("GHMT-036", "GHMT-360.chs.srt")
    assert not code_matches_text("GHMT-36", "GHMT-361.mp4")


def test_subtitle_confidence_and_sniffer_match_leading_zero_variants():
    sc, _ = match_confidence("GHMT-036", "", {"name": "GHMT-36.chs.srt", "lang": "中文"})
    assert sc >= 82  # full 60 number match + 30 Chinese, capped at 82

    sc_wrong, _ = match_confidence("GHMT-036", "", {"name": "GHMT-360.chs.srt", "lang": "中文"})
    assert sc_wrong < 60

    mag = "magnet:?xt=urn:btih:" + ("a" * 40) + "&dn=GHMT-36-C.mp4&xl=2147483648"
    wrong = "magnet:?xt=urn:btih:" + ("b" * 40) + "&dn=GHMT-360-C.mp4&xl=2147483648"
    parsed = parse_resource_links(f"{mag}\n{wrong}", "GHMT-036")
    assert len(parsed) == 1
    assert "GHMT-36" in parsed[0]["title"]


def test_library_keyword_search_matches_ghmt_36_and_ghmt_036():
    row = {
        "canonical_key": "GHMT-036",
        "number": "GHMT-036",
        "title": "特摄女主角",
        "original_title": "",
        "studio": "GIGA",
        "director": "",
        "series": "",
        "_actors": [],
        "_tags": [],
    }
    idx = kw_index(row, [])
    tokens = kw_words("GHMT-36")
    matcher = KeywordMatch(tokens, {t: [] for t in tokens})
    hit = matcher.match(idx)
    assert hit is not None
    assert hit[0] == 0  # exact number rank

    tokens_wrong = kw_words("GHMT-360")
    assert KeywordMatch(tokens_wrong, {t: [] for t in tokens_wrong}).match(idx) is None


def test_subtitle_explore_accepts_ghmt36_for_ghmt036_and_merges_both_variants(api, monkeypatch):
    client, ctx = api
    iid = _catalog(ctx, "GHMT-036")
    _source(ctx, iid, "movie")

    seen_xunlei: list[str] = []
    seen_avsub: list[str] = []

    def fake_xunlei(q: str):
        seen_xunlei.append(q)
        if q == "GHMT-036":
            return [SubtitleCandidate(provider="xunlei", name="GHMT-036.jpn.srt", lang="日语", ext="srt", ref_payload={"u": "1"})]
        if q == "GHMT-36":
            return [SubtitleCandidate(provider="xunlei", name="GHMT-36.chs.srt", lang="中文", ext="srt", ref_payload={"u": "2"})]
        return []

    def fake_avsub_http(req: httpx.Request):
        path = req.url.path
        if path == "/search_results.php":
            q = req.url.params.get("search", "")
            seen_avsub.append(q)
            if q == "GHMT-36":
                return httpx.Response(200, text='<h1>Search results</h1><a href="/movie99/ghmt-36--heroine"></a>')
            return httpx.Response(200, text="<h1>Search results</h1>No matching movies")
        if path == "/movie99/ghmt-36--heroine":
            return httpx.Response(
                200,
                text='<h1>[GHMT-36] Heroine</h1><a href="/movie99/ghmt-36--heroine/subtitles/zh/77"></a>',
            )
        if path.endswith("/subtitles/zh/77"):
            return httpx.Response(
                200,
                text='<form method="GET" action="/download_page.php"><input name="subid" value="77"><input name="revid" value="1"></form>',
                headers={"Set-Cookie": "viewed=yes; Path=/; Secure"},
            )
        if path == "/download_page.php":
            return httpx.Response(
                200,
                text='<a id="bigbutton" href="./download_sub.php?subid=77&amp;revid=1">DL</a>'
                     '<script>let countdown=0; setInterval(() => { countdown--; if(countdown < 0){} },1000);</script>',
            )
        return httpx.Response(
            200,
            content=archive("GHMT-36.zh.srt", body("今天一定要守住这座城市。")),
            headers={"Content-type": "application/zip"},
        )

    svc = ctx.subtitles
    xunlei = svc.providers.get("xunlei")
    avsub = svc.providers.get("avsubtitles")
    monkeypatch.setattr(xunlei, "search", fake_xunlei)
    monkeypatch.setattr(avsub, "_transport", httpx.MockTransport(fake_avsub_http))
    monkeypatch.setattr(site, "time", type("T", (), {"sleep": staticmethod(lambda _s: None)})())
    for p in svc.providers.all():
        if p.provider_id not in ("xunlei", "avsubtitles"):
            monkeypatch.setattr(p, "search", lambda _q: [])

    try:
        # 1. Typing GHMT-36 manually on GHMT-036 is now accepted (no false 409 mismatch)!
        sid1 = start(client, item_id=iid, q="GHMT-36")
        r1 = poll(client, sid1)
        names1 = {it["name"] for it in r1["items"]}
        assert "GHMT-36.chs.srt" in names1
        assert "GHMT-036.jpn.srt" in names1
        assert any(it["provider"] == "avsubtitles" for it in r1["items"])

        # 2. Searching default GHMT-036 automatically queries GHMT-36 too and merges all results!
        seen_xunlei.clear()
        seen_avsub.clear()
        sid2 = start(client, item_id=iid, q="GHMT-036")
        r2 = poll(client, sid2)
        assert seen_xunlei == ["GHMT-036", "GHMT-36"]
        assert seen_avsub == ["GHMT-036", "GHMT-36"]
        names2 = {it["name"] for it in r2["items"]}
        assert "GHMT-36.chs.srt" in names2
        assert "GHMT-036.jpn.srt" in names2
        av_row = next(it for it in r2["items"] if it["provider"] == "avsubtitles")
        # 3. Downloading & verifying the GHMT-36 AVSubtitles track for GHMT-036 succeeds cleanly!
        chk = client.post(f"{URL}/{sid2}/action", json={"key": av_row["id"], "op": "check"})
        assert chk.is_success, chk.text
        r2_after = poll(client, sid2)
        av_after = next(it for it in r2_after["items"] if it["id"] == av_row["id"])
        assert av_after["state"] == "verified", av_after

        # 4. Genuinely different number still rejected with 409!
        assert client.post(URL, json={"item_id": iid, "q": "GHMT-37"}).status_code == 409
        assert client.post(URL, json={"item_id": iid, "q": "GHMT-360"}).status_code == 409
    finally:
        svc.review.close()
