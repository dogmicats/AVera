"""Real browse, live suggestions and saved group semantics for multi-word searches."""
import json
from test_subscription_inventory import api, _catalog, _source


def _movie(ctx, index, name, title, original="", tags=None, library="main", series=""):
    iid = _catalog(ctx, f"MIX-{index}")
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET actors_json=?, title=?, original_title=?, tags_json=?, series=? WHERE id=?",
                   (json.dumps([name], ensure_ascii=False), title, original, json.dumps(tags or []), series, iid))
    _source(ctx, iid, str(index), library=library)
    return iid


def _look(client, q, **params):
    res = client.get("/api/user/browse", params={"q": q, **params})
    assert res.status_code == 200
    return res.json()


def _ids(res):
    return [v["id"] for v in res["items"] if v.get("type", "film") == "film"]


def test_all_terms_across_fields_aliases_and_two_locales(api, monkeypatch):
    c, ctx = api

    def no_ai(*a, **k):
        raise AssertionError("A text lookup never delegates")

    monkeypatch.setattr(ctx.llm, "chat_complete", no_ai)
    monkeypatch.setattr(ctx.search_curate, "search_3d", no_ai)
    monkeypatch.setattr(ctx.vision, "query_visual_channel", no_ai)
    a = _movie(ctx, 103, "北原星", "旅途中的替身", series="身代わり物语")
    b = _movie(ctx, 114, "北原星", "归途", tags=["替身"])
    d = _movie(ctx, 101, "南原", "身代わり")
    with ctx.db.catalog_db() as db:
        db.execute("""INSERT INTO actors(canonical_name, aliases_json, gender, updated_at)
                       VALUES ('北原星','["北條夕"]','female','now')""")
    for q in ["北原 身代", "{北原　身代}", "北原、身代わり", "身代 北原", "北條夕 身代"]:
        res = _look(c, q)
        assert _ids(res) == [a] and res["total"] == 1 and "系列" in " ".join(res["items"][0]["match_reasons"]), q
        for path in ("/api/v1/suggest", "/api/user/suggest"):
            live = c.get(path, params={"types": "film,actor", "q": q}).json()
            assert _ids(live) == [a] and live["items"][0]["match_reasons"] == res["items"][0]["match_reasons"]
    assert _ids(_look(c, "北原 未出现词")) == []
    assert _ids(_look(c, "北原 身代", offset=1)) == []
    assert _ids(_look(c, "北原 MIX-114")) == [b]
    assert set(_ids(_look(c, "北原 身代", qmode="or"))) == {a, b, d}
    assert not _ids(_look(c, "北原 星 旅 途 中 替 身 不匹配"))
    assert not _ids(_look(c, "{}"))
    params = {"q": "北原 身代"}
    preview = c.post("/api/v1/groups/preview", json={"filter": {"library_query": params}})
    assert preview.status_code == 200 and preview.json()["total"] == 1
    e = _movie(ctx, 117, "北原星", "原名", original="身代わりの旅")
    res = _look(c, "北原 身代")
    assert set(_ids(res)) == {e, a}
    assert len(_ids(_look(c, "北原 身代", offset=1))) == 1
    assert set(_ids(c.get("/api/v1/suggest", params={"q": "北原 身代"}).json())) == {e, a}


def test_hidden_literal_does_not_disclose_result_or_change_count(api):
    c, ctx = api
    a = _movie(ctx, 110, "东山", "替身", library="main", series="身代わり")
    _movie(ctx, 111, "东山", "身代", library="private")
    b = _movie(ctx, 112, "东山", "日记", library="main")
    for allowed, expected in [({"main"}, [a]), (set(), [])]:
        params = {"allowed_library_keys": allowed}
        assert _ids(ctx.query_builder.query_items({"q": "东山 身代"}, **params)) == expected
        assert _ids(ctx.search_stats_tier.suggest("东山 身代", **params)) == expected
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO meta_override(user_id, canonical_key, fields_json, updated_at) VALUES (1, 'MIX-112', ?, 'now')",
                   (json.dumps({"title": "冬季总集"}, ensure_ascii=False),))
    assert _ids(_look(c, "東山 冬季")) == [b]
    assert _ids(ctx.query_builder.query_items({"q": "东山 冬季"}, user_id=2)) == []


def test_clean_checkout_includes_all_factory_search_tables():
    from server.db.text_norm import DATA_DIR, load_builtin_aliases, norm_query, to_pinyin_keys

    # Offline builds cannot recover missing tables from a developer's data volume.
    assert all((DATA_DIR / name).is_file() for name in ("t2s.tsv", "jp2s.tsv", "pinyin.tsv", "alias.tsv"))
    assert norm_query("東山") == "东山"
    assert norm_query("捜査") == norm_query("搜査")
    assert to_pinyin_keys("捜查官") == ("scg", "souchaguan")
    assert ("tag", "寝取") in load_builtin_aliases()["ntr"]
