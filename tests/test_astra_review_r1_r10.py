"""Astra R1–R10: isolated provider transports, real SQLite catalogs and authenticated API calls."""

import ast
import json
import subprocess
import threading
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import ProxyChannelsConfig, ProxyRouter
from server.db.connection import DatabaseManager
from server.domains import creator_enrichment as enrichment
from server.domains.creators import CreatorHubService
from server.media import cn_parser, vhash
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from server.scraper.anime_dlsite import BangumiClient, DLsiteClient
from server.scraper.stashbox import StashBoxClient
from server.scraper.tpdb import ThePornDBClient
from test_multi_user_rbac import _login_bearer, _make_settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def service(tmp_path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    return enrichment.AutoCreatorBootstrapService(
        db, CreatorHubService(db), enrichment.MetadataProvidersConfigService(db), tmp_path,
        transport=httpx.MockTransport(lambda request: pytest.fail("Unexpected registry request")),
    )


def seed_anime(service, count):
    with service.db.catalog_db() as conn:
        return [upsert_catalog_item(conn, canonical_key=f"show-{i}", content_type="anime", title=f"Show {i}")
                for i in range(count)]


def test_r1_sweep_all_registry_types(service):
    service.providers_cfg.update_config({"stashdb_api_key": "test", "stashdb_url": "https://stash.example/graphql"})
    calls = []

    def respond(request):
        calls.append(request.url.host)
        if request.url.host == "stash.example":
            return httpx.Response(200, json={"data": {"findScenesByFingerprints": [{"id": "123", "title": "Scene"}]}})
        if request.url.host == "api.bgm.tv":
            return httpx.Response(200, json={"data": [{"id": 456, "name": "Anime"}]})
        if request.url.host == "www.dlsite.com":
            return httpx.Response(200, json=[{"work_name": "Comic"}])
        pytest.fail("Unexpected registry")

    service._transport = httpx.MockTransport(respond)
    with service.db.catalog_db() as conn:
        western = upsert_catalog_item(conn, canonical_key="FP-west", title="A scene", content_type="western")
        upsert_catalog_source(conn, item_id=western, provider="local", library_key="a",
                              file_path="A scene.mp4", oshash="aabbccdd11223344")
        upsert_catalog_item(conn, canonical_key="show", title="A series", content_type="anime")
        upsert_catalog_item(conn, canonical_key="RJ01234567", title="A comic", content_type="comic_3d")
    assert service.run_pending_non_jav_sweep() == {"ok": True, "attempted": 3, "matched": 3, "online_errors": 0}
    assert calls == ["www.dlsite.com", "api.bgm.tv", "stash.example"]
    with service.db.catalog_db() as conn:
        assert {r[0]: json.loads(r[1]) for r in conn.execute("SELECT title,external_ids_json FROM catalog_items")} == {
            "Scene": {"stashdb": "123"}, "Anime": {"bangumi": "456"}, "Comic": {"dlsite": "RJ01234567"},
        }
    assert service.run_pending_non_jav_sweep(cooldown_sec=0)["attempted"] == 0


@pytest.fixture(scope="module")
def api(tmp_path_factory):
    app = create_app(_make_settings(tmp_path_factory.mktemp("roles")))
    ctx = app.state.ctx
    with TestClient(app) as client:
        def login(name):
            status, data = _login_bearer(client, name, "RolePassword1!")
            assert status == 200
            return {"Authorization": "Bearer " + data["bearer_token"]}

        assert client.post("/api/v1/auth/setup", json={"username": "admin", "password": "RolePassword1!"}).is_success
        headers = {"admin": login("admin")}
        with ctx.db.catalog_db() as conn:
            for lib in ("alpha", "private"):
                conn.execute("INSERT INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
                             "VALUES(?,?,'local',?,'','')", (lib, lib, "/storage/" + lib))
            for i, name in enumerate(("Shared", "Hidden", "Empty"), 1):
                conn.execute("INSERT INTO actors(id,canonical_name,creator_kind,updated_at) "
                             "VALUES(?,?,'western_star','')", (i, name))
            for i in range(1, 7):
                title = "Work" if i <= 2 else ("@NorthWind" if i <= 4 else "@SouthWind")
                iid = upsert_catalog_item(conn, canonical_key=f"FP-{i}", title=title, content_type="western",
                                          runtime_sec=10 * i, poster_path=f"/posters/{i}.jpg")
                assert iid == i
                if i <= 2:
                    conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,1)", (i,))
                if i == 2:
                    conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(2,2)")
                if i in (1, 3, 4):
                    sid = upsert_catalog_source(
                        conn, item_id=i, provider="local", library_key="alpha", file_path=rf"\\nas\vault\film{i}.mp4",
                        rel_path=f"vault/film{i}.mp4", stream_ref="https://internal.example/stream?private=1",
                        media_info={"width": 1920, "emby_raw_path": "/vault/raw"}, has_external_sub=True,
                    )
                    if i == 1:
                        visible = sid
                hidden = upsert_catalog_source(conn, item_id=i, provider="local", library_key="private",
                                               file_path=f"/secret/@OtherWind/movie{i}.mp4")
                if i == 2:
                    conn.execute("INSERT INTO duplicate_candidates(source_a_id,source_b_id,item_a_id,item_b_id,"
                                 "created_at,updated_at) VALUES(?,?,1,2,'','')", (visible, hidden))
        for username, allowed in (("viewer", [1]), ("empty", []), ("unlimited", None)):
            assert client.post("/api/v1/users", headers=headers["admin"], json={
                "username": username, "password": "RolePassword1!", "role": "viewer", "allowed_library_ids": allowed,
            }).is_success
            headers[username] = login(username)
        yield client, ctx, headers


def test_r2_scoped_works_counts_previews_and_suggestions(api, monkeypatch):
    client, ctx, headers = api
    signed = []
    monkeypatch.setattr(ctx, "sign_media_urls", lambda iid: signed.append(iid) or {"thumb_sm": f"thumb-{iid}"})

    def get(suffix="", role="viewer"):
        return client.get("/api/v1/creators" + suffix, headers=headers[role])

    page = get().json()
    assert page["total"] == page["kind_counts"]["creators"] == page["kind_counts"]["western_star"] == 1
    actor, = page["items"]
    assert (actor["name"], actor["item_count"], actor["total_duration_sec"]) == ("Shared", 1, 10)
    assert actor["preview_posters"] == ["thumb-1"] and actor["open_duplicates"] == 0
    detail = get("/1").json()
    assert detail["creator"]["item_count"] == 1 and detail["creator"]["open_duplicates"] == 0
    assert [(w["id"], w["poster"]) for w in detail["works"]] == [(1, "thumb-1")]
    for actor_id in (2, 3, 999):
        assert get(f"/{actor_id}").status_code == 404
    assert get("/1", "empty").status_code == 404
    assert get(role="empty").json()["total"] == 0
    assert get("/suggestions", "empty").json()["items"] == []
    assert signed == [1, 1]
    suggestions = get("/suggestions").json()["items"]
    assert [(s["suggested_key"], s["item_ids"]) for s in suggestions] == [("northwind", [3, 4])]
    assert get(role="admin").json()["total"] == 3
    full = get("/1", "admin").json()["creator"]
    assert full["item_count"] == 2 and full["open_duplicates"] == 1
    assert {"southwind", "otherwind"} <= {s["suggested_key"] for s in get("/suggestions", "admin").json()["items"]}


def test_r2_scope_precedes_detail_limit_and_deduplicates_sources(service):
    with service.db.catalog_db() as conn:
        conn.execute("INSERT INTO actors(id,canonical_name,updated_at) VALUES(1,'Artist','')")
        for i in range(122):
            iid = upsert_catalog_item(conn, canonical_key=f"work-{i}", release_date="2020" if i == 0 else "2026")
            conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,1)", (iid,))
            upsert_catalog_source(conn, item_id=iid, provider="local", file_path=f"{i}.mp4",
                                  library_key="private" if i else "alpha")
            if not i:
                upsert_catalog_source(conn, item_id=iid, provider="local", file_path="extra.mp4", library_key="beta")
    detail = service.creators.get_creator_detail(1, allowed_library_keys={"alpha", "beta"})
    assert detail["creator"]["item_count"] == 1
    assert [w["canonical_key"] for w in detail["works"]] == ["work-0"]
    unrestricted = service.creators.get_creator_detail(1)
    assert unrestricted["creator"]["item_count"] == 122 and len(unrestricted["works"]) == 120


def test_r3_source_allowlist_and_compatibility(api):
    client, _, headers = api
    url = "/api/v1/catalog/items/FP-1"
    admin = client.get(url, headers=headers["admin"]).json()
    source = admin["sources"][0]
    assert source["file_path"].endswith("film1.mp4") and source["stream_ref"] and source["rel_path"]
    assert "desktop_smb_path" in source and source["library_root"] == "/storage/alpha"
    for user, count in (("viewer", 1), ("unlimited", 2)):
        detail = client.get(url, headers=headers[user]).json()
        assert len(detail["sources"]) == count and detail["marks"] == admin["marks"]
        for src in detail["sources"]:
            assert set(src) == {
                "id", "item_id", "library_key", "library_name", "provider", "is_online", "is_strm",
                "is_cloud_mount", "file_size", "disc_part", "version_tags", "media_info", "filename",
                "play_direct", "play_remux", "file_fact", "duration_sec",
            }
            # File readings are a typed projection, never a second copy of media_info or a file path.
            fact = src["file_fact"]
            assert set(fact) == {
                "source_id", "label", "form", "bytes", "seconds", "measured", "parts", "online", "resolution",
                "library", "format", "codec", "evidence", "first_at", "added_at", "missing",
            }
            assert fact["source_id"] == src["id"] and fact["library"] == src["library_name"]
            assert type(src["duration_sec"]) is int and src["duration_sec"] == (fact["seconds"] or 0)
            assert not any(v in str(fact) for v in ("/", "\\", "private=", "vault", "internal.example"))
            assert src["play_direct"] and src["play_remux"]
            assert "/" not in src["filename"] and "\\" not in src["filename"]
        assert detail["sources"][0]["filename"] == "film1.mp4"
        assert detail["sources"][0]["media_info"] == {"width": 1920}
        files = client.get("/api/user/item/1", headers=headers[user]).json()["files"]
        assert files[0]["path"] == "film1.mp4"
    assert client.get(url, headers=headers["empty"]).status_code == 403


def test_r3_web_source_display():
    subprocess.run(["node", "--input-type=module", "-e", """
        import assert from 'node:assert/strict';
        import { filmSourceDisplay } from './apps/web/src/adapters/sourceDisplay.js';
        const file = {path: '/storage/movie.mp4'};
        assert.deepEqual(filmSourceDisplay({filename:'movie.mp4'}, file, false), {label:'movie.mp4',copyPath:''});
        assert.deepEqual(filmSourceDisplay({}, file, false), {label:'已授权在线片源',copyPath:''});
        assert.deepEqual(filmSourceDisplay(undefined, file, false), {label:'movie.mp4',copyPath:''});
        assert.deepEqual(filmSourceDisplay({file_path:file.path}, file, true), {label:file.path,copyPath:file.path});
    """], cwd=ROOT, check=True)


def test_r4_python_311_and_promo_brackets():
    source = Path(cn_parser.__file__).read_text(encoding="utf-8")
    ast.parse(source, feature_version=(3, 11))
    assert cn_parser.parse_cn_metadata("【高 清】旅行【下篇】.mp4")["title"] == "旅行【下篇】"


@pytest.mark.parametrize("separator", ["-", "."])
@pytest.mark.parametrize("code,studio", [("MD-0234", "麻豆传媒"), ("TMY-0032", "天美传媒")])
def test_r10_studio_before_domain(separator, code, studio):
    data = cn_parser.parse_cn_metadata(f"{code}{separator}fulibl.net{separator}Title.mp4")
    assert (data["cn_code"], data["studio"], data["title"]) == (code, studio, "Title")


@pytest.fixture
def proxy_env(monkeypatch):
    for name in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("HTTP_PROXY", "http://plain.example:80")
    monkeypatch.setenv("https_proxy", "http://secure.example:8000")
    monkeypatch.setenv("ALL_PROXY", "http://fallback.example:9000")
    return ProxyRouter()


def test_r5_scheme_validation_and_override(proxy_env, monkeypatch):
    assert proxy_env.resolve("http://host.example")[1] == "http://plain.example:80"
    assert proxy_env.resolve("https://host.example")[1] == "http://secure.example:8000"
    monkeypatch.setenv("https_proxy", "http://proxy.example:bad")
    assert proxy_env.resolve("https://host.example")[1] == "http://fallback.example:9000"
    monkeypatch.setenv("ALL_PROXY", "not-a-url")
    assert proxy_env.resolve("https://host.example")[1] is None
    monkeypatch.setenv("NO_PROXY", "*")
    assert ProxyRouter(ProxyChannelsConfig(scraper_proxy="http://explicit:8888")).resolve(
        "https://host.example") == ("scraper_proxy", "http://explicit:8888")


@pytest.mark.parametrize("rule,url,bypass", [
    ("*", "https://remote.example", True),
    ("a.example, HOST.EXAMPLE", "https://host.example", True),
    ("example.org", "https://sub.example.org", True),
    (".example.org", "https://badexample.org", False),
    (".example.org:443", "https://a.example.org", True),
    (".example.org:443", "https://a.example.org:8443", False),
    ("8.8.8.8", "https://8.8.8.8", True),
    ("8.8.8.0/24", "https://8.8.8.9", True),
    ("8.8.8.0/24", "https://8.8.4.4", False),
    ("[2606:4700:4700::1111]:8080", "http://[2606:4700:4700::1111]:8080/", True),
    ("2606:4700::/32", "https://[2606:4700:4700::1111]", True),
])
def test_r5_no_proxy(proxy_env, monkeypatch, rule, url, bypass):
    monkeypatch.setenv("no_proxy", rule)
    assert (proxy_env.resolve(url)[1] is None) == bypass


def test_r5_httpx_cannot_override_direct(proxy_env, monkeypatch, service):
    monkeypatch.setenv("NO_PROXY", "api.bgm.tv")
    real_client = httpx.Client
    options = []

    def capture(**kwargs):
        options.append(kwargs)
        return real_client(**kwargs, transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})))

    monkeypatch.setattr(httpx, "Client", capture)
    StashBoxClient("http://localhost/gql", "test", proxy_router=proxy_env).search_scenes("title")
    BangumiClient(proxy_router=proxy_env).search_anime("title")
    service.proxy_router, service._transport = proxy_env, None
    assert service.test_provider("bangumi")["ok"]
    assert len(options) == 3
    assert all(opts["trust_env"] is False and "proxy" not in opts for opts in options)


def test_r6_no_cloud_stat_even_for_parent_library(service, tmp_path, monkeypatch):
    with service.db.catalog_db() as conn:
        conn.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
                     "VALUES('cloud','Remote','local','/media/nested',?,'','')", ('{"is_cloud_mount":true}',))
        iid = upsert_catalog_item(conn, canonical_key="clip", content_type="clip")
        for lib, path in [("parent", "/media/nested/file.mp4"), ("cloud", "/elsewhere/file.mp4"),
                          ("parent", "/media/nested-other/file.mp4")]:
            upsert_catalog_source(conn, item_id=iid, provider="local", library_key=lib, file_path=path)
    dedup = vhash.PerceptualDedupService(service.db, tmp_path)
    scope = Mock(wraps=vhash.get_cloud_mount_scope)
    monkeypatch.setattr(vhash, "get_cloud_mount_scope", scope)
    checked = []
    original = Path.is_file

    def probe(path):
        if path.suffix == ".mp4":
            checked.append(path)
            assert path == Path("/media/nested-other/file.mp4")
            return False
        return original(path)

    monkeypatch.setattr(Path, "is_file", probe)
    assert dedup.index_single_item("clip")["indexed"] == 0
    assert dedup.index_local_fingerprints(force=True)["skipped_cloud"] == 2
    assert scope.call_count == len(checked) == 2


def test_r7_pages_past_cooled_items(service, monkeypatch):
    ids = seed_anime(service, 150)
    service._sweep_cooldowns.update(dict.fromkeys(ids[2:], enrichment._time.monotonic()))
    attempt = Mock(return_value={"matched": False})
    monkeypatch.setattr(service, "enrich_item_non_jav", attempt)
    assert service.run_pending_non_jav_sweep(limit=2)["attempted"] == 2
    assert [c.args[0] for c in attempt.call_args_list] == [ids[1], ids[0]]
    assert service.run_pending_non_jav_sweep(limit=2)["attempted"] == 0


@pytest.mark.parametrize("error", [httpx.ConnectError, OSError])
def test_r8_network_failures_and_subsequent_clean_miss(service, error):
    offline = True

    def respond(request):
        if offline:
            raise error("network unavailable")
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(respond)
    clients = [
        (StashBoxClient("https://stash.example", "test", transport=transport), "search_scenes", []),
        (ThePornDBClient("test", transport=transport), "search_scenes", []),
        (BangumiClient(transport=transport), "search_anime", []),
        (DLsiteClient(transport=transport), "fetch_work", None),
    ]
    service._transport = transport
    service.providers_cfg.update_config({"stashdb_api_key": "test", "tpdb_api_key": "test"})
    with service.db.catalog_db() as conn:
        ids = [upsert_catalog_item(conn, canonical_key=key, title=key, content_type=kind)
               for kind, key in [("anime", "Series"), ("western", "Scene"), ("comic_3d", "RJ01234567")]]
    for offline in (True, False):
        for client, method, empty in clients:
            assert getattr(client, method)("RJ01234567") == empty
            assert client.last_network_error is offline
        for iid in ids:
            assert service.enrich_item_non_jav(iid).get("online_unavailable", False) is offline


def test_r8_one_reachable_provider_is_not_an_outage(service):
    def respond(request):
        if request.url.host == "stash.example":
            raise httpx.ReadTimeout("offline")
        return httpx.Response(200, json={"data": []})

    service._transport = httpx.MockTransport(respond)
    service.providers_cfg.update_config({"stashdb_url": "https://stash.example", "stashdb_api_key": "test",
                                         "tpdb_api_key": "test"})
    with service.db.catalog_db() as conn:
        upsert_catalog_item(conn, canonical_key="scene", title="Title", content_type="western")
    assert service.run_pending_non_jav_sweep() == {"ok": True, "attempted": 1, "matched": 0, "online_errors": 0}


def test_r8_breaker_and_post_attempt_cooldowns(service, monkeypatch):
    seed_anime(service, 4)
    clock = Mock()
    now = 100000
    clock.monotonic.side_effect = lambda: now
    monkeypatch.setattr(enrichment, "_time", clock)

    def respond(request):
        nonlocal now
        now += 20
        raise httpx.ReadTimeout("offline")

    service._transport = httpx.MockTransport(respond)
    assert service.run_pending_non_jav_sweep() == {"ok": True, "attempted": 3, "matched": 0, "online_errors": 3}
    service._transport = httpx.MockTransport(lambda req: httpx.Response(200, json={}))
    assert service.run_pending_non_jav_sweep()["attempted"] == 1
    now = 100619
    assert service.run_pending_non_jav_sweep()["attempted"] == 0
    now += 1
    assert service.run_pending_non_jav_sweep()["attempted"] == 1


def test_r9_background_guard_stop_and_release(service, monkeypatch):
    seed_anime(service, 3)
    entered, release = threading.Event(), threading.Event()
    calls = []

    def attempt(iid):
        calls.append(iid)
        entered.set()
        assert release.wait(5)
        return {"matched": False}

    monkeypatch.setattr(service, "enrich_item_non_jav", attempt)
    assert service.start_background_enrich_sweep()
    try:
        assert entered.wait(5)
        assert not service.start_background_enrich_sweep()
        assert service.run_pending_non_jav_sweep() == {
            "ok": True, "skipped_reason": "already_running", "attempted": 0, "matched": 0,
        }
        service.stop_background_sweep(timeout=0)
        assert service._sweep_stop.is_set() and service._sweep_running
    finally:
        release.set()
        service.stop_background_sweep()
    assert len(calls) == 1 and not service._sweep_running and service._sweep_thread is None


def test_r9_foreground_guard_released_on_exception(service, monkeypatch):
    seed_anime(service, 1)

    def fail(iid):
        assert not service.start_background_enrich_sweep()
        raise ValueError("test failure")

    monkeypatch.setattr(service, "enrich_item_non_jav", fail)
    with pytest.raises(ValueError, match="test failure"):
        service.run_pending_non_jav_sweep()
    assert not service._sweep_running
    monkeypatch.setattr(service, "enrich_item_non_jav", lambda iid: {"matched": False})
    assert service.run_pending_non_jav_sweep()["attempted"] == 1


def test_r9_lifespan_requests_stop(tmp_path):
    app = create_app(_make_settings(tmp_path))
    for _ in range(2):
        with TestClient(app):
            assert not app.state.ctx.creator_enrichment._sweep_stop.is_set()
        assert app.state.ctx.creator_enrichment._sweep_stop.is_set()
