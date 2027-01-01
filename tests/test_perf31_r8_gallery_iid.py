"""A cold gallery thumbnail never needs the cast, likes or supplements of other works."""
from contextlib import contextmanager
import hashlib
import json

from server.ai.gallery import archive, library
from test_gallery_explorer import api, get, has, sample


def test_image_only_omits_credits_without_changing_the_likes_overlay(api, monkeypatch):
    client, ctx = api
    iid, path = sample(ctx, "STILL", ["office"])
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO actors(canonical_name,gender,updated_at) VALUES(' B　',' MaLe ','now')")
        db.execute("UPDATE catalog_items SET actors_json=? WHERE id=?", (json.dumps(["A", "B"]), iid))
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO still_likes(user_id,canonical_key,url,created_at) VALUES(1,'STILL',?,'now')",
                   (str(path),))
    scope = 1, None, frozenset()
    picture, = library._load(ctx, scope, iid).values()
    assert picture.solo_actor == "A"
    photo, = get(client, q=has("office"))["photos"]
    assert photo["solo_actor"] == "A"
    url = photo["url"] + "&w=160"
    expected = client.get(url).raise_for_status()
    library.invalidate_cache(ctx)
    queries = []
    original = ctx.db.catalog_for_user

    @contextmanager
    def tracked(*args, **kwargs):
        with original(*args, **kwargs) as db:
            db.set_trace_callback(queries.append)
            yield db

    monkeypatch.setattr(ctx.db, "catalog_for_user", tracked)
    cold = client.get(url).raise_for_status()
    assert cold.content == expected.content
    assert cold.headers["etag"] == expected.headers["etag"]
    assert not any("FROM actors" in q for q in queries)
    assert any("FROM personal.gallery_links" in q and f"l.item={iid}" in q for q in queries)
    assert any("FROM personal.still_likes" in q and "canonical_key='STILL'" in q for q in queries)
    assert not list(library._rows(ctx, (1, None, {iid}), iid, image_only=True))
    assert not list(library._rows(ctx, (1, frozenset(), set()), iid, image_only=True))


def test_legacy_owner_proof_still_rejects_a_second_owner_outside_visible_album(api):
    _, ctx = api
    iid, path = sample(ctx, "HIST", indexed=False)
    other, _ = sample(ctx, "UNRELATED", indexed=False)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET legacy_metadata_id=42 WHERE id=?", (iid,))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    evidence = {"rule": 1, "semantic_proof": {"metadata": 42},
                "gallery_v1": {"model": archive.MODEL, "policy": 1, "sha256": digest}}
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET can_use_ai=1 WHERE id=1")
        db.execute("INSERT INTO gallery_runs(owner,mode) VALUES(1,'active')")
        db.execute("INSERT INTO gallery_links(owner,item,work,ref,stamp,source,model,digest,data,evidence,checked) "
                   "VALUES(1,?,'HIST',?,?,'history',?,?,x'00',?,1)",
                   (iid, str(path), json.dumps(library._stamp(path.lstat())), archive.MODEL, digest,
                    json.dumps(evidence)))

    def overlay():
        scope = 1, None, {other}
        row, = library._rows(ctx, scope, iid, image_only=True)
        album, = library._rows(ctx, scope)
        assert row[:-1] == album[:-1]
        return "_overlay" in row[6]

    assert overlay()
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET legacy_metadata_id=42 WHERE id=?", (other,))
    assert not overlay()
