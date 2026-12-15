"""Preserve exact batch inputs and only keep fully committed subtitle matches across a restart."""
import json
import threading
import time

from server.ai.subtitle_providers import sign_candidate_ref
from server.ai.subtitles import SubtitlePlotService
from test_subscription_inventory import api


def wait_for(predicate):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("subtitle batch did not reach expected checkpoint")


def install_source(service, monkeypatch, calls, block=None):
    def search(*, canonical_key, provider_ids, **kwargs):
        if provider_ids == ["avsubtitles"]:
            return {"items": []}
        calls.append(canonical_key)
        if block:
            block(canonical_key)
        return {"items": [{
            "provider": "xunlei", "lang_tag": "chs", "name": f"{canonical_key}.chs.srt", "lang": "简体中文",
            "score": 80 if canonical_key == "demo-3" else 100,
            "ref": sign_candidate_ref("xunlei", {"fixture": canonical_key}),
        }]}

    def download(ref):
        key = ref["fixture"]
        # Real cues now determine the score. Only demo-3 is missing the rest of the film.
        return "\n".join(
            f"{i+1}\n00:{i//2:02d}:{(i%2)*30:02d},000 --> 00:{i//2:02d}:{(i%2)*30+3:02d},000\n"
            f"今晚留在图书馆整理一封来自远方的信。{key} 第{i+1}行\n"
            for i in range(1 if key == "demo-3" else 20)
        ).encode()

    monkeypatch.setattr(service, "_item_meta", lambda key: {"number": key, "title": "", "runtime_sec": 600})

    monkeypatch.setattr(service, "search_online", search)
    monkeypatch.setattr(service.providers.get("xunlei"), "download", download)
    monkeypatch.setattr(service, "_try_write_local_sidecar", lambda *a, **kw: (_ for _ in ()).throw(
        AssertionError("a background task must not write to user media")))


def test_auto_resume_exact_inputs_no_duplicate_versions_or_sidecars(api, monkeypatch):
    client, ctx = api
    first = ctx.subtitles
    reached, release = threading.Event(), threading.Event()
    calls = []

    def stall(key):
        if key == "demo-2":
            reached.set()
            assert release.wait(8)

    install_source(first, monkeypatch, calls, stall)
    keys = ["demo-1", "demo-2", "demo-3", "demo-4"]
    submitted = client.post("/api/v1/subtitles/auto", json={
        "canonical_keys": keys, "min_score": 90, "lang": "eng",
    })
    assert submitted.is_success
    tid = submitted.json()["task_id"]
    assert reached.wait(5)
    try:
        checkpoint = first.auto_get_task(tid)
        assert checkpoint["done"] == checkpoint["ok_count"] == 1
        assert "keys_json" not in checkpoint and "demo-2" not in json.dumps(checkpoint)
        with ctx.db.user_db() as db:
            saved = db.execute("SELECT * FROM subtitle_auto_plans WHERE task_id=?", (tid,)).fetchone()
            assert json.loads(saved["keys_json"]) == keys
            assert saved["min_score"] == 90 and saved["lang"] == "eng"
        stop = threading.Thread(target=first.stop_auto_tasks)
        stop.start()
        assert first._batch_stop.wait(3)
    finally:
        release.set()
    stop.join(5)
    assert not stop.is_alive() and calls == keys[:2]
    assert first.auto_get_task(tid)["done"] == 1

    second = SubtitlePlotService(ctx.db, ctx.llm, first.subtitles_dir)
    resumed, languages = [], []
    install_source(second, monkeypatch, resumed)
    save = second.save_online_subtitle

    def observe(**kw):
        languages.append(kw["lang"])
        return save(**kw)

    monkeypatch.setattr(second, "save_online_subtitle", observe)
    second.resume_auto_tasks()
    second.resume_auto_tasks()
    wait_for(lambda: second.auto_list_tasks()["active"] == 0)
    result = second.auto_get_task(tid)
    assert result["state"] == "done" and result["done"] == 4 and result["ok_count"] == 3
    assert resumed == keys[1:] and languages == ["eng", "eng"]
    assert result["results"][:1] == checkpoint["results"]
    assert [item["canonical_key"] for item in result["results"]] == keys
    assert "90" in result["results"][2]["error"]
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM subtitle_auto_plans").fetchone()[0] == 0
        versions = db.execute("SELECT canonical_key, COUNT(*) FROM subtitle_version GROUP BY 1 ORDER BY 1").fetchall()
        assert [tuple(v) for v in versions] == [("demo-1", 1), ("demo-2", 1), ("demo-4", 1)]
    second.stop_auto_tasks()


def test_cancel_in_flight_does_not_revive_or_commit_a_late_result(api, monkeypatch):
    _, ctx = api
    svc = ctx.subtitles
    entered, release = threading.Event(), threading.Event()
    calls = []
    install_source(svc, monkeypatch, calls)
    provider = svc.providers.get("xunlei")
    download = provider.download

    def stall(ref):
        entered.set()
        assert release.wait(5)
        return download(ref)

    monkeypatch.setattr(provider, "download", stall)
    tid = svc.auto_create_task(["demo-1", "demo-2"])["task_id"]
    assert entered.wait(3)
    try:
        assert svc.auto_cancel_task(tid)["ok"]
    finally:
        release.set()
    wait_for(lambda: not svc._batch_threads)
    svc.resume_auto_tasks()
    assert not svc.auto_list_tasks()["active"]
    task = svc.auto_get_task(tid)
    assert task["state"] == "cancelled" and task["finished_at"] and task["done"] == 0
    assert not task["results"] and calls == ["demo-1"]
    assert not list(svc.subtitles_dir.glob("*.srt"))
    with ctx.db.user_db() as db:
        for table in ("subtitle_auto_plans", "subtitle_owned", "subtitle_item", "subtitle_version"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_legacy_partial_batch_keeps_evidence_without_inventing_missing_keys(api):
    _, ctx = api
    records = [{"canonical_key": "demo-1", "ok": False}]
    with ctx.db.user_db() as db:
        for total in [50, 1]:
            db.execute("INSERT INTO subtitle_auto_tasks(state,total,done,results_json,created_at,updated_at) "
                       "VALUES('running',?,1,?,'a','b')", (total, json.dumps(records)))
    svc = ctx.subtitles
    svc.resume_auto_tasks()
    assert not svc.auto_list_tasks()["active"]
    assert svc.auto_get_task(2)["state"] == "done"
    partial = svc.auto_get_task(1)
    assert partial["state"] == "failed" and partial["results"] == records and "旧版" in partial["note"]
    assert not svc._batch_threads


def test_multiple_queued_batches_restart_without_reordering_or_reviving_cancelled(api, monkeypatch):
    _, ctx = api
    svc = ctx.subtitles
    svc.stop_auto_tasks()
    calls = []
    install_source(svc, monkeypatch, calls)
    ids = [svc.auto_create_task([f"batch-{i}"])["task_id"] for i in range(6)]
    assert svc.auto_list_tasks()["active"] == 6
    svc.auto_cancel_task(ids[2])
    svc.resume_auto_tasks()
    wait_for(lambda: svc.auto_list_tasks()["active"] == 0)
    assert sorted(calls) == ["batch-0", "batch-1", "batch-3", "batch-4", "batch-5"]
    assert svc.auto_get_task(ids[2])["state"] == "cancelled"
    assert all(svc.auto_get_task(i)["ok_count"] == 1 for i in ids if i != ids[2])
    svc.stop_auto_tasks()
