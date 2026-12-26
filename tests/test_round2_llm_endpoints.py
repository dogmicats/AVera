"""Only throwaway keys and in-memory responses. Record endpoint and credential owner, never key text."""
import secrets

import httpx

from server.ai.llm_core import LLMCore
from test_subscription_inventory import api

CFG = "/api/user/ai/config"
PROFILES = "/api/v1/llm/profiles"
A = "https://one.invalid/v1"
B = "https://two.invalid/v1"
LOCAL = "http://localhost:11434/v1"
EQUIVALENT = "HTTPS://ONE.INVALID:443/v1/"


def provider(ctx):
    keys = {name: secrets.token_hex(20) for name in ("main", "second", "route")}
    calls = []

    def handle(req):
        auth = req.headers.get("authorization")
        owner = next((k for k, v in keys.items() if auth == "Bearer " + v), "unexpected" if auth else None)
        calls.append((req.url.host, req.url.path, owner))
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "fixture"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    ctx.llm._transport = httpx.MockTransport(handle)
    return keys, calls


def test_address_changes_and_snapshot_ownership(api):
    c, ctx = api
    keys, calls = provider(ctx)

    def read():
        return c.get(CFG).json()["config"]

    def write(**fields):
        assert c.put(CFG, json=fields).is_success
        return read()

    for target, extra in ((B, {}), ("http://one.invalid/v1", {"api_key": "   "}),
                          (A + "/tenant", {"api_key": "***"}), ("https://one.invalid/V1", {}),
                          ("https://one.invalid:8443/v1", {"api_key": "…"}), (LOCAL, {"api_key": "..."})):
        saved = write(base_url=A, model="fixture", api_key=keys["main"], daily_light_token_limit=1234)
        assert write(base_url=EQUIVALENT, api_key=saved["api_key_masked"], model="next")["has_api_key"]
        assert not write(base_url=target, **extra)["has_api_key"]
        assert not LLMCore(ctx.db, ctx.proxy_router).cfg.masked_dict()["has_api_key"]
    assert not calls
    assert ctx.llm.test_profile()["ok"]
    assert calls.pop() == ("localhost", "/v1/chat/completions", None)

    def save(name, url, **extra):
        data = dict(name=name, base_url=url, model="fixture", **extra)
        result = c.post(PROFILES, json=data).json()
        return next(row for row in result["items"] if row["name"] == name)

    assert save("first", A, api_key=keys["main"])["has_api_key"]
    assert save("first", EQUIVALENT, api_key="***")["has_api_key"]
    assert save("second", B, api_key=keys["second"])["has_api_key"]
    assert not save("empty", B, api_key="****")["has_api_key"]
    for name, host, owner in (("first", "one.invalid", "main"), ("empty", "two.invalid", None),
                              ("second", "two.invalid", "second"), ("first", "one.invalid", "main")):
        assert c.post(f"{PROFILES}/{name}/activate").is_success
        assert read()["has_api_key"] == bool(owner)
        reopened = LLMCore(ctx.db, ctx.proxy_router, transport=ctx.llm._transport)
        assert reopened.test_profile()["ok"] == bool(owner)
        if owner:
            assert calls.pop() == (host, "/v1/chat/completions", owner)
        assert not calls
    assert not save("first", B, api_key="fake****mask")["has_api_key"]
    assert read()["daily_light_token_limit"] == 1234


def test_task_profile_rebind_keeps_other_routes_and_local_anonymous(api):
    c, ctx = api
    keys, calls = provider(ctx)
    route = dict(id="r", base_url=A, model="fixture", api_key=keys["route"])
    saved = c.put(CFG, json={"base_url": B, "api_key": keys["main"], "profiles": [route],
                             "task_routes": {"story": "r"}}).json()["config"]
    route = saved["profiles"][0]
    assert route["has_api_key"] and "api_key" not in route
    for url, expected in ((EQUIVALENT, True), (A + "/tenant", False), (LOCAL, False)):
        changed = dict(route, base_url=url, api_key=route["api_key_masked"])
        saved = c.put(CFG, json={"profiles": [changed]}).json()["config"]
        assert saved["has_api_key"] and saved["profiles"][0]["has_api_key"] == expected
        assert saved["task_routes"] == {"story": "r"}
    reopened = LLMCore(ctx.db, ctx.proxy_router, transport=ctx.llm._transport)
    for task in ("story", "search"):
        reopened.chat_complete("test", "fixture", task_type=task, ignore_window=True)
    assert calls == [("localhost", "/v1/chat/completions", None), ("two.invalid", "/v1/chat/completions", "main")]


def test_draft_probe_and_models_keep_endpoint_and_account_together(api):
    c, ctx = api
    keys, calls = provider(ctx)
    route = dict(id="r", base_url=B, model="task", api_key=keys["route"])
    saved = c.put(CFG, json=dict(base_url=A, api_key=keys["main"], model="fixture",
                                 profiles=[route], default_profile_id="r")).json()["config"]
    token = ctx.auth.create_scoped_token(1, "userscript", "userscript")["token"]
    denied = {"Authorization": "Bearer " + token}
    for root in ("/api/user/ai", "/api/v1/ai/llm"):
        for action, suffix in (("test-profile", "/chat/completions"), ("models", "/models")):
            url = root + "/" + action
            assert c.post(url, headers=denied, json={}).status_code == 403
            assert not calls
            for base, extra, pid, host, owner in (
                (A, {}, "", "one.invalid", "main"),
                (EQUIVALENT, {"api_key": "  "}, "", "one.invalid", "main"),
                (A, {"api_key": saved["api_key_masked"]}, "", "one.invalid", "main"),
                (B, {}, "r", "two.invalid", "route"),
                (B, {"api_key": keys["second"]}, "", "two.invalid", "second"),
                (LOCAL, {"api_key": "***"}, "r", "localhost", None),
            ):
                draft = dict(base_url=base, model="fixture", **extra)
                result = c.post(url, json={"profile_id": pid, "draft": draft}).json()
                assert result["ok"] and calls.pop() == (host, "/v1" + suffix, owner)
                if action == "models":
                    assert result["models"] == ["fixture"]
            for target, pid in ((B, ""), (A, "r"), (A + "/tenant", ""), (A, "unknown")):
                draft = dict(base_url=target, model="fixture", api_key="***")
                res = c.post(url, json={"profile_id": pid, "draft": draft}).json()
                if action == "test-profile":
                    assert not res["ok"] and not calls
                else:
                    # Public model directories may answer anonymously.
                    assert calls.pop()[2] is None

    legacy = "/api/v1/llm/test"
    assert c.post(legacy, headers=denied, json={}).status_code == 403
    for base, key, expected in ((EQUIVALENT, "***", "main"), (B, "", None),
                                (B, keys["second"], "second"), (LOCAL, "…", None)):
        assert c.post(legacy, json={"base_url": base, "api_key": key}).json()["ok"]
        assert calls.pop()[2] == expected
    assert not calls
    assert c.get(CFG).json()["config"] == saved
    assert ctx.llm.today_usage("light")["tok_total"] == ctx.llm.today_usage("backfill")["tok_total"] == 0
