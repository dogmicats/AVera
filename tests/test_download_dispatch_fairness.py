"""Regression tests for N35: tracked query round-robin fairness and unblocked send priority."""
from __future__ import annotations

import secrets
import time

from server.db.connection import utc_now_iso
from server.downloads import queue as q
from test_download_center import LEFT, attach, api, connect


def _insert_task(ctx, *, idx: int, state: str, issue: str = "", checked_at: int = 0, not_before: int = 0, target_mark: str = "", upgrade_grant: str = ""):
    now = utc_now_iso()
    tid = f"task-{idx:03d}"
    ck = f"FAIR-{idx:03d}"
    uri = f"magnet:?xt=urn:btih:{idx:040x}"
    rid = q.resource_key(uri)
    with ctx.db.user_db() as c:
        c.execute(
            "INSERT INTO download_tasks("
            "user_id,task_id,work_key,canonical_key,resource_id,uri,provider,provider_plugin,"
            "destination_key,destination_label,origin,source_ref,sources_json,title,state,"
            "priority,paused,migration_hold,created_at,updated_at,revision,progress,not_before,"
            "request_id,remote_id,account_ref,folder_id,checked_at,issue,target_mark,upgrade_grant"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                1, tid, q.work_key(ck), ck, rid, uri, LEFT, "example-" + LEFT,
                "default", "已选目录", "pool", f"src-{idx}", "[]", ck, state,
                0, 0, 0, now, now, 1, 0, not_before,
                f"req-{idx}" if state in ("submitted", "running", "downloaded") else "",
                f"rem-{idx}" if state in ("submitted", "running", "downloaded") else "",
                "original-1" if state in ("submitted", "running", "downloaded") else "",
                "6" if state in ("submitted", "running", "downloaded") else "",
                checked_at, issue, target_mark, upgrade_grant,
            ),
        )
    return tid


def test_tracked_tasks_round_robin_without_starving_newer_tasks(api):
    client, ctx = api
    handler = attach(ctx, LEFT)
    handler.query = dict(state="submitted", progress=10)
    connect(client, LEFT)
    handler.calls.clear()
    ctx.downloads.dispatch.enabled = True
    ctx.downloads.dispatch.upgrades_only = False

    # Seed 8 submitted tasks on the same provider (oldest 4 have checked_at=100, newest 4 have checked_at=0)
    for i in range(1, 9):
        _insert_task(ctx, idx=i, state="submitted", checked_at=100 if i <= 4 else 0, not_before=0)

    # First tick must pick the 4 least-recently-checked tasks (#5..#8), NOT keep repeating #1..#4!
    ran1 = ctx.downloads.dispatch.tick()
    assert ran1 == 4
    queried1 = [p["task_id"] for op, p in handler.calls if op == "query"]
    assert set(queried1) == {"task-005", "task-006", "task-007", "task-008"}

    # Even if #5..#8 become due again immediately, their newer checked_at means #1..#4 go next!
    with ctx.db.user_db() as c:
        c.execute("UPDATE download_tasks SET not_before=0")
    handler.calls.clear()
    ran2 = ctx.downloads.dispatch.tick()
    assert ran2 == 4
    queried2 = [p["task_id"] for op, p in handler.calls if op == "query"]
    assert set(queried2) == {"task-001", "task-002", "task-003", "task-004"}


def test_stalled_upgrade_wait_does_not_block_ready_queued_send_on_same_provider(api):
    client, ctx = api
    handler = attach(ctx, LEFT)
    connect(client, LEFT)
    handler.calls.clear()
    ctx.downloads.dispatch.enabled = True
    ctx.downloads.dispatch.upgrades_only = False

    # Older task (#1) is stuck in upgrade_wait; newer task (#2) is an unblocked queued download
    _insert_task(ctx, idx=1, state="waiting_quota", issue="upgrade_wait", checked_at=10, not_before=0, target_mark="LTX", upgrade_grant="g-1")
    _insert_task(ctx, idx=2, state="queued", issue="", checked_at=0, not_before=0)

    ran = ctx.downloads.dispatch.tick()
    assert ran == 1
    submitted = [p["task_id"] for op, p in handler.calls if op == "submit"]
    assert submitted == ["task-002"]
