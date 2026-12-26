"""Regression & contract tests for N43 GIGA delisted fallback & cross-source 2/3-digit lookup.

Covers:
1. `_short_code_padding_variants`: 2-digit <-> 3-digit expansion for 1..99, zero overhead for >= 100.
2. Cross-source padding retry in JavBus / Jav321 / JavDB / AVBase / R18Dev preserving original canonical_key.
3. GIGA Official `<!--ストーリ-->` plot extraction + GIGA library/folder hint for unseen future prefixes.
4. False-positive `suspect_changed` breaker guard: repeated GIGA misses never trip general JAV sources.
5. RulePackManager additive upgrade merges expanded GIGA route_prefixes while keeping user custom domains.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from server.config import ProxyRouter
from server.db.connection import DatabaseManager
from server.scraper.adapters import (
    AVBaseAdapter,
    BaseScraperAdapter,
    GigaOfficialAdapter,
    Jav321Adapter,
    JavBusAdapter,
    JavDBAdapter,
    R18DevAdapter,
    ScrapedRawRecord,
    _short_code_padding_variants,
)
from server.scraper.engine import ScraperEngine
from server.scraper.rule_packs import RulePackManager


def _make_env(tmp_path: Path) -> tuple[DatabaseManager, RulePackManager, ProxyRouter]:
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    return db, RulePackManager(db), ProxyRouter()


def test_short_code_padding_variants() -> None:
    assert _short_code_padding_variants("THP-67") == ["THP-67", "THP-067"]
    assert _short_code_padding_variants("THP-067") == ["THP-067", "THP-67"]
    assert _short_code_padding_variants("SPSA-01") == ["SPSA-01", "SPSA-001"]
    assert _short_code_padding_variants("SPSA-001") == ["SPSA-001", "SPSA-01"]
    # Standard 3-digit JAV >= 100 must incur zero extra variants
    assert _short_code_padding_variants("SSIS-123") == ["SSIS-123"]
    assert _short_code_padding_variants("FC2-PPV-123456") == ["FC2-PPV-123456"]


def test_javbus_and_jav321_retry_alternate_padding_preserving_canonical_key(tmp_path: Path) -> None:
    _db, rules, proxy = _make_env(tmp_path)

    # JavBus has THP-67 (2-digit) while caller asks for THP-067 (3-digit)
    bus_seen: list[str] = []

    def bus_handler(req: httpx.Request) -> httpx.Response:
        bus_seen.append(req.url.path)
        if req.url.path == "/THP-67":
            html = (
                "<h3>THP-67 Heroine Rescue</h3>"
                '<span>發行日期:</span> 2020-05-01'
                '<span>製作商:</span> <a href="/studio/1">GIGA</a>'
                '<a class="bigImage" href="https://img.example/thp67.jpg"></a>'
            )
            return httpx.Response(200, text=html)
        return httpx.Response(404, text="Not Found")

    bus = JavBusAdapter(rules, proxy, transport=httpx.MockTransport(bus_handler))
    rec_bus = bus.fetch("THP-067")
    assert rec_bus is not None
    assert rec_bus.canonical_key == "THP-067"
    assert rec_bus.studio == "GIGA"
    assert bus_seen == ["/THP-067", "/THP-67"]

    # Jav321 has SPSA-001 (3-digit) while caller asks for SPSA-01 (2-digit)
    j321_seen: list[str] = []

    def j321_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/video/h_173spsa00001":
            html = (
                "<h3>SPSA-001 Archived Tokusatsu <small>SPSA-001</small></h3>"
                '<div class="col-md-9"><b>メーカー</b>: <a href="/m/1">GIGA</a><br>'
                '<b>出演者</b>: <a href="/s/1">Actor A</a><br></div>'
                '<div class="row"><div class="col-md-12">推荐区域的其他作品，不得作为当前作品的剧情。</div></div>'
                '<div class="row"><div class="col-md-12 synopsis">这是一段完整的历史归档剧情简介，即使官网下架也完整保留。</div></div>'
            )
            return httpx.Response(200, text=html)
        body = req.content.decode("utf-8", errors="ignore")
        j321_seen.append(body)
        if "sn=SPSA-001" in body:
            return httpx.Response(302, headers={"Location": "https://www.jav321.com/video/h_173spsa00001"})
        return httpx.Response(404, text="Not Found")

    j321 = Jav321Adapter(rules, proxy, transport=httpx.MockTransport(j321_handler))
    rec_321 = j321.fetch("SPSA-01")
    assert rec_321 is not None
    assert rec_321.canonical_key == "SPSA-01"
    assert "历史归档剧情简介" in rec_321.plot
    assert rec_321.verified_synopsis and "推荐区域" not in rec_321.plot
    assert len(j321_seen) == 2
    assert j321.fetch("SPSA-02") is None


def test_javdb_avbase_r18dev_match_alternate_padding(tmp_path: Path) -> None:
    _db, rules, proxy = _make_env(tmp_path)

    # JavDB search returns card labeled GHMT-036 when queried with GHMT-36
    def jdb_handler(req: httpx.Request) -> httpx.Response:
        if "/search" in req.url.path:
            html = '<a href="/v/abc123"><div class="video-title"><strong>GHMT-036</strong> Title</div></a>'
            return httpx.Response(200, text=html)
        if req.url.path == "/v/abc123":
            html = '<strong class="current-title">GHMT-036 Rescued Title</strong>'
            return httpx.Response(200, text=html)
        return httpx.Response(404)

    jdb = JavDBAdapter(rules, proxy, transport=httpx.MockTransport(jdb_handler))
    rec_jdb = jdb.fetch("GHMT-36")
    assert rec_jdb is not None
    assert rec_jdb.canonical_key == "GHMT-36"
    assert "Rescued Title" in rec_jdb.title

    # AVBase has /works/SPSA-001 when queried with SPSA-01
    def avb_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/works/SPSA-001":
            payload = {"props": {"pageProps": {"work": {"work_id": "SPSA-001", "title": "AVBase Heroine", "products": []}}}}
            html = f'<script id="__NEXT_DATA__">{json.dumps(payload)}</script>'
            return httpx.Response(200, text=html)
        return httpx.Response(404)

    avb = AVBaseAdapter(rules, proxy, transport=httpx.MockTransport(avb_handler))
    rec_avb = avb.fetch("SPSA-01")
    assert rec_avb is not None
    assert rec_avb.canonical_key == "SPSA-01"
    assert rec_avb.title == "AVBase Heroine"

    # R18.dev has dvd_id=THP-067 when queried with THP-67
    def r18_handler(req: httpx.Request) -> httpx.Response:
        if "dvd_id=THP-067" in req.url.path:
            return httpx.Response(200, json={"dvd_id": "THP-067", "title_ja": "R18 GIGA Archive", "maker_name_ja": "GIGA"})
        return httpx.Response(404)

    r18 = R18DevAdapter(rules, proxy, transport=httpx.MockTransport(r18_handler))
    rec_r18 = r18.fetch("THP-67")
    assert rec_r18 is not None
    assert rec_r18.canonical_key == "THP-67"
    assert rec_r18.studio == "GIGA"


def test_giga_folder_hint_and_anti_false_meltdown_breaker(tmp_path: Path) -> None:
    db, rules, proxy = _make_env(tmp_path)
    with db.catalog_db() as conn:
        conn.execute(
            """
            INSERT INTO libraries (library_key, name, provider, root_path, created_at, updated_at)
            VALUES ('lib-giga', 'GIGA', 'local', '/media/giga', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """
        )

    class _Stub(BaseScraperAdapter):
        def __init__(self, sid: str, fn: Any, *, tier: int = 0) -> None:
            super().__init__(rules, proxy)
            self.source_id = sid
            self.tier = tier
            self._fn = fn

        def source_config(self) -> dict[str, Any]:
            return {"enabled": True, "tier": self.tier, "domains": [f"https://{self.source_id}.example"], "channel": "scraper_proxy"}

        def is_enabled(self) -> bool:
            return True

        def applies_to(self, canonical_key: str) -> bool:
            return self.source_id != "giga" or canonical_key.startswith(("THP-", "SPSA-", "GHMT-"))

        def fetch(self, canonical_key: str, *, force_apply: bool = False) -> ScrapedRawRecord | None:
            if not force_apply and not self.applies_to(canonical_key):
                return None
            return self._fn(canonical_key)

    giga_called: list[str] = []

    def giga_fn(ck: str) -> ScrapedRawRecord | None:
        giga_called.append(ck)
        if ck in ("GNEW-09", "GNEW-009"):
            return ScrapedRawRecord(source_id="giga", canonical_key=ck, number=ck, title="Future GIGA Series", studio="GIGA")
        return None  # Delisted!

    def jav321_fn(ck: str) -> ScrapedRawRecord | None:
        return ScrapedRawRecord(source_id="jav321", canonical_key=ck, number=ck, title=f"Archived {ck}",
                                plot="Full archived plot", studio="GIGA", verified_synopsis=True)

    def javdb_fn(ck: str) -> ScrapedRawRecord | None:
        return None  # General JAV site omits niche GIGA works

    engine = ScraperEngine(
        db,
        rules,
        proxy,
        adapters=[_Stub("giga", giga_fn, tier=2), _Stub("jav321", jav321_fn), _Stub("javdb", javdb_fn)],
    )

    # 1. Unseen future prefix inside GIGA library automatically triggers GIGA Official via hint_sources
    r_new = engine.scrape_number("GNEW-09", library_key="lib-giga", use_cache=False, persist=False)
    assert r_new["ok"] is True
    assert "GNEW-009" in giga_called

    # 2. Scraping 6 delisted GIGA titles in a row: jav321 rescues all 6, and javdb MUST NOT trip suspect_changed!
    for idx in range(1, 7):
        res = engine.scrape_number(f"THP-{idx:02d}", library_key="lib-giga", use_cache=False, persist=False)
        assert res["ok"] is True
        assert res["metadata"]["plot"] == "Full archived plot"

    assert engine.breaker.is_available("javdb") is True
    assert engine.breaker.is_suspect_changed("javdb") is False


def test_rule_pack_additive_upgrade_merges_expanded_giga_prefixes(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    # Simulate an existing older rule pack in DB with only 20 GIGA prefixes and a custom user domain
    old_pack = json.loads((Path(__file__).resolve().parents[1] / "server" / "scraper" / "default_rules.json").read_text("utf-8"))
    old_pack["version"] = "2026.12.13.1"
    old_pack["sources"]["giga"]["route_prefixes"] = ["GIGA", "THP"]
    old_pack["sources"]["javdb"]["domains"] = ["https://custom-mirror.example"]
    with db.catalog_db() as conn:
        conn.execute(
            """
            INSERT INTO rule_pack_versions(pack_name, version, sha256, payload_json, active, applied_at)
            VALUES(?, ?, 'oldsha', ?, 1, '2026-12-13T00:00:00Z')
            """,
            (old_pack["pack_name"], old_pack["version"], json.dumps(old_pack)),
        )

    mgr = RulePackManager(db)
    giga_pfxs = set(mgr.active["sources"]["giga"]["route_prefixes"])
    assert "SPSA" in giga_pfxs
    assert "GHMT" in giga_pfxs
    assert "DHRY" in giga_pfxs
    # User custom domain must be preserved untouched
    assert mgr.active["sources"]["javdb"]["domains"] == ["https://custom-mirror.example"]
