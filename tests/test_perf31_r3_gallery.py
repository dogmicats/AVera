"""Cold gallery regressions with isolated SQLite databases and generated images."""
import hashlib
import json
import os
import shutil
import struct

from server.ai.gallery import library, manifest
from test_gallery_explorer import _review_batch, get, has, sample
from test_source_clues import viewer
from test_subscription_inventory import api


def prebuild(ctx):
    target = ctx.db.db_dir.parent / "private"
    count = manifest.build(ctx.db.db_dir, ctx.settings.assets_dir, target)
    data = (target / manifest.NAME).read_bytes()
    assert len(data) == 32 + count * manifest._ENTRY
    assert os.fsencode(ctx.settings.assets_dir) not in data
    assert not (ctx.settings.assets_dir / manifest.NAME).exists()
    shutil.copyfile(target / manifest.NAME, ctx.db.db_dir / manifest.NAME)
    return count


def track(monkeypatch):
    calls = []
    exact = library._picture

    def checked(root, raw, clouds, folders):
        calls.append(raw)
        return exact(root, raw, clouds, folders)

    monkeypatch.setattr(library, "_picture", checked)
    return calls


def populate(ctx, monkeypatch, count):
    source, = _review_batch(ctx, monkeypatch, 1)
    paths = [source]
    for i in range(1, count):
        path = source.with_name(f"tile-{i}.webp")
        os.link(source, path)
        paths.append(path)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET extrafanart_json=? WHERE canonical_key='REVIEW-0'",
                   (json.dumps(list(map(str, paths))),))
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO still_attrs(canonical_key,still_ref,attrs_json,updated_at) "
                       "SELECT canonical_key,?,attrs_json,updated_at FROM still_attrs WHERE still_ref=?",
                       ((str(path), str(source)) for path in paths[1:]))
    return paths


def test_prebuilt_cold_gallery_preserves_every_id_and_order_without_full_location_scan(api, monkeypatch):
    client, ctx = api
    count = 512
    paths = populate(ctx, monkeypatch, count)
    assert prebuild(ctx) == count
    calls = track(monkeypatch)
    first = get(client, q=has("glasses"), limit=7)
    assert first["total"] == count and len(first["photos"]) == 7
    indexed = ctx.vision._picture_observations[2]
    assert not calls
    assert client.get(first["photos"][0]["url"]).status_code == 200
    def unexpected_decode(*_):
        raise AssertionError("unrelated catalog update must not re-parse every image")

    monkeypatch.setattr(library.still_index, "usable", unexpected_decode)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET updated_at='changed' WHERE canonical_key='REVIEW-0'")
    assert get(client, q=has("glasses"), limit=7)["photos"] == first["photos"]
    assert not calls
    assert [p.original for p in indexed.values()] == sorted(map(str, paths))
    assert list(indexed) == [
        hashlib.sha256(json.dumps([1, "REVIEW-0", str(path), library._stamp(path.stat())]).encode()).hexdigest()[:32]
        for path in sorted(paths, key=str)
    ]


def test_corrupt_or_absent_hints_rebuild_automatically_and_reopen(api, monkeypatch):
    client, ctx = api
    paths = _review_batch(ctx, monkeypatch, 4)
    filename = ctx.db.db_dir / manifest.NAME
    filename.write_bytes(b"incomplete")
    calls = track(monkeypatch)
    original = get(client, q=has("office"))
    assert set(calls) == set(map(str, paths))
    assert len(filename.read_bytes()) == 32 + len(paths) * manifest._ENTRY
    calls.clear()
    del ctx.db._gallery_locations
    library.invalidate_cache(ctx)
    assert get(client, q=has("office"))["photos"] == original["photos"]
    assert not calls


def test_in_place_overwrite_during_downtime_cannot_serve_old_result(api, monkeypatch):
    client, ctx = api
    path, = _review_batch(ctx, monkeypatch, 1)
    assert prebuild(ctx) == 1
    stat = path.stat()
    old = path.read_bytes()
    parent = path.parent.stat()
    original_stamp = library._stamp
    generation = [int(library.time.time() * 1_000_000_000)]
    monkeypatch.setattr(library, "_stamp", lambda info: (*original_stamp(info)[:4], generation[0]))
    path.write_bytes(b"!" * len(old))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert path.parent.stat().st_mtime_ns == parent.st_mtime_ns
    assert get(client, q=has("glasses"))["total"] == 0
    generation[0] += 1
    path.write_bytes(old)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    library.invalidate_cache(ctx)
    assert get(client, q=has("glasses"))["total"] == 1


def test_private_hints_do_not_restore_revoked_or_removed_members(api, monkeypatch):
    client, ctx = api
    _review_batch(ctx, monkeypatch, 2)
    assert prebuild(ctx) == 2
    other = viewer(client)
    original = get(client, q=has("office"), who=other)
    url = original["photos"][0]["url"]
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
    assert get(client, q=has("office"), who=other)["total"] == 0
    assert client.get(url, headers=other).status_code == 404
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET extrafanart_json='[]' WHERE canonical_key='REVIEW-1'")
    assert get(client, q=has("office"))["total"] == 1


def test_directory_event_invalidates_only_overwritten_file_and_webp_alias(tmp_path, monkeypatch):
    changes = manifest._Changes()
    changes.watches[2] = tmp_path
    changes.fd = 99
    entries = {manifest._key(tmp_path / name): b"x" for name in ("a.webp", "a.jpg", "b.webp")}
    events = [struct.pack("iIII", 2, 8, 0, 8) + b"a.webp\0\0"]

    def read(fd, size):
        if events:
            return events.pop()
        raise BlockingIOError

    monkeypatch.setattr(os, "read", read)
    assert changes.drain(entries)
    assert set(entries) == {manifest._key(tmp_path / "b.webp")}


def test_bad_or_ambiguous_proof_still_requires_live_resolver(api, monkeypatch):
    client, ctx = api
    _, path = sample(ctx, "LEGACY", ["office"])
    assert prebuild(ctx) == 1
    calls = track(monkeypatch)
    assert get(client, q=has("office"))["total"] == 1
    assert calls == [str(path)]


def test_summary_hint_does_not_authorize_live_check(api, monkeypatch):
    _, ctx = api
    path, = _review_batch(ctx, monkeypatch, 1)
    assert prebuild(ctx) == 1
    with ctx.db.user_db() as db:
        raw, when = db.execute("SELECT attrs_json,updated_at FROM still_attrs").fetchone()
    data = json.loads(raw)
    proof = library.still_proof(str(path), data)
    review = library.count_review(data, when)
    calls = track(monkeypatch)
    monkeypatch.setattr(manifest._Changes, "add", lambda self, parent: True)
    checks = library.StillChecks(ctx.db)
    assert checks.current_review(proof, review, summary=True)
    assert not calls
    path.write_bytes(b"new content")
    assert not checks.valid(proof)
    assert calls == [str(path)]


def test_prebuild_handles_private_album_without_granting_access(api, monkeypatch):
    client, ctx = api
    _, path = sample(ctx, "PERSONAL", indexed=False)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET extrafanart_json='[]' WHERE canonical_key='PERSONAL'")
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO personal_works(user_id,canonical_key,fields_json,first_origin,created_at,updated_at)"
                   " VALUES (1,'PERSONAL',?,'fixture','t','t')", (json.dumps({"stills": [str(path)]}),))
    assert prebuild(ctx) == 1
    calls = track(monkeypatch)
    original = get(client, q=has(library.ALL_PICTURES))
    assert original["total"] == 1 and not calls
    other = viewer(client)
    assert get(client, q=has(library.ALL_PICTURES), who=other)["total"] == 0
    assert client.get(original["photos"][0]["url"], headers=other).status_code == 404


def test_negative_prebuild_uses_only_stable_watched_dirs_and_restores_webp(api, monkeypatch):
    client, ctx = api
    _, original = sample(ctx, "RESTORABLE", indexed=False, ext="jpg")
    data = original.read_bytes()
    original.unlink()
    monkeypatch.setattr(manifest._Changes, "add", lambda self, parent: True)
    assert prebuild(ctx) == 1
    calls = track(monkeypatch)
    assert get(client, q=has(library.ALL_PICTURES))["total"] == 0
    assert not calls
    root = ctx.settings.assets_dir
    cache = ctx.db._gallery_locations
    monkeypatch.setattr(manifest._Changes, "add", lambda self, parent: False)
    assert manifest.Batch(cache, []).hint(str(original)) is None
    monkeypatch.setattr(manifest._Changes, "add", lambda self, parent: True)
    original.with_suffix(".webp").write_bytes(data)
    # Force new directory generation on file systems with coarse timestamps.
    os.utime(original.parent, (1, 1))
    library.invalidate_cache(ctx)
    assert get(client, q=has(library.ALL_PICTURES))["total"] == 1
    assert calls == [str(original)]
    assert library._picture(root, str(original), [], set())[0] == original.with_suffix(".webp")


def test_access_errors_and_invalid_images_never_become_absence_hints(tmp_path, monkeypatch):
    import errno
    from pathlib import Path

    folder = tmp_path / "stills"
    folder.mkdir()
    cache = manifest._Locations(tmp_path, None)
    monkeypatch.setattr(manifest._Changes, "add", lambda self, parent: True)
    batch = manifest.Batch(cache, [])
    live = Path.lstat
    denied = folder / "denied.jpg"
    fallback = folder / "alias.webp"
    empty = folder / "empty.jpg"
    empty.touch()

    def stat(path):
        if path == denied:
            raise PermissionError(errno.EACCES, "denied")
        if path == fallback:
            raise OSError(errno.EIO, "unavailable")
        return live(path)

    monkeypatch.setattr(Path, "lstat", stat)
    for path in (denied, fallback.with_suffix(".png"), empty, folder / "absent" / "item.webp"):
        assert library._picture(tmp_path, str(path), [], batch) is None
        assert not cache.entries
    raw = str(folder / "removed.png")
    assert library._picture(tmp_path, raw, [], batch) is None
    assert batch.hint(raw) is manifest.MISSING
    assert batch.hint(raw, summary=True) is None


def test_move_to_webp_drops_negative_original_and_alias(tmp_path, monkeypatch):
    folder = tmp_path / "stills"
    folder.mkdir()
    cache = manifest._Locations(tmp_path, None)
    monkeypatch.setattr(manifest._Changes, "add", lambda self, parent: True)
    batch = manifest.Batch(cache, [])
    for ext in (".jpg", ".webp"):
        raw = str(folder / ("a" + ext))
        assert library._picture(tmp_path, raw, [], batch) is None
        assert batch.hint(raw) is manifest.MISSING
    cache.changes.watches[3] = folder
    cache.changes.fd = 99
    events = [struct.pack("iIII", 3, 0x80, 0, 8) + b"a.webp\0\0"]

    def read(fd, length):
        if events:
            return events.pop()
        raise BlockingIOError

    monkeypatch.setattr(os, "read", read)
    assert cache.changes.drain(cache.entries)
    assert not cache.entries


def test_obsolete_external_paths_keep_index_and_sample_order_without_live_probes(api, monkeypatch):
    client, ctx = api
    _review_batch(ctx, monkeypatch, 1)
    _, stale = sample(ctx, "STALE", indexed=False)
    _, sample_only = sample(ctx, "SAMPLING", indexed=False)
    root = ctx.settings.assets_dir
    outside = [str(root.parent / "000" / f"{n}.jpg") for n in range(32)]
    outside.extend([str(root / "stills" / ".." / "not-local.webp"),
                    str(root.parent / (root.name + "-other") / "other.png"),
                    "https://example.invalid/not-local.jpg"])
    with ctx.db.catalog_db() as db:
        for key, refs in (("STALE", [str(stale), *outside]), ("SAMPLING", [str(sample_only), *outside[:3]])):
            db.execute("UPDATE catalog_items SET extrafanart_json=? WHERE canonical_key=?",
                       (json.dumps(refs), key))
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO still_attrs(canonical_key,still_ref,attrs_json,updated_at) "
                       "VALUES ('STALE',?,'{}','t')", ((ref,) for ref in outside))
    assert prebuild(ctx) == 3
    calls = track(monkeypatch)
    checked = []
    original = library.still_index.usable

    def usable(data):
        checked.append(1)
        return original(data)

    monkeypatch.setattr(library.still_index, "usable", usable)
    # STALE is indexed even though none of its reviewed images are local.
    # SAMPLING keeps the same original three unindexed candidates, all outside.
    page = get(client, q=has(library.ALL_PICTURES))
    assert [p["number"] for p in page["photos"]] == ["REVIEW-0"]
    assert not calls and len(checked) == 2
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET extrafanart_json=? WHERE canonical_key='SAMPLING'",
                   (json.dumps([str(sample_only)]),))
    assert get(client, q=has(library.ALL_PICTURES))["total"] == 2


def test_noncanonical_but_managed_spelling_still_uses_live_resolver(tmp_path):
    folder = tmp_path / "stills"
    folder.mkdir()
    target = folder / "one.webp"
    target.write_bytes(b"fixture")
    raw = str(tmp_path.parent) + os.sep + "." + os.sep + str(target.relative_to(tmp_path.parent))
    assert library._candidate_guard(tmp_path)(raw)
    assert library._picture(tmp_path, raw, [], set())[0] == target


def notify_file(ctx, monkeypatch, path, mask):
    """Inject one Linux directory event without OS-specific watches or a worker."""
    cache = ctx.db._gallery_locations
    name = os.fsencode(path.name) + b"\0"
    events = [struct.pack("iIII", 2, mask, 0, len(name)) + name]

    def read(fd, length):
        if events:
            return events.pop()
        raise BlockingIOError

    with monkeypatch.context() as patch:
        patch.setattr(cache.changes, "fd", 99)
        patch.setattr(cache.changes, "watches", {2: path.parent})
        patch.setattr(os, "read", read)
        manifest.locations(ctx.db, cache.root)


def test_unrelated_create_keeps_album_and_relevant_event_rechecks(api, monkeypatch):
    client, ctx = api
    path, = _review_batch(ctx, monkeypatch, 1)
    monkeypatch.setattr(manifest._Changes, "add", lambda self, parent: True)
    first = get(client, q=has("office"))
    cache = ctx.db._gallery_locations
    revision = cache.revision
    calls = []
    live = library._load

    def track_load(ctx, scope, iid=None):
        calls.append(iid)
        return live(ctx, scope, iid)

    monkeypatch.setattr(library, "_load", track_load)
    notify_file(ctx, monkeypatch, path.with_name("unrelated.webp"), 0x80)
    assert cache.revision > revision  # Home and other consumers still see the event.
    assert get(client, q=has("office")) == first
    assert not calls
    notify_file(ctx, monkeypatch, path, 8)
    assert get(client, q=has("office")) == first
    assert calls == [None]


def test_unavailable_uppercase_jpg_restored_as_webp_invalidates_live_album(api, monkeypatch):
    client, ctx = api
    _, path = sample(ctx, "ALIAS", ext="JPG", indexed=False)
    content = path.read_bytes()
    path.unlink()
    monkeypatch.setattr(manifest._Changes, "add", lambda self, parent: True)
    assert not get(client, q=has(library.ALL_PICTURES))["total"]
    webp = path.with_suffix(".webp")
    webp.write_bytes(content)
    notify_file(ctx, monkeypatch, webp, 0x100)
    assert get(client, q=has(library.ALL_PICTURES))["total"] == 1


def test_cold_thumbnail_uses_exact_owner_scoped_view_and_current_permission(api, monkeypatch):
    client, ctx = api
    iid, _ = sample(ctx, "POINT-READ", ["office"])
    sample(ctx, "UNRELATED", ["hotel"], i=2)
    url = get(client, q=has("office"))["photos"][0]["url"] + "&w=120"
    library.invalidate_cache(ctx)
    scopes = []
    live = ctx.db.catalog_for_user

    def scoped(uid, *, item_ids=None):
        scopes.append((uid, item_ids))
        return live(uid, item_ids=item_ids)

    monkeypatch.setattr(ctx.db, "catalog_for_user", scoped)
    assert client.get(url).status_code == 200
    assert scopes == [(1, (iid,))]
    other = viewer(client)
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
    assert client.get(url, headers=other).status_code == 404


def test_direct_review_evaluates_once_but_does_not_bypass_selected_sha(api, monkeypatch):
    client, ctx = api
    paths = _review_batch(ctx, monkeypatch, 5)
    assert prebuild(ctx) == len(paths)
    checks, opened = [], []
    real_proof, real_sha = library._indexed_proof, library._sha

    def checked(*args):
        checks.append(1)
        return real_proof(*args)

    def digest(path, stamp):
        opened.append(path)
        return real_sha(path, stamp)

    monkeypatch.setattr(library, "_indexed_proof", checked)
    monkeypatch.setattr(library, "_sha", digest)
    page = get(client, q=has("glasses"), limit=2)
    assert page["total"] == 5
    assert len(checks) == len(paths)
    assert len(opened) == 2
    assert {p.stem for p in opened} == {p["number"] for p in page["photos"]}
