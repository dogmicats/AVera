"""Exercise the actual radar route offline, with synthetic data and no task endpoints."""
import os
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / "apps" / "web"
ENTRY = """
import '@/styles/amane.css';
import {createRoot} from 'react-dom/client';
import {MemoryRouter} from 'react-router-dom';
import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
import {ErrorBoundary} from '@/components/ErrorBoundary';
import {RadarPage} from '@/pages/RadarPage';
import {transport} from '@/adapters/transport';
transport.setConfig({mode:'proxy',serverBase:'.'});
const client = new QueryClient({defaultOptions:{queries:{retry:false}}});
window.refreshRadar = () => client.invalidateQueries();
createRoot(document.querySelector('main')!).render(
  <QueryClientProvider client={client}>
    <MemoryRouter initialEntries={['/radar?actor_id=1']}>
      <ErrorBoundary><RadarPage/></ErrorBoundary>
    </MemoryRouter>
  </QueryClientProvider>
);
"""


def check(browser, base, width, name):
    page = browser.new_page(viewport=dict(width=width, height=850))
    page.set_default_timeout(8000)
    errors, writes = [], []
    page.on("pageerror", lambda err: errors.append(str(err)))
    items = [dict(id=i, number=f"TEST-{i}", actor_id=1, actor_name="样例", title="测试",
                  collection=True, bucket="missing_old" if i > 103 else "missing_new",
                  pick_state="unlisted", cover="/img-0", stills=["/img-backup"])
             for i in range(101, 344)]

    def intercept(route):
        req = route.request
        url = urlsplit(req.url)
        if req.method != "GET":
            writes.append(url.path)
            return route.abort()
        if not req.url.startswith(base + "/"):
            return route.abort()
        if url.path.endswith("/appStore.tsx"):
            return route.fulfill(content_type="text/javascript", body="""
              const app = {captureSession:()=>()=>true, authUser:{role:'admin',id:1,username:'sample'},
                transportCfg:{mode:'proxy'},connected:true,prefs:{ambientGlow:false}, pushToast:()=>{}}; export const useApp=()=>app;
              export const getAccountSessionKey=()=> 'sample';
              export const AppProvider=()=>null;
            """)
        if req.resource_type == "image" and "/img-" not in url.path and not url.path.endswith("/broken"):
            return route.abort()
        if url.path.endswith("/broken"):
            return route.fulfill(status=404, body="")
        if "/img-" in url.path:
            return route.fulfill(content_type="image/svg+xml",
                                 body='<svg xmlns="http://www.w3.org/2000/svg" width="60" height="60"/>')
        if "/api/" in url.path and "/src/" not in url.path:
            url = url._replace(path=url.path[url.path.index('/api/'):])
        else:
            return route.continue_()
        if url.path == "/api/user/radar":
            tab = parse_qs(url.query)["tab"][0]
            return route.fulfill(json=dict(
                ok=True, follows=[dict(actor_id=1, actor_name="样例")],
                collection=dict(total=len(items), owned=0, review=0, folded=0),
                tab_counts=dict(all=len(items), missing_new=3, missing_old=len(items)-3),
                items=[v for v in items if tab == "all" or tab == v["bucket"]]))
        return route.fulfill(json=dict(items=[], channels=[], subscriptions=[], services=[], routes={}))

    page.route("**/*", intercept)
    try:
        page.goto(f"{base}/{name}/sample.html")
        cards = page.locator("article").filter(has_text="TEST-")
        for _ in range(6):
            page.get_by_text("加载更多 · 已加载", exact=False).first.click()
        assert cards.count() == 243
        last = cards.last
        last.scroll_into_view_if_needed()
        last.locator("img").evaluate("img=>img.decode()")
        wrap = """node => {
            const wrap = document.createElement('span');
            node.replaceWith(wrap);
            wrap.appendChild(node);
        }"""
        for cover, expected in (("/img-1", "img-1"), ("/broken", "img-backup")):
            last.locator("img").evaluate(wrap)
            items[-1]["cover"] = cover
            page.evaluate("window.refreshRadar()")
            last.locator(f'img[src$="{expected}"]').wait_for()
            assert cards.count() == 243
        last.evaluate(wrap)
        items.pop()
        page.evaluate("window.refreshRadar()")
        page.get_by_text("TEST-343", exact=True).first.wait_for(state="detached")
        page.get_by_text("TEST-342", exact=True).first.wait_for()
        assert cards.count() == 242
        # Repeat interference. Only a manual retry should restore the grid this time.
        last.evaluate(wrap)
        items.pop()
        page.evaluate("window.refreshRadar()")
        page.get_by_text("重新显示卡片", exact=True).click()
        page.get_by_text("TEST-341", exact=True).first.wait_for()
        assert cards.count() == 241
        page.get_by_label("新作 3", exact=True).click()
        page.get_by_text("TEST-104", exact=True).first.wait_for(state="detached")
        assert cards.count() == 3
        page.get_by_label("旧作 238", exact=True).click()
        page.get_by_text("TEST-104", exact=True).first.wait_for()
        assert cards.count() == 36
        page.get_by_label("全部缺片 241", exact=True).click()
        page.get_by_text("TEST-101", exact=True).first.wait_for()
        assert cards.count() == 36
        assert not errors and not writes, (errors, writes)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        print(width, "243 cards, cover refresh, fallback, 242 automatic, 241 manual, new/old/all, zero writes")
    except Exception:
        print(page.locator("body").inner_text()[:90], errors[:2], writes)
        raise
    finally:
        page.close()


def main():
    with tempfile.TemporaryDirectory(dir=WEB) as tmp:
        entry = Path(tmp)
        (entry / "fixture.tsx").write_text(ENTRY, encoding="utf-8")
        (entry / "sample.html").write_text(
            '<meta charset="utf-8"><main></main><script type="module" src="./fixture.tsx"></script>',
            encoding="utf-8")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            ["node", "node_modules/vite/bin/vite.js", "--host", "127.0.0.1", "--port", str(port), "--strictPort"],
            cwd=WEB, env=dict(os.environ, AVERA_SERVER_TARGET="http://127.0.0.1:1"),
            stdout=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            for _ in range(40):
                if server.poll() is not None:
                    raise RuntimeError("Vite exited")
                try:
                    urllib.request.urlopen(f"{base}/{entry.name}/sample.html", timeout=.5).close()
                    break
                except OSError:
                    time.sleep(.2)
            else:
                raise RuntimeError("Vite unavailable")
            with sync_playwright() as engine:
                browser = engine.chromium.launch(channel="chrome", headless=True)
                for width in (1280, 390):
                    check(browser, base, width, entry.name)
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=8)


if __name__ == "__main__":
    main()
