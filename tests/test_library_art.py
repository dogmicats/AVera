"""Discoverable cards from authorized rows. No probing remote videos, no invented bios."""
import builtins
import io
import json
import os
import subprocess
from pathlib import Path

from PIL import Image

from server.domains import library_art as art
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from test_subscription_inventory import api


def _register(c):
    c.execute(
        "INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
        "VALUES('cloud','Sample Cloud','local','/sample-remote',?, '','')",
        (json.dumps({"is_cloud_mount": True}),),
    )


def _work(c, number, *, folder="青瓷系列", title="风筝", tags=None, year="2020", key="cloud", size=14680064):
    iid = upsert_catalog_item(c, canonical_key=number, title=title, number=number)
    c.execute("UPDATE catalog_items SET content_type='cn_selfie', release_date=?,tags_json=?,actors_json=? WHERE id=?",
              (year, json.dumps(tags or ["外景"]), json.dumps(["小岚", "com"]), iid))
    root = "/sample-remote" if key == "cloud" else "/other"
    upsert_catalog_source(c, item_id=iid, library_key=key, provider="local",
                          file_path=f"{root}/{folder}/{number}.mp4",
                          rel_path=f"{folder}/{number}.mp4", file_size=size)
    return iid


def test_stills_pending_follows_only_the_visible_local_job(api):
    client, ctx = api
    with ctx.db.catalog_db() as c:
        _register(c)
        c.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
                  "VALUES('drive','Drive','local','/other','{}','','')")
        iid = _work(c, "FRAME-01", key="drive")
        cloud_id = _work(c, "FRAME-02")
        c.execute("UPDATE catalog_items SET content_type='clip' WHERE id=?", (iid,))
        sources = c.execute("SELECT * FROM catalog_sources ORDER BY id").fetchall()
        row = c.execute("SELECT * FROM catalog_items WHERE id=?", (iid,)).fetchone()
    routes = (f"/api/user/item/{iid}", "/api/v1/catalog/items/FRAME-01")

    def check(pending, count=0):
        for route in routes:
            response = client.get(route)
            assert response.status_code == 200
            detail = response.json()
            assert detail.get("stills_pending", False) is pending
            assert len(detail["stills"]) == count

    check(False)
    with ctx.db.user_db() as c:
        for key, src in zip(("FRAME-01", "FRAME-02"), sources):
            c.execute("INSERT INTO ingest_pipeline_jobs(canonical_key,library_key,file_path,stage,state,"
                      "created_at,updated_at) VALUES(?,?,?,1,'pending','','')",
                      (key, src["library_key"], src["file_path"]))
    check(True)
    assert not client.get(f"/api/user/item/{cloud_id}").json().get("stills_pending")
    with ctx.db.catalog_for_user(1) as c:
        assert not art.stills_pending(c, row, [], 1)
        assert not art.stills_pending(c, row, sources[1:], 1)
        for change in ({"is_online": 0}, {"is_strm": 1}, {"file_path": "/replaced.mp4"}):
            assert not art.stills_pending(c, row, [dict(sources[0], **change)], 1)
    for state, stage, expected in (("failed", 1, False), ("deferred_night", 1, False),
                                   ("running", 2, False), ("running", 1, True)):
        with ctx.db.user_db() as c:
            c.execute("UPDATE ingest_pipeline_jobs SET state=?, stage=? WHERE canonical_key='FRAME-01'",
                      (state, stage))
        check(expected)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id=?",
                  (json.dumps(["/stills/one.webp", "/stills/two.webp"]), iid))
    check(False, 2)
    with ctx.db.user_db() as c:
        c.execute("UPDATE ingest_pipeline_jobs SET state='done', stage=4")
    with ctx.db.catalog_for_user(1) as c:
        # A request started with an empty item before the last job commit.
        assert art.stills_pending(c, row, sources[:1], 1)
    check(False, 2)


def _creator(c, ids, **options):
    aid = c.execute("INSERT INTO actors(canonical_name,creator_kind,profile_source,updated_at) "
                    "VALUES('小岚','cn_selfie','local_parser','')").lastrowid
    c.executemany("INSERT INTO item_actors(item_id, actor_id) VALUES(?,?)", ((i, aid) for i in ids))
    return aid


def _prevent_remote_reads(monkeypatch):
    attempts = []
    for mod, name in ((os, "stat"), (os, "lstat"), (os, "scandir"), (builtins, "open"), (io, "open"),
                      (os, "listdir"), (subprocess, "Popen")):
        original = getattr(mod, name)

        def protect(*args, original=original, kind=name, **kw):
            target = str(args[0] if args else kw.get("path", "")).replace(chr(92), "/")
            if "sample-remote" in target or (kind == "Popen" and "ffmpeg" in target):
                attempts.append(kind)
                raise AssertionError(f"Artwork must not cause remote access via {kind}")
            return original(*args, **kw)
        monkeypatch.setattr(mod, name, protect)
    return attempts


def test_unillustrated_mounted_cards_use_metadata_only(api, monkeypatch):
    client, ctx = api
    with ctx.db.catalog_db() as c:
        _register(c)
        iid = _work(c, "LAND-31")
        c.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id=?", (json.dumps([
            "/sample-remote/still.jpg", "https://unused.invalid/path?signature=outside"]), iid))
        _creator(c, [iid])

    attempts = _prevent_remote_reads(monkeypatch)
    for endpoint in ("/api/user/browse", "/api/v1/catalog/items"):
        response = client.get(endpoint)
        assert response.status_code == 200
        card = response.json()["items"][0]
        assert not card.get("poster") and not card.get("has_poster")
        hint = card["cover_hint"]
        assert hint["title"] == "风筝" and hint["creator"] == "小岚" and hint["cloud"]
        assert hint["group"] == ("青瓷系列" if endpoint.endswith("browse") else "")
        assert "14 MB" in hint["detail"] and "2020" in hint["detail"]
        assert "sample-remote" not in str(hint) and "signature" not in str(hint)
    for endpoint in ("/api/v1/creators", "/api/v1/creators/1"):
        result = client.get(endpoint, params={"creator_kind": "cn_selfie", "owned_only": "true"})
        assert result.status_code == 200
        if "works" in result.json():
            work = result.json()["works"][0]
            assert not work["poster"] and work["cover_hint"]["title"] == "风筝"
    assert not attempts


def test_only_owned_clean_images_already_in_app_storage_can_fill_a_missing_card(api, monkeypatch, tmp_path):
    client, ctx = api
    still = tmp_path / "assets" / "stills" / "blue.jpg"
    still.parent.mkdir(parents=True, exist_ok=True)
    Image.linear_gradient("L").resize((760, 480)).convert("RGB").save(still)
    with ctx.db.catalog_db() as c:
        _register(c)
        iid = _work(c, "LAND-32")
        c.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id=?",
                  (json.dumps(["/sample-remote/not-here.jpg", str(still)]), iid))
    attempts = _prevent_remote_reads(monkeypatch)
    row = client.get("/api/v1/catalog/items").json()["items"][0]
    assert f"/items/{iid}/still/" in row["poster"] and not row["has_poster"]
    assert str(still) not in row["poster"]
    img = client.get(row["poster"])
    assert img.status_code == 200 and Image.open(io.BytesIO(img.content)).size == (760, 480)
    assert not attempts
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET poster_path=? WHERE id=?", (str(still), iid))
    row = client.get("/api/v1/catalog/items").json()["items"][0]
    assert row["poster"] and "/still/" not in row["poster"] and row["has_poster"]
    assert not attempts


def test_no_biography_generated_and_private_works_not_counted(api):
    client, ctx = api
    with ctx.db.catalog_db() as c:
        _register(c)
        a, b = _work(c, "LAND-3"), _work(c, "LAND-4", year="2022")
        hidden = _work(c, "PRIVATE", key="secret", year="2026", title="未公开", tags=["未公开"])
        aid = _creator(c, [a, b, hidden])
    options = dict(owned_only=True, allowed_library_keys={"cloud"})
    board = ctx.creators.list_creators(creator_kind="cn_selfie", **options)["items"][0]
    detail = ctx.creators.get_creator_detail(aid, **options)
    for card in [board, detail["creator"]]:
        assert card["item_count"] == 2 and not card["bio"] and "_library_facts" not in card
        assert card["profile_label"] == "片库记录" and "2 部" in card["display_bio"]
        assert "外景" in card["display_bio"] and "2020–2022" in card["display_bio"]
        assert "2026" not in str(card["display_bio"]) and "未公开" not in str(card)
    assert hidden not in [w["id"] for w in detail["works"]]
    with ctx.db.catalog_db() as c:
        assert not json.loads(c.execute("SELECT bio_json FROM actors WHERE id=?", (aid,)).fetchone()[0] or "{}")
        c.execute("UPDATE actors SET locked_fields_json='[\"bio_json\"]' WHERE id=?", (aid,))
    assert not ctx.creators.get_creator_detail(aid, **options)["creator"]["display_bio"]


def test_labels_reject_paths_addresses_and_private_parameters():
    for value in ["../clip.mp4", "folder/f.mp4", "https://example.invalid/f?key=private",
                  "own?token=private", "www.example.com", "token=private", r"d:\folder\file.mp4"]:
        assert not art.label(value)
    assert art.cover_hint({"content_type": "jav", "title": "保留原卡"}) is None
    assert art.cover_hint({"content_type": "cn", "title": "https://a.invalid/private?q=1"}) is None
    item = {"content_type": "cn_selfie", "title": "绿色", "actors": ["com", "绿茶", "绿茶"]}
    assert art.cover_hint(item)["creator"] == "绿茶"
    assert art.cover_hint(item) == art.cover_hint(item)


def test_ten_thousand_mounted_sources_filter_page_and_creator_without_any_file_io(api, monkeypatch):
    client, ctx = api
    with ctx.db.catalog_db() as c:
        _register(c)
        c.executemany(
            "INSERT INTO catalog_items(id, canonical_key, title, content_type, actors_json, "
            "extrafanart_json, created_at, updated_at) VALUES(?, ?, ?, 'cn_selfie', ?, ?, '', '')",
            ((i, f"local:{i}", f"样本第{i}期", json.dumps(["小岚"]),
              json.dumps([f"/sample-remote/batch/{i}.jpg"])) for i in range(1, 10001)),
        )
        c.executemany(
            "INSERT INTO catalog_sources(item_id, provider, library_key, file_path, rel_path, file_size, "
            "created_at, updated_at) VALUES(?, 'local', 'cloud', ?, ?, ?, '', '')",
            ((i, f"/sample-remote/batch/{i}.mp4", f"batch/{i}.mp4", i*262144) for i in range(1, 10001)),
        )
        aid = _creator(c, range(1, 10001))
    attempts = _prevent_remote_reads(monkeypatch)
    for offset in (0, 4800, 9800):
        page = client.get("/api/v1/catalog/items", params={"library_key": "cloud", "limit": 200, "offset": offset})
        assert page.status_code == 200
        body = page.json()
        assert body["total"] == 10000 and len(body["items"]) == 200
        for item in body["items"]:
            assert not item["poster"] and item["cover_hint"]["cloud"]
            assert item["cover_hint"]["title"] == item["title"]
            assert "/sample-remote" not in str(item["cover_hint"])
    board = client.get("/api/v1/creators", params={"creator_kind": "cn_selfie", "owned_only": "true"})
    assert board.status_code == 200
    card = board.json()["items"][0]
    assert card["profile_label"] == "片库记录"
    detail = client.get(f"/api/v1/creators/{aid}", params={"owned_only": "true"}).json()
    assert card["display_bio"] == detail["creator"]["display_bio"]
    assert len(detail["works"]) == 120 and "10000 部" in card["display_bio"]
    assert attempts == []


def test_unassigned_and_creator_work_cards_use_same_mount_boundaries(api, monkeypatch):
    client, ctx = api
    with ctx.db.catalog_db() as c:
        _register(c)
        loose = _work(c, "POND-01", title="03", folder="雨后")
        linked = _work(c, "POND-02", title="03", folder="潮间带")
        actor = _creator(c, [linked])
        c.execute("UPDATE catalog_items SET actors_json='[]' WHERE id=?", (loose,))
    attempts = _prevent_remote_reads(monkeypatch)
    public = [
        ctx.creators.list_unassigned_items(allowed_library_keys={"cloud"})["items"][0],
        ctx.creators.get_creator_detail(actor, allowed_library_keys={"cloud"})["works"][0],
    ]
    assert all(art["cover_hint"]["cloud"] and art["cover_hint"]["group"] == "" for art in public)
    board = client.get("/api/v1/creators/unassigned").json()["items"]
    page = client.get(f"/api/v1/creators/{actor}").json()["works"]
    assert board[0]["cover_hint"]["group"] == "雨后"
    assert page[0]["cover_hint"]["group"] == "潮间带"
    assert page[0]["cover_hint"]["creator"] == ""
    assert not ctx.creators.list_unassigned_items(allowed_library_keys=set())["items"]
    assert attempts == []


def test_limited_account_sees_only_its_works_even_after_admin_loaded_same_page(api, monkeypatch):
    import secrets

    from test_subscription_inventory import _login

    client, ctx = api
    with ctx.db.catalog_db() as c:
        _register(c)
        a = _work(c, "LAND-3", folder="管理专属")
        b = _work(c, "LAND-4", year="2022")
        loose = _work(c, "LAND-5", folder="散片秘密")
        c.execute("UPDATE catalog_items SET actors_json='[]' WHERE id=?", (loose,))
        hidden = _work(c, "PRIVATE", key="secret", year="2026", title="未公开", tags=["未公开"])
        aid = _creator(c, [a, b, hidden])
    attempts = _prevent_remote_reads(monkeypatch)
    credentials = {"username": "only-cloud", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**credentials, "allowed_library_ids": ["cloud"]}).is_success
    limited = _login(client, credentials)
    detail = f"/api/v1/creators/{aid}"
    board = "/api/v1/creators?creator_kind=cn_selfie&owned_only=true"

    def check_browse(response, *, folded, admin):
        rows = response.json()["items"]
        visible = {a, b, hidden} if admin else {a, b}
        if folded:
            # A collection represents only the works visible to this account.
            assert len(rows) == 2
            groups = {row["collection_kind"]: row for row in rows}
            creator, unfiled = groups["creator"], groups["unfiled"]
            assert creator["collection_id"] == str(aid) and creator["id"] in visible
            assert creator["collection_size"] == len(visible)
            assert unfiled["id"] == loose and unfiled["collection_size"] == 1
        else:
            assert {row["id"] for row in rows} == visible | {loose}
            assert len(rows) == len(visible) + 1
            if admin:
                assert "管理专属" in response.text and "未公开" in response.text
        if admin:
            assert "散片秘密" in response.text
        else:
            assert all(not card["cover_hint"]["group"] for card in rows)

    for url in ("/api/user/browse", "/api/user/browse?series_collapse=1", "/api/v1/catalog/items",
                board, detail, "/api/v1/creators/unassigned"):
        folded = "series_collapse=1" in url
        admin = client.get(url)
        assert admin.is_success
        if url.startswith("/api/user/"):
            check_browse(admin, folded=folded, admin=True)
        for _ in range(2):
            result = client.get(url, headers=limited)
            assert result.is_success
            assert all(label not in result.text for label in ("管理专属", "散片秘密", "未公开", "PRIVATE", "sample-remote"))
            if url.startswith("/api/user/"):
                check_browse(result, folded=folded, admin=False)
            if url in (board, detail):
                assert "2 部" in result.text and "2020–2022" in result.text
        if url.startswith("/api/user/"):
            check_browse(client.get(url), folded=folded, admin=True)
    assert not attempts

def test_creator_serials_are_readable_sorted_and_paged_without_rewriting_the_library(api, monkeypatch):
    client, ctx = api
    with ctx.db.catalog_db() as c:
        _register(c)
        old = "最快更新S級網紅資源-V ({})"
        ids = [_work(c, f"MOON-{i}", title=old.format(i), folder="【example.com】/青瓷系列/V",
                     year="", size=14680064 + i * 1048576) for i in (1, 11, 2, 12, 9)]
        aid = _creator(c, ids)
    attempts = _prevent_remote_reads(monkeypatch)
    def detail(offset):
        return client.get(f"/api/v1/creators/{aid}?owned_only=true&limit=3&offset={offset}").json()
    first, last = detail(0), detail(3)
    assert first["total"] == 5 and first["has_more"] and not last["has_more"]
    assert first["creator"]["item_count"] == 5
    assert "包括" not in first["creator"]["display_bio"]
    works = [*first["works"], *last["works"]]
    assert [w["title"] for w in works] == ["作品 01", "作品 02", "作品 09", "作品 11", "作品 12"]
    assert len({w["id"] for w in works}) == 5
    for work in works:
        assert work["cover_hint"]["group"] == "青瓷系列"
        assert work["cover_hint"]["title"] == work["title"]
        assert "MB" in work["cover_hint"]["detail"]
    browse = client.get("/api/user/browse?stock=owned").json()["items"]
    assert sorted(r["title"] for r in browse) == [w["title"] for w in works]
    assert all(r["cover_hint"]["group"] == "青瓷系列" for r in browse)
    record = client.get(f"/api/user/item/{ids[0]}").json()
    assert record["display_title"] == "作品 01" and record["title"] == old.format(1)
    assert not attempts
    with ctx.db.catalog_db() as c:
        assert {r[0] for r in c.execute("SELECT title FROM catalog_items")} == {old.format(i) for i in (1, 2, 9, 11, 12)}


def test_title_cleanup_is_conservative_and_private(api):
    from server.media.creator_titles import presentation_title as title
    for v in ("V (9)", "(9)", "（9）", "1 (9)", "作品 09", "【example.com】最快更新S級網紅資源-V (9)",
              "mp4_(9)", "tg@ad_channel - V（9）", "【example.com】V (9)_(高清)"):
        assert title(v) == "作品 09"
    assert title("小岚 #3", ["小岚"]) == "作品 03"
    assert title("【example.com】海岸线 (5)") == "海岸线 (5)"
    assert title("雨中 雨中 · 外景") == "雨中 · 外景"
    for v in ("雨中雨中", "第九封信", "良辰 2025", "风筝 (2)", "V字假面", "20261201", "VLOG 10", "1984"):
        assert title(v) == v
    client, ctx = api
    with ctx.db.catalog_db() as c:
        _register(c)
        iid = _work(c, "CLOUD-91", title="V (2)")
        c.execute("UPDATE catalog_items SET locked_fields_json=? WHERE id=?", (json.dumps(["title"]), iid))
        aid = _creator(c, [iid])
    assert client.get(f"/api/v1/creators/{aid}").json()["works"][0]["title"] == "V (2)"
    assert client.get("/api/user/browse").json()["items"][0]["title"] == "V (2)"


def test_picked_frame_is_personal_and_visible_across_creator_pages_without_cloud_reads(api, monkeypatch):
    import base64
    import secrets
    from test_subscription_inventory import _login

    client, ctx = api
    with ctx.db.catalog_db() as c:
        _register(c)
        ids = [_work(c, f"FIELD-{n:02d}") for n in range(16)]
        aid = _creator(c, ids)
        c.execute("UPDATE catalog_items SET title='最快更新S級網紅資源-V (15)' WHERE id=?", (ids[-1],))
        c.execute("UPDATE catalog_items SET updated_at='1999' WHERE id=?", (ids[-1],))
        prior = c.execute("SELECT locked_fields_json FROM catalog_items WHERE id=?", (ids[-1],)).fetchone()[0]
    other = {"username": "second-reader", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**other, "allowed_library_ids": ["cloud"]}).is_success
    limited = _login(client, other)
    attempts = _prevent_remote_reads(monkeypatch)
    board = "/api/v1/creators?creator_kind=cn_selfie&owned_only=true"
    album = f"/api/v1/creators/{aid}?owned_only=true"
    url = "/api/v1/cover/FIELD-15"
    detail = f"/api/user/item/{ids[-1]}"
    assert not client.get(board).json()["items"][0]["preview_images"]
    info = client.get(detail).json()
    assert info["cover_hint"]["cloud"] and not info["poster"]
    plane = io.BytesIO()
    Image.new("RGB", (400, 240), "navy").save(plane, format="JPEG")
    form = dict(selected_frame=True, data="data:image/jpeg;base64," + base64.b64encode(plane.getvalue()).decode())
    assert client.post(url, json=form, headers=limited).status_code == 403
    result = client.post(url, json=form)
    assert result.is_success, result.text[:80]
    assert client.post(url, json=form).status_code == 409
    image_url = result.json()["data"]["url"]
    assert image_url and client.get(image_url).content == plane.getvalue()
    name = image_url.split("?")[0].split("/")[-1]
    v1_detail = "/api/v1/catalog/items/FIELD-15"
    original = client.get(detail).json()
    integrated = client.get(v1_detail).json()
    assert integrated["cover_hint"] == original["cover_hint"]
    assert integrated["poster_path"] == integrated["poster"] and integrated["poster_is_custom"]
    similar = f"/api/user/item/{ids[0]}/similar?limit=24"
    picks = client.get(similar).json()["items"]
    match = next(r for r in picks if r["id"] == ids[-1])
    assert "最快更新" not in match["title"] and "15" in match["title"] and match["cover_hint"]
    for route in (board, album, detail, v1_detail, similar, "/api/user/browse?q=FIELD-15"):
        res = client.get(route)
        assert res.is_success and name in res.text, route
        assert name not in client.get(route, headers=limited).text
    assert name in client.get(album + "&limit=1&offset=0").json()["creator"]["preview_images"][0]
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT locked_fields_json FROM catalog_items WHERE id=?", (ids[-1],)).fetchone()[0] == prior
        second = c.execute("INSERT INTO actors(canonical_name,creator_kind,profile_source,updated_at) "
                           "VALUES('晚空','cn_selfie','local_parser','')").lastrowid
        c.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (ids[-1], second))
    assert name not in client.get(board).text
    assert name in client.get(album).text
    assert client.delete(url).is_success
    assert name not in client.get(album).text
    assert not attempts


def test_home_daily_banners_and_rows_keep_personal_titles_off_mount(api, monkeypatch):
    client, ctx = api
    keys = ["NONSTD-00000009", "NONSTD-00000010", "NONSTD-00000011"]
    names = ["最快更新S級網紅資源-V (9)", "最快更新S級網紅資源-V (10)", "作品原名 (11)"]
    with ctx.db.catalog_db() as c:
        _register(c)
        ids = [_work(c, key, title=name) for key, name in zip(keys, names)]
        c.execute("UPDATE catalog_items SET number=''")
        c.execute("UPDATE catalog_items SET locked_fields_json=? WHERE id=?", ('["title"]', ids[1]))
        c.execute("UPDATE catalog_items SET fanart_path=? WHERE id=?", ("/sample-remote/scene.jpg", ids[2]))
        _creator(c, ids)
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) VALUES(1,?,?,'now')",
                  (keys[2], json.dumps(dict(title="旅途随笔", number="C-083"))))
    # The daily shelf picks one representative per creator. Exercise each
    # title in that position without bypassing grouping or touching the mount.
    order = list(keys)
    monkeypatch.setattr(ctx.search_curate, "build_daily_recommendations",
                        lambda **kw: [dict(canonical_key=key, reason_text='已收录') for key in order])
    attempts = _prevent_remote_reads(monkeypatch)
    daily = []
    for key in keys:
        order[:] = [key, *(k for k in keys if k != key)]
        home = client.get("/api/user/home?fresh=1").json()
        assert [row["canonical_key"] for row in home["daily"]] == [key]
        daily.extend(home["daily"])
    for page in (daily, home["banners"], client.get("/api/user/banners").json()["items"]):
        by_key = {item["canonical_key"]: item for item in page}
        assert [by_key[key]["title"] for key in keys] == ["作品 09", names[1], "旅途随笔"]
        assert by_key[keys[0]]["number"] == "" and by_key[keys[2]]["number"] == "C-083"
        hint = by_key[keys[0]]["cover_hint"]
        assert hint["title"] == "作品 09" and hint["cloud"] and "14 MB" in hint["detail"]
    assert not attempts
    with ctx.db.catalog_db() as c:
        assert [r[0] for r in c.execute("SELECT title FROM catalog_items ORDER BY id")] == names


def test_detail_recommendations_use_viewers_own_labels_and_source_hints(api, monkeypatch):
    import secrets
    from test_subscription_inventory import _login

    client, ctx = api
    keys = ["NONSTD-00000019", "NONSTD-00000020", "NONSTD-00000021"]
    with ctx.db.catalog_db() as c:
        _register(c)
        ids = [_work(c, key, title=f"最快更新S級網紅資源-V ({n})") for n, key in enumerate(keys, 19)]
        _creator(c, ids)
        _work(c, "HIDDEN", key="hidden")
        c.execute("UPDATE catalog_items SET series='同系列',number=''")
        c.execute("UPDATE catalog_items SET locked_fields_json=? WHERE id=?", ('["title"]', ids[2]))
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) VALUES(1,?,?,'now')",
                  (keys[1], json.dumps(dict(title="个人题名", number="C-020"))))
    attempts = _prevent_remote_reads(monkeypatch)
    other = {"username": "other-reader", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**other, "allowed_library_ids": ["cloud"]}).is_success
    limited = _login(client, other)
    for base in (f"/api/user/item/{ids[0]}", f"/api/v1/catalog/items/{keys[0]}"):
        for relation in ("similar", "siblings"):
            path = f"{base}/{relation}"
            private = {r["canonical_key"]: r for r in client.get(path).json()["items"]}
            assert private[keys[1]]["title"] == "个人题名" and private[keys[1]]["number"] == "C-020"
            guest = {r["canonical_key"]: r for r in client.get(path, headers=limited).json()["items"]}
            assert "HIDDEN" not in guest and "个人题名" not in str(guest)
            assert guest[keys[1]]["title"] == "作品 20" and guest[keys[1]]["number"] == ""
            assert "最快更新" in guest[keys[2]]["title"]
            hint = guest[keys[1]]["cover_hint"]
            assert hint["cloud"] and "14 MB" in hint["detail"]
    assert not attempts
