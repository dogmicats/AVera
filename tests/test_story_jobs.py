"""A navigation, disconnection or stale poll cannot spend another model request."""
import json
import threading
import time

from server.ai import story_jobs
from server.ai.llm_core import LLMConfig, resolve_profile_for_task
from test_multi_user_rbac import _seed_two_libraries
from test_story_editions import seed
from test_wave123_backend import client, login


def test_outline_uses_story_policy_by_default_and_never_global_on_bad_override():
    config = LLMConfig(profiles=[
        {"id": pid, "model": pid, "base_url": "http://localhost:11434/v1"}
        for pid in ("main", "author", "editor")
    ], default_profile_id="main", task_routes={"story": "author"})
    def resolve(name):
        return resolve_profile_for_task(config, name)["model"]
    assert resolve("plot_split") == "main"
    assert resolve("story_plan") == resolve("story_novel") == "author"
    config.task_routes["story_plan"] = "editor"
    assert resolve("story_plan") == "editor"
    assert resolve("story_novel") == "author" and resolve("plot_split") == "main"
    config.task_routes["story_plan"] = "removed"
    assert not resolve("story_plan")
    config.task_routes.clear()
    assert resolve("story_plan") == resolve("story_novel") == "main"


def test_single_flight_per_book_no_progress_leak_or_automatic_replay(monkeypatch):
    ready, unblock = threading.Event(), threading.Event()
    jobs = story_jobs.StoryJobs()
    def hold(progress):
        progress(2, 7)
        ready.set()
        unblock.wait(5)
        raise ValueError("private details")
    one = jobs.start("film", "ultimate", 2, hold)
    try:
        assert one["pending"] and ready.wait(3)
        same = jobs.start("film", "ultimate", 2, hold)
        assert same["job_id"] == one["job_id"] and same["written"] == 2 and same["total"] == 7
        assert not jobs.start("film", "ultimate", 3, hold)["ok"]
        assert not jobs.poll(one["job_id"], "film", 3)["ok"]
        assert not jobs.poll(one["job_id"], "other", 2)["ok"]
        assert not jobs.poll("expired", "film", 2)["ok"]
        for i in range(3):
            assert jobs.start(f"other{i}", "ultimate", 2, hold)["pending"]
        assert not jobs.start("blocked", "ultimate", 2, hold)["ok"]
    finally:
        unblock.set()
    finished = eventually(lambda: jobs.poll(one["job_id"], "film", 2))
    assert not finished["ok"] and "private" not in str(finished)
    old = time.monotonic()
    class Clock:
        @staticmethod
        def monotonic():
            return old + 601
    monkeypatch.setattr(story_jobs, "time", Clock)
    assert "失效" in jobs.poll(one["job_id"], "film", 2)["detail"]


def eventually(check):
    until = time.monotonic() + 5
    while time.monotonic() < until:
        res = check()
        if not res.get("pending"):
            return res
        time.sleep(.01)
    raise AssertionError("background writer did not finish")


def test_compose_status_and_readbacks_are_not_rewrites(client, tmp_path, monkeypatch):
    admin = login(client, "admin")
    ids = _seed_two_libraries(tmp_path, client, admin)
    url = f"/api/user/story/{ids['alpha_item_id']}"
    get = lambda q: client.get(url + "?" + q, headers=admin).json()
    ctx = client.app.state.ctx
    seed(ctx, "ALPHA-001")
    start, release = threading.Event(), threading.Event()
    calls = []
    def generate(**k):
        calls.append((k["task_type"], k["pool"]))
        if len(calls) == 1:
            start.set()
            release.wait(5)
            return {"text": json.dumps({"chapters": [
                {"idx": 2, "beat_plan": "她离开", "pov": "female"},
                {"idx": 1, "beat_plan": "他回来", "pov": "third"},
            ]})}
        return {"text": json.dumps({"pages": [
            {"idx": n, "narration": who + "".join(f"收回第{i}封信，门口的邮箱没关严。" for i in range(13))}
            for n, who in enumerate(("他", "我"), 1)
        ]})}
    monkeypatch.setattr(ctx.llm, "is_configured", lambda *args: True)
    monkeypatch.setattr(ctx.llm, "chat_complete", generate)
    monkeypatch.setattr(ctx.subtitles, "get_chapters", lambda _key: {"chapters": [
        {"idx": 1, "detail": "帰来", "start_ms": 2000, "end_ms": 62000},
        {"idx": 2, "detail": "分别", "start_ms": 64000, "end_ms": 77000},
    ]})
    old = get("deferred=1")
    assert old["cached"]
    assert not get("wait_for=expired&deferred=1")["ok"]
    assert not get("deferred=1&read_only=1&style=diary_male")["ok"]
    assert not calls
    q = "deferred=1&regen=1&revision=" + old["active_revision"]
    ticket = get(q)["job_id"]
    status = "read_only=1&alongside=1&wait_for=" + ticket
    try:
        assert start.wait(3)
        assert get(q)["job_id"] == ticket
        assert get(status)["total"] == 2
        assert get("previous=1&deferred=1")["previous"]
        assert get("read_only=1")["active_revision"] == old["active_revision"]
        assert client.get(url + "?" + status + "&regen=1", headers=admin).status_code == 400
    finally:
        release.set()
    result = eventually(lambda: get(status))
    assert result["ok"] and not result["cached"] and result["novelized"]
    assert result["previous_revision"] == old["active_revision"]
    assert result["active_revision"] != old["active_revision"]
    assert result["pages"][0]["readings"]
    for fmt in ("html", "md", "txt"):
        export = client.get(url + "/export?format=" + fmt, headers=admin)
        assert "女主自述" in export.text and "第三人称" in export.text
    assert get(status)["active_revision"] == result["active_revision"]
    assert not get(q)["ok"]
    assert calls == [("story_plan", "light"), ("story_novel", "light")]
