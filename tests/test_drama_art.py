"""Cover references expire. Only verified local stills are allowed to outlive a check."""
import io
import json
import threading
import time

import pytest
from PIL import Image

from server.ingest import drama_art as art, drama_catalog as catalog
from server.plugins.site_adapters import SiteError, builtin, validate
from test_subscription_inventory import api

KEY = "a" * 24
URL = "https://pic.hfdqcn.cn/cover.jpeg?expires=123&signature=discard"
BOARD = catalog.BOARDS["ai"]


def _page(url, tail=""):
    return catalog.parse_board("ai", (
        '<h1>AI成人短剧</h1><a class="card" href="/duanju/1-rain/">'
        '<h3>春日</h3><div class="meta">成人短剧</div>'
        f'<img src="/placeholder.png" data-src="{url}">{tail}</a>'
    ).encode())


def _image():
    data = io.BytesIO()
    Image.new("RGB", (600, 800), "navy").save(data, format="JPEG")
    return data.getvalue()


def _wait(cache):
    deadline = time.monotonic() + 4
    while cache.pending and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not cache.pending


def test_only_bound_card_image_survives_parsing_but_never_serialization():
    page = _page(URL)
    assert page.covers == {page[0]["key"]: URL}
    assert "discard" not in json.dumps(page)
    assert "cdn" not in json.dumps(page[0])
    path = "/cover.webp"
    other = _page("", '<img src="/badge.svg"/><img src="/cover.webp"/>')
    assert other.covers == {page[0]["key"]: BOARD.origin + path}
    assert not _page("", '</a><img src="/cover.webp">').covers


@pytest.mark.parametrize("bad", [
    "https://pic.hfdqcn.cn.example.org/file.jpg", "ftp://pic.hfdqcn.cn/p.jpg", "http://pic.hfdqcn.cn/p.jpg",
    "data:image/png;base64,hello", "https://x@pic.hfdqcn.cn/p.jpg", "https://[invalid/p.jpg",
    "/p.svg", "/p.mp4", "/p.jpg#q", "https://pic.hfdqcn.cn\\@example.org/p.png",
])
def test_reject_malformed_or_unrelated_reference(bad):
    assert not _page(bad).covers


def test_signed_adapter_schema_keeps_old_and_validates_new_origins():
    p = builtin("drama.ai")
    p["board"].pop("cover_origins")
    validate(p)
    for origins in (["https://covers.example.org"], []):
        p["board"]["cover_origins"] = origins
        validate(p)
    for origins in ("test", ["https://localhost"], ["https://127.0.0.1"],
                    ["https://example.org/path"], ["https://example.org"] * 2,
                    [f"https://{i}.example.org" for i in range(5)]):
        p["board"]["cover_origins"] = origins
        with pytest.raises(SiteError):
            validate(p)


def test_success_cache_refresh_invalid_and_interrupted_cleanup(tmp_path, monkeypatch):
    calls = []
    data = _image()

    def fetch(router, url, **kw):
        calls.append(url)
        assert not kw["follow_redirects"] and kw["limit"] <= (3 << 20)
        return 200, {}, data

    cache = art.DramaArt(tmp_path, None)
    monkeypatch.setattr(art, "public_fetch", fetch)
    try:
        cache.queue("ai", BOARD, {KEY: URL})
        _wait(cache)
        path = cache._file(KEY)
        with Image.open(path) as saved:
            assert saved.format == "WEBP" and saved.width <= 512 and saved.height <= 768
        original = path.read_bytes()
        cache.queue("ai", BOARD, {KEY: URL})
        _wait(cache)
        assert calls == [URL]
        monkeypatch.setattr(art, "_FRESH", 0)
        for data in (b"", b"<html>unavailable</html>", b"X" * ((3 << 20) + 1)):
            cache.queue("ai", BOARD, {KEY: URL})
            _wait(cache)
            assert path.read_bytes() == original
        data = _image()
        with monkeypatch.context() as m:
            def busy(*args):
                raise OSError
            m.setattr(art.os, "replace", busy)
            cache.queue("ai", BOARD, {KEY: URL})
            _wait(cache)
        assert path.read_bytes() == original
        assert len(calls) == 5
        assert list(cache.directory.iterdir()) == [path]
    finally:
        cache.close()


def test_disabled_or_replaced_while_fetching_discards_late_results(tmp_path, monkeypatch):
    entered, resume = threading.Event(), threading.Event()

    def slow(router, url, **kw):
        entered.set()
        assert resume.wait(5)
        return 200, {}, _image()

    monkeypatch.setattr(art, "public_fetch", slow)
    cache = art.DramaArt(tmp_path, None)
    try:
        cache.queue("ai", BOARD, {KEY: URL})
        assert entered.wait(3) and cache.pending
        cache.revoke("ai")
        assert not cache.pending
    finally:
        resume.set()
        cache.close()
    assert not cache.path(KEY)


def test_cleanup_is_scoped_and_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(art, "_COUNT", 1)
    root = tmp_path / "drama-posters"
    root.mkdir()
    for k in "ab":
        (root / ("d1-" + k * 24 + ".webp")).write_bytes(k.encode())
    extra = root / "keep.webp"
    extra.write_bytes(b"other")
    part = root / (".d1-" + KEY + "-abcdef12.part")
    part.write_bytes(b"incomplete")
    cache = art.DramaArt(tmp_path, None)
    cache.close()
    assert not part.exists() and extra.read_bytes() == b"other" and len(list(root.iterdir())) == 2


def test_first_visit_fills_gallery_and_pause_keeps_signed_local_poster(api, monkeypatch):
    c, ctx = api
    page = _page(URL)
    base = "/api/v1/short-dramas/catalog"
    checks = []

    def listing(router, name):
        checks.append(name)
        if name == "ai":
            return page
        raise catalog.Unavailable("当前来源不可用。")

    monkeypatch.setattr(catalog, "fetch_board", listing)
    monkeypatch.setattr(art, "public_fetch", lambda *a, **k: (200, {}, _image()))
    assert c.get(base).json()["items"] == [] and not checks
    assert c.post(base + "/visit", json={}).is_success
    for _ in range(150):
        state = c.get(base).json()
        if state["items"] and not state["checking"] and not state["covers_pending"]:
            break
        time.sleep(.02)
    assert state["items"] and not state["covers_pending"]
    assert "discard" not in str(state)
    with ctx.db.user_db() as conn:
        stored = conn.execute("SELECT items_json FROM drama_boards WHERE source='ai'").fetchone()[0]
    assert "discard" not in stored and "pic.hfdqcn" not in stored
    poster = state["items"][0]["poster_url"]
    assert poster.startswith("/api/v1/media/asset?") and "sig=" in poster
    assert c.get(poster).headers["content-type"] == "image/webp"
    response = c.post(base + "/setting", json={"enabled": False}).json()
    assert not response["active"] and response["items"][0]["poster_url"]
    assert c.get(response["items"][0]["poster_url"]).content == c.get(poster).content


def test_only_picture_source_and_lazy_image_attributes_in_the_same_card():
    lead = "<picture><source srcset='/small.jpg 120w, /shelf.jpg 520w'></picture>"
    assert list(_page("", lead).covers.values()) == [BOARD.origin + "/shelf.jpg"]
    assert list(_page("", f'<img data-original="{URL}"/>').covers.values()) == [URL]
    assert not _page("", '<video><source srcset="/movie.jpg 512w"></video>').covers
    assert not _page("", '<picture><source srcset="https://other.invalid/a.jpg 500w"></picture>').covers


def test_cdn_hiccup_retries_once_and_recovers_queued_items(tmp_path, monkeypatch):
    calls = []
    def interrupted(router, url, **kw):
        calls.append(url)
        if len(calls) == 1:
            raise ConnectionError("do not log this address")
        return 200, {}, _image()
    monkeypatch.setattr(art, "_RETRY_DELAY", .06)
    monkeypatch.setattr(art, "public_fetch", interrupted)
    cache = art.DramaArt(tmp_path, None)
    try:
        links = {f"{i:024x}": URL + str(i) for i in range(5)}
        cache.queue("ai", BOARD, links)
        _wait(cache)
        assert len(calls) == 6
        assert all(cache.path(k) for k in links)
        assert not cache.coverage(links)["cover_missing"]
        assert not cache._waiting
    finally:
        cache.close()


def test_permanent_error_bounded_and_revoking_cancels_delayed_reads(tmp_path, monkeypatch):
    calls = []
    def interrupted(router, url, **kw):
        calls.append(url)
        raise ConnectionError("private string")
    monkeypatch.setattr(art, "_RETRY_DELAY", .06)
    monkeypatch.setattr(art, "public_fetch", interrupted)
    cache = art.DramaArt(tmp_path, None)
    try:
        cache.queue("ai", BOARD, {KEY: URL})
        _wait(cache)
        info = cache.coverage([KEY])
        assert len(calls) == 2 and info["cover_missing"] == 1
        assert "未连通" in info["cover_issue"] and "discard" not in str(info)
        cache.revoke("ai")
        monkeypatch.setattr(art, "_RETRY_DELAY", 30)
        cache.queue("ai", BOARD, {KEY: URL})
        deadline = time.monotonic() + 2
        while cache._jobs and time.monotonic() < deadline:
            time.sleep(.01)
        old = cache._timer
        assert old and cache.pending
        cache.revoke("ai")
        cache._wake(old)
        assert not cache.pending and not cache._timer and len(calls) == 3
    finally:
        cache.close()


def test_repair_directly_from_an_already_healthy_listing_preserves_navigation(api, monkeypatch):
    c, ctx = api
    base = "/api/v1/short-dramas/catalog"
    page = _page(URL)
    image = b"not an image"
    def get(router, name):
        if name == "ai":
            return page
        raise catalog.Unavailable("当前来源不可用。")
    monkeypatch.setattr(catalog, "fetch_board", get)
    monkeypatch.setattr(art, "public_fetch", lambda *a, **k: (200, {}, image))

    def settled():
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = c.get(base).json()
            if not result["checking"] and not result["covers_pending"]:
                return result, next(b for b in result["boards"] if b["source"] == "ai")
            time.sleep(.02)
        pytest.fail("waiting for board/cover work")

    assert c.post(base + "/visit").is_success
    _, board = settled()
    assert board["cover_missing"] == 1 and board["cover_issue"] and not board["warning"]
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE drama_boards SET next_page=5 WHERE source='ai'")
        before = tuple(conn.execute("SELECT * FROM drama_boards WHERE source='ai'").fetchone())
    image = _image()
    assert c.post(base + "/retry", json={"source": "ai", "covers_only": True}).is_success
    visible, board = settled()
    assert not board["cover_missing"] and not board["cover_issue"]
    assert visible["items"][0]["poster_url"] and "discard" not in str(visible)
    with ctx.db.user_db() as conn:
        assert tuple(conn.execute("SELECT * FROM drama_boards WHERE source='ai'").fetchone()) == before
    c.post(base + "/setting", json={"enabled": False})
    assert c.post(base + "/retry", json={"source": "ai", "covers_only": True}).status_code == 409
