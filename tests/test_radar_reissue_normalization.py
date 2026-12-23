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
