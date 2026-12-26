"""Temporary local files and cached provider records only. No scraper network calls."""
import json
from collections import Counter
from pathlib import Path

import httpx
import pytest

from server.db.canonical import parse_media_identity
from server.scraper.adapters import ScrapedRawRecord
from test_subscription_inventory import api, _catalog, _source
from tools.swarm26_scrape import VOLUMES, Case, score


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("offline scrape attempted an outbound request")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", unexpected)


def test_filename_gold():
    result = score()
    assert not result["errors"], result["errors"]
    assert result["split_pairs"] == result["merged_pairs"] == 0


def test_ambiguous_brackets_and_catalog_suffixes():
    assert parse_media_identity("[SSIS-410][SSIS-411] 归途.mkv").is_non_standard
    assert parse_media_identity("[SSIS-410] 归途.mkv", "SSIS-411").canonical_key == "SSIS-411"
    assert parse_media_identity("[site-123.com] 归途.mkv").is_non_standard
    assert parse_media_identity("ABCD-01.mkv").disc_part == ""


@pytest.mark.parametrize("label", ["HEVC", "AVC", "HDR", "FLAC", "MAIN"])
@pytest.mark.parametrize("units", [
    "_10bit", " 10 bit", "-12BIT", "_720p", "_1080i", "_2160p",
    "_60fps", "_23.976fps", "_120Hz", "_1920x1080",
])
def test_media_unit_does_not_claim_the_work(label, units):
    suffix = f"{label}{units}.mp4"
    assert parse_media_identity("[SSIS-521]归途 " + suffix).canonical_key == "SSIS-521"
    assert parse_media_identity("【LUMA-537】林间 4K_" + suffix).canonical_key == "LUMA-537"
    assert parse_media_identity("林间 4K_" + suffix).is_non_standard


def test_real_numbers_and_letter_suffixes_survive_media_units():
    for name, key in (("HEVC-010", "HEVC-010"), ("HEVC-010B", "HEVC-010"),
                      ("AVC-720", "AVC-720"), ("SSIS-521P", "SSIS-521"),
                      ("SSIS-521HD", "SSIS-521"), ("SSIS-521CD1", "SSIS-521")):
        assert parse_media_identity(name + "_HEVC_10bit.mkv").canonical_key == key
    assert parse_media_identity("AVC_10bit.mkv", "AVC-010").canonical_key == "AVC-010"
    assert parse_media_identity("AVC_1080p_60fps.mkv").version_tags == ["1080P", "60FPS"]


def test_same_title_different_codes_and_editions(api, tmp_path, monkeypatch):
    client, ctx = api
    # Let the scan enqueue its work, but keep the online enrichment worker off.
    monkeypatch.setattr(ctx.ingest_pipeline, "start_worker", lambda: None)
    cases = VOLUMES + (
        Case("diskA/【LUMA-537】林间 4K_HEVC_10bit.mp4", "LUMA-537", tags=("4K",)),
        Case("diskB/[SSIS-521]归途 HEVC_10bit.mp4", "SSIS-521"),
        Case("diskB/HEVC-010.mp4", "HEVC-010"),
    )
    for i, case in enumerate(cases, 1):
        sample = tmp_path / case.path
        sample.parent.mkdir(parents=True, exist_ok=True)
        sample.write_bytes(bytes([i]) * (300_000 + i))
    for volume in ("diskA", "diskB"):
        result = client.post("/api/v1/libraries", json={
            "library_key": volume, "name": volume, "provider": "local",
            "root_path": str(tmp_path / volume), "config": {"default_content_type": "jav"},
        })
        assert result.is_success, result.text

    def scan():
        for volume in ("diskA", "diskB"):
            r = client.post(f"/api/v1/libraries/{volume}/scan")
            assert r.is_success and r.json()["ok"], r.text
        with ctx.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT c.canonical_key,s.file_path,s.disc_part,s.version_tags_json,s.id,s.item_id "
                "FROM catalog_sources s JOIN catalog_items c ON s.item_id=c.id WHERE s.is_online=1"
            ).fetchall()
            works = conn.execute("SELECT count(*) FROM catalog_items").fetchone()[0]
        print("works", works, "sources", len(rows), "groups", dict(Counter(row[0] for row in rows)))
        assert len(rows) == len(cases)
        return works, {Path(path).relative_to(tmp_path).as_posix(): (ck, part, sorted(json.loads(tags)), sid, iid)
                       for ck, path, part, tags, sid, iid in rows}

    first = scan()
    title = "归途（手工修订）"
    edit = client.put("/api/v1/user/meta-override/SSIS-406", json={"fields": {"title": title}})
    assert edit.is_success
    assert scan() == first
    works, sources = first
    assert works == 7
    for case in cases:
        assert sources[case.path][:3] == (case.key, case.disc, sorted(case.tags)), case.path
    detail = client.get("/api/v1/catalog/items/SSIS-406").json()
    assert detail["title"] == title
    assert len(detail["sources"]) == 5
    assert sorted(s["part_number"] for s in detail["sources"] if "part_number" in s) == [1, 2]


def test_manual_locks_source_conflict_and_cache_recompute(api):
    client, ctx = api
    key = "SSIS-420"
    _source(ctx, _catalog(ctx, key), key)
    fields = dict(title="手改名称", plot="", studio="手改厂牌", series="手改系列",
                  release_date="2025-01-02", actors=["甲"], tags=["手改标签"])
    edit = client.put("/api/v1/user/meta-override/" + key, json={"fields": fields})
    assert edit.is_success and set(edit.json()["locked_fields"]) == set(fields)

    def read():
        return client.get("/api/v1/catalog/items/" + key).json()

    def record(sid, number, director):
        return ScrapedRawRecord(sid, key, number=number, title="归途", plot="远端资料" * 20,
                                studio="厂牌", series="系列", actors=["乙"], tags=["外部"],
                                release_date="2026-01-02", director=director)

    url = "/api/v1/scraper/recompute/" + key
    ctx.scraper._save_cached_raw(record("javdb", "SSIS-421", "异片"))
    assert client.post(url, params={"persist": True}).json()["ok"] is False
    assert not read()["director"]
    for sid, director in (("fanza", "孤立值"), ("javbus", "一致值"), ("jav321", "一致值")):
        ctx.scraper._save_cached_raw(record(sid, key, director))
    preview = client.post(url).json()
    assert preview["ok"] and not preview["persisted"] and preview["preview"]["title"] == "归途"
    assert not read()["director"]
    result = client.post(url, params={"persist": True}).json()
    assert result["ok"] and result["persisted"] and result["zero_network"]
    assert result["cached_sources"] == ["fanza", "jav321", "javbus"]
    saved = read()
    assert saved["director"] == "一致值"
    assert set(saved["locked_fields"]) == set(fields)
    assert {k: saved[k] for k in fields} == fields
    print("locked fields preserved", len(fields), "rejected mismatched numbers 1, corroborated director 1")
