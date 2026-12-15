"""Creator files, directory projections and attributable pictures share the same identity."""
import hashlib
import html
from io import BytesIO
import json

from PIL import Image
import pytest

from server.domains import creator_visuals as pictures
from server.domains.creator_profiles import Directory, display_bio
from server.domains.creators import (CreatorMatchIndex, discover_popular_creators,
                                     ensure_discovered_creator_in_catalog, ingest_creator_trends,
                                     load_cn_creators_seed, match_creators_for_path)
from test_cn_western_metadata_engine import _library, engine
from test_subscription_inventory import _catalog, _source, api


def board(db, **overrides):
    data = dict(canonical_name="HarborStation", display_name="海港站", handles=["@harborStation_8"],
                aliases=["海港站"], platform="周刊", kind="cn_selfie", style_tags=["旅行", "日记"],
                signature_works=["海边纪行"], bio="在港口记录日常。")
    result = ingest_creator_trends(db, [{**data, **overrides}], source_name="样例周榜", source_plugin="fixture")
    assert result["ingested"] == 1
    return {**data, **overrides}


def test_folder_handle_outweighs_prefix_after_bootstrap_reparse_and_scan(engine, tmp_path):
    db, provider, service = engine
    board(db)
    root = tmp_path / "media"
    _library(db, root, "cn_selfie")
    f = root / "[Travel] @harborStation_8 城市漫步.mp4"
    f.write_bytes(b"test video 01")
    assert provider.scan_library("library", root)["scanned"] == 1

    def check():
        with db.catalog_db() as c:
            names = [r[0] for r in c.execute("SELECT a.canonical_name FROM actors a JOIN item_actors ia ON ia.actor_id=a.id")]
            assert names == ["HarborStation"]
            assert not c.execute("SELECT 1 FROM actors WHERE canonical_name='Travel'").fetchone()
            assert json.loads(c.execute("SELECT actors_json FROM catalog_items").fetchone()[0]) == names

    check()
    service.creators.bootstrap_creators()
    service.reparse_non_jav_catalog()
    provider.scan_library("library", root)
    check()
    with db.catalog_db() as c:
        c.execute("DELETE FROM item_actors")
        c.execute("UPDATE catalog_items SET actors_json='[]'")
    service.reparse_non_jav_catalog()
    check()


def test_credits_on_disk_and_locked_empty_cast_win(engine, tmp_path):
    db, provider, service = engine
    board(db)
    root = tmp_path / "media"
    _library(db, root, "cn_selfie")
    f = root / "[Travel] @harborStation_8 城市漫步.mp4"
    f.write_bytes(b"video 2")
    f.with_suffix(".nfo").write_text("<movie><title>城市</title><actor><name>作者甲</name></actor></movie>", encoding="utf-8")
    provider.scan_library("library", root)
    service.creators.bootstrap_creators()
    service.reparse_non_jav_catalog()
    with db.catalog_db() as c:
        assert json.loads(c.execute("SELECT actors_json FROM catalog_items").fetchone()[0]) == ["作者甲"]
        assert not c.execute("SELECT 1 FROM actors WHERE canonical_name='HarborStation'").fetchone()
        c.execute("UPDATE catalog_items SET actors_json='[]',locked_fields_json=?", (json.dumps(["actors"]),))
        c.execute("DELETE FROM item_actors")
    f.with_suffix(".nfo").unlink()
    provider.scan_library("library", root)
    service.reparse_non_jav_catalog()
    with db.catalog_db() as c:
        assert c.execute("SELECT actors_json FROM catalog_items").fetchone()[0] == "[]"
        assert not c.execute("SELECT 1 FROM item_actors").fetchone()


def test_alias_collisions_disabled_and_blocked_do_not_claim(engine):
    db, _, _ = engine
    board(db)
    board(db, canonical_name="OtherStation", handles=["@otherHarbor"])
    directory = Directory.read(db)
    with pytest.raises(ValueError, match="多位"):
        ensure_discovered_creator_in_catalog(db, {"canonical_name": "海港站"})
    with db.catalog_db() as c:
        def match(text):
            return match_creators_for_path(c, text, claim_seeds=True, directory=directory,
                                           creator_index=CreatorMatchIndex(c))
        assert not match("海港站/01.mp4")
        assert not match("NotHarborStationX.mp4")
        assert match("@harborStation_8.mp4") == ["HarborStation"]
        c.execute("UPDATE actors SET auto_match_enabled=0")
        assert not match("@harborStation_8.mp4")
        c.execute("INSERT INTO creator_blocklist(token_norm,created_at) VALUES('otherharbor','')")
        assert not match("OtherStation.mp4")
        assert c.execute("SELECT COUNT(*) FROM actors").fetchone()[0] == 1


def test_list_and_detail_project_only_owned_visible_works_and_protect_edits(api):
    client, ctx = api
    profile = board(ctx.db)
    aid = ensure_discovered_creator_in_catalog(ctx.db, profile)
    root = "/api/v1/creators"
    params = {"creator_kind": "cn_selfie", "owned_only": True}
    assert client.get(root, params=params).json()["total"] == 0
    assert client.get(root + f"/{aid}", params=params).status_code == 404
    first = _catalog(ctx, "SHIP-001")
    second = _catalog(ctx, "SHIP-002")
    _source(ctx, first, "boat")
    with ctx.db.catalog_db() as c:
        c.executemany("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", [(first, aid), (second, aid)])
        c.execute("UPDATE actors SET platform='',bio_json='{}',tags_json='[]',creator_kind='onlyfans' WHERE id=?", (aid,))
    for url in (root, root + f"/{aid}"):
        data = client.get(url, params=params).json()
        card = data["items"][0] if url == root else data["creator"]
        assert card["name"] == "HarborStation" and card["item_count"] == 1
        assert card["style_tags"] == ["旅行", "日记"] and card["signature_works"] == ["海边纪行"]
        assert card["profile_label"] == "样例周榜" and card["display_platform"] == "周刊"
        assert card["display_bio"] == "在港口记录日常。" and card["bio"] == ""
        assert card["platform"] == "" and card["tags"] == []
    assert not ctx.creators.list_creators(owned_only=True, allowed_library_keys={"another"})["items"]
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE actors SET locked_fields_json=?,tags_json=?,bio_json=? WHERE id=?",
                  (json.dumps(["bio", "tags", "platform"]), json.dumps(["本人编辑"]), json.dumps({"bio": "保留手记"}), aid))
    card = client.get(root, params=params).json()["items"][0]
    assert card["style_tags"] == ["本人编辑"] and card["display_platform"] == "" and card["display_bio"] == "保留手记"
    with ctx.db.catalog_db() as c:
        gid = c.execute("INSERT INTO smart_groups(group_key,name,visibility_mode,created_at,updated_at) "
                        "VALUES('private','mine','private','','')").lastrowid
        c.execute("INSERT INTO group_members(group_id,item_id) VALUES(?,?)", (gid, first))
    assert client.get(root, params=params).json()["total"] == 0
    assert client.get(root + f"/{aid}", params=params).status_code == 404
    assert not discover_popular_creators(ctx.db, q="HarborStation", scope="owned")["items"]


def test_never_reuse_same_name_jav_actor_or_mismatched_handle(api):
    _, ctx = api
    p = board(ctx.db)
    with ctx.db.catalog_db() as c:
        c.execute("INSERT INTO actors(canonical_name,creator_kind,updated_at) VALUES('HarborStation','jav_actor','')")
    with pytest.raises(ValueError, match="同名"):
        ensure_discovered_creator_in_catalog(ctx.db, p)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE actors SET creator_kind='cn_selfie',social_handle='@other'")
    assert not ctx.creators.list_creators()["items"][0]["profile_label"]
    with pytest.raises(ValueError, match="同名"):
        ensure_discovered_creator_in_catalog(ctx.db, p)


def _results(*options):
    def tag(i, caption, domain, origin):
        data = dict(murl=f"https://{domain}/photo-{i}.png", t=caption, purl=f"https://{origin}/post")
        return '<a class="iusc" m="' + html.escape(json.dumps(data)) + '"></a>'
    return ("<body>HarborStation" + "".join(tag(i, *args) for i, args in enumerate(options)) + "</body>").encode()


def test_same_card_caption_required_and_known_second_subject_rejected(api):
    _, ctx = api
    board(ctx.db)
    board(ctx.db, canonical_name="OtherStation", handles=["@otherHarbor"], aliases=["邻站"])
    with ctx.db.user_db() as c:
        row = c.execute("SELECT * FROM creator_discover_entries WHERE canonical_key='harborstation'").fetchone()
    data = _results(*[(v, "photo.test", "example.test") for v in [
        "other", "OtherHarbor", "xHarborStation", "HarborStation / OtherStation",
        "HarborStation 合影", "<b>HarborStation</b> 系列", "@harborStation_8",
    ]], ("HarborStation", "i.pinimg.com", "example.test"), ("HarborStation", "photo.test", "pinterest.com"))
    assert pictures._attributed_candidates(data, row, Directory.read(ctx.db)) == [
        "https://photo.test/photo-5.png", "https://photo.test/photo-6.png"]
    assert not pictures._attributed_candidates(b'<a m="null">HarborStation</a>', row, Directory.read(ctx.db))


def test_new_picture_is_scoped_and_failed_refresh_preserves_previous_reference(api, monkeypatch):
    _, ctx = api
    board(ctx.db)
    service = ctx.creator_visuals
    owner = "harborstation"
    with ctx.db.user_db() as c:
        legacy = service.asset_url("a" * 24 + ".webp")
        c.execute("UPDATE creator_discover_entries SET avatar_url=?,preview_images_json=? WHERE canonical_key=?",
                  (legacy, json.dumps([legacy]), owner))

    def get():
        with ctx.db.user_db() as c:
            return c.execute("SELECT avatar_url FROM creator_discover_entries WHERE canonical_key=?", (owner,)).fetchone()[0]

    monkeypatch.setattr(service, "_bing_candidates", lambda row: [])
    assert not service.fetch_visuals_for_entry(owner)["ok"]
    assert get() == legacy and not pictures.qualified_image(legacy, owner)
    row = discover_popular_creators(ctx.db, q=owner)["items"][0]
    assert not row["avatar_url"] and not row["preview_images"]
    image = BytesIO()
    Image.new("RGB", (280, 280), "green").save(image, "PNG")
    monkeypatch.setattr(service, "_fetch", lambda *a: (200, {"content-type": "image/png"}, image.getvalue()))
    monkeypatch.setattr(pictures.vision, "_detect_person_and_garment", lambda _: ("", 0.7, {"face_detected": True}))
    monkeypatch.setattr(pictures, "_single_face", lambda _: False)
    monkeypatch.setattr(service, "_bing_candidates", lambda _: pytest.fail("unexpected fallback to uncredited photos"))
    assert not service.fetch_visuals_for_entry(owner, plugin_avatar="https://photo.test/a.png")["ok"]
    assert get() == legacy
    monkeypatch.setattr(pictures, "_single_face", lambda _: True)
    result = service.fetch_visuals_for_entry(owner, plugin_avatar="https://photo.test/a.png")
    assert result["ok"] and pictures.qualified_image(get(), owner)
    assert not pictures.qualified_image(get(), "not-me") and not pictures.qualified_image(get(), "")
    assert service.cached_path(get()).is_file()
    assert discover_popular_creators(ctx.db, q=owner)["items"][0]["preview_images"] == [get()]
    assert not service._pending_files and not [f for f in service.cache_dir.iterdir() if f.suffix != ".webp"]


def test_new_profile_during_refresh_does_not_inherit_stale_results(api, monkeypatch):
    _, ctx = api
    board(ctx.db)

    def changed(*args, **kwargs):
        with ctx.db.user_db() as c:
            c.execute("UPDATE creator_discover_entries SET handles_json='[]' WHERE canonical_key='harborstation'")
        return pictures.ASSET_PREFIX + "c3" + "a" * 36 + ".webp", 0.9

    monkeypatch.setattr(ctx.creator_visuals, "_cache_candidate", changed)
    assert not ctx.creator_visuals.fetch_visuals_for_entry("harborstation", plugin_avatar="https://x.test/i.png")["ok"]
    with ctx.db.user_db() as c:
        assert not c.execute("SELECT avatar_url FROM creator_discover_entries WHERE canonical_key='harborstation'").fetchone()[0]


def test_editorial_copy_is_display_only_and_sensitive_to_exact_old_text(monkeypatch):
    seed = load_cn_creators_seed()[0]
    title = seed["canonical_name"]
    old = "只用于测试的旧文案"
    monkeypatch.setitem(seed, "previous_bio_sha256", hashlib.sha256(old.encode()).hexdigest())
    assert display_bio(title, old) == seed["bio"]
    assert display_bio(title, old + " 手写") == old + " 手写"
    assert display_bio("未署名", old) == old
    for p in load_cn_creators_seed():
        assert len(p["previous_bio_sha256"]) == 64 and p["bio"].strip()
        assert not any(s in p["bio"] for s in ("建议从", "重点看", "不妨从", "入门推荐"))


def test_studio_requires_provider_photo_and_does_not_retry_generic_search(api, monkeypatch):
    _, ctx = api
    board(ctx.db, kind="cn_studio")
    service = ctx.creator_visuals
    monkeypatch.setattr(service, "_bing_candidates", lambda *_: pytest.fail("unattributed studio search"))
    assert service.schedule_warmup(["harborstation"]) == 0
    assert not service.fetch_visuals_for_entry("harborstation")["ok"]
    image = BytesIO()
    Image.new("RGB", (280, 300), "green").save(image, "PNG")
    monkeypatch.setattr(service, "_fetch", lambda *a: (200, {"content-type": "image/png"}, image.getvalue()))
    assert service.fetch_visuals_for_entry("harborstation", plugin_avatar="https://photo.test/cover.png")["ok"]
