"""Account-local edits and visibility through Harmony's visual channel API."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from server.ai.vision import VisionIntelligenceService
from test_source_clues import viewer
from test_spoken_search import _movie
from test_subscription_inventory import api


URL = "/api/user/visual-channels"
LISTS = (URL, "/api/user/ai/visual-channels", "/api/v1/ai/visual-channels")


def channels(c, path=URL, **kwargs):
    response = c.get(path, **kwargs)
    assert response.is_success and "no-store" in response.headers["cache-control"]
    return {row["id"]: row for row in response.json()["items"]}


def test_personal_channel_edits_preserve_identity_and_refresh_matches(api, monkeypatch):
    c, ctx = api
    ctx.vision._auto_backfill_kicked = True
    monkeypatch.setattr(ctx.vision, "text_embeddings", lambda *_: ("", []))
    other = viewer(c)
    with ctx.db.user_db() as db:
        unknown = db.execute(
            "INSERT INTO visual_channels(slug,name,prompt_text,created_at) VALUES ('custom-past','旧','未认领','t')"
        ).lastrowid
        legacy = db.execute(
            "INSERT INTO visual_channels(user_id,slug,name,prompt_text,created_at) "
            "VALUES (1,'legacy-vc-39','旧','原始','t')"
        ).lastrowid
    for n, title in ((801, "海边"), (802, "群山"), (803, "群山日出")):
        iid = _movie(ctx, n, title)
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id=?", (json.dumps([f"/assets/{n}.jpg"]), iid))
    mine = c.post(URL, json={"name": "同名", "prompt": "海边"}).json()
    theirs = c.post("/api/v1/ai/visual-channels", headers=other, json={"name": "同名", "prompt": "另一个人"}).json()
    cid = mine["id"]
    before = channels(c)[cid]
    assert before["count"] == 1
    patch = {"name": " 山景 ", "prompt_text": " 群山 "}
    for ref in (cid, mine["slug"]):
        assert c.put(f"{URL}/{ref}", headers=other, json=patch).status_code == 404
    for ref in (unknown, theirs["id"]):
        assert c.put(f"{URL}/{ref}", json=patch).status_code == 404
    for bad in ({}, {"name": " ", "prompt_text": "城市"}, {"hidden": True}, {**patch, "hidden": False}):
        assert c.put(f"{URL}/{cid}", json=bad).status_code in (400, 422)
    assert channels(c)[cid]["name"] == "同名"
    result = c.put(f"{URL}/{cid}", json=patch).json()
    assert result["ok"] and (result["id"], result["name"], result["prompt_text"]) == (cid, "山景", "群山")
    assert c.put(f"{URL}/{legacy}", json=patch).is_success
    for path in LISTS:
        saved = channels(c, path)
        assert saved[cid]["name"] == "山景"
        assert saved[cid]["prompt_text"] == saved[cid]["prompt"] == "群山"
        assert saved[cid]["count"] == 2
        assert saved[cid]["created_at"] == before["created_at"] and saved[cid]["slug"] == mine["slug"]
        assert saved[legacy]["slug"] == "legacy-vc-39" and saved[legacy]["name"] == "山景"
        assert unknown not in saved and theirs["id"] not in saved
        alt = channels(c, path, headers=other)
        assert cid not in alt and legacy not in alt and alt[theirs["id"]]["prompt"] == "另一个人"
    assert len(c.get(f"{URL}/{mine['slug']}/stills").json()["items"]) == 2
    assert c.get(f"{URL}/{cid}/stills", headers=other).status_code == 404
    assert c.delete(f"{URL}/{cid}").is_success
    assert c.put(f"{URL}/{cid}", json=patch).status_code == 404
    print("edited matches 1->2, ID/slug/creation time preserved, three account-scoped lists")


def test_personal_preset_visibility_survives_concurrent_updates_and_restart(api, monkeypatch):
    c, ctx = api
    ctx.vision._auto_backfill_kicked = True
    monkeypatch.setattr(ctx.vision, "text_embeddings", lambda *_: ("", []))
    other = viewer(c)
    before = channels(c)
    a, b = [i for i, row in before.items() if row["is_builtin"]][:2]
    assert a in channels(c, headers=other)
    assert c.put(f"{URL}/{a}", json={"name": "不能改全局", "prompt_text": "改写"}).status_code in (400, 422)
    for value in ("false", None, 1):
        assert c.put(f"{URL}/{a}", json={"hidden": value}).status_code in (400, 422)
    assert c.delete(f"{URL}/{a}").status_code == 400
    gate = Barrier(2)

    def hide(cid):
        gate.wait(timeout=10)
        return c.put(f"{URL}/{cid}", json={"hidden": True}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(hide, (a, b))) == [200, 200]
    assert c.put(f"{URL}/{a}", json={"hidden": True}).json()["hidden"] is True
    for path in LISTS:
        assert not {a, b} & channels(c, path).keys()
        assert {a, b} <= channels(c, path, headers=other).keys()
    managed = channels(c, params={"include_hidden": 1})
    assert managed.keys() == before.keys()
    assert managed[a]["hidden"] is managed[b]["hidden"] is True
    assert channels(c, params={"include_hidden": 1}, headers=other)[a]["hidden"] is False
    assert c.get(f"{URL}/{a}/stills").is_success
    fresh = VisionIntelligenceService(ctx.db, ctx.vision.palettes)
    assert not {a, b} & {r["id"] for r in fresh.list_visual_channels(user_id=1, with_previews=False)}
    assert c.put(f"{URL}/{a}", json={"hidden": False}).json()["hidden"] is False
    restored = channels(c)
    assert b not in restored and restored[a]["name"] == before[a]["name"]
    assert channels(c, params={"include_hidden": 1})[a]["hidden"] is False
    assert channels(c, headers=other)[b]["prompt"] == before[b]["prompt"]
    print("two concurrent hides persisted, one restored, second account unchanged")


def test_hiding_imported_template_does_not_resurface_its_duplicate(api, monkeypatch):
    c, ctx = api
    ctx.vision._auto_backfill_kicked = True
    monkeypatch.setattr(ctx.vision, "text_embeddings", lambda *_: ("", []))
    other = viewer(c)
    with ctx.db.user_db() as db:
        first, second = [
            db.execute("INSERT INTO visual_channels(user_id,slug,name,prompt_text,is_preset,created_at) "
                       "VALUES (1,?,'同一模板','同一规则',1,'t')", (slug,)).lastrowid
            for slug in ("legacy-vc-50", "legacy-vc-51")
        ]
    assert {first, second} & channels(c).keys() == {first}
    assert c.put(f"{URL}/{first}", headers=other, json={"hidden": True}).status_code == 404
    assert c.put(f"{URL}/{first}", json={"hidden": True}).is_success
    assert not {first, second} & channels(c).keys()
    assert {first, second} & channels(c, params={"include_hidden": 1}).keys() == {first}
    assert c.get(f"{URL}/{second}/stills").is_success
    assert c.put(f"{URL}/{first}", json={"hidden": False}).is_success
    assert {first, second} & channels(c).keys() == {first}


def test_ignored_write_never_reports_a_saved_channel(api):
    c, ctx = api
    ctx.vision._auto_backfill_kicked = True
    preset = next(iter(channels(c)))
    own = c.post(URL, json={"name": "旧名", "prompt_text": "海边"}).json()["id"]
    with ctx.db.user_db() as db:
        db.execute("CREATE TRIGGER skip_visibility BEFORE INSERT ON facet_hidden BEGIN SELECT RAISE(IGNORE); END")
        db.execute("CREATE TRIGGER skip_edit BEFORE UPDATE ON visual_channels BEGIN SELECT RAISE(IGNORE); END")
    assert c.put(f"{URL}/{preset}", json={"hidden": True}).status_code == 400
    assert c.put(f"{URL}/{own}", json={"name": "新名", "prompt_text": "群山"}).status_code == 400
    actual = channels(c)
    assert preset in actual and actual[own]["name"] == "旧名"
