"""Exercise the versioned production entry and its lazy discovery graph offline."""
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


def check(dist: Path):
    page_html = (dist / "index.html").read_text(encoding="utf8")
    src = 'assets/avera-app.js"'
    assert src in page_html
    page_html = page_html.replace(src, 'assets/avera-app.js?v=fixture"')
    lazy = next((dist / "assets").glob("chunk-DiscoverPage-*.js"))
    errors, entries = [], []

    def handler(route):
        url = urlsplit(route.request.url)
        if url.hostname != "localhost":
            return route.abort()
        if url.path == "/":
            return route.fulfill(content_type="text/html", body=page_html)
        file = (dist / url.path[1:]).resolve()
        if not file.is_relative_to(dist) or not file.is_file():
            return route.fulfill(json={"items": []})
        if file.name == "avera-app.js":
            entries.append(url.query)
        return route.fulfill(path=file)

    with sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome", headless=True)
        try:
            page = browser.new_page(service_workers="block")
            page.route("**/*", handler)
            page.on("pageerror", lambda e: errors.append(str(e)[:120]))
            page.on("console", lambda m: errors.append(m.text[:120])
                    if m.type == "error" and "React" in m.text else None)
            page.add_init_script("localStorage.setItem('avera.web.transport.v2', JSON.stringify({mode:'demo'}))")
            page.goto("http://localhost/#/discover?view=creators")
            page.get_by_text("离线预览", exact=True).first.wait_for(timeout=6000)
            page.evaluate("path=>import(path).then(()=>true)", "/assets/" + lazy.name)
            page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")
            assert entries == ["v=fixture"] and not errors, (entries, errors[:3])
            assert not page.get_by_text("界面遇到了一点小问题", exact=True).count()
            print("Single production entry, lazy discovery loaded, no React error")
        finally:
            browser.close()


if __name__ == "__main__":
    check(Path(__file__).resolve().parents[1] / "apps" / "web" / "dist")
