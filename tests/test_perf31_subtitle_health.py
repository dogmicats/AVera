"""Concurrent subtitle workbench reads share evidence, never mutable pages."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from server.ai import subtitles
from test_subtitle_autopilot import seed_item
from test_subscription_inventory import api


def test_health_and_autopilot_share_one_scan_with_distinct_pages(api, monkeypatch):
    client, ctx = api
    svc = ctx.subtitles
    for key in ("A", "B", "C"):
        seed_item(ctx, key)
    seed_item(ctx, "EXCLUDED", with_source=False)
    calls = []
    read, scan = svc._read_health_inputs, svc.health_scan
    start = Barrier(2, timeout=5)

    def load():
        calls.append(1)
        return read()

    def concurrent(**params):
        start.wait()
        return scan(**params)

    monkeypatch.setattr(svc, "_read_health_inputs", load)
    monkeypatch.setattr(svc, "health_scan", concurrent)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.get, "/api/v1/subtitles/health", params={"limit": 2})
        other = pool.submit(client.get, "/api/v1/subtitles/autopilot")
        page, state = first.result(), other.result()
    assert page.status_code == state.status_code == 200
    assert calls == [1]
    assert [r["canonical_key"] for r in page.json()["items"]] == ["EXCLUDED", "C"]
    assert page.json()["matched_total"] == 4
    assert state.json()["actionable_missing"] == 3 and state.json()["excluded_no_source"] == 1
    assert not state.json()["running"]


def test_cooldown_expiry_ties_and_user_filters_rechecked_on_each_page(api, monkeypatch):
    _, ctx = api
    svc = ctx.subtitles
    for key in ("FIRST", "TIE-1", "TIE-2", "LATER", "LIVE"):
        seed_item(ctx, key, title=f"混合 English {key}")
    with ctx.db.user_db() as conn:
        for key, until, stamp in (("TIE-1", "03", "01"), ("TIE-2", "03", "01"),
                                  ("LATER", "03", "02"), ("LIVE", "05", "00")):
            conn.execute("INSERT INTO subtitle_queue(canonical_key,state,note,created_at,updated_at) "
                         "VALUES(?,'skipped',?,'t',?)",
                         (key, json.dumps({"cooldown_until": until, "reason_code": "miss"}), stamp))
    clock = ["04"]
    monkeypatch.setattr(subtitles, "utc_now_iso", lambda: clock[0])
    params = dict(status="none", scope="owned", q="ENGLISH")
    first = svc.health_scan(limit=1, **params)
    assert first["matched_total"] == 5 and first["items"][0]["canonical_key"] == "FIRST"
    first["items"][0]["langs"].append("tamper")
    assert [r["canonical_key"] for r in svc.health_scan(offset=1, limit=3, **params)["items"]] == [
        "TIE-2", "TIE-1", "LATER"]
    assert svc.health_scan(offset=4, **params)["items"][0]["last_miss_reason"] == "miss"
    assert svc.health_scan(include_cooldown=False, **params)["matched_total"] == 4
    monkeypatch.setattr(svc, "_read_health_inputs", lambda: (_ for _ in ()).throw(AssertionError()))
    clock[0] = "05"
    after = svc.health_scan(include_cooldown=False, **params)
    assert after["items"][0]["langs"] == []
    assert after["items"][1]["canonical_key"] == "LIVE" and not after["items"][1]["last_miss_reason"]
    assert after["cooldown_count"] == 0 and after["actionable_missing"] == 5
    assert after["meta"]["checked_at"] == "05"
    assert svc.health_scan(offset=99, **params)["items"] == []


def test_write_during_health_load_cannot_publish_a_stale_snapshot(api, monkeypatch):
    _, ctx = api
    seed_item(ctx, "EDIT")
    svc = ctx.subtitles
    original = svc._read_health_inputs
    calls = []

    def changed():
        data = original()
        calls.append(1)
        if len(calls) == 1:
            with ctx.db.catalog_db() as conn:
                conn.execute("UPDATE catalog_sources SET has_external_sub=1")
        return data

    monkeypatch.setattr(svc, "_read_health_inputs", changed)
    svc.health_scan()
    assert svc.health_scan()["with_sub"] == 1 and len(calls) == 2
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET title='新标题'")
    assert svc.health_scan(q="新标题")["matched_total"] == 1
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO subtitle_queue(canonical_key,state,created_at,updated_at) "
                     "VALUES('EDIT','skipped','t','t')")
    assert svc.health_scan()["items"][0]["queue_state"] == "skipped"
