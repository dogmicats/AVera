"""Regression tests for browsing, scoped search and non-destructive historical review."""
import json
from types import SimpleNamespace

import httpx
import pytest

from server.ingest.discovery_search import theme
from server.ingest.sniffer import _creator_resource
from server.media.classifier import short_series_extra

from server.domains.creator_review import review, uncertain, folder_hint
from server.ingest.discovery_search import coverage, matches
from server.ingest.short_dramas import _series
from test_subscription_inventory import api, _catalog, _source
from test_source_clues import viewer
from server.domains.local_metadata import apply_local_metadata


def seed(ctx):
    for i in range(13):
        ck = f"SAMPLE-{i:03d}"
        iid = _catalog(ctx, ck)
        _source(ctx, iid, ck)
        with ctx.db.catalog_db() as db:
            if i < 6:
                db.execute("UPDATE catalog_items SET content_type='comic_3d',episode_group_key='test-series',"
                           "series_title='海上日记',series='海上日记',episode_no=?, episode_sort_num=? WHERE id=?",
                           (f"E{i+1}", i+1, iid))
            else:
                db.execute("UPDATE catalog_items SET content_type='cn_selfie' WHERE id=?", (iid,))
                if i == 12:
                    db.execute("UPDATE catalog_sources SET rel_path='【HarborStation】合集/V/01.mp4' WHERE item_id=?", (iid,))
                    continue
                name = "HarborStation" if i < 10 else "281V63.8G磁链种子"
                db.execute("INSERT OR IGNORE INTO actors(canonical_name,creator_kind,profile_source,updated_at) "
                           "VALUES(?,'cn_selfie','auto_folder','2026-10-01')", (name,))
                db.execute("INSERT INTO item_actors(item_id,actor_id) SELECT ?,id FROM actors WHERE canonical_name=?", (iid,name))
                db.execute("UPDATE catalog_items SET actors_json=? WHERE id=?", (json.dumps([name]),iid))


def test_readonly_wall_and_pages(api):
    client, ctx = api
    seed(ctx)
    db = ctx.db
    def state():
        with db.catalog_db() as c:
            return [list(map(tuple, c.execute("SELECT * FROM "+t))) for t in ("item_actors","actors","catalog_items")]
    before = state()
    wall = client.get("/api/v1/creators?creator_kind=cn_selfie&sort=wall:count_desc").json()
    assert wall["review_count"] == 1 and wall["total"] == 1
    review_items = client.get("/api/v1/creators?creator_kind=cn_selfie&sort=review:count_desc").json()["items"]
    assert len(review_items) == 1 and review_items[0]["review_reason"]
    hints = ctx.creators.list_unassigned_items(show_folder=True)
    assert hints["items"][0]["creator_suggestion"]["name"] == "HarborStation"
    assert ctx.creators.list_unassigned_items(show_folder=True, allowed_library_keys=set())["items"] == []
    def browse(q):
        resp = client.get("/api/user/browse?"+q)
        assert resp.is_success, resp.status_code
        return resp.json()
    flat = browse("limit=40")
    grouped = browse("series_collapse=1&limit=40")
    assert len(flat["items"]) == 13
    assert len(grouped["items"]) == 3
    assert len(browse("unfiled=1")["items"]) == 3
    assert sum(it.get("collection_kind") == "unfiled" for it in grouped["items"]) == 1
    assert sum(it.get("collection_kind") == "creator" for it in grouped["items"]) == 1
    assert sum(it.get("series_episode_count") == 6 for it in grouped["items"]) == 1
    ids = [browse(f"series_collapse=1&limit=1&offset={i}")["items"][0]["id"] for i in range(3)]
    assert len(set(ids)) == 3
    home = client.get("/api/user/home").json()
    shelves = {r["content_type"]: r["items"] for r in home["category_rows"] if r.get("kind") == "category"}
    assert len(shelves["comic_3d"]) == 1
    assert shelves["comic_3d"][0]["collection_size"] == 6
    assert len(shelves["cn_selfie"]) == 2
    assert before == state()


def test_evidence_and_locks():
    assert all(uncertain(s) for s in ("11月", "AI增强", "auto_create@2022", "VID_20230827_01", "4V"))
    assert folder_hint("01-【NorthStar】合集/V") == "NorthStar"
    assert not uncertain("NorthStar7")
    actor = dict(id=1, creator_kind="cn_selfie", profile_source="manual", canonical_name="4V", locked_fields_json="[]")
    assert review([actor], {}) == {}
    assert review([dict(actor, profile_source="auto_folder", locked_fields_json='["name"]')], {}) == {}
    assert matches(["HarborStation"], "Harbor Station")
    assert matches(["HarborStation"], "Harbor_Station 02")
    assert not matches(["HarborStation"], "HarborStation7")


def test_scoped_sources(api, monkeypatch):
    client, ctx = api
    urls = []
    def fetch(request):
        urls.append(request.url.host)
        if request.url.host == "btdig.com":
            return httpx.Response(503)
        return httpx.Response(200, text="<rss><channel><item><title>Harbor_Station 01</title>"
                              "<size>36700160</size><infohash>" + "a"*40 + "</infohash></item></channel></rss>")
    monkeypatch.delenv("AVERA_CREATOR_SNIFF_INDEXERS", raising=False)
    monkeypatch.setattr(ctx.sniffer, "_transport", httpx.MockTransport(fetch))
    wrong = SimpleNamespace(sniff_creator_resources=lambda _: [{"title":"HarborStation2", "uri":"https://example.invalid/x"}])
    monkeypatch.setattr(ctx.plugins, "_loaded_modules", {"wrong":wrong})
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO sniff_scoped(user_id,canonical_key,protocol,title,uri,created_at) "
                   "VALUES(2,'OTHER','magnet','Harbor Station 09',?,'2026-01-01')", ("magnet:?xt=urn:btih:"+"b"*40,))
    assert not ctx.sniffer.sniff_creator_resources("HarborStation",user_id=1)["items"]
    assert urls == []
    r = client.post("/api/v1/creators/discover/sniff", json={"name":"HarborStation","public_sources":["sukebei","btdig"]}).json()
    assert len(r["items"]) == 1 and set(urls) == {"sukebei.nyaa.si","btdig.com"}
    statuses = {v["source"]:v["status"] for v in r["source_report"]}
    assert statuses["saved"] == "empty" and statuses["plugin:wrong"] == "filtered"
    assert statuses["btdig"] == "failed" and statuses["sukebei"] == "matched"


@pytest.mark.parametrize("suffix", ["第1-6集", "第1集至第6集", "S01E01-E06", "1~6 合集"])
def test_bundle_is_one_file(suffix):
    name = "海上日记 " + suffix
    series = _series({}, name, "https://example.invalid/1")
    assert series["series"] == "海上日记" and series["number"] == 0
    assert coverage(name)["episode_range"] == [1,6]
    assert coverage(name + " 精剪")["episode_range"] == []
    assert not coverage("海上日记 第2集")



def test_folder_clues_never_assign(api):
    _, ctx = api
    seed(ctx)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET rel_path='【OtherHarbor】合集/V/01.mp4' WHERE rel_path LIKE '【HarborStation】%'")
    def clue(admin):
        return ctx.creators.list_unassigned_items(show_folder=admin)["items"][0]
    assert clue(True)["folder_hint"] == "OtherHarbor"
    assert ctx.creators.list_unassigned_items(show_folder=True, q="OtherHarbor")["total"] == 1
    assert ctx.creators.list_unassigned_items(show_folder=False, q="OtherHarbor")["total"] == 0
    assert not clue(False)["folder_hint"] and not clue(True)["creator_suggestion"]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET locked_fields_json='[\"actors\"]' WHERE canonical_key='SAMPLE-012'")
    assert not clue(True)["folder_hint"]


def test_safety_and_labels():
    assert theme("男同学") == theme("男同事") == "unknown"
    assert theme("男男题材") == "male_romance"
    assert short_series_extra("第1集至第6集 精剪")
    item = {"uri": "magnet:?xt=urn:btih:"+"d"*40, "title": "NorthStar.mp4", "size": 3*1024**2}
    assert not _creator_resource(item, "test", ["NorthStar"])
    assert _creator_resource(item, "test", ["NorthStar"], manual=True)
    assert not _creator_resource(dict(item, title="NorthStar.exe"), "test", ["NorthStar"], manual=True)


def test_chart_recheck_only_on_enabled_miss(api, monkeypatch):
    _, ctx = api
    requests = []

    def fetch(request):
        requests.append(request.url.host)
        item = ""
        if request.url.params.get("c") == "2_2":
            item = "<item><title>North Star 02</title><infohash>" + "a"*40 + "</infohash></item>"
        return httpx.Response(200, text="<rss><channel>" + item + "</channel></rss>")

    monkeypatch.delenv("AVERA_CREATOR_SNIFF_INDEXERS", raising=False)
    monkeypatch.setattr(ctx.sniffer, "_transport", httpx.MockTransport(fetch))
    args = dict(allow_public_fallback=True, user_id=1, live_platform="OnlyFans")
    result = ctx.sniffer.sniff_creator_resources("NorthStar", **args)
    assert requests == ["sukebei.nyaa.si"] * 2
    assert result["items"][0]["source"] == "sukebei_recent"
    monkeypatch.setenv("AVERA_CREATOR_SNIFF_INDEXERS", "[]")
    assert not ctx.sniffer.sniff_creator_resources("NorthStar", **args)["items"]
    assert len(requests) == 2


def test_auto_tokens_do_not_overwrite_people_or_joint_credits(api):
    _, ctx = api
    seed(ctx)
    from server.domains.local_metadata import register_local_creators
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE actors SET profile_source='manual' WHERE canonical_name='HarborStation'")
        before = list(map(tuple, conn.execute("SELECT * FROM actors ORDER BY id")))
        meta = dict(actors=["HarborStation"], creator_name="HarborStation", creator_aliases=["AnotherAlias"])
        assert register_local_creators(conn, meta, "cn_selfie") == ["HarborStation"]
        assert register_local_creators(conn, meta, "comic_3d") == []
        iid = conn.execute("SELECT id FROM catalog_items WHERE canonical_key='SAMPLE-012'").fetchone()[0]
    result = ctx.creators.create_or_update_creator(name="HarborStation", platform="ignored", aliases=["AnotherAlias"],
                                                   profile_source="auto_extracted", explicit_item_ids=[iid])
    assert result["claimed_count"] == 0
    with ctx.db.catalog_db() as conn:
        assert list(map(tuple, conn.execute("SELECT * FROM actors ORDER BY id"))) == before


def test_saved_drama_invalid_source_is_isolated(api, monkeypatch):
    client, ctx = api
    monkeypatch.setenv("AVERA_CREATOR_SNIFF_INDEXERS", "[]")
    other = viewer(client)
    entries = [{"title": "HarborStation 第1集", "uri": "https://example.invalid/1"}]
    with ctx.db.user_db() as conn:
        for i, data in enumerate(("broken", '[null,{"title":12}]', json.dumps(entries))):
            conn.execute(
                "INSERT INTO short_drama_sources(user_id,source_key,name,mode,items_json,updated_at) "
                "VALUES(1,?,?,'paste',?,'now')", (str(i), str(i), data),
            )
    path = "/api/v1/short-dramas/catalog/sniff"
    params = dict(title="HarborStation", public_sources=[])
    scoped = client.post(path, headers=other, json=params)
    assert scoped.status_code == 200 and not scoped.json()["items"]
    result = client.post(path, json=params)
    assert result.status_code == 200 and len(result.json()["items"]) == 1
    reports = {s["source"]: s["status"] for s in result.json()["source_report"]}
    assert reports["saved"] == "partial"


@pytest.mark.parametrize("kind", ["jav_actor", "western_star", "cn_studio", "comic_creator"])
def test_filename_never_claims_unrelated_kind(api, kind):
    _, ctx = api
    name = "HarborStation"
    work = _catalog(ctx, "SAMPLE-CN")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET content_type='cn_selfie' WHERE id=?", (work,))
        conn.execute(
            "INSERT INTO actors(canonical_name,creator_kind,aliases_json,profile_source,updated_at) "
            "VALUES(?,?,?,'local_parser','today')", ("DifferentPerson", kind, json.dumps([name])),
        )
        before = list(map(tuple, conn.execute("SELECT * FROM actors")))
        meta = dict(actors=[name], creator_name=name, creator_aliases=["newAlias"])
        apply_local_metadata(conn, work, meta, "cn_selfie")
        assert list(map(tuple, conn.execute("SELECT * FROM actors"))) == before
        assert not conn.execute("SELECT * FROM item_actors WHERE item_id=?", (work,)).fetchall()


def test_two_folder_clues_in_one_path_conflict(api):
    _, ctx = api
    seed(ctx)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET rel_path='【NorthStar】【HarborStation】/V/01.mp4' "
                     "WHERE rel_path LIKE '【HarborStation】%'")
    clue = ctx.creators.list_unassigned_items(show_folder=True)["items"][0]
    assert not clue.get("folder_hint") and not clue.get("creator_suggestion")


def test_folders_and_people_hidden_without_account_rights(api):
    client, ctx = api
    seed(ctx)
    auth = viewer(client)
    assert client.get("/api/v1/creators/unassigned-folders", headers=auth).status_code == 403
    params = {"name": "HarborStation", "public_sources": []}
    assert client.post("/api/v1/creators/discover/sniff", headers=auth, json=params).status_code == 403
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET rel_path='【SecretAccount】/V/01.mp4' "
                     "WHERE rel_path LIKE '【HarborStation】%'")
    resp = client.get("/api/v1/creators/unassigned", headers=auth)
    assert resp.is_success and "SecretAccount" not in resp.text


def test_auto_first_name_is_not_a_new_person_if_owned_by_an_alias(api):
    _, ctx = api
    seed(ctx)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE actors SET aliases_json=?,profile_source='manual' WHERE canonical_name='HarborStation'",
                     (json.dumps(["NorthStar"]),))
        work = conn.execute("SELECT id FROM catalog_items WHERE canonical_key='SAMPLE-012'").fetchone()[0]
        before = list(map(tuple, conn.execute("SELECT * FROM actors ORDER BY id")))
    ctx.creators.create_or_update_creator(name="NorthStar", profile_source="auto_extracted", explicit_item_ids=[work])
    with ctx.db.catalog_db() as conn:
        assert list(map(tuple, conn.execute("SELECT * FROM actors ORDER BY id"))) == before
        assert not conn.execute("SELECT * FROM item_actors WHERE item_id=?", (work,)).fetchall()


def test_different_source_folders_are_not_decided_by_row_order(api, tmp_path):
    from test_creator_folder_auto import _add_item, _make_library

    _, ctx = api
    root = tmp_path.as_posix()
    _make_library(ctx, root=root)
    ids = []
    for i in range(4):
        name = f"HarborStation {i}.mp4"
        iid = _add_item(ctx, f"DEMO-FOLDER-{i}", f"HarborStation/{name}", root=root)
        ids.append(iid)
        if i == 0:
            _source(ctx, iid, "NorthStar/other", library="cn-local")
    ctx.creator_enrichment.auto_bind_creator_folders()
    with ctx.db.catalog_db() as conn:
        rows = list(conn.execute("SELECT item_id FROM item_actors ORDER BY item_id"))
        assert [row[0] for row in rows] == ids[1:]


def test_matching_titles_never_drag_in_an_unrelated_file(api, tmp_path):
    from test_creator_folder_auto import _add_item, _make_library

    _, ctx = api
    root = tmp_path.as_posix()
    _make_library(ctx, root=root)
    for i in range(3):
        _add_item(ctx, f"DEMO-GROUP-{i}", f"HarborStation/HarborStation {i}.mp4", root=root)
    _add_item(ctx, "DEMO-GROUP-9", "HarborStation/NorthStar 9.mp4", root=root)
    assert ctx.creator_enrichment.auto_bind_creator_folders()["consensus_bound"] == 0
    with ctx.db.catalog_db() as conn:
        assert not conn.execute("SELECT 1 FROM item_actors").fetchall()


def test_concurrent_auto_credits_create_one_profile_and_one_link(api):
    from concurrent.futures import ThreadPoolExecutor

    _, ctx = api
    seed(ctx)
    with ctx.db.catalog_db() as c:
        item = c.execute("SELECT id FROM catalog_items WHERE canonical_key='SAMPLE-012'").fetchone()[0]

    def claim(_):
        return ctx.creators.create_or_update_creator(
            name="NewGroup", profile_source="auto_extracted", explicit_item_ids=[item])

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(claim, range(2)))
    assert sum(r["claimed_count"] for r in replies) == 1
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT count(*) FROM item_actors WHERE item_id=?", (item,)).fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM actors WHERE canonical_name='NewGroup'").fetchone()[0] == 1


@pytest.mark.parametrize("risk", ["clear", "untyped", "locked", "switched_off", "identity", "already_credited", "other_person"])
def test_old_explicit_creator_declaration_never_rewrites_a_profile(api, tmp_path, risk):
    from test_creator_folder_auto import _add_item, _make_library

    _, ctx = api
    root = tmp_path.as_posix()
    _make_library(ctx, root=root)
    ids = [_add_item(ctx, f"DEMO-LEGACY-{i}", f"NorthStation_2025合集/video_{i}.mp4", root=root) for i in range(2)]
    declared = json.dumps({"kind": "cn_selfie", "platform": "Video"})
    with ctx.db.catalog_db() as conn:
        aid = conn.execute(
            "INSERT INTO actors(canonical_name,bio_json,locked_fields_json,auto_match_enabled,external_ids_json,updated_at) "
            "VALUES(?,?,?,?,?,'today')",
            ("NorthStation", "{}" if risk == "untyped" else declared,
             '["canonical_name"]' if risk == "locked" else "[]", int(risk != "switched_off"),
             '{"other":"demo"}' if risk == "identity" else "{}"),
        ).lastrowid
        if risk == "already_credited":
            other = conn.execute(
                "INSERT INTO catalog_items(canonical_key,number,title,content_type,created_at,updated_at) "
                "VALUES('OTHER-001','OTHER-001','sample','jav','now','now')"
            ).lastrowid
            conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (other, aid))
        elif risk == "other_person":
            conn.execute("INSERT INTO actors(canonical_name,aliases_json,updated_at) VALUES('Another',?,'today')",
                         (json.dumps(["NorthStation"]),))
    with ctx.db.catalog_db() as conn:
        before = list(map(tuple, conn.execute("SELECT * FROM actors ORDER BY id")))
    ctx.creators.create_or_update_creator(name="NorthStation", explicit_item_ids=ids, profile_source="auto_folder")
    with ctx.db.catalog_db() as conn:
        assert list(map(tuple, conn.execute("SELECT * FROM actors ORDER BY id"))) == before
        seen = [r[0] for r in conn.execute("SELECT item_id FROM item_actors WHERE item_id IN (?,?) ORDER BY 1", ids)]
        assert seen == (ids if risk == "clear" else [])
    if risk == "clear":
        assert ctx.creators.get_creator_detail(aid)["creator"]["creator_kind"] == "cn_selfie"
