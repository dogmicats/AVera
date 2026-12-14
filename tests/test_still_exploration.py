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
    assert groups(c, iid) == {"tag0": ["SUN-111"], "year": ["SUN-112"]}
    assert groups(c, iid, 99) == {}
    annotate(ctx, "SUN-110", 1, "日系柔光", "和服浴衣")
    annotate(ctx, "SUN-111", 0, "暗调胶片", "和服浴衣", skin_ratio=.95)
    annotate(ctx, "SUN-112", 0, "暗调胶片")
    annotate(ctx, "SUN-113", 0, "日系柔光", "和服浴衣")
    annotate(ctx, "SUN-115", 0, "清冷通勤", "和服浴衣")
    assert groups(c, iid, 0) == {"tag0": ["SUN-111"], "year": ["SUN-112"]}
    selected = groups(c, iid)
    assert "outfit0" not in selected  # high skin, missing cues, and multiple credits must not match
    assert selected["different"] == ["SUN-112"]
    assert selected["light0"] == ["SUN-113"]
    annotate(ctx, "SUN-111", 1, "暗调胶片", "和服浴衣")
    assert groups(c, iid)["outfit0"] == ["SUN-111"]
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
    assert groups(c, a) == {"tag0":["SEA-732"]}
    profile = dict(username="other",password=secrets.token_urlsafe(18),allowed_library_ids=["lit"])
    assert c.post('/api/v1/users', json=profile).is_success
    who = _login(c, profile)
    assert not groups(c, a, headers=who)
    assert not groups(c, b, headers=who)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET is_online=0 WHERE item_id=?", (b,))
    assert not groups(c, a)
