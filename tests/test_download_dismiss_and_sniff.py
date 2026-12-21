"""Regression tests for stopping tracking on stuck tasks and sending verified sniff links."""
from urllib.parse import quote

import pytest

from server.downloads import queue as q
from test_download_center import BASE, LEFT, attach, connect, put, txn
from test_download_selection import bind, grant, scoped, selection, sent, wake
from test_subscription_inventory import api


def _magnet(code: str, suffix: str = "-LTX", char: str = "c") -> str:
    return f"magnet:?xt=urn:btih:{char * 40}&dn={quote(code + suffix + '.mp4')}"


def test_dismiss_stops_tracking_stuck_cloud_task_without_exposing_in_activity(api):
    client, ctx = api
    receiver = attach(ctx)
    connect(client)
    ctx.downloads.dispatch.enabled = True
    created = put(ctx, ck="STUCK-194", link=_magnet("STUCK-194", "", "b"))
    tid = created["task_id"]
    receiver.result = {"state": "running", "remote_id": "remote-stuck-1", "progress": 0}
    wake(ctx)

    # Full download center offers check + dismiss; top-bar activity hides destructive dismiss.
    active = client.get(BASE + "?tab=active").json()
    task = next(t for t in active["items"] if t["task_id"] == tid)
    assert task["state"] == "running"
    assert task["actions"] == ["check", "dismiss"]

    act = client.get(BASE + "/activity?details=true").json()
    act_item = next(i for i in act["items"] if i["id"] == tid)
    assert "dismiss" not in act_item["actions"]

    # Confirming dismiss removes it from active queue and records clear non-destructive reason.
    resp = client.post(f"{BASE}/tasks/{tid}", json={"action": "dismiss", "revision": task["revision"]})
    assert resp.is_success, resp.text
    updated = resp.json()
    assert updated["state"] == "cancelled"
    assert "停止跟踪" in updated["reason"] and "未改动" in updated["reason"]
    assert updated["actions"] == []
    assert client.get(BASE + "?tab=active").json()["total"] == 0
    assert client.get(BASE + "?tab=all").json()["total"] == 1


def test_dismiss_blocked_for_migration_hold_and_sending(api):
    client, ctx = api
    attach(ctx)
    created = put(ctx, ck="HOLD-001", link=_magnet("HOLD-001", "", "d"))
    tid = created["task_id"]
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET state='sending', request_id='req-1' WHERE task_id=?", (tid,))
        with pytest.raises(ValueError):
            q.mutate(c, user_id=1, task_id=tid, action="dismiss")
        c.execute("UPDATE download_tasks SET state='running', migration_hold=1 WHERE task_id=?", (tid,))
        with pytest.raises(ValueError):
            q.mutate(c, user_id=1, task_id=tid, action="dismiss")


def test_restricted_preview_preserves_title_when_blocked_and_allows_verified_sniff_link(scoped):
    client, ctx, receiver, iid = scoped
    grant(ctx)
    bind(client)
    rev = selection(client, iid)["selection_revision"]

    # 1. Arbitrary manually-pasted link stays blocked on restricted instance,
    #    but preview preserves original title/number instead of degrading to blank/unnamed.
    manual_uri = _magnet("MANUAL-404", "-LTX", "e")
    manual_id = client.post(
        BASE + "/links/save",
        json={"selected_uri": manual_uri, "title": "MANUAL-404 原始片名", "origin": "manual"},
    ).json()["id"]
    blocked = client.post(
        BASE + "/preview",
        json={"picks": [{"link_id": manual_id, "provider": LEFT, "selection_revision": rev}]},
    )
    assert blocked.is_success, blocked.text
    b_item = blocked.json()["items"][0]
    assert b_item["can_confirm"] is False
    assert b_item["number"] == "MANUAL-404"
    assert "MANUAL-404" in b_item["title"]
    assert client.post(
        BASE + "/selections",
        json={"link_id": manual_id, "provider": LEFT, "selection_revision": rev},
    ).status_code == 403

    # 2. User-confirmed sniff link backed by sniff_scoped previews & submits cleanly.
    sniff_uri = _magnet("SNIFF-403", "-LTX", "f")
    with txn(ctx) as c:
        c.execute(
            "INSERT INTO sniff_scoped(user_id,canonical_key,protocol,title,uri,created_at) "
            "VALUES(1,'SNIFF-403','magnet','SNIFF-403-LTX 嗅探片名',?,datetime('now'))",
            (sniff_uri,),
        )
    sniff_id = client.post(
        BASE + "/links/save",
        json={"selected_uri": sniff_uri, "canonical_key": "SNIFF-403", "title": "SNIFF-403-LTX", "origin": "sniff"},
    ).json()["id"]
    preview_resp = client.post(
        BASE + "/preview",
        json={"picks": [{"link_id": sniff_id, "provider": LEFT, "selection_revision": rev}]},
    )
    assert preview_resp.is_success, preview_resp.text
    p_item = preview_resp.json()["items"][0]
    assert p_item["can_confirm"] is True
    assert p_item["number"] == "SNIFF-403"
    assert "LTX" in p_item["marks"]

    confirm_resp = client.post(
        BASE + "/selections",
        json={
            "link_id": sniff_id,
            "provider": LEFT,
            "selection_revision": rev,
            "plan_revision": p_item["revision"],
        },
    )
    assert confirm_resp.is_success, confirm_resp.text
    assert confirm_resp.json()["created"] is True
    assert wake(ctx) == 1
    assert [r["uri"] for r in sent(receiver)] == [sniff_uri]


def test_oneclick_pool_select_syncs_work_index_and_supports_clean_undo(scoped):
    client, ctx, receiver, iid = scoped
    with txn(ctx) as c:
        c.execute("UPDATE subscription_pool_items SET decision='new' WHERE id=?", (iid,))
    assert client.get("/api/v1/pool/items?state=review").json()["total"] == 1
    grant(ctx)
    bind(client)
    body = selection(client, iid)
    preview = client.post(BASE + "/preview", json={"picks": [body]})
    assert preview.is_success, preview.text
    pv = preview.json()["items"][0]
    assert pv["can_confirm"] is True

    # Selecting a pool item atomically creates the download task and moves work out of review into wanted.
    sel_resp = client.post(BASE + "/selections", json={**body, "plan_revision": pv["revision"]})
    assert sel_resp.is_success, sel_resp.text
    data = sel_resp.json()
    assert data["created"] is True
    assert data.get("work_revision")
    task = data["task"]
    assert client.get("/api/v1/pool/items?state=review").json()["total"] == 0
    assert client.get("/api/v1/pool/items?state=wanted").json()["total"] == 1

    # Cancelling within grace period + reverting pool decision restores the item to review with zero dispatch.
    cancel_resp = client.post(f"{BASE}/tasks/{task['task_id']}", json={"action": "cancel", "revision": task["revision"]})
    assert cancel_resp.is_success, cancel_resp.text
    revert_resp = client.post(
        f"/api/v1/pool/items/{iid}/decide",
        json={"decision": "revert", "revision": data["work_revision"]},
    )
    assert revert_resp.is_success, revert_resp.text
    assert client.get("/api/v1/pool/items?state=review").json()["total"] == 1
    assert wake(ctx) == 0
    assert not sent(receiver)


def test_pool_resources_sorted_by_quality_and_expose_distinct_version_metadata(api):
    client, ctx = api
    plain = _magnet("RANK-101", "", "a")
    sub_cracked = _magnet("RANK-101", "-UC", "b")
    ltx_sub = "ed2k://|file|RANK-101_restored_C.mp4|4294967296|0123456789abcdef0123456789abcdef|/"
    with txn(ctx) as c:
        c.execute(
            "INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,meta_json,created_at,updated_at) "
            "VALUES(1,'RANK-101','rss_forum','new',?,datetime('now'),datetime('now'))",
            ('{"title":"RANK-101 样本","links":["' + plain + '","' + sub_cracked + '","' + ltx_sub + '"]}',),
        )
        iid = c.execute("SELECT id FROM subscription_pool_items WHERE canonical_key='RANK-101'").fetchone()[0]

    resp = client.post(f"/api/v1/pool/items/{iid}/resources", json={})
    assert resp.is_success, resp.text
    items = resp.json()["items"]
    assert len(items) == 3
    # Highest edition (LTX + 中字 + ED2K) first, then 中字 + 破解, then 普通版 last.
    assert items[0]["uri"] == ltx_sub
    assert "LTX" in items[0]["marks"] and "中字" in items[0]["marks"]
    assert items[0]["protocol"] == "ed2k" and items[0]["size_text"] == "4.00 GB"
    assert items[1]["uri"] == sub_cracked
    assert "破解" in items[1]["marks"] and "中字" in items[1]["marks"]
    assert items[2]["uri"] == plain
    assert items[2]["version_label"] == "普通版"
    assert len({it["version_key"] for it in items}) == 3
