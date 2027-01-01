"""No private media or real NAS is needed to exercise the visual read paths."""
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import Event

from server.ai.gallery import library, match
from test_gallery_explorer import _review_batch, get, sample
from test_source_clues import viewer
from test_subscription_inventory import api

FACETS = "/api/v1/filter/facets"


def test_filter_sections_match_legacy_and_skip_unrelated_work(api, monkeypatch):
    client, ctx = api
    sample(ctx, "SCOPE-1", ["office"], [["glasses", "short-hair"]])
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES('SCOPE-1','test','t')")

    def forbidden(*args, **kwargs):
        raise AssertionError("unrequested work")

    monkeypatch.setattr(ctx.query_builder, "_catalog_snapshot", forbidden)
    full = client.get(FACETS).json()
    visual = client.get(FACETS, params={"section": "visual"}).json()
    assert visual == {"ok": True, "visual": full["visual"], "counts": {"has_visual": 1}}
    monkeypatch.setattr(ctx.query_builder, "_visual_candidates", forbidden)
    counts = client.get(FACETS, params={"section": "counts"}).json()
    assert set(counts) == {"ok", "counts"}
    assert "has_visual" not in counts["counts"]
    assert {**visual["counts"], **counts["counts"]} == full["counts"]
    plot = client.get(FACETS, params={"section": "plot"}).json()
    assert plot == {"ok": True, "plot_tags": [{"name": "test", "count": 1}]}
    assert full["plot_tags"] == plot["plot_tags"]
    assert client.get(FACETS, params={"section": "unrecognized"}).status_code == 422


def test_filter_one_witness_per_term_only_for_visible_works(api, monkeypatch):
    _, ctx = api
    _, first = sample(ctx, "WORK-A", ["office"], [["glasses", "short-hair"]])
    _, second = sample(ctx, "WORK-B", ["office"], [["glasses", "short-hair"]], i=1, key="WORK-A")
    sample(ctx, "HIDDEN", ["hotel"], [["suit"]], group="other")
    real = library.StillChecks.valid
    checked = []

    def track(self, proof):
        checked.append(proof[0])
        return real(self, proof)

    monkeypatch.setattr(library.StillChecks, "valid", track)

    def read():
        checked.clear()
        return ctx.query_builder.filter_facets(user_id=1, allowed_library_keys={"studio"}, section="visual")

    initial = read()
    assert len(checked) == 1 and initial["counts"]["has_visual"] == 1
    assert all(tag["count"] == 1 for group in initial["visual"].values() for tag in group)
    original = {str(path): path.read_bytes() for path in (first, second)}
    Path(checked[0]).write_bytes(b"stale")
    assert read() == initial and set(checked) == set(original)
    first.write_bytes(b"stale")
    second.write_bytes(b"stale")
    assert read()["counts"]["has_visual"] == 0
    first.write_bytes(original[str(first)])
    assert read() == initial


def test_simultaneous_checks_share_only_the_inflight_read(api, monkeypatch):
    _, ctx = api
    sample(ctx, "READ-1", ["office"], [["glasses"]])
    builder = ctx.query_builder
    real = library.StillChecks.valid
    entered, waiting, release = Event(), Event(), Event()
    calls = []

    def block(self, proof):
        calls.append(1)
        entered.set()
        assert release.wait(10)
        return real(self, proof)

    class Watch(Future):
        def result(self, timeout=None):
            waiting.set()
            return super().result(timeout)

    monkeypatch.setattr("concurrent.futures.Future", Watch)
    monkeypatch.setattr(library.StillChecks, "valid", block)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(builder._visual_term_index)
        try:
            assert entered.wait(10)
            second = pool.submit(builder._visual_term_index)
            assert waiting.wait(10)
        finally:
            release.set()
        assert first.result() == second.result()
    assert len(calls) == 1
    builder._visual_term_index()
    assert len(calls) == 2


def test_access_revoked_during_facets_omits_private_results(api, monkeypatch):
    client, ctx = api
    sample(ctx, "SCOPE-1", ["office"], [["glasses"]])
    headers = viewer(client)
    original = library.StillChecks.valid

    def revoke(self, proof):
        result = original(self, proof)
        with ctx.db.user_db() as db:
            db.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
        return result

    monkeypatch.setattr(library.StillChecks, "valid", revoke)
    stale = client.get(FACETS, params={"section": "visual"}, headers=headers)
    assert stale.status_code == 409 and "office" not in stale.text
    fresh = client.get(FACETS, params={"section": "visual"}, headers=headers)
    assert fresh.json()["counts"]["has_visual"] == 0


def test_gallery_metadata_only_bump_reuses_index_but_advances_revision(api, monkeypatch):
    client, ctx = api
    iid, _ = sample(ctx, "IDENTITY", ["office"], [["glasses"]])
    original = get(client)
    calls = []
    hits = library.hits

    def track(*args, **kwargs):
        calls.append(1)
        return hits(*args, **kwargs)

    monkeypatch.setattr(library, "hits", track)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET updated_at='changed' WHERE id=?", (iid,))
    same = get(client)
    assert not calls and same["revision"] != original["revision"]
    assert same["sections"] == original["sections"]
    sample(ctx, "NEW", ["hotel"], [["suit"]], i=2)
    assert get(client)["coverage"]["works"] == 2
    assert len(calls) == 1


def test_aggregate_keeps_subjects_and_work_counts_separate():
    first = match.Observation.checked(["office"], [["glasses"], ["suit"]])
    second = match.Observation.checked(["office"], [["glasses", "suit"]])
    hits = [match.Hit("a", 1, first), match.Hit("b", 1, first),
            match.Hit("c", 2, second), match.Hit("d", 1, first)]
    singles, pairs = match.aggregate(hits, match.Query())
    assert singles["glasses"] == singles["suit"] == {1, 2}
    assert pairs["glasses", "suit"] == {2}
    extra, pairs = match.aggregate(hits, match.Query.all_of("glasses"))
    assert extra["suit"] == {2} and not pairs


def test_review_fast_path_is_for_counts_only_and_rechecks_inode_changes(api, monkeypatch):
    import os
    client, ctx = api
    path, = _review_batch(ctx, monkeypatch, 1)
    exact = library._sha
    opened = []

    def tracked(p, stamp):
        opened.append(p)
        return exact(p, stamp)

    monkeypatch.setattr(library, "_sha", tracked)

    def count():
        return client.get(FACETS, params={"section": "visual"}).json()["counts"]["has_visual"]

    assert count() == 1 and not opened
    assert len(client.get("/api/user/browse", params={"visual_terms": "glasses"}).json()["items"]) == 1
    assert opened == [path]

    # Simulate POSIX ctime advancing after the review even on Windows. Preserve
    # both the original mtime and length. Replacements must be rejected immediately.
    raw = path.read_bytes()
    old = path.stat()
    version = ctx.db.version("still_attrs")
    original = library._stamp
    generation = [int(library.time.time() * 1_000_000_000)]

    def changed(info):
        return (*original(info)[:4], generation[0])

    monkeypatch.setattr(library, "_stamp", changed)
    path.write_bytes(b"!" * len(raw))
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert count() == 0 and len(opened) == 2
    generation[0] += 1
    path.write_bytes(raw)
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert count() == 1 and len(opened) == 3
    assert ctx.db.version("still_attrs") == version


def test_changing_one_gallery_picture_rebuilds_only_that_work(api, monkeypatch):
    from test_gallery_explorer import has
    client, ctx = api
    sample(ctx, "KEEP", ["office"], [["glasses"]])
    sample(ctx, "EDIT", ["office"], [["glasses"]], i=1)
    assert get(client, q=has("office"))["total"] == 2
    examined = []
    original = library.hits

    def trace(photos, *args, **kwargs):
        examined.extend(p.key for p in photos.values())
        return original(photos, *args, **kwargs)

    monkeypatch.setattr(library, "hits", trace)
    with ctx.db.user_db() as db:
        db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.gallery_v1.labels[0]','hotel') "
                   "WHERE canonical_key='EDIT'")
    assert get(client, q=has("office"))["total"] == 1
    assert get(client, q=has("hotel"))["total"] == 1
    assert examined == ["EDIT"]
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET extrafanart_json='[]' WHERE canonical_key='KEEP'")
    assert get(client, q=has("office"))["total"] == 0
    assert get(client, q=has("hotel"))["total"] == 1
    assert examined == ["EDIT"]
