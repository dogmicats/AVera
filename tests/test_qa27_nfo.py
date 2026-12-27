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
    values += ["5400s", "5400 秒", "5400 seconds", "90分", "９０", "120min.", "90.0 minutes",
               "1 hr 30 min", "1h30m5s", "９０ 秒"]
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
            seconds = {"1x30": 0, "120min.": 7200, "1h30m5s": 5405, "９０ 秒": 90}.get(val, 5400)
            assert row[3] == row[4] == seconds
            assert c.get("/api/v1/catalog/items/" + row[2]).json()["runtime_sec"] == seconds
        return [tuple(r[:3]) for r in rows]

    assert scan(values) == scan(["90"] * len(values))
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET runtime_sec=5611,locked_fields_json='[\"runtime\"]' "
                   "WHERE canonical_key='LAB-101'")
    (folder / "LAB-101.nfo").write_text("<movie><num>LAB-101</num><runtime>120min.</runtime></movie>", encoding="utf8")
    LocalDirProvider(ctx.db).scan_library("lab", folder)
    assert c.get("/api/v1/catalog/items/LAB-101").json()["runtime_sec"] == 5611
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT s.duration_sec FROM catalog_sources s JOIN catalog_items i ON s.item_id=i.id "
                          "WHERE i.canonical_key='LAB-101'").fetchone()[0] == 7200
    for bad in ["1h30m60s", "1h5", "90 min 2 discs", "01:99:00", "1h 66min", "-90", "90/120", "90 minutes 2026", "9" * 5000]:
        assert _runtime_seconds(bad) == 0
    assert _runtime_seconds("90.5") == 5430
