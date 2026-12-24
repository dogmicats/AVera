"""Focused coverage for the backend search upgrades."""
from test_subscription_inventory import api, _catalog, _source


def test_quick_add_creates_deduplicates_and_survives_offline_scrape(api, monkeypatch):
    client, ctx = api
    monkeypatch.setattr(ctx.scraper, "scrape_number", lambda *_: {"ok": False, "reason_human": "离线"})
    response = client.post("/api/v1/catalog/quick-add", json={"number": "sone123, PPPD-130\nSONE-123", "scrape_now": True})
    assert response.status_code == 200
    body = response.json()
    assert body["created"] == 2 and body["existing"] == 0
    assert [x["number"] for x in body["items"]] == ["SONE-123", "PPPD-130"]
    assert all(not x["scraped"] and x["scrape_note"] == "离线" for x in body["items"])
    repeat = client.post("/api/v1/catalog/quick-add", json={"numbers": ["SONE-123"], "scrape_now": False}).json()
    assert repeat["existing"] == 1 and repeat["items"][0]["item_id"] == body["items"][0]["item_id"]
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM catalog_sources").fetchone()[0] == 0
    assert client.post("/api/v1/catalog/quick-add", json={"number": ""}).status_code == 400


def test_quick_add_wanted_uses_pool_decision(api):
    client, _ = api
    response = client.post("/api/v1/catalog/quick-add", json={"number": "SONE-999", "scrape_now": False, "add_wanted": True})
    assert response.is_success and response.json()["items"][0]["wanted"] is True
    item = next(x for x in client.get("/api/v1/pool/items").json()["items"] if x["canonical_key"] == "SONE-999")
    assert item["state"] == "wanted"


def test_quick_add_requires_admin(api):
    from test_subscription_inventory import _login
    import secrets
    client, _ = api
    credentials = {"username": "quick_viewer", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json=credentials).is_success
    assert client.post("/api/v1/catalog/quick-add", json={"number": "ABC-123", "scrape_now": False},
                       headers=_login(client, credentials)).status_code == 403


def test_local_search_fuses_picture_and_chapter_below_same_chapter(api):
    import json
    from test_spoken_search import _movie, _chapter, _find
    client, ctx = api
    exact = _movie(ctx, 201, "同章")
    mixed = _movie(ctx, 202, "跨证据")
    _chapter(ctx, 201, ["雨天眼镜"])
    _chapter(ctx, 202, ["雨天争执"])
    ref = "/assets/fusion.jpg"
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id=?", (json.dumps([ref]), mixed))
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO still_attrs VALUES (?,?,?,?)", ("FIND-202", ref, json.dumps({"visual_tags": ["眼镜"]}, ensure_ascii=False), "now"))
    films = _find(client, "雨天 眼镜")["films"]
    assert [f["id"] for f in films] == [exact, mixed]
    assert any("剧情章节" in reason for reason in films[1]["match_reasons"])
    assert any("剧照" in reason for reason in films[1]["match_reasons"])


def test_chinese_free_text_fallback_keeps_exclusion(api):
    from test_spoken_search import _movie, _chapter, _find
    client, ctx = api
    valid = _movie(ctx, 211, "相聚")
    _movie(ctx, 212, "合集")
    _chapter(ctx, 211, ["客厅温柔重逢"])
    _chapter(ctx, 212, ["客厅温柔重逢"])
    assert [f["id"] for f in _find(client, "客厅温柔重逢 不要合集")["films"]] == [valid]


def test_group_actor_and_facet_counts_are_scoped_before_pagination(api):
    from test_spoken_search import _movie
    from server.db.connection import utc_now_iso
    client, ctx = api
    inside = _movie(ctx, 301, "组内", ["组内演员"], tags=["组内标签"])
    _movie(ctx, 302, "组外", ["组外演员"], tags=["组外标签"])
    now = utc_now_iso()
    with ctx.db.catalog_db() as db:
        gid = db.execute("INSERT INTO smart_groups(group_key,name,created_at,updated_at) VALUES ('quick-group','测试组',?,?)", (now, now)).lastrowid
        db.execute("INSERT INTO group_members(group_id,item_id,membership_source) VALUES (?,?,'pinned')", (gid, inside))
    for prefix in ("/api/user", "/api/v1"):
        actors = client.get(prefix + "/actors", params={"group_key": "quick-group"}).json()["items"]
        assert [a["name"] for a in actors] == ["组内演员"]
        assert actors[0]["count"] == 1
        facets = client.get(prefix + "/facets/tag", params={"group_key": "quick-group"}).json()["items"]
        assert [(x["name"], x["count"]) for x in facets] == [("组内标签", 1)]
        assert client.get(prefix + "/actors", params={"group_key": "missing"}).json()["items"] == []
        assert len(client.get(prefix + "/actors").json()["items"]) == 2


def test_rerank_cannot_inject_or_restore_excluded_work(api):
    import json
    from test_spoken_search import _movie
    _, ctx = api
    _movie(ctx, 401, "雨夜一")
    _movie(ctx, 402, "雨夜二")
    _movie(ctx, 403, "雨夜合集")

    class Model:
        def available_tasks(self):
            return {"search": False}

        def chat_complete(self, **kwargs):
            return {"text": json.dumps({"ranked": [
                {"canonical_key": "FIND-403", "score": 1, "reason": "应被排除"},
                {"canonical_key": "INVENTED-999", "score": 1, "reason": "虚构"},
                {"canonical_key": "FIND-402", "score": .9, "reason": "雨夜相遇。第二句"},
                {"canonical_key": "FIND-401", "score": .2, "reason": "雨夜故事"},
            ]}, ensure_ascii=False)}

    result = ctx.search_curate.search_3d("雨夜 不要合集", llm=Model())
    assert result["ai_reranked"] and result["parsed"]["ai_reranked"]
    assert [f["canonical_key"] for f in result["films"]] == ["FIND-402", "FIND-401"]
    assert result["films"][0]["ai_reason"] == "雨夜相遇"
    class Broken(Model):
        def chat_complete(self, **kwargs):
            return {"text": "not json"}
    fallback = ctx.search_curate.search_3d("雨夜 不要合集", llm=Broken())
    assert not fallback["ai_reranked"]
    assert {f["canonical_key"] for f in fallback["films"]} == {"FIND-401", "FIND-402"}


def test_ai_reranks_single_local_candidate(api):
    import json
    from test_spoken_search import _movie
    _, ctx = api
    _movie(ctx, 404, "雨夜重逢")
    class Model:
        def chat_complete(self, **kwargs):
            return {"text": json.dumps({"ranked": [{"canonical_key": "FIND-404", "score": .9, "reason": "雨夜重逢"}]}, ensure_ascii=False)}
    result = ctx.search_curate.search_3d("雨夜", llm=Model())
    assert result["ai_reranked"] and result["films"][0]["ai_reason"] == "雨夜重逢"


def test_ai_synonym_fallback_cannot_reintroduce_outside_local_top_25(api):
    import json
    from test_spoken_search import _movie, _chapter
    _, ctx = api
    _movie(ctx, 701, "旧作品", ["春野鸢"])
    _chapter(ctx, 701, ["她们再次相见"])
    for number in range(702, 727):
        _movie(ctx, number, "新作品", ["春野鸢"])
    calls = []
    class Model:
        def available_tasks(self):
            return {"search": True}
        def chat_complete(self, **kwargs):
            calls.append(kwargs)
            return {"text": json.dumps({"groups": [{"source": "多年后相逢", "terms": ["再次相见"], "scope": "scene"}]}, ensure_ascii=False)}
    result = ctx.search_curate.search_3d("春野鸢 多年后相逢 不要合集", llm=Model())
    assert calls and not result["films"]


def test_group_plot_and_visual_routes_filter_before_aggregation(api, monkeypatch):
    import json
    from server.db.connection import utc_now_iso
    from test_spoken_search import _movie
    client, ctx = api
    inside = _movie(ctx, 501, "雨夜组内")
    _movie(ctx, 502, "雨夜组外")
    now = utc_now_iso()
    with ctx.db.catalog_db() as db:
        gid = db.execute("INSERT INTO smart_groups(group_key,name,created_at,updated_at) VALUES ('plot-group','测试',?,?)", (now, now)).lastrowid
        db.execute("INSERT INTO group_members(group_id,item_id,membership_source) VALUES (?,?,'pinned')", (gid, inside))
        for n in (501, 502):
            db.execute("UPDATE catalog_items SET extrafanart_json=? WHERE canonical_key=?", (json.dumps([f"/assets/{n}.jpg"]), f"FIND-{n}"))
    with ctx.db.user_db() as db:
        for n in (501, 502):
            db.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES (?,'秘密要挟',?)", (f"FIND-{n}", now))
            chapters = [{"idx": 1, "start_ms": 1000, "tags": ["秘密要挟"]}]
            db.execute("INSERT INTO media_chapters(canonical_key,chapters_json,status,updated_at) VALUES (?,?,'ok',?)", (f"FIND-{n}", json.dumps(chapters, ensure_ascii=False), now))
    monkeypatch.setattr(ctx.vision, "text_embeddings", lambda *_args, **_kw: ("", []))
    channel = client.post("/api/user/visual-channels", json={"name": "雨夜", "prompt": "雨夜"}).json()["id"]
    params = {"group_key": "plot-group", "include_candidates": True}
    tags = client.get("/api/user/plot-tags", params=params).json()["items"]
    tag = next(t for t in tags if t["name"] == "秘密要挟")
    assert tag["film_count"] == 1
    media = client.get(f"/api/user/plot-tags/{tag['id']}/media", params=params).json()
    assert {x["id"] for x in media["items"]} == {inside}
    assert {x["metadata_id"] for x in media["scenes"]} == {inside}
    full = client.get("/api/user/plot-tags", params={"include_candidates": True}).json()["items"]
    assert next(t for t in full if t["name"] == "秘密要挟")["film_count"] == 2
    scoped = client.get("/api/user/visual-channels", params=params).json()["items"]
    assert next(c for c in scoped if c["id"] == channel)["count"] == 1
    all_channels = client.get("/api/user/visual-channels").json()["items"]
    assert next(c for c in all_channels if c["id"] == channel)["count"] == 2
    stills = client.get(f"/api/user/visual-channels/{channel}/stills", params=params).json()["items"]
    assert stills and {s["metadata_id"] for s in stills} == {inside}
    assert client.get(f"/api/user/visual-channels/{channel}/stills", params={"group_key": "missing"}).json()["items"] == []


def test_group_scope_intersects_library_access_and_private_groups_fail_closed(api):
    import secrets
    from server.db.connection import utc_now_iso
    from test_subscription_inventory import _login
    from test_spoken_search import _movie
    client, ctx = api
    visible = _movie(ctx, 601, "开放", ["开放演员"])
    hidden = _movie(ctx, 602, "受限", ["受限演员"], files=[])
    _source(ctx, hidden, "private-602", library="private")
    now = utc_now_iso()
    with ctx.db.catalog_db() as db:
        gid = db.execute("INSERT INTO smart_groups(group_key,name,created_at,updated_at) VALUES ('mixed-group','混合',?,?)", (now, now)).lastrowid
        secret = db.execute("INSERT INTO smart_groups(group_key,name,visibility_mode,created_at,updated_at) VALUES ('private-group','私密','private',?,?)", (now, now)).lastrowid
        for iid in (visible, hidden):
            db.execute("INSERT INTO group_members(group_id,item_id,membership_source) VALUES (?,?,'pinned')", (gid, iid))
        db.execute("INSERT INTO group_members(group_id,item_id,membership_source) VALUES (?,?,'pinned')", (secret, hidden))
    credentials = {"username": "scope_viewer", "password": secrets.token_urlsafe(18), "allowed_library_ids": ["sample"]}
    assert client.post("/api/v1/users", json=credentials).is_success
    headers = _login(client, {k: credentials[k] for k in ("username", "password")})
    actors = client.get("/api/user/actors", params={"group_key": "mixed-group"}, headers=headers).json()["items"]
    assert [a["name"] for a in actors] == ["开放演员"]
    assert client.get("/api/user/actors", params={"group_key": "private-group"}, headers=headers).json()["items"] == []


def test_local_vision_available_without_llm(api, monkeypatch):
    client, ctx = api
    iid = _catalog(ctx, "VIS-123")
    _source(ctx, iid, "visual")
    calls = []

    def match(vision, works, groups, choices, *, local_only=False):
        calls.append((vision, set(works), local_only))

    monkeypatch.setattr("server.ai.retrieval._match_vectors", match)
    response = client.post("/api/v1/search/smart", json={"q": "眼镜 画面"})
    assert response.status_code == 200
    assert calls and calls[0] == (ctx.vision, {"VIS-123"}, True)


def test_local_embedding_path_never_calls_external_provider(api, monkeypatch):
    _, ctx = api
    monkeypatch.setattr(ctx.vision, "get_ml_config", lambda **_: {"enabled": True})
    monkeypatch.setattr(ctx.vision, "embed_text_via_ml", lambda _: (_ for _ in ()).throw(AssertionError("external call")))
    monkeypatch.setattr(ctx.vision, "get_vision_engine_settings", lambda: {"enabled": True})
    monkeypatch.setattr(ctx.vision.local_encoder, "encode_texts", lambda texts: [[0.1, 0.2]])
    model, vectors = ctx.vision.text_embeddings(["眼镜"], local_only=True)
    assert model and vectors == [[0.1, 0.2]]
