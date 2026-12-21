"""Regression tests for N37: automatic full-body scoring covers ALL candidates from non-quota providers."""
from __future__ import annotations

import time

from server.ai.subtitle_providers import SubtitleCandidate
from test_subtitle_review import NUMBER, URL, body, poll, start
from test_subscription_inventory import _catalog, _source, api


def test_subtitle_explore_auto_scores_all_non_quota_candidates_including_javzimu(api, monkeypatch):
    client, ctx = api
    iid = _catalog(ctx, NUMBER)
    _source(ctx, iid, "movie")
    svc = ctx.subtitles

    xunlei = svc.providers.get("xunlei")
    javzimu = svc.providers.get("javzimu")
    avsub = svc.providers.get("avsubtitles")

    x_cands = [
        SubtitleCandidate(
            provider="xunlei",
            name=f"{NUMBER}.chs.v{i}.srt",
            lang="简体中文",
            ext="srt",
            ref_payload={"url": f"https://example.invalid/x/{i}.srt"},
        )
        for i in range(1, 8)  # 7 candidates > old cap of 3!
    ]
    j_cands = [
        SubtitleCandidate(
            provider="javzimu",
            name=f"{NUMBER}.cht.v{i}.srt",
            lang="繁体中文",
            ext="srt",
            ref_payload={"url": f"https://example.invalid/j/{i}.srt"},
        )
        for i in range(1, 6)  # 5 candidates from javzimu (previously skipped completely!)
    ]
    a_cands = [
        SubtitleCandidate(
            provider="avsubtitles",
            name=f"{NUMBER}.jpn.srt",
            lang="日语",
            ext="srt",
            ref_payload={"movie": "/movie100/ferry-054", "track": "24", "language": "ja", "number": NUMBER},
        )
    ]

    monkeypatch.setattr(xunlei, "search", lambda _q: list(x_cands))
    monkeypatch.setattr(xunlei, "download", lambda _ref: body("我们明天还会见面吗？"))
    monkeypatch.setattr(javzimu, "search", lambda _q: list(j_cands))
    monkeypatch.setattr(javzimu, "download", lambda _ref: body("我們明天還會見面嗎？"))
    monkeypatch.setattr(avsub, "search", lambda _q: list(a_cands))

    avsub_downloads = []
    monkeypatch.setattr(avsub, "download", lambda _ref, **_kw: avsub_downloads.append(_ref) or b"")

    try:
        sid = start(client, item_id=iid)
        result = poll(client, sid)
        items = result["items"]
        assert len(items) == 13

        x_items = [it for it in items if it["provider"] == "xunlei"]
        j_items = [it for it in items if it["provider"] == "javzimu"]
        a_items = [it for it in items if it["provider"] == "avsubtitles"]

        # ALL 7 xunlei + ALL 5 javzimu MUST be automatically body-verified with full scores!
        assert len(x_items) == 7
        assert all(it["state"] == "verified" and it["score_kind"] == "full" for it in x_items), x_items
        assert len(j_items) == 5
        assert all(it["state"] == "verified" and it["score_kind"] == "full" for it in j_items), j_items

        # Daily-quota avsubtitles remains on-demand until clicked (0 quota burned)
        assert len(a_items) == 1
        assert a_items[0]["state"] == "found" and a_items[0]["score_kind"] == "meta"
        assert avsub_downloads == []
    finally:
        svc.review.close()
