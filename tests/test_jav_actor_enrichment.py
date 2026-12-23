"""Offline unit tests for JAV/GIGA actor deduplication, cross-language bridging, and enrichment."""
from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from server.domains import actor_merge
from server.domains.jav_actor_enrichment import JavActorEnrichmentService, _parse_gfriends_tree
from server.scraper.adapters import JavDatabaseAdapter, ScrapedRawRecord
from test_delivery_radar import ctx


def _jdb_adapter(page, url="https://www.javdatabase.com/idols/example/"):
    instance = object.__new__(JavDatabaseAdapter)
    instance.source_config = lambda: {"domains": ["https://www.javdatabase.com"]}
    instance._get = lambda *args, **kwargs: SimpleNamespace(text=page, url=url)
    return instance


def test_idol_profile_parses_fields_and_checks_identity():
    page = '''<meta content="https://img.javdatabase.com/idolimages/full/a.jpg" property="og:image">
    <p><b>JP:</b> 涼森れむ -</p><p><b>DOB:</b> <a href="/dob/1997/">1997-12-03</a> -</p>
    <p><b>Height:</b> <a href="/h/160/">160</a> cm</p><p><b>Measurements:</b> 85-58-83 -</p>
    <p><b>Cup:</b> <a href="/cup/e/">E</a></p><p><b>Birthplace:</b> Tokyo</p>'''
    profile = _jdb_adapter(page).fetch_idol_profile("example", ["涼森れむ"])
    assert profile == {
        "slug": "example",
        "jp_name": "涼森れむ",
        "avatar_url": "https://img.javdatabase.com/idolimages/full/a.jpg",
        "birthday": "1997-12-03",
        "height": 160,
        "bust": 85,
        "waist": 58,
        "hip": 83,
        "cup": "E",
        "birthplace": "Tokyo",
    }
    assert _jdb_adapter(page).fetch_idol_profile("example", ["別人"]) is None
    assert _jdb_adapter(page, "https://evil.invalid/idols/example/").fetch_idol_profile("example") is None


def test_idol_profile_rejects_untrusted_images_and_invalid_slugs():
    page = '<b>JP:</b> 名前<br><meta property="og:image" content="https://evil.invalid/a.jpg">'
    assert _jdb_adapter(page).fetch_idol_profile("example")["avatar_url"] == ""
    assert _jdb_adapter("<b>JP:</b> 名前<br><b>JP:</b> 別人").fetch_idol_profile("example") is None
    with pytest.raises(ValueError):
        _jdb_adapter(page).fetch_idol_profile("../example")


def _insert_actor(conn, name, *, aliases=None, avatar="", birthday="", bio=None):
    conn.execute(
        "INSERT INTO actors(canonical_name, aliases_json, avatar_path, birthday, bio_json, updated_at) "
        "VALUES(?,?,?,?,?,'2026-01-01T00:00:00Z')",
        (
            name,
            json.dumps(aliases or [], ensure_ascii=False),
            avatar,
            birthday,
            json.dumps(bio or {}, ensure_ascii=False),
        ),
    )
    aid = int(conn.execute("SELECT id FROM actors WHERE canonical_name=?", (name,)).fetchone()[0])
    # Simulate pre-existing migrated DB state (indexed without auto-reconcile having run yet)
    conn.execute("UPDATE actor_name_changes SET check_added=0 WHERE actor_id=?", (aid,))
    return aid


def _insert_film(conn, key, actors, *, studio="MOODYZ"):
    conn.execute(
        "INSERT INTO catalog_items(canonical_key, number, title, studio, actors_json, created_at, updated_at) "
        "VALUES(?,?,?,?,?,'2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')",
        (key, key, f"Title {key}", studio, json.dumps(actors, ensure_ascii=False)),
    )
    iid = int(conn.execute("SELECT id FROM catalog_items WHERE canonical_key=?", (key,)).fetchone()[0])
    for aname in actors:
        row = conn.execute("SELECT id FROM actors WHERE canonical_name=?", (aname,)).fetchone()
        if row:
            conn.execute("INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?,?)", (iid, int(row[0])))
    return iid


def test_dirty_brackets_space_and_unambiguous_alias_merge_and_undo(ctx):
    with ctx.db.catalog_db() as c:
        k1 = _insert_actor(c, "桜空もも", aliases=["樱空桃"], avatar="/a.webp", birthday="1996-12-03")
        s1 = _insert_actor(c, "樱空桃")
        k2 = _insert_actor(c, "美泉咲", avatar="/b.webp")
        s2 = _insert_actor(c, "美泉 咲")
        k3 = _insert_actor(c, "山岸あや花", avatar="/c.webp")
        s3 = _insert_actor(c, "山岸あや花（山岸逢花）")
        s4 = _insert_actor(c, "朝倉さん(")
        _insert_film(c, "IPX-001", ["桜空もも"])
        _insert_film(c, "IPX-002", ["樱空桃"])
        _insert_film(c, "ABF-001", ["美泉 咲"])
        _insert_film(c, "PRED-001", ["山岸あや花（山岸逢花）"])
        _insert_film(c, "TEST-001", ["朝倉さん("])

    dry = ctx.jav_actor_enrichment.reconcile_jav_actors(dry_run=True, allow_network=False)
    assert dry["dry_run"] is True
    assert len(dry["merged"]) >= 2

    # Dry run must not mutate DB
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT 1 FROM actors WHERE id=?", (s1,)).fetchone() is not None
        assert c.execute("SELECT 1 FROM actors WHERE id=?", (s4,)).fetchone() is not None

    real = ctx.jav_actor_enrichment.reconcile_jav_actors(dry_run=False, allow_network=False)
    merged_pairs = {(m["keep_id"], m["source_id"]) for m in real["merged"]}
    assert (k1, s1) in merged_pairs
    assert (k2, s2) in merged_pairs
    assert (k3, s3) in merged_pairs

    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT 1 FROM actors WHERE id=?", (s1,)).fetchone() is None
        assert c.execute("SELECT canonical_name FROM actors WHERE id=?", (s4,)).fetchone()[0] == "朝倉さん"
        # Verify undo works cleanly for s1 -> k1!
        c.execute("BEGIN IMMEDIATE")
        actor_merge.undo(c, s1)
        assert c.execute("SELECT canonical_name FROM actors WHERE id=?", (s1,)).fetchone()[0] == "樱空桃"


def test_guardrails_block_short_shared_alias_cocast_birthday_and_personal_links(ctx):
    with ctx.db.catalog_db() as c:
        # Shared short alias "まい" must NEVER merge two distinct actresses
        a1 = _insert_actor(c, "花狩まい", aliases=["まい"])
        a2 = _insert_actor(c, "安西天", aliases=["まい"])
        # Co-cast actors must NEVER merge
        c1 = _insert_actor(c, "共演出演者A", aliases=["共演出演者B"])
        c2 = _insert_actor(c, "共演出演者B")
        _insert_film(c, "CO-001", ["共演出演者A", "共演出演者B"])
        # Different birthdays must NEVER merge
        b1 = _insert_actor(c, "生日演员甲", aliases=["生日演员乙"], birthday="1995-01-01")
        b2 = _insert_actor(c, "生日演员乙", birthday="1999-09-09")
        # Retiring actor with personal radar follow must be routed to review_required
        p1 = _insert_actor(c, "個人关联主", aliases=["個人关联副"], avatar="/p.webp")
        p2 = _insert_actor(c, "個人关联副")
        _insert_film(c, "PERS-001", ["個人关联副"])

    with ctx.db.user_db() as u:
        u.execute(
            "INSERT INTO radar_follows(user_id, actor_key, created_at) VALUES(1, '個人关联副', '2026-01-01T00:00:00Z')"
        )

    res = ctx.jav_actor_enrichment.reconcile_jav_actors(dry_run=False, allow_network=False)
    assert res["merged"] == []
    blocked_map = {(r["keep_id"], r["source_id"]): r["blocked_reason"] for r in res["review_required"]}
    assert blocked_map[(p1, p2)] == "personal_links"
    assert (a1, a2) not in blocked_map
    assert (a2, a1) not in blocked_map
    with ctx.db.catalog_db() as c:
        for aid in (a1, a2, c1, c2, b1, b2, p1, p2):
            assert c.execute("SELECT 1 FROM actors WHERE id=?", (aid,)).fetchone() is not None


def test_solo_giga_film_cross_language_bridge_merges_cn_shell_into_jp_profile(ctx, monkeypatch):
    with ctx.db.catalog_db() as c:
        jp_id = _insert_actor(c, "宇流木さら", aliases=["Sara Uruki"], avatar="/u.webp", birthday="2000-08-18")
        cn_id = _insert_actor(c, "宇流木沙罗")
        _insert_film(c, "THZA-007", ["宇流木沙罗"], studio="GIGA")
        _insert_film(c, "MIDV-100", ["宇流木さら"], studio="MOODYZ")

    class FakeGiga:
        def applies_to(self, key):
            return key.startswith("THZA-")

        def fetch(self, key):
            return ScrapedRawRecord("giga", key, number=key, title="Giga Heroine", actors=["宇流木さら"])

    monkeypatch.setitem(ctx.scraper._adapters, "giga", FakeGiga())
    res = ctx.jav_actor_enrichment.reconcile_jav_actors(dry_run=False, allow_network=True, bridge_limit=10, film_budget=5)
    assert any(b["name"] == "宇流木沙罗" and b["jp_name"] == "宇流木さら" and b["proof"] == "solo_film_giga" for b in res["bridged"])
    assert any(m["keep_id"] == jp_id and m["source_id"] == cn_id for m in res["merged"])
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT 1 FROM actors WHERE id=?", (cn_id,)).fetchone() is None
        aliases = json.loads(c.execute("SELECT aliases_json FROM actors WHERE id=?", (jp_id,)).fetchone()[0])
        assert "宇流木沙罗" in aliases
        films = {r[0] for r in c.execute("SELECT ci.canonical_key FROM catalog_items ci JOIN item_actors ia ON ia.item_id=ci.id WHERE ia.actor_id=?", (jp_id,))}
        assert films == {"THZA-007", "MIDV-100"}


def test_zhwiki_wikidata_and_gfriends_alias_enrichment(ctx):
    def handler(request: httpx.Request) -> httpx.Response:
        if "zh.wikipedia.org" in str(request.url):
            if request.url.params.get("titles") != "天马唯":
                return httpx.Response(200, json={"query": {"pages": {"-1": {"missing": ""}}}})
            return httpx.Response(200, json={
                "query": {
                    "pages": {
                        "123": {
                            "title": "天马唯",
                            "extract": "天马唯（日语：天馬ゆい）是日本AV女优。",
                            "pageprops": {"wikibase_item": "Q999999"},
                            "langlinks": [{"lang": "ja", "*": "天馬ゆい"}],
                        }
                    }
                }
            })
        if "wikidata.org" in str(request.url):
            return httpx.Response(200, json={
                "entities": {
                    "Q999999": {
                        "id": "Q999999",
                        "descriptions": {"ja": {"value": "日本のAV女優"}},
                        "labels": {
                            "ja": {"language": "ja", "value": "天馬ゆい"},
                            "en": {"language": "en", "value": "Yui Temma"},
                            "zh": {"language": "zh", "value": "天马唯"},
                        },
                        "claims": {
                            "P31": [{"rank": "normal", "mainsnak": {"datavalue": {"value": {"id": "Q5"}}}}],
                            "P569": [{"rank": "normal", "mainsnak": {"datavalue": {"value": {"time": "+1998-02-14T00:00:00Z", "precision": 11}}}}],
                        },
                    }
                }
            })
        return httpx.Response(404)

    svc = JavActorEnrichmentService(
        ctx.db,
        scraper=ctx.scraper,
        creator_enrichment=ctx.creator_enrichment,
        creator_packs=ctx.creator_packs,
        assets_dir=ctx.settings.assets_dir,
        transport=httpx.MockTransport(handler),
    )

    with ctx.db.catalog_db() as c:
        aid1 = _insert_actor(c, "凉森玲梦", aliases=["涼森れむ"])
        aid2 = _insert_actor(c, "天马唯")
        _insert_film(c, "ABF-100", ["凉森玲梦"], studio="PRESTIGE")
        _insert_film(c, "SPSE-076", ["天马唯"], studio="GIGA")

    gf_tree = json.dumps({
        "Content": {
            "2-Prestige": {"涼森れむ.jpg": "AI-Fix-涼森れむ.jpg?t=123"},
            "3-Other": {"天馬ゆい.jpg": "AI-Fix-天馬ゆい.jpg?t=456"},
        }
    })
    gf_idx = _parse_gfriends_tree(gf_tree)

    res = svc.enrich_jav_actors(
        limit=10,
        include_gfriends=True,
        include_javdatabase=False,
        include_wiki=True,
        include_yunet=False,
        gfriends_index=gf_idx,
    )
    assert res["gfriends_filled"] == 1  # 凉森玲梦 matched via alias 涼森れむ
    assert res["wiki_filled"] == 1      # 天马唯 enriched via zhwiki+Wikidata

    # Second pass picks up 天马唯's newly learned Japanese alias 天馬ゆい for gfriends!
    res2 = svc.enrich_jav_actors(
        limit=10,
        include_gfriends=True,
        include_javdatabase=False,
        include_wiki=False,
        include_yunet=False,
        gfriends_index=gf_idx,
    )
    assert res2["gfriends_filled"] == 1
    with ctx.db.catalog_db() as c:
        r1 = c.execute("SELECT avatar_path FROM actors WHERE id=?", (aid1,)).fetchone()
        r2 = c.execute("SELECT avatar_path, birthday, aliases_json, bio_json, external_ids_json FROM actors WHERE id=?", (aid2,)).fetchone()
        assert "2-Prestige" in r1["avatar_path"]
        assert "3-Other" in r2["avatar_path"]
        assert r2["birthday"] == "1998-02-14"
        assert "天馬ゆい" in json.loads(r2["aliases_json"])
        assert "AV女优" in json.loads(r2["bio_json"])["overview"]
        assert json.loads(r2["external_ids_json"])["wikidata"] == "Q999999"
