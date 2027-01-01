"""R3: bounded reads on popular bridges and cold artwork scans."""
import threading

from server.domains import storage_usage
from server.domains.discovery import stable_facet_id
from test_subscription_inventory import api, _catalog, _source


def test_numeric_plot_links_never_page_the_shelf_and_respect_access(api, monkeypatch):
    client, ctx = api
    service = ctx.subtitles

    def unrelated(**kwargs):
        raise AssertionError("Opening one bridge rebuilt the shelf")

    monkeypatch.setattr(service, "list_plot_tags_summary", unrelated)
    for idx in range(2):
        key, label = f"S-{idx}", f"Bridge {idx}"
        item = _catalog(ctx, key)
        _source(ctx, item, key)
        with ctx.db.user_db() as conn:
            conn.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES(?,?,'now')",
                         (key, label))
        fid = stable_facet_id("plot_tag", label)
        route = f"/api/user/plot-tags/{fid}/media"
        page = client.get(route).json()
        assert page["tag"]["name"] == label and [v["canonical_key"] for v in page["items"]] == [key]
        assert client.get(route, params={"actor": "absent"}).json()["total"] == 0
        assert client.get(route, params={"group_key": "no-such-group"}).json()["items"] == []
        assert client.get(route, params={"tag_name": label}).json()["total"] == 1
        assert client.get(route, params={"tag_name": "wrong"}).json()["tag"]["name"] == label


def test_grouped_samples_keep_ties_and_scoped_reservoir_order(api):
    import hashlib
    import random
    from server.ai.plot_read import shelf_samples

    _, ctx = api
    visible = {f"K{i:04}": True for i in range(1400)}
    ambiguous = {"K0000", "K0011"}
    selected = {k: i for i, k in enumerate(visible) if i % 2}
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES(?,'Test',?)",
                         [(f"K{i:04}", f"{i%5}") for i in reversed(range(1500))])
        for subset in (visible, dict(list(visible.items())[:90])):
            rng = random.Random(hashlib.md5(b"Test").digest()[:8])
            pools, counts = [[], []], [0, 0]
            rows = conn.execute("SELECT canonical_key FROM media_plot_tags WHERE tag_name='Test' "
                                "ORDER BY created_at DESC,canonical_key")
            for key, in rows:
                if key not in subset or key in ambiguous:
                    continue
                kind = int(key not in selected)
                counts[kind] += 1
                cap = [24, 16][kind]
                if len(pools[kind]) < cap:
                    pools[kind].append(key)
                else:
                    i = rng.randint(0, counts[kind] - 1)
                    if i < cap:
                        pools[kind][i] = key
            assert list(shelf_samples(conn, subset, selected, ambiguous)) == [
                ("Test", len(subset) - 2, "4", pools[0] + pools[1])
            ]


def test_pending_recovery_reuses_text_scores_but_rotates_verified_attempts(api, monkeypatch):
    import json
    from server.ai.subtitles import SubtitlePlotService

    _, ctx = api
    service = ctx.subtitles
    keys = [f"DRAFT-{i}" for i in range(18)]
    with ctx.db.catalog_db() as conn:
        conn.executemany("INSERT INTO catalog_items(canonical_key,created_at,updated_at) VALUES(?,'now','now')",
                         [(k,) for k in keys])
        for side in ("A", "B"):
            conn.execute("INSERT INTO catalog_sources(item_id,provider,file_path,library_key,created_at,updated_at) "
                         "SELECT id,'local',canonical_key||?,'lib','now','now' FROM catalog_items", (side,))
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES(?,'Spot','now')",
                         [(k,) for k in keys])
        conn.executemany("INSERT INTO media_chapters(canonical_key,subtitle_sha256,chapters_json,status,updated_at) "
                         "VALUES(?,?,?,'ok','now')",
                         [(k, "a"*64, json.dumps([{"tags": ["Spot"]}])) for k in keys])
    scores, probes = [], []
    original = service._score_chapter_for_tag

    def counted(*args):
        scores.append(1)
        return original(*args)

    def verify(db, conn, key, uid, selected, digests):
        probes.append(key)
        return False

    monkeypatch.setattr(service, "_score_chapter_for_tag", counted)
    monkeypatch.setattr(SubtitlePlotService, "recover_chapter_track", staticmethod(verify))
    for actor in ("", "Unknown"):
        assert service.list_plot_tag_scenes("Spot", user_id=1, actor=actor)["total"] == 0
    assert len(scores) == 18 and len(set(probes)) == 16
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE media_chapters SET chapters_json='[]'")
    assert not service.list_plot_tag_scenes("Spot", user_id=1)["items"]
    assert len(probes) == 16


def test_sharded_storage_exact_counts_link_exclusions_and_edits(tmp_path, monkeypatch):
    root = tmp_path / "resources"
    root.mkdir()
    (root / "loose.jpg").write_bytes(b"loose")
    refs = set()
    for i in range(40):
        folder = root / f"{i:02}"
        (folder / "inner").mkdir(parents=True)
        (folder / "Keep.JPG").write_bytes(b"keep")
        refs.add(f"{i:02}/keep.jpg")
        (folder / "inner" / "Same.jpg").write_bytes(b"cover")
        (folder / "extra.png").write_bytes(b"123")

    original = storage_usage._resource_branch
    linked = storage_usage.linked
    monkeypatch.setattr(storage_usage, "linked", lambda p: p.name == "39" or linked(p))
    lock = threading.Lock()
    rendezvous = threading.Barrier(2, timeout=5)
    visited = []
    active = peak = 0

    def record(folder, relative, *args):
        nonlocal active, peak
        if not relative:
            return original(folder, relative, *args)
        with lock:
            visited.append(relative)
            active += 1
            peak = max(peak, active)
            first = len(visited) <= 2
        try:
            if first:
                rendezvous.wait()
            return original(folder, relative, *args)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(storage_usage, "_resource_branch", record)
    totals = storage_usage.resource_totals(root, refs, {"same"})
    assert peak == 2 and sorted(visited) == [f"{i:02}/" for i in range(40)]
    assert totals == {"ref_bytes": 39 * 9, "ref_files": 78, "cache_bytes": 39 * 3 + 5, "cache_files": 40}
    (root / "03" / "Keep.JPG").write_bytes(b"replacement")
    assert storage_usage.resource_totals(root, refs, {"same"}) == {**totals, "ref_bytes": 39 * 9 + 7}


def test_storage_artwork_overlaps_other_scans_once(api, monkeypatch):
    client, ctx = api
    service = ctx.search_stats_tier
    scan = service._scan_legacy_resources_split
    measure = service._dir_stats
    rendezvous = threading.Barrier(2, timeout=5)
    scans = []

    def start():
        scans.append(1)
        rendezvous.wait()
        return scan()

    def other(path):
        if path == service.assets_dir / "play-cache":
            rendezvous.wait()
        return measure(path)

    monkeypatch.setattr(service, "_scan_legacy_resources_split", start)
    monkeypatch.setattr(service, "_dir_stats", other)
    first = client.get("/api/v1/storage?refresh=1").json()
    assert first["blocks"] and first["blocks"] == client.get("/api/v1/storage").json()["blocks"]
    assert scans == [1]


def test_posix_scan_reorders_only_bounded_inode_batches(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(storage_usage, "os", SimpleNamespace(name="posix"))
    entries = (SimpleNamespace(inode=lambda n=n: n) for n in range(2051, 0, -1))
    assert [e.inode() for e in storage_usage._by_inode(entries)] == [*range(4, 2052), 1, 2, 3]
