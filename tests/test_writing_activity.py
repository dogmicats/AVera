"""Delayed jobs under real account permissions, without any model or remote request."""
import threading
import time

from server.ai.story_shelf import editions, swap
from server.domains.writing_activity import WritingActivity
from test_multi_user_rbac import _seed_two_libraries
from test_story_editions import seed
from test_story_jobs import eventually
from test_wave123_backend import client, login, viewer


def test_reopen_after_close_expiry_and_edition_swap_is_read_only(client, tmp_path, monkeypatch):
    a = login(client, "admin")
    ids = _seed_two_libraries(tmp_path, client, a)
    ctx = client.app.state.ctx
    b = viewer(client, a)
    ck = "ALPHA-001"
    seed(ctx, ck)
    events = "/api/user/writing"
    url = f"/api/user/story/{ids['alpha_item_id']}"
    story = ctx.subtitles
    jobs = story.story_jobs
    never = []
    monkeypatch.setattr(story, "get_or_generate_story", lambda *a, **k: never.append(1))
    hold, started = threading.Event(), threading.Event()
    def write(callback):
        callback(1, 2)
        started.set()
        hold.wait(7)
        callback(2, 2)
        return story.read_story(ck, style="ultimate")
    def listing():
        return client.get(events, headers=a).json()["items"]
    client.cookies.clear()
    assert client.get(events).status_code in (401, 403)
    assert listing() == []
    ticket = jobs.start(ck, "ultimate", 1, write)["job_id"]
    status = f"?read_only=1&resume_job={ticket}"
    seen = f"{events}/{ticket}/seen"
    try:
        assert started.wait(3)
        assert listing()[0]["written"] == 1
        assert client.get(url + status, headers=a).json()["pending"]
        assert client.get(url + status + "&regen=1", headers=a).status_code == 400
        assert client.get(url + f"?resume_job={ticket}", headers=a).status_code == 400
        assert not client.post(seen, headers=a).json()["ok"]
        assert client.get(events, headers=b).json()["items"] == []
        assert client.post(seen, headers=b).status_code == 404
        assert client.get(url + status, headers=b).status_code in (403, 404)
        assert client.get(url + "?read_only=1", headers=a).json()["ok"]
        assert not never
    finally:
        hold.set()
    assert eventually(lambda: jobs.poll(ticket, ck, 1))["ok"]
    with ctx.db.user_db() as c:
        shelf = editions(c, ck)
        assert swap(c, ck, "ultimate", shelf["ultimate"].revision, shelf["@prior/ultimate"].revision)
    jobs._jobs[ticket].finished = time.monotonic() - 900
    assert not jobs.poll(ticket, ck, 1)["ok"]
    ctx.writing_activity = WritingActivity(ctx.db)
    state = client.get(events, headers=a)
    assert "no-store" in state.headers["cache-control"]
    assert "narration" not in state.text and "revision" not in state.text
    result = listing()[0]
    assert result["state"] == "ready" and not result["seen"]
    assert result["item_id"] == ids["alpha_item_id"]
    fresh = client.get(url + status, headers=a).json()
    assert fresh["previous"] and "新稿的第一章" in fresh["pages"][0]["narration"]
    assert client.post(seen, headers=a).json()["ok"] and listing()[0]["seen"]
    assert not never


def test_failed_receipt_and_restart_never_replay_or_open_another_cut(client, tmp_path, monkeypatch):
    a = login(client, "admin")
    ids = _seed_two_libraries(tmp_path, client, a)
    ctx = client.app.state.ctx
    key = "ALPHA-001"
    jobs = ctx.subtitles.story_jobs
    ticket = jobs.start(key, "ultimate", 1, lambda _: dict(ok=False, detail="not public"))["job_id"]
    assert not eventually(lambda: jobs.poll(ticket, key, 1))["ok"]
    events = "/api/user/writing"
    url = f"/api/user/story/{ids['alpha_item_id']}"
    calls = []
    monkeypatch.setattr(ctx.subtitles, "get_or_generate_story", lambda *a, **k: calls.append(1))
    result = client.get(events, headers=a)
    assert "not public" not in result.text and result.json()["items"][0]["state"] == "failed"
    assert not client.get(url + "?deferred=1", headers=a).json()["ok"]
    assert not client.get(url + "?read_only=1&resume_job=" + ticket, headers=a).json()["ok"]
    with ctx.db.user_db() as c:
        c.execute("UPDATE reading_jobs SET state='writing' WHERE ticket=?", (ticket,))
    ctx.writing_activity = WritingActivity(ctx.db)
    assert client.get(events, headers=a).json()["items"][0]["state"] == "interrupted"
    assert not client.get(url + "?deferred=1", headers=a).json()["ok"]
    seed(ctx, key)
    with ctx.db.user_db() as c:
        rev = editions(c, key)["ultimate"].revision
    jobs.receipts = ctx.writing_activity
    other = jobs.start("@voice/" + key, f"1/ultimate/{rev}/2/third/stamp", 1, lambda _: dict(ok=True))["job_id"]
    assert eventually(lambda: jobs.poll(other, "@voice/" + key, 1))["ok"]
    chapter = client.get(url + "?read_only=1&resume_job=" + other, headers=a).json()
    assert chapter["resume_chapter"] == 2 and chapter["active_revision"] == rev
    with ctx.db.user_db() as c:
        c.execute("UPDATE reading_jobs SET revision='superseded' WHERE ticket=?", (other,))
    expired = client.get(url + "?read_only=1&resume_job=" + other, headers=a).json()
    assert not expired["ok"] and not expired["pages"]
    assert calls == []
