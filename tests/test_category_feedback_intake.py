import base64
import io

from PIL import Image

from server.domains.feedback_center import redact_text, redact_obj
from server.downloads.directories import Directories
from server.ingest.pool import extract_all_numbers
from server.ingest.work_intake import extract_intake_candidates
from test_source_clues import viewer
from test_subscription_inventory import api


def test_smart_directories_preserve_explicit_choices():
    destinations = [dict(key="default", label="默认", name="破解"),
                    dict(key="manual", label="手动", name="JAV"),
                    dict(key="custom", label="国产", name="国产", custom=True)]
    directory = Directories(None)
    snapshot = dict(destinations=destinations, rules=[], needs_review=False, revision="r")
    directory.snapshot = lambda *args: snapshot
    facts = dict(source="discovery", category="creator", purpose="first", decision="selected", marks=[])
    choose = lambda **kwargs: directory.choose(None, 1, "p", {"name": "p"}, facts, "default", **kwargs)
    assert choose()["folder_key"] == "custom"
    assert choose(override="manual")["folder_key"] == "manual"
    snapshot["rules"] = [dict(key="manual", source="discovery", purpose="", decision="", marks=[])]
    assert choose()["rule"] == "目录规则 1" and choose()["folder_key"] == "manual"
    snapshot["rules"] = []
    snapshot["destinations"] = destinations[:2]
    assert choose()["category_mismatch"] is True
    facts.update(source="manual", category="")
    assert choose()["folder_key"] == "manual"
    facts["marks"] = ["LTX"]
    assert choose()["folder_key"] == "default"
    snapshot["destinations"] = destinations + [dict(key="series", label="短剧", name="短剧", custom=True)]
    facts.update(source="drama", category="drama", marks=["LTX"])
    assert choose()["folder_key"] == "series"
    facts.update(source="creator", category="creator")
    assert choose()["folder_key"] == "custom"


def test_creator_preview_routes_to_bound_folder_without_sending(api):
    from test_download_center import BASE, LEFT, attach, connect
    from test_download_intents import extra, planned, resource
    from test_download_selection import sent
    client, ctx = api
    receiver = attach(ctx)
    connect(client)
    slot = extra(client, ctx)
    with ctx.db.user_db() as c:
        c.execute("UPDATE download_destinations SET name='国产' WHERE user_id=1 AND destination_key=?", (slot,))
        c.execute("UPDATE download_places SET label='国产' WHERE user_id=1 AND destination_key=?", (slot,))
    saved = client.post(BASE + "/links/save", json={"selected_uri": resource(), "origin": "creator"})
    assert saved.is_success, saved.text
    item = planned(client, dict(link_id=saved.json()["id"], provider=LEFT))
    assert item["folder_key"] == slot and item["folder"] == "国产" and not item["category_mismatch"]
    assert not sent(receiver)
    selection = client.post(BASE + "/selections", json={"link_id": saved.json()["id"], "provider": LEFT,
                                                         "plan_revision": item["revision"]})
    assert selection.is_success, selection.text
    assert selection.json()["task"]["intent"]["folder"] == "国产"
    assert not sent(receiver)
    with ctx.db.user_db() as c:
        c.execute("UPDATE download_destinations SET name='普通目录' WHERE user_id=1 AND destination_key=?", (slot,))
        c.execute("UPDATE download_places SET label='普通目录' WHERE user_id=1 AND destination_key=?", (slot,))
        c.execute("UPDATE download_destinations SET name='破解' WHERE user_id=1 AND destination_key='default'")
    item = planned(client, dict(link_id=saved.json()["id"], provider=LEFT))
    assert item["folder"] == "破解" and item["category_mismatch"] is True
    assert not sent(receiver)


def test_number_candidates_are_deduplicated_without_dropping_distinct_works():
    assert extract_all_numbers("LUXU-426 259LUXU-0426") == ["LUXU-426"]
    assert extract_all_numbers("GIGP-72 GIGP-072") == ["GIGP-072"]
    for number in ("3DSVR-1912", "28ID-042", "24AIVDD-045"):
        assert extract_intake_candidates(number) == [number]
    assert extract_intake_candidates("UMT-009-04") == ["UMT-009"]
    assert extract_intake_candidates("", "ABCD123") == ["ABCD-123"]
    assert extract_intake_candidates("1ABP-123 ABP-123") == ["ABP-123"]
    assert len(extract_intake_candidates("ABCD-123 EFGH-456")) == 2


def test_intake_http_batch_and_badge(api):
    client, ctx = api
    with ctx.db.user_db() as c:
        for ref, title in (("one", "ABCD-123"), ("none", "活动预告"), ("multi", "EFGH-456 IJKL-789")):
            c.execute("INSERT INTO work_unresolved VALUES(1,?,'rss_forum','identity',?,'2026-01-01')", (ref, title))
    url = "/api/v1/pool/intake"
    listing = client.get(url).json()
    assert listing["summary"] == dict(total=3, single_count=1, multi_count=1, none_count=1)
    assert client.get(url, params={"kind": "none"}).json()["total"] == 1
    targets = lambda kind: [dict(id=item["ref"], revision=item["revision"]) for item in listing["items"] if item["resolution_kind"] == kind]
    assert client.post(url + "/batch", json={"action": "confirm_single", "targets": targets("single")}).json()["resolved"] == 1
    assert client.post(url + "/batch", json={"action": "dismiss_none", "targets": targets("none")}).json()["dismissed"] == 1
    assert client.get(url).json()["total"] == 1
    with ctx.db.user_db() as c:
        assert c.execute("SELECT count(*) FROM personal_works WHERE canonical_key='ABCD-123'").fetchone()[0] == 1
        assert c.execute("SELECT resolved_key FROM work_issue_details WHERE reference='none'").fetchone()[0] == "__dismissed__"


def test_intake_batch_keeps_tombstones_and_continues(api):
    client, ctx = api
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO tombstone_ledger(user_id,canonical_key,created_at) VALUES(1,'BLOCK-123','2026-01-01')")
        c.execute("INSERT INTO tombstone_ledger(user_id,canonical_key,created_at) VALUES(1,'GIGP-72','2026-01-01')")
        for ref, title in (("blocked", "BLOCK-123"), ("alias", "GIGP-072"), ("allowed", "ALLOW-456")):
            c.execute("INSERT INTO work_unresolved VALUES(1,?,'rss_forum','identity',?,'2026-01-01')", (ref, title))
    items = client.get("/api/v1/pool/intake").json()["items"]
    targets = [dict(id=item["ref"], revision=item["revision"]) for item in items]
    result = client.post("/api/v1/pool/intake/batch", json={"action": "confirm_single", "targets": targets}).json()
    assert result["resolved"] == 1 and result["skipped"] == 2
    with ctx.db.user_db() as c:
        assert c.execute("SELECT count(*) FROM tombstone_ledger WHERE canonical_key='BLOCK-123'").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM personal_works WHERE canonical_key='BLOCK-123'").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM personal_works WHERE canonical_key='GIGP-072'").fetchone()[0] == 0


def test_intake_concurrent_dismiss_uses_revision(api):
    from concurrent.futures import ThreadPoolExecutor
    client, ctx = api
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO work_unresolved VALUES(1,'race','rss_forum','identity','活动记录','2026-01-01')")
    item, = client.get("/api/v1/pool/intake").json()["items"]
    payload = {"ref": item["ref"], "revision": item["revision"]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: client.post("/api/v1/pool/intake/dismiss", json=payload).status_code, range(2)))
    assert sorted(results) == [200, 409]
    assert client.get("/api/v1/pool/intake").json()["total"] == 0
    with ctx.db.user_db() as c:
        assert c.execute("SELECT count(*) FROM tombstone_ledger").fetchone()[0] == 0


def test_intake_batch_only_changes_previewed_revisions(api):
    client, ctx = api
    url = "/api/v1/pool/intake"
    for index, (action, title) in enumerate((("confirm_single", "TEST-123"),
                                              ("dismiss_none", "活动预告"),
                                              ("dismiss_all", "EFGH-456 IJKL-789"))):
        with ctx.db.user_db() as c:
            c.execute("DELETE FROM work_unresolved WHERE user_id=1")
            c.execute("INSERT INTO work_unresolved VALUES(1,?,'rss_forum','identity',?,'2026-01-01')", (f"preview{index}", title))
        item, = client.get(url).json()["items"]
        target = dict(id=item["ref"], revision=item["revision"])
        with ctx.db.user_db() as c:
            c.execute("INSERT INTO work_unresolved VALUES(1,?,'rss_forum','identity',?,'2026-01-02')", (f"new{index}", title))
        result = client.post(url + "/batch", json=dict(action=action, targets=[target])).json()
        assert result["confirmed" if action == "confirm_single" else "dismissed"] == 1
        assert result["skipped"] == 0 and result["remaining"] == 1
        assert [item["ref"] for item in client.get(url).json()["items"]] == [f"new{index}"]
        repeat = client.post(url + "/batch", json=dict(action=action, targets=[target])).json()
        assert repeat["confirmed"] == repeat["dismissed"] == 0
        assert repeat["skipped"] == 1 and repeat["remaining"] == 1
        new_item, = client.get(url).json()["items"]
        with ctx.db.user_db() as c:
            c.execute("UPDATE work_unresolved SET title=? WHERE user_id=1 AND reference=?", (title + " changed", new_item["ref"]))
        stale = client.post(url + "/batch", json=dict(action=action, targets=[dict(id=new_item["ref"], revision=new_item["revision"])] )).json()
        assert stale["confirmed"] == stale["dismissed"] == 0
        assert stale["skipped"] == 1 and stale["remaining"] == 1
    assert client.post(url + "/batch", json={"action": "dismiss_all"}).status_code == 400


def test_feedback_redaction_and_owner_scoped_export(api):
    client, ctx = api
    other = viewer(client)
    secret = "privatevalue"
    assert secret not in redact_text('token="' + secret + '"')
    assert secret not in redact_text("Authorization: Basic " + secret)
    assert secret not in redact_text("Cookie: session=first; extra=" + secret)
    assert redact_text(":".join(["fe80", "", "1"])) == "<HOST>"
    assert redact_text("12:34:56") == "12:34:56"
    assert secret not in str(redact_obj({"api_key": secret}))
    note = "Bearer " + secret + " token=" + secret + " magnet:?xt=" + secret
    payload = dict(category="下载", user_note=note, page_route="/downloads", include_logs=True)
    draft = client.post("/api/v1/feedback/draft", json=payload)
    assert draft.is_success and secret not in draft.text
    image = io.BytesIO()
    Image.new("RGB", (10, 10), "red").save(image, "PNG")
    submit = client.post("/api/v1/feedback/submit", json={**payload, "title": draft.json()["title"],
        "markdown": draft.json()["markdown"], "screenshots": [base64.b64encode(image.getvalue()).decode()]})
    assert submit.is_success, submit.text
    report_id = submit.json()["report_id"]
    report = client.get("/api/v1/feedback/reports/" + report_id)
    assert report.is_success and secret not in report.text
    assert client.get("/api/v1/feedback/reports/" + report_id, headers=other).status_code == 404
    assert not client.get("/api/v1/feedback/history", headers=other).json()["items"]
    filename, = report.json()["screenshots"]
    with Image.open(ctx.settings.assets_dir / "feedback_reports" / filename) as saved:
        assert saved.format == "WEBP" and not saved.getexif()


def test_feedback_ai_only_receives_redacted_inputs_and_falls_back(api, monkeypatch):
    import json
    client, ctx = api
    monkeypatch.setattr(ctx.llm, "is_configured", lambda: True)
    calls = []
    def synthesize(system, prompt, **kwargs):
        calls.append((prompt, kwargs))
        return {"text": json.dumps(dict(title="目录异常", phenomenon="保存位置不对", steps="选择下载", expected="保存到目标目录"))}
    monkeypatch.setattr(ctx.llm, "chat_complete", synthesize)
    payload = dict(category="下载", user_note="目录有误 token=privatevalue", include_logs=True)
    response = client.post("/api/v1/feedback/draft", json=payload)
    assert response.is_success and response.json()["used_ai"] is True
    assert "privatevalue" not in calls[0][0] and calls[0][1]["deadline_sec"] <= 7
    def fail(*args, **kwargs):
        raise TimeoutError
    monkeypatch.setattr(ctx.llm, "chat_complete", fail)
    fallback = client.post("/api/v1/feedback/draft", json=payload).json()
    assert fallback["ok"] and not fallback["used_ai"] and "privatevalue" not in fallback["markdown"]


def test_feedback_draft_survives_diagnostic_failure(api, monkeypatch):
    from server.domains import feedback_center
    client, _ = api
    def unavailable(*args):
        raise RuntimeError("unavailable")
    monkeypatch.setattr(feedback_center, "collect_snapshot", unavailable)
    response = client.post("/api/v1/feedback/draft", json={"category": "下载", "user_note": "页面无响应"})
    assert response.is_success
    assert response.json()["snapshot"]["diagnostics_status"] == "unavailable"
    assert "页面无响应" in response.json()["markdown"]


def test_feedback_model_http_deadline_cancels_request(api, monkeypatch):
    import asyncio
    import time
    import httpx
    import pytest
    _, ctx = api
    cancelled = []
    async def delayed(request):
        try:
            await asyncio.sleep(2)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        return httpx.Response(200, json={})
    monkeypatch.setattr(ctx.llm, "_transport", httpx.MockTransport(delayed))
    start = time.monotonic()
    with pytest.raises(httpx.TimeoutException):
        ctx.llm._post_chat_bounded({"base_url": "https://example.invalid", "api_key": ""}, {}, .05)
    assert time.monotonic() - start < 1 and cancelled


def test_feedback_draft_uses_real_llm_core_with_mock_transport(api, monkeypatch):
    import json
    import httpx
    client, ctx = api
    requests = []
    async def response(request):
        requests.append(json.loads(request.content))
        body = json.dumps(dict(title="保存目录错误", phenomenon="位置不对", steps="选择下载", expected="保存到所选目录"))
        return httpx.Response(200, json={"choices": [{"message": {"content": body}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 50, "completion_tokens": 30}})
    monkeypatch.setattr(ctx.llm.cfg, "base_url", "https://example.invalid")
    monkeypatch.setattr(ctx.llm, "_transport", httpx.MockTransport(response))
    result = client.post("/api/v1/feedback/draft", json={"category": "下载", "user_note": "token=privatevalue"})
    assert result.is_success and result.json()["used_ai"] is True
    assert len(requests) == 1 and "privatevalue" not in json.dumps(requests)


def test_feedback_retention_removes_expired_screenshot(api):
    import json
    client, ctx = api
    assert client.get("/api/v1/feedback/history").is_success
    directory = ctx.settings.assets_dir / "feedback_reports"
    directory.mkdir(parents=True, exist_ok=True)
    filename = "FB-20250101-aaaaaaaaaaaa-0.webp"
    (directory / filename).write_bytes(b"old")
    with ctx.db.user_db() as c:
        for i in range(100):
            report_id = f"FB-20250101-{i:012x}"
            images = [filename] if i == 0 else []
            c.execute("INSERT INTO feedback_reports VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (report_id, 1, "admin", "test", "old", "", "", "", "{}",
                       json.dumps(images), 0, "submitted", f"2025-01-01T00:{i // 60:02}:{i % 60:02}Z"))
    response = client.post("/api/v1/feedback/submit", json={"category": "test", "user_note": "new",
                           "title": "new", "markdown": "new", "include_logs": False})
    assert response.is_success and not (directory / filename).exists()
    with ctx.db.user_db() as c:
        assert c.execute("SELECT count(*) FROM feedback_reports").fetchone()[0] == 100
    bad = client.post("/api/v1/feedback/submit", json={"category": "test", "user_note": "",
                      "title": "bad", "markdown": "bad", "screenshots": ["invalid"]})
    assert bad.status_code == 400
    with ctx.db.user_db() as c:
        assert c.execute("SELECT count(*) FROM feedback_reports").fetchone()[0] == 100


def test_isolated_http_feedback_and_intake(tmp_path):
    import secrets
    import socket
    import threading
    import time

    import httpx
    import uvicorn
    from server.app import create_app
    from server.config import AveraSettings

    app = create_app(AveraSettings(db_dir=tmp_path / "db", assets_dir=tmp_path / "assets",
                                   plugins_dir=tmp_path / "plugins", signing_secret=secrets.token_hex(32),
                                   discovery_enabled=False, sandbox_mode=True))
    sock = socket.socket()
    sock.bind(("localhost", 0))
    sock.listen(32)
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, lifespan="off"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.01)
        assert server.started
        with httpx.Client(base_url=f"http://localhost:{port}", trust_env=False, timeout=10) as client:
            credentials = {"username": "admin", "password": secrets.token_urlsafe(24)}
            assert client.post("/api/v1/auth/setup", json=credentials).is_success
            login = client.post("/api/v1/auth/login", json=credentials)
            client.headers["Authorization"] = "Bearer " + login.json()["bearer_token"]
            snapshot = client.get("/api/v1/feedback/snapshot")
            assert snapshot.is_success and "health_summary" in snapshot.json()
            draft = client.post("/api/v1/feedback/draft", json={"category": "下载", "user_note": "目录不对"})
            assert draft.is_success and draft.json()["markdown"]
            data = draft.json()
            receipt = client.post("/api/v1/feedback/submit", json={"category": "下载", "user_note": "目录不对", "title": data["title"], "markdown": data["markdown"]})
            assert receipt.is_success
            report = client.get("/api/v1/feedback/reports/" + receipt.json()["report_id"])
            assert report.is_success and report.json()["title"] == data["title"]
            with app.state.ctx.db.user_db() as c:
                c.execute("INSERT INTO work_unresolved VALUES(1,'http-case','rss_forum','identity','无编号活动','2026-01-01')")
            assert client.get("/api/v1/pool/intake").json()["summary"]["none_count"] == 1
            item, = client.get("/api/v1/pool/intake").json()["items"]
            assert client.post("/api/v1/pool/intake/batch", json={"action": "dismiss_none", "targets": [dict(id=item["ref"], revision=item["revision"])]}).json()["dismissed"] == 1
            assert client.get("/api/v1/pool/intake").json()["total"] == 0
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
        assert not thread.is_alive()
