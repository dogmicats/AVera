"""N8 regressions: short-drama sibling covers and subtitle search/quick-save UX."""

from __future__ import annotations

import time

from server.ai.subtitle_providers import SubtitleCandidate
from server.ai.subtitle_review import Review
from server.db.connection import utc_now_iso
from test_subscription_inventory import _catalog, _source, api


def test_siblings_comic_3d_series_inherit_ready_temp_cover(api):
    _client, ctx = api
    now = utc_now_iso()
    series = "【AI短剧】测试系列"
    with ctx.db.catalog_db() as conn:
        for ck, number, title in (
            ("SHORT-EP1", "EP1", "第一集"),
            ("SHORT-EP2", "EP2", "第二集"),
            ("SHORT-EP3", "EP3", "第三集"),
        ):
            conn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, content_type, series, "
                "poster_path, fanart_path, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (ck, number, title, "comic_3d", series, "", "", now, now),
            )
    with ctx.db.user_db() as conn:
        conn.execute(
            "INSERT INTO temp_cover(user_id, canonical_key, file_id, ms, ready, updated_at) "
            "VALUES(1, 'SHORT-EP1', 10, 5000, 1, ?)",
            (now,),
        )

    result = ctx.discovery.get_item_siblings("SHORT-EP1", user_id=1)
    assert result["total"] == 3
    assert {item["canonical_key"] for item in result["items"]} == {"SHORT-EP1", "SHORT-EP2", "SHORT-EP3"}
    for item in result["items"]:
        assert item["series"] == series
        assert item["poster"], item
        assert "tempcover" in item["poster"] and "SHORT-EP1" in item["poster"]
        assert item["fanart"]


def test_search_dedups_duplicate_mirror_candidates(api, monkeypatch):
    _client, ctx = api
    svc = ctx.subtitles
    xunlei = svc.providers.get("xunlei")
    monkeypatch.setattr(xunlei, "search", lambda _q: [
        SubtitleCandidate(
            provider="xunlei",
            name="GIGP76_HD_01.srt",
            lang="简体中文",
            ext="srt",
            ref_payload={"url": f"https://example.org/mirror-{i}.srt"},
        )
        for i in range(3)
    ])
    review = Review(
        1,
        {"number": "GIGP76", "title": "", "runtime_sec": 1200},
        "GIGP76",
        "all",
        True,
    )
    review.sites["xunlei"] = dict(id="xunlei", name="迅雷字幕（内置）", state="waiting", counts={})
    svc.review._search(review, "xunlei")
    assert len(review.rows) == 1, review.rows
    assert review.sites["xunlei"]["state"] == "ready"
    assert review.sites["xunlei"]["counts"] == {"zh": 1}


def test_quick_save_verifies_and_saves_unverified_candidate(api, monkeypatch):
    client, ctx = api
    ck = "GIGP76-001"
    iid = _catalog(ctx, ck)
    _source(ctx, iid, "movie")
    svc = ctx.subtitles
    for provider in svc.providers.all():
        monkeypatch.setattr(provider, "search", lambda _q: [])
    javzimu = svc.providers.get("javzimu")
    # This case needs an on-demand source. Unmetered providers now check
    # candidates immediately, covered separately by test_subtitle_auto_score_all.
    monkeypatch.setattr(javzimu, "daily_quota", True, raising=False)
    monkeypatch.setattr(javzimu, "search", lambda _q: [
        SubtitleCandidate(
            provider="javzimu",
            name=f"{ck}.chs.srt",
            lang="简体中文",
            ext="srt",
            ref_payload={"url": f"https://example.org/{ck}.srt"},
        )
    ])
    lines = "我们明天还会见面吗？"
    subtitle = "\n".join(
        f"{i + 1}\n00:{i:02d}:02,000 --> 00:{i:02d}:06,000\n{lines}\n"
        for i in (0, 1, 2, 4, 50, 51)
    ).encode("utf-8")
    downloads = []
    monkeypatch.setattr(javzimu, "download", lambda _ref: downloads.append(1) or subtitle)

    started = client.post("/api/v1/subtitles/explore", json={"item_id": iid, "q": ck, "lang": "all"})
    assert started.status_code == 200, started.text
    sid = started.json()["id"]
    deadline = time.monotonic() + 8
    while True:
        current = client.get(f"/api/v1/subtitles/explore/{sid}").json()
        if current["items"] and not current["running"]:
            break
        assert time.monotonic() < deadline, current
        time.sleep(0.03)
    row = current["items"][0]
    assert row["state"] == "found" and row["score_kind"] == "meta", row
    assert not downloads

    saved = client.post(
        f"/api/v1/subtitles/explore/{sid}/action",
        json={"key": row["id"], "op": "quick_save"},
    )
    assert saved.status_code == 200, saved.text
    deadline = time.monotonic() + 8
    while True:
        current = client.get(f"/api/v1/subtitles/explore/{sid}").json()
        item = next(x for x in current["items"] if x["id"] == row["id"])
        if item["state"] == "saved":
            break
        assert time.monotonic() < deadline, current
        time.sleep(0.03)
    assert item.get("receipt")
    assert item["score_kind"] == "full"
    with ctx.db.user_db() as conn:
        owned = conn.execute(
            "SELECT provider FROM subtitle_owned WHERE canonical_key = ?", (ck,)
        ).fetchone()
        assert owned is not None and owned["provider"] == "javzimu"
    assert downloads == [1]
