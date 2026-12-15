"""The first observation of a change is not a page impression or a successful scrape."""
import json
import secrets

from test_subscription_inventory import api, _catalog, _item, _login, _source

ROOT = "/api/v1/discovery"
BASE = ROOT + "/updates"


def follow(ctx, performer="晴空", kind="actor", uid=1):
    return ctx.search_curate.upsert_radar_subscription(
        kind=kind, target_value=performer, fetch_avwiki=False, user_id=uid,
    )["subscription"]


def release(ctx, key, who="晴空", kind="actor", uid=1, title="周日放映", pool=True):
    ctx.search_curate.ingest_radar_candidate(who, key, title, kind=kind, user_id=uid, runtime_sec=5400)
    if pool:
        ctx.pool.ingest_items([dict(number=key, title=title)], source_channel="actor_radar", user_id=uid)


def feed(c, **params):
    result = c.get(BASE, params=params)
    assert result.is_success, result.text
    assert "no-store" in result.headers["cache-control"]
    return result.json()


def test_feed_is_about_new_works_not_scrape_runs_or_exposures(api):
    c, ctx = api
    assert feed(c) == {"unread": 0, "today": 0, "next_before": None, "items": [], "incomplete": []}
    a = follow(ctx)
    b = follow(ctx, "窗外", "series")
    release(ctx, "SUN-321")
    first, = feed(c)["items"]
    release(ctx, "SUN-321", "窗外", "series")
    release(ctx, "SUN-321", title="更新过的片名")
    current = feed(c)
    row, = current["items"]
    assert first["id"] == row["id"] and first["at"] == row["at"]
    assert current["unread"] == 1 and current["today"] == 1
    assert all(x in row["reason"] for x in ("晴空", "窗外"))
    assert row["can_want"] and not row["source_id"] and not row["item_id"]
    assert row["canonical_key"] == ""
    ctx.search_curate.delete_radar_subscription(a["id"])
    partial, = feed(c)["items"]
    assert "窗外" in partial["reason"] and "晴空" not in partial["reason"]
    ctx.search_curate.delete_radar_subscription(b["id"])
    assert not feed(c)["items"]
    assert c.post(f"{BASE}/{row['id']}/want").status_code == 409


def test_ack_is_bound_to_the_observed_change_not_a_future_edition(api):
    c, ctx = api
    key = "SUN-303"
    follow(ctx)
    release(ctx, key)
    first, = feed(c)["items"]
    assert c.post(f"{BASE}/{first['id']}/want").is_success
    assert _item(c, key)["state"] == "wanted" and not feed(c)["items"][0]["can_want"]
    iid = _catalog(ctx, key)
    assert feed(c)["items"][0]["kind"] == "follow"
    sid = _source(ctx, iid, key)
    now = feed(c)
    latest, = now["items"]
    assert latest["id"] != first["id"] and latest["kind"] == "ready"
    assert (latest["item_id"], latest["source_id"]) == (iid, sid)
    assert latest["canonical_key"] == key
    assert c.post(BASE + "/seen", json={"ids": [first["id"]]}).json() == {"confirmed": 0}
    assert c.post(f"{BASE}/{first['id']}/want").status_code == 409
    assert feed(c)["unread"] == 1
    assert c.post(BASE + "/seen", json={"ids": [latest["id"]]}).json() == {"confirmed": 1}
    assert not feed(c)["items"]
    release(ctx, key)
    today, = feed(c, period="today")["items"]
    assert today["id"] == latest["id"] and today["read"]
    _source(ctx, iid, key, online=False)
    offline, = feed(c, period="today")["items"]
    assert "离线" in offline["status"]
    _source(ctx, iid, key, online=True)
    assert feed(c)["unread"] == 0
    assert "离线" not in feed(c, period="today")["items"][0]["status"]


def test_earlier_changes_partial_source_and_private_scope(api, monkeypatch):
    import server.domains.personal_updates as events

    c, ctx = api
    rule = follow(ctx)
    ctx.search_curate._record_radar_poll(rule, 1, 3, "extra https://example.invalid/path", 1, {"private"})
    release(ctx, "SUN-322")
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE radar_subscriptions SET created_at='2025-01-01T01:02:03Z'")
        conn.execute("UPDATE personal_updates SET observed_at='2025-02-20T16:00:00Z'")
    monkeypatch.setattr(events, "utc_now_iso", lambda: "2025-02-21T00:15:00Z")
    assert feed(c, period="today", offset_min=480)["today"] == 1
    assert feed(c, period="today", offset_min=0)["today"] == 0
    current = feed(c)
    assert current["unread"] == 1
    assert "晴空" in current["incomplete"][0]["target"]
    assert "部分" in current["incomplete"][0]["reason"] and "invalid" not in json.dumps(current)
    req = current["items"][0]["id"]
    viewer = {"username": "visitor", "password": secrets.token_urlsafe(28)}
    assert c.post("/api/v1/users", json=viewer).is_success
    other = _login(c, viewer)
    private = c.get(BASE, headers=other).json()
    assert not private["incomplete"] and not private["items"]
    assert not c.post(BASE + "/seen", json={"ids": [req]}, headers=other).json()["confirmed"]
    assert c.post(f"{BASE}/{req}/want", headers=other).status_code == 409
    ctx.search_curate._record_radar_poll(rule, 1, 0, "", 0, set())
    assert not feed(c)["incomplete"]
    assert feed(c)["unread"] == 1


def test_cursor_and_cancelled_delayed_or_ignored_choices(api):
    c, ctx = api
    follow(ctx)
    for n in range(16):
        release(ctx, f"SUN-{510+n}")
    page = feed(c)
    assert len(page["items"]) == 12 and page["unread"] == 16
    ids = [x["id"] for x in page["items"]]
    release(ctx, "SUN-789")
    rest = feed(c, before=page["next_before"])
    assert not set(ids).intersection(r["id"] for r in rest["items"])
    assert len(rest["items"]) == 4 and not rest["next_before"]
    assert c.post(BASE + "/seen", json={"ids": ids}).json()["confirmed"] == 12
    assert feed(c)["unread"] == 5
    for key, decision in (("SUN-510", "defer"), ("SUN-511", "tombstone")):
        ctx.pool.decide(_item(c, key)["id"], decision)
        release(ctx, key)
    ctx.search_curate.set_radar_state("SUN-512", "wanted")
    ctx.search_curate.set_radar_state("SUN-512", "new")
    assert {x["number"] for x in feed(c)["items"]} == {"SUN-513", "SUN-789"}


def test_private_comparison_resolves_only_currently_allowed_sources(api):
    c, ctx = api
    key = "SUN-334"
    iid = _catalog(ctx, key)
    another = _catalog(ctx, "SUN-335")
    _source(ctx, iid, "visible", library="open")
    _source(ctx, iid, "upgrade", library="closed", tags=["4K"], sub=True)
    _source(ctx, another, "unshared", library="closed")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET runtime_sec=3720, actors_json='[\"白昼\"]',tags_json='[\"海边\"]'")
    params = {"ids": [another, iid, iid, 1000000]}
    items = c.post(ROOT + "/tonight", json=params).json()["items"]
    assert [x["id"] for x in items] == [another, iid]
    assert items[-1]["runtime"] == 3720 and items[-1]["marks"]
    viewer = dict(username="visitor", password=secrets.token_urlsafe(28), allowed_library_ids=["open"])
    assert c.post("/api/v1/users", json=viewer).is_success
    other = _login(c, viewer)
    visible, = c.post(ROOT + "/tonight", json=params, headers=other).json()["items"]
    assert visible["id"] == iid and not visible["marks"]
    assert visible["actors"] == ["白昼"] and visible["tags"] == ["海边"]
    assert c.post(ROOT + "/tonight", json={"ids": list(range(1, 26))}).status_code == 422
    with ctx.db.user_db() as conn:
        for table in ("favorites", "watch_later", "history", "play_progress"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_favourite_alerts_prove_the_new_subtitle_or_clearer_cut_on_the_same_file(api, tmp_path):
    from server.db.connection import utc_now_iso
    from server.providers.local_dir import LocalDirProvider
    from test_cloud_materials import library

    c, ctx = api
    root = tmp_path / "my-disk"
    library(c, root, "shelf")
    first = root / "SHOW-605-720p.mp4"
    first.write_bytes(b"sample")
    scan = LocalDirProvider(ctx.db).scan_library
    scan("shelf", root)
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'SHOW-605',?)", (utc_now_iso(),))
    scan("shelf", root)
    assert not feed(c)["items"]
    first.with_suffix(".en.srt").write_text("English")
    scan("shelf", root)
    assert not feed(c)["items"]
    first.with_suffix(".zh.srt").write_text("中文", encoding="utf-8")
    scan("shelf", root)
    arrival, = feed(c)["items"]
    assert "中文字幕" in arrival["reason"]
    scan("shelf", root)
    assert feed(c)["items"] == [arrival]
    c.post(BASE + "/seen", json={"ids": [arrival["id"]]})
    second = root / "SHOW-605-1080p.mp4"
    second.write_bytes(b"second cut")
    scan("shelf", root)
    latest, = feed(c)["items"]
    assert "1080p" in latest["reason"] and "字幕" not in latest["reason"]
    assert latest["source_id"] != arrival["source_id"] and latest["id"] != arrival["id"]
    with ctx.db.user_db() as conn:
        conn.execute("DELETE FROM favorites")
    assert not feed(c)["items"]


def test_wish_before_channel_queue_is_still_followed_without_dispatch(api):
    c, ctx = api
    key = "SUN-929"
    follow(ctx)
    release(ctx, key, pool=False)
    event, = feed(c)["items"]
    assert c.post(f"{BASE}/{event['id']}/want").is_success
    assert _item(c, key)["state"] == "wanted"
    with ctx.db.user_db() as conn:
        assert not conn.execute("SELECT 1 FROM pool_deliveries").fetchone()
    iid = _catalog(ctx, key)
    sid = _source(ctx, iid, key)
    arrived, = feed(c)["items"]
    assert arrived["kind"] == "ready" and arrived["source_id"] == sid
    assert _item(c, key)["state"] == "fulfilled"


def test_tonight_preserves_browsable_records_without_offering_phantom_playback(api):
    c, ctx = api
    info = _catalog(ctx, "SUN-634")
    local = _catalog(ctx, "SUN-635")
    offline = _catalog(ctx, "SUN-636")
    _source(ctx, local, "found", library="open")
    _source(ctx, offline, "offline", library="open")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET is_online=0 WHERE item_id=?", (offline,))
    assert c.post(f"/api/user/watch_later/{info}").is_success
    ids = [info, local, offline, 99999]
    page = c.post(ROOT + "/tonight", json={"ids": ids}).json()["items"]
    assert [i["id"] for i in page] == ids[:3]
    assert [i["source_count"] for i in page] == [0, 1, 1]
    assert [i["is_online"] for i in page] == [False, True, False]
    assert [i["watch_later"] for i in page] == [True, False, False]
    assert "preview_source_id" not in page[0] and "preview_source_id" not in page[2]
    visitor = dict(username="viewer", password=secrets.token_urlsafe(22), allowed_library_ids=["open"])
    assert c.post("/api/v1/users", json=visitor).is_success
    scoped = c.post(ROOT + "/tonight", json={"ids": ids}, headers=_login(c, visitor)).json()["items"]
    assert [i["id"] for i in scoped] == [local, offline]
    assert not any(i["watch_later"] for i in scoped)
