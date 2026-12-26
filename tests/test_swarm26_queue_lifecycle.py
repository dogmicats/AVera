"""Two fresh data volumes, real plugin discovery and local ASGI clients, no external traffic."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import json
import secrets
from threading import Barrier

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from server.downloads import queue
from server.downloads.service import DownloadCenter
from test_download_center import BASE, ED, LEFT, Example, connect, indexed_file, now, pair_library, txn
from test_download_intents import confirm, planned, resource, store
from test_download_selection import sent
from test_download_shelf import shelf
from test_source_clues import viewer
from test_subscription_inventory import _catalog, _login

PLUGIN = "queue-lab"
SOURCE = """
def setup(api):
    def receive(op, payload):
        return receiver(op, payload)
    api.register_download_provider("sample-east", receive, authorization="external")
"""


def volume(root, *, dispatch=False):
    settings = AveraSettings(
        db_dir=root / "db", assets_dir=root / "assets", plugins_dir=root / "plugins",
        signing_secret=secrets.token_hex(32), discovery_enabled=False, sandbox_mode=True,
        download_dispatch_enabled=dispatch,
    )
    credentials = dict(username="admin", password=secrets.token_urlsafe(18))
    initialized = False

    @contextmanager
    def open_app():
        nonlocal initialized
        app = create_app(settings)
        ctx = app.state.ctx
        # Manually run only the queue startup recovery, without the other background jobs.
        ctx.pool.interrupt_deliveries()
        with closing(TestClient(app)) as client:
            if not initialized:
                assert client.post("/api/v1/auth/setup", json=credentials).is_success
                initialized = True
            client.headers.update(_login(client, credentials))
            try:
                yield client, ctx
            finally:
                ctx.downloads.close()

    return open_app


def register(ctx, receiver, version="1.0"):
    directory = ctx.plugins.plugins_dir / PLUGIN
    directory.mkdir(exist_ok=True, parents=True)
    (directory / "plugin.py").write_text(SOURCE, encoding="utf8")
    manifest = dict(id=PLUGIN, name="Queue lab", version=version, slot="actions", default_enabled=True)
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    ctx.plugins.reload_all()
    ctx.plugins._loaded_modules[PLUGIN].receiver = receiver
    assert ctx.plugins.download_providers()[LEFT]["plugin_id"] == PLUGIN


def current(ctx, task):
    with ctx.db.user_db() as db:
        return queue.get_task(db, 1, task["task_id"])


def test_clean_volume_shelf_survives_restart_and_later_install_without_dispatch(tmp_path):
    open_app = volume(tmp_path)
    link = resource("FERRY-871")
    with open_app() as (client, ctx):
        assert not client.get(BASE).json()["providers"]
        saved = [store(client, uri) for uri in (link, ED)]
        other = viewer(client)
        assert client.patch("/api/v1/users/2", json={"can_download": True}).is_success
        foreign = client.post(BASE + "/links/copy", json={"ids": saved}, headers=other)
        assert foreign.status_code == 409 and link not in foreign.text and ED not in foreign.text
        assert client.get(BASE).json()["total"] == 0

    with open_app() as (client, ctx):
        assert shelf(client, "copy", ids=saved)["uris"] == [link, ED]
        assert [store(client, uri) for uri in (link, ED)] == saved
        assert shelf(client, "list")["total"] == 2
        receiver = Example()
        register(ctx, receiver)
        connect(client)
        assert client.get(BASE).json()["total"] == 0
        assert shelf(client, "remove", ids=saved[1:]) == {"removed": 1}
        assert client.get(BASE).json()["saved_count"] == 1
        assert not sent(receiver)


def confirm_twice(client, draft, preview):
    gate = Barrier(2)

    def submit():
        with closing(TestClient(client.app, headers=client.headers)) as other:
            gate.wait(timeout=10)
            return confirm(other, draft, preview)

    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda _: submit(), range(2)))
    assert all(response.is_success or response.status_code == 409 for response in replies)
    created = [r.json()["task"] for r in replies if r.is_success and r.json()["created"]]
    assert len(created) == 1
    return created[0]


def dispatch_twice(ctx, task):
    tid = task["task_id"]
    with txn(ctx) as db:
        db.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?", (tid,))
    gate = Barrier(2)

    def dispatch(center):
        gate.wait(timeout=10)
        try:
            return center.dispatch.step(1, tid)["state"]
        except ValueError:
            # An optimistic write conflict must correspond to an actual newer revision.
            assert current(ctx, task)["revision"] > task["revision"]
            return "stale"

    other = DownloadCenter(ctx.db, ctx.plugins, ctx.smart_groups, dispatch=True)
    try:
        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(dispatch, (ctx.downloads, other)))
    finally:
        other.close()


def test_extension_version_pin_restart_late_receipt_and_indexing(tmp_path):
    open_app = volume(tmp_path, dispatch=True)
    receiver = Example()
    key = "FERRY-872"
    with open_app() as (client, ctx):
        draft = dict(link_id=store(client, resource(key, char="b")), provider=LEFT)
        register(ctx, receiver)
        connect(client)
        pair_library(client, ctx)
        preview = planned(client, draft)
        assert ctx.downloads.dispatch.tick() == 0 and not sent(receiver)
        task = confirm_twice(client, draft, preview)
        assert client.get(BASE).json()["total"] == 1
        ctx.plugins.update_plugin(PLUGIN, enabled=False)
        assert LEFT not in ctx.plugins.download_providers()
        now(ctx, task)
        ctx.plugins.update_plugin(PLUGIN, enabled=True)
        register(ctx, receiver, "1.1")
        assert now(ctx, task)["issue"] == "receiver_changed"
        assert not sent(receiver)
        register(ctx, receiver)
        receiver.result = dict(state="downloaded", remote_id="first", confirmed=False)
        assert "needs_review" in dispatch_twice(ctx, current(ctx, task))
        assert len(sent(receiver)) == 1
        held = current(ctx, task)
        assert held["state"] == "needs_review"

    with open_app() as (client, ctx):
        ctx.plugins._loaded_modules[PLUGIN].receiver = receiver
        assert ctx.downloads.dispatch.tick() == 0
        assert current(ctx, task)["revision"] == held["revision"]
        assert confirm(client, draft, preview).status_code == 409
        receiver.query = dict(state="downloaded", remote_id="first", confirmed=True)
        reply = client.post(f"{BASE}/tasks/{task['task_id']}", json={
            "action": "check", "revision": held["revision"],
        })
        assert reply.is_success and reply.json()["state"] == "downloaded"
        assert ctx.downloads.dispatch.reconcile_indexed() == 0
        iid = _catalog(ctx, key)
        indexed_file(ctx, iid, key, online=False)
        assert ctx.downloads.dispatch.reconcile_indexed() == 0
        sid = indexed_file(ctx, iid, key, online=True)
        assert ctx.downloads.dispatch.reconcile_indexed() == 1
        assert ctx.downloads.dispatch.reconcile_indexed() == 0
        assert client.get(BASE + "?tab=completed").json()["items"][0]["matched_source_id"] == sid
        assert len(sent(receiver)) == 1
