"""V02 / T09: confirm the selected directory with an isolated receiver before binding it."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from test_download_center import LEFT, attach, now, txn
from test_download_intents import SERVICE, confirm, planned, resource, store
from test_download_selection import sent
from test_subscription_inventory import api


def browse(client, parent="0"):
    response = client.post(SERVICE + "/folders", json={"parent_id": parent})
    assert response.is_success
    return response.json()["items"]


def bind(client, ident="6", **options):
    return client.post(SERVICE + "/destination", json=dict(key="default", folder_id=ident, **options))


def snapshot(ctx):
    with ctx.db.user_db() as db:
        return [list(map(tuple, db.execute(statement))) for statement in (
            "SELECT account_ref, state FROM download_accounts",
            "SELECT account_ref, folder_id, name FROM download_destinations",
            "SELECT state, revision, account_ref, folder_id, request_id FROM download_tasks",
            "SELECT state, revision, event FROM download_receipts",
        )]


def test_binding_refreshes_only_the_displayed_parent_without_disclosing_new_choices(api):
    client, ctx = api
    receiver = attach(ctx)
    entry = ctx.plugins._download_providers[LEFT]
    pages = {"0": [{"id": "7", "name": "Old"}, {"id": "8", "name": "Parent"}],
             "8": [{"id": "6", "name": "Selected"}]}
    reads = []

    def serve(op, data):
        if op != "folders":
            return receiver(op, data)
        reads.append(data["parent_id"])
        return dict(state="ready", items=pages[data["parent_id"]])

    entry["handler"] = serve
    assert client.post(SERVICE + "/status", json={}).is_success
    browse(client)
    assert bind(client, "7").is_success
    browse(client, "8")
    old = snapshot(ctx)
    assert old[1] == [("original-1", "7", "Old")]
    for items in ([], [{"id": "9", "name": "Selected"}], [{"id": "6", "name": "Selected", "read_only": True}],
                  [{"id": "6", "name": "Renamed"}]):
        pages["8"] = items
        reads.clear()
        assert bind(client).status_code == 409
        assert reads == ["8"]
        assert bind(client, "9").status_code == 409
        assert reads == ["8"] and snapshot(ctx) == old

    # Replaying a stale click does not approve the newly discovered name.
    assert bind(client).status_code == 409
    pages["8"].append({"id": "9", "name": "Renamed"})
    assert len(browse(client, "8")) == 2
    assert bind(client).is_success
    assert snapshot(ctx)[1] == [("original-1", "6", "Renamed")]
    assert not sent(receiver)


def test_unreachable_or_changed_account_does_not_release_waiting_order(api):
    client, ctx = api
    receiver = attach(ctx)
    ctx.downloads.dispatch.enabled = True
    entry = ctx.plugins._download_providers[LEFT]
    mode = "normal"

    def serve(op, data):
        if op == "folders" and mode == "offline":
            raise TimeoutError
        response = receiver(op, data)
        if op == "folders" and mode == "other":
            response["account_ref"] = "different-account"
        return response

    entry["handler"] = serve
    assert client.post(SERVICE + "/status", json={}).is_success
    draft = dict(provider=LEFT, link_id=store(client, resource("FERRY-846")))
    job = confirm(client, draft, planned(client, draft)).json()["task"]
    assert job["state"] == "waiting_destination"
    offer, = client.post(SERVICE + "/status", json={}).json()["destinations"]
    assert offer["waiting_count"] == 1
    browse(client)
    before = snapshot(ctx)
    for mode in ("offline", "other"):
        assert bind(client, waiting_revision=offer["waiting_revision"]).status_code == 503
        assert snapshot(ctx) == before and not sent(receiver)
    mode = "normal"
    assert bind(client, waiting_revision=offer["waiting_revision"]).is_success
    assert now(ctx, job)["state"] == "submitted"
    assert [call["destination"] for call in sent(receiver)] == ["6"]


def test_account_can_disconnect_while_listing_without_stale_commit(api):
    client, ctx = api
    receiver = attach(ctx)
    entered, release = Event(), Event()
    waiting = False

    def serve(op, payload):
        if op == "folders" and waiting:
            entered.set()
            assert release.wait(8)
        return receiver(op, payload)

    ctx.plugins._download_providers[LEFT]["handler"] = serve
    assert client.post(SERVICE + "/status", json={}).is_success
    browse(client)
    waiting = True
    with ThreadPoolExecutor(1) as workers:
        pending = workers.submit(bind, client)
        try:
            assert entered.wait(5)
            with txn(ctx) as db:
                db.execute("UPDATE download_accounts SET state='waiting_login' WHERE user_id=1 AND provider=?", (LEFT,))
        finally:
            release.set()
        assert pending.result(timeout=8).status_code == 503
    assert snapshot(ctx)[:2] == [[("original-1", "waiting_login")], []]
    assert not sent(receiver)
