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
        assert keys("带字幕") == {"FIND-302"}
        assert not keys("不要日常")
        for text in ("“不要把钥匙交给他”", "台词 不要把钥匙交给他", "「不要把钥匙交给他」"):
            assert keys(text) == {"FIND-301", "FIND-304"}
            assert [s["start_ms"] for s in search(text)["scenes"]] == [31100]
        assert keys("台词 只记得在海边看电影") == {"FIND-302"}
