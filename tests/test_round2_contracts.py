import httpx

from test_subscription_inventory import api


def test_current_mobile_routes_return_real_contracts(api, monkeypatch):
    c, ctx = api
    monkeypatch.delenv("AVERA_UPGRADE_CONNECTION", raising=False)
    assert c.get("/api/v1/llm/usage").json()["today_light_pool"]["tok_total"] == 0
    upgrade = c.get("/api/v1/update/server").json()
    assert upgrade["paired"] is False and upgrade["reason"] == "not_installed"
    chips = c.get("/api/v1/search/recommendations?limit=3").json()["items"]
    assert all("query" in chip for chip in chips)
    assert "pending" in c.get("/api/v1/ingest/pipeline/status").json()["queue"]
    assert not c.post("/api/v1/llm/test", json={}).json()["ok"]
    ctx.llm._transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]}))
    draft = {"base_url": "https://fixture.invalid/v1", "model": "test", "api_key": "fixture"}
    for path in ("/api/user/ai/test-profile", "/api/v1/ai/llm/test-profile"):
        assert c.post(path, json={"draft": draft}).json()["ok"]
    assert c.post("/api/v1/llm/profiles/missing/activate").status_code == 404
    assert c.post("/api/v1/llm/profiles", json=dict(draft, name="demo")).is_success
    assert c.post("/api/v1/llm/profiles/demo/activate").json()["active"] == "demo"
    for path in ("review/batch", "review-batch"):
        response = c.post("/api/v1/downloads/" + path, json={"action": "dismiss_failed"})
        assert response.is_success, response.text


def test_companion_keeps_restricted_token_and_wanted_only(api):
    c, ctx = api
    token = ctx.auth.create_scoped_token(1, "userscript", "userscript")["token"]
    headers = {"Authorization": "Bearer " + token}
    key = "DEMO-101"

    def status():
        result = c.post("/api/v1/catalog/check-batch", json={"numbers": [key]}, headers=headers)
        return result.json()["results"][key]["status"]

    assert status() == "missing"
    quick = {"number": key, "scrape_now": False}
    assert c.post("/api/v1/catalog/quick-add", json=quick, headers=headers).status_code == 403
    assert c.get("/api/v1/llm/usage", headers=headers).status_code == 403
    assert c.post("/api/v1/pool/import-batch", headers=headers, json={
        "source_channel": "userscript_import", "items": [{"number": key, "state": "wanted"}]}).is_success
    assert status() == "pool:wanted"
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM download_tasks").fetchone()[0] == 0
    assert c.post("/api/v1/catalog/quick-add", json=quick).is_success


def test_mobile_ai_write_read_pause_and_profile_switch(api):
    c, ctx = api
    path = "/api/user/ai/config"
    light = c.get(path).json()["config"]["daily_light_token_limit"]
    assert c.put(path, json={"api_key": "fixture-offline"}).is_success
    fields = {"model": "offline-sample-26", "daily_backfill_token_limit": 326,
              "daily_backfill_item_limit": 7, "price_in_per_m": 0.63, "price_out_per_m": 1.06}
    saved = c.put(path, json=dict(fields, api_key=""))
    assert saved.is_success and "fixture-offline" not in saved.text
    for response in (saved, c.get(path)):
        config = response.json()["config"]
        assert fields.items() <= config.items()
        assert config["daily_light_token_limit"] == light
        assert "api_key" not in config and config["has_api_key"]
    token = ctx.auth.create_scoped_token(1, "userscript", "userscript")["token"]
    headers = {"Authorization": "Bearer " + token}
    assert c.put(path, json={"model": "blocked"}, headers=headers).status_code == 403
    assert c.get(path).json()["config"]["model"] == fields["model"]
    assert not c.get(path).json()["config"]["paused"]
    assert c.post("/api/v1/llm/pause", params={"paused": True}, headers=headers).status_code == 403
    estimate = "/api/user/chapters/backfill/estimate"
    assert c.get(estimate, params={"limit": 7}, headers=headers).status_code == 403
    assert c.get(estimate, params={"limit": 201}).status_code == 422
    result = c.get(estimate, params={"limit": 7}).json()
    assert result["ok"] and result["batch_count"] == min(7, result["pending_total"])
    assert "est_tokens" in result and "est_cny" in result
    for paused in (True, False):
        assert c.post("/api/v1/llm/pause", params={"paused": paused}).json()["paused"] is paused
        assert c.get(path).json()["config"]["paused"] is paused
    profiles = "/api/v1/llm/profiles"
    for name in ("a", "b"):
        assert c.post(profiles, json={"name": name, "model": "fixture-" + name}).is_success
    for name in ("b", "a"):
        assert c.post(f"{profiles}/{name}/activate").json()["active"] == name
        current = c.get(path).json()["config"]
        assert current["model"] == "fixture-" + name and current["has_api_key"]
        assert current["daily_light_token_limit"] == light
