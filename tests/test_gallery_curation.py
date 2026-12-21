"""Curated shelves use existing observations only."""
from types import SimpleNamespace

import pytest

from server.ai.gallery import curation, tagger, library
from server.ai.gallery.terms import UNTHEMED
from server.ai import siglip_engine as siglip
from test_gallery_explorer import action, cards, get, has, sample
from test_subscription_inventory import api


def test_relative_outlier_cannot_override_negative_example(monkeypatch):
    pytest.importorskip("numpy")
    vectors = [[0., 0., 1.]] * 33 + [[.11, .12, .98], [.14, .01, .98]]
    prompts = {p: [0., 0., 0.] for p in tagger._ALL_PROMPTS}
    for p in tagger.CONCEPTS["office"].pos:
        prompts[p] = [1., 0., 0.]
    for p in tagger.CONCEPTS["office"].neg:
        prompts[p] = [0., 1., 0.]
    monkeypatch.setattr(tagger, "_prompt_embeddings", lambda *_: prompts)
    labels = tagger._score(None, "test", vectors)
    assert "office" not in labels[-2] and "office" in labels[-1]


def test_no_cross_person_claim_for_legacy_frame(monkeypatch):
    monkeypatch.setattr(library, "_sha", lambda *_: "a" * 64)
    proof = dict(sha256="a" * 64, model=siglip.MODEL_256, ver=2, method="verified_still",
                 labels=["pair"], subjects=[["glasses", "white-shirt"]])
    for version in (2, 3):
        proof["ver"] = version
        if version == 3:
            proof["subject_scope"] = "frame"
        obs, *_ = library._evidence({"gallery_v1": proof}, None, (), direct=False)
        assert obs.witness([{"glasses"}], set())
        assert not obs.witness([{"glasses"}, {"white-shirt"}], set())


def test_coverage_tracks_current_visible_marks(api):
    c, ctx = api
    sample(ctx, "MISSING-1", verified=False)
    sample(ctx, "KNOWN-2", ["office"], i=1)
    before = get(c)
    assert before["coverage"] == {"works": 2, "themed": 1, "unthemed": 1}
    raw = get(c, q=has(UNTHEMED))
    assert raw["total"] == 1
    pid = raw["photos"][0]["id"]
    action(c, "mark", photo=pid, value=True, subject=1, term="glasses")
    assert get(c, q=has(UNTHEMED))["total"] == 0
    assert get(c)["coverage"]["themed"] == 2
    assert get(c, q=has("glasses"))["photos"][0]["id"] == pid


def test_no_duplicate_cover_in_six_overlapping_themes(api):
    c, ctx = api
    for i in range(20):
        sample(ctx, f"STYLE-{i}", ["office", "close", "standing"], [["glasses", "long-hair", "red-lips", "wet"]], i=i)
    result = get(c, "look")
    first = [p for card in cards(result) for p in card["photos"]]
    assert len({p["id"] for p in first}) == len(first) == 6
    assert len({p["metadata_id"] for p in first}) == 6
    assert [s["title"] for s in get(c, "angle")["sections"]] == ["景别", "画幅"]
    assert all(card["works"] == 20 for card in cards(result))
    assert len(cards(get(c))) < 6  # identical membership should not fill a shelf


def test_initial_import_is_not_a_day_of_new_themes():
    photos = {i: SimpleNamespace(observed=86400 + i) for i in range(110)}
    assert curation.initial_batch(photos) == 1
    photos[111] = SimpleNamespace(observed=123)
    assert curation.initial_batch(photos) is None



def test_unrepresented_work_before_another_frame_and_no_bulk_retag(api):
    from test_gallery_tagger import FakeEngine, _still_vector, proof_for

    _, ctx = api
    ctx.vision.local_encoder = FakeEngine()
    def add(name, i, key=None):
        return sample(ctx, name, i=i, key=key, verified=False, model=siglip.MODEL_256,
                      vector=_still_vector({"office": 1.0}))[1]
    first = add("A-1", 1)
    assert tagger.tag_existing_stills(ctx)["tagged"] == 1
    with ctx.db.user_db() as db:
        db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.gallery_v1.ver',2)")
    add("A-2", 2, key="A-1")
    fresh = add("Z-3", 3)
    result = tagger.tag_existing_stills(ctx, limit=1)
    assert result["tagged"] == 1 and result["skipped"] == 1 and result["remaining"] == 1
    assert proof_for(ctx,"Z-3",str(fresh))["ver"] == 3
    assert proof_for(ctx,"A-1",str(first))["ver"] == 2


@pytest.mark.parametrize("signal", ["two-shot", "group-shot", "pair", "crowd"])
def test_conflicting_frame_size_never_combines_people(signal, monkeypatch):
    monkeypatch.setattr(library, "_sha", lambda *_: "b" * 64)
    proof = dict(method="verified_still", sha256="b"*64, labels=["alone", signal],
                 subject_scope="frame", ver=3, subjects=[["glasses", "white-shirt"]])
    obs = library._evidence({"gallery_v1": proof}, None, (), direct=False)[0]
    assert obs.witness([{"white-shirt"}], set())
    assert not obs.witness([{"white-shirt"}, {"glasses"}], set())


@pytest.mark.parametrize("change", ["new_review", "deletion", "other_vector", "other_picture", "stop"])
def test_interrupted_or_outdated_scoring_cannot_recreate_or_replace_work(api, monkeypatch, change):
    from threading import Event
    from test_gallery_tagger import FakeEngine, _still_vector

    _, ctx = api
    ctx.vision.local_encoder = FakeEngine()
    _, path = sample(ctx, "UPDATE-01", verified=False, model=siglip.MODEL_256,
                     vector=_still_vector({"office": 1.0}))
    stop = Event()
    def race(*_args):
        with ctx.db.user_db() as db:
            if change == "new_review":
                db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json, '$.gallery_v1.method', 'reviewed')")
            elif change == "deletion":
                db.execute("DELETE FROM still_attrs")
            elif change == "other_vector":
                db.execute("UPDATE still_embeddings SET vector_blob=zeroblob(length(vector_blob))")
            elif change == "other_picture":
                path.write_bytes(b"replaced in test")
            else:
                stop.set()
        return [["office"]]
    monkeypatch.setattr(tagger, "_score", race)
    result = tagger.tag_existing_stills(ctx, stop_event=stop)
    with ctx.db.user_db() as db:
        row = db.execute("SELECT json_extract(attrs_json,'$.gallery_v1.method') FROM still_attrs").fetchone()
    if change == "deletion":
        assert row is None
    else:
        assert row[0] == ("reviewed" if change == "new_review" else None)
    assert result["tagged"] == result["labeled"] == 0
