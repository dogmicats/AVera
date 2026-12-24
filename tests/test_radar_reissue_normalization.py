import json

import pytest

from server.ai.search_and_curate import _norm_number, base_work_number, detect_noise
from test_delivery_radar import ctx


@pytest.mark.parametrize("number,base", [
    ("ABP-950BOD", "ABP-950"), ("ABP950BOD", "ABP-950"),
    ("ABW-179DOD", "ABW-179"), ("4IPZ637", "IPZ-637"),
    ("4IPX099", "IPX-099"), ("77IPX-129", "IPX-129"),
    ("FTKTABF-017", "ABF-017"), ("TKTABF-017", "ABF-017"),
    ("ZTKTABW-286", "ABW-286"), ("SRTKTABF-094", "ABF-094"),
    ("GOOEABF-094", "ABF-094"),
])
def test_reissues(number, base):
    assert base_work_number(number) == base
    assert detect_noise(number, "")


@pytest.mark.parametrize("number", ["259LUXU-1700", "300MIUM-900", "SSIS-001", "1PONDO-123456", "3DSVR-123"])
def test_regular_numbers(number):
    assert base_work_number(number) == number
    assert not detect_noise(number, "") or number.startswith("3DSVR")


def test_noise_and_feed_cleanup(ctx):
    service = ctx.search_curate
    assert _norm_number("R670") == "R-670"
    assert detect_noise("OAE-001", "")
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO radar_items(user_id,kind,canonical_key,actor_key,source,meta_json,state,updated_at) "
                         "VALUES(1,'actor',?,'example','test',?,?,'2026-01-01')", [
                             ("R670", "{}", "new"), ("R-670", "{}", "ignored"),
                             ("ABP-950BOD", json.dumps({"title": "Example"}), "new")])
    assert not service.get_radar_feed()["regular_items"]
    assert service.cleanup_radar_noise() == {"folded": 1, "merged": 1}
    assert service.cleanup_radar_noise() == {"folded": 0, "merged": 0}
    with ctx.db.user_db() as conn:
        states = {r[0]: r[1] for r in conn.execute("SELECT canonical_key,state FROM radar_items WHERE actor_key='example'")}
    assert states == {"R-670": "ignored", "ABP-950BOD": "folded_compilation"}


def test_merge_matches_equivalent():
    from server.ai.search_and_curate import SearchAndCurateService
    cards = SearchAndCurateService.merge_matches([
        {"canonical_key": "R670", "kind": "actor", "actor_key": "one"},
        {"canonical_key": "R-670", "kind": "actor", "actor_key": "two"},
    ])
    assert len(cards) == 1 and len(cards[0]["matches"]) == 2


def test_javdatabase_japanese_alias(ctx, monkeypatch):
    from types import SimpleNamespace
    adapter = ctx.scraper._adapters["javdatabase"]
    base = adapter.source_config()["domains"][0].rstrip("/")
    url = base + "/idols/example/"
    html = (f'<link rel="canonical" href="{url}"><b>JP:</b> 桃乃木かな - '
            f'<p class="display-6 pcard"><a href="{base}/movies/ssis-001/" '
            'class="cut-text">SSIS-001</a><!-- card-body -->')
    monkeypatch.setattr(adapter, "_get", lambda *args, **kwargs: SimpleNamespace(url=url, text=html))
    with pytest.raises(ValueError, match="同名演员"):
        adapter.directory("example", "桃乃木香奈", 1)
    works, _, _ = adapter.directory("example", "桃乃木香奈", 1, candidate_names=["桃乃木かな"])
    assert works[0]["number"] == "SSIS-001"


def test_scraper_enrichment_is_bounded_and_keeps_existing(ctx, monkeypatch):
    from server.scraper.adapters import ScrapedRawRecord
    service = ctx.search_curate
    calls = []
    def fetch(key, **kwargs):
        calls.append((key, kwargs))
        return {"avbase": ScrapedRawRecord("avbase", key, title="title", release_date="2025-01-01",
                                           poster_url="https://example.test/cover.jpg")}, {}
    monkeypatch.setattr(ctx.scraper, "fetch_sources", fetch)
    monkeypatch.setattr(service, "_provider_ok", lambda _: True)
    items = [{"number": f"ABP-{i:03}", "title": "original"} for i in range(25)]
    service._enrich_radar_scraper(items)
    assert len(calls) == 20
    assert items[0]["title"] == "original" and items[0]["release_date"] == "2025-01-01"
    assert items[0]["cover"].endswith("cover.jpg")
    assert not items[20].get("cover")


@pytest.mark.parametrize("number,base", [
    ("TKSNOS-109", "SNOS-109"), ("TKSNOS-069", "SNOS-069"),
    ("TKOAE-305", "OAE-305"), ("K9OAE-305", "OAE-305"),
    ("BDSNOS-109", "SNOS-109"),
])
def test_bonus_variants(number, base):
    assert base_work_number(number) == base
    assert detect_noise(number, "")


def test_long_regular_and_bonus_titles():
    assert base_work_number("TKWA-123") == "TKWA-123"
    assert not detect_noise("SNOS-109", "regular", 240, [], 4)
    assert detect_noise("SNOS-109", "regular", 241)
    assert detect_noise("SNOS-109", "regular", 0, [], 5)
    assert not detect_noise("SNOS-109", "regular", 0, ["\u5358\u4f53\u4f5c\u54c1"], 5)
    for title in ("\u751f\u5199\u771f3\u679a\u30bb\u30c3\u30c8", "\u30c1\u30a7\u30ad\u30bb\u30c3\u30c8", "\u30d6\u30eb\u30fc\u30ec\u30a4\u30c7\u30a3\u30b9\u30af", "\u3010FANZA\u9650\u5b9a\u3011\u9650\u5b9a\u30bb\u30c3\u30c8"):
        assert not detect_noise("SNOS-109", title)


@pytest.mark.parametrize("number,title", [
    ("SONE-123", "\u3010FANZA\u9650\u5b9a\u3011\u751f\u5199\u771f3\u679a\u4ed8\u304d"),
    ("IPZZ-456", "\uff08\u30d6\u30eb\u30fc\u30ec\u30a4\u30c7\u30a3\u30b9\u30af\uff09"),
    ("SONE-123", "\u7279\u5178\u4ed8\u304d"),
])
def test_regular_retail_packaging(number, title):
    assert not detect_noise(number, title)


@pytest.mark.parametrize("number,title", [("TKSNOS-109", ""), ("OAE-222", ""), ("OFJE-400", ""),
                                           ("SONE-123", "8\u6642\u9593BEST"),
                                           ("SONE-123", "\u30aa\u30f3\u30e9\u30a4\u30f3\u30b5\u30a4\u30f3\u4f1a")])
def test_real_noise_remains_folded(number, title):
    assert detect_noise(number, title)


def test_rule_pack_alias_upgrade_preserves_custom_entries(ctx):
    import json
    from server.scraper.rule_packs import RulePackManager
    with ctx.db.catalog_db() as db:
        row = db.execute("SELECT id, payload_json FROM rule_pack_versions WHERE active=1 ORDER BY id DESC LIMIT 1").fetchone()
        pack = json.loads(row["payload_json"])
        pack["actor_aliases"]["\u6d45\u91ce\u5fc3"] = ["Custom Name"]
        db.execute("UPDATE rule_pack_versions SET payload_json=? WHERE id=?", (json.dumps(pack), row["id"]))
    names = RulePackManager(ctx.db).active["actor_aliases"]["\u6d45\u91ce\u5fc3"]
    assert "Custom Name" in names and "\u6b4c\u91ce\u3053\u3053\u308d" in names
