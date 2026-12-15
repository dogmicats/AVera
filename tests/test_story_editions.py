"""Story reader integration. Reading, comparing and exporting are never generation."""
import json

import pytest

from server.ai import story_shelf
from test_multi_user_rbac import _seed_two_libraries
from test_wave123_backend import client, login, viewer


def passage(ident, start, end, text):
    return dict(idx=ident, start_ms=start, end_ms=end, title=f"第{ident}场", narration=text, quote="请收好。")


def seed(ctx, key):
    current = [passage(1, 2000, 62000, "新稿的第一章"), passage(3, 64000, 77000, "新稿的第二章")]
    current[0].update(_novelized=True, _story_title="屋檐下", _reading="book")
    before = [passage(1, 2000, 62000, "原稿的第一章"), passage(3, 64000, 77000, "原稿的第二章")]
    short = [passage(5, 2200, 31000, "我在雨中。"), passage(6, 32000, 61000, "我等了很久。"),
             passage(7, 64000, 77000, "我终于等到了。")]
    rows = {
        "diary": short,
        "ultimate": current,
        "@prior/ultimate": before,
        "noir": [passage(1, 180000, 195000, "同号不同场")],
        "diary_male": [{**passage(1, 2000, 62000, "只有提要"), "_novelized": False}],
        "light_novel": [{"narration": "无时间依据"}],
    }
    with ctx.db.user_db() as db:
        db.executemany(
            "INSERT INTO story_scripts(canonical_key,style,pages_json,updated_at) VALUES (?,?,?,'then')",
            [(key, k, json.dumps(v, ensure_ascii=False)) for k, v in rows.items()],
        )


def test_readings_preserve_moment_no_generation_and_reversible_swap(client, tmp_path, monkeypatch):
    admin = login(client, "admin")
    ids = _seed_two_libraries(tmp_path, client, admin)
    url = f"/api/user/story/{ids['alpha_item_id']}"
    ctx = client.app.state.ctx
    seed(ctx, "ALPHA-001")
    monkeypatch.setattr(ctx.llm, "chat_complete", lambda **k: pytest.fail("reader invoked a model"))
    client.cookies.clear()
    assert client.get(url).status_code == 401
    results = client.get(url + "?read_only=1&alongside=1", headers=admin).json()
    assert results["reading"] == "book" and results["cached"] and results["can_swap"]
    assert set(results["available_styles"]) == {"ultimate", "light_novel", "diary_female", "noir"}
    assert "readings" not in client.get(url, headers=admin).json()["pages"][0]
    compared = {r["style"]: r for r in results["pages"][0]["readings"]}
    assert set(compared) == {"ultimate", "diary_female"}
    assert compared["ultimate"]["previous"]
    assert [p["number"] for p in compared["diary_female"]["passages"]] == [1, 2]
    assert client.get(url + "?read_only=1&style=diary_female", headers=admin).json()["pages"][0]["idx"] == 5
    assert not client.get(url + "?read_only=1&style=diary_male", headers=admin).json()["ok"]
    assert client.get(url + "?read_only=1&regen=1", headers=admin).status_code == 400
    assert client.get(url + "/export?style=diary_male", headers=admin).status_code == 404
    for fmt in ("html", "md", "txt"):
        orig = client.get(url + f"/export?format={fmt}&previous=1", headers=admin)
        assert orig.is_success and "原稿的第一章" in orig.text and "新稿的" not in orig.text
    prior = client.get(url + "?previous=1&alongside=1", headers=admin).json()
    assert prior["previous"] and prior["pages"][0]["narration"] == "原稿的第一章"
    body = {k: results[k] for k in ("style", "active_revision", "previous_revision")}
    restricted = viewer(client, admin)
    assert client.post(url + "/swap", json=body, headers=restricted).status_code == 403
    assert client.post(url + "/swap", json=body, headers=admin).is_success
    assert client.post(url + "/swap", json=body, headers=admin).status_code == 409
    assert client.get(url + "/export?revision=" + results["active_revision"], headers=admin).status_code == 404
    new = client.get(url, headers=admin).json()
    assert new["pages"][0]["narration"] == "原稿的第一章"
    assert new["active_revision"] == results["previous_revision"]
    assert new["previous_revision"] == results["active_revision"]


def test_cas_reject_stale_and_rollback_pair_on_write_failure(client, tmp_path):
    admin = login(client, "admin")
    _seed_two_libraries(tmp_path, client, admin)
    ctx = client.app.state.ctx
    key = "ALPHA-001"
    seed(ctx, key)
    def book():
        with ctx.db.user_db() as db:
            return {slot: row.revision for slot, row in story_shelf.editions(db, key).items()}
    old = book()
    data = json.dumps([passage(11, 2000, 4000, "新写的信")])
    with ctx.db.user_db() as db:
        assert not story_shelf.store(db, key, "ultimate", data, "now", "outdated")
    assert book() == old
    with ctx.db.user_db() as db:
        assert not story_shelf.store(db, key, "ultimate", "[]", "now", old["ultimate"])
    assert book() == old
    with pytest.raises(RuntimeError):
        with ctx.db.user_db() as db:
            assert story_shelf.store(db, key, "ultimate", data, "now", old["ultimate"])
            raise RuntimeError("simulate an interrupted write")
    assert book() == old
    with ctx.db.user_db() as db:
        assert story_shelf.store(db, key, "ultimate", data, "now", old["ultimate"])
    after = book()
    assert len(after) == len(old) and after["@prior/ultimate"] == old["ultimate"]
    assert after["ultimate"] == story_shelf.identity(data)
    with ctx.db.user_db() as db:
        assert not story_shelf.store(db, key, "ultimate", data, "tomorrow", old["ultimate"])


def test_failed_rewrite_with_model_preserves_both_editions(client, tmp_path, monkeypatch):
    admin = login(client, "admin")
    ids = _seed_two_libraries(tmp_path, client, admin)
    url = f"/api/user/story/{ids['alpha_item_id']}"
    ctx = client.app.state.ctx
    seed(ctx, "ALPHA-001")
    monkeypatch.setattr(ctx.llm, "is_configured", lambda *args: True)
    seen = []
    def incomplete(**kwargs):
        seen.append(kwargs)
        return {"text": '{"chapters":[]}'}
    monkeypatch.setattr(ctx.llm, "chat_complete", incomplete)
    monkeypatch.setattr(ctx.subtitles, "get_chapters", lambda _key: {"chapters": [
        {"idx": 1, "detail": "第一幕", "start_ms": 0, "end_ms": 5000},
        {"idx": 2, "detail": "第二幕", "start_ms": 5000, "end_ms": 9900},
    ]})
    old = client.get(url, headers=admin).json()
    assert not client.get(url + "?regen=1&revision=stale", headers=admin).json()["ok"] and not seen
    result = client.get(url + "?regen=1", headers=admin).json()
    assert len(seen) == 1 and result["rewrite_failed"] and "大纲" in result["warning"]
    assert result["active_revision"] == old["active_revision"]
    assert result["previous_revision"] == old["previous_revision"]
    assert client.get(url, headers=admin).json()["pages"] == old["pages"]
    assert len(seen) == 1


def test_offline_reopens_only_as_summary_and_never_prevents_first_real_book(client, tmp_path, monkeypatch):
    admin = login(client, "admin")
    _seed_two_libraries(tmp_path, client, admin)
    ctx = client.app.state.ctx
    svc = ctx.subtitles
    key = "ALPHA-001"
    mock_chapters = {"chapters": [{"idx": 1, "detail": "在路口等车", "start_ms": 100, "end_ms": 25000}]}
    monkeypatch.setattr(svc, "get_chapters", lambda k: mock_chapters)
    first = svc.get_or_generate_story(key, style="cinematic")
    assert not first["cached"] and not first["novelized"] and first["warning"]
    monkeypatch.setattr(svc, "get_chapters", lambda _: pytest.fail("should have reused the offline summary"))
    reread = svc.get_or_generate_story(key, style="cinematic")
    assert reread["cached"] and not reread["novelized"] and reread["pages"] == first["pages"]
    assert not svc.readable_novel_styles(key)
    assert not svc.read_story(key, style="light_novel")["ok"]
    with pytest.raises(ValueError):
        svc.export_story(key, style="cinematic")
    monkeypatch.setattr(svc, "get_chapters", lambda k: mock_chapters)
    monkeypatch.setattr(ctx.llm, "is_configured", lambda *_: True)
    responses = iter(({"chapters": [{"idx": 1, "pov": "third"}]}, {"pages": [{"idx": 1, "narration": "车开走了。"}]}))
    monkeypatch.setattr(svc, "_call_story_llm_json", lambda *a, **kw: next(responses))
    generated = svc.get_or_generate_story(key, style="light_novel")
    assert generated["novelized"] and not generated["cached"] and not generated["previous_revision"]
    assert svc.readable_novel_styles(key) == ["light_novel"]
