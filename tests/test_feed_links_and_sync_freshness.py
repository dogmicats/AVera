"""Unit tests for RSS ed2k space parsing, LTX/leading-zero link preservation, and intake sync freshness."""
from __future__ import annotations

import json
from types import SimpleNamespace

from server.db.connection import utc_now_iso
from server.ingest import work_records as works
from server.ingest.pool import extract_all_numbers
from test_subscription_inventory import api
from test_work_library import POOL, feed, listing


def test_extract_all_numbers_and_checked_links_keep_ltx_spaced_ed2k_and_leading_zeros():
    # Technical encoder suffixes like LTX-60 / VFI-60 / FHD-1080 must NOT be mistaken for JAV numbers
    assert extract_all_numbers("ABF-270-LTX-60.mp4") == ["ABF-270"]
    assert extract_all_numbers("STARS-742_LTX-10_VFI-60_FHD-1080.mkv") == ["STARS-742"]
    assert extract_all_numbers("ABF-270 vs SSIS-999") == ["ABF-270", "SSIS-999"]

    h1 = "0123456789ABCDEF0123456789ABCDEF"
    h2 = "FEDCBA9876543210FEDCBA9876543210"
    ed2k_ltx = f"ed2k://|file|ABF-270-LTX-60.mp4|18537274044|{h1}|/"
    ed2k_space = f"ed2k://|file|JUR-944 Special Uncensored.mp4|14217709985|{h1}|/"
    ed2k_zero = f"ed2k://|file|259LUXU-0527-UC.mp4|5038941869|{h1}|/"
    ed2k_wrong = f"ed2k://|file|SSIS-999-UC.mp4|5038941869|{h2}|/"

    assert works.checked_links([ed2k_ltx, ed2k_wrong], "ABF-270") == [ed2k_ltx]
    assert works.checked_links([ed2k_space], "JUR-944") == [ed2k_space]
    assert works.checked_links([ed2k_zero], "259LUXU-527") == [ed2k_zero]


def test_fetch_rss_items_keeps_spaced_ed2k_and_enclosure_links(api, monkeypatch):
    _c, ctx = api
    h1 = "0123456789ABCDEF0123456789ABCDEF"
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Test</title>
  <item>
    <title>JUR-944 Test Spaced ED2K</title>
    <description>ed2k://|file|JUR-944 Spaced Cracked.mp4|14217709985|{h1}|/</description>
  </item>
  <item>
    <title>ABF-270 Magnet Enclosure</title>
    <description>Info &amp;amp; details</description>
    <enclosure url="magnet:?xt=urn:btih:1111111111111111111111111111111111111111&amp;dn=ABF-270-LTX-60.mp4" />
  </item>
</channel></rss>"""

    class _FakeClient:
        def __enter__(self):
            return self
        def __exit__(self, *_a):
            return False
        def get(self, _url):
            return SimpleNamespace(text=xml, raise_for_status=lambda: None)

    monkeypatch.setattr(ctx.plugins, "_make_http_client", lambda **_kw: _FakeClient())
    host_api = ctx.plugins._host_api("test-sidecar", {})
    rows = host_api.fetch_rss_items("https://example.invalid/feed.xml")
    assert len(rows) == 2
    assert rows[0]["number"] == "JUR-944"
    assert rows[0]["links"] == [f"ed2k://|file|JUR-944 Spaced Cracked.mp4|14217709985|{h1}|/"]
    assert rows[1]["number"] == "ABF-270"
    assert rows[1]["links"] == ["magnet:?xt=urn:btih:1111111111111111111111111111111111111111&dn=ABF-270-LTX-60.mp4"]


def test_ingest_recovers_links_for_new_and_wanted_items_and_exposes_intake_sync(api):
    c, ctx = api
    h1 = "0123456789ABCDEF0123456789ABCDEF"
    ed2k_abf = f"ed2k://|file|ABF-270-LTX-60.mp4|18537274044|{h1}|/"
    ed2k_wanted = f"ed2k://|file|ABF-323-LTX-60.mp4|14217709985|{h1}|/"

    # First import ABF-323 with NO links and mark wanted; import ABF-270 with LTX link
    feed(
        c,
        [
            {"number": "ABF-270", "title": "ABF-270 cracked", "links": [ed2k_abf]},
            {"number": "ABF-323", "title": "ABF-323 initially linkless", "links": []},
        ],
        "rss:破解待下载",
    )
    rev = listing(c, POOL + "/items", state="review")
    by_key = {it["canonical_key"]: it for it in rev["items"]}
    assert by_key["ABF-270"]["work"]["resource_count"] == 1
    assert by_key["ABF-270"]["work"]["cracked_resource_count"] == 1
    assert by_key["ABF-323"]["work"]["resource_count"] == 0

    # User marks ABF-323 wanted while linkless
    d = c.post(f"{POOL}/items/{by_key['ABF-323']['id']}/decide", json={"decision": "want"})
    assert d.is_success, d.text

    # Subsequent feed sync brings the recovered LTX link for ABF-323
    ctx.pool.ingest_items(
        [{"number": "ABF-323", "title": "ABF-323 cracked", "links": [ed2k_wanted]}],
        source_channel="rss:破解待下载",
        from_plugin=True,
        origin_label="测试旁挂聚合",
        user_id=1,
    )
    wanted = listing(c, POOL + "/items", state="wanted")
    w323 = next(it for it in wanted["items"] if it["canonical_key"] == "ABF-323")
    assert w323["work"]["resource_count"] == 1
    assert w323["work"]["cracked_resource_count"] == 1

    # Register a plugin scheduled job matching origin_label="测试旁挂聚合" and verify intake sync + schedule preservation
    now = utc_now_iso()
    with ctx.db.user_db() as db:
        db.execute(
            "INSERT OR REPLACE INTO plugin_registry(plugin_id,name,version,slot,enabled,source_type,status,updated_at) "
            "VALUES('test-sidecar','测试旁挂聚合','0.1.0','sources',1,'local','loaded',?)",
            (now,),
        )
    ran = {"count": 0}
    ctx.plugins._schedule_handlers["test_sidecar_poll"] = {
        "plugin_id": "test-sidecar",
        "job_id": "test_sidecar_poll",
        "fn": lambda: (ran.__setitem__("count", ran["count"] + 1) or {"ok": True, "summary": "同步 1 个源，新增 2 条", "affected_n": 2}),
        "sla_minutes": 360,
        "schedule_mode": "night_only",
        "name": "测试旁挂巡检",
        "description": "test",
        "fix_hint": "test",
    }
    ctx.caretaker.register_plugin_job(
        job_id="test_sidecar_poll",
        plugin_id="test-sidecar",
        name="测试旁挂巡检",
        description="test",
        sla_minutes=360,
        schedule_mode="night_only",
        fix_hint="test",
    )

    intake_r = c.get(f"{POOL}/intake")
    assert intake_r.is_success, intake_r.text
    feeds = intake_r.json()["feeds"]
    sidecar_feed = next(f for f in feeds if f["label"] == "测试旁挂聚合")
    assert sidecar_feed["sync"]["kind"] == "plugin_job"
    assert sidecar_feed["sync"]["job_id"] == "test_sidecar_poll"
    assert sidecar_feed["sync"]["schedule_mode"] == "night_only"
    assert sidecar_feed["sync"]["can_sync"] is True

    # Switch to hourly all-day (immediate, 60m) + trigger immediate sync via /pool/intake/sync
    sync_r = c.post(
        f"{POOL}/intake/sync",
        json={"job_id": "test_sidecar_poll", "schedule_mode": "immediate", "sla_minutes": 60, "run_now": True},
    )
    assert sync_r.is_success, sync_r.text
    sbody = sync_r.json()
    assert sbody["ok"] is True
    assert sbody["schedule_mode"] == "immediate"
    assert sbody["sla_minutes"] == 60
    assert ran["count"] == 1
    assert sbody["last_sync_at"]

    # Re-registering the plugin job on restart must NOT overwrite user-chosen immediate/60m back to night_only/360m
    ctx.caretaker.register_plugin_job(
        job_id="test_sidecar_poll",
        plugin_id="test-sidecar",
        name="测试旁挂巡检",
        description="test",
        sla_minutes=360,
        schedule_mode="night_only",
        fix_hint="test",
    )
    with ctx.db.user_db() as db:
        row = db.execute("SELECT schedule_mode, sla_minutes FROM caretaker_jobs WHERE job_id='test_sidecar_poll'").fetchone()
        assert row["schedule_mode"] == "immediate"
        assert row["sla_minutes"] == 60
