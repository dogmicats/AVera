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
