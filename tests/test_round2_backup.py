from test_subscription_inventory import _catalog, _source, api

BASE = "/api/v1/backup"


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
