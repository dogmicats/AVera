"""Smart search controls exercised from both API families."""
import json

from test_spoken_search import _movie
from test_subscription_inventory import api


def test_spoken_filters_are_complete_and_literal(api):
    c, ctx = api
    for i, (length, marker) in enumerate([(90, False), (120, True), (150, None), (180, False)], 1):
        iid = _movie(ctx, 300 + i, "不要把钥匙交给他" if i == 4 else "桥", tags=["日常"])
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE catalog_items SET runtime_sec=? WHERE id=?", (length * 60, iid))
            db.execute("UPDATE catalog_sources SET media_info_json=? WHERE item_id=?",
                       (json.dumps({} if marker is None else {"zh_subtitle": marker}), iid))
    with ctx.db.user_db() as db:
        for i, word in enumerate(["不要把钥匙交给他", "只记得在海边看电影"], 1):
            chapter = dict(idx=1, title="候车", detail="午后车站", quote_text=word,
                           start_ms=30000, quote_ms=31100, end_ms=48000)
            db.execute("INSERT INTO media_chapters(canonical_key,prompt_ver,chapters_json,updated_at) "
                       "VALUES (?,?,?,?)", (f"FIND-{300+i}", "qa", json.dumps([chapter]), "today"))
    for path in ("/api/v1/search/smart", "/api/user/search/smart"):
        def search(q):
            response = c.post(path, json={"q": q, "interpret": False})
            assert response.is_success
            return response.json()

        def keys(q):
            return {i["canonical_key"] for i in search(q)["films"]}

        for m, hours, whole, fraction in ((90, "1.5", 1, 30), (150, "2.5", 2, 30)):
            for bound in ("以内", "以上"):
                expected = {f"FIND-{301+i}" for i, n in enumerate((90, 120, 150, 180))
                            if (n <= m if bound == "以内" else n >= m)}
                for text in (f"{m}分钟", f"{hours}小时", f"{whole}小时{fraction}分钟"):
                    assert keys(text + bound) == expected
        for text in ("没有字幕", "不带字幕", "无字幕", "不要字幕"):
            assert keys(text) == {"FIND-301", "FIND-304"}
        for text in ("一个半小时以内", "1 个半小时以内", "1小时半以内", "不超过90分钟"):
            assert keys(text) == {"FIND-301"}
        assert keys("两小时半以上") == {"FIND-303", "FIND-304"}
        assert not keys("半小时以内")
        assert keys("带字幕") == {"FIND-302"}
        assert not keys("不要日常")
        for text in ("只记得“不要把钥匙交给他”", "只记得 台词：不要把钥匙交给他",
                     "只记得原话是「不要把钥匙交给他」", "“不要把钥匙交给他”", "台词 不要把钥匙交给他", "「不要把钥匙交给他」"):
            assert keys(text) == {"FIND-301", "FIND-304"}
            assert [s["start_ms"] for s in search(text)["scenes"]] == [31100]
        assert keys("台词 只记得在海边看电影") == {"FIND-302"}


def test_foreign_subtitles_are_not_absent_and_unknown_is_neither(api):
    c, ctx = api
    for i, info in enumerate(({}, {"zh_subtitle": True}, {"zh_subtitle": False}), 1):
        iid = _movie(ctx, 350 + i, "车站")
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE catalog_sources SET has_external_sub=?,media_info_json=? WHERE item_id=?",
                       (i > 1, json.dumps(info), iid))
    for text in ("不要中字", "无中字", "无中文字幕", "无字幕"):
        r = c.post("/api/v1/search/smart", json={"q": text, "interpret": False})
        assert r.is_success
        assert {i["canonical_key"] for i in r.json()["films"]} == (set() if text == "无字幕" else {"FIND-353"})


def test_directory_language_evidence_survives_unknown_legacy_and_mixed_companions(api, tmp_path):
    from server.providers.local_dir import LocalDirProvider

    client, ctx = api
    directory = tmp_path / "sample"
    directory.mkdir()
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
                   "VALUES('side','side','local',?,'now','now')", (str(directory),))
    for i, suffixes in enumerate([[".en"], [""], [".en", ""], [".zh"], [], [".en", ".zh"]], 1):
        key = f"BANK-{460+i}"
        (directory / (key + ".strm")).write_text("https://media.invalid/film.mp4", encoding="utf8")
        for suffix in suffixes:
            (directory / (key + suffix + ".srt")).write_text("1\n00:00:00,500 --> 00:00:02,000\nHi\n", encoding="utf8")
    assert LocalDirProvider(ctx.db).scan_library("side", directory)["scanned"] == 6

    def keys(q):
        result = client.post("/api/v1/search/smart", json={"q": q, "interpret": False})
        return {item["canonical_key"] for item in result.json()["films"]}

    assert keys("无中字") == {"BANK-461"}
    assert keys("中文字幕") == {"BANK-464", "BANK-466"}
    assert not keys("无字幕")
    # Simulate old directory scans. The previous false did not distinguish an
    # English suffix from no language suffix on either local or STRM sources.
    with ctx.db.catalog_db() as db:
        for suffix, info, provider in [(462, {"strm_zero_probe": True}, "strm"), (463, {"container": "mp4"}, "local")]:
            db.execute("UPDATE catalog_sources SET media_info_json=?, provider=? WHERE file_path LIKE ?",
                       (json.dumps(dict(info, zh_subtitle=False)), provider, f"%BANK-{suffix}.strm"))
    assert keys("不要中字") == {"BANK-461"}
    assert not keys("无字幕")
