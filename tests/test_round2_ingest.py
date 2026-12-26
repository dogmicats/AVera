from test_subscription_inventory import api


def test_other_focus_yields_without_replaying_stages(api, monkeypatch):
    _, ctx = api
    pipeline = ctx.ingest_pipeline
    key = "SAMPLE-001"
    pipeline.enqueue_from_scan({"new_entries": [{"canonical_key": key}]}, start_async=False)
    calls = []
    monkeypatch.setattr(pipeline, "_stage_allowed_now", lambda *a, **kw: "run")
    for n in range(1, 5):
        def run(*a, stage=n, **kw):
            calls.append(stage)
            return {"ok": True}
        monkeypatch.setattr(pipeline, f"_run_stage{n}", run)
    pipeline.update_focus(1, "tab", "OTHER-002", [])
    assert pipeline.process_job(key, yield_to_focus=True)["state"] == "pending"
    assert calls == [1]
    pipeline.update_focus(1, "tab", key, [])
    assert pipeline.process_job(key, yield_to_focus=True)["state"] == "done"
    assert calls == [1, 2, 3, 4]
