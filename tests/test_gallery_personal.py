"""Personal gallery controls: solo actor filters, local semantic text, affinity and privacy."""
import json
import time
from pathlib import Path

from server.ai import siglip_engine as siglip
from server.ai import still_index
from server.ai.gallery import library, personal, terms
from server.ai.gallery.match import Query
from test_subscription_inventory import api
from test_source_clues import viewer
from test_gallery_explorer import ROOT, action, cards, find_card, get, has, sample


def test_fresh_install_never_prewarms_a_missing_owner(isolated_app, monkeypatch):
    from server.app import _prewarm_gallery

    _, ctx = isolated_app
    assert not ctx.auth.has_any_user()
    seen = []
    monkeypatch.setattr(library, "visible", lambda _, principal: seen.append(principal))
    _prewarm_gallery(ctx)
    assert not seen


def test_startup_gallery_uses_only_an_existing_enabled_principal(api, monkeypatch):
    from server.app import _prewarm_gallery

    _, ctx = api
    seen = []
    monkeypatch.setattr(library, "visible", lambda _, principal: seen.append(principal))
    _prewarm_gallery(ctx)
    assert len(seen) == 1 and seen[0].role == "admin"
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET username='reader', role='viewer', allowed_library_ids_json='[]' WHERE id=1")
    _prewarm_gallery(ctx)
    assert len(seen) == 2 and (seen[1].username, seen[1].role) == ("reader", "viewer")
    assert seen[1].allowed_library_ids == []
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET is_disabled=1 WHERE id=1")
    _prewarm_gallery(ctx)
    assert len(seen) == 2


def actors(ctx, iid, names):
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET actors_json=? WHERE id=?",
                   (json.dumps(names, ensure_ascii=False), iid))


def test_vt10_solo_actor_keep_swap_multi_actor_and_conflict(api):
    c, ctx = api
    cases = [
        ("ACT-1", ["Alice"], ["office"], [["white-shirt", "ol"]]),
        ("ACT-2", ["Alice"], ["bedroom"], [["white-shirt", "ol"]]),
        ("ACT-3", ["Bob"], ["office"], [["white-shirt", "ol"]]),
        ("ACT-4", ["Alice", "Bob"], ["office"], [["white-shirt", "ol"]]),
    ]
    for name, names, labels, people in cases:
        iid, _ = sample(ctx, name, labels, people)
        actors(ctx, iid, names)

    # Keep the actor, swap the scene.
    office = get(c, q=has("white-shirt", "ol", "office", actor="Alice"))
    assert [p["number"] for p in office["photos"]] == ["ACT-1"]
    bedroom = get(c, q=has("white-shirt", "ol", "bedroom", actor="Alice"))
    assert [p["number"] for p in bedroom["photos"]] == ["ACT-2"]
    # Swap the actor, keep the outfit; the multi-actor film is never guessed.
    bob = get(c, q=has("white-shirt", "ol", "office", actor="Bob"))
    assert [p["number"] for p in bob["photos"]] == ["ACT-3"]
    without_alice = get(c, q=has("white-shirt", "ol", "office", exclude_actor="Alice"))
    assert {p["number"] for p in without_alice["photos"]} == {"ACT-3", "ACT-4"}
    multi = next(p for p in without_alice["photos"] if p["number"] == "ACT-4")
    assert multi["solo_actor"] == ""
    assert all(p["solo_actor"] in ("Alice", "Bob") for p in bob["photos"])
    # Actor-only browsing works and a saved actor channel can be reused.
    only_actor = get(c, q={"actor": "Alice"})
    assert {p["number"] for p in only_actor["photos"]} == {"ACT-1", "ACT-2"}
    saved = action(c, "save", name="Alice Office",
                   query=has("white-shirt", "ol", "office", actor="Alice"))
    card = find_card(get(c, "mine"), "Alice Office")
    assert card["id"] == saved["id"] and card["works"] == 1
    assert get(c, q=card["query"])["total"] == 1
    # Conflicting keep/exclude for the same actor is rejected explicitly.
    conflict = c.post(ROOT + "/manage", json=dict(
        op="save", name="bad", query=has("white-shirt", actor="Alice", exclude_actor="Alice")))
    assert conflict.status_code == 409
    rejected = c.post(ROOT + "/manage", json=dict(
        op="save", query={"groups": [["white-shirt"]], "actor": "http://evil"}))
    assert rejected.status_code == 409
    browsed = get(c, q={"actor": "Alice", "exclude_actor": "Alice"})
    assert browsed["total"] == 0 and "不能同时" in browsed["message"]


def test_vt11_local_semantic_out_of_preset_lifecycle(api, monkeypatch):
    c, ctx = api
    sample(ctx, "SEM-1", [], [["white-shirt"]], model=siglip.MODEL, vector=[1.0, 0.0])
    sample(ctx, "SEM-2", [], [["white-shirt"]], model=siglip.MODEL, vector=[.6, .8])
    sample(ctx, "SEM-3", [], [["white-shirt"]], model=siglip.MODEL, vector=[-1.0, 0.0])
    text = "流星划过屋顶的瞬间"
    assert terms.parse(text)[1]

    encoded = []

    def local_text(texts):
        encoded.append(list(texts))
        return [[1.0, 0.0] + [0.0] * 766]

    def boom(*args, **kwargs):
        raise AssertionError("local semantic search must not call an LLM or encode images")

    monkeypatch.setattr(ctx.vision.local_encoder, "encode_texts", local_text)
    monkeypatch.setattr(ctx.vision.local_encoder, "encode_image_bytes", boom)
    monkeypatch.setattr(ctx.vision.local_encoder, "encode_images_bytes", boom)
    monkeypatch.setattr(ctx.vision, "text_embeddings", boom)
    monkeypatch.setattr(ctx.vision, "embed_image_via_ml", boom)
    monkeypatch.setattr(ctx.vision, "_read_local_or_cached_still_bytes", boom)

    preview = get(c, q={"text": text})
    assert preview["total"] == 2
    assert [p["number"] for p in preview["photos"]] == ["SEM-1", "SEM-2"]
    assert "本地语义" in preview["message"]
    assert encoded and all(row == [text] for row in encoded)
    # SECRET-TITLE style honesty is kept: the film title never substitutes for a visual match.

    saved = action(c, "save", query={"text": text}, name="语义画面")
    assert find_card(get(c, "mine"), "语义画面")["works"] == 2
    action(c, "rename", card=saved["id"], name="夜空")
    card = find_card(get(c, "mine"), "夜空")
    assert card["id"] == saved["id"] and get(c, q=card["query"])["total"] == 2
    action(c, "delete", card=saved["id"])
    assert all(item["id"] != saved["id"] for item in cards(get(c, "mine")))
    assert all(row == [text] for row in encoded)


def test_vt11_absent_local_model_is_honest(api, monkeypatch):
    c, ctx = api
    sample(ctx, "TITLE-NEBULA", ["office"], [["white-shirt"]])
    empty = get(c, q={"text": "TITLE-NEBULA"})
    assert empty["total"] == 0 and not empty["photos"]
    assert empty["message"]

    sample(ctx, "SEM-ONLY", [], [["white-shirt"]], model=siglip.MODEL, vector=[1.0, 0.0])
    monkeypatch.setattr(ctx.vision.local_encoder, "encode_texts", lambda texts: [])
    result = get(c, q={"text": "TITLE-NEBULA"})
    assert result["total"] == 0 and not result["photos"]
    assert "无法从画面确认" in result["message"]


def affinity_fixture(ctx):
    sample(ctx, "AFF-A", ["office"], [["white-shirt", "glasses"]], i=0)
    sample(ctx, "AFF-B", ["office"], [["white-shirt", "heels"]], i=7)
    sample(ctx, "AFF-C", ["office"], [["white-shirt", "boots"]], i=7)


def test_personal_affinity_likes_toggles_and_clear(api, monkeypatch):
    c, ctx = api
    affinity_fixture(ctx)
    other = viewer(c)

    def order(who=None, **extra):
        data = get(c, q=has("white-shirt"), who=who, **extra)
        return [p["number"] for p in data["photos"]], data

    baseline, _ = order()
    assert baseline[0] in {"AFF-B", "AFF-C"} and baseline[-1] == "AFF-A"
    photo = next(p for p in get(c, q=has("white-shirt"))["photos"] if p["number"] == "AFF-A")
    action(c, "like", photo=photo["id"], value=True)
    liked, _ = order()
    assert liked[0] == "AFF-A"
    # Another account never receives the preference.
    foreign, _ = order(who=other)
    assert foreign[0] in {"AFF-B", "AFF-C"} and foreign[-1] == "AFF-A"

    action(c, "personalized", value=False)
    disabled, _ = order()
    assert disabled[-1] == "AFF-A"
    action(c, "personalized", value=True)
    assert order()[0][0] == "AFF-A"
    incognito, _ = order(incognito=True)
    assert incognito[-1] == "AFF-A"

    action(c, "save", name="Keep me", query=has("heels"))
    action(c, "reduce", term="boots", value=True)
    with ctx.db.user_db() as db:
        db.execute("UPDATE still_likes SET created_at='2000-01-01T00:00:00Z' WHERE user_id=1")
    action(c, "clear_preferences")
    with ctx.db.user_db() as db:
        state = personal.read(db, 1)
        assert state["cleared_at"] and not state["visits"] and not state["reduced"]
        # Even a stale visit row from before cleared_at cannot revive affinity.
        state["visits"]["my-old"] = {"query": Query.all_of("glasses").data(), "at": 1, "times": 5}
        personal._write(db, 1, state)
    assert find_card(get(c, "mine"), "Keep me")["works"] == 1
    assert not cards(get(c, "mine", who=other))
    after, data = order()
    assert after[-1] == "AFF-A"
    a_photo = next(p for p in data["photos"] if p["number"] == "AFF-A")
    assert a_photo["liked"]  # the favourite itself is preserved


def test_affinity_repeated_visits_but_not_accidental_ones(api, monkeypatch):
    c, ctx = api
    affinity_fixture(ctx)
    saved = action(c, "save", query=has("glasses"), name="Glasses")
    args = dict(query=has("glasses"), card=saved["id"])

    def order():
        return [p["number"] for p in get(c, q=has("white-shirt"))["photos"]]

    baseline = order()
    assert baseline[0] in {"AFF-B", "AFF-C"}
    action(c, "visit", event="accidental", **args)
    with ctx.db.user_db() as db:
        assert personal.read(db, 1)["visits"][saved["id"]]["times"] == 1
    single = order()
    assert single[0] in {"AFF-B", "AFF-C"} and single[-1] == "AFF-A"

    now = int(time.time())
    fake = type("Clock", (), {"time": staticmethod(lambda: now + 1801)})
    monkeypatch.setattr(personal, "time", fake)
    action(c, "visit", event="returning", **args)
    with ctx.db.user_db() as db:
        assert personal.read(db, 1)["visits"][saved["id"]]["times"] == 2
    repeated = order()
    assert repeated[0] == "AFF-A"


def test_reduce_ranking_explicit_search_and_account_isolation(api):
    c, ctx = api
    sample(ctx, "RED-D", ["office"], [["white-shirt"]], i=7)
    sample(ctx, "RED-E", ["bedroom"], [["white-shirt"]], i=0)
    sample(ctx, "RED-F", ["office"], [["white-shirt"]], i=0)
    assert get(c, q=has("white-shirt"))["photos"][0]["number"] == "RED-D"

    action(c, "reduce", term="office", value=True)
    general = get(c, q=has("white-shirt"))
    assert general["total"] == 3
    assert general["photos"][0]["number"] == "RED-E"
    assert any(row["id"] == "office" for row in general["reduced"])
    explicit = get(c, q=has("office"))
    assert explicit["total"] == 2 and explicit["photos"][0]["number"] == "RED-D"
    # Explicitly naming the reduced term in an any-of query skips its penalty.
    anyof = get(c, q={"groups": [["office", "bedroom"]]})
    assert anyof["photos"][0]["number"] == "RED-D"

    action(c, "save", name="Only mine", query=has("office"))
    other = viewer(c)
    foreign = get(c, q=has("white-shirt"), who=other)
    assert foreign["photos"][0]["number"] == "RED-D"
    assert all(card["name"] != "Only mine" for card in cards(get(c, "mine", who=other)))


def test_vt16_metadata_and_preference_actions_never_read_or_encode_images(api, monkeypatch):
    c, ctx = api
    sample(ctx, "META-1", ["office"], [["white-shirt", "glasses"]], i=0)
    sample(ctx, "META-2", ["bedroom"], [["white-shirt"]], i=1)
    photo = get(c, q=has("white-shirt"))["photos"][0]
    stills_dir = ctx.settings.assets_dir / "stills"
    opened = []
    real_open = Path.open

    def watch(path, *args, **kwargs):
        if path.parent == stills_dir:
            opened.append(path)
        return real_open(path, *args, **kwargs)

    def boom(*args, **kwargs):
        raise AssertionError("image read or encoder must not run for personal metadata")

    monkeypatch.setattr(Path, "open", watch)
    monkeypatch.setattr(ctx.vision.local_encoder, "encode_image_bytes", boom)
    monkeypatch.setattr(ctx.vision.local_encoder, "encode_images_bytes", boom)
    monkeypatch.setattr(ctx.vision.local_encoder, "encode_texts", boom)
    monkeypatch.setattr(ctx.vision, "embed_image_via_ml", boom)
    monkeypatch.setattr(ctx.vision, "_read_local_or_cached_still_bytes", boom)
    monkeypatch.setattr(still_index, "scores", boom)
    monkeypatch.setattr(still_index, "similar", boom)
    monkeypatch.setattr(library.Photo, "read", boom)

    saved = action(c, "save", query=has("white-shirt"), name="Meta")
    action(c, "rename", card=saved["id"], name="Meta renamed")
    action(c, "positive", term="white-shirt", photo=photo["id"])
    action(c, "negative", term="white-shirt", photo=photo["id"])
    action(c, "reset", term="white-shirt")
    for op, value in (("personalized", False), ("personalized", True),
                      ("paused", True), ("paused", False),
                      ("recent", False), ("recent", True)):
        action(c, op, value=value)
    action(c, "reduce", term="office", value=True)
    action(c, "reduce", term="office", value=False)
    assert opened == []
