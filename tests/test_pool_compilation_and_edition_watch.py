"""Compilation/re-issue folding, 5-state resource sniffing, and min_edition watch loop."""
from __future__ import annotations

import json
from datetime import date, timedelta

from server.db.connection import utc_now_iso
from test_subscription_inventory import _catalog, api
from test_work_library import POOL, feed, full, listing


def test_compilation_and_reissue_items_fold_out_of_review_and_can_be_promoted(api):
    c, ctx = api
    now = utc_now_iso()

    # Two solo works, two edition aliases and nine genuinely folded titles.
    feed(
        c,
        [
            dict(full("IPX-675"), title="Regular solo work 1", actors=["Actor A"]),
            dict(full("IPX-934"), title="Regular solo work 2", actors=["Actor A"]),
            {"number": "KIPX-691", "title": "4K reissue edition"},
            {"number": "WICP-003", "title": "Special DVD campaign"},
            {"number": "TKIPX-885", "title": "Bonus photo reissue"},
            {"number": "WICP-008", "title": "2023 Special DVD"},
            {"number": "RBB-279", "title": "Compilation discovered with thin metadata"},
            {"number": "IPOK-027", "title": "Already folded in radar_items"},
            {"number": "IPOK-032", "title": "Already folded in radar_items 2"},
            {"number": "KCKC-016", "title": "Variety show episode"},
            {"number": "CKCK-018", "title": "Variety show episode 2"},
            {"number": "OVVR-259", "title": "VR title"},
            {"number": "SVVRT-081", "title": "VR title 2"},
        ],
        "radar_actor:test",
    )

    # Simulate radar_items already having folded_compilation for IPOK-027/032,
    # and work_review_cache later enriching RBB-279 with 480min runtime + 48 actors.
    with ctx.db.user_db() as db:
        db.execute(
            "INSERT OR REPLACE INTO radar_items(user_id, kind, canonical_key, actor_key, source, meta_json, state, updated_at) "
            "VALUES(1, 'actor', 'IPOK-027', 'Actor A', 'javdb', ?, 'folded_compilation', ?)",
            (json.dumps({"noise_reason": "超长片长(444分钟)"}, ensure_ascii=False), now),
        )
        db.execute(
            "INSERT OR REPLACE INTO radar_items(user_id, kind, canonical_key, actor_key, source, meta_json, state, updated_at) "
            "VALUES(1, 'actor', 'IPOK-032', 'Actor A', 'javdb', ?, 'folded_compilation', ?)",
            (json.dumps({"noise_reason": "超长片长(481分钟)"}, ensure_ascii=False), now),
        )
        db.execute(
            "INSERT OR REPLACE INTO work_review_cache(user_id, canonical_key, status, data_json, checked_at, next_check) "
            "VALUES(1, 'RBB-279', 'ok', ?, 1700000000, 1700086400)",
            (
                json.dumps(
                    {"title": "RBB-279", "actors": [f"Actor {i}" for i in range(1, 49)], "runtime_sec": 28800},
                    ensure_ascii=False,
                ),
            ),
        )

    review = listing(c, POOL + "/items", state="review")
    review_keys = {it["canonical_key"] for it in review["items"]}
    # Radar ingestion records a reissue against its base work, like the catalogue.
    assert review_keys == {"IPX-675", "IPX-934", "IPX-691", "IPX-885"}
    assert review["counts"]["folded_compilation"] == 9
    assert all(not it["work"].get("noise_reason") for it in review["items"])

    folded = listing(c, POOL + "/items", state="folded_compilation")
    folded_keys = {it["canonical_key"] for it in folded["items"]}
    assert folded_keys == {
        "WICP-003",
        "WICP-008",
        "RBB-279",
        "IPOK-027",
        "IPOK-032",
        "KCKC-016",
        "CKCK-018",
        "OVVR-259",
        "SVVRT-081",
    }
    for it in folded["items"]:
        assert it["work"]["noise_reason"], f"missing noise_reason for {it['canonical_key']}"

    # Promote one folded item back into review and verify it stays rescued
    campaign = next(it for it in folded["items"] if it["canonical_key"] == "WICP-003")
    resp = c.post(f"{POOL}/items/{campaign['id']}/decide", json={"decision": "promote"})
    assert resp.is_success, resp.text

    review_after = listing(c, POOL + "/items", state="review")
    assert {it["canonical_key"] for it in review_after["items"]} == review_keys | {"WICP-003"}
    assert review_after["counts"]["folded_compilation"] == 8
    assert len(listing(c, POOL + "/items", state="folded_compilation")["items"]) == 8


def test_five_state_resource_sniff_and_min_edition_watch(api, monkeypatch):
    c, ctx = api
    future_date = (date.today() + timedelta(days=30)).isoformat()
    past_date = (date.today() - timedelta(days=30)).isoformat()

    feed(
        c,
        [
            {"number": "SNF-101", "title": "Released unsearched", "release_date": past_date},
            {"number": "SNF-102", "title": "Upcoming unreleased", "release_date": future_date},
        ],
        "radar_actor:test",
    )

    review = listing(c, POOL + "/items", state="review")
    by_key = {it["canonical_key"]: it for it in review["items"]}
    assert by_key["SNF-101"]["work"]["resource_state"] == "unsearched"
    assert by_key["SNF-102"]["work"]["resource_state"] == "upcoming"

    snf101_id = by_key["SNF-101"]["id"]

    # 1) Sniff finds nothing -> transitions honestly to searched_empty
    def _fake_sniff_empty(ck, *, user_id=1, **_kw):
        ts = utc_now_iso()
        ctx.sniffer.record_sniff_check(user_id, ck, 0, "empty", checked_at=ts)
        return {
            "ok": True,
            "canonical_key": ck,
            "top_resources": [],
            "failed_sources": [],
            "sniff_status": "empty",
            "sniffed_at": ts,
        }

    monkeypatch.setattr(ctx.sniffer, "sniff_for_item", _fake_sniff_empty)
    r1 = c.post(f"{POOL}/items/{snf101_id}/sniff", json={})
    assert r1.is_success, r1.text
    assert r1.json()["resource_state"] == "searched_empty"

    review2 = listing(c, POOL + "/items", state="review")
    it1 = next(it for it in review2["items"] if it["canonical_key"] == "SNF-101")
    assert it1["work"]["resource_state"] == "searched_empty"
    assert it1["work"]["sniffed_at"]

    # 2) Sniff finds normal (censored) link only -> ready by default, edition_missing once min_edition='cracked'
    normal_mag = "magnet:?xt=urn:btih:1111111111111111111111111111111111111111&dn=SNF-101.mp4"

    def _fake_sniff_normal(ck, *, user_id=1, **_kw):
        ts = utc_now_iso()
        ctx.sniffer.ingest_links_for_item(ck, [normal_mag], source_plugin="javbus", user_id=user_id)
        ctx.sniffer.record_sniff_check(user_id, ck, 1, "found", checked_at=ts)
        return {
            "ok": True,
            "canonical_key": ck,
            "top_resources": [{"uri": normal_mag}],
            "failed_sources": [],
            "sniff_status": "found",
            "sniffed_at": ts,
        }

    monkeypatch.setattr(ctx.sniffer, "sniff_for_item", _fake_sniff_normal)
    r2 = c.post(f"{POOL}/items/{snf101_id}/sniff", json={})
    assert r2.is_success, r2.text
    assert r2.json()["resource_state"] == "ready"
    assert r2.json()["cracked_resource_count"] == 0

    # Set wait_target min_edition='cracked' -> moves to wanted & becomes edition_missing
    rt = c.put(
        f"{POOL}/items/{snf101_id}/target",
        json={"target": {"require_local": False, "min_resolution": 0, "subtitled": False, "min_edition": "cracked"}},
    )
    assert rt.is_success, rt.text
    assert rt.json()["state"] == "wanted"
    assert rt.json()["target_met"] is False

    wanted = listing(c, POOL + "/items", state="wanted")
    w_it = next(it for it in wanted["items"] if it["canonical_key"] == "SNF-101")
    assert w_it["wait_target"]["min_edition"] == "cracked"
    assert w_it["work"]["resource_state"] == "edition_missing"
    assert w_it["work"]["resource_count"] == 1
    assert w_it["work"]["cracked_resource_count"] == 0

    # 3) Normal censored copy in catalog must NOT fulfill min_edition='cracked'
    cat_id = _catalog(ctx, "SNF-101")
    now = utc_now_iso()
    with ctx.db.catalog_db() as db:
        db.execute(
            "INSERT INTO catalog_sources(item_id,library_key,provider,file_path,file_size,version_tags_json,is_online,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,1,?,?)",
            (cat_id, "local-jav", "local", "/media/SNF-101.mp4", 1024, "[]", now, now),
        )
    wanted_still = listing(c, POOL + "/items", state="wanted")
    w_it2 = next(it for it in wanted_still["items"] if it["canonical_key"] == "SNF-101")
    assert w_it2["target_met"] is False

    # 4) Wanted recheck respects 6h cooldown first, then when cooldown cleared discovers cracked magnet
    rc1 = c.post(f"{POOL}/wanted/recheck", json={"limit": 6})
    assert rc1.is_success, rc1.text
    assert rc1.json()["checked"] == 0
    assert rc1.json()["skipped_cooldown"] >= 1

    with ctx.db.user_db() as db:
        db.execute("DELETE FROM pool_sniff_checks WHERE user_id=1 AND canonical_key='SNF-101'")

    cracked_mag = "magnet:?xt=urn:btih:2222222222222222222222222222222222222222&dn=SNF-101-UC.mp4"

    def _fake_sniff_cracked(ck, *, user_id=1, **_kw):
        ts = utc_now_iso()
        ctx.sniffer.ingest_links_for_item(ck, [cracked_mag], source_plugin="javbus", user_id=user_id)
        ctx.sniffer.record_sniff_check(user_id, ck, 2, "found", checked_at=ts)
        return {
            "ok": True,
            "canonical_key": ck,
            "top_resources": [],
            "failed_sources": [],
            "sniff_status": "found",
            "sniffed_at": ts,
        }

    monkeypatch.setattr(ctx.sniffer, "sniff_for_item", _fake_sniff_cracked)
    rc2 = c.post(f"{POOL}/wanted/recheck", json={"limit": 6})
    assert rc2.is_success, rc2.text
    assert rc2.json()["checked"] == 1
    assert rc2.json()["newly_matched"] == 1

    wanted_ready = listing(c, POOL + "/items", state="wanted")
    w_it3 = next(it for it in wanted_ready["items"] if it["canonical_key"] == "SNF-101")
    assert w_it3["work"]["resource_state"] == "ready"
    assert w_it3["work"]["cracked_resource_count"] == 1
    assert w_it3["work"]["matching_resource_count"] == 1

    # 5) Cracked file arriving in catalog fulfills min_edition='cracked' -> moves to fulfilled
    with ctx.db.catalog_db() as db:
        db.execute(
            "INSERT INTO catalog_sources(item_id,library_key,provider,file_path,file_size,version_tags_json,is_online,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,1,?,?)",
            (cat_id, "local-crack", "local", "/media/SNF-101-UC.mp4", 2048, json.dumps(["破解"], ensure_ascii=False), now, now),
        )
    fulfilled = listing(c, POOL + "/items", state="fulfilled")
    f_it = next(it for it in fulfilled["items"] if it["canonical_key"] == "SNF-101")
    assert f_it["target_met"] is True
