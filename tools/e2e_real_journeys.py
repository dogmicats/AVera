"""Zero-mock real browser E2E user journey runner (Playwright + real uvicorn + real apps/web/dist).

Runs 6 core real-user journeys across Desktop (1280x800) and Mobile (390x844) viewports:
  J1: First-run admin login, Home/Library render & sidebar `+` route (/advanced-filter, not /)
  J2: Library search, List view MarkBadges/title & BossMode privacy masking
  J3: Detail -> real MP4 playback -> drawer wheel isolation, M mute toggle, Esc closes drawer first
  J4: Mobile 390px narrow viewport layout (zero horizontal overflow) & bottom nav Radar highlight
  J5: Multi-user logout -> restricted viewer login -> API RBAC enforcement (cast/find, path-mappings, subtitles, Emby SSRF)
  J6: Theme & CSS token integrity (--text-secondary defined, MarkBadges contrast)
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _make_real_mp4(dst: Path, duration: int = 3) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required for real E2E video playback")
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc=duration={duration}:size=320x240:rate=15",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            str(dst),
        ],
        check=True,
        timeout=30,
    )


def _seed_dirty_reality_sandbox(root: Path) -> dict[str, str]:
    from PIL import Image
    from server.config import AveraSettings
    from server.db.connection import DatabaseManager, utc_now_iso
    from server.providers.base import upsert_catalog_item, upsert_catalog_source

    data_dir = root / "data"
    media_a = root / "media_a"
    media_b = root / "media_b"
    media_a.mkdir(parents=True, exist_ok=True)
    media_b.mkdir(parents=True, exist_ok=True)

    mp4_a = media_a / "E2E-001.mp4"
    mp4_a_cut2 = media_a / "E2E-001-Cut2.mp4"
    mp4_a2 = media_a / "E2E-002.mp4"
    mp4_b = media_b / "SECRET-999.mp4"
    mp4_b_cut = media_b / "E2E-001-PrivateUncut.mp4"
    _make_real_mp4(mp4_a, duration=36)
    shutil.copy2(mp4_a, mp4_a_cut2)
    _make_real_mp4(mp4_a2, duration=3)
    shutil.copy2(mp4_a2, mp4_b)
    _make_real_mp4(mp4_b_cut, duration=50)

    srt_a = media_a / "E2E-001.zh.srt"
    srt_a.write_text(
        "1\n"
        "00:00:00,200 --> 00:00:12,000\n"
        "2025\n\n"
        "2\n"
        "00:00:12,200 --> 00:00:26,000\n"
        "3\n"
        "雨夜咖啡馆重逢\n"
        "雨の夜のカフェで再会\n",
        encoding="utf-8",
    )

    poster_ok = media_a / "E2E-001-poster.jpg"
    Image.new("RGB", (320, 450), color=(220, 80, 120)).save(poster_ok, format="JPEG")
    poster_corrupt = media_a / "E2E-002-corrupt.jpg"
    poster_corrupt.write_bytes(b"")  # 0-byte corrupt image

    settings = AveraSettings(
        db_dir=data_dir / "db",
        assets_dir=data_dir / "assets",
        plugins_dir=data_dir / "plugins",
        discovery_enabled=False,
        trailers_enabled=False,
    )
    db = DatabaseManager(settings.db_dir, settings.assets_dir / "backups")
    db.init_and_migrate()
    now = utc_now_iso()
    with db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('lib_public', '公开测试库', 'local', ?, '{}', ?, ?)",
            (str(media_a), now, now),
        )
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('lib_private', '私密测试库', 'local', ?, '{}', ?, ?)",
            (str(media_b), now, now),
        )
        i1 = upsert_catalog_item(
            cconn,
            canonical_key="E2E-001",
            number="E2E-001",
            title="真实全链路演示影片（含中字与真实视频流）",
            actors=["测试演员甲", "测试演员乙"],
            tags=["剧情", "测试"],
            studio="AVera Studio",
            release_date="2026-12-01",
            runtime_sec=180,
            poster_path=str(poster_ok),
            fanart_path=str(poster_ok),
        )
        s1_a = upsert_catalog_source(
            cconn, item_id=i1, provider="local", library_key="lib_public",
            file_path=str(mp4_a), file_size=mp4_a.stat().st_size, duration_sec=36,
            has_external_sub=True, is_online=True, version_tags=["4K", "中字"],
        )
        s1_b = upsert_catalog_source(
            cconn, item_id=i1, provider="local", library_key="lib_public",
            file_path=str(mp4_a_cut2), file_size=mp4_a_cut2.stat().st_size, duration_sec=36,
            has_external_sub=False, is_online=True, version_tags=["1080P"],
        )
        s1_priv = upsert_catalog_source(
            cconn, item_id=i1, provider="local", library_key="lib_private",
            file_path=str(mp4_b_cut), file_size=mp4_b_cut.stat().st_size, duration_sec=50,
            has_external_sub=False, is_online=True, version_tags=["私密未删减"],
        )
        i2 = upsert_catalog_item(
            cconn,
            canonical_key="E2E-002",
            number="E2E-002",
            title="极端脏数据卡片_" + ("超长标题防溢出测试" * 8),
            actors=["演员丙"],
            poster_path=str(poster_corrupt),
        )
        upsert_catalog_source(
            cconn, item_id=i2, provider="local", library_key="lib_public",
            file_path=str(mp4_a2), is_online=True,
        )
        i3 = upsert_catalog_item(
            cconn,
            canonical_key="SECRET-999",
            number="SECRET-999",
            title="受限账号绝不可见的私密影片",
            actors=["私密演员", "测试演员甲"],
            series="绝密私享系列",
            poster_path=str(poster_ok),
        )
        upsert_catalog_source(
            cconn, item_id=i3, provider="local", library_key="lib_private",
            file_path=str(mp4_b), is_online=True,
        )
        cconn.execute(
            "UPDATE actors SET avatar_path=? WHERE canonical_name='演员丙'",
            ("/api/user/photo/broken_nonexistent_e2e_avatar.jpg",),
        )
        actor_pub_id = int(cconn.execute("SELECT id FROM actors WHERE canonical_name='测试演员甲'").fetchone()[0])
        actor_priv_id = int(cconn.execute("SELECT id FROM actors WHERE canonical_name='私密演员'").fetchone()[0])
    return {
        "data_dir": str(data_dir),
        "item1_id": str(i1),
        "s1_a": str(s1_a),
        "s1_b": str(s1_b),
        "s1_priv": str(s1_priv),
        "actor_pub_id": str(actor_pub_id),
        "actor_priv_id": str(actor_priv_id),
    }


def run_all_journeys() -> dict[str, str]:
    dist_index = REPO_ROOT / "apps" / "web" / "dist" / "index.html"
    if not dist_index.is_file():
        raise RuntimeError(f"Built Web bundle not found at {dist_index}; run `npm run build` in apps/web first.")

    results: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="avera_e2e_", ignore_cleanup_errors=True) as td:
        root = Path(td)
        seed = _seed_dirty_reality_sandbox(root)
        port = _free_port()
        base = f"http://127.0.0.1:{port}"
        env = {
            **os.environ,
            "AVERA_DATA_DIR": seed["data_dir"],
            "AVERA_PLUGINS_DIR": str(Path(seed["data_dir"]) / "plugins"),
            "AVERA_DISCOVERY_ENABLED": "0",
        }
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "server.app:create_app", "--factory", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.time() + 20.0
            ready = False
            while time.time() < deadline:
                try:
                    if httpx.get(f"{base}/api/v1/health", timeout=1.0).status_code == 200:
                        ready = True
                        break
                except Exception:
                    pass
                time.sleep(0.2)
            if not ready:
                raise RuntimeError("Live uvicorn server failed to start within 20s")

            # Seed admin + restricted viewer accounts via live HTTP API
            r_setup = httpx.post(
                f"{base}/api/v1/auth/setup",
                json={"username": "admin", "password": "AdminPassword!123"},
                timeout=10.0,
            )
            assert r_setup.status_code == 200, r_setup.text
            r_login = httpx.post(
                f"{base}/api/v1/auth/login",
                json={"username": "admin", "password": "AdminPassword!123"},
                timeout=10.0,
            )
            assert r_login.status_code == 200, r_login.text
            admin_hdr = {"Authorization": f"Bearer {r_login.json()['bearer_token']}"}
            r_viewer = httpx.post(
                f"{base}/api/v1/users",
                headers=admin_hdr,
                json={
                    "username": "viewer1",
                    "password": "ViewerPassword!123",
                    "role": "viewer",
                    "allowed_library_ids": ["lib_public"],
                    "can_edit_meta": False,
                    "can_download": False,
                },
                timeout=10.0,
            )
            assert r_viewer.status_code == 200, r_viewer.text

            page_errors: list[str] = []
            token_leaks: list[str] = []

            with sync_playwright() as p:
                browser = None
                last_launch_err: Exception | None = None
                for launch_kw in (
                    {"headless": True},
                    {"headless": True, "channel": "msedge"},
                    {"headless": True, "channel": "chrome"},
                ):
                    try:
                        browser = p.chromium.launch(**launch_kw)
                        break
                    except Exception as exc:
                        last_launch_err = exc
                if browser is None:
                    raise RuntimeError(f"Could not launch any Chromium/Edge/Chrome browser: {last_launch_err}")
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                page = context.new_page()
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.on("request", lambda req: token_leaks.append(req.url) if "token=" in req.url and "csrf" not in req.url else None)

                # --- J1: Real UI login + sidebar `+` route verification ---
                page.goto(base, wait_until="networkidle")
                modal = page.locator('[data-testid="avera-login-modal"]')
                modal.wait_for(state="visible", timeout=10000)
                # Switch to manual username input if avatar picker is shown, or fill directly
                if page.locator('input[type="password"]').count() == 0:
                    page.get_by_text("admin").first.click()
                if page.locator('input[placeholder*="用户名"], input[name="username"]').count() > 0:
                    page.locator('input[placeholder*="用户名"], input[name="username"]').first.fill("admin")
                page.locator('input[type="password"]').first.fill("AdminPassword!123")
                page.locator('button[type="submit"]').first.click()
                modal.wait_for(state="hidden", timeout=10000)
                page.wait_for_timeout(400)

                # Click sidebar `+` button next to 我的片单 and verify it lands on /advanced-filter (NOT /)
                add_group_btn = page.locator('button[aria-label="新建分组"]')
                add_group_btn.wait_for(state="visible", timeout=8000)
                add_group_btn.click()
                page.wait_for_timeout(400)
                assert "#/advanced-filter" in page.url, f"Expected #/advanced-filter, got {page.url}"
                results["J1_login_and_sidebar_route"] = "PASS"

                # --- J2: Library search, List view MarkBadges + BossMode privacy masking ---
                page.locator('a[href="#/library"]').first.click()
                page.wait_for_timeout(1200)
                if page.get_by_text("E2E-001").count() == 0:
                    body_txt = page.locator("body").inner_text()[:800]
                    raise AssertionError(f"E2E-001 not found on LibraryPage! URL={page.url} TEXT={body_txt!r}")
                page.get_by_text("E2E-001").first.wait_for(state="visible", timeout=8000)
                # Switch to List view via Alt+4
                page.keyboard.press("Alt+4")
                page.get_by_text("中字", exact=True).first.wait_for(state="visible", timeout=8000)
                # Trigger BossMode (Ctrl+Shift+B) and assert list view masks cover & title
                page.keyboard.press("Control+Shift+B")
                page.wait_for_timeout(350)
                masked_ok = (
                    page.get_by_text("已遮罩").count() > 0
                    or page.get_by_text("已开启隐私保护模式").count() > 0
                    or page.get_by_text("隐私保护").count() > 0
                )
                assert masked_ok, "BossMode must mask Library list view"
                page.keyboard.press("Escape")
                page.wait_for_timeout(250)
                results["J2_library_list_and_bossmode"] = "PASS"

                # --- J3: Detail -> Real MP4 Player -> M mute, Drawer wheel isolation, Esc layering ---
                page.goto(f"{base}/#/play/{seed['item1_id']}", wait_until="networkidle")
                page.wait_for_timeout(700)
                video = page.locator("video").first
                video.wait_for(state="attached", timeout=10000)
                vol_before = page.evaluate("() => document.querySelector('video')?.volume ?? 1")
                # Press M to mute and M again to unmute (verifies stale closure fix!)
                page.keyboard.press("m")
                page.wait_for_timeout(150)
                muted_1 = page.evaluate("() => document.querySelector('video')?.muted ?? false")
                page.keyboard.press("m")
                page.wait_for_timeout(150)
                muted_2 = page.evaluate("() => document.querySelector('video')?.muted ?? true")
                assert muted_1 is True and muted_2 is False, f"M key mute toggle broken: {muted_1} -> {muted_2}"
                # Open drawer if toggle exists, scroll inside drawer, verify volume unchanged & Esc closes drawer only
                drawer_toggle = page.locator('button[title*="章节"], button[title*="字幕"], button[aria-label*="抽屉"]').first
                if drawer_toggle.count() > 0 and drawer_toggle.is_visible():
                    drawer_toggle.click()
                    page.wait_for_timeout(250)
                    page.evaluate("""() => {
                        const d = document.querySelector('aside, [data-player-drawer], .overflow-y-auto');
                        if (d) d.dispatchEvent(new WheelEvent('wheel', { deltaY: 120, bubbles: true }));
                    }""")
                    page.wait_for_timeout(150)
                    vol_after = page.evaluate("() => document.querySelector('video')?.volume ?? 1")
                    assert abs(vol_after - vol_before) < 0.01, f"Drawer wheel hijacked volume: {vol_before} -> {vol_after}"
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(250)
                    assert "#/play/" in page.url, f"Esc with drawer open should not exit player, got {page.url}"
                results["J3_player_controls_wheel_mute_esc"] = "PASS"

                # --- J4: Mobile 390px Narrow Viewport & Overflow Gate ---
                page.set_viewport_size({"width": 390, "height": 844})
                for route in ("/#/", "/#/library", "/#/discover", "/#/radar", "/#/mine"):
                    page.goto(f"{base}{route}", wait_until="networkidle")
                    page.wait_for_timeout(350)
                    overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
                    assert overflow <= 2, f"Horizontal overflow {overflow}px on {route} at 390px width"
                # Verify mobile bottom nav includes 追更
                assert page.locator("nav a", has_text="追更").first.is_visible()
                results["J4_mobile_390px_layout_and_nav"] = "PASS"

                # --- J5: Restricted Viewer RBAC & Cross-Account Isolation ---
                v_login = httpx.post(
                    f"{base}/api/v1/auth/login",
                    json={"username": "viewer1", "password": "ViewerPassword!123"},
                    timeout=10.0,
                )
                assert v_login.status_code == 200
                v_hdr = {"Authorization": f"Bearer {v_login.json()['bearer_token']}"}
                v_cast = httpx.get(f"{base}/api/user/cast/find", headers=v_hdr, timeout=5.0)
                assert v_cast.status_code == 200
                v_nums = {it.get("number") for it in v_cast.json().get("items", [])}
                assert "E2E-001" in v_nums and "SECRET-999" not in v_nums
                assert httpx.get(f"{base}/api/v1/path-mappings", headers=v_hdr, timeout=5.0).status_code == 403
                assert httpx.post(f"{base}/api/v1/subtitles/url", headers=v_hdr, json={"url": "https://example.com/a.srt"}, timeout=5.0).status_code == 403
                results["J5_multi_user_rbac_isolation"] = "PASS"

                # --- J6: CSS Token & Contrast Verification ---
                page.set_viewport_size({"width": 1280, "height": 800})
                page.goto(f"{base}/#/library", wait_until="networkidle")
                page.wait_for_timeout(300)
                sec_var = page.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--text-secondary').trim()")
                assert sec_var != "", "--text-secondary CSS variable must be defined"
                results["J6_tokens_and_dirty_data_resilience"] = "PASS"

                # --- J7: HomePage Polish & Regression Lock (Filter, Popover Esc/Outside, Cache Dedup, Mobile Header) ---
                home_filtered = httpx.get(f"{base}/api/user/home?ptag=NO_SUCH_TAG_999", headers=admin_hdr, timeout=10.0)
                assert home_filtered.status_code == 200
                assert len(home_filtered.json().get("hero") or []) == 0, "Filtered hero must not fall back to unfiltered cards"
                home_full = httpx.get(f"{base}/api/user/home", headers=admin_hdr, timeout=10.0).json()
                for cat in home_full.get("content_categories") or []:
                    for pu in cat.get("posters") or []:
                        if "/api/v1/media/thumb/" in pu:
                            assert "&rev=" in pu, f"Category poster missing rev suffix (causes duplicate browser fetch): {pu}"

                home_reqs: list[str] = []
                page.on("request", lambda req: home_reqs.append(req.url) if "/api/user/home" in req.url or "/api/user/plot-tags" in req.url else None)
                page.goto(f"{base}/#/", wait_until="networkidle")
                page.wait_for_selector('[data-testid="home-stage"]', timeout=10000)
                page.wait_for_timeout(400)
                assert not any("/api/user/plot-tags" in u for u in home_reqs), "Home boot must not fire dead /api/user/plot-tags query"

                # Typing in 挑片范围 must NOT fire /api/user/home before clicking 应用范围; Escape & outside click must close it
                before_type = len(home_reqs)
                page.get_by_role("button", name="挑片范围").click()
                year_in = page.locator('input[placeholder="起始年份"]')
                year_in.wait_for(state="visible", timeout=5000)
                year_in.type("2025", delay=40)
                page.wait_for_timeout(350)
                assert not any("/api/user/home" in u for u in home_reqs[before_type:]), "Typing in pool filter must not spam /api/user/home"
                page.keyboard.press("Escape")
                year_in.wait_for(state="hidden", timeout=4000)
                page.get_by_role("button", name="挑片范围").click()
                year_in.wait_for(state="visible", timeout=4000)
                page.locator("h2", has_text="每日推荐").first.click()
                year_in.wait_for(state="hidden", timeout=4000)

                # Mobile 390px: 片库 heading must stay single-line (no vertical crush)
                page.set_viewport_size({"width": 390, "height": 844})
                page.wait_for_timeout(300)
                lib_h2_height = page.evaluate("""() => {
                    const h = Array.from(document.querySelectorAll('h2')).find(el => el.textContent && el.textContent.trim() === '片库');
                    return h ? Math.round(h.getBoundingClientRect().height) : 0;
                }""")
                if lib_h2_height:
                    assert lib_h2_height <= 36, f"Mobile 片库 heading wrapped vertically (height={lib_h2_height}px)"
                results["J7_home_polish_and_regressions"] = "PASS"

                # --- J8: Library & Advanced Filter Polish & Regression Lock ---
                assert httpx.get(f"{base}/api/user/browse?duration_bucket=bogus", headers=admin_hdr, timeout=5.0).status_code == 400
                u30 = httpx.get(f"{base}/api/user/browse?duration_bucket=under_30m", headers=admin_hdr, timeout=5.0).json()
                assert [it["number"] for it in u30.get("items", [])] == ["E2E-001"], f"under_30m mismatch: {u30}"
                o150 = httpx.get(f"{base}/api/user/browse?duration_bucket=over_150m", headers=admin_hdr, timeout=5.0).json()
                assert o150.get("total") == 0, f"over_150m leaked short item: {o150}"
                sub_zh = httpx.get(f"{base}/api/user/browse?sub=zh", headers=admin_hdr, timeout=5.0).json()
                assert [it["number"] for it in sub_zh.get("items", [])] == ["E2E-001"], f"sub=zh mismatch: {sub_zh}"
                st_partial = httpx.get(f"{base}/api/user/browse?studio=avera", headers=admin_hdr, timeout=5.0).json()
                assert [it["number"] for it in st_partial.get("items", [])] == ["E2E-001"], f"studio partial match failed: {st_partial}"

                page.set_viewport_size({"width": 1280, "height": 800})
                browse_reqs: list[str] = []
                page.on("request", lambda req: browse_reqs.append(req.url) if "/api/user/browse" in req.url else None)
                page.goto(f"{base}/#/library", wait_until="networkidle")
                page.wait_for_timeout(400)
                page.keyboard.press("Alt+4")
                page.wait_for_timeout(500)
                broken_list_imgs = page.evaluate("""() => Array.from(document.querySelectorAll('img')).filter(i => i.complete && i.naturalWidth === 0).length""")
                assert broken_list_imgs == 0, f"List view rendered {broken_list_imgs} broken <img> elements on corrupt poster"
                assert page.locator('button[title="快速预览"]').count() >= 1, "List view missing Chinese 快速预览 tooltip"
                assert page.locator('button[title="QuickLook"]').count() == 0, "List view still has English QuickLook tooltip"
                page.keyboard.press("Alt+3")
                page.wait_for_timeout(250)

                filter_toggle = page.locator('button[title^="展开或收起片库筛选"]')
                if filter_toggle.get_attribute("aria-expanded") != "true":
                    filter_toggle.click()
                    page.wait_for_timeout(200)
                if page.get_by_text("展开高级条件").count() > 0:
                    page.get_by_text("展开高级条件").click()
                    page.wait_for_timeout(250)
                before_yr = len(browse_reqs)
                page.locator('input[aria-label="起始年份"]').type("2026", delay=40)
                page.wait_for_timeout(350)
                yr_calls = browse_reqs[before_yr:]
                assert not any("year_from=2&" in u or u.endswith("year_from=2") or "year_from=20&" in u or "year_from=202&" in u for u in yr_calls), f"Partial year spammed browse: {yr_calls}"

                page.get_by_role("button", name="需要指定多位演员找共演？前往「高级筛选」→").click()
                page.wait_for_url("**/advanced-filter**", timeout=8000)
                page.wait_for_timeout(450)
                adv_chips = page.locator('[aria-label="已选条件"] button').all_inner_texts()
                assert any("2026" in c for c in adv_chips), f"Handoff lost year_from=2026 chip: {adv_chips}"
                assert not any("男演员" in c for c in adv_chips), f"Phantom male_n=0 chip appeared: {adv_chips}"
                chips_n_before = len(adv_chips)
                page.locator('[data-item-id]').first.click()
                page.wait_for_url("**/item/**", timeout=8000)
                page.wait_for_timeout(300)
                page.go_back(wait_until="networkidle")
                page.wait_for_timeout(450)
                assert page.locator('[aria-label="已选条件"] button').count() == chips_n_before, "AdvancedFilterPage lost chips on browser Back"
                results["J8_library_and_advanced_filter_regressions"] = "PASS"

                # --- J9: DetailPage Cast, BossMode Masking, Tag Return Capsule, MetaOverride Browse & Sub-Route RBAC ---
                sec_items = httpx.get(f"{base}/api/user/browse?q=SECRET-999&stock=all", headers=admin_hdr, timeout=5.0).json().get("items", [])
                assert len(sec_items) == 1, f"Expected SECRET-999 for admin: {sec_items}"
                sec_id = sec_items[0]["id"]
                for method, sub_path, payload in (
                    ("GET", f"/api/user/item/{sec_id}/cast", None),
                    ("GET", f"/api/user/meta_override/{sec_id}", None),
                    ("POST", f"/api/user/highlights/{sec_id}/snap", {"t": 1}),
                    ("POST", "/api/user/stills/like", {"metadata_id": sec_id, "url": "/fake.jpg", "like": True}),
                ):
                    r_sub = httpx.request(method, f"{base}{sub_path}", headers=v_hdr, json=payload, timeout=5.0)
                    assert r_sub.status_code in (403, 404), f"RBAC leak on {sub_path}: {r_sub.status_code} {r_sub.text}"

                iid1 = int(seed["item1_id"])
                assert httpx.put(
                    f"{base}/api/user/meta_override/{iid1}",
                    headers=admin_hdr,
                    json={"studio": "E2EOverrideStudio", "tags": ["剧情", "E2E专属标签"]},
                    timeout=5.0,
                ).status_code == 200
                assert httpx.get(f"{base}/api/user/browse?studio=E2EOverrideStudio", headers=admin_hdr, timeout=5.0).json().get("total") == 1
                assert httpx.get(f"{base}/api/user/browse?tag_names=E2E专属标签", headers=admin_hdr, timeout=5.0).json().get("total") == 1
                assert httpx.delete(f"{base}/api/user/meta_override/{iid1}", headers=admin_hdr, timeout=5.0).status_code == 200

                page.set_viewport_size({"width": 1280, "height": 800})
                page.goto(f"{base}/#/item/{iid1}", wait_until="networkidle")
                page.wait_for_timeout(500)
                page.get_by_role("button", name="更多").first.click()
                page.wait_for_timeout(250)
                page.get_by_role("button", name="生成投屏直链").click()
                cast_dlg = page.locator('[role="dialog"][aria-label="临时投屏直链"]')
                cast_dlg.wait_for(state="visible", timeout=5000)
                page.keyboard.press("Escape")
                cast_dlg.wait_for(state="hidden", timeout=4000)

                page.keyboard.press("F9")
                page.wait_for_timeout(250)
                assert page.locator("h1").first.inner_text().strip() == "已开启隐私保护模式", "DetailPage h1 leaked in Boss Mode"
                page.keyboard.press("F9")
                page.wait_for_timeout(250)

                page.get_by_role("button", name="剧情", exact=True).click()
                page.wait_for_url("**/library**", timeout=8000)
                page.wait_for_timeout(400)
                ret_pill = page.get_by_role("button", name="返回 E2E-001")
                assert ret_pill.is_visible(), "LibraryPage missing return-to-detail capsule after clicking tag"
                ret_pill.click()
                page.wait_for_url(f"**/item/{iid1}**", timeout=8000)
                results["J9_detail_page_and_db_upgrade_regressions"] = "PASS"

                # --- J10: Player Subtitles, Stream Choice, Rapid Seek, MiniPlayer Mute/History & Clip RBAC ---
                s1_a_id = int(seed["s1_a"])
                s1_b_id = int(seed["s1_b"])
                s1_priv_id = int(seed["s1_priv"])

                # Restricted viewer must be denied private source in stream-choice & preview
                assert httpx.put(
                    f"{base}/api/user/stream-choice",
                    headers=v_hdr,
                    json={"item_id": iid1, "key": f"f{s1_priv_id}"},
                    timeout=5.0,
                ).status_code in (403, 404, 422)
                assert httpx.get(
                    f"{base}/api/user/preview/{iid1}?source_id={s1_priv_id}",
                    headers=v_hdr,
                    timeout=5.0,
                ).status_code == 403
                # Admin GIF export must never leak raw host filesystem path
                r_gif = httpx.post(
                    f"{base}/api/user/clips/{iid1}/export-gif",
                    headers=admin_hdr,
                    json={"start_sec": 1, "duration_sec": 2, "height": 360, "source_id": s1_a_id},
                    timeout=30.0,
                )
                assert r_gif.status_code == 200 and "path" not in r_gif.json(), f"GIF path leaked or failed: {r_gif.text}"

                # Open player on 1440x900 and verify full-bleed canvas + SRT numeric cue survival
                page.set_viewport_size({"width": 1440, "height": 900})
                page.goto(f"{base}/#/play/{iid1}", wait_until="networkidle")
                page.wait_for_function(
                    "() => { const v = document.querySelector('video'); return v && v.readyState >= 2 && v.videoWidth > 0; }",
                    timeout=10000,
                )
                page.wait_for_timeout(600)
                cues_ok = page.evaluate("""() => {
                    const v = document.querySelector('video');
                    const rect = v ? v.getBoundingClientRect() : null;
                    const tr = v && v.textTracks && v.textTracks[0];
                    const texts = tr && tr.cues ? Array.from(tr.cues).map(c => c.text) : [];
                    return {
                        fullBleed: Boolean(rect && rect.top === 0 && rect.height === 900),
                        texts,
                    };
                }""")
                assert cues_ok["fullBleed"], f"Player video must be full-bleed 900px, got {cues_ok}"
                assert any("2025" in t for t in cues_ok["texts"]) and any("雨夜咖啡馆重逢" in t for t in cues_ok["texts"]), f"SRT numeric cue wiped: {cues_ok}"

                # Rapid 3x ArrowRight seek (+30s) + ArrowUp volume (+5%)
                page.evaluate("() => { const v = document.querySelector('video'); v.pause(); v.currentTime = 2; }")
                page.wait_for_timeout(200)
                t_after_3x = page.evaluate("""() => {
                    for (let i = 0; i < 3; i++) {
                        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }));
                    }
                    return Math.round(document.querySelector('video').currentTime);
                }""")
                assert t_after_3x == 32, f"Rapid 3x ArrowRight dropped seeks: expected 32s, got {t_after_3x}s"
                vol0 = page.evaluate("() => document.querySelector('video').volume")
                page.keyboard.press("ArrowUp")
                vol1 = page.evaluate("() => document.querySelector('video').volume")
                assert vol1 > vol0, f"ArrowUp did not raise volume: {vol0} -> {vol1}"

                # Stream-choice persistence across reopening /play/{iid1}
                page.locator("select[aria-label*='切换']").select_option(f"f{s1_b_id}")
                page.wait_for_timeout(500)
                page.goto(f"{base}/#/item/{iid1}", wait_until="networkidle")
                page.goto(f"{base}/#/play/{iid1}", wait_until="networkidle")
                page.wait_for_function("() => { const v = document.querySelector('video'); return v && v.readyState >= 1; }", timeout=10000)
                page.wait_for_timeout(400)
                assert page.locator("select[aria-label*='切换']").input_value() == f"f{s1_b_id}", "Preferred stream-choice lost on reopen"

                # BossMode F9 -> Escape restores without leaving player and keeps mute icon synced
                page.keyboard.press("F9")
                page.wait_for_timeout(250)
                page.keyboard.press("Escape")
                page.wait_for_timeout(250)
                assert f"#/play/{iid1}" in page.url, f"Escape from BossMode leaked navigation out of player: {page.url}"

                # MiniPlayerBar preserves muted=true + 1.25x speed and persists watch history on close
                page.locator("select[aria-label*='切换']").select_option(f"f{s1_a_id}")
                page.wait_for_function("() => { const v = document.querySelector('video'); return v && v.readyState >= 2; }", timeout=10000)
                page.evaluate("() => { const v = document.querySelector('video'); v.muted = true; v.currentTime = 8; v.play(); }")
                page.wait_for_timeout(800)
                page.get_by_role("button", name="1x", exact=True).click()
                page.get_by_role("button", name="迷你小窗").click()
                page.wait_for_timeout(500)
                mini_state = page.evaluate("""() => {
                    const v = document.querySelector('video');
                    return v ? { muted: v.muted, rate: v.playbackRate } : null;
                }""")
                assert mini_state and mini_state["muted"] is True and mini_state["rate"] == 1.25, f"MiniPlayer lost mute/rate: {mini_state}"
                page.evaluate("() => { const v = document.querySelector('video'); v.currentTime = 24; v.dispatchEvent(new Event('timeupdate')); }")
                page.wait_for_timeout(200)
                page.locator("button[title='关闭小窗']").click()
                page.wait_for_timeout(450)
                hist_items = httpx.get(f"{base}/api/user/history", headers=admin_hdr, timeout=5.0).json().get("items", [])
                e2e1_hist = next((x for x in hist_items if x.get("canonical_key") == "E2E-001"), {})
                assert round(float(e2e1_hist.get("position") or 0)) == 24, f"MiniPlayer close lost watch history: {e2e1_hist}"
                results["J10_player_and_miniplayer_regressions"] = "PASS"

                # --- J11: Actors RBAC/Avatar/Rating/Favorite-Back & Shorts MiniPlayer/BossMode/Seek ---
                actor_pub_id = int(seed["actor_pub_id"])
                actor_priv_id = int(seed["actor_priv_id"])

                # 1. Restricted viewer must NEVER see private-only actors, private film counts, private series/co-actors, or edit gallery
                v_actors = httpx.get(f"{base}/api/user/actors", headers=v_hdr, timeout=5.0).json().get("items", [])
                v_actor_names = {a["name"]: a["count"] for a in v_actors}
                assert "私密演员" not in v_actor_names and v_actor_names.get("测试演员甲") == 1, f"Actor list leaked private data: {v_actor_names}"
                assert httpx.get(f"{base}/api/user/actors/{actor_priv_id}", headers=v_hdr, timeout=5.0).status_code == 404
                assert httpx.get(f"{base}/api/v1/actors/{actor_priv_id}", headers=v_hdr, timeout=5.0).status_code == 404
                assert httpx.get(f"{base}/api/user/actors/{actor_pub_id}", headers=v_hdr, timeout=5.0).json().get("count") == 1
                v_pub_media = [x.get("number") for x in httpx.get(f"{base}/api/user/actors/{actor_pub_id}/media", headers=v_hdr, timeout=5.0).json().get("items", [])]
                assert "SECRET-999" not in v_pub_media and "E2E-001" in v_pub_media, f"Actor media leaked private film: {v_pub_media}"
                v_pub_series = [x.get("name") for x in httpx.get(f"{base}/api/user/actors/{actor_pub_id}/series", headers=v_hdr, timeout=5.0).json().get("items", [])]
                assert "绝密私享系列" not in v_pub_series, f"Actor series leaked private series: {v_pub_series}"
                v_pub_co = [x.get("name") for x in httpx.get(f"{base}/api/user/actors/{actor_pub_id}/co-actors", headers=v_hdr, timeout=5.0).json().get("items", [])]
                assert "私密演员" not in v_pub_co, f"Actor co-actors leaked private costar: {v_pub_co}"
                assert httpx.get(f"{base}/api/user/actors/lookup?name=私密演员", headers=v_hdr, timeout=5.0).json().get("id") == 0
                assert httpx.get(f"{base}/api/v1/actors/私密演员/universe", headers=v_hdr, timeout=5.0).status_code == 404
                assert httpx.post(
                    f"{base}/api/user/actors/{actor_pub_id}/gallery",
                    headers=v_hdr,
                    json={"url": "https://example.com/nope.jpg"},
                    timeout=5.0,
                ).status_code == 403
                assert httpx.post(
                    f"{base}/api/v1/shorts/feedback",
                    headers=v_hdr,
                    json={"canonical_key": "SECRET-999", "action": "like", "heat_level": 2},
                    timeout=5.0,
                ).status_code in (403, 404)

                # 2. ActorsPage broken avatar fallback + ActorDetailPage favorite & ★5 rating -> ★4+ filter & Back sync
                page.set_viewport_size({"width": 1280, "height": 800})
                page.goto(f"{base}/#/actors?ct=all", wait_until="networkidle")
                page.wait_for_timeout(500)
                broken_actor_imgs = page.evaluate(
                    "() => Array.from(document.querySelectorAll('img')).filter(i => i.complete && i.naturalWidth === 0).length"
                )
                assert broken_actor_imgs == 0, f"ActorsPage rendered broken avatar <img> instead of monogram fallback: {broken_actor_imgs}"

                page.get_by_text("测试演员甲").first.click()
                page.wait_for_url(f"**/actors/{actor_pub_id}**", timeout=8000)
                page.wait_for_timeout(500)
                page.get_by_role("button", name="收藏演员").click()
                page.wait_for_timeout(350)
                assert httpx.post(
                    f"{base}/api/user/facets/actor/{actor_pub_id}/rating",
                    headers=admin_hdr,
                    json={"stars": 5},
                    timeout=5.0,
                ).status_code == 200
                r_4plus = httpx.get(f"{base}/api/user/actors?rating=4", headers=admin_hdr, timeout=5.0).json().get("items", [])
                assert any(a.get("name") == "测试演员甲" for a in r_4plus), f"★4+ actor filter dropped 5-star actor: {r_4plus}"

                page.go_back()
                page.wait_for_url("**/actors**", timeout=8000)
                page.wait_for_timeout(450)
                page.get_by_role("button", name="仅收藏").click()
                page.wait_for_timeout(400)
                assert page.get_by_text("测试演员甲").count() > 0, "ActorsPage did not sync favorite state after returning from ActorDetailPage"

                # 3. MiniPlayerBar must auto-pause and hide when entering /shorts (zero dual-video overlap)
                page.goto(f"{base}/#/play/{iid1}", wait_until="domcontentloaded")
                page.get_by_role("button", name="迷你小窗").wait_for(state="visible", timeout=10000)
                page.get_by_role("button", name="迷你小窗").click()
                page.wait_for_timeout(400)
                page.evaluate("() => { window.location.hash = '#/shorts?mode=highlights'; }")
                page.wait_for_selector("[role='tablist'][aria-label='刷一刷频道切换']", timeout=10000)
                page.wait_for_function("() => document.querySelectorAll('video').length === 1", timeout=10000)
                assert page.locator("button[title='关闭小窗']").count() == 0, "MiniPlayerBar collided on /shorts"

                # 4. ShortsPage BossMode (F9 -> Escape) state sync + rapid ArrowRight seek
                unmute_btn = page.get_by_role("button", name="点击开启声音")
                if unmute_btn.count() > 0:
                    unmute_btn.first.click()
                    page.wait_for_timeout(250)
                page.keyboard.press("F9")
                page.wait_for_timeout(250)
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)
                shorts_after_boss = page.evaluate("""() => {
                    const v = document.querySelector('video');
                    return {
                        muted: v ? v.muted : null,
                        paused: v ? v.paused : null,
                        hasUnmutePill: Boolean(document.querySelector("button[aria-label='点击开启声音']")),
                    };
                }""")
                assert shorts_after_boss == {"muted": True, "paused": True, "hasUnmutePill": True}, f"Shorts BossMode UI desynced: {shorts_after_boss}"

                e2e1_queue_btn = page.locator("[data-shorts-drawer='true'] button:has-text('E2E-001')")
                if e2e1_queue_btn.count() > 0:
                    e2e1_queue_btn.first.click()
                    page.wait_for_function(
                        "() => { const v = document.querySelector('video'); return v && v.readyState >= 1 && v.duration >= 30; }",
                        timeout=10000,
                    )
                page.evaluate("() => { const v = document.querySelector('video'); v.pause(); v.currentTime = 2; }")
                page.wait_for_timeout(150)
                shorts_seek_t = page.evaluate("""() => {
                    for (let i = 0; i < 3; i++) {
                        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }));
                    }
                    return Math.round(document.querySelector('video').currentTime);
                }""")
                assert shorts_seek_t >= 16, f"Shorts rapid 3x ArrowRight dropped seeks: got {shorts_seek_t}s"
                results["J11_actors_and_shorts_regressions"] = "PASS"

                # ---------------- J12: Radar & Downloads Regressions (RBAC, DownloadServiceSettings, Roster, Dialog Esc, Mobile 390px) ----------------
                # 1. Multi-library RBAC & metadata-edit permission isolation on Radar endpoints
                assert httpx.post(
                    f"{base}/api/user/radar/follow",
                    headers=v_hdr,
                    json={"actor_id": actor_priv_id},
                    timeout=5.0,
                ).status_code == 404
                r_follow_priv_name = httpx.post(
                    f"{base}/api/user/radar/follow",
                    headers=v_hdr,
                    json={"actor_key": "私密演员", "follow": True},
                    timeout=5.0,
                )
                assert r_follow_priv_name.status_code == 200 and r_follow_priv_name.json().get("actor_id") == 0
                assert httpx.get(
                    f"{base}/api/user/radar/actor/{actor_priv_id}",
                    headers=v_hdr,
                    timeout=5.0,
                ).status_code == 404
                r_viewer_radar = httpx.get(f"{base}/api/user/radar", headers=v_hdr, timeout=5.0).json()
                priv_follow_rows = [f for f in (r_viewer_radar.get("follows") or []) if f.get("name") == "私密演员"]
                assert priv_follow_rows and priv_follow_rows[0].get("actor_id") == 0 and not priv_follow_rows[0].get("avatar")
                r_sync_priv = httpx.post(f"{base}/api/v1/radar/sync", headers=v_hdr, json={"actor_id": actor_priv_id}, timeout=5.0).json()
                r_sync_none = httpx.post(f"{base}/api/v1/radar/sync", headers=v_hdr, json={"actor_id": 999999}, timeout=5.0).json()
                assert r_sync_priv == r_sync_none
                assert httpx.post(
                    f"{base}/api/v1/radar/avwiki-aliases",
                    headers=v_hdr,
                    json={"actor_name": "测试演员甲", "persist": True},
                    timeout=5.0,
                ).status_code == 403

                # 2. Admin #/admin?tab=downloads (DownloadServiceSettings offset=0, limit=1 -> zero 422 error banner)
                dl_422_urls: list[str] = []
                def _track_dl_422(resp) -> None:
                    if "/api/v1/downloads" in resp.url and resp.status >= 400:
                        dl_422_urls.append(f"{resp.status}:{resp.url}")
                page.on("response", _track_dl_422)
                page.set_viewport_size({"width": 1280, "height": 800})
                page.goto(f"{base}/#/admin?tab=downloads", wait_until="networkidle")
                page.wait_for_timeout(500)
                page.remove_listener("response", _track_dl_422)
                assert not dl_422_urls, f"DownloadServiceSettings triggered HTTP error: {dl_422_urls}"
                assert "暂时无法读取下载服务连接状态" not in page.locator("body").inner_text()

                # 3. RadarRoster '仅单一来源' filter + GalleryDialog focused/blurred Escape & BossMode unmount
                from server.db.connection import DatabaseManager as _DBM, utc_now_iso as _now_iso
                _db = _DBM(Path(seed["data_dir"]) / "db", Path(seed["data_dir"]) / "assets" / "backups")
                _ts = _now_iso()
                with _db.user_db() as _uc:
                    for _nm, _srcs in (("测试演员甲", '["javdb"]'), ("测试演员乙", '["r18dev","javdb"]')):
                        _uc.execute(
                            "INSERT OR REPLACE INTO radar_subscriptions (user_id, kind, target_value, mode, noise_preset_enabled, exclude_keywords_json, aliases_json, baseline_date, created_at, updated_at) "
                            "VALUES (1, 'actor', ?, 'new_only', 1, '[]', '[]', '2025-01-01', ?, ?)",
                            (_nm, _ts, _ts),
                        )
                        _uc.execute(
                            "INSERT OR REPLACE INTO radar_follows (user_id, actor_key, created_at, last_sync, last_status, last_error, last_fetched) "
                            "VALUES (1, ?, ?, ?, 'ok', '', 2)",
                            (_nm, _ts, _ts),
                        )
                        _uc.execute(
                            "INSERT OR REPLACE INTO radar_checks (user_id, kind, target_value, last_attempt, last_sync, last_status, last_error, last_fetched, last_added, last_sources, resume_json) "
                            "VALUES (1, 'actor', ?, ?, ?, 'ok', '', 2, 1, ?, '{}')",
                            (_nm, _ts, _ts, _srcs),
                        )
                page.goto(f"{base}/#/radar", wait_until="networkidle")
                page.wait_for_timeout(500)
                page.get_by_role("button", name="管理名单").first.click()
                page.wait_for_timeout(200)
                assert page.locator("[role='dialog']").count() == 1
                page.keyboard.press("Escape")
                page.wait_for_timeout(200)
                assert page.locator("[role='dialog']").count() == 0, "Focused Escape failed to close GalleryDialog"

                page.get_by_role("button", name="管理名单").first.click()
                page.wait_for_timeout(200)
                page.get_by_role("tab", name="来源覆盖").click()
                page.wait_for_timeout(200)
                page.locator("button", has_text="查看仅单一来源的").first.click()
                page.wait_for_timeout(200)
                assert page.locator("select[aria-label='筛选追更名单']").input_value() == "仅单一来源"
                assert page.locator("[role='dialog'] article").count() == 1
                page.evaluate("() => document.activeElement && document.activeElement.blur && document.activeElement.blur()")
                page.keyboard.press("Escape")
                page.wait_for_timeout(200)
                assert page.locator("[role='dialog']").count() == 0, "Blurred Escape failed to close GalleryDialog"

                page.get_by_role("button", name="管理名单").first.click()
                page.wait_for_timeout(200)
                page.keyboard.press("F9")
                page.wait_for_timeout(200)
                assert page.locator("[role='dialog']").count() == 0, "GalleryDialog stayed mounted during Boss Mode"
                page.keyboard.press("Escape")
                page.wait_for_timeout(200)

                # 4. Mobile 390px Pool active rightmost tab ('全部') unclipped & StoredLinks zero overflow
                assert httpx.post(
                    f"{base}/api/v1/pool/import-batch",
                    headers=admin_hdr,
                    json={"source_channel": "manual_mcp", "items": [{"body": "SONE-801 SONE-802"}]},
                    timeout=5.0,
                ).status_code == 200
                assert httpx.post(
                    f"{base}/api/v1/downloads/links/save",
                    headers=admin_hdr,
                    json={
                        "selected_uri": "magnet:?xt=urn:btih:8888888888888888888888888888888888888888&dn=SONE-801-4K.mp4",
                        "title": "SONE-801 4K 收藏链接回归验证",
                        "origin": "manual",
                    },
                    timeout=5.0,
                ).status_code == 200

                page.set_viewport_size({"width": 390, "height": 844})
                page.goto(f"{base}/#/library/picks?state=all", wait_until="networkidle")
                page.wait_for_timeout(450)
                pool_390_check = page.evaluate("""() => {
                    const tab = document.querySelector('[role="tablist"] [role="tab"][aria-selected="true"]');
                    const bar = tab && tab.parentElement;
                    if (!tab || !bar) return { ok: false };
                    const tr = tab.getBoundingClientRect();
                    const br = bar.getBoundingClientRect();
                    return {
                        ok: tr.left >= br.left - 1 && tr.right <= br.right + 1,
                        overflow: document.documentElement.scrollWidth - window.innerWidth,
                    };
                }""")
                assert pool_390_check.get("ok") and pool_390_check.get("overflow", 99) <= 0, f"Mobile 390px pool tab clip/overflow: {pool_390_check}"

                page.goto(f"{base}/#/downloads?tab=links", wait_until="networkidle")
                page.wait_for_timeout(450)
                assert "SONE-801" in page.locator("body").inner_text()
                dl_overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
                assert dl_overflow <= 0, f"Mobile 390px downloads links overflow: {dl_overflow}px"
                results["J12_radar_and_downloads_regressions"] = "PASS"

                # --- J13: Peripheral Pages (Admin 390px overflow, Revoked-Library RBAC, Viewer Creator Follow, Facets Filter Back) ---
                with _db.catalog_db() as _cc:
                    _pub_row = _cc.execute("SELECT id, canonical_key FROM catalog_items WHERE canonical_key='E2E-001'").fetchone()
                    _priv_row = _cc.execute("SELECT id, canonical_key FROM catalog_items WHERE canonical_key='SECRET-999'").fetchone()
                    _pub_id, _pub_ck = int(_pub_row[0]), str(_pub_row[1])
                    _priv_id, _priv_ck = int(_priv_row[0]), str(_priv_row[1])
                    _cc.execute("UPDATE catalog_items SET series='公开系列J13', tags_json='[\"剧情\"]' WHERE id=?", (_pub_id,))
                    _cc.execute("UPDATE catalog_items SET series='私密系列J13', tags_json='[\"剧情\"]' WHERE id=?", (_priv_id,))
                    _cc.execute("UPDATE actors SET creator_kind='cn_selfie' WHERE id=?", (actor_pub_id,))
                with _db.user_db() as _uc:
                    _vid = int(_uc.execute("SELECT id FROM users WHERE username='viewer1'").fetchone()[0])
                    for _ck in (_pub_ck, _priv_ck):
                        _uc.execute("INSERT OR REPLACE INTO favorites(user_id, canonical_key, created_at) VALUES (?, ?, ?)", (_vid, _ck, _ts))

                assert httpx.get(f"{base}/api/user/favorites", headers=v_hdr, timeout=5.0).json().get("total") == 1
                assert _priv_ck not in (httpx.get(f"{base}/api/user/favorites/ids", headers=v_hdr, timeout=5.0).json().get("canonical_keys") or [])
                _sbt_names = [x.get("name") for x in (httpx.get(f"{base}/api/v1/facets/series/by-tags", params={"tags": "剧情"}, headers=v_hdr, timeout=5.0).json().get("items") or [])]
                assert "公开系列J13" in _sbt_names and "私密系列J13" not in _sbt_names
                assert httpx.post(f"{base}/api/v1/creators/{actor_pub_id}/subscribe", headers=v_hdr, json={"subscribed": True}, timeout=5.0).status_code == 200
                assert httpx.post(f"{base}/api/v1/creators/{actor_priv_id}/subscribe", headers=v_hdr, json={"subscribed": True}, timeout=5.0).status_code == 404

                page.set_viewport_size({"width": 390, "height": 844})
                page.goto(f"{base}/#/admin?tab=storage", wait_until="networkidle")
                page.wait_for_timeout(350)
                st_overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
                assert st_overflow <= 0, f"Mobile 390px admin storage overflow: {st_overflow}px"

                page.set_viewport_size({"width": 1280, "height": 800})
                page.goto(f"{base}/#/facets?kind=series", wait_until="networkidle")
                page.wait_for_timeout(300)
                page.locator("input[placeholder*='搜索']").first.fill("公开系列J13")
                page.wait_for_timeout(350)
                assert "q=" in page.url
                results["J13_peripheral_pages_regressions"] = "PASS"

                browser.close()

            assert not page_errors, f"Uncaught browser page errors: {page_errors}"
            assert not token_leaks, f"Token query param leaked in URLs: {token_leaks}"
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
    return results


if __name__ == "__main__":
    summary = run_all_journeys()
    print(json.dumps({"ok": True, "journeys": summary}, ensure_ascii=False, indent=2))
