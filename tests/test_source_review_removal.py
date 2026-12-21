"""An administrator can take only the reviewed sources out of the catalog, never the files."""
from concurrent.futures import ThreadPoolExecutor

from server.db.connection import DatabaseManager
from server.db.schema import CATALOG_MIGRATIONS
from server.providers.base import upsert_catalog_item
from test_file_facts import browse, library, media
from test_source_clues import viewer
from test_source_review import API, choose, review
from test_subscription_inventory import api


def submit(client, rows, action="remove", **kwargs):
    items = [{k: row[k] for k in ("source_id", "stamp")} for row in rows]
    return client.post(API + "/batch", json=dict(action=action, items=items), **kwargs)


def seed(db):
    with db.catalog_db() as c:
        library(c, "cloud", "/mounted", True)
        iid = upsert_catalog_item(c, canonical_key="TEST-123", title="试片", content_type="jav")
        for name, size in (("TEST-123", 240000000), ("视频1", 7000000),
                           ("線上美女聊天 demo.cc", 7000000), ("立即下載 demo.cc", 22000000)):
            media(c, iid, f"/mounted/TEST-123/{name}.mp4", size, 0, lib="cloud")
        return [tuple(row) for row in c.execute("SELECT * FROM catalog_sources ORDER BY id")]


def test_selected_only_permission_race_undo_and_stale_replay(api):
    client, ctx = api
    before = seed(ctx.db)
    pending = review(client)["items"]
    assert len(pending) == 2 and all(r["can_remove"] for r in pending)
    assert submit(client, pending, headers=viewer(client)).status_code == 403
    assert submit(client, []).status_code == 422
    assert submit(client, pending * 16).status_code == 422
    assert submit(client, pending * 2).status_code == 422
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: submit(client, pending), range(2)))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert next(r for r in results if r.is_success).json()["changed"] == 2
    assert review(client)["total"] == 0
    with ctx.db.catalog_db() as c:
        assert [tuple(row) for row in c.execute("SELECT * FROM catalog_sources ORDER BY id")] == before[:2]
    removed = review(client, "removed")["items"]
    assert len(removed) == 2 and "/mounted" not in str(removed)
    assert submit(client, removed, "restore").is_success
    assert submit(client, pending).status_code == 409
    with ctx.db.catalog_db() as c:
        assert [tuple(row) for row in c.execute("SELECT * FROM catalog_sources ORDER BY id")] == before


def test_new_keep_or_path_reuse_aborts_whole_batch(api):
    client, ctx = api
    seed(ctx.db)
    pending = review(client)["items"]
    assert choose(client, pending[-1]).is_success
    assert submit(client, pending).status_code == 409
    assert review(client, "removed")["total"] == 0
    assert choose(client, review(client, "kept")["items"][0], "reset").is_success
    assert submit(client, review(client)["items"]).is_success
    rows = review(client, "removed")["items"]
    with ctx.db.catalog_db() as c:
        media(c, rows[-1]["item_id"], "/mounted/TEST-123/" + rows[-1]["filename"], 888, 0, lib="cloud")
    assert submit(client, rows, "restore").status_code == 409
    assert review(client, "removed")["total"] == 2


def test_real_scan_exclusion_watch_restore_and_identity(api, tmp_path):
    client, ctx = api
    root = tmp_path / "test-media"
    root.mkdir()
    with ctx.db.catalog_db() as c:
        library(c, "home", root)
    src = root / "TEST-789.mp4"
    src.write_bytes(b"short clip" * 25000)
    scan = ctx.local_provider.scan_library
    scan("home", root)
    assert review(client)["total"] == 0
    row, = review(client, "small")["items"]
    assert browse(client)
    assert submit(client, [row]).is_success
    assert not browse(client)
    scan("home", root)
    scan("home", root, watch_files=[src.name])
    assert not review(client, "small")["items"]
    assert src.read_bytes() == b"short clip" * 25000
    assert submit(client, review(client, "removed")["items"], "restore").is_success
    assert browse(client)
    current, = review(client, "small")["items"]
    assert current["source_id"] == row["source_id"]
    assert submit(client, [current]).is_success
    src.write_bytes(b"new movie!" * 25000)
    scan("home", root)
    assert review(client, "small")["items"][0]["source_id"] != row["source_id"]
    assert submit(client, review(client, "removed")["items"], "restore").status_code == 409


def test_catalog_upgrade_preserves_sources(tmp_path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate(catalog_migrations=[m for m in CATALOG_MIGRATIONS if m[0] <= 15])
    before = seed(db)
    for _ in range(2):
        assert db.init_and_migrate()["catalog_version"] >= 16
        with db.catalog_db() as c:
            assert not c.execute("SELECT 1 FROM removed_review_sources").fetchone()
            assert [tuple(row) for row in c.execute("SELECT * FROM catalog_sources ORDER BY id")] == before


def test_full_page_respects_scope_and_late_protection(api):
    client, ctx = api
    with ctx.db.catalog_db() as c:
        library(c, "home")
        for n in range(31):
            key = f"TEST-{100+n}"
            iid = upsert_catalog_item(c, canonical_key=key, title=key)
            media(c, iid, f"/fixtures/{key}/立即下載 demo.cc.mp4", 7000000, 0)
    page = review(client)
    assert page["total"] == 31 and len(page["items"]) == 30
    last = page["items"][-1]["source_id"]
    with ctx.db.catalog_db() as c:
        c.execute("INSERT INTO local_copy_proofs(local_source_id, origin_source_id, "
                  "origin_revision, bytes, mtime_ns, sha256) VALUES(?,?,?,?,?,?)",
                  (last, 12345, "old", 7000000, 1000, "verified"))
    assert submit(client, page["items"]).status_code == 409
    assert review(client)["total"] == 31
    with ctx.db.catalog_db() as c:
        c.execute("DELETE FROM local_copy_proofs WHERE local_source_id=?", (last,))
    assert submit(client, page["items"]).json()["changed"] == 30
    assert review(client)["total"] == 1
    assert submit(client, review(client, "removed")["items"], "restore").json()["changed"] == 30
    assert review(client)["total"] == 31
