"""A server error can echo prompts and API credentials. Neither may reach the reader."""
import json

import httpx
import pytest

from server.ai.llm_core import LLMConfig, LLMCore, LLMFuseTrippedError
from server.config import ProxyRouter
from server.db.connection import DatabaseManager


@pytest.fixture
def core(tmp_path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    model = LLMCore(db, ProxyRouter())
    model.cfg = LLMConfig(base_url="https://fixture.invalid/v1", api_key="not-a-real-key",
                          model="fixture-model", disable_thinking=True)
    return model


def call(llm, handler, *, task="story_plan"):
    llm._transport = httpx.MockTransport(handler)
    return llm.chat_complete("fixture prompt", "private subtitle", task_type=task,
                             ignore_window=True, pool="light", max_tokens=3892)


@pytest.mark.parametrize(("error", "kind", "hint"), [
    ({"code": "context_length_exceeded"}, "context", "长度"),
    ({"message": "This model does not exist"}, "model", "模型不可用"),
    ({"type": "insufficient_quota"}, "quota", "额度"),
    ({"message": "no available providers"}, "upstream", "线路"),
    ({"message": "unsupported parameter", "param": "max_tokens"}, "tokens", "输出长度"),
    ({"message": "temperature must be at least 0"}, "temperature", "温度"),
    ({"message": "content_policy_violation: unsupported thinking"}, "policy", "策略"),
    ({"message": "Bad Request"}, "unknown", "未能确认"),
    ({"code": "invalid_json", "message": "Unrecognized thinking"}, "format", "解析"),
    ({"code": "model_not_available"}, "model", "当前模型"),
    ({"code": "empty_response"}, "empty", "可用内容"),
    ({"code": "model_not_allowed"}, "account", "账号"),
    ({"code": "all_fallbacks_failed"}, "upstream", "线路"),
    ({"code": "no_fallback_available"}, "upstream", "线路"),
    ({"code": "fallback_blocked_for_cache_consistency"}, "upstream", "线路"),
    ({"code": "missing_required_parameter", "param": "thinking"}, "parameter", "参数"),
    ({"message": "temperature is not supported while thinking is disabled"}, "temperature", "温度"),
    ({"message": "This model does not support max_tokens when thinking is enabled"}, "tokens", "输出长度"),
    ({"message": "messages[0].role is not supported for thinking"}, "messages", "角色"),
    ({"message": "Bad input: unsupported field in mode thinking"}, "parameter", "参数"),
    ({"param": "messages[0].role", "message": "unsupported role for thinking"}, "messages", "角色"),
    ({"param": "temperature", "message": "unsupported while thinking"}, "temperature", "温度"),
])
def test_noncompatibility_errors_are_single_and_dont_leak(core, error, kind, hint):
    sent = []
    error["message"] = (error.get("message") or "") + " private subtitle https://fixture.invalid/?key=not-a-real-key"

    def reject(req):
        sent.append(json.loads(req.content))
        return httpx.Response(400, json={"error": error})

    with pytest.raises(LLMFuseTrippedError) as caught:
        call(core, reject)
    assert len(sent) == 1 and not core._no_thinking_endpoints
    assert "小说大纲" in str(caught.value) and hint in str(caught.value) and "400" in str(caught.value)
    with core.db.user_db() as c:
        rows = c.execute("SELECT note FROM llm_usage_log").fetchall()
    assert [r[0] for r in rows] == [f"HTTP 400 {kind}"]
    for unsafe in ("not-a-real-key", "private subtitle", "fixture.invalid"):
        assert unsafe not in str(caught.value) + rows[0][0] + core._trip_reason


def test_only_a_confirmed_incompatible_switch_is_remembered(core):
    seen = []

    def reply(req):
        body = json.loads(req.content)
        seen.append(body)
        if "thinking" in body:
            return httpx.Response(400, json={"error": {"message": "Unknown field thinking"}})
        if len(seen) == 2:
            return httpx.Response(400, text="Bad Request")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    with pytest.raises(LLMFuseTrippedError, match="小说正文"):
        call(core, reply, task="story_novel")
    assert len(seen) == 2 and not core._no_thinking_endpoints
    assert call(core, reply)["text"] == "ok"
    assert call(core, reply)["text"] == "ok"
    assert ["thinking" in body for body in seen] == [True, False, True, False, False]
    assert all(seen[0]["messages"] == r["messages"] and r["max_tokens"] == 3892 for r in seen)
    core.save_config(core.cfg)
    assert call(core, reply)["text"] == "ok"
    assert ["thinking" in body for body in seen[-2:]] == [True, False]
    assert core._no_thinking_endpoints
    core.reset_breaker()
    assert not core._no_thinking_endpoints


def test_repeated_refusals_retain_the_breaker_without_echoing_a_response(core):
    def reject(req):
        return httpx.Response(400, text="<html>private subtitle</html>")

    for _ in range(3):
        with pytest.raises(LLMFuseTrippedError, match="HTTP 400") as caught:
            call(core, reject)
        assert "private subtitle" not in str(caught.value)
    with pytest.raises(LLMFuseTrippedError, match="熔断"):
        call(core, lambda _: pytest.fail("must not make another call"))
    assert core._circuit_tripped and "private subtitle" not in core._trip_reason


@pytest.mark.parametrize(("choice", "phase", "task", "note"), [
    ({"finish_reason": "content_filter"}, "小说大纲", "story_plan", "content_filter"),
    ({"finish_reason": "safety", "message": None}, "小说正文", "story_novel", "safety"),
    ({"finish_reason": "stop", "message": {"refusal": "private subtitle", "content": None}},
     "小说正文", "story_novel", "refusal"),
])
def test_declared_refusals_stop_at_the_correct_phase(core, choice, phase, task, note):
    from server.ai.llm_core import LLMRefusalError
    sent = []

    def respond(req):
        sent.append(req)
        return httpx.Response(200, json={"choices": [choice]})

    with pytest.raises(LLMRefusalError) as caught:
        call(core, respond, task=task)
    assert len(sent) == 1 and phase in str(caught.value)
    assert "private subtitle" not in str(caught.value) and "DeepSeek" not in str(caught.value)
    with core.db.user_db() as c:
        assert [tuple(r) for r in c.execute("SELECT status, note FROM llm_usage_log")] == [("error", note)]


def test_null_refusal_with_normal_content_is_accepted(core):
    def respond(req):
        return httpx.Response(200, json={"choices": [
            {"finish_reason": "stop", "message": {"refusal": None, "content": "ok"}},
        ]})
    assert call(core, respond, task="story_novel")["text"] == "ok"


def test_oversize_input_has_specific_fuse_subclass(core):
    from server.ai.llm_core import LLMInputTooLargeError

    with pytest.raises(LLMInputTooLargeError) as caught:
        core.chat_complete("system", "x" * 40000, task_type="plot_split", ignore_window=True)
    assert isinstance(caught.value, LLMFuseTrippedError)
    assert not core._circuit_tripped
