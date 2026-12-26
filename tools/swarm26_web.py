"""Local browser regression for AI profile drafts and background job receipts.

Build apps/web first. Run python -m tools.swarm26_web --channel msedge
(or omit --channel for Playwright Chromium). Uses temporary storage only.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import expect, sync_playwright
import uvicorn


def local_only(event, args):
    if event == "socket.connect" and isinstance(args[1], tuple):
        if args[1][0] not in ("127.0.0.1", "::1"):
            raise OSError("The regression fixture only permits loopback HTTP")


@contextmanager
def running(app):
    config = uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off",
                            log_level="error", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started and time.monotonic() < deadline and thread.is_alive():
            time.sleep(.025)
        assert server.started, "Temporary server did not start"
        yield "http://127.0.0.1:" + str(server.servers[0].sockets[0].getsockname()[1])
    finally:
        server.should_exit = True
        thread.join(10)
        assert not thread.is_alive()


def login(page, base, password):
    page.goto(base, wait_until="domcontentloaded")
    modal = page.locator('[data-testid="avera-login-modal"]')
    expect(modal).to_be_visible()
    if not page.locator('input[type="password"]').count():
        page.get_by_text("admin").first.click()
    name = page.locator('input[placeholder*="用户名"], input[name="username"]').first
    if name.is_visible():
        name.fill("admin")
    page.locator('input[type="password"]').first.fill(password)
    page.locator('button[type="submit"]').first.click()
    expect(modal).to_be_hidden()


def click(page, text):
    page.get_by_role("button", name=text, exact=True).first.click()


def draft_checks(page, client, ctx, base, password):
    a, b = "https://one.invalid/v1", "https://two.invalid/v1"
    stored, draft = secrets.token_hex(20), secrets.token_hex(20)
    observed = []

    def provider(request):
        auth = request.headers.get("authorization")
        owner = "saved" if auth == "Bearer " + stored else "draft" if auth == "Bearer " + draft else "other"
        observed.append((request.url.host, owner))
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    ctx.llm._transport = httpx.MockTransport(provider)
    path = "/api/v1/llm/config"
    client.put(path, json={"base_url": a, "model": "sample", "api_key": stored,
                           "window_start_hour": 0, "window_end_hour": 24}).raise_for_status()
    login(page, base, password)
    page.goto(base + "/#/admin?tab=ai")
    url, key = page.locator("#llm-base-url"), page.locator("#llm-api-key")
    if not url.is_visible():
        click(page, "模型设置")
    expect(url).to_have_value(a)
    expect(key).to_have_value("")
    click(page, "测试连通")
    expect(page.get_by_text("连通成功", exact=False).first).to_be_visible()
    assert observed and set(observed) == {("one.invalid", "saved")}
    key.fill(draft)
    url.fill("https://ONE.invalid:443/v1///")
    assert key.input_value() == draft
    url.fill(a)
    observed.clear()
    with page.expect_response(lambda r: "test-profile" in r.url or r.url.endswith("/llm/test")):
        click(page, "测试连通")
    # A successful probe also fetches /models. Attribute that request to the
    # current draft before clearing the observations for the next provider.
    expect(page.get_by_text("连通成功", exact=False).first).to_be_visible()
    assert observed and set(observed) == {("one.invalid", "draft")}
    url.fill(b)
    assert not key.input_value(), "The draft followed a provider switch"
    expect(page.get_by_text("连通成功", exact=False)).to_have_count(0)
    observed.clear()
    with page.expect_response(lambda r: "test-profile" in r.url or r.url.endswith("/llm/test")):
        click(page, "测试连通")
    expect(page.get_by_text("连接失败", exact=False).first).to_be_visible()
    assert not observed, "An unconfigured provider received a probe"
    assert client.get(path).json()["config"]["base_url"] == a
    body = page.locator("body").inner_text()
    assert stored not in body and draft not in body
    print("PASS saved profile, typed draft, equivalent URL, changed service, persisted origin")


def seed_candidate(ctx):
    from server.db.connection import utc_now_iso
    key, now = "STORY-371", utc_now_iso()
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO catalog_items(canonical_key,number,title,content_type,created_at,updated_at) "
                   "VALUES(?,?,?,?,?,?)", (key, key, "夏の日に出会った二人の物語", "jav", now, now))
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO watch_later VALUES (1,?,?)", (key, now))
    cues = "\n\n".join(f"{i+1}\n00:{i:02}:01,000 --> 00:{i:02}:04,000\n第{i+1}次看到城市的春天。" for i in range(56))
    ctx.subtitles.save_uploaded_subtitle(key, "story.srt", cues.encode())


def one_job_two_windows(pages, base, panel, label, endpoint, owner, method, messages):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def held(*args, **kwargs):
        calls.append(1)
        entered.set()
        assert release.wait(20)
        return {"ok": True}

    for page in pages:
        page.goto(base + "/#/admin?tab=" + panel)
        expect(page.get_by_role("button", name=label, exact=True).first).to_be_enabled()
    replies = []
    with patch.object(owner, method, held):
        try:
            for page, expected in zip(pages, messages):
                with page.expect_response(lambda r: r.request.method == "POST" and urlsplit(r.url).path == endpoint) as resp:
                    click(page, label)
                assert resp.value.status == 200
                replies.append(resp.value.json())
                assert entered.wait(3)
                expect(page.get_by_text(expected, exact=False).first).to_be_visible()
            assert len(calls) == 1
            if panel == "ai":
                assert replies[0]["total"] == 1 and replies[1]["already_running"]
            else:
                assert [r["run_started"] for r in replies] == [True, False]
        finally:
            release.set()
    print("PASS", panel, "two submissions, one worker, two distinct notifications")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel")
    parser.add_argument("--frontend", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    front = args.frontend.resolve()
    if not (front / "apps/web/dist/index.html").is_file():
        parser.error("Build apps/web before running the browser regression")
    sys.addaudithook(local_only)
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="avera-ui-", ignore_cleanup_errors=True)))
        os.environ.update(AVERA_DATA_DIR=str(root), AVERA_DISCOVERY_ENABLED="0",
                          AVERA_PLUGINS_DIR=str(root / "plugins"))
        from server.app import create_app
        from server.config import AveraSettings
        with patch("server.app.REPO_ROOT", front):
            app = create_app(AveraSettings(db_dir=root / "db", assets_dir=root / "assets",
                                           plugins_dir=root / "plugins", signing_secret=secrets.token_hex(32),
                                           discovery_enabled=False, trailers_enabled=False))
        ctx = app.state.ctx
        seed_candidate(ctx)
        base = stack.enter_context(running(app))
        client = stack.enter_context(httpx.Client(base_url=base, trust_env=False, timeout=15))
        creds = {"username": "admin", "password": secrets.token_urlsafe(24)}
        client.post("/api/v1/auth/setup", json=creds).raise_for_status()
        auth = client.post("/api/v1/auth/login", json=creds).raise_for_status().json()
        client.headers["Authorization"] = "Bearer " + auth["bearer_token"]
        driver = stack.enter_context(sync_playwright())
        browser = driver.chromium.launch(channel=args.channel, headless=True)
        stack.callback(browser.close)
        context = browser.new_context(viewport={"width": 1366, "height": 860}, service_workers="block")
        context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
        context.set_default_timeout(9000)
        pages = [context.new_page(), context.new_page()]
        errors = []
        for page in pages:
            page.on("pageerror", lambda e: errors.append(type(e).__name__))
        draft_checks(pages[0], client, ctx, base, creds["password"])
        pages[0].reload()
        one_job_two_windows(pages, base, "ai", "开始拆解 20 部", "/api/user/chapters/backfill/start",
                            ctx.subtitles, "analyze_chapters", ("已启动 1 部后台剧情拆解", "已有剧情拆解任务在运行"))
        one_job_two_windows(pages, base, "ai", "开始补译 30 部", "/api/v1/translate/backfill/start",
                            ctx.translator, "_run_batch", ("已启动 1 部后台中文补译", "已有中文补译任务在运行"))
        one_job_two_windows(pages, base, "subtitles", "立即巡检一轮", "/api/v1/subtitles/autopilot",
                            ctx.caretaker, "run_job", ("已启动一轮后台自动补字幕巡检", "后台自动补字幕巡检已在运行"))
        assert not errors, errors


if __name__ == "__main__":
    main()
