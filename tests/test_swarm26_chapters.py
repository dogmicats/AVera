"""C15: a stale manual screen must respect the current model pause."""
from contextlib import closing
import json
from threading import Event
import time

import httpx
from fastapi.testclient import TestClient

from server.db.connection import utc_now_iso
from test_subscription_inventory import api

BATCH = "/api/user/chapters/backfill"
START = BATCH + "/start"
V1_START = "/api/v1/ai/chapters/backfill"
PAUSE = "/api/v1/llm/pause"


def seed(ctx):
    key = "FERRY-401"
    stamp = utc_now_iso()
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO catalog_items(canonical_key,number,title,content_type,created_at,updated_at)"
                   " VALUES(?,?,?,'jav',?,?)", (key, key, "Spring", stamp, stamp))
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO watch_later VALUES (1,?,?)", (key, stamp))
    cues = "\n\n".join(f"{i + 1}\n00:{i:02}:01,000 --> 00:{i:02}:04,000\n第{i + 1}次看到城市的春天。"
                       for i in range(56))
    ctx.subtitles.save_uploaded_subtitle(key, "spring.srt", cues.encode())


def idle(client):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        status = client.get(BATCH + "/status").json()
        if not status["running"]:
            return status
        time.sleep(0.02)
    raise AssertionError("chapter batch did not finish")


def test_pause_rejects_only_new_manual_batches_and_resume_runs_once(api):
    client, ctx = api
    calls = []
    entered, release = Event(), Event()

    def provider(request):
        calls.append(1)
        entered.set()
        assert release.wait(8)
        content = json.dumps({"summary": "Spring", "chapters": [
            {"title": "Arrival", "start_line": 1, "end_line": 56, "kind": "plot"},
        ]})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                                         "usage": {"prompt_tokens": 30, "completion_tokens": 12}})

    ctx.llm._transport = httpx.MockTransport(provider)
    assert client.put("/api/user/ai/config", json={
        "base_url": "https://fixture.invalid/v1", "model": "fixture",
        "window_start_hour": 0, "window_end_hour": 24,
    }).json()["ok"]
    seed(ctx)
    assert client.get(BATCH + "/estimate").json()["pending_total"] == 1
    before = idle(client)
    with closing(TestClient(client.app, headers=client.headers)) as admin:
        assert admin.post(PAUSE, params={"paused": True}).json()["paused"]
        for path in (START, V1_START):
            reply = client.post(path, json={"limit": 20, "force": path == V1_START})
            result = reply.json()
            assert reply.status_code == 200 and result["ok"] is False
            assert result["running"] is False and result["total"] == 0
            assert result["error"] == result["last_error"]
            assert "暂停" in result["error"] and "恢复" in result["error"]
        assert not calls and idle(client) == before
        assert ctx.llm.today_usage()["calls"] == 0
        assert not admin.post(PAUSE, params={"paused": False}).json()["paused"]
        try:
            started = client.post(START, json={"limit": 20}).json()
            assert started["ok"] and started["total"] == 1 and entered.wait(5)
            assert admin.post(PAUSE, params={"paused": True}).json()["paused"]
            existing = client.post(V1_START, json={"limit": 10}).json()
            assert existing["ok"] and existing["running"] and existing["already_running"]
        finally:
            release.set()
    finished = idle(client)
    assert finished["ok_count"] == 1 and len(calls) == 1
    assert ctx.llm.today_usage()["tok_total"] == 42
    with ctx.db.user_db() as db:
        assert db.execute("SELECT summary FROM media_chapters WHERE status='ok'").fetchone()[0] == "Spring"
    assert client.post(START, json={"force": True}).json()["ok"] is False
    assert idle(client) == finished
    empty = client.post(START, json={"limit": 20}).json()
    assert empty["ok"] and empty["total"] == 0
    assert idle(client)["ok_count"] == 0 and len(calls) == 1


def test_no_model_still_allows_local_chapter_fallback_when_paused(api):
    client, ctx = api
    seed(ctx)
    assert not ctx.llm.is_configured("plot_split")
    assert client.post(PAUSE, params={"paused": True}).json()["paused"]
    assert client.post(START, json={"limit": 20}).json()["ok"]
    assert idle(client)["ok_count"] == 1
    assert ctx.llm.today_usage()["calls"] == 0
