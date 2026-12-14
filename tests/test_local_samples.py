"""A still preview is useful only if it points to the real file at that time."""
import secrets

from server.providers.base import upsert_catalog_source
from test_cloud_materials import library
from test_local_copies import sample
from test_subscription_inventory import api, _catalog, _login

ROOT = "/api/v1/discovery"


def edition(api, tmp_path, iid, data, name, *, cloud=False, link=False):
    client, ctx = api
    root = tmp_path / name
    library(client, root, name, cloud=cloud)
    path = root / ("SUN-224.strm" if link else "SUN-224.mp4")
    path.write_bytes(data)
    with ctx.db.catalog_db() as conn:
        sid = upsert_catalog_source(
            conn, item_id=iid, provider="local", library_key=name, file_path=str(path),
            file_size=len(data), is_strm=link, stream_ref="https://example.invalid/play" if link else "",
        )
    return sid, path


def test_ordered_frames_are_on_demand_and_check_file_revision_on_every_read(api, tmp_path, sample, monkeypatch):
    c, ctx = api
    iid = _catalog(ctx, "SUN-224")
    sid, path = edition(api, tmp_path, iid, sample, "disk")
    bad, _ = edition(api, tmp_path, iid, b"short", "also-local")
    calls = []
    original = ctx.media_exp._extract_frame

    def extract(src, ms, target, **kw):
        calls.append((src, ms))
        return original(src, ms, target, **kw)

    monkeypatch.setattr(ctx.media_exp, "_extract_frame", extract)
    card, = c.post(ROOT + "/tonight", json={"ids": [iid]}).json()["items"]
    assert card["preview_source_id"] == sid
    url = ROOT + f"/samples/{iid}"
    assert not c.post(url, json={"source_id": bad}).json()["ok"]
    assert not calls
    preview = c.post(url, json={"source_id": sid}).json()
    assert preview["ok"] and preview["source_id"] == sid and "00:06" in preview["label"]
    frames = preview["frames"]
    assert len(frames) == 4
    assert calls == [(path.resolve(), f["t"] * 1000) for f in frames]
    assert not str(path) in str(preview)
    params = dict(source_id=sid, verify=preview["revision"])
    assert c.post(url, json=params).json()["ok"]
    assert c.post(url, json={"source_id": sid}).json() == preview
    assert len(calls) == 4
    blobs = []
    for frame in frames:
        image = c.get(frame["url"])
        assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
        assert "no-store" in image.headers["cache-control"] and image.content.startswith(b"\xff\xd8")
        blobs.append(image.content)
    assert len(set(blobs)) == 4
    import base64
    inline = c.post(url, json={"source_id": sid, "inline": True}).json()["frames"]
    assert [base64.b64decode(f["url"].split(",", 1)[1]) for f in inline] == blobs
    link = frames[0]["url"]
    assert c.get(link.split("?")[0]).status_code == 404
    assert not c.post(ROOT + f"/samples/{iid + 1}", json=params).json()["ok"]
    viewer = dict(username="visitor", password=secrets.token_urlsafe(28), allowed_library_ids=["also-local"])
    assert c.post("/api/v1/users", json=viewer).is_success
    other = _login(c, viewer)
    assert not c.post(url, json=params, headers=other).json()["ok"]
    assert c.get(link, headers=other).status_code == 404
    path.write_bytes(b"replaced")
    assert c.get(link).status_code == 404
    assert not c.post(url, json=params).json()["ok"]
    assert len(calls) == 4


def test_samples_never_probe_a_cloud_link_or_another_cut(api, tmp_path, monkeypatch):
    c, ctx = api
    iid = _catalog(ctx, "SUN-224")
    mount, _ = edition(api, tmp_path, iid, b"a", "cloud", cloud=True)
    link, _ = edition(api, tmp_path, iid, b"b", "pointers", link=True)
    card, = c.post(ROOT + "/tonight", json={"ids": [iid]}).json()["items"]
    assert "preview_source_id" not in card
    missing, path = edition(api, tmp_path, iid, b"c", "old")
    path.unlink()
    good, _ = edition(api, tmp_path, iid, b"d", "fallback")

    def unexpected(*a, **kw):
        raise AssertionError("Do not probe another edition")

    monkeypatch.setattr("server.media.fingerprint.probe_video_meta", unexpected)
    url = ROOT + f"/samples/{iid}"
    for sid in (mount, link, missing):
        assert not c.post(url, json={"source_id": sid}).json()["ok"]
    monkeypatch.setattr("server.domains.local_samples.shutil.which", lambda *_: None)
    assert "FFmpeg" in c.post(url, json={"source_id": good}).json()["reason"]


def test_provider_replaced_during_extraction_is_not_exposed(api, tmp_path, monkeypatch):
    c, ctx = api
    iid = _catalog(ctx, "SUN-224")
    sid, path = edition(api, tmp_path, iid, b"original", "local")

    def replace(src, ms, target, **kw):
        target.write_bytes(b"temporary")
        path.write_bytes(b"new")
        return True

    monkeypatch.setattr("server.domains.local_samples.shutil.which", lambda *_: True)
    monkeypatch.setattr("server.media.fingerprint.probe_video_meta", lambda *_: {"duration_sec": 90})
    monkeypatch.setattr(ctx.media_exp, "_extract_frame", replace)
    response = c.post(ROOT + f"/samples/{iid}", json={"source_id": sid}).json()
    assert not response["ok"] and "片源已变化" in response["reason"]
    assert not ctx.local_samples._sets
