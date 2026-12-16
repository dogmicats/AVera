"""A reader can turn one chapter around even when no other edition exists."""
from __future__ import annotations

import json
import threading
import time

import pytest

from server.ai import chapter_voice as voice, novel, story_shelf
from test_multi_user_rbac import _seed_two_libraries
from test_wave123_backend import client, login, viewer


FIRST = "还剩三天。雨停时他跨进值班室，把船票留在窗台上。她背对着他，听见玻璃窗打开又合上。"
MIDDLE = "我拿下灯的时候，他在楼梯口喊住我。他只说了半句，灯就落到了他的怀里。「刚才那句，再说一遍。」我没有松开灯绳。"
END = "最后一天，我拎着行李下楼。她把船票摊在掌心，问我有没有带相机。我翻开包给她看，里面只有一盒空白胶卷。"
NEW = "她弯腰摘灯的时候，我站在楼梯口，想让她多留一天。才开口，手上忽然一沉。灯已经到了我怀里。\n\n「刚才那句，再说一遍。」她说。灯绳横在我们之间，还拽在她手里。"


def page(i, text, pov):
    return dict(idx=i, chapter_idx=i, start_ms=i * 5000, end_ms=i * 5000 + 2900, title=f"第{i}场",
                pov=pov, kind="plot", narration=text, inline_dialogue=True)


def book():
    return [dict(page(1, FIRST, "third"), _reading="book", _novelized=True, _story_title="渡轮"),
            page(5, MIDDLE, "female"), page(7, END, "male")]


@pytest.fixture()
def reader(client, tmp_path, monkeypatch):
    admin = login(client, "admin")
    ids = _seed_two_libraries(tmp_path, client, admin)
    ctx = client.app.state.ctx
    raw = json.dumps(book(), ensure_ascii=False)
    with ctx.db.user_db() as conn:
        assert story_shelf.store(conn, "ALPHA-001", "ultimate", raw, "now", "")
    monkeypatch.setattr(ctx.llm, "is_configured", lambda *args: True)
    client.cookies.clear()
    return client, ctx, admin, f"/api/user/story/{ids['alpha_item_id']}", raw


def request(data, pov="male", write=True):
    return dict(position=2, pov=pov, style="ultimate", revision=data["active_revision"],
                voice_revision=data["voice_revision"], write=write)


def wait(c, url, admin, ticket):
    for _ in range(100):
        res = c.get(url + "/voice", params={"wait_for": ticket}, headers=admin).json()
        if not res.get("pending"):
            return res
        time.sleep(.01)
    pytest.fail("voice job did not finish")


def test_one_paid_chapter_no_other_book_and_reversible_exports(reader, monkeypatch):
    c, ctx, admin, url, raw = reader
    called = []

    def llm(**kw):
        called.append(kw)
        return {"text": json.dumps(dict(position=2, pov="male", narration=NEW))}

    monkeypatch.setattr(ctx.llm, "chat_complete", llm)
    read = url + "?read_only=1&voices=1"
    data = c.get(read, headers=admin).json()
    assert data["available_styles"] == ["ultimate"]
    assert "readings" not in data["pages"][1]
    assert data["pages"][1]["voice"] == {"position": 2, "origin": "female", "saved": [], "selected": "original"}
    assert c.post(url + "/voice", json=request(data, write=False), headers=admin).status_code == 404
    assert c.post(url + "/voice", json=request(data, "female"), headers=admin).status_code == 400
    assert not called
    post = c.post(url + "/voice", json=request(data), headers=admin).json()
    assert wait(c, url, admin, post["job_id"])["ok"]
    assert called[0]["task_type"] == "story_novel" and called[0]["user_id"] == 1
    source = json.loads(called[0]["user_prompt"])
    assert source["前章末尾"]["正文"] == FIRST and source["下章开头"]["正文"] == END
    assert source["本章原文"]["正文"] == MIDDLE
    updated = c.get(read, headers=admin).json()
    assert updated["voice_revision"] != data["voice_revision"]
    assert updated["active_revision"] == data["active_revision"] and not updated["previous_revision"]
    assert [p["narration"] for p in updated["pages"]] == [FIRST, NEW, END]
    assert [p["idx"] for p in updated["pages"]] == [1, 5, 7]
    for k in ("frames", "thumb", "title", "start_ms", "end_ms"):
        assert updated["pages"][1][k] == data["pages"][1][k]
    assert updated["pages"][1]["voice"]["selected"] == "male"
    assert c.get(url + "/export?voice_revision=" + data["voice_revision"], headers=admin).status_code == 409
    for fmt in ("html", "md", "txt"):
        export = c.get(url + f"/export?format={fmt}&voice_revision=" + updated["voice_revision"], headers=admin)
        assert export.is_success and NEW[:15] in export.text and MIDDLE[:15] not in export.text
    assert MIDDLE[:15] in c.get(url + "/export", headers=admin).text
    assert c.post(url + "/voice", json=request(data), headers=admin).status_code == 409
    monkeypatch.setattr(ctx.llm, "is_configured", lambda *a: False)
    assert c.post(url + "/voice", json=request(updated, "original", False), headers=admin).is_success
    again = c.get(read, headers=admin).json()
    assert again["pages"][1]["narration"] == MIDDLE and again["pages"][1]["voice"]["saved"] == ["male"]
    assert c.post(url + "/voice", json=request(again, write=False), headers=admin).json()["cached"]
    assert c.get(read, headers=admin).json()["pages"][1]["narration"] == NEW and len(called) == 1
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT pages_json FROM story_scripts").fetchall()[0][0] == raw

    guest = viewer(c, admin)
    view = c.get(read, headers=guest).json()
    assert view["pages"][1]["narration"] == MIDDLE and view["pages"][1]["voice"]["saved"] == []
    assert not wait(c, url, guest, post["job_id"])["ok"]
    ident = c.get("/api/v1/auth/me", headers=guest).json()
    uid = ident.get("id") or ident.get("user_id") or (ident.get("user") or {})["id"]
    assert c.patch(f"/api/v1/users/{uid}", json={"can_use_ai": False}, headers=admin).is_success
    assert c.post(url + "/voice", json=request(view), headers=guest).status_code == 403
    assert c.patch(f"/api/v1/users/{uid}", json={"allowed_library_ids": []}, headers=admin).is_success
    assert c.post(url + "/voice", json=request(view, "original"), headers=guest).status_code in (403, 404)
    assert len(called) == 1


def test_race_single_flight_and_late_response_cannot_attach_to_a_rewrite(reader, monkeypatch):
    c, ctx, admin, url, raw = reader
    data = c.get(url + "?read_only=1&voices=1", headers=admin).json()
    release, running = threading.Event(), threading.Event()
    calls = []

    def slow(**kw):
        calls.append(kw)
        running.set()
        release.wait(6)
        return {"text": json.dumps(dict(position=2, pov="male", narration=NEW))}

    monkeypatch.setattr(ctx.llm, "chat_complete", slow)
    post = c.post(url + "/voice", json=request(data), headers=admin).json()
    try:
        assert running.wait(2)
        assert c.post(url + "/voice", json=request(data), headers=admin).json()["job_id"] == post["job_id"]
        assert not c.post(url + "/voice", json=request(data, "third"), headers=admin).json()["ok"]
        assert c.get(url + "?read_only=1", headers=admin).json()["pages"][1]["narration"] == MIDDLE
        with ctx.db.user_db() as conn:
            changed = raw.replace("渡轮", "摆渡人")
            assert story_shelf.store(conn, "ALPHA-001", "ultimate", changed, "later", data["active_revision"])
    finally:
        release.set()
    assert not wait(c, url, admin, post["job_id"])["ok"] and len(calls) == 1
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM story_chapter_voices").fetchone()[0] == 0
    prior = c.get(url + "?previous=1&voices=1", headers=admin).json()
    assert not prior.get("voice_revision") and prior["pages"][1]["narration"] == MIDDLE


def test_actual_adjacent_view_first_last_and_immutable_middle():
    original = book()
    visible = [*original]
    visible[1] = page(5, NEW, "male")
    for n in range(1, 4):
        system, prompt = voice.prompts(original, visible, n, "female", "ultimate")
        assert "不得偷读" in system
        data = json.loads(prompt)
        assert data["本章原文"]["正文"] == original[n - 1]["narration"]
        if n == 1:
            assert data["前章末尾"] is None and data["下章开头"]["正文"] == NEW
        if n == 3:
            assert data["下章开头"] is None and data["前章末尾"]["正文"] == NEW


@pytest.mark.parametrize("bad", [
    {"unavailable": True}, {}, {"pages": []}, {"pov": "female"}, {"position": 5},
    {"narration": "我换了个说法。"}, {"narration": MIDDLE}, {"narration": END},
    {"narration": "倒计时归零了。" + NEW}, {"narration": "还剩六天。" + NEW},
    {"narration": NEW.replace("我", "他")}, {"narration": NEW + END},
])
def test_reject_unreliable_voice(bad):
    with pytest.raises(novel.IncompleteDraft):
        voice.checked({**dict(position=2, pov="male", narration=NEW), **bad} if bad else bad, str.strip, book(), book(), 2, "male")


def test_choices_follow_a_manuscript_after_swaps_and_expire_only_when_it_leaves_both_slots(reader):
    c, ctx, admin, url, raw = reader
    key, st = "ALPHA-001", "ultimate"
    a = voice.Reading(1, key, st, story_shelf.identity(raw))
    with ctx.db.user_db() as db:
        _, stamp = a.render(db, book())
        a.select(db, 2, stamp, "male", NEW)

    def save(edition, expected):
        with ctx.db.user_db() as conn:
            assert story_shelf.store(conn, key, st, edition, "now", expected)
        return story_shelf.identity(edition)

    def get():
        return c.get(url + "?read_only=1&voices=1", headers=admin).json()["pages"][1]
    revision = save(raw.replace("渡轮", "来信"), a.revision)
    assert get()["narration"] == MIDDLE and not get()["voice"]["saved"]
    with ctx.db.user_db() as db:
        assert story_shelf.swap(db, key, st, revision, a.revision)
    assert get()["narration"] == NEW
    revision = save(raw.replace("渡轮", "回声"), a.revision)
    save(raw.replace("渡轮", "最后一程"), revision)
    with ctx.db.user_db() as db:
        assert db.execute("SELECT COUNT(*) FROM story_chapter_voices").fetchone()[0] == 0


def test_failed_legend_does_not_erase_an_existing_voice_or_leak_model_errors(reader, monkeypatch):
    c, ctx, admin, url, raw = reader
    a = voice.Reading(1, "ALPHA-001", "ultimate", story_shelf.identity(raw))
    with ctx.db.user_db() as db:
        _, stamp = a.render(db, book())
        a.select(db, 2, stamp, "male", NEW)
    called = []

    def fail(**kwargs):
        called.append(True)
        raise RuntimeError("model-specific diagnostic")

    monkeypatch.setattr(ctx.llm, "chat_complete", fail)
    read = url + "?read_only=1&voices=1"
    before = c.get(read, headers=admin).json()
    response = c.post(url + "/voice", json=request(before, "third"), headers=admin).json()
    result = wait(c, url, admin, response["job_id"])
    assert not result["ok"] and "model-specific" not in str(result)
    assert c.get(read, headers=admin).json()["pages"] == before["pages"]
    assert len(called) == 1


# Both tellings preserve the same action, setting and quoted first person.
# Masking pronouns first used to reject both directions (>88% shared shingles).
HARBOR = (
    "我把那只没有写地址的信封按在车窗上，等他过来取。他的手抬到一半，车站的钟响了。"
    "站台尽头有人在清点还没有卖掉的报纸，一张一张地翻，风把最上面的一张吹到了轨道边。"
    "「我还能再等一班。」他在玻璃上敲了两下。我点点头，把手收回来，将信封折进车票里。"
    "门口的人拖着箱子挤了进来，列车员侧过身体给他让路。信封硌着手心，那点痛使我安心。"
)
THIRD = HARBOR.replace("我把", "她把").replace("我点点头", "她点点头").replace(
    "信封硌着手心，那点痛使我安心。", "她松开手，掌心已经印出了信封的棱。"
)


@pytest.mark.parametrize("old,source,target,new", [
    (HARBOR, "female", "third", THIRD),
    (THIRD, "third", "female", HARBOR),
    (THIRD.replace("她", "他"), "third", "male", HARBOR.replace("他", "她")),
])
def test_shared_events_and_dialogue_are_not_a_failed_viewpoint(old, source, target, new):
    pages = [page(5, old, source)]
    answer = dict(position=1, pov=target, narration=new)
    assert voice.checked(answer, str.strip, pages, pages, 1, target) == new


@pytest.mark.parametrize("same", [
    HARBOR, HARBOR.replace("。", "！ "), HARBOR.replace("我还能再等一班", "我还等得起"),
])
def test_changing_only_the_label_or_quoted_speech_is_not_a_new_narrator(same):
    pages = [page(5, HARBOR, "female")]
    with pytest.raises(novel.IncompleteDraft, match="旁白|叙述"):
        voice.checked(dict(position=1, pov="male", narration=same), str.strip, pages, pages, 1, "male")


def test_i_in_dialogue_is_not_a_first_person_narrator():
    p = [page(5, THIRD, "third")]
    with pytest.raises(novel.IncompleteDraft, match="人称"):
        voice.checked(dict(position=1, pov="male", narration=THIRD), str.strip, p, p, 1, "male")
