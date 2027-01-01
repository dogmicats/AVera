"""Per-picture semantic tagger: existing local vectors only, no image encoding."""
import json
import math
import struct

import pytest

from server.ai import siglip_engine as siglip
from server.ai.gallery import tagger, terms
from server.ai.gallery.explorer import Gallery
from server.api.v1.gallery import Browse
from server.auth import AuthPrincipal
from test_gallery_explorer import ROOT, cards, sample
from test_source_clues import viewer
from test_subscription_inventory import api

AXIS = {term: i for i, term in enumerate(tagger.CONCEPTS)}
PROMPTS = {}
for _term, _concept in tagger.CONCEPTS.items():
    for _p in _concept.pos:
        PROMPTS[_p] = (AXIS[_term], 1.0)
    for _n in _concept.neg:
        PROMPTS[_n] = (AXIS[_term], -1.0)


def _prompt_vector(text):
    idx, sign = PROMPTS[text]
    vec = [0.0] * 768
    vec[idx] = sign
    return vec


def _still_vector(weights):
    vec = [0.0] * 768
    for term, weight in weights.items():
        vec[AXIS[term]] = weight
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec]


class FakeEngine:
    model_id = siglip.MODEL_256

    def __init__(self, model_id=siglip.MODEL_256):
        self.model_id = model_id
        self.calls = []

    def _sync_model(self):
        return ((), "existing", "fp16" if self.model_id == siglip.MODEL_256 else "int8", 0)

    def encode_texts(self, texts):
        self.calls.append(list(texts))
        return [_prompt_vector(t) for t in texts]

    def encode_image_bytes(self, raw):
        raise AssertionError("tagger must never encode an image")

    def encode_images_bytes(self, raw_list):
        raise AssertionError("tagger must never encode an image")


@pytest.fixture(autouse=True)
def _clean_cache():
    tagger._TEXT_CACHE.clear()
    yield
    tagger._TEXT_CACHE.clear()


def proof_for(ctx, key, ref):
    with ctx.db.user_db() as db:
        row = db.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key=? AND still_ref=?",
                         (key, ref)).fetchone()
    return json.loads(row[0])["gallery_v1"]


def test_lexicon_covers_groups_and_classics_without_light_words():
    assert 55 <= len(tagger.CONCEPTS) <= 90
    groups = set()
    for key, concept in tagger.CONCEPTS.items():
        assert key == concept.term
        assert key in terms.TERMS
        assert key not in terms.ACTIVE_ONLY | terms.FIXED
        assert concept.pos and concept.neg
        groups.add(terms.TERMS[key].group)
    assert groups == set(terms.GROUPS)
    assert set(terms.CLASSICS) <= set(tagger.CONCEPTS)
    assert tagger.CONCEPTS["wet-hair"].min_pos == 0.055
    assert tagger.CONCEPTS["wet-hair"].min_margin == 0.024


def test_unavailable_engine_returns_not_ready(api):
    _c, ctx = api
    ctx.vision.local_encoder = None
    result = tagger.tag_existing_stills(ctx=ctx)
    assert result == {"ok": False, "space": "", "scanned": 0, "tagged": 0, "labeled": 0,
                      "skipped": 0, "remaining": 0, "reason": "本地视觉模型未就绪"}
    ctx.vision.local_encoder = type("Unknown", (), {"model_id": "other"})()
    assert tagger.tag_existing_stills(ctx=ctx) == result


def test_actor_filter_and_small_reference_fast_path(api, monkeypatch):
    _c, ctx = api
    vec = _still_vector({'office': 1.0})
    _, path = sample(ctx, 'FILTER-A', [], [], model=siglip.MODEL_256, vector=vec)
    sample(ctx, 'FILTER-B', [], [], model=siglip.MODEL_256, vector=vec, i=1, verified=False)
    ctx.vision.local_encoder = FakeEngine()
    monkeypatch.setattr(tagger, 'baseline', lambda *args: pytest.fail('small batch must not build baseline'))
    result = tagger.tag_existing_stills(ctx=ctx, canonical_keys=['FILTER-A'])
    assert result['tagged'] == 1
    assert proof_for(ctx, 'FILTER-A', str(path))['method'] == 'verified_still'
    with ctx.db.user_db() as db:
        attrs = json.loads(db.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key='FILTER-B'").fetchone()[0])
    assert 'method' not in attrs.get('gallery_v1', {})


def test_database_reference_baseline_uses_valid_matching_space(api, monkeypatch):
    _c, ctx = api
    with ctx.db.user_db() as db:
        for i in range(32):
            key = f'BASE-{i:02}'
            db.execute('INSERT INTO still_embeddings(canonical_key,still_ref,model,vector_blob,updated_at) VALUES(?,?,?,?,?)',
                       (key, 'ref', siglip.MODEL_256, b'vector', 'now'))
            db.execute('INSERT INTO still_attrs(canonical_key,still_ref,attrs_json,updated_at) VALUES(?,?,?,?)',
                       (key, 'ref', json.dumps({'valid': i != 0}), 'now'))
    monkeypatch.setattr(tagger, 'reference_vector', lambda space, blob, attr: [1] if attr['valid'] else None)
    monkeypatch.setattr(tagger, 'baseline', lambda engine, space, rows: {'count': len(rows)})
    assert tagger._db_reference_baseline(ctx.db, object(), siglip.MODEL_256) == {'count': 31}


def test_tags_existing_stills_without_encoding_images(api):
    _c, ctx = api
    vec = _still_vector({"office": 1.0, "white-shirt": 0.9, "long-hair": 0.8, "pov": 0.7})
    _, path = sample(ctx, "TAG-1", [], [], model=siglip.MODEL_256, vector=vec)
    sample(ctx, "TAG-2", [], [], model=siglip.MODEL_256, vector=vec, i=1)
    sample(ctx, "TAG-OTHER", [], [], model=siglip.MODEL, vector=vec, i=2)
    fake = FakeEngine()
    ctx.vision.local_encoder = fake

    result = tagger.tag_existing_stills(ctx=ctx, limit=10)
    assert result["ok"] and result["space"] == siglip.MODEL_256
    assert result["scanned"] == 2 and result["tagged"] == 2 and result["labeled"] == 2
    assert result["skipped"] == 0 and result["remaining"] == 0 and result["reason"] == ""
    assert fake.calls and all(len(chunk) <= 48 for chunk in fake.calls)

    with ctx.db.user_db() as db:
        row = db.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key='TAG-1'").fetchone()
    data = json.loads(row[0])
    proof = data["gallery_v1"]
    assert proof["method"] == "verified_still" and proof["model"] == siglip.MODEL_256
    assert proof["ver"] == tagger.TAGGER_VER and proof["sha256"] == data["content_sha256"]
    assert "first_verified" in proof and isinstance(proof["first_verified"], int)
    assert proof["labels"] == ["office", "pov"]
    assert proof["subjects"] == [["long-hair", "white-shirt"]]
    # Other model spaces are never scored or rewritten.
    with ctx.db.user_db() as db:
        other = db.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key='TAG-OTHER'").fetchone()
    other_proof = json.loads(other[0]).get("gallery_v1") or {}
    assert "model" not in other_proof and "ver" not in other_proof
    assert str(path).endswith("TAG-1.webp")


def test_person_and_non_person_tags_are_split_and_metadata_ignored(api):
    _c, ctx = api
    vec = _still_vector({"white-shirt": 1.0, "long-hair": 1.0, "wet": 1.0,
                         "office": 1.0, "kiss": 1.0, "pov": 1.0})
    _, path = sample(ctx, "SPLIT-1", [], [], model=siglip.MODEL_256, vector=vec)
    sample(ctx, "SPLIT-2", [], [], model=siglip.MODEL_256, vector=_still_vector({"bedroom": 1.0}), i=3)
    ctx.vision.local_encoder = FakeEngine()

    result = tagger.tag_existing_stills(ctx=ctx)
    assert result["ok"] and result["tagged"] == 2 and result["labeled"] == 2

    proof = proof_for(ctx, "SPLIT-1", str(path))
    assert set(proof["labels"]) == {"office", "kiss", "pov"}
    assert not set(proof["labels"]) & {t for t in terms.TERMS if terms.TERMS[t].person}
    assert len(proof["subjects"]) == 1
    assert set(proof["subjects"][0]) == {"white-shirt", "long-hair", "wet"}
    assert all(terms.TERMS[t].person for t in proof["subjects"][0])

    # Film-level tags and outfit hints on the record never become picture proof.
    with ctx.db.user_db() as db:
        row = db.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key='SPLIT-2'").fetchone()
    second = json.loads(row[0])
    assert second["tags"] == ["office"]
    assert second["outfit_tags"] == ["OL装", "黑丝"]
    proof2 = second["gallery_v1"]
    assert proof2["labels"] == ["bedroom"] and proof2["subjects"] == []


def test_exclusive_families_never_contradict(api):
    _c, ctx = api
    _, p1 = sample(ctx, "FAM-1", [], [], model=siglip.MODEL_256,
                   vector=_still_vector({"clothed": 0.9, "bare": 0.4}))
    _, p2 = sample(ctx, "FAM-2", [], [], model=siglip.MODEL_256,
                   vector=_still_vector({"office": 0.9, "bedroom": 0.4}), i=2)
    ctx.vision.local_encoder = FakeEngine()
    result = tagger.tag_existing_stills(ctx=ctx)
    assert result["ok"] and result["tagged"] == 2

    first = proof_for(ctx, "FAM-1", str(p1))
    dressed = set(first["labels"]) | set().union(*map(set, first["subjects"]))
    assert "clothed" in dressed and "bare" not in dressed

    second = proof_for(ctx, "FAM-2", str(p2))
    places = set(second["labels"])
    assert "office" in places and "bedroom" not in places


def test_incremental_skip_limit_and_force_preserve_first_verified(api):
    _c, ctx = api
    paths = {}
    for i in range(3):
        _, path = sample(ctx, f"INC-{i}", [], [], model=siglip.MODEL_256,
                         vector=_still_vector({"office": 1.0}), i=i)
        paths[f"INC-{i}"] = str(path)
    fake = FakeEngine()
    ctx.vision.local_encoder = fake

    first = tagger.tag_existing_stills(ctx=ctx, limit=2)
    assert first["ok"] and first["scanned"] == 3 and first["tagged"] == 2
    assert first["skipped"] == 0 and first["remaining"] == 1
    calls_after_first = len(fake.calls)

    second = tagger.tag_existing_stills(ctx=ctx, limit=10)
    assert second["ok"] and second["tagged"] == 1 and second["skipped"] == 2
    assert second["remaining"] == 0 and second["scanned"] == 3
    assert len(fake.calls) == calls_after_first

    third = tagger.tag_existing_stills(ctx=ctx)
    assert third["tagged"] == 0 and third["skipped"] == 3 and third["remaining"] == 0

    with ctx.db.user_db() as db:
        row = db.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key='INC-0'").fetchone()
        data = json.loads(row[0])
        data["gallery_v1"]["first_verified"] = 123456789
        db.execute("UPDATE still_attrs SET attrs_json=? WHERE canonical_key='INC-0'",
                   (json.dumps(data),))
    before = proof_for(ctx, "INC-1", paths["INC-1"])["first_verified"]

    forced = tagger.tag_existing_stills(ctx=ctx, force=True)
    assert forced["ok"] and forced["tagged"] == 3 and forced["skipped"] == 0
    assert proof_for(ctx, "INC-0", paths["INC-0"])["first_verified"] == 123456789
    assert proof_for(ctx, "INC-1", paths["INC-1"])["first_verified"] == before


def test_gallery_browse_surfaces_real_visual_tabs_and_cards(api):
    _c, ctx = api
    vec = _still_vector({"office": 1.0, "white-shirt": 1.0, "long-hair": 1.0,
                         "wet": 1.0, "kiss": 1.0, "pov": 1.0})
    for work in ("WORK-1", "WORK-2"):
        for j in range(2):
            sample(ctx, f"{work}-{j}", [], [], model=siglip.MODEL_256, vector=vec,
                   key=work, i=j)
    ctx.vision.local_encoder = FakeEngine()
    result = tagger.tag_existing_stills(ctx=ctx)
    assert result["ok"] and result["tagged"] == 4

    user = AuthPrincipal(user_id=1, username="admin", role="admin", auth_mode="bearer")
    gallery = Gallery(ctx, user, incognito=False)
    page = gallery.browse(Browse(view="featured"))

    tab_ids = [tab["id"] for tab in page["tabs"]]
    assert tab_ids == ["featured", "scene", "outfit", "look", "state", "action", "angle", "mine"]
    assert not {row["id"] for row in page["terms"]} & terms.ACTIVE_ONLY

    visible_cards = cards(page)
    assert visible_cards
    tagged_terms = {"office", "white-shirt", "long-hair", "wet", "kiss", "pov"}
    real = [card for card in visible_cards
            if any(set(group) & tagged_terms for group in (card.get("query") or {}).get("groups", []))]
    assert real and any(card["works"] >= 2 for card in real)
    light_words = terms.ACTIVE_ONLY - {terms.ALL_PICTURES}
    forbidden_names = {terms.TERMS[t].name for t in light_words}
    for card in visible_cards:
        assert not any(t in light_words for group in card.get("query", {}).get("groups", [])
                       for t in group)
        assert not any(name in card["name"] for name in forbidden_names)


def test_admin_tag_existing_endpoint(api):
    c, ctx = api
    sample(ctx, "API-1", [], [], model=siglip.MODEL_256, vector=_still_vector({"office": 1.0}))
    ctx.vision.local_encoder = FakeEngine()
    ok = c.post(ROOT + "/tag-existing", json={"limit": 10})
    assert ok.is_success, ok.text
    body = ok.json()
    assert body["ok"] and body["tagged"] == 1 and body["space"] == siglip.MODEL_256
    # Body is optional and defaults to a bounded full scan.
    again = c.post(ROOT + "/tag-existing")
    assert again.is_success and again.json()["tagged"] == 0 and again.json()["skipped"] == 1
    denied = c.post(ROOT + "/tag-existing", json={}, headers=viewer(c))
    assert denied.status_code == 403


def test_cold_boot_model_id_uses_store_locate():
    class Fp16Store:
        def locate(self):
            return ((), "existing", "fp16", 0)

    class Int8Store:
        def locate(self):
            return ((), "existing", "int8", 0)

    class MissingStore:
        def locate(self):
            return None

    cold = siglip.SiglipEngine(Fp16Store())
    assert cold._model is None and cold.model_id == siglip.MODEL_256
    assert siglip.SiglipEngine(Int8Store()).model_id == siglip.MODEL
    assert siglip.SiglipEngine(MissingStore()).model_id == siglip.MODEL
    cold._model = ((), "existing", "int8", 0)
    assert cold.model_id == siglip.MODEL


def test_boot_policy_skips_text_encoder_until_first_upgradable_batch(api, monkeypatch):
    _client, ctx = api
    engine = ctx.vision.local_encoder = FakeEngine()
    vector = struct.pack("<768e", *_still_vector({"office": 1.0}))
    proof = dict(method="verified_still", model=engine.model_id, ver=tagger.TAGGER_VER, policy=tagger.POLICY,
                 sha256="a" * 64)
    with ctx.db.user_db() as db:
        for i in range(tagger._DEBIAS_MIN_BATCH):
            key = f"BOOT-{i:02}"
            db.execute("INSERT INTO still_embeddings(canonical_key,still_ref,model,vector_blob,updated_at)"
                       " VALUES(?,?,?,?,?)", (key, "ref", engine.model_id, vector, "now"))
            db.execute("INSERT INTO still_attrs(canonical_key,still_ref,attrs_json,updated_at) VALUES(?,?,?,?)",
                       (key, "ref", json.dumps({"gallery_v1": proof}), "now"))

    loads = []
    baseline = tagger._db_reference_baseline

    def count(*args):
        loads.append(1)
        return baseline(*args)

    monkeypatch.setattr(tagger, "_db_reference_baseline", count)
    assert tagger.upgrade_outdated_policy(ctx) == 0
    with ctx.db.user_db() as db:
        db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.gallery_v1.policy',0,"
                   "'$.gallery_v1.sha256','') WHERE canonical_key='BOOT-00'")
    assert tagger.upgrade_outdated_policy(ctx) == 0
    assert not loads and not engine.calls

    with ctx.db.user_db() as db:
        db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.gallery_v1.policy',0)"
                   " WHERE canonical_key IN ('BOOT-01','BOOT-02')")
    assert tagger.upgrade_outdated_policy(ctx, batch_size=1) == 2
    assert tagger.upgrade_outdated_policy(ctx) == 0
    assert len(loads) == 1
    assert sum(map(len, engine.calls)) == len(tagger._ALL_PROMPTS)


def test_policy_upgrade_preserves_manual_marks_and_skips_unverified(api):
    _client, ctx = api
    vector = _still_vector({"office": 1.0})
    _, path = sample(ctx, "UPGRADE-A", [], [], model=siglip.MODEL_256, vector=vector)
    _, unverified = sample(ctx, "UPGRADE-B", [], [], model=siglip.MODEL_256, vector=vector, i=1, verified=False)
    ctx.vision.local_encoder = FakeEngine()
    assert tagger.tag_existing_stills(ctx=ctx, canonical_keys=["UPGRADE-A"])["tagged"] == 1
    with ctx.db.user_db() as conn:
        row = conn.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key=? AND still_ref=?", ("UPGRADE-A", str(path))).fetchone()
        attrs = json.loads(row[0])
        attrs["gallery_v1"]["policy"] = 3
        attrs["manual_mark"] = {"keep": True}
        conn.execute("UPDATE still_attrs SET attrs_json=? WHERE canonical_key=? AND still_ref=?", (json.dumps(attrs), "UPGRADE-A", str(path)))
        old = conn.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key=? AND still_ref=?", ("UPGRADE-B", str(unverified))).fetchone()[0]
    assert tagger.upgrade_outdated_policy(ctx, batch_size=1, max_batches=5) == 1
    with ctx.db.user_db() as conn:
        current = json.loads(conn.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key=? AND still_ref=?", ("UPGRADE-A", str(path))).fetchone()[0])
        assert current["gallery_v1"]["policy"] == 5
        assert current["manual_mark"] == {"keep": True}
        assert conn.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key=? AND still_ref=?", ("UPGRADE-B", str(unverified))).fetchone()[0] == old
    assert tagger.upgrade_outdated_policy(ctx) == 0
