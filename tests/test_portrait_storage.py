"""Exercise the real cache, admin gate, filesystem swap and restart against scratch assets."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import os
from types import SimpleNamespace
import tempfile

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from server.media import live_portrait as live
from server.media import portrait_storage as store
from server.db.connection import DatabaseManager
from test_actor_portrait_copy import clip
from test_scene_art import seed
from test_source_clues import viewer
from test_subscription_inventory import api, _source

URL = "/api/user/warmup/portrait-storage"


def file(ctx, aid):
    return live._destination(ctx.settings.assets_dir, aid)


def candidate(ctx, aid, data, **kw):
    target = file(ctx, aid)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".encode-", suffix=".webp", delete=False) as f:
        f.write(data)
        temp = Path(f.name)
    try:
        store.publish(ctx.db, temp, target, **kw)
    finally:
        temp.unlink(missing_ok=True)
    return target


def snapshot(c):
    res = c.get(URL)
    assert res.is_success, res.text
    assert "no-store" in res.headers["cache-control"]
    return res.json()


def test_capacity_has_no_count_cap_and_filters_before_pagination(api, tmp_path, monkeypatch):
    c, ctx = api
    iid, aid = seed(ctx, tmp_path)
    blob = clip(ctx, aid).read_bytes()
    _source(ctx, iid, "test", library="local")
    with ctx.db.catalog_db() as db:
        for index in range(1, 401):
            actor = db.execute("INSERT INTO actors(canonical_name,updated_at) VALUES(?,'today')",
                               (f"cast{index:04}",)).lastrowid
            db.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (iid, actor))
            if index < 400:
                file(ctx, actor).write_bytes(blob)
    before = snapshot(c)
    assert before["images"] == 400
    def encode(cmd, mode, **kwargs):
        if mode == "snap":
            return SimpleNamespace(stdout=b"synthetic-frame")
        Path(cmd[-1]).write_bytes(blob)

    monkeypatch.setattr(live, "local_actor_films", lambda *_, **kw: [(iid, Path("synthetic"), 600)])
    monkeypatch.setattr(live, "run_ffmpeg_guarded", encode)
    monkeypatch.setattr(live, "inspect_portrait_bytes", lambda *_, **kw: {"reject_reason": ""})
    monkeypatch.setattr(live, "_evaluate", lambda *_, **kw: (.4, "crop=300:400:0:0"))
    monkeypatch.setattr(live, "_clip_matches", lambda *args: True)
    result = live.generate_actor_live_portrait(
        ctx.db, ctx.settings.assets_dir, actor, ref_features=[object()], automatic=True, expected=0)
    assert result["ok"]
    assert snapshot(c)["images"] == 401
    assert all(file(ctx, i).is_file() for i in range(aid, actor + 1))
    # Ensure a second writer preserving a manual selection cannot trigger count eviction.
    candidate(ctx, actor, blob, manual=True)
    with pytest.raises(store.Conflict):
        candidate(ctx, actor, blob, quality=.7)
    again = DatabaseManager(ctx.settings.db_dir, ctx.settings.assets_dir / "backups")
    info = store.capacity(again, ctx.settings.assets_dir)
    assert info["images"] == 401 and not info["removed"]
    assert live.allowed_portrait_ids(again, list(range(1, 10001)), {"local"}) == set(range(aid, actor + 1))
    assert not live.allowed_portrait_ids(again, list(range(1, 10001)), {"other"})
    seen = set()
    for offset in range(0, 401, 120):
        page = c.get("/api/user/actors", params=dict(has_image=True, offset=offset, limit=120)).json()
        assert page["total"] == 401
        for row in page["items"]:
            assert row["id"] not in seen and row["avatar"] and row["live_portrait"]
            seen.add(row["id"])
    assert len(seen) == 401
    result = c.get(f"/api/v1/actors/{actor}").json()
    assert c.get(result["live_portrait"]).content == blob
    with Image.open(BytesIO(c.get(result["avatar"]).content)) as still:
        assert still.n_frames == 1 and still.size == (300, 400)
    assert all(file(ctx, i).is_file() for i in seen)


def test_admin_preview_binds_files_protection_budget_and_revision(api):
    c, ctx = api
    assert TestClient(c.app).get(URL).status_code in {401, 403}
    other = viewer(c)
    assert c.get(URL, headers=other).status_code == 403
    assert c.post(URL, headers=other, json={}).status_code == 403
    initial = snapshot(c)
    assert initial["used_bytes"] == initial["images"] == 0
    assert initial["limit_bytes"] == 200 * store.MIB
    a = candidate(ctx, 1, b"a"*690000)
    b = candidate(ctx, 2, b"b"*710000, manual=True)
    current = snapshot(c)
    assert current["protected_bytes"] == b.stat().st_size
    draft = dict(action="preview", limit_mib=1, revision=current["revision"])
    for value in (None, "1", .4, False, -1, 1048577):
        assert c.post(URL, json={**draft, "limit_mib": value}).status_code == 400
    assert c.post(URL, json={**draft, "revision": initial["revision"]}).status_code == 409
    plan = c.post(URL, json=draft).json()
    assert plan["permitted"] and plan["affected_count"] == 1 and plan["affected_bytes"] == 690000
    assert a.exists() and b.exists()
    assert c.post(URL, json={**draft, "action": "apply"}).status_code == 409
    apply = dict(action="apply", limit_mib=1, revision=plan["revision"])
    assert c.post(URL, json={**apply, "limit_mib": 2}).status_code == 409
    saved = c.post(URL, json=apply)
    assert saved.is_success and saved.json()["limit_bytes"] == store.MIB
    assert c.post(URL, json=apply).status_code == 409
    assert a.exists() and b.exists(), "settings must never remove a file"
    candidate(ctx, 3, b"c"*200000)
    assert not a.exists() and b.read_bytes() == b"b"*710000
    assert snapshot(c)["removed"] == 1
    assert store.deferred(ctx.db, ctx.settings.assets_dir) == {1}
    # Even with disk headroom, a protected actor and a new clip cannot both fit.
    with pytest.raises(store.NoSpace):
        candidate(ctx, 4, b"f"*350000)
    assert b.exists() and file(ctx, 3).exists()
    candidate(ctx, 2, b"d"*505000, manual=True)
    assert file(ctx, 3).exists(), "only the net change counts"
    fresh = snapshot(c)
    plan = c.post(URL, json=dict(action="preview", limit_mib=2, revision=fresh["revision"])).json()
    assert c.post(URL, json=dict(action="apply", limit_mib=2, revision=plan["revision"])).is_success
    assert not store.deferred(ctx.db, ctx.settings.assets_dir)



def test_saved_choice_changed_while_preview_open_is_preserved(api, monkeypatch):
    c, ctx = api
    folder = file(ctx, 10).parent
    a = candidate(ctx, 1, b"1"*850000, manual=True)
    b = candidate(ctx, 2, b"2"*850000)
    req = dict(limit_mib=1, action="preview", revision=snapshot(c)["revision"])
    plan = c.post(URL, json=req).json()
    ctx.discovery.protect_portrait(2)
    assert c.post(URL, json={**req, "action": "apply", "revision": plan["revision"]}).status_code == 409
    refusal = c.post(URL, json={**req, "revision": snapshot(c)["revision"]}).json()
    assert not refusal["permitted"]
    monkeypatch.setattr(store, "_space", lambda _: store.DISK_RESERVE - 1)
    assert snapshot(c)["status"] == "disk_low"
    with pytest.raises(store.NoSpace), store.encoding(folder):
        pytest.fail("an encode must not start without disk reserve")
    with pytest.raises(store.NoSpace):
        candidate(ctx, 2, b"3"*50000, manual=True)
    assert a.read_bytes() == b"1"*850000 and b.read_bytes() == b"2"*850000


def test_do_not_drop_the_old_portrait_if_replace_or_storage_transaction_fails(api, monkeypatch):
    c, ctx = api
    a = candidate(ctx, 1, b"a"*20000)
    b = candidate(ctx, 2, b"b"*20000)
    stamp = a.stat().st_mtime_ns
    monkeypatch.setattr(live, "LIVE_PORTRAIT_MAX_BYTES", 40000)
    replace = Path.replace
    def fail(f, dest):
        if dest == a and f.name.startswith(".encode-"):
            raise OSError("write interrupted")
        return replace(f, dest)
    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError):
        candidate(ctx, 1, b"m"*30000, manual=True, expected=stamp)
    assert a.read_bytes() == b"a"*20000 and b.read_bytes() == b"b"*20000
    assert not list(a.parent.glob(".*.webp"))
    assert not snapshot(c)["removed"]
    # Simulate an interrupted process just after installing, before the SQLite commit.
    monkeypatch.setattr(Path, "replace", replace)
    temp = a.parent / ".encode-abc12345.webp"
    temp.write_bytes(b"x"*10000)
    os.utime(temp, ns=(stamp+10_000_000, stamp+10_000_000))
    os.link(a, store._shadow(a, store._ident(a.stat()), temp.stat().st_mtime_ns))
    b.replace(store._shadow(b, store._ident(b.stat()), 0))
    temp.replace(a)
    store.recover(ctx.db, a.parent)
    assert a.read_bytes() == b"a"*20000 and b.read_bytes() == b"b"*20000
    assert not list(a.parent.glob(".*.webp"))


def test_priority_capacity_unknown_origin_and_manual_race(api, monkeypatch):
    c, ctx = api
    endangered = candidate(ctx, 1, b"1"*20000, quality=.2)
    high = candidate(ctx, 2, b"2"*20000, quality=.49)
    liked = candidate(ctx, 3, b"3"*20000, quality=.1)
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO actor_favorites(user_id,actor_key,created_at) VALUES(1,'3','now')")
    unknown = file(ctx, 5)
    unknown.write_bytes(b"m"*20000)
    foreign = unknown.parent / "my-picture.webp"
    foreign.write_bytes(b"p"*20000)
    monkeypatch.setattr(live, "LIVE_PORTRAIT_MAX_BYTES", 80000)
    candidate(ctx, 4, b"x"*20000, quality=.48)
    assert not endangered.exists() and high.exists() and liked.exists() and unknown.exists() and foreign.exists()
    assert store.deferred(ctx.db, ctx.settings.assets_dir) == {1}
    assert snapshot(c)["removed"] == 1 and snapshot(c)["missing"] == 0
    mark = high.stat().st_mtime_ns
    def publish(value):
        try:
            candidate(ctx, 2, value*15000, manual=True, expected=mark)
            return "ok"
        except store.Conflict:
            return "changed"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(publish, (b"M", b"N"))) == ["changed", "ok"]
    assert high.read_bytes() in {b"M"*15000, b"N"*15000}
    assert not list(high.parent.glob(".*.webp"))
    liked.unlink()
    assert snapshot(c)["missing"] == 1
    assert store.deferred(ctx.db, ctx.settings.assets_dir) == set()


def test_reclaim_avoids_foreign_links_and_non_numeric_names(api, tmp_path):
    _, ctx = api
    protected = tmp_path / "unrelated.webp"
    protected.write_bytes(b"m"*20000)
    output = file(ctx, 13)
    output.parent.mkdir(exist_ok=True)
    os.link(protected, output)
    with pytest.raises(store.Conflict):
        candidate(ctx, 13, b"t"*15000, manual=True)
    assert output.read_bytes() == protected.read_bytes()
    assert not live.enforce_live_portrait_budget(output.parent)



def test_old_protected_and_newer_choices_survive_rotation_and_deletion(api, monkeypatch):
    c, ctx = api
    a = candidate(ctx, 1, b"a"*20000, quality=.49)
    b = candidate(ctx, 3, b"b"*21000, manual=True)
    with pytest.raises(store.Conflict):
        candidate(ctx, 1, b"f"*22000, automatic=True, quality=.47)
    with pytest.raises(store.Conflict):
        candidate(ctx, 3, b"k"*22000, automatic=True, quality=.61)
    assert a.read_bytes() == b"a"*20000 and b.read_bytes() == b"b"*21000
    assert ctx.discovery.delete_live_portrait(3)["deleted"] is True
    assert not b.exists() and snapshot(c)["missing"] == snapshot(c)["removed"] == 0
    with pytest.raises(store.Conflict):
        candidate(ctx, 3, b"k"*22000, automatic=True)
    candidate(ctx, 3, b"c"*22000, manual=True)
    assert b.read_bytes() == b"c"*22000
    original = b.stat().st_mtime_ns
    with pytest.raises(store.Conflict):
        candidate(ctx, 3, b"t"*40000, manual=True, expected=original-1)
    assert b.stat().st_mtime_ns == original
    # Nested encodes reserve separate temporary space. Releasing one is enough.
    monkeypatch.setattr(store, "_space", lambda _: store.DISK_RESERVE + store.ENCODE_ROOM)
    with store.encoding(b.parent):
        with pytest.raises(store.NoSpace), store.encoding(b.parent):
            pytest.fail("reservation was stolen")
    with store.encoding(b.parent):
        pass


def test_legacy_no_record_must_not_be_evicted_on_first_budget_change(api, tmp_path):
    c, ctx = api
    anonymous = file(ctx, 81)
    anonymous.parent.mkdir(exist_ok=True)
    anonymous.write_bytes(b"s"*1100000)
    plan = c.post(URL, json=dict(action="preview", limit_mib=1, revision=snapshot(c)["revision"])).json()
    assert not plan["permitted"] and not plan["affected_count"]
    assert plan["protected_count"] == 1
    assert c.post(URL, json=dict(action="apply", limit_mib=1, revision=plan["revision"])).status_code == 409
    assert anonymous.read_bytes() == b"s"*1100000



def test_deleted_missing_outdated_short_and_not_yet_generated_are_distinct(api, monkeypatch):
    c, ctx = api
    manual = candidate(ctx, 1, b"p"*20000, manual=True)
    was = candidate(ctx, 2, b"c"*20000)
    old = candidate(ctx, 3, b"a"*20000)
    old.rename(old.with_name("actor_3_v2.webp"))
    broken = candidate(ctx, 4, b"b"*20000)
    broken.write_bytes(b"truncated")
    missing = candidate(ctx, 5, b"w"*20000)
    missing.unlink()
    assert ctx.discovery.delete_live_portrait(2)["deleted"] and not was.exists()
    current = snapshot(c)
    assert [current[k] for k in ("images", "deleted", "outdated", "damaged", "missing", "removed")] == [1,1,1,1,1,0]
    assert not live.get_live_portrait_path(ctx.settings.assets_dir, 4)
    assert current["used_bytes"] == 40000 + len(b"truncated")
    assert not file(ctx, 777).exists() and not store.deferred(ctx.db, ctx.settings.assets_dir)

    def unsupported(*_, **kw):
        raise OSError("not supported")

    monkeypatch.setattr(os, "link", unsupported)
    with pytest.raises(OSError):
        candidate(ctx, 1, b"x"*22000, manual=True)
    assert manual.read_bytes() == b"p"*20000
    assert not list(manual.parent.glob(".*.webp"))


def test_interrupted_explicit_removal_preserves_choice_and_queue(api, monkeypatch):
    c, ctx = api
    chosen = candidate(ctx, 85, b"m"*18000, manual=True)
    initial = snapshot(c)
    original_write = store._write

    def broken(conn, key, value):
        if key == store._ROTATION:
            raise OSError("lost drive")
        return original_write(conn, key, value)

    monkeypatch.setattr(store, "_write", broken)
    with pytest.raises(OSError):
        store.forget(ctx.db, chosen)
    assert chosen.read_bytes() == b"m"*18000
    assert snapshot(c)["revision"] == initial["revision"]
    assert not list(chosen.parent.glob(".previous-*.webp"))


def test_full_protected_budget_stops_scan_but_smaller_manual_replacement_can_fit(api, monkeypatch):
    c, ctx = api
    monkeypatch.setattr(live, "LIVE_PORTRAIT_MAX_BYTES", 20000)
    picked = candidate(ctx, 1, b"x"*20000, manual=True)
    assert snapshot(c)["status"] == "blocked"
    assert not store.preflight(ctx.db, ctx.settings.assets_dir)
    with pytest.raises(store.NoSpace):
        candidate(ctx, 2, b"b"*8000, automatic=True)
    assert picked.read_bytes() == b"x"*20000
    candidate(ctx, 1, b"y"*12000, manual=True)
    assert store.preflight(ctx.db, ctx.settings.assets_dir)
    assert picked.read_bytes() == b"y"*12000


def test_rotation_and_next_automatic_cycle_do_not_recreate_retired_or_deleted(api, monkeypatch, tmp_path):
    from server.providers.base import upsert_catalog_source
    from server.domains import discovery

    c, ctx = api
    iid, actor = seed(ctx, tmp_path)
    media = tmp_path / "limited.mp4"
    media.write_bytes(b"fixture")
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE actors SET gender='female' WHERE id=?", (actor,))
        upsert_catalog_source(db, item_id=iid, library_key="local", provider="local", file_path=str(media))
    monkeypatch.setattr(live, "LIVE_PORTRAIT_MAX_BYTES", 30000)
    candidate(ctx, actor, b"x"*20000)
    candidate(ctx, actor + 1, b"x"*22000)
    assert snapshot(c)["removed"] == 1
    requested, checked = [], []
    monkeypatch.setattr(ctx.discovery.warmup, "paused", lambda _: False)
    monkeypatch.setattr(ctx.discovery.warmup, "is_playing", lambda: False)
    monkeypatch.setattr(discovery, "local_actor_films",
                        lambda db, aid: checked.append(aid) or [(iid, media, 10)])
    monkeypatch.setattr(ctx.discovery.warmup, "enqueue",
                        lambda aid, **kw: requested.append(aid) or {"state": "pending", "auto": True})
    ctx.discovery._prewarm_live_portraits()
    assert actor not in checked and actor not in requested
    assert ctx.discovery.rotate_stale_live_portraits(background=True)["rotated"] == 0
    monkeypatch.setattr(live, "LIVE_PORTRAIT_MAX_BYTES", 90000)
    ctx.discovery._prewarm_live_portraits()
    assert requested == [actor]
    requested.clear()
    candidate(ctx, actor, b"z"*18000, manual=True)
    assert ctx.discovery.delete_live_portrait(actor)["deleted"]
    ctx.discovery._prewarm_live_portraits()
    assert not requested
    assert snapshot(c)["deleted"] == 1
