"""Old still identities, repeat imports and scoped, read-only reference recovery."""
from contextlib import closing
import hashlib
import json
import os
import sqlite3
import struct

import pytest

from server.ai import siglip_engine as siglip
from server.ai.gallery import library, terms
from test_gallery_explorer import api, get, has, sample
from test_source_clues import viewer


def _dump(ctx):
    with ctx.db.user_db() as db:
        return {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY 1,2")]
                for t in ("still_attrs", "still_embeddings", "still_likes", "visual_channels")}


def test_replay_reports_changes_and_never_replaces_independent_vectors(api, tmp_path):
    _, ctx = api
    _, path = sample(ctx, "SAMPLE-1", model=siglip.MODEL, vector=[1., 0.])
    first = _dump(ctx)
    old = tmp_path / "legacy.db"
    blob = struct.pack("<768e", 0., 1., *([0.] * 766))
    with closing(sqlite3.connect(old)) as db, db:
        db.execute("CREATE TABLE still_embeddings(canonical_key,still_ref,model,vector_blob,updated_at)")
        db.executemany("INSERT INTO still_embeddings VALUES(?,?,?,?,?)", [
            ("SAMPLE-1", ref, siglip.LEGACY, blob, "2021-01-01T01:00:00Z")
            for ref in [str(path), "old:2", "old:2", ""]])
    for expected in (1, 0, 0):
        result = ctx.migration.migrate_user_db_incremental(old)["reconciliation"]
        assert result["still_embeddings"] == {
            "source": 4, "migrated": expected, "skipped": 4 - expected, "ghost_retained": 0}
        after = _dump(ctx)
        assert len(after["still_embeddings"]) == 2
        assert first["still_embeddings"][0] in after["still_embeddings"]
        assert after["still_attrs"] == first["still_attrs"]
        assert next(r for r in after["still_embeddings"] if r[1] == "old:2")[3] == blob


def _picture(c, key):
    return next(p for p in get(c, q=has(terms.ALL_PICTURES))["photos"] if p["number"] == key)


def _siblings(ctx):
    sample(ctx, "OTHER-2", i=2, model=siglip.MODEL, vector=[.8, .6])
    sample(ctx, "OTHER-3", i=3, model=siglip.MODEL, vector=[0., 1.])
    sample(ctx, "OTHER-4", i=4, model=siglip.MODEL_256, vector=[1., 0.])


def _move(ctx, *, duplicate=False, checksum=True):
    mid, old = sample(ctx, "MOVED-1", model=siglip.MODEL, vector=[1., 0.], checksum=checksum)
    new = old.with_name("new.webp")
    old.rename(new)
    refs = [str(new)]
    if duplicate:
        other = old.with_name("copy.webp")
        other.write_bytes(new.read_bytes())
        refs.append(str(other))
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id=?", (json.dumps(refs), mid))
    return new


def test_reference_moved_same_bytes_no_writes_no_reencoding(api, monkeypatch):
    c, ctx = api
    new = _move(ctx)
    _siblings(ctx)
    before = _dump(ctx)

    def no_reencode(*a, **kw):
        pytest.fail("no new analysis or inference when using a moved reference")

    monkeypatch.setattr(ctx.vision.local_encoder, "encode_image_bytes", no_reencode)
    monkeypatch.setattr(ctx.vision.local_encoder, "encode_images_bytes", no_reencode)
    monkeypatch.setattr(ctx.vision, "embed_image_via_ml", no_reencode)
    ref = _picture(c, "MOVED-1")
    q = {"refs": [ref["id"]]}
    for _ in range(2):
        data = get(c, q=q)
        assert {p["number"] for p in data["photos"]} == {"MOVED-1", "OTHER-2"}
        assert all("office" not in p["tags"] for p in data["photos"])
    assert _dump(ctx) == before
    assert not get(c, q=q, who=viewer(c))["references"]
    new.unlink()
    assert not get(c, q=q)["total"]


@pytest.mark.parametrize("reviewed", [True, False])
def test_same_path_replaced_bytes_restored_mtime_does_not_match(api, reviewed):
    c, ctx = api
    _, old = sample(ctx, "MOVED-1", model=siglip.MODEL, vector=[1., 0.], verified=reviewed)
    _siblings(ctx)
    info = old.stat()
    old.write_bytes((old.parent / "OTHER-3.webp").read_bytes())
    os.utime(old, ns=(info.st_atime_ns, info.st_mtime_ns))
    ref = _picture(c, "OTHER-2")
    data = get(c, q={"refs": [ref["id"]]})
    assert "MOVED-1" not in {p["number"] for p in data["photos"]}
    assert _picture(c, "MOVED-1")["id"]


def test_owner_conflict_cannot_add_legacy_attributes_or_vectors(api, tmp_path):
    _, ctx = api
    mid, _ = sample(ctx, "ORIGIN-1")
    sample(ctx, "CONFLICT-1")
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET legacy_metadata_id=62 WHERE id=?", (mid,))
    before = _dump(ctx)
    old = tmp_path / "disagree.db"
    with closing(sqlite3.connect(old)) as db, db:
        db.executescript("""
            CREATE TABLE still_embeddings(canonical_key,metadata_id,still_ref,model,vector_blob);
            INSERT INTO still_embeddings VALUES ('CONFLICT-1',62,'older','legacy_sem',X'0001');
            CREATE TABLE still_attrs(canonical_key,metadata_id,still_key,sem_vec_blob);
            INSERT INTO still_attrs VALUES ('CONFLICT-1',62,'older',X'0001');
        """)
    result = ctx.migration.migrate_user_db_incremental(old)["reconciliation"]
    assert result["still_embeddings"]["skipped"] == result["still_attrs"]["skipped"] == 1
    assert _dump(ctx) == before


@pytest.mark.parametrize("case", [
    "new_pixels", "duplicate", "missing_proof", "changed_vector", "bad_weight", "poor",
    "other_work", "ambiguous", "native", "same_model_name_only", "off_by_one",
])
def test_no_recovery_by_name_position_or_conflicting_identity(api, case):
    c, ctx = api
    new = _move(ctx, duplicate=case == "duplicate", checksum=case != "missing_proof")
    _siblings(ctx)
    if case == "new_pixels":
        new.write_bytes((new.parent / "OTHER-2.webp").read_bytes())
    with ctx.db.user_db() as db:
        ck = "MOVED-1"
        if case == "changed_vector":
            db.execute("UPDATE still_embeddings SET vector_blob=zeroblob(1536) WHERE canonical_key=?", (ck,))
        if case == "bad_weight":
            db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.semantic_proof.weights',?) "
                       "WHERE canonical_key=?", ("a"*64, ck))
        if case == "poor":
            db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.clean_score',.1) "
                       "WHERE canonical_key=?", (ck,))
        if case == "other_work":
            for table in ("still_embeddings", "still_attrs"):
                db.execute(f"UPDATE {table} SET canonical_key='OTHER-2' WHERE canonical_key=?", (ck,))
        if case in ("ambiguous", "native"):
            v = struct.pack("<768e", 0., 1., *([0.]*766))
            ref = str(new) if case == "native" else "earlier.webp"
            db.execute("INSERT INTO still_embeddings VALUES(?,?,?,?,?)",
                       (ck, ref, siglip.MODEL_256 if case == "native" else siglip.MODEL, v, "2021"))
            if case == "ambiguous":
                db.execute("INSERT INTO still_attrs SELECT canonical_key,?,"
                           "json_set(attrs_json,'$.semantic_proof.digest',?),updated_at FROM still_attrs "
                           "WHERE canonical_key=?", (ref, hashlib.sha256(v).hexdigest(), ck))
        if case == "same_model_name_only":
            db.execute("UPDATE still_embeddings SET model=? WHERE canonical_key=?", (siglip.LEGACY, ck))
            db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.semantic_proof.model',?) "
                       "WHERE canonical_key=?", (siglip.LEGACY, ck))
        if case == "off_by_one":
            db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.semantic_proof.image',?) "
                       "WHERE canonical_key=?", ("a"*64, ck))
    start = _dump(ctx)
    ref = _picture(c, "MOVED-1")
    data = get(c, q={"refs": [ref["id"]]})
    assert [p["number"] for p in data["photos"]] == ["MOVED-1"]
    assert _dump(ctx) == start


def test_new_native_vector_during_repair_wins_and_old_plan_is_discarded(api, monkeypatch):
    c, ctx = api
    new = _move(ctx)
    _siblings(ctx)
    ref = _picture(c, "MOVED-1")
    original = library.archive.reconcile
    checks = []

    def race(*args, **kwargs):
        plan = original(*args, **kwargs)
        assert plan.matches
        with ctx.db.user_db() as db:
            db.execute("INSERT INTO still_embeddings VALUES(?,?,?,?,?)",
                       ("MOVED-1", str(new), siglip.MODEL, struct.pack("<768e", 0., 1., *([0.]*766)),
                        "2024-03-07T12:34:56Z"))
        checks.append(1)
        return plan

    monkeypatch.setattr(library.archive, "reconcile", race)
    data = get(c, q={"refs": [ref["id"]]})
    assert checks == [1]
    assert [p["number"] for p in data["photos"]] == ["MOVED-1"]
    assert len(_dump(ctx)["still_embeddings"]) == 5
