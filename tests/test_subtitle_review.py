"""Search, real HTML form sequence and archive checks without querying any public site."""
from collections import Counter
import io
import secrets
import threading
import time
from types import SimpleNamespace
from zipfile import ZipFile

import httpx
import pytest

from server.ai import avsubtitles_site as site
from server.ai.subtitle_providers import SubtitleCandidate
from test_subscription_inventory import _catalog, _login, _source, api

URL = "/api/v1/subtitles/explore"
NUMBER = "FERRY-054"
FILM = "/movie100/ferry-054--crossing"
TRACKS = {"12": "zh", "17": "zh", "24": "ja", "31": "en"}
LINES = {
    "12": "我们明天还会见面吗？",
    "17": "我們明天還會見面嗎？",
    "24": "また明日もよろしくお願いします。",
    "31": "Can you meet me here again tomorrow?",
}


def archive(name, data, extra=None):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr(name, data)
        if extra:
            z.writestr(*extra)
    return buf.getvalue()


def body(line):
    return "\n".join(
        f"{i+1}\n00:{i:02d}:02,000 --> 00:{i:02d}:06,000\n{line}\n"
        for i in (0, 1, 2, 4, 50, 51)
    ).encode()


class Website:
    def __init__(self):
        self.counts = Counter()
        self.issues = {}
        self.waits = []
        self.receipts = Counter()
        self.tracks = dict(LINES)

    def __call__(self, req):
        u = req.url
        path = u.path
        self.counts[path] += 1
        assert u.scheme == "https" and u.host == "www.avsubtitles.com"
        assert req.method == "GET"
        assert req.headers["Referer"].startswith("https://www.avsubtitles.com/")
        if path in self.issues:
            error = self.issues[path]
            if isinstance(error, Exception):
                raise error
            return error
        if path == "/search_results.php":
            assert u.params.get("search") == NUMBER
            s = (f'<h1>Search results for {NUMBER}</h1><a href="{FILM}"></a>'
                 f'<a href="{FILM}"></a><a href="/movie101/ferry-0543--wrong"></a>')
        elif path == FILM:
            s = f'<h1>[{NUMBER}] Crossing</h1>' + "".join(
                f'<a href="{FILM}/subtitles/{lang}/{i}"></a>' for i, lang in TRACKS.items())
            s += '<a href="/movie83/ferry-056/subtitles/zh/42"></a>'
        elif path.startswith(FILM + "/subtitles/"):
            tid = path.split("/")[-1]
            assert req.headers["Referer"].endswith(FILM)
            s = ('<form method="GET" action="/download_page.php">'
                 f'<input name="subid" value="{tid}"><input name="revid" value="3"></form>')
            return httpx.Response(200, text=s, headers={"Set-Cookie": "viewed=yes; Path=/; Secure"})
        elif path == "/download_page.php":
            tid = u.params["subid"]
            assert req.headers["Referer"].endswith("/" + tid)
            assert "viewed=yes" in req.headers["cookie"]
            s = (f'<a id="bigbutton" href="./download_sub.php?subid={tid}&amp;revid=3">Download</a>'
                 '<script>let countdown=2; setInterval(() => { countdown--; if(countdown < 0){} },1000);</script>')
        else:
            assert path == "/download_sub.php"
            tid = u.params["subid"]
            assert req.headers["Referer"].endswith("download_page.php?" + str(u.params))
            assert "viewed=yes" in req.headers["cookie"]
            self.receipts[tid] += 1
            data = archive(NUMBER + "." + TRACKS[tid] + ".srt", body(self.tracks[tid]))
            return httpx.Response(200, content=data, headers={"Content-type": "application/zip"})
        return httpx.Response(200, text=s)


@pytest.fixture()
def flow(api, monkeypatch):
    client, ctx = api
    ws = Website()
    svc = ctx.subtitles
    provider = svc.providers.get("avsubtitles")
    monkeypatch.setattr(provider, "_transport", httpx.MockTransport(ws))
    monkeypatch.setattr(site, "time", SimpleNamespace(sleep=ws.waits.append))
    for p in svc.providers.all():
        if p is not provider:
            monkeypatch.setattr(p, "search", lambda _q: [])
    yield client, ctx, ws
    svc.review.close()


def start(c, **query):
    out = c.post(URL, json=query or dict(lab=True, q=NUMBER))
    assert out.status_code == 200, out.text
    assert "no-store" in out.headers["cache-control"]
    return out.json()["id"]


def poll(c, sid, done=lambda x: not x["running"]):
    deadline = time.monotonic() + 8
    while True:
        response = c.get(f"{URL}/{sid}")
        assert response.is_success, response.text
        r = response.json()
        if done(r):
            return r
        assert time.monotonic() < deadline, r
        time.sleep(.035)


def action(c, sid, key, op="check"):
    return c.post(f"{URL}/{sid}/action", json=dict(key=key, op=op))


def test_trial_clicks_language_variants_and_temporary_storage(flow):
    c, ctx, ws = flow
    sid = start(c)
    assert start(c) == sid
    result = poll(c, sid)
    assert result["providers"][0]["counts"] == {"zh": 2, "ja": 1, "en": 1}, result
    assert len(result["items"]) == 4
    for row in result["items"]:
        assert row["score_kind"] == "meta" and "ref" not in row
        key = row["id"]
        assert action(c, sid, key, "save").status_code == 409
        for _ in range(2):
            assert action(c, sid, key).is_success
        result = poll(c, sid)
        data = next(x for x in result["items"] if x["id"] == key)
        assert data["state"] == "verified", data
        assert data["detail"]["dialogue"] == 6
        assert data["detail"]["longest_gap"] == 2756
        assert data["detail"]["duration_known"] is False
        assert data["detail"]["language_ratio"] == 1
        assert data["score_kind"] == "full"
        assert data["lang_tag"] == {"12": "chs", "17": "cht", "24": "jpn", "31": "eng"}[data["name"].split(".")[1]]
        assert action(c, sid, key, "save").is_success
        assert action(c, sid, key, "save").is_success
    assert ws.receipts == Counter({k: 1 for k in TRACKS}) and ws.waits == [1] * 12
    assert c.get(URL + "/trials").json()["items"] == [dict(q=NUMBER, id=sid, saved=4)]
    assert all(row["state"] == "saved" for row in poll(c, sid)["items"])
    assert c.delete(URL + "/" + sid).is_success
    assert c.get(URL + "/" + sid).status_code == 404
    with ctx.db.user_db() as db:
        for table in ("subtitle_owned", "subtitle_item", "subtitle_version"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
    with ctx.db.catalog_db() as db:
        assert not db.execute("SELECT 1 FROM catalog_items WHERE number=?", (NUMBER,)).fetchone()


def test_save_owned_only_reuses_existing_user_track(flow):
    c, ctx, ws = flow
    iid = _catalog(ctx, NUMBER)
    _source(ctx, iid, "movie")
    assert c.post(URL, json=dict(item_id=iid, q="OTHER-002")).status_code == 409
    assert c.post(URL, json=dict(lab=True, item_id=iid, q=NUMBER)).status_code == 409
    assert not ws.counts
    sid = start(c, item_id=iid, lang="ja")
    result = poll(c, sid)
    assert len(result["items"]) == 1, result
    key = result["items"][0]["id"]
    assert action(c, sid, key).is_success
    assert poll(c, sid)["items"][0]["state"] == "verified"
    original = ctx.subtitles._store_cached_subtitle(
        body(LINES["24"]), canonical_key=NUMBER, source="import", filename="mine.srt", analysis_only=False)
    for _ in range(2):
        out = action(c, sid, key, "save")
        assert out.status_code == 200 and out.json()["items"][0]["state"] == "saved", out.text
    assert ws.receipts == {"24": 1}
    with ctx.db.user_db() as db:
        assert db.execute("SELECT COUNT(*) FROM subtitle_version").fetchone()[0] == 1
        assert tuple(db.execute("SELECT source,analysis_only FROM subtitle_owned").fetchone()) == ("import", 0)
        assert db.execute("SELECT subtitle_id FROM subtitle_item").fetchone()[0] == original["id"]
    assert c.delete(URL + "/" + sid).status_code == 409
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET number='OTHER-002' WHERE id=?", (iid,))
    assert c.get(URL + "/" + sid).status_code == 409


def test_partial_results_do_not_wait_for_slow_source_and_do_not_leak(flow, monkeypatch):
    c, ctx, ws = flow
    wait = threading.Event()
    def slow(q):
        wait.wait(8)
        raise httpx.ReadTimeout("private location")
    provider = next(p for p in ctx.subtitles.providers.all() if p.provider_id != "avsubtitles" and p.enabled_by_default)
    monkeypatch.setattr(provider, "search", slow)
    iid = _catalog(ctx, NUMBER)
    sid = start(c, item_id=iid)
    try:
        r = poll(c, sid, lambda x: bool(x["items"]))
        assert r["running"]
        assert "ref" not in r["items"][0]
    finally:
        wait.set()
    r = poll(c, sid)
    state = lambda: next(x for x in r["providers"] if x["id"] == provider.provider_id)
    assert state()["state"] == "timeout" and "private" not in str(r)
    monkeypatch.setattr(provider, "search", lambda q: [SubtitleCandidate(
        provider=provider.provider_id, name="other.srt", lang="日文", ext="srt", ref_payload={"file": "a"})])
    assert action(c, sid, provider.provider_id, "retry").is_success
    r = poll(c, sid)
    assert state()["state"] == "ready" and len(r["items"]) == 5, r
    assert ws.counts["/search_results.php"] == 1


def test_trial_is_scoped_and_expiring(flow):
    c, ctx, ws = flow
    sid = start(c)
    key = poll(c, sid)["items"][0]["id"]
    for role in ["admin", "viewer"]:
        cred = {"username": "other" + role, "password": secrets.token_urlsafe(16)}
        ctx.auth.create_user(**cred, role=role)
        headers = _login(c, cred)
        url = f"{URL}/{sid}"
        assert c.get(url, headers=headers).status_code == 404
        assert c.post(url + "/action", json={"key": key, "op": "check"}, headers=headers).status_code == 404
        assert c.delete(url, headers=headers).status_code in (403, 404)
        if role == "viewer":
            assert c.post(URL, json={"lab": True, "q": NUMBER}, headers=headers).status_code == 403
        else:
            assert c.get(URL + "/trials", headers=headers).json() == {"items": []}
    ctx.subtitles.review.sessions[sid].expires = 0
    assert c.get(URL + "/" + sid).status_code == 404
    assert not ws.receipts


@pytest.mark.parametrize("problem,expected", [
    (httpx.Response(200, text="<h1>Search</h1>"), "changed"),
    (httpx.Response(200, text="<h1>Search results</h1><a href='/movie813/ferry-0543'>x</a>"), "empty"),
    (httpx.Response(200, text="<h1>Search results</h1>No matching movies"), "empty"),
    (httpx.Response(200, text="<h2>Search results</h2><p>Verify you are human</p>"), "captcha"),
    (httpx.Response(302, headers={"Location": "https://example.org/test"}), "changed"),
    (httpx.Response(403), "captcha"),
    (httpx.Response(429, headers={"Retry-After": "300"}), "limited"),
])
def test_bad_or_empty_site_is_not_success(problem, expected):
    from server.ai.subtitle_providers import AvsubtitlesSubtitleProvider
    ws = Website()
    ws.issues["/search_results.php"] = problem
    provider = AvsubtitlesSubtitleProvider(transport=httpx.MockTransport(ws))
    if expected == "empty":
        assert provider.search(NUMBER) == []
    else:
        with pytest.raises(site.SiteIssue) as err:
            provider.search(NUMBER)
        assert err.value.state == expected
    if expected == "limited":
        with pytest.raises(site.SiteIssue):
            provider.search(NUMBER)
    assert ws.counts == {"/search_results.php": 1}


@pytest.mark.parametrize("problem", [
    (FILM, "<h1>[FERRY-0543] Different</h1>"),
    (FILM + "/subtitles/ja/24", '<form action="/download_page.php"><input name="subid" value="3"><input name="revid" value="7"></form>'),
    ("/download_page.php", '<a href="https://example.org/upload" id="bigbutton">x</a>'),
    ("/download_page.php", '<a href="./download_sub.php?subid=24&amp;revid=3" id="bigbutton">x</a>'),
    ("/download_sub.php", "<html>verify</html>"),
    ("/download_sub.php", archive("../" + NUMBER + ".ja.srt", b"text")),
    ("/download_sub.php", archive(NUMBER + ".en.srt", b"text")),
    ("/download_sub.php", archive("FERRY-0543.ja.srt", b"text")),
    ("/download_sub.php", archive(NUMBER + ".ja.srt", b"text", (NUMBER + ".jpn.srt", b"more"))),
])
def test_invalid_relationships_cannot_download(monkeypatch, problem):
    from server.ai.subtitle_providers import AvsubtitlesSubtitleProvider
    ws = Website()
    ws.issues[problem[0]] = httpx.Response(200, content=problem[1])
    monkeypatch.setattr(site, "time", SimpleNamespace(sleep=ws.waits.append))
    provider = AvsubtitlesSubtitleProvider(transport=httpx.MockTransport(ws))
    with pytest.raises(site.SiteIssue):
        items = provider.search(NUMBER)
        provider.download(next(item.ref_payload for item in items if item.lang == "日语"))
    assert ws.counts["/download_sub.php"] == int(problem[0] == "/download_sub.php")


def test_wrong_body_language_and_blank_content_never_saved(flow):
    c, ctx, ws = flow
    sid = start(c, lab=True, lang="en", q=NUMBER)
    row = poll(c, sid)["items"][0]
    for wrong in [LINES["24"], "123456", "[Music]"]:
        ws.tracks["31"] = wrong
        assert action(c, sid, row["id"]).is_success
        failed = poll(c, sid)["items"][0]
        assert failed["state"] == "failed" and "receipt" not in failed
        assert action(c, sid, row["id"], "save").status_code == 409
    assert not any(ctx.subtitles.subtitles_dir.glob("*.srt"))


def test_old_score_followed_by_save_reuses_checked_bytes_and_owner_scope(flow):
    c, ctx, ws = flow
    iid = _catalog(ctx, NUMBER)
    _source(ctx, iid, "movie")
    root = "/api/v1/subtitles"
    found = c.get(root + "/search", params={"canonical_key": NUMBER}).json()["items"]
    assert len(found) == 4
    rows = c.post(root + "/score", json={"canonical_key": NUMBER, "items": found}).json()["items"]
    assert {row["lang_tag"] for row in rows} == {"cht", "chs", "jpn", "eng"}
    row = next(row for row in rows if row["lang_tag"] == "eng")
    assert row["score_kind"] == "full"
    assert not ctx.subtitles.review.recalled(2, NUMBER, "avsubtitles", row["ref"])
    for _ in range(2):
        result = c.post(root + "/save", json=dict(canonical_key=NUMBER, **row))
        assert result.status_code == 200, result.text
        assert result.json()["lang"] == "eng"
    assert ws.receipts == Counter({k: 1 for k in TRACKS})
    other = "FERRY-552"
    _catalog(ctx, other)
    assert c.post(root + "/save", json=dict(canonical_key=other, **row)).status_code == 400
    assert ws.receipts == Counter({k: 1 for k in TRACKS})


def test_batch_and_single_choose_chinese_across_sites_before_japanese(flow, monkeypatch):
    from server.providers.base import upsert_catalog_item
    c, ctx, ws = flow
    with ctx.db.catalog_db() as db:
        for ck in ("first", "second"):
            upsert_catalog_item(db, canonical_key=ck, number=NUMBER, title="渡船", runtime_sec=1200)
    from test_subtitle_priority import transcript
    slow = ctx.subtitles.providers.get("xunlei")
    monkeypatch.setattr(slow, "search", lambda q: [SubtitleCandidate(
        provider="xunlei", name=NUMBER+".chs.srt", lang="中文", ext="srt", ref_payload={"cut": "short"})])
    monkeypatch.setattr(slow, "download", lambda ref: transcript("不完整", short=True))
    ws.tracks["12"] = LINES["12"]
    # The same source contains two Chinese editions, only the second matches the full cut.
    old = body
    monkeypatch.setitem(globals(), "body", lambda line: transcript(line) if line == LINES["17"] else old(line))
    first = ctx.subtitles.auto_match_one("first", min_score=40)
    assert first["saved"] and first["provider"] == "avsubtitles", first
    assert ws.receipts == {"12": 1, "17": 1}
    tid = ctx.subtitles.auto_create_task(["second"], min_score=40)["task_id"]
    deadline = time.monotonic() + 8
    while True:
        result = ctx.subtitles.auto_get_task(tid)
        if result["state"] != "queued" and result["state"] != "running":
            break
        assert time.monotonic() < deadline
        time.sleep(.03)
    assert result["state"] == "done" and result["results"][0]["provider"] == "avsubtitles", result
    assert result["results"][0]["subtitle_id"] == first["subtitle_id"]
    assert ws.receipts == {"12": 2, "17": 2}


def test_download_daily_notice_stops_same_site_across_reviews_and_restart(flow):
    from server.ai.subtitle_providers import AvsubtitlesSubtitleProvider

    c, ctx, ws = flow
    sid = start(c)
    cards = poll(c, sid)["items"]
    assert action(c, sid, cards[0]["id"]).is_success
    assert poll(c, sid)["items"][0]["state"] == "verified"
    ws.issues["/download_sub.php"] = httpx.Response(
        200, text="<html><h1>You have reached the <b>download limit</b> for today.</h1></html>")
    assert action(c, sid, cards[1]["id"]).is_success
    result = poll(c, sid)
    status = result["providers"][0]
    assert status["state"] == "limited" and status["retry_after"] >= 86390
    assert status["counts"] == {"zh": 2, "ja": 1, "en": 1}
    assert "次数" in status["message"] and "_until" not in status
    assert [x["state"] for x in result["items"]].count("failed") == 1
    counts = ws.counts.copy()
    assert action(c, sid, cards[2]["id"]).status_code == 409
    assert action(c, sid, "avsubtitles", "retry").status_code == 409
    assert action(c, sid, cards[0]["id"], "save").is_success
    sid2 = start(c, q=NUMBER, lab=True, lang="ja")
    assert poll(c, sid2)["providers"][0]["state"] == "limited"
    other = AvsubtitlesSubtitleProvider(transport=httpx.MockTransport(ws))
    other.bind_limits(ctx.subtitles.db)
    deadline = other._limited_until
    for _ in range(2):
        with pytest.raises(site.SiteIssue, match="次数") as hold:
            other.search(NUMBER)
        assert hold.value.retry_after >= 86390 and other._limited_until == deadline
    assert ws.counts == counts
    other._limited_until = time.monotonic() - 1
    assert len(other.search(NUMBER)) == 4


def test_local_wait_does_not_extend_or_shorten_source_delay():
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime
    from server.ai.subtitle_providers import AvsubtitlesSubtitleProvider

    ws = Website()
    future = format_datetime(datetime.now(timezone.utc) + timedelta(hours=2), usegmt=True)
    ws.issues["/search_results.php"] = httpx.Response(429, headers={"Retry-After": future})
    provider = AvsubtitlesSubtitleProvider(transport=httpx.MockTransport(ws))
    with pytest.raises(site.SiteIssue) as original:
        provider.search(NUMBER)
    assert 7190 <= original.value.retry_after <= 7201
    deadline = provider._limited_until
    for _ in range(2):
        with pytest.raises(site.SiteIssue) as wait:
            provider.search(NUMBER)
        assert wait.value.retry_after >= 7190 and provider._limited_until == deadline
    assert ws.counts["/search_results.php"] == 1
    for raw in ("", "??", "-3"):
        assert site._delay(raw) == 0
    assert site._delay("72") == 72


@pytest.mark.parametrize("body,state", [
    ("<span>The daily download limit was reached.</span>", "limited"),
    ("<h1>Too many requests</h1>", "limited"),
    ("<p>Verify you are human</p>", "captcha"),
    ("<script>const day='daily subtitle limit'</script><h1>Ad</h1>", "changed"),
    ("<title>A day without limits</title>", "changed"),
    ("<h1>File not found</h1>", "changed"),
])
def test_html_download_is_not_a_subtitle(body, state):
    base = "https://example.org/"
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, html=body))) as client:
        with pytest.raises(site.SiteIssue) as err:
            site._read(client, base[:-1], base + "subtitle", base, limit=4096, binary=True)
        assert err.value.state == state


@pytest.mark.parametrize("line,expected", [
    ("はい、ありがとうございます。", None),
    ("我们马上去那边看看吧", "chs"),
    ("The sky is clear, let us go", "eng"),
    ("我们马上去那边看看吧\nLet's go", "chs&eng"),
])
def test_bilingual_label_needs_actual_evidence(line, expected):
    from server.ai import subtitle_evidence
    evidence = subtitle_evidence.facts([SimpleNamespace(start_ms=i*2000, end_ms=i*2000+650, text=line)
                                        for i in range(6)])
    if expected is None:
        with pytest.raises(ValueError, match="正文语言"):
            subtitle_evidence.check(evidence, "chs&eng")
    else:
        assert subtitle_evidence.check(evidence, "chs&eng") == expected
