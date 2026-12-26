from test_pool_sources import _ready_receiver, api, ed, insert

DISPATCH = "/api/v1/pool/wanted/dispatch-ready"
RECHECK = "/api/v1/pool/wanted/recheck"


def test_scoped_dispatch_and_legacy_scan(api):
    c, ctx = api
    _ready_receiver(c, ctx)
    with ctx.db.user_db() as db:
        for n in range(1, 55):
            insert(db, n, link=ed(n, f"FERRY-{n:03}-"), decision="wanted")
        db.execute("UPDATE subscription_pool_items SET meta_json='{}' WHERE id<=50")
        db.execute("UPDATE subscription_pool_items SET user_id=2 WHERE id=54")
    for ids in (None, "53", [True], [51, "53"], [1.0], [-1]):
        assert c.post(DISPATCH, json={"item_ids": ids}).status_code == 422
    for ids in ([], list(range(1, 51)), [54]):
        assert c.post(DISPATCH, json={"item_ids": ids}).json()["dispatched"] == 0
    assert c.post(DISPATCH, json={"item_ids": [53, 53, 54]}).json()["dispatched"] == 1
    with ctx.db.user_db() as db:
        assert [r[0] for r in db.execute("SELECT canonical_key FROM download_tasks")] == ["FERRY-053"]
    assert c.post(DISPATCH, json={"limit": 1}).json()["dispatched"] == 1
    assert c.post(DISPATCH, json={"limit": 50}).json()["dispatched"] == 1
    assert c.post(DISPATCH, json={}).json()["dispatched"] == 0


def test_recheck_ready_and_resolution(api, monkeypatch):
    c, ctx = api
    fixtures = [(720, "480p"), (1080, "480p"), (720, "720p"), (720, ""), (1080, "1080p"),
                (2160, "4K"), (0, ""), (0, "720p")]
    for n, (minimum, mark) in enumerate(fixtures, 1):
        with ctx.db.user_db() as db:
            insert(db, n, link=ed(n, f"FERRY-{n:03}-{mark}-"), decision="wanted")
        assert c.put(f"/api/v1/pool/items/{n}/target", json={
            "target": {"min_resolution": minimum}, "auto_download": n != 8}).is_success
    monkeypatch.setattr(ctx.sniffer, "sniff_for_item", lambda *a, **kw: None)
    assert c.post(RECHECK, json={"limit": 10}).json()["auto_dispatched"] == 0
    _ready_receiver(c, ctx)
    res = c.post(RECHECK, json={"limit": 10}).json()
    with ctx.db.user_db() as db:
        keys = sorted(r[0] for r in db.execute("SELECT canonical_key FROM download_tasks"))
    assert keys == ["FERRY-003", "FERRY-005", "FERRY-006", "FERRY-007"], res
    assert res["auto_dispatched"] == 4
    assert c.post(RECHECK, json={}).json()["auto_dispatched"] == 0


def test_concurrent_confirmation_is_skipped_only_for_an_existing_task(api, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    c, ctx = api
    _ready_receiver(c, ctx)
    with ctx.db.user_db() as db:
        for n in (1, 2):
            insert(db, n, link=ed(n, f"FERRY-{n:03}-"), decision="wanted")
    planner = ctx.downloads.planning
    select = planner.select
    barrier = Barrier(2)

    def together(*args, **kwargs):
        barrier.wait(timeout=8)
        return select(*args, **kwargs)

    monkeypatch.setattr(planner, "select", together)
    with ThreadPoolExecutor(max_workers=2) as workers:
        replies = list(workers.map(lambda _: c.post(DISPATCH, json={"item_ids": [1]}).json(), range(2)))
    assert sorted((r["dispatched"], r["skipped"], r["failed"]) for r in replies) == [(0, 1, 0), (1, 0, 0)]
    cards = c.get("/api/v1/pool/items", params={"state": "wanted"}).json()["items"]
    assert len(next(i for i in cards if i["id"] == 1)["work"]["jobs"]) == 1

    def rejected(*args, **kwargs):
        raise ValueError("changed target")

    monkeypatch.setattr(planner, "select", rejected)
    reply = c.post(DISPATCH, json={"item_ids": [2]}).json()
    assert (reply["dispatched"], reply["skipped"], reply["failed"]) == (0, 0, 1)
    with ctx.db.user_db() as db:
        assert [r[0] for r in db.execute("SELECT canonical_key FROM download_tasks")] == ["FERRY-001"]


def test_auto_recheck_finds_authorized_tail_after_receiver_recovers(api, monkeypatch):
    c, ctx = api
    with ctx.db.user_db() as db:
        for n in range(1, 102):
            insert(db, n, link=ed(n, f"FERRY-{n:03}-1080p-"), decision="wanted")
    assert c.put("/api/v1/pool/items/1/target", json={
        "target": {"min_resolution": 720}, "auto_download": True}).is_success
    sniffed = []
    monkeypatch.setattr(ctx.sniffer, "sniff_for_item", lambda ck, **kw: sniffed.append(ck))
    assert c.post(RECHECK, json={"limit": 6}).json()["auto_dispatched"] == 0
    _ready_receiver(c, ctx)
    assert [c.post(RECHECK, json={"limit": 6}).json()["auto_dispatched"] for _ in range(2)] == [1, 0]
    assert not sniffed
    with ctx.db.user_db() as db:
        assert [r[0] for r in db.execute("SELECT canonical_key FROM download_tasks")] == ["FERRY-001"]


def test_cancel_survives_restart_until_explicit_manual_or_auto_confirmation(api):
    from fastapi.testclient import TestClient
    from server.app import create_app
    from test_download_center import BASE, attach

    c, ctx = api
    _ready_receiver(c, ctx)
    with ctx.db.user_db() as db:
        for n in (1, 2):
            insert(db, n, link=ed(n, f"FERRY-{n:03}-1080p-"), decision="wanted")
    consent = {"target": {"min_resolution": 720}, "auto_download": True}
    for n in (1, 2):
        assert c.put(f"/api/v1/pool/items/{n}/target", json=consent).is_success
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,meta_json,created_at,updated_at) "
                   "SELECT 2,canonical_key,channel,decision,meta_json,created_at,updated_at FROM subscription_pool_items WHERE id=1")
    assert c.post(RECHECK, json={}).json()["auto_dispatched"] == 2
    tasks = {t["canonical_key"]: t for t in c.get(BASE).json()["items"]}
    task = tasks["FERRY-001"]
    url = BASE + "/tasks/" + task["task_id"]
    assert c.post(url, json={"action": "cancel", "revision": task["revision"]}).is_success
    with ctx.db.user_db() as db:
        flags = [tuple(r) for r in db.execute(
            "SELECT user_id,canonical_key,json_type(meta_json,'$.auto_download'),"
            "json_extract(meta_json,'$.wait_target.min_resolution') FROM subscription_pool_items ORDER BY id")]
        assert flags == [(1, "FERRY-001", None, 720), (1, "FERRY-002", "true", 720), (2, "FERRY-001", "true", 720)]
    assert c.post(RECHECK, json={}).json()["auto_dispatched"] == 0
    fresh = create_app(ctx.settings)
    receiver = attach(fresh.state.ctx)
    restarted = TestClient(fresh, headers=dict(c.headers))
    try:
        assert restarted.post(RECHECK, json={}).json()["auto_dispatched"] == 0
        assert restarted.post(DISPATCH, json={"item_ids": [1]}).json()["dispatched"] == 1
        new = next(t for t in restarted.get(BASE).json()["items"]
                   if t["canonical_key"] == "FERRY-001" and t["state"] != "cancelled")
        assert restarted.post(BASE + "/tasks/" + new["task_id"],
                              json={"action": "cancel", "revision": new["revision"]}).is_success
        assert restarted.put("/api/v1/pool/items/1/target", json=consent).is_success
        assert restarted.post(RECHECK, json={}).json()["auto_dispatched"] == 1
        assert restarted.post(RECHECK, json={}).json()["auto_dispatched"] == 0
        assert not any(op == "submit" for op, _ in receiver.calls)
        with ctx.db.user_db() as db:
            assert db.execute("SELECT count(*) FROM download_tasks WHERE canonical_key='FERRY-002'").fetchone()[0] == 1
    finally:
        restarted.close()
