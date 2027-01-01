"""Local poster and asset reads must never cache permission or image bytes."""
import json
import secrets
import sqlite3
from pathlib import Path

from PIL import Image

from server.media.image_proxy import b64url_encode
from test_subscription_inventory import _catalog, _login, _source, api


def _image(path, color="blue"):
    path.parent.mkdir(exist_ok=True, parents=True)
    Image.new("RGB", (400, 300), color).save(path)
    return path


def _point(ctx, item, path):
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET poster_path=? WHERE id=?", (str(path), item))


def _count_reads(ctx, monkeypatch):
    reads = []
    original = ctx.db.catalog_db

    def count():
        reads.append(1)
        return original()

    monkeypatch.setattr(ctx.db, "catalog_db", count)
    return reads


def test_signed_sizes_share_exact_record_but_recheck_file_and_signature(api, monkeypatch):
    client, ctx = api
    item = _catalog(ctx, "COLD-400")
    path = _image(ctx.settings.assets_dir / "posters" / "local.png")
    _point(ctx, item, path)
    urls = ctx.sign_media_urls(item)
    raw = ctx.public_image_url(str(path))
    reads = _count_reads(ctx, monkeypatch)
    first = client.get(urls["thumb_md"])
    assert first.status_code == 200
    assert client.get(urls["thumb_sm"]).status_code == 200
    assert client.get(urls["thumb_md"], headers={"If-None-Match": first.headers["etag"]}).status_code == 304
    assert len(reads) == 1
    assert client.get(urls["thumb_md"] + "x").status_code == 403
    assert client.get(raw).content == path.read_bytes()
    assert client.get(raw + "&w=1400").content == path.read_bytes()
    assert len(reads) == 1
    path.unlink()
    assert client.get(urls["thumb_md"]).status_code == 404
    replacement = _image(path.with_suffix(".webp"), "red")
    assert client.get(urls["thumb_md"]).content != first.content
    assert client.get(raw).content == replacement.read_bytes()


def test_cached_poster_never_allows_revoked_access_or_private_feedback(api):
    client, ctx = api
    item = _catalog(ctx, "COLD-401")
    _source(ctx, item, "local", library="sample")
    path = _image(ctx.settings.assets_dir / "posters" / "public.png")
    _point(ctx, item, path)
    creds = {"username": "viewer401", "password": secrets.token_urlsafe(18)}
    user = client.post("/api/v1/users", json={**creds, "role": "viewer", "allowed_library_ids": ["sample"]})
    assert user.status_code == 200
    viewer = _login(client, creds)
    thumb = f"/api/v1/media/thumb/{item}"
    first = client.get(thumb, headers=viewer)
    assert first.status_code == 200
    asset = "/api/v1/media/asset?p=" + b64url_encode(str(path))
    assert client.get(asset, headers=viewer).status_code == 403
    assert client.patch(f"/api/v1/users/{user.json()['user']['id']}", json={"allowed_library_ids": ["other"]}).is_success
    assert client.get(thumb, headers={**viewer, "If-None-Match": first.headers["etag"]}).status_code == 403
    private = _image(ctx.settings.assets_dir / "feedback_reports" / "private.png")
    _point(ctx, item, private)
    assert client.get(ctx.sign_media_urls(item)["thumb_md"]).status_code == 403
    assert client.get(ctx.public_image_url(str(private))).status_code == 403


def test_resize_respects_live_cloud_roots_and_directory_boundaries(api, monkeypatch):
    client, ctx = api
    mount = ctx.settings.assets_dir / "mount"
    original = _image(mount / "image.png")
    neighbor = _image(ctx.settings.assets_dir / "mount2" / "image.png")
    url = ctx.public_image_url(str(original)) + "&w=128"
    reads = _count_reads(ctx, monkeypatch)
    resized = client.get(url)
    assert resized.headers["content-type"] == "image/webp"
    assert client.get(url).content == resized.content
    assert len(reads) == 1
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at)"
                     " VALUES ('mounted','mounted','local',?,?,'','')", (str(mount), json.dumps({"is_cloud_mount": True})))
    cloud = client.get(url, headers={"If-None-Match": resized.headers["etag"]})
    assert cloud.status_code == 200 and cloud.content == original.read_bytes()
    assert client.get(ctx.public_image_url(str(neighbor)) + "&w=128").headers["content-type"] == "image/webp"
    # A separate writer does not increment the process-local table version.
    db = sqlite3.connect(ctx.db.catalog_path)
    try:
        db.execute("DELETE FROM libraries WHERE library_key='mounted'")
        db.commit()
        assert client.get(url).content == resized.content
    finally:
        db.close()


def test_external_thumb_prioritizes_lexical_root_but_requires_real_containment(api, tmp_path, monkeypatch):
    client, ctx = api
    item = _catalog(ctx, "COLD-402")
    mounts = [tmp_path / f"remote-{i}" for i in range(5)]
    local = tmp_path / "local"
    image = _image(local / "poster.png")
    alias = _image(tmp_path / "alias" / "poster.png", "red")
    with ctx.db.catalog_db() as conn:
        for i, root in enumerate([*mounts, local]):
            conn.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at)"
                         " VALUES (?,?,'local',?,?,'','')",
                         (f"images-{i}", root.name, str(root), json.dumps({"is_cloud_mount": root in mounts})))
    _point(ctx, item, image)
    url = ctx.sign_media_urls(item)["thumb_md"]
    original = Path.resolve
    visits = []
    aliases = {}

    def resolve(path, *args, **kwargs):
        if path in mounts or path == local:
            visits.append(path)
        return original(aliases.get(path, path), *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    first = client.get(url)
    assert first.status_code == 200 and visits == [local]
    # Model a root link that now points elsewhere. A lexical match must not
    # pass, even on conditional requests with a warmed poster record.
    aliases[local] = alias.parent
    assert client.get(url, headers={"If-None-Match": first.headers["etag"]}).status_code == 403
    # Conversely the full fallback list must still discover an aliased root.
    _point(ctx, item, alias)
    response = client.get(url)
    assert response.status_code == 200 and response.content != first.content
