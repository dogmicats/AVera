import base64
import io
import json
from pathlib import Path
import subprocess

import pytest
from PIL import Image

from test_source_clues import viewer
from test_subscription_inventory import api


def test_client_route_sanitization_and_error_cap():
    web = Path(__file__).resolve().parents[1] / "apps" / "web"
    script = r"""
const fs = require('fs');
const ts = require('typescript');
const code = ts.transpileModule(fs.readFileSync('src/state/diagnosticsBuffer.ts', 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText;
const api = {}; new Function('exports', code)(api);
api.recordRouteVisit('/search?q=DEMO_QUERY_A#fragment');
if (api.getClientDiagnostics().routeTrail[0].path !== '/search') throw Error('route query leaked');
for (let i = 0; i < 30; i++) api.recordRuntimeDiagnostic('runtime_error', 'failure ' + i);
const data = api.getClientDiagnostics();
if (data.clientErrors.length !== 15 || data.omittedErrorCount !== 15) throw Error('incorrect cap');
api.clearClientDiagnostics();
if (api.getClientDiagnostics().clientErrors.length || api.getClientDiagnostics().routeTrail.length) throw Error('clear failed');
"""
    subprocess.run(["node", "-e", script], cwd=web, check=True, text=True)


def test_feedback_turning_logs_off_strips_generated_sections(api):
    client, _ = api
    payload = {"category": "测试", "user_note": "手写说明", "page_route": "/search?q=DEMO_QUERY_A",
               "client_errors": [{"summary": "DEMO_QUERY_A error", "duration_ms": 5678}], "use_ai": False}
    draft = client.post("/api/v1/feedback/draft", json=payload).json()
    assert "DEMO_QUERY_A" in draft["markdown"]
    markdown = draft["markdown"] + "\n\n用户后来补充的文字"
    response = client.post("/api/v1/feedback/submit", json={**payload, "include_logs": False,
                           "title": draft["title"], "markdown": markdown})
    assert response.is_success, response.text
    report = client.get("/api/v1/feedback/reports/" + response.json()["report_id"]).json()
    assert "DEMO_QUERY_A" not in json.dumps(report, ensure_ascii=False)
    assert "手写说明" in report["markdown"] and "用户后来补充的文字" in report["markdown"]
    assert report["page_route"] == "" and report["matched_log_count"] == 0
    assert report["diagnostic_bundle"]["snapshot"] == {}
    assert report["diagnostic_bundle"]["client_errors"] == []


@pytest.mark.parametrize("count", [0, 1, 20, 21, 25, 30])
def test_feedback_error_burst_is_capped_without_rejection(api, count):
    client, _ = api
    errors = [{"summary": "unrelated token=secret", "duration_ms": 5678,
               "path": "/foo?q=private"} for _ in range(count)]
    payload = {"category": "测试", "user_note": "XYZ", "client_errors": errors, "use_ai": False}
    draft = client.post("/api/v1/feedback/draft", json=payload)
    assert draft.is_success, draft.text
    assert draft.json()["matched_log_count"] == 0
    response = client.post("/api/v1/feedback/submit", json={**payload, "title": "test", "markdown": "manual"})
    assert response.is_success, response.text
    assert response.json()["attached_error_count"] == min(count, 20)
    assert response.json()["omitted_error_count"] == max(0, count - 20)
    report = client.get("/api/v1/feedback/reports/" + response.json()["report_id"]).json()
    stored = report["diagnostic_bundle"]["client_errors"]
    if count:
        assert stored[0]["ms"] == 5678 and "unrelated" in stored[0]["message"]
        assert "secret" not in stored[0]["message"] and stored[0]["path"] == "/foo"


def test_feedback_ai_opt_out_permission_and_failure(api, monkeypatch):
    client, ctx = api
    monkeypatch.setattr(ctx.llm, "is_configured", lambda: True)
    calls = []
    def fail(*args, **kwargs):
        calls.append(args)
        raise TimeoutError()
    monkeypatch.setattr(ctx.llm, "chat_complete", fail)
    payload = {"user_note": "issue", "use_ai": False}
    assert client.post("/api/v1/feedback/draft", json=payload).json()["ai_status"] == "local"
    other = viewer(client)
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET can_use_ai=0 WHERE username='viewer'")
    no_permission = client.post("/api/v1/feedback/draft", headers=other, json={"user_note": "issue"})
    assert no_permission.is_success and no_permission.json()["ai_status"] == "local"
    assert calls == []
    result = client.post("/api/v1/feedback/draft", json={"user_note": "issue"}).json()
    assert result["ai_status"] == "fallback" and not result["used_ai"] and len(calls) == 1
    sent = json.loads(calls[0][1])
    assert sent == {"user_note": "issue", "category": "问题反馈"}


def test_feedback_screenshot_private_and_excluded_from_bundle(api):
    client, ctx = api
    other = viewer(client)
    image = io.BytesIO()
    Image.new("RGB", (10, 10), "red").save(image, "PNG")
    encoded = base64.b64encode(image.getvalue()).decode()
    receipt = client.post("/api/v1/feedback/submit", json={"title": "test", "markdown": "body",
                          "screenshots": [encoded]}).json()
    report_id = receipt["report_id"]
    detail = client.get("/api/v1/feedback/reports/" + report_id).json()
    assert receipt["screenshot_count"] == detail["screenshot_count"] == 1
    assert (ctx.settings.assets_dir / "feedback_reports" / detail["screenshots"][0]).is_file()
    assert len(detail["screenshot_data_urls"]) == 1
    assert encoded not in json.dumps(detail["diagnostic_bundle"])
    assert "screenshots" not in detail["diagnostic_bundle"]
    assert client.get("/api/v1/feedback/reports/" + report_id, headers=other).status_code == 404
    path = str(ctx.settings.assets_dir / "feedback_reports" / detail["screenshots"][0])
    asset_ref = base64.urlsafe_b64encode(path.encode()).decode().rstrip("=")
    assert client.get("/api/v1/media/asset", params={"p": asset_ref}, headers=other).status_code == 403
