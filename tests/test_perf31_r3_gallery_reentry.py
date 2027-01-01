"""Synthetic, owner-scoped regression probes for gallery re-entry and contention."""
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import random
from threading import Event
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from server.ai.gallery import curation, explorer, library, match
from test_gallery_explorer import ROOT, action, get, has, sample
from test_subscription_inventory import api


def test_header_probe_does_not_invalidate_gallery_or_reuse_stale_versions(api, monkeypatch):
    client, ctx = api
    _, path = sample(ctx, "HEADER", ["office"], ext="png")
    probe = ctx.vision.probe_image_dims
    old_url = "https://example.invalid/cover.jpg?v=1"
    new_url = "https://example.invalid/cover.jpg?v=2"
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO still_attrs VALUES('_dims',?,?,'t')", (old_url, json.dumps({"w": 800, "h": 600})))
        db.execute("INSERT INTO img_dims VALUES('https://example.invalid/migrated',320,180,'t')")
    initial = get(client, q=has("office"))
    version = ctx.db.version("still_attrs")
    assert probe(old_url, allow_remote=False) == (800, 600)
    assert probe(new_url, allow_remote=False) is None
    assert probe("https://example.invalid/migrated", allow_remote=False) == (320, 180)
    assert probe(str(path), allow_remote=False) == (512, 312)
    before = path.stat()
    original = path.read_bytes()
    data = bytearray(original)
    data[16:24] = (712).to_bytes(4, "big") + (345).to_bytes(4, "big")
    path.write_bytes(data)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert probe(str(path), allow_remote=False) == (712, 345)
    monkeypatch.setattr("server.ai.vision.public_fetch", lambda *args, **kwargs: (206, {}, data))
    assert probe(new_url) == (712, 345)
    assert probe(new_url, allow_remote=False) == (712, 345)
    assert probe(old_url, allow_remote=False) == (800, 600)
    assert ctx.db.version("still_attrs") == version
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM still_attrs WHERE canonical_key='_dims'").fetchone()[0] == 1
    assert initial["total"] == 1


def test_gallery_control_and_unrelated_probe_do_not_rescan(api, monkeypatch):
    client, ctx = api
    _, path = sample(ctx, "PREF", ["office"])
    before = get(client, q=has("office"))
    calls = []
    live = library._load

    def load(*args):
        calls.append(1)
        return live(*args)

    monkeypatch.setattr(library, "_load", load)
    assert ctx.vision.probe_image_dims(str(path)) == (512, 312)
    action(client, "save", query=has("office"), name="Keep")
    action(client, "personalized", value=False)
    action(client, "mark", photo=before["photos"][0]["id"], term="glasses", value=True)
    changed = get(client, q=has("glasses"))
    assert changed["total"] == 1 and not changed["preferences"]["personalized"]
    assert not calls
    with ctx.db.user_db() as db:
        db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.gallery_v1.labels[0]','hotel') "
                   "WHERE canonical_key='PREF'")
    assert not get(client, q=has("office"))["total"]
    assert get(client, q=has("hotel"))["total"] == 1 and len(calls) == 1


def test_scene_only_scores_matching_photos(api, monkeypatch):
    client, ctx = api
    sample(ctx, "MATCH", ["office"])
    for n in range(3):
        sample(ctx, f"OTHER-{n}", ["hotel"], i=n+1)
    first = get(client, q=has("office"))["photos"][0]
    action(client, "like", photo=first["id"], value=True)
    calls = []
    live = explorer.Gallery._affinity_for

    def score(self, hit, *args):
        calls.append(hit.id)
        return live(self, hit, *args)

    monkeypatch.setattr(explorer.Gallery, "_affinity_for", score)
    assert get(client, q=has("office"))["total"] == 1
    assert calls == [first["id"]]


def test_interactive_build_wins_over_startup_and_waiters_share_it(api, monkeypatch):
    client, ctx = api
    sample(ctx, "FIRST", ["office"])
    user = ctx.auth.principal_for_user(1, auth_mode="cookie")
    calls, entered, release = [], Event(), Event()
    load = library._load

    def block(*args):
        calls.append(1)
        entered.set()
        assert release.wait(8)
        return load(*args)

    monkeypatch.setattr(library, "_load", block)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(library.visible, ctx, user)
        try:
            assert entered.wait(5)
            assert not library.prewarm(ctx, user)
            second = pool.submit(library.visible, ctx, user)
        finally:
            release.set()
        assert first.result() is second.result()
    assert not library.prewarm(ctx, user)
    assert get(client, q=has("office"))["total"] == 1
    assert calls == [1]


def test_prewarm_requires_current_access(api):
    _, ctx = api
    assert not library.prewarm(ctx, None)
    owner = ctx.auth.principal_for_user(1, auth_mode="cookie")
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET is_disabled=1 WHERE id=1")
    with pytest.raises(HTTPException) as exc:
        library.prewarm(ctx, owner)
    assert exc.value.status_code == 403


def test_first_gallery_reader_interrupts_background_pacing_and_reuses_build(api, monkeypatch):
    import threading

    _, ctx = api
    sample(ctx, "YIELD", ["office"])
    user = ctx.auth.principal_for_user(1, auth_mode="cookie")
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO still_attrs VALUES ('_dims',?,'{}','t')", [(str(i),) for i in range(101)])
    entered, release = Event(), Event()
    waits, scans = [], []
    rows = library._rows

    def repeated(*args, **kwargs):
        scans.append(1)
        return list(rows(*args, **kwargs)) * 384

    def wait(seconds):
        waits.append(seconds)
        entered.set()
        assert release.wait(5)
        return True

    event = SimpleNamespace(wait=wait, set=release.set, is_set=release.is_set)
    monkeypatch.setattr(library, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(library, "threading", SimpleNamespace(
        Event=lambda: event, current_thread=threading.current_thread, RLock=threading.RLock))
    monkeypatch.setattr(library, "_rows", repeated)
    with ThreadPoolExecutor(max_workers=2) as pool:
        boot = pool.submit(library.prewarm, ctx, user)
        assert entered.wait(5)
        reader = pool.submit(library.visible, ctx, user)
        assert boot.result(timeout=5)
        assert len(reader.result(timeout=5)) == 1
    assert waits == [.0002] and len(scans) == 1
    assert ctx.vision._gallery_prewarming is None
    assert library._paced(ctx.vision, scans) is scans


def test_queued_gallery_work_leaves_default_pool_available(api, monkeypatch):
    from anyio import to_thread

    client, _ = api
    entered, release = Event(), Event()
    active = []

    def block(*args):
        active.append(1)
        if len(active) == 2:
            entered.set()
        assert release.wait(8)
        return {}

    monkeypatch.setattr(explorer.Gallery, "browse", block)

    async def concurrent():
        shared = to_thread.current_default_thread_limiter()
        shared.total_tokens = 2
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app),
                                    headers=client.headers, base_url="http://testserver") as requests:
            tasks = [asyncio.create_task(requests.post(ROOT+"/browse", json={})) for _ in range(4)]
            try:
                assert await asyncio.to_thread(entered.wait, 4)
                status = await asyncio.wait_for(requests.get(ROOT+"/status"), timeout=2)
                assert status.status_code == 200 and len(active) == 2
            finally:
                release.set()
                replies = await asyncio.gather(*tasks)
            assert all(reply.status_code == 200 for reply in replies)

    asyncio.run(concurrent())


def test_rank_and_cover_prefix_equal_original_full_sorts():
    rng = random.Random(3108)
    for trial in range(120):
        hits = [match.Hit(str(i), rng.randrange(8),
                          match.Observation.checked([rng.choice(("office", "hotel", "cosplay", "effects"))], []),
                          rng.choice((.42, .65, .9))) for i in range(rng.randrange(1, 120))]
        photos = {h.id: SimpleNamespace(cover_digest=str(rng.randrange(15)), path=h.id) for h in hits}
        focus = rng.choice(hits).id if trial % 3 else ""
        affinity = {h.id: rng.choice((0, 0, -.3, .3)) for h in hits}
        visits, seen = [], Counter()
        for h in sorted(hits, key=lambda p: (p.id != focus, -affinity[p.id], -p.quality, p.id)):
            visits.append((seen[h.iid], h))
            seen[h.iid] += 1
        ordered = [h for _, h in sorted(visits, key=lambda entry: entry[0])]
        assert match.order(hits, focus=focus, affinity=affinity) == ordered
        picker = curation.Covers(photos)
        picker.seed = trial % 5 if trial % 2 else 0
        picker.view = "scene"
        picker.used.update(("7", "9", "2"))
        picker.works.update((4, 5, 5))
        rotate = bool(trial % 3 or picker.seed)
        diversify = rotate and len(hits) >= (4 if picker.seed else 12)
        words, cid = frozenset({rng.choice(("effects", "short-hair", "office", "suit"))}), "card"
        choices = []
        for rank, h in enumerate(ordered):
            identity = photos[h.id].cover_digest
            raw = picker.view + cid + h.id + (str(picker.seed) if picker.seed else "")
            tie = hashlib.blake2s(raw.encode(), digest_size=4).digest() if diversify else b""
            risk = curation.ambiguity(words, frozenset().union(*h.tags.bundles())) if rotate else 0
            key = (h.id != focus, identity in picker.used, risk, picker.works[h.iid],
                   -int(h.quality * 5) if diversify else 0, rank // 8 if diversify else rank, tie, rank)
            choices.append((key, h, identity))
        chosen, works, images = [], set(), set()
        for _, h, identity in sorted(choices):
            if h.iid in works or identity in images or (chosen and identity in picker.used):
                continue
            chosen.append(h)
            works.add(h.iid)
            images.add(identity)
            if len(chosen) == 3:
                break
        assert picker.select(ordered, cid, words, focus, rotate=rotate) == chosen


def test_selected_digest_overlap_is_bounded_and_preserves_order(api, monkeypatch):
    from threading import Barrier, Lock
    from test_gallery_explorer import _review_batch

    client, ctx = api
    _review_batch(ctx, monkeypatch, 6)
    original = get(client, q=has("office"), limit=4)
    live = library._sha
    barrier, lock = Barrier(2, timeout=5), Lock()
    active, peak, seen = 0, 0, []

    def checked(path, stamp):
        nonlocal active, peak
        with lock:
            seen.append(path.stem)
            active += 1
            peak = max(active, peak)
        try:
            barrier.wait()
            return live(path, stamp)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(library, "_sha", checked)
    assert get(client, q=has("office"), limit=4) == original
    assert peak == 2 and len(seen) == 4
    assert set(seen) == {p["number"] for p in original["photos"]}


def test_changed_after_queued_digest_is_never_disclosed(api, monkeypatch):
    from test_gallery_explorer import _review_batch

    client, ctx = api
    replaced = _review_batch(ctx, monkeypatch, 3)[0]
    live = library._sha
    before = replaced.stat()

    def checked(path, stamp):
        digest = live(path, stamp)
        if path == replaced:
            path.write_bytes(b"replaced")
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        return digest

    monkeypatch.setattr(library, "_sha", checked)
    result = client.post(ROOT+"/browse", json={"query": has("office")})
    assert result.status_code in (200, 409) and replaced.stem not in result.text
