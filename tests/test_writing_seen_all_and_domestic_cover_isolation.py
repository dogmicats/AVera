"""Regression tests for N34: writing seen-all endpoint & domestic cloud cover isolation."""

from __future__ import annotations

import json
import threading

from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.library_art import resolve_fallback_covers
from test_multi_user_rbac import _seed_two_libraries
from test_story_editions import seed
from test_story_jobs import eventually
from test_wave123_backend import client, login, viewer


def test_writing_seen_all_clears_finished_unread_without_touching_active_or_other_users(client, tmp_path):
    admin_headers = login(client, "admin")
    _seed_two_libraries(tmp_path, client, admin_headers)
    ctx = client.app.state.ctx
    viewer_headers = viewer(client, admin_headers)

    ck = "ALPHA-001"
    seed(ctx, ck)
    jobs = ctx.subtitles.story_jobs

    # Admin job 1: ready & unread
    t_ready = jobs.start(
        ck, "ultimate", 1, lambda cb: ctx.subtitles.read_story(ck, style="ultimate")
    )["job_id"]
    assert eventually(lambda: jobs.poll(t_ready, ck, 1))["ok"]

    # Admin job 2: failed & unread
    t_fail = jobs.start(
        ck, "noir", 1, lambda _cb: {"ok": False, "detail": "synthetic failure"}
    )["job_id"]
    assert not eventually(lambda: jobs.poll(t_fail, ck, 1))["ok"]

    # Viewer job: failed & unread (must remain untouched when admin clears)
    with ctx.db.user_db() as uconn:
        viewer_id = int(
            uconn.execute("SELECT id FROM users WHERE role = 'viewer' ORDER BY id DESC LIMIT 1").fetchone()["id"]
        )
    t_viewer = jobs.start(
        ck, "noir", viewer_id, lambda _cb: {"ok": False, "detail": "viewer failure"}
    )["job_id"]
    assert not eventually(lambda: jobs.poll(t_viewer, ck, viewer_id))["ok"]

    # Admin job 3: actively writing (must remain unseen after seen-all)
    hold, started = threading.Event(), threading.Event()

    def _active_write(cb):
        cb(1, 3)
        started.set()
        hold.wait(7)
        return ctx.subtitles.read_story(ck, style="ultimate")

    t_writing = jobs.start(ck, "light_novel", 1, _active_write)["job_id"]
    try:
        assert started.wait(3)

        before = client.get("/api/user/writing", headers=admin_headers).json()["items"]
        by_ticket = {item["ticket"]: item for item in before}
        assert by_ticket[t_ready]["seen"] is False
        assert by_ticket[t_fail]["seen"] is False
        assert by_ticket[t_writing]["state"] == "writing"

        res = client.post("/api/user/writing/seen-all", headers=admin_headers)
        assert res.status_code == 200
        payload = res.json()
        assert payload["ok"] is True
        assert payload["cleared"] == 2

        after = client.get("/api/user/writing", headers=admin_headers).json()["items"]
        after_by_ticket = {item["ticket"]: item for item in after}
        assert after_by_ticket[t_ready]["seen"] is True
        assert after_by_ticket[t_fail]["seen"] is True
        assert after_by_ticket[t_writing]["state"] == "writing"
        assert after_by_ticket[t_writing]["seen"] is False

        # Second call is idempotent
        res2 = client.post("/api/user/writing/seen-all", headers=admin_headers)
        assert res2.status_code == 200
        assert res2.json()["cleared"] == 0

        # Other user's unread receipt is completely isolated
        viewer_items = client.get("/api/user/writing", headers=viewer_headers).json()["items"]
        assert any(it["ticket"] == t_viewer and it["seen"] is False for it in viewer_items)
    finally:
        hold.set()
    assert eventually(lambda: jobs.poll(t_writing, ck, 1))["ok"]


def test_domestic_cloud_videos_never_borrow_another_videos_temp_cover(tmp_path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    now = utc_now_iso()

    with db.catalog_db() as cconn:
        # Video A has a real captured temp_cover; Video B & C share the same creator and folder-like series name
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, series, actors_json, poster_path, fanart_path, created_at, updated_at) "
            "VALUES('CN-VID-A', 'CNA', '国产视频A', 'cn_selfie', '合集目录', ?, '', '', ?, ?)",
            (json.dumps(["无头像创作者"], ensure_ascii=False), now, now),
        )
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, series, actors_json, poster_path, fanart_path, created_at, updated_at) "
            "VALUES('CN-VID-B', 'CNB', '国产视频B', 'cn_selfie', '合集目录', ?, '', '', ?, ?)",
            (json.dumps(["无头像创作者"], ensure_ascii=False), now, now),
        )
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, series, actors_json, poster_path, fanart_path, created_at, updated_at) "
            "VALUES('CN-VID-C', 'CNC', '国产视频C', 'cn', '', ?, '', '', ?, ?)",
            (json.dumps(["无头像创作者"], ensure_ascii=False), now, now),
        )
        # Explicit actor portrait avatar still allowed as creator fallback
        cconn.execute(
            "INSERT INTO actors(canonical_name, avatar_path, updated_at) VALUES('有头像创作者', '/api/v1/media/photo/creator.webp', ?)",
            (now,),
        )
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, series, actors_json, poster_path, fanart_path, created_at, updated_at) "
            "VALUES('CN-VID-D', 'CND', '国产视频D', 'cn_selfie', '', ?, '', '', ?, ?)",
            (json.dumps(["有头像创作者"], ensure_ascii=False), now, now),
        )

    with db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO temp_cover(user_id, canonical_key, file_id, ms, ready, updated_at) VALUES(1, 'CN-VID-A', 101, 6000, 1, ?)",
            (now,),
        )

    fb = resolve_fallback_covers(
        db,
        [
            {"canonical_key": "CN-VID-B", "series": "合集目录", "actors": ["无头像创作者"], "content_type": "cn_selfie"},
            {"canonical_key": "CN-VID-C", "series": "", "actors": ["无头像创作者"], "content_type": "cn"},
            {"canonical_key": "CN-VID-D", "series": "", "actors": ["有头像创作者"], "content_type": "cn_selfie"},
        ],
        user_id=1,
        pub_url_fn=lambda u: f"PUB:{u}",
    )

    assert "CN-VID-B" not in fb
    assert "CN-VID-C" not in fb
    assert fb["CN-VID-D"] == ("PUB:/api/v1/media/photo/creator.webp", "creator")
