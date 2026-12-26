"""Anonymous observations cannot lend another actor's match or cross a revision."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image

np = pytest.importorskip("numpy")

from server.media import live_portrait as live
from server.media import portrait_evidence as evidence, portrait_hints as hints, portrait_verify as verify
from server.domains.media_experience import PREVIEW_VERSION
from server.providers.base import upsert_catalog_source
from test_scene_art import seed
from test_subscription_inventory import api


def production(ctx, tmp, *, people=5):
    work, actor = seed(ctx, tmp)
    movie = tmp / "scene.mp4"
    movie.write_bytes(b"local sample for controlled decode")
    cast = [actor]
    with ctx.db.catalog_db() as c:
        for name in range(people-1):
            aid = c.execute("INSERT INTO actors(canonical_name,updated_at) VALUES(?,'2026')",
                            ("Artist "+str(name),)).lastrowid
            cast.append(aid)
            c.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (work,aid))
        upsert_catalog_source(c, item_id=work,library_key="local",provider="local",file_path=str(movie))
        c.execute("UPDATE catalog_sources SET duration_sec=6000 WHERE item_id=?", (work,))
    films=live.local_actor_films(ctx.db,actor)
    return films.sources[work], cast


def read(ctx, aid, seed=0, *, stop=None, analysis=None):
    return live.generate_actor_live_portrait(ctx.db, ctx.settings.assets_dir, aid, seed_offset=seed,
            ref_features=[np.full((1,128), aid, dtype=np.float32)], analysis=analysis, stop=stop)


def fake(monkeypatch, *, delay=0):
    counts = Counter()
    started = threading.Event()

    def frame(cmd, mode, **kw):
        assert mode == "snap", "never encode a failed identity"
        assert cmd[cmd.index("-protocol_whitelist")+1] == "file"
        seconds = float(cmd[cmd.index("-ss")+1])
        counts[seconds]+=1
        started.set()
        if delay:
            time.sleep(delay)
        return SimpleNamespace(stdout=b"decode")

    def inspect(blob,video_frame):
        counts["detect"] += 1
        assert video_frame
        return {"ok":False,"reject_reason":"no_face"}

    monkeypatch.setattr(live,"inspect_portrait_bytes",inspect)
    monkeypatch.setattr(live,"run_ffmpeg_guarded",frame)
    return counts, started


def test_five_roles_and_a_late_reader_share_two_rounds(api,tmp_path,monkeypatch):
    _,ctx=api
    film, cast=production(ctx,tmp_path,people=12)
    count,started=fake(monkeypatch,delay=.009)
    usage=Counter()
    for seed_round in range(2):
        with ThreadPoolExecutor(max_workers=5) as pool:
            jobs=[pool.submit(read,ctx,aid,seed_round,analysis=usage) for aid in cast[:5]]
            answers=[f.result(timeout=24) for f in jobs]
        assert all(reply["reason"]=="no_match" and reply["skips"]=={"absent":12} for reply in answers)
    assert usage["frame_new"]==24 and usage["frame_reused"]==96
    assert count["detect"]==24 and all(val==1 for key,val in count.items() if key!="detect")
    assert len(count)==25
    assert read(ctx,cast[7])["skips"]=={"absent":12}
    assert count["detect"]==24
    folder=ctx.settings.assets_dir/"portrait_analysis"
    assert (folder/"evidence.sqlite3").stat().st_size < evidence.BUDGET
    assert not (ctx.settings.assets_dir/"live_portraits"/f"actor_{cast[0]}_v1.webp").exists()
    raw=(folder/"evidence.sqlite3").read_bytes()
    assert all(s not in raw for s in (str(film.path).encode(), b"Artist", b"absent", b"no_face"))


def test_an_individual_cancellation_does_not_erase_shared_work(api,tmp_path,monkeypatch):
    _,ctx=api
    film,cast=production(ctx,tmp_path)
    count,started=fake(monkeypatch,delay=.08)
    stopped=threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first=pool.submit(read,ctx,cast[0],stop=stopped)
        assert started.wait(4)
        second=pool.submit(read,ctx,cast[1])
        stopped.set()
        assert first.result(timeout=7)["reason"]=="stopped"
        assert second.result(timeout=7)["skips"]=={"absent":12}
    assert count["detect"]==12
    assert read(ctx,cast[2])["reason"]=="no_match"
    assert count["detect"]==12


def test_never_reuse_after_a_cut_swap_cloud_overlap_or_removal(api,tmp_path,monkeypatch):
    _,ctx=api
    film,cast=production(ctx,tmp_path)
    count,_=fake(monkeypatch)
    assert read(ctx,cast[0])["reason"]=="no_match"
    film.path.write_bytes(b"a new cut with different timing")
    with pytest.raises(evidence.Changed):
        film.verify(ctx.db,cast[1])
    assert read(ctx,cast[1])["reason"]=="no_match"
    assert count["detect"]==24
    with ctx.db.catalog_db() as c:
        c.execute("DELETE FROM item_actors WHERE actor_id=?", (cast[2],))
        c.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
                  "VALUES('other','external','local',?,?,'2026','2026')",
                  (str(tmp_path), json.dumps({"is_cloud_mount":True})))
    monkeypatch.setattr(evidence,"safe_path",lambda *a:pytest.fail("no remote stat"))
    assert read(ctx,cast[2])["reason"]=="no_files"
    assert read(ctx,cast[0])["reason"]=="no_files"
    assert count["detect"]==24


def test_shared_feature_score_is_per_actor_and_keeps_original_precision(api,tmp_path,monkeypatch):
    _,ctx=api
    film,cast=production(ctx,tmp_path)
    assets=ctx.settings.assets_dir
    counts=Counter()
    feature=np.linspace(.1,.7,128,dtype=np.float32).reshape(1,128)
    box=np.array([130,126,206,288,176,222,273,222,211,263,193,326,245,326,.94],np.float32)

    def measure(_frame, video_frame):
        counts["detect"] += 1
        return dict(ok=True, reject_reason="", face_count=1, all_faces=[box], best_face=box,
                    max_face_score=float(box[-1]),best_bgr=np.zeros((720,1280,3),np.uint8))

    def extract(*a,**kw):
        assert kw["allow_download"] is False
        counts["feature"]+=1
        return [feature.copy()]

    def compare(refs,candidates,root,*,min_cos):
        assert min_cos==.28 and np.array_equal(candidates[0],feature)
        counts["compare"]+=1
        candidates[0][:]=0
        score=.5 if refs[0]==1 else .12
        return score>=min_cos,score

    monkeypatch.setattr(verify,"extract_face_features",extract)
    monkeypatch.setattr(live,"verify_vectors",compare)
    def observe(index):
        store=evidence.Store(assets,ctx.db)
        jpg,info=evidence.read_moment(store,film,12.34,lambda:b"frame",inspect=measure,
                                     rectangle=live._portrait_rect,detail=lambda *a:90.,assets=assets,
                                     cancelled=lambda:False,verify=lambda: film.verify(ctx.db, cast[index]))
        return live._evaluate(jpg,[index],assets,info=info)
    assert not observe(0)
    assert observe(1)[1] == live._crop(box,1280,720)
    assert not observe(2)
    assert counts=={"compare":3,"feature":1,"detect":1}
    assert feature.tobytes() not in (assets/"portrait_analysis/evidence.sqlite3").read_bytes()


def test_existing_still_and_sprite_are_hints_only(api,tmp_path,monkeypatch):
    _,ctx=api
    film,cast=production(ctx,tmp_path)
    assets=ctx.settings.assets_dir
    head=assets/"frames"
    folder=head/"preview"/str(film.file_id)
    folder.mkdir(parents=True)
    meta=dict(v=PREVIEW_VERSION, revision=film.revision, file_id=film.file_id, duration=6000.,
              interval=100,count=60,cols=10,rows=6,w=160,h=90)
    (folder/"meta.json").write_text(json.dumps(meta))
    Image.new("RGB",(1600,540),(61,96,107)).save(folder/"sprite.jpg")
    single=head/str(film.file_id)
    single.mkdir()
    Image.new("RGB",(320,180),(12,32,71)).save(single/f"93000.v{PREVIEW_VERSION}.{film.revision}.jpg")
    Image.new("RGB",(320,180),(14,21,31)).save(single/f"101000.v{PREVIEW_VERSION}.stale.jpg")
    store=evidence.Store(assets,ctx.db)
    points=live._timestamps(6000,0)
    before={p:p.read_bytes() for p in head.rglob("*") if p.is_file()}
    count=Counter()
    def detect(img):
        count[img.size]+=1
        return .3 if img.width==320 else .12
    def suggest():
        return hints.priorities(store,assets,film,6000,points,cancelled=lambda:False,
                                verify=lambda: film.verify(ctx.db,cast[0]),detect=detect)
    selected=suggest()
    assert len(set(selected))==12 and 93. in selected and 101. not in selected
    assert len(set(points)&set(selected))==9
    assert suggest()==selected and count=={(320,180):1,(160,90):10}
    assert before=={p:p.read_bytes() for p in head.rglob("*") if p.is_file()}
    assert store.counter["stills"]==1 and store.counter["sheets"]==1
    probes,_=fake(monkeypatch)
    monkeypatch.setattr(hints, "_face_hint", detect)
    for aid in cast[:2]:
        assert read(ctx,aid)["reason"]=="no_match"
    assert probes["detect"]==12 and probes[93.]==1
    assert count=={(320,180):1,(160,90):10}
    meta["revision"]="changed"
    (folder/"meta.json").write_text(json.dumps(meta))
    assert set(suggest())-set(points)=={93.}
    film.path.write_bytes(b"different version")
    with pytest.raises(evidence.Changed):
        suggest()



def test_real_test_pattern_survives_restart_and_corrupt_record_is_remeasured(api, tmp_path, monkeypatch):
    import shutil
    import sqlite3
    if not shutil.which("ffmpeg"):
        pytest.skip("local encoder unavailable")
    _, ctx = api
    work, aid = seed(ctx, tmp_path, video=True)
    assets = ctx.settings.assets_dir
    film = live.local_actor_films(ctx.db, aid).sources[work]
    frames = Counter()
    raw = live.run_ffmpeg_guarded

    def snap(command, **kw):
        assert kw["mode"] == "snap"
        frames["snap"] += 1
        return raw(command, **kw)

    monkeypatch.setattr(live, "run_ffmpeg_guarded", snap)
    monkeypatch.setattr(live, "_timestamps", lambda duration, seed: [1.0])
    monkeypatch.setattr(live, "_evaluate", lambda *a, **kw: None)
    assert read(ctx, aid)["reason"] == "no_match"
    store = evidence.Store(assets, ctx.db)
    token = film.token(store.model, 1000, "frame")
    assert store._get(token)
    assert read(ctx, aid)["reason"] == "no_match" and frames["snap"] == 1
    with sqlite3.connect(store.path) as c:
        c.execute("UPDATE observation SET payload=randomblob(100)")
    assert read(ctx, aid)["reason"] == "no_match" and frames["snap"] == 2
    assert store._get(token)
    with sqlite3.connect(store.path) as c:
        c.execute("UPDATE observation SET created=0")
    assert read(ctx, aid)["reason"] == "no_match" and frames["snap"] == 3
    assert not (assets/"frames").exists() or not list((assets/"frames").glob("**/*.jpg"))


def test_no_reference_and_unusable_model_cannot_create_a_portrait(api, tmp_path, monkeypatch):
    _, ctx = api
    _, cast = production(ctx, tmp_path, people=1)
    count, _ = fake(monkeypatch)
    for add in ({}, {"automatic": True, "exclude": set(), "sampled": lambda *a: None}):
        assert live.generate_actor_live_portrait(ctx.db,ctx.settings.assets_dir,cast[0],**add)["reason"]=="no_reference"
    assert not count
    assert verify.verify_vectors([1], [], tmp_path, min_cos=.28)[1] < 0
    assert not (ctx.settings.assets_dir/"portrait_analysis").exists()


def test_revoke_before_lookup_and_between_decode_and_store(api, tmp_path, monkeypatch):
    import secrets
    from test_subscription_inventory import _login
    client, ctx = api
    film, cast = production(ctx, tmp_path)
    actor = cast[1]
    credentials = {"username": "guest", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**credentials, "allowed_library_ids": ["local"]}).is_success
    limited = _login(client, credentials)
    with ctx.db.user_db() as db:
        uid = db.execute("SELECT id FROM users WHERE username='guest'").fetchone()[0]
    endpoint = f"/api/user/actors/{actor}/live-portrait"
    q = ctx.discovery.warmup
    monkeypatch.setattr(q, "start", lambda: None)
    assert client.post(endpoint, headers=limited, json={"background": True}).status_code == 403
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET can_edit_meta=1 WHERE id=?", (uid,))
    limited = _login(client, credentials)
    result = client.post(endpoint, headers=limited, json={"background": True})
    assert result.is_success and result.json()["state"] == "pending"
    assert "requester" not in result.json()
    assert q._jobs[actor]["requester"] == uid
    count, _ = fake(monkeypatch)

    def revoke(*a,**kwargs):
        with ctx.db.user_db() as db:
            db.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE id=?",(uid,))
        return {"ok":False,"reject_reason":"no_face"}

    monkeypatch.setattr(live,"inspect_portrait_bytes", revoke)
    result = live.generate_actor_live_portrait(ctx.db, ctx.settings.assets_dir, actor, requester=uid, ref_features=[1])
    assert result["reason"] == "permission"
    assert len(count) == 1
    store=evidence.Store(ctx.settings.assets_dir,ctx.db)
    with store._open() as c:
        assert c.execute("select count(*) from observation").fetchone()[0] == 0
    assert client.get(endpoint+"/task",headers=limited).status_code==403
    assert client.get("/api/user/warmup",headers=limited).status_code==403
    q._jobs[actor]["state"]="running"
    q._step(actor,q._jobs[actor],q._cancel)
    job=next(j for j in q.overview()["jobs"] if j["actor_id"]==actor)
    assert job["reason"]=="permission" and job["state"]=="error" and len(count)==1
    assert "analysis" not in client.get(endpoint+"/task").json()
    assert "requester" not in job


def test_changed_version_or_seed_never_skip_new_source_positions(api, tmp_path, monkeypatch):
    from server.domains.actor_warmup import _window
    _,ctx=api
    film,cast=production(ctx,tmp_path)
    count,_=fake(monkeypatch)
    cursors=[]
    params=dict(ref_features=[1],checkpoint=cursors.append)
    assert live.generate_actor_live_portrait(ctx.db,ctx.settings.assets_dir,cast[0],**params)["reason"]=="no_match"
    window=_window(cursors[-1])
    assert window["offset"] == 11 and len(window["points"][0]) == 12
    assert _window(dict(window,points=[[True]])) is None
    assert _window(dict(window,basis="x")) is None
    assert _window(dict(window,points=[[-1]])) is None
    def resumed(seed=0):
        return live.generate_actor_live_portrait(ctx.db,ctx.settings.assets_dir,cast[0],
                seed_offset=seed, sample_window=window,**params)["sampled_frames"]
    assert resumed()==1 and count["detect"]==12
    film.path.write_bytes(b"updated cut")
    assert resumed()==12 and count["detect"]==24
    assert resumed(1)==12 and count["detect"]==36


def test_failed_measurement_not_cached_and_storage_pressure_uses_no_disk(api,tmp_path,monkeypatch):
    _,ctx=api
    film,cast=production(ctx,tmp_path)
    assets=ctx.settings.assets_dir
    store=evidence.Store(assets,ctx.db)
    def measure(fn):
        return store.obtain(film, 680, "frame",fn,cancelled=lambda:False,
                            verify=lambda:film.verify(ctx.db,cast[0]))
    assert measure(lambda:None) is None
    entry={"format":evidence.VERSION,"ok":False,"reject_reason":"no_face"}
    assert measure(lambda:entry)==entry
    assert measure(lambda:pytest.fail("duplicate decode"))==entry
    monkeypatch.setattr(evidence.shutil,"disk_usage",lambda *_:SimpleNamespace(free=1234))
    assert not evidence.Store(assets,ctx.db).path


def test_diagnostics_count_observations_without_exposing_time_or_person(api,tmp_path,monkeypatch):
    from server.domains.actor_warmup import ActorWarmup
    client,ctx=api
    film,actors=production(ctx,tmp_path)
    count,_=fake(monkeypatch)
    def make(actor,regenerate,**kwargs):
        return live.generate_actor_live_portrait(ctx.db,ctx.settings.assets_dir,actor,ref_features=[1],**kwargs)
    q=ActorWarmup(ctx.db,ctx.settings.assets_dir,make)
    q.start=lambda:None
    for aid in actors[:2]:
        q.enqueue(aid)
        q._jobs[aid]["state"]="running"
        q._step(aid,q._jobs[aid],q._cancel)
        q._jobs[aid]["state"]="paused"
        q._save()
        q.close()
        q=ActorWarmup(ctx.db,ctx.settings.assets_dir,make)
        q.start=lambda:None
    rows={row["actor_id"]:row for row in q.overview()["jobs"]}
    assert count["detect"]==12
    assert rows[actors[0]]["analysis"]["frame_new"]==12
    assert rows[actors[1]]["analysis"]["frame_reused"]==12
    assert all(k not in json.dumps(rows) for k in ["points", "basis", str(film.path),film.revision])
    q.close()


def test_opaque_scopes_are_cleared_on_access_and_library_removal(api,tmp_path):
    import secrets
    client,ctx=api
    film,actors=production(ctx,tmp_path)
    client.post("/api/v1/users",json={"username":"member","password":secrets.token_urlsafe(20),
                                      "allowed_library_ids":["local"]}).raise_for_status()
    with ctx.db.user_db() as conn:
        member=conn.execute("select id from users where username='member'").fetchone()[0]
    store=evidence.Store(ctx.settings.assets_dir,ctx.db,member)
    record={"format":evidence.VERSION,"reject_reason":"flat_graphic","ok":False}
    def remember(ms):
        assert store.obtain(film,ms,"frame",lambda:record,cancelled=lambda:False,
                            verify=lambda:film.verify(ctx.db,actors[0]))==record
        key=film.token(store.model,ms,"frame")
        assert store._get(key)==record
        return key
    member_row=remember(1500)
    store=evidence.Store(ctx.settings.assets_dir,ctx.db)
    independent=remember(943)
    assert client.patch(f"/api/v1/users/{member}",json={"allowed_library_ids":[]}).is_success
    assert store._get(member_row) is None and store._get(independent)
    assert client.delete("/api/v1/libraries/local?remove_orphan_items=false").is_success
    assert store._get(independent) is None
    assert film.path.read_bytes()==b"local sample for controlled decode"


def test_untrusted_links_never_open_and_preserved_mtime_swap_invalidates(api,tmp_path,monkeypatch):
    import os
    _,ctx=api
    film,actors=production(ctx,tmp_path)
    count,_=fake(monkeypatch)
    assert read(ctx,actors[0])["sampled_frames"]==12
    old=film.path.stat()
    other=tmp_path/"different.mp4"
    other.write_bytes(b"x"*old.st_size)
    os.utime(other,ns=(old.st_atime_ns,old.st_mtime_ns))
    other.replace(film.path)
    assert film.path.stat().st_mtime_ns==old.st_mtime_ns
    assert read(ctx,actors[1])["sampled_frames"]==12 and count["detect"]==24
    os.link(film.path,other)
    assert not live.local_actor_films(ctx.db,actors[1])
    assert read(ctx,actors[1])["reason"]=="no_files"
    assert count["detect"]==24


def test_changed_reference_uses_new_decisions_only_and_blank_preview_cannot_bias_results(api,tmp_path,monkeypatch):
    _,ctx=api
    film,actors=production(ctx,tmp_path)
    assets=ctx.settings.assets_dir
    directory=assets/"frames"/str(film.file_id)
    directory.mkdir(parents=True)
    Image.new("RGB",(160,90)).save(directory/f"3712.v{PREVIEW_VERSION}.{film.revision}.jpg")
    monkeypatch.setattr(hints,"_face_hint",lambda *_:0.)
    count,_=fake(monkeypatch)
    windows=[]
    def run(version,prior=None):
        return live.generate_actor_live_portrait(ctx.db,assets,actors[0],checkpoint=windows.append,
                        sample_window=prior,ref_features=[1],reference_revision=version)
    original=run("one")
    assert original["skips"]=={"absent":12}
    assert {t for t in count if t!="detect"}==set(live._timestamps(6000,0))
    prior=windows[-1]
    assert run("two",prior)["sampled_frames"]==12
    assert count["detect"]==12
    denied=live.generate_actor_live_portrait(ctx.db,assets,actors[0],ref_features=[1],
                                                reference_check=lambda:False)
    assert denied["reason"]=="changed" and count["detect"]==12
