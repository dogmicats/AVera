"""Subtitle autopilot: 14-day cooldown, owned scope filtering, mirror dedupe & batch diagnostics."""
from __future__ import annotations

import json
import threading
import time
from collections import Counter
from datetime import datetime, timedelta

import httpx

from server.ai.avsubtitles_site import SiteIssue
from server.ai.subtitle_providers import sign_candidate_ref
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from test_source_clues import viewer
from test_subscription_inventory import api  # noqa: F401 (pytest fixture)


def transcript(label: str, *, short: bool = False) -> bytes:
    frames = []
    for i in range(4 if short else 80):
        m, s = divmod(i * 15, 60)
        frames.append(
            f"{i + 1}\n00:{m:02}:{s:02},000 --> 00:{m:02}:{s + 4:02},000\n"
            f"第{i + 1}句，今天加班留在公司一起整理文件，窗外下着细雨。{label}\n"
        )
    return "\n".join(frames).encode()


def seed_item(
    ctx,
    ck: str,
    *,
    with_source: bool = True,
    content_type: str = "jav",
    number: str | None = None,
    title: str | None = None,
) -> int:
    with ctx.db.catalog_db() as conn:
        iid = upsert_catalog_item(
            conn,
            canonical_key=ck,
            number=number or ck,
            title=f"{ck} 标题" if title is None else title,
            content_type=content_type,
            runtime_sec=1200,
        )
        if with_source:
            upsert_catalog_source(
                conn,
                item_id=iid,
                provider="local",
                library_key="sample",
                file_path=f"/sample/{ck}.mp4",
                version_tags=[],
                is_online=True,
                has_external_sub=False,
            )
    return iid


def mirror_candidate(cut: str, *, name: str, provider: str = "xunlei") -> dict:
    return {
        "provider": provider,
        "name": name,
        "lang": "简体中文",
        "lang_tag": "chs",
        "ref": sign_candidate_ref(provider, {"cut": cut}),
        "score": 82,
        "rank": 0,
        "score_kind": "meta",
    }


def load_cooldown_map(svc, ctx) -> dict:
    with ctx.db.user_db() as uconn:
        return svc._subtitle_cooldown_map(uconn)


def test_health_scan_owned_scope_filters_unowned_and_cooldown_items(api):  # noqa: F811
    _, ctx = api
    svc = ctx.subtitles
    seed_item(ctx, "OWN-COOL-001", with_source=True)
    seed_item(ctx, "OWN-OPEN-002", with_source=True)
    seed_item(ctx, "FREE-NOSRC-003", with_source=False)
    with ctx.db.user_db() as uconn:
        until = svc._record_miss_cooldown(
            uconn, "OWN-COOL-001",
            reason_code="low_score",
            error="已有候选但未达 65 分自动采纳线",
            best_candidate={"name": "OWN-COOL-001.chs.srt", "provider": "xunlei", "score": 51},
            days=14,
        )
    assert until

    owned = svc.health_scan(limit=100, status="none", scope="owned", include_cooldown=False)
    keys = {it["canonical_key"] for it in owned["items"]}
    assert owned["scope"] == "owned"
    assert owned["excluded_no_source"] >= 1
    assert owned["cooldown_count"] >= 1
    assert owned["actionable_missing"] >= 1
    assert "FREE-NOSRC-003" not in keys
    assert "OWN-COOL-001" not in keys
    assert "OWN-OPEN-002" in keys

    with_cd = svc.health_scan(limit=100, status="none", scope="owned", include_cooldown=True)
    by_key = {it["canonical_key"]: it for it in with_cd["items"]}
    assert "OWN-COOL-001" in by_key
    cooled = by_key["OWN-COOL-001"]
    assert cooled["cooldown_until"] and cooled["cooldown_until"] == until
    assert cooled["last_miss_reason"] == "low_score"
    assert "65" in cooled["last_miss_error"]
    assert by_key["OWN-OPEN-002"]["cooldown_until"] == ""
    assert by_key["OWN-OPEN-002"]["last_miss_reason"] == ""

    # Default scope keeps full backward compatibility for every existing caller.
    all_res = svc.health_scan(limit=100, status="none")
    all_keys = {it["canonical_key"] for it in all_res["items"]}
    assert all_res["scope"] == "all"
    assert all_res["excluded_no_source"] == 0
    assert "FREE-NOSRC-003" in all_keys
    assert "OWN-OPEN-002" in all_keys
    for field in ("total", "with_sub", "missing", "native_cn", "by_content_type", "meta"):
        assert field in all_res


def test_run_batch_classifies_failures_dedupes_mirrors_and_summarizes(api, monkeypatch):  # noqa: F811
    _, ctx = api
    svc = ctx.subtitles
    keys = ["NO-CAND-001", "LOW-SCORE-001", "BLOCKED-001"]
    for ck in keys:
        seed_item(ctx, ck, with_source=True)

    def fake_search(*, canonical_key, provider_ids=None, **_kw):
        if provider_ids == ["avsubtitles"]:
            return {"items": [], "errors": [], "providers": ["avsubtitles"]}
        if canonical_key == "NO-CAND-001":
            return {"items": [], "errors": [], "providers": []}
        if canonical_key == "LOW-SCORE-001":
            return {
                "items": [
                    mirror_candidate("m1", name="LOW-SCORE-001.chs.srt"),
                    mirror_candidate("m2", name="LOW-SCORE-001.chs.srt"),
                    mirror_candidate("m3", name="LOW-SCORE-001.chs.srt"),
                ],
                "errors": [],
                "providers": ["xunlei"],
            }
        if canonical_key == "BLOCKED-001":
            return {
                "items": [],
                "errors": [{
                    "provider": "javzimu", "state": "captcha", "captcha": True,
                    "error": "该站需要人工验证，请到来源网站完成验证后再试。",
                }],
                "providers": ["javzimu"],
            }
        return {"items": [], "errors": []}

    calls: Counter = Counter()

    def download(ref):
        cut = str(ref.get("cut") or "")
        calls[cut] += 1
        return transcript("完整字幕")

    monkeypatch.setattr(svc, "search_online", fake_search)
    monkeypatch.setattr(svc.providers.get("xunlei"), "download", download)

    tid = svc.auto_create_task(keys, min_score=99)["task_id"]
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        task = svc.auto_get_task(tid)
        if task["state"] == "done":
            break
        time.sleep(0.02)
    assert task["state"] == "done"
    rows = task["results"]
    assert [r["canonical_key"] for r in rows] == keys
    by_ck = {r["canonical_key"]: r for r in rows}

    no_cand = by_ck["NO-CAND-001"]
    assert no_cand["ok"] is False
    assert no_cand["reason_code"] == "no_candidates"
    assert no_cand["cooldown_days"] == 14
    assert no_cand["cooldown_hours"] == 336
    assert no_cand["blocked_providers"] == []
    assert no_cand["number"] == "NO-CAND-001"
    assert "14 天" in no_cand["next_step"]

    low = by_ck["LOW-SCORE-001"]
    assert low["ok"] is False
    assert low["reason_code"] == "low_score"
    assert low["cooldown_days"] == 14
    assert low["cooldown_hours"] == 336
    assert low["blocked_providers"] == []
    assert low["best_candidate"]["name"] == "LOW-SCORE-001.chs.srt"
    assert low["best_candidate"]["provider"] == "xunlei"
    assert low["best_candidate"]["score"] < 99
    assert "99" in low["error"] and "LOW-SCORE-001.chs.srt" in low["error"]
    # The three identical mirror copies are downloaded & measured only once.
    assert calls == Counter({"m1": 1})

    blocked = by_ck["BLOCKED-001"]
    assert blocked["ok"] is False
    assert blocked["reason_code"] == "source_blocked"
    assert blocked["cooldown_days"] == 0
    assert blocked["cooldown_hours"] == 6
    assert any("JavZimu" in p and "验证" in p for p in blocked["blocked_providers"])
    assert "受限" in blocked["error"] and "验证" in blocked["error"]
    assert "冷却 6 小时" in blocked["next_step"]
    assert blocked["best_candidate"] is None

    summary = task["summary"]
    assert (summary["hit"], summary["no_candidates"], summary["low_score"],
            summary["source_blocked"], summary["error"], summary["failed_total"]) == (0, 1, 1, 1, 0, 3)
    assert summary["retryable_keys"] == ["BLOCKED-001"]
    assert summary["has_captcha_block"] is True

    cooldowns = load_cooldown_map(svc, ctx)
    assert "NO-CAND-001" in cooldowns and "LOW-SCORE-001" in cooldowns
    assert cooldowns["BLOCKED-001"]["reason_code"] == "source_blocked"
    with ctx.db.user_db() as uconn:
        rows_db = {
            str(r["canonical_key"]): json.loads(str(r["note"]))
            for r in uconn.execute(
                "SELECT canonical_key, note FROM subtitle_queue WHERE state='skipped' "
                "AND note LIKE '%cooldown_until%'"
            )
        }
    assert set(rows_db) == set(keys)
    assert rows_db["LOW-SCORE-001"]["reason_code"] == "low_score"
    assert rows_db["LOW-SCORE-001"]["best_candidate"]["score"] < 99
    assert rows_db["NO-CAND-001"]["cooldown_until"] > "2026-01-01T00:00:00Z"


def test_batch_trips_only_broken_sources_and_cools_partial_results(api, monkeypatch):
    client, ctx = api
    svc = ctx.subtitles
    keys = [f"CASE-{i}" for i in range(101, 107)]
    for ck in keys:
        seed_item(ctx, ck)
    calls = []

    def search(*, canonical_key, provider_ids, **kwargs):
        calls.append((canonical_key, provider_ids))
        idx = keys.index(canonical_key)
        states = {"javzimu": "captcha", "avsubtitles": "limited",
                  "xunlei": ["error", "", "busy", "error", "", ""][idx]}
        return {"items": [], "errors": [{"provider": pid, "state": states[pid]}
                                        for pid in provider_ids if states[pid]]}

    monkeypatch.setattr(svc, "search_online", search)
    path = "/api/v1/subtitles/auto"
    tid = client.post(path, json={"canonical_keys": keys}).json()["task_id"]
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        task = client.get(path + "/task", params={"id": tid}).json()
        if task["state"] == "done":
            break
        time.sleep(0.02)
    assert task["state"] == "done"
    assert calls == [(keys[0], ["xunlei", "javzimu"]), (keys[0], ["avsubtitles"]),
                     *[(ck, ["xunlei"]) for ck in keys[1:4]]]
    assert task["summary"]["source_blocked"] == len(keys)
    assert task["summary"]["blocked_providers"] == [
        "迅雷(异常)", "JavZimu(需验证)", "AVSubtitles(限流)", "迅雷(忙碌)"]
    assert task["summary"]["retryable_keys"] == keys
    assert all("JavZimu(需验证)" in r["blocked_providers"] for r in task["results"])
    for cd in load_cooldown_map(svc, ctx).values():
        delta = datetime.fromisoformat(cd["cooldown_until"]) - datetime.fromisoformat(cd["updated_at"])
        assert timedelta(hours=6, seconds=-1) <= delta <= timedelta(hours=6)
    assert svc.health_scan(status="none", scope="owned", include_cooldown=False)["items"] == []


def test_health_scan_paginates_unattempted_then_oldest_expired(api):
    _, ctx = api
    svc = ctx.subtitles
    keys = ["NEW-101", "NEW-102", "OLD-103", "OLD-104", "ACTIVE-105"]
    for ck in keys:
        seed_item(ctx, ck)
    with ctx.db.user_db() as conn:
        for idx, ck in enumerate(keys[2:4]):
            conn.execute("INSERT INTO subtitle_queue(canonical_key,state,note,created_at,updated_at) "
                         "VALUES(?,'skipped',?,'a',?)",
                         (ck, json.dumps({"cooldown_until": "2020-01-03T00:00:00Z"}),
                          f"2020-01-0{idx+1}T00:00:00Z"))
        svc._record_miss_cooldown(conn, keys[-1], reason_code="error", error="异常")
    first = svc.health_scan(status="none", limit=2, scope="owned", include_cooldown=False)
    assert first["actionable_missing"] == 4 and first["cooldown_count"] == 1
    assert [r["canonical_key"] for r in first["items"]] == keys[1::-1]
    second = svc.health_scan(status="none", limit=2, offset=2, scope="owned", include_cooldown=False)
    assert [r["canonical_key"] for r in second["items"]] == keys[2:4]
    assert not any(r["cooldown_until"] for r in second["items"])


def test_provider_errors_reset_on_success_and_batch_errors_back_off(api, monkeypatch):
    _, ctx = api
    svc = ctx.subtitles
    source = svc.providers.get("xunlei")

    def unavailable(query):
        raise SiteIssue("error", "暂不可用")

    def status():
        return next(p["status"] for p in svc.list_providers()["items"] if p["id"] == "xunlei")

    monkeypatch.setattr(source, "search", unavailable)
    assert svc.search_online(query="CASE-101", provider_ids=["xunlei"])["errors"]
    assert status() == "error"
    monkeypatch.setattr(source, "search", lambda q: [])
    assert not svc.search_online(query="CASE-101", provider_ids=["xunlei"])["errors"]
    assert status() == "ready"

    def failed_search(**kwargs):
        raise TimeoutError

    monkeypatch.setattr(svc, "search_online", failed_search)
    tid = svc.auto_create_task(["CASE-101"])["task_id"]
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        task = svc.auto_get_task(tid)
        if task["state"] == "done":
            break
        time.sleep(0.02)
    result, = task["results"]
    assert result["reason_code"] == "error" and result["cooldown_hours"] == 6
    assert load_cooldown_map(svc, ctx)["CASE-101"]["reason_code"] == "error"


def test_provider_health_captcha_and_explicit_retry_clear_only_short_misses(api, monkeypatch):
    client, ctx = api
    svc = ctx.subtitles
    base = "/api/v1/subtitles"
    with ctx.db.user_db() as conn:
        for ck, reason in (("CAP-101", "source_blocked"), ("ERR-102", "error"),
                           ("ERR-103", "error"), ("LOW-104", "low_score")):
            svc._record_miss_cooldown(conn, ck, reason_code=reason, error="未命中")
        conn.execute("INSERT INTO subtitle_queue(canonical_key,state,note,created_at,updated_at) "
                     "VALUES('OTHER','skipped','manual skip','a','a')")

    def providers():
        data = client.get(base + "/providers").json()
        assert data["items"] == data["providers"]
        return {p["id"]: p for p in data["items"]}

    av = svc.providers.get("avsubtitles")
    av._limited_until = time.monotonic() + 90
    before = providers()
    assert before["javzimu"]["status"] == "captcha" and before["javzimu"]["status_label"] == "需完成验证"
    assert before["avsubtitles"]["status"] == "limited" and "秒" in before["avsubtitles"]["status_detail"]
    assert before["xunlei"]["status"] == "ready"
    av._limited_until = 0
    jav = svc.javzimu_provider()
    answers = iter([False, True])
    jav._transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": next(answers), "remaining": 11}))
    body = {"captchaId": "local", "answer": "test"}
    assert not client.post(base + "/captcha", json=body).json()["ok"]
    assert "CAP-101" in load_cooldown_map(svc, ctx)
    assert client.post(base + "/captcha", json=body).json()["ok"]
    assert set(load_cooldown_map(svc, ctx)) == {"ERR-102", "ERR-103", "LOW-104"}
    after = providers()
    assert after["javzimu"]["status"] == "ready" and "11" in after["javzimu"]["status_detail"]
    assert after["avsubtitles"]["status"] == "ready"
    monkeypatch.setattr(svc, "_start_batches", lambda: None)
    assert client.post(base + "/auto", json={"canonical_keys": ["ERR-102", "LOW-104"]}).is_success
    assert set(load_cooldown_map(svc, ctx)) == {"ERR-103", "LOW-104"}
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT note FROM subtitle_queue WHERE canonical_key='OTHER'").fetchone()[0] == "manual skip"


def test_admin_clear_keeps_active_subtitle_tasks_and_plans(api, monkeypatch):
    client, ctx = api
    svc = ctx.subtitles
    monkeypatch.setattr(svc, "_start_batches", lambda: None)
    ids = [svc.auto_create_task([ck])["task_id"] for ck in ("RUN-101", "WAIT-102")]
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE subtitle_auto_tasks SET state='running' WHERE id=?", (ids[0],))
        conn.executemany("INSERT INTO subtitle_auto_tasks(state,created_at,updated_at) VALUES(?,'a','b')",
                         [(s,) for s in ("done", "failed", "cancelled")])
    url = "/api/v1/subtitles/auto/tasks/clear"
    assert client.post(url, headers=viewer(client)).status_code == 403
    assert client.post(url).json() == {"ok": True, "removed": 3}
    assert client.post(url).json() == {"ok": True, "removed": 0}
    assert [svc.auto_get_task(tid)["state"] for tid in ids] == ["running", "queued"]
    with ctx.db.user_db() as conn:
        assert [r[0] for r in conn.execute("SELECT task_id FROM subtitle_auto_plans ORDER BY task_id")] == ids


def test_auto_list_tasks_returns_summary_and_task_detail_enriches_legacy_rows(api):  # noqa: F811
    _, ctx = api
    svc = ctx.subtitles
    seed_item(ctx, "LEG-001", number="NUM-001", title="旧任务标题")
    records = [
        {"canonical_key": "LEG-001", "ok": False,
         "error": "没有正文可核对且综合分达到 80 的字幕，可在字幕管理中另选。"},
        {"canonical_key": "LEG-002", "ok": False, "error": "网络异常"},
        {"canonical_key": "LEG-003", "ok": True, "provider": "xunlei"},
    ]
    with ctx.db.user_db() as uconn:
        cur = uconn.execute(
            "INSERT INTO subtitle_auto_tasks(state,scope,total,done,ok_count,results_json,note,"
            "created_at,updated_at,finished_at) VALUES('done','3部',3,3,1,?,'命中 1/3','a','b','c')",
            (json.dumps(records, ensure_ascii=False),),
        )
        tid = int(cur.lastrowid)

    listed = svc.auto_list_tasks(limit=10)["items"]
    row = next(it for it in listed if it["id"] == tid)
    assert "results_json" not in row
    summary = row["summary"]
    assert summary["hit"] == 1
    assert summary["low_score"] == 1
    assert summary["no_candidates"] == 0
    assert summary["source_blocked"] == 0
    assert summary["error"] == 1
    assert summary["failed_total"] == 2
    assert summary["retryable_keys"] == ["LEG-002"]

    detail = svc.auto_get_task(tid)
    assert detail["summary"] == summary
    assert len(detail["results"]) == 3
    first = detail["results"][0]
    assert first["canonical_key"] == "LEG-001"
    assert first["number"] == "NUM-001"
    assert first["title"] == "旧任务标题"
    assert detail["results"][1]["canonical_key"] == "LEG-002"


def test_subtitles_autopilot_api_toggles_schedule_clears_cooldown_and_runs(api, monkeypatch):  # noqa: F811
    client, ctx = api
    seed_item(ctx, "AUTO-OWN-001", with_source=True)
    seed_item(ctx, "AUTO-FREE-002", with_source=False)
    with ctx.db.user_db() as uconn:
        ctx.subtitles._record_miss_cooldown(
            uconn, "AUTO-OWN-001", reason_code="no_candidates",
            error="已查询全部可用字幕源，暂未收录该番号字幕", days=14,
        )

    health = client.get("/api/v1/subtitles/health", params={
        "scope": "owned", "status": "none", "include_cooldown": "false",
    })
    assert health.status_code == 200
    hdata = health.json()
    assert hdata["scope"] == "owned"
    assert hdata["cooldown_count"] >= 1
    assert hdata["excluded_no_source"] >= 1

    resp = client.get("/api/v1/subtitles/autopilot")
    assert resp.status_code == 200
    state = resp.json()
    assert state["enabled"] is True
    assert state["schedule_mode"] == "night_only"
    assert state["cooldown_count"] >= 1
    assert state["excluded_no_source"] >= 1
    assert state["running"] is False
    assert "stats" in state and "last_summary" in state

    out = client.post("/api/v1/subtitles/autopilot", json={"schedule_mode": "auto", "enabled": False})
    assert out.status_code == 200
    changed = out.json()
    assert changed["schedule_mode"] == "auto"
    assert changed["enabled"] is False
    assert client.get("/api/v1/subtitles/autopilot").json()["schedule_mode"] == "auto"

    out = client.post("/api/v1/subtitles/autopilot", json={"schedule_mode": "night_only", "enabled": True})
    assert out.status_code == 200
    restored = out.json()
    assert restored["schedule_mode"] == "night_only"
    assert restored["enabled"] is True

    out = client.post("/api/v1/subtitles/autopilot", json={"reset_cooldown": True})
    assert out.status_code == 200
    reset = out.json()
    assert reset["cooldown_cleared"] >= 1
    assert reset["cooldown_count"] == 0
    assert reset["actionable_missing"] >= 1
    with ctx.db.user_db() as uconn:
        assert not uconn.execute(
            "SELECT 1 FROM subtitle_queue WHERE state='skipped' AND note LIKE '%cooldown_until%'"
        ).fetchone()

    ran = threading.Event()
    called = []

    def fake_run(job_id, **_kw):
        called.append(job_id)
        ran.set()
        return {"ok": True, "job_id": job_id}

    monkeypatch.setattr(ctx.caretaker, "run_job", fake_run)
    out = client.post("/api/v1/subtitles/autopilot", json={"run_now": True})
    assert out.status_code == 200
    assert out.json()["run_started"] is True
    assert ran.wait(5)
    assert called == ["subtitle_backfill"]
