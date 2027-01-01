"""Gallery admission follows live library boundaries across background scan ticks."""

import json
from pathlib import Path

import pytest

from server.ai.gallery import library
from test_gallery_explorer import get, has, sample
from test_source_clues import viewer
from test_subscription_inventory import api


def register(ctx):
    with ctx.db.catalog_db() as db:
        return db.execute(
            "INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
            "VALUES('studio','Studio','local',?,?,'t','t')",
            (str(ctx.settings.assets_dir / 'stills'), '{"is_cloud_mount":false}'),
        ).lastrowid


def test_scan_tick_rechecks_owner_without_redecoding_or_probing_stills(api, monkeypatch):
    client, ctx = api
    register(ctx)
    for n in range(12):
        sample(ctx, f"SCAN-{n}", ["office"], i=n)
    page = get(client, q=has("office"), limit=5)
    assert page["total"] == 12
    first = ctx.vision._picture_observations
    checks, decodes, probes = [], [], []

    def track(obj, name, events):
        real = getattr(obj, name)

        def counted(*args, **kwargs):
            events.append(1)
            return real(*args, **kwargs)

        monkeypatch.setattr(obj, name, counted)

    track(library._AlbumInputs, "unchanged", checks)
    track(library.still_index, "usable", decodes)
    track(library, "_picture", probes)
    for n in range(2):
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE libraries SET last_scan_at=?,updated_at=?", (str(n), str(n)))
        current = get(client, q=has("office"), limit=5)
        assert current["photos"] == page["photos"] and current["total"] == page["total"]
        fresh = ctx.vision._picture_observations
        assert fresh[0] != first[0] and fresh[2] is first[2]
        first = fresh
    assert (len(checks), len(decodes), len(probes)) == (2, 0, 0)
    # Even a local-to-local move must re-evaluate the stored artwork.
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET root_path=?", (str(ctx.settings.assets_dir / "other"),))
    assert get(client, q=has("office"), limit=5)["photos"] == page["photos"]
    assert len(decodes) == 12


@pytest.mark.parametrize("change", [
    "config_json='{\"is_cloud_mount\":true}'",
    "provider='strm'",
    "name='CloudDrive',config_json='{}'",
])
def test_mount_change_denies_cached_picture_before_disk_access(api, monkeypatch, change):
    client, ctx = api
    register(ctx)
    _, path = sample(ctx, "CLOUD", ["office"])
    url = get(client, q=has("office"))["photos"][0]["url"]
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET " + change)
    stat = Path.stat

    def guarded(self, *args, **kwargs):
        if self.is_relative_to(path.parent):
            pytest.fail("a newly cloud-mounted directory was probed")
        return stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", guarded)
    assert get(client, q=has("office"))["total"] == 0
    assert client.get(url).status_code == 404


def test_numeric_grant_cannot_pin_old_library_after_remap(api):
    client, ctx = api
    lid = register(ctx)
    sample(ctx, "REVOKED", ["office"])
    other = viewer(client)
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET allowed_library_ids_json=? WHERE username='viewer'",
                   (json.dumps([str(lid)]),))
    url = get(client, q=has("office"), who=other)["photos"][0]["url"]
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET library_key='different',updated_at='new' WHERE id=?", (lid,))
    assert get(client, q=has("office"), who=other)["total"] == 0
    assert client.get(url, headers=other).status_code == 404
