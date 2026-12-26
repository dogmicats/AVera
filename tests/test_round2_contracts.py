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
