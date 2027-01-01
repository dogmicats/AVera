"""Exercise the three concurrent requests mounted alongside the compact radar."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest

from server.ingest import work_cards
from test_subscription_inventory import api
from test_work_library import second


def _seed(ctx, uid, key):
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,created_at,updated_at) "
                     "VALUES(?,?,'actor_radar','pending','2026-01-01','2026-01-01')", (uid, key))


def _listen(ctx, monkeypatch, followers):
    # Block a known number of callers at the ticket, without timing sleeps.
    (flight,) = ctx.pool._work_index_flights.values()
    wait = flight[1].wait
    joined = Barrier(followers + 1, timeout=8)

    def enter(seconds):
        joined.wait()
        return wait(seconds)

    monkeypatch.setattr(flight[1], "wait", enter)
    return joined


def test_radar_auxiliary_calls_build_once_and_match_separate_responses(api, monkeypatch):
    client, ctx = api
    _seed(ctx, 1, "DOC-111")
    paths = ("/api/v1/pool/channels", "/api/v1/pool/summary", "/api/v1/pool/intake?offset=0&limit=20")

    def read(path):
        return client.get(path).raise_for_status().content

    expected = [read(path) for path in paths]
    ctx.pool._work_index_cache.clear()
    original = work_cards.WorkIndex
    calls, marks = [], []
    entered, release = Event(), Event()

    def build(*args, **kwargs):
        calls.append(args[1])
        entered.set()
        assert release.wait(8)
        return original(*args, **kwargs)

    monkeypatch.setattr(work_cards, "WorkIndex", build)
    monkeypatch.setattr(work_cards, "mark", lambda slot, *args: marks.append(slot))
    with ThreadPoolExecutor(3) as executor:
        requests = [executor.submit(read, paths[0])]
        try:
            assert entered.wait(8)
            joined = _listen(ctx, monkeypatch, 2)
            requests.extend(executor.submit(read, path) for path in paths[1:])
            joined.wait()
        finally:
            release.set()
        assert [f.result(timeout=8) for f in requests] == expected
    assert calls == [1] and not ctx.pool._work_index_flights
    assert sorted(marks) == [4, 4, 5, 6, 6]


def test_old_reader_cannot_replace_fresh_counts_or_mix_accounts(api, monkeypatch):
    client, ctx = api
    second(client)
    _seed(ctx, 1, "DOC-111")
    _seed(ctx, 2, "DOC-222")
    entered, release = Event(), Event()
    calls, original = [], work_cards.WorkIndex

    def build(*args, **kwargs):
        view = original(*args, **kwargs)
        calls.append(args[1])
        if len(calls) == 1:
            entered.set()
            assert release.wait(8)
        return view

    def read(uid):
        with work_cards.indexed_read(ctx.pool, uid) as (conn, view):
            assert conn.in_transaction
            return view

    monkeypatch.setattr(work_cards, "WorkIndex", build)
    with ThreadPoolExecutor(2) as executor:
        old = executor.submit(read, 1)
        try:
            assert entered.wait(8)
            joined = _listen(ctx, monkeypatch, 1)
            waiting = executor.submit(read, 1)
            joined.wait()
            with ctx.db.user_db() as conn:
                conn.execute("UPDATE subscription_pool_items SET decision='wanted' WHERE user_id=1")
                conn.execute("UPDATE users SET allowed_library_ids_json='[]',role='viewer' WHERE id=1")
            assert set(read(2).groups) == {"DOC-222"}
            new = read(1)
            assert set(new.groups) == {"DOC-111"} and new.summary()["wanted"] == 1
            new.groups.clear()
            new.counts.clear()
        finally:
            release.set()
        assert old.result(timeout=8).summary()["wanted"] == 0
        assert waiting.result(timeout=8).summary()["wanted"] == 1
    assert read(1).summary()["wanted"] == 1
    assert calls == [1, 2, 1] and not ctx.pool._work_index_flights


def test_failed_leader_wakes_waiter_and_writes_never_publish(api, monkeypatch):
    _, ctx = api
    _seed(ctx, 1, "DOC-111")
    entered, release = Event(), Event()
    original = work_cards.WorkIndex
    calls = []

    def fail_once(*args, **kwargs):
        calls.append(args[1])
        if len(calls) == 1:
            entered.set()
            assert release.wait(8)
            raise RuntimeError("index failed")
        return original(*args, **kwargs)

    def read():
        with work_cards.indexed_read(ctx.pool, 1) as (_, view):
            assert not ctx.pool._work_index_flights
            return set(view.groups)

    monkeypatch.setattr(work_cards, "WorkIndex", fail_once)
    with ThreadPoolExecutor(2) as executor:
        first = executor.submit(read)
        try:
            assert entered.wait(8)
            joined = _listen(ctx, monkeypatch, 1)
            second_read = executor.submit(read)
            joined.wait()
            with ctx.db.user_db() as c:
                c.execute("BEGIN IMMEDIATE")
                c.execute("DELETE FROM subscription_pool_items WHERE user_id=1")
                assert not work_cards.index(ctx.pool, c, 1).groups
                c.rollback()
                assert not ctx.pool._work_index_cache
        finally:
            release.set()
        with pytest.raises(RuntimeError, match="index failed"):
            first.result(timeout=8)
        assert second_read.result(timeout=8) == {"DOC-111"}
    assert read() == {"DOC-111"} and calls == [1, 1, 1]
    with ctx.db.user_db() as conn:
        assert not work_cards.index(ctx.pool, conn, 1, only="absent").groups
    assert read() == {"DOC-111"}


def test_stalled_adapter_does_not_pin_a_reader_or_overwrite_a_later_build(api, monkeypatch):
    _, ctx = api
    _seed(ctx, 1, "DOC-111")
    entered, release = Event(), Event()
    original = work_cards.WorkIndex
    builds = []

    def stall(*args, **kwargs):
        built = original(*args, **kwargs)
        builds.append(built)
        if len(builds) == 1:
            entered.set()
            assert release.wait(8)
        return built

    def read():
        with work_cards.indexed_read(ctx.pool, 1) as (_, view):
            return view.summary()

    monkeypatch.setattr(work_cards, "WorkIndex", stall)
    with ThreadPoolExecutor(1) as executor:
        first = executor.submit(read)
        try:
            assert entered.wait(8)
            (ticket,) = ctx.pool._work_index_flights.values()
            monkeypatch.setattr(ticket[1], "wait", lambda seconds: False)
            fallback = read()
        finally:
            release.set()
        assert first.result(timeout=8) == fallback
    assert len(builds) == 2 and ctx.pool._work_index_cache[1][2] is builds[1]
    assert not ctx.pool._work_index_flights
