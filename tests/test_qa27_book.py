"""A stored book must not supply timestamps for the wrong edition."""
import json

from test_story_image_scope import _pair
from test_wave123_backend import client


def test_unverified_timeline_keeps_text_without_video_or_export(client, tmp_path, monkeypatch):
    ctx, mid, admin, reader, calls, sid = _pair(client, tmp_path, monkeypatch)
    url = f"/api/user/story/{mid}"
    ctx.media_exp.set_stream_choice("ALPHA-001", str(sid), user_id=1)
    old = client.get(url + "?read_only=1", headers=admin).json()
    assert old["warning"] and "/thumb/0?t=0&" in old["pages"][0]["frames"][0]
    for page in old["pages"]:
        assert not page.get("clip") and not page.get("frame_clips")
        assert set(page["frames"]) == {old["pages"][0]["thumb"]}
    assert client.get(f"/api/user/story/{mid}/clip/1?t=1000", headers=admin).status_code == 404
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO media_chapters(canonical_key,prompt_ver,chapters_json,updated_at) "
                   "VALUES (?,1,?,?)", ("ALPHA-001", json.dumps([{"quote_text": "请收好。", "start_ms": 2000,
                                                                 "quote_ms": 3000}]), "now"))
    book = client.get(url + "?read_only=1", headers=admin).json()
    page = book["pages"][0]
    assert book["warning"] and "新稿" in page["narration"]
    assert not page.get("clip") and not page.get("frame_clips")
    assert all(client.get(link).status_code == 404 for link in [page["thumb"], *page["frames"]])
    assert client.get(url + "/export?format=html&illustrated=1", headers=admin).status_code == 422
    assert client.get(url + "/export?format=txt", headers=reader).status_code == 200
    assert not calls


def test_verified_chapter_motion_survives_only_while_authorized(client, tmp_path, monkeypatch):
    from server.ai.chapter_scope import bind_chapter
    from server.ai.subtitle_access import _catalog
    from server.media import live_portrait

    ctx, mid, admin, reader, calls, sid = _pair(client, tmp_path, monkeypatch)
    key = "ALPHA-001"
    ctx.media_exp.set_stream_choice(key, str(sid), user_id=1)
    chapters = [{"start_ms": 2000, "quote_ms": 3000, "quote_text": "请收好。"},
                {"start_ms": 64000, "quote_ms": 66000, "quote_text": "请收好。"}]
    sources, count = _catalog(ctx.db, key, None)
    assert count == 2
    with ctx.db.user_db() as db:
        for source, (lib, tag) in sources.items():
            digest = f"{source:064x}"
            db.execute("INSERT INTO media_chapters(canonical_key,prompt_ver,subtitle_sha256,chapters_json,updated_at) "
                       "VALUES (?,1,?,?,?)", (key, digest, json.dumps(chapters), "today"))
            bind_chapter(db, key, digest, 1, (digest[-24:], (source, lib, tag)))

    def encode(source, dest, **kwargs):
        calls.append(source.name)
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes((b"B" if source.name == "other-edition.mp4" else b"A") * 5000)
        return True, 5000, ""

    monkeypatch.setattr(live_portrait, "is_heavy_ffmpeg_busy", lambda: False)
    monkeypatch.setattr(live_portrait, "_encode_webp_atomic", encode)

    def clip(headers):
        pages = client.get(f"/api/user/story/{mid}?read_only=1", headers=headers).json()["pages"]
        return next(pg["clip"] for pg in pages if pg.get("clip"))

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
