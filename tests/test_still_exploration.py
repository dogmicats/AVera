"""Only attributed, authorized stills may support one change from the selected picture."""
import json
import secrets
from test_subscription_inventory import _catalog, _source, _login, api
from test_cloud_materials import library

ROUTE = "/api/v1/discovery/from-still"


def film(ctx, code, actor, year, tag, *, key="lit"):
    iid = _catalog(ctx, code)
    _source(ctx, iid, code, library=key)
    with ctx.db.catalog_db() as conn:
        conn.execute(
            "UPDATE catalog_items SET actors_json=?,tags_json=?,release_date=?,extrafanart_json=? WHERE id=?",
            tuple(json.dumps(data) for data in (actor, [tag])) +
            (str(year), json.dumps([code + "-0.jpg", code + "-1.jpg"]), iid),
        )
    return iid


def annotate(ctx, code, index, style, outfit=None, **others):
    data = dict(clean_score=.9, skin_ratio=.08, person_score=.9,
                style_tags=[style], outfit_tags_json=json.dumps([outfit] if outfit else []))
    with ctx.db.user_db() as conn:
        conn.execute(
            "INSERT INTO still_attrs(canonical_key,still_ref,attrs_json,updated_at) VALUES(?,?,?,'2021')",
            (code, f"{code}-{index}.jpg", json.dumps(dict(data, **others))),
        )


def groups(c, iid, index=1, **kw):
    result = c.get(f"{ROUTE}/{iid}/{index}", **kw)
    assert result.is_success and "no-store" in result.headers["cache-control"]
    return {g["key"]: [r["number"] for r in g["items"]] for g in result.json()["groups"]}


def test_credit_label_is_not_visual_evidence_or_permission_to_seek(api, monkeypatch):
    c, ctx = api
    iid = film(ctx, "SUN-110", ["林"], 2015, "和服")
    film(ctx, "SUN-111", ["叶"], 2016, "和服")
    film(ctx, "SUN-112", ["林"], 2020, "和服")
    film(ctx, "SUN-113", ["林", "叶"], 2020, "和服")
    film(ctx, "SUN-114", [], 2015, "和服")
    film(ctx, "SUN-115", ["陆"], 2018, "秋天")

    def must_not_load(*args, **kwargs):
        raise AssertionError("A look-up may only consult existing evidence")

    monkeypatch.setattr(ctx.vision, "index_item_stills", must_not_load)
    monkeypatch.setattr(ctx.vision, "image_bytes", must_not_load)
    assert groups(c, iid) == {}
    assert groups(c, iid, 99) == {}
    annotate(ctx, "SUN-110", 1, "日系柔光", "和服浴衣")
    annotate(ctx, "SUN-111", 0, "暗调胶片", "和服浴衣", skin_ratio=.95)
    annotate(ctx, "SUN-112", 0, "暗调胶片")
    annotate(ctx, "SUN-113", 0, "日系柔光", "和服浴衣")
    annotate(ctx, "SUN-115", 0, "清冷通勤", "和服浴衣")
    assert groups(c, iid, 0) == {}
    selected = groups(c, iid)
    # The outfit of a visible person can match even when the film has a different tag
    # or several cast credits. Do not claim to know which actor is in that picture.
    assert set(selected["outfit0"]) == {"SUN-113", "SUN-115"}
    assert "year" not in selected and "different" not in selected
    assert not any(k.startswith("tag") for k in selected)
    annotate(ctx, "SUN-112", 1, "清冷通勤", visual_tags=["cool"])
    assert "year" not in groups(c, iid)
    assert selected["light0"] == ["SUN-113"]
    annotate(ctx, "SUN-111", 1, "暗调胶片", "和服浴衣")
    assert set(groups(c, iid)["outfit0"]) == {"SUN-111", "SUN-113", "SUN-115"}
    data = c.get(f"{ROUTE}/{iid}/1").json()
    assert all("ms" not in r and "t" not in r and "source_id" not in r
               for g in data["groups"] for r in g["items"])
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET extrafanart_json='[]' WHERE id=?", (iid,))
    assert not groups(c, iid)
    assert c.get("/api/v1/memories").json()["total"] == 0


def test_works_are_scoped_before_grouping_and_exclude_stale_evidence(api, tmp_path):
    c, ctx = api
    for key in ("lit", "dark"):
        library(c, tmp_path / key, key)
    a = film(ctx, "SEA-731", ["梨"], 2018, "秋天")
    b = film(ctx, "SEA-732", ["叶"], 2021, "秋天", key="dark")
    assert not groups(c, a)
    annotate(ctx, "SEA-731", 1, "日系柔光")
    annotate(ctx, "SEA-732", 1, "日系柔光")
    assert groups(c, a) == {"light0":["SEA-732"]}
    req = dict(metadata_id=a, url="SEA-731-1.jpg")
    assert c.post("/api/v1/ai/stills/similar", json=req).json()["items"][0]["metadata_id"] == b
    profile = dict(username="other",password=secrets.token_urlsafe(18),allowed_library_ids=["lit"])
    assert c.post('/api/v1/users', json=profile).is_success
    who = _login(c, profile)
    assert not groups(c, a, headers=who)
    assert not groups(c, b, headers=who)
    assert c.post("/api/v1/ai/stills/similar", headers=who, json=req).json()["items"] == []
    for route in ("/api/user/vision/engine", "/api/v1/ai/vision/status"):
        assert c.get(route, headers=who).json()["indexed_movies"] == 1
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET is_online=0 WHERE item_id=?", (b,))
    assert not groups(c, a)


def test_match_the_selected_frame_never_the_other_one_or_its_film_tags(api):
    c, ctx = api
    iid = film(ctx, "PIC-741", ["甲"], 2019, "明亮")
    film(ctx, "PIC-742", ["乙"], 2019, "明亮")
    film(ctx, "PIC-743", ["甲"], 2022, "木屋")
    film(ctx, "PIC-744", ["乙"], 2022, "木屋")
    annotate(ctx, "PIC-741", 0, "素色", visual_tags=["warm"])
    annotate(ctx, "PIC-741", 1, "明亮", visual_tags=["cool"])
    annotate(ctx, "PIC-742", 1, "明亮", visual_tags=["cool"])
    annotate(ctx, "PIC-743", 0, "柔光", visual_tags=["warm"])
    annotate(ctx, "PIC-744", 0, "素色", visual_tags=["warm"], dup_of="first")
    assert groups(c, iid, 0) == {"year": ["PIC-743"], "color0": ["PIC-743"]}
    assert groups(c, iid, 1) == {"light0": ["PIC-742"], "color0": ["PIC-742"]}
    result = c.get(f"{ROUTE}/{iid}/0").json()
    assert result["elements"] == ["素色", "暖色调"]
    assert all("明亮" not in g["label"] for g in result["groups"])


def test_wardrobe_can_suggest_a_film_without_claiming_its_outfit_is_visible(api):
    from server.ai.retrieval import _still_words
    from server.ai.vision import _still_outfit_matches

    c, ctx = api
    key = "职场 OL"
    cues = {key: 4.5}
    observed = set()
    # A high title score still qualifies a wardrobe suggestion, with no
    # visual evidence. A frame search must not inherit that suggestion.
    assert _still_outfit_matches({"skin": .12}, [], cues, observed=observed)
    assert not observed
    assert _still_outfit_matches({}, [], cues, observed=observed) and not observed
    assert _still_words(dict(clean_score=.85, cues=cues, outfit_tags_json=json.dumps([key]))) == ""
    iid = film(ctx, "SUN-731", ["甲"], 2022, key)
    film(ctx, "SUN-732", ["乙"], 2023, key)
    for code in ("SUN-731", "SUN-732"):
        annotate(ctx, code, 0, "", key, cues=cues, picture_outfits=[])
    assert not groups(c, iid, 0)
    _still_outfit_matches({"t_dark": .35, "t_white": .2}, [], cues, observed=observed)
    assert observed == {key}
    for code in ("SUN-731", "SUN-732"):
        annotate(ctx, code, 1, "", key, cues=cues, picture_outfits=list(observed))
    assert groups(c, iid)["outfit0"] == ["SUN-732"]


def test_gallery_terms_stay_on_anchor_and_survive_empty_groups(api):
    c, ctx = api
    iid = film(ctx, "TERM-101", [], 2020, "")
    annotate(ctx, "TERM-101", 1, "", gallery_v1={"method": "verified_still", "labels": ["office", "portrait"], "subjects": [["ol", "glasses"]]})
    result = c.get(f"{ROUTE}/{iid}/1").json()
    assert result["groups"] == []
    assert [term["id"] for term in result["gallery_terms"]] == ["glasses", "ol", "office"]
    assert c.get(f"{ROUTE}/{iid}/0").json()["gallery_terms"] == []


def test_offline_origin_url_and_detail_expressive_terms(api):
    c, ctx = api
    iid = film(ctx, "TERM-102", [], 2020, "")
    annotate(ctx, "TERM-102", 1, "", gallery_v1={"method": "verified_still", "labels": ["office", "pair", "half-body"], "subjects": [["ol"]]})
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET is_online=0 WHERE item_id=?", (iid,))
    detail = c.get(f"/api/user/item/{iid}")
    assert detail.status_code == 200
    body = detail.json()
    assert [t["id"] for t in body["still_terms"][1]] == ["ol", "office"]
    res = c.get(f"{ROUTE}/{iid}/-1", params={"u": body["stills"][1]})
    assert res.status_code == 200
    assert [t["id"] for t in res.json()["gallery_terms"]] == ["ol", "office"]
    assert c.get(f"{ROUTE}/{iid}/-1", params={"u": "/not-a-still.jpg"}).json() == {"groups": []}
