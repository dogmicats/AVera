"""Contract & regression tests for N45 (GIGA studio-triggered auto-learn + local unchanged-dir anti-miss + async scan)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from server.config import ProxyRouter
from server.db.connection import DatabaseManager
from server.providers.local_dir import LocalDirProvider, canonical_source_path
from server.scraper.adapters import BaseScraperAdapter, GigaOfficialAdapter, ScrapedRawRecord
from server.scraper.engine import ScraperEngine
from server.scraper.rule_packs import RulePackManager


def _make_env(tmp_path: Path) -> tuple[DatabaseManager, RulePackManager, ProxyRouter]:
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    return db, RulePackManager(db), ProxyRouter()


def test_giga_sequential_sps_pattern_applies_without_hardcoded_list(tmp_path: Path) -> None:
    _db, rules, proxy = _make_env(tmp_path)
    giga = GigaOfficialAdapter(rules, proxy)
    assert giga.applies_to("SPSH-01") is True
    assert giga.applies_to("SPSZ-99") is True
    assert giga.applies_to("SSIS-123") is False
    assert giga.applies_to("SONE-001") is False


def test_giga_studio_triggered_second_pass_and_prefix_autolearn(tmp_path: Path) -> None:
    db, rules, proxy = _make_env(tmp_path)
    giga_calls: list[tuple[str, bool]] = []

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
            return self.source_id != "giga" or canonical_key.startswith("THP-")

        def fetch(self, canonical_key: str, *, force_apply: bool = False) -> ScrapedRawRecord | None:
            if self.source_id == "giga":
                giga_calls.append((canonical_key, force_apply))
            if not force_apply and not self.applies_to(canonical_key):
                return None
            return self._fn(canonical_key)

    def jav321_fn(ck: str) -> ScrapedRawRecord | None:
        if ck.startswith("GNEW-"):
            return ScrapedRawRecord(source_id="jav321", canonical_key=ck, number=ck, title=f"Title {ck}", studio="GIGA")
        if ck.startswith("SNEW-"):
            return ScrapedRawRecord(source_id="jav321", canonical_key=ck, number=ck, title=f"Title {ck}", studio="S1 NO.1 STYLE")
        return None

    def giga_fn(ck: str) -> ScrapedRawRecord | None:
        return ScrapedRawRecord(
            source_id="giga",
            canonical_key=ck,
            number=ck,
            title=f"Official {ck}",
            giga_tags=["ヒロインピンチ", "特撮"],
            studio="GIGA",
        )

    engine = ScraperEngine(db, rules, proxy, adapters=[_Stub("giga", giga_fn, tier=2), _Stub("jav321", jav321_fn)])

    # 1. Unknown prefix GNEW-011 OUTSIDE any GIGA folder -> Pass 1 sees studio=GIGA -> 2nd-pass hits GIGA & learns "GNEW"
    r1 = engine.scrape_number("GNEW-011", use_cache=False, persist=False)
    assert r1["ok"] is True
    assert "ヒロインピンチ" in r1["metadata"]["tags"]
    assert ("GNEW-011", True) in giga_calls

    # 2. Reload fresh engine instance -> learned "GNEW" persisted in DB, hits GIGA immediately on Pass 1!
    giga_calls.clear()
    engine2 = ScraperEngine(db, rules, proxy, adapters=[_Stub("giga", giga_fn, tier=2), _Stub("jav321", jav321_fn)])
    r2 = engine2.scrape_number("GNEW-012", use_cache=False, persist=False)
    assert r2["ok"] is True
    assert ("GNEW-012", True) in giga_calls

    # 3. Non-GIGA studio (S1) must NEVER trigger GIGA Official
    giga_calls.clear()
    r3 = engine2.scrape_number("SNEW-001", use_cache=False, persist=False)
    assert r3["ok"] is True
    assert giga_calls == []


def test_local_incremental_scan_rescues_unindexed_video_in_unchanged_mtime_dir(tmp_path: Path) -> None:
    db, _rules, _proxy = _make_env(tmp_path)
    lib_root = tmp_path / "giga_lib"
    d_indexed = lib_root / "THZ-078"
    d_missed = lib_root / "THZ-79"
    d_indexed.mkdir(parents=True)
    d_missed.mkdir(parents=True)
    f_ok = d_indexed / "THZ-078.mp4"
    f_missed = d_missed / "THZ-79.ts"
    f_ok.write_bytes(b"\x00" * 2048)
    f_missed.write_bytes(b"\x00" * 2048)

    with db.catalog_db() as c:
        c.execute(
            """
            INSERT INTO libraries (library_key, name, provider, root_path, created_at, updated_at)
            VALUES ('lib-g', 'GIGA', 'local', ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """,
            (str(lib_root),),
        )

    provider = LocalDirProvider(db)
    # First full scan indexes both
    first = provider.scan_library("lib-g", lib_root, provider_name="local")
    assert first["ok"] is True
    saved_mtimes = dict(first["dir_mtimes"])

    # Simulate historical miss: delete THZ-079 from catalog_sources/catalog_items while keeping saved_mtimes identical!
    with db.catalog_db() as c:
        c.execute("DELETE FROM catalog_sources WHERE file_path = ?", (canonical_source_path(f_missed),))
        c.execute("DELETE FROM catalog_items WHERE canonical_key = 'THZ-079'")

    # Incremental scan with IDENTICAL prev_dir_mtimes MUST rescue THZ-79.ts even though folder mtime didn't change!
    inc = provider.scan_library("lib-g", lib_root, provider_name="local", prev_dir_mtimes=saved_mtimes)
    assert inc["ok"] is True
    with db.catalog_db() as c:
        found = c.execute(
            "SELECT canonical_key FROM catalog_items WHERE canonical_key = 'THZ-079'"
        ).fetchone()
    assert found is not None
