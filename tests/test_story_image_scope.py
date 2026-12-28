"""Story art must follow the reader's actual, currently visible local edition."""
import hashlib
import io
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PIL import Image
import pytest

from server.ai.chapter_scope import bind_chapter
from server.ai.subtitle_access import _catalog
from server.media import ffmpeg_guard, live_portrait, story_art
from server.providers.base import upsert_catalog_source
from test_illustrated_export import _embedded, _photo
from test_multi_user_rbac import _seed_two_libraries
from test_story_editions import seed
from test_wave123_backend import client, login, viewer


def _pair(c, tmp, monkeypatch):
    admin = login(c, "admin")
    ids = _seed_two_libraries(tmp, c, admin)
    reader = viewer(c, admin)
    ctx = c.app.state.ctx
    mid = ids["alpha_item_id"]
    seed(ctx, "ALPHA-001")
    blue = tmp / "media_beta" / "other-edition.mp4"
    blue.write_bytes(b"second synthetic local source" * 90)
    with ctx.db.catalog_db() as db:
        sid = upsert_catalog_source(db, item_id=mid, provider="local", library_key="lib-beta",
                                    file_path=str(blue), file_size=blue.stat().st_size, duration_sec=100)
        db.execute("UPDATE catalog_items SET poster_path='',fanart_path='',extrafanart_json='[]' WHERE id=?", (mid,))
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET allowed_library_ids_json=? WHERE username='viewer'",
                   (json.dumps([ids['lib_alpha_id']]),))
    c.cookies.clear()
    calls = []

    def render(cmd, **kw):
        src = Path(cmd[cmd.index("-i") + 1])
        assert src.resolve().is_relative_to(tmp)
        calls.append(src.name)
        _photo(Path(cmd[-1]), "blue" if src == blue else "red")

    monkeypatch.setattr(ffmpeg_guard, "run_ffmpeg_guarded", render)
    from server.media import scene_art
    monkeypatch.setattr(scene_art, "run_ffmpeg_guarded", render)
    return ctx, mid, admin, reader, calls, sid


def _get(c, mid, headers):
    book = c.get(f"/api/user/story/{mid}?read_only=1&style=ultimate", headers=headers)
    assert book.is_success and book.json()["ok"]
    return book.json()["pages"][0]


def _first(c, url):
    reply = c.get(url)
    assert reply.status_code == 200, reply.status_code
    with Image.open(io.BytesIO(reply.content)) as image:
        rgb = image.convert("RGB").getpixel((12, 12))
        return rgb.index(max(rgb))


def test_restricted_reader_art_and_export_follow_the_permitted_cut(client, tmp_path, monkeypatch):
    ctx, mid, admin, reader, calls, sid = _pair(client, tmp_path, monkeypatch)
    ctx.media_exp.set_stream_choice("ALPHA-001", f"f{sid}", user_id=1)
    first = _get(client, mid, admin)
    assert _first(client, first["frames"][0]) == 2
    mine = _get(client, mid, reader)
    assert _first(client, mine["frames"][0]) == 0
    assert calls == ["other-edition.mp4", "ALPHA-001.mp4"]
    assert _first(client, mine["thumb"]) == 0 and len(calls) == 2
    assert "no-store" in client.get(mine["frames"][0]).headers["cache-control"]
    out = client.get(f"/api/user/story/{mid}/export?format=html&illustrated=1", headers=reader)
    assert out.status_code == 200 and set(_embedded(out.text)) == {0}
    # Revoke access after the image was loaded. A cached route is still a read.
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
    assert client.get(mine["frames"][0]).status_code in {403, 404}
    assert client.get(mine["thumb"]).status_code in {403, 404}


def test_changed_edition_invalidates_book_and_unbound_legacy_cache(client, tmp_path, monkeypatch):
    ctx, mid, admin, reader, calls, sid = _pair(client, tmp_path, monkeypatch)
    old = ctx.media_exp.frames_dir / "chapters" / str(mid)
    old.mkdir(parents=True, exist_ok=True)
    unbound = old / "c1_s0_12000.jpg"
    _photo(unbound, "blue")
    start = _get(client, mid, reader)
    assert _first(client, start["frames"][0]) == 0
    assert calls == ["ALPHA-001.mp4"]
    original = tmp_path / "media_alpha" / "ALPHA-001.mp4"
    original.write_bytes(b"updated synthetic local cut")
    new = _get(client, mid, reader)
    assert start["frames"] != new["frames"]
    assert client.get(start["frames"][0]).status_code in {403, 404, 409}
    assert _first(client, new["frames"][0]) == 0
    assert len(calls) == 2 and unbound.is_file()


def test_mixed_source_overlap_is_never_read_as_local(client, tmp_path, monkeypatch):
    ctx, mid, _, reader, calls, _ = _pair(client, tmp_path, monkeypatch)
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
                   "VALUES('overlap','external','local',?,?,'2026','2026')",
                   (str(tmp_path / "media_alpha"), '{"is_cloud_mount":true}'))
    def guard(path):
        if str(path).endswith(".mp4"):
            pytest.fail("remote or unauthorized source probed")
        return original(path)
    original = Path.is_file
    monkeypatch.setattr(Path, "is_file", guard)
    page = _get(client, mid, reader)
    assert "clip" not in page
    if page["frames"]:
        assert client.get(page["frames"][0]).status_code == 404
    assert not calls


def test_reader_motion_edition_and_current_permission_checked_before_hits(client, tmp_path, monkeypatch):
    ctx, mid, admin, reader, calls, sid = _pair(client, tmp_path, monkeypatch)
    ctx.media_exp.set_stream_choice("ALPHA-001", str(sid), user_id=1)
    monkeypatch.setattr(live_portrait, "is_heavy_ffmpeg_busy", lambda: False)

    def encode(source, dest, **kwargs):
        calls.append(source.name)
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes((b"B" if source.name == "other-edition.mp4" else b"A") * 5000)
        return True, 5000, ""

    def clip(headers):
        pages = client.get(f"/api/user/story/{mid}?read_only=1", headers=headers).json()["pages"]
        return next(pg["clip"] for pg in pages if pg.get("clip"))

    monkeypatch.setattr(live_portrait, "_encode_webp_atomic", encode)
    # The original two-cut book alone cannot establish any chapter timestamps.
    for headers in (admin, reader):
        book = client.get(f"/api/user/story/{mid}?read_only=1", headers=headers).json()
        assert book["warning"] and book["pages"]
        for page in book["pages"]:
            assert not page.get("clip") and not page.get("frame_clips") and not page.get("clip_ms")
        old = f"/api/user/story/{mid}/clip/1?t=1000"
        assert client.get(old, headers=headers).status_code == client.head(old, headers=headers).status_code == 404
    assert not calls

    # Bind each edition to its own local subtitle before requesting authorized motion.
    key = "ALPHA-001"
    chapters = [{"start_ms": 2000, "quote_ms": 3000, "quote_text": "请收好。"},
                {"start_ms": 64000, "quote_ms": 66000, "quote_text": "请收好。"}]
    sources, count = _catalog(ctx.db, key, None)
    assert count == 2
    with ctx.db.catalog_db() as catalog:
        videos = dict(catalog.execute("SELECT id,file_path FROM catalog_sources WHERE item_id=?", (mid,)))
    with ctx.db.user_db() as db:
        for source, (lib, tag) in sources.items():
            video = Path(videos[source])
            assert video.resolve().is_relative_to(tmp_path.resolve())
            sidecar = video.with_suffix(".srt")
            # Both cuts have the same two lines but different cue durations.
            end = "04" if source == sid else "05"
            sidecar.write_text(f"1\n00:00:03,000 --> 00:00:{end},000\n请收好。\n\n"
                               "2\n00:01:06,000 --> 00:01:07,000\n请收好。\n", encoding="utf8")
            digest = hashlib.sha256(sidecar.read_bytes()).hexdigest()
            db.execute("INSERT INTO media_chapters(canonical_key,prompt_ver,subtitle_sha256,chapters_json,updated_at) "
                       "VALUES (?,1,?,?,?)", (key, digest, json.dumps(chapters), "today"))
            bind_chapter(db, key, digest, 1, (digest[:24], (source, lib, tag)))

    theirs = clip(admin)
    assert client.get(theirs).content == b"B" * 5000
    assert client.get(theirs, headers=reader).status_code == 403
    mine = clip(reader)
    assert client.get(mine).content == b"A" * 5000
    assert "no-store" in client.head(mine).headers["cache-control"]
    assert client.get(mine).content == b"A" * 5000
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET is_disabled=1 WHERE username='viewer'")
    assert client.head(mine).status_code == client.get(mine).status_code == 403
    assert calls == ["other-edition.mp4", "ALPHA-001.mp4"]


def test_rights_removed_during_snap_or_export(client, tmp_path, monkeypatch):
    ctx, mid, _, reader, calls, _ = _pair(client, tmp_path, monkeypatch)
    from server.media import scene_art

    def revoke():
        with ctx.db.user_db() as db:
            db.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")

    render = scene_art.run_ffmpeg_guarded
    def change(*args, **kwargs):
        render(*args, **kwargs)
        revoke()

    monkeypatch.setattr(scene_art, "run_ffmpeg_guarded", change)
    start = _get(client, mid, reader)
    assert client.get(start["frames"][1]).status_code == 403
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET allowed_library_ids_json=? WHERE username='viewer'", ('["lib-alpha"]',))
    collect = story_art.collect
    def switch(*args, **kwargs):
        images = collect(*args, **kwargs)
        revoke()
        return images

    monkeypatch.setattr(scene_art, "run_ffmpeg_guarded", render)
    monkeypatch.setattr(story_art, "collect", switch)
    doc = client.get(f"/api/user/story/{mid}/export?format=html&illustrated=1", headers=reader)
    assert doc.status_code == 403 and "data:image" not in doc.text
    assert set(calls) == {"ALPHA-001.mp4"}


def test_unavailable_choice_never_borrows_other_version_or_hidden_sidecar(client, tmp_path, monkeypatch):
    ctx, mid, admin, reader, calls, sid = _pair(client, tmp_path, monkeypatch)
    admin_page = _get(client, mid, admin)
    assert _first(client, admin_page["frames"][0]) == 0
    ctx.media_exp.set_stream_choice("ALPHA-001", f"f{sid}", user_id=1)
    assert client.get(admin_page["frames"][0]).status_code == 409
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (sid,))
    offline = _get(client, mid, admin)
    assert not offline.get("clip") and client.get(offline["frames"][0]).status_code == 404
    hidden = tmp_path / "media_beta" / "hidden.jpg"
    _photo(hidden, "blue")
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET is_online=0 WHERE item_id=?", (mid,))
        db.execute("UPDATE catalog_items SET fanart_path=? WHERE id=?", (str(hidden), mid))
    page = _get(client, mid, reader)
    assert {int(parse_qs(urlsplit(u).query)["t"][0]) for u in page["frames"]} == {2000}
    assert client.get(page["frames"][0]).status_code == 404
    assert client.get(f"/api/user/story/{mid}/export?format=html&illustrated=1", headers=reader).status_code == 422
    assert client.get(f"/api/user/story/{mid}/export?format=txt", headers=reader).status_code == 200
    assert calls == ["ALPHA-001.mp4"]


def test_no_authority_from_unsigned_reader_id_or_legacy_links(client, tmp_path, monkeypatch):
    ctx, mid, admin, reader, calls, sid = _pair(client, tmp_path, monkeypatch)
    ctx.media_exp.set_stream_choice("ALPHA-001", f"f{sid}", user_id=1)
    path = f"/api/user/chapters/{mid}/frame/1?slot=0&t=12000"
    assert client.get(ctx.public_image_url(path)).status_code == 403
    assert client.get(path + "&reader=1").status_code == 401
    assert client.get(path + "&reader=1", headers=reader).status_code == 200
    assert calls == ["ALPHA-001.mp4"]
    page = _get(client, mid, admin)
    assert client.get(page["frames"][0], headers=reader).status_code == 403


def test_zero_and_bad_timestamps_stay_in_their_own_chapter():
    assert story_art.chapter_range({"start_ms": 0, "quote_ms": 42000, "end_ms": 50000}) == (0, 50000)
    for times in ([-1, 200, 301], [300, 400, 800], [440, 411, 550], ["", [], {}]):
        assert story_art.frame_slots({"frame_times": times}, 250, 800) == (250, 250, 250)
    assert story_art.frame_slots({}, 250, 0) == (250, 250, 250)
    assert story_art.frame_slots({"frame_times": [0, 500, 750]}, 0, 800) == (0, 500, 750)


def test_concurrent_readers_do_not_share_a_temporary_frame(client, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from server.media import scene_art

    ctx, mid, admin, reader, calls, sid = _pair(client, tmp_path, monkeypatch)
    ctx.media_exp.set_stream_choice("ALPHA-001", f"f{sid}", user_id=1)
    a, b = (_get(client, mid, who)["frames"][1] for who in (admin, reader))
    gate, temps = Barrier(2), []
    render = scene_art.run_ffmpeg_guarded

    def together(cmd, **kwargs):
        temps.append(Path(cmd[-1]))
        render(cmd, **kwargs)
        gate.wait(timeout=8)

    monkeypatch.setattr(scene_art, "run_ffmpeg_guarded", together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda url: _first(client, url), (a, b))) == [2, 0]
    assert len(set(temps)) == 2 and all(not p.exists() for p in temps)
    assert _first(client, a) == 2 and _first(client, b) == 0
    assert len(calls) == 2


def test_older_unbound_export_cache_does_not_outlive_local_replacement(client, tmp_path, monkeypatch):
    import os
    ctx, mid, admin, _, calls, sid = _pair(client, tmp_path, monkeypatch)
    with ctx.db.catalog_db() as db:
        db.execute("DELETE FROM catalog_sources WHERE item_id=? AND id=?", (mid, sid))
    folder = ctx.media_exp.frames_dir / "chapters" / str(mid)
    folder.mkdir(exist_ok=True, parents=True)
    old = folder / "c1_s1_32000.jpg"
    _photo(old, "blue")
    os.utime(old, (999999999, 999999999))
    doc = client.get(f"/api/user/story/{mid}/export?format=html&illustrated=1", headers=admin)
    assert doc.status_code == 200 and set(_embedded(doc.text)) == {0}
    assert old.is_file() and set(calls) == {"ALPHA-001.mp4"}


def test_invalid_mount_config_fails_closed_without_breaking_the_text(client, tmp_path, monkeypatch):
    ctx, mid, _, reader, calls, _ = _pair(client, tmp_path, monkeypatch)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET config_json='{' WHERE library_key='lib-alpha'")
    page = _get(client, mid, reader)
    assert "clip" not in page
    assert client.get(page["frames"][0]).status_code == 404
    assert "新稿的第一章" in client.get(f"/api/user/story/{mid}/export?format=txt", headers=reader).text
    assert not calls
