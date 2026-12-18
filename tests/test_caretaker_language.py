"""The overview reflects saved results and the actions a user can really take."""
import json

from test_subscription_inventory import api


def digest(client):
    response = client.get("/api/v1/caretaker/digest")
    assert response.status_code == 200
    return response.json()


def test_old_record_reuses_stats_without_rewriting_history(api):
    client, ctx = api
    with ctx.db.user_db() as db:
        db.execute("UPDATE caretaker_jobs SET name='旧名称',last_summary='旧摘要',stats_json=? "
                   "WHERE job_id='ai_warmup'", (json.dumps({"stills_indexed": 6, "cursor_id": 43}),))
    data = digest(client)
    jobs = {j["job_id"]: j for j in data["jobs"]}
    warm = jobs["ai_warmup"]
    assert warm["name"] == "准备图片和章节" and warm["last_summary"] == "处理剧照 6 张"
    assert warm["schedule_label"] == "每天"
    assert jobs["file_organizer"]["schedule_label"] == "仅手动"
    assert jobs["file_organizer"]["run_label"] == "预览整理"
    assert "凌晨" in jobs["subtitle_backfill"]["schedule_label"]
    assert ctx.caretaker._get_job_cursor("ai_warmup") == 43
    with ctx.db.user_db() as db:
        assert tuple(db.execute("SELECT name,last_summary FROM caretaker_jobs WHERE job_id='ai_warmup'")
                     .fetchone()) == ("旧名称", "旧摘要")


def test_external_alarm_shows_reason_not_retry(api):
    client, ctx = api
    ctx.caretaker.record_external_heartbeat(job_id="report", name="同步清单",
                                           status="failed", error="源目录不可用", fix_hint="检查共享文件夹")
    data = digest(client)
    job = next(j for j in data["jobs"] if j["job_id"] == "report")
    assert not job["can_run"] and "外部任务" in job["schedule_label"]
    incident = next(i for i in data["open_incidents"] if i["job_id"] == "report")
    assert not incident["can_run"] and incident["reason"] == "源目录不可用"
    assert incident["impact"] and incident["fix_hint"] == "检查共享文件夹"
    assert "SLA" not in data["headline"]


def test_processing_is_not_ingestion_and_unavailable_is_not_zero(api, monkeypatch):
    client, ctx = api
    pipeline = ctx.caretaker.ingest_pipeline
    monkeypatch.setattr(pipeline, "today_metrics", lambda: {"new_ingested": 3})
    assert digest(client)["headline"] == "今天 · 加入处理队列 3 项"
    monkeypatch.setattr(pipeline, "today_metrics", lambda: {})
    assert digest(client)["headline"] == "今天暂无新增处理记录"
    monkeypatch.setattr(pipeline, "today_metrics", lambda: 1 / 0)
    assert digest(client)["headline"] == "今日统计暂不可用"
