"""Isolated checks for the Wave 4 backend contracts."""
import json

from PIL import Image

from server.cache import TTLCache
from server.media.thumbs import ThumbnailPipeline
from server.mcp.router import grant
from server.providers import volume_identity
from test_plugin_removal import _plugin
from test_source_correction import preview, request, url
from test_subscription_inventory import api, _catalog


def test_new_library_records_identity_and_scan_rejects_other_disk(api, tmp_path, monkeypatch):
    client, ctx = api
    root = tmp_path / "disk"
    root.mkdir()
    (root / "SAFE-101.mp4").write_bytes(b"original media")
    current = ["disk-A"]
    monkeypatch.setattr(volume_identity, "identify", lambda _: current[0])
    result = client.post("/api/v1/libraries", json={"library_key": "physical", "name": "测试",
                         "provider": "local", "root_path": str(root)})
    assert result.status_code == 200, result.text
    with ctx.db.catalog_db() as conn:
        config = json.loads(conn.execute("SELECT config_json FROM libraries WHERE library_key='physical'").fetchone()[0])
    assert config[volume_identity.CONFIG_KEY] == "disk-A"
    assert ctx.local_provider.scan_library("physical", root)["scanned"] == 1
    with ctx.db.catalog_db() as conn:
        before = [tuple(r) for r in conn.execute("SELECT id,item_id,file_path,is_online FROM catalog_sources")]
    current[0] = "disk-B"
    (root / "OTHER-202.mp4").write_bytes(b"another disk")
    scan = ctx.local_provider.scan_library("physical", root)
    assert not scan["ok"] and scan["mount_status"] == "identity_mismatch"
    with ctx.db.catalog_db() as conn:
        assert [tuple(r) for r in conn.execute("SELECT id,item_id,file_path,is_online FROM catalog_sources")] == before
    # Clients cannot forge or remove the server-owned identity through config.
    response = client.put("/api/v1/libraries/physical", json={"config": {volume_identity.CONFIG_KEY: "disk-B"}})
    assert response.is_success
    with ctx.db.catalog_db() as conn:
        assert json.loads(conn.execute("SELECT config_json FROM libraries WHERE library_key='physical'").fetchone()[0])[volume_identity.CONFIG_KEY] == "disk-A"
    assert (root / "SAFE-101.mp4").read_bytes() == b"original media"


def test_thumbnail_low_space_keeps_existing_reads_and_falls_back(tmp_path, monkeypatch):
    source = tmp_path / "original.png"
    Image.new("RGB", (700, 500), "red").save(source)
    pipeline = ThumbnailPipeline(tmp_path / "thumbs")
    monkeypatch.setenv("AVERA_DERIVED_DISK_RESERVE_BYTES", "0")
    cached = pipeline.get_or_create(source, "thumb_sm")
    assert cached.path != source and cached.path.is_file()
    monkeypatch.setenv("AVERA_DERIVED_DISK_RESERVE_BYTES", str(10**30))
    assert pipeline.get_or_create(source, "thumb_sm").path == cached.path
    fallback = pipeline.get_or_create(source, "thumb_md")
    assert fallback.path == source and fallback.media_type == "image/png"
    assert not list((tmp_path / "thumbs" / "thumb_md").iterdir())


def test_stale_correction_rejected_and_original_untouched(api, tmp_path):
    client, ctx = api
    root = tmp_path / "media"
    root.mkdir()
    original = root / "SAFE-101.mp4"
    original.write_bytes(b"protected original")
    ctx.local_provider.scan_library("sample", root)
    with ctx.db.catalog_db() as conn:
        sid = conn.execute("SELECT id FROM catalog_sources").fetchone()[0]
    target = _catalog(ctx, "SAFE-102")
    view = preview(client, sid)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET file_size=file_size+1 WHERE id=?", (sid,))
    response = client.post(url(sid, "apply"), json=request(view, "move_to_work", target_item_id=target))
    assert response.status_code == 409
    assert original.read_bytes() == b"protected original"


def test_scope_grant_and_cache_bound():
    from types import SimpleNamespace
    principal = SimpleNamespace(auth_mode="scoped_token", scope="mcp:read", is_admin=True)
    assert grant(principal) == "read"
    principal.scope = "unrelated"
    assert grant(principal) == ""
    cache = TTLCache(ttl=60, maxsize=100)
    for n in range(10000):
        assert cache.get_or_create((n,), lambda n=n: {"n": n}) == {"n": n}
    assert len(cache._entries) == 100


def test_disabled_plugin_hook_is_not_called(api):
    _, ctx = api
    _plugin(ctx, "wave4_hook")
    ctx.plugins.reload_all()
    assert any(r["plugin_id"] == "wave4_hook" for r in ctx.plugins.emit_event("on_watch_done", {}))
    ctx.plugins.update_plugin("wave4_hook", enabled=False)
    assert all(r["plugin_id"] != "wave4_hook" for r in ctx.plugins.emit_event("on_watch_done", {}))
    ctx.plugins.reload_all()
    assert all(r["plugin_id"] != "wave4_hook" for r in ctx.plugins.emit_event("on_watch_done", {}))
