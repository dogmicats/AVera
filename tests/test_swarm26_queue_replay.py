"""A stale preview must not undo the user's later decision, even after restart."""
from concurrent.futures import ThreadPoolExecutor
import random

from test_download_center import BASE, LEFT, Example, attach, connect, now
from test_download_intents import confirm, planned, resource, store
from test_download_selection import sent
from test_subscription_inventory import api
from test_swarm26_queue_lifecycle import PLUGIN, register, volume


def draft_for(client, number, char):
    return dict(link_id=store(client, resource(f"FERRY-{number}", char=char)), provider=LEFT)


def test_repeated_withdrawals_invalidate_only_related_previews(tmp_path):
    open_app = volume(tmp_path, dispatch=True)
    receiver = Example()
    with open_app() as (client, ctx):
        register(ctx, receiver)
        connect(client)
        selected = draft_for(client, 761, "a")
        other = draft_for(client, 762, "b")
        unrelated = planned(client, other)
        previous = []
        rng = random.Random(261231)
        for _ in range(3):
            preview = planned(client, selected)
            assert all(old["revision"] != preview["revision"] for old in previous)
            task = confirm(client, selected, preview).json()["task"]
            path = f"{BASE}/tasks/{task['task_id']}"
            for action in rng.sample(["prioritize", "pause"], rng.randrange(3)) + ["cancel"]:
                body = {"action": action, "revision": task["revision"]}
                response = client.post(path, json=body)
                assert response.is_success
                task = response.json()
                assert client.post(path, json=body).status_code == 409
            previous.append(preview)
            assert confirm(client, selected, preview).status_code == 409
            assert task["state"] == "cancelled" and not sent(receiver)
        assert planned(client, other)["revision"] == unrelated["revision"]
        assert confirm(client, other, unrelated).json()["created"]

    with open_app() as (client, ctx):
        ctx.plugins._loaded_modules[PLUGIN].receiver = receiver
        fresh = planned(client, selected)
        with ThreadPoolExecutor(4) as pool:
            responses = list(pool.map(lambda view: confirm(client, selected, view), [*previous, fresh]))
        assert [r.status_code for r in responses[:-1]] == [409] * len(previous)
        assert responses[-1].is_success and responses[-1].json()["created"]
        assert now(ctx, responses[-1].json()["task"])["state"] == "submitted"
        assert len(sent(receiver)) == 1


def test_previous_confirmation_cannot_resubmit_a_remotely_cancelled_order(api):
    client, ctx = api
    receiver = attach(ctx)
    ctx.downloads.dispatch.enabled = True
    entry = ctx.plugins._download_providers[LEFT]
    entry.update(supports_cancel=True, cancel_scope="intermediate", revision="d" * 64)
    connect(client)
    draft = draft_for(client, 763, "c")
    preview = planned(client, draft)
    order = confirm(client, draft, preview).json()["task"]
    submitted = now(ctx, order)
    assert submitted["state"] == "submitted"
    calls = []

    def receive(op, payload):
        calls.append(op)
        fields = {k: payload[k] for k in ("request_id", "remote_id", "account_ref")}
        if op == "query":
            return dict(fields, state="submitted", can_cancel=True, cancel_scope="intermediate")
        assert op == "cancel" and payload["delete_files"] is False
        return dict(fields, state="cancelled", scope=payload["scope"], confirmed=True)

    entry["handler"] = receive
    card, = client.get(BASE).json()["items"]
    result = client.post(f"{BASE}/tasks/{order['task_id']}/remote-cancel", json={
        "revision": card["revision"], "confirmation": card["remote_cancel"]["confirmation"], "confirm": True,
    })
    assert result.is_success and result.json()["cancel_status"] == "confirmed"
    assert confirm(client, draft, preview).status_code == 409
    assert client.get(BASE).json()["total"] == 0
    assert calls == ["query", "cancel"] and len(sent(receiver)) == 1
    assert planned(client, draft)["can_confirm"]
