"""Ported scenarios from the Amane self search tests, through AVera's real routes."""
import json
import secrets

from test_subscription_inventory import api, _catalog, _source, _login


def test_analyzed_films_cache_is_scoped_and_invalidates(api, monkeypatch):
    _, ctx = api
    _movie(ctx, 911, "缓存影片")
    _chapter(ctx, 911, ["雨天重逢"])
    service = ctx.subtitles
    original = service._list_analyzed_films_uncached
    cache_get = service._analyzed_index_cache.get_or_create
    scans = []
    def observe(key, load, **kwargs):
        def counted_load():
            scans.append(key[0])
            return load()
        return cache_get(key, counted_load, **kwargs)
    monkeypatch.setattr(service._analyzed_index_cache, "get_or_create", observe)
    calls = []
    def counted(**kwargs):
        calls.append(1)
        return original(**kwargs)
    monkeypatch.setattr(service, "_list_analyzed_films_uncached", counted)
    first = service.list_analyzed_films(user_id=1)
    assert first == service.list_analyzed_films(user_id=1)
    assert len(calls) == 1
    service.list_analyzed_films(user_id=1, offset=1)
    assert scans.count("chapters") == 1 and scans.count("categories") == 1
    service.list_analyzed_films(user_id=1, q="缓存")
    service.list_analyzed_films(user_id=1, q="影片")
    assert scans.count("search") == 1 and scans.count("chapters") == 1
    service.list_analyzed_films(user_id=1, allowed_library_keys=set())
    assert len(calls) == 5
    _chapter(ctx, 911, ["新的章节"], version="b")
    service.list_analyzed_films(user_id=1)
    assert len(calls) == 6 and scans.count("chapters") == 2


def test_plot_summary_reuses_snapshot_until_change(api):
    _, ctx = api
    _movie(ctx, 912, "剧情缓存")
    _chapter(ctx, 912, ["重逢"])
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,confidence,created_at) VALUES(?,?,1,'now')",
                   ("FIND-912", "重逢"))
    service = ctx.subtitles
    first = service.list_plot_tags_summary(sort="popular")
    cached = service._plot_tags_summary_cache
    assert service.list_plot_tags_summary(sort="popular") == first
    assert service._plot_tags_summary_cache is cached
    service.list_plot_tags_summary(sort="popular", allowed_library_keys=set())
    assert service.list_plot_tags_summary(sort="popular") == first
    assert service._plot_tags_summary_cache is cached
    with ctx.db.user_db() as db:
        db.execute("UPDATE media_chapters SET updated_at='new' WHERE canonical_key='FIND-912'")
    service.list_plot_tags_summary(sort="popular")
    assert service._plot_tags_summary_cache is not cached


def _movie(ctx, n, title, actors=(), year="2023", score=8.1, tags=None, files=None):
    ck = f"FIND-{n}"
    iid = _catalog(ctx, ck)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET title=?, actors_json=?, release_date=?, runtime_sec=7300, scores_json=?, "
                   "tags_json=? WHERE id=?", (title, json.dumps(actors), year, json.dumps({"avg": score}), json.dumps(tags or []), iid))
        for a in actors:
            db.execute("INSERT OR IGNORE INTO actors(canonical_name, gender, updated_at) VALUES (?, 'female', 'now')", (a,))
            db.execute("INSERT INTO item_actors SELECT ?,id FROM actors WHERE canonical_name=?", (iid, a))
    for idx, tags in enumerate(files if files is not None else [[]]):
        _source(ctx, iid, ck + "-" + str(idx), tags=tags)
    return iid


def _chapter(ctx, n, details, version="a"):
    chapters = [{"idx": i, "start_ms": i * 4000, "end_ms": i * 4000 + 3900, "title": "第几幕", "detail": d,
                 "quote_text": "好久不见", "quote_ms": i * 4000 + 1000} for i, d in enumerate(details, 1)]
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO media_chapters(canonical_key,prompt_ver,chapters_json,updated_at) VALUES (?,?,?,?)",
                   (f"FIND-{n}", version, json.dumps(chapters, ensure_ascii=False), version))


def _find(c, q, **extra):
    r = c.post("/api/v1/search/smart", json={"q": q, **extra})
    assert r.status_code == 200, r.status_code
    return r.json()


def _ids(res):
    return {i["id"] for i in res["films"]}


def test_evidence_cache_decodes_escaped_chinese_once_and_invalidates(api, monkeypatch):
    from server.ai import retrieval
    _, ctx = api
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO media_chapters(canonical_key,chapters_json,updated_at) VALUES(?,?,?)",
                   ("CACHE-1", json.dumps([{"detail": "雨天重逢"}]), "a"))
        db.execute("INSERT INTO still_attrs VALUES(?,?,?,?)",
                   ("CACHE-1", "ref", json.dumps({"caption": "红色雨伞"}), "a"))
    index = retrieval.Retrieval(ctx.db)
    chapters = list(index._cached_blobs({"CACHE-1"}, False))
    stills = list(index._cached_blobs({"CACHE-1"}, True))
    assert "雨天重逢" in chapters[0][2]
    assert "红色雨伞" in stills[0][2]
    assert not retrieval._possible(chapters[0][2], ("游泳",))
    original = retrieval._decode
    monkeypatch.setattr(retrieval, "_decode", lambda *args: (_ for _ in ()).throw(AssertionError("cache missed")))
    assert list(index._cached_blobs({"CACHE-1"}, False)) == chapters
    assert list(index._cached_blobs({"CACHE-1"}, True)) == stills
    monkeypatch.setattr(retrieval, "_decode", original)
    with ctx.db.user_db() as db:
        db.execute("UPDATE media_chapters SET chapters_json=? WHERE canonical_key='CACHE-1'", (json.dumps([{"detail": "晴天"}]),))
    assert "晴天" in list(index._cached_blobs({"CACHE-1"}, False))[0][2]


def test_actors_negation_prefix_coappearance_year_and_drop(api):
    c, ctx = api
    a = _movie(ctx, 1, "冬季替身", ["北原星子"])
    b = _movie(ctx, 2, "夏季合集", ["东山桂"])
    d = _movie(ctx, 3, "夏天替身", ["北原星子", "东山桂"], score=7)
    e = _movie(ctx, 4, "旅途", ["南原雪"], year="")
    with ctx.db.catalog_db() as db:
        db.execute("""UPDATE actors SET bio_json='{"height":172}',aliases_json='["星妹妹"]' WHERE canonical_name='北原星子'""")
        db.execute("""UPDATE actors SET bio_json='{"height":150}' WHERE canonical_name='东山桂'""")
    assert _ids(_find(c, "想找北原星演的替身，不要合集，8分以上")) == {a}
    assert _ids(_find(c, "北原星子或东山桂")) == {a, b, d}
    assert _ids(_find(c, "北原星子和东山桂合作")) == {d}
    assert _ids(_find(c, "星妹妹和东山桂一起演")) == {d}
    assert _ids(_find(c, "不看北原星子或东山桂")) == {e}
    assert _ids(_find(c, "身高160以下")) == {b, d}
    assert not _ids(_find(c, "北原星子 身高160以下"))
    assert _ids(_find(c, "8分以上，不要合集")) == {a, e}
    assert _ids(_find(c, "2023年")) == {a, b, d}
    assert not _ids(_find(c, "北原星子 2024年"))
    assert _ids(_find(c, "北原星子 2024年", drop_chips=["year"])) == {a, d}
    assert _ids(_find(c, "FIND-1")) == {a}
    assert _ids(_find(c, "北原星子 2小时以上")) == {a, d}
    assert not _ids(_find(c, "北原星子 90分钟以内"))
    assert _ids(c.post("/api/user/search/smart", json={"q": "星妹妹"}).json()) == {a, d}


def test_event_must_be_verified_at_one_timestamp_and_removed_clause_stays_out(api):
    c, ctx = api
    a = _movie(ctx, 10, "正例", ["北山"])
    b = _movie(ctx, 11, "分散", ["北山"])
    d = _movie(ctx, 12, "反例", ["北山"])
    _chapter(ctx, 10, ["厨房见面", "她们雨天在车站重逢，放下了心事"])
    _chapter(ctx, 11, ["雨天在家", "晴天在车站重逢"])
    _chapter(ctx, 12, ["雨天她们并未在车站重逢"])
    r = _find(c, "北山 雨天在车站重逢的剧情")
    assert _ids(r) == {a}
    assert [(m["metadata_id"], m["start_ms"]) for m in r["scenes"]] == [(a, 8000)]
    assert r["movies"][0]["matched_chapter"]["start_ms"] == 8000
    assert r["stills"] == []
    dropped = [ch["id"] for ch in r["parsed_chips"] if ch["kind"] != "actor"]
    wide = _find(c, "北山 雨天在车站重逢的剧情", drop_chips=dropped)
    assert _ids(wide) == {a, b, d} and not wide["scenes"]
    _chapter(ctx, 10, ["改成晴天"], version="b")
    assert not _ids(_find(c, "北山 雨天在车站重逢的剧情"))


def test_mark_constraints_on_same_version_and_scoped_history(api):
    c, ctx = api
    _movie(ctx, 21, "分散", files=[["4K"], ["中字"]])
    a = _movie(ctx, 22, "同一份", files=[["4K", "中字"]])
    _movie(ctx, 23, "过时", year="2002", files=[["4K", "中字"]])
    q = "2023年后 4K 中字 没看过的"
    assert _ids(_find(c, q)) == {a}
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO history(user_id,canonical_key,position,duration,played_at) VALUES (1,'FIND-22',7,90,'now')")
    assert not _ids(_find(c, q))
    assert _ids(ctx.search_curate.search_3d(q, user_id=2)) == {a}
    assert not _ids(ctx.search_curate.search_3d(q, user_id=2, allowed_library_keys={"secret"}))
    assert _ids(_find(c, q, drop_chips=["unwatched"])) == {a}


def test_visual_result_is_the_matching_frame_not_first_art_or_multiple_images(api):
    c, ctx = api
    a = _movie(ctx, 31, "同一张")
    _movie(ctx, 32, "分散")
    _movie(ctx, 33, "标签", tags=["雨天", "眼镜"])
    for n, tags in ((31, (["晴天"], ["雨天", "眼镜"])), (32, (["雨天"], ["眼镜"]))):
        refs = [f"/assets/{n}-{j}.jpg" for j in range(2)]
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE catalog_items SET extrafanart_json=? WHERE canonical_key=?", (json.dumps(refs), f"FIND-{n}"))
        with ctx.db.user_db() as db:
            for ref, t in zip(refs, tags):
                db.execute("INSERT INTO still_attrs VALUES (?,?,?,?)", (f"FIND-{n}", ref, json.dumps({"visual_tags": t}), "now"))
    r = _find(c, "雨天 眼镜 画面")
    assert _ids(r) == {a} and len(r["stills"]) == 1 and not r["scenes"]
    assert r["stills"][0]["still_key"].startswith(f"{a}_")
    assert r["stills"][0]["url"] == ctx.public_image_url("/assets/31-1.jpg")


def test_llm_only_on_explicit_opt_in_and_only_own_words(api, monkeypatch):
    c, ctx = api
    a = _movie(ctx, 50, "旅程", ["春野鸢"])
    _movie(ctx, 51, "旅程合集")
    _chapter(ctx, 50, ["灯塔亮了，夕阳下终于再次相见。"])
    calls = []
    def model(**body):
        calls.append(body)
        return {"text": json.dumps({"groups": [{"source": "多年后相逢", "terms": ["再次相见"], "scope": "scene"}]})}
    monkeypatch.setattr(ctx.llm, "available_tasks", lambda: {"search": True})
    monkeypatch.setattr(ctx.llm, "chat_complete", model)
    q = "春野鸢 多年后相逢 不要合集"
    assert _ids(_find(c, q)) == set() and not calls
    r = _find(c, q, interpret=True)
    assert _ids(r) == {a} and r["query"]["llm_decomposed"]
    assert _ids(_find(c, q, interpret=True)) == {a}
    assert len(calls) == 1 and calls[0]["user_id"] == 1 and calls[0]["task_type"] == "smart_search"
    assert json.loads(calls[0]["user_prompt"]) == {"query": q}
    assert _ids(_find(c, "春野鸢 2023年", interpret=True)) == {a}
    assert len(calls) == 1
    monkeypatch.setattr(ctx.llm, "chat_complete", lambda **k: {"text": "invalid"})
    local = _find(c, "春野鸢 旅程", interpret=True)
    assert _ids(local) == {a} and local["notice"]
    credentials = {"username": "noai", "password": secrets.token_urlsafe(18)}
    result = c.post("/api/v1/users", json={**credentials, "can_use_ai": False})
    assert result.is_success, result.status_code
    hdr = _login(c, credentials)
    for path in ["/api/v1/search/smart", "/api/user/search/smart"]:
        assert c.post(path, json={"q": q, "interpret": True}, headers=hdr).status_code == 403
