"""Rehearse on an isolated writable directory, never on a mounted user volume."""
import json
from pathlib import Path

import pytest

from test_subscription_inventory import api
from test_cloud_permissions import save, folder, add, base
from test_organizer_safe import KEY, seed, policy, preview, execute, undo
from server.scraper import cloud_move


def mounted(ctx,tmp):
    src=seed(ctx,tmp)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET config_json=? WHERE library_key=?", (json.dumps({"is_cloud_mount":True}),KEY))
        db.execute("UPDATE catalog_sources SET file_size=? WHERE library_key=?",(src.stat().st_size,KEY))
    return src


def test_granular_organize_and_undo(api,tmp_path):
    c,ctx=api
    src=mounted(ctx,tmp_path)
    policy(c,mode="rename",write_images=True)
    assert not preview(c)["can_execute"]
    save(c,KEY,nfo=True,move=True)
    assert not preview(c)["can_execute"]
    save(c,KEY,images=True)
    p=preview(c)
    assert p["can_execute"],p
    assert len(list(src.parent.iterdir())) == 2
    save(c,KEY,interval=7)
    assert not execute(c,p).is_success
    p=preview(c)
    dst=Path(p["items"][0]["dst_path"])
    result=execute(c,p).json()
    assert result["ok"],result
    assert not src.exists() and dst.is_file() and dst.with_suffix(".nfo").exists()
    assert list(dst.parent.glob("*.jpg"))
    assert not execute(c,p).is_success
    save(c,KEY,interval=12)
    undo(c,result)
    assert src.exists() and not dst.exists() and len(list(src.parent.iterdir()))==2


def test_cloud_move_block_and_cleanup(api,tmp_path,monkeypatch):
    c,ctx=api
    src=mounted(ctx,tmp_path)
    save(c,KEY,move=True)
    policy(c,mode="copy",write_nfo=False)
    assert not preview(c)["can_execute"]
    policy(c,mode="move",write_nfo=False)
    p=preview(c)
    assert p["can_execute"],p
    def fail(*args,**kwargs):
        raise OSError("mount lost")
    import server.scraper.organize_journal as journal
    monkeypatch.setattr(journal,"move_new",fail)
    result=execute(c,p).json()
    assert not result["ok"] and result["failed"]==1 and src.exists()
    assert not preview(c)["can_execute"]
    cleanup=ctx.lib_housekeeping.execute_cleanup(paths=[str(src)], dry_run=False)
    assert not cleanup["moved_count"] and cleanup["rejected"] and src.exists()

def prepare(api, tmp_path, mode="preview", old="recycle"):
    c,ctx=api
    root=folder(ctx,tmp_path/"cloud")
    iid,_=add(ctx,root,name="previous.mp4")
    save(c,wash=mode,old=old,move=True)
    r=c.put("/api/v1/organizer/policies/cloud",json={"mode":"rename","enabled":True,"preset":"flat_number"})
    assert r.is_success,r.text
    _,sid=add(ctx,root,item=iid,name="new.mp4",size=174)
    return root,sid


def task(c):
    return c.get(base()+"/wash").json()["items"][0]


def post(c,item,confirm=True):
    return c.post(base()+"/wash", json={k:item[k] for k in ("action","id","version")}|{"confirm":confirm})


@pytest.mark.parametrize("mode,old",[("preview","archive"),("auto","recycle")])
def test_new_edition_and_reversible_review(api,tmp_path,monkeypatch,mode,old):
    from server.scraper import cloud_wash
    c,ctx=api
    root,sid=prepare(api,tmp_path,mode,old)
    monkeypatch.setattr(cloud_wash,"STABLE_SECONDS",0)
    tick=ctx.ingest_pipeline.cloud_wash_tick
    tick()
    assert (root/"new.mp4").exists() and task(c)["action"]=="none"
    tick()
    if mode=="preview":
        item=task(c)
        assert item["action"]=="approve",item
        assert not post(c,item,False).is_success
        assert (root/"new.mp4").exists()
        res=post(c,item)
        assert res.is_success,res.text
        assert not post(c,item).is_success
    tick()
    op=task(c)
    assert op["action"]==old,op
    assert (root/"previous.mp4").exists()
    assert (root/"QA-001.mp4").stat().st_size==174
    assert not post(c,op,False).is_success
    response=post(c,op)
    assert response.is_success,response.text
    assert not post(c,op).is_success and not (root/"previous.mp4").exists()
    restore=task(c)
    assert restore["action"]=="restore"
    (root/"previous.mp4").write_bytes(b"occupied")
    assert not post(c,restore).is_success
    assert (root/"previous.mp4").read_bytes()==b"occupied"
    (root/"previous.mp4").unlink()
    assert post(c,restore).is_success
    assert (root/"previous.mp4").stat().st_size==100
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT count(*) FROM catalog_sources WHERE is_online=1").fetchone()[0]==2
        assert Path(db.execute("SELECT file_path FROM catalog_sources WHERE id=?",(sid,)).fetchone()[0]).name=="QA-001.mp4"


def test_wash_change_preserves_old(api,tmp_path,monkeypatch):
    from server.scraper import cloud_wash
    c,ctx=api
    root,sid=prepare(api,tmp_path)
    monkeypatch.setattr(cloud_wash,"STABLE_SECONDS",0)
    cloud_wash.tick(ctx)
    cloud_wash.tick(ctx)
    item=task(c)
    (root/"new.mp4").write_bytes(b"truncated")
    assert post(c,item).status_code==409
    assert (root/"previous.mp4").exists()

def test_same_scan_is_not_an_upgrade_and_third_entry_blocks(api,tmp_path,monkeypatch):
    from server.scraper import cloud_wash
    c,ctx=api
    root=folder(ctx,tmp_path/"cloud")
    save(c,wash="preview",old="archive",move=True)
    r=c.put("/api/v1/organizer/policies/cloud",json={"mode":"rename","enabled":True,"preset":"flat_number"})
    assert r.is_success,r.text
    monkeypatch.setattr(cloud_wash,"STABLE_SECONDS",0)
    iid,_=add(ctx,root,name="first.mp4")
    add(ctx,root,item=iid,name="second.mp4")
    other,_=add(ctx,root,name="original.mp4",num="QA-002")
    cloud_wash.tick(ctx)
    assert c.get(base()+"/wash").json()["items"] == []
    add(ctx,root,item=other,name="later.mp4",size=150)
    cloud_wash.tick(ctx)
    cloud_wash.tick(ctx)
    item=task(c)
    assert item["action"]=="approve" and "later.mp4" in item["label"]
    add(ctx,root,item=other,name="third.mp4")
    assert post(c,item).status_code==409
    assert sorted(f.name for f in root.iterdir()) == [
        "first.mp4", "later.mp4", "original.mp4", "second.mp4", "third.mp4"]


def test_uncertain_result_and_loss_of_new_edition(api,tmp_path,monkeypatch):
    from server.scraper import cloud_wash
    c,ctx=api
    root,sid=prepare(api,tmp_path,"auto","recycle")
    monkeypatch.setattr(cloud_wash,"STABLE_SECONDS",0)
    cloud_wash.tick(ctx)
    cloud_wash.tick(ctx)
    op=task(c)
    assert op["action"] == "recycle"
    calls=[]
    def no_receipt(src,dst,expected):
        calls.append(dst)
        cloud_move.move_new(src,dst,expected)
        raise OSError("lost acknowledgement")
    monkeypatch.setattr(cloud_wash,"move_new",no_receipt)
    assert post(c,op).status_code == 409
    assert calls[0].exists() and not (root/"previous.mp4").exists()
    assert not post(c,op).is_success
    cloud_wash.tick(ctx)
    check=task(c)
    assert check["action"]=="recheck"
    (root/"previous.mp4").write_bytes(b"someone else")
    assert post(c,check).status_code==409
    assert (root/"previous.mp4").read_bytes()==b"someone else"
    (root/"previous.mp4").unlink()
    assert post(c,check).is_success and len(calls)==1
    assert not post(c,check).is_success
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT COUNT(*) FROM recycle_bin_records WHERE restored_at=''").fetchone()[0] == 1
        db.execute("DELETE FROM catalog_sources WHERE id=?", (sid,))
    restore=task(c)
    assert restore["action"]=="restore"
    assert post(c,restore).status_code==409
    assert task(c)["action"]=="recheck"
    assert post(c,task(c)).is_success
    assert task(c)["action"]=="none" and len(calls)==2
    assert (root/"previous.mp4").stat().st_size==100
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT COUNT(*) FROM recycle_bin_records WHERE restored_at=''").fetchone()[0]==0
        assert db.execute("SELECT is_online FROM catalog_sources").fetchone()[0]==1


def test_only_images_in_metadata_mode(api,tmp_path):
    c,ctx=api
    src=mounted(ctx,tmp_path)
    save(c,KEY,images=True)
    policy(c,mode="keep",write_nfo=False,write_images=True)
    p=preview(c,metadata_only=True)
    assert p["can_execute"],p
    result=execute(c,p,metadata_only=True)
    assert result.is_success and result.json()["ok"],result.text
    assert list(src.parent.glob("*.jpg")) and not src.with_suffix(".nfo").exists()


@pytest.mark.parametrize("first,later,size",[("QA-001-1.mp4","QA-001-2.mp4",187),("foo-A.mp4","foo-B.mp4",174),("old.mp4","same.mp4",100)])
def test_ambiguous_pair_leaves_both_alone(api,tmp_path,monkeypatch,first,later,size):
    from server.scraper import cloud_wash
    c,ctx=api
    root=folder(ctx,tmp_path/"cloud")
    iid,_=add(ctx,root,name="movie-"+first)
    save(c,wash="auto",old="recycle",move=True)
    assert c.put("/api/v1/organizer/policies/cloud",json={"mode":"rename","enabled":True,"preset":"flat_number"}).is_success
    add(ctx,root,item=iid,name="movie-"+later,size=size)
    monkeypatch.setattr(cloud_wash,"STABLE_SECONDS",0)
    cloud_wash.tick(ctx)
    cloud_wash.tick(ctx)
    assert task(c)["action"]=="none"
    assert sorted(f.name for f in root.iterdir())==sorted(["movie-"+first,"movie-"+later])


def test_private_group_not_exposed_or_processed(api,tmp_path,monkeypatch):
    from server.scraper import cloud_wash
    from server.media import cloud_reads
    c,ctx=api
    root,sid=prepare(api,tmp_path,"auto","recycle")
    save(c,cover="auto")
    selected=c.get(base()+"/sources").json()["items"][0]
    with ctx.db.catalog_db() as db:
        gid=db.execute("INSERT INTO smart_groups(group_key,name,visibility_mode,created_at,updated_at) "
                       "VALUES('private','mine','private','','')").lastrowid
        db.execute("INSERT INTO group_members(group_id,item_id) SELECT ?,item_id FROM catalog_sources WHERE id=?",
                   (gid,sid))
    monkeypatch.setattr(cloud_wash,"STABLE_SECONDS",0)
    for _ in range(2):
        cloud_wash.tick(ctx)
        cloud_reads.tick(ctx)
    assert c.get(base()+"/wash").json()["items"] == []
    assert c.get(base()+"/sources").json()["items"] == []
    assert not c.post(base()+"/read",json=dict(action="cover",source_id=sid,revision=selected["revision"])).is_success
    assert c.get(base()).json()["usage"]["attempts"] == 0
    assert c.post("/api/v1/organizer/preview",json={"library_key":"cloud"}).json()["items"] == []
    assert sorted(f.name for f in root.iterdir()) == ["new.mp4","previous.mp4"]

def test_restores_stay_accessible_beyond_first_hundred(api,tmp_path,monkeypatch):
    from server.scraper import cloud_wash
    c,ctx=api
    root,_=prepare(api,tmp_path,"auto","archive")
    monkeypatch.setattr(cloud_wash,"STABLE_SECONDS",0)
    cloud_wash.tick(ctx)
    cloud_wash.tick(ctx)
    assert post(c,task(c)).is_success
    with ctx.db.catalog_db() as db:
        db.executemany("""INSERT INTO cloud_wash(library,newer,older,grant_id,state,version,data,detail)
                          SELECT library,?,older,grant_id,'blocked',version,data,'skip'
                          FROM cloud_wash WHERE state='restore'""", [(sid,) for sid in range(1000,1102)])
    page=c.get(base()+"/wash").json()
    assert page["items"][0]["action"]=="restore" and len(page["items"])==100
    older=c.get(base()+"/wash",params={"cursor":page["next_cursor"]}).json()
    assert not older["next_cursor"] and len(older["items"])==3
    assert len({item["id"] for item in page["items"]+older["items"]})==103
    assert post(c,page["items"][0]).is_success and (root/"previous.mp4").stat().st_size==100
