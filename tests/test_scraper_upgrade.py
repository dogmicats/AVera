"""Offline scraper upgrade checks using actual SQLite stores and FastAPI routes."""
import copy
import errno
import json
import os
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from server.config import ProxyRouter
from server.db.canonical import parse_media_identity
from server.db.connection import DatabaseManager
from server.media.classifier import classify_media_item
from server.providers.base import canonical_source_path
from server.providers.local_dir import LocalDirProvider
from server.scraper.affix_learner import AffixLearner, cleanup_polluted_rules
from server.scraper.engine import ScraperEngine
from server.scraper.mirrors import DEFAULT_MIRROR_POOLS
from server.scraper.rule_packs import RulePackManager
from server.scraper.source_policy import family
from test_subscription_inventory import api, _catalog, _source


@pytest.mark.parametrize("found,match", [("ABW-265", True), ("118ABW00265", True),
    ("ABW00265", True), ("ABW2650", False), ("VRABW265", False), ("ZZ-265", False)])
def test_product_identity_rejects_related_codes(found, match):
    from server.scraper.adapters import _matches_canonical_code
    assert _matches_canonical_code(found, "ABW-265") is match
    assert _matches_canonical_code("THP67", "THP-067")


def test_avbase_uses_rich_same_work_and_rejects_wrong_work():
    from server.scraper.adapters import AVBaseAdapter
    work = {"work_id": "ABW-265", "title": "Film", "products": [
        {"source": "DMM", "image_url": "https://example.test/nowprinting.jpg"},
        {"source": "MGS", "image_url": "https://example.test/cover.jpg",
         "sample_image_urls": ["https://example.test/still.jpg"], "iteminfo": {"description": "official synopsis"}}]}
    rec = AVBaseAdapter.from_work("ABW-265", work)
    assert rec.fanart_url.endswith("cover.jpg") and rec.plot == "official synopsis"
    assert rec.extrafanart == ["https://example.test/still.jpg"]
    assert AVBaseAdapter.from_work("ABW-264", work) is None


def test_jav321_filters_foreign_cards_and_javdb_male_credit(db):
    from server.scraper.adapters import Jav321Adapter, JavDBAdapter, ScrapedRawRecord
    rules, proxy = RulePackManager(db), ProxyRouter()
    def j321(req):
        if req.url.path == "/search":
            return httpx.Response(302, headers={"Location": "/video/abw265"})
        return httpx.Response(200, text='<h3>Film</h3><b>品番</b>: ABW-265<br>'
            '<a href="/snapshot/123"><img src="/sample.jpg"></a>'
            '<img class="img-responsive" src="/foreign.jpg">')
    adapter = Jav321Adapter(rules, proxy, transport=httpx.MockTransport(j321))
    rec = adapter.fetch("ABW-265")
    assert rec.extrafanart == ["https://www.jav321.com/sample.jpg"]
    assert adapter.fetch("ABW-264") is None
    def jdb(req):
        if req.url.path == "/search":
            return httpx.Response(200, text='<a href="/v/abc"><strong>ABW-265</strong></a>')
        return httpx.Response(200, text='<strong class="current-title">Film</strong>'
            '<div><strong>番號:</strong><span>ABW-265</span></div>'
            '<div><strong>演員:</strong><span><a>Female</a><strong class="symbol female">♀</strong>'
            '<a>Male</a><strong class="symbol male">♂</strong></span></div>')
    adapter = JavDBAdapter(rules, proxy, transport=httpx.MockTransport(jdb))
    rec = adapter.fetch("ABW-265")
    assert rec.actors == ["Female"] and rec.male_actors == ["Male"]
    assert ScrapedRawRecord.from_dict(rec.to_dict()).male_actors == ["Male"]
    assert not adapter._pick_detail_href('<a href="/v/abc"><strong>ABW-2650</strong></a>', "ABW-265")


def test_rescrape_preserves_male_credits(db):
    from server.providers.base import upsert_catalog_item
    with db.catalog_db() as c:
        iid = upsert_catalog_item(c, canonical_key="ABW-265", actors=["Female"], male_actors=["Old Male"])
        upsert_catalog_item(c, canonical_key="ABW-265", actors=["New Female"], male_actors=["New Male"])
        cast = json.loads(c.execute("SELECT actors_json FROM catalog_items WHERE id=?", (iid,)).fetchone()[0])
        assert set(cast) == {"New Female", "Old Male", "New Male"}
        rows = c.execute("SELECT a.canonical_name,a.gender FROM actors a JOIN item_actors i ON i.actor_id=a.id WHERE i.item_id=?", (iid,)).fetchall()
        assert {r[0] for r in rows if r[1] == "male"} == {"Old Male", "New Male"}


def test_tokyo_hot_search_page_is_read(db):
    from server.scraper.adapters import TokyoHotAdapter
    def handler(req):
        if req.url.path == "/product/":
            return httpx.Response(200, text='<a href="/product/123/">result</a>')
        return httpx.Response(200, text="<h2>Film</h2>")
    adapter = TokyoHotAdapter(RulePackManager(db), ProxyRouter(), transport=httpx.MockTransport(handler))
    assert adapter.fetch("TOKYOHOT-N1234", force_apply=True).title == "Film"


def test_fanza_prefix_fallback_and_mgstage_metadata(db):
    from server.scraper.adapters import FanzaAdapter, MGStageAdapter
    rules, proxy = RulePackManager(db), ProxyRouter()
    seen = []
    def fanza(req):
        seen.append(req.url.path)
        if "cid=118abw00265" not in req.url.path:
            return httpx.Response(404)
        return httpx.Response(200, text='<h1>ABW-265 Film</h1>'
            '<table><tr><th>品番</th><td>118abw00265</td></tr></table>'
            '<a href="https://pics.example/118abw00265jp-1.jpg">sample</a>')
    rec = FanzaAdapter(rules, proxy, transport=httpx.MockTransport(fanza)).fetch("ABW-265")
    assert len(seen) == 2 and rec.extrafanart == ["https://pics.example/118abw00265jp-1.jpg"]
    def mg(req):
        return httpx.Response(200, text='<h1 class="tag">Film</h1><table>'
            '<tr><th>品番：</th><td>ABW-265</td></tr>'
            '<tr><th>メーカー：</th><td><a>Prestige</a></td></tr>'
            '<tr><th>シリーズ：</th><td>Series</td></tr>'
            '<tr><th>レーベル：</th><td>Label</td></tr></table>')
    rec = MGStageAdapter(rules, proxy, transport=httpx.MockTransport(mg)).fetch("ABW-265")
    assert (rec.studio, rec.series, rec.publisher) == ("Prestige", "Series", "Label")


def test_javdb_detail_identity_mismatch(db):
    from server.scraper.adapters import JavDBAdapter
    def handler(req):
        if req.url.path == "/search":
            return httpx.Response(200, text='<a href="/v/abc"><strong>ABW-265</strong></a>')
        return httpx.Response(200, text='<strong class="current-title">Wrong film</strong>'
            '<div><strong>番號:</strong><span>ABW-2650</span></div>')
    adapter = JavDBAdapter(RulePackManager(db), ProxyRouter(), transport=httpx.MockTransport(handler))
    assert adapter.fetch("ABW-265") is None


@pytest.fixture
def db(tmp_path):
    manager = DatabaseManager(tmp_path / "db", tmp_path / "backup")
    manager.init_and_migrate()
    return manager


def _library(ctx, root, **config):
    with ctx.db.catalog_db() as c:
        c.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at)"
                  " VALUES('sample','sample','local',?,?,'now','now')", (str(root), json.dumps(config)))


def test_recent_activity_replaces_junk_and_fills_limit(api):
    client, ctx = api
    _library(ctx, "/sample")
    ck = "XVSR-914"
    junk = "XVSR-914-LTX/18+游戏大全(996gg.cc)-七龍珠H版-三國志H版-三國群淫傳等"
    iid = _catalog(ctx, ck)
    for name, size in [(junk, 900), ("trailer", 800), (".hidden/clip", 700), ("ignored", 600),
                       ("offline", 500), ("feature", 400), ("small", 50)]:
        sid = _source(ctx, iid, name, online=name != "offline")
        with ctx.db.catalog_db() as c:
            c.execute("UPDATE catalog_sources SET file_size=? WHERE id=?", (size, sid))
        if name == "ignored":
            with ctx.db.user_db() as c:
                c.execute("INSERT INTO personal_source_checks VALUES(1,?,'clip','x','ignored','now')", (sid,))
    _source(ctx, _catalog(ctx, "JUNK-999"), "广告视频")
    jobs = [(ck, junk), ("JUNK-999", "广告视频"), ("UNKNOWN", junk), ("DOT", ".hidden/file")]
    ctx.ingest_pipeline.enqueue_from_scan({"new_entries": [
        dict(canonical_key=k, library_key="sample", file_path=f"/sample/{p}.mp4") for k, p in jobs
    ]}, start_async=False)
    with ctx.db.user_db() as c:
        c.execute("UPDATE ingest_pipeline_jobs SET updated_at='2000' WHERE canonical_key=?", (ck,))
    data = client.get("/api/v1/ingest/pipeline/status?limit=1&state=pending").json()
    assert data["queue"]["pending"] == 4
    assert [(j["item_id"], j["file_path"]) for j in data["recent_jobs"]] == [(iid, "/sample/feature.mp4")]
    assert ctx.ingest_pipeline.get_status(hidden={iid})["recent_jobs"] == []
    assert ctx.ingest_pipeline.get_status(allowed=set())["recent_jobs"] == []
    with ctx.db.user_db() as c:
        assert junk in c.execute("SELECT file_path FROM ingest_pipeline_jobs WHERE canonical_key=?", (ck,)).fetchone()[0]


def test_watch_failure_samples_sanitized_bounded_and_reset(api, tmp_path, monkeypatch):
    client, ctx = api
    root = tmp_path / "mount"
    root.mkdir()
    _library(ctx, root, is_cloud_mount=True)
    pipe = ctx.ingest_pipeline
    cfg = dict(pipe.get_config(), cloud_watch_budget_per_tick=64)
    # Alternating successes exercise the cap without weakening the two-error stop.
    missing = [f"{i:02d}-失联" for i in range(12)]
    for i in range(12):
        (root / f"{i:02d}-正常").mkdir()
    with ctx.db.user_db() as c:
        c.executemany("INSERT INTO cloud_dir_index(library_key,rel_path,depth) VALUES('sample',?,1)",
                      [(p,) for p in ["zz/../../outside", *missing, *(p.name for p in root.iterdir())]])
    original = os.stat

    def denied(path, *args, **kwargs):
        if getattr(path, "name", "") in missing:
            raise PermissionError(errno.EACCES, "denied")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "stat", denied)
        pipe._watch_cloud_tree("sample", root, cfg, True, False)
    monitor = client.get("/api/v1/ingest/pipeline/status").json()["library_monitors"][0]
    assert monitor["unreadable_dirs"] == 13
    assert monitor["unreadable_paths"] == missing[:10]
    with ctx.db.user_db() as c:
        c.execute("DELETE FROM cloud_dir_index WHERE rel_path='zz/../../outside'")
    for path in missing:
        (root / path).mkdir()
    pipe._watch_cloud_tree("sample", root, cfg, True, False)
    assert pipe.get_status()["library_monitors"][0]["unreadable_paths"] == []


def test_watch_prunes_only_missing_subtrees_and_retains_catalog(api, tmp_path):
    _, ctx = api
    root = tmp_path / "mount"
    root.mkdir()
    _library(ctx, root, is_cloud_mount=True)
    iid = _catalog(ctx, "SODAH-012")
    _source(ctx, iid, "SODAH-012/main")
    (root / "sibling").mkdir()
    (root / "file").write_bytes(b"x")
    with ctx.db.user_db() as c:
        c.executemany("INSERT INTO cloud_dir_index(library_key,rel_path,depth) VALUES(?,?,?)", [
            ("sample", "old%_", 1), ("sample", "old%_/nested", 9), ("sample", "oldAB/nested", 9),
            ("sample", "file", 1), ("sample", "file/child", 9), ("other", "old%_", 1),
        ])
    result, = ctx.ingest_pipeline.run_incremental_cloud_watch(force=True, start_async=False)["details"]
    assert result["status"] == "watching" and not result["error"] and not result["unreadable_dirs"]
    with ctx.db.user_db() as c:
        assert set(map(tuple, c.execute("SELECT library_key,rel_path FROM cloud_dir_index"))) == {
            ("sample", ""), ("sample", "sibling"), ("sample", "oldAB/nested"), ("other", "old%_")}
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT 1 FROM catalog_items WHERE id=?", (iid,)).fetchone()
        assert c.execute("SELECT is_online FROM catalog_sources WHERE item_id=?", (iid,)).fetchone()[0] == 1


def test_watch_retains_frontier_when_root_is_gone(api, tmp_path):
    _, ctx = api
    root = tmp_path / "unmounted"
    _library(ctx, root, is_cloud_mount=True)
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO cloud_dir_index(library_key,rel_path,depth) VALUES('sample','old',1)")
    pipe = ctx.ingest_pipeline
    pipe._watch_cloud_tree("sample", root, pipe.get_config(), True, False)
    monitor = pipe._monitor_health["sample"]
    assert monitor["status"] == "degraded" and "（2）" not in monitor["error"]
    with ctx.db.user_db() as c:
        assert c.execute("SELECT count(*) FROM cloud_dir_index WHERE library_key='sample'").fetchone()[0] == 2


@pytest.mark.parametrize("code,reason", [(errno.EACCES, "权限"), (errno.EIO, "读写"),
                                        (errno.ENOTCONN, "断开"), (errno.ETIMEDOUT, "超时")])
def test_watch_mount_error_retains_cursor_and_uses_chinese(api, tmp_path, monkeypatch, code, reason):
    _, ctx = api
    root = tmp_path / "mount"
    _library(ctx, root, is_cloud_mount=True)
    child = root / "unreadable"
    child.mkdir(parents=True)
    original = os.scandir

    def broken(path):
        if path == child:
            raise OSError(code, "private path")
        return original(path)

    monkeypatch.setattr(os, "scandir", broken)
    result, = ctx.ingest_pipeline.run_incremental_cloud_watch(force=True, start_async=False)["details"]
    assert result["status"] == "degraded" and reason in result["error"]
    assert str(code) not in result["error"] and "private" not in result["error"]
    with ctx.db.user_db() as c:
        assert c.execute("SELECT 1 FROM cloud_dir_index WHERE rel_path='unreadable'").fetchone()


def test_affix_learning_and_idempotent_cleanup(db):
    learner = AffixLearner(db)
    polluted = ["[魔人] のっと・せくさろいど・エウリィ！ 第2話", "1発の射精では満足できないくらい。河北彩花_restored_wm",
                "装甲女英雄束缚统治统治Angela Mio Kayama Mio-cd1", "第2話", "どうして？", "一二三四五六七八九十百", "x" * 29]
    for title in [*polluted, "The Long Movie Title", "一二三四五六七八九", "no!", "-CD1", "Angela", "河北彩花"]:
        assert learner.learn_from_correction(f"{title} SSIS-406 {title}.mp4", "SSIS-406") == []
    for token in ["4k688.com@", "489155.com@", "www.98T.la@", "【中文字幕下载资源站】", "zz99site_ad@"]:
        assert learner.learn_from_correction(f"{token}SSIS-406.mp4", "SSIS-406")[0]["pattern"] == token
    genuine = {"-LTX", "_restored", "a" * 32 + ".com@"}
    for pattern in [*polluted, *genuine]:
        learner.add_rule(pattern)
    with db.catalog_db() as c:
        c.execute("INSERT INTO learned_affix_rules(pattern,kind,source,created_at) VALUES('保留！','prefix','builtin','now')")
        c.execute("UPDATE learned_affix_rules SET source='auto' WHERE pattern='第2話'")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(AffixLearner, [db, db]))
    saved = {row["pattern"] for row in learner.list_rules()}
    assert saved.isdisjoint(polluted)
    assert genuine | {"保留！", "4k688.com@", "489155.com@", "www.98T.la@"} <= saved
    with db.catalog_db() as c:
        assert cleanup_polluted_rules(c) == 0


def test_partial_directory_scan_only_reports_relative_names(api, tmp_path, monkeypatch):
    _, ctx = api
    root = tmp_path / "local"
    denied = root / "目录" / "只读"
    denied.mkdir(parents=True)
    _library(ctx, root)
    original = os.scandir

    def scandir(path):
        if str(path) == str(denied):
            raise PermissionError(13, "denied", str(path))
        return original(path)

    monkeypatch.setattr(os, "scandir", scandir)
    result = LocalDirProvider(ctx.db).scan_library("sample", root)
    ctx.ingest_pipeline.record_local_result("sample", result)
    monitor = ctx.ingest_pipeline.get_status()["library_monitors"][0]
    assert monitor["unreadable_dirs"] == 1 and monitor["unreadable_paths"] == ["目录/只读"]


def test_unimported_anime_never_contacts_jav_or_creates_triage(db):
    calls = []
    engine = ScraperEngine(db, RulePackManager(db), ProxyRouter(),
                           transport=httpx.MockTransport(lambda req: calls.append(req.url)))
    result = engine.scrape_number("ACJDP-0076", file_path="/media/里番/Hentai/[ACJDP-0076] 旅.mp4")
    assert result["content_type"] == "anime" and not calls
    with db.catalog_db() as c:
        assert not c.execute("SELECT 1 FROM scrape_triage_inbox").fetchone()


def test_pre_upgrade_job_does_not_reopen_jav_triage(api, tmp_path):
    _, ctx = api
    _library(ctx, tmp_path, default_content_type="hentai")
    _catalog(ctx, "ACJDP-0076")
    old = dict(canonical_key="ACJDP-0076", library_key="sample", file_path="/old/ep2.mp4", is_non_standard=True)
    result = ctx.ingest_pipeline._run_stage1(old, ctx.ingest_pipeline.get_config())
    assert result["needs_rescan"] and not result["triage_routed"] and not result["scraped"]
    assert not ctx.triage.list_items()


@pytest.mark.parametrize("folder,filename,kind,provider", [
    ("里番/Hentai", "[魔人] 星の旅！ 第2話 [ACJDP-0076].mp4", "jav", "bangumi"),
    ("mixed", "[ACJDP-0076] 星の旅 第2話.mp4", "hentai", "bangumi"),
    ("Anime", "[RJ123456] 星の旅.mp4", "", "dlsite"),
])
def test_anime_ingest_and_enrich(api, tmp_path, folder, filename, kind, provider):
    _, ctx = api
    root = tmp_path / "library"
    path = root / folder / filename
    path.parent.mkdir(parents=True)
    path.write_bytes(b"video")
    _library(ctx, root, default_content_type=kind)
    assert parse_media_identity(path).is_non_standard
    assert classify_media_item(file_path=str(path), dir_default_type=kind, number="ACJDP-0076").content_type == "anime"
    assert not parse_media_identity("/media/JAV/[site.cc]SSIS-406.mp4").is_non_standard
    with ctx.db.catalog_db() as c:
        c.execute("INSERT INTO scrape_triage_inbox(file_path,library_key,extracted_number,created_at,updated_at) "
                  "VALUES(?,'sample','ACJDP-0076','now','now')", (canonical_source_path(path),))
    calls = []

    def reply(req):
        calls.append(req.url.host)
        if req.url.host == "api.bgm.tv":
            return httpx.Response(200, json={"data": [{"id": 123, "name_cn": "星之旅"}]})
        assert req.url.params["workno"] == "RJ123456"
        return httpx.Response(200, json=[{"work_name": "星之旅"}])

    ctx.creator_enrichment._transport = httpx.MockTransport(reply)
    result = LocalDirProvider(ctx.db).scan_library("sample", root)
    entry, = result["new_entries"]
    assert entry["content_type"] == "anime" and not entry["needs_jav_scrape"]
    assert entry["canonical_key"] != "ACJDP-0076"
    outcome = ctx.ingest_pipeline._run_stage1(entry, ctx.ingest_pipeline.get_config())
    assert outcome["non_jav_enriched"] == provider and not outcome["triage_routed"]
    assert calls == ["api.bgm.tv" if provider == "bangumi" else "www.dlsite.com"]
    with ctx.db.catalog_db() as c:
        item = c.execute("SELECT * FROM catalog_items WHERE id=?", (entry["item_id"],)).fetchone()
        assert "星之旅" in item["title"] and provider in json.loads(item["external_ids_json"])
        assert c.execute("SELECT status FROM scrape_triage_inbox").fetchone()[0] == "resolved"
    assert ctx.scraper.scrape_number("ACJDP-0076", file_path=str(path), library_key="sample")["sources_hit"] == [provider]
    assert ctx.triage.rescrape_item(entry["item_id"])["sources_hit"] == [provider]
    ctx.rule_packs.active["sources"][provider]["enabled"] = False
    ctx.creator_enrichment.enrich_item_non_jav(entry["item_id"])
    assert len(calls) == 3


def test_airav_mirror_and_chinese_metadata(db):
    hosts = []

    def respond(req):
        hosts.append(req.url.host)
        if len(hosts) == 1:
            return httpx.Response(502)
        return httpx.Response(200, text="""
            <meta content="/images/art.jpg" property="og:image">
            <h1>[SSIS-406] 夏日旅行</h1><p class="description">一行人乘火车穿过山谷，回到多年未见的家乡。</p>
            <a href="/actress/12">张三</a><a href="/tag/2">旅行</a>
            <dt>發行日期</dt><dd>2021/08/02</dd>""")

    engine = ScraperEngine(db, RulePackManager(db), ProxyRouter(), transport=httpx.MockTransport(respond))
    result = engine.scrape_number("SSIS-406", only_sources=["airav"], persist=False)
    assert result["ok"] and result["sources_hit"] == ["airav"]
    assert hosts == ["airav.wiki", "airav.io"]
    m = result["metadata"]
    assert m["title"] == "夏日旅行" and "火车" in m["plot"]
    assert m["release_date"] == "2021-08-02" and m["actors"] == ["张三"] and "旅行" in m["tags"]
    record = engine._get_cached_raw("airav", "SSIS-406")
    assert record.fanart_url == record.poster_url == "https://airav.io/images/art.jpg"
    assert family("airav") == "airav" and family("fanza") == family("avbase") == "distribution"


def test_fanza_proxy_hd_images_and_fields(db, monkeypatch):
    proxy = ProxyRouter()
    channels = []

    def resolve(url, channel):
        channels.append(channel)
        return channel, None

    def reply(req):
        assert req.url.host == "www.dmm.co.jp" and "cid=ssis00406" in str(req.url)
        assert req.extensions["timeout"]["read"] <= 4
        product = {"@type": "VideoObject", "name": "山の旅", "sku": "ssis00406", "duration": "PT1H22M",
                   "datePublished": "2023-01-02", "productionCompany": {"name": "S1"},
                   "description": "列車で山を越えて、久しぶりに故郷へ。", "actor": [{"name": "花子"}],
                   "image": "https://pics.dmm.co.jp/ssis00406ps.jpg"}
        return httpx.Response(200, text=f'<script type="application/ld+json">{json.dumps(product)}</script>'
                              '<img src="//pics.dmm.co.jp/ssis00406js-1.jpg">'
                              '<a href="//pics.dmm.co.jp/ssis00406jp-1.jpg">photo</a>')

    monkeypatch.setattr(proxy, "resolve", resolve)
    engine = ScraperEngine(db, RulePackManager(db), proxy, transport=httpx.MockTransport(reply))
    records, errors = engine.fetch_sources("SSIS-406", only_sources=["fanza"])
    assert not errors and channels == ["scraper_proxy"]
    r = records["fanza"]
    assert r.title == r.original_title == "山の旅" and r.plot.startswith("列車")
    assert r.fanart_url == r.poster_url == "https://pics.dmm.co.jp/ssis00406pl.jpg"
    assert r.extrafanart == ["https://pics.dmm.co.jp/ssis00406jp-1.jpg"]
    assert r.runtime_sec == 4920 and r.actors == ["花子"] and r.studio == "S1" and r.release_date == "2023-01-02"


def test_fanza_table_fallback_and_foreign_stills(db):
    page = """<h1 id="title">山の旅</h1>
        <tr><td>品番：</td><td>ssis00406</td></tr>
        <tr><td>収録時間：</td><td>122分</td></tr>
        <tr><td>メーカー：</td><td><a>S1</a></td></tr>
        <tr><td>出演者：</td><td><a>花子</a><a>雪</a></td></tr>
        <tr><td>配信開始日：</td><td>2024/09/01</td></tr>
        <a href="https://pics.dmm.co.jp/ssis00407jp-1.jpg">other</a>"""
    engine = ScraperEngine(db, RulePackManager(db), ProxyRouter(),
                           transport=httpx.MockTransport(lambda req: httpx.Response(200, text=page)))
    adapter = engine._adapters["fanza"]
    hit = adapter.fetch("SSIS-406")
    assert hit.runtime_sec == 7320 and hit.actors == ["花子", "雪"] and hit.studio == "S1"
    assert hit.release_date == "2024-09-01" and not hit.extrafanart
    assert adapter.fetch("SSIS-407") is None


@pytest.mark.parametrize("status", [403, 302, 451, 200])
def test_fanza_no_retry_or_redirect(db, status):
    calls = []

    def respond(req):
        calls.append(req.url)
        return httpx.Response(status, headers={"Location": "https://region.invalid/"},
                              text="This service is not available in your region")

    engine = ScraperEngine(db, RulePackManager(db), ProxyRouter(), transport=httpx.MockTransport(respond))
    records, errors, trace = engine.fetch_sources_with_telemetry("SSIS-406", only_sources=["fanza"])
    assert not records and len(calls) == 1 and "fanza" in errors
    assert trace[0]["status"] in ("degraded", "blocked_tripped")


def test_fc2hub_routed_alongside_fc2_and_rejects_wrong_product(db):
    hosts = []

    def respond(req):
        hosts.append(req.url.host)
        if req.url.host == "javten.com":
            return httpx.Response(502)
        if req.url.host != "fc2hub.com":
            return httpx.Response(404)
        return httpx.Response(200, text="""
            <h1>FC2-PPV-1234567 雪の夜</h1><meta property="og:image" content="/snow.jpg">
            <a href="/seller/111">Snow</a><a href="/tags/234">夜景</a>
            <dt>販売日</dt><dd>2018-12-24</dd><aside>FC2-PPV-1234568</aside>""")

    engine = ScraperEngine(db, RulePackManager(db), ProxyRouter(), transport=httpx.MockTransport(respond))
    sources = ["fc2hub", "fc2_market", "fc2ppvdb"]
    assert not engine.fetch_sources("SSIS-406", only_sources=sources)[0] and not hosts
    records, _, trace = engine.fetch_sources_with_telemetry("FC2-PPV-1234567", only_sources=sources + ["airav", "fanza"])
    assert {r["source_id"] for r in trace} == set(sources)
    record = records["fc2hub"]
    assert record.title == "雪の夜" and record.studio == "Snow" and record.tags == ["夜景"]
    assert record.release_date == "2018-12-24" and record.poster_url == "https://fc2hub.com/snow.jpg"
    assert not engine.fetch_sources("FC2-PPV-1234568", only_sources=["fc2hub"])[0]


def test_source_labels_categories_and_defaults(api):
    client, ctx = api
    result = client.get("/api/v1/scraper/sources/health").json()
    by_id = {s["source_id"]: s for s in result["sources_meta"]}
    for sid in ("airav", "fanza", "fc2hub", "bangumi", "dlsite"):
        assert by_id[sid]["enabled"]
    for sid in ("tpdb", "r18dev", "metatube"):
        assert not by_id[sid]["enabled"]
    for sid in ("airav", "fc2hub"):
        assert DEFAULT_MIRROR_POOLS[sid] == by_id[sid]["domains"]
    for field in ("title", "plot"):
        assert "airav" in result["field_priority"][field]
    assert by_id["airav"]["label"] == "AirAV（中文标题与剧情）"
    assert by_id["giga"]["label"] == "GIGA 官网（特摄与厂牌专享）"
    assert by_id["tpdb"]["label"] == "ThePornDB（欧美与创作者，需 API 密钥）"
    assert not any(any(word in s["label"] for word in ("Tier", "CF盾", "独立出口")) for s in by_id.values())
    categories = {"airav": "main", "fanza": "main", "giga": "studio", "official_s1": "studio",
                  "heyzo": "uncensored", "fc2hub": "fc2", "bangumi": "anime_western",
                  "dlsite": "anime_western", "tpdb": "anime_western", "metatube": "plugin"}
    assert {k: by_id[k]["category"] for k in categories} == categories
    assert ctx.creator_enrichment._build_clients()["tpdb"] is None


@pytest.mark.parametrize("version", ["2026.12.21.2", "2026.12.23.1"])
def test_rule_pack_additive_reload(db, version):
    rules = RulePackManager(db)
    old = copy.deepcopy(rules.active)
    old["version"] = version
    added = {"airav", "fanza", "fc2hub", "bangumi", "dlsite", "tpdb"}
    for sid in added:
        del old["sources"][sid]
    for chain in old["field_priority"].values():
        chain[:] = [s for s in chain if s not in added]
    old["field_priority"]["title"] = ["javbus", "javdb"]
    old["sources"]["giga"].update(enabled=False, label="我的特摄", route_prefixes=["OWN"])
    old["sources"]["mgstage"]["label"] = "MGStage（素人/蚊香社 · 站点独立出口）"
    old["sources"]["r18dev"].update(enabled=True, domains=["https://custom.example"])
    rules.hot_reload(old)
    current = RulePackManager(db)
    sources = current.active["sources"]
    assert added <= sources.keys()
    for sid in ("giga", "r18dev"):
        assert sources[sid] == old["sources"][sid]
    assert sources["mgstage"]["label"] == "MGStage（素人 / 蚊香社）"
    assert current.active["field_priority"]["title"] == ["javbus", "javdb"]
    assert "airav" in current.active["field_priority"]["plot"]
    sources["airav"].update(enabled=False, domains=["https://my.example"])
    sources["tpdb"]["enabled"] = True
    current.hot_reload(current.active)
    history = current.list_history()
    assert RulePackManager(db).active == current.active
    assert RulePackManager(db).list_history() == history
