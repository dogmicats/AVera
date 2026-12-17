"""A root is an explicit operator grant. No real account or remote file is used."""
import hashlib
from pathlib import Path
import json
from contextlib import contextmanager
from types import ModuleType

import pytest

from server.ingest import mounted_exports as mounts
from test_local_copies import BASE, accept, finish, info, prepare, sample, select
from test_subscription_inventory import api


def bind(ctx, root, call, monkeypatch):
    policy = ctx.db.db_dir / "routes.json"
    row = dict(root=str(root), owner=1, digest="b" * 64, revision="c" * 64, plugin_id="sample-copy")
    policy.write_text(json.dumps([row]))
    monkeypatch.setenv("AVERA_MOUNTED_ROOTS_FILE", str(policy))
    plugins = ctx.plugins
    plugins.mounted_root_grants = mounts.read_grants()
    api = plugins._host_api(row["plugin_id"], {}, code_digest=row["digest"], version="1.0")
    api.register_mounted_root(str(root), call, owner=1, revision=row["revision"])
    plugins._loaded_modules[row["plugin_id"]] = ModuleType("sample")
    return policy, row


@pytest.mark.parametrize("mode", ["default", "backup", "batch", "mixed", "unavailable", "lost", "restart"])
def test_only_explicit_backup_reads_mount(api, tmp_path, sample, monkeypatch, mode):
    client, ctx = api
    source, target, iid, sid = prepare(api, tmp_path, sample)
    payload = select(client, iid, sid)
    sent = []

    @contextmanager
    def deliver(**data):
        assert Path(data["library_root"]) == source.parent
        assert data["relative_path"] == source.name and data["library_key"] == "from"
        sent.append(data["job_id"])
        if mode == "lost":
            raise ConnectionError()
        yield dict(size_bytes=len(sample), suffix=".mp4", sha256=hashlib.sha256(sample).hexdigest(),
                   chunks=iter([sample]), revision=data["revision"])

    policy, row = bind(ctx, source.parent, deliver, monkeypatch)
    assert client.post(BASE, json=payload).status_code == 409
    entry = info(client, iid)["sources"][0]
    assert entry["method"] == "专用取回" and entry["mount_choice"] != entry["choice"]
    assert entry["can_save"] and not sent
    assert not ctx.local_copies.list(2, iid, admin=True)["sources"][0].get("mount_choice")
    assert not ctx.local_copies.list(2, iid, admin=True)["sources"][0]["can_save"]
    payload["choice"] = entry["choice"]
    if mode == "unavailable":
        ctx.plugins._detach(row["plugin_id"])
        entry = info(client, iid)["sources"][0]
        assert not entry["can_save"] and entry["reason"] and not entry["choice"]
        assert client.post(BASE, json=payload).status_code == 409
    if mode == "restart":
        ctx.plugins.mounted_root_grants = mounts.read_grants()
        assert select(client, iid, sid) == payload
    direct = mode in ("backup", "mixed", "unavailable")
    if direct:
        payload["choice"] = entry["mount_choice"]
    else:
        source.rename(tmp_path / "offline.mp4")
    if mode in ("batch", "mixed"):
        preview = client.get(BASE + "/batch", params={"q": "DEMO"}).json()
        item = preview["items"][0]["sources"][0]
        assert item["mount_choice"] == entry["mount_choice"] and item["choice"] == entry["choice"]
        assert client.post(BASE + "/batch", json={"items": [payload]}).json()["submitted"] == 1
    else:
        accept(client, payload)
    out = finish(ctx, iid)
    assert out["method"] == ("普通挂载复制" if direct else "专用取回")
    assert sent == ([] if direct else [out["job_id"]]), out
    assert source.exists() == direct
    if mode == "lost":
        assert out["state"] == "failed" and out["failure"] == "export_review"
        assert client.post(BASE, json={**payload, "choice": entry["mount_choice"]}).status_code == 409
        assert sent == [out["job_id"]] and not list(target.rglob("*.mp4"))
    else:
        assert out["state"] == "ready" and next(target.rglob("*.mp4")).read_bytes() == sample
        assert not info(client, iid)["sources"][0].get("mount_choice")


def test_root_policy_is_not_a_name_match(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    src, dest, iid, sid = prepare(api, tmp_path, sample)
    policy, row = bind(ctx, src.parent, lambda **d: pytest.fail(), monkeypatch)
    assert not mounts.grant_for(ctx.plugins, str(tmp_path / "mounted-other"))
    assert mounts.grant_for(ctx.plugins, str(src.parent / "new")).owner == 1
    assert client.put("/api/v1/libraries/from", json={"root_path": str(dest)}).status_code == 409
    assert client.put("/api/v1/libraries/from", json={"read_only": False}).status_code == 409
    assert client.put("/api/v1/libraries/from", json={"config": {"mounted_export": None}}).status_code == 409
    future = src.parent / "new"
    future.mkdir()
    assert client.post("/api/v1/libraries", json=dict(name="Empty", library_key="new", provider="local",
        root_path=str(future), read_only=True, initial_scan=False)).is_success
    lib = ctx.local_copies._libraries()["new"]
    assert lib["root_grant"] and lib["cloud"]
    (future / "NEXT-303.mp4").write_bytes(sample)
    ctx.local_provider.scan_library("new", future, is_cloud_mount=True)
    with ctx.db.catalog_db() as db:
        other = db.execute("SELECT item_id FROM catalog_sources WHERE library_key='new'").fetchone()[0]
    assert info(client, other)["sources"][0]["method"] == "专用取回"
    for data in ([row, dict(row, root=str(future))], [], [dict(row, digest="f"*64)]):
        policy.write_text(json.dumps(data))
        ctx.plugins.mounted_root_grants = mounts.read_grants()
        assert not info(client, iid)["sources"][0]["can_save"]
