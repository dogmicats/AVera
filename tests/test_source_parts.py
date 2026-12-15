"""Exercise visible segment groups through each playback surface."""
from server.domains.playback_history import sources_for
from server.domains.source_parts import part_fields
from test_subscription_inventory import _catalog, _source, api


def _group(*paths):
    return part_fields([dict(id=i, file_path=p, library_key="alpha") for i, p in enumerate(paths, 1)])


def test_legacy_tails_and_conservative_fallback():
    for names in [
        ("X-12.mp4", "X-13.mp4"), ("DEMO-012-1.mp4",),
        ("DEMO-012.mp4", "DEMO-012-2.mp4"),
        ("A-123-C.mp4", "A-123-U.mp4"), ("A-123-CD1.mp4", "A-123-cd01.mkv"),
        ("A-123-CD1-C.mp4", "A-123-CD2-UC.mp4"),
        ("DEMO-111.mp4", "DEMO-111 (1).mp4", "DEMO-111 (2).mp4"),
        ("left/A-123-1.mp4", "right/A-123-2.mp4"),
        ("A-123-CD1 夏天.mp4", "A-123-CD2 秋天.mp4"),
        ("A-123-cd0.mp4", "A-123-CD2.mp4"),
    ]:
        assert not _group(*names)
    for a, b in [
        ("A-123-CD1 夏天", "A-123-CD2 夏天"),
        ("DEMO-923-A 夜归", "DEMO-923-B 夜归"),
        ("DEMO-923-A", "DEMO-923-B"),
        ("upper/title-cd01", "slightly different/title-CD2"),
        ("A-123 Part1", "A-123 part 2"),
        ("A-123-pt1", "A-123-pt2"),
        ("A-123.Disc01", "a-123.disc02"),
        ("A-123-CD1-C", "A-123-CD2-C"),
        (r"X:\DEMO-923-C-1", r"X:\DEMO-923-C-2"),
    ]:
        result = _group(a+".mp4", b+".mkv")
        assert [s["part_number"] for s in result.values()] == [1, 2]
    mixed = _group("A-123.mp4", "A-123-U-3.mp4", "A-123-U-1.mp4", "A-123-C-1.mp4", "A-123-C-2.mp4")
    assert mixed[1] == {"source_title": "版本 1"}
    assert mixed[2]["source_title"] == "第 1 组 · 第 3 段"
    assert mixed[4]["source_title"] == "第 2 组 · 第 1 段"


def test_details_streams_annotations_and_progress_keep_their_file_identity(api):
    client, ctx = api
    ck = "DEMO-133"
    mid = _catalog(ctx, ck)
    b = _source(ctx, mid, ck+"-C-2")
    whole = _source(ctx, mid, ck+"-4K")
    a = _source(ctx, mid, ck+"-C-1")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET file_size=100 WHERE id=?", (b,))
        conn.execute("UPDATE catalog_sources SET file_size=80 WHERE id=?", (whole,))
    for sid, sec in [(a, 13), (b, 47)]:
        assert client.post("/api/user/history", json=dict(
            metadata_id=mid, file_key=f"f{sid}", position=sec, duration=99, client_ts=sec,
        )).is_success
    details = client.get(f"/api/user/item/{mid}").json()
    assert details["parts_resolved"] is True
    assert details["resume_label"] == "第 2 段" and details["resume_file_key"] == f"f{b}"
    assert {r["file_key"]: (r["position"], r["label"]) for r in details["resume_versions"]} == {
        f"f{a}": (13, "第 1 段"), f"f{b}": (47, "第 2 段"),
    }
    for items, field in [
        (details["files"], "id"),
        (client.get(f"/api/v1/catalog/items/{ck}").json()["sources"], "id"),
        (client.get(f"/api/user/streams/local/{mid}").json()["items"], "file_id"),
        (client.get(f"/api/v1/streams/{ck}").json()["items"], "file_id"),
    ]:
        assert [(row[field], row["source_title"]) for row in items] == [
            (a, "第 1 段"), (b, "第 2 段"), (whole, "版本 1"),
        ]
    assert ctx.media_exp._item_sources_map(ck, None)[f"f{b}"]["label"] == "第 2 段"
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (a,))
    assert ctx.media_exp.list_streams(ck)["items"][0]["file_id"] == b


def test_do_not_leak_other_libraries_or_group_different_works(api):
    _, ctx = api
    ck = "DEMO-208"
    mid = _catalog(ctx, ck)
    a = _source(ctx, mid, "DEMO-208-cd1", library="alpha")
    b = _source(ctx, mid, "DEMO-208-cd2", library="beta")
    _source(ctx, _catalog(ctx, "OTHER-104"), "else/DEMO-208-cd2", library="alpha")
    # New clients must not re-group different libraries by matching the names.
    assert ctx.media_exp.list_streams(ck)["parts_resolved"] is True
    for allowed in (None, {"alpha"}):
        result = sources_for(ctx.db, [ck, "OTHER-104"], allowed)
        assert result[ck][f"f{a}"]["label"] == "版本 1"
        assert (f"f{b}" in result[ck]) == (allowed is None)
        streams = ctx.media_exp.list_streams(ck, allowed_library_keys=allowed)["items"]
        assert not any("part_number" in r for r in streams)


def test_same_part_copies_do_not_renumber_with_sort_and_never_count_as_an_extra_part():
    names = [
        "SCNE-36-censored-C-2.mp4", "SCNE-36-censored-C-1.mp4",
        "SCNE-36-censored-C-1.mkv", "SCNE-36-4k.mp4",
    ]
    rows = [dict(id=i, file_path=p, library_key="alpha") for i, p in enumerate(names, 1)]
    labels = part_fields(rows)
    assert labels == part_fields(rows[::-1])
    assert labels[1] == {"part_group": 1, "part_number": 2, "part_count": 2, "source_title": "第 2 段"}
    assert [labels[i]["source_title"] for i in (2, 3, 4)] == ["第 1 段 · 第 1 份", "第 1 段 · 第 2 份", "版本 1"]
    # A viewer without the second file does not see a hint of the second copy.
    assert part_fields([rows[0], rows[2]])[3]["source_title"] == "第 1 段"
    assert part_fields([rows[1], rows[2]]) == {}
