"""Removal and restoration with an in-flight query and mixed durable orders."""
from concurrent.futures import ThreadPoolExecutor
import random
from threading import Event

from test_download_center import BASE, LEFT, Example, connect, now
from test_download_selection import sent
from test_plugin_removal import _change, _find
from test_swarm26_queue_lifecycle import PLUGIN, current, register, volume
from test_swarm26_queue_receipts import order


def exercise(root, seed):
    rng = random.Random(seed)
    app = volume(root, dispatch=True)
    receiver = Example()
    query, release = Event(), Event()

    def service(op, payload):
        if op == "query" and not release.is_set():
            receiver.calls.append((op, dict(payload)))
            query.set()
            assert release.wait(10)
            return {"state": "downloaded"}
        return receiver(op, payload)

    def mutate(task, action):
        path = BASE + "/tasks/" + task["task_id"]
        result = client.post(path, json={"action": action, "revision": task["revision"]})
        assert result.is_success, (seed, action, result.status_code)
        return result.json()

    with app() as (client, ctx):
        register(ctx, service)
        connect(client)
        tasks = [order(client, i) for i in range(5)]
        rng.shuffle(tasks)
        paused, cancelled, unknown, live, queued = tasks
        paused = mutate(paused, "pause")
        cancelled = mutate(cancelled, "cancel")
        receiver.result = {}
        unknown = now(ctx, unknown)
        assert unknown["state"] == "needs_review" and not unknown["remote_id"]
        receiver.result = {"state": "submitted", "remote_id": "first"}
        live = now(ctx, live)
        assert live["state"] == "submitted"
        revision = _find(client, PLUGIN)["removal_revision"]
        with ThreadPoolExecutor(1) as pool:
            checking = pool.submit(mutate, live, "check")
            try:
                assert query.wait(10)
                assert _change(client, PLUGIN, revision).is_success
                assert LEFT not in ctx.plugins.download_providers()
            finally:
                release.set()
            assert checking.result(timeout=10)["state"] == "submitted"
        assert _change(client, PLUGIN, revision).status_code == 409
        assert now(ctx, queued)["state"] == "queued"
        assert len(sent(receiver)) == 2

    with app() as (client, ctx):
        assert LEFT not in ctx.plugins.download_providers()
        removed = client.get("/api/v1/plugins").json()["removed"]
        restore = next(p["revision"] for p in removed if p["id"] == PLUGIN)
        assert _change(client, PLUGIN, restore, restore=True).is_success
        assert not _find(client, PLUGIN)["enabled"]
        assert now(ctx, queued)["state"] == "queued"
        assert len(sent(receiver)) == 2
        assert client.put("/api/v1/plugins/" + PLUGIN, json={"enabled": True}).is_success
        ctx.plugins._loaded_modules[PLUGIN].receiver = service
        receiver.result = {"state": "submitted", "remote_id": "second"}
        # Mix stale UI writes and timer firings. Only the untouched order may start.
        schedule = ["due", "rank", "stale", "list"] * 3
        rng.shuffle(schedule)
        for operation in schedule:
            if operation == "due":
                rng.shuffle(tasks)
                for task in tasks:
                    now(ctx, task)
            elif operation == "rank":
                paused = mutate(paused, "normalize" if paused["priority"] else "prioritize")
            elif operation == "stale":
                assert client.post(BASE + "/tasks/" + paused["task_id"], json={
                    "action": "resume", "revision": paused["revision"] - 1,
                }).status_code == 409
            else:
                assert client.get(BASE + "?tab=all").json()["total"] == 5
            assert current(ctx, paused)["paused"]
            assert current(ctx, cancelled)["state"] == "cancelled"
            assert current(ctx, unknown)["state"] == "needs_review"
        ids = [p["task_id"] for p in sent(receiver)]
        assert ids == [unknown["task_id"], live["task_id"], queued["task_id"]], seed
        assert current(ctx, live)["state"] == "running"
        assert current(ctx, queued)["state"] in ("submitted", "running")
        assert all(r["request_id"] != unknown["request_id"] for op, r in receiver.calls if op == "query")
        return dict(seed=seed, tasks=5, submits=len(ids), queries=sum(op == "query" for op, _ in receiver.calls),
                    paused=int(current(ctx, paused)["paused"]), unknown=current(ctx, unknown)["state"],
                    cancelled=current(ctx, cancelled)["state"], live=current(ctx, live)["state"])


def test_uninstall_during_query_restart_and_mixed_queue(tmp_path):
    exercise(tmp_path, 261226)
