import io
import json
from urllib.parse import parse_qs, urlparse

import pytest
from PIL import Image, ImageDraw

np = pytest.importorskip("numpy")

from server.media import portrait_verify, wardrobe_portrait as wd
from test_wave123_backend import client, login


def test_wardrobe_covers_fall_back_and_drop_empty():
    from server.ai.vision import _wardrobe_with_covers
    entries = [{"cover": "", "stills": [{"portrait_url": "", "url": "/still.jpg"}]},
               {"cover": "", "stills": [{"portrait_url": "", "url": ""}]}]
    assert _wardrobe_with_covers(entries) == [{"cover": "/still.jpg", "stills": entries[0]["stills"]}]


def test_confidence_and_margin():
    ref = np.array([1., 0.])
    peer = np.array([0., 1.])
    assert wd._unique_match(ref, [peer, ref]) == 1
    assert wd._unique_match(ref, [ref, peer]) == 0
    assert wd._unique_match(ref, [peer]) is None
    assert wd._unique_match(ref, [[.35, 1.0]]) is None
    assert wd._unique_match(ref, [ref, [.96, .1]]) is None
    assert wd._unique_match(ref, [ref, [0., 0.]]) is None
    assert wd._unique_match(ref, [ref, [np.nan, 1.]]) is None
    assert np.array_equal(ref, [1., 0.])


def _still():
    image = Image.new("RGB", (900, 600), "blue")
    ImageDraw.Draw(image).rectangle((0, 0, 380, 600), fill="red")
    return image


def _faces(monkeypatch):
    areas = [[57., 45., 236., 230.], [650., 150., 94., 89.]]
    left = np.array([[1., 0.]])
    right = np.array([[0., 1.]])
    monkeypatch.setattr(portrait_verify, "_detect", lambda bgr: areas)

    def features(bgr, faces, assets, **flags):
        assert flags == {"allow_download": False}
        return [left.copy(), right.copy()]

    monkeypatch.setattr(portrait_verify, "extract_face_features", features)
    return left, right


def test_wider_view_for_ambiguous_or_unavailable_references(monkeypatch, tmp_path):
    left, right = _faces(monkeypatch)
    image = _still()
    box = wd.target_box(image, [right], tmp_path)
    assert box[0] > 380 and box[2] >= 744 and box[1] <= 150
    assert wd.target_box(image, [left], tmp_path)[2] <= 650
    assert wd.target_box(image, [[1, 1]], tmp_path) is None
    assert wd.target_box(image, [], tmp_path) is None
    for refs in ([], [[1, 1]]):
        framed = wd.frame(image, refs, tmp_path)
        assert framed.size == (420, 630)
        assert framed.getpixel((210, 0)) == framed.getpixel((210, 629))
        assert wd.VERSION == "wardrobe5"
    monkeypatch.setattr(portrait_verify, "_detect", lambda bgr: [[560., 100., 200., 190.], [650., 150., 94., 89.]])
    assert wd.target_box(image, [right], tmp_path) is None


def test_signed_wardrobe_urls_cannot_be_shared_between_actors_or_unrelated_items(client, monkeypatch):
    admin = login(client, "admin")
    ctx = client.app.state.ctx
    still = ctx.settings.assets_dir / "duo.jpg"
    _still().save(still)
    with ctx.db.catalog_db() as db:
        aids = [db.execute("INSERT INTO actors(canonical_name,updated_at) VALUES(?,'v1')", (n,)).lastrowid
                for n in ("ActorA", "ActorB", "ActorC")]
        mid = db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, "
            "poster_path, fanart_path, extrafanart_json, created_at, updated_at) "
            """VALUES('W-001','W-001','制服与职场','jav','["ActorA","ActorB"]','["制服","OL"]',?,?, '[]','a','b')""",
            (str(still), str(still)),
        ).lastrowid
        db.executemany("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", [(mid, aid) for aid in aids[:2]])
    left, right = _faces(monkeypatch)
    monkeypatch.setattr(wd, "read_features", lambda ref, _: [left if ref.actor_id == aids[0] else right])
    monkeypatch.setattr(ctx.vision, "_kick_actor_wardrobe_bg", lambda *args: None)
    urls = [ctx.vision._wardrobe_url(str(still), mid, wd.reference(ctx.settings.assets_dir, aid, "", "v1"))
            for aid in aids]
    assert urls[0] != urls[1] and "duo.jpg" not in urls[1]
    for i in (1, 0, 1):
        reply = client.get(urls[i])
        assert reply.status_code == 200 and "private" in reply.headers["cache-control"]
        with Image.open(io.BytesIO(reply.content)) as image:
            assert image.size == (420, 630)
            assert image.getpixel((210, 310))[i * 2] > 230
    assert client.get(urls[2]).status_code == 403
    assert client.get(urls[0].replace("actor_id=" + str(aids[0]), "actor_id=" + str(aids[1]))).status_code == 403
    assert client.get("/api/user/vision/portrait", params={
        "src": "unrelated", "actor_id": aids[0], "item_id": mid, "mode": "wardrobe"
    }, headers=admin).status_code == 403
    with ctx.db.catalog_db() as db:
        db.execute("DELETE FROM item_actors WHERE actor_id=?", (aids[1],))
    assert not ctx.vision.build_actor_wardrobe(aids[0], allowed_library_keys=set())["outfits"]
    groups = client.get(f"/api/user/actors/{aids[0]}/wardrobe", headers=admin).json()["outfits"]
    assert groups
    args = parse_qs(urlparse(groups[0]["cover"]).query)
    assert args["mode"] == ["wardrobe"] and args["item_id"] == [str(mid)]
    assert args["actor_id"] == [str(aids[0])] and "box" not in args


def test_reference_does_not_fetch_external_photos_or_models(tmp_path, monkeypatch):
    def ensure(path, **kwargs):
        assert kwargs == {"allow_download": False}
        return None
    monkeypatch.setattr(portrait_verify, "ensure_sface_model", ensure)
    for raw in ("https://example.invalid/face.png", str(tmp_path / ".." / "private.jpg"), "//mount/album.jpg"):
        assert wd.reference(tmp_path, 41, raw, "now").path is None
    local = tmp_path / "avatar.png"
    _still().save(local)
    a = wd.reference(tmp_path, 41, str(local), "yesterday")
    b = wd.reference(tmp_path, 41, str(local), "today")
    assert a.version != b.version
    assert wd.read_features(a, tmp_path) == []


def test_alternates_are_bounded_local_same_film_and_click_matches_cover(client, monkeypatch):
    ctx = client.app.state.ctx
    assets = ctx.settings.assets_dir
    paths = [assets / name for name in ("original.jpg", "alternative.jpg", "elsewhere.jpg")]
    for path in paths:
        _still().save(path)
    ref = wd.Reference(9, assets / "avatar.jpg", "rev")
    options = {("coat", 34): [(3, str(paths[0])), (2, str(paths[1])), (1, "https://example.invalid/other")],
               ("hat", 34): [(9, str(paths[2]))]}
    row = dict(metadata_id=34, portrait_url="old", url="original", is_poster=False)
    groups = [dict(name="coat", stills=[row], cover="old")]
    checked = []
    monkeypatch.setattr(ctx.vision, "_wardrobe_features", lambda r: [1])

    def recognized(path, features, root):
        checked.append(path)
        return path == paths[1]

    monkeypatch.setattr(wd, "matches_file", recognized)
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO actors(id,canonical_name,updated_at) VALUES(9,'Jordan','2026')")
        conn.execute("""INSERT INTO catalog_items(id,canonical_key,number,title,content_type,actors_json,
                     extrafanart_json,created_at,updated_at) VALUES(34,'W-34','W-34','Winter','jav',
                     '["Jordan"]',?,'2026','2026')""", (json.dumps(list(map(str, paths))),))
    monkeypatch.setattr(wd, "reference", lambda *args: ref)
    _still().transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(paths[1])
    ctx.vision._prefer_wardrobe_stills(groups, options, ref)
    assert not checked
    assert groups[0]["cover"] == row["portrait_url"] and wd.source_id(str(paths[1])) in row["portrait_url"]
    assert "wardrobe-full" in row["url"] and wd.source_id(str(paths[2])) not in row["url"]
    q = parse_qs(urlparse(row["portrait_url"]).query)["src"][0]
    assert ctx.vision.wardrobe_image(q, 9, 34)[0] == str(paths[1])
    reply = client.get(row["url"])
    assert reply.status_code == 200 and reply.content == paths[1].read_bytes()
    assert checked == paths[:2]
