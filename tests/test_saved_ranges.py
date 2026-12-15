"""A chapter and a short range are private markers on an edition, never automatic file copies."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import secrets

from test_local_samples import edition, sample
from test_subscription_inventory import api, _catalog, _login
from test_personal_memory import MEM, item, play

LISTS = "/api/v1/collections/moments"


def save(client, iid, source_id, *, kind="segment", start=200, end=2000, **kw):
    return client.post(f"{MEM}/{iid}/bookmarks", json={
        "kind": kind, "start_ms": start, "end_ms": end, "source_id": source_id,
    }, **kw)


def test_first_save_is_atomic_and_does_not_hijack_a_named_list(api, tmp_path, sample):
    c, ctx = api
    iid = _catalog(ctx, "DEMO-001")
    sid, p = edition(api, tmp_path, iid, sample, "local")
    previous = ctx.search_curate.create_moment_playlist("收藏的片段与章节")
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: save(c, iid, sid).json(), range(4)))
    assert sum(row["created"] for row in results) == 1
    assert len({row["id"] for row in results}) == 1
    pid = results[0]["playlist_id"]
    assert pid != previous["id"]
    record = item(c, iid)
    assert not record["favorite"] and not record["collections"]
    marker, = record["moments"]
    assert marker["kind"] == "segment" and marker["quick_save"]
    assert marker["ms"] == 200 and marker["end_ms"] == 2000 and play(c, iid, marker)["ok"]
    assert c.put(f"{LISTS}/{pid}", json={"name": "时光小册"}).is_success
    extra = save(c, iid, sid, start=2400, end=2800).json()
    assert extra["created"] and extra["playlist_id"] == pid and extra["name"] == "时光小册"
    assert c.delete(f"{LISTS}/{pid}/items/{marker['id']}").is_success
    assert not play(c, iid, marker)["ok"]
    assert item(c, iid)["moment_count"] == 1
    assert c.post(MEM + "/search", json={"q": "时光小册"}).json()["total"] == 1
    assert p.read_bytes() == sample


def test_chapter_uses_server_boundaries_and_survives_reanalysis(api, tmp_path, sample):
    c, ctx = api
    key = "DEMO-002"
    iid = _catalog(ctx, key)
    a, _ = edition(api, tmp_path, iid, sample, "short")
    b, path = edition(api, tmp_path, iid, sample, "long")
    with ctx.db.user_db() as conn:
        ch = dict(title="夜里的火车", start_ms=200, end_ms=2000, quote_text="出发了")
        conn.execute("INSERT INTO media_chapters(canonical_key,chapters_json,summary,status,updated_at) "
                     "VALUES(?,?,'','ok','2026-01-01')", (key, json.dumps([ch])))
    assert save(c, iid, a, kind="chapter", start=201).status_code == 409
    assert save(c, iid, a, start=3000).status_code == 409
    assert not c.get(LISTS).json()["items"]
    for source in (a, b):
        assert save(c, iid, source, kind="chapter").json()["created"]
    assert save(c, iid, a).json()["created"]
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE media_chapters SET chapters_json='[]' WHERE canonical_key=?", (key,))
    assert save(c, iid, a, kind="chapter").status_code == 409
    m = item(c, iid)
    assert m["moment_count"] == 3 and not m["favorite"]
    chapters = {e["source_id"]: e for e in m["moments"] if e["kind"] == "chapter"}
    by_quote = c.post(MEM + "/search", json={"q": "出发了"}).json()
    assert by_quote["total"] == 1 and "出发了" in by_quote["items"][0]["match"]
    assert set(chapters) == {a, b} and chapters[b]["body"] == "夜里的火车"
    assert c.post(MEM + "/search", json={"q": "火车"}).json()["total"] == 1
    assert play(c, iid, chapters[a])["ok"] and play(c, iid, chapters[b])["ok"]
    assert not play(c, iid, dict(chapters[b], source_id=a))["ok"]
    path.write_bytes(b"X"*len(sample))
    assert not play(c, iid, chapters[b])["ok"]
    assert play(c, iid, chapters[a])["ok"]
    assert item(c, iid)["moment_count"] == 3


def test_quick_ranges_never_read_cloud_or_strm_and_hide_other_accounts(api, tmp_path, monkeypatch):
    c, ctx = api
    iid = _catalog(ctx, "DEMO-003")
    cloud, mount = edition(api, tmp_path, iid, b"media", "shared", cloud=True)
    link, pointer = edition(api, tmp_path, iid, b"test", "links", link=True)
    creds = dict(username="solo", password=secrets.token_urlsafe(16))
    assert c.post("/api/v1/users", json={**creds, "allowed_library_ids": ["shared"]}).is_success
    other = _login(c, creds)
    stat = Path.stat

    def guarded(path, *args, **kwargs):
        assert path not in (mount, pointer)
        return stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", guarded)
    assert save(c, iid, link, headers=other).status_code == 403
    assert save(c, iid, link).json()["created"]
    assert item(c, iid, headers=other) is None
    assert save(c, iid, cloud, headers=other).json()["created"]
    own, = item(c, iid)["moments"]
    limited, = item(c, iid, headers=other)["moments"]
    assert limited["source_id"] == cloud and own["source_id"] == link
    assert not play(c, iid, own, headers=other)["ok"]
    assert play(c, iid, limited, headers=other)["ok"]
    assert play(c, iid, own)["ok"]
    assert not c.delete(f"{LISTS}/{own['playlist_id']}/items/{own['id']}", headers=other).is_success


def test_merge_twice_reuses_renamed_quick_collection_and_exact_source(api, tmp_path, sample):
    c, ctx = api
    iid = _catalog(ctx, "DEMO-004")
    sid, _ = edition(api, tmp_path, iid, sample, "disk")
    row = save(c, iid, sid).json()
    snapshot = ctx.backup.export_portable()
    assert snapshot["moment_playlists"][0]["quick_save"] == 1
    assert c.put(f"{LISTS}/{row['playlist_id']}", json={"name": "我改过的标题"}).is_success
    for mode in ("merge", "merge", "replace", "merge"):
        ctx.backup.import_portable(snapshot, mode=mode, dry_run=False)
        result, = c.get(LISTS).json()["items"]
        record, = result["items"]
        assert "file_revision" not in record and "source_stamp" not in record
        saved, = item(c, iid)["moments"]
        assert saved["source_id"] == sid and play(c, iid, saved)["ok"]
        assert not save(c, iid, sid).json()["created"]


def test_changed_local_file_cannot_receive_bookmark_for_stale_edition(api, tmp_path, sample):
    from server.media.fingerprint import compute_oshash

    c, ctx = api
    iid = _catalog(ctx, "DEMO-154")
    sid, path = edition(api, tmp_path, iid, sample, "changed")
    with ctx.db.catalog_db() as conn:
        digest = compute_oshash(path)
        assert digest
        conn.execute("UPDATE catalog_sources SET oshash=? WHERE id=?", (digest, sid))
    assert save(c, iid, sid).json()["created"]
    marker, = item(c, iid)["moments"]
    assert play(c, iid, marker)["ok"]
    from server.providers.base import canonical_source_path

    folder = canonical_source_path(path.parent)
    ctx.ingest_pipeline._save_dir_mtimes("changed", {folder: 10, folder + "-other": 20})
    path.write_bytes(b"X" * len(sample))
    assert not play(c, iid, marker)["ok"]
    assert save(c, iid, sid).status_code == 409
    assert save(c, iid, sid, start=880).status_code == 409
    assert ctx.ingest_pipeline._load_dir_mtimes("changed") == {folder + "-other": 20}
    assert item(c, iid)["moment_count"] == 1
