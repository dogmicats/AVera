"""S01–S03, T01–T03 and T08. Only fake links: no traffic to a video provider."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from server.providers.strm import read_reference, refresh_link
from test_subscription_inventory import api


def add(client, path, key="local-refs", cloud=False, initial=False):
    r = client.post("/api/v1/libraries", json={
        "library_key": key, "root_path": str(path), "name": "Examples", "provider": "strm",
        "config": {"local_placeholders": not cloud},
        "is_cloud_mount": cloud, "initial_scan": initial, "read_only": True,
    })
    assert r.is_success
    return r.json()


def sources(ctx):
    with ctx.db.catalog_db() as conn:
        return conn.execute("SELECT * FROM catalog_sources ORDER BY id").fetchall()


def _migrated_reference(ctx, tmp_path, initial):
    from test_smart_migration_paths import _create_legacy_amane_db

    root = tmp_path / "media"
    root.mkdir()
    file = root / "STUDY-782.strm"
    file.write_text(initial, encoding="utf8")
    old = tmp_path / "old"
    source = _create_legacy_amane_db(old, lib_root_in_db=root.as_posix(), rel_files=[file.name])
    ctx.migration.migrate(old)
    original, = sources(ctx)
    assert not original["stream_ref"]
    return file, source, original


def test_reimport_never_forgets_checked_link_or_reopens_offline_placeholder(api, tmp_path, monkeypatch):
    client, ctx = api
    a = "https://example.invalid/STUDY-782.mp4?revision=1"
    b = a.replace("=1", "=2")
    file, old, first = _migrated_reference(ctx, tmp_path, a)
    original_bytes = old.read_bytes()
    key = first["library_key"]
    assert client.put(f"/api/v1/libraries/{key}", json={
        "config": {"local_placeholders": True}, "is_cloud_mount": False,
    }).is_success
    assert client.post(f"/api/v1/libraries/{key}/scan").is_success
    checked, = sources(ctx)
    assert checked["stream_ref"] == a and checked["is_online"]
    file.write_text(b, encoding="utf8")
    assert refresh_link(ctx, checked) == b

    def check_replay(online):
        saved, = sources(ctx)
        assert bool(saved["is_online"]) == online and saved["stream_ref"] == b
        assert json.loads(saved["media_info_json"])["strm_zero_probe"]
        with monkeypatch.context() as patch:
            patch.setattr("server.providers.strm.read_reference", lambda _: pytest.fail("replayed link read"))
            patch.setattr("server.providers.local_dir.read_reference", lambda _: pytest.fail("unexpected scan"))
            for inc in (True, True, False):
                receipt = ctx.migration.migrate(old.parent, incremental=inc)
                assert receipt["catalog"]["sources_imported"] == 1
                replay, = sources(ctx)
                assert dict(replay) == dict(saved)
        assert old.read_bytes() == original_bytes

    check_replay(True)
    file.write_bytes(b"")
    assert not refresh_link(ctx, sources(ctx)[0])
    check_replay(False)
    assert client.get(f"/api/v1/media/play/{first['id']}", follow_redirects=False).status_code == 409
    file.write_text(a, encoding="utf8")
    assert refresh_link(ctx, sources(ctx)[0]) == a


def test_reimport_does_not_assume_ownership_or_clear_an_identity_conflict(api, tmp_path):
    client, ctx = api
    file, old, first = _migrated_reference(ctx, tmp_path, "")
    assert not refresh_link(ctx, first)
    ctx.migration.migrate(old.parent, incremental=True)
    after, = sources(ctx)
    assert not after["stream_ref"] and not after["is_online"]
    assert not ctx.pool._inventory_snapshot(1, {"STUDY-782"})
    file.write_text("https://example.invalid/STUDY-782.mp4", encoding="utf8")
    assert refresh_link(ctx, after)
    original, = sources(ctx)
    with closing(sqlite3.connect(old)) as db:
        db.execute("UPDATE metadata SET number='STUDY-783'")
        db.commit()
    receipt = ctx.migration.migrate(old.parent, incremental=True)["catalog"]
    assert receipt["replaced_sources"] == 1 and not receipt["sources_imported"]
    assert dict(sources(ctx)[0]) == dict(original)
    assert not ctx.pool._inventory_snapshot(1, {"STUDY-783"})


def test_reimport_does_not_resurrect_checked_reference_on_retired_root(api, tmp_path):
    client, ctx = api
    url = "https://example.invalid/STUDY-782.mp4"
    _, old, before = _migrated_reference(ctx, tmp_path, url)
    assert refresh_link(ctx, before) == url
    other = tmp_path / "current"
    other.mkdir()
    assert client.put(f"/api/v1/libraries/{before['library_key']}", json={"root_path": str(other)}).is_success
    play = f"/api/v1/media/play/{before['id']}"
    assert client.get(play, follow_redirects=False).status_code == 409
    for _ in range(2):
        ctx.migration.migrate(old.parent, incremental=True)
        saved, = sources(ctx)
        assert saved["id"] == before["id"] and not saved["is_online"]
        assert saved["stream_ref"] == url
        assert json.loads(saved["media_info_json"])["strm_zero_probe"]
        assert client.get(play, follow_redirects=False).status_code == 409


def test_link_finishing_after_root_change_cannot_publish_to_new_library(api, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    client, ctx = api
    url = "https://example.invalid/STUDY-782.mp4"
    file, _, first = _migrated_reference(ctx, tmp_path, url)
    assert refresh_link(ctx, first) == url
    stale, = sources(ctx)
    other = tmp_path / "other"
    other.mkdir()
    started, release = Event(), Event()

    def slow(path):
        assert path == file
        started.set()
        assert release.wait(6)
        return url + "?revision=2"

    monkeypatch.setattr("server.providers.strm.read_reference", slow)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(refresh_link, ctx, stale)
        try:
            assert started.wait(5)
            assert client.put(f"/api/v1/libraries/{first['library_key']}", json={"root_path": str(other)}).is_success
        finally:
            release.set()
        assert future.result(timeout=6) == ""
    assert sources(ctx)[0]["stream_ref"] == url


def test_link_unchanged_during_identity_conflict_cannot_return_old_address(api, tmp_path, monkeypatch):
    _, ctx = api
    url = "https://example.invalid/STUDY-782.mp4"
    _, _, first = _migrated_reference(ctx, tmp_path, url)
    assert refresh_link(ctx, first) == url
    stale, = sources(ctx)

    def new_evidence(_):
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE catalog_sources SET is_online=0,"
                       "media_info_json=json_set(media_info_json,'$.strm_identity_conflict',1)")
        return url

    monkeypatch.setattr("server.providers.strm.read_reference", new_evidence)
    assert refresh_link(ctx, stale) == ""
    assert not sources(ctx)[0]["is_online"]


def test_local_unchanged_parent_atomic_replacement_and_delayed_play(api, tmp_path, monkeypatch):
    client, ctx = api
    media = tmp_path / "media"
    media.mkdir()
    f = media / "STUDY-271.strm"
    a, b, c = ["https://video.invalid/video.mp4?v=" + part for part in "ABC"]
    f.write_text(a, encoding="utf-8")
    add(client, media)
    pipeline = ctx.ingest_pipeline

    def tick():
        return pipeline.run_incremental_local_scans(force=True, start_async=False)

    assert tick()["libraries_scanned"] == 1
    first, = sources(ctx)
    sid = first["id"]
    play = f"/api/v1/media/play/{sid}"
    compat = f"/api/user/play/amane/{first['item_id']}?key=f{sid}"
    assert first["stream_ref"] == a
    stamps = [(p, p.stat()) for p in (f, media)]
    f.write_text(b, encoding="utf-8")
    for p, st in stamps:
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    tick()
    second, = sources(ctx)
    assert second["stream_ref"] == b and second["id"] == sid
    temp = media / ".incoming"
    temp.write_text(c, encoding="utf-8")
    temp.replace(f)
    for path in (compat, play):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == c
        assert "no-store" in r.headers["cache-control"]
    # A stale read of the first file cannot replace the newer reference.
    with monkeypatch.context() as patch:
        patch.setattr("server.providers.strm.read_reference", lambda _: b)
        assert refresh_link(ctx, first) == c
    assert sources(ctx)[0]["stream_ref"] == c
    f.write_text("", encoding="utf-8")
    tick()
    row, = sources(ctx)
    assert not row["is_online"] and row["stream_ref"] == c
    assert ctx.pool._inventory_snapshot(1, {"STUDY-271"})["STUDY-271"]["is_online"] is False
    for path in (compat, play):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 409 and "video.invalid" not in r.text
    f.write_text(b, encoding="utf-8")
    assert client.get(play, follow_redirects=False).headers["location"] == b
    row, = sources(ctx)
    assert row["item_id"] == first["item_id"] and row["is_online"]
    assert client.get(f"/api/v1/media/download/{sid}", follow_redirects=False).status_code == 409
    for suffix in ("?dl=true", "?download=1"):
        assert client.get(play + suffix, follow_redirects=False).status_code == 409


def test_mount_fast_path_and_explicit_refresh_never_open_the_video(api, tmp_path, monkeypatch):
    client, ctx = api
    f = tmp_path / "DEMO-412.strm"
    a = "https://example.invalid/stream?revision=1"
    f.write_text(a, encoding="utf-8")
    assert not add(client, tmp_path, cloud=True, initial=True)["initial_scan_started"]
    assert not ctx.ingest_pipeline.run_incremental_local_scans(force=True)["libraries_scanned"]
    assert not sources(ctx)
    provider = ctx.local_provider
    provider.scan_library("local-refs", tmp_path, is_cloud_mount=True)
    assert sources(ctx)[0]["stream_ref"] == a
    b = a.replace("=1", "=2")
    f.write_text(b, encoding="utf-8")
    reads = []
    def read_text(path, *, raise_io=False):
        reads.append(path)
        return read_reference(path, raise_io=raise_io)
    monkeypatch.setattr("server.providers.local_dir.read_reference", read_text)
    provider.scan_library("local-refs", tmp_path, is_cloud_mount=True)
    assert not reads
    provider.scan_library("local-refs", tmp_path, is_cloud_mount=True, subpath=f.name)
    assert reads == [f] and sources(ctx)[0]["stream_ref"] == b


def test_invalid_new_placeholder_does_not_fulfil_a_wish(api, tmp_path):
    client, ctx = api
    media = tmp_path / "videos"
    media.mkdir()
    f = media / "STUDY-271.strm"
    f.write_bytes(b"")
    ctx.pool.ingest_items([{"number": "STUDY-271"}], source_channel="sample")
    add(client, media)
    p = ctx.ingest_pipeline
    p.run_incremental_local_scans(force=True, start_async=False)
    one, = sources(ctx)
    assert not one["is_online"] and not one["stream_ref"]
    assert not ctx.pool._inventory_snapshot(1, {"STUDY-271"})
    assert not ctx.pool.reconcile_fulfilled()
    f.write_text("https://example.invalid/STUDY-271.mp4", encoding="utf-8-sig")
    p.run_incremental_local_scans(force=True, start_async=False)
    assert ctx.pool._inventory_snapshot(1, {"STUDY-271"})["STUDY-271"]["is_online"]
    f.write_text("https://example.invalid/STUDY-287.mp4", encoding="utf-8")
    p.run_incremental_local_scans(force=True, start_async=False)
    current, = sources(ctx)
    assert not current["is_online"] and current["item_id"] == one["item_id"]


@pytest.mark.parametrize("bad", [b"\xef\xbb\xbf ", b"http:", b"data:x", b"ftp://a/b", pytest.param(b"x" * 65536, id="limit"), b"https://a:xxx/b"])
def test_only_bounded_supported_references_are_accepted(tmp_path: Path, bad):
    f = tmp_path / "video.strm"
    f.write_bytes(bad)
    assert not read_reference(f)


def test_legacy_real_placeholder_becomes_tracked_after_first_play(api, tmp_path):
    client, ctx = api
    folder = tmp_path / "local"
    folder.mkdir()
    file = folder / "DEMO-801.strm"
    url = "https://example.invalid/DEMO-801.mp4?part="
    file.write_text(url + "1", encoding="utf8")
    assert add(client, folder, initial=True)["initial_scan_started"]
    source, = sources(ctx)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET media_info_json='{}' WHERE id=?", (source["id"],))
    play = f"/api/v1/media/play/{source['id']}"
    for revision in ("1", "2", "3"):
        file.write_text(url + revision, encoding="utf8")
        assert client.get(play, follow_redirects=False).headers["location"] == url + revision
    file.unlink()
    assert client.get(play, follow_redirects=False).status_code == 409
    other = tmp_path / "mount"
    other.mkdir()
    changed = client.put("/api/v1/libraries/local-refs", json={"root_path": str(other)})
    assert changed.is_success and changed.json()["is_cloud_mount"]
    assert ctx.ingest_pipeline.run_incremental_local_scans(force=True)["libraries_scanned"] == 0
