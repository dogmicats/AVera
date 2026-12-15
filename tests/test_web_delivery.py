"""A deployment may have an old entry or old content under the new asset URL."""
from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest

from tools.verify_web_delivery import DeliveryError, verify


@pytest.fixture()
def build(tmp_path: Path):
    paths = {}
    (tmp_path / "assets").mkdir()
    for ext in ("js", "css"):
        f = tmp_path / "assets" / f"avera-app.{ext}"
        content = f"release-{ext}".encode()
        f.write_bytes(content)
        paths[f"assets/{f.name}?v={hashlib.sha256(content).hexdigest()[:20]}"] = content
    js, css = paths
    page = f'<script type="module" src="./{js}"></script><link href="./{css}" rel="stylesheet">'
    return tmp_path, page, paths


@pytest.mark.parametrize("prefix", ["/", "/avera/"])
def test_exact_browser_paths_are_compared(build, prefix):
    dist, page, paths = build
    requested = []

    def reply(req):
        assert req.method == "GET"
        assert "Authorization" not in req.headers
        requested.append(req.url.raw_path.decode())
        if req.url.path == prefix:
            return httpx.Response(200, text=page, headers={"Cache-Control": "private, no-cache"})
        return httpx.Response(200, content=paths[requested[-1].removeprefix(prefix)])

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        assert len(verify(client, "https://example.org" + prefix + "#/", dist)) == 2
    assert requested == [prefix, *(prefix + key for key in paths)]


@pytest.mark.parametrize("fault", ["entry", "cache", "js", "css", "redirect", "base", "duplicate"])
def test_no_false_success_or_following_unexpected_links(build, fault):
    dist, page, paths = build
    if fault == "entry":
        page = page.replace("?v=", "?v=old")
    if fault == "base":
        page = '<base href="https://elsewhere.invalid/">' + page
    if fault == "duplicate":
        page += '<script type="module" src="https://elsewhere.invalid/"></script>'

    def reply(req):
        assert req.url.host == "example.org"
        if req.url.path == "/":
            if fault == "redirect":
                return httpx.Response(302, headers={"Location": "https://elsewhere.invalid/"})
            return httpx.Response(
                200, text=page, headers={"Cache-Control": "max-age=86400" if fault == "cache" else "no-store"}
            )
        assert fault in {"js", "css"}
        content = paths[req.url.raw_path.decode()[1:]]
        if req.url.path.endswith("." + fault):
            content = b"!" + content[1:]  # Stale bytes can have exactly the same length.
        return httpx.Response(200, content=content)

    with httpx.Client(transport=httpx.MockTransport(reply), follow_redirects=True) as client:
        with pytest.raises(DeliveryError):
            verify(client, "https://example.org/", dist)
