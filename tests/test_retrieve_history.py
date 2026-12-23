from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import threading

import pytest
from server.ingest import copy_files
from test_local_copies import BASE, finish, prepare, sample, select
from test_mounted_exports import register, PAIR
from test_subscription_inventory import api, _login


def pair(api, tmp_path, sample, fail_once=False):
    client, ctx = api
    src, dest, iid, sid = prepare(api, tmp_path, sample)
    jobs = []
    @contextmanager
    def stream(**kw):
        jobs.append(kw["job_id"])
        if fail_once and len(jobs) == 1:
            raise copy_files.CopyIssue("export_review")
        yield dict(size_bytes=len(sample), chunks=iter([sample]), suffix=".mp4",
                   revision=str(src.stat().st_mtime_ns), sha256=hashlib.sha256(sample).hexdigest())
    register(ctx,stream)
    assert client.put("/api/v1/libraries/from",json={"config":PAIR}).is_success
    return select(client,iid,sid),dest,jobs


def test_batch_outcomes_and_recovery(api,tmp_path,sample,monkeypatch):
    client,ctx=api
    item, dest, calls = pair(api,tmp_path,sample,True)
    hist=BASE+"/batch-history"
    assert client.get(hist).json()=={"batch":None}
    payload={"items":[item,dict(item,source_id=9999999)]}
    first = client.post(BASE+"/batch",json=payload).json()
    job = finish(ctx,item["item_id"])
    assert job["outcome"]=="review" and job["can_retry"]
    q = client.get(BASE).json()["queue"]
    assert q["failed"]==0 and q["review"]==1
    old = client.get(hist).json()["batch"]
    assert old["id"]==first["batch_id"] and old["outcomes"]=={"review":1,"rejected":1}
    again=client.post(BASE+"/batch",json={"items":[item]}).json()
    assert again["existing"]==1 and len(calls)==1
    result = client.post(BASE+"/"+job["job_id"]+"/retry")
    assert result.is_success
    latest = finish(ctx,item["item_id"])
    assert latest["state"]=="ready"
    assert len(calls)==2 and len(set(calls))==1
    assert len(list(dest.rglob("*.mp4")))==1
    after=client.get(hist,params={"batch_id":old["id"]}).json()["batch"]
    assert after["newer"]==again["batch_id"] and after["outcomes"]=={"ready":1,"rejected":1}
    assert after["items"][0]["previous"]["reason"] and not after["items"][0]["reason"]
    assert "file_path" not in str(after) and str(dest) not in str(after)
    from server.ingest.copy_history import history
    assert history(ctx.local_copies,2,old["id"],0,None)["batch"] is None
    import secrets
    cred=dict(username="viewer",password=secrets.token_urlsafe(18))
    assert client.post("/api/v1/users",json=cred).is_success
    assert client.get(hist,headers=_login(client,cred)).status_code==403


def test_batch_receipt_does_not_record_a_path_as_the_library_name(api, tmp_path, sample):
    client, ctx = api
    item, dest, calls = pair(api, tmp_path, sample, True)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE libraries SET name=? WHERE library_key='to'", (r"X:\Example\Incoming",))
    result = client.post(BASE + "/batch", json={"items": [item]})
    assert result.is_success
    finish(ctx, item["item_id"])
    with ctx.db.user_db() as c:
        assert c.execute("SELECT target_name FROM local_copy_batches").fetchone()[0] == ""
        c.execute("UPDATE local_copy_batches SET target_name='folder /sample/Incoming'")
    assert client.get(BASE + "/batch-history").json()["batch"]["target"] == ""
    assert len(calls) == 1 and not list(dest.rglob("*.mp4"))


def test_one_probe_single_transfer_concurrent_batches(api,tmp_path,sample,monkeypatch):
    client,ctx=api
    item,dest,calls = pair(api,tmp_path,sample)
    probes=[]
    real=copy_files.verify_video
    def count(path):
        probes.append(path.name)
        return real(path)
    monkeypatch.setattr(copy_files,"verify_video",count)
    start=threading.Barrier(2)
    with monkeypatch.context() as patch:
        patch.setattr(ctx.local_copies,"_wake",lambda:None)
        def add(_):
            start.wait(5)
            return client.post(BASE+"/batch",json={"items":[item]}).json()
        with ThreadPoolExecutor(2) as ex:
            receipts=list(ex.map(add,range(2)))
    assert sum(r["submitted"] for r in receipts)==1
    assert sum(r["existing"] for r in receipts)==1
    ctx.local_copies._wake()
    job=finish(ctx,item["item_id"])
    assert job["state"]=="ready" and len(probes)==len(calls)==1
    assert job["timing"]["probe_ms"]>0 and not job["timing"].get("index_probe_ms")
    assert next(dest.rglob("*.mp4")).read_bytes()==sample


def test_replaced_after_check_rejected(api,tmp_path,sample,monkeypatch):
    client,ctx=api
    item,dest,calls=pair(api,tmp_path,sample)
    old=ctx.local_copies._index
    def change(src,target,final,record,job):
        p=final/record['name']
        p.write_bytes(b"x"*len(sample))
        return old(src,target,final,record,job)
    monkeypatch.setattr(ctx.local_copies,"_index",change)
    client.post(BASE+"/batch",json={"items":[item]}).raise_for_status()
    assert finish(ctx,item["item_id"])["state"]=="failed"
    with ctx.db.catalog_db() as db:
        assert not db.execute("SELECT * FROM local_copy_proofs").fetchone()
    assert len(calls)==1


def test_migration_history_restart_and_paging(api,tmp_path,sample,monkeypatch):
    client,ctx=api
    item,dest,calls=pair(api,tmp_path,sample)
    monkeypatch.setattr(ctx.local_copies,"_wake",lambda:None)
    invalid=[dict(item,source_id=200000+i) for i in range(51)]
    receipt=client.post(BASE+"/batch",json={"items":[item,*invalid]}).json()
    from server.ingest.local_copies import LocalCopyService
    restarted=LocalCopyService(ctx)
    wakes=[]
    monkeypatch.setattr(restarted,"_wake",lambda:wakes.append(True))
    restarted.start()
    page=client.get(BASE+"/batch-history").json()["batch"]
    assert wakes and page["id"]==receipt["batch_id"] and page["outcomes"]=={"queued":1,"rejected":51}
    assert len(page["items"])==50
    assert len(client.get(BASE+"/batch-history?offset=50").json()["batch"]["items"])==2
    assert not calls and not list(dest.iterdir())




def test_upgrade_keeps_old_receipt_without_inventing_a_batch(tmp_path):
    from server.db.connection import DatabaseManager
    from server.db.schema import USER_MIGRATIONS
    db=DatabaseManager(tmp_path/"db",tmp_path/"backups")
    before=[m for m in USER_MIGRATIONS if m[0]<=40]
    db.init_and_migrate(user_migrations=before)
    with db.user_db() as c:
        c.execute("INSERT INTO local_copy_jobs(job_id,identity,user_id,item_id,source_id,target_key,"
                  "choice,label,title,target_name,state,failure,manifest_json,created_at,updated_at) "
                  "VALUES('original','identity',1,2,3,'t','mounted-v1:demo','v','demo','target',"
                  "'failed','export_review',?,'t','t')",(json.dumps({"mounted_request":True}),))
        original=tuple(c.execute("SELECT * FROM local_copy_jobs").fetchone())
    db.init_and_migrate()
    db.init_and_migrate()
    with db.user_db() as c:
        assert tuple(c.execute("SELECT * FROM local_copy_jobs").fetchone())==original
        assert c.execute("SELECT count(*) FROM local_copy_batches").fetchone()[0]==0
        assert c.execute("SELECT count(*) FROM local_copy_interruptions").fetchone()[0]==0


def test_stages_readback_and_replacement(api,tmp_path,sample,monkeypatch):
    c,ctx=api
    item,dest,calls=pair(api,tmp_path,sample)
    stages=[]
    update=ctx.local_copies._update
    def observe(job,**kw):
        update(job,**kw)
        if job["state"] in ("checking","indexing"):
            snap=ctx.local_copies._snapshot_job(job,None)
            stages.append((snap.get("phase"),snap["bytes_done"],snap["bytes_total"]))
    monkeypatch.setattr(ctx.local_copies,"_update",observe)
    c.post(BASE+"/batch",json={"items":[item]}).raise_for_status()
    assert finish(ctx,item["item_id"])["state"]=="ready"
    assert stages[0]==("transferring",0,len(sample))
    assert list(dict.fromkeys(r[0] for r in stages))==["transferring","checking","probe","indexing"]
    assert len(calls)==1
