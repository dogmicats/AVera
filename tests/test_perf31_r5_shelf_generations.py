"""A bookcase contains artwork for every visible tag. Never keep obsolete generations."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from server.ai import plot_read
from test_perf31_catalog import api, seed


def _rename(ctx, label):
    with ctx.db.user_db() as db:
        db.execute("DELETE FROM media_plot_tags")
        db.executemany("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES(?,?,'now')",
                       [("PF-000", label), ("PF-011", "Other")])


def test_current_shelf_only_across_edits_authorization_and_groups(api):
    client, ctx = api
    seed(ctx)
    service = ctx.subtitles
    shelves = service._plot_tags_summary_caches
    for i in range(8):
        label = f"Label-{i}"
        _rename(ctx, label)
        page = client.get("/api/user/plot-tags?include_candidates=1").raise_for_status().json()
        assert {row["name"] for row in page["items"]} == {label, "Other"}
        assert len(shelves) == 1
        current = service._plot_tags_summary_cache

        def read(**options):
            response = service.list_plot_tags_summary(user_id=1, include_candidates=True, **options)
            return {row["tag"] for row in response["items"]}

        assert read(allowed_library_keys={"a"}) == {label}
        assert read(group_canonical_keys={"PF-011"}) == {"Other"}
        assert read(allowed_library_keys=set()) == set()
        assert read(group_canonical_keys=set()) == set()
        assert read() == {label, "Other"}
        assert service._plot_tags_summary_cache is current
        assert len(shelves) == 5


def test_shelf_does_not_publish_an_inflight_read_after_edit(api, monkeypatch):
    _, ctx = api
    seed(ctx)
    _rename(ctx, "First")
    service = ctx.subtitles
    started, release = Event(), Event()
    samples = plot_read.shelf_samples

    def paused(*args):
        yield from samples(*args)
        started.set()
        assert release.wait(10)

    monkeypatch.setattr(plot_read, "shelf_samples", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        old = pool.submit(service.list_plot_tags_summary, user_id=1, include_candidates=True)
        try:
            assert started.wait(10)
            _rename(ctx, "Second")
        finally:
            release.set()
        assert {row["tag"] for row in old.result()["items"]} == {"First", "Other"}
    assert not service._plot_tags_summary_caches and service._plot_tags_summary_cache is None
    fresh = service.list_plot_tags_summary(user_id=1, include_candidates=True)
    assert {row["tag"] for row in fresh["items"]} == {"Second", "Other"}
    assert len(service._plot_tags_summary_caches) == 1
