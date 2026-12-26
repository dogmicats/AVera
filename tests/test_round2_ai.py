from concurrent.futures import ThreadPoolExecutor
import threading

import httpx
import pytest

from server.ai.llm_core import LLMConfig, LLMCore, LLMFuseTrippedError
from server.domains.creators import ingest_creator_trends
from test_subscription_inventory import api


def answer():
    return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}],
                                     "usage": {"prompt_tokens": 85, "completion_tokens": 15}})


def test_creator_admission_and_ledger_stay_together(api):
    client, ctx = api
    core = ctx.llm
    core.cfg = LLMConfig(base_url="https://fixture.invalid/v1", model="test",
                         daily_backfill_item_limit=1, daily_backfill_token_limit=180, daily_light_token_limit=100)
    sent = []
    core._transport = httpx.MockTransport(lambda req: sent.append(1) or answer())
    ingest_creator_trends(ctx.db, [{"canonical_name": name, "raw_text": "brief"} for name in
                                  ("FirstArtist", "SecondArtist", "ThirdArtist")], llm=core, distill_with_llm=True)
    assert len(sent) == 1
    usage = client.get("/api/v1/llm/usage").json()
    assert usage["today_backfill_pool"]["items_count"] == 1
    assert usage["today_backfill_pool"]["tok_total"] == 100
    assert usage["today_light_pool"]["tok_total"] == 0
    assert LLMCore(ctx.db, core.proxy_router).today_usage()["tok_total"] == 100
    core.chat_complete("a", "b", task_type="search", pool="light")
    assert core.today_usage("light")["tok_total"] == 100
    assert core.today_usage()["tok_total"] == 100
    with ctx.db.user_db() as db:
        db.execute("UPDATE llm_usage_log SET created_at='2000-01-01'")
    assert core.today_usage()["items_count"] == 0


def test_pause_before_compatibility_retry(api):
    client, ctx = api
    core = ctx.llm
    core.cfg = LLMConfig(base_url="https://fixture.invalid/v1", model="test", disable_thinking=True)
    blocked, release = threading.Event(), threading.Event()
    sent = []

    def transport(req):
        sent.append(req.content)
        if len(sent) == 1:
            blocked.set()
            assert release.wait(10)
            return httpx.Response(400, json={"error": {"message": "Unknown field thinking"}})
        return answer()

    core._transport = httpx.MockTransport(transport)
    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(core.chat_complete, "a", "b")
        assert blocked.wait(10)
        second = workers.submit(core.chat_complete, "a", "b")
        assert client.post("/api/v1/llm/pause?paused=true").json()["paused"]
        release.set()
        for task in (first, second):
            with pytest.raises(LLMFuseTrippedError):
                task.result()
    assert len(sent) == 1 and core.today_usage()["calls"] == 0
    assert not client.post("/api/v1/llm/pause?paused=false").json()["paused"]
    core.chat_complete("a", "b")
    assert len(sent) == 2 and core.today_usage()["calls"] == 1
