"""A catalog entry is not evidence of availability, a queue item or a personal notification."""
from __future__ import annotations

import threading
import time

import pytest

from server.ingest import drama_catalog as source
from server.ingest.drama_tracker import DramaTracker
from test_source_clues import viewer
from test_subscription_inventory import api

BASE = "/api/v1/short-dramas/catalog"
UPDATES = "/api/v1/discovery/updates"
WATCH = "b" * 24


def send(c, route, *, status=200, headers=None, **payload):
    result = c.post(BASE + "/" + route, json=payload, headers=headers)
    assert result.status_code == status, result.text
    if status == 200:
        assert "no-store" in result.headers["cache-control"]
    return result.json()


def settled(c, headers=None):
    for _ in range(150):
        raw = c.get(BASE, headers=headers)
        assert raw.status_code == 200 and "no-store" in raw.headers["cache-control"]
        state = raw.json()
        if not state["checking"]:
            return state
        time.sleep(0.01)
    pytest.fail("short series refresh did not finish")


def age(ctx):
    # Drive the real due predicate, not a shortened production refresh timer.
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE drama_boards SET attempted_at=100")
        conn.execute("UPDATE drama_tracking SET attempted_at=100")


@pytest.fixture
def public(api, monkeypatch):
    c, ctx = api
    changes = {"numbers": [1, 3], "calls": [], "checks": [], "removed": False}

    def directory(proxy, name):
        changes["calls"].append(name)
        if name == changes.get("failed"):
            raise OSError("provider.example/secret")
        path = {"ai": "/duanju/1-a/", "recent": "/vod/detail/id/8.html",
                "net": "/vod/detail/id/8.html", "happ": "/vod/detail/id/8.html"}.get(name, "")
        key = {"ai": WATCH if not changes["removed"] else "a" * 24, "recent": "d" * 24,
               "net": "e" * 24, "happ": "f" * 24, "calendar": "2" * 24, "charts": "3" * 24}[name]
        return [dict(key=key, title="窗外", source=name, rank=1 if name == "charts" else 0, path=path,
                     reported=6 if path else 72, complete=False)]

    def episodes(proxy, item):
        changes["checks"].append(item["key"])
        if lock := changes.get("wait"):
            changes["entered"].set()
            assert lock.wait(timeout=6)
        if changes.get("fail_ep"):
            raise OSError("private details")
        return [dict(number=i, page_url=f"https://example.org/{i}/") for i in changes["numbers"]]

    monkeypatch.setattr(source, "fetch_board", directory)
    monkeypatch.setattr(source, "fetch_episodes", episodes)
    try:
        yield c, ctx, changes
    finally:
        if changes.get("wait"):
            changes["wait"].set()
        ctx.drama_tracker.close()


def test_fresh_zero_setup_real_selection_and_private_changes(public):
    c, ctx, world = public
    other = viewer(c)
    assert not settled(c)["items"]
    assert not c.get(UPDATES).json().get("drama_unread")
    assert ctx.drama_tracker.tick() == 0 and not world["calls"]
    send(c, "visit", headers=other, status=403)
    send(c, "visit")
    state = settled(c)
    assert len(state["items"]) == 6 and len(world["calls"]) == 6
    assert not world["checks"] and not state["unread"]
    assert not any(it["episodes"] for it in state["items"])
    assert not any(it["page_url"] for it in state["items"] if it["reference"])
    send(c, "visit")
    assert len(world["calls"]) == 6
    send(c, "follow", key="2" * 24, enabled=True, status=409)
    send(c, "episodes", key="9" * 24, status=409)
    send(c, "episodes", key=WATCH, headers=other, status=403)
    send(c, "setting", enabled=False, headers=other, status=403)
    send(c, "refresh", headers=other, status=403)
    send(c, "follow", key=WATCH, enabled=True)
    entry = settled(c)["items"][0]
    assert entry["following"] and [ep["number"] for ep in entry["episodes"]] == [1, 3]
    assert not entry["new_numbers"] and "缺第 2 集" in entry["status"]
    assert not settled(c, other)["items"][0]["episodes"]
    assert not settled(c, other)["items"][0]["following"]
    world["numbers"] = [1, 2, 3, 5]
    age(ctx)
    assert ctx.drama_tracker.tick() == 1
    state = settled(c)
    entry = state["items"][0]
    assert state["unread"] == 1 and entry["new_numbers"] == [2, 5]
    assert c.get(UPDATES).json()["drama_unread"] == 1
    assert not c.get(UPDATES, headers=other).json().get("drama_unread")
    send(c, "seen", key=WATCH, revision=entry["revision"], headers=other)
    assert settled(c)["unread"] == 1
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT count(*) FROM subscription_pool_items").fetchone()[0] == 0
    # An old in-flight acknowledgement must not consume the next episode.
    world["numbers"].append(6)
    age(ctx)
    ctx.drama_tracker.tick()
    snapshot = settled(c)
    assert snapshot["items"][0]["new_numbers"] == [2, 5, 6]
    assert send(c, "seen", key=WATCH, revision=entry["revision"])["unread"] == 1
    assert not send(c, "seen", key=WATCH, revision=snapshot["items"][0]["revision"])["unread"]
    assert not c.get(UPDATES).json().get("drama_unread")
    assert world["checks"] == [WATCH] * 3


def test_partial_outage_rollback_restart_and_rotated_off_chart(public):
    c, ctx, world = public
    send(c, "visit")
    before = settled(c)
    send(c, "follow", key=WATCH, enabled=True)
    old = settled(c)["items"][0]
    world.update(failed="ai", numbers=[1])
    age(ctx)
    send(c, "refresh")
    stale = settled(c)
    assert stale["boards"][0]["warning"] and "provider.example" not in str(stale)
    assert stale["boards"][0]["checked_at"] == before["boards"][0]["checked_at"]
    assert stale["items"][0]["warning"] and stale["items"][0]["episodes"] == old["episodes"]
    assert not stale["unread"] and not ctx.drama_tracker.tick()
    world.update(removed=True, failed=None, fail_ep=True)
    age(ctx)
    send(c, "refresh")
    state = settled(c)
    assert len(state["items"]) == 7 and state["items"][0]["following"]
    assert state["items"][0]["warning"] and "private details" not in str(state)
    ctx.drama_tracker.close()
    ctx.drama_tracker = DramaTracker(ctx.db, None)
    world.update(numbers=[1, 3, 4], fail_ep=False)
    age(ctx)
    assert ctx.drama_tracker.tick() == 1
    again = settled(c)
    assert again["items"][0]["new_numbers"] == [4]
    assert again["items"][0]["key"] == WATCH
    assert not send(c, "follow", key=WATCH, enabled=False)["unread"]
    assert len(settled(c)["items"]) == 6
    age(ctx)
    assert ctx.drama_tracker.tick() == 0


@pytest.mark.parametrize("cancel", ["unfollow", "pause"])
def test_dropped_in_flight_reply_and_no_restart_without_choice(public, cancel):
    c, ctx, world = public
    send(c, "visit")
    settled(c)
    send(c, "follow", key=WATCH, enabled=True)
    settled(c)
    world.update(wait=threading.Event(), entered=threading.Event(), numbers=[1, 2, 3, 4])
    age(ctx)
    ctx.drama_tracker.tick()
    assert world["entered"].wait(3)
    assert ctx.drama_tracker.tick() == 0
    if cancel == "pause":
        send(c, "setting", enabled=False)
        assert send(c, "visit")["active"] is False
        send(c, "episodes", key=WATCH, status=409)
    else:
        send(c, "follow", key=WATCH, enabled=False)
    world["wait"].set()
    assert ctx.drama_tracker.tick() == 0
    ctx.drama_tracker.close()
    item = settled(c)["items"][0]
    assert not item["new_numbers"]
    assert len(item["episodes"]) == (2 if cancel == "pause" else 0)
    assert len(world["checks"]) == 2 and len(world["calls"]) == 6


def test_viewer_follows_only_after_shared_board_exists_and_has_own_baseline(public):
    c, ctx, world = public
    other = viewer(c)
    send(c, "follow", key=WATCH, enabled=True, headers=other, status=409)
    send(c, "visit")
    settled(c)
    send(c, "follow", key=WATCH, enabled=True, headers=other)
    assert not world["checks"]
    assert ctx.drama_tracker.tick() == 1
    assert not settled(c, other)["unread"]
    assert not settled(c)["items"][0]["episodes"]
    world["numbers"] = [1, 3, 4]
    age(ctx)
    ctx.drama_tracker.tick()
    assert settled(c, other)["items"][0]["new_numbers"] == [4]
    assert not settled(c)["unread"]


def test_older_pages_are_bounded_revalidated_deduplicated_and_not_private(public, monkeypatch):
    c, ctx, world = public
    other = viewer(c)
    first = source.fetch_board
    second_key = "6" * 24
    pages = []

    def head(router, name):
        rows = first(router, name)
        return source.DirectoryPage(rows, 2 if name == "ai" else 0)

    def older(router, name, page):
        assert name == "ai"
        pages.append(page)
        item = first(router, name)[0]
        if world.get("failed_more"):
            raise OSError("bad result")
        return source.DirectoryPage([item, dict(item, key=second_key, title="星星")], page + 1)

    monkeypatch.setattr(source, "fetch_board", head)
    monkeypatch.setattr(source, "fetch_older", older)
    send(c, "visit")
    assert settled(c)["more"]
    send(c, "more", status=403, headers=other)
    assert not pages
    send(c, "more")
    state = settled(c, other)
    assert pages == [2] and len(state["items"]) == 7 and state["boards"][0]["count"] == 2
    assert state["more"]
    send(c, "follow", key=second_key, enabled=True)
    settled(c)
    assert not any(it["following"] for it in settled(c, other)["items"])
    send(c, "more")
    state = settled(c)
    assert len(state["items"]) == 7 and not state["more"] and "重复" in state["boards"][0]["warning"]
    assert pages == [2, 3]
    age(ctx)
    send(c, "visit")
    assert not settled(c)["more"] and len(settled(c)["items"]) == 7
    world.update(removed=True, failed_more=True)
    age(ctx)
    send(c, "visit")
    state = settled(c)
    assert state["more"] and state["items"][0]["following"] and state["items"][0]["key"] == second_key
    assert len(settled(c, other)["items"]) == 6
    send(c, "more")
    state = settled(c)
    assert state["more"] and "已保留" in state["boards"][0]["warning"]
    assert "稍后" in send(c, "more")["message"]
    assert pages == [2, 3, 2]


def test_explicit_check_handles_every_follow_across_bounded_batches_and_restart(public, monkeypatch):
    c, ctx, world = public
    first = source.fetch_board

    def head(router, name):
        row = first(router, name)[0]
        if name != "ai":
            return [row]
        return [dict(row, key=f"{n:024x}") for n in range(1, 8)]

    monkeypatch.setattr(source, "fetch_board", head)
    send(c, "visit")
    state = settled(c)
    keys = [item["key"] for item in state["items"] if item["source"] == "ai"]
    for key in keys:
        send(c, "follow", key=key, enabled=True)
    settled(c)
    world["checks"].clear()
    world["numbers"] = [1, 2, 3]
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE drama_tracking SET attempted_at=?", (int(time.time()) - 60,))
    assert "3 部" in send(c, "refresh")["message"]
    first_batch = settled(c)
    assert first_batch["unread"] == 4 and first_batch["pending"] == 3
    ctx.drama_tracker.close()
    ctx.drama_tracker = DramaTracker(ctx.db, None)
    assert ctx.drama_tracker.tick() == 3
    final = settled(c)
    assert final["unread"] == len(keys) and not final["pending"]
    assert sorted(world["checks"]) == sorted(keys)
    assert not ctx.drama_tracker.tick()


def test_asynchronous_more_keeps_distinct_source_cursors_and_skips_failure(public, monkeypatch):
    c, _, world = public
    first = source.fetch_board
    pages = []

    def head(router, name):
        return source.DirectoryPage(first(router, name), 2 if name in {"net", "happ", "ai"} else 0)

    def older(router, name, page):
        pages.append((name, page))
        if name == "ai":
            raise OSError("offline")
        row = first(router, name)[0]
        return source.DirectoryPage([dict(row, key=row["key"][1:] + str(page))], page + 1)

    monkeypatch.setattr(source, "fetch_board", head)
    monkeypatch.setattr(source, "fetch_older", older)
    send(c, "visit")
    initial = settled(c)
    same = [x for x in initial["items"] if x["source"] in ("net", "happ", "recent")]
    assert len({x["page_url"] for x in same}) == 3 and len({x["key"] for x in same}) == 3
    send(c, "follow", key=same[0]["key"], enabled=True)
    assert sum(x["following"] for x in settled(c)["items"]) == 1
    for _ in range(4):
        send(c, "more")
        state = settled(c)
    assert pages == [("ai", 2), ("happ", 2), ("net", 2), ("happ", 3)]
    assert state["more"] and not state["unread"]
    assert {x["source"]: x["count"] for x in state["boards"]} == {
        "ai": 1, "recent": 1, "net": 2, "happ": 3, "calendar": 1, "charts": 1}
    assert len(world["checks"]) == 1


def test_retired_provider_is_not_a_broken_directory_or_new_unread(public, monkeypatch):
    c, ctx, world = public
    other = viewer(c)
    send(c, "visit")
    settled(c)
    send(c, "follow", key=WATCH, enabled=True)
    settled(c)
    world.update(numbers=[1, 2, 3, 4])
    age(ctx)
    assert ctx.drama_tracker.tick() == 1
    original = settled(c)["items"][0]
    assert original["new_numbers"] == [2, 4]
    world["checks"].clear()
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE drama_boards SET next_page=2 WHERE source='ai'")
        conn.execute("UPDATE drama_tracking SET attempted_at=0")
    with monkeypatch.context() as m:
        m.setattr(source, "BOARDS", {k: v for k, v in source.BOARDS.items() if k != "ai"})
        state = settled(c)
        assert len(state["items"]) == 6 and len(settled(c, other)["items"]) == 5
        assert not state["more"] and not state["pending"]
        item = state["items"][0]
        assert item["disabled"] and "停用" in item["warning"] and item["following"]
        assert item["new_numbers"] == [2, 4] and item["revision"] == original["revision"]
        assert [ep["number"] for ep in item["episodes"]] == [1, 2, 3, 4]
        assert not item["page_url"] and not any(ep["page_url"] for ep in item["episodes"])
        assert set(item["same_title"]) == {"d" * 24, "e" * 24, "f" * 24}
        assert not ctx.drama_tracker.tick()
        send(c, "episodes", key=WATCH, status=409)
        send(c, "repair", key=WATCH, status=409)
        send(c, "retry", source="ai", status=409)
        send(c, "refresh")
        assert not settled(c)["pending"] and not world["checks"]
        assert c.get(UPDATES).json()["drama_unread"] == 1
    assert ctx.drama_tracker.tick() == 1
    again = settled(c)["items"][0]
    assert not again["disabled"] and again["following"] and again["page_url"] == original["page_url"]
    assert again["new_numbers"] == [2, 4] and world["checks"] == [WATCH]
    monkeypatch.setattr(source, "BOARDS", {k: v for k, v in source.BOARDS.items() if k != "ai"})
    send(c, "seen", key=WATCH, revision=again["revision"])
    assert not settled(c)["unread"]
    send(c, "follow", key=WATCH, enabled=False)
    assert not any(it["following"] for it in settled(c)["items"])


def test_directory_retry_is_local_explicit_and_bounded(public):
    c, ctx, world = public
    other = viewer(c)
    send(c, "retry", source="ai", status=409)
    send(c, "repair", key=WATCH, status=409)
    assert settled(c)["active"] is None and not world["calls"]
    world["failed"] = "ai"
    send(c, "visit")
    initial = settled(c)
    assert initial["supports_repair"] and len(initial["items"]) == 5
    assert initial["boards"][0]["retry"] == "board"
    assert initial["boards"][0]["issue"] == "目录暂不可用"
    world["calls"].clear()
    send(c, "retry", source="ai", headers=other, status=403)
    send(c, "retry", source="https://other.invalid", status=422)
    send(c, "retry", source="missing", status=409)
    send(c, "retry", source="charts")
    assert not world["calls"]
    world["failed"] = None
    send(c, "retry", source="ai")
    done = settled(c)
    assert len(done["items"]) == 6 and not done["boards"][0]["warning"]
    assert "重新读到" in done["boards"][0]["notice"]
    assert "秒后" in send(c, "retry", source="ai")["message"]
    assert world["calls"] == ["ai"] and not world["checks"]
    send(c, "setting", enabled=False)
    assert not settled(c)["boards"][0]["notice"]
    send(c, "retry", source="ai", status=409)
    send(c, "repair", key=WATCH, status=409)
    assert world["calls"] == ["ai"] and not world["checks"]


def test_retry_only_failing_page_does_not_reset_other_cursors(public, monkeypatch):
    c, ctx, world = public
    first = source.fetch_board
    calls = []

    def head(router, name):
        return source.DirectoryPage(first(router, name), 2 if name in {"ai", "net"} else 0)

    def older(router, name, page):
        calls.append((name, page))
        if len(calls) == 1:
            raise OSError
        row = first(router, name)[0]
        return source.DirectoryPage([dict(row, title="山上", key="c" * 24)], page + 1)

    monkeypatch.setattr(source, "fetch_board", head)
    monkeypatch.setattr(source, "fetch_older", older)
    send(c, "visit")
    settled(c)
    send(c, "more")
    state = settled(c)
    assert state["boards"][0]["retry"] == "more" and len(state["items"]) == 6
    assert state["boards"][0]["issue"] == "较早一页待补"
    send(c, "retry", source="ai")
    state = settled(c)
    assert not state["boards"][0]["warning"] and "补回" in state["boards"][0]["notice"]
    assert len(state["items"]) == 7 and calls == [("ai", 2), ("ai", 2)]
    send(c, "more")
    settled(c)
    assert calls[-1] == ("net", 2)


def test_repair_moves_only_verified_links_preserves_unread_and_survives_restart(public, monkeypatch):
    c, ctx, world = public
    other = viewer(c)
    board = source.fetch_board
    checks = []
    path = "/duanju/1-corrected/"

    def new_directory(router, name):
        original = board(router, name)
        return [dict(original[0], path=path)] if name == "ai" and world.get("moved") else original

    def episodes(router, item):
        checks.append(item["path"])
        return [dict(number=i, page_url=source.BOARDS["ai"].origin + item["path"] + str(i) + "/")
                for i in world["numbers"]]

    monkeypatch.setattr(source, "fetch_board", new_directory)
    monkeypatch.setattr(source, "fetch_episodes", episodes)
    send(c, "visit")
    settled(c)
    send(c, "follow", key=WATCH, enabled=True)
    settled(c)
    age(ctx)
    world.update(numbers=[1, 2, 3])
    assert ctx.drama_tracker.tick() == 1
    before = settled(c)["items"][0]
    assert before["new_numbers"] == [2]
    world["calls"].clear()
    world.update(moved=True)
    send(c, "repair", key=WATCH, headers=other, status=403)
    send(c, "repair", key="a" * 24, status=409)
    send(c, "repair", key="2" * 24, status=409)
    assert not world["calls"]
    send(c, "repair", key=WATCH)
    entry = settled(c)["items"][0]
    assert entry["page_url"].endswith(path) and entry["new_numbers"] == [2] and entry["following"]
    assert all(path in ep["page_url"] for ep in entry["episodes"])
    assert "更新 3 个" in entry["notice"] and checks[-1] == path and world["calls"] == ["ai"]
    assert not settled(c, other)["items"][0]["notice"]
    assert "秒后" in send(c, "repair", key=WATCH)["message"]
    assert world["calls"] == ["ai"]
    ctx.drama_tracker.close()
    ctx.drama_tracker = DramaTracker(ctx.db, None)
    assert settled(c)["items"][0]["page_url"].endswith(path)
    age(ctx)
    ctx.drama_tracker.tick()
    assert settled(c)["items"][0]["new_numbers"] == [2] and checks[-1] == path
    send(c, "repair", key=WATCH)
    after = settled(c)["items"][0]
    assert "链接未变" in after["notice"] and after["new_numbers"] == [2]


def test_cancel_or_pause_during_relink_discards_late_response(public, monkeypatch):
    c, ctx, world = public
    send(c, "visit")
    settled(c)
    send(c, "follow", key=WATCH, enabled=True)
    before = settled(c)["items"][0]
    entered, release = threading.Event(), threading.Event()
    original = source.fetch_board

    def slow(router, name):
        entered.set()
        assert release.wait(timeout=6)
        return original(router, name)

    monkeypatch.setattr(source, "fetch_board", slow)
    world["checks"].clear()
    try:
        send(c, "repair", key=WATCH)
        assert entered.wait(timeout=2)
        assert "正在" in send(c, "repair", key=WATCH)["message"]
        send(c, "setting", enabled=False)
    finally:
        release.set()
    ctx.drama_tracker.close()
    after = settled(c)["items"][0]
    assert not world["checks"]
    assert not after["notice"] and not after["checking"]
    assert after["episodes"] == before["episodes"] and after["revision"] == before["revision"]
