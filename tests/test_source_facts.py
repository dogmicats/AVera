import httpx
import pytest

from server.providers.base import upsert_catalog_item, upsert_catalog_source
from server.providers.emby_jellyfin import EmbyJellyfinProvider
from server.providers.source_facts import source_record
from test_file_facts import browse, library
from test_subscription_inventory import api


def source(client, key="TEST-872"):
    res = client.get("/api/v1/catalog/items/" + key)
    assert res.status_code == 200
    return res.json()["sources"][0]


def setup_link(client, ctx, root, *, direct=True):
    root.mkdir(exist_ok=True)
    f = root / "TEST-872.strm"
    link = "https://media.invalid/TEST-872.mp4?signature=temporary"
    f.write_text(link, encoding="utf8")
    assert client.post("/api/v1/libraries", json=dict(library_key="links", name="Links", provider="local",
                                                     root_path=str(root))).is_success
    with ctx.db.catalog_db() as c:
        mid = upsert_catalog_item(c, canonical_key="TEST-872", title="测试影片")
        sid = upsert_catalog_source(c, item_id=mid, provider="strm", library_key="links",
                                    file_path=f.as_posix(), external_id=f.as_posix(), is_strm=True, stream_ref=link,
                                    file_size=0, media_info={"strm_zero_probe": True},
                                    original_facts=source_record("directory", "account", "original", "rev-3",
                                                                 {"bytes": 8 * 1024**3}, original_stream=direct))
    return sid, f


def test_reference_needs_real_playback_and_same_session(api, tmp_path):
    client, ctx = api
    sid, f = setup_link(client, ctx, tmp_path / "refs")
    row = source(client)
    assert row["file_fact"]["bytes"] == 8 * 1024**3
    assert not row["duration_sec"] and "_original" not in row["media_info"]
    assert browse(client, file_min_bytes=8 * 1024**3) and not browse(client, file_max_bytes=999)
    path = f"/api/v1/media/play/{sid}/facts"
    payload = dict(ticket=row["observation_key"], seconds=61, width=1280, height=720)
    assert not client.post(path, json=payload).json()["accepted"]
    assert client.get(row["play_direct"], follow_redirects=False).status_code == 302
    assert not source(client)["file_fact"]["seconds"]
    assert client.post(path, json=dict(payload, url="https://untrusted.invalid")).status_code == 422
    assert client.post(path, json=dict(payload, seconds=0)).status_code == 422
    assert client.post(path, json=payload).json()["accepted"]
    assert not client.post(path, json=payload).json()["accepted"]
    result = source(client)["file_fact"]
    assert result["seconds"] == 61 and result["resolution"] == "1280×720" and "seconds" in result["played_fields"]
    assert browse(client, file_min_seconds=60, file_min_bytes=10000)
    f.write_text("https://media.invalid/TEST-872.mp4?signature=new")
    client.get(row["play_direct"], follow_redirects=False)
    assert not client.post(path, json=payload).json()["accepted"]
    assert not source(client)["file_fact"]["seconds"]


def test_no_original_stream_no_report_and_root_change(api, tmp_path):
    client, ctx = api
    setup_link(client, ctx, tmp_path / "refs", direct=False)
    assert "observation_key" not in source(client)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET is_online=0")
    assert source(client)["file_fact"]["bytes"] == 8 * 1024**3
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE libraries SET root_path='/different/path'")
    assert not source(client)["file_fact"]["bytes"]


@pytest.mark.parametrize("name", ["emby", "jellyfin"])
def test_exact_directory_version_never_queries_a_video(api, name):
    client, ctx = api
    calls = []
    original = dict(Id="orig", Path="/film/TEST-872.mp4", ETag="rev1", Size=8458785721, RunTimeTicks=54000000000,
                    MediaStreams=[dict(Type="Video", Width=1920, Height=1080, Codec="HEVC")])
    sibling = dict(original, Id="other", Path="/film/TEST-872-B.mp4", Size=1066, RunTimeTicks=100000000)
    def answer(req):
        calls.append(req.url.path)
        if req.url.path == "/Users":
            return httpx.Response(200, json=[{"Id": "u1", "Name": "owner"}])
        assert req.url.path == "/Users/u1/Items"
        return httpx.Response(200, json={"TotalRecordCount": 1, "Items": [
            dict(Id="item-1", Name="TEST-872", Path=original["Path"], RunTimeTicks=999999999,
                 MediaSources=[sibling, original])]})
    with ctx.db.catalog_db() as c:
        library(c, "media")
        c.execute("UPDATE libraries SET provider=? WHERE library_key='media'", (name,))
    provider = EmbyJellyfinProvider(ctx.db, ctx.proxy_router, ctx.path_mapper, transport=httpx.MockTransport(answer))
    def sync():
        provider.sync_library(library_key="media", base_url="https://media.invalid", api_key="sample",
                              username="owner", provider_name=name, import_user_state=False)
    sync()
    with ctx.db.catalog_db() as conn:
        key = conn.execute("SELECT canonical_key FROM catalog_items").fetchone()[0]
    row = source(client, key)
    facts = row["file_fact"]
    assert facts["seconds"] == 5400 and facts["bytes"] == original["Size"]
    assert facts["codec"] == "hevc" and "observation_key" not in row
    assert browse(client, file_min_seconds=5000, file_min_bytes=8000000000)
    assert not browse(client, file_max_seconds=100)
    assert calls == ["/Users", "/Users/u1/Items"]
    original["Size"] += 100
    sync()
    facts = source(client, key)["file_fact"]
    assert facts["conflict"] and facts["bytes"] is None
    original.update(ETag="rev2", Size=3333)
    sync()
    assert source(client, key)["file_fact"]["bytes"] == 3333
    sibling["Path"] = original["Path"]
    sync()
    assert source(client, key)["file_fact"]["seconds"] is None


def test_nfo_needs_explicit_file_and_revision(api, tmp_path):
    client, ctx = api
    folder = tmp_path / "collection"
    folder.mkdir()
    link = "https://media.invalid/feature.mkv"
    for k in ("TEST-872", "TEST-873"):
        (folder / (k + ".strm")).write_text(link, encoding="utf8")
        target = link if k == "TEST-872" else "https://media.invalid/other.mkv"
        (folder / (k + ".nfo")).write_text(
            f"<movie><num>{k}</num><title>Demo</title><runtime>100</runtime><filenameandpath>{target}</filenameandpath>"
            "<fileinfo><fileid>demo</fileid><revision>r1</revision><size>678910</size>"
            "<streamdetails><video><durationinseconds>49</durationinseconds><codec>h264</codec>"
            "</video></streamdetails></fileinfo></movie>", encoding="utf8")
    assert client.post("/api/v1/libraries", json=dict(library_key="refs", name="Refs", provider="local",
                                                      root_path=str(folder))).is_success
    assert client.post("/api/v1/libraries/refs/scan").is_success
    a, b = (source(client, name)["file_fact"] for name in ("TEST-872", "TEST-873"))
    assert (a["bytes"], a["seconds"], a["origin"]) == (678910, 49, "sidecar")
    assert b["bytes"] is None and b["seconds"] is None


def test_rebind_is_scoped_to_authoritative_revision(api, tmp_path):
    client, ctx = api
    sid, f = setup_link(client, ctx, tmp_path / "refs")
    old = source(client)
    payload = dict(ticket=old["observation_key"], seconds=81, width=720, height=576)
    path = f"/api/v1/media/play/{sid}/facts"
    assert client.get(old["play_direct"], follow_redirects=False).status_code == 302
    assert client.post(path, json=payload).json()["accepted"]
    with ctx.db.catalog_db() as c:
        row = c.execute("SELECT * FROM catalog_sources WHERE id=?", (sid,)).fetchone()
    def resync(link, acct="account", rev="rev-3"):
        f.write_text(link)
        with ctx.db.catalog_db() as c:
            assert sid == upsert_catalog_source(
                c, item_id=row["item_id"], provider="strm", library_key="links", file_path=row["file_path"],
                external_id=row["external_id"], is_strm=True, stream_ref=link, media_info={"strm_zero_probe": True},
                original_facts=source_record("directory", acct, "original", rev, {"bytes": 8 * 1024**3},
                                             original_stream=True))
    resync(row["stream_ref"] + "2")
    assert source(client)["file_fact"]["seconds"] == 81
    client.get(source(client)["play_direct"], follow_redirects=False)
    resync(row["stream_ref"] + "3", rev="rev-4")
    assert not source(client)["file_fact"]["seconds"]
    assert not client.post(path, json=payload).json()["accepted"]
    resync(row["stream_ref"], acct="changed")
    assert source(client)["observation_key"] != payload["ticket"]
