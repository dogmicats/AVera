"""A manual scan can own the library before its first pipeline job exists."""
import threading
from contextlib import closing

from fastapi.testclient import TestClient

from deploy.upgrade.activity import Admission
from test_subscription_inventory import api


def test_manual_scan_defers_upgrade_after_http_ack(api, tmp_path, monkeypatch):
    client, ctx = api
    gate = Admission(client.app, tmp_path.resolve(), blocked=False)
    gate.bind()
    ctx.ingest_pipeline.update_config({"auto_scan_enabled": False})
    media = tmp_path / "media"
    media.mkdir()
    assert client.post("/api/v1/libraries", json={
        "library_key": "fixture", "name": "Fixture", "provider": "local",
        "root_path": str(media), "read_only": True, "is_cloud_mount": False,
    }).is_success

    entered, release = threading.Event(), threading.Event()
    scan = ctx.local_provider.scan_library
    workers = []

    def hold_before_read(*args, **kwargs):
        workers.append(threading.current_thread())
        entered.set()
        assert release.wait(10)
        return scan(*args, **kwargs)

    monkeypatch.setattr(ctx.local_provider, "scan_library", hold_before_read)
    with closing(TestClient(gate, headers=client.headers)) as user:
        path = "/api/v1/libraries/fixture/scan?async_mode=1"
        try:
            assert user.post(path).json()["async_started"]
            assert entered.wait(5)
            assert user.post(path).status_code == 409
            assert not any(gate.running.values())
            assert gate.observe(freeze=True)["maintenance"] and not gate.blocked
        finally:
            release.set()
            for worker in workers:
                worker.join(10)
        assert len(workers) == 1 and not workers[0].is_alive()
        assert not any(gate.observe(freeze=True).values()) and gate.blocked
