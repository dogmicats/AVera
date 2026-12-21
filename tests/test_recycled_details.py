"""Synthetic media only. Recycle and disconnected sources are different states."""
from test_item_source_remove import _make_client, _seed_versions, _admin_headers

ROOT = "/api/v1/quality"


def setup(tmp_path):
    c = _make_client(tmp_path)
    c.headers.update(_admin_headers(c))
    sample = _seed_versions(c, tmp_path)
    return c, sample


def versions(c, sample):
    iid = sample["item_id"]
    data = c.get(f"/api/user/item/{iid}").json()
    ids = sorted(row["id"] for row in data["files"])
    streams = c.get(f"/api/user/streams/nas.local/{iid}").json()
    assert ids == sorted(row["file_id"] for row in streams["items"])
    assert ids == sorted(row["file_id"] for row in c.get("/api/v1/streams/SSIS-406").json()["items"])
    v1 = c.get("/api/v1/catalog/items/SSIS-406").json()
    assert ids == sorted(row["id"] for row in v1["sources"])
    assert len(ids) == data["source_count"]
    return ids


def recycle(c, seed):
    result = c.post(ROOT+"/recycle", json={"source_id":seed["lo_sid"], "confirmed":True})
    assert result.status_code == 200 and result.json()["ok"]
    return result.json()["recycle_id"]


def test_clean_rescan_restore_and_purge(tmp_path):
    c, s = setup(tmp_path)
    both = sorted([s["hi_sid"], s["lo_sid"]])
    assert versions(c, s) == both
    rid = recycle(c, s)
    assert versions(c, s) == [s["hi_sid"]]
    assert not s["lo_path"].exists()
    assert c.post(f"{ROOT}/recycle-bin/{rid}/restore").json()["ok"]
    assert versions(c, s) == both
    rid = recycle(c, s)
    assert c.delete(f"{ROOT}/recycle-bin/{rid}").json()["purged"] == 1
    assert versions(c, s) == [s["hi_sid"]]
    assert s["hi_path"].read_bytes() == b"H"*4000
    with s["ctx"].db.catalog_db() as db:
        assert not db.execute("SELECT 1 FROM catalog_sources WHERE id=?", (s["lo_sid"],)).fetchone()


def test_rescan_keeps_recycle_receipt_hidden(tmp_path):
    from server.providers.local_dir import LocalDirProvider
    c,s = setup(tmp_path)
    recycle(c,s)
    LocalDirProvider(s["ctx"].db).scan_library(s["library_key"],s["hi_path"].parent)
    assert s["lo_sid"] not in versions(c,s)


def test_real_offline_and_reused_paths_are_not_purged(tmp_path):
    c,s = setup(tmp_path)
    with s["ctx"].db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (s["hi_sid"],))
    rid = recycle(c,s)
    assert versions(c,s)==[s["hi_sid"]]
    s["lo_path"].write_bytes(b"new version")
    assert c.post(f"{ROOT}/recycle-bin/{rid}/restore").status_code==409
    assert s["lo_path"].read_bytes()==b"new version"
    with s["ctx"].db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET is_online=1 WHERE id=?", (s["lo_sid"],))
    assert len(versions(c,s))==2
    assert c.delete(f"{ROOT}/recycle-bin/{rid}").json()["ok"]
    assert len(versions(c,s))==2
    assert s["lo_path"].read_bytes()==b"new version"


def test_receipt_with_another_source_id_cannot_hide_offline_record(tmp_path):
    c,s = setup(tmp_path)
    rid = recycle(c,s)
    with s["ctx"].db.catalog_db() as db:
        db.execute("UPDATE recycle_bin_records SET recycled_path=replace(recycled_path,?,?) WHERE id=?",
                   (f"_{s['lo_sid']}_", "_99999_", rid))
    assert len(versions(c,s)) == 2
    assert c.post(f"{ROOT}/recycle-bin/{rid}/restore").status_code==404
    assert not s["lo_path"].exists()


def test_restored_record_is_history_not_an_action_or_an_actual_file(tmp_path):
    c, s = setup(tmp_path)
    rid = recycle(c, s)
    assert c.get(ROOT+"/recycle-bin").json()["total"] == 1
    assert c.post(f"{ROOT}/recycle-bin/{rid}/restore").json()["ok"]
    assert c.get(ROOT+"/recycle-bin").json() == {"items": [], "total": 0}
    assert c.post(f"{ROOT}/recycle-bin/{rid}/restore").json()["already_restored"]
    assert c.delete(f"{ROOT}/recycle-bin/{rid}").json()["freed_bytes"] == 0
    assert s["lo_path"].read_bytes() == b"L" * 2000


def test_missing_or_replaced_bin_file_is_not_reclaimed_or_restored(tmp_path):
    from pathlib import Path
    c, s = setup(tmp_path)
    rid = recycle(c, s)
    item = c.get(ROOT+"/recycle-bin").json()["items"][0]
    stored = Path(item["recycled_path"])
    moved = stored.rename(tmp_path/"saved-away")
    result = c.delete(f"{ROOT}/recycle-bin/{rid}").json()
    assert not result["ok"] and result["purged"] == 0 and result["freed_bytes"] == 0
    assert c.get(ROOT+"/recycle-bin").json()["total"] == 1
    stored.write_bytes(b"N" * 2000)
    assert c.post(f"{ROOT}/recycle-bin/{rid}/restore").status_code == 409
    result = c.delete(f"{ROOT}/recycle-bin/{rid}").json()
    assert not result["ok"] and result["purged"] == 0 and result["freed_bytes"] == 0
    assert stored.read_bytes() == b"N" * 2000 and moved.read_bytes() == b"L" * 2000
    assert versions(c, s) == [s["hi_sid"]]


def test_grant_revoked_and_invalid_recycle_path_protect_every_file(tmp_path):
    from pathlib import Path
    c, s = setup(tmp_path)
    rid = recycle(c, s)
    item = c.get(ROOT+"/recycle-bin").json()["items"][0]
    stored = Path(item["recycled_path"])
    with s["ctx"].db.catalog_db() as db:
        db.execute("UPDATE libraries SET read_only=1")
    assert c.post(f"{ROOT}/recycle-bin/{rid}/restore").json()["read_only_blocked"]
    assert c.delete(f"{ROOT}/recycle-bin/{rid}").json()["read_only_blocked"]
    assert stored.is_file() and not s['lo_path'].exists()
    with s["ctx"].db.catalog_db() as db:
        db.execute("UPDATE libraries SET read_only=0")
        db.execute("UPDATE recycle_bin_records SET recycled_path=? WHERE id=?", (str(s['hi_path']), rid))
    assert c.post(f"{ROOT}/recycle-bin/{rid}/restore").status_code == 409
    assert not c.delete(f"{ROOT}/recycle-bin/{rid}").json()["ok"]
    assert stored.is_file() and s["hi_path"].read_bytes() == b"H"*4000
    assert len(versions(c, s)) == 2


def test_duplicate_click_and_real_offline_do_not_create_fake_receipts(tmp_path):
    c, s = setup(tmp_path)
    request = {"source_id":s["lo_sid"],"confirmed":True}
    with s["ctx"].db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (s["lo_sid"],))
    assert c.post(ROOT+"/recycle", json=request).status_code in (400,409)
    assert c.get(ROOT+"/recycle-bin").json()["total"] == 0
    with s["ctx"].db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET is_online=1 WHERE id=?", (s["lo_sid"],))
    recycle(c,s)
    assert c.post(ROOT+"/recycle", json=request).status_code in (400,409)
    assert c.get(ROOT+"/recycle-bin").json()["total"] == 1


def test_viewer_cannot_learn_unfiltered_wash_paths(tmp_path):
    from test_source_clues import viewer
    c, s = setup(tmp_path)
    who = viewer(c)
    assert c.get(ROOT+"/redundant",headers=who).status_code == 403
    assert c.get(ROOT+"/recycle-bin",headers=who).status_code == 403
    assert c.post(ROOT+"/recycle",headers=who,json={"source_id":s["lo_sid"],"confirmed":True}).status_code == 403
    assert s["lo_path"].exists()
