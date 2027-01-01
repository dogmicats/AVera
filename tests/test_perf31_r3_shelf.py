"""Parity for the discover shelf, story list and draft spotlight in one session."""
from server.ai import plot_read, subtitles
from test_spoken_search import _chapter, _movie
from test_subscription_inventory import api


def test_work_batches_keep_each_tags_own_timestamp_and_order(api):
    _, ctx = api
    visible = {f"ck-{i:04}" for i in range(1100)}
    with ctx.db.user_db() as conn:
        conn.executemany(
            "INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES(?,?,?)",
            ((f"ck-{i:04}", tag, f"2026-02-{(i+step)%27+1:02}")
             for i in range(1200, -1, -1) for step, tag in enumerate(("A", "B", "C", ""))),
        )
        result = list(plot_read._shelf_bindings(conn, visible))
        assert [v[0] for v in result] == ["A", "B", "C"]
        for tag, latest, keys in result:
            expected = [(k, t) for k, t in conn.execute(
                "SELECT canonical_key, created_at FROM media_plot_tags WHERE tag_name=? "
                "ORDER BY created_at DESC,canonical_key", (tag,),
            ) if k in visible]
            assert keys == [k for k, _ in expected] and latest == expected[0][1]


def test_shelf_spotlight_and_story_share_choices_until_source_change(api, monkeypatch):
    client, ctx = api
    _movie(ctx, 607, "Demo")
    _chapter(ctx, 607, ["Demo"])
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES('FIND-607','Tag','now')")
    choices = []
    original = subtitles.chapter_ids

    def tracked(*args, **kwargs):
        choices.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(subtitles, "chapter_ids", tracked)
    path = "/api/v1/ai/analyzed?include_counts=1&"
    assert client.get("/api/user/plot-tags?include_candidates=1").json()["total"] == 1
    assert client.get(path + "story_only=1&limit=24").json()["story_total"] == 0
    assert client.get(path + "mood=dialogue&sort=random&seed=5").is_success
    drafts = path + "exclude_story=1"
    assert client.get(drafts).json()["total"] == 1
    assert choices == [1]
    assert ctx.subtitles.list_analyzed_films(user_id=1, allowed_library_keys=set())["total"] == 0
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO source_observations(source_id,replaced_at) SELECT id,'now' FROM catalog_sources")
    assert client.get(drafts).json()["total"] == 0
    assert client.get("/api/user/plot-tags?include_candidates=1").json()["total"] == 0
    with ctx.db.catalog_db() as conn:
        conn.execute("DELETE FROM source_observations")
    assert client.get(drafts).json()["total"] == 1
