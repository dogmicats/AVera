"""NAS copy management is an owner-scoped view of the existing worker, not a second queue."""
import secrets
from types import SimpleNamespace

from server.ingest import local_copies
from test_local_copies import BASE, info, prepare, sample
from test_subscription_inventory import api, _login


def test_top_task_waiting_order_history_and_scope(api, tmp_path, sample):
    client, ctx = api
    _, target, iid, sid = prepare(api, tmp_path, sample)
    assert client.get(BASE).json()["queue"] == {
        "current": None, "failed": 0, "paused": 0, "waiting": 0, "next_titles": [],
    }
    assert "queue" not in info(client, iid)
    with ctx.db.user_db() as c:
        states = ["queued", "copying", "queued", "planned", "failed", "paused", "ready", "queued", "queued"]
        for seq, state in enumerate(states):
            who = 9 if seq == 7 else 1
            title = "other-admin" if who == 9 else f"Film {seq}"
            c.execute(
                "INSERT INTO local_copy_jobs"
                "(job_id,identity,user_id,item_id,source_id,target_key,choice,label,title,target_name,state,"
                "bytes_done,bytes_total,created_at,updated_at) VALUES(?,?,?,?,?,'to','private','Edition',?,"
                "'Local',?,50,200,'now',?)",
                (f"{seq:032x}", f"slot-{seq}", who, iid, sid, title, state, f"2026-02-{seq+1:02d}"),
            )
    data = client.get(BASE).json()
    q = data["queue"]
    assert [r["title"] for r in data["jobs"][:5]] == ["Film 1", "Film 0", "Film 2", "Film 3", "Film 8"]
    assert q["waiting"] == 4 and q["next_titles"] == ["Film 0", "Film 2", "Film 3"]
    assert q["current"] == data["jobs"][0]
    key = q["current"]["canonical_key"]
    assert key and client.get(f"/api/v1/catalog/items/{key}").json()["id"] == iid
    assert q["current"]["can_pause"] and q["current"]["rate_bps"] is None
    assert q["paused"] == 1 and q["failed"] == 2  # one failed, one missing local version
    assert not {"choice", "manifest_json", "identity", "user_id"} & q["current"].keys()
    assert "other-admin" not in str(data)
    filtered = client.get(BASE, params={"bucket": "attention", "q": "Film 5"}).json()
    assert filtered["queue"] == q
    assert filtered["counts"]["all"] == len(filtered["jobs"]) == 1
    assert "queue" not in ctx.local_copies.list(9, 0, admin=False)
    assert ctx.local_copies.list(9, 0, admin=True)["queue"]["next_titles"] == ["other-admin"]
    guest = {"username": "copy-reader", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**guest, "allowed_library_ids": ["from"]}).is_success
    response = client.get(BASE, headers=_login(client, guest))
    assert response.status_code == 403 and "Film" not in response.text
    assert not list(target.iterdir())


def test_pace_does_not_count_a_resumed_prefix_or_predict_when_unknown(api, monkeypatch):
    _, ctx = api
    svc = ctx.local_copies
    clock = [20.0]
    monkeypatch.setattr(local_copies, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    job = dict(job_id="a", generation=3, state="copying", bytes_total=15000, bytes_done=9000)
    def push(delta, size):
        clock[0] += delta
        job["bytes_done"] = size
        svc._sample_copy(job, size, job["bytes_total"])
        return svc._copy_pace(job)
    none = (None, None)
    assert push(0, 9000) == none
    assert push(.75, 9500) == none
    assert push(1.25, 11000) == (1000, 4)
    assert svc._copy_pace(dict(job, state="checking")) == none
    assert svc._copy_pace(dict(job, job_id="b")) == none
    assert svc._copy_pace(dict(job, generation=4)) == none
    clock[0] += 5
    assert svc._copy_pace(job) == none
    assert push(5, 11500) == none
    assert push(1, 4000) == none
    job.update(generation=4, bytes_total=0)
    assert push(2, 6800) == none
    assert push(2, 7800) == (500, None)
    assert push(2, 7800)[1] is None


def test_paired_progress_uses_observation_cadence(api, monkeypatch):
    _, ctx = api
    svc = ctx.local_copies
    clock = [0.0]
    monkeypatch.setattr(local_copies, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    job = dict(job_id="sample", generation=2, state="copying", bytes_total=1000000)
    def report(at, done, phase="receiving", rate=None, precision="percent"):
        clock[0] = at
        job["bytes_done"] = done
        svc._sample_copy(job, done, job["bytes_total"], precision=precision,
                         interval_seconds=8, rate_bps=rate, phase=phase)
        return svc._pace(job)
    assert report(0, 10000)["rate_kind"] == "waiting"
    assert report(12, 20000)["rate_bps"] is None
    assert report(24, 20000)["rate_bps"] is None
    result = report(40, 30000)
    assert result["rate_bps"] == 500 and result["eta_seconds"] == 1940 and result["rate_kind"] == "estimate"
    clock[0] = 49
    assert svc._pace(job)["rate_bps"] == 500
    clock[0] = 70
    assert svc._pace(job)["rate_kind"] == "stale"
    assert report(72, 30000, "waiting_review")["rate_bps"] is None
    assert report(84, 40000)["rate_bps"] is None
    assert report(99, 42000, rate=1250, precision="bytes")["rate_kind"] == "measured"
    assert report(110, 990000, "verifying")["eta_seconds"] is None
    assert report(124, 990000, "receiving")["rate_bps"] is None
    for t in (135, 146, 157):
        result = report(t, 990000)
    assert result["rate_kind"] == "unchanged"


def test_forget_history_only_when_confirmed_orphaned(api, tmp_path, sample):
    from test_local_copies import accept, finish, select
    client, ctx = api
    original, dest, iid, sid = prepare(api, tmp_path, sample)
    accept(client, select(client, iid, sid))
    assert finish(ctx, iid)["state"] == "ready"
    job = client.get(BASE).json()["jobs"][0]
    local = job["local_source_id"]
    url = BASE + "/" + job["job_id"] + "/forget?generation=" + str(job["generation"])
    def remove():
        return client.post(url, json={"confirm": True})
    assert remove().status_code == 409
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (local,))
    assert client.get(BASE).json()["jobs"][0]["absence"] == "offline"
    assert remove().status_code == 409
    with ctx.db.catalog_db() as c:
        c.execute("DELETE FROM libraries WHERE library_key='to'")
    orphan = client.get(BASE).json()["jobs"][0]
    assert orphan["can_forget"] and orphan["absence"] == "library_removed"
    assert client.post(url, json={"confirm": False}).status_code == 403
    assert remove().status_code == 200
    assert remove().status_code == 409
    ctx.local_copies.start()
    assert not client.get(BASE).json()["jobs"]
    assert client.get(BASE).json()["queue"]["failed"] == 0
    assert original.read_bytes() == sample and next(dest.rglob("*.mp4")).read_bytes() == sample
    with ctx.db.user_db() as c:
        assert c.execute("SELECT state FROM local_copy_jobs WHERE job_id=?", (job["job_id"],)).fetchone()[0] == "ready"
