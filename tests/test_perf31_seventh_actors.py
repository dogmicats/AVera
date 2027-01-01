"""Synthetic actor pages with live authorization, replacement and rejection checks."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading

from PIL import Image, ImageDraw

from server.domains import discovery
from server.media import live_portrait, scene_art
from test_scene_art import seed
from test_subscription_inventory import api


def test_motion_priority_and_live_lookup_share_names_not_size(tmp_path, monkeypatch):
    folder = live_portrait.live_cover_dir(tmp_path)
    folder.mkdir()
    for i in range(1, 601):
        (folder / f"item_{i}_v2.webp").write_bytes(b"x")
    selected = folder / "item_318_v2.webp"
    calls = []
    scan = os.scandir

    def counted(root):
        calls.append(root)
        return scan(root)

    monkeypatch.setattr(os, "scandir", counted)
    assert scene_art.motion_works(tmp_path) == list(range(1, 601))
    assert live_portrait.get_live_cover_path(tmp_path, 318) is None
    selected.write_bytes(b"x" * 4097)
    assert live_portrait.get_live_cover_path(tmp_path, 318) == selected
    selected.write_bytes(b"x" * 4096)
    assert not scene_art.actor_motion(tmp_path, 318, lambda url: url)
    assert calls == [folder]


def test_actor_wall_pair_preserves_order_and_does_not_overread(api, tmp_path, monkeypatch):
    client, ctx = api
    iid, aid = seed(ctx, tmp_path)
    directory = ctx.settings.assets_dir / "stills"
    refs = []
    for i in range(4):
        image = Image.new("RGB", (520, 300), "blue")
        if i:
            ImageDraw.Draw(image).rectangle((i * 50, 0, 519, 299), fill="yellow")
        path = directory / f"{i}.bmp"
        image.save(path)
        refs.append(str(path))
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id=?", (json.dumps(refs), iid))
    monkeypatch.setattr(discovery.random, "shuffle", lambda rows: None)
    inspect = scene_art.still_art
    calls = []

    def counted(context, raw, roots):
        calls.append(raw)
        return inspect(context, raw, roots)

    monkeypatch.setattr(scene_art, "still_art", counted)
    route = f"/api/user/actors/{aid}/stills?limit=2"
    first = client.get(route).raise_for_status().json()["items"]
    assert len(first) == 2 and sorted(calls) == refs[:3]
    assert all(scene_art.still_id(ref) in item["url"] for ref, item in zip(refs[1:], first))
    assert client.get(first[0]["url"]).status_code == 200
    before = Path(refs[1]).stat()
    tmp = directory / "replacement.bmp"
    tmp.write_bytes(Path(refs[0]).read_bytes())
    os.utime(tmp, ns=(before.st_atime_ns, before.st_mtime_ns))
    tmp.replace(refs[1])
    assert client.get(first[0]["url"]).status_code == 404
    second = client.get(route).raise_for_status().json()["items"]
    assert len(second) == 2
    assert all(scene_art.still_id(ref) in item["url"] for ref, item in zip(refs[2:], second))
    assert ctx.discovery.get_actor_stills(aid, ctx=ctx, allowed_library_keys=set())["items"] == []


def test_directory_reuse_keeps_photo_replacements_and_new_members(api, tmp_path, monkeypatch):
    client, ctx = api
    _, aid = seed(ctx, tmp_path)
    folder = ctx.discovery.photos_dir / "Test" / "gravure"
    folder.mkdir(parents=True)
    photo = folder / "local.png"
    Image.new("RGB", (336, 448), "blue").save(photo)
    monkeypatch.setenv("ACTOR_PHOTOS_DIR", str(tmp_path / "none"))
    scan, calls = os.scandir, []

    def counted(path):
        if path == folder:
            calls.append(path)
        return scan(path)

    monkeypatch.setattr(os, "scandir", counted)
    route = f"/api/user/actors/{aid}"
    detail = client.get(route).raise_for_status().json()
    assert detail["photos"][0]["width"] == 336
    gallery = client.get(route + "/gallery").raise_for_status().json()
    assert gallery["photos"] == detail["photos"]
    assert calls == [folder]
    Image.new("RGB", (432, 448), "green").save(photo)
    assert client.get(route).json()["photos"][0]["width"] == 432
    other = folder / "second.png"
    Image.new("RGB", (792, 448), "red").save(other)
    assert {p["width"] for p in client.get(route).json()["photos"]} == {432, 792}
    photo.unlink()
    assert [p["width"] for p in client.get(route).json()["photos"]] == [792]


def test_two_consumers_share_each_cold_photo_version(tmp_path, monkeypatch):
    path = tmp_path / "cold.png"
    Image.new("RGB", (320, 450), "blue").save(path)
    started, joined, release = threading.Event(), threading.Event(), threading.Event()
    real, calls = discovery._calc_photo_fp_bytes, []
    lookup = discovery._photo_fingerprints.get_or_create

    def observe(*args, **kwargs):
        if started.is_set():
            joined.set()
        return lookup(*args, **kwargs)

    def hold(data):
        calls.append(len(data))
        started.set()
        assert release.wait(5)
        return real(data)

    monkeypatch.setattr(discovery, "_calc_photo_fp_bytes", hold)
    monkeypatch.setattr(discovery._photo_fingerprints, "get_or_create", observe)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(discovery._photo_fp, path)
        assert started.wait(5)
        second = pool.submit(discovery._photo_fp, path)
        assert joined.wait(5)
        release.set()
        assert first.result() == second.result()
    assert len(calls) == 1


def test_filtered_actors_publish_only_the_selected_page(api, monkeypatch):
    client, ctx = api
    with ctx.db.catalog_db() as db:
        db.executemany("INSERT INTO actors(canonical_name,avatar_path,updated_at) VALUES(?,?,'t')",
                       ((f"Sample {i:04}", f"/api/user/photo/test{i}.png") for i in range(1200)))
    publish, calls = ctx.discovery.image_url_fn, []

    def counted(raw):
        calls.append(raw)
        return publish(raw)

    monkeypatch.setattr(ctx.discovery, "image_url_fn", counted)
    page = client.get("/api/user/actors?has_image=true&offset=120&limit=30").raise_for_status().json()
    assert page["total"] == 1200 and len(page["items"]) == len(calls) == 30
    assert all(card["avatar"] for card in page["items"])
    assert ctx.discovery.list_actors(has_image=False)["total"] == 0
    assert len(calls) == 30
