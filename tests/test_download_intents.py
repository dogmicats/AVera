"""Exercise the real session routes with isolated accounts and a local receiver."""
import json
from urllib.parse import quote

import pytest

from server.downloads import queue as q
from server.downloads.links import file_marks
from test_download_center import BASE, LEFT, RIGHT, attach, connect, txn
from test_download_selection import grant, bind, scoped, sent, selection, wake
from test_source_clues import KEY, keep, viewer
from test_subscription_inventory import _catalog, _item, _source, api

SERVICE = BASE + "/providers/" + LEFT
PLACES = SERVICE + "/places"


def resource(key=KEY, tags="", char="a"):
    return "magnet:?xt=urn:btih:" + (char * 40) + "&dn=" + quote(key + tags + ".mp4")


def planned(client, draft, **opts):
    response = client.post(BASE + "/preview", json={"picks": [dict(draft, **opts)]})
    assert response.is_success, response.text
    assert "magnet:?" not in response.text and "account_ref" not in response.text
    assert "no-store" in response.headers["Cache-Control"]
    return response.json()["items"][0]


def confirm(client, draft, view):
    return client.post(BASE + "/selections", json={**draft, "plan_revision": view["revision"]})


def extra(client, ctx):
    handler = ctx.plugins._download_providers[LEFT]["handler"]

    def receive(op, payload):
        reply = handler(op, payload)
        if op == "folders":
            reply["items"].append(dict(id="23", name="另一个目录"))
        return reply

    ctx.plugins._download_providers[LEFT]["handler"] = receive
    root = client.post(SERVICE + "/folders", json={"parent_id": "0"})
    assert root.is_success
    prefs = client.get(PLACES).json()
    request = dict(revision=prefs["revision"], action="add", label="特别版本", folder_id="23")
    assert client.post(PLACES, json={**request, "folder_id":"9"}).status_code == 409
    result = client.post(PLACES, json=request)
    assert result.is_success, result.text
    assert client.post(PLACES, json=request).status_code == 409
    return next(x["key"] for x in result.json()["destinations"] if x.get("custom"))


def rules(client, conditions, status=200):
    revision = client.get(PLACES).json()["revision"]
    response = client.post(PLACES, json=dict(action="rules", revision=revision, rules=conditions))
    assert response.status_code == status
    return response.json()


def store(client, link):
    return client.post(BASE + "/links/save", json={"selected_uri": link}).json()["id"]


@pytest.mark.parametrize("suffix,expected", [
    ("-U", ["无码"]), ("-UC", ["中字","破解"]), ("_restored_wm", ["LTX"]),
    (".HD_restored", ["LTX"]), (".4K.C", ["4K","中字"]), ("-leaked", ["流出"]), ("", []),
])
def test_only_leaf(suffix, expected):
    assert list(file_marks("records/LTX/流出/破解/" + KEY + suffix + ".mp4")) == expected


def test_separate_ownership_and_folder_rules(api):
    client, ctx = api
    receiver = attach(ctx)
    ctx.downloads.dispatch.enabled = True
    connect(client)
    slot = extra(client, ctx)
    choose = dict(key=slot, marks=["破解"], decision="selected", purpose="first")
    rules(client, [choose, {**choose, "key":"default"}], 409)
    rules(client, [dict(key="default", marks=["流出","破解"])], 409)
    rules(client, [choose, dict(key="default", source="manual")])
    assert not sent(receiver)
    plain = dict(link_id=store(client, resource("STUDY-611", char="d")), provider=LEFT)
    draft = dict(link_id=store(client, resource(tags="-UC")), provider=LEFT)
    metadata_id = _catalog(ctx, KEY)
    view = planned(client, draft)
    assert view["can_confirm"] and view["purpose"] == "首次入库"
    assert view["decision"] == "本人确认" and "仅资料" in view["library"]
    assert view["marks"] == ["中字","破解"] and view["folder"] == "另一个目录"
    assert planned(client, plain)["folder"] == "已选目录"
    assert planned(client, draft, folder_key="default")["rule"] == "仅本次指定"
    batch = client.post(BASE + "/preview", json={"picks":[draft, plain]}).json()
    assert len(batch["groups"]) == 2 and len(batch["items"]) == 2
    assert not sent(receiver)
    assert client.post(BASE + "/selections", json=draft).status_code == 409
    rules(client, [])
    assert confirm(client, draft, view).status_code == 409
    rules(client, [choose])
    view = planned(client, draft)
    response = confirm(client, draft, view)
    assert response.is_success, response.text
    task = response.json()["task"]
    assert task["intent"]["folder"] == "另一个目录"
    rules(client, [])
    assert confirm(client, draft, view).status_code == 409
    revision = client.get(PLACES).json()["revision"]
    assert client.post(PLACES, json=dict(action="remove", revision=revision, key=slot)).status_code == 409
    client.post(BASE+"/links/remove", json=dict(ids=[draft["link_id"]]))
    assert client.get(BASE).json()["items"][0]["intent"]["folder"] == "另一个目录"
    wake(ctx)
    assert [r["destination"] for r in sent(receiver)] == ["23"]
    _source(ctx, metadata_id, "old")
    wake(ctx)
    assert client.get(BASE).json()["items"][0]["state"] != "completed"
    assert not client.get(BASE).json()["counts"]["completed"]


def test_edition_must_belong_to_one_visible_file(api):
    client, ctx = api
    attach(ctx)
    iid = _catalog(ctx, KEY)
    _source(ctx, iid, "film", ["4K"])
    _source(ctx, iid, "another", ["中字"])
    draft = dict(link_id=store(client, resource(tags=".4k.C")), provider=LEFT)
    view = planned(client, draft)
    assert view["can_confirm"] and view["purpose"] == "补版本"
    _source(ctx, iid, "mounted", ["4K","中字"], online=False)
    retry = planned(client, draft)
    assert not retry["can_confirm"] and "离线" in retry["note"]
    assert confirm(client, draft, view).status_code == 409


def test_non_default_directory_is_not_a_grant(scoped):
    client, ctx, receiver, iid = scoped
    grant(ctx)
    bind(client)
    slot = extra(client, ctx)
    direct = dict(provider=LEFT, link_id=store(client, resource("STUDY-612")),
                  selection_revision=selection(client, iid)["selection_revision"])
    assert not planned(client, direct, folder_key=slot)["can_confirm"]
    assert client.post(BASE + "/selections", json=direct).status_code == 403
    draft = dict(selection(client, iid), folder_key=slot)
    preview = planned(client, draft)
    response = confirm(client, draft, preview)
    assert response.is_success, response.text
    with txn(ctx) as c:
        row = q.get_task(c, 1, response.json()["task"]["task_id"])
        assert row["destination_key"] == "manual" and q.storage_key(c, row) == slot
        assert c.execute("SELECT count(*) FROM download_confirmations").fetchone()[0] == 1
    wake(ctx)
    assert [r["destination"] for r in sent(receiver)] == ["23"]


def test_already_owned_offline_does_not_submit_or_retarget(api):
    client, ctx = api
    receiver = attach(ctx)
    connect(client)
    ctx.downloads.dispatch.enabled = True
    original = _catalog(ctx, KEY)
    _source(ctx, original, "old")
    draft = dict(link_id=store(client, resource(tags="_restored")), provider=LEFT)
    report = confirm(client, draft, planned(client, draft))
    assert report.is_success
    _source(ctx, original, "new_restored", online=False)
    wake(ctx)
    assert not sent(receiver)
    view = planned(client, draft)
    assert not view["can_confirm"]
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT count(*) FROM catalog_sources WHERE item_id=?", (original,)).fetchone()[0] == 2


def test_plugin_shortlist_is_interest_only_and_conflicts_do_not_send(api):
    client, ctx = api
    receiver = attach(ctx)
    uri = resource(tags="-UC")
    keep(client, uri=uri)
    item = _item(client, KEY)
    with txn(ctx) as c:
        row = c.execute("SELECT meta_json FROM subscription_pool_items WHERE id=?", (item["id"],)).fetchone()
        c.execute("UPDATE subscription_pool_items SET meta_json=?,decision='wanted' WHERE id=?",
                  (json.dumps(dict(json.loads(row[0]), picked_by_plugin=True)), item["id"]))
    draft = dict(item_id=item["id"], selected_uri=uri, provider=LEFT)
    view = planned(client, draft)
    assert view["source"] == "插件清单" and view["purpose"] == "首次入库" and "破解" in view["marks"]
    assert not client.get(BASE).json()["counts"]["all"] and not sent(receiver)
    assert not planned(client, dict(link_id=store(client, resource(tags="-leaked-LTX", char="b")),
                                    provider=LEFT))["can_confirm"]


def test_private_rules_bound_to_one_user_and_service(api):
    client, ctx = api
    receiver = attach(ctx)
    attach(ctx, RIGHT)
    connect(client)
    slot = extra(client, ctx)
    rules(client, [dict(key=slot, marks=["4K"])])
    other = viewer(client)
    assert slot not in client.get(PLACES, headers=other).text
    assert slot not in client.get(BASE + "/providers/" + RIGHT + "/places").text
    draft = dict(link_id=store(client, resource(tags="-4K")), provider=LEFT)
    view = planned(client, draft)
    assert view["can_confirm"]
    ctx.plugins._download_providers[LEFT]["revision"] = "r2"
    assert not planned(client, draft)["can_confirm"]
    assert confirm(client, draft, view).status_code == 409
    assert not sent(receiver)


@pytest.mark.parametrize("prior", ["queued", "submitted", "waiting_quota"])
def test_replaced_receiver_cannot_read_or_retarget_a_confirmed_order(api, prior):
    from test_download_center import now
    c, ctx = api
    original = attach(ctx)
    ctx.plugins._download_providers[LEFT]["revision"] = "original"
    registered = ctx.plugins._download_providers[LEFT]
    connect(c)
    draft = dict(link_id=store(c, resource()), provider=LEFT)
    task = confirm(c, draft, planned(c, draft)).json()["task"]
    if prior != "queued":
        if prior == "waiting_quota":
            original.result = dict(state=prior)
        assert now(ctx, task)["state"] == prior
    replacement = attach(ctx)
    ctx.plugins._download_providers[LEFT]["revision"] = "changed"
    blocked = now(ctx, task)
    assert blocked["issue"] == "receiver_changed" and blocked["state"] == prior
    assert not replacement.calls
    assert "不会交给新服务" in c.get(BASE).json()["items"][0]["reason"]
    ctx.plugins._download_providers.pop(LEFT)
    assert now(ctx, task)["issue"] == "unavailable"
    assert len(sent(original)) == (0 if prior == "queued" else 1)
    assert len(c.post(BASE + "/links/list", json={}).json()["items"]) == 1
    if prior == "submitted":
        ctx.plugins._download_providers[LEFT] = registered
        assert now(ctx, task)["state"] == "running"
        assert len(sent(original)) == 1
