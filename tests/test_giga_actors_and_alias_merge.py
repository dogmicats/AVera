"""Tests for N2: GIGA multi-actor parsing, alias-aware actor upsert & safe split/merge repair."""

from __future__ import annotations

import json
from pathlib import Path

from server.ai.llm_core import LLMCore
from server.ai.palette import PaletteService
from server.ai.subtitles import SubtitlePlotService
from server.ai.vision import VisionIntelligenceService
from server.caretaker.service import CaretakerService
from server.config import ProxyRouter
from server.db.connection import DatabaseManager, utc_now_iso
from server.providers.base import upsert_catalog_item
from server.scraper.adapters import GigaOfficialAdapter
from server.scraper.quality import QualityVersionManager
from server.scraper.rule_packs import RulePackManager
from server.scraper.translator import MetadataTranslator


def test_giga_extract_actors_splits_costars_from_html_and_plain():
    html_links = """
    <table>
      <tr><th>出演女優</th><td><a href="/actress/1">小那海あや</a> <a href="/actress/2">美らかのん</a></td></tr>
      <tr><th>監督</th><td>宇那月</td></tr>
    </table>
    """
    assert GigaOfficialAdapter._extract_giga_actors(html_links, "出演女優 小那海あや 美らかのん 監督 宇那月") == [
        "小那海あや",
        "美らかのん",
    ]

    plain_only = "作品情報 出演女優 小那海あや 美らかのん 監督 宇那月 本編100分"
    assert GigaOfficialAdapter._extract_giga_actors("", plain_only) == ["小那海あや", "美らかのん"]


def test_upsert_catalog_item_merges_via_aliases_json(tmp_path: Path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    now = utc_now_iso()

    with db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO actors(canonical_name, aliases_json, updated_at) VALUES(?, ?, ?)",
            ("涼宮遙香", json.dumps(["小那海あや", "佐々波綾"], ensure_ascii=False), now),
        )
        iid = upsert_catalog_item(
            cconn,
            canonical_key="HERO-001",
            number="HERO-001",
            title="Test GIGA",
            actors=["小那海あや", "美らかのん"],
        )
        row = cconn.execute("SELECT actors_json FROM catalog_items WHERE id = ?", (iid,)).fetchone()
        assert json.loads(row["actors_json"]) == ["涼宮遙香", "美らかのん"]

        # Must NOT create a duplicate '小那海あや' actor row!
        names = [r[0] for r in cconn.execute("SELECT canonical_name FROM actors ORDER BY id").fetchall()]
        assert "小那海あや" not in names
        assert "涼宮遙香" in names
        assert "美らかのん" in names


def test_repair_concatenated_and_alias_actors_splits_and_merges_losslessly(tmp_path: Path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    llm = LLMCore(db, ProxyRouter())
    palettes = PaletteService(db)
    caretaker = CaretakerService(
        db=db,
        rules=RulePackManager(db),
        quality=QualityVersionManager(db, tmp_path / "assets"),
        translator=MetadataTranslator(db, llm),
        palettes=palettes,
        subtitles=SubtitlePlotService(db, llm, tmp_path / "assets" / "subtitles"),
        vision=VisionIntelligenceService(db, palettes),
    )

    now = utc_now_iso()
    with db.catalog_db() as cconn:
        # Reproduce exact NAS bug: 3 alias-linked actors + 1 concatenated GIGA row
        a1 = int(
            cconn.execute(
                "INSERT INTO actors(canonical_name, aliases_json, updated_at) VALUES(?, ?, ?)",
                ("涼宮遙香", json.dumps(["小那海あや", "佐々波綾"], ensure_ascii=False), now),
            ).lastrowid
        )
        a2 = int(
            cconn.execute(
                "INSERT INTO actors(canonical_name, aliases_json, updated_at) VALUES(?, ?, ?)",
                ("小那海あや", json.dumps(["涼宮遙香", "佐々波綾"], ensure_ascii=False), now),
            ).lastrowid
        )
        a3 = int(
            cconn.execute(
                "INSERT INTO actors(canonical_name, aliases_json, updated_at) VALUES(?, ?, ?)",
                ("美らかのん", "[]", now),
            ).lastrowid
        )
        a_bad = int(
            cconn.execute(
                "INSERT INTO actors(canonical_name, aliases_json, updated_at) VALUES(?, ?, ?)",
                ("小那海あや 美らかのん", "[]", now),
            ).lastrowid
        )

        # Give 涼宮遙香 2 works, 小那海あや 1 work, concatenated row 1 work
        for ck, aid, aname in [
            ("W-001", a1, "涼宮遙香"),
            ("W-002", a1, "涼宮遙香"),
            ("W-003", a2, "小那海あや"),
            ("GIGA-001", a_bad, "小那海あや 美らかのん"),
        ]:
            iid = int(
                cconn.execute(
                    "INSERT INTO catalog_items(canonical_key, number, title, actors_json, created_at, updated_at) "
                    "VALUES(?, ?, ?, ?, ?, ?)",
                    (ck, ck, ck, json.dumps([aname], ensure_ascii=False), now, now),
                ).lastrowid
            )
            cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?)", (iid, aid))

    res = caretaker.repair_concatenated_and_alias_actors(dry_run=False)
    assert res["ok"] is True
    assert res["split_count"] == 1
    assert res["merged_count"] == 1

    with db.catalog_db() as cconn:
        actors = {r["canonical_name"]: r for r in cconn.execute("SELECT id, canonical_name, aliases_json FROM actors").fetchall()}
        assert set(actors.keys()) == {"涼宮遙香", "美らかのん"}
        assert "小那海あや" in json.loads(actors["涼宮遙香"]["aliases_json"])
        # All 4 works now linked to 涼宮遙香!
        cnt = int(
            cconn.execute(
                "SELECT COUNT(*) FROM item_actors WHERE actor_id = ?", (int(actors["涼宮遙香"]["id"]),)
            ).fetchone()[0]
        )
        assert cnt == 4
        giga_row = cconn.execute("SELECT actors_json FROM catalog_items WHERE canonical_key = 'GIGA-001'").fetchone()
        assert json.loads(giga_row["actors_json"]) == ["涼宮遙香", "美らかのん"]
