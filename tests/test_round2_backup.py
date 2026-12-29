from test_subscription_inventory import _catalog, _source, api

BASE = "/api/v1/backup"


def test_low_space_rejects_backup_without_creating_or_pruning(api, monkeypatch):
    from collections import namedtuple
    from server.db import backup

    client, ctx = api
    first = ctx.backup.create_hot_backup()
    before = {p.name for p in ctx.backup.backups_dir.iterdir()}
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda path: usage(100, 99, 1))
    response = client.post(BASE + "/hot")
    assert response.status_code == 507
    assert "空间不足" in response.json()["detail"]
    assert {p.name for p in ctx.backup.backups_dir.iterdir()} == before
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT count(*) FROM backup_history WHERE filename=?", (first["filename"],)).fetchone()[0] == 1


def test_backup_api_merge_replace_and_undo(api):
    client, ctx = api
    ck = "DEMO-101"
    _source(ctx, _catalog(ctx, ck), "one")
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO user_ratings VALUES(1,?,5,'2026-10-10')", (ck,))
        db.execute("INSERT INTO radar_follows(user_id,actor_key,created_at) VALUES(1,'sample','2026')")
        db.execute("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) VALUES(1,?,'{}','2026')", (ck,))
    for path in (BASE, "/api/user/backup"):
        def run(payload, **kwargs):
            resp = client.post(path + "/import", json=dict(payload, **kwargs))
            assert resp.is_success, resp.text
            return resp.json()

        for stamp in ("2023-10-10", "2026-10-10", "", "invalid"):
            payload = {"items": [{"canonical_key": ck, "rating": 1, "rating_at": stamp}]}
            for dry in (True, False):
                receipt = run(payload, dry_run=dry)
                assert receipt["skipped"]["ratings"] == 1 and not receipt["applied"]["ratings"]
        assert run({"items": [], "mode": "replace", "tables": []})["deleted"] == {}
        for dry in (True, False):
            result = run({"items": [], "mode": "replace"}, dry_run=dry)
            assert sum(result["deleted"].values()) == result["deleted"]["ratings"] == 1
            with ctx.db.user_db() as db:
                counts = [db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                          for t in ("user_ratings", "radar_follows", "meta_override")]
                assert counts == [int(dry), 1, 1]
        assert client.get(BASE + "/rollback-info").json()["available"]
        assert client.post(BASE + "/rollback").json()["ok"]
        assert not client.get(BASE + "/rollback-info").json()["available"]
        assert client.post(BASE + "/rollback").status_code == 404
    newer = {"items": [{"canonical_key": ck, "rating": 2, "rating_at": "2026-12-01"}]}
    assert run(newer)["applied"]["ratings"] == 1
    with ctx.db.user_db() as db:
        db.execute("UPDATE user_ratings SET score=4")
    partial = client.post(BASE + "/rollback").json()
    assert not partial["ok"] and partial["skipped"] == 1
    assert client.get(BASE + "/export").json()["items"][0]["rating"] == 4


def test_restore_tags_choices_smart_lists_and_frame_counts(api):
    c, ctx = api
    ck = "DEMO-101"
    sid = _source(ctx, _catalog(ctx, ck), "first")
    payload = {"items": [{"canonical_key": ck}],
               "personal_tags": [{"canonical_key": ck, "name": "tag"}],
               "subtitle_choices": [{"canonical_key": ck, "disabled": True}],
               "frame_picks": [{"canonical_key": ck, "file_id": sid, "ms": 500}],
               "smart_collections": [{"name": "mine", "rules_json": '{"a":1,"b":2}'}]}
    for route in (BASE, "/api/user/backup"):
        for dry in (True, False):
            r = c.post(route + "/import", json=dict(payload, dry_run=dry)).json()
            assert r["matched"] == 1
        out = c.get(route + "/export").json()
        assert len(out["personal_tags"]) == len(out["subtitle_choices"]) == len(out["smart_collections"]) == 1
        assert out["subtitle_choices"][0]["disabled"] is True
        payload["smart_collections"][0]["rules_json"] = '{"b": 2, "a": 1}'
    payload["smart_collections"].append({"name": "mine", "rules_json": "{}"})
    res = c.post(BASE + "/import", json=payload).json()
    assert res["skipped"]["smart_collections"] == res["applied"]["smart_collections"] == 1
    assert len(c.get(BASE + "/export").json()["smart_collections"]) == 2


def test_journal_rotation_is_scoped_and_unusable_snapshots_are_hidden(api):
    _, ctx = api
    bm = ctx.backup
    bm.retention = 3
    for uid in (2, 1, 1, 1, 1, 1):
        bm.import_portable({"items": [{"canonical_key": f"DEMO-{len(bm.export_portable()['items'])+100}",
                                      "favorite_at": "2026"}]}, user_id=uid)
    files = {p.name for p in bm.backups_dir.glob("pre_import_*.json")}
    with ctx.db.user_db() as db:
        assert len(files) == 4
        assert {r[0] for r in db.execute("SELECT snapshot FROM backup_import_journal")} == files
    latest = bm.latest_rollback_info()
    assert latest["available"]
    (bm.backups_dir / latest["file"]).write_text("{")
    assert not bm.latest_rollback_info()["available"]
    assert bm.latest_rollback_info(2)["available"]


def test_replace_ratings_undo_tracks_titles_across_rowid_reuse(api):
    c, ctx = api
    a, b = "DEMO-101", "DEMO-102"
    for key in (a, b):
        _source(ctx, _catalog(ctx, key), key)

    def rate(key, score):
        assert c.put("/api/v1/user/ratings/" + key, json={"score": score}).is_success

    for changed in (False, True):
        with ctx.db.user_db() as db:
            db.execute("DELETE FROM user_ratings WHERE user_id=1")
        rate(b, 1)
        rate(a, 2)
        export = c.get(BASE + "/export").json()
        rate(b, 4)
        rate(a, 5)
        assert c.post(BASE + "/import", json=dict(export, mode="replace", tables=["ratings"])).is_success
        if changed:
            rate(a, 3)
        undo = c.post(BASE + "/rollback").json()
        assert (undo["ok"], undo["restored"], undo["skipped"]) == (not changed, 2 - changed, int(changed))
        with ctx.db.user_db() as db:
            assert dict(db.execute("SELECT canonical_key,score FROM user_ratings WHERE user_id=1")) == {
                a: 3 if changed else 5, b: 4}
        assert not c.get(BASE + "/rollback-info").json()["available"]


def test_replace_collection_undo_restores_relationship_and_preserves_new_members(api):
    c, ctx = api
    a, b, later = "DEMO-101", "DEMO-102", "DEMO-103"
    for key in (a, b, later):
        _source(ctx, _catalog(ctx, key), key)
    url = "/api/v1/collections"
    original = c.post(url, json={"name": "List1"}).json()["id"]

    def assign(key, *ids):
        assert c.put(url + "/of/" + key, json={"ids": list(ids)}).is_success

    def ids(key):
        return c.get(url + "/of/" + key).json()["ids"]

    assign(a, original)
    export = c.get(BASE + "/export").json()
    assign(a)
    assign(b, original)
    for edited in (False, True):
        assert c.post(BASE + "/import", json=dict(export, mode="replace", tables=["collections"])).is_success
        imported, = ids(a)
        assert not ids(b)
        if edited:
            assign(later, imported)
        undo = c.post(BASE + "/rollback").json()
        if edited:
            assert ids(later) == [imported]
        assert undo["ok"] and undo["skipped"] == 0, undo
        assert ids(b) == [original]
        assert not ids(a)
        with ctx.db.user_db() as db:
            assert not db.execute("PRAGMA foreign_key_check(collection_items)").fetchall()

    # A name match alone cannot prove an older backup contains this same list.
    assign(later)
    export["collection_definitions"][0]["created_at"] = "2001-01-01T00:00:00Z"
    for edited in (False, True):
        assert c.post(BASE + "/import", json=dict(export, mode="replace", tables=["collections"])).is_success
        different, = ids(a)
        assert different != original
        if edited:
            assign(later, different)
        result = c.post(BASE + "/rollback").json()
        if not edited:
            assert result["ok"] and ids(b) == [original]
        else:
            assert not result["ok"] and result["skipped"] > 0
            assert ids(later) == [different] and not ids(b)
