"""SQLite and HTTP regressions for the legacy user import, scoped categories and model routing."""

import json
import sqlite3
import time
from contextlib import closing
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from server.ai.llm_core import LLMConfig, LLMCore, normalize_task_slot, resolve_profile_for_task
from server.ai.subtitles import SubtitleCue, is_auto_plot_split_eligible
from server.app import create_app
from server.config import AveraSettings


@pytest.fixture
def client(tmp_path):
    settings = AveraSettings(
        db_dir=tmp_path / "db", assets_dir=tmp_path / "assets", plugins_dir=tmp_path / "plugins",
        signing_secret="wave-test-signing-only", cookie_secure=False,
        discovery_enabled=False, watchdog_interval_sec=3600, sandbox_mode=True,
    )
    # These tests drive the caretaker explicitly. Do not race its startup sweep.
    api = TestClient(create_app(settings))
    try:
        yield api
    finally:
        api.close()


def login(client, name):
    data = {"username": name, "password": "TestPassword1!"}
    if name == "admin":
        assert client.post("/api/v1/auth/setup", json=data).status_code == 200
    response = client.post("/api/v1/auth/login", json={**data, "device_name": name, "device_type": "desktop"})
    return {"Authorization": "Bearer " + response.json()["bearer_token"]}


def viewer(client, admin):
    response = client.post("/api/v1/users", headers=admin, json={
        "username": "viewer", "password": "TestPassword1!", "role": "viewer", "allowed_library_ids": [1, 2],
    })
    assert response.status_code == 200, response.text
    return login(client, "viewer")


def test_normalized_user_only_incremental_import(client, tmp_path):
    ctx = client.app.state.ctx
    path = tmp_path / "legacy.db"
    catalog = tmp_path / "amane.db"
    with ctx.db.catalog_db() as conn:
        conn.executemany(
            "INSERT INTO catalog_items(canonical_key, legacy_metadata_id, content_type, created_at, updated_at) "
            "VALUES(?,?,'anime','old','old')",
            [(f"ABC-{i:05}", i if i % 2 else None) for i in range(1, 10131)],
        )
        conn.execute("INSERT INTO actors(canonical_name, updated_at) VALUES('Test','then')")

    def catalog_snapshot():
        with ctx.db.catalog_db() as conn:
            return {t: [tuple(row) for row in conn.execute(f"SELECT * FROM {t} ORDER BY id")]
                    for t in ("catalog_items", "actors")}

    snapshot = catalog_snapshot()
    with closing(sqlite3.connect(catalog)) as db, db:
        db.execute("CREATE TABLE metadata(id INTEGER PRIMARY KEY, number TEXT)")
        db.executemany("INSERT INTO metadata VALUES(?,?)", [(i, f"ABC-{i:05}") for i in range(1, 10131)])
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE media_plot_meta(metadata_id PRIMARY KEY, summary, subtitle_sha256, prompt_ver,
                                         status, fail_count, source, error, updated_at);
            INSERT INTO media_plot_meta VALUES(1,'Summary','hash','v2','done',0,'ai','','2026-01-01');
            INSERT INTO media_plot_meta VALUES(3,'','failed','v2','failed',1,'ai','error','2026-01-02');
            CREATE TABLE media_chapters(id INTEGER PRIMARY KEY, metadata_id, idx, start_ms, end_ms, kind,
                                        title, detail, quote_line, quote_ms, quote_text, spoiler, thumb_ms);
            INSERT INTO media_chapters VALUES(1,1,2,1000,2000,'story','End','D',2,1500,'Q',1,1700);
            INSERT INTO media_chapters VALUES(2,1,1,0,999,'intro','Start','D',1,500,'Q',0,700);
            INSERT INTO media_chapters VALUES(3,2,1,0,999,'intro','No meta','D',1,500,'Q',0,700);
            CREATE TABLE plot_tags(id, name, count, updated_at);
            INSERT INTO plot_tags VALUES(5,'Tag',8,'yesterday');
            CREATE TABLE plot_tag_aliases(alias, canonical);
            INSERT INTO plot_tag_aliases VALUES('Alias','Tag'),('ignored','');
            CREATE TABLE media_plot_tags(metadata_id, tag_id);
            INSERT INTO media_plot_tags VALUES(1,5),(2,99);
            CREATE TABLE story_scripts_v2(metadata_id, style, story_title, pages_json, prompt_ver, updated_at);
            INSERT INTO story_scripts_v2 VALUES(1,'cinematic','Intro','[{"page":1,"narration":"hello"}]','v2','then');
            CREATE TABLE still_attrs(still_key, metadata_id, url, clean_score, mood_score, persona_tags_json,
                 visual_tags_json, outfit_tags_json, crop_box, person_score, skin_ratio, dup_of, vec_blob,
                 sem_vec_blob, updated_at);
            INSERT INTO still_attrs VALUES('k',2,'url',0.8,0.3,'["p"]','["v"]','["hat"]','1,2,3,4',0.5,0.1,
                                           '',X'01',X'0203','then');
            INSERT INTO still_attrs VALUES('k2',2,'u',0,0,'[]','[]','[]','',0,0,'',X'04',X'','then');
            CREATE TABLE visual_channels(id, name, prompt_text, tags_json, color_hint, is_builtin, sort_order, updated_at, hidden);
            INSERT INTO visual_channels VALUES(9,'Visible','prompt','[]','',1,0,'then',0),(10,'Hidden','','[]','',0,1,'then',1);
            CREATE TABLE subtitle_item(item_id, subtitle_id, created_at);
            CREATE TABLE subtitle_owned(item_id, filename, source, provider, created_at);
            CREATE TABLE subtitle_version(item_id, filename, source, provider, sid, action, created_at);
        """)
        db.executemany("INSERT INTO subtitle_item VALUES(?,?,'then')", [(i, f"s{i}") for i in range(1, 7067)])
        db.executemany("INSERT INTO subtitle_owned VALUES(?,'a.srt','src','provider','then')", [(i,) for i in range(7067, 8605)])
        db.executemany("INSERT INTO subtitle_version VALUES(?,'a.srt','src','provider',?,'add','then')",
                       [(i, f"s{i}") for i in range(8560, 10131)])
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO media_chapters(canonical_key,updated_at) VALUES('ABC-00001','today')")
    result = ctx.migration.migrate_user_db_incremental(path, catalog)
    assert result["mapped_ids"] == 10130 and result["unresolved_ids"] == 0
    for table, count in (("subtitle_item", 7066), ("subtitle_owned", 1538), ("subtitle_version", 1571)):
        assert result["reconciliation"][table]["migrated"] == count
    chapters = ctx.subtitles.get_chapters("ABC-00001")
    assert chapters["summary"] == "Summary" and chapters["status"] == "ok"
    assert [ch["idx"] for ch in chapters["chapters"]] == [1, 2]
    assert chapters["chapters"][1] == {
        "idx": 2, "start_ms": 1000, "end_ms": 2000, "kind": "story", "title": "End", "detail": "D",
        "quote_line": 2, "quote_ms": 1500, "quote_text": "Q", "spoiler": 1, "thumb_ms": 1700,
    }
    assert chapters["ai_tags"] == ["Tag"]
    assert ctx.subtitles.get_chapters("ABC-00003")["status"] == "failed"
    assert ctx.subtitles.list_analyzed_films()["type_counts"] == {"anime": 2}
    pages = ctx.subtitles.get_or_generate_story("ABC-00001", style="cinematic")["pages"]
    assert pages == [{"page": 1, "narration": "hello", "_story_title": "Intro"}]
    with ctx.db.user_db() as db:
        db.execute("UPDATE media_chapters SET summary='Local' WHERE canonical_key='ABC-00001'")
    ctx.migration.migrate_user_db_incremental(path, catalog)
    assert catalog_snapshot() == snapshot
    assert ctx.subtitles.get_chapters("ABC-00001")["summary"] == "Local"
    with ctx.db.user_db() as db:
        for table, count in (("media_chapters", 3), ("story_scripts", 1), ("media_plot_tags", 1),
                             ("subtitle_item", 7066), ("subtitle_owned", 1538), ("subtitle_version", 1571)):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == count
        assert db.execute("SELECT canonical_key FROM subtitle_version WHERE sid='s10130'").fetchone()[0] == "ABC-10130"
        assert tuple(db.execute("SELECT hit_count, created_at FROM plot_tags WHERE name='Tag'").fetchone()) == (8, "yesterday")
        assert db.execute("SELECT target FROM plot_tag_aliases WHERE alias='Alias'").fetchone()[0] == "Tag"
        attrs = json.loads(db.execute("SELECT attrs_json FROM still_attrs WHERE still_ref='k'").fetchone()[0])
        assert attrs["outfit_tags"] == ["hat"] and attrs["crop_box"] == "1,2,3,4"
        assert [tuple(r) for r in db.execute("SELECT model, vector_blob FROM still_embeddings ORDER BY still_ref")] == [
            ("legacy_sem", b"\x02\x03"), ("legacy_vec", b"\x04"),
        ]
        assert [tuple(r) for r in db.execute("SELECT slug,is_preset FROM visual_channels WHERE slug LIKE 'legacy-vc-%'")] == [
            ("legacy-vc-9", 1),
        ]


def seed(ctx, types):
    with ctx.db.catalog_db() as conn:
        conn.executescript("""
            INSERT INTO libraries(id,library_key,name,provider,root_path,config_json,created_at,updated_at) VALUES
              (1,'local','Films','local','/private/media','{"default_content_type":"western"}','t','t'),
              (2,'cloud','Films','strm','/private/network','{"is_cloud_mount":true}','t','t'),
              (3,'secret','Films','emby','/private/secret','{}','t','t');
        """)
        for i, ct in enumerate(types, 1):
            conn.execute(
                "INSERT INTO catalog_items(id,canonical_key,number,content_type,created_at,updated_at) VALUES(?,?,?,?,'t','t')",
                (i, ct, ct, ct),
            )
            conn.execute(
                "INSERT INTO catalog_sources(item_id,provider,library_key,file_path,created_at,updated_at) "
                "VALUES(?,'local',?,?,'t','t')", (i, "secret" if ct == "clip" else "local", f"{i}.mp4"),
            )
        conn.execute("INSERT INTO catalog_sources(item_id,provider,library_key,file_path,created_at,updated_at) "
                     "VALUES(1,'strm','cloud','duplicate.strm','t','t')")


def test_categories_and_analyzed_visibility(client):
    ctx = client.app.state.ctx
    admin = login(client, "admin")
    types = ["western", "anime", "comic_3d", "clip", "custom_test", "cn", "cn_studio"]
    seed(ctx, types)
    headers = viewer(client, admin)
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO media_chapters(canonical_key, chapters_json,updated_at) VALUES(?,'[{}]','t')",
                       [(ct,) for ct in types])
        db.execute("INSERT INTO media_chapters(canonical_key,subtitle_sha256,updated_at) VALUES('anime','old','a')")
        db.execute("UPDATE media_chapters SET summary='A Winter Tale' WHERE canonical_key IN ('western','clip')")
        # Both visible and restricted works need readable chapters to exercise the access filter.
        db.executemany(
            "INSERT INTO story_scripts(canonical_key,style,pages_json,updated_at) VALUES(?,'ultimate',?,'t')",
            [(ck, json.dumps([{"narration": "An opening scene."}])) for ck in ("anime", "clip")],
        )
        db.execute("INSERT INTO story_scripts(canonical_key,style,pages_json,updated_at) VALUES('western','ultimate','[]','t')")
    analyzed = "/api/v1/ai/analyzed"
    assert client.get(analyzed, params={"q": "wINter"}, headers=headers).json()["type_counts"] == {"western": 1}
    stories = client.get(analyzed, params={"story_only": 1}, headers=headers).json()
    assert stories["total"] == 1 and [i["canonical_key"] for i in stories["items"]] == ["anime"]
    drafts = client.get(analyzed, params={"exclude_story": 1, "include_counts": 1}, headers=headers).json()
    assert drafts["story_total"] == 1 and drafts["unwritten_total"] == 5
    assert {item["canonical_key"] for item in drafts["items"]} == set(types) - {"anime", "clip"}
    cfg = client.get("/api/user/config", headers=headers).json()
    assert "/private" not in json.dumps(cfg) and "root_path" not in json.dumps(cfg)
    assert [(l["disambiguator"], l["is_cloud_mount"]) for l in cfg["libraries"]] == [("本地", False), ("网盘", True)]
    assert cfg["libraries"][0]["default_content_type"] == "western"
    assert [(t["key"], t["count"]) for t in cfg["content_types"]] == [
        ("western", 1), ("anime", 1), ("comic_3d", 1), ("cn_studio", 1), ("cn", 2), ("custom_test", 1),
    ]
    for category in cfg["content_types"]:
        data = client.get("/api/user/browse", params={"content_type": category["key"]}, headers=headers).json()
        assert data["total"] == category["count"]
        if category["key"] == "western":
            assert data["items"][0]["content_type"] == "western"
    for endpoint in ("/api/user/browse", "/api/v1/ai/analyzed", "/api/user/ai/analyzed", "/api/user/chapters/analyzed"):
        result = client.get(endpoint, params={"content_type": "anime,comic_3d"}, headers=headers).json()
        assert result["total"] == 2
        assert {item["content_type"] for item in result["items"]} == {"anime", "comic_3d"}
        if endpoint != "/api/user/browse":
            assert result["type_counts"]["western"] == 1 and "clip" not in result["type_counts"]
    assert ctx.subtitles.list_analyzed_films(content_type="western", limit=1)["total"] == 1
    assert ctx.subtitles.list_analyzed_films(allowed_library_keys=set())["type_counts"] == {}


def test_auto_split_policy_and_manual_override(client, monkeypatch):
    ctx = client.app.state.ctx
    types = ["jav", "cn_studio", "anime", "cn_selfie", "clip", "fc2", "western"]
    seed(ctx, types)
    assert is_auto_plot_split_eligible("comic_3d")
    assert is_auto_plot_split_eligible("clip", config_override=["clip"])
    assert not is_auto_plot_split_eligible("jav", config_override=[])
    ctx.llm.save_config({"profiles": [{"id": "local", "base_url": "http://localhost:11434/v1", "model": "local"}],
                         "task_routes": {"plot_split": "local"}})
    cues = [SubtitleCue(i, i * 5000, i * 5000 + 3000, "Dialogue") for i in range(1, 31)]
    monkeypatch.setattr(ctx.subtitles, "load_cues", lambda ck, *, user_id=1: (cues[:29] if ck in ("western", "fc2") else cues, "sha", False))
    calls = []

    def complete(**kwargs):
        calls.append(kwargs["item_key"])
        return {"text": json.dumps({"summary": "test", "chapters": [
            {"start_line": 1, "end_line": 30, "title": "Scene", "kind": "intro", "quote_line": 1},
        ]})}

    monkeypatch.setattr(ctx.llm, "chat_complete", complete)
    for ct in types:
        ctx.ingest_pipeline._run_stage4({"canonical_key": ct}, {})
    assert calls == types[:3]
    calls.clear()
    with ctx.db.user_db() as conn:
        conn.execute("DELETE FROM media_chapters")
    ctx.caretaker.run_job("ai_warmup")
    assert calls == []  # Default on-demand policy never opts in historical items.
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET has_external_sub=1")
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES('chapters_backfill_policy',?,'t')",
                     (json.dumps({"warm_mode": "backfill"}),))
    ctx.caretaker.run_job("ai_warmup")
    assert calls == ["anime", "jav"]  # Historical automatic work excludes native Chinese.
    calls.clear()
    ctx.subtitles.start_chapters_backfill(force=True)
    deadline = time.monotonic() + 5
    while ctx.subtitles.get_chapters_backfill_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not ctx.subtitles.get_chapters_backfill_status()["running"]
    assert sorted(calls) == sorted(types[:3])
    for ct in ("cn_selfie", "clip"):
        assert ctx.subtitles.analyze_chapters(ct, force=True)["status"] == "ok"
    assert calls[-2:] == ["cn_selfie", "clip"]


def test_profiles_routes_masking_and_admin_ping(client, monkeypatch):
    ctx = client.app.state.ctx
    admin = login(client, "admin")
    seed(ctx, ["jav"])
    restricted = viewer(client, admin)
    payload = {
        "profiles": [
            {"id": "ds", "name": "DS", "base_url": "https://ds.invalid/v1", "model": "ds-model",
             "api_key": "dummy-key-one", "price_in_per_m": 2, "price_out_per_m": 3, "temperature": 0.1},
            {"id": "gemini", "name": "Gemini", "base_url": "https://gemini.invalid/v1", "model": "gem-model",
             "api_key": "dummy-key-two", "price_in_per_m": 4, "price_out_per_m": 5, "disable_thinking": False},
        ],
        "default_profile_id": "ds",
        "task_routes": {"search": "ds", "plot_split": "ds", "story": "gemini"},
    }
    api = "/api/v1/ai/llm"
    compat = "/api/user/ai"
    response = client.put(api + "/config", headers=admin, json=payload)
    assert response.status_code == 200 and "dummy-key" not in response.text
    cfg = client.get(compat + "/config", headers=admin).json()["config"]
    assert cfg["default_profile_id"] == "ds" and cfg["task_routes"] == payload["task_routes"]
    assert {t["key"] for t in cfg["task_slots"]} == {"search", "translate", "plot_split", "story", "story_plan", "creator_norm", "vision"}
    assert all("api_key" not in p and p["has_api_key"] and p["api_key_masked"] for p in cfg["profiles"])
    cfg["profiles"].reverse()
    for mask in ("", "***", "..."):
        cfg["profiles"][0]["api_key"] = mask
        res = client.put(compat + "/config", headers=admin, json=cfg)
        assert res.status_code == 200 and "dummy-key" not in res.text
    assert client.get(api + "/config", headers=admin).json()["profiles"][1]["has_api_key"]
    requests = []

    def provider(req):
        requests.append((str(req.url), req.headers.get("authorization"), json.loads(req.content)))
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}],
                                         "usage": {"prompt_tokens": 1000, "completion_tokens": 100}})

    ctx.llm = LLMCore(ctx.db, ctx.proxy_router, transport=httpx.MockTransport(provider))
    original_client = httpx.Client
    seen = []

    def checked_client(**kwargs):
        seen.append(kwargs["trust_env"])
        return original_client(**kwargs)

    monkeypatch.setattr(httpx, "Client", checked_client)
    assert ctx.llm.is_configured("smart_search")
    for task in ("smart_search", "story_mode"):
        ctx.llm.chat_complete(system_prompt="Test", user_prompt="ping", task_type=task)
    assert [(url, key, body["model"]) for url, key, body in requests] == [
        ("https://ds.invalid/v1/chat/completions", "Bearer dummy-key-one", "ds-model"),
        ("https://gemini.invalid/v1/chat/completions", "Bearer dummy-key-two", "gem-model"),
    ]
    assert requests[0][2]["temperature"] == 0.1 and "thinking" not in requests[1][2]
    with ctx.db.user_db() as db:
        assert [tuple(r) for r in db.execute("SELECT model, cost FROM llm_usage_log ORDER BY id")] == [
            ("ds-model", 0.0023), ("gem-model", 0.0045),
        ]
    for prefix in (api, compat):
        assert client.put(prefix + "/config", json=payload, headers=restricted).status_code == 403
        url = prefix + "/test-profile"
        assert client.post(url, json={"profile_id": "ds"}, headers=restricted).status_code == 403
        result = client.post(url, json={"profile_id": "gemini", "draft": {"api_key": "***"}}, headers=admin).json()
        assert result["ok"] and result["model"] == "gem-model" and not result["error"]
        assert requests[-1][2]["max_tokens"] == 8 and requests[-1][1] == "Bearer dummy-key-two"
    assert not ctx.llm.test_profile("missing")["ok"]
    assert not ctx.llm.test_profile("ds", {"base_url": "https://other.invalid/v1"})["ok"]
    assert len(seen) >= 4 and all(v is False for v in seen)

    def denied(req):
        return httpx.Response(401, json={"error": "dummy-key-two"})

    ctx.llm._transport = httpx.MockTransport(denied)
    ping = ctx.llm.test_profile("gemini")
    assert not ping["ok"] and "401" in ping["error"] and "dummy-key" not in str(ping)
    assert not ctx.llm._circuit_tripped


def test_profile_fallback_and_aliases():
    for slot, aliases in {
        "search": ["smart_search", "query_expand"], "translate": ["translate_meta", "metadata_translate",
        "translate_subtitle", "subtitle_translate"], "plot_split": ["chapters", "analyze_chapters"],
        "story": ["story_mode", "story_script", "story_novel"], "creator_norm": ["creator_normalize"],
        "vision": ["still_tag", "vlm"],
    }.items():
        assert all(normalize_task_slot(task) == slot for task in [slot, *aliases])
    cfg = LLMConfig(base_url="https://fallback.invalid", model="legacy", profiles=[
        {"id": "incomplete", "base_url": "https://example.invalid", "model": "missing-key"},
        {"id": "local", "base_url": "http://localhost:11434/v1", "model": "local"},
    ], default_profile_id="local", task_routes={"story": "incomplete"})
    assert resolve_profile_for_task(cfg, "story_script")["model"] == "local"
    cfg.default_profile_id = "missing"
    assert resolve_profile_for_task(cfg, "story_script")["model"] == "legacy"


def test_analyzed_hides_orphan_legacy_and_normalizes_amateur(client):
    admin = login(client, "admin")
    ctx = client.app.state.ctx
    with ctx.db.catalog_db() as db:
        db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('SIRO-1690', 'SIRO-1690', 'Amateur JAV Sample', 'AMATEUR', '2026-01-01', '2026-01-01')"
        )
    with ctx.db.user_db() as db:
        db.execute(
            "INSERT INTO media_chapters(canonical_key, summary, chapters_json, status, updated_at) "
            "VALUES('SIRO-1690', 'Real summary', '[{\"title\":\"Act 1\"}]', 'ok', '2026-12-01T00:00:00Z')"
        )
        db.execute(
            "INSERT INTO media_chapters(canonical_key, summary, chapters_json, status, updated_at) "
            "VALUES('LEGACY-ID-11139', 'Orphan summary', '[{\"title\":\"Ghost\"}]', 'ok', '2026-12-12T00:00:00Z')"
        )
    res = client.get("/api/v1/ai/chapters?limit=10", headers=admin).json()
    assert [it["canonical_key"] for it in res["items"]] == ["SIRO-1690"]
    assert res["total"] == 1
    assert res["type_counts"] == {"jav": 1}
    assert "amateur" not in res["type_counts"]
    cfg_resp = client.get("/api/user/config", headers=admin).json()
    assert "amateur" not in {c["key"] for c in cfg_resp["content_types"]}


def test_wash_skips_scenes_and_phantom_zero_byte_sources(client, tmp_path):
    admin = login(client, "admin")
    ctx = client.app.state.ctx
    f1 = tmp_path / "wkd_parody_scene_1_1080p.mp4"
    f2 = tmp_path / "wkd_parody_scene_2_1080p.mp4"
    f3 = tmp_path / "FC2-PPV-1928548.mp4"
    f1.write_bytes(b"a" * 2048)
    f2.write_bytes(b"b" * 4096)
    f3.write_bytes(b"c" * 8192)
    with ctx.db.catalog_db() as db:
        db.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, created_at, updated_at) "
            "VALUES('local-test', '本地测试', 'local', ?, '2026-01-01', '2026-01-01')", (str(tmp_path),),
        )
        # Item 1: multi-scene episode files MUST NOT wash each other!
        cur1 = db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('FP-PARODY', 'FP-PARODY', 'Parody Scenes', 'western', '2026-01-01', '2026-01-01')"
        )
        i1 = int(cur1.lastrowid)
        for fp in (f1, f2):
            db.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, is_strm, version_tags_json, created_at, updated_at) "
                "VALUES(?, 'local-test', 'local', ?, ?, 1, 0, '[\"1080P\"]', '2026-01-01', '2026-01-01')",
                (i1, str(fp), fp.stat().st_size),
            )
        # Item 2: phantom 'private' 0B source vs real 8KB local file (db_size=0) MUST NOT wash the real file!
        cur2 = db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('NONSTD-FC2-PPV-1928548', 'FC2-PPV-1928548', 'FC2 Test', 'fc2', '2026-01-01', '2026-01-01')"
        )
        i2 = int(cur2.lastrowid)
        db.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, is_strm, version_tags_json, created_at, updated_at) "
            "VALUES(?, 'private', 'local', 'FC2-PPV-1928548', 0, 1, 0, '[]', '2026-01-01', '2026-01-01')", (i2,),
        )
        db.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, is_strm, version_tags_json, created_at, updated_at) "
            "VALUES(?, 'local-test', 'local', ?, 0, 1, 0, '[]', '2026-01-01', '2026-01-01')", (i2, str(f3)),
        )
    res = client.get("/api/v1/quality/redundant", headers=admin).json()
    assert res["groups"] == []
    # Also verify live /models endpoint filters out embedding/tts and sorts newest chat models first
    ctx.llm._transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"data": [
            {"id": "models/text-embedding-004"},
            {"id": "models/gemini-2.5-flash-preview-tts"},
            {"id": "models/gemini-2.5-flash"},
            {"id": "models/gemini-3.5-flash-lite"},
            {"id": "models/gemini-4-pro"},
            {"id": "models/gemini-flash-latest"},
        ]})
    )
    mres = client.post("/api/v1/ai/llm/models", headers=admin, json={
        "draft": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "api_key": "k-test"}
    }).json()
    assert mres["ok"] is True
    assert "text-embedding-004" not in mres["models"]
    assert "gemini-2.5-flash-preview-tts" not in mres["models"]
    assert mres["models"][0] == "gemini-4-pro"
    assert "gemini-flash-latest" in mres["models"]


def test_wash_protects_trailing_fc2_parts_and_supports_batch_recycle_and_export(client, tmp_path):
    admin = login(client, "admin")
    ctx = client.app.state.ctx
    # 1. Multi-part FC2 files with bare -1 / -2 / -3 MUST NOT wash each other!
    fc1 = tmp_path / "FC2PPV-3292343-1.mp4"
    fc2 = tmp_path / "FC2PPV-3292343-2.mp4"
    fc3 = tmp_path / "FC2PPV-3292343-3.mp4"
    fc1.write_bytes(b"1" * 6000)
    fc2.write_bytes(b"2" * 4000)
    fc3.write_bytes(b"3" * 2000)

    # 2. Duplicate cracked downloads MUST be detected as duplicate_same_tier!
    c1 = tmp_path / "MIGD-486-cracked.mp4"
    c2 = tmp_path / "www.98T.la@MIGD-486_restored_wm.mp4"
    c1.write_bytes(b"x" * 10000)
    c2.write_bytes(b"y" * 9800)

    # 3. Windows duplicate download `ABC-123 (1).mp4` alongside `ABC-123.mp4` MUST still be detected!
    d1 = tmp_path / "ABC-123.mp4"
    d2 = tmp_path / "ABC-123 (1).mp4"
    d1.write_bytes(b"p" * 8000)
    d2.write_bytes(b"q" * 8000)

    with ctx.db.catalog_db() as db:
        db.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, read_only, created_at, updated_at) "
            "VALUES('local-wash', '本地洗版', 'local', ?, 0, '2026-01-01', '2026-01-01')",
            (str(tmp_path),),
        )
        i_fc = int(db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('FC2-PPV-3292343', 'FC2-PPV-3292343', 'FC2 MultiPart', 'fc2', '2026-01-01', '2026-01-01')"
        ).lastrowid)
        for fp in (fc1, fc2, fc3):
            db.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, is_strm, version_tags_json, created_at, updated_at) "
                "VALUES(?, 'local-wash', 'local', ?, ?, 1, 0, '[]', '2026-01-01', '2026-01-01')",
                (i_fc, str(fp), fp.stat().st_size),
            )
        i_migd = int(db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('MIGD-486', 'MIGD-486', 'Cracked Dup', 'jav', '2026-01-01', '2026-01-01')"
        ).lastrowid)
        for fp in (c1, c2):
            db.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, is_strm, version_tags_json, created_at, updated_at) "
                "VALUES(?, 'local-wash', 'local', ?, ?, 1, 0, '[\"破解\"]', '2026-01-01', '2026-01-01')",
                (i_migd, str(fp), fp.stat().st_size),
            )
        i_abc = int(db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('ABC-123', 'ABC-123', 'Win Copy Dup', 'jav', '2026-01-01', '2026-01-01')"
        ).lastrowid)
        for fp in (d1, d2):
            db.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, is_strm, version_tags_json, created_at, updated_at) "
                "VALUES(?, 'local-wash', 'local', ?, ?, 1, 0, '[\"1080P\"]', '2026-01-01', '2026-01-01')",
                (i_abc, str(fp), fp.stat().st_size),
            )

    res = client.get("/api/v1/quality/redundant", headers=admin).json()
    keys = {g["canonical_key"]: g for g in res["groups"]}
    assert "FC2-PPV-3292343" not in keys
    assert "MIGD-486" in keys and keys["MIGD-486"]["wash_reason"] == "duplicate_same_tier"
    assert "ABC-123" in keys
    assert res["summary"]["duplicate_same_tier_groups"] == 2

    red_ids = [r["source_id"] for g in res["groups"] for r in g["redundant"]]
    assert len(red_ids) == 2

    # Filtered export returns only the requested source_id
    exp = client.get(f"/api/v1/quality/redundant/export?source_ids={red_ids[0]}", headers=admin)
    assert exp.status_code == 200
    assert "共筛选出 1 组冗余旧版" in exp.text

    # Batch recycle moves both redundant files atomically to same-volume .avera_recycle
    bres = client.post(
        "/api/v1/quality/recycle-batch",
        headers=admin,
        json={"source_ids": red_ids, "confirmed": True, "reason": "test_batch"},
    ).json()
    assert bres["ok"] is True
    assert bres["recycled_count"] == 2
    assert client.get("/api/v1/quality/redundant", headers=admin).json()["groups"] == []


def test_vhash_candidate_evidence_and_library_secondary_config(client, tmp_path):
    admin = login(client, "admin")
    ctx = client.app.state.ctx
    # Verify PUT /api/v1/libraries/{key} supports writeback_enabled, read_only, auto_scan_interval_sec, default_content_type
    media_dir = tmp_path / "cn_selfie"
    media_dir.mkdir()
    c_res = client.post(
        "/api/v1/libraries",
        headers=admin,
        json={
            "library_key": "cat_cn_1",
            "name": "国产网黄",
            "provider": "local",
            "root_path": str(media_dir),
            "read_only": True,
            "config": {"default_content_type": "cn_selfie"},
        },
    )
    assert c_res.status_code == 200
    u_res = client.put(
        "/api/v1/libraries/cat_cn_1",
        headers=admin,
        json={
            "read_only": False,
            "writeback_enabled": True,
            "auto_scan_interval_sec": 3600,
            "is_cloud_mount": False,
        },
    ).json()
    assert u_res["ok"] is True and u_res["read_only"] is False and u_res["writeback_enabled"] is True

    # Verify list_candidates exposes preview_timestamps, duration_diff_sec, watermark_penalty, evidence_summary
    with ctx.db.catalog_db() as db:
        ia = int(db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('CN-A', 'CN-A', 'Clip A', 'cn_selfie', '2026-01-01', '2026-01-01')"
        ).lastrowid)
        ib = int(db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('CN-B', 'CN-B', 'Clip B', 'cn_selfie', '2026-01-01', '2026-01-01')"
        ).lastrowid)
        sa = int(db.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, created_at, updated_at) "
            "VALUES(?, 'cat_cn_1', 'local', '/media/a.mp4', 420000000, 1, '2026-01-01', '2026-01-01')", (ia,),
        ).lastrowid)
        sb = int(db.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, created_at, updated_at) "
            "VALUES(?, 'cat_cn_1', 'local', '/media/b.mp4', 1600000000, 1, '2026-01-01', '2026-01-01')", (ib,),
        ).lastrowid)
        for sid, iid, dur, h, br in ((sa, ia, 600, 720, 2395), (sb, ib, 602, 1080, 9225)):
            db.execute(
                "INSERT INTO video_fingerprints(source_id, item_id, library_key, duration_sec, width, height, fps, bitrate_kbps, "
                "codec, vhash_hex, keyframe_seq_json, preview_frames_json, watermark_penalty, computed_at) "
                "VALUES(?, ?, 'cat_cn_1', ?, 1920, ?, 30.0, ?, 'h264', '0000', '[]', ?, 0, '2026-01-01')",
                (sid, iid, dur, h, br, json.dumps([f"p{sid}_0.webp", f"p{sid}_1.webp", f"p{sid}_2.webp", f"p{sid}_3.webp"])),
            )
        db.execute(
            "INSERT INTO duplicate_candidates(source_a_id, source_b_id, item_a_id, item_b_id, match_kind, confidence, hamming_avg, "
            "offset_sec, recommended_keep, status, detail_json, created_at, updated_at) "
            "VALUES(?, ?, ?, ?, 'exact_reencode', 99.0, 1.0, 0.0, 'b', 'open', ?, '2026-01-01', '2026-01-01')",
            (sa, sb, ia, ib, json.dumps({"quality_a_label": "720p · 2395kbps", "quality_b_label": "1080p · 9225kbps", "frames_compared": 8})),
        )

    cands = client.get("/api/v1/dedup/candidates?status=open", headers=admin).json()["items"]
    assert len(cands) == 1
    c0 = cands[0]
    assert c0["duration_diff_sec"] == 2
    assert c0["recommended_keep"] == "b"
    assert "推荐保留右版" in c0["evidence_summary"]
    assert len(c0["side_a"]["preview_timestamps"]) == 4
    assert c0["side_a"]["preview_timestamps"][0] == 108  # 600 * 0.18
    assert c0["side_b"]["file_size"] == 1600000000


def test_compat_item_detail_returns_director_series_publisher_and_legacy_plural_directors(client, tmp_path):
    import sqlite3
    from server.providers.legacy_amane import LegacyAmaneProvider

    admin = login(client, "admin")
    ctx = client.app.state.ctx

    # Build a minimal legacy amane.db with plural `directors` JSON column AND `metadata_directors` table
    leg_db = tmp_path / "amane.db"
    lc = sqlite3.connect(str(leg_db))
    lc.execute(
        "CREATE TABLE metadata(id INTEGER PRIMARY KEY, number TEXT, title TEXT, actors TEXT, studio TEXT, "
        "publisher TEXT, release TEXT, runtime INTEGER, tags TEXT, series TEXT, plot TEXT, directors TEXT, content_type TEXT)"
    )
    lc.execute("CREATE TABLE directors(id INTEGER PRIMARY KEY, name TEXT)")
    lc.execute("CREATE TABLE metadata_directors(metadata_id INTEGER, director_id INTEGER)")
    lc.execute(
        "INSERT INTO metadata VALUES(1, 'SSIS-900', 'Director Test Film', '[\"三上悠亜\"]', 'S1 NO.1 STYLE', "
        "'S1', '2024-01-01', 120, '[\"单人\"]', '绝顶系列', 'Plot text', '[\"松嶋クロス\"]', 'jav')"
    )
    lc.execute(
        "INSERT INTO metadata VALUES(2, 'SSIS-901', 'Join Director Film', '[\"三上悠亜\"]', 'S1 NO.1 STYLE', "
        "'S1', '2024-01-02', 120, '[]', '精选系列', 'Plot 2', '', 'jav')"
    )
    lc.execute("INSERT INTO directors VALUES(10, '紋℃')")
    lc.execute("INSERT INTO metadata_directors VALUES(2, 10)")
    lc.commit()
    lc.close()

    prov = LegacyAmaneProvider(ctx.db, ctx.path_mapper, assets_dir=ctx.settings.assets_dir)
    res = prov.import_catalog(leg_db)
    assert res["items_imported"] == 2

    with ctx.db.catalog_db() as db:
        rows = {
            r["canonical_key"]: (int(r["id"]), str(r["director"]), str(r["series"]), str(r["publisher"]))
            for r in db.execute(
                "SELECT id, canonical_key, director, series, publisher FROM catalog_items WHERE canonical_key IN ('SSIS-900','SSIS-901')"
            ).fetchall()
        }
    assert rows["SSIS-900"][1] == "松嶋クロス"
    assert rows["SSIS-900"][2] == "绝顶系列"
    assert rows["SSIS-900"][3] == "S1"
    assert rows["SSIS-901"][1] == "紋℃"

    # Verify /api/user/item/{id} returns director, series, studio, publisher
    detail = client.get(f"/api/user/item/{rows['SSIS-900'][0]}", headers=admin).json()
    assert detail["director"] == "松嶋クロス"
    assert detail["series"] == "绝顶系列"
    assert detail["studio"] == "S1 NO.1 STYLE"
    assert detail["publisher"] == "S1"

    # Verify /api/v1/catalog/items/{ck}/facets includes prefix_block & director with counts
    facets = client.get("/api/v1/catalog/items/SSIS-900/facets", headers=admin).json()
    assert facets["prefix"] == "SSIS"
    assert facets["prefix_block"]["name"] == "SSIS" and facets["prefix_block"]["count"] == 2
    assert facets["director"]["name"] == "松嶋クロス" and facets["director"]["count"] == 1


def test_home_curates_vertical_posters_and_keeps_custom_cover_separate(client):
    ctx = client.app.state.ctx
    admin = login(client, "admin")
    seed(ctx, ["western", "anime", "clip"])
    with ctx.db.catalog_db() as db:
        # Four portraits outside the latest 60. Newer fanart must not displace them.
        db.executemany(
            "INSERT INTO catalog_items(id, canonical_key, content_type, poster_path, fanart_path, "
            "created_at, updated_at) VALUES(?, ?, 'western', ?, ?, 't', 't')",
            [(i, f"film-{i}", f"p{i}.jpg" if i <= 7 else "", f"f{i}.jpg") for i in range(4, 75)],
        )
        db.executemany(
            "INSERT INTO catalog_sources(item_id, provider, library_key, file_path, created_at, updated_at) "
            "VALUES(?, 'local', 'local', ?, 't', 't')", [(i, f"{i}.mp4") for i in range(4, 75)],
        )
        db.execute("""UPDATE catalog_items SET scores_json='{"javdb":8}' WHERE id=4""")
        db.execute("""UPDATE catalog_items SET actors_json='["Actor"]' WHERE id=5""")
        db.execute("""UPDATE catalog_items SET scores_json='{"javdb":0}' WHERE id=7""")
        db.execute("UPDATE catalog_items SET fanart_path='anime.jpg' WHERE id=2")
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO cover_override(kind, key, url) VALUES('library', 'cat-anime', '/img/art.jpg')")

    response = client.get("/api/home", headers=admin)
    assert response.status_code == 200
    home = response.json()
    categories = {c["key"]: c for c in home["content_categories"]}
    posters = categories["western"]["posters"]
    assert [urlsplit(url).path for url in posters] == [f"/api/v1/media/thumb/{i}" for i in (5, 4, 7)]
    assert all(parse_qs(urlsplit(url).query)["tier"] == ["thumb_md"] for url in posters)
    assert categories["western"]["cover"] == posters[0]
    assert categories["western"]["has_custom_cover"] is False
    assert next(lib for lib in home["libraries"] if lib["key"] == "local")["posters"] == posters
    assert categories["anime"]["has_custom_cover"] is True
    assert categories["anime"]["cover"].startswith("/img/art.jpg?") and "sig=" in categories["anime"]["cover"]
    assert len(categories["anime"]["posters"]) == 1
    assert parse_qs(urlsplit(categories["anime"]["posters"][0]).query)["tier"] == ["fanart"]
    assert categories["clip"]["posters"] == [] and categories["clip"]["cover"] == ""
    assert client.get("/api/user/home", headers=admin).json()["content_categories"] == home["content_categories"]


def test_home_distinct_covers_and_local_cloud_archive_plugin(client, tmp_path):
    admin = login(client, "admin")
    ctx = client.app.state.ctx
    loc_dir = tmp_path / "local_jav"
    cld_dir = tmp_path / "cloud_jav"
    loc_dir.mkdir()
    cld_dir.mkdir()
    f_loc = loc_dir / "SSIS-777.mp4"
    f_cld = cld_dir / "SSIS-777.mp4"
    f_same1 = loc_dir / "ABP-100.mp4"
    f_same2 = loc_dir / "ABP-100-720p.mp4"
    for fp, sz in ((f_loc, 9000), (f_cld, 9000), (f_same1, 8000), (f_same2, 4000)):
        fp.write_bytes(b"x" * sz)

    with ctx.db.catalog_db() as db:
        db.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, read_only, config_json, created_at, updated_at) "
            "VALUES('loc_lib', '本地JAV', 'local', ?, 0, '{\"is_cloud_mount\":false}', '2026-12-12', '2026-12-12')",
            (str(loc_dir),),
        )
        db.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, read_only, config_json, created_at, updated_at) "
            "VALUES('cld_lib', '网盘JAV', 'local', ?, 1, '{\"is_cloud_mount\":true}', '2026-12-12', '2026-12-12')",
            (str(cld_dir),),
        )
        i1 = int(db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, poster_path, fanart_path, created_at, updated_at) "
            "VALUES('SSIS-777', 'SSIS-777', 'Backup Film', 'jav', 'p1.jpg', 'f1.jpg', '2026-12-12', '2026-12-12')"
        ).lastrowid)
        i2 = int(db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, poster_path, fanart_path, created_at, updated_at) "
            "VALUES('ABP-100', 'ABP-100', 'Local Dup Film', 'jav', 'p2.jpg', 'f2.jpg', '2026-12-12', '2026-12-12')"
        ).lastrowid)
        db.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, version_tags_json, created_at, updated_at) "
            "VALUES(?, 'loc_lib', 'local', ?, 9000, 1, '[\"1080P\"]', '2026-12-12', '2026-12-12')",
            (i1, str(f_loc)),
        )
        db.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, version_tags_json, created_at, updated_at) "
            "VALUES(?, 'cld_lib', 'local', ?, 9000, 1, '[\"1080P\"]', '2026-12-12', '2026-12-12')",
            (i1, str(f_cld)),
        )
        db.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, version_tags_json, created_at, updated_at) "
            "VALUES(?, 'loc_lib', 'local', ?, 8000, 1, '[\"1080P\"]', '2026-12-12', '2026-12-12')",
            (i2, str(f_same1)),
        )
        db.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, version_tags_json, created_at, updated_at) "
            "VALUES(?, 'loc_lib', 'local', ?, 4000, 1, '[\"720P\"]', '2026-12-12', '2026-12-12')",
            (i2, str(f_same2)),
        )

    # 1. /api/user/home assigns DISTINCT covers to loc_lib and cld_lib AND populates content_categories
    home = client.get("/api/user/home", headers=admin).json()
    lib_covers = {l["key"]: l["cover"] for l in home["libraries"]}
    assert lib_covers["loc_lib"] and lib_covers["cld_lib"]
    assert lib_covers["loc_lib"] != lib_covers["cld_lib"]
    assert any(c["key"] == "jav" and c["count"] == 2 and c["cover"] for c in home["content_categories"])

    assert client.put("/api/v1/plugins/local_cloud_archive", headers=admin, json={"enabled": True}).status_code == 200
    # 2. local_cloud_archive plugin auto-protects SSIS-777 (local+cloud dual backup) while keeping ABP-100 in wash!
    wash = client.get("/api/v1/quality/redundant", headers=admin).json()
    assert [g["canonical_key"] for g in wash["groups"]] == ["ABP-100"]
    assert wash["plugin_protected_count"] == 1
    wash_all = client.get("/api/v1/quality/redundant?include_protected=true", headers=admin).json()
    assert {g["canonical_key"] for g in wash_all["groups"]} == {"ABP-100", "SSIS-777"}

    # 3. Invoking DetailPage plugin action `archive_film` on ABP-100 immediately protects it from wash!
    act = client.post(
        "/api/v1/plugins/local_cloud_archive/actions/archive_film",
        headers=admin,
        json={"payload": {"canonical_key": "ABP-100"}},
    ).json()
    assert act["ok"] is True and act["result"]["archived"] is True
    wash_after = client.get("/api/v1/quality/redundant", headers=admin).json()
    assert wash_after["groups"] == []
    assert wash_after["plugin_protected_count"] == 2

    # 4. Unarchiving restores ABP-100 back to wash list
    uact = client.post(
        "/api/v1/plugins/local_cloud_archive/actions/unarchive_film",
        headers=admin,
        json={"payload": {"canonical_key": "ABP-100"}},
    ).json()
    assert uact["ok"] is True and uact["result"]["archived"] is False
    assert [g["canonical_key"] for g in client.get("/api/v1/quality/redundant", headers=admin).json()["groups"]] == ["ABP-100"]

    # Archive protection may succeed without permission to move a file.
    target = tmp_path / "archive"
    ctx.plugins.update_plugin("local_cloud_archive", config={"cloud_archive_dir": str(target)})

    def archive():
        response = client.post("/api/v1/plugins/local_cloud_archive/actions/archive_film", headers=admin,
                               json={"payload": {"canonical_key": "SSIS-777"}})
        assert response.status_code == 200 and response.json()["result"]["archived"]
        return response.json()["result"]

    assert archive()["moved_to"] == "" and f_cld.is_file() and not target.exists()
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET read_only=0 WHERE library_key='cld_lib'")
    target.mkdir()
    conflict = target / f_cld.name
    conflict.write_bytes(b"prior")
    assert archive()["moved_to"] == "" and conflict.read_bytes() == b"prior" and f_cld.is_file()
    safe = tmp_path / "new-archive"
    ctx.plugins.update_plugin("local_cloud_archive", config={"cloud_archive_dir": str(safe)})
    assert archive()["moved_to"] == (safe / f_cld.name).as_posix()
    assert not f_cld.exists() and (safe / f_cld.name).read_bytes() == b"x" * 9000


def test_director_facet_actor_age_chapters_compat_and_full_legacy_migration(client, tmp_path):
    import sqlite3

    admin = login(client, "admin")
    ctx = client.app.state.ctx

    # Build a synthetic legacy Amane directory with user_tags, is_favorite, translations.db (translations table), user.db (img_dims + name_pinyin)
    leg_dir = tmp_path / "amane-data"
    leg_user_dir = tmp_path / "amane-user-data"
    leg_dir.mkdir()
    leg_user_dir.mkdir()

    ac = sqlite3.connect(str(leg_dir / "amane.db"))
    ac.execute(
        "CREATE TABLE metadata(id INTEGER PRIMARY KEY, number TEXT, title TEXT, actors TEXT, studio TEXT, "
        "publisher TEXT, release TEXT, runtime INTEGER, tags TEXT, series TEXT, plot TEXT, directors TEXT, content_type TEXT)"
    )
    ac.execute("CREATE TABLE actors(id INTEGER PRIMARY KEY, name TEXT, gender TEXT, birthday TEXT, image_urls TEXT, is_favorite INTEGER DEFAULT 0)")
    ac.execute("CREATE TABLE metadata_actors(metadata_id INTEGER, actor_id INTEGER)")
    ac.execute("CREATE TABLE directors(id INTEGER PRIMARY KEY, name TEXT, is_favorite INTEGER DEFAULT 0)")
    ac.execute("CREATE TABLE metadata_directors(metadata_id INTEGER, director_id INTEGER)")
    ac.execute("CREATE TABLE studios(id INTEGER PRIMARY KEY, name TEXT, is_favorite INTEGER DEFAULT 0)")
    ac.execute("CREATE TABLE user_tags(id INTEGER PRIMARY KEY, name TEXT)")
    ac.execute("CREATE TABLE metadata_user_tags(metadata_id INTEGER, user_tag_id INTEGER)")
    ac.execute(
        "INSERT INTO metadata VALUES(101, 'MIDA-649', 'MIDA Test', '[\"石川澪\"]', 'MOODYZ', 'MOODYZ', "
        "'2026-06-03', 120, '[\"单体作品\"]', '精选系列', 'Plot', '[\"嵐山みちる\"]', 'jav')"
    )
    ac.execute(
        "INSERT INTO metadata VALUES(102, 'SSIS-888', 'Other Film', '[\"三上悠亜\"]', 'S1', 'S1', "
        "'2025-01-01', 120, '[\"单体作品\"]', '', 'Plot2', '[\"紋℃\"]', 'jav')"
    )
    ac.execute("INSERT INTO actors VALUES(1, '石川澪', 'female', '2002-03-20', '[\"https://img.example/mio.jpg\"]', 1)")
    ac.execute("INSERT INTO metadata_actors VALUES(101, 1)")
    ac.execute("INSERT INTO directors VALUES(1, '嵐山みちる', 1)")
    ac.execute("INSERT INTO metadata_directors VALUES(101, 1)")
    ac.execute("INSERT INTO studios VALUES(1, 'MOODYZ', 1)")
    ac.execute("INSERT INTO user_tags VALUES(1, '网友推荐')")
    ac.execute("INSERT INTO metadata_user_tags VALUES(101, 1)")
    ac.commit()
    ac.close()

    tc = sqlite3.connect(str(leg_dir / "translations.db"))
    tc.execute("CREATE TABLE translations(text_hash TEXT, target TEXT, field TEXT, prompt_hash TEXT, translation TEXT)")
    tc.execute("INSERT INTO translations VALUES('h1', 'zh_cn', 'title', 'p1', '中文标题1')")
    tc.execute("INSERT INTO translations VALUES('h2', 'zh_cn', 'plot', 'p1', '中文简介2')")
    tc.commit()
    tc.close()

    uc = sqlite3.connect(str(leg_user_dir / "user.db"))
    uc.execute("CREATE TABLE img_dims(url TEXT PRIMARY KEY, w INTEGER, h INTEGER, updated_at TEXT)")
    uc.execute("INSERT INTO img_dims VALUES('https://img.example/1.jpg', 800, 538, '2026-01-01')")
    uc.execute("CREATE TABLE name_pinyin(kind TEXT, name TEXT, initials TEXT, pinyin TEXT)")
    uc.execute("INSERT INTO name_pinyin VALUES('actor', '石川澪', 'scl', 'shichuanling')")
    uc.execute(
        "CREATE TABLE media_chapters(metadata_id INTEGER PRIMARY KEY, subtitle_sha256 TEXT, prompt_ver TEXT, "
        "summary TEXT, chapters_json TEXT, status TEXT, updated_at TEXT)"
    )
    uc.execute(
        "INSERT INTO media_chapters VALUES(101, 'sha1', 'v1', '剧情摘要测试', "
        "'[{\"idx\":1,\"start_ms\":1000,\"end_ms\":60000,\"kind\":\"plot\",\"title\":\"开篇\",\"detail\":\"细节\"}]', 'ok', '2026-12-08')"
    )
    uc.commit()
    uc.close()

    mig_res = ctx.migration.migrate(leg_dir, legacy_user_dir=leg_user_dir, include_resources=False, user_id=1)
    assert mig_res["ok"] is True

    # 1. Verify translations.db (translations table), user_tags, facet/actor favorites, img_dims & name_pinyin all migrated!
    with ctx.db.catalog_db() as cconn:
        assert cconn.execute("SELECT COUNT(*) FROM translation_cache").fetchone()[0] == 2
        m_row = cconn.execute("SELECT id, tags_json FROM catalog_items WHERE canonical_key = 'MIDA-649'").fetchone()
        assert m_row is not None
        m_id = int(m_row["id"])
        assert "网友推荐" not in json.loads(m_row["tags_json"] or "[]")
    with ctx.db.user_db() as uconn:
        assert uconn.execute(
            "SELECT COUNT(*) FROM personal_tags WHERE user_id=1 AND canonical_key='MIDA-649' "
            "AND name='网友推荐' AND removed=0 AND origin='legacy_amane'"
        ).fetchone()[0] == 1
        assert uconn.execute("SELECT COUNT(*) FROM img_dims").fetchone()[0] == 1
        assert uconn.execute("SELECT COUNT(*) FROM name_pinyin").fetchone()[0] == 1
        assert uconn.execute("SELECT COUNT(*) FROM actor_favorites WHERE actor_key='石川澪'").fetchone()[0] == 1
        dfav = uconn.execute("SELECT value_json FROM app_settings WHERE key='facet_favorites:1:director'").fetchone()
        assert dfav and "嵐山みちる" in json.loads(dfav["value_json"])

    # 2. Director facet filter returns ONLY MIDA-649 (NOT all films!)
    b_dir = client.get("/api/user/browse", params={"facet_kind": "director", "facet_name": "嵐山みちる"}, headers=admin).json()
    assert b_dir["total"] == 1
    assert [it["number"] for it in b_dir["items"]] == ["MIDA-649"]

    b_pub = client.get("/api/user/browse", params={"facet_kind": "publisher", "facet_name": "MOODYZ"}, headers=admin).json()
    assert b_pub["total"] == 1

    # 3. Item detail returns actor_details (avatar + shooting age 24岁 on 2026-06-03 for 2002-03-20 birthday) + has_chapters
    det = client.get(f"/api/user/item/{m_id}", headers=admin).json()
    assert det["has_chapters"] is True and det["chapter_count"] == 1
    assert len(det["actor_details"]) == 1
    assert det["actor_details"][0]["name"] == "石川澪"
    assert det["actor_details"][0]["age"] == 24
    assert det["actor_details"][0]["avatar"]

    # 4. Compat GET /api/user/chapters/{id} returns migrated chapters & POST /api/user/chapters/analyze works without 404!
    ch = client.get(f"/api/user/chapters/{m_id}", headers=admin).json()
    assert ch["ok"] is True and ch["status"] == "ok" and len(ch["chapters"]) == 1
    assert ch["summary"] == "剧情摘要测试"

    an = client.post("/api/user/chapters/analyze", headers=admin, json={"metadata_id": m_id, "force": False}).json()
    assert an["ok"] is True and an["status"] in ("ok", "no_plot")


def test_javdb_resilience_avbase_and_rule_migration(client):
    from server.scraper.adapters import AVBaseAdapter, JavDBAdapter, SourceBlockedError
    from server.scraper.engine import ScraperEngine
    from server.scraper.rule_packs import RulePackManager

    ctx = client.app.state.ctx
    rules = ctx.rule_packs
    key = "ABC-123"
    product = {
        "source": "DMM", "title": "Product title", "date": "2021-02-20T00:00:00Z",
        "maker": {"name": "Studio"}, "label": {"name": "Label"}, "series": {"name": "Series"},
        "iteminfo": {"description": " Synopsis ", "director": [{"name": "Director"}], "volume": "147分"},
        "thumbnail_url": "https://img.test/poster.jpg", "image_url": "https://img.test/full.jpg",
        "sample_image_urls": [
            {"l": "https://img.test/1.jpg", "s": "https://img.test/thumb.jpg"},
            {"s": "https://img.test/2.jpg"}, "https://img.test/3.jpg",
        ],
        "sample_movie_url": "https://img.test/trailer.mp4",
    }
    work = {
        "work_id": key, "title": " 作品名 ",
        "min_date": "Thu Feb 18 2021 09:00:00 GMT+0900 (Japan Standard Time)",
        "casts": [{"actor": {"name": "Actor"}}, {"actor": None}],
        "genres": [{"name": "Drama"}, None],
        "products": [{"image_url": "https://img.test/other.jpg"}, product],
    }

    def avbase_page(request):
        assert str(request.url) == f"https://www.avbase.net/works/{key}"
        payload = json.dumps({"props": {"pageProps": {"work": work}}})
        return httpx.Response(200, text=f'<script id="__NEXT_DATA__" type="application/json">\n{payload}</script>')

    transport = httpx.MockTransport(avbase_page)
    engine = ScraperEngine(ctx.db, rules, ctx.proxy_router, transport=transport)
    records, errors = engine.fetch_sources(key, only_sources=["avbase", "r18dev"])
    assert not errors and set(records) == {"avbase"}
    rec = records["avbase"]
    assert rec.source_url == f"https://www.avbase.net/works/{key}" and rec.number == key
    assert rec.title == rec.original_title == "作品名" and rec.plot == "Synopsis"
    assert rec.release_date == "2021-02-18" and rec.runtime_sec == 8820
    assert rec.actors == ["Actor"] and rec.tags == ["Drama"]
    assert (rec.studio, rec.publisher, rec.series, rec.director) == ("Studio", "Label", "Series", "Director")
    assert rec.poster_url == rec.fanart_url == product["image_url"]
    thumbnail = AVBaseAdapter.from_work(key, dict(work, products=[dict(product, image_url="")]))
    assert thumbnail.poster_url == thumbnail.fanart_url == product["thumbnail_url"]
    assert rec.extrafanart == [f"https://img.test/{n}.jpg" for n in (1, 2, 3)]
    assert rec.trailer_urls == [product["sample_movie_url"]]
    avbase = AVBaseAdapter(rules, ctx.proxy_router, transport=transport)
    work.pop("min_date")
    product["iteminfo"]["director"] = "Director"
    rec = avbase.fetch(key)
    assert rec.release_date == "2021-02-20" and rec.director == "Director"
    work.clear()
    assert avbase.fetch(key) is None

    domains = ["https://primary.test", "https://backup.test"]
    rules.active["sources"]["javdb"]["domains"] = domains
    calls = []

    def javdb_pages(request):
        calls.append((request.url.host, request.url.path))
        assert "locale=zh" in request.headers["cookie"] and "over18=1" in request.headers["cookie"]
        if request.url.host == "primary.test":
            return httpx.Response(403)
        if request.url.path == "/search":
            assert request.headers["referer"] == "https://backup.test/"
            if request.url.params["q"] == key:
                return httpx.Response(200, text='<strong class="current-title">Direct result</strong>')
            return httpx.Response(
                200, text='<a href="/v/abc"><strong>ABC-456</strong></a>',
                headers={"Set-Cookie": "search_seen=1; Path=/"},
            )
        assert request.url.path == "/v/abc" and "search_seen=1" in request.headers["cookie"]
        assert request.headers["referer"] == "https://backup.test/search?q=ABC-456&f=all"
        return httpx.Response(403, text="Login required")

    javdb = JavDBAdapter(rules, ctx.proxy_router, transport=httpx.MockTransport(javdb_pages))
    assert javdb.fetch(key).title == "Direct result"
    assert calls == [("primary.test", "/search")] * 2 + [("backup.test", "/search")]
    assert javdb.fetch("ABC-456") is None
    assert calls.count(("backup.test", "/v/abc")) == 2

    def challenged_detail(request):
        calls.append(request.url.path)
        if request.url.path == "/search":
            return httpx.Response(200, text='<a href="/v/abc"><strong>ABC-123</strong></a>')
        return httpx.Response(403, headers={"cf-mitigated": "challenge"})

    calls.clear()
    guarded = JavDBAdapter(rules, ctx.proxy_router, transport=httpx.MockTransport(challenged_detail))
    with pytest.raises(SourceBlockedError) as challenge:
        guarded.fetch(key)
    assert challenge.value.is_cloudflare and calls == ["/search", "/v/abc"]

    # Exercise classification and the engine's real circuit breaker on separate first failures.
    for headers, body, expected in [
        ({}, "Forbidden", "degraded"),
        ({"cf-mitigated": "Managed"}, "", "tripped"),
        ({}, "Just a moment...", "tripped"),
    ]:
        calls.clear()

        def blocked(request):
            calls.append(request.url.host)
            return httpx.Response(403, headers=headers, text=body)

        engine = ScraperEngine(ctx.db, rules, ctx.proxy_router, transport=httpx.MockTransport(blocked))
        engine.breaker.reset("javdb")
        _, errors, telemetry = engine.fetch_sources_with_telemetry(key, only_sources=["javdb"])
        assert "javdb" in errors
        health = next(s for s in engine.breaker.snapshot_all() if s["source_id"] == "javdb")
        assert health["state"] == expected and health["consecutive_failures"] == 1
        if expected == "tripped":
            assert telemetry[0]["status"] == "blocked_tripped"
            assert not engine.breaker.is_available("javdb")
            assert calls == ["primary.test"]  # No retry or mirror after a challenge.
        else:
            assert telemetry[0]["status"] == "degraded" and engine.breaker.is_available("javdb")
            assert calls == ["primary.test"] * 2 + ["backup.test"] * 2

    old = {
        "schema_version": 1, "pack_name": "avera-official-default", "version": "2026.12.09.1",
        "sources": {
            "javdb": {"domains": domains, "enabled": False, "tier": 0},
            "r18dev": {"tier": 0, "enabled": True, "domains": ["https://custom.test"]},
        },
        "field_priority": {
            "title": ["jav321", "r18dev", "javdb"], "plot": ["javbus"], "community_score": ["r18dev"],
        },
    }
    rules.hot_reload(old)
    ctx.scraper.breaker.record_failure("r18dev", "stale", immediate_trip=True)
    upgraded = RulePackManager(ctx.db)
    pack = upgraded.active
    assert pack["version"] == upgraded.list_history()[0]["version"] == upgraded._load_builtin()["version"]
    assert pack["sources"]["avbase"]["tier"] == 0 and pack["sources"]["avbase"]["enabled"]
    assert pack["sources"]["javdb"] == old["sources"]["javdb"]
    assert pack["field_priority"] == {
        "title": ["jav321", "avbase", "r18dev", "javdb"], "plot": ["javbus"], "community_score": ["r18dev"],
    }
    r18 = pack["sources"]["r18dev"]
    # The upgrade must preserve an existing explicit opt-in, tier and custom host.
    assert r18 == {"tier": 0, "enabled": True, "domains": ["https://custom.test"]}
    assert RulePackManager(ctx.db).active == pack
    health = {s["source_id"]: s for s in ctx.scraper.breaker.snapshot_all()}
    assert health["javdb"]["state"] == "tripped"
    r18_health = health["r18dev"]
    assert r18_health["state"] == "tripped" and r18_health["last_error"] == "stale"
    assert r18_health["consecutive_failures"] > 0 and r18_health["cooldown_until"] > 0


def test_scraper_center_controls_pipeline_outcome_and_recent_sort_by_created_at(client):
    admin = login(client, "admin")
    ctx = client.app.state.ctx

    # 1. GET /api/v1/scraper/sources/health exposes named sources_meta + health_by_source + field_priority
    h = client.get("/api/v1/scraper/sources/health", headers=admin).json()
    meta_by_id = {s["source_id"]: s for s in h["sources_meta"]}
    assert "javbus" in meta_by_id and "giga" in meta_by_id
    assert meta_by_id["giga"]["label"] and "field_priority" in h

    # 2. PUT /api/v1/scraper/sources/javbus toggles enabled & PUT /api/v1/scraper/field-priority hot-reloads
    upd = client.put("/api/v1/scraper/sources/javbus", headers=admin, json={"enabled": False}).json()
    assert upd["ok"] is True and upd["source"]["enabled"] is False
    h2 = client.get("/api/v1/scraper/sources/health", headers=admin).json()
    assert next(s for s in h2["sources_meta"] if s["source_id"] == "javbus")["enabled"] is False
    # Restore enabled=True
    client.put("/api/v1/scraper/sources/javbus", headers=admin, json={"enabled": True})

    fp = client.put("/api/v1/scraper/field-priority", headers=admin, json={"field_priority": {"title": ["javbus", "javdb"]}}).json()
    assert fp["ok"] is True and fp["field_priority"]["title"] == ["javbus", "javdb"]

    # 3. Pipeline status surfaces triage outcome accurately (NOT fake 'done') + library_monitors
    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO ingest_pipeline_jobs(canonical_key, library_key, file_path, has_nfo, is_non_standard, "
            "stage, state, stage_results_json, attempts, last_error, created_at, updated_at, finished_at) "
            "VALUES('SPSG-06', 'lib-4', '/media/giga/SPSG-06.mp4', 0, 0, 4, 'done', ?, 1, '', '2026-12-12T13:39:39Z', '2026-12-12T13:39:45Z', '2026-12-12T13:39:45Z')",
            (json.dumps({"stage1": {"scraped": False, "triage_routed": True, "scrape_error": "线上数据源未收录 SPSG-06"}}),),
        )
    st = client.get("/api/v1/ingest/pipeline/status", headers=admin).json()
    assert st["ok"] is True and isinstance(st["library_monitors"], list)
    job = next(j for j in st["recent_jobs"] if j["canonical_key"] == "SPSG-06")
    assert job["outcome"] == "triage"
    assert "SPSG-06" in job["scrape_error"]

    # 4. 'recent' sort orders strictly by created_at DESC (old film updated later must NOT push down newly ingested film!)
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('OLD-001', 'OLD-001', 'Old Film', 'jav', '2026-01-01T00:00:00Z', '2026-12-12T23:59:59Z')"
        )
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('NEW-002', 'NEW-002', 'Brand New Film', 'jav', '2026-12-12T20:00:00Z', '2026-12-12T20:00:01Z')"
        )
    br = client.get("/api/user/browse", params={"sort": "recent", "limit": 5}, headers=admin).json()
    nums = [it["number"] for it in br["items"]]
    assert nums.index("NEW-002") < nums.index("OLD-001")


def test_chapter_thumbs_story_compat_and_full_library_subtitle_workbench(client, tmp_path):
    from PIL import Image

    admin = login(client, "admin")
    ctx = client.app.state.ctx

    # Create a real local fanart image so chapter/story frame fallback serves 200 image/jpeg
    fanart = ctx.settings.assets_dir / "same013_fanart.jpg"
    Image.linear_gradient("L").resize((640, 360)).convert("RGB").save(fanart, format="JPEG")

    with ctx.db.catalog_db() as cconn:
        iid = int(
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, content_type, fanart_path, created_at, updated_at) "
                "VALUES('SAME-013', 'SAME-013', 'Story Test Film', 'jav', ?, '2026-12-12T10:00:00Z', '2026-12-12T10:00:00Z')",
                (str(fanart),),
            ).lastrowid
        )
    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO media_chapters(canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at) "
            "VALUES('SAME-013', 'sha-same', 'v1', '潜入调查故事摘要', ?, 'ok', '2026-12-12T10:00:00Z')",
            (
                json.dumps([
                    {"idx": 1, "start_ms": 26000, "end_ms": 260000, "kind": "plot", "title": "潜入开端", "detail": "夜色潜入", "thumb_ms": 53000},
                    {"idx": 2, "start_ms": 339000, "end_ms": 500000, "kind": "nsfw", "title": "真相揭晓", "detail": "高潮对峙", "thumb_ms": 380000},
                ], ensure_ascii=False),
            ),
        )
        uconn.execute(
            "INSERT INTO subtitle_owned(canonical_key, filename, source, provider, created_at) "
            "VALUES('SAME-013', 'SAME-013.zh.srt', 'online', 'xunlei', '2026-12-12T10:00:00Z')"
        )

    # 1. GET /api/user/chapters/{id} populates real thumb URLs & /thumb/1 returns 200 image!
    ch = client.get(f"/api/user/chapters/{iid}", headers=admin).json()
    assert ch["ok"] is True and len(ch["chapters"]) == 2
    assert ch["chapters"][0]["thumb"].startswith(f"/api/user/chapters/{iid}/thumb/1")
    r_th = client.get(ch["chapters"][0]["thumb"], headers=admin)
    assert r_th.status_code == 200 and r_th.headers["content-type"].startswith("image/")

    # 2. GET /api/user/story/{id}?style=ultimate returns usable visual novel pages + 200 frame!
    st = client.get(f"/api/user/story/{iid}?style=ultimate", headers=admin).json()
    assert st["ok"] is True and len(st["pages"]) == 2
    assert st["pages"][0]["title"] and st["pages"][0]["narration"]
    assert len(st["pages"][0]["frames"]) == 3
    r_fr = client.get(st["pages"][0]["frames"][0], headers=admin)
    assert r_fr.status_code == 200 and r_fr.headers["content-type"].startswith("image/")

    # 3. Full-library subtitle workbench endpoints: health search + global owned ledger
    hl = client.get("/api/v1/subtitles/health?q=SAME-013", headers=admin).json()
    assert hl["total"] >= 1 and hl["with_sub"] >= 1
    assert any(it["canonical_key"] == "SAME-013" and it["status"] == "ok" for it in hl["items"])

    ow = client.get("/api/v1/subtitles/owned", headers=admin).json()
    assert ow["total"] >= 1 and any(it["canonical_key"] == "SAME-013" for it in ow["items"])


def test_actor_alias_search_content_type_wardrobe_contrast_radar_and_subtitle_scoring(client, tmp_path):
    from server.ai.subtitle_providers import content_score
    from server.ai.subtitles import SubtitleCue

    admin = login(client, "admin")
    ctx = client.app.state.ctx

    loc_dir = tmp_path / "media_rw"
    loc_dir.mkdir()
    vid = loc_dir / "MIDA-649.mp4"
    vid.write_bytes(b"0" * 1024)
    # Two sidecar subtitles: JP vs CN -> multi-subtitle priority MUST prefer CN!
    (loc_dir / "MIDA-649.jpn.srt").write_text(
        "1\n00:00:01,000 --> 00:00:04,000\nこんにちは、今日はいい天気ですね\n", encoding="utf-8"
    )
    cn_lines = []
    for i in range(1, 36):
        s_sec = i * 60
        h, r = divmod(s_sec, 3600)
        m, s = divmod(r, 60)
        cn_lines.append(f"{i}\n{h:02d}:{m:02d}:{s:02d},000 --> {h:02d}:{m:02d}:{s+3:02d},000\n这是第{i}句完整中文对白测试内容\n")
    (loc_dir / "MIDA-649.chs.srt").write_text("\n".join(cn_lines), encoding="utf-8")

    with ctx.db.catalog_db() as db:
        db.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, read_only, config_json, created_at, updated_at) "
            "VALUES('rw_lib', '本地JAV', 'local', ?, 0, '{\"is_cloud_mount\":false}', '2026-12-12', '2026-12-12')",
            (str(loc_dir),),
        )
        aid_tsubomi = int(db.execute(
            "INSERT INTO actors(canonical_name, aliases_json, gender, birthday, avatar_path, bio_json, updated_at) "
            "VALUES('つぼみ', '[\"Tsubomi\", \"蕾\"]', 'female', '1987-12-25', 'https://img.example/tsubomi.jpg', "
            "'{\"height\":160,\"bust\":84,\"waist\":58,\"hip\":85,\"cup\":\"D\"}', '2026-12-12')"
        ).lastrowid)
        aid_west = int(db.execute(
            "INSERT INTO actors(canonical_name, aliases_json, gender, birthday, avatar_path, bio_json, updated_at) "
            "VALUES('Western Star', '[]', 'female', '', '', '{\"height\":0}', '2026-12-12')"
        ).lastrowid)
        i1 = int(db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, fanart_path, extrafanart_json, created_at, updated_at) "
            "VALUES('MIDA-649', 'MIDA-649', '黑丝OL女上司测试1', 'jav', '[\"つぼみ\"]', '[\"黑丝\", \"OL\", \"女上司\"]', "
            "'p1.jpg', 'f1.jpg', '[\"https://img.example/s1.jpg\", \"https://img.example/s2.jpg\"]', '2026-12-12', '2026-12-12')"
        ).lastrowid)
        i2 = int(db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, fanart_path, extrafanart_json, created_at, updated_at) "
            "VALUES('MIDA-650', 'MIDA-650', '丝袜OL女上司测试2', 'jav', '[\"つぼみ\"]', '[\"丝袜\", \"办公室\"]', "
            "'p2.jpg', 'f2.jpg', '[\"https://img.example/s3.jpg\", \"https://img.example/s4.jpg\"]', '2026-12-12', '2026-12-12')"
        ).lastrowid)
        i_west = int(db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, created_at, updated_at) "
            "VALUES('WEST-001', 'WEST-001', 'Western Film', 'western', '[\"Western Star\"]', '[]', '2026-12-12', '2026-12-12')"
        ).lastrowid)
        db.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?), (?, ?), (?, ?)", (i1, aid_tsubomi, i2, aid_tsubomi, i_west, aid_west))
        db.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, version_tags_json, created_at, updated_at) "
            "VALUES(?, 'rw_lib', 'local', ?, 1024, 1, '[\"1080P\"]', '2026-12-12', '2026-12-12')",
            (i1, str(vid)),
        )

    # 1. Searching actor alias "蕾" matches つぼみ in suggest, browse, AND actors!
    sug = client.get("/api/user/suggest", params={"q": "蕾", "types": "film,actor"}, headers=admin).json()
    assert any(it["type"] == "actor" and it["name"] == "つぼみ" and it.get("alias") == "蕾" for it in sug["items"])
    assert any(it["type"] == "film" and it["number"] == "MIDA-649" for it in sug["items"])
    br = client.get("/api/user/browse", params={"q": "蕾"}, headers=admin).json()
    assert br["total"] >= 2 and any(it["number"] == "MIDA-649" for it in br["items"])

    # 2. Actors content_type isolation + numeric sort (mixed height=160 and height=0 must NOT crash 500!)
    jav_actors = client.get("/api/user/actors", params={"content_type": "jav", "gender": "female", "sort_by": "height"}, headers=admin).json()
    assert [a["name"] for a in jav_actors["items"]] == ["つぼみ"]
    all_actors = client.get("/api/user/actors", params={"sort_by": "height"}, headers=admin).json()
    assert len(all_actors["items"]) >= 2

    # 3. Actor detail wardrobe, contrast-box, sns, AND radar follow toggle all work (0 404s!)
    wd = client.get(f"/api/user/actors/{aid_tsubomi}/wardrobe", headers=admin).json()
    assert wd["ok"] is True and len(wd["items"]) >= 1
    cb = client.get(f"/api/user/actors/{aid_tsubomi}/contrast-box?count=6", headers=admin).json()
    assert cb["ok"] is True and len(cb["pairs"]) >= 1
    sns = client.get(f"/api/user/actors/{aid_tsubomi}/sns", headers=admin).json()
    assert sns["ok"] is True

    rf = client.post("/api/user/radar/follow", headers=admin, json={"actor_id": aid_tsubomi, "action": "add"}).json()
    assert rf["ok"] is True and rf["followed"] is True
    det = client.get(f"/api/user/actors/{aid_tsubomi}", headers=admin).json()
    assert det["radar_followed"] is True and det["measurements"] == "B84-W58-H85"
    rf2 = client.post("/api/user/radar/follow", headers=admin, json={"actor_id": aid_tsubomi, "action": "remove"}).json()
    assert rf2["ok"] is True and rf2["followed"] is False

    # 4. Multi-subtitle priority prefers CN sidecar over JP sidecar!
    cues, _sha, _ao, sub_used = ctx.subtitles.load_cues_with_source("MIDA-649")
    assert len(cues) == 35 and sub_used["filename"] == "MIDA-649.chs.srt"

    # 5. Subtitle content_score caps severely gapped subtitle (seg_empty_run >= 3) at 45 with clear reasons!
    gapped_cues = [SubtitleCue(i, i * 2000, i * 2000 + 1500, "开头中文字幕台词") for i in range(1, 20)]
    cs_gap = content_score(gapped_cues, 0.8, film_sec=3600.0, lang_tag="chs")
    assert cs_gap["content"] <= 45 and cs_gap["seg_empty_run"] >= 3
    assert any("缺漏" in r for r in cs_gap["reasons"])

    # 6. Providers endpoint returns all 3 built-in providers under both `providers` & `items`
    pr = client.get("/api/v1/subtitles/providers", headers=admin).json()
    assert {p["id"] for p in pr["providers"]} >= {"xunlei", "javzimu", "avsubtitles"}
    assert len(pr["items"]) == len(pr["providers"])


def test_fanart_serving_story_cache_subtitle_health_cloud_watch_wardrobe_and_radar(client, tmp_path):
    from io import BytesIO
    from PIL import Image
    from server.ai.subtitle_providers import match_confidence

    admin = login(client, "admin")
    ctx = client.app.state.ctx

    # 1. Distinct portrait poster (200x300) vs landscape fanart (640x360)
    poster_p = tmp_path / "same_poster.jpg"
    fanart_p = tmp_path / "same_fanart.jpg"
    Image.new("RGB", (200, 300), color=(40, 120, 220)).save(poster_p, format="JPEG")
    Image.new("RGB", (640, 360), color=(220, 80, 140)).save(fanart_p, format="JPEG")

    cloud_dir = tmp_path / "cloud_mock"
    cloud_dir.mkdir()
    sub_dir = cloud_dir / "2026-12"
    sub_dir.mkdir()

    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, read_only, config_json, created_at, updated_at) "
            "VALUES('cloud_1', '网盘模拟', 'local', ?, 1, '{\"is_cloud_mount\":true}', '2026-12-12', '2026-12-12')",
            (str(cloud_dir),),
        )
        aid = int(cconn.execute(
            "INSERT INTO actors(canonical_name, aliases_json, gender, birthday, avatar_path, bio_json, updated_at) "
            "VALUES('白峰ミウ', '[\"白峰美羽\"]', 'female', '1997-02-16', ?, "
            "'{\"birthplace\":\"福冈县\",\"overview\":\"日本知名演员简介测试\",\"tagline\":\"高挑气质代表\"}', '2026-12-12')",
            (str(poster_p),),
        ).lastrowid)
        i_jav = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, fanart_path, extrafanart_json, created_at, updated_at) "
            "VALUES('SAME-888', 'SAME-888', 'OL黑丝测试1', 'jav', '[\"白峰ミウ\"]', '[\"OL\",\"黑丝\"]', ?, ?, ?, '2026-12-12', '2026-12-12')",
            (str(poster_p), str(fanart_p), json.dumps([str(fanart_p)])),
        ).lastrowid)
        i_jav2 = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, fanart_path, extrafanart_json, created_at, updated_at) "
            "VALUES('SAME-889', 'SAME-889', 'OL黑丝测试2', 'jav', '[\"白峰ミウ\"]', '[\"OL\",\"丝袜\"]', ?, ?, '[]', '2026-12-12', '2026-12-12')",
            (str(poster_p), str(fanart_p)),
        ).lastrowid)
        i_cn = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('CN-SELFIE-1', 'CN-SELFIE-1', '国产自拍原生中文', 'cn_selfie', '2026-12-12', '2026-12-12')"
        ).lastrowid)
        cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?), (?, ?)", (i_jav, aid, i_jav2, aid))

    # Allow tmp_path images via path_mapper/assets check (copy to assets/posters or verify via media/thumb)
    # Copy images inside settings.assets_dir so _is_allowed_local_image permits them
    a_poster = ctx.settings.assets_dir / "posters" / "same_poster.jpg"
    a_fanart = ctx.settings.assets_dir / "stills" / "same_fanart.jpg"
    a_poster.parent.mkdir(parents=True, exist_ok=True)
    a_fanart.parent.mkdir(parents=True, exist_ok=True)
    a_poster.write_bytes(poster_p.read_bytes())
    a_fanart.write_bytes(fanart_p.read_bytes())
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "UPDATE catalog_items SET poster_path = ?, fanart_path = ?, extrafanart_json = ? WHERE id IN (?, ?)",
            (str(a_poster), str(a_fanart), json.dumps([str(a_fanart)]), i_jav, i_jav2),
        )

    # 1. Verify /media/thumb tier=fanart & tier=orig serve landscape 640x360 fanart, while thumb_md serves portrait poster!
    urls = ctx.sign_media_urls(i_jav)
    assert "tier=fanart" in urls["thumb_orig"]
    r_fan = client.get(urls["thumb_orig"])
    assert r_fan.status_code == 200
    with Image.open(BytesIO(r_fan.content)) as im_fan:
        assert im_fan.width > im_fan.height
    r_pos = client.get(urls["thumb_md"])
    assert r_pos.status_code == 200
    with Image.open(BytesIO(r_pos.content)) as im_pos:
        assert im_pos.height > im_pos.width

    # 2. Subtitle health counts analyzed chapters as ok, excludes cn_selfie as native_cn, and supports content_type filter!
    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO media_chapters(canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at) "
            "VALUES('SAME-888', 'sha1', 'v1', '测试摘要', ?, 'ok', '2026-12-12')",
            (json.dumps([{"idx": 1, "start_ms": 1000, "end_ms": 60000, "kind": "plot", "title": "开篇", "detail": "原始一句概要"}]),),
        )
    h_all = client.get("/api/v1/subtitles/health", params={"status": "none"}, headers=admin).json()
    assert h_all["native_cn"] >= 1
    assert not any(it["canonical_key"] == "CN-SELFIE-1" for it in h_all["items"])
    assert not any(it["canonical_key"] == "SAME-888" for it in h_all["items"])
    assert any(it["canonical_key"] == "SAME-889" for it in h_all["items"])
    h_jav = client.get("/api/v1/subtitles/health", params={"status": "none", "content_type": "jav"}, headers=admin).json()
    assert any(it["canonical_key"] == "SAME-889" for it in h_jav["items"])

    # 3. Subtitle Stage-1 match_confidence capped <= 82 (never 100 before content verification!)
    sc_meta, _reasons = match_confidence("SAME-889", "OL黑丝测试2", {"name": "SAME-889 OL黑丝测试2.chs.srt", "lang_tag": "chs"})
    assert sc_meta <= 82

    # 4. Story LLM failure (e.g. Gemini content filter -> novelized=False) is NEVER persisted into story_scripts!
    orig_is_cfg = ctx.llm.is_configured
    orig_chat = ctx.llm.chat_complete
    ctx.llm.is_configured = lambda _t="": True
    ctx.llm.chat_complete = lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("当前模型因内容安全策略拦截了剧情改写"))
    try:
        st = ctx.subtitles.get_or_generate_story("SAME-888", style="ultimate")
    finally:
        ctx.llm.is_configured = orig_is_cfg
        ctx.llm.chat_complete = orig_chat
    assert st["ok"] is True and st["novelized"] is False and st["cached"] is False
    assert "安全策略" in str(st.get("warning") or "")
    with ctx.db.user_db() as uconn:
        assert uconn.execute("SELECT COUNT(*) FROM story_scripts WHERE canonical_key = 'SAME-888'").fetchone()[0] == 0

    # 5. Actor wardrobe returns cover & preview_urls; Radar follow & sync work without 500!
    wd = client.get(f"/api/user/actors/{aid}/wardrobe", headers=admin).json()
    assert wd["ok"] is True and len(wd["items"]) >= 1
    assert wd["items"][0].get("cover")

    rf = client.post("/api/user/radar/follow", headers=admin, json={"actor_id": aid, "action": "add"}).json()
    assert rf["ok"] is True and rf["followed"] is True
    rd = client.get("/api/user/radar", headers=admin).json()
    assert any(f.get("actor_name") == "白峰ミウ" for f in rd["follows"])

    # Pool decide accepts both canonical and alias decisions ('wanted'/'ignored'/'skipped')
    assert ctx.pool._normalize_decision("wanted") == "want"
    assert ctx.pool._normalize_decision("ignored") == "tombstone"
    assert ctx.pool._normalize_decision("skipped") == "defer"

    # 6. Cloud adaptive ring auto-watch baseline runs cleanly and reports monitor health!
    cw = ctx.ingest_pipeline.run_incremental_cloud_watch(force=True, start_async=False)
    assert cw["ok"] is True and cw["libraries_checked"] >= 1
    pst = client.get("/api/v1/ingest/pipeline/status", headers=admin).json()
    mon = next(m for m in pst["library_monitors"] if m["library_key"] == "cloud_1")
    assert mon["monitor_mode"] in ("cloud_low_qps", "cloud_adaptive_ring")
    assert mon["monitor_status"] in ("healthy", "watching")


def test_legacy_sns_wardrobe_portrait_radar_and_deep_cloud_adaptive_watch(client, tmp_path):
    import os
    from io import BytesIO
    from PIL import Image
    from server.ai.search_and_curate import detect_noise

    admin = login(client, "admin")
    ctx = client.app.state.ctx

    # Landscape still/cover with realistic textured face + white shirt + dark suit jacket (passes edge & garment visual gates!)
    im = Image.new("RGB", (800, 538), color=(215, 222, 232))
    for y in range(40, 510):
        for x in range(420, 700):
            if y < 175 and 490 <= x <= 630:
                # Face skin with subtle texture
                d = ((x * 7 + y * 13) % 24) - 12
                im.putpixel((x, y), (min(255, 220 + d), min(255, 172 + d), min(255, 146 + d)))
            elif 175 <= y < 380:
                # OL white shirt center + dark navy/black suit jacket lapels with edge detail
                if 525 <= x <= 595:
                    v = 242 if (x + y) % 5 else 190
                    im.putpixel((x, y), (v, v, v))
                else:
                    v = 22 if (x + y) % 4 else 68
                    im.putpixel((x, y), (v, v + 4, v + 12))
            else:
                v = 18 if (x + y) % 4 else 58
                im.putpixel((x, y), (v, v, v + 6))
    a_fan = ctx.settings.assets_dir / "stills" / "ol_wardrobe_fanart.jpg"
    a_fan.parent.mkdir(parents=True, exist_ok=True)
    im.save(a_fan, format="JPEG")

    cloud_root = tmp_path / "cloud_deep"
    nested = cloud_root / "2026" / "12" / "MIDA-901"
    nested.mkdir(parents=True)

    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, read_only, config_json, created_at, updated_at) "
            "VALUES('cloud_deep', '深层网盘测试', 'local', ?, 1, '{\"is_cloud_mount\":true}', '2026-12-13', '2026-12-13')",
            (str(cloud_root),),
        )
        aid = int(cconn.execute(
            "INSERT INTO actors(canonical_name, aliases_json, gender, birthday, avatar_path, bio_json, updated_at) "
            "VALUES('明里つむぎ', '[\"明里紬\"]', 'female', '1998-03-31', ?, '{}', '2026-12-13')",
            (str(a_fan),),
        ).lastrowid)
        i1 = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, fanart_path, extrafanart_json, created_at, updated_at) "
            "VALUES('IPX-901', 'IPX-901', '职场OL女上司黑丝测试', 'jav', '[\"明里つむぎ\"]', '[\"OL\",\"女上司\",\"黑丝\"]', ?, ?, ?, '2026-12-13', '2026-12-13')",
            (str(a_fan), str(a_fan), json.dumps([str(a_fan)])),
        ).lastrowid)
        cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?)", (i1, aid))

    # 1. Official SNS auto-discovery returns minnano + x + instagram, and POST saves verified official handle!
    sns1 = client.get(f"/api/user/actors/{aid}/sns", headers=admin).json()
    plats = {lk["platform"] for lk in (sns1.get("links") or [])}
    assert {"minnano", "x", "instagram"} <= plats
    p_sns = client.post(
        f"/api/user/actors/{aid}/sns",
        headers=admin,
        json={"platform": "x", "url": "https://x.com/akari_tsumugi", "handle": "@akari_tsumugi"},
    ).json()
    assert p_sns["ok"] is True
    sns2 = client.get(f"/api/user/actors/{aid}/sns", headers=admin).json()
    x_link = next(lk for lk in sns2["links"] if lk["platform"] == "x")
    assert x_link["verified"] == 1 and "akari_tsumugi" in x_link["url"]

    # 2. 1:1 Legacy Wardrobe returns 2:3 vertical portrait_url & GET /api/user/vision/portrait renders vertical 2:3 JPEG!
    wd = client.get(f"/api/user/actors/{aid}/wardrobe", headers=admin).json()
    assert wd["ok"] is True and len(wd.get("outfits") or []) >= 1
    out0 = wd["outfits"][0]
    assert out0["cover"] and out0.get("stills")
    r_port = client.get(out0["cover"])
    assert r_port.status_code == 200
    with Image.open(BytesIO(r_port.content)) as pim:
        assert pim.height > pim.width  # 2:3 vertical portrait crop!

    # 3. 1:1 Legacy Radar: noise funnel + full bucketed response + actor state endpoint
    assert "前缀" in detect_noise("OFJE-456", "Best Collection", runtime=240)
    assert not detect_noise("IPX-999", "Normal Title", runtime=240)
    assert "超长" in detect_noise("IPX-999", "Normal Title", runtime=241)
    assert detect_noise("IPX-999", "单人正片", runtime=120) == ""

    ctx.search_curate.follow_actor("明里つむぎ")
    ctx.search_curate.ingest_radar_candidate(
        actor_key="明里つむぎ",
        canonical_key="IPX-999",
        title="新作预告测试",
        release_date="2027-01-15",
        source="avbase",
        runtime_sec=7200,
    )
    rd = client.get("/api/user/radar?tab=all", headers=admin).json()
    assert rd["ok"] is True and "tab_counts" in rd and "sync_state" in rd and "providers" in rd
    assert rd["tab_counts"]["upcoming"] >= 1
    ra = client.get(f"/api/user/radar/actor/{aid}", headers=admin).json()
    assert ra["ok"] is True and ra["following"] is True

    # 4. Tiered Adaptive Cloud Watch: pins hot dir + discovers brand-new video 3 levels deep!
    pin_r = client.put("/api/v1/libraries/cloud_deep/watch-hot-dirs", headers=admin, json={"pinned_hot_dirs": ["2026/12"]}).json()
    assert pin_r["ok"] is True and "2026/12" in pin_r["pinned_hot_dirs"]
    # Build baseline across nested dirs (depth <= 4)
    ctx.ingest_pipeline.run_incremental_cloud_watch(force=True, start_async=False)
    # Drop a brand-new video 3 levels deep & bump nested dir mtime
    new_vid = nested / "MIDA-901.mp4"
    new_vid.write_bytes(b"\x00" * 2048)
    future_t = os.path.getmtime(nested) + 120
    os.utime(nested, (future_t, future_t))
    cw2 = ctx.ingest_pipeline.run_incremental_cloud_watch(force=True, start_async=False)
    assert cw2["ok"] is True
    pst = client.get("/api/v1/ingest/pipeline/status?adaptive=1", headers=admin).json()
    mon = next(m for m in pst["library_monitors"] if m["library_key"] == "cloud_deep")
    assert mon["monitor_mode"] == "cloud_adaptive_ring"
    assert mon["indexed_dirs"] >= 3 and "2026/12" in (mon.get("pinned_hot_dirs") or [])


def test_home_category_rows_photo_dedup_wardrobe24_and_still_styles(client, tmp_path):
    """Regression: Home category_rows sync, 2-stage perceptual photo dedup, 24-profile wardrobe & per-still style breakdown."""
    from io import BytesIO
    from PIL import Image, ImageDraw
    from server.ai.vision import WARDROBE_PROFILES, _classify_still_styles, _extract_visual_features
    from server.domains.discovery import _calc_photo_fp_bytes, _is_visual_dup

    admin = login(client, "admin")
    ctx = client.app.state.ctx
    assert len(WARDROBE_PROFILES) >= 24

    # Create two distinct textured still images + a border-cropped duplicate of still 1
    def _make_img(seed_rgb, accent_rgb, size=(640, 480)):
        im = Image.new("RGB", size, seed_rgb)
        dr = ImageDraw.Draw(im)
        dr.rectangle([60, 40, size[0] - 60, size[1] - 40], fill=accent_rgb)
        dr.ellipse([size[0] // 3, size[1] // 4, size[0] * 2 // 3, size[1] * 3 // 4], fill=(235, 195, 175))
        dr.rectangle([size[0] // 3, size[1] // 2, size[0] * 2 // 3, size[1] - 50], fill=(25, 30, 55))
        buf = BytesIO()
        im.save(buf, format="JPEG", quality=92)
        return buf.getvalue()

    img1_bytes = _make_img((30, 35, 65), (210, 140, 80))
    # Border-cropped + slightly recompressed copy of img1 (must be detected as visual dup!)
    with Image.open(BytesIO(img1_bytes)) as im1:
        im1_crop = im1.crop((18, 14, im1.width - 18, im1.height - 14)).resize((580, 440))
        buf_dup = BytesIO()
        im1_crop.save(buf_dup, format="JPEG", quality=75)
        img1_dup_bytes = buf_dup.getvalue()

    img2_bytes = _make_img((235, 240, 245), (40, 110, 210))
    fp1 = _calc_photo_fp_bytes(img1_bytes)
    fp1_dup = _calc_photo_fp_bytes(img1_dup_bytes)
    fp2 = _calc_photo_fp_bytes(img2_bytes)
    assert _is_visual_dup(fp1, fp1_dup) is True
    assert _is_visual_dup(fp1, fp2) is False

    s1 = tmp_path / "still_warm.jpg"
    s2 = tmp_path / "still_cool.jpg"
    s1.write_bytes(img1_bytes)
    s2.write_bytes(img2_bytes)

    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, created_at, updated_at) "
            "VALUES('lib_cat_test', '分类测试盘', 'local', ?, '2026-12-13', '2026-12-13')",
            (str(tmp_path),),
        )
        aid = int(cconn.execute(
            "INSERT INTO actors(canonical_name, aliases_json, gender, avatar_path, updated_at) "
            "VALUES('白峰ミウ', '[\"白峰美羽\"]', 'female', ?, '2026-12-13')",
            (str(s1),),
        ).lastrowid)
        i1 = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, fanart_path, extrafanart_json, created_at, updated_at) "
            "VALUES('ATID-501', 'ATID-501', '空姐制服与兔女郎派对', 'jav', '[\"白峰ミウ\"]', '[\"空姐\",\"CA\",\"兔女郎\",\"黑丝\"]', ?, ?, ?, '2026-12-13', '2026-12-13')",
            (str(s1), str(s1), json.dumps([str(s1), str(s2)])),
        ).lastrowid)
        i2 = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, fanart_path, extrafanart_json, created_at, updated_at) "
            "VALUES('CN-SELFIE-1', 'CN-SELFIE-1', '国产私拍合集', 'cn_selfie', '[]', '[\"暖光\",\"居家\"]', ?, ?, ?, '2026-12-13', '2026-12-13')",
            (str(s2), str(s2), json.dumps([str(s2)])),
        ).lastrowid)
        for iid in (i1, i2):
            cconn.execute(
                "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, is_online, created_at, updated_at) "
                "VALUES(?, 'lib_cat_test', 'local', ?, 1, '2026-12-13', '2026-12-13')",
                (iid, str(tmp_path / f"v_{iid}.mp4")),
            )
        cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?)", (i1, aid))

    # 1. Home returns category_rows matching visible content categories alongside classic rows
    home = client.get("/api/user/home?fresh=1", headers=admin).json()
    cat_rows = home.get("category_rows") or []
    assert len(cat_rows) >= 2
    assert {r.get("content_type") for r in cat_rows if r.get("kind") == "category"} >= {"jav", "cn_selfie"}
    assert all(len(r.get("items") or []) >= 1 for r in cat_rows)

    # 2. Local actor gallery deduplicates cropped/recompressed duplicates automatically
    f1, _ = ctx.discovery.save_photo_bytes(img1_bytes, "jpg")
    f1_dup, _ = ctx.discovery.save_photo_bytes(img1_dup_bytes, "jpg")
    f2, _ = ctx.discovery.save_photo_bytes(img2_bytes, "jpg")
    with ctx.db.user_db() as uconn:
        for fn in (f1, f1_dup, f2):
            uconn.execute(
                "INSERT INTO actor_gallery(user_id, actor_key, url, created_at) VALUES(1, '白峰ミウ', ?, '2026-12-13')",
                (f"/api/user/photo/{fn}",),
            )
    gal = client.get(f"/api/user/actors/{aid}/gallery", headers=admin).json()
    assert gal["ok"] is True
    assert len(gal["photos"]) == 2  # img1 + img2 only; img1_dup AND duplicate avatar filtered out!

    # 3. Real 64-dim still indexing + style tags + Visual Channels (GET/POST/DELETE/stills) + Similar Stills!
    idx_res = ctx.vision.index_item_stills("ATID-501")
    ctx.vision.index_item_stills("CN-SELFIE-1")
    assert idx_res["ok"] is True and idx_res["embedded"] >= 1
    vec_check, clean_c, _, vt_c = _extract_visual_features(img1_bytes)
    assert len(vec_check) == 64 and clean_c > 0.3
    assert isinstance(_classify_still_styles({"warm": 0.5, "dark": 0.1, "bright": 0.4, "sat": 0.25}, vt_c, clean_c, 0.7), list)

    vcs = client.get("/api/user/visual-channels", headers=admin).json()
    assert vcs["ok"] is True and len(vcs["items"]) >= 16
    stockings_ch = next(c for c in vcs["items"] if c["slug"] == "stockings")
    assert stockings_ch["count"] >= 1 and len(stockings_ch["covers"]) >= 1
    stills_resp = client.get(f"/api/user/visual-channels/{stockings_ch['id']}/stills", headers=admin).json()
    assert stills_resp["ok"] is True and len(stills_resp["items"]) >= 1
    assert stills_resp["items"][0]["url"] and stills_resp["items"][0]["metadata_id"] == i1

    created = client.post(
        "/api/user/visual-channels",
        headers=admin,
        json={"name": "我的空姐频道", "prompt_text": "空姐 兔女郎"},
    ).json()
    assert created["ok"] is True and created["id"] > 0
    deleted = client.delete(f"/api/user/visual-channels/{created['id']}", headers=admin).json()
    assert deleted["ok"] is True

    sim_resp = client.post(
        "/api/user/stills/similar",
        headers=admin,
        json={"url": str(s1), "metadata_id": i1, "limit": 8},
    ).json()
    assert sim_resp["ok"] is True and len(sim_resp["items"]) >= 1
    assert sim_resp["items"][0]["metadata_id"] == i2 and sim_resp["items"][0]["url"]

    # 4. Expanded 24-profile wardrobe matches new profiles (空姐制服 / 兔女郎派对)
    wd = client.get(f"/api/user/actors/{aid}/wardrobe", headers=admin).json()
    wnames = {o["name"] for o in (wd.get("outfits") or [])}
    assert wnames & {"空姐制服", "兔女郎派对", "黑丝高跟"}

    # 5. Strict photo-wall relevance & domain filter blocks unrelated news/politics/auction images (e.g. Trump/Newsweek)
    from server.domains.discovery import _build_actor_match_tokens, _is_clean_lifestyle_url, _result_matches_actor
    toks, pairs = _build_actor_match_tokens("白峰ミウ", ["Miu Shiromine", "白峰美羽"], ["@shiromine_miu"])
    assert _is_clean_lifestyle_url("https://assets.newsweek.com/wp-content/uploads/2025/08/2483064-trump-harris-debate.jpg") is False
    assert _is_clean_lifestyle_url("https://techcrunch.com/wp-content/uploads/2026/04/app-store-with-badge.jpg") is False
    assert _is_clean_lifestyle_url("https://auctions.c.yimg.jp/images.auctions.yahoo.co.jp/item.jpg") is False
    assert _is_clean_lifestyle_url("https://data.smart-flash.jp/wp-content/uploads/2021/08/06162124/shiraminemiu_img3.jpg") is True
    assert _result_matches_actor("Trump Harris Debate https://assets.newsweek.com/x.jpg", toks, pairs) is False
    assert _result_matches_actor("【白峰ミウ】1st写真集『Muse』発売記念 https://dxbeppin-r.com/archives/114696", toks, pairs) is True
    assert _result_matches_actor("Miu Shiromine gravure event https://example.com/a.jpg", toks, pairs) is True


def test_plot_tags_covers_and_unified_actor_browse(client, tmp_path):
    admin = login(client, "admin")
    ctx = client.app.state.ctx
    fan1 = tmp_path / "fan1.jpg"
    fan2 = tmp_path / "fan2.jpg"
    fan1.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9")
    fan2.write_bytes(b"\xff\xd8\xff\xe0" + b"\x11" * 64 + b"\xff\xd9")

    with ctx.db.catalog_db() as cconn:
        cconn.execute("INSERT INTO actors(canonical_name, updated_at) VALUES('Actor A', '2026-12-13')")
        aid1 = int(cconn.execute("SELECT last_insert_rowid()").fetchone()[0])
        cconn.execute("INSERT INTO actors(canonical_name, updated_at) VALUES('Actor B', '2026-12-13')")
        aid2 = int(cconn.execute("SELECT last_insert_rowid()").fetchone()[0])

        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, content_type, title, fanart_path, tags_json, studio, created_at, updated_at) "
            "VALUES('TEST-101', 'TEST-101', 'jav', 'Plot Film One', ?, '[\"职场\"]', 'S1', '2026-12-13', '2026-12-13')",
            (str(fan1),),
        )
        i1 = int(cconn.execute("SELECT last_insert_rowid()").fetchone()[0])
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, content_type, title, fanart_path, tags_json, studio, created_at, updated_at) "
            "VALUES('TEST-102', 'TEST-102', 'jav', 'Plot Film Two', ?, '[]', 'Moodyz', '2026-12-13', '2026-12-13')",
            (str(fan2),),
        )
        i2 = int(cconn.execute("SELECT last_insert_rowid()").fetchone()[0])
        cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?), (?, ?)", (i1, aid1, i1, aid2))
        cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?)", (i2, aid1))

    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO media_chapters(canonical_key, chapters_json, summary, status, updated_at) "
            "VALUES('TEST-101', ?, 'sum1', 'ok', '2026-12-13')",
            (json.dumps([{"idx": 1, "title": "Opening", "tags": ["秘密要挟"], "quote_text": "这是秘密不能说"}]),),
        )
        uconn.execute(
            "INSERT INTO media_chapters(canonical_key, chapters_json, summary, status, updated_at) "
            "VALUES('TEST-102', ?, 'sum2', 'ok', '2026-12-13')",
            (json.dumps([{"idx": 1, "title": "Tension", "tags": ["欲拒还迎"], "quote_text": "不要这样看着我"}]),),
        )
        uconn.execute("INSERT INTO media_plot_tags(canonical_key, tag_name, created_at) VALUES('TEST-101', '秘密要挟', '2026-12-13')")
        uconn.execute("INSERT INTO media_plot_tags(canonical_key, tag_name, created_at) VALUES('TEST-102', '欲拒还迎', '2026-12-13')")

    res = client.get("/api/user/plot-tags?limit=10", headers=admin)
    assert res.status_code == 200
    items = res.json()["items"]
    by_tag = {row["tag"]: row for row in items}
    assert "秘密要挟" in by_tag and "欲拒还迎" in by_tag
    assert by_tag["秘密要挟"]["cover"].startswith("/api/v1/media/thumb/")
    assert by_tag["欲拒还迎"]["cover"].startswith("/api/v1/media/thumb/")
    assert by_tag["秘密要挟"]["cover"] != by_tag["欲拒还迎"]["cover"]
    assert by_tag["秘密要挟"]["hook_quote"] == "这是秘密不能说"
    assert len(by_tag["秘密要挟"]["covers"]) >= 1

    # Unified multi-actor + studio composition on /api/user/browse
    browse = client.get(f"/api/user/browse?actor_id={aid1},{aid2}&studio=S1", headers=admin)
    assert browse.status_code == 200
    keys = [x["number"] for x in browse.json()["items"]]
    assert keys == ["TEST-101"]


def test_canonical_ltx_cjk_and_triage_retry(client, tmp_path):
    from unittest.mock import Mock

    from server.db.canonical import normalize_number, parse_media_identity
    from server.scraper.triage import TriageInboxService

    cases = {
        "SNOS-161": "www.98T.laSNOS-161_LTX.mp4",
        "IPX-954": "www.98T.laIPX-954パンスト美脚でシャイなチ○ポを誘惑する美人女教師のわいせつ個人授業明里つむぎ_restored_wm.mp4",
        "FC2-PPV-1234567": "hhd800.comFC2-PPV-1234567.mp4",
        "SSIS-001": "hhd800.comSSIS-001.mp4",
        "TEAM-074": "hhd800.COMteam-074.mp4",
        "300MIUM-900": "hhd800.com300MIUM900.mp4",
        "TEAM-073": "www.98T.la@[LTX]team073.HD_restored（有水印）(1).mp4",
        "SNIS-956": "www.98T.la@[LTX]snis956.HD_restored（有水印）.mp4",
        "SHKD-675": "www.98T.la@[LTX]shkd675.HD_restored（有水印）.mp4",
        "HMN-788": "www.98T.la@HMN-7880.11.2LtX.mp4",
        "GVH-852": "www.98T.la@GVH-8520.11.2LtX.mp4",
        "SONE-200": "www.98T.la@SONE-2001発の射精では満足できないくらい官能的で貪欲なセックスをー。河北彩花_restored_wm.mp4",
    }
    for number, name in cases.items():
        ident = parse_media_identity(name)
        assert not ident.is_non_standard
        assert ident.number == ident.canonical_key == normalize_number(name) == number
        if number == "HMN-788":
            assert "LTX" in ident.version_tags
    assert normalize_number("HMN-7880.mp4") == "HMN-7880"

    db = client.app.state.ctx.db
    engine = Mock()
    engine.scrape_number.return_value = {"ok": True}
    inbox = TriageInboxService(db, engine)
    with db.catalog_db() as conn:
        for number, stored in (("TEAM-073", ""), ("HMN-788", "HMN-7880")):
            conn.execute(
                "INSERT INTO scrape_triage_inbox(file_path, library_key, extracted_number, status, "
                "reason_code, reason_human, created_at, updated_at) VALUES(?, 'local', ?, 'red', 'missing', '核对番号', 't', 't')",
                (str(tmp_path / cases[number]), stored),
            )

    items = {item["guessed_number"]: item for item in inbox.list_items()}
    assert items["HMN-788"]["extracted_number"] == "HMN-7880"
    assert items["HMN-788"]["auto_suggested"] is True
    item = items["TEAM-073"]
    assert item["extracted_number"] == "" and item["auto_suggested"] is True
    assert item["fix_hint"] == item["reason_human"] == "核对番号"
    assert item["file_name"] == cases["TEAM-073"] and item["folder_name"] == str(tmp_path)
    assert any(c["cluster_key"] == "www.98T.la@" for c in inbox.list_clusters()["clusters"])

    for number in ("TEAM-073", "HMN-788"):
        result = inbox.batch_action([items[number]["id"]], "retry")
        assert result["succeeded"] == 1 and result["failed"] == 0 and result["errors"] == []
        assert engine.scrape_number.call_args.args == (number,)

    engine.scrape_number.return_value = {"ok": False, "reason_human": "查无结果"}
    failure = inbox.fix_with_number(item["id"], "TEAM-073")
    assert failure["error"] == failure["reason_human"] == "查无结果"
    batch = inbox.batch_action([item["id"], 91, 92, 93, 94, 95], "retry")
    assert batch["failed"] == 6 and len(batch["errors"]) == 5
    assert "查无结果" in batch["errors"][0]


def test_jav_directory_and_unparsed_file_routing():
    from server.media.classifier import classify_media_item, infer_dir_default_content_type

    for name, path, expected in (
        ("网盘破解", "/media2/破解", "jav"), ("GIGA", "/media/giga", "jav"),
        ("欧美无码", "/media/欧美无码", "western"), ("FC2无码", "/media/FC2无码", "fc2"),
        ("无修动漫", "/media/无修动漫", "anime"), ("短视频", "/media/JAV", "jav"),
    ):
        assert infer_dir_default_content_type(name, path) == expected

    for default, folder in (("jav", "media"), ("", "media"), ("", "破解")):
        result = classify_media_item(
            file_path=f"/{folder}/www.98T.la@未识别影片.mp4", dir_default_type=default,
            is_non_standard=True, duration_sec=900,
        )
        assert result.content_type == "jav" and result.should_triage
        assert result.has_metadata_expected and not result.should_scrape_jav
        if not default and folder == "media":
            assert (result.reason, result.confidence) == ("ambiguous_dirty_name", "low")
    clip = classify_media_item(file_path="IMG_1234.mp4", duration_sec=45, orientation="portrait", is_non_standard=True)
    assert clip.content_type == "clip" and not clip.should_triage
    for duration, expected in ((0, "jav"), (900, "clip"), (1200, "jav")):
        result = classify_media_item(file_path="未识别影片.mp4", is_non_standard=True, duration_sec=duration, has_nfo=True)
        assert result.content_type == expected and not result.should_triage


def test_ingest_skips_complete_clips_but_triages_unknown_jav(client):
    from server.providers.base import upsert_catalog_item

    ctx = client.app.state.ctx
    for ct, status in (("clip", "complete"), ("jav", "triage")):
        ck = f"FP-{ct}"
        with ctx.db.catalog_db() as conn:
            upsert_catalog_item(conn, canonical_key=ck, number=ck, content_type=ct,
                                is_non_standard=True, tier0_status=status)
        out = ctx.ingest_pipeline._run_stage1(
            {"canonical_key": ck, "file_path": f"{ck}.mp4", "is_non_standard": True}, {},
        )
        assert out["triage_routed"] is (ct == "jav")
    with ctx.db.catalog_db() as conn:
        assert [r[0] for r in conn.execute("SELECT file_path FROM scrape_triage_inbox")] == ["FP-jav.mp4"]


def test_reconcile_stale_fingerprints_and_misclassified_clips(client):
    from server.providers.base import upsert_catalog_item, upsert_catalog_source

    admin = login(client, "admin")
    ctx = client.app.state.ctx
    with ctx.db.catalog_db() as conn:
        conn.executescript("""
            INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) VALUES
              ('films','Films','local','/media/破解','{}','t','t'),
              ('clips','Clips','local','/media/JAV/clips','{"default_content_type":"clip"}','t','t');
        """)
        dest = upsert_catalog_item(conn, canonical_key="TEAM-073", number="TEAM-073", content_type="jav")
        upsert_catalog_source(conn, item_id=dest, provider="local", library_key="films", file_path="team073.mkv")
        for ck, lib, name, reason in (
            ("FP-old", "films", "www.98T.la@[LTX]team073.HD_restored（有水印）(1).mp4", "unclassified_clip"),
            ("NONSTD-unknown", "films", "未识别影片.mp4", "ambiguous_dirty_name"),
            ("FP-locked", "films", "保留分类.mp4", "ambiguous_dirty_name"),
            ("NS-clip", "clips", "TEAM-073.mp4", "short_duration_clip"),
        ):
            iid = upsert_catalog_item(conn, canonical_key=ck, number=ck, content_type="clip",
                                      is_non_standard=True, classification_reason=reason)
            upsert_catalog_source(conn, item_id=iid, provider="local", library_key=lib, file_path=name)
        conn.execute("UPDATE catalog_items SET locked_fields_json=? WHERE canonical_key='FP-locked'",
                     (json.dumps(["content_type"]),))

    result = client.post("/api/v1/triage/reconcile", headers=admin).json()
    assert result["repaired_files"] == result["removed_orphans"] == result["reclassified_clips"] == 1
    assert result["pairs"][0]["migrated_from"] == ["FP-old"]
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM catalog_sources WHERE item_id=?", (dest,)).fetchone()[0] == 2
        rows = conn.execute("SELECT canonical_key, content_type, classification_reason FROM catalog_items")
        items = {r[0]: (r[1], r[2]) for r in rows}
        assert "FP-old" not in items
        assert items["NONSTD-unknown"] == ("jav", "reconciled_from_clip")
        assert items["FP-locked"] == ("clip", "ambiguous_dirty_name")
        assert items["NS-clip"] == ("clip", "short_duration_clip")
    again = ctx.triage.reconcile_resolved_triage()
    assert again["repaired_files"] == again["removed_orphans"] == again["reclassified_clips"] == 0


def test_triage_fix_relinks_ghost_shell_and_task_logs(client, tmp_path):
    from server.providers.base import upsert_catalog_item, upsert_catalog_source
    from server.scraper.engine import ScraperEngine

    admin = login(client, "admin")
    ctx = client.app.state.ctx
    logs, reconcile = "/api/v1/tasks/logs", "/api/v1/triage/reconcile"
    guest = viewer(client, admin)
    for method, url in (("GET", logs), ("DELETE", logs), ("POST", reconcile)):
        assert client.request(method, url, headers=guest).status_code == 403

    def source(request):
        if request.url.host.endswith("r18.dev"):
            for ck in ("HMN-788", "GVH-852", "TEAM-073"):
                if ck in str(request.url):
                    return httpx.Response(200, json={"dvd_id": ck, "title_ja": "测试影片"})
        return httpx.Response(404)

    ctx.rule_packs.active["sources"]["r18dev"]["enabled"] = True
    ctx.scraper = ctx.triage.engine = ScraperEngine(
        ctx.db, ctx.rule_packs, ctx.proxy_router, transport=httpx.MockTransport(source),
    )

    def ghost(old, name, resolved=""):
        path = str(tmp_path / name)
        with ctx.db.catalog_db() as conn:
            iid = upsert_catalog_item(conn, canonical_key=old, number=old)
            sid = upsert_catalog_source(conn, item_id=iid, provider="local", library_key="local", file_path=path)
            tid = conn.execute(
                "INSERT INTO scrape_triage_inbox(file_path,library_key,extracted_number,status,resolved_canonical_key,"
                "created_at,updated_at) VALUES(?,'local',?,?,?,'t','t')",
                (path, old, "resolved" if resolved else "red", resolved),
            ).lastrowid
        return tid, iid, sid

    def check_link(old_id, sid, ck, *, retained=False):
        with ctx.db.catalog_db() as conn:
            assert conn.execute(
                "SELECT i.canonical_key FROM catalog_sources s JOIN catalog_items i ON i.id=s.item_id WHERE s.id=?",
                (sid,),
            ).fetchone()[0] == ck
            assert bool(conn.execute("SELECT 1 FROM catalog_items WHERE id=?", (old_id,)).fetchone()) == retained
            if not retained:
                assert not conn.execute("SELECT 1 FROM item_completeness WHERE item_id=?", (old_id,)).fetchone()
                assert not conn.execute("SELECT 1 FROM catalog_fts WHERE rowid=?", (old_id,)).fetchone()

    tid, old_id, sid = ghost("HMN-7880", "www.98T.la@HMN-7880.11.2LtX.mp4")
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO favorites(canonical_key, created_at) VALUES('HMN-7880','t')")
    fixed = ctx.triage.fix_with_number(tid, "HMN-788", only_sources=["r18dev"])
    assert fixed["ok"]
    check_link(old_id, sid, "HMN-788")
    with ctx.db.user_db() as conn:
        assert [r[0] for r in conn.execute("SELECT canonical_key FROM favorites")] == ["HMN-788"]
    with ctx.db.catalog_db() as conn:
        row = conn.execute("SELECT * FROM task_logs WHERE action='triage_fix'").fetchone()
        assert row["item_id"] == fixed["scrape_result"]["item_id"]
        steps = json.loads(row["steps_json"])
        assert any(s["step"] == "r18dev" and "命中" in s["detail"] and "ms" in s["detail"] for s in steps)
        assert any(s["step"] == "文件重挂" and "HMN-788" in s["detail"] for s in steps)
        assert any(s["step"] == "空壳清理" and "HMN-7880" in s["detail"] for s in steps)
        upsert_catalog_item(conn, canonical_key="SONE-200", number="SONE-200")

    _, old_id, sid = ghost("SONE-2001", "SONE-2001.mp4", "SONE-200")
    ctx._home_snapshot_cache["test"] = {}
    repair = client.post(reconcile, headers=admin).json()
    assert repair["ok"] and repair["repaired_files"] == repair["removed_orphans"] == 1
    assert repair["pairs"][0]["migrated_from"] == ["SONE-2001"]
    assert not ctx._home_snapshot_cache
    check_link(old_id, sid, "SONE-200")
    assert client.post(reconcile, headers=admin).json()["repaired_files"] == 0

    def query(**params):
        data = client.get(logs, headers=admin, params=params).json()
        assert data["ok"] and data["counts"]["all"] == data["total"] == len(data["items"])
        return data["items"]

    assert [it["action"] for it in query(category="triage", status="ok", q="sone-2001")] == ["reconcile"]
    assert query(q="R18DEV")[0]["target"] == "HMN-788"
    assert not query(category="scrape") and not query(status="error")
    tid, old_id, sid = ghost("GVH-8520", "www.98T.la@GVH-8520.11.2LtX.mp4")
    with ctx.db.catalog_db() as conn:
        other = upsert_catalog_source(conn, item_id=old_id, provider="local", library_key="local", file_path="other.mp4")
    retry = client.post("/api/v1/triage/batch", json={"ids": [tid], "action": "retry"}, headers=admin).json()
    assert retry["succeeded"] == 1 and retry["resolved_canonical_keys"] == ["GVH-852"]
    check_link(old_id, sid, "GVH-852", retained=True)
    check_link(old_id, other, "GVH-8520", retained=True)
    assert query(q="triage_batch_retry")[0]["target"] == "GVH-852"
    with ctx.db.catalog_db() as conn:
        missing_tid = conn.execute(
            "INSERT INTO scrape_triage_inbox(file_path,library_key,status,created_at,updated_at) "
            "VALUES('missing-source.mp4','library2','red','t','t')"
        ).lastrowid
    ctx._home_snapshot_cache["test"] = {}
    fixed = client.post(f"/api/v1/triage/{missing_tid}/fix", headers=admin, json={
        "manual_number": "GVH-852", "only_sources": ["r18dev"], "learn_affix": False,
    }).json()
    assert fixed["ok"] and not ctx._home_snapshot_cache
    with ctx.db.catalog_db() as conn:
        assert conn.execute(
            "SELECT item_id FROM catalog_sources WHERE file_path='missing-source.mp4' AND library_key='library2'"
        ).fetchone()[0] == fixed["scrape_result"]["item_id"]
    tid, old_id, sid = ghost("NONSTD-TEST", "www.98T.la@TEAM-073.mp4")
    result = ctx.triage.resolve_cluster(cluster_type="prefix", cluster_key="www.98T.la@",
                                        action="learn_prefix_and_rescrape", triage_ids=[tid])
    assert result["succeeded"] == 1
    check_link(old_id, sid, "TEAM-073")
    miss = client.post("/api/v1/scraper/run", headers=admin, json={
        "number": "MISS-999", "only_sources": ["r18dev"], "persist": False,
    }).json()
    assert not miss["ok"]
    assert query(category="scrape", status="error", q="未命中")[0]["action"] == "manual_scrape"
    for category, service in (("ingest", ctx.ingest_pipeline), ("caretaker", ctx.caretaker)):
        assert service.scraper.scrape_number("HMN-788", persist=False, only_sources=["r18dev"])["ok"]
        assert query(category=category, q="r18dev")[0]["action"] == f"{category}_scrape"


def test_task_logs_background_filter_retention_and_clear(client):
    admin = login(client, "admin")
    ctx = client.app.state.ctx
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO ingest_pipeline_jobs(canonical_key,state,stage_results_json,created_at,updated_at) "
                     "VALUES('OLD-123','done',?,'2025-01-02','2025-01-02')",
                     (json.dumps({"stage1": {"triage_routed": True, "scrape_error": "需核对番号"}}),))
        conn.execute("INSERT INTO caretaker_runs(job_id,status,summary,started_at,finished_at) "
                     "VALUES('watch','failed','检查失败','2025-01-01','2025-01-01T00:00:01')")
        conn.execute("INSERT INTO subtitle_auto_tasks(state,results_json,created_at,updated_at) "
                     "VALUES('done',?,'2025-01-03','2025-01-03')",
                     (json.dumps([{"canonical_key": "ABC-123", "ok": True}]),))
    with ctx.db.catalog_db() as conn:
        conn.executemany("INSERT INTO task_logs(target,created_at) VALUES(?,'2026-01-01')", [(str(i),) for i in range(1000)])
    ctx.task_logs.record("scrape", "test", "latest", "ok", "完成")
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM task_logs").fetchone()[0] == 1000
        assert not conn.execute("SELECT 1 FROM task_logs WHERE target='0'").fetchone()
    assert ctx.task_logs.list_logs(status="warn", limit=1)["items"][0]["category"] == "ingest"
    assert ctx.task_logs.list_logs(q="abc-123", limit=1)["items"][0]["category"] == "subtitle"
    assert client.delete("/api/v1/tasks/logs", headers=admin).json() == {"ok": True, "cleared": 1000}
    entries = ctx.task_logs.list_logs()["items"]
    assert [it["category"] for it in entries] == ["subtitle", "ingest", "caretaker"]
    assert entries[-1]["duration_ms"] == 1000 and entries[-1]["status"] == "error"



def test_xunlei_compact_fallback_zh_first_translate_and_llm_quota(client):
    from server.ai.llm_core import LLMFuseTrippedError
    from server.ai.subtitle_providers import XunleiSubtitleProvider
    from server.providers.base import upsert_catalog_item
    from server.scraper.adapters import ScrapedRawRecord

    searches = []
    link = "https://example.test/movie.SRT?token=test.ass"

    def oracle(request):
        searches.append(request.url.params["name"])
        hits = [{"url": link}] * 2 if searches[-1] == "MIDE001" else []
        return httpx.Response(200, json={"data": hits})

    hits = XunleiSubtitleProvider(transport=httpx.MockTransport(oracle)).search(" MIDE-001 ")
    assert searches == ["MIDE-001", "MIDE001"]
    assert len(hits) == 1 and hits[0].ext == "srt" and hits[0].ref_payload["url"] == link

    admin = login(client, "admin")
    ctx = client.app.state.ctx
    ck = "MIDE-001"
    title, plot = "夏の日に出会ったふたり", "ふたりは海辺の小さな町を訪れました。"
    zh_title, zh_plot = "夏日相遇的两人", "两人来到海边的小镇。"
    merged = ctx.scraper.normalizer.merge_records(ck, {
        "r18dev": ScrapedRawRecord("r18dev", ck, title="另一个标题", plot="另一个简介"),
        "javdb": ScrapedRawRecord("javdb", ck, title=title, plot=plot),
        "avbase": ScrapedRawRecord("avbase", ck, title=zh_title, original_title=zh_title, plot=zh_plot),
    })
    assert (merged.title, merged.plot, merged.original_title) == (zh_title, zh_plot, title)
    assert merged.field_sources == {"title": "avbase", "plot": "avbase", "original_title": "javdb"}

    requests = []

    def gtx(request):
        requests.append(request)
        translated = {title: zh_title, plot: zh_plot}[request.url.params["q"]]
        return httpx.Response(200, json=[[[translated[:2]], [translated[2:]]]])

    ctx.translator._free_transport = httpx.MockTransport(gtx)
    with ctx.db.catalog_db() as conn:
        iid = upsert_catalog_item(conn, canonical_key=ck, number=ck, title=title, plot=plot)
        conn.execute("UPDATE catalog_items SET locked_fields_json = ? WHERE id = ?", ('["plot"]', iid))
    url = f"/api/v1/items/{iid}/translate"
    assert client.post(url, headers=viewer(client, admin)).status_code == 403
    assert client.post("/api/v1/items/99999/translate", headers=admin).status_code == 404
    assert not ctx.llm.is_configured("metadata_translate")
    ctx._home_snapshot_cache[("old",)] = ()
    assert client.post(url, headers=admin).json() == {
        "ok": True, "item_id": iid, "canonical_key": ck, "title": zh_title, "plot": plot,
        "translated_fields": ["title"], "providers": ["gtx_free"],
    }
    assert not ctx._home_snapshot_cache
    assert len(requests) == 1 and requests[0].url.host == "translate.googleapis.com"
    assert dict(requests[0].url.params) == {"client": "gtx", "sl": "ja", "tl": "zh-CN", "dt": "t", "q": title}
    assert ctx.translator.translate_field(title)["status"] == "cache_hit"
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT original_title FROM catalog_items WHERE id = ?", (iid,)).fetchone()[0] == title
        assert conn.execute("SELECT provider FROM translation_cache").fetchone()[0] == "gtx_free"
        assert conn.execute("SELECT 1 FROM task_logs WHERE category='scrape' AND action='item_translate' AND item_id=?", (iid,)).fetchone()
        conn.execute("UPDATE catalog_items SET locked_fields_json = '[]' WHERE id = ?", (iid,))

    ctx.llm.cfg = LLMConfig(base_url="https://llm.test", model="mock", daily_backfill_item_limit=1,
                            daily_backfill_token_limit=100, price_in_per_m=1, price_out_per_m=2)
    ctx.llm._transport = httpx.MockTransport(lambda request: pytest.fail("quota should block LLM requests"))
    ctx.llm._log_usage("metadata_translate", 30, 10, "ok", "ck:OTHER-001")
    with pytest.raises(LLMFuseTrippedError, match="影片数"):
        ctx.translator.translate_field(plot, "plot", ignore_window=True, item_key=ck)
    result = ctx.translator.translate_item_now(iid)
    assert result["translated_fields"] == ["plot"] and result["providers"] == ["gtx_free"]
    assert result["plot"] == zh_plot and len(requests) == 2
    with ctx.db.catalog_db() as conn:
        assert tuple(conn.execute("SELECT title, plot FROM catalog_fts WHERE rowid=?", (iid,)).fetchone()) == (zh_title, zh_plot)
    usage = ctx.llm.usage_summary()
    pool = usage["today_backfill_pool"]
    assert pool["item_limit"] == pool["items_count"] == 1
    assert pool["tok_total"] == pool["tokens"] == 40 and pool["token_limit"] == 100
    assert pool["cost_usd"] == pool["cost"] == 0.00005
    assert usage["today_light_pool"]["item_limit"] == 0


def test_xunlei_variant_limits_and_javzimu_captcha_compat(client, monkeypatch):
    from server.ai.subtitle_providers import XunleiSubtitleProvider

    calls = []
    counts = {"FC2-PPV-1234567": 2, "FC2PPV1234567": 3, "FC2-1234567": 4, "1234567": 6,
              "ABC-123": 3, "def-456": 30}

    def oracle(request):
        variant = request.url.params["name"]
        calls.append(variant)
        hits = [{"url": f"https://example.test/{i}.srt"} for i in range(counts.get(variant, 0))]
        return httpx.Response(200, json={"data": hits})

    provider = XunleiSubtitleProvider(transport=httpx.MockTransport(oracle))
    assert len(provider.search("FC2-PPV-1234567")) == 6
    assert calls == ["FC2-PPV-1234567", "FC2PPV1234567", "FC2-1234567", "1234567"]
    calls.clear()
    assert len(provider.search("ABC-123")) == 3 and calls == ["ABC-123"]
    calls.clear()
    assert len(provider.search("DEF-456")) == 24 and calls == ["DEF-456", "DEF456", "def-456"]

    admin = login(client, "admin")
    prov = client.app.state.ctx.subtitles.javzimu_provider()
    monkeypatch.setattr(prov, "_last_captcha_id", "last")
    sent = []

    def verify(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"success": False})

    monkeypatch.setattr(prov, "_transport", httpx.MockTransport(verify))
    for payload, expected in [
        ({"captchaId": " A ", "answer": " 123 "}, "A"),
        ({"captcha_id": " B ", "code": " 123 "}, "B"),
        ({"code": 123}, "last"),
    ]:
        response = client.post("/api/user/subtitles/captcha", headers=admin, json=payload)
        assert sent.pop() == {"captchaId": expected, "answer": "123"}
        assert response.json()["ok"] is False


def test_scrape_translation_persist_cache_and_failure(client, monkeypatch):
    from server.scraper.engine import ScraperEngine

    ctx = client.app.state.ctx
    assert ctx.scraper.translator is ctx.translator and ctx.translator.proxy_router is ctx.proxy_router
    ck, title, plot = "MIDE-002", "いつかまた会いましょう", "ふたりはいつかまた会えると信じていた。"
    ctx.rule_packs.active["sources"]["r18dev"]["enabled"] = True
    source = httpx.MockTransport(lambda request: httpx.Response(200, json={
        "dvd_id": ck, "title_ja": title, "comment_ja": plot,
    }))
    engine = ScraperEngine(ctx.db, ctx.rule_packs, ctx.proxy_router, transport=source, translator=ctx.translator)
    calls = []

    def gtx(request):
        calls.append(request.url.params["q"])
        if calls[-1] == plot:
            return httpx.Response(503)
        return httpx.Response(200, json=[[["后会有期"]]])

    ctx.translator._free_transport = httpx.MockTransport(gtx)
    assert engine.scrape_number(ck, persist=False, only_sources=["r18dev"])["metadata"]["title"] == title and not calls
    result = engine.scrape_number(ck, only_sources=["r18dev"])
    assert result["ok"] and calls == [title, plot]
    assert result["metadata"]["title"] == "后会有期" and result["metadata"]["plot"] == plot
    with ctx.db.catalog_db() as conn:
        row = conn.execute("SELECT original_title, title, plot FROM catalog_items WHERE id=?", (result["item_id"],)).fetchone()
        assert tuple(row) == (title, "后会有期", plot)

    ctx.translator._free_transport = None
    monkeypatch.setattr(ctx.translator, "translate_field", lambda *a, **kw: pytest.fail("expected cache-only lookup"))
    cached = engine.scrape_number(ck, only_sources=["r18dev"])["metadata"]
    assert cached["title"] == "后会有期" and cached["plot"] == plot


def test_detail_item_rescrape_and_nonstd_merge(client, tmp_path):
    from server.providers.base import upsert_catalog_item, upsert_catalog_source
    from server.scraper.engine import ScraperEngine

    admin = login(client, "admin")
    ctx = client.app.state.ctx
    old_ck, new_ck = "NONSTD-SAMPLE", "SHKD-675"
    paths = [
        str(tmp_path / "www.98T.la@[LTX]shkd675.HD_restored（有水印）(1).mp4"),
        str(tmp_path / "second-version.mp4"),
    ]
    with ctx.db.catalog_db() as conn:
        old_id = upsert_catalog_item(conn, canonical_key=old_ck, number="未识别", is_non_standard=True)
        source_ids = [
            upsert_catalog_source(conn, item_id=old_id, provider="local", library_key="local", file_path=path)
            for path in paths
        ]
        conn.executemany(
            "INSERT INTO scrape_triage_inbox(file_path, status, reason_human, created_at, updated_at) "
            "VALUES(?, 'yellow', '请核对番号', 't', 't')", [(paths[1],), (f"nonstd://{old_ck}",)],
        )
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO favorites(canonical_key, created_at) VALUES(?, 't')", (old_ck,))
        conn.executemany(
            "INSERT INTO watch_later(canonical_key, created_at) VALUES(?, 't')", [(old_ck,), (new_ck,)],
        )

    def source(request):
        if request.url.host.endswith("r18.dev") and new_ck in str(request.url):
            return httpx.Response(200, json={
                "dvd_id": new_ck, "title_ja": "测试影片", "comment_ja": "剧情简介",
                "actresses": [{"name_kanji": "测试演员"}],
            })
        return httpx.Response(404)

    ctx.rule_packs.active["sources"]["r18dev"]["enabled"] = True
    ctx.triage.engine = ScraperEngine(ctx.db, ctx.rule_packs, ctx.proxy_router, transport=httpx.MockTransport(source))
    detail = client.get(f"/api/item/{old_id}", headers=admin).json()
    assert detail["needs_scrape"] is True and detail["suggested_number"] == new_ck
    assert detail["triage_reason"] == "请核对番号"
    url = f"/api/v1/items/{old_id}/rescrape"
    assert client.post(url, headers=viewer(client, admin), json={}).status_code == 403
    invalid = client.post(url, headers=admin, json={"number": old_ck}).json()
    assert invalid["ok"] is False and "手动输入" in invalid["reason_human"]
    result = client.post(url, headers=admin, json={"number": new_ck}).json()
    new_id = result["item_id"]
    assert result["ok"] is True and result["canonical_key"] == new_ck
    assert result["merged"] is True and new_id != old_id and "r18dev" in result["sources_hit"]
    with ctx.db.catalog_db() as conn:
        assert [r[0] for r in conn.execute(
            "SELECT id FROM catalog_sources WHERE item_id = ? ORDER BY id", (new_id,),
        )] == source_ids
        assert not conn.execute("SELECT 1 FROM catalog_items WHERE id = ?", (old_id,)).fetchone()
        assert not conn.execute("SELECT 1 FROM item_completeness WHERE item_id = ?", (old_id,)).fetchone()
        resolved = conn.execute(
            "SELECT file_path FROM scrape_triage_inbox WHERE status='resolved' AND resolved_canonical_key=?", (new_ck,),
        )
        assert {r[0] for r in resolved} == {paths[1], f"nonstd://{old_ck}"}
    with ctx.db.user_db() as conn:
        for table in ("favorites", "watch_later"):
            assert [r[0] for r in conn.execute(f"SELECT canonical_key FROM {table}")] == [new_ck]

    assert client.post(url, headers=admin, json={}).status_code == 404
    detail_url = f"/api/user/item/{new_id}"
    matched = client.get(detail_url, headers=admin).json()
    assert matched["needs_scrape"] is False and matched["favorite"] is True
    retry_url = f"/api/v1/items/{new_id}/rescrape"
    miss = client.post(retry_url, headers=admin, json={"number": "MISS-999", "learn_affix": False}).json()
    assert miss["ok"] is False and miss["error"] == miss["reason_human"] and miss["error"]
    kept = client.get(detail_url, headers=admin).json()
    assert kept["canonical_key"] == new_ck and kept["favorite"] and kept["files"] == matched["files"]
    assert kept["needs_scrape"] and kept["triage_reason"] == miss["reason_human"]
    retry = client.post(retry_url, headers=admin, json={}).json()
    assert retry["ok"] and not retry["merged"] and retry["item_id"] == new_id


def test_legacy_parity_sweep_wave123(client, tmp_path):
    """Regression for full legacy parity sweep: ZIP/SMI/SUB subs, taste config persistence, clear history,
    story export, tier non-film actor images/real IDs, smart collection CRUD, native exclude_director, scoped stills."""
    import io
    import zipfile
    from server.ai.subtitles import decode_subtitle_bytes, parse_subtitle_cues

    # 1. ZIP archive unwrapping + MicroDVD (.sub) + SAMI (.smi) parsing
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("__MACOSX/._junk.srt", "junk")
        zf.writestr("TEST-999.chs.srt", "1\n00:00:01,000 --> 00:00:04,000\n你好世界\n")
    dec_txt, _ = decode_subtitle_bytes(zbuf.getvalue())
    cues_zip = parse_subtitle_cues(dec_txt)
    assert len(cues_zip) == 1 and cues_zip[0].text == "你好世界"

    cues_sub = parse_subtitle_cues("{24}{96}MicroDVD line one\n{120}{240}Second|line")
    assert len(cues_sub) == 2 and "MicroDVD" in cues_sub[0].text

    cues_smi = parse_subtitle_cues("<SAMI><BODY><SYNC Start=1000><P>第一句字幕<SYNC Start=4000><P>&nbsp;</BODY></SAMI>")
    assert len(cues_smi) == 1 and cues_smi[0].text == "第一句字幕"

    admin = login(client, "admin")
    ctx = client.app.state.ctx
    img = tmp_path / "p1.jpg"
    img.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9")

    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO actors(canonical_name, gender, avatar_path, updated_at) VALUES('Actor Parity', 'female', ?, '2026-12-13')",
            (str(img),),
        )
        aid = int(cconn.execute("SELECT last_insert_rowid()").fetchone()[0])
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, content_type, title, director, studio, actors_json, poster_path, extrafanart_json, release_date, created_at, updated_at) "
            "VALUES('PAR-001', 'PAR-001', 'jav', 'Parity Film 1', 'Dir Keep', 'S1', '[\"Actor Parity\"]', ?, ?, '2026-05-01', '2026-12-13', '2026-12-13')",
            (str(img), json.dumps([str(img)])),
        )
        i1 = int(cconn.execute("SELECT last_insert_rowid()").fetchone()[0])
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, content_type, title, director, studio, actors_json, poster_path, extrafanart_json, release_date, created_at, updated_at) "
            "VALUES('PAR-002', 'PAR-002', 'jav', 'Parity Film 2', 'Dir Drop', 'S1', '[]', ?, '[]', '2026-05-02', '2026-12-13', '2026-12-13')",
            (str(img),),
        )
        cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?)", (i1, aid))

    # 2. Taste config persists preset & explore_ratio (not hardcoded balanced/0.25)
    assert client.put("/api/user/daily", headers=admin, json={"preset": "explore", "explore_ratio": 0.4}).status_code == 200
    t_resp = client.get("/api/user/taste", headers=admin).json()
    assert t_resp["preset"] == "explore" and abs(float(t_resp["explore_ratio"]) - 0.4) < 0.01

    # 3. Native SQL exclude_director on /api/user/browse
    br = client.get("/api/user/browse?exclude_director=Dir+Drop", headers=admin).json()
    assert [x["number"] for x in br["items"]] == ["PAR-001"]

    # 4. Scoped stills gacha filters BEFORE random sampling
    st = client.get("/api/user/stills?scope=actor&scope_name=Actor+Parity&limit=5", headers=admin).json()
    assert len(st["items"]) == 1 and st["items"][0]["number"] == "PAR-001"

    # 5. Tier list non-film actor uses real actors.id + non-empty image
    assert client.post(f"/api/user/facets/actor/{aid}/rating", headers=admin, json={"stars": 5}).status_code == 200
    tier = client.post("/api/v1/tier/generate", headers=admin, json={"kinds": ["actor"]}).json()
    top_tier = next(t for t in tier["data"]["tiers"] if t["score"] == 5)
    assert len(top_tier["items"]) == 1
    assert top_tier["items"][0]["id"] == aid
    assert top_tier["items"][0]["image"] != ""

    # 6. Smart collection items & DELETE CRUD
    assert client.put(f"/api/user/ratings/{i1}", headers=admin, json={"score": 5}).status_code == 200
    sc_new = client.post("/api/v1/collections/smart", headers=admin, json={"name": "五星精选", "rules": {"min_rating": 5}}).json()
    sc_id = sc_new["id"]
    sc_items = client.get(f"/api/v1/collections/smart/{sc_id}/items", headers=admin).json()
    assert sc_items["matched_count"] == 1 and sc_items["items"][0]["id"] == i1
    assert client.delete(f"/api/v1/collections/smart/{sc_id}", headers=admin).status_code == 200

    # 7. Clear watch history DELETE /api/user/history
    assert client.post("/api/user/history", headers=admin, json={"metadata_id": i1, "position": 120, "duration": 3600}).status_code == 200
    assert client.delete("/api/user/history", headers=admin).status_code == 200
    assert client.get("/api/user/history", headers=admin).json()["items"] == []

    # 8. Story export endpoint (Markdown & HTML escaped)
    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO story_scripts(canonical_key, style, pages_json, updated_at) VALUES('PAR-001', 'ultimate', ?, '2026-12-13')",
            (json.dumps([{"idx": 1, "title": "第一幕<script>", "narration": "正文内容", "quote": "台词", "_story_title": "测试小说", "_novelized": True}]),),
        )
    exp_md = client.get(f"/api/user/story/{i1}/export?format=md", headers=admin)
    assert exp_md.status_code == 200 and "测试小说" in exp_md.text
    exp_html = client.get(f"/api/user/story/{i1}/export?format=html", headers=admin)
    assert exp_html.status_code == 200 and "&lt;script&gt;" in exp_html.text


def test_portrait_gate_avatar_priority_live_portrait_budget_and_gallery_audit(client, tmp_path):
    import base64
    import io
    import os
    from PIL import Image
    from server.media.live_portrait import (
        LIVE_PORTRAIT_VERSION,
        enforce_live_portrait_budget,
        live_portrait_dir,
    )
    from server.media.portrait_verify import inspect_portrait_bytes

    admin = login(client, "admin")
    ctx = client.app.state.ctx

    # 1. inspect_portrait_bytes rejects pink text card (flat/no_face), white-bar UI screenshot, and detects static 1-frame GIF
    pink_buf = io.BytesIO()
    Image.new("RGB", (350, 350), color=(250, 215, 225)).save(pink_buf, format="JPEG")
    pink_info = inspect_portrait_bytes(pink_buf.getvalue())
    assert pink_info["ok"] is False and pink_info["reject_reason"] in ("flat_graphic", "no_face")

    # Synthetic UI screenshot: bright white top bar + noisy photo middle
    import numpy as np
    rng = np.random.default_rng(7)
    arr = rng.integers(10, 220, size=(400, 320, 3), dtype=np.uint8)
    arr[:40, :, :] = 252
    ss_buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(ss_buf, format="JPEG")
    ss_info = inspect_portrait_bytes(ss_buf.getvalue())
    assert ss_info["ok"] is False and ss_info["reject_reason"] == "ui_screenshot"

    # Single-frame GIF must report is_animated=False
    gif1_buf = io.BytesIO()
    Image.new("RGB", (320, 320), color=(90, 120, 140)).save(gif1_buf, format="GIF")
    gif1_info = inspect_portrait_bytes(gif1_buf.getvalue())
    assert gif1_info["n_frames"] == 1 and gif1_info["is_animated"] is False

    # 2. Avatar priority: official avatar_path MUST NEVER be hijacked by crawled actor_gallery items;
    #    live_portrait exposes verified multi-frame GIF or generated WebP separately!
    official_av = tmp_path / "official_avatar.jpg"
    Image.new("RGB", (320, 420), color=(180, 120, 130)).save(official_av, format="JPEG")
    with ctx.db.catalog_db() as cconn:
        aid = int(
            cconn.execute(
                "INSERT INTO actors(canonical_name, aliases_json, gender, avatar_path, bio_json, updated_at) "
                "VALUES('桃乃木テスト', '[]', 'female', ?, '{}', '2026-12-13')",
                (str(official_av),),
            ).lastrowid
        )
        iid = int(
            cconn.execute(
                "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, created_at, updated_at) "
                "VALUES('MOMO-001', 'MOMO-001', 'Test', 'jav', '[\"桃乃木テスト\"]', '2026-12-13', '2026-12-13')"
            ).lastrowid
        )
        cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?)", (iid, aid))

    # Save a crawled pink junk photo, a multi-frame GIF, and a user upload into actor_gallery
    junk_name, _ = ctx.discovery.save_photo_bytes(pink_buf.getvalue(), "jpg")
    junk_url = f"/api/user/photo/{junk_name}"
    ctx.discovery._save_photo_fp("https://example.org/junk-card.jpg", local_url=junk_url, bad=False)

    gfriends_name, _ = ctx.discovery.save_photo_bytes(pink_buf.getvalue(), "png")
    gfriends_url = f"/api/user/photo/{gfriends_name}"
    ctx.discovery._save_photo_fp("https://cdn.jsdelivr.net/gh/gfriends/gfriends@master/Content/test.png", local_url=gfriends_url, bad=False)

    gif8_buf = io.BytesIO()
    frames = [Image.new("RGB", (240, 320), color=(30 + i * 20, 60, 90)) for i in range(8)]
    frames[0].save(gif8_buf, format="GIF", save_all=True, append_images=frames[1:], duration=80, loop=0)
    gif_name, _ = ctx.discovery.save_photo_bytes(gif8_buf.getvalue(), "gif")
    gif_url = f"/api/user/photo/{gif_name}"

    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO actor_gallery(user_id, actor_key, url, created_at) VALUES(1, '桃乃木テスト', ?, '2026-12-13'), "
            "(1, '桃乃木テスト', ?, '2026-12-13'), (1, '桃乃木テスト', ?, '2026-12-13')",
            (gfriends_url, junk_url, gif_url),
        )
    # User upload (distinct bytes) must never be deleted by audit
    up_buf = io.BytesIO()
    Image.new("RGB", (350, 350), color=(40, 90, 160)).save(up_buf, format="JPEG")
    up_res = ctx.discovery.upload_actor_gallery_photo(aid, base64.b64encode(up_buf.getvalue()).decode("ascii"), "jpg", user_id=1)
    assert up_res["ok"] is True

    # Actors list & detail keep official avatar_path instead of junk_url or gif_url, while surfacing gif_url in live_portrait
    lst = client.get("/api/user/actors", params={"content_type": "jav"}, headers=admin).json()
    card = next(x for x in lst["items"] if x["id"] == aid)
    assert junk_name not in card["avatar"] and gif_name not in card["avatar"]
    assert card["avatar"] != ""
    assert gif_name in card["live_portrait"]

    det = client.get(f"/api/user/actors/{aid}", headers=admin).json()
    assert junk_name not in det["avatar"] and gif_name not in det["avatar"]
    assert gif_name in det["live_portrait"] and det["live_portrait_source"] == "gallery_gif"

    # Generated WebP takes priority over gallery GIF and serves 200 image/webp
    lp_dir = live_portrait_dir(ctx.discovery.assets_dir)
    lp_dir.mkdir(parents=True, exist_ok=True)
    lp_file = lp_dir / f"actor_{aid}_v{LIVE_PORTRAIT_VERSION}.webp"
    lp_file.write_bytes(b"RIFF" + b"\x00" * 5000)
    det2 = client.get(f"/api/user/actors/{aid}", headers=admin).json()
    assert f"/api/user/actors/{aid}/live-portrait" in det2["live_portrait"]
    assert det2["live_portrait_source"] == "local_video"
    r_lp = client.get(f"/api/user/actors/{aid}/live-portrait", headers=admin)
    assert r_lp.status_code == 200 and r_lp.headers["content-type"] == "image/webp"
    assert client.delete(f"/api/user/actors/{aid}/live-portrait", headers=admin).json()["deleted"] is True

    # 3. audit_actor_galleries removes web-sourced junk & marks bad=1, while preserving gfriends and user upload!
    aud = client.post("/api/user/actors/gallery/audit", json={"actor_id": aid}, headers=admin).json()
    assert aud["ok"] is True and aud["removed"] == 1
    with ctx.db.user_db() as uconn:
        rem = {r[0] for r in uconn.execute("SELECT url FROM actor_gallery WHERE actor_key='桃乃木テスト'")}
        bad_flag = uconn.execute(
            "SELECT bad FROM actor_photo_fingerprints WHERE url_key='https://example.org/junk-card.jpg'"
        ).fetchone()[0]
    assert junk_url not in rem
    assert gfriends_url in rem
    assert bad_flag == 1

    # 4. Equivalent auto clips are retained by byte value. The oldest
    # two must fit neither the full nor a partial third allocation.
    import server.media.live_portrait as lp_mod
    from server.media import portrait_storage
    budget_dir = tmp_path / "lp_budget"
    budget_dir.mkdir()
    old_max = lp_mod.LIVE_PORTRAIT_MAX_BYTES
    try:
        lp_mod.LIVE_PORTRAIT_MAX_BYTES = 10000
        with ctx.db.user_db() as conn:
            state = portrait_storage._load(conn, portrait_storage._ROTATION)
            for idx in range(4):
                actor_id = 5000 + idx
                f = budget_dir / f"actor_{actor_id}_v1.webp"
                f.write_bytes(b"x" * 5000)
                t = 1700000000 + idx * 10
                os.utime(f, (t, t))
                state[str(actor_id)] = {"rotated_at": t}
            portrait_storage._write(conn, portrait_storage._ROTATION, state)
        assert enforce_live_portrait_budget(budget_dir, db=ctx.db) == 2
        assert sorted(p.name for p in budget_dir.glob("*.webp")) == ["actor_5002_v1.webp", "actor_5003_v1.webp"]
    finally:
        lp_mod.LIVE_PORTRAIT_MAX_BYTES = old_max


def test_actor_wardrobe_recall_male_costars_single_tags_and_no_gallery_dup(client, tmp_path):
    from PIL import Image

    admin = login(client, "admin")
    ctx = client.app.state.ctx

    poster = tmp_path / "wardrobe_poster.jpg"
    Image.new("RGB", (300, 420), color=(45, 55, 75)).save(poster, format="JPEG")

    with ctx.db.catalog_db() as cconn:
        aid = int(cconn.execute(
            "INSERT INTO actors(canonical_name, aliases_json, gender, avatar_path, bio_json, updated_at) "
            "VALUES('新ありなテスト', '[]', 'female', ?, '{}', '2026-12-13')",
            (str(poster),),
        ).lastrowid)
        male_ids = []
        for idx in range(3):
            male_ids.append(int(cconn.execute(
                "INSERT INTO actors(canonical_name, aliases_json, gender, updated_at) "
                "VALUES(?, '[]', 'male', '2026-12-13')",
                (f"MaleStar{idx}",),
            ).lastrowid))

        # Film 1: solo actress + 3 male co-stars + single tag '高中女生' (previously dropped by cast_count>=4 AND score<3.0!)
        i1 = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, extrafanart_json, created_at, updated_at) "
            "VALUES('WD-001', 'WD-001', '青春校园故事', 'jav', '[\"新ありなテスト\",\"MaleStar0\",\"MaleStar1\",\"MaleStar2\"]', '[\"单体作品\",\"高中女生\"]', ?, '[]', '2026-12-13', '2026-12-13')",
            (str(poster),),
        ).lastrowid)
        # Film 2: single tag '恋腿癖' (previously dropped!)
        i2 = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, extrafanart_json, created_at, updated_at) "
            "VALUES('WD-002', 'WD-002', '美腿物语', 'jav', '[\"新ありなテスト\"]', '[\"恋腿癖\"]', ?, '[]', '2026-12-13', '2026-12-13')",
            (str(poster),),
        ).lastrowid)
        # Film 3: single tag '白天出轨' (previously dropped!)
        i3 = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, extrafanart_json, created_at, updated_at) "
            "VALUES('WD-003', 'WD-003', '午后秘密', 'jav', '[\"新ありなテスト\"]', '[\"白天出轨\"]', ?, '[]', '2026-12-13', '2026-12-13')",
            (str(poster),),
        ).lastrowid)
        cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?), (?, ?), (?, ?)", (i1, aid, i2, aid, i3, aid))
        for mid_a in male_ids:
            cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?)", (i1, mid_a))

    # Add 3 distinct actor_gallery items — must NOT appear as a duplicate '精修写真' card inside wardrobe!
    import io as _io
    with ctx.db.user_db() as uconn:
        for k in range(3):
            b = _io.BytesIO()
            Image.new("RGB", (300, 420), color=(45 + k * 25, 55, 75)).save(b, format="JPEG")
            fn, _ = ctx.discovery.save_photo_bytes(b.getvalue(), "jpg")
            uconn.execute(
                "INSERT INTO actor_gallery(user_id, actor_key, url, created_at) VALUES(1, '新ありなテスト', ?, '2026-12-13')",
                (f"/api/user/photo/{fn}",),
            )

    wd = client.get(f"/api/user/actors/{aid}/wardrobe", headers=admin).json()
    by_name = {o["name"]: o for o in wd["outfits"]}
    assert "精修写真" not in by_name
    assert "清纯制服" in by_name and by_name["清纯制服"]["film_count"] == 1
    assert "黑丝高跟" in by_name and by_name["黑丝高跟"]["film_count"] == 1
    assert "人妻居家" in by_name and by_name["人妻居家"]["film_count"] == 1


def test_cloud_streaming_instant_ttfb_and_plugin_rss_catalog_helpers(client, tmp_path):
    from server.media.streaming import CloudBlockCache

    # 1. CloudBlockCache instant-TTFB: first chunk is <= 64 KiB, streams continuously without 4 MiB wait, and caches head block
    sample = tmp_path / "cloud_sample.mp4"
    payload = bytes(range(256)) * 2048  # 512 KiB
    sample.write_bytes(payload)
    st = sample.stat()
    cache = CloudBlockCache(tmp_path / "play_cache", max_cache_mb=16, block_size=128 * 1024)

    # Small bounded probe reads and caches the complete aligned head block
    probe_chunks = list(cache.iter_range(sample, st.st_size, st.st_mtime_ns, 0, 65536))
    assert b"".join(probe_chunks) == payload[:65536]
    assert len(probe_chunks[0]) == 65536
    assert cache.upstream_reads == 1

    # Full sequential stream reuses the cached head before streaming the remainder
    full_chunks = list(cache.iter_range(sample, st.st_size, st.st_mtime_ns, 0, st.st_size))
    assert len(full_chunks[0]) <= 256 * 1024
    assert b"".join(full_chunks) == payload
    prev_upstream = cache.upstream_reads

    # Re-opening head 64 KiB now hits local SSD block 0 with ZERO upstream reads!
    reopen = b"".join(cache.iter_range(sample, st.st_size, st.st_mtime_ns, 0, 65536))
    assert reopen == payload[:65536]
    assert cache.upstream_reads == prev_upstream and cache.cache_hits >= 1

    # 2. Plugin host query_catalog_status & get_config work cleanly for external plugins
    ctx = client.app.state.ctx
    with ctx.db.catalog_db() as cconn:
        iid = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('PLUG-001', 'PLUG-001', 'Plugin Check', 'jav', '2026-12-13', '2026-12-13')"
        ).lastrowid)
        cconn.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, is_online, version_tags_json, created_at, updated_at) "
            "VALUES(?, 'lib-test', 'local', '/tmp/PLUG-001-cracked.mp4', 1, '[\"破解\"]', '2026-12-13', '2026-12-13')",
            (iid,),
        )
    host = ctx.plugins._host_api("ext-test", {"feed_url": "http://example.local/rss.xml"})
    st_map = host.query_catalog_status(["PLUG-001", "PLUG-999"])
    assert st_map["PLUG-001"]["exists"] is True and st_map["PLUG-001"]["has_file"] is True and st_map["PLUG-001"]["is_cracked"] is True
    assert st_map["PLUG-999"]["exists"] is False and st_map["PLUG-999"]["has_file"] is False
    assert host.get_config()["feed_url"] == "http://example.local/rss.xml"


def test_mcp_plugin_cocreation_full_loop_and_ui_contract(client):
    admin = login(client, "admin")
    # 1. Mint a real mcp:admin scoped token
    tok_res = client.post(
        "/api/v1/auth/tokens",
        headers=admin,
        json={"name": "mcp-cocreate-test", "scope": "mcp:admin"},
    )
    assert tok_res.status_code == 200
    mcp_headers = {"Authorization": f"Bearer {tok_res.json()['token']}"}

    def _mcp(tool_name: str, args: dict | None = None):
        r = client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": args or {}},
            },
        )
        assert r.status_code == 200
        return r.json()

    # 2. By default write_plugin_draft is blocked until Admin enables the toggle
    s0 = client.get("/api/v1/mcp/settings", headers=admin).json()
    assert s0["ok"] is True and s0["allow_plugin_write"] is False
    blocked = _mcp("write_plugin_draft", {"plugin_id": "demo-mcp-plug", "manifest": {}, "plugin_py": "def setup(api): pass"})
    assert "error" in blocked

    # 3. Enable via Admin UI setting API
    s1 = client.put("/api/v1/mcp/settings", headers=admin, json={"allow_plugin_write": True}).json()
    assert s1["ok"] is True and s1["allow_plugin_write"] is True
    info = client.get("/mcp/info").json()
    assert info["plugin_write_enabled"] is True

    manifest = {
        "id": "demo-mcp-plug",
        "name": "MCP Demo Plugin",
        "version": "1.0.0",
        "slot": "actions",
        "description": "Created via MCP",
        "entry": "plugin.py",
        "config_schema": {
            "type": "object",
            "properties": {
                "tag_prefix": {"type": "string", "title": "前缀", "default": "OK"},
                "api_token": {"type": "string", "title": "令牌", "format": "password"},
            },
        },
        "actions": [{"id": "ping", "label": "立即测试"}],
    }
    plugin_py = (
        "def setup(api):\n"
        "    def ping(payload):\n"
        "        pref = api.get_config('tag_prefix', 'OK')\n"
        "        return {'ok': True, 'summary': f'{pref}:pong', 'echo': payload.get('msg', '')}\n"
        "    api.register_action('ping', ping)\n"
        "    api.register_schedule('demo_mcp_plug_tick', lambda: {'ok': True, 'summary': 'tick'}, sla_minutes=720, name='Demo Tick')\n"
    )

    # Dry-run preview
    dr = _mcp("write_plugin_draft", {"plugin_id": "demo-mcp-plug", "manifest": manifest, "plugin_py": plugin_py})
    assert dr["result"]["structuredContent"]["dry_run"] is True

    # Confirm write -> sandbox test -> reload -> list -> configure -> invoke
    wr = _mcp(
        "write_plugin_draft",
        {"plugin_id": "demo-mcp-plug", "manifest": manifest, "plugin_py": plugin_py, "dry_run": False, "confirm": True},
    )
    assert wr["result"]["structuredContent"]["written"] is True

    sb = _mcp("test_plugin_sandbox", {"plugin_id": "demo-mcp-plug", "action_id": "ping", "action_payload": {"msg": "hi"}})
    assert sb["result"]["structuredContent"]["ok"] is True
    assert sb["result"]["structuredContent"]["callback_output"]["summary"] == "OK:pong"

    rl = _mcp("reload_plugins")
    assert rl["result"]["structuredContent"]["ok"] is True
    assert rl["result"]["structuredContent"]["failed"] == 0

    # Verify UI /api/v1/plugins exposes flattened top-level id, actions, config_schema.properties
    ui_list = client.get("/api/v1/plugins", headers=admin).json()
    plug = next((p for p in ui_list["items"] if p["id"] == "demo-mcp-plug"), None)
    assert plug is not None
    assert plug["actions"][0]["id"] == "ping"
    assert "tag_prefix" in plug["config_schema"]["properties"]

    # configure_plugin rejects secret/password fields over MCP, accepts non-secret fields
    sec_rej = _mcp("configure_plugin", {"plugin_id": "demo-mcp-plug", "config": {"api_token": "plain-secret"}})
    assert "error" in sec_rej
    cfg_ok = _mcp("configure_plugin", {"plugin_id": "demo-mcp-plug", "config": {"tag_prefix": "LIVE"}})
    assert cfg_ok["result"]["structuredContent"]["ok"] is True

    # invoke_plugin_action returns structured output with updated config!
    inv = _mcp("invoke_plugin_action", {"plugin_id": "demo-mcp-plug", "action_id": "ping", "payload": {"msg": "mcp"}})
    assert inv["result"]["structuredContent"]["ok"] is True
    assert inv["result"]["structuredContent"]["result"]["summary"] == "LIVE:pong"


def test_living_cover_and_clip_cloud_guard_and_cache(client, tmp_path):
    admin = login(client, "admin")
    ctx = client.app.state.ctx
    # Cloud-mounted item must fail closed (never touch ffmpeg / cloud disk)
    cloud_root = tmp_path / "cloud_115"
    cloud_root.mkdir()
    cloud_vid = cloud_root / "CLD-001.mp4"
    cloud_vid.write_bytes(b"\x00" * 1024)
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, read_only, config_json, created_at, updated_at) "
            "VALUES('lib-cloud-test', '网盘测试', 'local', ?, 1, '{\"is_cloud_mount\": true}', '2026-12-13', '2026-12-13')",
            (str(cloud_root),),
        )
        iid = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('CLD-001', 'CLD-001', 'Cloud Guard Check', 'jav', '2026-12-13', '2026-12-13')"
        ).lastrowid)
        cconn.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, is_online, is_strm, created_at, updated_at) "
            "VALUES(?, 'lib-cloud-test', 'local', ?, 1, 0, '2026-12-13', '2026-12-13')",
            (iid, str(cloud_vid)),
        )

    ens = client.post(f"/api/user/items/{iid}/live-cover/ensure", headers=admin, json={"variant": "poster"}).json()
    assert ens["ok"] is False and ens["reason"] == "cloud_skip"

    gif_res = client.post(f"/api/user/clips/{iid}/export-gif", headers=admin, json={"start_sec": 10, "duration_sec": 3})
    assert gif_res.status_code == 400

    # Pre-cached live cover files surface cleanly on item detail & browse cards and serve image/webp
    from server.media.live_portrait import live_cover_dir

    lc_dir = live_cover_dir(ctx.discovery.assets_dir)
    lc_dir.mkdir(parents=True, exist_ok=True)
    fake_webp = b"RIFF" + b"\x00" * 5000
    (lc_dir / f"item_{iid}_v1.webp").write_bytes(fake_webp)
    (lc_dir / f"item_{iid}_wide_v1.webp").write_bytes(fake_webp)

    det = client.get(f"/api/user/item/{iid}", headers=admin).json()
    assert "/live-cover" in det.get("live_cover", "")
    assert "variant=wide" in det.get("live_cover_wide", "")

    br = client.get("/api/user/browse", headers=admin, params={"q": "CLD-001"}).json()
    assert br["items"] and "/live-cover" in br["items"][0].get("live_cover", "")

    img_r = client.get(det["live_cover"])
    assert img_r.status_code == 200 and img_r.headers["content-type"].startswith("image/webp")


def test_storage_clean_protects_extrafanart_stills_and_actor_avatars(client):
    ctx = client.app.state.ctx
    res_dir = ctx.discovery.assets_dir / "resources" / "00"
    res_dir.mkdir(parents=True, exist_ok=True)
    poster_f = res_dir / "poster01.webp"
    still_f = res_dir / "still01.webp"
    avatar_f = res_dir / "avatar01.webp"
    orphan_f = res_dir / "orphan01.webp"
    for f in (poster_f, still_f, avatar_f, orphan_f):
        f.write_bytes(b"RIFF" + b"\x00" * 2048)

    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, poster_path, extrafanart_json, created_at, updated_at) "
            "VALUES('ST-001', 'ST-001', 'Still Protect', ?, ?, '2026-12-13', '2026-12-13')",
            (str(poster_f), json.dumps([str(still_f)])),
        )
        cconn.execute(
            "INSERT INTO actors(canonical_name, avatar_path, updated_at) VALUES('TestActress', ?, '2026-12-13')",
            (str(avatar_f),),
        )

    split = ctx.search_stats_tier._scan_legacy_resources_split()
    assert split["ref_files"] == 3
    assert split["cache_files"] == 1

    res = ctx.search_stats_tier.clean_storage("legacy_resources_cache")
    assert res["removed"] == 1
    assert res["preserved_protected_files"] == 3
    assert poster_f.is_file() and still_f.is_file() and avatar_f.is_file()
    assert not orphan_f.is_file()


def test_ten_point_batch_facets_plot_tags_wardrobe_radar_magnets_and_rotation(client, tmp_path, monkeypatch):
    import os
    from PIL import Image
    from server.ingest.sniffer import parse_javbus_ajax_magnets_html, parse_javdb_magnets_html

    admin = login(client, "admin")
    ctx = client.app.state.ctx

    # 1. Seed 5 tags + 1 actor + 2 films + stills
    poster = ctx.settings.assets_dir / "posters" / "batch10_p.jpg"
    still = ctx.settings.assets_dir / "stills" / "batch10_s.jpg"
    poster.parent.mkdir(parents=True, exist_ok=True)
    still.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (240, 360), color=(20, 40, 80)).save(poster, format="JPEG")
    Image.new("RGB", (640, 360), color=(30, 60, 90)).save(still, format="JPEG")

    with ctx.db.catalog_db() as cconn:
        aid = int(cconn.execute(
            "INSERT INTO actors(canonical_name, gender, avatar_path, updated_at) VALUES('桃乃木テスト', 'female', ?, '2026-12-13')",
            (str(poster),),
        ).lastrowid)
        i1 = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, fanart_path, extrafanart_json, created_at, updated_at) "
            "VALUES('IPX-901', 'IPX-901', '职场女上司的故事', 'jav', '[\"桃乃木テスト\"]', '[\"OL\",\"TagA\",\"TagB\",\"TagC\",\"TagD\"]', ?, ?, ?, '2026-12-13', '2026-12-13')",
            (str(poster), str(still), json.dumps([str(still)])),
        ).lastrowid)
        i2 = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, actors_json, tags_json, poster_path, fanart_path, extrafanart_json, created_at, updated_at) "
            "VALUES('IPX-902', 'IPX-902', '普通剧情测试', 'jav', '[\"桃乃木テスト\"]', '[\"纯爱\",\"TagE\"]', ?, ?, '[]', '2026-12-13', '2026-12-13')",
            (str(poster), str(still)),
        ).lastrowid)
        cconn.execute("INSERT INTO item_actors(item_id, actor_id) VALUES(?, ?), (?, ?)", (i1, aid, i2, aid))

    # 1a. Facets /api/v1/facets/top supports offset pagination + total + has_more
    p1 = client.get("/api/v1/facets/top", params={"kind": "tag", "limit": 2, "offset": 0}, headers=admin).json()
    p2 = client.get("/api/v1/facets/top", params={"kind": "tag", "limit": 2, "offset": 2}, headers=admin).json()
    assert p1["total"] >= 5 and p1["has_more"] is True and len(p1["items"]) == 2
    assert len(p2["items"]) == 2 and {x["name"] for x in p1["items"]}.isdisjoint({x["name"] for x in p2["items"]})

    # 2. Plot tags: zero-AI backfill + LEGACY-ID ghost exclusion + covers + tag/scenes/items contract
    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO media_chapters(canonical_key, chapters_json, summary, status, updated_at) VALUES('IPX-901', ?, '时间停止办公室偷袭剧情', 'ok', '2026-12-13')",
            (json.dumps([{"idx": 1, "start_ms": 10000, "end_ms": 90000, "title": "时间停止的办公室", "detail": "趁大家静止展开行动", "tags": ["办公室"], "quote_text": "谁也动不了吧"}]),),
        )
        uconn.execute(
            "INSERT INTO media_plot_tags(canonical_key, tag_name, created_at) VALUES('LEGACY-ID-99999', '时间停止', '2026-12-13')"
        )
    # Must NOT invoke LLM at all
    monkeypatch.setattr(ctx.llm, "chat_complete", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("LLM must not be called")))
    add_res = client.post("/api/user/plot-tags/add", json={"name": "时间停止", "aliases": ["时停"]}, headers=admin).json()
    assert add_res["ok"] is True and add_res["new_bindings"] >= 1
    pt_list = client.get("/api/user/plot-tags", params={"limit": 50}, headers=admin).json()
    ts_row = next(x for x in pt_list["items"] if x["tag"] == "时间停止")
    assert ts_row["film_count"] == 1 and ts_row["cover"]  # LEGACY-ID-99999 excluded, cover resolved!
    pt_media = client.get(f"/api/user/plot-tags/{ts_row['id']}/media", headers=admin).json()
    assert pt_media["tag"]["name"] == "时间停止"
    assert len(pt_media["items"]) == 1 and pt_media["items"][0]["number"] == "IPX-901"
    assert pt_media["items"][0]["poster"]
    assert len(pt_media["scenes"]) == 1 and pt_media["scenes"][0]["metadata_id"] == i1

    # 3. Wardrobe: film_count === len(stills), prefers still over poster, ignores unrelated '纯爱'
    wd = client.get(f"/api/user/actors/{aid}/wardrobe", headers=admin).json()
    ol = next(o for o in wd["outfits"] if o["name"] == "职场 OL")
    assert ol["film_count"] == 1 and len(ol["stills"]) == 1
    assert ol["stills"][0]["is_poster"] is False  # Still beat poster!

    # 4. Radar counts: ActorDetailPage vs RadarPage MUST match identically (exclude compilations, ignored, tombstones!)
    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO radar_follows(user_id, actor_key, created_at) VALUES(1, '桃乃木テスト', '2026-12-13')"
        )
        uconn.execute(
            "INSERT INTO radar_items(actor_key, canonical_key, state, meta_json, updated_at) VALUES"
            "('桃乃木テスト', 'IPX-901', 'new', '{\"number\":\"IPX-901\"}', '2026-12-13'),"
            "('桃乃木テスト', 'IPX-903', 'new', '{\"number\":\"IPX-903\"}', '2026-12-13'),"
            "('桃乃木テスト', 'IPX-999', 'folded_compilation', '{\"number\":\"IPX-999\",\"is_compilation\":true}', '2026-12-13'),"
            "('桃乃木テスト', 'IPX-998', 'ignored', '{\"number\":\"IPX-998\"}', '2026-12-13')"
        )
    ad = client.get(f"/api/user/actors/{aid}", headers=admin).json()
    rd = client.get("/api/user/radar", params={"actor_id": aid}, headers=admin).json()
    f_row = next(f for f in rd["follows"] if f["actor_id"] == aid)
    # Metadata alone isn't ownership. Only after both actual sources appear
    # should the original two-owned / one-missing assertions hold.
    assert ad["radar_progress"]["missing_count"] == f_row["missing_count"] == 2
    assert ad["radar_progress"]["owned_count"] == f_row["owned_count"] == 0
    with ctx.db.catalog_db() as cconn:
        cconn.executemany(
            "INSERT INTO catalog_sources(item_id,provider,library_key,file_path,created_at,updated_at) "
            "VALUES(?,'local','local',?,'2026-12-13','2026-12-13')",
            [(i1, "/media/IPX-901.mp4"), (i2, "/media/IPX-902.mp4")],
        )
    ad = client.get(f"/api/user/actors/{aid}", headers=admin).json()
    rd = client.get("/api/user/radar", params={"actor_id": aid}, headers=admin).json()
    f_row = next(f for f in rd["follows"] if f["actor_id"] == aid)
    assert ad["radar_progress"]["missing_count"] == f_row["missing_count"] == 1
    assert ad["radar_progress"]["owned_count"] == f_row["owned_count"] == 2
    assert ad["radar_progress"]["total_count"] == f_row["total_count"] == 3

    # 5. Magnet parsers (JavDB + JavBus AJAX) & unified links/items contract
    jdb_html = (
        '<div id="magnets-content"><div class="item columns">'
        '<a href="magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567">'
        '<span class="name">IPX-903-C.mp4</span><span class="tag is-warning">字幕</span>'
        '<span class="meta">4.85GB, 1個文件</span></a></div></div></div>'
    )
    jdb_mags = parse_javdb_magnets_html(jdb_html, "IPX-903")
    assert len(jdb_mags) == 1 and "xl=" in jdb_mags[0]
    jb_ajax = (
        '<tr><td><a href="magnet:?xt=urn:btih:fedcba9876543210fedcba9876543210fedcba98">IPX-903.mkv</a> '
        '<span>高清</span> <span>字幕</span></td><td>3.20GB</td></tr>'
    )
    jb_mags = parse_javbus_ajax_magnets_html(jb_ajax, "IPX-903")
    assert len(jb_mags) == 1 and "xl=" in jb_mags[0]
    ing = ctx.sniffer.ingest_links_for_item("IPX-903", jdb_mags + jb_mags)
    assert ing["ok"] is True and len(ing["links"]) == 2 and ing["links"][0]["size_text"].endswith("GB")

    # 6. Batch AI backfill compat endpoints
    assert client.get("/api/user/chapters/backfill/estimate?limit=20", headers=admin).status_code == 200
    assert client.post("/api/user/chapters/policy", json={"warm_mode": "new_only", "offpeak_only": True}, headers=admin).json()["warm_mode"] == "new_only"
    assert client.get("/api/user/vision/engine", headers=admin).status_code == 200
    assert client.get("/api/v1/translate/backfill/status", headers=admin).status_code == 200

    # 7. Actor live portrait 7-day periodic rotation
    lp_dir = ctx.discovery.assets_dir / "live_portraits"
    lp_dir.mkdir(parents=True, exist_ok=True)
    stale_f = lp_dir / f"actor_{aid}_v1.webp"
    stale_f.write_bytes(b"RIFF" + b"0" * 5000)
    old_ts = time.time() - 10 * 86400
    os.utime(stale_f, (old_ts, old_ts))
    rotated_calls: list[tuple[int, bool]] = []
    monkeypatch.setattr("server.domains.discovery.local_actor_films", lambda _db, _aid: [(i1, poster, 3600)])
    monkeypatch.setattr(
        ctx.discovery,
        "generate_live_portrait",
        lambda target_aid, regenerate=False: (rotated_calls.append((target_aid, regenerate)) or {"ok": True}),
    )
    rot_res = ctx.discovery.rotate_stale_live_portraits(max_age_days=7, max_rotate=4)
    assert rot_res["rotated"] == 1 and rotated_calls == [(aid, True)]


def test_ffmpeg_global_concurrency_and_thread_guard(monkeypatch):
    import subprocess
    import threading
    from server.media import ffmpeg_guard

    # 1. Thread cap injection always bounds ffmpeg right after binary
    cmd = ffmpeg_guard.inject_ffmpeg_threads(["ffmpeg", "-i", "in.mp4", "out.webp"], threads=2)
    assert cmd[:3] == ["ffmpeg", "-threads", "2"]
    assert ffmpeg_guard.inject_ffmpeg_threads(cmd, threads=4) == cmd  # Idempotent

    # 2. Global heavy semaphore strictly allows max 1 concurrent encode; 2nd fast-fails with FFmpegBusyError
    started = threading.Event()
    release = threading.Event()
    observed_cmds: list[list[str]] = []

    def _fake_run(safe_cmd, **_kw):
        observed_cmds.append(list(safe_cmd))
        started.set()
        release.wait(timeout=3.0)
        return subprocess.CompletedProcess(safe_cmd, 0, b"", b"")

    monkeypatch.setattr(ffmpeg_guard.subprocess, "run", _fake_run)
    t = threading.Thread(
        target=lambda: ffmpeg_guard.run_ffmpeg_guarded(["ffmpeg", "-i", "a.mp4", "b.webp"], mode="heavy", timeout=5),
        daemon=True,
    )
    t.start()
    assert started.wait(timeout=2.0)
    assert ffmpeg_guard.is_heavy_ffmpeg_busy() is True
    with pytest.raises(ffmpeg_guard.FFmpegBusyError):
        ffmpeg_guard.run_ffmpeg_guarded(["ffmpeg", "-i", "c.mp4", "d.webp"], mode="heavy", wait_timeout=0.05)
    release.set()
    t.join(timeout=2.0)
    assert ffmpeg_guard.is_heavy_ffmpeg_busy() is False
    assert observed_cmds and observed_cmds[0][1:3] == ["-threads", str(ffmpeg_guard._HEAVY_THREADS)]


def test_subtitle_discovery_and_ingest_survive_fuse_enotconn(client, tmp_path, monkeypatch):
    import errno
    from pathlib import Path

    ctx = client.app.state.ctx
    loc_dir = tmp_path / "local_cracked" / "ABF-338"
    loc_dir.mkdir(parents=True)
    loc_vid = loc_dir / "ABF-338-cracked.mp4"
    loc_vid.write_bytes(b"0" * 1024)
    cloud_vid = tmp_path / "cloud_fuse" / "ABF-338" / "ABF-338.mp4"

    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, read_only, config_json, created_at, updated_at) "
            "VALUES('lib-local', '本地破解', 'local', ?, 0, '{\"is_cloud_mount\":false}', '2026-12-14', '2026-12-14'),"
            "('lib-cloud', '网盘破解', 'local', ?, 1, '{\"is_cloud_mount\":true}', '2026-12-14', '2026-12-14')",
            (str(tmp_path / "local_cracked"), str(tmp_path / "cloud_fuse")),
        )
        iid = int(cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('ABF-338', 'ABF-338', 'Test Local+Cloud', 'jav', '2026-12-14', '2026-12-14')"
        ).lastrowid)
        cconn.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, file_size, is_online, is_strm, created_at, updated_at) "
            "VALUES(?, 'lib-local', 'local', ?, 1024, 1, 0, '2026-12-14', '2026-12-14'),"
            "(?, 'lib-cloud', 'local', ?, 2048, 1, 0, '2026-12-14', '2026-12-14')",
            (iid, str(loc_vid), iid, str(cloud_vid)),
        )

    orig_is_dir = Path.is_dir

    def _boom_on_cloud(self):
        if "cloud_fuse" in str(self):
            raise OSError(errno.ENOTCONN if hasattr(errno, "ENOTCONN") else 107, "Transport endpoint is not connected", str(self))
        return orig_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", _boom_on_cloud)

    # Both include_cloud=False and include_cloud=True MUST survive ENOTCONN cleanly!
    assert ctx.subtitles.discover_subtitles("ABF-338", include_cloud=False) == []
    assert ctx.subtitles.discover_subtitles("ABF-338", include_cloud=True) == []

    # Humanized error helper translates Errno 107 into plain actionable Chinese
    msg = ctx.ingest_pipeline._humanize_error(OSError(107, "Transport endpoint is not connected", "/media2/破解/ABF-338"))
    assert "网盘挂载连接暂时断开" in msg and "Errno 107" not in msg


def test_ingest_reuses_existing_metadata_and_batch_retries_same_error(client, monkeypatch):
    admin = login(client, "admin")
    ctx = client.app.state.ctx

    # 1. Existing film already has complete metadata (title + poster + actors) — NO NFO on new file, NO tier0_status!
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, poster_path, actors_json, created_at, updated_at) "
            "VALUES('STAR-862', 'STAR-862', '已有完整标题', 'jav', '/data/assets/p.jpg', '[\"Actor\"]', '2026-12-14', '2026-12-14')"
        )

    scrape_calls = []
    monkeypatch.setattr(ctx.scraper, "scrape_number", lambda *a, **kw: scrape_calls.append(a))

    st1 = ctx.ingest_pipeline._run_stage1(
        {"canonical_key": "STAR-862", "library_key": "lib-5", "file_path": "/media/破解/STAR-862.mp4", "has_nfo": False, "is_non_standard": False},
        {},
    )
    assert st1["reused_existing_meta"] is True
    assert st1["scraped"] is False
    assert scrape_calls == []  # External scraper MUST NOT be called!

    # 2. Batch retry by same error_group and state='failed'
    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO ingest_pipeline_jobs(canonical_key, library_key, file_path, has_nfo, is_non_standard, stage, state, stage_results_json, attempts, last_error, created_at, updated_at, finished_at) "
            "VALUES('STAR-862', 'lib-5', '/media/破解/STAR-862.mp4', 1, 0, 2, 'failed', '{}', 1, \"[Errno 107] Transport endpoint is not connected: '/media2/a'\", '2026-12-14', '2026-12-14', ''),"
            "('IPX-598', 'lib-5', '/media/破解/IPX-598.mp4', 1, 0, 2, 'failed', '{}', 1, \"[Errno 107] Transport endpoint is not connected: '/media2/b'\", '2026-12-14', '2026-12-14', ''),"
            "('OTHER-1', 'lib-5', '/media/破解/OTHER-1.mp4', 0, 0, 1, 'failed', '{}', 1, '其他独立错误', '2026-12-14', '2026-12-14', '')"
        )

    from server.providers.base import upsert_catalog_source
    hidden = client.get("/api/v1/ingest/pipeline/status", params={"state": "failed"}, headers=admin).json()
    assert not any(r["canonical_key"] == "STAR-862" for r in hidden["recent_jobs"])
    with ctx.db.catalog_db() as db:
        iid = db.execute("SELECT id FROM catalog_items WHERE canonical_key='STAR-862'").fetchone()[0]
        upsert_catalog_source(db, item_id=iid, provider="local", library_key="lib-5",
                              file_path="/media/破解/STAR-862.mp4", is_online=True)
    st_res = client.get("/api/v1/ingest/pipeline/status", params={"state": "failed", "limit": 20}, headers=admin).json()
    by_ck = {r["canonical_key"]: r for r in st_res["recent_jobs"]}
    assert by_ck["STAR-862"]["error_group"] == "网盘挂载连接断开"
    assert by_ck["STAR-862"]["same_error_count"] == 2
    assert by_ck["OTHER-1"]["same_error_count"] == 1

    # Retry ONLY the same error group ('网盘挂载连接断开') without touching OTHER-1
    monkeypatch.setattr(ctx.ingest_pipeline, "start_worker", lambda: None)
    r_same = client.post(
        "/api/v1/ingest/pipeline/retry",
        json={"state": "failed", "error_group": "网盘挂载连接断开", "reset_stage": False},
        headers=admin,
    ).json()
    assert r_same["ok"] is True and r_same["retried"] == 2
    assert set(r_same["canonical_keys"]) == {"STAR-862", "IPX-598"}

    # Retry remaining failed ('OTHER-1')
    r_all = client.post("/api/v1/ingest/pipeline/retry", json={"state": "failed"}, headers=admin).json()
    assert r_all["ok"] is True and r_all["retried"] == 1 and r_all["canonical_keys"] == ["OTHER-1"]


def test_list_item_subtitles_and_stage3_never_touch_cloud_fuse(client, tmp_path, monkeypatch):
    import errno
    from pathlib import Path

    ctx = client.app.state.ctx
    local_dir = tmp_path / "local_ok"
    cloud_dir = tmp_path / "cloud_fuse_dead"
    local_dir.mkdir()
    cloud_dir.mkdir()
    local_vid = local_dir / "ABF-319-cracked.mp4"
    local_vid.write_bytes(b"v")
    cloud_vid = cloud_dir / "ABF-319-cracked.mp4"
    cloud_vid.write_bytes(b"v")
    cloud_sub = cloud_dir / "ABF-319-cracked.zh.srt"
    cloud_sub.write_text("1\n00:00:01,000 --> 00:00:02,000\nhello\n", encoding="utf-8")

    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('loc_s3', '本地', 'local', ?, '{\"is_cloud_mount\": false}', '2026-12-14', '2026-12-14'),"
            "('cld_s3', '网盘', 'local', ?, '{\"is_cloud_mount\": true}', '2026-12-14', '2026-12-14')",
            (str(local_dir), str(cloud_dir)),
        )
        cur = cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, created_at, updated_at) "
            "VALUES('ABF-319', 'ABF-319', 'Test', 'jav', '2026-12-14', '2026-12-14')"
        )
        iid = int(cur.lastrowid)
        cconn.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, is_online, is_strm, created_at, updated_at) "
            "VALUES(?, 'loc_s3', 'local', ?, 1, 0, '2026-12-14', '2026-12-14'),"
            "(?, 'cld_s3', 'local', ?, 1, 0, '2026-12-14', '2026-12-14')",
            (iid, str(local_vid), iid, str(cloud_vid)),
        )

    # list_item_subtitles(include_cloud=False) MUST skip cloud_fuse_dead completely
    res_no_cloud = ctx.subtitles.list_item_subtitles("ABF-319", include_cloud=False)
    assert res_no_cloud["local"] == []

    # Even if include_cloud=True hits ENOTCONN on Path.is_file/stat, it MUST NOT raise
    orig_is_file = Path.is_file

    def _boom_file(self):
        if "cloud_fuse_dead" in str(self):
            raise OSError(errno.ENOTCONN if hasattr(errno, "ENOTCONN") else 107, "Transport endpoint is not connected", str(self))
        return orig_is_file(self)

    monkeypatch.setattr(Path, "is_file", _boom_file)
    res_cloud_err = ctx.subtitles.list_item_subtitles("ABF-319", include_cloud=True)
    assert res_cloud_err["local"] == []

    # Stage 3 passes include_cloud=False into list_item_subtitles and completes cleanly
    seen_flags = []
    orig_list = ctx.subtitles.list_item_subtitles

    def _spy_list(ck, *, user_id=1, include_cloud=True):
        seen_flags.append(include_cloud)
        return orig_list(ck, user_id=user_id, include_cloud=include_cloud)

    monkeypatch.setattr(ctx.subtitles, "list_item_subtitles", _spy_list)
    monkeypatch.setattr(ctx.subtitles, "auto_match_one", lambda *a, **kw: {"ok": False, "saved": False, "reason": "no_candidate"})
    st3 = ctx.ingest_pipeline._run_stage3(
        {"canonical_key": "ABF-319", "library_key": "loc_s3", "file_path": str(local_vid), "is_non_standard": False},
        {},
    )
    assert seen_flags == [False]
    assert st3["matched"] is False


def test_eight_item_upgrades_wardrobe_cloud_vision_plot_prune_triage_affix_creator_sniff(client, tmp_path, monkeypatch):
    import io
    import json
    import time
    from PIL import Image
    from server.ai.subtitles import MAX_AUTO_PROMOTED_PLOT_TAGS, is_noisy_plot_tag, prune_exploded_plot_tags
    from server.db.canonical import is_junk_ad_video

    admin = login(client, "admin")
    ctx = client.app.state.ctx

    # 1. Cloud-mounted film with local cached still MUST be indexed by start_vision_backfill (while raw cloud disk path is skipped)
    cloud_dir = tmp_path / "cloud_mnt"
    cloud_dir.mkdir()
    local_asset = ctx.settings.assets_dir / "cloud_cached_still.jpg"
    local_asset.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (640, 480), (190, 140, 120))
    for y in range(120, 360):
        for x in range(240, 400):
            im.putpixel((x, y), (225, 180, 155))
    im.save(local_asset, format="JPEG", quality=88)

    raw_cloud_still = cloud_dir / "never_touch.jpg"
    raw_cloud_still.write_bytes(local_asset.read_bytes())

    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('cld_v', '网盘库', 'local', ?, '{\"is_cloud_mount\": true}', '2026-12-14', '2026-12-14')",
            (str(cloud_dir),),
        )
        cur = cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, content_type, extrafanart_json, created_at, updated_at) "
            "VALUES('CLD-101', 'CLD-101', 'Cloud Film', 'jav', ?, '2026-12-14', '2026-12-14')",
            (json.dumps([str(local_asset), str(raw_cloud_still)]),),
        )
        ci1 = int(cur.lastrowid)
        cconn.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, is_online, is_strm, created_at, updated_at) "
            "VALUES(?, 'cld_v', 'local', ?, 1, 0, '2026-12-14', '2026-12-14')",
            (ci1, str(cloud_dir / "CLD-101.mp4")),
        )

    bf = ctx.vision.start_vision_backfill(limit=10)
    assert bf["ok"] is True
    for _ in range(60):
        st = ctx.vision.vision_status()
        if not st["backfill"]["running"]:
            break
        time.sleep(0.05)
    assert st["backfill"]["done"] >= 1 and st["backfill"]["indexed"] >= 1
    with ctx.db.user_db() as uconn:
        indexed_refs = [r[0] for r in uconn.execute("SELECT still_ref FROM still_attrs WHERE canonical_key='CLD-101'").fetchall()]
    assert str(local_asset) in indexed_refs and str(raw_cloud_still) not in indexed_refs

    # 2. Plot-tag explosion pruning + custom tag immunity
    assert is_noisy_plot_tag("单体作品") is True
    assert is_noisy_plot_tag("高潮沉沦") is True
    assert is_noisy_plot_tag("出差同房") is False
    with ctx.db.user_db() as uconn:
        for i in range(45):
            uconn.execute(
                "INSERT OR REPLACE INTO plot_tags(name, status, hit_count, created_at) VALUES(?, 'promoted', ?, '2026-12-14')",
                (f"新剧情{i:02d}", 200 - i),
            )
        for bad in ("单体作品", "高画质", "高潮沉沦", "快感沉沦"):
            uconn.execute(
                "INSERT OR REPLACE INTO plot_tags(name, status, hit_count, created_at) VALUES(?, 'promoted', 5000, '2026-12-14')",
                (bad,),
            )
        res_prune = prune_exploded_plot_tags(uconn)
        kept_promoted = [r[0] for r in uconn.execute("SELECT name FROM plot_tags WHERE status='promoted'").fetchall()]
        assert len(kept_promoted) <= MAX_AUTO_PROMOTED_PLOT_TAGS
        assert not ({"单体作品", "高画质", "高潮沉沦", "快感沉沦"} & set(kept_promoted))
    ctx.subtitles.add_custom_plot_tag("私藏桥段")
    with ctx.db.user_db() as uconn:
        prune_exploded_plot_tags(uconn)
        assert uconn.execute("SELECT status FROM plot_tags WHERE name='私藏桥段'").fetchone()[0] == "custom"

    # 3. Triage ignored tombstone MUST NOT return to open inbox
    t1 = ctx.scraper._record_triage(
        file_path="/media/giga/SPSG-06.mp4 at Streamtape.com.mp4",
        library_key="lib-4",
        extracted_number="SPSG-06",
        status="red",
        reason_code="ALL_SOURCES_MISS",
        reason_human="未命中",
        impact_scope="single",
        suggested_fixes=[],
        diagnostics={},
    )
    ctx.triage.batch_action([t1["triage_id"]], "ignore")
    # Re-recording either full path OR bare number MUST stay ignored!
    ctx.scraper._record_triage(
        file_path="/media/giga/SPSG-06.mp4 at Streamtape.com.mp4",
        library_key="lib-4",
        extracted_number="SPSG-06",
        status="red",
        reason_code="ALL_SOURCES_MISS",
        reason_human="未命中",
        impact_scope="single",
        suggested_fixes=[],
        diagnostics={},
    )
    ctx.scraper._record_triage(
        file_path="SPSG-06",
        library_key="lib-4",
        extracted_number="SPSG-06",
        status="red",
        reason_code="ALL_SOURCES_MISS",
        reason_human="未命中",
        impact_scope="single",
        suggested_fixes=[],
        diagnostics={},
    )
    open_ids = [it["extracted_number"] for it in ctx.triage.list_items("open")]
    assert "SPSG-06" not in open_ids

    # 4. MDCx/Amane junk ad video filter, builtin rules, deletion tombstone & auto-discovery
    assert is_junk_ad_video("美女荷官在线发牌直播盒子.mp4") is True
    assert is_junk_ad_video("SSIS-406-C.mp4") is False
    ident, _hits = ctx.scraper.affix.parse_with_learned_rules("2048论坛@fun2048.com-SSIS-406 at Streamtape.com.mp4")
    assert ident.canonical_key == "SSIS-406"
    disc = ctx.scraper.affix.auto_discover_affixes([
        "zz99demo.cc@SSIS-101.mp4",
        "zz99demo.cc@SSIS-102.mp4",
        "zz99demo.cc@SSIS-103.mp4",
    ])
    assert disc["ok"] is True and disc["added"] >= 1
    assert any(r["pattern"].lower() == "zz99demo.cc@" and r.get("source") == "auto" for r in ctx.scraper.affix.list_rules())

    # 5. Popular creator auto-sniffer & subscription toggle
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO actors(canonical_name, creator_kind, aliases_json, social_handle, updated_at) "
            "VALUES('HongKongDoll', 'onlyfans', '[\"玩偶姐姐\"]', '@hongkongdoll', '2026-12-14')"
        )
        cid = int(cconn.execute("SELECT last_insert_rowid()").fetchone()[0])

    # Stub external network in sniffer and test plugin/denoiser + subscribe endpoints
    monkeypatch.setattr(
        ctx.sniffer,
        "sniff_creator_resources",
        lambda name, **kw: {
            "ok": True,
            "creator_name": name,
            "queries": [name, "玩偶姐姐"],
            "items": [
                {"uri": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567", "title": "玩偶姐姐 4K 无水印合集", "size_text": "2.40 GB", "badges": ["4K", "无水印"], "score": 92},
            ],
            "note": "",
        },
    )
    sr = client.post(f"/api/v1/creators/{cid}/sniff", json={"limit": 10}, headers=admin)
    assert sr.status_code == 200 and sr.json()["ok"] is True and len(sr.json()["items"]) == 1
    sub1 = client.post(f"/api/v1/creators/{cid}/subscribe", json={"subscribed": True}, headers=admin)
    assert sub1.status_code == 200 and sub1.json()["subscribed"] is True
    subs = client.get("/api/v1/creators/subscriptions", headers=admin)
    assert subs.status_code == 200 and cid in subs.json()["creator_ids"]


def test_translate_plan_real_counts_and_background_policy(client):
    admin = login(client, "admin")
    ctx = client.app.state.ctx
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, plot, content_type, created_at, updated_at) "
            "VALUES('TR-001', 'TR-001', '新任女教師のひみつ授業をもう一度', '学園でおきた不思議な出来事をまとめました', 'jav', '2026-12-14', '2026-12-14'),"
            "('TR-002', 'TR-002', '温泉旅館でのしっとり一夜物語', '静かな夜に二人は出会ってしまったのです', 'jav', '2026-12-14', '2026-12-14'),"
            "('TR-003', 'TR-003', '已有中文标题', '这是完整的中文简介。', 'jav', '2026-12-14', '2026-12-14')"
        )

    # Undecided subscription entries are ineligible until explicitly wanted.
    assert client.get("/api/v1/translate/plan?limit=1", headers=admin).json()["pending_total"] == 0
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO watch_later(user_id,canonical_key,created_at) VALUES(1,?,'t')",
                         [(ck,) for ck in ("TR-001", "TR-002", "TR-003")])

    # Even with limit=1, pending_total MUST reflect full library (2), NOT capped at 1!
    plan = client.get("/api/v1/translate/plan?limit=1", headers=admin).json()
    assert plan["ok"] is True
    assert plan["pending_total"] == 2
    assert plan["done_total"] == 1
    assert plan["eligible_total"] == 3
    assert plan["batch_count"] == 1
    assert len(plan["candidates"]) == 1
    assert plan["policy"]["warm_mode"] == "new_only"

    # Persist background auto-backfill + offpeak policy
    p_put = client.put(
        "/api/v1/translate/policy",
        json={"warm_mode": "backfill", "offpeak_only": True},
        headers=admin,
    ).json()
    assert p_put["ok"] is True and p_put["warm_mode"] == "backfill" and p_put["offpeak_only"] is True
    st = client.get("/api/v1/translate/backfill/status", headers=admin).json()
    assert st["policy"]["warm_mode"] == "backfill" and st["policy"]["offpeak_only"] is True
























