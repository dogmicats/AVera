"""PERF31: a directory listing is a bounded read, including per-library settings."""
from contextlib import contextmanager
import json
import secrets

from test_subscription_inventory import _catalog, _login, _source, api


def _libraries(ctx):
    with ctx.db.catalog_db() as conn:
        conn.executemany(
            "INSERT INTO libraries(library_key,name,provider,root_path,config_json,read_only,writeback_enabled,"
            "created_at,updated_at) VALUES(?,?,?,'example',?,0,1,'now','now')",
            [(f"s{i}", f"L{i}", "strm" if i == 1 else "local",
              json.dumps({"show_as_media_library": i != 0, "provider_token": "fixture"}))
             for i in range(19)])
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO organize_policies(library_key,enabled,updated_at) VALUES(?,?,'now')",
                         [(f"s{i}", i % 2) for i in range(18)])
        conn.executemany("INSERT INTO app_settings VALUES(?,?,0,'now')",
                         [(f"library_scan_result:s{i}", json.dumps({"scan_scanned_count": i}))
                          for i in range(18)] + [("library_scan_result:s18", "broken"),
                          ("organizer.export.s3", '{"update_mode":"managed"}'),
                          ("organizer.export.other", "malformed")])
    ctx.ingest_pipeline._monitor_health["s3"] = {"mode": "local_realtime", "status": "watching"}


def _viewer(client):
    credentials = {"username": "limited", "password": secrets.token_urlsafe(22)}
    assert client.post("/api/v1/users", json={**credentials, "role": "viewer",
                                              "allowed_library_ids": ["s3"]}).is_success
    return _login(client, credentials)


def test_library_and_organizer_batch_only_visible_settings_and_refresh(api, monkeypatch):
    client, ctx = api
    _libraries(ctx)
    viewer = _viewer(client)
    expected = {f"s{i}": ctx.organizer.get_policy(f"s{i}") for i in range(19)}
    original = ctx.db.user_db
    reads = []
    @contextmanager
    def tracked():
        current = []
        with original() as db:
            db.set_trace_callback(lambda sql: current.append(sql) if
                                  ("library_scan_result:" in sql or "organize_policies" in sql
                                   or "organizer.export." in sql) else None)
            yield db
        if current:
            reads.append(current)
    monkeypatch.setattr(ctx.db, "user_db", tracked)
    def get(path, **kwargs):
        reads.clear()
        response = client.get("/api/v1/" + path, **kwargs)
        return response.raise_for_status().json()["items"]
    rows = get("libraries")
    assert len(rows) == 19 and len(reads) == 1
    assert rows[3]["monitor_status"] == "watching" and rows[3]["config"]["provider_token"] == "****"
    assert "scan_scanned_count" not in rows[18]
    assert len(get("libraries?role=media")) == 18
    assert len(reads) == 1 and "library_scan_result:s0" not in reads[0][0]
    subset = get("libraries", headers=viewer)
    assert len(subset) == 1 and subset[0]["library_key"] == "s3" and not reads
    assert "scan_scanned_count" not in subset[0] and not subset[0]["root_path"]
    assert "provider_token" not in subset[0]["config"]
    assert client.get("/api/v1/organizer/policies", headers=viewer).status_code == 403
    policies = get("organizer/policies")
    assert len(policies) == len(expected) and len(reads) == 1
    for policy in policies:
        reference = expected[policy["library_key"]]
        assert {key: policy[key] for key in reference} == reference
        assert "export_options" not in policy
    assert policies[3]["eligible"] and not policies[1]["eligible"]
    with original() as db:
        db.execute("UPDATE organize_policies SET enabled=0 WHERE library_key='s3'")
        db.execute("UPDATE app_settings SET value_json='{}' WHERE key='library_scan_result:s3'")
    assert not get("organizer/policies")[3]["enabled"]
    assert "scan_scanned_count" not in get("libraries")[3]


def test_content_counts_keep_aliases_visibility_and_multi_edition_dedup(api):
    client, ctx = api
    _libraries(ctx)
    viewer = _viewer(client)
    ids = [_catalog(ctx, f"GROUP-{i}") for i in range(4)]
    for i, iid in enumerate(ids):
        _source(ctx, iid, f"work{i}", library="s3" if i < 3 else "s4")
    _source(ctx, ids[0], "other", library="s3")
    with ctx.db.catalog_db() as db:
        db.executemany("UPDATE catalog_items SET content_type=? WHERE id=?",
                       zip(["cn_studio", "cn", "anime", "jav"], ids))
        db.execute("INSERT INTO smart_groups(id,group_key,name,created_at,updated_at,visibility_mode) "
                   "VALUES(1,'private','secret','now','now','private')")
        db.execute("INSERT INTO group_members(group_id,item_id) VALUES(1,?)", (ids[2],))
    def counts(**kwargs):
        result = client.get("/api/v1/catalog/content-types", **kwargs).raise_for_status().json()
        return result["total"], {row["key"]: row["count"] for row in result["items"] if row["count"]}
    assert counts() == (3, {"cn": 2, "jav": 1})
    assert counts(headers=viewer) == (2, {"cn": 2})
    with ctx.db.catalog_db() as db:
        db.execute("DELETE FROM catalog_sources WHERE item_id=?", (ids[0],))
    assert counts(headers=viewer) == (1, {"cn": 1})


def test_ingest_status_reads_each_visible_cloud_set_once_without_probing_mounts(api, monkeypatch):
    from server.media.cloud_guard import get_cloud_mount_scope

    client, ctx = api
    _libraries(ctx)
    viewer = _viewer(client)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET config_json=? WHERE library_key IN ('s3','s4')",
                   (json.dumps({"is_cloud_mount": True}),))
        db.execute("UPDATE libraries SET name='CloudDrive2 demo' WHERE library_key='s8'")
        db.execute("UPDATE libraries SET provider='strm',config_json=? WHERE library_key='s9'",
                   (json.dumps({"is_cloud_mount": False, "local_placeholders": True}),))
    cloud, _ = get_cloud_mount_scope(ctx.db)
    assert cloud == {"s1", "s3", "s4", "s8"}
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO cloud_dir_index(library_key,rel_path,depth,pinned_hot,last_checked_ts) "
                       "VALUES(?,?,?,?,?)", [
                           ("s1", "hidden", 0, 1, 0),
                           ("s3", "z", 1, 1, 0),
                           ("s3", "a", 1, 1, 9999999999),
                           ("s3", "c", 1, 0, 0),
                       ])
    ctx.ingest_pipeline._monitor_health["s3"]["throttled"] = True
    scopes = []
    for attr in ("catalog_db", "user_db"):
        original = getattr(ctx.db, attr)

        @contextmanager
        def tracked(original=original):
            sql = []
            with original() as db:
                db.set_trace_callback(sql.append)
                yield db
            scopes.append(sql)

        monkeypatch.setattr(ctx.db, attr, tracked)

    def get(**opts):
        scopes.clear()
        data = client.get("/api/v1/ingest/pipeline/status?limit=60", **opts).raise_for_status().json()
        return {row["library_key"]: row for row in data["library_monitors"]}

    monitors = get()
    assert len(monitors) == 19
    assert sum("config_json" in sql and "FROM libraries" in sql for scope in scopes for sql in scope) == 1
    assert sum(any("FROM cloud_dir_index" in sql for sql in scope) for scope in scopes) == 1
    assert not any("SELECT last_error, stage_results_json" in sql for scope in scopes for sql in scope)
    assert {key for key, item in monitors.items() if item["is_cloud_mount"]} == cloud
    assert monitors["s4"]["indexed_dirs"] == 0 and monitors["s4"]["coverage_pct"] == 0
    assert monitors["s9"]["monitor_mode"] == "local_realtime"
    assert monitors["s3"]["monitor_mode"] == "cloud_low_qps"
    assert monitors["s3"]["watch_mode"] == "cloud_adaptive_ring"
    assert monitors["s3"]["indexed_dirs"] == 3 and monitors["s3"]["hot_dirs"] == 2
    assert monitors["s3"]["coverage_pct"] == 33.3 and monitors["s3"]["throttled"]
    assert monitors["s3"]["pinned_hot_dirs"] == ["a", "z"]
    limited = get(headers=viewer)
    assert limited == {"s3": monitors["s3"]}
    reads = [sql for scope in scopes for sql in scope if "FROM cloud_dir_index" in sql]
    assert len(reads) == 2 and all("s3" in sql and "s1" not in sql for sql in reads)
