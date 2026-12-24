"""Downloads Center HTTP regression tests with isolated SQLite and simulated receivers."""
import datetime as dt
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from server.downloads import queue
from test_download_arrivals import received
from test_download_center import (BASE, ED, LEFT, RIGHT, _catalog, api, attach, connect, indexed_file,
                                  now, pair_library, put, txn)
from test_download_intents import confirm, planned
from test_download_order_routes import change, incoming, prepare as prepare_routes
from test_download_selection import scoped, sent, wake
from test_local_copies import BASE as LOCAL, accept, finish, prepare, sample, select

COMPLETED = BASE + "/completed"
TITLE = "Studio - ExampleArtist - A Day By The River"


def creator(client, ctx, title=TITLE):
    remote = attach(ctx)
    connect(client)
    other = pair_library(client, ctx, library="creator", root="/creator")
    pair_library(client, ctx)
    link = ED.replace("sample.mkv", title + ".mkv")
    task = put(ctx, ck="RESOURCE:" + queue.resource_key(link).upper(), link=link, title=title)
    assert now(ctx, task)["state"] == "submitted"
    remote.query = {"state": "downloaded"}
    assert now(ctx, task)["state"] == "downloaded"
    iid = _catalog(ctx, "NONSTD-ABCDEF123456")
    with ctx.db.catalog_db() as cat:
        cat.execute("UPDATE catalog_items SET content_type='cn_selfie',number='',title='河边的一天 [4K].mp4' "
                    "WHERE id=?", (iid,))
    return remote, other, iid


@pytest.mark.parametrize("path", ["studio.ExampleArtist_a_day-by-the-river", TITLE + " [1080p]/main"])
def test_creator_indexes_unique_visible_file_in_other_mount(api, monkeypatch, path):
    client, ctx = api
    remote, other, iid = creator(client, ctx)
    before = list(remote.calls)
    sid = indexed_file(ctx, iid, path, library="creator")
    assert client.get(COMPLETED).json() == {"items": [], "total": 0}
    assert ctx.downloads.dispatch.reconcile_indexed() == 1
    assert ctx.downloads.dispatch.reconcile_indexed() == 0
    with txn(ctx) as c:
        assert tuple(c.execute("SELECT library_id,source_id FROM download_matches").fetchone()) == (other, sid)
    group, = client.get(COMPLETED, params={"q": "河边", "scope": "cloud"}).json()["items"]
    assert group["item_id"] == iid and group["display_title"] == "河边的一天"
    assert group["cloud"][0]["matched_source_id"] == sid
    assert client.get(COMPLETED + "?q=EXAMPLEartist").json()["total"] == 1
    assert client.get(COMPLETED + "?q=EXAMPLEartist&offset=1").json() == {"items": [], "total": 1}
    assert client.get(COMPLETED + "?scope=local").json()["total"] == 0
    monkeypatch.setattr(ctx.smart_groups, "get_hidden_item_ids", lambda **_: {iid})
    assert client.get(COMPLETED).json() == {"items": [], "total": 0}
    assert remote.calls == before


def test_creator_multifile_pack_uses_largest_file(api):
    client, ctx = api
    title = TITLE + " (6V)"
    remote, _, iid = creator(client, ctx, title)
    small = indexed_file(ctx, iid, TITLE + " (6V)/one", library="creator", size=200)
    large = indexed_file(ctx, iid, TITLE + " (6V)/two", library="creator", size=600)
    assert ctx.downloads.dispatch.reconcile_indexed() == 1
    with txn(ctx) as c:
        assert c.execute("SELECT source_id FROM download_matches").fetchone()[0] == large
    assert small != large


@pytest.mark.parametrize("fault", ["short", "ambiguous", "hidden", "offline", "older", "different", "claimed"])
def test_creator_does_not_guess(api, monkeypatch, fault):
    client, ctx = api
    title = "short name" if fault == "short" else TITLE
    _, _, iid = creator(client, ctx, title)
    name = title + (" Part 2" if fault == "different" else "")
    sid = indexed_file(ctx, iid, name, library="creator", online=fault != "offline")
    if fault == "ambiguous":
        other_iid = _catalog(ctx, "NONSTD-OTHER987654")
        indexed_file(ctx, other_iid, name)
    if fault == "hidden":
        monkeypatch.setattr(ctx.smart_groups, "get_hidden_item_ids", lambda **_: {iid})
    if fault == "older":
        with ctx.db.catalog_db() as cat:
            cat.execute("UPDATE catalog_sources SET created_at='2000-01-01T00:00:00Z'")
    if fault == "claimed":
        previous = put(ctx, ck="OLDER-003")
        with txn(ctx) as c:
            c.execute("INSERT INTO download_matches(task_id,user_id,library_id,root_digest,source_id) "
                      "VALUES(?,1,1,'old',?)", (previous["task_id"], sid))
            c.execute("UPDATE download_tasks SET state='completed' WHERE task_id=?", (previous["task_id"],))
    assert ctx.downloads.dispatch.reconcile_indexed() == 0
    assert client.get(BASE).json()["items"][0]["state"] == "downloaded"


def age(ctx, hours):
    stamp = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).isoformat()
    with txn(ctx) as c:
        c.execute("UPDATE download_receipts SET occurred_at=? WHERE state='downloaded'", (stamp,))


@pytest.mark.parametrize("outcome", ["dismiss", "arrive"])
def test_missing_after_two_hours_is_manual_and_check_is_inventory_only(api, tmp_path, outcome):
    client, ctx = api
    remote, task, iid = received(client, ctx, mapped=False)
    pair_library(client, ctx, library="before", root=str(tmp_path))
    path = BASE + "/tasks/" + task["task_id"]
    calls = list(remote.calls)
    age(ctx, 1.99)
    assert now(ctx, task)["state"] == "downloaded"
    age(ctx, 2.01)
    if outcome == "dismiss":
        assert client.post(BASE + "/review/batch", json={"action": "recheck_all"}).json()["still_review"] == 1
    else:
        assert now(ctx, task)["state"] == "needs_review"
    ctx.downloads.reconciliation.tick()
    result = client.get(BASE + "?tab=review").json()
    card, = result["items"]
    assert result["counts"] == {"all": 1, "review": 1, "active": 0, "completed": 0}
    assert card["review_kind"] == "manual" and card["actions"] == ["check", "dismiss"]
    assert "云盘已回报完成超过 2 小时，但挂载目录中未发现对应文件" in card["reason"]
    assert client.get(COMPLETED).json()["total"] == 0
    body = dict(action="check", revision=card["revision"])
    assert client.post(path, json=body).json()["state"] == "needs_review"
    if outcome == "dismiss":
        assert client.post(path, json=dict(body, action="dismiss")).json()["state"] == "cancelled"
        assert client.post(path, json=body).status_code == 409
    else:
        sid = indexed_file(ctx, iid, "late_restored", library="before")
        with ctx.db.catalog_db() as cat:
            cat.execute("UPDATE catalog_sources SET file_path=? WHERE id=?", (str(tmp_path / "late_restored.mp4"), sid))
        with ThreadPoolExecutor(2) as pool:
            statuses = list(pool.map(lambda _: client.post(path, json=body).status_code, range(2)))
        assert sorted(statuses) == [200, 409]
        assert client.get(COMPLETED).json()["total"] == 1
    assert remote.calls == calls


def test_wrong_edition_keeps_arrival_review_and_active_sort_precedes_paging(api):
    client, ctx = api
    _, task, iid = received(client, ctx)
    age(ctx, 25)
    indexed_file(ctx, iid, "plain", library="before")
    assert now(ctx, task)["state"] == "downloaded"
    running = put(ctx, ck="LIVE-002")
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET priority=100 WHERE state='downloaded'")
        c.execute("UPDATE download_tasks SET state='running',progress=67 WHERE task_id=?", (running["task_id"],))
    page = client.get(BASE + "?limit=1").json()
    assert page["total"] == 2 and page["items"][0]["progress"] == 67
    assert client.get(BASE + "?limit=1&offset=1").json()["items"][0]["can_confirm_arrival"]
    assert client.get(COMPLETED).json()["total"] == 0


def test_missing_without_catalog_item_uses_updated_at_after_valid_mapping(api, tmp_path):
    client, ctx = api
    remote, task, iid = received(client, ctx, mapped=False)
    calls = list(remote.calls)
    with ctx.db.catalog_db() as cat:
        cat.execute("DELETE FROM catalog_items WHERE id=?", (iid,))
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET updated_at='2000-01-01T00:00:00Z'")
    assert now(ctx, task)["state"] == "downloaded"
    pair_library(client, ctx, root=str(tmp_path))
    assert now(ctx, task)["issue"] == "library_missing"
    card, = client.get(BASE + "?tab=review").json()["items"]
    assert card["state"] == "needs_review" and remote.calls == calls


def test_verified_local_supersedes_only_older_related_cancellations(api, tmp_path, sample):
    client, ctx = api
    _, _, iid, sid = prepare(api, tmp_path, sample)
    accept(client, select(client, iid, sid))
    ready = finish(ctx, iid)
    assert ready["state"] == "ready"
    with txn(ctx) as c:
        for label, src, target, year in [
            ("old-source", sid, "different", "2000"), ("old-target", sid + 20, "to", "2000"),
            ("unrelated", sid + 20, "different", "2000"), ("newer", sid, "to", "2999"),
        ]:
            c.execute("INSERT INTO local_copy_jobs(job_id,identity,user_id,item_id,source_id,target_key,"
                      "choice,label,title,target_name,state,created_at,updated_at) "
                      "VALUES(?,?,1,?,?,?,'',?,'','Local','cancelled',?,?)",
                      (label, label, iid, src, target, label, year, year))
    data = client.get(LOCAL).json()
    assert data["counts"]["all"] == len(data["jobs"]) == 3 and data["counts"]["ready"] == 1
    assert {j["label"] for j in data["jobs"] if j["state"] == "cancelled"} == {"unrelated", "newer"}
    assert client.get(LOCAL + "?q=old-").json()["counts"]["all"] == 0
    assert len(client.get(LOCAL, params={"item_id": iid}).json()["jobs"]) == 5
    assert client.get(COMPLETED + "?scope=cloud").json()["total"] == 0
    group, = client.get(COMPLETED + "?scope=local&q=demo-284").json()["items"]
    assert group["item_id"] == iid and group["display_title"]
    assert client.get(COMPLETED + "?scope=other").status_code == 422
    with ctx.db.catalog_db() as cat:
        cat.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (ready["local_source_id"],))
    assert client.get(LOCAL).json()["counts"]["all"] == 5
    assert client.get(COMPLETED).json()["total"] == 0


def test_waiting_quota_provider_does_not_need_rotation_support(api):
    client, ctx = api
    attach(ctx)
    remote = attach(ctx, "115")
    connect(client, "115")
    with txn(ctx) as c:
        c.execute("UPDATE download_accounts SET state='waiting_quota' WHERE provider='115'")
    put(ctx, provider="115")
    put(ctx, ck="WAIT-002", link=ED, provider="115")
    before = list(remote.calls)
    data = client.get(BASE + "?limit=1").json()
    assert {p["id"] for p in data["providers"]} == {LEFT, "115"}
    lanes = {lane["provider"]: lane for lane in data["schedule"]["lanes"]}
    assert lanes.keys() == {LEFT, "115"} and lanes["115"]["waiting_quota"] == 2
    assert (lanes["115"]["busy"], lanes["115"]["waiting"]) == (0, 2)
    assert lanes["115"]["state"] == "waiting_quota" and not lanes["115"]["available"]
    ctx.downloads.dispatch.upgrades_only = True
    scoped = client.get(BASE + "?tab=review").json()
    status, = scoped["providers"]
    assert status["id"] == "115" and status["status_only"] and not status["destinations"]
    lanes = {lane["provider"]: lane for lane in scoped["schedule"]["lanes"]}
    assert lanes.keys() == {LEFT, "115"} and lanes["115"]["task_counts"] == {"waiting_quota": 2}
    assert remote.calls == before


def submitted(scoped):
    client, ctx, primary, _ = scoped
    backup = prepare_routes(client, ctx)
    change(ctx, editions={})
    draft = incoming(client, "DOC-333", LEFT, "b")
    task = confirm(client, draft, planned(client, draft)).json()["task"]
    wake(ctx)
    with txn(ctx) as c:
        c.execute("UPDATE download_accounts SET state='waiting_quota' WHERE provider=?", (RIGHT,))
        task = queue.get_task(c, 1, task["task_id"])
    assert task["state"] == "submitted" and len(sent(primary)) == 1
    return task, backup


@pytest.mark.parametrize("issue", ["remote_failed", "remote_timeout", "remote_deleted"])
def test_async_failure_switches_once_and_waits_for_quota(scoped, issue):
    client, ctx, primary, _ = scoped
    task, backup = submitted(scoped)
    primary.query = dict(state="failed", remote_id=task["remote_id"], issue=issue)
    moved = now(ctx, task)
    assert (moved["provider"], moved["state"], moved["task_id"]) == (RIGHT, "waiting_quota", task["task_id"])
    assert not moved["request_id"] and not moved["remote_id"] and moved["progress"] is None
    with txn(ctx) as c:
        digest, = c.execute("SELECT rejected_digest FROM download_order_routes").fetchone()
        assert digest and c.execute("SELECT count(*) FROM download_tasks").fetchone()[0] == 1
        assert not c.execute("SELECT 1 FROM download_observations").fetchone()
        c.execute("UPDATE download_accounts SET state='ready' WHERE provider=?", (RIGHT,))
    wake(ctx)
    assert len(sent(primary)) == len(sent(backup)) == 1
    backup.query = dict(primary.query)
    assert now(ctx, moved)["state"] == "failed"
    assert client.post(BASE + "/review/batch", json={"action": "move_to_backup"}).json()["moved"] == 0
    with txn(ctx) as c:
        assert c.execute("SELECT rejected_digest FROM download_order_routes").fetchone()[0] == digest


@pytest.mark.parametrize("fault", ["unknown", "mismatch", "missing_id", "cancelled", "pending", "folder", "account"])
def test_uncertain_or_changed_receiver_never_moves(scoped, fault):
    client, ctx, primary, _ = scoped
    task, backup = submitted(scoped)
    primary.query = dict(state="failed", issue="remote_timeout", remote_id=task["remote_id"])
    if fault == "unknown":
        primary.query["issue"] = "invalid"
    elif fault == "mismatch":
        primary.query["remote_id"] = "other"
    elif fault == "missing_id":
        del primary.query["remote_id"]
    elif fault == "cancelled":
        primary.query["issue"] = "remote_cancelled"
    elif fault == "pending":
        primary.query["retry_pending"] = True
    elif fault == "folder":
        with txn(ctx) as c:
            c.execute("UPDATE download_destinations SET folder_id='other' WHERE provider=?", (RIGHT,))
    else:
        with txn(ctx) as c:
            c.execute("UPDATE download_accounts SET account_ref='other' WHERE provider=?", (RIGHT,))
    assert now(ctx, task)["provider"] == LEFT
    assert client.post(BASE + "/review/batch", json={"action": "move_to_backup"}).json()["moved"] == 0
    assert not sent(backup)
    with txn(ctx) as c:
        assert not c.execute("SELECT rejected_digest FROM download_order_routes").fetchone()[0]


@pytest.mark.parametrize("stale", [True, False])
def test_manual_backup_batch_and_single_compete_for_same_receipt(scoped, tmp_path, stale):
    client, ctx, primary, _ = scoped
    task, backup = submitted(scoped)
    if stale:
        pair_library(client, ctx, key="manual", root=str(tmp_path))
        primary.query = dict(state="downloaded", remote_id=task["remote_id"])
        assert now(ctx, task)["state"] == "downloaded"
        age(ctx, 3)
        task = now(ctx, task)
        assert task["state"] == "needs_review" and task["issue"] == "library_missing"
    else:
        with txn(ctx) as c:
            task = queue.update(c, task, "refresh", state="failed", issue="remote_deleted")
    card, = client.get(BASE + "?tab=review").json()["items"]
    assert card["can_move_to_backup"] and card["provider"] == LEFT
    path = BASE + "/tasks/" + task["task_id"]
    body = dict(action="move_to_backup", revision=task["revision"])
    assert client.post(path, json=dict(body, revision=1)).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        one = pool.submit(client.post, path, json=body)
        batch = pool.submit(client.post, BASE + "/review/batch", json={"action": "move_to_backup"})
        assert int(one.result().is_success) + batch.result().json()["moved"] == 1
    with txn(ctx) as c:
        updated = queue.get_task(c, 1, task["task_id"])
        assert updated["provider"] == RIGHT and updated["state"] == "waiting_quota"
        assert c.execute("SELECT count(*) FROM download_receipts WHERE event='backup_after_stop'").fetchone()[0] == 1
    assert not sent(backup)


@pytest.mark.parametrize("trigger", ["submit", "query", "check", "recheck_all"])
def test_inbox_scan_discovers_actual_file_before_match(api, tmp_path, monkeypatch, trigger):
    client, ctx = api
    remote = attach(ctx)
    connect(client)
    root = tmp_path / "mount"
    root.mkdir()
    pair_library(client, ctx, root=str(root))
    monkeypatch.setattr(ctx.ingest_pipeline, "start_worker", lambda: None)
    task = put(ctx, ck="PRED-823", link=ED.replace("sample", "PRED-823-LTX"))
    if trigger == "submit":
        remote.result = dict(state="downloaded", remote_id="remote-1")
    else:
        assert now(ctx, task)["state"] == "submitted"
        remote.query = dict(state="downloaded", remote_id="remote-1")
    if trigger in ("check", "recheck_all"):
        task = now(ctx, task)
        assert task["state"] == "downloaded"
        ctx.ingest_pipeline._arrival_cache.clear()
    folder = root / "PRED-823-LTX"
    folder.mkdir()
    (folder / "PRED-823-LTX.mp4").write_bytes(b"x" * 8192)
    (root / "OTHER-777.mp4").write_bytes(b"unrelated")
    if trigger == "recheck_all":
        assert client.post(BASE + "/review/batch", json={"action": trigger}).json()["completed"] == 1
    elif trigger == "check":
        result = client.post(BASE + "/tasks/" + task["task_id"], json=dict(action="check", revision=task["revision"]))
        assert result.json()["state"] == "completed"
    else:
        assert now(ctx, task)["state"] == "completed"
    with ctx.db.catalog_db() as c:
        assert [r[0] for r in c.execute("SELECT canonical_key FROM catalog_items")] == ["PRED-823"]
    assert len(sent(remote)) == 1


def test_offline_mount_never_graduates_and_batch_dismisses_only_confirmed_missing(api, tmp_path):
    client, ctx = api
    _, task, _ = received(client, ctx, mapped=False)
    root = tmp_path / "missing"
    pair_library(client, ctx, root=str(root))
    age(ctx, 3)
    assert now(ctx, task)["state"] == "downloaded"
    root.mkdir()
    ctx.ingest_pipeline._arrival_cache.clear()
    assert now(ctx, task)["issue"] == "library_missing"
    other = put(ctx, ck="OTHER-123")
    with txn(ctx) as c:
        queue.update(c, queue.get_task(c, 1, other["task_id"]), "refresh", state="needs_review")
    assert client.post(BASE + "/review/batch", json={"action": "dismiss_failed"}).json()["dismissed"] == 1
    with txn(ctx) as c:
        assert queue.get_task(c, 1, other["task_id"])["state"] == "needs_review"
        assert queue.get_task(c, 1, task["task_id"])["state"] == "cancelled"


def test_idle_lane_and_mixed_waits_without_sample(api):
    client, ctx = api
    attach(ctx)
    connect(client)
    lane, = client.get(BASE).json()["schedule"]["lanes"]
    assert (lane["busy"], lane["waiting"], lane["waiting_quota"]) == (0, 0, 0)
    for n, state in enumerate(("queued", "waiting_quota", "submitted", "downloaded", "failed")):
        task = put(ctx, ck=f"DOC-33{n}", link=ED.replace("c" * 32, str(n) * 32))
        with txn(ctx) as c:
            c.execute("UPDATE download_tasks SET state=? WHERE task_id=?", (state, task["task_id"]))
    lane, = client.get(BASE).json()["schedule"]["lanes"]
    assert (lane["busy"], lane["waiting"], lane["waiting_quota"]) == (0, 3, 1)


def test_throttled_batch_scans_mount_once_and_ignores_unrelated_files(api, tmp_path, monkeypatch):
    client, ctx = api
    root = tmp_path / "mount"
    root.mkdir()
    remote = attach(ctx)
    connect(client)
    pair_library(client, ctx, root=str(root))
    original = os.scandir
    reads = []

    def count(path):
        if str(path) == str(root):
            reads.append(path)
        return original(path)

    monkeypatch.setattr(os, "scandir", count)
    for n in range(2):
        remote.result = dict(state="downloaded", remote_id=f"id-{n}")
        task = put(ctx, ck=f"DOC-33{n}", link=ED.replace("c" * 32, str(n) * 32))
        assert now(ctx, task)["state"] == "downloaded"
    assert client.post(BASE + "/review/batch", json={"action": "recheck_all"}).json()["completed"] == 0
    assert len(reads) == 1


def test_batch_moves_only_confirmed_failed_order_and_rechecks_binding(scoped):
    client, ctx, primary, _ = scoped
    task, backup = submitted(scoped)
    with txn(ctx) as c:
        queue.update(c, task, "refresh", state="failed", issue="remote_timeout")
    path = BASE + "/review/batch"
    body = {"action": "move_to_backup"}
    assert client.post(path, json=body).json() == dict(body, moved=1, skipped=0)
    assert client.post(path, json=body).json() == dict(body, moved=0, skipped=0)
    assert not sent(backup) and len(sent(primary)) == 1


@pytest.mark.parametrize("status", ["pending", "unknown", "confirmed", "downloaded"])
def test_missing_backup_checks_cancel_status_and_counts_all_pages(scoped, tmp_path, status):
    client, ctx, primary, _ = scoped
    task, backup = submitted(scoped)
    pair_library(client, ctx, key="manual", root=str(tmp_path))
    primary.query = dict(state="downloaded", remote_id=task["remote_id"])
    assert now(ctx, task)["state"] == "downloaded"
    age(ctx, 3)
    assert now(ctx, task)["issue"] == "library_missing"
    failed = put(ctx, ck="OTHER-443")
    unproven = put(ctx, ck="OTHER-444", link=ED.replace("c" * 32, "e" * 32))
    with txn(ctx) as c:
        c.execute("INSERT INTO download_cancel_requests VALUES(?,?,?,?,?)",
                  (task["task_id"], "old", "cloud", status, 1))
        queue.update(c, queue.get_task(c, 1, failed["task_id"]), "refresh", state="failed")
        queue.update(c, queue.get_task(c, 1, unproven["task_id"]), "refresh",
                     state="needs_review", issue="library_missing")
    eligible = status in ("confirmed", "downloaded")
    page = client.get(BASE + "?tab=review&limit=1&offset=3").json()
    assert not page["items"] and page["clearable_review_count"] == 2
    assert page["backup_candidates"] == int(eligible)
    rows = client.get(BASE + "?tab=review").json()["items"]
    assert sum(r["can_move_to_backup"] for r in rows) == int(eligible)
    moved = client.post(BASE + "/review/batch", json={"action": "move_to_backup"}).json()["moved"]
    assert moved == int(eligible) and not sent(backup)
    assert client.get(BASE).json()["clearable_review_count"] == 2 - moved
    assert client.post(BASE + "/review/batch", json={"action": "dismiss_failed"}).json()["dismissed"] == 2 - moved
