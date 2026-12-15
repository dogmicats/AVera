"""Quick-add and migration share a location policy independent of media type."""
from test_subscription_inventory import api


def test_cloud_hint_does_not_depend_on_how_a_folder_was_selected(api, tmp_path):
    client, ctx = api
    endpoint = "/api/v1/libraries"
    remote = tmp_path / "mirror"
    child = remote / "films"
    child.mkdir(parents=True)
    other = tmp_path / "mirrored"
    other.mkdir()
    named = tmp_path / "CloudDrive2"
    named.mkdir()

    def add(name, root, **kwargs):
        resp = client.post(endpoint, json=dict(
            library_key=name, name=name, root_path=str(root), provider="local",
            initial_scan=True, read_only=True, **kwargs,
        ))
        assert resp.is_success
        return resp.json()

    assert not add("remote", remote, is_cloud_mount=True)["initial_scan_started"]
    tree = client.get(endpoint + "/browse-mounts", params={"path": str(remote)})
    assert tree.is_success
    entries = [e for e in tree.json()["entries"] if e["name"] == "films"]
    assert len(entries) == 1 and entries[0]["is_cloud_hint"]
    # A user pasting the same path must get the same default as a tree click.
    for key, folder in [("nested", child), ("by-name", named)]:
        result = add(key, folder)
        assert result["is_cloud_mount"] is True and result["initial_scan_started"] is False
    assert not add("other", other)["is_cloud_mount"]
    assert not add("physical", named, is_cloud_mount=False)["is_cloud_mount"]
    checked = ctx.ingest_pipeline.run_incremental_local_scans(force=True, start_async=False)
    scanned = {item["library_key"] for item in checked["details"]}
    assert not (scanned & {"remote", "nested", "by-name"})
    assert {"other", "physical"} <= scanned


def test_explicit_local_override_survives_detail_and_stops_polling_when_changed(api, tmp_path):
    client, ctx = api
    media = tmp_path / "CloudDrive2-backup"
    media.mkdir()
    (media / "STUDY-371.strm").write_text("https://video.invalid/local.mp4", encoding="utf8")
    endpoint = "/api/v1/libraries"
    created = client.post(endpoint, json=dict(
        library_key="archive", name="CloudDrive2 backup", root_path=str(media), provider="local",
        is_cloud_mount=False, read_only=True,
    ))
    assert created.is_success
    tick = ctx.ingest_pipeline.run_incremental_local_scans
    assert tick(force=True, start_async=False)["libraries_scanned"] == 1
    with ctx.db.catalog_db() as db:
        key = db.execute("SELECT canonical_key FROM catalog_items WHERE number='STUDY-371'").fetchone()[0]

    def details():
        return client.get(f"/api/v1/catalog/items/{key}").json()["sources"][0]

    before = details()
    assert before["is_strm"] and not before["is_cloud_mount"]
    assert client.put(endpoint + "/archive", json={"is_cloud_mount": True}).is_success
    assert tick(force=True, start_async=False)["libraries_scanned"] == 0
    after = details()
    assert after["id"] == before["id"] and after["is_cloud_mount"]
