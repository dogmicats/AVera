from server.providers.local_dir import LocalDirProvider, _runtime_seconds
from test_subscription_inventory import api


def test_runtime_scan_retains_ids(api, tmp_path):
    c, ctx = api
    folder = tmp_path / "lab"
    folder.mkdir()
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
                   "VALUES('lab','lab','local',?,'then','then')", (str(folder),))
    values = ["90", "90.0", "01:30:00", "1h 30min", "1x30", "5400"]
    for n in range(101, 101 + len(values)):
        (folder / f"LAB-{n}.strm").write_text(f"https://fixture.invalid/{n}.mp4", encoding="utf8")

    def scan(durations):
        for n, val in enumerate(durations, 101):
            (folder / f"LAB-{n}.nfo").write_text(
                f"<movie><title>电影{n}</title><num>LAB-{n}</num><runtime>{val}</runtime></movie>", encoding="utf8")
        LocalDirProvider(ctx.db).scan_library("lab", folder)
        with ctx.db.catalog_db() as db:
            rows = db.execute("SELECT i.id,s.id,i.canonical_key,i.runtime_sec,s.duration_sec FROM catalog_items i "
                              "JOIN catalog_sources s ON s.item_id=i.id ORDER BY i.canonical_key").fetchall()
        assert len(rows) == len(values)
        for row, val in zip(rows, durations):
            seconds = 0 if val == "1x30" else 5400
            assert row[3] == row[4] == seconds
            assert c.get("/api/v1/catalog/items/" + row[2]).json()["runtime_sec"] == seconds
        return [tuple(r[:3]) for r in rows]

    assert scan(values) == scan(["90"] * len(values))
    for bad in ["01:99:00", "1h 66min", "-90", "90/120", "90 minutes 2026", "9" * 5000]:
        assert _runtime_seconds(bad) == 0
    assert _runtime_seconds("90.5") == 5430
