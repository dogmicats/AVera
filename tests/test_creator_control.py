"""Maintenance must be reversible. All identities, files and downloads are artificial."""
import json
import shutil
import subprocess
import pytest

from server.ingest import creator_public
from server.media.cloud_sample import LIMIT
from test_creator_drama_review import api, seed, _catalog, _source

BASE = "/api/v1/creator-maintenance"


def prepare(ctx):
    seed(ctx)
    with ctx.db.catalog_db() as c:
        c.execute("INSERT OR IGNORE INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
                  "VALUES('sample','样本','local','/sample','1','1')")


def payload(client):
    overview = client.get(BASE).json()
    g = next(g for g in overview["groups"] if g["folder"].endswith("/V"))
    p = client.get(BASE+"/packages/"+g["key"]).json()
    return dict(package=g["key"], revision=p["revision"], ids=[v["id"] for v in p["works"]],
                name="BlueIsland", remember=True)


def test_batch_undo_conflict(api):
    client, ctx = api
    prepare(ctx)
    body = payload(client)
    result = client.post(BASE+"/claim", json=body)
    assert result.status_code == 200, result.text
    assert result.json()["count"] == 1
    assert client.post(BASE+"/claim", json=body).status_code == 409
    undo = BASE+"/undo/"+str(result.json()["batch"])
    assert client.post(undo).json()["count"] == 1
    assert client.get(BASE).json()["rules"] == []
    assert client.post(undo).status_code == 409
    body = payload(client)
    body.update(creator_id=result.json()["creator_id"])
    batch = client.post(BASE+"/claim", json=body).json()["batch"]
    assert batch != result.json()["batch"]
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET locked_fields_json='[\"actors\",\"title\"]' WHERE id=?",body["ids"])
    assert client.post(BASE+"/undo/"+str(batch)).status_code == 409
    active = client.get(BASE).json()["rules"][0]
    assert client.delete(BASE + "/rules/" + active["package"]).json()["removed"] == 1


def test_batch_locked_or_changed(api):
    client, ctx = api
    prepare(ctx)
    body = payload(client)
    assert client.post(BASE+"/claim", json=dict(body,name="HarborStation")).status_code == 409
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET locked_fields_json='[\"actors\"]' WHERE id=?",body["ids"])
    assert client.post(BASE+"/claim", json=body).status_code == 409
    assert client.post(BASE+"/covers/pause").json()["paused"]
    assert ctx.cloud_cover_drip.run_one_step()["action"] == "yield_busy"
    assert not client.post(BASE+"/covers/resume").json()["paused"]


def test_index_archive(api):
    client, ctx = api
    row = dict(title="BlueIsland Demo",hash="a"*40,size_text="2 GB",pub_date="today")
    creator_public.remember(ctx.db, [row,row,dict(row, hash="bad")])
    assert len(creator_public.cached(ctx.db, ["BlueIsland"])) == 1
    assert not creator_public.cached(ctx.db, ["NorthStation"])
    assert len(list(creator_public.parse("bay_index", json.dumps([
        dict(name="demo",info_hash="0"*40,size="0"),dict(name="demo",info_hash="a"*40,size="9")])))) == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires local decoder")
@pytest.mark.parametrize("suffix,flags", [("mp4",[]), ("mp4",["-movflags","+faststart"]),
                                           ("mov",[]), ("avi",[]), ("ts",[])])
def test_cloud_real_sample(tmp_path, api, suffix, flags):
    client, ctx = api
    prepare(ctx)
    p = tmp_path/("test."+suffix)
    subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=480x320:rate=15",
                    "-t","9","-c:v","mpeg4","-q:v","1",*flags,str(p)],check=True)
    size = p.stat().st_size
    assert size > LIMIT // 2
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE libraries SET config_json='{\"is_cloud_mount\":true}',root_path=? WHERE library_key='sample'",(str(tmp_path),))
        c.execute("UPDATE catalog_sources SET file_path=?,file_size=? WHERE item_id IN "
                  "(SELECT id FROM catalog_items WHERE canonical_key='SAMPLE-012')",(str(p),size))
        c.execute("UPDATE catalog_items SET poster_path='',fanart_path='',series='' WHERE canonical_key='SAMPLE-012'")
        c.execute("UPDATE catalog_items SET poster_path='art' WHERE canonical_key<>'SAMPLE-012'")
    drip = ctx.cloud_cover_drip
    row = drip.pick_next_candidate()
    assert row and row["canonical_key"] == "SAMPLE-012"
    res = drip.run_one_step()
    assert res["action"] == "extracted",res
    assert (ctx.media_exp.frames_dir/str(row["source_id"])/"0.cover.jpg").stat().st_size > 500
    assert ctx.media_exp.get_temp_cover_path("SAMPLE-012").is_file()
    assert drip.report()["missing"] == 0
    assert p.stat().st_size == size


def test_exact_rule_respects_children_locks_and_revocation(api):
    client,ctx = api
    prepare(ctx)
    body = payload(client)
    cid = client.post(BASE+"/claim", json=body).json()["creator_id"]
    def add(k):
        iid = _catalog(ctx,k)
        _source(ctx,iid,k)
        with ctx.db.catalog_db() as c:
            c.execute("UPDATE catalog_items SET content_type='cn_selfie' WHERE id=?",(iid,))
            c.execute("UPDATE catalog_sources SET rel_path=? WHERE item_id=?",("【HarborStation】合集/V/"+k+".mp4",iid))
        return iid
    parent, child = add("new"), add("child/inner")
    def owners():
        with ctx.db.catalog_db() as c:
            return {r[0] for r in c.execute("SELECT item_id FROM item_actors WHERE actor_id=?", (cid,))}
    ctx.creator_enrichment.auto_bind_creator_folders()
    assert parent in owners() and child not in owners()
    active = client.get(BASE).json()["rules"][0]
    assert client.delete(BASE + "/rules/" + active["package"]).is_success
    new_id = add("later")
    ctx.creator_enrichment.auto_bind_creator_folders()
    assert new_id not in owners()


def test_fragment_budget():
    from server.media.cloud_sample import read_sample
    from io import BytesIO
    import struct
    stream = BytesIO(struct.pack(">I4sI4s",8,b"ftyp",LIMIT+42,b"mdat") + bytes(2 * LIMIT))
    calls = []
    original = stream.read
    def count(amount):
        calls.append(amount)
        return original(amount)
    stream.read = count
    assert len(read_sample(stream,lambda: False)) <= LIMIT and sum(calls) <= LIMIT
    assert len(calls) == 2


def test_legacy_rule_changed_and_viewer_denied(api):
    from server.domains.creators import save_folder_rule
    client, ctx = api
    prepare(ctx)
    body = payload(client)
    person = client.get(BASE).json()["people"][0]
    save_folder_rule(ctx.db,"sample","【HarborStation】合集",person["id"],person["name"])
    rule = client.get(BASE).json()["rules"][0]
    assert client.post(BASE+"/claim",json=body).status_code == 409
    save_folder_rule(ctx.db,"sample","【HarborStation】合集",person["id"],"Changed")
    assert client.delete(BASE+"/rules/"+rule["package"]).status_code == 409
    current = client.get(BASE).json()["rules"][0]
    assert client.delete(BASE+"/rules/"+current["package"]).json()["removed"] == 1
    import secrets
    credentials = {"username":"viewer_check","password":secrets.token_urlsafe(24)}
    assert client.post("/api/v1/users",json=dict(credentials,role="viewer")).is_success
    headers = {"Authorization":"Bearer "+client.post("/api/v1/auth/login",json=dict(credentials,device_name="test",device_type="web")).json()["bearer_token"]}
    assert client.get(BASE,headers=headers).status_code == 403
    assert client.post(BASE+"/claim",json=body,headers=headers).status_code == 403
    assert client.post(BASE+"/covers/pause",headers=headers).status_code == 403


def test_mount_failure_is_scoped_and_survives_restart(api,tmp_path):
    from server.media.cloud_cover_drip import CloudCoverDripWorker
    client,ctx = api
    prepare(ctx)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE libraries SET config_json=json_object('is_cloud_mount',1),root_path=? WHERE library_key='sample'",(str(tmp_path),))
        c.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
                  "VALUES('second','second','local',?,json_object('is_cloud_mount',1),'1','1')",(str(tmp_path/'other'),))
        c.execute("UPDATE catalog_sources SET file_path=?||'/'||id||'.mp4'",(str(tmp_path),))
        c.execute("UPDATE catalog_sources SET library_key='second' WHERE item_id IN "
                  "(SELECT id FROM catalog_items WHERE canonical_key='SAMPLE-006')")
        c.execute("UPDATE catalog_items SET poster_path='',fanart_path='',series='',content_type='cn_selfie'")
    first=CloudCoverDripWorker(ctx.db,ctx.media_exp)
    assert first.run_one_step()["action"] == "file_missing"
    assert first.run_one_step()["action"] == "file_missing"
    second=CloudCoverDripWorker(ctx.db,ctx.media_exp)
    assert second.pick_next_candidate()["library_key"] == "second"
    assert second.report()["attempts"] == 2
    assert second.report()["reasons"]["cooldown"] > 0


def test_stale_rule_cannot_stop_new_approval_for_same_directory(api):
    client, ctx = api
    prepare(ctx)
    body = payload(client)
    first = client.post(BASE + "/claim", json=body).json()
    prior = client.get(BASE).json()["rules"][0]["package"]
    assert client.post(BASE + "/undo/" + str(first["batch"])).is_success
    replay = payload(client)
    replay["creator_id"] = first["creator_id"]
    assert client.post(BASE + "/claim", json=replay).is_success
    current = client.get(BASE).json()["rules"][0]["package"]
    assert client.delete(BASE + "/rules/" + prior).status_code == 409
    assert client.get(BASE).json()["rules"][0]["package"] == current
    assert client.delete(BASE + "/rules/" + current).json() == {"removed": 1}


def test_unconfirmed_download_and_pending_copy_yield_without_consuming_attempts(api, monkeypatch):
    _, ctx = api
    drip = ctx.cloud_cover_drip
    assert not drip._is_user_busy()

    def no_read():
        pytest.fail("must not select, resolve or read any media during a transfer")

    monkeypatch.setattr(drip, "pick_next_candidate", no_read)
    with ctx.db.user_db() as conn:
        conn.execute(
            "INSERT INTO download_tasks(user_id,task_id,work_key,canonical_key,provider,origin,state,"
            "progress,created_at,updated_at) VALUES(1,'earlier','sample','sample','thunder','manual',"
            "'running',0,'2000-01-01','2000-01-01')"
        )
        before = tuple(conn.execute("SELECT * FROM download_tasks").fetchone())
    assert drip.run_one_step()["action"] == "yield_busy"
    with ctx.db.user_db() as conn:
        assert tuple(conn.execute("SELECT * FROM download_tasks").fetchone()) == before
        conn.execute("UPDATE download_tasks SET state='submitted'")
    assert drip.run_one_step()["action"] == "yield_busy"
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE download_tasks SET state='cancelled'")
        conn.execute(
            "INSERT INTO local_copy_jobs(job_id,identity,user_id,item_id,source_id,target_key,choice,"
            "label,title,target_name,state,created_at,updated_at) VALUES('copy','id',1,3,4,'to','local',"
            "'item','sample','file','queued','today','today')"
        )
    assert drip.run_one_step()["action"] == "yield_busy"
    assert not drip.get_state().get("attempts")


def test_copy_in_memory_or_playback_yields_before_resolution(api, monkeypatch, tmp_path):
    from server.media import cloud_guard

    _, ctx = api
    drip = ctx.cloud_cover_drip
    fd_dir = tmp_path / "descriptors"
    fd_dir.mkdir()
    (fd_dir / "12").touch()
    with monkeypatch.context() as m:
        m.setattr(cloud_guard, "sys", type("Host", (), {"platform": "linux"}))
        m.setattr(cloud_guard, "Path", lambda _: fd_dir)
        m.setattr(cloud_guard, "os", type("Host", (), {"readlink": staticmethod(lambda _: "copy.avera_transfer.part")}))
        assert drip.run_one_step()["action"] == "yield_busy"
        m.setattr(cloud_guard, "Path", lambda _: tmp_path / "no-proc")
        assert drip.run_one_step()["action"] == "yield_busy"
    playing = False

    def selected():
        nonlocal playing
        playing = True
        return {"source_id": 7}

    monkeypatch.setattr(drip, "_playback", lambda: playing)
    monkeypatch.setattr(drip, "pick_next_candidate", selected)
    assert drip.run_one_step()["action"] == "yield_busy"
    assert not drip.get_state().get("attempts")


def test_matching_name_variants_and_stale_membership_are_not_new_claims(api):
    client, ctx = api
    prepare(ctx)
    body = payload(client)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE actors SET aliases_json=? WHERE canonical_name='HarborStation'",
                     (json.dumps(["清瀬櫻"]),))
    assert client.post(BASE + "/claim", json=dict(body, name="清濑樱")).status_code == 409
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET file_path=file_path||'.moved' WHERE item_id=?", body["ids"])
    assert client.post(BASE + "/claim", json=body).status_code == 409
    body = payload(client)
    result = client.post(BASE + "/claim", json=body)
    assert result.is_success
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET file_size=file_size+1 WHERE item_id=?", body["ids"])
    assert client.post(BASE + "/undo/" + str(result.json()["batch"])).status_code == 409
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT actor_id FROM item_actors WHERE item_id=?", body["ids"]).fetchone()[0] == result.json()["creator_id"]


def test_unreadable_locks_are_protected_not_silently_reset(api):
    client, ctx = api
    prepare(ctx)
    body = payload(client)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET locked_fields_json='{}' WHERE id=?", body["ids"])
    detail = client.get(BASE + "/packages/" + body["package"]).json()
    assert detail["protected"] == 1 and not detail["works"]
    assert client.post(BASE + "/claim", json=body).status_code == 409


def test_concurrent_review_winner_owns_one_batch_and_only_owner_can_undo(api):
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from server.domains import creator_batches

    client, ctx = api
    prepare(ctx)
    body = payload(client)

    def claim(owner):
        try:
            with ctx.db.catalog_db() as conn:
                return owner, creator_batches.assign(conn, owner, SimpleNamespace(creator_id=0, **body), {})
        except ValueError:
            return owner, None

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(claim, [1, 2]))
    [(winner, result)] = [entry for entry in responses if entry[1]]
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM creator_claim_batches").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM creator_exact_rules").fetchone()[0] == 1
    with pytest.raises(ValueError), ctx.db.catalog_db() as conn:
        creator_batches.undo(conn, 3 - winner, result["batch"])
    with ctx.db.catalog_db() as conn:
        assert creator_batches.undo(conn, winner, result["batch"]) == {"count": 1}
    assert payload(client)["ids"] == body["ids"]


def test_legacy_migration_preserves_busy_records_and_recovers_from_interruption(tmp_path):
    from server.db.connection import DatabaseManager, SchemaUpgradeError
    from server.db.schema import CATALOG_MIGRATIONS, USER_MIGRATIONS

    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    cats = [m for m in CATALOG_MIGRATIONS if m[0] <= 15]
    users = [m for m in USER_MIGRATIONS if m[0] <= 43]
    assert [v for v, _, _ in cats].count(15) == 1
    db.init_and_migrate([m for m in cats if m[0] <= 13], [m for m in users if m[0] <= 39])
    with db.user_db() as c:
        c.execute(
            "INSERT INTO local_copy_jobs(job_id,identity,user_id,item_id,source_id,target_key,choice,"
            "label,title,target_name,state,bytes_done,bytes_total,created_at,updated_at) "
            "VALUES('keep','ref',1,1,1,'to','local','art','demo','sample','copying',123,456,'a','b')"
        )
        prior = tuple(c.execute("SELECT * FROM local_copy_jobs").fetchone())
    with db.catalog_db() as c:
        c.execute("INSERT INTO catalog_items(canonical_key,number,title,locked_fields_json,created_at,updated_at) "
                  "VALUES('DEMO-11','DEMO-11','manual','[\"title\"]','a','b')")
    v, note, sql = cats[-1]
    interrupted = [*cats[:-1], (v, note, sql + "\nINSERT INTO no_such_test_table VALUES(0);")]
    with pytest.raises(SchemaUpgradeError):
        db.init_and_migrate(interrupted, users)
    with db.catalog_db() as c:
        assert c.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 13
        assert not c.execute("SELECT name FROM sqlite_master WHERE name='creator_claim_batches'").fetchall()
    for _ in range(2):
        assert db.init_and_migrate(cats, users) == {"catalog_version": 15, "user_version": 43}
        with db.catalog_db() as c:
            assert tuple(c.execute("SELECT title,locked_fields_json FROM catalog_items").fetchone()) == ("manual", '["title"]')
            assert c.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            assert not c.execute("PRAGMA foreign_key_check").fetchall()
        with db.user_db() as c:
            assert tuple(c.execute("SELECT * FROM local_copy_jobs").fetchone()) == prior
            assert c.execute("PRAGMA quick_check").fetchone()[0] == "ok"
