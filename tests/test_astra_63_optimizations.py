"""Regression checks for the twelve backend audit findings."""

import asyncio
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from server.api.v1.router import _RemotePlayback
from server.app import create_app
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.creator_enrichment import AutoCreatorBootstrapService, MetadataProvidersConfigService
from server.domains.creators import CreatorHubService, CreatorMatchIndex, match_creators_for_path
from server.domains.local_metadata import register_local_creators, rekey_local_item
from server.media import vhash
from server.media.media_optimizer import MediaSlimmerService
from server.media.western_parser import parse_western_metadata
from server.providers.base import canonical_source_path, upsert_catalog_item, upsert_catalog_source
from server.providers.local_dir import LocalDirProvider
from test_multi_user_rbac import _login_bearer, _make_settings, _seed_two_libraries


@pytest.fixture
def db(tmp_path):
    manager = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    manager.init_and_migrate()
    return manager


@pytest.fixture(scope="module")
def api(tmp_path_factory):
    root = tmp_path_factory.mktemp("api")
    app = create_app(_make_settings(root))
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AdminPassword1!"}).is_success
        _, login = _login_bearer(client, "admin", "AdminPassword1!")
        admin = {"Authorization": f"Bearer {login['bearer_token']}"}
        env = _seed_two_libraries(root, client, admin)
        assert client.post("/api/v1/users", headers=admin, json={
            "username": "guest", "password": "GuestPassword1!", "role": "viewer",
            "allowed_library_ids": [env["lib_alpha_id"]], "can_download": True,
        }).is_success
        _, login = _login_bearer(client, "guest", "GuestPassword1!")
        guest = {"Authorization": f"Bearer {login['bearer_token']}"}
        yield client, app.state.ctx, env, guest, admin


def test_f1_source_permissions_and_stream_choice(api):
    client, ctx, env, guest, _ = api
    item = env["alpha_item_id"]
    with ctx.db.catalog_db() as conn:
        hidden = upsert_catalog_source(conn, item_id=item, library_key="lib-beta", provider="local",
                                       file_path="private.mp4", external_id="private")
    streams = client.get("/api/v1/streams/ALPHA-001", headers=guest).json()["items"]
    assert [s["file_id"] for s in streams] == [env["alpha_source_id"]]
    url = f"/api/v1/items/{item}/gif"
    assert client.post(url, headers=guest, json={"source_id": hidden}).status_code == 403
    assert client.get("/api/v1/stream-choice/BETA-002", headers=guest).status_code == 403
    assert client.put("/api/v1/stream-choice/BETA-002", headers=guest, json={}).status_code == 403
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (env["alpha_source_id"],))
    try:
        assert client.post(url, headers=guest, json={}).status_code == 403
    finally:
        with ctx.db.catalog_db() as conn:
            conn.execute("UPDATE catalog_sources SET is_online=1 WHERE id=?", (env["alpha_source_id"],))


@pytest.mark.parametrize("provider,base_key", [("emby", "server_url"), ("jellyfin", "base_url")])
def test_f2_remote_playback_scope_range_and_cleanup(api, monkeypatch, provider, base_key):
    client, ctx, env, _, admin = api
    base = "https://upstream.example/media"
    with ctx.db.catalog_db() as conn:
        conn.execute(
            "INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
            "VALUES(?,?,?,'',?,'','')",
            (provider, provider, provider, json.dumps({base_key: base, "api_key": "upstream-test"})),
        )
        sid = upsert_catalog_source(conn, item_id=env["beta_item_id"], library_key=provider, provider=provider,
                                    stream_ref=base + "/video?static=true&api_key=stale")
    requests, clients, responses = [], [], []
    async_client = httpx.AsyncClient

    def upstream(request):
        requests.append(request)
        assert request.headers["X-Emby-Token"] == "upstream-test"
        assert str(request.url) == base + "/video?static=true"
        status = {None: 200, "bytes=2-4": 206, "bytes=20-": 416, "bytes=9-": 302}[request.headers.get("Range")]
        headers = {"Content-Type": "video/mp4", "Accept-Ranges": "bytes",
                   "Content-Range": "bytes */5" if status == 416 else "bytes 2-4/5"}
        if status == 302:
            headers["Location"] = "https://other.example/"
        response = httpx.Response(status, content=b"abc", headers=headers)
        responses.append(response)
        return response

    def factory(**kwargs):
        assert kwargs["follow_redirects"] is False
        clients.append(async_client(transport=httpx.MockTransport(upstream), **kwargs))
        return clients[-1]

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    url = f"/api/v1/media/play/{sid}"
    r = client.get(url + "?dl=true", headers={**admin, "Range": "bytes=2-4"}, follow_redirects=False)
    assert r.status_code == 206 and r.content == b"abc" and "location" not in r.headers
    assert r.headers["content-range"] == "bytes 2-4/5" and r.headers["content-length"] == "3"
    assert r.headers["accept-ranges"] == "bytes" and r.headers["content-type"] == "video/mp4"
    assert r.headers["content-disposition"] == "attachment"
    assert client.head(url, headers=admin).status_code == 200 and requests[-1].method == "HEAD"
    assert client.get(url, headers={**admin, "Range": "bytes=20-"}).status_code == 416
    assert client.get(url, headers={**admin, "Range": "bytes=9-"}).status_code == 502
    assert all(obj.is_closed for obj in clients + responses)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET stream_ref=? WHERE id=?", ("https://upstream.example.evil/media", sid))
    assert client.get(url, headers=admin).status_code == 502
    assert len(requests) == 4


def test_f2_disconnect_closes_inflight_stream(monkeypatch):
    class Video(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b"first"
            pytest.fail("read past client disconnect")

        async def aclose(self):
            self.closed = True

    stream = Video()
    transport = httpx.MockTransport(lambda req: httpx.Response(200, stream=stream))
    client = httpx.AsyncClient(transport=transport)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client)
    scope = {"type": "http", "method": "GET", "headers": [], "asgi": {"spec_version": "2.4"}}
    response = _RemotePlayback(Request(scope), "https://example.org/stream", {"server_url": "https://example.org"}, False)

    async def disconnected(message):
        if message["type"] == "http.response.body":
            raise OSError("disconnected")

    with pytest.raises((ClientDisconnect, OSError)):
        asyncio.run(response(scope, None, disconnected))
    assert stream.closed and client.is_closed


@pytest.mark.parametrize("provider", ["stashdb", "tpdb"])
def test_f3_registry_ambiguity_after_text_and_safe_fingerprint_merge(db, tmp_path, monkeypatch, provider):
    service = AutoCreatorBootstrapService(db, CreatorHubService(db), MetadataProvidersConfigService(db), tmp_path)
    with db.catalog_db() as conn:
        iid = upsert_catalog_item(conn, canonical_key="one", title="Shared Title", studio="Here", content_type="western")
        winner = upsert_catalog_item(conn, canonical_key="two", title="Unrelated", content_type="western")
        conn.execute("UPDATE catalog_items SET external_ids_json=? WHERE id=?", (json.dumps({provider: "42"}), winner))
        sid = upsert_catalog_source(conn, item_id=iid, library_key="l", provider="local", duration_sec=400,
                                    file_path="Different.Title.mp4")
    scene = {"source": provider, "scene_id": "42", "title": "Shared Title", "studio": "Elsewhere", "runtime_sec": 400}
    client = Mock()
    client.search_scenes.return_value = [scene]
    clients = {"stash_clients": [client] if provider == "stashdb" else [],
               "tpdb": client if provider == "tpdb" else None, "dlsite": None}
    monkeypatch.setattr(service, "_build_clients", lambda: clients)
    result = service.enrich_item_non_jav(iid)
    assert result["ambiguous"] and not result["matched"] and result["candidates"] == [scene]
    with db.catalog_db() as conn:
        assert tuple(conn.execute("SELECT title,studio,external_ids_json FROM catalog_items WHERE id=?", (iid,)).fetchone()) == ("Shared Title", "Here", "{}")
        assert conn.execute("SELECT count(*) FROM catalog_items").fetchone()[0] == 2
        conn.execute("UPDATE catalog_sources SET oshash='abc' WHERE id=?", (sid,))
    client.find_scenes_by_fingerprints.return_value = [scene]
    result = service.enrich_item_non_jav(iid)
    assert result["match_provenance"] == "fingerprint" and result["merged_into"] == winner
    with db.catalog_db() as conn:
        assert conn.execute("SELECT item_id FROM catalog_sources WHERE id=?", (sid,)).fetchone()[0] == winner
        assert not conn.execute("SELECT * FROM pending_key_migrations").fetchall()


def test_f3_select_unique_supported_candidate_not_first(db, tmp_path, monkeypatch):
    service = AutoCreatorBootstrapService(db, CreatorHubService(db), MetadataProvidersConfigService(db), tmp_path)
    with db.catalog_db() as conn:
        iid = upsert_catalog_item(conn, canonical_key="local", title="A-B", actors=["Name"], content_type="western")
    first = {"source": "stashdb", "scene_id": "bad", "title": "A-B"}
    second = dict(first, title="A B", actors=["Name"], scene_id="good")
    client = Mock()
    monkeypatch.setattr(service, "_build_clients", lambda: {"stash_clients": [client], "tpdb": None, "dlsite": None})
    client.search_scenes.return_value = [first]
    assert service.enrich_item_non_jav(iid)["ambiguous"]
    client.search_scenes.return_value = [first, second]
    assert service.enrich_item_non_jav(iid)["match_provenance"] == "text_corroborated"
    with db.catalog_db() as conn:
        assert json.loads(conn.execute("SELECT external_ids_json FROM catalog_items").fetchone()[0]) == {"stashdb": "good"}


def test_f4_duplicate_listing_admin_only(api):
    client, _, _, guest, admin = api
    assert client.get("/api/v1/dedup/candidates", headers=guest).status_code == 403
    assert client.get("/api/v1/dedup/candidates", headers=admin).status_code == 200


def test_f5_related_cards_permissions_and_ranking(api):
    client, ctx, env, guest, admin = api
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET series='Series',studio='Studio',release_date='2020-01-01',"
                     "actors_json='[\"A\"]',tags_json='[\"T\"]'")
        for key, fields in [
            ("series", {"series": "Series"}), ("actor", {"actors": ["A"]}), ("studio", {"studio": "Studio"}),
            ("tag", {"tags": ["T"]}), ("year", {"release_date": "2020-10-04"}), ("none", {}),
        ]:
            iid = upsert_catalog_item(conn, canonical_key=key, title=key, plot="plot-" + key, **fields)
            upsert_catalog_source(conn, item_id=iid, library_key="lib-alpha", provider="local", external_id=key)
        conn.execute("DELETE FROM item_actors")
    expected = ["series", "actor", "studio", "tag", "year"]
    for base, secret in [
        ("/api/v1/catalog/items/ALPHA-001", "/api/v1/catalog/items/BETA-002"),
        (f"/api/user/item/{env['alpha_item_id']}", f"/api/user/item/{env['beta_item_id']}"),
    ]:
        cards = client.get(base + "/similar", headers=guest).json()["items"]
        assert [c["canonical_key"] for c in cards] == expected
        assert cards[0]["plot"] == "plot-series"
        assert client.get(base + "/similar", headers=admin).json()["items"][0]["canonical_key"] == "BETA-002"
        siblings = client.get(base + "/siblings", headers=guest).json()
        assert {c["canonical_key"] for c in siblings["items"]} == {"ALPHA-001", "series"}
        for route in ("/similar", "/siblings"):
            assert client.get(secret + route, headers=guest).status_code == 403
    for fn in (ctx.discovery.get_item_similar, ctx.discovery.get_item_siblings):
        assert fn("ALPHA-001", allowed_library_keys=[])["items"] == []


def test_f6_rekey_atomic_catalog_and_restart_recovery(db, monkeypatch):
    with db.catalog_db() as conn:
        iid = upsert_catalog_item(conn, canonical_key="old", title="old")
        conn.executemany("INSERT INTO catalog_comments(canonical_key,body,created_at,updated_at) VALUES(?,?,'','')",
                         [("old", "one"), ("old", "two"), ("new", "one")])
        conn.executemany("INSERT INTO scrape_raw_cache(source_id,canonical_key,payload_json,fetched_at) VALUES(?,?,?,'')",
                         [("a", "old", "original"), ("a", "new", "preferred"), ("b", "old", "other")])
        conn.execute("CREATE TRIGGER fail_journal BEFORE INSERT ON pending_key_migrations "
                     "BEGIN SELECT RAISE(ABORT, 'catalog failure'); END")
    with db.user_db() as conn:
        conn.execute("INSERT INTO stream_choice(canonical_key,file_key,updated_at) VALUES('old','f1','')")
    with pytest.raises(sqlite3.IntegrityError, match="catalog failure"):
        rekey_local_item(db, iid, "new")
    with db.user_db() as conn:
        assert conn.execute("SELECT canonical_key FROM stream_choice").fetchone()[0] == "old"
    with db.catalog_db() as conn:
        assert conn.execute("SELECT canonical_key FROM catalog_items").fetchone()[0] == "old"
        conn.execute("DROP TRIGGER fail_journal")

    with monkeypatch.context() as patch:
        patch.setattr(db, "replay_key_migrations", Mock(side_effect=RuntimeError("interrupted")))
        with pytest.raises(RuntimeError, match="interrupted"):
            rekey_local_item(db, iid, "new")
    with db.catalog_db() as conn:
        assert [tuple(r) for r in conn.execute("SELECT old_key,new_key FROM pending_key_migrations")] == [("old", "new")]
        assert [tuple(r) for r in conn.execute("SELECT canonical_key,body FROM catalog_comments ORDER BY body")] == [
            ("new", "one"), ("new", "two")]
        assert [tuple(r) for r in conn.execute("SELECT canonical_key,payload_json FROM scrape_raw_cache ORDER BY source_id")] == [
            ("new", "preferred"), ("new", "other")]
    db.init_and_migrate()
    db.init_and_migrate()
    with db.user_db() as conn:
        assert tuple(conn.execute("SELECT canonical_key,file_key FROM stream_choice").fetchone()) == ("new", "f1")
    with db.catalog_db() as conn:
        assert not conn.execute("SELECT * FROM pending_key_migrations").fetchall()


def _add_library(db, root, cloud=False):
    root.mkdir()
    with db.catalog_db() as conn:
        conn.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
                     "VALUES('lib','Library','local',?,?,?,?)",
                     (str(root), json.dumps({"is_cloud_mount": cloud}), utc_now_iso(), utc_now_iso()))


def test_f7_cloud_scan_resume_without_skipping_partial_directories(db, tmp_path):
    root = tmp_path / "cloud"
    _add_library(db, root, True)
    first, last = root / "a", root / "b"
    first.mkdir()
    last.mkdir()
    for i, directory in enumerate([first, first, first, last]):
        (directory / f"TEST-{i:03}.mp4").write_bytes(b"test")
    provider = LocalDirProvider(db)
    stale = {canonical_source_path(first): 1}
    partial = provider.scan_library("lib", root, is_cloud_mount=True, limit=1, prev_dir_mtimes=stale)
    assert partial["truncated"] and len(partial["new_entries"]) == 1
    assert partial["dir_mtimes"][canonical_source_path(first)] == 1
    assert canonical_source_path(last) not in partial["dir_mtimes"]
    resumed = provider.scan_library("lib", root, is_cloud_mount=True, limit=3, prev_dir_mtimes=partial["dir_mtimes"])
    assert not resumed["truncated"] and resumed["skipped_existing_cloud"] == 1
    assert len(resumed["new_entries"]) == 3
    assert resumed["dir_mtimes"][canonical_source_path(first)] == first.stat().st_mtime_ns
    with db.catalog_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM catalog_sources").fetchone()[0] == 4


def _track_catalog(db, monkeypatch, *, update_counts=None):
    state = {"active": False, "transactions": []}
    original = db.catalog_db

    @contextmanager
    def tracked():
        with original() as conn:
            if update_counts is not None:
                # SQLite's trace repeats the outer SQL when metadata triggers run.
                # Count each row update, including repeated writes to the same id.
                updated = []
                conn.create_function("record_update", 1, updated.append)
                conn.execute("CREATE TEMP TRIGGER count_updates AFTER UPDATE ON catalog_items "
                             "BEGIN SELECT record_update(NEW.id); END")
            statements = []
            conn.set_trace_callback(statements.append)
            state["active"] = True
            try:
                yield conn
            finally:
                state["active"] = False
                state["transactions"].append(statements)
                if update_counts is not None:
                    update_counts.append(len(updated))

    monkeypatch.setattr(db, "catalog_db", tracked)
    return state


def test_f8_no_cloud_probes_and_bounded_writes(db, tmp_path, monkeypatch):
    root = tmp_path / "cloud"
    _add_library(db, root, True)
    cloud = str(root / "poster.jpg")
    local = tmp_path / "local.jpg"
    local.with_suffix(".webp").write_bytes(b"present")
    with db.catalog_db() as conn:
        conn.executemany(
            "INSERT INTO catalog_items(canonical_key,poster_path,fanart_path,extrafanart_json,locked_fields_json,"
            "created_at,updated_at) VALUES(?,?,?,?,?,'','')",
            [(str(i), cloud, str(local), json.dumps([cloud]), '["poster"]' if i % 2 else "[]") for i in range(405)],
        )
        conn.execute("INSERT INTO actors(canonical_name,avatar_path,updated_at) VALUES('actor',?,'')", (cloud,))
    counts = []
    state = _track_catalog(db, monkeypatch, update_counts=counts)
    original_stat = Path.stat

    def check_stat(path, *args, **kwargs):
        assert root not in path.parents
        if path == local:
            assert not state["active"]
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", check_stat)
    MediaSlimmerService(db, tmp_path / "assets").run_sync()
    assert [count for count in counts if count] == [200, 200, 5]
    with db.catalog_db() as conn:
        assert conn.execute("SELECT count(*) FROM catalog_items WHERE poster_path=? AND fanart_path=?",
                            (cloud, local.with_suffix(".webp").as_posix())).fetchone()[0] == 405


def test_f9_numeric_prefix_linear():
    start = time.perf_counter()
    parse_western_metadata("1" * 40 + "-holiday.mp4")
    assert time.perf_counter() - start < 0.050


def test_f10_actual_scan_uses_exact_unique_index_once(db, tmp_path, monkeypatch):
    root = tmp_path / "local"
    _add_library(db, root)
    (root / "Example.mp4").write_bytes(b"test")
    provider = LocalDirProvider(db)
    provider.scan_library("lib", root, default_content_type="western")
    state = _track_catalog(db, monkeypatch)
    provider.scan_library("lib", root, default_content_type="western")
    lookups = [sql for tx in state["transactions"] for sql in tx
               if sql.startswith("SELECT") and "FROM catalog_sources " in sql and "external_id =" in sql]
    assert len(lookups) == 1
    with db.catalog_db() as conn:
        plan = [r["detail"] for r in conn.execute("EXPLAIN QUERY PLAN " + lookups[0])]
    assert any("SEARCH catalog_sources USING INDEX sqlite_autoindex_catalog_sources" in step and
               "provider=? AND library_key=? AND file_path=? AND external_id=?" in step for step in plan)


def test_f11_index_matches_baseline_and_tracks_changes(db):
    with db.catalog_db() as conn:
        conn.executemany("INSERT INTO actors(canonical_name,creator_kind,auto_match_enabled,updated_at) "
                         "VALUES(?,'western_star',1,'')", [(f"Creator{i}",) for i in range(600)])
        conn.execute("INSERT INTO creator_blocklist(token_norm,created_at) VALUES('blocked','')")
        index = CreatorMatchIndex(conn)
        data = {"actors": ["Fresh", "Blocked"], "creator_name": "Fresh", "creator_aliases": ["中文", "@handle"]}
        assert register_local_creators(conn, data, "western", actor_cache=index) == ["Fresh"]
        data["creator_aliases"].append("NewAlias")
        assert register_local_creators(conn, data, "western", actor_cache=index) == ["Fresh"]
        assert register_local_creators(conn, {"actors": ["中文"]}, "western", actor_cache=index) == ["Fresh"]
        paths = ["Creator1.mp4", "aCreator1b.mp4", "中文/1.mp4", "@handle.mp4", "x_handle_2.mp4", "NewAlias.mp4"]
        baseline = [match_creators_for_path(conn, path) for path in paths]
        assert baseline == [["Creator1"], [], ["Fresh"], ["Fresh"], [], ["Fresh"]]
        statements = []
        conn.set_trace_callback(statements.append)
        for _ in range(100):
            assert [match_creators_for_path(conn, path, creator_index=index) for path in paths] == baseline
            assert register_local_creators(conn, data, "western", actor_cache=index) == ["Fresh"]
        assert statements == []


@pytest.mark.parametrize("count", [4, 260])
def test_f12_decoded_dedup_without_catalog_locks(db, tmp_path, monkeypatch, count):
    hashes = ["1234567890abcdef", "fedcba0987654321", "aa55aa55aa55aa55", "55555555aaaaaaaa"]
    fps = []
    with db.catalog_db() as conn:
        for i in range(count):
            iid = upsert_catalog_item(conn, canonical_key=f"key{i}", title="sample", content_type="western")
            sid = upsert_catalog_source(conn, item_id=iid, library_key="lib", provider="local", external_id=str(i))
            duration, offset = [(94, 0), (100, 0), (120, 5), (250, 20)][i] if i < 4 else (300 + i, 0)
            blocks = "".join(hashes) if i < 2 else ""
            seq = json.dumps([[t * 3 + offset, h] for t, h in enumerate(hashes)] if i < 4 else [])
            conn.execute("INSERT INTO video_fingerprints(source_id,item_id,duration_sec,vhash_hex,keyframe_seq_json,"
                         "computed_at) VALUES(?,?,?,?,?,'')", (sid, iid, duration, blocks, seq))
            fps.append(dict(source_id=sid, item_id=iid, duration_sec=duration, vhash_hex=blocks, keyframe_seq_json=seq))
    expected = {}
    for i in range(4):
        for j in range(i + 1, 4):
            match = vhash.compare_video_fingerprints(fps[i], fps[j])
            expected[(fps[i]["source_id"], fps[j]["source_id"])] = (
                match["match_kind"], match["confidence"], match["hamming_avg"], match["offset_sec"])
    assert {r[0] for r in expected.values()} == {"exact_reencode", "intro_shifted", "subclip_in_compilation"}
    state = _track_catalog(db, monkeypatch)
    compare = vhash._compare_decoded_fingerprints

    comparisons = 0

    def unlocked(a, b):
        nonlocal comparisons
        comparisons += 1
        assert not state["active"]
        return compare(a, b)

    monkeypatch.setattr(vhash, "_compare_decoded_fingerprints", unlocked)
    for name in ("_parse_kf_seq", "_parse_vhash_blocks"):
        monkeypatch.setattr(vhash, name, Mock(wraps=getattr(vhash, name)))
    service = vhash.PerceptualDedupService(db, tmp_path)
    assert service.scan_duplicates()["new_candidates"] == len(expected)
    assert comparisons == 6
    assert vhash._parse_kf_seq.call_count == vhash._parse_vhash_blocks.call_count == count
    with db.catalog_db() as conn:
        actual = {tuple(r[:2]): tuple(r[2:]) for r in conn.execute(
            "SELECT source_a_id,source_b_id,match_kind,confidence,hamming_avg,offset_sec FROM duplicate_candidates")}
        assert actual == expected
        conn.execute("UPDATE duplicate_candidates SET status='dismissed' WHERE id=1")
    assert service.scan_duplicates()["open_candidates"] == len(expected) - 1
