import json

import pytest
from types import SimpleNamespace

from server.ai import siglip_engine as siglip
from server.ai.gallery import tagger, library
from test_gallery_explorer import ROOT, get, sample, has, action
from test_gallery_tagger import FakeEngine, _still_vector
from test_subscription_inventory import api


def test_old_batch_manual_feedback_and_limited_new_work(api, monkeypatch):
    c, ctx = api
    ctx.vision.local_encoder = FakeEngine()
    _, old = sample(ctx, "OLD-1", ["office"], model=siglip.MODEL_256, vector=_still_vector({"kitchen":1}), i=1)
    _, new = sample(ctx, "ADD-1", verified=False, model=siglip.MODEL_256, vector=_still_vector({"car":1}), i=2)
    sample(ctx, "NO-1", i=3, indexed=False)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.gallery_v1.model',?,"
                     "'$.gallery_v1.ver',2,'$.gallery_v1.first_verified',12345) WHERE canonical_key='OLD-1'",
                     (siglip.MODEL_256,))
    initial = get(c)
    assert initial["can_review"] and "can_review" not in get(c, incognito=True)
    assert initial["coverage"] == {"works":3, "themed":1, "unthemed":2}
    pid = get(c,q=has("office"))["photos"][0]["id"]
    action(c, "mark", photo=pid, value=True, subject=1, term="glasses")
    assert not c.post(ROOT+"/tag-existing",json={"review":True,"force":True}).is_success
    def refresh():
        res=c.post(ROOT+"/tag-existing",json={"review":True,"limit":1})
        assert res.is_success
        return res.json()
    first=refresh()
    assert first["tagged"] == first["labeled"] == 1 and first["remaining"] == 1
    assert get(c,q=has("car"))["total"]==1 and get(c,q=has("office"))["total"]==1
    assert refresh()["tagged"] == 1
    assert get(c,q=has("kitchen"))["total"] == get(c,q=has("glasses"))["total"] == 1
    assert get(c,q=has("office"))["total"] == 0
    assert refresh()["tagged"] == 0
    with ctx.db.user_db() as conn:
        item=json.loads(conn.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key='OLD-1'").fetchone()[0])
        assert item["gallery_previous"]["labels"]==["office"]
        assert item["gallery_v1"]["first_verified"]==12345
        assert item["gallery_v1"]["policy"]==tagger.POLICY
    assert old.exists() and new.exists()


def test_no_updates_after_permission_loss(api, monkeypatch):
    c,ctx=api
    ctx.vision.local_encoder=FakeEngine()
    sample(ctx,"ACL-1",verified=False,model=siglip.MODEL_256,vector=_still_vector({"office":1}))
    def revoke(*_args):
        with ctx.db.user_db() as db:
            db.execute("UPDATE users SET is_disabled=1 WHERE id=1")
        return [["office"] for _ in _args[-1]]
    monkeypatch.setattr(tagger,"_score",revoke)
    assert c.post(ROOT+"/tag-existing", json={"review": True, "limit": 4}).status_code == 403
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM still_attrs WHERE attrs_json LIKE '%gallery_v1%'").fetchone()[0]==0


def test_fp16_initialization_retries_only_the_known_optimizer(monkeypatch):
    import sys
    calls=[]
    def init(path,sess_options,providers):
        calls.append((path, sess_options.graph_optimization_level))
        if len(calls)==1:
            raise RuntimeError("SimplifiedLayerNormFusion")
        return SimpleNamespace(get_providers=lambda:providers)
    monkeypatch.setitem(sys.modules,"onnxruntime", SimpleNamespace(
        InferenceSession=init,GraphOptimizationLevel=SimpleNamespace(ORT_ENABLE_ALL=9,ORT_ENABLE_BASIC=1),
        SessionOptions=lambda:SimpleNamespace(add_session_config_entry=lambda *_:None)))
    name="text_model_fp16.onnx"
    assert siglip._create_session(name,{"cores":4},["cpu"])[1]=="cpu"
    assert calls==[(name,9),(name,1)]



def test_bounded_first_only_never_revisits_a_work(api):
    import hashlib
    pytest.importorskip("numpy")
    c,ctx=api
    calls=[]
    class Recorder(FakeEngine):
        def encode_images_bytes(self, rows):
            calls.extend(hashlib.sha256(row).hexdigest() for row in rows)
            return [_still_vector({"outdoors":1}) for _ in rows]
    ctx.vision.local_encoder=Recorder()
    sample(ctx,"ALREADY-1",i=51,model=siglip.LEGACY, vector=_still_vector({"office":1}))
    sample(ctx,"ALREADY-2",key="ALREADY-1",i=52,indexed=False)
    for i in range(17):
        sample(ctx,f"FRESH-{i}",i=0,indexed=False,ext="jpg")
    before=get(c)
    assert before["coverage"]["works"]==18
    res=c.post(ROOT+"/first-pictures", json={})
    assert res.is_success and res.json()["tagged"]==16,res.text
    assert get(c,q=has("outdoors"))["works"]==16
    assert c.post(ROOT+"/first-pictures", json={}).json()["tagged"]==1
    assert c.post(ROOT+"/first-pictures", json={}).json()["tagged"]==0
    assert len(set(calls))==len(calls)==17
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT model FROM still_embeddings WHERE canonical_key='ALREADY-1'").fetchone()[0]==siglip.LEGACY

    sample(ctx,"TOO-SMALL",i=3,indexed=False)
    assert not c.post(ROOT+"/first-pictures", json={}).json()["ok"]
    assert len(calls)==17


def test_explicit_local_action_and_no_model_or_viewer_fallback(api, monkeypatch):
    from test_source_clues import viewer

    c, ctx = api
    account = viewer(c)
    ctx.vision.local_encoder = FakeEngine()
    sample(ctx, "DRAFT-1", i=0, indexed=False, ext="jpg")
    first = ROOT + "/first-pictures"
    assert c.post(first).status_code == 422
    for endpoint, data in ((first, {}), (ROOT + "/tag-existing", {"review": True})):
        assert c.post(endpoint, headers=account, json=data).status_code == 403
        assert c.post(endpoint, json={**data, "incognito": True}).status_code == 422
    for data in ({"force": True}, {"limit": 17}, {"review": True}):
        assert c.post(first, json=data).status_code == 422
    monkeypatch.setattr(tagger, "np", None)
    res = c.post(first, json={}).json()
    assert not res["ok"] and res["tagged"] == 0 and res["reason"]
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT count(*) FROM still_embeddings").fetchone()[0] == 0


def test_review_matches_visible_gallery_and_rechecks_before_write(api, monkeypatch):
    c, ctx = api
    ctx.vision.local_encoder = FakeEngine()
    hidden = set()
    monkeypatch.setattr(ctx.vision, "hidden_gallery_items", lambda uid: hidden)
    for i in range(2):
        iid, _ = sample(ctx, f"SAFE-{i}", i=i, verified=False, model=siglip.MODEL_256,
                        vector=_still_vector({"office": 1}))
        if not i:
            hidden.add(iid)
    review = ROOT + "/tag-existing"
    original = tagger._score

    def change_visibility(engine, space, vectors):
        hidden.add(iid)
        return [["office"] for _ in vectors]

    monkeypatch.setattr(tagger, "_score", change_visibility)
    assert c.post(review, json={"review": True}).status_code == 409
    hidden.remove(iid)
    monkeypatch.setattr(tagger, "_score", original)
    assert c.post(review, json={"review": True}).json()["tagged"] == 1
    with ctx.db.user_db() as conn:
        rows = conn.execute("SELECT canonical_key FROM still_attrs WHERE "
                            "json_extract(attrs_json,'$.gallery_v1') IS NOT NULL").fetchall()
        assert [row[0] for row in rows] == ["SAFE-1"]


def test_first_pictures_shared_lock_and_changed_files(api):
    pytest.importorskip("numpy")
    c, ctx = api
    first = ROOT + "/first-pictures"
    _, path = sample(ctx, "CHANGING-1", i=0, indexed=False, ext="jpg")

    class Replace(FakeEngine):
        def encode_images_bytes(self, rows):
            path.write_bytes(b"changed")
            return [_still_vector({"office": 1}) for _ in rows]

    ctx.vision.local_encoder = Replace()
    with ctx.vision.gallery_review_slot() as granted:
        assert granted
        for endpoint, data in ((first, {}), (ROOT + "/tag-existing", {"review": True})):
            resp = c.post(endpoint, json=data).json()
            assert not resp["ok"] and "正在核对" in resp["reason"]
    assert c.post(first, json={}).json()["tagged"] == 0
    assert not ctx.vision._gallery_reviewing
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT count(*) FROM still_attrs").fetchone()[0] == 0


def test_idle_and_explicit_batches_never_compete_or_cancel_each_other(api, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    c, ctx = api
    vision = ctx.vision
    entered, resume = threading.Event(), threading.Event()
    normal = vision.local_encoder
    sample(ctx, "WARM-1", verified=False, model=siglip.MODEL_256,
           vector=_still_vector({"kitchen": 1}))
    vision.local_encoder = FakeEngine()

    def score(engine, model, vectors):
        entered.set()
        assert resume.wait(8)
        return [["kitchen"] for _ in vectors]

    monkeypatch.setattr(tagger, "_score", score)
    with ThreadPoolExecutor(max_workers=1) as worker:
        job = worker.submit(c.post, ROOT + "/tag-existing", json={"review": True})
        try:
            assert entered.wait(8)
            for automatic in (True, False):
                resp = vision.start_vision_backfill(automatic=automatic)
                assert resp["already_running"] and not resp["scheduled"] and resp["reason"]
            assert not c.post(ROOT + "/first-pictures", json={}).json()["ok"]
        finally:
            resume.set()
        assert job.result(8).json()["tagged"] == 1
    assert not vision._gallery_reviewing
    vision.local_encoder = normal
    vision._vision_bf_stop = threading.Event()
    monkeypatch.setattr(vision, "_vision_bf_running", True, raising=False)
    for path, body in (("tag-existing", {"review": True}), ("first-pictures", {})):
        resp = c.post(ROOT + "/" + path, json=body).json()
        assert not resp["ok"] and "预热" in resp["reason"]
    assert not vision._vision_bf_stop.is_set()
    assert not vision._gallery_reviewing
    monkeypatch.setattr(vision, "_vision_bf_running", False)
    with pytest.raises(RuntimeError):
        with vision.gallery_review_slot() as granted:
            assert granted
            raise RuntimeError("synthetic failure")
    with vision.gallery_review_slot() as granted:
        assert granted
