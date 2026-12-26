"""Comprehensive end-to-end tests for AVera M3.5 (M3.5a + M3.5b + M3.5c + HarmonyOS Compat)."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from server.ai.subtitle_providers import JavzimuSubtitleProvider, XunleiSubtitleProvider
from server.app import create_app
from server.config import AveraSettings
from server.db.connection import utc_now_iso
from server.domains.media_experience import score_image_frame
from server.providers.base import upsert_catalog_item, upsert_catalog_source


def _png_bytes(w: int = 800, h: int = 450, color: tuple[int, int, int] = (210, 120, 100)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_client(tmp_path: Path) -> tuple[TestClient, Any]:
    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        signing_secret="m35-test-secret",
        admin_password_init="AdminPass123!",
        watchdog_interval_sec=3600.0,
    )
    app = create_app(cfg)
    return TestClient(app), app.state.ctx


def _login(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPass123!"})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['bearer_token']}"}


def _seed_rich_catalog(ctx: Any, tmp_path: Path) -> dict[str, int]:
    """Seed a multi-library, multi-actor, multi-series catalog with real local posters/stills/media."""
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    poster_a = ctx.settings.assets_dir / "posters" / "a.png"
    poster_b = ctx.settings.assets_dir / "posters" / "b.png"
    wide_fanart = ctx.settings.assets_dir / "posters" / "wide.png"
    poster_a.parent.mkdir(parents=True, exist_ok=True)
    poster_a.write_bytes(_png_bytes(400, 600, (220, 100, 120)))
    poster_b.write_bytes(_png_bytes(400, 600, (90, 140, 210)))
    Image.linear_gradient("L").resize((960, 540)).convert("RGB").save(wide_fanart)

    vid1 = media_dir / "SSIS-406-UC.mp4"
    vid2 = media_dir / "SSIS-407-C.mp4"
    vid3 = media_dir / "IPZZ-200.mp4"
    for vp in (vid1, vid2, vid3):
        vp.write_bytes(b"0" * 4096)

    now = utc_now_iso()
    ids: dict[str, int] = {}
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, created_at, updated_at) "
            "VALUES('lib-1', '本地库', 'local', ?, ?, ?), ('lib-2', '精选库', 'local', ?, ?, ?)",
            (str(media_dir), now, now, str(media_dir), now, now),
        )
        ids["SSIS-406"] = upsert_catalog_item(
            cconn,
            canonical_key="SSIS-406",
            number="SSIS-406",
            title="深夜办公室物语",
            actors=["三上悠亚", "桥本有菜"],
            tags=["职场", "剧情", "黑丝"],
            studio="S1",
            series="深夜物语",
            director="导演甲",
            release_date="2024-06-15",
            runtime_sec=7200,
            poster_path=str(poster_a),
            fanart_path=str(wide_fanart),
            extrafanart=[str(poster_a), str(wide_fanart)],
            scores={"javdb": 4.7},
        )
        ids["SSIS-407"] = upsert_catalog_item(
            cconn,
            canonical_key="SSIS-407",
            number="SSIS-407",
            title="深夜办公室续篇",
            actors=["三上悠亚"],
            tags=["职场", "剧情"],
            studio="S1",
            series="深夜物语",
            director="导演甲",
            release_date="2024-08-20",
            runtime_sec=6800,
            poster_path=str(poster_b),
            fanart_path=str(wide_fanart),
            extrafanart=[str(poster_b), str(wide_fanart)],
            scores={"javdb": 4.4},
        )
        ids["IPZZ-200"] = upsert_catalog_item(
            cconn,
            canonical_key="IPZZ-200",
            number="IPZZ-200",
            title="海边温泉假期",
            actors=["桃乃木香奈"],
            tags=["温泉", "纯爱"],
            studio="IdeaPocket",
            series="海边假日",
            director="导演乙",
            release_date="2023-05-01",
            runtime_sec=5400,
            poster_path=str(poster_b),
            fanart_path=str(wide_fanart),
            extrafanart=[str(poster_b)],
            scores={"javdb": 4.1},
        )
        # Set birthday so cast age calculation is verifiable (1993-08-16 -> age 30 on 2024-06-15)
        cconn.execute("UPDATE actors SET birthday = '1993-08-16', gender = 'female' WHERE canonical_name = '三上悠亚'")
        cconn.execute("UPDATE actors SET birthday = '1996-12-15', gender = 'female' WHERE canonical_name = '桥本有菜'")

        upsert_catalog_source(
            cconn, item_id=ids["SSIS-406"], provider="local", external_id=str(vid1),
            library_key="lib-1", file_path=str(vid1), file_size=4096, duration_sec=7200,
            version_tags=["破解", "中字", "4K"], has_external_sub=True,
        )
        # Also put SSIS-406 in lib-2 so multi-lib AND filter can be tested!
        upsert_catalog_source(
            cconn, item_id=ids["SSIS-406"], provider="local", external_id=f"{vid1}#2",
            library_key="lib-2", file_path=str(vid1), file_size=2048, duration_sec=7200,
            version_tags=["中字"], has_external_sub=True,
        )
        upsert_catalog_source(
            cconn, item_id=ids["SSIS-407"], provider="local", external_id=str(vid2),
            library_key="lib-1", file_path=str(vid2), file_size=4096, duration_sec=6800,
            version_tags=["中字"], has_external_sub=True,
        )
        upsert_catalog_source(
            cconn, item_id=ids["IPZZ-200"], provider="local", external_id=str(vid3),
            library_key="lib-2", file_path=str(vid3), file_size=4096, duration_sec=5400,
            version_tags=[], has_external_sub=False,
        )
    return ids


# ===========================================================================
# M3.5a: Unified Query Builder, Facets, Virtual Facets, Actors, Relations & Curation
# ===========================================================================
def test_m35a_query_builder_facets_actors_relations_and_curation(tmp_path: Path, monkeypatch) -> None:
    client, ctx = _make_client(tmp_path)
    hdr = _login(client)
    ids = _seed_rich_catalog(ctx, tmp_path)

    # 1. Unified multi-lib AND filter (only SSIS-406 is in BOTH lib-1 and lib-2!)
    r_libs = client.get("/api/user/browse?libs=1,2", headers=hdr)
    assert r_libs.status_code == 200
    assert [x["canonical_key"] for x in r_libs.json()["items"]] == ["SSIS-406"]

    # Unified /api/v1/catalog/items also supports libs, mosaic, sub, multi, year_from, sort=score
    r_v1 = client.get("/api/v1/catalog/items?mosaic=CRACKED&sub=1&multi=1&year_from=2024", headers=hdr)
    assert r_v1.status_code == 200
    assert [x["canonical_key"] for x in r_v1.json()["items"]] == ["SSIS-406"]

    # Top-20 facet suggestions
    r_top = client.get("/api/v1/facets/top?kind=tag&limit=20", headers=hdr)
    assert r_top.status_code == 200 and any(t["name"] == "职场" for t in r_top.json()["items"])

    # 2. Facets wall, co-occurring tags, series/by-tags, favorite/rating/hide
    r_fac = client.get("/api/user/facets/tag", headers=hdr).json()
    assert r_fac["total"] >= 4
    tag_zhichang = next(x for x in r_fac["items"] if x["name"] == "职场")
    r_fmedia = client.get(f"/api/user/facets/tag/{tag_zhichang['id']}/media", headers=hdr).json()
    assert r_fmedia["total"] == 2
    r_ftags = client.get(f"/api/user/facets/tag/{tag_zhichang['id']}/tags", headers=hdr).json()
    assert any(t["name"] == "剧情" for t in r_ftags["items"])

    r_sbt = client.get("/api/user/facets/series/by-tags?tags=职场,黑丝", headers=hdr).json()
    assert any(s["name"] == "深夜物语" for s in r_sbt["items"])

    assert client.post(f"/api/user/facets/tag/{tag_zhichang['id']}/rating", json={"stars": 5}, headers=hdr).json()["stars"] == 5
    assert client.post(f"/api/user/facets/tag/{tag_zhichang['id']}/favorite", json={"favorite": True}, headers=hdr).json()["favorite"] is True
    assert client.post(f"/api/user/facets/tag/{tag_zhichang['id']}/hide", json={"hidden": True}, headers=hdr).json()["hidden"] is True
    assert all(x["name"] != "职场" for x in client.get("/api/user/facets/tag", headers=hdr).json()["items"])
    assert client.post(f"/api/user/facets/tag/{tag_zhichang['id']}/hide", json={"hidden": False}, headers=hdr).json()["hidden"] is False

    # 3. Virtual facets (create -> attach via meta_override -> browse union -> rename syncs BOTH -> delete)
    assert client.post("/api/user/virtual_facets/create", json={"kind": "series", "name": "自建合集A"}, headers=hdr).status_code == 200
    assert client.put(f"/api/user/meta_override/{ids['IPZZ-200']}", json={"series": "自建合集A"}, headers=hdr).status_code == 200
    vf_browse = client.get("/api/user/browse?facet_kind=series&facet_name=自建合集A", headers=hdr).json()
    assert [x["canonical_key"] for x in vf_browse["items"]] == ["IPZZ-200"]
    vf_media = client.get("/api/user/facets/series/0/media?name=自建合集A", headers=hdr).json()
    assert vf_media["total"] == 1 and vf_media["facet"]["virtual"] is True

    ren = client.post("/api/user/virtual_facets/rename", json={"kind": "series", "from": "自建合集A", "to": "自建合集B"}, headers=hdr).json()
    assert ren["data"]["renamed"] == 1
    vf_list = client.get("/api/user/virtual_facets", headers=hdr).json()["data"]["items"]
    assert any(x["name"] == "自建合集B" for x in vf_list) and all(x["name"] != "自建合集A" for x in vf_list)
    assert client.post("/api/user/virtual_facets/delete", json={"kind": "series", "name": "自建合集B"}, headers=hdr).status_code == 200

    # 4. Actors suite (list, lookup, detail, favorite, gallery upload + /photo, stills, series, co-actors, item/cast, cast/find)
    lu = client.get("/api/user/actors/lookup?name=三上悠亚", headers=hdr).json()
    aid = lu["id"]
    assert aid > 0
    assert client.post(f"/api/user/actors/{aid}/favorite", json={"favorite": True}, headers=hdr).json()["favorite"] is True
    b64_img = base64.b64encode(_png_bytes(120, 160)).decode("ascii")
    up = client.post(f"/api/user/actors/{aid}/gallery/upload", json={"data": b64_img, "ext": "png"}, headers=hdr).json()
    assert up["ok"] is True and up["url"].startswith("/api/user/photo/")
    assert client.get(up["url"], headers=hdr).status_code == 200
    assert len(client.get(f"/api/user/actors/{aid}/co-actors", headers=hdr).json()["items"]) == 1
    assert len(client.get(f"/api/user/actors/{aid}/series", headers=hdr).json()["items"]) == 1
    assert len(client.get(f"/api/user/actors/{aid}/stills", headers=hdr).json()["items"]) >= 1

    cast_res = client.get(f"/api/user/item/{ids['SSIS-406']}/cast", headers=hdr).json()["items"]
    yua = next(a for a in cast_res if a["name"] == "三上悠亚")
    assert yua["age"] == 30

    cf = client.get("/api/user/cast/find?cast_min=2", headers=hdr).json()
    assert [x["canonical_key"] for x in cf["items"]] == ["SSIS-406"]

    # 5. Item relations: similar (SSIS-407 shares series+actor+2tags+studio+year -> top!), siblings, facets
    sim = client.get(f"/api/user/item/{ids['SSIS-406']}/similar", headers=hdr).json()["items"]
    assert sim and sim[0]["canonical_key"] == "SSIS-407"
    sib = client.get(f"/api/user/item/{ids['SSIS-406']}/siblings", headers=hdr).json()
    assert sib["name"] == "深夜物语" and sib["total"] == 2
    ifac = client.get(f"/api/user/item/{ids['SSIS-406']}/facets", headers=hdr).json()
    assert ifac["prefix"] == "SSIS" and ifac["series"]["name"] == "深夜物语"

    # 6. Collections (auto-favorite + unfavorite cascade), watch_later, ratings, history delete, daily & free pool
    c_new = client.post("/api/user/collections", json={"name": "我的神作"}, headers=hdr).json()
    cid = c_new["id"]
    put_c = client.put(f"/api/user/collections/of/{ids['SSIS-406']}", json={"ids": [cid]}, headers=hdr).json()
    assert put_c["favorite"] is True and put_c["ids"] == [cid]
    # Unfavoriting cascades out of static collections
    assert client.delete(f"/api/user/favorites/{ids['SSIS-406']}", headers=hdr).status_code == 200
    assert client.get(f"/api/user/collections/of/{ids['SSIS-406']}", headers=hdr).json()["ids"] == []

    assert client.post(f"/api/user/watch_later/{ids['SSIS-407']}", headers=hdr).json()["watch_later"] is True
    assert client.put(f"/api/user/ratings/{ids['SSIS-406']}", json={"score": 5}, headers=hdr).json()["score"] == 5
    r_mr = client.get("/api/user/browse?myrating=5&sort=myrating", headers=hdr).json()
    assert [x["canonical_key"] for x in r_mr["items"]] == ["SSIS-406"]

    assert client.post("/api/user/daily", json={"preset": "explore"}, headers=hdr).json()["preset"] == "explore"
    assert client.put("/api/user/daily", json={"explore_ratio": 0.4}, headers=hdr).json()["explore_ratio"] == 0.4
    # Home excludes the banner row. Use one deterministic daily pick in this three-title library.
    recommend = ctx.search_curate.build_daily_recommendations
    monkeypatch.setattr(ctx.search_curate, "build_daily_recommendations",
                        lambda **kw: [it for it in recommend(**kw) if it["canonical_key"] == "SSIS-406"])
    ban = client.get("/api/user/banners?limit=6", headers=hdr).json()
    assert all(it["canonical_key"] != "IPZZ-200" for it in ban["items"])
    assert len(ban["items"]) >= 1 and ban["items"][0]["banner_ok"] is True
    hm = client.get("/api/user/home?ptag=温泉&pstate=any", headers=hdr).json()
    assert hm["hero"] and hm["hero"][0]["canonical_key"] == "IPZZ-200"


# ===========================================================================
# M3.5b: Highlights, Comments, Annotations, Stills, Covers/GIF, Signed Streams & Subtitle Workbench
# ===========================================================================
def test_m35b_media_experience_covers_streams_and_subtitle_workbench(tmp_path: Path) -> None:
    client, ctx = _make_client(tmp_path)
    hdr = _login(client)
    ids = _seed_rich_catalog(ctx, tmp_path)
    mid = ids["SSIS-406"]

    # 1. Frame quality scorer formula & highlights/picks/preview
    img_p = tmp_path / "frame.png"
    img_p.write_bytes(_png_bytes(320, 180, (200, 120, 90)))
    fscore = score_image_frame(img_p)
    assert 0.0 <= fscore["score"] <= 1.0 and fscore["luma"] > 0

    hl = client.get(f"/api/user/highlights/{mid}?n=4", headers=hdr).json()
    assert hl["ok"] is True
    snap = client.post(f"/api/user/highlights/{mid}/snap", json={"t": 120.5}, headers=hdr).json()
    assert snap["ok"] is True and snap["ms"] == 120500
    assert client.put(f"/api/user/highlights/{mid}/snap/120500", json={"still": True}, headers=hdr).json()["still"] is True
    assert len(client.get("/api/user/highlights/picks", headers=hdr).json()["items"]) == 1
    assert client.delete(f"/api/user/highlights/{mid}/snap/120500", headers=hdr).json()["ok"] is True
    assert client.get("/api/user/preview/settings", headers=hdr).json()["ok"] is True

    # 2. Comments & Annotations CRUD
    cm = client.post(f"/api/user/item/{mid}/comment", json={"body": "摄影构图神作"}, headers=hdr).json()
    assert cm["ok"] is True
    assert client.put(f"/api/user/item/{mid}/comment/{cm['id']}", json={"body": "二刷依然神作"}, headers=hdr).json()["ok"] is True
    det = client.get(f"/api/user/item/{mid}", headers=hdr).json()
    assert det["my_comment"] == "二刷依然神作" and det["comments"][0]["mine"] is True
    assert len(client.get("/api/user/mycomments", headers=hdr).json()["items"]) == 1

    ann = client.post(f"/api/user/annotations/{mid}", json={"body": "经典名场面", "t": 95.2, "file_key": "f1"}, headers=hdr).json()
    assert ann["ok"] is True and ann["t_ms"] == 95200
    assert len(client.get(f"/api/user/annotations/{mid}?file=f1", headers=hdr).json()["items"]) == 1
    assert len(client.get("/api/user/annotations", headers=hdr).json()["items"]) == 1
    assert client.delete(f"/api/user/annotations/{mid}/{ann['id']}", headers=hdr).json()["ok"] is True

    # 3. Stills Gacha & Likes
    st = client.get("/api/user/stills?scope=all&limit=5", headers=hdr).json()
    assert len(st["items"]) >= 1
    assert client.post("/api/user/stills/like", json={"id": mid, "url": st["items"][0]["url"], "ratio": 1.778}, headers=hdr).json()["liked"] is True
    assert client.get("/api/user/stills/liked", headers=hdr).json()["total"] == 1

    # 4. Covers (upload + 16:9 wide + cover-any + animated GIF)
    b64 = base64.b64encode(_png_bytes(300, 450)).decode("ascii")
    cu = client.post(f"/api/user/cover/{mid}", json={"data": b64, "ext": "png"}, headers=hdr).json()
    assert cu["ok"] is True and cu["data"]["url"].startswith("/api/user/photo/") and cu["data"]["wide"].startswith("/api/user/photo/")
    assert client.get(cu["data"]["wide"], headers=hdr).status_code == 200

    ca = client.post("/api/user/cover-any/series/深夜物语", json={"data": b64, "ext": "png"}, headers=hdr).json()
    assert ca["ok"] is True and ca["data"]["url"].startswith("/api/user/photo/")
    assert client.get("/api/user/cover-any/series/深夜物语", headers=hdr).json()["data"]["url"] == ca["data"]["url"]

    gif = client.post(f"/api/user/cover/{mid}/gif", json={"count": 3, "duration": 500, "width": 240}, headers=hdr).json()
    assert gif["ok"] is True and gif["data"]["url"].endswith(".gif") and gif["data"]["bytes"] > 500

    # 5. Streams return short-lived HMAC signed URLs (NEVER ?token=!) + stream-choice + playcache
    strms = client.get(f"/api/user/streams/avera.local/{mid}", headers=hdr).json()
    assert len(strms["items"]) == 2
    assert "sig=" in strms["items"][0]["url"] and "exp=" in strms["items"][0]["url"]
    assert "token=" not in strms["items"][0]["url"]
    assert client.put("/api/user/stream-choice", json={"item_id": mid, "file_key": "f1"}, headers=hdr).json()["file_key"] == "f1"
    assert client.get(f"/api/user/stream-choice?item_id={mid}", headers=hdr).json()["file_key"] == "f1"
    assert client.get("/api/user/playcache", headers=hdr).json()["enabled"] is True

    # 6. Online Subtitle Workbench merged into SubtitlePlotService (default xunlei + javzimu + avsubtitles!)
    provs = client.get("/api/user/subtitles/providers", headers=hdr).json()["providers"]
    assert [p["id"] for p in provs] == ["xunlei", "javzimu", "avsubtitles"]

    sample_srt = (
        "1\n00:01:00,000 --> 00:01:05,000\n今晚在办公室加班的对话\n\n"
        "2\n00:30:00,000 --> 00:30:08,000\n中段剧情推进的中文台词\n\n"
        "3\n01:20:00,000 --> 01:20:10,000\n尾声重逢的温柔对话\n"
    ).encode("utf-8")

    def sub_mock(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        q_name = req.url.params.get("name", "SSIS-406")
        if "xunlei.com/oracle/subtitle" in u:
            return httpx.Response(200, json={"data": [{"url": f"https://cdn.xunlei.test/{q_name}.chs.srt", "ext": "srt", "languages": ["简体"], "name": f"{q_name} 简体中字.srt"}]})
        if "cdn.xunlei.test" in u:
            return httpx.Response(200, content=sample_srt)
        if "javzimu.com/api/search" in u:
            return httpx.Response(200, json={"data": [{"cid": "jz1", "name": f"{q_name}.zh.srt", "ext": "srt", "language": "简体", "_ts": "123", "_sig": "abc", "duration": 7200}]})
        if "javzimu.com/api/download" in u:
            return httpx.Response(200, content=sample_srt)
        if "javzimu.com/api/captcha/challenge" in u:
            return httpx.Response(200, json={"captchaId": "cap1", "image": "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4="})
        if "javzimu.com/api/captcha/verify" in u:
            return httpx.Response(200, json={"success": True, "remaining": 25})
        return httpx.Response(404)

    mock_t = httpx.MockTransport(sub_mock)
    from server.ai.subtitle_providers import AvsubtitlesSubtitleProvider
    ctx.subtitles.providers.register(XunleiSubtitleProvider(transport=mock_t))
    ctx.subtitles.providers.register(JavzimuSubtitleProvider(transport=mock_t))
    ctx.subtitles.providers.register(AvsubtitlesSubtitleProvider(transport=mock_t))

    sr = client.get(f"/api/user/subtitles/search?item_id={mid}", headers=hdr).json()
    # The mock returns independent filenames/URLs for the compact and hyphenated
    # searches. Retain both, but still require exactly one Javzimu result.
    assert sr["total"] == 3 and {x["provider"] for x in sr["items"]} == {"xunlei", "javzimu"}
    hits = [x for x in sr["items"] if x["provider"] == "xunlei"]
    assert len(hits) == 2 and len({x["ref"] for x in hits}) == 2
    assert {x["name"].split()[0] for x in hits} == {"SSIS-406", "SSIS406"}
    sc = client.post("/api/user/subtitles/score", json={"item_id": mid, "items": sr["items"]}, headers=hdr).json()
    assert sc["ok"] is True and all(v["score_kind"] == "full" and v["score"] > 50 for v in sc["scores"].values())

    # Captcha challenge + verify + status
    cap = client.get("/api/user/subtitles/captcha", headers=hdr).json()
    assert cap["captchaId"] == "cap1"
    ver = client.post("/api/user/subtitles/captcha", json={"captchaId": "cap1", "answer": "ABCD"}, headers=hdr).json()
    assert ver["ok"] is True and ver["remaining"] == 25
    assert client.get("/api/user/subtitles/javzimu/status", headers=hdr).json()["need_captcha"] is False

    # Save -> owned -> serve as WebVTT -> choice -> health -> queue -> auto task
    saved = client.post("/api/user/subtitles/save", json={"item_id": mid, "provider": "xunlei", "ref": sr["items"][0]["ref"], "lang": "chs", "name": "SSIS-406.srt"}, headers=hdr).json()
    assert saved["ok"] is True and saved["cues"] == 3
    vtt = client.get(f"/api/user/subtitle/{saved['subtitle_id']}?format=vtt", headers=hdr)
    assert vtt.status_code == 200 and vtt.text.startswith("WEBVTT\n\n")
    assert client.put("/api/user/subtitles/choice", json={"item_id": mid, "subtitle_id": saved["subtitle_id"]}, headers=hdr).json()["ok"] is True
    assert len(client.get(f"/api/user/subtitles/owned?item_id={mid}", headers=hdr).json()["items"]) == 1
    assert client.get("/api/user/subtitles/health", headers=hdr).json()["meta"]["total"] == 3
    assert client.post("/api/user/subtitles/queue/add", json={"ids": [ids["IPZZ-200"]]}, headers=hdr).json()["added_count"] == 1
    auto = client.post("/api/user/subtitles/auto", json={"item_id": ids["SSIS-407"], "min_score": 50}, headers=hdr).json()
    assert auto["ok"] is True and auto["task_id"] > 0
    import time as _time
    task_st = None
    for _ in range(40):
        task_st = client.get(f"/api/user/subtitles/auto/task?id={auto['task_id']}", headers=hdr).json()
        if task_st.get("state") in ("done", "cancelled"):
            break
        _time.sleep(0.05)
    assert task_st is not None and task_st["state"] == "done" and task_st["ok_count"] == 1


# ===========================================================================
# M3.5c: Search, 14-Report Stats, Tier, Storage, Cast, Radar Poll, Prefs, QR Login & Dual-ID Fix
# ===========================================================================
def test_m35c_search_stats_tier_storage_cast_prefs_qr_and_dual_id(tmp_path: Path) -> None:
    client, ctx = _make_client(tmp_path)
    hdr = _login(client)
    ids = _seed_rich_catalog(ctx, tmp_path)

    # 1. Unauthenticated /api/user/ping + healthy /api/user/upstream + /api/user/extensions + /api/user/shorts
    assert client.get("/api/user/ping").json()["ok"] is True
    assert client.get("/api/user/upstream", headers=hdr).json()["reachable"] is True
    assert "subtitles" in client.get("/api/user/extensions", headers=hdr).json()["items"]
    assert client.get("/api/user/shorts", headers=hdr).json()["ok"] is True

    # 2. Search intelligence: reindex -> suggest (pinyin & alias) -> history -> aliases -> misses -> names/check
    assert client.post("/api/user/search/reindex", headers=hdr).json()["count"] >= 3
    assert client.post("/api/user/search/aliases", json={"alias": "悠亚酱", "kind": "actor", "target": "三上悠亚"}, headers=hdr).json()["ok"] is True
    sug = client.get("/api/user/suggest?q=悠亚酱&types=film,actor", headers=hdr).json()
    assert any(it.get("via_alias") == "悠亚酱" for it in sug["items"])
    assert client.post("/api/user/search/history", json={"q": "三上悠亚"}, headers=hdr).json()["total"] == 1
    # Number-like queries filtered out of search misses
    client.get("/api/user/browse?q=ZZZZ-999", headers=hdr)
    client.get("/api/user/browse?q=不存在中文词", headers=hdr)
    misses = client.get("/api/user/search/misses", headers=hdr).json()["items"]
    assert any(m["q"] == "不存在中文词" for m in misses) and all(m["q"] != "zzzz-999" for m in misses)
    nchk = client.post("/api/user/names/check", json={"items": [{"kind": "actor", "name": "三上悠亚"}, {"kind": "studio", "name": "未知厂牌"}]}, headers=hdr).json()["data"]["items"]
    assert nchk[0]["exists"] is True and nchk[1]["exists"] is False

    # 3. Complete 14-report Watch Stats Engine (including dup/jump/rewind filtering!)
    m1 = ids["SSIS-406"]
    client.put(f"/api/user/favorites/{m1}", headers=hdr)
    client.put(f"/api/user/ratings/{m1}", json={"score": 5}, headers=hdr)
    for pos in (10.0, 10.2, 310.0, 200.0, 3500.0, 3800.0):  # includes dup (+0.2), rewind (-110), jump (+3300)
        assert client.post("/api/user/stats/sample", json={"metadata_id": m1, "position": pos, "duration": 4000.0, "local_date": "2026-12-09", "local_hour": 22}, headers=hdr).status_code == 200
    ov = client.get("/api/user/stats/overview", headers=hdr).json()
    assert ov["ok"] is True and ov["version"] == 2 and ov["data"]["seconds"] == 600  # 300 + 300 only!
    for ep in (
        "/api/user/stats", "/api/user/stats/trend", "/api/user/stats/when", "/api/user/stats/heat",
        "/api/user/stats/calendar", "/api/user/stats/annual?year=2026", "/api/user/stats/top?kind=actor",
        "/api/user/stats/tag-hygiene", "/api/user/stats/dropoff?kind=actor", "/api/user/stats/dropcurve",
        "/api/user/stats/idle", "/api/user/stats/funnel", "/api/user/stats/conflict",
    ):
        assert client.get(ep, headers=hdr).status_code == 200, f"Failed {ep}"
    assert client.post("/api/user/stats/testdata", json={"films": 2, "days": 14}, headers=hdr).json()["ok"] is True
    # Purging real stats without dates MUST fail 422; purging test succeeds 200
    assert client.post("/api/user/stats/purge", json={"scope": "real"}, headers=hdr).status_code == 422
    assert client.post("/api/user/stats/purge", json={"scope": "test"}, headers=hdr).json()["ok"] is True

    # 4. Tier List Engine (5 slots + auto-title verdict + pick + snapshots)
    tg = client.post("/api/user/tier/generate", json={"kinds": ["film"]}, headers=hdr).json()
    assert tg["ok"] is True and tg["data"]["tiers"][0]["title"] == "夯" and "神仙打架" in tg["data"]["title"]
    sid = tg["data"]["id"]
    assert client.post("/api/user/tier/pick", json={"id": sid}, headers=hdr).json()["ok"] is True
    assert client.get("/api/user/tier/current", headers=hdr).json()["data"]["id"] == sid
    assert client.get("/api/user/tier/snapshots", headers=hdr).json()["data"]["total"] >= 1

    # 5. Storage analysis (full 11 kinds incl. legacy resources split + 409 guard on protected buckets)
    rep = client.get("/api/user/storage", headers=hdr).json()
    kind_keys = {k["key"] for k in rep["kinds"]}
    assert {"play", "img", "img_proxy", "frames", "backup", "photos", "db", "legacy_resources_cache", "legacy_resources_posters"} <= kind_keys
    assert client.put("/api/user/storage", json={"key": "db", "mb": 100}, headers=hdr).status_code == 409
    assert client.post("/api/user/storage/clean", json={"key": "photos"}, headers=hdr).status_code == 409
    assert client.post("/api/user/storage/clean", json={"key": "legacy_resources_posters"}, headers=hdr).status_code == 409
    assert client.put("/api/user/storage", json={"key": "play", "mb": 1024}, headers=hdr).json()["mb"] == 1024

    # 6. Cast tokens + ?ct= read-only cast auth + ?token= still rejected 401
    lnk = client.post("/api/user/cast/link", json={"mid": m1}, headers=hdr).json()["data"]
    ct = lnk["token"]
    anon = TestClient(client.app)
    assert anon.get(f"/api/user/streams/avera.local/{m1}?ct={ct}").status_code == 200
    assert anon.get(f"/api/user/cast/cover/{m1}?ct={ct}").status_code == 200
    assert anon.get(f"/api/user/streams/avera.local/{m1}?token={ct}").status_code == 401
    # Revoke cast token -> immediately blocked!
    assert client.delete(f"/api/user/cast/token/{ct}", headers=hdr).json()["data"]["removed"] == 1
    assert anon.get(f"/api/user/streams/avera.local/{m1}?ct={ct}").status_code == 401

    # 7. Crash report + read-only update/manifest + Actor Radar Caretaker Polling
    assert client.post("/api/user/crash", json={"text": "Simulated crash stack"}, headers=hdr).json()["ok"] is True
    assert client.get("/api/user/update/manifest", headers=hdr).json()["client"]["version"]
    ctx.search_curate.follow_actor("三上悠亚")
    poll_res = ctx.search_curate.poll_followed_actors(
        fetcher=lambda a: [
            {"number": "SSIS-999", "title": "全新单体作品", "release_date": "2026-12-01"},
            {"number": "SSIS-998", "title": "8时间BEST合集", "runtime_sec": 28800},
        ],
        pool_service=ctx.pool,
    )
    assert poll_res["discovered"] == 2 and poll_res["folded_compilations"] == 1 and poll_res["enqueued_to_pool"] >= 1

    # 8. M4 Strong Dependencies: Cloud User Preferences & Mobile QR Short-Code Login
    p_def = client.get("/api/v1/user/preferences", headers=hdr).json()["preferences"]
    assert p_def["card_title_fields"] == ["number", "title", "actors"]
    p_upd = client.put("/api/v1/user/preferences", json={"card_title_fields": ["number", "title", "series"], "theme": "indigo", "still_columns": 3}, headers=hdr).json()["preferences"]
    assert p_upd["card_title_fields"] == ["number", "title", "series"] and p_upd["theme"] == "indigo" and p_upd["still_columns"] == 3

    qr = anon.post("/api/v1/auth/qr/create", json={"device_name": "Huawei Mate 70"}).json()
    assert qr["ok"] is True and len(qr["code"]) == 8 and qr["qr_uri"].startswith("avera://qr-login?code=")
    assert anon.get(f"/api/v1/auth/qr/poll?code={qr['code']}").json()["state"] == "pending"
    assert client.post("/api/v1/auth/qr/approve", json={"code": qr["code"]}, headers=hdr).json()["state"] == "approved"
    polled = anon.get(f"/api/v1/auth/qr/poll?code={qr['code']}").json()
    assert polled["state"] == "approved" and polled["bearer_token"]
    # Second poll MUST NOT replay bearer_token!
    polled2 = anon.get(f"/api/v1/auth/qr/poll?code={qr['code']}").json()
    assert polled2["state"] == "consumed" and "bearer_token" not in polled2
    # Minted bearer_token works immediately!
    assert anon.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {polled['bearer_token']}"}).status_code == 200

    # 9. Dual-ID Collision Fix: item with id=2 always resolves to id=2, never shadowed by another item's legacy_metadata_id=2!
    with ctx.db.catalog_db() as cconn:
        cconn.execute("UPDATE catalog_items SET legacy_metadata_id = ? WHERE canonical_key = 'IPZZ-200'", (ids["SSIS-407"],))
    det2 = client.get(f"/api/user/item/{ids['SSIS-407']}", headers=hdr).json()
    assert det2["canonical_key"] == "SSIS-407"


def test_storage_breakdown_labels_and_index_sizes():
    import sqlite3
    from contextlib import closing
    from server.domains.storage_usage import MIB, breakdown

    with closing(sqlite3.connect(":memory:")) as conn:
        conn.executescript("""
            PRAGMA page_size = 16384;
            CREATE TABLE pq_titles (title TEXT UNIQUE);
            CREATE INDEX by_title_length ON pq_titles(length(title));
            INSERT INTO pq_titles VALUES ('片名');
            CREATE TABLE radar_card_media (id INTEGER PRIMARY KEY);
        """)
        report, _, _ = breakdown(conn)
        tables = {t["name"]: t for t in report["tables"]}
        assert {k: v["label"] for k, v in tables.items()} == {
            "pq_titles": "订阅片名索引", "radar_card_media": "追更封面缓存",
        }
        assert tables["pq_titles"]["rows"] == 1
        if not report["estimated"]:
            size = conn.execute(
                "SELECT sum(pgsize) FROM dbstat WHERE name IN "
                "('pq_titles', 'sqlite_autoindex_pq_titles_1', 'by_title_length')"
            ).fetchone()[0]
            assert tables["pq_titles"]["used_mb"] == round(size / MIB, 2)


def test_storage_refresh_and_safe_cleanup_both_routes(tmp_path):
    import os
    from server.domains.storage_usage import DERIVED, MIB

    client, ctx = _make_client(tmp_path)
    headers = _login(client)
    db = ctx.db
    assets = ctx.settings.assets_dir
    service = ctx.search_stats_tier

    def put(path, size=MIB):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return path

    def report(prefix="v1", refresh=False):
        response = client.get(f"/api/{prefix}/storage", params={"refresh": int(refresh)}, headers=headers)
        assert response.status_code == 200
        return response.json()

    def clean(key, prefix="v1"):
        response = client.post(f"/api/{prefix}/storage/clean", json={"key": key}, headers=headers)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["ok"], result
        return result

    def block(data, key):
        return next(k for k in data["kinds"] if k["key"] == key)

    baseline = report()
    old = put(db.db_dir / "pre_deploy_bak_2020" / "nested" / "catalog.db")
    bak = put(db.db_dir / "user.db.bak.2020")
    protected = [put(db.db_dir / "r18dev" / "archive.bak"), put(assets / "models" / "model.bin"),
                 put(db.db_dir / "keep.db"), put(assets / "photos" / "keep.jpg")]
    assert report("user") == baseline
    assert block(report("user", True), "db_stale_backups")["used_mb"] == 2
    for name in DERIVED:
        put(assets / name / "nested" / "cache.bin", MIB // 8)
    zips = []
    for i in range(6):
        protected.append(put(service.backups_dir / f"{9-i}.zip"))
        path = service.backups_dir / ctx.backup.create_hot_backup()["filename"]
        os.utime(path, (1000000000+i, 1000000000+i))
        zips.append(path)
    protected.append(put(service.backups_dir / "manual.db"))
    with db.catalog_db() as conn:
        conn.execute("INSERT INTO scrape_raw_cache(source_id,canonical_key,payload_json,fetched_at) VALUES(?,?,?,?)",
                     ("test", "sample", "a" * (2*MIB), utc_now_iso()))
        conn.execute("INSERT INTO catalog_items(canonical_key,title,created_at,updated_at) VALUES('keep','保护',?,?)",
                     (utc_now_iso(), utc_now_iso()))
    full = report(refresh=True)
    assert full["blocks"] == full["kinds"]
    assert set(full["db_breakdown"]) == {"catalog", "user"}
    for entry in full["db_breakdown"].values():
        assert entry["total_mb"] > 0 and 0 < len(entry["tables"]) <= 10
        assert all(t["label"] and t["label"] != t["name"] and t["rows"] >= 0 for t in entry["tables"])
    assert block(full, "ai_models")["used_mb"] == 2
    assert block(full, "derived_media_cache")["used_mb"] == len(DERIVED) / 8
    assert block(full, "scrape_raw_cache")["used_mb"] >= 2
    assert abs(sum(g["used_mb"] for g in full["groups"]) - full["total_mb"]) < 0.03
    active = sum(p.stat().st_size for p in (db.catalog_path, db.user_path))
    assert abs(block(full, "db")["used_mb"] - active / MIB) < 0.01
    assert client.post("/api/v1/storage/clean", json={"key": "ai_models"}, headers=headers).status_code == 409

    assert clean("db_stale_backups", "user")["freed_mb"] == 2
    assert not old.exists() and not bak.exists() and not old.parents[1].exists()
    assert block(report(), "db_stale_backups")["files"] == 0
    expected_bytes = sum(p.stat().st_size for p in zips[:3])
    trim = clean("backup_keep3")
    assert trim["kept"] == 3 and trim["freed_bytes"] == expected_bytes
    assert [p for p in zips if p.exists()] == zips[-3:]
    assert clean("backup_keep3")["removed"] == 0
    assert clean("derived_media_cache", "user")["removed"] == len(DERIVED)
    put(assets / "thumbs" / "a.jpg")
    put(assets / "gifs" / "b.gif")
    assert clean("clean_temp")["removed"] == 2
    result = clean("scrape_raw_cache")
    assert result["removed_rows"] == 1 and result["freed_mb"] > 1
    assert block(report("user"), "scrape_raw_cache")["used_mb"] == 0
    assert all(p.is_file() for p in (db.catalog_path, db.user_path, *protected))
    with db.catalog_db() as conn:
        assert conn.execute("SELECT count(*) FROM scrape_raw_cache").fetchone()[0] == 0
        assert conn.execute("SELECT title FROM catalog_items WHERE canonical_key='keep'").fetchone()[0] == "保护"
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_scrape_cache_recovery_after_blocked_vacuum(tmp_path, monkeypatch):
    from contextlib import contextmanager

    _, ctx = _make_client(tmp_path)
    connect = ctx.db.catalog_db
    with connect() as conn:
        conn.execute("INSERT INTO scrape_raw_cache(source_id,canonical_key,payload_json,fetched_at) VALUES('s','k',?,'t')",
                     ("x" * 1048576,))

    @contextmanager
    def restricted():
        with connect() as conn:
            # SQLite denies VACUUM without permission to attach its temporary database.
            import sqlite3
            conn.set_authorizer(lambda op, *_: sqlite3.SQLITE_DENY if op == sqlite3.SQLITE_ATTACH else sqlite3.SQLITE_OK)
            yield conn

    with monkeypatch.context() as m:
        m.setattr(ctx.db, "catalog_db", restricted)
        result = ctx.search_stats_tier.clean_storage("scrape_raw_cache")
        assert not result["ok"] and result["removed_rows"] == 1 and not result["freed_mb"]
        assert "空间尚未完全回收" in result["error"]
    retry = ctx.search_stats_tier.clean_storage("scrape_raw_cache")
    assert retry["ok"] and retry["removed_rows"] == 0 and retry["freed_mb"] > 0
    with connect() as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
