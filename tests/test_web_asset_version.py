"""A same-version upgrade must not serve the old application from a browser / CDN cache."""
import hashlib
import os
import re
import secrets
from urllib.parse import urljoin

from fastapi.testclient import TestClient

import server.app as entry
from server.config import AveraSettings


def test_public_web_entry_uses_versioned_relative_urls(tmp_path, monkeypatch):
    dist = tmp_path / "apps/web/dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    page = ('<script src="./assets/avera-app.js"></script>'
            '<link rel="stylesheet" href="./assets/avera-app.css">'
            '<link rel="icon" href="./app-icon.png">')
    (dist / "index.html").write_text(page, encoding="utf8")
    js = assets / "avera-app.js"
    css = assets / "avera-app.css"
    js.write_bytes(b"old")
    css.write_bytes(b"theme1")
    monkeypatch.setattr(entry, "REPO_ROOT", tmp_path)
    app = entry.create_app(AveraSettings(
        db_dir=tmp_path / "db", assets_dir=tmp_path / "pictures", plugins_dir=tmp_path / "plugins",
        signing_secret=secrets.token_hex(32), discovery_enabled=False, sandbox_mode=True,
    ))
    client = TestClient(app)

    def urls():
        page = client.get("/")
        assert page.status_code == 200
        assert set(page.headers["cache-control"].split(", ")) == {"no-cache", "no-store", "must-revalidate"}
        assert 'href="./app-icon.png"' in page.text
        result = re.findall(r'"(\./assets/avera-app\.(?:js|css)\?v=[a-f0-9]{20})"', page.text)
        assert len(result) == 2
        for url, path in zip(result, (js, css)):
            assert urljoin("https://example.org/avera/", url).startswith("https://example.org/avera/assets/")
            assert url.endswith(hashlib.sha256(path.read_bytes()).hexdigest()[:20])
            versioned = client.get(url)
            unversioned = client.get("/assets/" + path.name)
            assert versioned.content == unversioned.content == path.read_bytes()
            assert "immutable" in versioned.headers["cache-control"]
            assert unversioned.headers["cache-control"] == "no-cache"
        return result

    try:
        original = urls()
        prev = js.stat().st_mtime_ns
        js.write_bytes(b"new")
        os.utime(js, ns=(prev, prev + 10_000_000_000))
        updated = urls()
        assert updated[0] != original[0] and updated[1] == original[1]
        css.write_bytes(b"theme-two")
        assert urls()[1] != updated[1] and urls()[0] == updated[0]
        js.write_bytes(b"old")
        assert urls()[0] == original[0]  # Rolling back restores the exact old identifier.
        assert (dist / "index.html").read_text(encoding="utf8") == page
    finally:
        client.close()
