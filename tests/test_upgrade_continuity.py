"""Exercise handoff on the current app, with local-only subscriptions and receivers."""
from __future__ import annotations

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace

import pytest

from deploy.upgrade.activity import in_flight
from deploy.upgrade.reconcile import ReconciliationError, capture_basis, verify_reconciliation
from deploy.upgrade.snapshot import capture_pair, verify_pair
from server.downloads import reconcile, rotation
from server.ingest import source_changes
from server.plugins.manager import PluginManager
from test_download_receipt_inventory import KEY, _catalog, connected, drain, indexed_file, saved, uncertain
from test_d2_rotation import setup_orders
from test_download_selection import scoped, sent
from test_subscription_inventory import api
from test_upgrade_activity import _client, gate_for
from test_work_source_sync import Source, check_no_sends, envelope, work


def test_gallery_worker_and_evidence_are_protected_during_update(api, tmp_path, monkeypatch):
    _, ctx = api
    service = ctx.gallery_maintenance
    gate = gate_for(api, tmp_path)
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO gallery_runs(owner,mode,spent) VALUES(1,'on',16)")
        c.execute("INSERT INTO gallery_links VALUES(1,3,'work','ref','stamp','native',"
                  "'model','digest',x'11','{}',1)")
    started, release = threading.Event(), threading.Event()

    def pending(*args):
        started.set()
        release.wait(5)

    monkeypatch.setattr(service, "_step", pending)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(service.tick, 1)
        try:
            assert started.wait(3)
            assert gate.observe(freeze=True)["maintenance"] and not gate.blocked
        finally:
            release.set()
            future.result(5)
    assert not any(gate.observe(freeze=True).values()) and gate.blocked
    started.clear()
    release.set()
    service.tick(1)
    assert not started.is_set()


def test_gallery_overlay_and_budget_changes_block_handoff(api, tmp_path):
    _, ctx = api
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO gallery_runs(owner,mode,spent) VALUES(1,'paused',16)")
        c.execute("INSERT INTO gallery_links VALUES(1,3,'work','ref','stamp','native',"
                  "'model','digest',x'11','{}',1)")
    _changed_in_copy(tmp_path, [
        "UPDATE gallery_runs SET spent=0,mode='on'",
        "UPDATE gallery_links SET data=x'22'",
        "DELETE FROM gallery_links",
    ])


def test_rotation_keeps_handoff_open_until_the_worker_returns(api, tmp_path, monkeypatch):
    _, ctx = api
    dispatch = ctx.downloads.dispatch
    gate = gate_for(api, tmp_path)
    active, release = threading.Event(), threading.Event()
    calls = []

    def pending(center):
        calls.append(center is ctx.downloads)
        active.set()
        release.wait(8)

    monkeypatch.setattr(rotation, "service", pending)
    monkeypatch.setattr(dispatch, "upgrades_only", True)
    dispatch.tick(background=True)
    try:
        assert active.wait(3)
        assert not any(gate.running.values())
        assert gate.observe(freeze=True)["receipt"] and not gate.blocked
    finally:
        release.set()
        dispatch._rotator.join(5)
    assert not any(gate.observe(freeze=True).values()) and gate.blocked
    dispatch.tick(background=True)
    assert calls == [True]


def _changed_in_copy(tmp_path, mutations):
    """Separate one-row faults from an unchanged recovery point and compare both directions."""
    before = capture_basis(tmp_path)
    candidate = tmp_path / "changed"
    candidate.mkdir()
    capture_pair(tmp_path / "db", candidate / "db")
    verify_reconciliation(before, capture_basis(candidate), mode="rollback")
    for update in mutations:
        with closing(sqlite3.connect(candidate / "db/user.db")) as db:
            assert db.execute(update).rowcount > 0
            db.commit()
        current = capture_basis(candidate)
        for mode in ("upgrade", "rollback"):
            with pytest.raises(ReconciliationError):
                verify_reconciliation(before, current, mode=mode)
        before = current
    return json.dumps(before)


def test_terminal_evidence_and_fallback_authority_survive_handoff(scoped, tmp_path):
    _, ctx, primary, _ = scoped
    ids, _, calls, secondary = setup_orders(scoped)
    rotation.service(ctx.downloads)
    previous = list(calls)
    assert len(sent(primary)) == 2 and not sent(secondary)
    summary = _changed_in_copy(tmp_path, (
        "UPDATE download_stop_evidence SET receipt_digest='different'",
        "UPDATE download_rotations SET original_request='different-request'",
        "UPDATE download_rotation_rules SET enabled=0, after_id=after_id+1",
        "UPDATE download_lane_samples SET members='different-sample'",
    ))
    assert not any(value in summary for value in (*ids, 'different-request', 'different-sample'))
    assert calls == previous and len(sent(primary)) == 2 and not sent(secondary)


def test_personal_batches_subtitles_and_last_edits_survive_handoff(api, tmp_path):
    _, ctx = api
    with ctx.db.user_db() as c:
        c.executescript("""
            INSERT INTO local_copy_jobs(job_id,identity,user_id,item_id,source_id,target_key,choice,
                label,title,target_name,state,bytes_done,bytes_total,created_at,updated_at,method)
            VALUES('local-example','proof',1,15,6,'dest','video','test','example','target','copying',
                2048,8192,'a','b','paired');
            UPDATE local_copy_jobs SET state='paused',failure='network' WHERE job_id='local-example';
            INSERT INTO local_copy_batches(user_id,created_at,target_name,selection_json)
            VALUES(1,'a','target','["local-example"]');
            INSERT INTO subtitle_item VALUES('track','SAMPLE-801','a');
            INSERT INTO subtitle_sidecars VALUES('track','SAMPLE-801',6,'lib','proof','synthetic-name.srt');
            INSERT INTO subtitle_choice VALUES(1,'SAMPLE-801','track','a');
            INSERT INTO user_comments(user_id,canonical_key,body,created_at,updated_at)
            VALUES(1,'SAMPLE-801','personal comment','a','a');
            INSERT INTO story_scripts VALUES('SAMPLE-801','classic','["fresh page"]','a');
            INSERT INTO reading_jobs(ticket,user_id,canonical_key,style,state,written,started_at,updated_at)
            VALUES('local-ticket',1,'SAMPLE-801','classic','ready',4,'a','b');
            INSERT INTO history(user_id,canonical_key,position,played_at,file_key,source_stamp)
            VALUES(1,'SAMPLE-801',13.5,'a','f6','original');
        """)
    summary = _changed_in_copy(tmp_path, (
        "UPDATE local_copy_jobs SET bytes_done=1",
        "UPDATE local_copy_jobs SET method='other'",
        "UPDATE local_copy_jobs SET manifest_json='{} '",
        "UPDATE local_copy_batches SET selection_json='[]'",
        "UPDATE local_copy_interruptions SET generation=generation+1",
        "UPDATE subtitle_sidecars SET source_id=8",
        "UPDATE subtitle_choice SET subtitle_id='off'",
        "UPDATE reading_jobs SET written=0",
        "UPDATE story_scripts SET pages_json='[]'",
        "UPDATE user_comments SET body='latest private text'",
        "UPDATE history SET source_stamp='changed'",
        "UPDATE users SET allowed_library_ids_json='[]' WHERE id=1",
    ))
    assert not any(v in summary for v in ('SAMPLE-801', 'synthetic-name.srt', 'latest private text', 'local-ticket'))


def test_source_reader_before_any_new_work_delays_handoff(api, tmp_path):
    client, ctx = api
    source = Source(ctx)
    gate = gate_for(api, tmp_path)
    started, release = threading.Event(), threading.Event()

    def reading(request):
        started.set()
        assert release.wait(10)
        return source.read(request)

    source.source = replace(source.source, reader=reading)
    ctx.plugins._schedule_handlers[source.source.job]["work_source"] = source.source
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(source.run)
        try:
            assert started.wait(5), result.result(timeout=1)
            assert gate.observe(freeze=True)["maintenance"] and not gate.blocked
            with ctx.db.user_db() as c:
                assert not c.execute("SELECT count(*) FROM work_sync_entries").fetchone()[0]
        finally:
            release.set()
        assert result.result(timeout=5)["ok"]
    assert not any(gate.observe(freeze=True).values()) and gate.blocked
    check_no_sends(ctx)


def test_inventory_between_read_and_commit_delays_handoff(api, tmp_path, monkeypatch):
    client, ctx = api
    gate = gate_for(api, tmp_path)
    started, release = threading.Event(), threading.Event()
    enroll = reconcile._enroll
    calls = []

    def busy(db, limit):
        calls.append(1)
        started.set()
        assert release.wait(10)
        return enroll(db, limit)

    monkeypatch.setattr(reconcile, "_enroll", busy)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(ctx.downloads.reconciliation.tick)
        try:
            assert started.wait(5)
            assert gate.observe(freeze=True)["receipt"] and not gate.blocked
        finally:
            release.set()
        result.result(timeout=5)
    assert not any(gate.observe(freeze=True).values()) and gate.blocked
    ctx.downloads.reconciliation.tick()
    assert calls == [1]


def test_new_work_and_associations_survive_identical_counts(api, tmp_path):
    client, ctx = api
    source = Source(ctx)
    assert source.run()["ok"]
    before = capture_basis(tmp_path)
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    capture_pair(tmp_path / "db", candidate / "db")
    verify_pair(candidate / "db")
    verify_reconciliation(before, capture_basis(candidate), mode="rollback")
    for query in (
        "UPDATE work_sync_sources SET generation=generation+1",
        "UPDATE work_sync_entries SET fingerprint='unrelated'",
        "UPDATE work_sync_undo SET before_image=x'ffff'",
        "UPDATE work_origins SET resources_json='[]' WHERE resources_json<>'[]'",
        "UPDATE personal_works SET fields_json='{}'",
        "UPDATE subscription_pool_items SET decision='wanted'",
    ):
        with closing(sqlite3.connect(candidate / "db/user.db")) as c:
            c.execute("BEGIN IMMEDIATE")
            assert c.execute(query).rowcount > 0
            c.commit()
        with pytest.raises(ReconciliationError):
            verify_reconciliation(before, capture_basis(candidate))
        before = capture_basis(candidate)
    assert "SAMP" not in json.dumps(before) and "magnet:" not in json.dumps(before)
    check_no_sends(ctx)


@pytest.mark.parametrize("remote", [False, True])
def test_completed_with_unconfirmed_receipt_protected_by_ownership(connected, tmp_path, remote):
    client, ctx, receiver = connected
    task = uncertain(client, ctx, remote)
    original = list(receiver.calls)
    iid = _catalog(ctx, KEY)
    indexed_file(ctx, iid, KEY + "_LTX", size=8192)
    drain(ctx)
    assert saved(ctx, task["task_id"])["issue"] == "owned_unconfirmed"
    before = capture_basis(tmp_path)
    verify_reconciliation(before, capture_basis(tmp_path))
    for query in (
        "UPDATE download_receipts SET event='unexpected'",
        "UPDATE download_matches SET root_digest='unexpected'",
        "UPDATE download_inventory_reviews SET evidence='unexpected'",
        "UPDATE download_inventory_cursor SET history_done=0, catalog_seq=catalog_seq+7",
        "UPDATE download_tasks SET issue='', paused=1",
        "UPDATE download_receiver_pins SET revision='unexpected'",
    ):
        with ctx.db.user_db() as c:
            assert c.execute(query).rowcount > 0
        with pytest.raises(ReconciliationError):
            verify_reconciliation(before, capture_basis(tmp_path))
        before = capture_basis(tmp_path)
    with ctx.db.catalog_db() as cat:
        assert cat.execute("UPDATE inventory_changes SET seq=seq+500").rowcount > 0
    with pytest.raises(ReconciliationError):
        verify_reconciliation(before, capture_basis(tmp_path))
    assert list(receiver.calls) == original
    assert KEY not in json.dumps(before) and task["request_id"] not in json.dumps(before)


def test_verified_local_copy_identity_is_part_of_installation_and_upgrade(connected, tmp_path):
    from deploy.upgrade.adopt import _inventory

    _, ctx, _ = connected
    item = _catalog(ctx, KEY)
    origin = indexed_file(ctx, item, KEY + "-original")
    local = indexed_file(ctx, item, KEY + "-saved")
    proof = (local, origin, "origin-stamp", 1, 620, 30, "a" * 64)
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO local_copy_proofs VALUES(?,?,?,?,?,?,?)", proof)
    accepted, initial = capture_basis(tmp_path), _inventory(tmp_path)
    assert "origin-stamp" not in json.dumps(accepted)
    for statement in (
        "UPDATE local_copy_proofs SET sha256=lower(hex(zeroblob(32)))",
        "UPDATE local_copy_proofs SET origin_source_id=origin_source_id+1",
        "UPDATE local_copy_proofs SET origin_revision='new'",
        "UPDATE local_copy_proofs SET same_cut=0",
        "UPDATE local_copy_proofs SET bytes=bytes+1",
        "UPDATE local_copy_proofs SET mtime_ns=mtime_ns+1",
        "DELETE FROM local_copy_proofs",
    ):
        with ctx.db.catalog_db() as db:
            assert db.execute(statement).rowcount == 1
        assert _inventory(tmp_path) != initial
        changed = capture_basis(tmp_path)
        for mode in ("upgrade", "rollback"):
            with pytest.raises(ReconciliationError):
                verify_reconciliation(accepted, changed, mode=mode)
        with ctx.db.catalog_db() as db:
            db.execute("INSERT OR REPLACE INTO local_copy_proofs VALUES(?,?,?,?,?,?,?)", proof)
    verify_reconciliation(accepted, capture_basis(tmp_path))
    assert _inventory(tmp_path) == initial


def test_old_catalog_without_copy_support_differs_from_lost_journal():
    from deploy.upgrade.continuity import catalog_journal

    with closing(sqlite3.connect(":memory:")) as db:
        assert catalog_journal(db, 5)["local_copy_proofs"]["count"] == 0
        with pytest.raises(ValueError, match="missing handoff journal"):
            catalog_journal(db, 6)


@pytest.mark.parametrize("outcome", ["downloaded", "failed"])
def test_external_reply_during_inventory_must_survive_handoff(connected, tmp_path, tmp_path_factory, outcome):
    """Ownership can be settled while the original receiver is still answering."""
    client, ctx, provider = connected
    gate = gate_for((client, ctx), tmp_path)
    task = uncertain(client, ctx, True)
    tid = task["task_id"]
    assert sum(op == "submit" for op, _ in provider.calls) == 1
    arrived, release = threading.Event(), threading.Event()
    entry = ctx.plugins._download_providers[task["provider"]]
    queries = []
    identity = {k: task[k] for k in ("request_id", "account_ref", "task_id", "remote_id")}
    answer = dict(state=outcome, **identity)

    def receiver(op, payload):
        queries.append(op)
        assert op == "query" and all(payload[k] == v for k, v in identity.items())
        arrived.set()
        assert release.wait(15)
        return answer.copy()

    entry["handler"] = receiver
    with ctx.db.user_db() as db:
        db.execute("DELETE FROM download_observations WHERE task_id=?", (tid,))
    path = f"/api/v1/downloads/tasks/{tid}"
    with _client(gate, client.headers) as user, ThreadPoolExecutor(max_workers=1) as pool:
        reply = pool.submit(user.post, path, json={"action": "check", "revision": task["revision"]})
        try:
            assert arrived.wait(5)
            indexed_file(ctx, _catalog(ctx, KEY), KEY + "_LTX", size=8192)
            drain(ctx)
            owned = saved(ctx, tid)
            assert owned["state"] == "completed" and owned["issue"] == "owned_unconfirmed"
            assert gate.observe(freeze=True)["receipt"] and not gate.blocked
            early = capture_basis(tmp_path)
        finally:
            release.set()
        result = reply.result(timeout=12)
        assert result.is_success and result.json()["remote_outcome"] == outcome
        action = {"action": "check", "revision": owned["revision"]}
        assert user.post(path, json=action).is_client_error
        with ctx.db.user_db() as db:
            db.execute("BEGIN IMMEDIATE")
            assert not reconcile.record_late(ctx.downloads, db, owned, entry, answer)
        assert not any(gate.observe(freeze=True).values()) and gate.blocked
        assert user.post(path, json=action).status_code == 503

    assert queries == ["query"] and saved(ctx, tid) == owned
    latest = capture_basis(tmp_path)
    with pytest.raises(ReconciliationError):
        verify_reconciliation(latest, early)
    cold = tmp_path_factory.mktemp("handoff").resolve()
    capture_pair(tmp_path / "db", cold / "db")
    verify_pair(cold / "db")
    verify_reconciliation(latest, capture_basis(cold))
    with closing(sqlite3.connect((cold / "db/user.db").as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT task_id,outcome FROM download_inventory_reviews").fetchall() == [(tid, outcome)]
        assert db.execute("SELECT task_id FROM download_receipts WHERE event='checked_inventory'").fetchall() == [(tid,)]


@pytest.mark.parametrize("file,trigger", [("user", "inventory_task_closed"),
                                          ("user", "local_copy_interruption"),
                                          ("user", "local_copy_forget_interruptions"),
                                          ("catalog", "inventory_source_changed")])
def test_recovery_rejects_losing_future_notifications(api, tmp_path, file, trigger):
    capture_basis(tmp_path)
    with closing(sqlite3.connect(tmp_path / "db" / (file + ".db"))) as db:
        db.execute("DROP TRIGGER " + trigger)
    with pytest.raises(ReconciliationError):
        capture_basis(tmp_path)


@pytest.mark.parametrize("action", ["send", "check", "cancel"])
def test_count_pending_thread_even_after_scheduler_returns(api, tmp_path, monkeypatch, action):
    client, ctx = api
    gate = gate_for(api, tmp_path)
    dispatch = ctx.downloads.dispatch
    started, close, ended = threading.Event(), threading.Event(), threading.Event()
    seen = []

    def wait(*_):
        seen.append(action)
        started.set()
        try:
            assert close.wait(15)
            return {"state": "unknown"}
        finally:
            ended.set()

    monkeypatch.setattr(dispatch, "step", wait)
    thread = None
    try:
        if action == "cancel":
            from server.downloads.providers import Unavailable
            task = dict(user_id=1, provider="fixture", task_id="one", request_id="only",
                        account_ref="first", remote_id="unique", resource_id="resource", canonical_key="item")
            with pytest.raises(Unavailable):
                dispatch.calls.invoke({"handler": wait}, "cancel", task, .2)
        elif action == "send":
            thread = dispatch._schedule_send(1, "fixture", "one")
        else:
            thread = dispatch._schedule_check(1, "one")
        assert started.wait(4)
        kind = "transfer" if action == "send" else "receipt"
        assert gate.observe(freeze=True)[kind] and not gate.blocked
    finally:
        close.set()
        if thread:
            thread.join(5)
    assert ended.wait(3) and seen == [action]
    if action == "cancel":
        # Wait for the real provider thread to release its reservation.
        for t in threading.enumerate():
            if t.name == "avera-receipt-cancel":
                t.join(3)
    assert not any(gate.observe(freeze=True).values()) and gate.blocked


def test_checkpoint_replays_only_remaining_source_records(api, tmp_path, monkeypatch):
    client, ctx = api
    src = Source(ctx)
    src.data = envelope([work(i, "m") for i in range(120, 219)], at=src.now)
    stop = threading.Event()
    apply = source_changes.apply_batch
    recorded = []

    def interrupt(c, source, batch, *args):
        apply(c, source, batch, *args)
        recorded.extend(row["key"] for row in batch)
        stop.set()

    monkeypatch.setattr(source_changes, "apply_batch", interrupt)
    assert src.run(stop)["status"] == "restoring"
    assert len(recorded) == source_changes.BATCH
    assert not in_flight(tmp_path)["maintenance"]
    first = capture_basis(tmp_path)
    assert first["user"]["work_sync_pending"]["count"] == 2
    for i, query in enumerate((
        "UPDATE work_sync_pending SET payload=x'00'",
        "DELETE FROM work_sync_pending WHERE ordinal=1",
        "UPDATE work_sync_sources SET progress='{}'",
        "DROP TABLE work_sync_undo",
        "UPDATE work_sync_pending SET ordinal=50 WHERE ordinal=2",
    )):
        copy = tmp_path / f"copy-{i}"
        copy.mkdir()
        capture_pair(tmp_path / "db", copy / "db")
        verify_reconciliation(first, capture_basis(copy), mode="rollback")
        with closing(sqlite3.connect(copy / "db/user.db")) as c:
            c.execute(query)
            c.commit()
        with pytest.raises(ReconciliationError):
            capture_basis(copy)
    # A new registration has the same identity and revision, but a fresh caller.
    src.host = PluginManager(ctx.db, tmp_path / "plugins", caretaker=ctx.caretaker)
    src.register()
    assert src.run()["ok"]
    assert len(recorded) == len(set(recorded)) == 99
    after = capture_basis(tmp_path)
    assert after["user"]["work_sync_pending"]["count"] == 0
    assert after["user"]["work_sync_entries"]["count"] == 99
    assert after["user"]["work_sync_undo"]["count"] == 99
    check_no_sends(ctx)


def test_unclear_cancel_is_not_permission_to_upgrade(connected, tmp_path):
    client, ctx, receiver = connected
    task = uncertain(client, ctx, True)
    iid = _catalog(ctx, KEY)
    indexed_file(ctx, iid, KEY + "_LTX", size=8192)
    drain(ctx)
    calls = list(receiver.calls)
    assert not in_flight(tmp_path)["receipt"]
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO download_cancel_requests VALUES(?,?,?,?,?)",
                  (task["task_id"], "binding", "file", "unknown", 1))
    before = capture_basis(tmp_path)
    for status in ("unknown", "pending", "invalid", "downloaded", "confirmed"):
        with ctx.db.user_db() as c:
            c.execute("UPDATE download_cancel_requests SET status=?", (status,))
        assert bool(in_flight(tmp_path)["receipt"]) == (status not in ("confirmed", "downloaded"))
    with pytest.raises(ReconciliationError):
        verify_reconciliation(before, capture_basis(tmp_path))
    assert list(receiver.calls) == calls


def test_reader_lease_cannot_age_into_an_idle_report(api, tmp_path):
    _, ctx = api
    src = Source(ctx)
    assert src.run()["ok"]
    with ctx.db.user_db() as c:
        c.execute("UPDATE work_sync_sources SET last_job=?", ("a"*32 + ".1",))
    assert in_flight(tmp_path)["maintenance"]
    assert src.run()["ok"]
    assert not in_flight(tmp_path)["maintenance"]
    check_no_sends(ctx)


def test_reconciliation_cannot_invalidate_the_just_sealed_wal_recovery_point(api, tmp_path):
    from deploy.upgrade import recovery
    from deploy.upgrade.runtime import ManagedRuntime
    from types import SimpleNamespace

    slot = tmp_path / "slot"
    actual = tmp_path / "live"
    actual.mkdir()
    for part in ("db", "assets", "plugins"):
        (tmp_path / part).mkdir(exist_ok=True)
        (tmp_path / part).rename(actual / part)
    prior = "a" * 64
    for db in ("catalog.db", "user.db"):
        with closing(sqlite3.connect(actual / "db" / db)) as c:
            assert c.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    runtime = SimpleNamespace(live=actual, plugin_attest=None, order_attest=None,
                              activity=lambda: in_flight(actual), running=None, current=lambda: prior,
                              _slot=lambda job: slot, _metadata=lambda: {}, storage=SimpleNamespace(
                                  allocate=lambda place: place.mkdir()))
    ManagedRuntime.snapshot(runtime, "handover", prior)
    sealed = json.loads((slot / "seal.json").read_text())["files"]
    assert recovery.fingerprint(actual) == sealed
    ManagedRuntime._sealed(runtime, slot, actual)
    capture_basis(actual)
    ManagedRuntime._sealed(runtime, slot, actual)
    with closing(sqlite3.connect(actual / "db/user.db")) as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO favorites VALUES(1,'LATE-01','at')")
        writer.commit()
        assert (actual / "db/user.db-wal").stat().st_size > 0
        with pytest.raises(ValueError, match="recovery changed"):
            ManagedRuntime._sealed(runtime, slot, actual)


def test_live_space_estimate_does_not_block_writer_or_lose_wal(api, tmp_path, monkeypatch):
    from deploy.upgrade import runtime
    from deploy.upgrade.recovery import size

    root = tmp_path / "live"
    root.mkdir()
    for name in ("db", "assets", "plugins"):
        (tmp_path / name).mkdir(exist_ok=True)
        (tmp_path / name).rename(root / name)
    path = root / "db/user.db"
    for name in ("user", "catalog"):
        with closing(sqlite3.connect(root / f"db/{name}.db")) as c:
            assert c.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"

    def while_writing(live):
        wal = live / "db/user.db-wal"
        first = wal.stat()
        with closing(sqlite3.connect(path, timeout=0)) as db, db:
            db.execute("INSERT INTO favorites VALUES(1,'LATE-02','now')")
        assert wal.stat().st_size > 0 and first.st_ino == wal.stat().st_ino
        return size(live)

    monkeypatch.setattr(runtime, "size", while_writing)
    assert runtime._live_size(root) > 0
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT count(*) FROM favorites WHERE canonical_key='LATE-02'").fetchone()[0] == 1


def test_retry_only_a_confirmed_lock_during_live_estimate(api, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from deploy.upgrade import runtime
    from deploy.upgrade.supervisor import Deferred

    (tmp_path / "plugins").mkdir(exist_ok=True)
    release = SimpleNamespace(manifest=json.dumps({"schema": runtime._schema(tmp_path)}))
    class LocalInstallation(SimpleNamespace):
        _deployment = runtime.ManagedRuntime._deployment

    managed = LocalInstallation(live=tmp_path, releases={"sample": release}, conf={},
                                plugin_attest=None, order_attest=None)

    def block(root):
        if not locked:
            raise sqlite3.OperationalError("invalid database")
        with closing(sqlite3.connect(root / "db/user.db", timeout=0)) as first:
            first.execute("BEGIN IMMEDIATE")
            with closing(sqlite3.connect(root / "db/user.db", timeout=0)) as second:
                second.execute("BEGIN IMMEDIATE")

    monkeypatch.setattr(runtime, "_live_size", block)
    locked = True
    with pytest.raises(Deferred) as exc:
        runtime.ManagedRuntime._space(managed, "sample")
    assert exc.value.reason["handover"] == 1
    locked = False
    with pytest.raises(sqlite3.OperationalError):
        runtime.ManagedRuntime._space(managed, "sample")
