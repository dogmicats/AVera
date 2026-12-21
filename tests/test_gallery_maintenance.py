"""Real SQLite and local geometric images only. Never initialize a download."""
import hashlib
import json
import sqlite3
import struct
from pathlib import Path

import pytest
from server.ai import siglip_engine as sg
from server.ai.gallery import maintenance as m, history, library, tagger
from server.ai.siglip_models import LEGACY_FP16
from test_subscription_inventory import api
from test_gallery_explorer import sample, get, ROOT, action, has
from test_gallery_tagger import FakeEngine, _still_vector

pytest.importorskip("numpy")


def manage(c, op, **kw):
    r = c.post(ROOT+"/maintenance", json=dict(op=op, **kw))
    assert r.is_success, r.text
    return r.json()


def test_submitted_transfer_yields_before_loading_model(api):
    c, ctx = api
    engine = ctx.vision.local_encoder = FakeEngine()
    sample(ctx, "TRANSFER-1", model=sg.MODEL_256, verified=False, vector=_still_vector({"kitchen": 1}))
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO download_tasks(user_id,task_id,work_key,canonical_key,provider,origin,state,"
                   "created_at,updated_at) VALUES(1,'accepted','w','TEST-88','local','manual','submitted','t','t')")
    manage(c, "start")
    ctx.gallery_maintenance.tick(1)
    state = manage(c, "status")
    assert state["checked"] == 0 and "让路" in state["reason"]
    assert not engine.calls
    with ctx.db.user_db() as db:
        assert db.execute("SELECT state FROM download_tasks").fetchone()[0] == "submitted"


def test_failed_encodes_consume_the_daily_limit_even_after_undo(api, monkeypatch):
    c, ctx = api
    class Failure(FakeEngine):
        attempts = 0

        def encode_images_bytes(self, batch):
            self.attempts += len(batch)
            return [None] * len(batch)

    engine = ctx.vision.local_encoder = Failure()
    for i in range(4):
        sample(ctx, "CAPPED-"+str(i), indexed=False)
    monkeypatch.setattr(m, "MAX_NEW", 1)
    manage(c, "start", allow_new=True)
    ctx.gallery_maintenance.tick(1)
    manage(c, "cancel")
    manage(c, "undo")
    manage(c, "start", allow_new=True)
    m.Maintenance(ctx).tick(1)
    assert engine.attempts == 1
    with ctx.db.user_db() as db:
        assert db.execute("SELECT analyzed FROM gallery_runs WHERE owner=1").fetchone()[0] == 1


def test_cancel_while_encoding_does_not_reset_the_daily_budget(api, monkeypatch):
    c, ctx = api
    class Cancel(FakeEngine):
        attempts = 0

        def encode_images_bytes(self, batch):
            self.attempts += len(batch)
            manage(c, "cancel")
            return [_still_vector({"kitchen": 1})]

    engine = ctx.vision.local_encoder = Cancel()
    sample(ctx, "CANCEL-2", indexed=False)
    monkeypatch.setattr(m, "MAX_NEW", 1)
    for _ in range(2):
        manage(c, "start", allow_new=True)
        ctx.gallery_maintenance.tick(1)
    assert manage(c, "status")["checked"] == 0
    assert engine.attempts == 1


def test_index_from_another_grid_and_unknown_old_owner_are_never_new(api):
    c, ctx = api
    class Count(FakeEngine):
        attempts = 0

        def encode_images_bytes(self, batch):
            self.attempts += len(batch)
            return [_still_vector({"kitchen": 1}) for _ in batch]

    engine = ctx.vision.local_encoder = Count()
    sample(ctx, "FRESH-1", indexed=False)
    manage(c, "start", allow_new=True)
    ctx.gallery_maintenance.tick(1)
    assert engine.attempts == 1
    iid, _ = sample(ctx, "AMBIGUOUS-2", indexed=False)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET legacy_metadata_id=0 WHERE id=?", (iid,))
    engine.model_id = sg.MODEL
    ctx.gallery_maintenance.tick(1)
    assert engine.attempts == 1


def test_reference_statistics_follow_only_the_current_album(api, monkeypatch):
    c, ctx = api
    ctx.vision.local_encoder = FakeEngine()
    iid, photo = sample(ctx, "STATS-1", verified=False, model=sg.MODEL_256,
                        vector=_still_vector({"kitchen": 1}))
    sample(ctx, "STATS-2", verified=False, model=sg.MODEL_256, vector=_still_vector({"office": 1}))
    used = []
    baseline = tagger.baseline

    def count(*args):
        used.append(len(args[-1]))
        return baseline(*args) or {"fixture": [0, 1, 0, 1]}

    monkeypatch.setattr(tagger, "baseline", count)
    manage(c, "start")
    ctx.gallery_maintenance.tick(1)
    m.Maintenance(ctx).tick(1)
    assert used == [2]
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id=?",
                   (json.dumps([str(photo.with_name("replacement.webp"))]), iid))
    m.Maintenance(ctx).tick(1)
    assert used == [2, 1]


def test_untrusted_picture_fields_cannot_create_a_personal_overlay(api):
    c, ctx = api
    sample(ctx, "UNTRUSTED-1", ["office"])
    with ctx.db.user_db() as db:
        db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$._overlay','invalid')")
    assert get(c, q=has("office"))["total"] == 1


def test_schedule_owner_privacy_and_restart(api, monkeypatch):
    c, ctx = api
    ctx.vision.local_encoder = FakeEngine()
    for i in range(4):
        sample(ctx, "AUTO-"+str(i), i=i%2, verified=False, model=sg.MODEL_256,
               vector=_still_vector({"kitchen":1}))
    assert get(c)["coverage"]["themed"] == 0
    assert c.post(ROOT+"/maintenance",json={"op":"start","incognito":True}).status_code == 403
    assert c.post(ROOT+"/maintenance",json={"op":"start","limit":900}).status_code == 422
    job = ctx.gallery_maintenance
    monkeypatch.setattr(m, "SLICE", 2)
    manage(c,"start")
    monkeypatch.setenv("AVERA_GALLERY_HOLD","1")
    job.tick(1)
    assert manage(c,"status")["checked"] == 0
    monkeypatch.delenv("AVERA_GALLERY_HOLD")
    job.tick(1)
    assert get(c)["coverage"]["themed"] == 2
    manage(c, "pause")
    job.tick(1)
    assert manage(c,"status")["checked"] == 2
    manage(c, "resume")
    job = m.Maintenance(ctx)
    job.tick(1)
    assert get(c)["coverage"]["themed"] == 4
    assert manage(c,"status")["checked"] == 4
    pid = get(c,q=has("kitchen"))["photos"][0]["id"]
    action(c, "mark", photo=pid, value=True, subject=1, term="glasses")
    manage(c,"cancel")
    assert get(c)["coverage"]["themed"] == 4
    manage(c,"undo")
    assert get(c,q=has("glasses"))["total"] == 1
    assert get(c,q=has("kitchen"))["total"] == 0
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM still_embeddings").fetchone()[0] == 4
        assert db.execute("SELECT count(*) FROM gallery_links").fetchone()[0] == 0


def test_explicit_missing_only_once(api):
    c, ctx = api
    class Images(FakeEngine):
        count = 0

        def encode_images_bytes(self, batch):
            self.count += len(batch)
            return [_still_vector({"kitchen":1}) for _ in batch]

    ctx.vision.local_encoder = engine = Images()
    sample(ctx, "NEW-1", indexed=False)
    sample(ctx, "OLD-2", verified=False, model=sg.LEGACY, vector=_still_vector({"office":1}))
    job = ctx.gallery_maintenance
    manage(c, "start", allow_new=True)
    job.tick(1)
    job.tick(1)
    assert engine.count == 1
    assert get(c)["coverage"]["themed"] == 1


def test_revoke_and_cancel_during_scoring(api, monkeypatch):
    c,ctx = api
    ctx.vision.local_encoder = FakeEngine()
    sample(ctx, "ACL-1", verified=False, model=sg.MODEL_256, vector=_still_vector({"kitchen":1}))
    job = ctx.gallery_maintenance
    def change(*args):
        manage(c,"cancel")
        return [["kitchen"]]
    manage(c,"start")
    monkeypatch.setattr(tagger,"_score", change)
    job.tick(1)
    assert manage(c,"status")["checked"] == 0
    manage(c,"start")
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET role='viewer' WHERE id=1")
    job.tick(1)
    assert c.post(ROOT+"/maintenance",json={"op":"status"}).status_code == 403
    with ctx.db.user_db() as db:
        assert db.execute("SELECT mode FROM gallery_runs").fetchone()[0] == "paused"


def test_opening_a_checkpointed_archive_leaves_no_sidecars(api, tmp_path):
    _, ctx = api
    source = tmp_path / "history.db"
    db = sqlite3.connect(source)
    try:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        db.execute("CREATE TABLE sample(id INTEGER)")
        db.execute("INSERT INTO sample VALUES(1)")
        db.commit()
    finally:
        db.close()
    before = {p.name for p in tmp_path.glob("history.db*")}
    with history.History(ctx.settings, (), FakeEngine()) as h:
        ro = h._open(source)
        assert ro.execute("SELECT id FROM sample").fetchone()[0] == 1
        assert before == {p.name for p in tmp_path.glob("history.db*")}
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("DELETE FROM sample")


def test_archive_identity_and_conflict(api, tmp_path):
    c, ctx = api
    engine = FakeEngine()
    ctx.vision.local_encoder = engine
    base, assets = tmp_path/"old", tmp_path/"originals"
    base.mkdir()
    ctx.settings.legacy_amane_dir = str(base)
    ctx.settings.legacy_resources_dir = str(assets)
    class Pinned:
        def locate(self, verify):
            assert verify
            return tuple(base/"models/siglip2-base/v1"/n for n,*_ in LEGACY_FP16), "existing", "fp16"
    engine.store = Pinned()
    url = "https://example.invalid/still"
    name = hashlib.sha256(url.encode()).hexdigest()[:16]
    rel = name[:2]+"/"+name+".webp"
    path = ctx.settings.assets_dir/"resources"/rel
    old = assets/rel
    iid, orig = sample(ctx,"OLD-3",indexed=False)
    for dest in [old,path]:
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(orig.read_bytes())
    # The usable item can be beyond the old display limit.
    decoys = []
    for i in range(14):
        unused = path.parent / (f"{i:016x}.webp")
        unused.write_bytes(orig.read_bytes())
        decoys.append(str(unused))
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET legacy_metadata_id=123,extrafanart_json=? WHERE id=?",
                   (json.dumps(decoys+[str(path)]),iid))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    db = sqlite3.connect(base/"embeddings.db")
    db.executescript("CREATE TABLE semantic_models(id,name,version,dim);"
                     "INSERT INTO semantic_models VALUES(1,'siglip2-base','v1',768);"
                     "CREATE TABLE media_embeddings(id,metadata_id,model_id,kind,resource_url,content_hash,vector)")
    db.execute("INSERT INTO media_embeddings VALUES(1,123,1,'still',?,?,?)",
               (url,digest,struct.pack("<768f",*_still_vector({"kitchen":1}))))
    db.commit()
    db.close()
    db = sqlite3.connect(base/"amane.db")
    db.execute("CREATE TABLE resources(url,file_path,content_hash)")
    db.execute("INSERT INTO resources VALUES(?,?,?)",(url,rel,digest))
    db.commit()
    db.close()
    manage(c,"start")
    job = ctx.gallery_maintenance
    job.tick(1)
    assert manage(c,"status")["reused"] == 1
    assert get(c,q=has("kitchen"))["total"] == 1
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET legacy_metadata_id=124 WHERE id=?", (iid,))
    assert get(c, q=has("kitchen"))["total"] == 0
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET legacy_metadata_id=123 WHERE id=?", (iid,))
    assert get(c, q=has("kitchen"))["total"] == 1
    with history.History(ctx.settings, (), engine) as h:
        assert not h.find(124,path,path.read_bytes())
        assert not h.find(123,path,b"changed")
    manage(c, "undo")
    db = sqlite3.connect(base/"embeddings.db")
    db.execute("INSERT INTO media_embeddings SELECT * FROM media_embeddings")
    db.commit()
    db.close()
    manage(c,"start")
    job.tick(1)
    assert manage(c,"status")["reused"] == 0
    assert get(c,q=has("kitchen"))["total"] == 0


def test_keep_quality_gate_daily_budget_and_replacement(api, monkeypatch):
    c, ctx = api
    ctx.vision.local_encoder = FakeEngine()
    for i in range(3):
        _, path = sample(ctx, "AUTO-"+str(i), i=i, verified=False, model=sg.MODEL_256,
                         vector=_still_vector({"kitchen": 1}))
        if i == 0:
            original = path
    job = ctx.gallery_maintenance
    manage(c, "start")
    monkeypatch.setattr(m, "DAILY", 3)
    job.tick(1)
    status = manage(c, "status")
    assert (status["checked"], status["skipped"], status["covered"]) == (3, 1, 2)
    job.tick(1)
    assert "本日上限" in manage(c, "status")["reason"]
    original.write_bytes(path.read_bytes())
    assert get(c, q=has("kitchen"))["total"] == 1


def test_split_scoring_and_legacy_evidence(api, monkeypatch):
    c, ctx = api
    engine = ctx.vision.local_encoder = FakeEngine()
    batch = [_still_vector({"kitchen": 1}), _still_vector({"office": 1})] * 22
    stats = tagger.baseline(engine, sg.MODEL_256, batch)
    expected = tagger._score(engine, sg.MODEL_256, batch, stats)
    assert expected and expected == sum(
        (tagger._score(engine, sg.MODEL_256, batch[i:i+7], stats) for i in range(0, 44, 7)), [])
    sample(ctx, "NO-PROOF", model=sg.LEGACY, vector=batch[0], checksum=False, verified=False)
    manage(c, "start", allow_new=True)
    ctx.gallery_maintenance.tick(1)
    assert manage(c, "status")["covered"] == 0
    assert get(c)["coverage"]["themed"] == 0


def test_native_reference_is_never_picture_evidence(api):
    c, ctx = api
    ctx.vision.local_encoder = FakeEngine()
    vec = _still_vector({"kitchen": 1})
    sample(ctx, "DIST-1", verified=False, model=sg.MODEL_256, vector=vec, checksum=False)
    with ctx.db.user_db() as db:
        blob = db.execute("SELECT vector_blob FROM still_embeddings").fetchone()[0]
    assert tagger.reference_vector(sg.MODEL_256, blob, {}) is not None
    assert tagger.reference_vector(sg.LEGACY, blob, {}) is None
    assert tagger.reference_vector(sg.MODEL_256, blob, {"content_sha256": "a"*64}) is None
    assert tagger.reference_vector(sg.MODEL_256, blob, {"placeholder": True}) is None
    manage(c, "start", allow_new=True)
    ctx.gallery_maintenance.tick(1)
    assert manage(c, "status")["covered"] == 0
    assert get(c)["coverage"]["themed"] == 0


def test_hide_during_review_and_background_priority(api, monkeypatch):
    c, ctx = api
    ctx.vision.local_encoder = FakeEngine()
    hidden = set()
    monkeypatch.setattr(ctx.vision, "hidden_gallery_items", lambda uid: hidden)
    for i in range(2):
        iid, _ = sample(ctx, f"PRIVATE-{i}", i=i, verified=False, model=sg.MODEL_256,
                        vector=_still_vector({"kitchen": 1}))
        if not i:
            hidden.add(iid)
    job = ctx.gallery_maintenance
    manage(c, "start")
    with ctx.vision.gallery_review_slot() as held:
        assert held
        job.tick(1)
        assert manage(c, "status")["checked"] == 0
    score = tagger._score

    def revoke(*args):
        assert len(args[2]) == 1
        hidden.add(iid)
        return score(*args)

    monkeypatch.setattr(tagger, "_score", revoke)
    job.tick(1)
    assert manage(c, "status")["checked"] == 0
    assert get(c)["coverage"]["themed"] == 0
    hidden.remove(iid)
    monkeypatch.setattr(tagger, "_score", score)
    job.tick(1)
    assert get(c)["coverage"]["themed"] == 1
    hidden.add(iid)
    assert get(c)["coverage"]["themed"] == 0
