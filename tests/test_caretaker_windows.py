"""Only a missed *eligible* run is overdue. Plugin failures are real incidents."""
import datetime as dt
import json

import pytest

from test_subscription_inventory import api

JOB = "rss_plan"


def local(day, hour, minute=0):
    # The daemon uses the host's timezone, not the timezone of the stored stamp.
    return dt.datetime(2026, 12, day, hour, minute).astimezone(dt.timezone.utc)


@pytest.fixture
def plan(api):
    _client, ctx = api
    hub = ctx.caretaker
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE caretaker_jobs SET enabled=0")
    ctx.plugins._schedule_handlers[JOB] = dict(fn=lambda: {"ok": True, "affected": 12}, plugin_id="reader")
    hub.register_plugin_job(job_id=JOB, plugin_id="reader", name="订阅巡检",
                            description="", schedule_mode="night_only", sla_minutes=360, fix_hint="")
    stamp = local(15, 6, 4).isoformat()
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE caretaker_jobs SET last_run_at=?,last_ok_at=? WHERE job_id=?", (stamp, stamp, JOB))
    return hub


def state(hub):
    with hub.db.user_db() as db:
        j = dict(db.execute("SELECT * FROM caretaker_jobs WHERE job_id=?", (JOB,)).fetchone())
        events = db.execute("SELECT * FROM caretaker_incidents WHERE job_id=? AND status='open'", (JOB,)).fetchall()
        return j, list(map(dict, events))


def test_daytime_deadline_moves_to_the_next_actual_slot_but_misses_still_alert(plan, monkeypatch):
    seen = []
    monkeypatch.setattr(plan, "run_job", lambda key: seen.append(key) or {"ok": True})
    for now in (local(15, 12, 5), local(15, 19), local(15, 23, 59)):
        assert not plan.evaluate_sla_watchdog(now_dt=now)
        assert not plan.run_due_scheduled_jobs(now=now)
    assert not seen and not state(plan)[1]
    # Watchdog runs before dispatch. Midnight must get a chance to start.
    assert not plan.evaluate_sla_watchdog(now_dt=local(16, 0))
    plan.run_due_scheduled_jobs(now=local(16, 0))
    assert seen == [JOB]
    assert plan.evaluate_sla_watchdog(now_dt=local(16, 0, 5))
    assert plan.evaluate_sla_watchdog(now_dt=local(16, 13))
    job, events = state(plan)
    assert job["state"] == "stalled" and len(events) == 1
    assert "心跳" not in events[0]["title"] and "SLA" not in events[0]["title"]


def test_correct_only_proven_spurious_alerts_without_manufacturing_a_run(plan):
    before, _ = state(plan)
    with plan.db.user_db() as db:
        db.execute("UPDATE caretaker_jobs SET state='stalled',webhook_notified_at=? WHERE job_id=?",
                   (local(15, 12, 5).isoformat(), JOB))
        plan._upsert_incident(db, job_id=JOB, severity="stalled",
                              title="任务「订阅巡检」已超时未报心跳（超过 SLA 360 分钟）",
                              reason_human="", impact_scope="", fix_hint="",
                              diagnostics={"job_id": JOB, "last_ok_at": before["last_ok_at"], "sla_minutes": 360})
    assert not plan.evaluate_sla_watchdog(now_dt=local(15, 16))
    job, events = state(plan)
    assert not events and job["state"] == "healthy" and not job["webhook_notified_at"]
    assert job["last_run_at"] == before["last_run_at"] and job["last_ok_at"] == before["last_ok_at"]
    with plan.db.user_db() as db:
        assert not db.execute("SELECT count(*) FROM caretaker_runs WHERE job_id=?", (JOB,)).fetchone()[0]


@pytest.mark.parametrize("problem", ["exception", "returned"])
def test_actual_failure_is_saved_with_no_private_data_and_is_not_cleared_by_window(plan, problem):
    def bad():
        if problem == "exception":
            raise RuntimeError("secret subscription address")
        return {"ok": False, "error": "secret subscription address"}
    entry = plan.plugin_manager._schedule_handlers[JOB]
    entry["fn"] = bad
    initial, _ = state(plan)
    response = plan.run_job(JOB)
    assert not response["ok"]
    plan.evaluate_sla_watchdog(now_dt=local(15, 17))
    job, events = state(plan)
    assert job["last_ok_at"] == initial["last_ok_at"]
    assert job["state"] != "healthy" and job["consecutive_failures"] == 1
    assert len(events) == 1
    assert "secret subscription" not in json.dumps([job, events, response])
    entry["fn"] = lambda: {"ok": True}
    assert plan.run_job(JOB)["ok"]
    assert state(plan)[0]["state"] == "healthy" and not state(plan)[1]


def test_unavailable_plugin_and_manual_jobs_never_dispatch_or_raise(plan):
    with plan.db.user_db() as db:
        db.execute("UPDATE caretaker_jobs SET schedule_mode='manual' WHERE job_id=?", (JOB,))
    assert not plan.evaluate_sla_watchdog(now_dt=local(20, 3))
    with plan.db.user_db() as db:
        db.execute("UPDATE caretaker_jobs SET schedule_mode='night_only' WHERE job_id=?", (JOB,))
    plan.plugin_manager._schedule_handlers.pop(JOB)
    assert not plan.evaluate_sla_watchdog(now_dt=local(20, 3))
    assert not plan.run_due_scheduled_jobs(now=local(20, 3))
