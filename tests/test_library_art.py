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
    Image.effect_noise((760, 480), 64).convert("RGB").save(still)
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
    for url in ("/api/user/browse", "/api/user/browse?series_collapse=1", "/api/v1/catalog/items",
                board, detail, "/api/v1/creators/unassigned"):
        admin = client.get(url)
        assert admin.is_success
        if url.startswith("/api/user/"):
            assert "管理专属" in admin.text and "未公开" in admin.text
        for _ in range(2):
            result = client.get(url, headers=limited)
            assert result.is_success
            assert all(label not in result.text for label in ("管理专属", "散片秘密", "未公开", "PRIVATE", "sample-remote"))
            if url.startswith("/api/user/"):
                assert len(result.json()["items"]) == 3
                assert all(not card["cover_hint"]["group"] for card in result.json()["items"])
            if url in (board, detail):
                assert "2 部" in result.text and "2020–2022" in result.text
        if url.startswith("/api/user/"):
            assert "管理专属" in client.get(url).text
    assert not attempts
