"""Synthetic, owner-scoped gallery. All fixtures are local geometric test images."""
import hashlib
import json
import struct
import time

import pytest
from PIL import Image, ImageDraw
from fastapi.testclient import TestClient

from server.ai import siglip_engine as siglip
from server.ai.gallery import library, personal, terms
from server.ai.gallery.match import Query
from server.db.connection import utc_now_iso
from test_subscription_inventory import api, _catalog, _source
from test_source_clues import viewer

ROOT = "/api/v1/gallery"


def test_current_memoizes_folder_and_rechecks_changed_picture_next_request(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from pathlib import Path
    from fastapi import HTTPException
    from server.ai.gallery.explorer import Gallery
    paths = [tmp_path / 'one.jpg', tmp_path / 'two.jpg']
    for path in paths:
        path.write_bytes(b'original')
    photos = {str(i): SimpleNamespace(path=path, stamp=library._stamp(path.lstat())) for i, path in enumerate(paths)}
    gallery = Gallery.__new__(Gallery)
    gallery.ctx = SimpleNamespace(vision=SimpleNamespace(_picture_observations='cached'))
    gallery.photos, gallery._ok_dirs, gallery._ok_current = photos, {}, {}
    resolves = []
    original = Path.resolve
    def resolve(path, *args, **kwargs):
        resolves.append(path)
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'resolve', resolve)
    for key in photos:
        gallery._current(SimpleNamespace(id=key))
        gallery._current(SimpleNamespace(id=key))
    assert resolves.count(tmp_path) == 1
    paths[0].write_bytes(b'changed content')
    gallery._ok_dirs, gallery._ok_current = {}, {}
    with pytest.raises(HTTPException) as error:
        gallery._current(SimpleNamespace(id='0'))
    assert error.value.status_code == 409


def test_unchanged_photo_is_reused_after_catalog_version_bump(api, monkeypatch):
    from server.ai.gallery.explorer import Gallery
    from server.auth import AuthPrincipal
    _, ctx = api
    iid, _ = sample(ctx, 'REUSE-1', ['hotel'], [['cosplay']])
    user = AuthPrincipal(user_id=1, username='admin', role='admin', auth_mode='cookie')
    first = Gallery(ctx, user, incognito=False)
    assert first.photos
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET updated_at='new-version' WHERE id=?", (iid,))
    calls = []
    original = library._evidence
    def evidence(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(library, '_evidence', evidence)
    second = Gallery(ctx, user, incognito=False)
    assert next(iter(first.photos.values())) is next(iter(second.photos.values()))
    assert not calls


def sample(ctx, name, labels=(), people=(), *, i=0, model=None, vector=(), indexed=True,
           ext="webp", key=None, verified=True, group="studio", tall=False, bad=False,
           checksum=True, observed=0):
    key = key or name
    iid = _catalog(ctx, key)
    _source(ctx, iid, key, library=group)
    path = ctx.settings.assets_dir / "stills" / (name + "." + ext)
    path.parent.mkdir(parents=True, exist_ok=True)
    tone = [(44,42,76), (77,33,72), (22,64,83), (96,49,43), (48,56,113), (37,89,80)][i%6]
    image = Image.new("RGB", (336, 448) if tall else (512, 312), tone)
    pen = ImageDraw.Draw(image)
    pen.polygon([(0, 272-i%4*26), (110+i%4*52, 40), (484, 38), (512, 312), (0, 312)],
                tuple(v+48 for v in tone))
    x, y = 90+i%5*55, 60+i%3*30
    pen.ellipse((x,y,x+207,y+207), fill=(225, 141+i%6*10, 103+i%5*22))
    pen.line([(18, 205), (300, 135), (510, 310)], fill=(241, 193, 168), width=8)
    pen.text((22, 24), name, fill="white")
    image.save(path)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET extrafanart_json=json_insert(extrafanart_json,'$[#]',?) "
                   "WHERE id=?", (str(path), iid))
    if indexed:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        data = {"w": image.width, "h": image.height, "clean_score": .8+i%8/100 if not bad else .08, "tags": ["office"],
                "outfit_tags": ["OL装", "黑丝"], "picture_outfits": ["白衬衫"]}
        if verified:
            data["gallery_v1"] = {"method": "verified_still", "sha256": digest, "labels": list(labels),
                                  "subjects": list(people), "first_verified": observed}
        if checksum:
            data["content_sha256"] = digest
        with ctx.db.user_db() as db:
            if model:
                blob = struct.pack("<768e", *vector, *([0.]*(768-len(vector))))
                if checksum:
                    data["semantic_proof"] = {"model": model, "image": digest,
                                              "digest": hashlib.sha256(blob).hexdigest()}
                db.execute("INSERT INTO still_embeddings(canonical_key,still_ref,model,vector_blob,updated_at)"
                           " VALUES(?,?,?,?,?)", (key, str(path), model, blob, utc_now_iso()))
            db.execute("INSERT INTO still_attrs(canonical_key,still_ref,attrs_json,updated_at)"
                       " VALUES(?,?,?,?)", (key, str(path), json.dumps(data), utc_now_iso()))
    return iid, path


def get(c, view="featured", q=None, *, who=None, **kwargs):
    resp = c.post(ROOT+"/browse", json=dict(view=view, query=q or {}, **kwargs), headers=who)
    assert resp.is_success, resp.text
    assert resp.headers["cache-control"] == "private, no-store"
    return resp.json()


def action(c, op, *, who=None, **values):
    res = c.post(ROOT+"/manage", json=dict(op=op, **values), headers=who)
    assert res.is_success, res.text
    return res.json()


def cards(result):
    return [card for sec in result["sections"] for card in sec["cards"]]


def find_card(response, name):
    return next(t for t in cards(response) if t["name"] == name)


def has(*args, **kw):
    return dict(groups=[[x] for x in args], **kw)


def journey(ctx):
    for i, site in enumerate(("office", "bedroom", "hotel", "bedroom", "office", "bedroom")):
        attrs = ["glasses", "white-shirt"]
        if i < 5:
            attrs.append("ol")
        if i < 4:
            attrs.append("black-stockings")
        if i == 3:
            attrs.append("unbuttoned")
        sample(ctx, f"STYLE-{100+i}", [site], [attrs], i=1+i, observed=int(time.time()))
    sample(ctx, "STYLE-107", ["office"], [["white-shirt", "ol"], ["black-stockings", "glasses"]])
    sample(ctx, "STYLE-108", ["office"], [["heels", "white-stockings"]], tall=True)
    sample(ctx, "STYLE-109", [], [["white-shirt", "ol", "black-stockings", "glasses"]], key="STYLE-100")


def test_full_journey_cross_device_and_new_matches(api):
    c, ctx = api
    journey(ctx)
    account = viewer(c)
    featured = get(c)
    assert {sec["id"] for sec in featured["sections"]} == {"featured"}
    theme = find_card(featured, "眼镜与白衬衫")
    assert theme["works"] == 6 and theme["fresh"]
    assert len({p["metadata_id"] for p in theme["photos"]}) == 3
    for focus in theme["photos"]:
        first = get(c, q=theme["query"], focus=focus["id"])
        assert first["photos"][0] == focus and first["works"] == theme["works"]
    approved = has("glasses", "white-shirt", "ol", "black-stockings", exclude=["office"])
    step = get(c, q=has("glasses", "white-shirt", "ol"))
    suggest = {t["id"]: t["count"] for cat in step["suggestions"] for t in cat["terms"]}
    assert suggest["black-stockings"] == 4 and suggest["unbuttoned"] == 1
    branch = get(c, q=approved)
    assert branch["works"] == 4 and branch["total"] == 4
    assert "STYLE-100" in {p["number"] for p in branch["photos"]}
    assert "STYLE-107" not in {p["number"] for p in branch["photos"]}
    saved = action(c, "save", name="A safe selection", query=approved)
    assert saved["id"] == action(c, "save", name="A safe selection", query=approved)["id"]
    assert not cards(get(c, "mine", who=account))
    sample(ctx, "STYLE-110", ["bedroom"], [["black-stockings", "white-shirt", "glasses", "ol"]])
    sample(ctx, "STYLE-111", ["bedroom"], [["white-shirt", "ol"], ["glasses", "black-stockings"]])
    second = TestClient(c.app, headers=dict(c.headers))
    try:
        fresh = find_card(get(second, "mine"), "A safe selection")
        assert fresh["works"] == 5
        assert get(second, q=fresh["query"])["works"] == 5
        bad = branch["photos"][1]["id"]
        action(c, "negative", term="black-stockings", photo=bad)
        assert get(second, q=approved)["total"] == 4
        assert get(second, q=has("glasses"))["total"] == 10
        assert get(c, q=approved, who=account)["total"] == 5
        action(second, "undo", term="black-stockings")
        assert get(c, q=approved)["total"] == 5
        assert get(c, q=has("office"))["total"] == 4
    finally:
        second.close()


def test_empty_permissions_geometry_revision_and_favourites(api):
    c, ctx = api
    public = TestClient(c.app)
    for url in ("/status", "/images/1/"+("f"*32)+"?v=1"):
        assert public.get(ROOT+url).status_code in (401, 403)
    for url in ("/browse", "/manage"):
        assert public.post(ROOT+url, json={"op": "save"}).status_code in (401, 403)
    assert not cards(get(c))
    iid, path = sample(ctx, "VIS-901", ["office"], [["white-shirt"]], ext="jpg")
    sample(ctx, "VIS-902", ["office"], [["white-shirt"]], bad=True)
    entry = get(c, q=has("office"))
    assert entry["total"] == 1
    photo, = entry["photos"]
    assert photo["metadata_id"] == iid and str(path) not in json.dumps(entry)
    assert c.get(photo["url"]).content == path.read_bytes()
    assert c.get(photo["url"].replace("?v=1", "?v=0")).status_code == 404
    other = viewer(c)
    assert c.get(photo["url"], headers=other).status_code == 404
    assert public.get(photo["url"]).status_code in (401, 403)
    action(c, "like", photo=photo["id"], value=True)
    assert get(c, q=has("office"))["photos"][0]["liked"]
    with ctx.db.user_db() as db:
        assert db.execute("SELECT url FROM still_likes WHERE user_id=1").fetchone()[0] == str(path)
    action(c, "like", photo=photo["id"], value=False)
    path.write_bytes(b"invalid")
    assert c.get(photo["url"]).status_code == 404
    assert c.post(ROOT+"/manage", json=dict(op="like", photo=photo["id"], value=True)).status_code == 409
    assert not get(c, q={"refs":[photo["id"]]})["total"]
    public.close()


def test_separate_subject_manual_and_scope(api):
    c, ctx = api
    sample(ctx, "VIS-903", verified=False)
    assert not get(c, q=has("office"))["total"]
    p, = get(c, q=has("landscape"))["photos"]
    for ix, word in ((1,"glasses"), (2,"white-shirt"), (2,"unbuttoned"), (2,"office")):
        action(c, "mark", photo=p["id"], value=True, subject=ix, term=word)
    assert get(c, q=has("glasses", "white-shirt"))["total"] == 0
    assert get(c, q=has("glasses", "unbuttoned"))["total"] == 0
    assert get(c, q=has("office", "white-shirt", "unbuttoned"))["total"] == 1
    assert "state" not in [t["id"] for t in get(c)["tabs"]]
    action(c, "mark", photo=p["id"], value=True, subject=2, term="glasses")
    assert get(c, q=has("glasses", "white-shirt"))["total"] == 1
    action(c, "mark", photo=p["id"], value=False, subject=2, term="glasses")
    assert get(c, q=has("glasses", "white-shirt"))["total"] == 0
    assert get(c, q=has("glasses"))["total"] == 1
    for t in ["portrait", "tracking", "feet", "unknown"]:
        assert c.post(ROOT+"/manage", json=dict(op="mark", value=True, term=t, photo=p["id"])).status_code == 409
    assert get(c, q=has("glasses"), who=viewer(c))["total"] == 0


def test_terms_alternatives_no_mood_discoverable(api):
    c, ctx = api
    for i in range(3):
        sample(ctx, f"WEAR-{i}", ["office", "window", "seated", "rainy-night", "neon"],
               [["heels", "white-shirt", "white-stockings" if i == 0 else "black-stockings"]])
    sample(ctx, "WEAR-3", ["office"], [["white-stockings"], ["heels"]])
    sample(ctx, "WEAR-4", ["bedroom"], [["black-stockings", "heels"]])
    q = {"groups": [["black-stockings", "white-stockings"], ["office"], ["heels"]]}
    assert get(c, q=q)["total"] == 3
    assert get(c, q=has("black-stockings","office","heels"))["total"] == 2
    assert get(c, q=has("black-stockings", exclude=["black-stockings"]))["total"] == 0
    assert get(c, q={"text":"白衬衫，坐在办公室窗边"})["total"] == 3
    assert get(c, q={"text":"白シャツ、黒スト"})["total"] == 2
    assert get(c, q={"text":"白衬衫，未解释的其他内容"})["total"] == 0
    for view in ("scene","featured","outfit"):
        raw = get(c,view)
        assert not set(x["id"] for x in raw["terms"]) & terms.ACTIVE_ONLY
        assert all("雨夜" not in row["name"] for row in cards(raw))
    private = {"text":"雨夜"}
    assert get(c, q=private)["total"] == 3
    signed = action(c, "save", query=private, name="我的夜景")
    assert not any(x["id"] == signed["id"] for x in cards(get(c)))
    assert find_card(get(c,"mine"),"我的夜景")["works"] == 3
    assert get(c,q={"text":"红色高跟鞋"})["total"] == 0
    for a,b in [("肉丝","肉色丝袜"),("黑絲","黒スト"),("眼镜","メガネ"),("高跟鞋","heels")]:
        assert terms.parse(a)[0] == terms.parse(b)[0]


def test_refs_and_weight_spaces_are_real_private_and_revalidated(api):
    c, ctx = api
    mid, path = sample(ctx,"LOOK-1",["office"],[["shirt"]],model=siglip.LEGACY,vector=[1.,0.],checksum=False)
    sample(ctx,"LOOK-2",["office"],[["shirt"]],model=siglip.MODEL,vector=[.8,.6])
    sample(ctx,"LOOK-3",["office"],[["shirt"]],model=siglip.MODEL_256,vector=[1.,0.])
    sample(ctx,"LOOK-4",[],[["shirt"]],model=siglip.MODEL,vector=[0.,1.])
    sample(ctx,"LOOK-5",[],[["shirt"]],model=siglip.MODEL,vector=[.7,.714])
    sample(ctx,"LOOK-6",[],[["shirt"]],model="other",vector=[1.,0.])
    sample(ctx,"LOOK-7",[],[["shirt"]],model=siglip.MODEL,vector=[.0001])
    sample(ctx,"LOOK-8",[],[["shirt"]],model=siglip.MODEL,vector=[float("nan")])
    by = {p["number"]:p for p in get(c,q=has("shirt"))["photos"]}
    ref = by["LOOK-1"]
    q = {"refs":[ref["id"]]}
    data = get(c,q=q)
    assert [p["number"] for p in data["photos"]] == ["LOOK-1","LOOK-2","LOOK-5"]
    q2 = {"refs":[ref["id"],by["LOOK-4"]["id"]]}
    assert get(c,q=q2)["photos"][2]["number"] == "LOOK-5"
    assert len(get(c,q=q2,offset=3,limit=1)["references"]) == 2
    uri = "/api/user/stills/similar"
    lookup = {"url":ref["url"], "metadata_id":mid}
    similar = c.post(uri,json=lookup)
    assert similar.status_code == 200
    assert [x["number"] for x in similar.json()["items"]] == ["LOOK-2","LOOK-5"]
    assert c.post(uri,json={**lookup,"metadata_id":mid+1}).status_code == 404
    assert c.post(uri,json=lookup,headers=viewer(c)).status_code == 404
    saved = action(c,"save",query=q,name="Reference channel")
    path.write_bytes(path.read_bytes()+b"updated")
    stale = get(c,q=q)
    assert not stale["references"] and not stale["total"] and "参考图" in stale["message"]
    hidden, = cards(get(c,"mine"))
    assert hidden["id"] == saved["id"] and not hidden["photos"] and not hidden["query"]["refs"]
    assert "Reference channel" not in str(hidden)
    assert c.post(uri,json=lookup).status_code == 404
    action(c,"delete",card=saved["id"])


def test_scope_revocation_and_edited_tag_does_not_spread(api, monkeypatch):
    c, ctx = api
    for i in range(4):
        sample(ctx, f"GLASS-{i}", [], [["confident","glasses","mature"]], i=i)
    original = get(c,q=has("confident"))
    assert original["total"] == 4
    p = original["photos"][-1]
    action(c,"positive",term="confident",photo=p["id"])
    assert get(c,q=has("confident"))["photos"][0]["id"] == p["id"]
    assert get(c,q=has("mature"))["photos"] == original["photos"]
    action(c,"negative",term="confident",photo=p["id"])
    assert get(c,q=has("confident"))["total"] == 3
    assert get(c,q=has("glasses"))["total"] == 4
    action(c,"undo",term="confident")
    assert get(c,q=has("confident"))["photos"][0]["id"] == p["id"]
    action(c,"reset",term="confident")
    assert get(c,q=has("confident"))["photos"] == original["photos"]
    saved = action(c,"save",query=dict(refs=[p["id"]]),name="hidden test")
    action(c, "like", photo=p["id"], value=True)
    assert c.get("/api/user/stills/liked").json()["total"] == 1
    monkeypatch.setattr(ctx.vision, "hidden_gallery_items", lambda uid: {p["metadata_id"]})
    assert c.get("/api/user/stills/liked").json()["total"] == 0
    current = get(c,q=has("glasses"))
    assert current["revision"] != original["revision"] and current["total"] == 3
    assert not get(c,q=dict(refs=[p["id"]]))["photos"]
    assert c.get(p["url"]).status_code == 404
    assert c.post(ROOT+"/manage",json=dict(op="like",photo=p["id"],value=True)).status_code == 409
    assert "hidden test" not in str(cards(get(c,"mine")))
    monkeypatch.setattr(library,"resolve_allowed_library_keys",lambda *a: set())
    assert not cards(get(c))
    assert c.get(original["photos"][0]["url"]).status_code == 404
    action(c, "delete",card=saved["id"])


def test_implicit_and_explicit_shelves_privacy_clear(api,monkeypatch):
    c,ctx = api
    journey(ctx)
    topic = find_card(get(c),"眼镜与白衬衫")
    args = dict(query=topic["query"],card=topic["id"])
    def state():
        with ctx.db.user_db() as db:
            return personal.read(db,1)
    visited = dict(event="intentional",**args)
    action(c,"visit",incognito=True,**visited)
    assert not state()["visits"] and not state()["recent"]
    action(c,"paused",value=True)
    action(c,"visit",**visited)
    assert not state()["visits"] and not state()["recent"]
    action(c,"paused",value=False)
    action(c,"visit",**visited)
    action(c,"visit",**visited)
    action(c,"visit",event="second",**args)
    assert state()["visits"][topic["id"]]["times"]==1
    assert not any(sec["id"]=="frequent" for sec in get(c)["sections"])
    # Simulate a later visit without modifying a machine or service clock.
    now = int(time.time())
    fake = type("Clock", (), {"time":staticmethod(lambda: now+1801)})
    monkeypatch.setattr(personal, "time", fake)
    action(c,"visit",event="another-day",**args)
    assert any(sec["id"]=="frequent" for sec in get(c)["sections"])
    action(c,"personalized",value=False)
    assert not any(sec["id"]=="frequent" for sec in get(c)["sections"])
    action(c,"clear_recent")
    assert not state()["recent"] and state()["visits"]
    action(c,"pin",value=True,**args)
    action(c,"like",value=True,photo=topic["photos"][0]["id"])
    action(c,"save",name="only here",query=has("glasses","office","white-shirt"))
    action(c,"reduce",term="office",value=True)
    action(c,"clear_preferences")
    action(c,"personalized",value=True)
    assert not state()["visits"] and not state()["reduced"]
    assert state()["pins"] and find_card(get(c,"mine"),"only here")
    assert get(c,q=topic["query"])["photos"][0]["liked"]
    action(c,"hide",**args,value=True)
    assert not any(card["id"]==topic["id"] for card in cards(get(c)))
    assert find_card(get(c,"mine"),topic["name"])["hidden"]
    action(c,"hide",**args,value=False)
    assert find_card(get(c),topic["name"])["pinned"]


def test_repeated_shots_revisions_and_stale_attempts(api, monkeypatch):
    c, ctx = api
    def must_not(*args, **kwargs):
        raise AssertionError("discovery must not fetch, decode video or run an encoder")
    monkeypatch.setattr(ctx.vision, "embed_image_via_ml", must_not)
    monkeypatch.setattr(ctx.vision, "_read_local_or_cached_still_bytes", must_not)
    monkeypatch.setattr(ctx.vision, "text_embeddings", must_not)
    for i in range(12):
        sample(ctx,f"TAKE-{i}", ["hotel"], [["glasses", "suit", "wet-hair"]],key="TAKE-3",i=i)
    catalogue = get(c)
    assert not any(len(r["query"]["groups"])>1 for r in cards(catalogue))
    assert find_card(get(c, "scene"), "酒店")["works"] == 1
    assert get(c,q=has("glasses","suit"))["total"]==12
    sample(ctx,"TAKE-13",["hotel"],[["glasses","suit","wet-hair"]])
    assert any(t["id"]=="state" for t in get(c)["tabs"])
    assert find_card(get(c,"outfit"), "眼镜")["works"]==2
    entries = get(c,q=has("suit"),limit=8)
    following = get(c,q=has("suit"),offset=8,limit=8)
    assert entries["more"] and not following["more"] and len(following["photos"])==5
    assert len({r["id"] for r in entries["photos"]+following["photos"]})==13
    assert len({r["metadata_id"] for r in entries["photos"][:2]})==2
    assert not get(c,q=has("office"))["total"]
    saved = action(c,"save",name="A",query=has("suit"))
    action(c,"rename",card=saved["id"],name="B")
    assert find_card(get(c,"mine"),"B")["works"]==2
    saved_count = len(cards(get(c,"mine")))
    assert c.post(ROOT+"/manage",json=dict(op="save",query={"text":"http://invalid.example"})).status_code==409
    assert c.post(ROOT+"/manage",json=dict(op="save",query=has("suit"),user_id=100)).status_code==422
    assert len(cards(get(c,"mine")))==saved_count


def _review_batch(ctx, monkeypatch, n):
    from datetime import datetime, timezone

    paths = [sample(ctx, f"REVIEW-{i}", ["office"], [["glasses"]], i=i)[1] for i in range(n)]
    # File metadata predates the server's first review. Simulate a POSIX change
    # clock even on test hosts which expose creation time in this stat slot.
    first = int(time.time()) + 2
    indexed = datetime.fromtimestamp(first + 1, timezone.utc).isoformat()
    monkeypatch.setattr(library, "_INODE_CHANGE_TIME", True)
    monkeypatch.setattr(library.time, "time", lambda: first + 2)
    with ctx.db.user_db() as db:
        db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json, "
                   "'$.gallery_v1.ver',2,'$.gallery_v1.model',?,'$.gallery_v1.first_verified',?), "
                   "updated_at=? WHERE canonical_key LIKE 'REVIEW-%'", (siglip.MODEL, first, indexed))
    return paths


def test_reviewed_index_does_not_read_whole_archive_for_a_page(api, monkeypatch):
    c, ctx = api
    paths = _review_batch(ctx, monkeypatch, 14)
    exact = library._sha
    opened = set()

    def record(path, stamp):
        opened.add(path)
        return exact(path, stamp)

    monkeypatch.setattr(library, "_sha", record)
    first = get(c, q=has("glasses"), limit=3)
    assert first["total"] == len(paths) and len(opened) == 3
    assert {p.stem for p in opened} == {p["number"] for p in first["photos"]}
    more = get(c, q=has("glasses"), offset=3, limit=3)
    assert more["total"] == len(paths) and len(opened) == 6
    # User-visible covers are checked too, including auxiliary images.
    opened.clear()
    shelf = get(c)
    covers = {p["number"] for card in cards(shelf) for p in card["photos"]}
    assert covers and {p.stem for p in opened} == covers


def test_ambiguous_or_changed_revision_requires_exact_bytes(api, monkeypatch):
    c, ctx = api
    path, = _review_batch(ctx, monkeypatch, 1)
    with ctx.db.user_db() as db:
        raw, when = db.execute("SELECT attrs_json,updated_at FROM still_attrs").fetchone()
    data = dict(json.loads(raw), _index_time=when)
    proof = data["gallery_v1"]
    stamp = library._stamp(path.stat())
    assert library._indexed_proof(data, proof, stamp)
    updated = proof["first_verified"] * 1_000_000_000
    # Includes an in-place rewrite where the old mtime was restored.
    assert not library._indexed_proof(data, proof, (*stamp[:4], updated))
    assert not library._indexed_proof(data, proof, (*stamp[:2], updated, *stamp[3:]))
    assert not library._indexed_proof(dict(data, _index_time="bad"), proof, stamp)
    assert not library._indexed_proof(dict(data, content_sha256="0"*64), proof, stamp)
    assert not library._indexed_proof(data, dict(proof, model=[]), stamp)
    assert not library._indexed_proof(data, dict(proof, first_verified=True), stamp)
    assert not library._evidence(data, path, stamp, direct=False)[2]
    monkeypatch.setattr(library, "_INODE_CHANGE_TIME", False)
    assert not library._evidence(data, path, stamp, direct=True)[2]
    assert get(c, q=has("glasses"))["total"] == 1


def test_corrupt_stored_digest_cannot_label_a_displayed_photo(api, monkeypatch):
    c, ctx = api
    _review_batch(ctx, monkeypatch, 2)
    with ctx.db.user_db() as db:
        db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json, "
                   "'$.gallery_v1.sha256',?,'$.content_sha256',?) WHERE canonical_key='REVIEW-0'",
                   ("0"*64, "0"*64))
    for _ in range(2):
        page = get(c, q=has("glasses"))
        assert page["total"] == 1 and page["photos"][0]["number"] == "REVIEW-1"
    with ctx.db.user_db() as db:
        assert db.execute("SELECT json_extract(attrs_json,'$.gallery_v1.sha256') "
                          "FROM still_attrs WHERE canonical_key='REVIEW-0'").fetchone()[0] == "0"*64


def test_page_rechecks_access_after_cover_verification(api, monkeypatch):
    c, ctx = api
    _review_batch(ctx, monkeypatch, 3)
    exact = library._sha
    hidden = set()
    monkeypatch.setattr(ctx.vision, "hidden_gallery_items", lambda uid: hidden)

    def revoke(path, stamp):
        with ctx.db.catalog_db() as db:
            hidden.update(r[0] for r in db.execute("SELECT id FROM catalog_items"))
        return exact(path, stamp)

    monkeypatch.setattr(library, "_sha", revoke)
    denied = c.post(ROOT+"/browse", json={"query": has("glasses")})
    assert denied.status_code == 409 and "REVIEW-" not in denied.text
    assert not get(c, q=has("glasses"))["total"]


def test_two_changed_covers_stop_reselection_without_disclosing_old_hits(api, monkeypatch):
    c, ctx = api
    _review_batch(ctx, monkeypatch, 2)
    with ctx.db.user_db() as db:
        db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json, "
                   "'$.gallery_v1.sha256',?,'$.content_sha256',?)", ("0"*64, "0"*64))
    expired = c.post(ROOT+"/browse", json={"query": has("glasses")})
    assert expired.status_code == 409 and "REVIEW-" not in expired.text
    assert not get(c, q=has("glasses"))["total"]


def test_changed_image_does_not_inherit_an_old_vector(api):
    import os
    c, ctx = api
    for i in range(4):
        iid, path = sample(ctx,f"OLD-{i}", ["hotel"], [["cosplay"]],i=i,model=siglip.LEGACY,
                           vector=[1.,0.], checksum=False)
    active = get(c,q=has("hotel"))
    ref = next(p["id"] for p in active["photos"] if p["metadata_id"] != iid)
    assert get(c,q=dict(refs=[ref]))["total"]==4
    Image.new("RGB",(412,320),(66,155,242)).save(path)
    os.utime(path,(time.time()+65, time.time()+65))
    ctx.vision._picture_observations = None
    assert get(c,q=has("hotel"))["total"]==3
    assert get(c,q=dict(refs=[ref]))["total"]==3


def test_rechecking_membership_during_index_change_and_revocation(api, monkeypatch):
    c,ctx = api
    sample(ctx, "VIEW-3",["office"],[["glasses"]])
    original = library._load
    def concurrent_index(ctx,scope,iid=None):
        result = original(ctx,scope,iid)
        with ctx.db.user_db() as db:
            db.execute("UPDATE still_attrs SET updated_at=? WHERE canonical_key='VIEW-3'", (utc_now_iso(),))
        return result
    monkeypatch.setattr(library, "_load", concurrent_index)
    assert get(c, q=has("glasses"))["total"] == 1
    other = viewer(c)
    def revoke(ctx,scope,iid=None):
        result = original(ctx,scope,iid)
        with ctx.db.user_db() as db:
            db.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
        return result
    monkeypatch.setattr(library, "_load", revoke)
    stale = c.post(ROOT+"/browse", headers=other, json={"query":has("glasses")})
    assert stale.status_code==409 and "VIEW-3" not in stale.text
    assert not get(c, q=has("glasses"), who=other)["total"]


def test_same_page_query_does_not_conflate_weak_colour_and_exclusion(api):
    c,ctx = api
    sample(ctx, "DETAIL-141", ["office"],[["glasses"]])
    sample(ctx, "DETAIL-142", ["bedroom"],[["glasses"]],key="DETAIL-141")
    sample(ctx, "DETAIL-143", ["office"],[["glasses"]],verified=False)
    q = has("glasses", exclude=["office"])
    result = get(c, q=q)
    assert result["total"] == 1 and result["photos"][0]["number"]=="DETAIL-141"
    assert get(c, q=has("office"))["total"]==1
    action(c, "save", name="Personal", query=q)
    assert find_card(get(c, "mine"), "Personal")["works"]==1
    assert get(c,q=has("glasses"))["total"]==2
    assert c.get(result["photos"][0]["url"],headers=viewer(c)).status_code==404



def test_backfill_is_incremental_and_already_evaluated_stills_do_not_move(api, monkeypatch):
    c, ctx = api
    first, a = sample(ctx,"KEEP-1", ["office"],[["white-shirt"]])
    _, b = sample(ctx,"KEEP-2", key="KEEP-1", indexed=False)
    work, _, _ = ctx.vision._vision_candidates("", 5)
    assert work["KEEP-1"][1] == [str(b)]
    with ctx.db.user_db() as con:
        old = tuple(con.execute("SELECT * FROM still_attrs WHERE still_ref=?",(str(a),)).fetchone())
    calls = []
    def local(ref, *, allow_remote):
        assert not allow_remote
        calls.append(ref)
        return b.read_bytes()
    monkeypatch.setattr(ctx.vision, "_read_local_or_cached_still_bytes", local)
    ctx.vision.index_item_stills("KEEP-1",pending=set(work["KEEP-1"][1]))
    assert calls == [str(b)]
    with ctx.db.user_db() as con:
        assert old == tuple(con.execute("SELECT * FROM still_attrs WHERE still_ref=?",(str(a),)).fetchone())
    assert get(c,q=has("white-shirt"))["total"] == 1

def test_mixed_album_does_not_offer_unservable_favourites_or_delete_them(api):
    c, ctx = api
    sample(ctx, "NORMAL-1")
    bad = []
    for i, size in enumerate(((147, 200), (200, 99), (80, 60))):
        key = f"STALE-{i}"
        _, path = sample(ctx, key, indexed=False)
        Image.new("RGB", size).save(path)
        bad.append(str(path))
        with ctx.db.user_db() as db:
            db.execute("INSERT INTO still_likes(user_id,canonical_key,url,created_at) VALUES(1,?,?,?)",
                       (key, str(path), utc_now_iso()))
    query = has(library.ALL_PICTURES)
    result = get(c, q=query)
    assert result["total"] == result["works"] == 1
    assert [p["number"] for p in result["photos"]] == ["NORMAL-1"]
    assert c.get(result["photos"][0]["url"]).is_success
    assert get(c)["coverage"]["works"] == 1
    with ctx.db.user_db() as db:
        assert sorted(row[0] for row in db.execute("SELECT url FROM still_likes WHERE user_id=1")) == sorted(bad)
    # Repairing the original locally must restore the favourite on a fresh snapshot.
    Image.new("RGB", (230, 160)).save(bad[0])
    ctx.vision._picture_observations = None
    recovered = get(c, q=query)
    assert recovered["total"] == 2
    assert [p["number"] for p in recovered["photos"] if p["liked"]] == ["STALE-0"]


def test_failed_unindexed_thumbnail_is_not_replayed(api):
    c, ctx = api
    _, path = sample(ctx, "SMALL-1", indexed=False)
    Image.new("RGB", (88, 90)).save(path)
    sample(ctx, "NORMAL-2", indexed=False)
    first = get(c, q=has(library.ALL_PICTURES))
    item = next(p for p in first["photos"] if p["number"] == "SMALL-1")
    assert c.get(item["url"]).status_code == 404
    assert [p["number"] for p in get(c, q=has(library.ALL_PICTURES))["photos"]] == ["NORMAL-2"]
    assert path.is_file()


def test_validate_headers_only_for_returned_photos(api, monkeypatch):
    c, ctx = api
    _review_batch(ctx, monkeypatch, 14)
    read = set()
    dimensions = library._dimensions

    def checked(path, stamp):
        read.add(path.stem)
        return dimensions(path, stamp)

    monkeypatch.setattr(library, "_dimensions", checked)
    page = get(c, q=has("glasses"), limit=3)
    assert page["total"] == 14 and len(read) == 3
    assert read == {item["number"] for item in page["photos"]}


def test_missing_geometry_does_not_open_the_archive_or_invent_dimensions(api, monkeypatch):
    c, ctx = api
    refs = [sample(ctx, f"UNREAD-{i}",i=i,indexed=False) for i in range(9)]
    from pathlib import Path
    real_open = Path.open
    opened = []
    def watch(p,*args,**kwargs):
        if p.parent == refs[0][1].parent:
            opened.append(p)
        return real_open(p,*args,**kwargs)
    monkeypatch.setattr(Path,"open",watch)
    shelf = get(c)
    assert not any(t["id"] in ("portrait","landscape") and t["count"] for t in shelf["terms"])
    all_pictures = find_card(shelf, "全部剧照")
    assert all_pictures["works"] == 9 and len(all_pictures["photos"]) == 3
    pages = get(c,q=all_pictures["query"])
    assert pages["total"] == 9 and not opened
    p = pages["photos"][0]
    assert c.get(p["url"]).status_code == 200
    assert len(set(opened)) == 1
    action(c,"mark",term="glasses",photo=p["id"],value=True)
    assert get(c,q=has("glasses"))["total"] == 1


def test_hot_gallery_reuses_index_and_authorized_picture(api, monkeypatch):
    client, ctx = api
    sample(ctx, "CACHE-101", ["office"])
    original_hits, original_load = library.hits, library._load
    calls = {"hits": 0, "load": 0}
    def hits(*args, **kwargs):
        calls["hits"] += 1
        return original_hits(*args, **kwargs)
    def load(*args, **kwargs):
        calls["load"] += 1
        return original_load(*args, **kwargs)
    monkeypatch.setattr(library, "hits", hits)
    monkeypatch.setattr(library, "_load", load)
    first = get(client, q=has("office"))
    second = get(client, q=has("office"))
    assert first["photos"] == second["photos"]
    assert calls == {"hits": 1, "load": 1}
    assert client.get(first["photos"][0]["url"]).status_code == 200
    assert calls == {"hits": 1, "load": 1}
    library.invalidate_cache(ctx)
    get(client, q=has("office"))
    assert calls == {"hits": 2, "load": 2}


def test_thumbnail_etag_revalidates_gallery_access(api):
    import io
    c, ctx = api
    sample(ctx, "THUMB-101", ["office"])
    result = get(c, q=has("office"))
    photo = result["photos"][0]
    url = photo["url"] + "&w=120"
    response = c.get(url)
    assert response.status_code == 200 and response.headers["content-type"] == "image/webp"
    assert Image.open(io.BytesIO(response.content)).width == 120
    again = c.get(url, headers={"If-None-Match": response.headers["etag"]})
    assert again.status_code == 304 and again.headers["cache-control"] == "private, no-cache"


def test_new_like_adds_unindexed_picture_without_reloading_snapshot(api):
    c, ctx = api
    sample(ctx, "LIKED-101", ["office"])
    _, extra = sample(ctx, "LIKED-102", indexed=False, key="LIKED-101")
    before = get(c, q=has(library.ALL_PICTURES))
    assert len(before["photos"]) == 1
    snapshot = ctx.vision._picture_observations[2]
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO still_likes(user_id,canonical_key,url,created_at) VALUES(1,?,?,?)", ("LIKED-101", str(extra), utc_now_iso()))
    after = get(c, q=has(library.ALL_PICTURES))
    assert len(after["photos"]) == 2 and sum(p["liked"] for p in after["photos"]) == 1
    assert all(ctx.vision._picture_observations[2].get(pid) is photo for pid, photo in snapshot.items())
