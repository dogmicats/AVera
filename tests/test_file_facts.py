"""Synthetic inventory only. Browsing must not touch mounted videos or stream URLs."""
import json
from pathlib import Path

import pytest

from server.db.connection import utc_now_iso
from server.ingest.local_copies import _revision
from server.ingest import file_measurements
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from test_subscription_inventory import api


def library(c, key, root="/fixtures", cloud=False):
    now = utc_now_iso()
    c.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
              "VALUES(?,?,'local',?,?,?,?)",
              (key, key, str(root), json.dumps(dict(is_cloud_mount=cloud)), now, now))


def media(c, mid, name, size, seconds, *, lib="home", **kwargs):
    return upsert_catalog_source(c, item_id=mid, provider="local", library_key=lib,
                                 file_path=name, file_size=size, duration_sec=seconds, **kwargs)


def browse(client, **opts):
    res = client.get("/api/user/browse", params=opts)
    assert res.status_code == 200, res.text[:150]
    return res.json()["items"]


def test_mounted_duration_across_details_and_streams_without_rescan(api):
    from test_source_clues import viewer
    client, ctx = api
    guest = viewer(client)
    key = "XVSR-914"
    with ctx.db.catalog_db() as c:
        library(c, "cloud", "/cloud", True)
        mid = upsert_catalog_item(c, canonical_key=key, title=key, runtime_sec=999)
        sid = media(c, mid, "/cloud/main.mp4", 100, 0, lib="cloud")
    with ctx.db.user_db() as c:
        chapters = [{"end_ms": n * 10000} for n in range(1, 17)]
        chapters.extend([{"end_sec": "bad"}, {"end_sec": -10}, {"source_id": sid + 1, "end_sec": 800}])
        c.execute("INSERT INTO media_chapters(canonical_key,chapters_json,updated_at) VALUES(?,?,?)",
                  (key, json.dumps(chapters), utc_now_iso()))

    def check(seconds, evidence):
        file, = client.get(f"/api/user/item/{mid}").json()["files"]
        source, = client.get(f"/api/v1/catalog/items/{key}").json()["sources"]
        public, = client.get(f"/api/v1/catalog/items/{key}", headers=guest).json()["sources"]
        assert public["duration_sec"] == seconds and "file_path" not in public
        assert file["duration"] == source["duration_sec"] == seconds
        assert file["file_fact"] == source["file_fact"]
        assert file["file_fact"]["seconds"] == seconds
        assert file["file_fact"]["evidence"] == evidence
        assert file["file_fact"]["measured"] == (evidence in {"measured", "file"})
        for url in (f"/api/user/streams/local/{mid}", f"/api/v1/streams/{key}"):
            stream, = client.get(url).json()["items"]
            assert stream["file_id"] == sid and stream["duration"] == seconds

    check(160, "chapters")
    with ctx.db.catalog_db() as c:
        c.execute("INSERT INTO video_fingerprints(source_id,item_id,duration_sec,computed_at) VALUES(?,?,180,?)",
                  (sid, mid, utc_now_iso()))
    check(180, "measured")
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT duration_sec FROM catalog_sources WHERE id=?", (sid,)).fetchone()[0] == 0
        c.execute("UPDATE catalog_sources SET duration_sec=200 WHERE id=?", (sid,))
    check(200, "file")


def test_duration_is_scoped_to_edition_even_when_other_library_is_hidden(api):
    _, ctx = api
    with ctx.db.catalog_db() as c:
        library(c, "home")
        library(c, "other")
        mid = upsert_catalog_item(c, canonical_key="CUT-101", title="Cuts")
        other = upsert_catalog_item(c, canonical_key="CUT-102", title="Other")
        a = media(c, mid, "/fixtures/main.mp4", 100, -1)
        b = media(c, mid, "/other/alt.mp4", 200, 0, lib="other")
        c.executemany("INSERT INTO video_fingerprints(source_id,item_id,duration_sec,computed_at) VALUES(?,?,?,?)",
                      [(a, other, 99, utc_now_iso()), (b, mid, 123, utc_now_iso())])
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO media_chapters(canonical_key,chapters_json,updated_at) VALUES(?,?,?)",
                  ("CUT-101", '[{"end_sec":500}]', utc_now_iso()))
    streams = ctx.media_exp.list_streams("CUT-101")["items"]
    assert {s["file_id"]: s["duration"] for s in streams} == {a: 0, b: 123}
    assert ctx.media_exp.list_streams("CUT-101", allowed_library_keys={"home"})["items"][0]["duration"] == 0
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET file_size=201 WHERE id=?", (b,))
    assert all(s["duration"] == 0 for s in ctx.media_exp.list_streams("CUT-101")["items"])


def test_probe_backfills_only_unknown_real_source_durations(api):
    from server.domains.file_facts import record
    _, ctx = api
    with ctx.db.catalog_db() as c:
        library(c, "home")
        mid = upsert_catalog_item(c, canonical_key="PROBE-100", title="Probe")
        for name, original, probe, expected in [
            ("zero.mp4", 0, 31, 31), ("negative.mp4", -1, 32, 32), ("known.mp4", 45, 33, 45),
            ("invalid.mp4", 0, -1, 0), ("stub.strm", 0, 34, 0),
        ]:
            sid = media(c, mid, name, 100, original, is_strm=name.endswith(".strm"))
            record(c, sid, {"duration_sec": probe}, 1)
            assert c.execute("SELECT duration_sec FROM catalog_sources WHERE id=?", (sid,)).fetchone()[0] == expected


@pytest.mark.parametrize("single", [True, False])
def test_fingerprint_backfills_only_unchanged_file(api, tmp_path, monkeypatch, single):
    from server.media import vhash
    _, ctx = api
    with ctx.db.catalog_db() as c:
        library(c, "home", tmp_path)
        mid = upsert_catalog_item(c, canonical_key="HASH-101", title="Fingerprint", content_type="clip")
        for name, seconds in [("unknown.mp4", 0), ("known.mp4", 42), ("changed.mp4", 0)]:
            path = tmp_path / name
            path.write_bytes(b"x" * 100)
            media(c, mid, str(path), 100, seconds)

    def probe(path, **kwargs):
        if path.name == "changed.mp4":
            with ctx.db.catalog_db() as c:
                c.execute("UPDATE catalog_sources SET file_size=101 WHERE file_path=?", (str(path),))
        return dict(ok=True, duration_sec=123, width=320, height=180, fps=25, bitrate_kbps=1,
                    codec="h264", vhash_hex="ab", keyframe_seq=[], preview_frames=[], watermark_penalty=0)

    monkeypatch.setattr(vhash, "compute_video_vhash", probe)
    service = vhash.PerceptualDedupService(ctx.db, tmp_path)
    result = service.index_single_item("HASH-101") if single else service.index_local_fingerprints()
    assert result["indexed"] == 2
    with ctx.db.catalog_db() as c:
        assert [tuple(r) for r in c.execute(
            "SELECT s.duration_sec,f.duration_sec FROM catalog_sources s LEFT JOIN video_fingerprints f "
            "ON f.source_id=s.id WHERE s.item_id=? ORDER BY s.id", (mid,)
        )] == [(123, 123), (42, 123), (0, None)]


def test_repeat_replacement_survives_catalog_upgrade_and_resets_only_its_own_facts(tmp_path):
    import sqlite3
    from contextlib import closing
    from server.db.connection import DatabaseManager, SchemaUpgradeError
    from server.db.schema import CATALOG_MIGRATIONS, CATALOG_SCHEMA_V13

    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    original = [m for m in CATALOG_MIGRATIONS if m[0] <= 12]
    db.init_and_migrate(catalog_migrations=original)
    with db.catalog_db() as c:
        library(c, "home")
        mid = upsert_catalog_item(c, canonical_key="DEMO-831")
        left = media(c, mid, "one.mp4", 200, 10, oshash="a")
        right = media(c, mid, "two.mp4", 200, 10, oshash="z")
        c.executemany("INSERT INTO source_observations(source_id,duration_sec,codec) VALUES(?,10,'test')",
                      [(left,), (right,)])

    def check_original(c):
        assert c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 12
        assert c.execute("SELECT COUNT(*) FROM source_observations WHERE codec='test'").fetchone()[0] == 2
        assert "INSERT OR REPLACE" in c.execute(
            "SELECT sql FROM sqlite_master WHERE name='catalog_source_replaced'").fetchone()[0]

    with pytest.raises(SchemaUpgradeError):
        db.init_and_migrate(catalog_migrations=original + [(13, "interrupted", CATALOG_SCHEMA_V13 + "INVALID;")])
    with db.catalog_db() as c:
        check_original(c)
    db.init_and_migrate()
    snapshot = next(db.backups_dir.glob("pre_upgrade_catalog_v12_*.db"))
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as c:
        check_original(c)
    with db.catalog_db() as c:
        for size, digest in [(200, "b"), (202, "b"), (200, "a")]:
            assert media(c, mid, "one.mp4", size, 10, oshash=digest) == left
            row = c.execute("SELECT * FROM source_observations WHERE source_id=?", (left,)).fetchone()
            assert row["replaced_at"] and row["duration_sec"] == 0 and not row["codec"]
            c.execute("UPDATE source_observations SET duration_sec=30 WHERE source_id=?", (left,))
            media(c, mid, "one.mp4", size, 10, oshash=digest)
            assert c.execute("SELECT duration_sec FROM source_observations WHERE source_id=?", (left,)).fetchone()[0] == 30
            assert c.execute("SELECT codec FROM source_observations WHERE source_id=?", (right,)).fetchone()[0] == "test"


def test_query_measures_same_visible_file_no_mixed_editions_stable_pages(api):
    client, ctx = api
    with ctx.db.catalog_db() as c:
        library(c, "home")
        library(c, "external", "/cloud", True)
        ids = [upsert_catalog_item(c, canonical_key=f"QX-{i}", title=str(i), runtime_sec=999,
                                   content_type="cn_selfie") for i in range(101, 108)]
        one = media(c, ids[0], "/fixtures/QX-101.mp4", 1000, 10)
        alt = media(c, ids[0], "/cloud/QX-101-C.mp4", 40, 300, lib="external", version_tags=["中字"])
        b = media(c, ids[1], "/fixtures/QX-102-CD2.mp4", 60, 21)
        a = media(c, ids[1], "/fixtures/QX-102-CD1.mp4", 80, 30)
        media(c, ids[2], "/fixtures/QX-103.mp4", 140, 40, is_online=False)
        media(c, ids[3], "/fixtures/QX-104.strm", 333, 777, is_strm=True, stream_ref="https://example.invalid/v")
        media(c, ids[4], "/fixtures/QX-105.mp4", 3000, 999, media_info={"metadata_source":"nfo"})
        media(c, ids[5], "/fixtures/QX-106-CD2.mp4", 123, 31)
        media(c, ids[5], "/fixtures/QX-106-CD4.mp4", 800, 34)
    assert browse(client, file_min_bytes="500", file_min_seconds="250") == []
    assert browse(client, file_min_bytes="500", sub="yes") == []
    assert browse(client, file_max_bytes=50, stock="local") == []
    assert browse(client, file_min_seconds=400) == []
    assert [o["id"] for o in browse(client, file_size_known="no")] == [ids[3]]
    assert {o["id"] for o in browse(client, file_duration_known="no")} == {ids[3], ids[4]}
    assert browse(client, file_min_bytes=140, file_max_bytes=140, file_min_seconds=50)[0]["id"] == ids[1]
    assert not browse(client, file_max_bytes=39)
    assert client.get("/api/user/browse?file_max_bytes=-1").status_code == 400
    assert client.get("/api/user/browse?file_min_seconds=50&file_max_seconds=10").status_code == 400
    assert client.get("/api/user/browse?file_min_seconds=50&file_duration_known=no").status_code == 400
    for col in ["file_duration","file_size"]:
        for order in ("asc","desc"):
            params = dict(sort=col, order=order)
            listed = browse(client, **params)
            paged = sum((browse(client, **params, offset=i, limit=2) for i in range(0,len(ids),2)), [])
            assert [i["id"] for i in paged] == [i["id"] for i in listed]
            assert len(set(i["id"] for i in listed)) == len(ids)
            assert {i["id"] for i in listed[-2:]} <= {ids[3],ids[4],ids[6]}
            facts = {o["id"]: o["file_fact"] for o in listed}
            assert facts[ids[0]]["source_id"] == (alt if col=="file_duration" else one)
            assert facts[ids[1]]["source_id"] == a and facts[ids[1]]["seconds"] == 51
            assert facts[ids[1]]["bytes"] == 140 and facts[ids[1]]["parts"] == 2
            assert facts[ids[2]]["online"] is False
            assert facts[ids[3]]["seconds"] is None and facts[ids[3]]["bytes"] is None
            assert facts[ids[5]]["parts"] == 1
            assert facts[ids[6]] is None
    details = client.get(f"/api/user/item/{ids[1]}").json()
    assert [(f["id"], f["file_fact"]["bytes"], f["file_fact"]["group_seconds"]) for f in details["files"]] == [
        (a,80,51),(b,60,51)]
    private = ctx.query_builder.query_items(dict(file_min_seconds=250), user_id=1, allowed_library_keys={"home"})
    assert not private["total"]


def test_dates_dont_promote_rescan_reconnect_rename_or_metadata_to_new_source(api):
    client, ctx = api
    with ctx.db.catalog_db() as c:
        library(c,"home")
        mid = upsert_catalog_item(c,canonical_key="QX-201",title="Demo",release_date="1993-01-01")
        c.execute("UPDATE catalog_items SET created_at='2020-02-01' WHERE id=?", (mid,))
        sid = media(c,mid,"/fixtures/QX-201.mp4",1000,10)
        c.execute("UPDATE catalog_sources SET created_at='2024-02-01' WHERE id=?", (sid,))
        c.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (sid,))
        c.execute("UPDATE catalog_sources SET file_path='renamed.mp4',is_online=1,updated_at=? WHERE id=?", (utc_now_iso(),sid))
        c.execute("UPDATE catalog_items SET title=title,updated_at=? WHERE id=?", (utc_now_iso(),mid))
        upsert_catalog_item(c,canonical_key="QX-202",title="New")
    assert browse(client, sort="recent")[0]["id"] != mid
    old = browse(client, sort="first_source")[0]
    assert old["id"] == mid and old["first_source_at"] == old["latest_source_at"] == "2024-02-01"
    assert not old["metadata_updated_at"]
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET poster_path='poster.jpg',title='Updated' WHERE id=?", (mid,))
    changed = browse(client, sort="metadata_updated")[0]
    assert changed["id"]==mid and changed["metadata_updated_at"] and changed["latest_source_at"]=="2024-02-01"
    with ctx.db.catalog_db() as c:
        new = media(c,mid,"QX-201-C.mp4",740,10,version_tags=["中字"])
        c.execute("UPDATE catalog_sources SET created_at='2025-01-01' WHERE id=?", (new,))
    result = browse(client,sort="latest_source")[0]
    assert result["first_source_at"] == "2024-02-01"
    assert result["latest_source_at"] == "2025-01-01" and result["file_fact"]["source_id"]==new
    assert result["release"]=="1993-01-01"


def test_reference_only_accepts_bound_proof_never_placeholder_bytes(api):
    client,ctx=api
    with ctx.db.catalog_db() as c:
        library(c,"home")
        library(c,"cloud", "/cloud",True)
        mid=upsert_catalog_item(c,canonical_key="QX-301",title="Synthetic")
        link=media(c,mid,"/cloud/t.strm",403,666,lib="cloud",is_strm=True,stream_ref="https://media.invalid/first")
        sid=media(c,mid,"/fixtures/t.mp4",40002,61,video_width=1280,video_height=720)
        rev=_revision(dict(c.execute("SELECT * FROM catalog_sources WHERE id=?",(link,)).fetchone()))
        c.execute("INSERT INTO local_copy_proofs(local_source_id,origin_source_id,origin_revision,same_cut,bytes,"
                  "mtime_ns,sha256) VALUES(?,?,?,1,40002,1,?)",(sid,link,rev,"a"*64))
    known=browse(client,stock="strm",file_min_seconds=10)[0]["file_fact"]
    assert (known["source_id"],known["bytes"],known["seconds"])==(link,40002,61)
    assert not ctx.query_builder.query_items(dict(stock="strm",file_min_bytes="200"),user_id=1,
                                            allowed_library_keys={"cloud"})["items"]
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET stream_ref='https://media.invalid/second' WHERE id=?", (link,))
    assert not browse(client,stock="strm",file_max_bytes="100000")
    source=next(s for s in client.get(f"/api/user/item/{mid}").json()["files"] if s["id"]==link)
    assert source["size"] == 0 and source["file_fact"]["evidence"]=="reference"


def test_idle_measurements_prefer_visible_and_exclude_remote(api,tmp_path,monkeypatch):
    client,ctx=api
    local=tmp_path/"reels"
    local.mkdir()
    with ctx.db.catalog_db() as c:
        library(c,"local",local)
        library(c,"cloud",tmp_path/"cloud",True)
        for name in ("first","visible","last","cloud"):
            mid=upsert_catalog_item(c,canonical_key=name,title=name)
            dest=local/(name+".mp4")
            dest.write_bytes(b"x"*120)
            media(c,mid,str(dest),120,699,lib="cloud" if name=="cloud" else "local",media_info={"metadata_source":"nfo"})
    probes=[]
    def measured(path,**kw):
        probes.append(path.name)
        return dict(duration_sec=4,width=320,height=200,codec="h264")
    monkeypatch.setattr(file_measurements,"probe_video_meta",measured)
    assert not browse(client,file_duration_known="yes") and probes==[]
    meter=file_measurements.Measurements(ctx.db)
    assert meter.tick(["cloud","visible"])
    assert probes==["visible.mp4"]
    found=browse(client,file_duration_known="yes")
    assert len(found)==1 and found[0]["file_fact"]["seconds"]==4 and found[0]["file_fact"]["codec"]=="h264"


def test_length_prefers_one_matching_file_then_labels_metadata_and_keeps_unknown_last(api):
    client, ctx = api
    with ctx.db.catalog_db() as c:
        library(c, "home")
        ids = [upsert_catalog_item(c, canonical_key=f"TIME-{i}", title=str(i), runtime_sec=d,
                                   content_type="cn_selfie") for i, d in enumerate((7260, 79, 0, 54, 0, 99))]
        media(c, ids[0], "/fixtures/01.mp4", 700, 29)
        media(c, ids[1], "/fixtures/02.strm", 90, 87, is_strm=True, stream_ref="https://example.invalid/02")
        media(c, ids[2], "/fixtures/03.mp4", 200, 0)
        media(c, ids[4], "/fixtures/05.mp4", 210, 37, is_online=False)
        media(c, ids[5], "/fixtures/06.mp4", 220, 0)
        media(c, ids[5], "/fixtures/06-C.mp4", 300, 65)
    for direction, indexes in (("asc", [0,4,3,5,1,2]), ("desc", [1,5,3,4,0,2])):
        rows = [r for off in (0,2,4) for r in browse(client, sort="length",order=direction,limit=2,offset=off)]
        assert [r["id"] for r in rows] == [ids[i] for i in indexes]
        by_id = {r["id"]: r for r in rows}
        assert by_id[ids[0]]["file_fact"]["seconds"] == 29
        assert "catalog_length_sec" not in by_id[ids[0]]
        assert by_id[ids[1]]["file_fact"]["seconds"] is None
        assert by_id[ids[1]]["catalog_length_sec"] == 79
        assert by_id[ids[3]]["catalog_length_sec"] == 54
        assert not by_id[ids[4]]["file_fact"]["online"]
    assert [i["id"] for i in browse(client, sort="length", file_max_seconds=60)] == [ids[4],ids[0]]
    assert [i["id"] for i in browse(client, sort="length", file_duration_known="yes")] == [ids[5],ids[4],ids[0]]
    assert browse(client, sort="runtime")[0]["id"] == ids[0]
    assert browse(client, sort="file_duration")[0]["id"] == ids[5]
