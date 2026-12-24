"""Product-facing progress across different cuts, devices and migrations."""
from __future__ import annotations

from server.domains.playback_history import check_source, detail_fields, save_progress
from test_subscription_inventory import _catalog, _source, api


def test_same_second_reverse_arrival_keep_each_cut_and_last_exit(api):
    client, ctx = api
    iid = _catalog(ctx, "DEMO-101")
    a = _source(ctx, iid, "short")
    b = _source(ctx, iid, "long")

    def report(source, position, duration, ms, v1=False):
        data = dict(position=position, duration=duration, client_ts=ms//1000, client_ts_ms=ms, file_key=f"f{source}")
        if v1:
            return client.post("/api/v1/user/history", json=dict(data,canonical_key="DEMO-101")).json()
        return client.post("/api/user/history", json=dict(data,metadata_id=iid)).json()

    assert report(a, 20, 250, 10100)["position"] == 20
    assert report(b, 44, 100, 10500, True)["position"] == 44
    late = report(a, 71, 250, 10400)
    assert late["stale_ignored"] and late["position"] == 44
    assert report(a, 33, 250, 10200)["stale_ignored"]
    detail = client.get(f"/api/user/item/{iid}").json()
    v1 = client.get("/api/v1/catalog/items/DEMO-101").json()["history"]
    history, = client.get("/api/user/history").json()["items"]
    for record in (detail, v1, history):
        assert record["resume_file_key"] == f"f{b}"
        assert record["position"] == 44 and record["duration"] == 100
        assert "source_stamp" not in record
    assert {r["file_key"]:r["position"] for r in detail["resume_versions"]} == {f"f{a}":71,f"f{b}":44}
    assert report(b, 21, 100, 10600)["position"] == 21  # rewound intentionally
    assert client.delete(f"/api/user/history/{iid}").is_success
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT count(*) FROM history_versions").fetchone()[0] == 0
    assert not client.get("/api/user/history").json()["items"]


def test_unknown_offline_moved_and_foreign_sources_never_assigned_by_order(api):
    client, ctx = api
    iid = _catalog(ctx, "DEMO-102")
    a = _source(ctx, iid, "short", library="alpha")
    b = _source(ctx, iid, "long", library="beta")
    c = _source(ctx, _catalog(ctx,"OTHER-103"), "other")
    data = dict(metadata_id=iid, position=87, duration=180, client_ts=20)
    assert client.post("/api/user/history", json=data).is_success
    def record():
        return client.get(f"/api/user/item/{iid}").json()
    unknown = record()
    assert unknown["resume_status"] == "unassigned" and not unknown["resume_file_key"]
    for key in (f"f{c}", "f99999", "legacy:f1"):
        assert client.post("/api/user/history", json=dict(data,file_key=key)).status_code == 422
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET oshash='0123456789abcdef',file_size=258000 WHERE id=?", (b,))
    assert client.post("/api/user/history", json=dict(data,file_key=f"f{b}")).is_success
    try:
        check_source(ctx.db, "DEMO-102", f"f{b}", {"alpha"})
        raise AssertionError("inaccessible source accepted")
    except ValueError:
        pass
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (b,))
    assert not record()["resume_file_key"] and "离线" in record()["resume_label"]
    with ctx.db.catalog_db() as conn:
        conn.execute("DELETE FROM catalog_sources WHERE id=?", (b,))
    assert not record()["resume_file_key"] and record()["resume_status"] == "unmatched"
    new = _source(ctx, iid, "moved")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET oshash='0123456789abcdef',file_size=258000 WHERE id=?", (new,))
    assert record()["resume_file_key"] == f"f{new}" and new != a
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET oshash='0123456789abcdef',file_size=258000 WHERE id=?", (a,))
    assert not record()["resume_file_key"]


def test_saved_moment_and_two_accounts(api):
    client, ctx = api
    iid = _catalog(ctx, "DEMO-104")
    a = _source(ctx, iid, "one")
    b = _source(ctx, iid, "two")
    pid = ctx.search_curate.create_moment_playlist("Demo")["id"]
    path = f"/api/v1/collections/moments/{pid}/items"
    for key in ("", f"f{b}"):
        assert client.post(path, json=dict(canonical_key="DEMO-104", start_ms=15500,end_ms=30000,file_key=key)).is_success
    assert client.post(path, json=dict(canonical_key="DEMO-104", start_ms=0,end_ms=1,file_key="f404")).status_code==422
    first, second = client.get("/api/v1/collections/moments").json()["items"][0]["items"]
    assert not first["file_key"] and first["version_status"] == "unassigned"
    assert second["file_key"] == f"f{b}" and second["start_ms"] == 15500
    for uid, key, pos in ((1,a,16), (2,b,43)):
        save_progress(ctx.db, uid, "DEMO-104", pos, 100, False, 21, 0, f"f{key}",None)
    ctx.discovery.clear_history(user_id=1)
    with ctx.db.user_db() as conn:
        hist, = conn.execute("SELECT * FROM history")
        assert hist["user_id"] == 2
        assert conn.execute("SELECT count(*) FROM history_versions").fetchone()[0] == 1
    assert detail_fields(ctx.db,2,"DEMO-104",hist,None)["resume_file_key"] == f"f{b}"
    assert not detail_fields(ctx.db,2,"DEMO-104",hist,set())["resume_versions"]



def test_portable_export_merge_move_and_rollback_preserve_distinct_cuts(api):
    import copy
    import json

    client, ctx = api
    ck = "STUDY-212"
    iid = _catalog(ctx, ck)
    a, b = _source(ctx, iid, "short"), _source(ctx, iid, "long")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET oshash='1223456789abcdef',file_size=401200 WHERE id=?", (b,))
    for stamp, sid, pos in [(10, a, 23.456), (12, b, 44.25)]:
        save_progress(ctx.db, 1, ck, pos, 140, False, stamp, 0, f"f{sid}", None)
    pid = ctx.search_curate.create_moment_playlist("Sample")["id"]
    for _ in range(2):
        assert client.post(f"/api/v1/collections/moments/{pid}/items", json={
            "canonical_key": ck, "start_ms": 23500, "end_ms": 25000, "file_key": f"f{b}",
        }).is_success
    bm = ctx.backup
    original = bm.export_portable()
    assert "/sample/" not in json.dumps(original)
    assert len(original["items"][0]["history"]["versions"]) == 2
    for _ in range(2):
        bm.import_portable(original)
    merged = bm.export_portable()
    assert merged["moment_playlists"] == original["moment_playlists"]
    assert merged["items"] == original["items"]
    bm.import_portable({"items": [], "moment_playlists": []}, mode="replace", user_id=1)
    empty = bm.export_portable()
    assert not empty["items"] and not empty["moment_playlists"]
    first = bm.latest_rollback_info(1)["file"]
    assert not bm.latest_rollback_info(2)["available"]
    bm.import_portable({"items": []}, mode="replace", user_id=2)
    assert bm.latest_rollback_info(2)["file"] != first
    assert bm.rollback_last_import(1)["restored_from"] == first
    restored = bm.export_portable()
    assert restored["items"] == original["items"]
    assert restored["moment_playlists"] == original["moment_playlists"]

    # Matching ordinal on a foreign machine must not stand in for proof of the same cut.
    other = copy.deepcopy(original)
    history = other["items"][0]["history"]
    for event in [history, *history["versions"], *other["moment_playlists"][0]["items"]]:
        event.pop("source_ref")
    with ctx.db.catalog_db() as conn:
        conn.execute("DELETE FROM catalog_sources WHERE id=?", (b,))
    moved = _source(ctx, iid, "moved")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET oshash='1223456789abcdef',file_size=401200 WHERE id=?", (moved,))
    bm.import_portable(other, mode="replace")
    data = client.get(f"/api/user/item/{iid}").json()
    assert data["resume_file_key"] == f"f{moved}"
    assert [(v["file_key"], v["position"]) for v in data["resume_versions"]] == [(f"f{moved}", 44.25)]
    moments = client.get("/api/v1/collections/moments").json()["items"][0]["items"]
    assert [m["file_key"] for m in moments] == [f"f{moved}"] * 2
    assert len(bm.export_portable()["items"][0]["history"]["versions"]) == 2


def test_legacy_history_path_match_repeat_and_newer_native_rewind(api, tmp_path):
    import sqlite3
    from test_migration_v3_and_golden import _build_synthetic_legacy_dir

    client, ctx = api
    src = _build_synthetic_legacy_dir(tmp_path / "legacy")
    with sqlite3.connect(src / "user.db") as conn:
        conn.execute("ALTER TABLE history ADD COLUMN file_key TEXT NOT NULL DEFAULT ''")
        conn.execute("UPDATE history SET file_key='f1'")
    _source(ctx, _catalog(ctx, "OTHER-228"), "unrelated")
    payload = {"legacy_dir": str(src)}
    assert client.post("/api/v1/migration/run", json=payload).is_success
    with ctx.db.user_db() as conn:
        a, b = conn.execute("SELECT * FROM history ORDER BY canonical_key DESC")
        assert a["canonical_key"] == "SSIS-406" and a["file_key"] and a["file_key"] != "f1"
        assert b["canonical_key"] == "IPZZ-932" and not b["file_key"]
    save_progress(ctx.db, 1, "SSIS-406", 22, 110, False, 100, 0, a["file_key"], None)
    with sqlite3.connect(src / "user.db") as conn:
        conn.execute("UPDATE history SET duration=2000,finished=1,position=1800,played_at='2020-01-01T00:00:00Z'")
    for _ in range(2):
        assert client.post("/api/v1/migration/incremental", json=payload).is_success
    with ctx.db.user_db() as conn:
        rows = conn.execute(
            "SELECT position,duration,finished FROM history WHERE canonical_key='SSIS-406' UNION ALL "
            "SELECT position,duration,finished FROM history_versions WHERE canonical_key='SSIS-406'"
        ).fetchall()
    assert [tuple(r) for r in rows] == [(22, 110, 0)] * 2


def test_emby_short_pages_multiple_versions_legacy_rating_and_unknowns(api, tmp_path):
    import httpx
    import sqlite3
    import pytest
    from server.providers.emby_jellyfin import EmbyJellyfinProvider
    from server.db.import_jvedio import JvedioImporter

    _, ctx = api
    starts = []
    dated = [{"Id": str(i), "Name": "STUDY-281", "Path": f"/sample/STUDY-281{tag}.mp4",
              "RunTimeTicks": dur*10_000_000, "UserData": {
                  "PlaybackPositionTicks": pos*10_000_000, "Played": i == 1,
                  "LastPlayedDate": f"2021-03-0{i}T00:00:00Z", "Rating": 2,
              }} for i, tag, dur, pos in [(1, "", 700, 654), (2, "-C", 120, 11)]]
    mode = "valid"

    def send(req):
        if req.url.path == "/Users":
            return httpx.Response(200, json=[{"Id": "owner", "Name": "owner"}])
        start = int(req.url.params["StartIndex"])
        starts.append(start)
        if mode == "short":
            return httpx.Response(200, json={"Items": dated[start:start+1], "TotalRecordCount": 3})
        if mode == "stuck":
            return httpx.Response(200, json={"Items": dated[:1]})
        return httpx.Response(200, json={"Items": dated[start:start+1]})

    bridge = EmbyJellyfinProvider(ctx.db, ctx.proxy_router, ctx.path_mapper, transport=httpx.MockTransport(send))
    def sync():
        return bridge.sync_library(library_key="remote", base_url="http://example.invalid", api_key="", username="owner")

    assert sync()["history_imported"] == 2
    assert starts == [0, 1, 2]
    assert sync()["history_imported"] == 0
    with ctx.db.user_db() as conn:
        (history,) = conn.execute("SELECT * FROM history")
        assert (history["duration"], history["position"], history["finished"]) == (120, 11, 0)
        assert conn.execute("SELECT count(*) FROM history_versions").fetchone()[0] == 2
    save_progress(ctx.db, 1, "STUDY-281", 9, 120, False, 121, 0, history["file_key"], None)
    for d in dated:
        d["UserData"].pop("LastPlayedDate")
    assert sync()["history_imported"] == 0
    for mode in ("short", "stuck"):
        with pytest.raises(ValueError):
            sync()
    source = tmp_path / "jvedio.db"
    with sqlite3.connect(source) as db:
        db.executescript("""
            CREATE TABLE metadata(DataID INTEGER,Title TEXT,Grade REAL,ViewDate TEXT);
            CREATE TABLE metadata_video(DataID INTEGER,VID TEXT);
            INSERT INTO metadata VALUES(1,'A',5,'2022-03-01');
            INSERT INTO metadata_video VALUES(1,'STUDY-281');
        """)
    for _ in range(2):
        JvedioImporter(ctx.db).inspect_and_import(source, dry_run=False)
    with ctx.db.user_db() as conn:
        (history,) = conn.execute("SELECT position,duration,finished FROM history")
        assert tuple(history) == (9, 120, 0)
        assert conn.execute("SELECT score FROM user_ratings").fetchone()[0] == 2
