"""Two editions of one title, live grants and distinct reader choices."""
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from server.providers.base import upsert_catalog_item, upsert_catalog_source
from test_wave123_backend import client, login, viewer


@pytest.mark.parametrize("encodings", [("utf8", "utf8"), ("utf-8-sig", "utf-16"), ("gb18030", "utf8")])
def test_edition_bound_chapters(client, tmp_path, encodings):
    c = client
    admin = login(c, "admin")
    reader = viewer(c, admin)
    c.cookies.clear()
    c.headers.update(admin)
    ctx = c.app.state.ctx
    key = "DUNE-925"
    endpoint = "/api/v1/ai/chapters/" + key
    with ctx.db.catalog_db() as db:
        iid = upsert_catalog_item(db, canonical_key=key, number=key, title="山海之间")
    legacy = f"/api/user/chapters/{iid}"
    tracks = {}

    def stamp(t):
        return f"00:{t//60:02d}:{t%60:02d},000"

    for lib, text, start in [("cutone", "帆船赛", 12), ("cuttwo", "水杉林", 83)]:
        folder = tmp_path / lib
        folder.mkdir()
        video = folder / (lib + ".mp4")
        video.write_bytes(b"synthetic" * 1000)
        video.with_suffix(".srt").write_text("".join(
            f"{n+1}\n{stamp(t)} --> {stamp(t+1)}\n{text}附近有第{n+1}个气象观测站。\n\n"
            for n, t in enumerate(range(start, start + 84, 2))), encoding=encodings[len(tracks)])
        assert c.post("/api/v1/libraries", json=dict(
            library_key=lib, name=lib, provider="local", root_path=str(folder))).is_success
        with ctx.db.catalog_db() as db:
            sid = upsert_catalog_source(db, item_id=iid, provider="local", library_key=lib,
                                        file_path=str(video), file_size=video.stat().st_size,
                                        duration_sec=196, has_external_sub=True)
        tracks[lib] = sid, None

    if encodings[0] != "utf8":
        # No prior subtitle request. The analysis itself must prove which cut it read.
        assert c.put("/api/user/stream-choice", json=dict(item_id=iid, file_key=f"f{sid}")).is_success
        assert c.post(endpoint + "/analyze").json()["chapters"][0]["quote_ms"] == 101000
        assert c.get(endpoint).json()["data"]["chapters"][0]["quote_ms"] == 101000
        assert c.post(endpoint + "/analyze").json()["cached"]
    for lib, (sid, _) in tracks.items():
        res = c.get("/api/user/subtitles/local", params=dict(item_id=iid, source_id=sid, name=lib + ".srt"))
        tracks[lib] = sid, res.json()["id"]

    ids = {v["library_key"]: v["id"] for v in c.get("/api/v1/libraries").json()["items"]}

    def grants(*libs):
        with ctx.db.user_db() as db:
            db.execute("UPDATE users SET allowed_library_ids_json=? WHERE username='viewer'",
                       (json.dumps([ids[v] for v in libs]),))

    def choose(lib, headers):
        sid, sub = tracks[lib]
        assert c.put("/api/user/stream-choice", json=dict(item_id=iid, file_key=f"f{sid}"), headers=headers).is_success
        assert c.put("/api/user/subtitles/choice", json=dict(item_id=iid, subtitle_id=sub), headers=headers).is_success

    def check(headers, word, other, ms):
        for path in [endpoint, legacy, "/api/v1/ai/analyzed"]:
            response = c.get(path, headers=headers)
            assert response.is_success and other not in response.text
            if path in (legacy, endpoint):
                data = response.json()
                chs = (data.get("data") or data).get("chapters", [])
                assert [ch["quote_ms"] for ch in chs[:1]] == ([ms] if ms else [])
        for term in [word, other, "气象观测站"]:
            expect = [ms] if ms and term != other else []
            res = c.get("/api/v1/ai/plot-tags/" + term + "/scenes", headers=headers).json()
            assert [s["start_ms"] for s in res["scenes"]] == expect
            smart = c.post("/api/v1/search/smart", json=dict(q=term, interpret=False), headers=headers).json()
            assert [s["start_ms"] for s in smart["scenes"]] == expect
            assert len(smart["films"]) == len(expect)

    grants("cutone")
    choose("cutone", reader)
    choose("cuttwo", admin)
    assert c.get("/api/user/subtitle/" + tracks["cuttwo"][1], headers=reader).status_code == 403
    second = c.post(endpoint + "/analyze").json()["chapters"][0]
    check(reader, "帆船赛", "水杉林", None)
    choose("cutone", admin)
    first = c.post(endpoint + "/analyze").json()["chapters"][0]
    choose("cuttwo", admin)
    assert c.post(endpoint + "/analyze").json()["cached"]
    with ThreadPoolExecutor(2) as pool:
        future = pool.submit(check, reader, "帆船赛", "水杉林", 30000)
        check(admin, "水杉林", "帆船赛", 101000)
        future.result()

    def bookmark(ch, kind="chapter"):
        return c.post(f"/api/v1/memories/{iid}/bookmarks", headers=reader, json=dict(
            kind=kind, source_id=tracks["cutone"][0], start_ms=ch["start_ms"], end_ms=ch["end_ms"]))

    if encodings[0] != "utf8":
        # Simulate a database written before chapter_tracks. Never borrow the
        # other cut when the selected file no longer proves the old timeline.
        with ctx.db.user_db() as db:
            db.execute("DELETE FROM chapter_tracks")
        sub_path = tmp_path / "cutone" / "cutone.srt"
        original = sub_path.read_bytes()
        sub_path.write_bytes(b"changed")
        check(reader, "帆船赛", "水杉林", None)
        sub_path.write_bytes(original)
        # These entry points must work even if neither reader opened the detail page.
        with ctx.db.user_db() as db:
            db.execute("DELETE FROM chapter_tracks")
        assert bookmark(first).is_success
        with ctx.db.user_db() as db:
            db.execute("DELETE FROM chapter_tracks")
        smart = c.post("/api/v1/search/smart", json=dict(q="帆船赛", interpret=False), headers=reader)
        assert [s["start_ms"] for s in smart.json()["scenes"]] == [30000]
        with ThreadPoolExecutor(2) as pool:
            future = pool.submit(check, reader, "帆船赛", "水杉林", 30000)
            check(admin, "水杉林", "帆船赛", 101000)
            future.result()
    assert bookmark(second).status_code == 409
    assert bookmark(first).is_success
    assert bookmark(second, "segment").is_success
    grants()
    assert c.get(endpoint, headers=reader).status_code == 403
    grants("cutone")
    check(reader, "帆船赛", "水杉林", 30000)
    # Same name and identical subtitle bytes cannot override a different measured video.
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET file_size=file_size+10 WHERE id=?", (tracks["cutone"][0],))
    check(reader, "帆船赛", "水杉林", None)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET file_size=file_size-10 WHERE id=?", (tracks["cutone"][0],))
    check(reader, "帆船赛", "水杉林", 30000)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET file_path='replaced' WHERE id=?", (tracks["cutone"][0],))
    check(reader, "帆船赛", "水杉林", None)
