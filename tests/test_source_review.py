"""Checking a source never alters the underlying media, permissions or delivery queue."""
from pathlib import Path
import threading

from server.providers import local_dir
from server.providers.base import upsert_catalog_item
from server.providers.fs_probe import PathState, ProbeResult
from test_file_facts import library, media
from test_source_clues import viewer
from test_subscription_inventory import api


API = "/api/v1/source-review"


def review(client, group="pending", **params):
    res = client.get(API, params={"group":group, **params})
    assert res.is_success and "no-store" in res.headers["cache-control"], res.text[:150]
    return res.json()


def choose(client, row, action="keep", **kwargs):
    return client.post(f"{API}/{row['source_id']}", json={"action":action, "stamp":row["stamp"]}, **kwargs)


def test_equal_size_is_not_evidence_by_itself(api, monkeypatch):
    client, ctx = api
    with ctx.db.catalog_db() as c:
        library(c,"home")
        library(c,"cloud","/mounted",True)
        items = []
        for n, (kind, leaf) in enumerate((
            ("jav","ACT-101/example.com.mp4"), ("cn_selfie","海上落日.mp4"), ("comic_3d","短剧 第 3 集.mp4"),
            ("jav","ACT-104-CD1.mkv"), ("cn_selfie","室外宣传片.mp4"), ("cn_selfie","video.mp4"),
        )):
            key=f"ACT-{n+101}"
            iid = upsert_catalog_item(c, canonical_key=key, title=f"试片 {n}", content_type=kind)
            items.append(media(c,iid,f"/mounted/{leaf}",10*1024**2,72,lib="cloud"))
        media(c,iid,"/private/ref.strm",110,55, is_strm=True,stream_ref="https://demo.invalid/movie")
        media(c,iid,"/large/movie.mp4",129000000,3100)

    def no_io(self,*args,**kwargs):
        if str(self).replace("\\","/").startswith("/mounted"):
            raise AssertionError("probe on a browse request")
        return native(self,*args,**kwargs)
    native = Path.stat
    monkeypatch.setattr(Path,"stat",no_io)
    report = review(client)
    assert {x["source_id"] for x in report["items"]}=={items[0],items[4]}
    assert report["counts"]["small"]==6
    all_small = review(client,"small")
    assert "/mounted" not in str(all_small) and "demo.invalid" not in str(all_small)
    assert [i["filename"] for i in review(client,"small",q="落日")["items"]]==["海上落日.mp4"]
    row=report["items"][0]
    other=viewer(client)
    assert client.get(API,headers=other).status_code==403
    assert choose(client,row,headers=other).status_code==403
    assert choose(client,row).is_success
    assert choose(client,row,"ignore").status_code==409
    assert review(client)["counts"]["kept"]==1
    marked=review(client,"kept")["items"][0]
    assert choose(client,marked,"reset").is_success
    assert review(client)["total"]==2
    assert choose(client,row,"ignore").is_success
    assert review(client,"ignored")["total"]==1
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET file_size=file_size+10 WHERE id=?", (row["source_id"],))
    assert review(client,"ignored")["total"]==0
    assert choose(client,row).status_code==409
    with ctx.db.user_db() as c:
        assert c.execute("SELECT COUNT(*) FROM download_tasks").fetchone()[0]==0


def test_old_promotion_is_reviewable_but_not_auto_purged_or_reclassified(api):
    from server.providers.local_dir import purge_misclassified_sidecar_items

    client, ctx = api
    with ctx.db.catalog_db() as c:
        library(c, "home")
        iid = upsert_catalog_item(c, canonical_key="TEST-111", title="试片", content_type="cn_selfie")
        media(c, iid, "/fixtures/TEST-111/主片.mp4", 130_000_000, 1450)
        media(c, iid, "/fixtures/TEST-111/视频1.mp4", 900_000, 6)
        sid = media(c, iid, "/fixtures/TEST-111/線上美女聊天 demo.cc.mp4", 900_000, 6)
    rows = review(client)["items"]
    assert [row["source_id"] for row in rows] == [sid]
    assert "推广" in rows[0]["reason"]
    assert purge_misclassified_sidecar_items(ctx.db) == {"removed_items": 0, "removed_sources": 0}
    assert choose(client, rows[0]).is_success
    assert review(client)["total"] == 0
    assert review(client, "kept")["items"][0]["source_id"] == sid


def files(ctx,root):
    with ctx.db.catalog_db() as c:
        library(c,"home",root)
    root.mkdir(exist_ok=True)
    a,b=root/"AAZ-123.mp4",root/"AAZ-456.mp4"
    a.write_bytes(b"movie A"*41)
    b.write_bytes(b"movie B"*42)
    report=ctx.local_provider.scan_library("home",root)
    assert report["scanned"]==2
    return a,b,report


def test_confirmed_location_and_restore_private_decisions(api,tmp_path):
    client,ctx=api
    root=tmp_path/"storage"
    a,b,report=files(ctx,root)
    saved=review(client,"small",q="123")["items"][0]
    assert choose(client,saved).is_success
    with ctx.db.catalog_db() as c:
        key=c.execute("SELECT canonical_key FROM catalog_items WHERE id=?",(saved["item_id"],)).fetchone()[0]
    assert client.put(f"/api/v1/user/favorites/{key}").is_success
    assert client.put(f"/api/v1/user/ratings/{key}",json={"score":5}).is_success
    assert client.post("/api/user/history",json=dict(metadata_id=saved["item_id"],file_key=f"f{saved['source_id']}",
                       position=33.5,duration=118,client_ts=100)).is_success
    moved=root/"another"/a.name
    moved.parent.mkdir()
    a.rename(moved)
    scan=lambda **kw:ctx.local_provider.scan_library("home",root,**kw)
    assert scan()["healed_moved_files"]==1
    assert not review(client,"missing")["total"]
    assert review(client,"kept")["items"][0]["source_id"]==saved["source_id"]
    outside=tmp_path/"detached.mp4"
    moved.rename(outside)
    assert scan(limit=1)["marked_offline"]==0
    assert not review(client,"missing")["total"]
    assert scan()["marked_offline"]==1
    missing,=review(client,"missing")["items"]
    assert missing["source_id"]==saved["source_id"] and not missing["online"]
    assert "删除" not in missing["reason"]
    assert choose(client,missing,"keep").status_code==409
    assert choose(client,missing,"ignore").is_success
    assert not review(client,"missing")["total"]
    ignored,=review(client,"ignored")["items"]
    assert choose(client,ignored,"reset").is_success
    assert review(client,"missing")["total"]==1
    outside.rename(moved)
    scan()
    assert review(client,"missing")["total"]==0
    assert review(client,"kept")["items"][0]["online"]
    detail=client.get("/api/v1/catalog/items/"+key).json()
    assert detail["favorite"] and detail["rating"]==5
    with ctx.db.user_db() as c:
        row=c.execute("SELECT position,file_key FROM history WHERE canonical_key=?", (key,)).fetchone()
        assert tuple(row)==(33.5,"f"+str(saved["source_id"]))
    assert moved.read_bytes()==b"movie A"*41 and b.read_bytes()==b"movie B"*42


def test_no_loss_verdict_for_unmounted_empty_interrupted_or_permission_error(api,tmp_path,monkeypatch):
    client,ctx=api
    root=tmp_path/"drive"
    a,b,report=files(ctx,root)
    def scan(**kw):
        return ctx.local_provider.scan_library("home",root,**kw)
    # A different root is mounted under the old path with a byte-identical copy.
    detached=tmp_path/"away"
    root.rename(detached)
    assert not scan()["root_online"]
    root.mkdir()
    assert not review(client,"missing")["total"] and scan()["scanned"]==0
    replica=root/"another.mp4"
    replica.write_bytes((detached/a.name).read_bytes())
    assert scan()["healed_moved_files"]==0
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT COUNT(*) FROM catalog_sources").fetchone()[0]==3
    assert not review(client,"missing")["total"]
    root.rename(tmp_path/"other")
    detached.rename(root)
    scan(prev_dir_mtimes=report["dir_mtimes"])
    assert review(client,"small",q="456")["items"][0]["online"]
    a.rename(tmp_path/"one.mp4")
    b.rename(tmp_path/"two.mp4")
    scan()
    assert not review(client,"missing")["total"]
    (tmp_path/"two.mp4").rename(b)
    stop=threading.Event()
    stop.set()
    assert scan(stop_event=stop)["interrupted"]
    assert not review(client,"missing")["total"]
    original=local_dir.probe_path
    monkeypatch.setattr(local_dir,"probe_path",lambda p:ProbeResult(PathState.MOUNT_UNAVAILABLE)
                        if Path(p)==a else original(p))
    scan()
    assert not review(client,"missing")["total"]
    monkeypatch.setattr(local_dir,"probe_path",original)
    scan(is_cloud_mount=True)
    assert not review(client,"missing")["total"]
    assert scan()["ok"]
    assert review(client,"missing",q="123")["total"]==1
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT COUNT(*) FROM catalog_sources").fetchone()[0]==3


def test_repeated_attachment_is_a_lead_not_a_deletion(api):
    from server.providers.local_dir import purge_misclassified_sidecar_items
    client,ctx=api
    with ctx.db.catalog_db() as c:
        library(c,"home")
        for n in (1,2,3):
            iid=upsert_catalog_item(c,canonical_key=f"RPT-{n:03}",title=str(n),content_type="cn_selfie")
            media(c,iid,f"/home/look-{n}/watch.mp4",10000000,50)
            media(c,iid,f"/home/look-{n}/watch-{n}-CD1.mp4",10000000,75,disc_part="CD1")
        media(c,iid,"/home/holiday/trailer.mp4",13000000,42)
    rows=review(client)["items"]
    assert len(rows)==4 and len([r for r in rows if "同名" in r["reason"]])==3
    keep=next(x for x in rows if x["filename"]=="trailer.mp4")
    assert choose(client,keep).is_success
    assert purge_misclassified_sidecar_items(ctx.db)=={"removed_items":0,"removed_sources":0}
    assert review(client,"small")["total"]==7
    assert len(review(client,"kept")["items"])==1


def test_junk_ad_videos_detected_and_purged(api):
    from server.db.canonical import is_junk_ad_video
    from server.providers.local_dir import purge_misclassified_sidecar_items

    assert is_junk_ad_video("社区最新情报.mp4") is True
    assert is_junk_ad_video("社區 最 新 情 報.mp4") is True
    assert is_junk_ad_video("台湾uu美少女直播 20年信誉保证服务全球.mp4") is True
    assert is_junk_ad_video("18+游戏大全(996gg.cc)-七龍珠H版-三國志H版-三國群淫傳等.mp4") is True
    assert is_junk_ad_video("WAAA-720-C.mp4") is False
    assert is_junk_ad_video("WAAA-720 美少女直播.mp4") is False

    client, ctx = api
    with ctx.db.catalog_db() as c:
        library(c, "cloud")
        iid = upsert_catalog_item(c, canonical_key="WAAA-720", title="real", content_type="jav")
        media(c, iid, "/cloud/WAAA-720/WAAA-720.mp4", 4_000_000_000, 7200)
        media(c, iid, "/cloud/WAAA-720/社區 最 新 情 報.mp4", 14_000_000, 0)
        media(c, iid, "/cloud/WAAA-720/台湾uu美少女直播 20年信誉保证服务全球.mp4", 13_000_000, 0)
        media(c, iid, "/cloud/WAAA-720/18+游戏大全(996gg.cc)-七龍珠H版-三國志H版-三國群淫傳等.mp4", 1_900_000, 0)

    res = purge_misclassified_sidecar_items(ctx.db)
    assert res["removed_sources"] == 3
    assert res["removed_items"] == 0
    with ctx.db.catalog_db() as c:
        left = [r[0] for r in c.execute("SELECT file_path FROM catalog_sources WHERE item_id=?", (iid,)).fetchall()]
    assert left == ["/cloud/WAAA-720/WAAA-720.mp4"]


def test_junk_phrase_alone_does_not_remove_a_feature_or_standalone_clip(api):
    from server.providers.local_dir import purge_misclassified_sidecar_items

    _, ctx = api
    with ctx.db.catalog_db() as c:
        library(c, "cloud")
        iid = upsert_catalog_item(c, canonical_key="TEST-812", title="sample", content_type="jav")
        media(c, iid, "/cloud/main/社区最新情报.mp4", 500_000_000, 1800)
        media(c, iid, "/cloud/other/社区最新情报.mp4", 5_000_000, 60)
        media(c, iid, "/cloud/main/TEST-812.mp4", 420_000_000, 1600)
    assert purge_misclassified_sidecar_items(ctx.db) == {"removed_items": 0, "removed_sources": 0}
