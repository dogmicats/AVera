"""Isolated mounts, synthetic video, real HTTP, SQLite and FFmpeg."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_subscription_inventory import api
from server.db.connection import utc_now_iso
from server.media import cloud_permissions as grants, cloud_reads


def base(k="cloud"):
    return "/api/v1/cloud-permissions/" + k


def folder(ctx, root, key="cloud", *, ro=False):
    root.mkdir()
    now = utc_now_iso()
    with ctx.db.catalog_db() as c:
        c.execute("INSERT INTO libraries(library_key,name,root_path,provider,config_json,read_only,"
                  "writeback_enabled,created_at,updated_at) VALUES(?,?,?,'local',?,?,?,?,?)",
                  (key,key,str(root),json.dumps({"is_cloud_mount":True}),int(ro),int(not ro),now,now))
    return root


def add(ctx, root, key="cloud", *, name="sample.mkv", item=None, num="QA-001", size=100):
    f = root/name
    if not f.exists():
        f.write_bytes(b"x"*size)
    now = utc_now_iso()
    with ctx.db.catalog_db() as c:
        iid = item or c.execute("INSERT INTO catalog_items(canonical_key,number,title,content_type,created_at,updated_at)"
                                " VALUES(?,?,?,'cn',?,?)", (num,num,"Synthetic",now,now)).lastrowid
        sid = c.execute("INSERT INTO catalog_sources(library_key,item_id,provider,external_id,file_path,file_size,"
                        "is_online,created_at,updated_at) VALUES(?,?,'local',?,?,?,1,?,?)",
                        (key,iid,str(f),str(f),f.stat().st_size,now,now)).lastrowid
    return iid, sid


def save(c, key="cloud", **opts):
    conf = c.get(base(key)).json()
    updated = c.put(base(key),json={"revision":conf["revision"],"policy":{**conf["policy"], **opts},
                                    "acknowledge":True})
    assert updated.is_success, updated.text
    return updated.json()


def request(c, action, key="cloud", full=False):
    item = c.get(base(key)+"/sources").json()["items"][0]
    return c.post(base(key)+"/read",json={"action":action,"source_id":item["id"],
                                          "revision":item["revision"],"full":full})


def test_grant_default_revoke_and_rebind(api,tmp_path):
    c,ctx = api
    root = folder(ctx,tmp_path/"mount",ro=True)
    add(ctx,root)
    conf = c.get(base()).json()
    assert not conf["legacy_cover"] and conf["policy"]["cover"] == "off"
    assert ctx.cloud_cover_drip.pick_next_candidate() is None
    assert len(c.get(base()+"/sources?q=sample").json()["items"]) == 1
    assert c.get(base()+"/sources?q=missing").json()["items"] == []
    assert request(c,"probe").status_code == 409
    change = {"revision":conf["revision"],"policy":{"probe":"manual"}}
    assert c.put(base(),json=change).status_code == 409
    assert c.put(base(),json={**change,"policy":{"nfo":True},"acknowledge":True}).status_code == 409
    save(c,probe="manual")
    assert c.put(base(),json={**change,"acknowledge":True}).status_code == 409
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET root_path=? WHERE library_key='cloud'",(str(tmp_path),))
        db.execute("UPDATE libraries SET root_path=? WHERE library_key='cloud'",(str(root),))
    assert c.get(base()).json()["policy"]["probe"] == "off"
    c.headers.clear()
    c.cookies.clear()
    assert c.get(base()).status_code in (401,403)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg + ffprobe")
@pytest.mark.parametrize("suffix,codec",[("mkv","srt"),("mp4","mov_text")])
def test_video_reads(api,tmp_path,suffix,codec):
    c,ctx = api
    root = folder(ctx,tmp_path/"mount",ro=True)
    s = tmp_path/"test.srt"
    s.write_text("1\n00:00:00,100 --> 00:00:01,900\nFirst text\n\n2\n00:00:04,000 --> 00:00:04,900\nLast cue\n")
    f = root / ("test."+suffix)
    subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=s=640x360:d=5:r=25",
                    "-i",str(s),"-q:v","3","-c:v","mpeg4","-c:s",codec,str(f)],check=True)
    assert f.stat().st_size > grants.MIB
    _,sid = add(ctx,root,name=f.name)
    save(c,probe="manual",subtitle="manual",cover="manual",interval=0,per_mib=1)
    r = request(c,"subtitle")
    assert r.status_code == 409 and "单文件" in r.text
    assert c.get(base()).json()["usage"]["bytes"] == 0
    req = dict(source_id=sid, revision=c.get(base()+"/sources").json()["items"][0]["revision"],
               action="subtitle", full=True)
    req.update(c.post(base()+"/prepare",json=req).json())
    assert c.post(base()+"/read",json={**req, "action":"probe"}).status_code == 409
    r = c.post(base()+"/read",json=req)
    assert r.is_success,r.text
    assert c.post(base()+"/read",json=req).status_code==409
    assert request(c,"subtitle").status_code == 409
    assert any(b"Last cue" in x.read_bytes() for x in ctx.subtitles.subtitles_dir.glob("*.srt"))
    save(c,per_mib=4)
    r = request(c,"probe")
    assert r.is_success and "640" in r.text,r.text
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT width FROM source_observations WHERE source_id=?",(sid,)).fetchone()[0]==640
    r = request(c,"cover")
    assert r.is_success,r.text
    assert (ctx.media_exp.frames_dir/str(sid)/"0.cover.jpg").exists()
    assert list(root.iterdir()) == [f]
    print(suffix, c.get(base()).json()["usage"])


def test_shared_budget_and_restart(api,tmp_path):
    c,ctx=api
    for key in ("cloud","second"):
        root=folder(ctx,tmp_path/key,key)
        add(ctx,root,key,num=key)
        save(c,key,group="common",probe="manual",daily_files=1,interval=0)
    with cloud_reads.lease(ctx.db,"common"):
        assert "已有读取" in request(c,"probe").text
    assert request(c,"probe").status_code==409  # bad video still counts
    grants.install(ctx.db)
    assert "额度" in request(c,"probe","second").text
    assert c.get(base("second")).json()["usage"]["bytes"] == 100


def test_legacy_install_and_auto(api,tmp_path):
    c,ctx=api
    root=folder(ctx,tmp_path/"mount")
    add(ctx,root)
    with ctx.db.catalog_db() as db:
        db.execute("DROP TABLE cloud_grants")
    grants.install(ctx.db)
    assert c.get(base()).json()["legacy_cover"]
    assert ctx.cloud_cover_drip.pick_next_candidate()
    save(c,probe="auto",interval=0)
    assert not ctx.cloud_cover_drip.pick_next_candidate()
    cloud_reads.tick(ctx)
    cloud_reads.tick(ctx)
    assert c.get(base()).json()["usage"]["attempts"]==1

def test_legacy_parent_cannot_open_disallowed_child(api,tmp_path,monkeypatch):
    c,ctx=api
    root=folder(ctx,tmp_path/"mount")
    sub=root/"child"
    sub.mkdir()
    add(ctx,sub)
    with ctx.db.catalog_db() as db:
        db.execute("DROP TABLE cloud_grants")
    grants.install(ctx.db)
    assert ctx.cloud_cover_drip.pick_next_candidate()
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO libraries(library_key,name,root_path,provider,config_json,read_only,"
                   "writeback_enabled,created_at,updated_at) VALUES('child','child',?,'local',?,1,0,?,?)",
                   (str(sub),json.dumps({"is_cloud_mount":True}),utc_now_iso(),utc_now_iso()))
    save(c,"child")
    def no_read(*args,**kwargs):
        pytest.fail("legacy opened a file inside the revoked child")
    monkeypatch.setattr(Path,"open",no_read)
    assert not ctx.cloud_cover_drip.pick_next_candidate()
    assert ctx.cloud_cover_drip.run_one_step(ignore_busy=True)["action"]=="idle"


def test_equal_size_replacement_blocks_full_before_reservation(api,tmp_path):
    c,ctx=api
    root=folder(ctx,tmp_path/"mount")
    _,sid=add(ctx,root)
    save(c,probe="manual")
    req=dict(action="probe",full=True,source_id=sid,revision=c.get(base()+"/sources").json()["items"][0]["revision"])
    req.update(c.post(base()+"/prepare",json=req).json())
    path=root/"sample.mkv"
    old=path.stat().st_mtime_ns
    path.rename(root/"previous.mkv")
    path.write_bytes(b"Z"*100)
    assert c.post(base()+"/read",json=req).status_code==409
    import os
    os.utime(path,ns=(old+2000000000,old+2000000000))
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET media_info_json=? WHERE id=?",
                   (json.dumps({"mount_stamp_ns":old}),sid))
    assert request(c,"probe").status_code==409
    assert c.get(base()).json()["usage"]["attempts"]==0


def test_separately_enabled_preview_counts_towards_mount_limits(api,tmp_path,monkeypatch):
    from test_bounded_previews import MemoryReader
    from server.media.preview_budget import Deferred, Frame, Limit
    from server.media.preview_store import Store
    from dataclasses import replace
    from types import SimpleNamespace
    from server.media import preview_budget
    clock = [5000]
    monkeypatch.setattr(preview_budget,"time",SimpleNamespace(time=lambda:clock[0],monotonic=lambda:clock[0]))
    c,ctx=api
    folder(ctx,tmp_path/"mount")
    reader=MemoryReader()
    reader.segments=[b"a"*65536]
    store=Store(tmp_path/"preview.sqlite")
    frame=Frame("a"*64,"b"*64,"c"*64,800000,0,65536,0)
    limits=Limit(10,1024*1024,2,65536,1,3)
    def run(f):
        return cloud_reads.read_preview(ctx.db,"cloud",reader,store,f,limits,lambda _:True)
    save(c,probe="manual",daily_files=1,interval=0)
    assert len(run(frame))==65536
    for key in "def":
        with pytest.raises(Deferred,match="quota"):
            run(replace(frame,revision=key*64))
    with store.reading() as db:
        assert tuple(db.execute("SELECT failures,reason FROM accounts").fetchone()) == (0,"read")
        assert db.execute("SELECT count(*) FROM charges").fetchone()[0]==1
    assert reader.requests==1 and reader.consumed==65536
    save(c,daily_files=2)
    clock[0] += 4
    with pytest.raises(Deferred,match="sampled"):
        run(frame)
    assert c.get(base()).json()["usage"]["attempts"]==1
    reader.hook=lambda:save(c,probe="off")
    with pytest.raises(Deferred,match="withdrawn"):
        run(replace(frame,revision="f"*64))
    assert reader.requests==2 and reader.consumed==98304
    assert c.get(base()).json()["usage"]["bytes"] == 98304
