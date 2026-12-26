import sqlite3

from test_migration_v3_and_golden import _build_synthetic_legacy_dir
from test_subscription_inventory import api


def test_incremental_preserves_deletions_and_imports_new_keys(api, tmp_path):
    client, ctx = api
    legacy = _build_synthetic_legacy_dir(tmp_path / "legacy")
    ctx.migration.migrate(legacy, include_resources=False)
    with ctx.db.catalog_db() as db:
        ids = dict(db.execute("SELECT canonical_key,id FROM catalog_items"))
        actor = db.execute("SELECT id FROM actors LIMIT 1").fetchone()[0]
    iid, later = ids["SSIS-406"], ids["IPZZ-932"]
    tables = ("history", "play_progress", "collections", "collection_items", "annotations",
              "user_comments", "user_ratings", "watch_later", "actor_favorites", "subtitle_choice")
    with ctx.db.user_db() as db:
        for table in tables:
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] > 0, table
        cid, aid, note = [db.execute(f"SELECT id FROM {t}").fetchone()[0]
                          for t in ("collections", "annotations", "user_comments")]
    for url in (f"favorites/{iid}", f"watch_later/{later}", f"collections/{cid}",
                f"annotations/{iid}/{aid}", f"ratings/{iid}", f"item/{iid}/comment/{note}", "history"):
        response = client.delete("/api/user/" + url)
        assert response.is_success, (url, response.text)
    assert client.post(f"/api/user/actors/{actor}/favorite", json={"favorite": False}).is_success
    assert client.put("/api/user/subtitles/choice", json={"item_id": iid, "subtitle_id": ""}).is_success

    def verify():
        with ctx.db.user_db() as db:
            for table in tables:
                assert db.execute(f"SELECT count(*) FROM {table} WHERE user_id=1").fetchone()[0] == 0, table
            assert db.execute("SELECT count(*) FROM favorites WHERE user_id=1").fetchone()[0] == 1

    verify()
    for _ in range(2):
        ctx.migration.migrate(legacy, include_resources=False, incremental=True)
        verify()
    with sqlite3.connect(legacy / "user.db") as db:
        db.execute("INSERT INTO watch_later VALUES (101, '2026-12-20')")
    assert client.post(f"/api/user/watch_later/{later}").is_success
    ctx.migration.migrate(legacy, include_resources=False, incremental=True)
    with ctx.db.user_db() as db:
        assert {r[0] for r in db.execute("SELECT canonical_key FROM watch_later")} == {"SSIS-406", "IPZZ-932"}
