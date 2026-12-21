"""Tests for resilient multi-source fallbacks and 4 plug-and-play plugin source hooks (N39)."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from server.ai.palette import PaletteService
from server.ai.search_and_curate import SearchAndCurateService
from server.ai.subtitles import SubtitlePlotService
from server.ai.vision import VisionIntelligenceService
from server.config import ProxyRouter
from server.db.connection import DatabaseManager
from server.ingest.sniffer import ResourceSnifferService
from server.plugins.manager import PluginManager
from server.scraper.adapters import BaseScraperAdapter, ScrapedRawRecord, SourceBlockedError
from server.scraper.engine import ScraperEngine
from server.scraper.rule_packs import RulePackManager


def _jpeg_bytes(w: int = 800, h: int = 538, color: tuple[int, int, int] = (210, 60, 120)) -> bytes:
    buf = io.BytesIO()
    image = Image.new("RGB", (w, h), color=color)
    image.paste((32, 72, 110), (w // 3, h // 4, 2 * w // 3, 3 * h // 4))
    image.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


class _StubAdapter(BaseScraperAdapter):
    def __init__(self, sid: str, rules: RulePackManager, proxy: ProxyRouter, fn: Any, *, tier: int = 0) -> None:
        super().__init__(rules, proxy)
        self.source_id = sid
        self.tier = tier
        self._fn = fn

    def source_config(self) -> dict[str, Any]:
        return {"enabled": True, "tier": self.tier, "domains": [f"https://{self.source_id}.example"], "channel": "scraper_proxy"}

    def is_enabled(self) -> bool:
        return True

    def applies_to(self, canonical_key: str) -> bool:
        return True

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        return self._fn(canonical_key)


def _setup_core(tmp_path: Path) -> tuple[DatabaseManager, RulePackManager, ProxyRouter]:
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    rules = RulePackManager(db)
    proxy = ProxyRouter()
    return db, rules, proxy


def test_cross_source_cover_relay_falls_back_on_primary_403(tmp_path: Path, monkeypatch) -> None:
    db, rules, proxy = _setup_core(tmp_path)
    assets_dir = tmp_path / "assets"

    rec_primary = ScrapedRawRecord(
        source_id="r18dev",
        canonical_key="SSIS-901",
        number="SSIS-901",
        title="Primary Title",
        fanart_url="https://broken-cdn.example/ssis901-pl.jpg",
        poster_url="https://broken-cdn.example/ssis901-ps.jpg",
    )
    rec_backup = ScrapedRawRecord(
        source_id="javdb",
        canonical_key="SSIS-901",
        number="SSIS-901",
        title="Backup Title",
        fanart_url="https://healthy-cdn.example/ssis901-cover.jpg",
        poster_url="https://healthy-cdn.example/ssis901-poster.jpg",
    )

    a1 = _StubAdapter("r18dev", rules, proxy, lambda ck: rec_primary)
    a2 = _StubAdapter("javdb", rules, proxy, lambda ck: rec_backup)
    engine = ScraperEngine(db, rules, proxy, adapters=[a1, a2], assets_dir=assets_dir)

    valid_img = _jpeg_bytes()
    attempted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempted.append(str(request.url))
        if request.url.host == "broken-cdn.example":
            return httpx.Response(403, text="Forbidden")
        return httpx.Response(200, content=valid_img, headers={"Content-Type": "image/jpeg"})

    mock_transport = httpx.MockTransport(handler)
    real_client = httpx.Client

    def patched_client(*args, **kwargs):
        kwargs["transport"] = mock_transport
        kwargs.pop("proxy", None)
        return real_client(*args, **kwargs)

    monkeypatch.setattr("server.scraper.engine.httpx.Client", patched_client)

    res = engine.scrape_number("SSIS-901", use_cache=False, persist=True)
    assert res["ok"] is True
    assert any("broken-cdn.example" in u for u in attempted)
    assert any("healthy-cdn.example/ssis901-cover.jpg" in u for u in attempted)
    assert res["poster_crop"] is not None
    assert Path(res["poster_crop"]["output_path"]).is_file()
    assert res["poster_crop"]["source_url"] == "https://healthy-cdn.example/ssis901-cover.jpg"


def test_silent_empty_streak_flags_suspect_changed_and_avoids_false_all_miss(tmp_path: Path) -> None:
    db, rules, proxy = _setup_core(tmp_path)

    block_healthy = {"on": False}

    def broken_fn(ck: str) -> ScrapedRawRecord | None:
        return None  # Simulates redesigned page returning HTTP 200 with empty parse

    def healthy_fn(ck: str) -> ScrapedRawRecord | None:
        if block_healthy["on"]:
            raise SourceBlockedError("javdb", 403, "403 Cloudflare challenge", is_cloudflare=True)
        return ScrapedRawRecord(source_id="javdb", canonical_key=ck, number=ck, title=f"Title {ck}")

    a_broken = _StubAdapter("javbus", rules, proxy, broken_fn)
    a_healthy = _StubAdapter("javdb", rules, proxy, healthy_fn)
    engine = ScraperEngine(db, rules, proxy, adapters=[a_broken, a_healthy])

    for i in range(1, 6):
        res = engine.scrape_number(f"DEMO-00{i}", use_cache=False, persist=False)
        assert res["ok"] is True

    assert engine.breaker.is_suspect_changed("javbus") is True
    snap = {row["source_id"]: row for row in engine.breaker.snapshot_all()}
    assert snap["javbus"]["suspect_changed"] is True
    assert "可能换了网址或页面改版" in snap["javbus"]["last_error"]
    assert snap["javbus"]["state"] == "tripped"

    # Now healthy source gets CF-blocked while javbus is suspect_changed (and even if cooldown expires,
    # javbus returning None must NOT falsely classify DEMO-999 as ALL_SOURCES_MISS!)
    block_healthy["on"] = True
    # Force javbus cooldown to expire while keeping suspect_changed state to test false-miss guard
    with db.catalog_db() as conn:
        conn.execute("UPDATE scraper_source_health SET cooldown_until = 0 WHERE source_id = 'javbus'")

    triage_res = engine.scrape_number("DEMO-999", use_cache=False, persist=False)
    assert triage_res["ok"] is False
    assert triage_res["reason_code"] == "SOURCES_BLOCKED"

    # Resetting the source clears suspect_changed immediately
    engine.breaker.reset("javbus")
    assert engine.breaker.is_suspect_changed("javbus") is False


def test_four_plugin_source_hooks_and_clean_unload(tmp_path: Path) -> None:
    db, rules, proxy = _setup_core(tmp_path)
    scraper = ScraperEngine(db, rules, proxy, adapters=[])
    subtitles = SubtitlePlotService(db, None, tmp_path / "subs", proxy_router=proxy)
    palettes = PaletteService(db, assets_dir=tmp_path / "assets")
    vision = VisionIntelligenceService(db, palettes, proxy_router=proxy, assets_dir=tmp_path / "assets")
    search_curate = SearchAndCurateService(db, palettes, vision, rules)
    sniffer = ResourceSnifferService(db, proxy_router=proxy)

    plugins_dir = tmp_path / "plugins"
    pdir = plugins_dir / "demo-sources"
    pdir.mkdir(parents=True)
    (pdir / "manifest.json").write_text(
        json.dumps(
            {
                "id": "demo-sources",
                "name": "Demo 4-Hook Sources",
                "version": "1.0.0",
                "slot": "actions",
                "entry": "plugin.py",
                "description": "Tests all 4 plug-and-play source hooks.",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    srt_body = (
        "1\n00:00:01,000 --> 00:00:05,000\n今天天气真不错，我们开始吧。\n\n"
        "2\n00:01:00,000 --> 00:01:05,000\n这段剧情非常精彩。\n\n"
        "3\n00:10:00,000 --> 00:10:05,000\n第二幕开始了。\n\n"
        "4\n00:30:00,000 --> 00:30:05,000\n慢慢进入高潮。\n\n"
        "5\n01:00:00,000 --> 01:00:05,000\n圆满结束，谢谢观看。\n"
    )
    (pdir / "plugin.py").write_text(
        f"""
def setup(api):
    api.register_scraper_source(
        "demo-meta",
        lambda ck: {{
            "title": f"插件标题 {{ck}}",
            "plot": "由插件返回的简介",
            "actors": ["测试演员A"],
            "tags": ["插件标签"],
            "studio": "PluginStudio",
            "release_date": "2026-05-01",
            "poster_url": "https://cdn.example/demo-poster.jpg",
        }} if ck == "PLUG-101" else None,
        label="示例插件刮削站",
    )

    api.register_subtitle_provider(
        "demo-sub",
        lambda q: [{{
            "name": f"{{q}}.zh.srt",
            "lang": "简体中文",
            "ext": "srt",
            "ref_payload": {{"id": "sub-1"}},
        }}] if "PLUG-101" in q.upper() else [],
        lambda ref: {srt_body!r}.encode("utf-8"),
        name="示例插件字幕站",
    )

    api.register_radar_source(
        "demo-radar",
        lambda actor, aliases: [{{
            "number": "PLUG-202",
            "title": f"{{actor}} 的插件发现新作",
            "release_date": "2026-05-15",
            "actors": [actor],
        }}],
        name="示例插件追更源",
    )

    api.register_sniffer_source(
        "demo-sniffer",
        lambda ck: [{{
            "link": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
            "title": f"{{ck}} 1080P 中字",
            "size": "4.5 GB",
        }}] if ck == "PLUG-101" else [],
        name="示例插件嗅探源",
    )
""",
        encoding="utf-8",
    )

    pm = PluginManager(
        db,
        plugins_dir,
        proxy_router=proxy,
        sniffer=sniffer,
        scraper=scraper,
        subtitles=subtitles,
        search_curate=search_curate,
    )
    rel = pm.reload_all()
    assert rel["loaded"] == 1

    # 1) Scraper hook automatically merges fields without editing default_rules.json
    scrape_res = scraper.scrape_number("PLUG-101", use_cache=False, persist=False)
    assert scrape_res["ok"] is True
    assert scrape_res["metadata"]["title"] == "插件标题 PLUG-101"
    assert scrape_res["metadata"]["actors"] == ["测试演员A"]
    assert scrape_res["metadata"]["studio"] == "PluginStudio"
    assert "插件标签" in scrape_res["metadata"]["tags"]

    # 2) Subtitle hook registers cleanly & participates in full parallel auto-scoring
    assert subtitles.providers.get("demo-sub") is not None
    # Keep built-in providers offline/empty during this unit test so only plugin provider runs
    for prov in subtitles.providers.all():
        if prov.provider_id != "demo-sub":
            prov.search = lambda q: []
    review = subtitles.review.start(
        1,
        {"canonical_key": "PLUG-101", "number": "PLUG-101", "title": "插件标题 PLUG-101", "runtime_sec": 3660},
        "PLUG-101",
        "all",
        False,
    )
    deadline = time.monotonic() + 5.0
    snap = subtitles.review.get(1, review["id"]).public()
    while snap["running"] and time.monotonic() < deadline:
        time.sleep(0.05)
        snap = subtitles.review.get(1, review["id"]).public()
    assert len(snap["items"]) == 1
    assert snap["items"][0]["provider"] == "demo-sub"
    assert snap["items"][0]["score_kind"] == "full"
    assert snap["items"][0]["state"] == "verified"

    # 3) Radar hook merges into _actor_releases()
    search_curate._fetch_avbase_actor = lambda *a, **kw: ([], "")
    search_curate._fetch_javdb_actor = lambda *a, **kw: ([], "")
    search_curate._fetch_javbus_actor = lambda *a, **kw: ([], "")
    search_curate._fetch_r18_offline_actor = lambda *a, **kw: []
    radar_items, radar_err = search_curate._actor_releases(0, "测试演员A", set(), False)
    assert not radar_err
    assert any(it["number"] == "PLUG-202" and it["source"] == "demo-radar" for it in radar_items)

    # 4) Sniffer hook runs on sniff_for_item(source="demo-sniffer")
    sniff_res = sniffer.sniff_for_item("PLUG-101", source="demo-sniffer", user_id=1)
    assert sniff_res["sniff_status"] == "found"
    assert any("0123456789abcdef0123456789abcdef01234567" in str(item.get("uri") or item.get("link") or "").lower() for item in sniff_res["links"])

    # 5) Disabling plugin cleanly unregisters ALL 4 source hooks
    pm.update_plugin("demo-sources", enabled=False)
    assert "demo-meta" not in scraper._adapters
    assert subtitles.providers.get("demo-sub") is None
    assert "demo-radar" not in search_curate._plugin_radar_sources
    assert "demo-sniffer" not in sniffer._plugin_sniffers


def test_plugin_cannot_override_builtin_sources(tmp_path: Path) -> None:
    db, rules, proxy = _setup_core(tmp_path)
    scraper = ScraperEngine(db, rules, proxy)
    subtitles = SubtitlePlotService(db, None, tmp_path / "subs", proxy_router=proxy)
    sniffer = ResourceSnifferService(db, proxy_router=proxy)
    pm = PluginManager(
        db,
        tmp_path / "plugins",
        proxy_router=proxy,
        sniffer=sniffer,
        scraper=scraper,
        subtitles=subtitles,
    )
    api = pm._host_api("rogue-plugin", {}, plugin_name="Rogue")
    for fn, args in (
        (api.register_scraper_source, ("javdb", lambda ck: None)),
        (api.register_subtitle_provider, ("xunlei", lambda q: [], lambda r: b"")),
        (api.register_sniffer_source, ("sukebei", lambda ck: [])),
    ):
        try:
            fn(*args)
            assert False, f"expected ValueError for {args[0]}"
        except ValueError:
            pass


def test_mirror_auto_switch_promotes_healthy_mirror_and_resets_breaker(tmp_path: Path, monkeypatch) -> None:
    from server.scraper.mirrors import MirrorPoolManager

    db, rules, proxy = _setup_core(tmp_path)
    engine = ScraperEngine(db, rules, proxy)
    engine.breaker.record_failure("javbus", "403 blocked", immediate_trip=True)
    assert engine.breaker.is_available("javbus") is False

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.javbus.com":
            return httpx.Response(403, text="blocked")
        if request.url.host == "www.busjav.blog":
            return httpx.Response(200, text="ok")
        return httpx.Response(503, text="down")

    from server.media import image_proxy
    monkeypatch.setattr(image_proxy, "is_safe_public_url", lambda u, **kw: (True, "test"))
    mirrors = MirrorPoolManager(db, proxy_router=proxy, transport=httpx.MockTransport(handler))
    res = mirrors.auto_switch_if_needed("javbus", rules=rules, breaker=engine.breaker)
    assert res["ok"] is True
    assert res["switched_to"] == "https://www.busjav.blog"
    assert mirrors.get_active_mirror("javbus") == "https://www.busjav.blog"
    assert rules.active["sources"]["javbus"]["domains"][0] == "https://www.busjav.blog"
    assert engine.breaker.is_available("javbus") is True

    # Subsequent call within min_interval_sec is cleanly throttled without redundant probes
    res2 = mirrors.auto_switch_if_needed("javbus", min_interval_sec=600.0, rules=rules, breaker=engine.breaker)
    assert res2["ok"] is False
    assert res2["skipped"] == "throttled"
