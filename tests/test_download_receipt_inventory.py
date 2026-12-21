"""Inventory is evidence of ownership, never evidence of who delivered a file."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from urllib.parse import quote

import pytest

from server.downloads import queue as q, reconcile
from test_download_center import BASE, LEFT, RIGHT, attach, connect, indexed_file, pair_library, txn
from test_download_intents import planned, confirm, store
from test_download_selection import grant, bind, scoped
from test_source_clues import KEY, keep, viewer
from test_subscription_inventory import _catalog, _item, api


def ed(name, size=8192):
    return f"ed2k://|file|{quote(name + '.mp4')}|{size}|{hashlib.sha256(name.encode()).hexdigest()[:32]}|/"


def select(client, ctx, uri, *, restricted=False, provider=LEFT):
    if restricted:
        keep(client, uri=uri)
        revision = client.get(BASE + "/choices").json()["selection"]["revision"]
        draft = dict(item_id=_item(client, KEY)["id"], selected_uri=uri, provider=provider, selection_revision=revision)
    else:
        draft = dict(link_id=store(client, uri), provider=provider)
    view = planned(client, draft)
    response = confirm(client, draft, view)
    assert response.is_success, response.text
    return response.json()["task"]["task_id"]


def step(ctx, tid):
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?", (tid,))
    return ctx.downloads.dispatch.step(1, tid)


def uncertain(client, ctx, remote, *, key=KEY, suffix="_LTX", uri="", restricted=False):
    pid = RIGHT if restricted else LEFT
    handler = ctx.plugins._download_providers[pid]["handler"]
    handler.result = ({"state": "submitted", "remote_id": "ok-"+key} if remote else {"state": "uncertain"})
    tid = select(client, ctx, uri or ed(key+suffix), restricted=restricted, provider=pid)
    original = step(ctx, tid)
    if remote:
        assert original["state"] == "submitted"
        handler.query = {"state": "uncertain"}
        original = step(ctx, tid)
    assert original["state"] == "needs_review" and bool(original["remote_id"]) == remote
    return original


def drain(ctx):
    for _ in range(32):
        if not ctx.downloads.reconciliation.tick():
            return
    raise AssertionError("bounded work did not settle")


def saved(ctx, tid):
    with ctx.db.user_db() as c:
        return q.get_task(c, 1, tid)


@pytest.fixture
def connected(api):
    client, ctx = api
    handler = attach(ctx)
    ctx.plugins._download_providers[LEFT]["revision"] = "f"*64
    connect(client)
    pair_library(client, ctx)
    ctx.downloads.dispatch.enabled = True
    return client, ctx, handler


@pytest.mark.parametrize("remote", [False, True])
@pytest.mark.parametrize("tag", ["", "_LTX", "-UC"])
def test_history_both_kinds_preserve_receipts_and_coordinates(connected, remote, tag):
    client, ctx, provider = connected
    task = uncertain(client, ctx, remote, suffix=tag)
    tid = task["task_id"]
    before = list(provider.calls)
    iid = _catalog(ctx, KEY)
    indexed_file(ctx, iid, KEY+tag, size=8192)
    with txn(ctx) as c:
        # Legacy task, pre-dates the insert trigger. Multiple intervening reads.
        task = q.update(c, task, "refresh", issue="query_later")
        c.execute("UPDATE download_receipts SET occurred_at='2099-01-01T00:00:00Z' WHERE revision=?",
                  (task["revision"],))
        c.execute("DELETE FROM download_inventory_reviews")
    assert task["state"] == "needs_review"
    drain(ctx)
    current = saved(ctx, tid)
    assert (current["state"], current["issue"]) == ("completed", "owned_unconfirmed")
    for k in ("user_id", "request_id", "remote_id", "account_ref", "folder_id", "resource_id", "progress"):
        assert current[k] == task[k]
    items = client.get(BASE, params={"tab":"completed"}).json()
    row, = items["items"]
    assert row["receipt_uncertain"] and row["matched_item_id"] == iid and row["inventory_checked_at"]
    assert row["progress"] is None and "片库里还没有正片" not in row["intent"]["explanation"]
    assert not items["counts"]["review"] and "matched_source_id" in row
    assert not row.get("can_recover")
    with txn(ctx) as c:
        assert tuple(c.execute("SELECT source_id,confirmed_at FROM download_matches").fetchone()) == (None, None)
        assert c.execute("SELECT count(*) FROM download_receipts WHERE event='checked_inventory'").fetchone()[0] == 1
    drain(ctx)
    assert saved(ctx, tid) == current and before == provider.calls


@pytest.mark.parametrize("bad", ["different_bytes","name","old","folder","account","service","lost_pin","lost_event",
                                 "not_visible","private","elsewhere","duplicate","offline","split","partial"])
def test_incomplete_or_changed_evidence_is_held(connected, bad):
    client, ctx, provider = connected
    task = uncertain(client, ctx, True, suffix="_LTX-C")
    seen = list(provider.calls)
    key = KEY+"_LTX-C"
    iid = _catalog(ctx, KEY)
    indexed_file(ctx, iid, KEY+"_LTX" if bad=="split" else key+("_A" if bad=="name" else ""),
                 size=8191 if bad=="different_bytes" else 8192, online=bad!="offline",
                 library="other" if bad=="elsewhere" else "sample")
    if bad == "split":
        indexed_file(ctx, iid, KEY+"-C", size=8192)
    with ctx.db.catalog_db() as cat:
        if bad=="old":
            cat.execute("UPDATE catalog_sources SET created_at='2000-01-01T00:00:00Z'")
        if bad=="partial":
            cat.execute("UPDATE catalog_sources SET file_path=file_path||'.part'")
        if bad=="duplicate":
            cat.execute("INSERT INTO catalog_sources(item_id,provider,external_id,library_key,file_path,file_size,"
                        "created_at,updated_at) SELECT item_id,provider,'other',library_key,file_path,file_size,"
                        "created_at,updated_at FROM catalog_sources")
    if bad=="private":
        ctx.smart_groups.get_hidden_item_ids=lambda **kw:{iid}
    if bad=="service":
        ctx.plugins._download_providers[LEFT]["revision"]="0"*64
    with txn(ctx) as c:
        if bad=="folder":
            c.execute("UPDATE download_inboxes SET root_digest='different'")
        if bad=="account":
            c.execute("UPDATE download_accounts SET account_ref='different'")
        if bad=="lost_pin":
            c.execute("DELETE FROM download_matches")
        if bad=="lost_event":
            c.execute("DELETE FROM download_receipts WHERE event='reserve'")
        if bad=="not_visible":
            c.execute("UPDATE users SET is_disabled=1 WHERE id=1")
    drain(ctx)
    assert saved(ctx, task["task_id"]) == task and provider.calls == seen



def test_natural_arrival_and_later_visibility_do_not_resubmit(connected):
    client, ctx, provider = connected
    item = uncertain(client, ctx, False)
    calls = list(provider.calls)
    drain(ctx)
    waiting = client.get(BASE, params={"tab": "review"}).json()["items"][0]
    assert waiting["auto_check"] and "没找到" in waiting["reason"]
    iid = _catalog(ctx, KEY)
    indexed_file(ctx, iid, KEY+"_LTX", online=False, size=8192)
    drain(ctx)
    assert saved(ctx, item["task_id"])["state"] == "needs_review"
    with ctx.db.catalog_db() as c:
        old = c.execute("SELECT max(seq) FROM inventory_changes").fetchone()[0]
        c.execute("UPDATE catalog_sources SET is_online=1 WHERE item_id=?", (iid,))
        seq = c.execute("SELECT max(seq) FROM inventory_changes").fetchone()[0]
        assert seq > old
        c.execute("UPDATE catalog_sources SET is_online=1 WHERE item_id=?", (iid,))
        assert c.execute("SELECT max(seq) FROM inventory_changes").fetchone()[0] == seq
    drain(ctx)
    with ctx.db.user_db() as c:
        assert c.execute("SELECT count(*) FROM download_inventory_reviews WHERE status='archived'").fetchone()[0] == 1
    group, = client.get(BASE+"/completed").json()["items"]
    cloud, = group["cloud"]
    assert cloud["receipt_uncertain"] and cloud["matched_item_id"] == iid and cloud["matched_source_id"]
    assert client.get(BASE+"/activity", params={"details":True}).json()["attention"] == 0
    for change in ["is_online=0", "is_online=1,file_size=55", "file_size=8192,file_path=file_path||'.other'"]:
        with ctx.db.catalog_db() as c:
            c.execute("UPDATE catalog_sources SET "+change+" WHERE item_id=?", (iid,))
        drain(ctx)
        info, = client.get(BASE, params={"tab":"completed"}).json()["items"]
        assert "matched_source_id" not in info and info["inventory_checked_at"] and not info["actions"]
        assert not client.get(BASE, params={"tab":"review"}).json()["items"]
    assert provider.calls == calls


@pytest.mark.parametrize("outcome", ["failed","downloaded"])
def test_later_reply_is_separate_from_inventory(connected, outcome):
    client, ctx, provider = connected
    t = uncertain(client, ctx, True)
    indexed_file(ctx, _catalog(ctx, KEY), KEY+"_LTX", size=8192)
    calls = len(provider.calls)
    drain(ctx)
    item = saved(ctx, t["task_id"])
    assert item["state"] == "completed" and len(provider.calls) == calls
    assert client.get(BASE, params={"tab":"completed"}).json()["items"][0]["actions"] == ["check"]
    with txn(ctx) as c:
        c.execute("DELETE FROM download_observations")
    provider.query = {k:t[k] for k in ("account_ref","remote_id","request_id","task_id")}
    provider.query["state"] = outcome
    result = ctx.downloads.change(1,t["task_id"], "check",item["revision"])
    assert result["remote_outcome"] == outcome and result["receipt_uncertain"] and not result["actions"]
    tray, = client.get(BASE + "/activity?details=true").json()["items"]
    assert ("网盘回报失败" if outcome == "failed" else "网盘已确认下载完成") in tray["status"]
    assert "回执未知" not in tray["detail"] and tray["progress"] is None
    assert len(provider.calls) == calls+1 and saved(ctx, t["task_id"]) == item
    with pytest.raises(ValueError):
        ctx.downloads.change(1,t["task_id"], "check",item["revision"])
    assert len(provider.calls) == calls+1



def test_restricted_selection_uses_pinned_proof_and_original_folder(scoped):
    client, ctx, _, _ = scoped
    grant(ctx)
    bind(client, RIGHT)
    pair_library(client, ctx, provider=RIGHT, key="manual")
    task = uncertain(client, ctx, False, restricted=True, uri=ed(KEY+"_LTX", 810000000))
    iid = _catalog(ctx, KEY)
    indexed_file(ctx, iid, KEY+"_LTX", size=810000000)
    drain(ctx)
    assert saved(ctx, task["task_id"])["issue"] == "owned_unconfirmed"
    assert client.get(BASE, params={"tab":"completed"}).json()["items"][0]["matched_item_id"] == iid
    grant(ctx, False)
    denied, = client.get(BASE, params={"tab":"completed"}).json()["items"]
    assert not denied.get("matched_item_id") and denied["inventory_checked_at"]


def test_revoke_grant_or_other_claim_blocks_local_archive(scoped):
    client, ctx, _, _ = scoped
    grant(ctx)
    bind(client, RIGHT)
    pair_library(client, ctx, provider=RIGHT, key="manual")
    task = uncertain(client, ctx, True, restricted=True, uri=ed(KEY+"_LTX", 810000000))
    indexed_file(ctx, _catalog(ctx, KEY), KEY+"_LTX", size=810000000)
    grant(ctx, False)
    drain(ctx)
    assert saved(ctx, task["task_id"]) == task


def test_files_before_unknown_with_multiple_states_and_repeated_reviews(connected):
    client, ctx, provider = connected
    tid = select(client, ctx, ed(KEY+"_restored"))
    task = step(ctx, tid)
    assert task["state"] == "submitted"
    indexed_file(ctx, _catalog(ctx,KEY), KEY+"_restored", size=8192)
    drain(ctx)
    assert not client.get(BASE, params={"tab":"completed"}).json()["items"]
    assert step(ctx, tid)["state"] == "running"
    provider.query = {"state":"uncertain"}
    with txn(ctx) as c:
        c.execute("DELETE FROM download_observations")
    t = step(ctx, tid)
    assert t["state"] == "needs_review" and t["progress"] == 44
    before = list(provider.calls)
    result = ctx.downloads.change(1,tid,"check",t["revision"])
    assert result["receipt_uncertain"] and result["progress"] is None
    assert not result.get("can_recover") and result["matched_source_id"]
    drain(ctx)
    assert len(provider.calls)==len(before)
    with pytest.raises(ValueError):
        ctx.downloads.change(1,tid,"check",t["revision"])
    with txn(ctx) as c:
        assert c.execute("SELECT count(*) FROM download_receipts WHERE event='checked_inventory'").fetchone()[0]==1


def test_cancel_and_prior_claim_do_not_reenter(connected):
    client, ctx, provider = connected
    t=uncertain(client,ctx,False)
    other=uncertain(client,ctx,True,key="STUDY-920")
    ctx.downloads.change(1,t["task_id"],"dismiss",t["revision"])
    indexed_file(ctx,_catalog(ctx,KEY),KEY+"_LTX",size=8192)
    indexed_file(ctx,_catalog(ctx,"STUDY-920"),"STUDY-920_LTX",size=8192)
    with ctx.db.catalog_db() as cat:
        source=cat.execute("SELECT id FROM catalog_sources WHERE file_path LIKE '%920%'").fetchone()[0]
    with txn(ctx) as c:
        c.execute("UPDATE download_matches SET source_id=?,confirmed_at='protected' WHERE task_id=?",
                  (source,t["task_id"]))
    before=list(provider.calls)
    drain(ctx)
    assert saved(ctx,t["task_id"])["state"]=="cancelled"
    assert saved(ctx,other["task_id"])["state"]=="needs_review"
    assert provider.calls==before


def test_interrupted_incremental_scan_no_page_or_replay(connected,monkeypatch):
    client, ctx, provider = connected
    tasks = []
    for n in range(10):
        key = f"STUDY-{n+790}"
        task = uncertain(client, ctx, n%2 == 0, key=key)
        tasks.append(task)
        if n != 3:
            indexed_file(ctx, _catalog(ctx, key), key+"_LTX", size=8192)
    before=list(provider.calls)
    with txn(ctx) as c:
        c.execute("DELETE FROM download_inventory_cursor")
        c.execute("DELETE FROM download_inventory_reviews")
    with ctx.db.catalog_db() as c:
        c.execute("DELETE FROM inventory_changes")
    assert ctx.downloads.reconciliation.tick(limit=1)
    with txn(ctx) as c:
        assert tuple(c.execute("SELECT history_id,history_done FROM download_inventory_cursor").fetchone())==(4,0)
    indexed_file(ctx, _catalog(ctx,"STUDY-793"), "STUDY-793_LTX",size=8192)
    resumed=reconcile.Reconciliation(ctx.downloads)
    resumed.start()
    try:
        until=time.monotonic()+15
        while time.monotonic()<until:
            with ctx.db.user_db() as c:
                if c.execute("SELECT count(*) FROM download_tasks WHERE state='completed'").fetchone()[0]==10:
                    break
            time.sleep(.1)
        else:pytest.fail("did not continue after restart")
    finally:resumed.close()
    with txn(ctx) as c:
        assert c.execute("SELECT history_done FROM download_inventory_cursor").fetchone()[0]
        assert c.execute("SELECT count(*) FROM download_receipts WHERE event='checked_inventory'").fetchone()[0]==10
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET is_online=0")
        c.execute("UPDATE catalog_sources SET is_online=1")
    # No completed history rescan even on another server start.
    def never(*args):
        raise AssertionError
    monkeypatch.setattr(reconcile,"inspect",never)
    drain(ctx)
    assert len(client.get(BASE,params={"tab":"completed","limit":3,"offset":6}).json()["items"])==3
    assert all(saved(ctx,t["task_id"])["revision"]==t["revision"]+1 for t in tasks)
    assert before==provider.calls



def test_worker_retries_only_failed_record_after_restart(connected, monkeypatch):
    client, ctx, provider = connected
    t = uncertain(client, ctx, True)
    indexed_file(ctx, _catalog(ctx, KEY), KEY+"_LTX", size=8192)
    calls = list(provider.calls)
    with monkeypatch.context() as patch:
        def problem(*args):
            raise TimeoutError
        patch.setattr(reconcile, "inspect", problem)
        ctx.downloads.reconciliation.tick()
    with txn(ctx) as c:
        state, faults, due = c.execute("SELECT status,failures,due FROM download_inventory_reviews").fetchone()
        assert state=="pending" and faults==1 and due>time.time()
        c.execute("UPDATE download_inventory_reviews SET due=0")
    reconcile.Reconciliation(ctx.downloads).tick()
    assert saved(ctx,t["task_id"])["issue"]=="owned_unconfirmed"
    assert calls==provider.calls


def test_late_correlation_and_manual_read_while_indexing(connected):
    client, ctx, provider = connected
    t = uncertain(client, ctx, True)
    entered, release = threading.Event(), threading.Event()
    record = ctx.plugins._download_providers[LEFT]
    calls = []
    def receiver(op, data):
        assert op=="query"
        calls.append(op)
        entered.set()
        assert release.wait(10)
        return dict(state="failed", **{k:data[k] for k in ("task_id","account_ref","request_id","remote_id")})
    record["handler"] = receiver
    tid = t["task_id"]
    with txn(ctx) as c:
        c.execute("DELETE FROM download_observations")
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as jobs:
        job = jobs.submit(ctx.downloads.change,1,tid,"check",t["revision"])
        try:
            assert entered.wait(10)
            indexed_file(ctx, _catalog(ctx,KEY),KEY+"_LTX",size=8192)
            drain(ctx)
            assert saved(ctx,tid)["state"]=="completed"
        finally:
            release.set()
        assert job.result(10)["remote_outcome"]=="failed"
    assert calls==["query"]
    with ctx.db.user_db() as c:
        assert c.execute("SELECT count(*) FROM download_receipts WHERE event='checked_inventory'").fetchone()[0]==1
        assert c.execute("SELECT outcome FROM download_inventory_reviews").fetchone()[0]=="failed"


@pytest.mark.parametrize("evidence",["magnet","replaced","disabled","cancel","reserved","retracted","earlier_channel"])
def test_one_identity_even_when_other_inputs_change(connected,evidence):
    client, ctx, provider = connected
    name=KEY+"_LTX"
    uri="magnet:?xt=urn:btih:"+"d"*40+"&dn="+name+".mp4&xl=8192"
    task=uncertain(client,ctx,True,uri=uri)
    iid=_catalog(ctx,KEY)
    indexed_file(ctx,iid,name,size=8192)
    seen=list(provider.calls)
    if evidence=="disabled":
        ctx.plugins._download_providers.clear()
    with txn(ctx) as c:
        if evidence=="replaced":
            c.execute("UPDATE download_destinations SET folder_id='b'")
        if evidence=="cancel":
            c.execute("INSERT INTO download_cancel_requests VALUES(?, 'old', 'cloud', 'unknown', 42)", (task["task_id"],))
        if evidence=="reserved":
            c.execute("DELETE FROM download_receipts WHERE event='reserve'")
        if evidence=="retracted":
            c.execute("UPDATE download_tasks SET migration_hold=1")
        if evidence=="earlier_channel":
            c.execute("UPDATE download_tasks SET legacy_order=27")
    drain(ctx)
    current=saved(ctx,task["task_id"])
    assert current["state"]==("completed" if evidence=="magnet" else "needs_review")
    assert seen==provider.calls


def test_archived_shortcut_is_private_and_rechecks_current_visibility(connected, monkeypatch):
    client, ctx, provider = connected
    t = uncertain(client, ctx, True)
    iid = _catalog(ctx, KEY)
    indexed_file(ctx, iid, KEY+"_LTX", size=8192)
    drain(ctx)
    seen = list(provider.calls)
    url = BASE + "/tasks/" + t["task_id"] + "/inventory-match"
    matched = client.get(url).json()
    assert set(matched) == {"item_id", "source_id"} and matched["item_id"] == iid
    other = viewer(client)
    denied = client.get(url, headers=other)
    assert denied.status_code == 403 or denied.json() == {}
    with txn(ctx) as c:
        c.execute("UPDATE users SET can_download=1 WHERE username='viewer'")
    assert client.get(url, headers=other).json() == {}
    assert not client.get(BASE + "/completed", headers=other).json()["items"]
    assert not client.get(BASE + "?tab=all", headers=other).json()["items"]
    assert not client.get(BASE + "/activity?details=true", headers=other).json()["items"]
    entry, = client.get(BASE + "?tab=completed").json()["items"]
    stamp = entry["inventory_checked_at"]
    monkeypatch.setattr(ctx.smart_groups,"get_hidden_item_ids",lambda **kw:{iid})
    assert client.get(url).json() == {}
    assert not client.get(BASE + "/completed").json()["items"]
    entry, = client.get(BASE + "?tab=completed").json()["items"]
    assert "matched_source_id" not in entry and entry["inventory_checked_at"] == stamp
    assert "matched_item_id" not in entry and not entry["actions"]
    tray, = client.get(BASE + "/activity?details=true").json()["items"]
    assert "曾核实入库" in tray["status"] and not tray["problem"]
    monkeypatch.setattr(ctx.smart_groups,"get_hidden_item_ids",lambda **kw:set())
    assert client.get(url).json() == matched
    with txn(ctx) as c:
        c.execute("UPDATE download_accounts SET account_ref='switched'")
    assert client.get(url).json() == {}
    entry, = client.get(BASE + "?tab=completed").json()["items"]
    assert not entry["actions"] and "matched_item_id" not in entry
    assert seen == provider.calls


def test_bounded_local_recheck_after_account_restored_without_new_file(connected):
    client, ctx, provider = connected
    t = uncertain(client,ctx,False)
    indexed_file(ctx, _catalog(ctx,KEY), KEY+"_LTX", size=8192)
    seen = list(provider.calls)
    with txn(ctx) as c:
        c.execute("UPDATE download_accounts SET account_ref='other'")
    drain(ctx)
    assert saved(ctx,t["task_id"]) == t
    with txn(ctx) as c:
        reason, due = c.execute("SELECT reason,due FROM download_inventory_reviews").fetchone()
        assert reason == "binding" and due > int(time.time())+800
        c.execute("UPDATE download_accounts SET account_ref=?", (t["account_ref"],))
    drain(ctx)
    assert saved(ctx,t["task_id"]) == t
    with txn(ctx) as c:
        c.execute("UPDATE download_inventory_reviews SET due=1")
    drain(ctx)
    assert saved(ctx,t["task_id"])["issue"] == "owned_unconfirmed"
    assert seen == provider.calls


@pytest.mark.parametrize("case", [
    "lost", "named", "exact_and_alias", "different_size", "sample", "other_number", "split", "tiny",
    "conflict", "earlier", "offline", "no_label", "wrong_leaf", "foreign_folder", "claimed",
])
def test_history_directory_magnets_only_satisfy_unique_edition(connected, case):
    client, ctx, provider = connected
    title = KEY + "_LTX" + (".mp4" if case in ("named", "exact_and_alias") else "")
    if case == "no_label":
        title = KEY
    uri = "magnet:?xt=urn:btih:" + "d" * 40 + "&dn=" + title
    if case == "different_size":
        uri += ".mp4&xl=1234"
    task = uncertain(client, ctx, case != "lost", uri=uri)
    tid = task["task_id"]
    calls = list(provider.calls)
    iid = _catalog(ctx, KEY)
    leaf = "release_" + KEY + "_LTX"
    if case in ("sample", "other_number", "split"):
        leaf += {"sample": "_sample", "other_number": "_DOC-765", "split": "_CD1"}[case]
    if case == "wrong_leaf":
        leaf = "other_LTX"
    indexed_file(ctx, iid, leaf, size=500 if case == "tiny" else 2**29,
                 online=case != "offline", library="wrong" if case == "foreign_folder" else "sample")
    if case == "exact_and_alias":
        indexed_file(ctx, iid, KEY + "_LTX", size=2**29)
    if case == "conflict":
        indexed_file(ctx, iid, "copy_" + leaf, size=2**29)
    if case == "earlier":
        with ctx.db.catalog_db() as cat:
            cat.execute("UPDATE catalog_sources SET created_at='2001-01-01T00:00:00Z'")
    with txn(ctx) as c:
        if case == "claimed":
            c.execute("UPDATE download_matches SET source_id=1 WHERE task_id=?", (tid,))
        c.execute("UPDATE download_inventory_reviews SET status='waiting',reason='intent',rule=1")
        c.execute("DELETE FROM download_inventory_cursor")
        c.execute("INSERT INTO download_inventory_cursor(rule,history_through,history_done) VALUES(1,999,1)")
    drain(ctx)
    current = saved(ctx, tid)
    if case in ("lost", "named"):
        assert (current["state"], current["issue"]) == ("completed", "owned_unconfirmed")
        assert current["remote_id"] == task["remote_id"]
        assert client.get(BASE, params={"tab":"completed"}).json()["items"][0]["receipt_uncertain"]
    else:
        assert current["state"] == "needs_review"
    assert calls == provider.calls


def test_review_filters_count_before_paging_and_only_current_revision(connected):
    client, ctx, provider = connected
    with txn(ctx) as c:
        for n in range(36):
            row = q.enqueue(c, dict(user_id=1, canonical_key=f"DOC-{300+n}", provider=LEFT,
                                    source="manual", destination_key="manual", uri=ed(f"DOC-{300+n}")),
                            origin="example", provider_plugin="example-"+LEFT)
            t = q.get_task(c, 1, row["task_id"])
            q.update(c, t, "sample", state="failed" if n == 35 else "needs_review",
                     request_id=f"order{n}", remote_id=f"remote{n}" if n >= 7 else "")
            c.execute("UPDATE download_inventory_reviews SET status='waiting',reason=?,revision=revision-? "
                      "WHERE task_id=?", ("missing" if n <= 12 else "name", int(n == 12), row["task_id"]))
    before = list(provider.calls)
    for key, count in (("waiting", 12), ("manual", 23), ("failed", 1)):
        page = client.get(BASE, params=dict(tab="review", queue="review-"+key, limit=1, offset=count-1)).json()
        assert page["counts"]["review"] == 36 and page["total"] == count
        assert page["review_counts"] == {"waiting":12, "manual":23, "failed":1}
        assert len(page["items"]) == 1 and page["items"][0]["review_kind"] == key
        assert "remote_id" not in page["items"][0]
    assert client.get(BASE+"/choices").json()["review_counts"] == page["review_counts"]
    assert client.get(BASE, params=dict(tab="review", queue="review-unknown")).status_code >= 400
    assert before == provider.calls
