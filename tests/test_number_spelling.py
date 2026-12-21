import pytest
from test_subscription_inventory import api, _catalog, _source
from test_download_center import put
from server.db.number_alias import sibling, catalog_pairs


def test_same_work(api):
    client, ctx = api
    key, alt = "GRET-38", "GRET-038"
    assert sibling(key) == alt and sibling(alt) == key
    assert not any(map(sibling, ["TEST-038", "GRET-0038", "GRET-38A", "GRET-00"]))
    iid = _catalog(ctx, key)
    _source(ctx, iid, key)
    result = client.post("/api/v1/catalog/check-batch", json={"numbers": [key, alt]}).json()["results"]
    assert result[key]["status"] == result[alt]["status"] != "missing"
    report = ctx.pool.ingest_items([{"number":alt}], subscribed=True)
    assert report["skipped_owned"] == 1 and not report["auto_pushed"], report
    assert report["results"][0]["canonical_key"] == key
    assert client.post("/api/v1/radar/candidates", json={
        "actor_key":"Sample", "canonical_key":alt, "title":alt, "runtime_sec":4000}).is_success
    assert client.get("/api/v1/radar").json()["regular_items"][0]["owned"]
    with ctx.db.catalog_db() as c:
        assert catalog_pairs(c, [alt]) == {alt:key}
        assert not c.execute("SELECT id FROM catalog_items WHERE canonical_key=?", (alt,)).fetchone()
        c.execute("UPDATE catalog_items SET episode_no='2' WHERE id=?", (iid,))
        assert not catalog_pairs(c, [alt])
        c.execute("UPDATE catalog_items SET episode_no='' WHERE id=?", (iid,))
    _catalog(ctx, alt)
    with ctx.db.catalog_db() as c:
        assert not catalog_pairs(c, [key, alt])


def test_receipts(api):
    _, ctx = api
    put(ctx, ck="GRET-38")
    with pytest.raises(ValueError, match="另一种"):
        put(ctx, ck="GRET038")



def test_scan_two_spellings_and_rescan(api, tmp_path):
    _, ctx = api
    from server.providers.local_dir import LocalDirProvider
    scan = LocalDirProvider(ctx.db).scan_library
    root = tmp_path / 'sample'
    root.mkdir()
    (root/'GRET-38.mp4').write_bytes(b'x' * 300000)
    scan('sample',root)
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT canonical_key FROM catalog_items").fetchone()[0] == 'GRET-38'
        c.execute("UPDATE catalog_items SET title='原有资料',locked_fields_json='[\"title\"]'")
    (root/'GRET-038.mp4').write_bytes(b'y' * 301000)
    for _ in range(2):
        scan('sample',root)
        with ctx.db.catalog_db() as c:
            records = [tuple(r) for r in c.execute("SELECT canonical_key,title FROM catalog_items")]
            assert records == [('GRET-38','原有资料')]
            assert c.execute("SELECT count(*) FROM catalog_sources WHERE is_online=1").fetchone()[0] == 2

def test_scoped_reverse_and_ignore(api):
    import secrets
    from test_subscription_inventory import _login
    client,ctx = api
    credentials = {"username":"viewer", "password":secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users",json={**credentials,"allowed_library_ids":["sample"]}).is_success
    limited = _login(client,credentials)
    iid = _catalog(ctx,"GRET-038")
    _source(ctx,iid,"GRET-038",library="private")
    def lookup(headers):
        return client.post("/api/v1/catalog/check-batch",json={"numbers":["GRET-38"]},
                           headers=headers).json()["results"]["GRET-38"]["status"]
    assert lookup(limited)=="missing" and lookup({})=="owned"
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO tombstone_ledger(user_id,canonical_key,created_at) VALUES(1,'GRET-38','2026-01-01')")
    report = ctx.pool.ingest_items([{"number":"GRET-038"}],subscribed=True)
    assert report["skipped_tombstone"]==1 and not report["auto_pushed"]
    with ctx.db.user_db() as c:
        assert c.execute("SELECT canonical_key FROM tombstone_ledger").fetchone()[0]=="GRET-38"


def test_concurrent_receipt_across_spelling(api):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    _,ctx = api
    gate = threading.Barrier(2)
    def submit(pair):
        gate.wait(timeout=5)
        try:
            return put(ctx,ck=pair[0],link="magnet:?xt=urn:btih:"+pair[1]*40)["created"]
        except ValueError as err:
            assert "另一种" in str(err)
            return False
    with ThreadPoolExecutor(2) as executor:
        assert sum(executor.map(submit,[("GRET-38","a"),("GRET-038","b")]))==1
    with ctx.db.user_db() as c:
        c.execute("UPDATE download_tasks SET state='cancelled',issue='stopped_tracking'")
        stored=c.execute("SELECT work_key FROM download_tasks").fetchone()[0]
    with pytest.raises(ValueError,match="另一种"):
        put(ctx,ck=sibling(stored))


def test_rescrape_preserves_spelling_and_refuses_conflict(api,monkeypatch):
    _,ctx = api
    iid = _catalog(ctx,"GRET-38")
    _source(ctx,iid,"GRET-038")
    calls = []
    def spy(kind, action, key, **kw):
        calls.append(key)
        return {"ok":True, "item_id":iid, "canonical_key":key}
    monkeypatch.setattr(ctx.triage,"run_scrape_task",spy)
    result = ctx.triage.rescrape_item(iid,"GRET-038")
    assert result["ok"] and not result["merged"] and calls == ["GRET-38"]
    _catalog(ctx,"GRET-038")
    result = ctx.triage.rescrape_item(iid,"GRET-038")
    assert not result["ok"] and calls == ["GRET-38"]


@pytest.mark.parametrize("prior", ["owned", "receipt", "stopped", "ignored", "cleared", "history"])
def test_saved_bookmark_does_not_bypass_other_spelling(api, prior):
    from test_download_history_review import attach, connect, store, resource, LEFT, planned, history, sent
    c, ctx = api
    receiver = attach(ctx)
    connect(c)
    key, alt = "GHMT-36", "GHMT-036"
    draft = dict(link_id=store(c, resource(alt)), provider=LEFT)
    if prior == "owned":
        _source(ctx, _catalog(ctx, key), key)
    elif prior in ("receipt", "stopped", "cleared"):
        put(ctx, ck=key, link=resource(key, char="b"))
        if prior != "receipt":
            with ctx.db.user_db() as u:
                u.execute("UPDATE download_tasks SET state='cancelled',issue=?",
                          ("stopped_tracking" if prior == "stopped" else "",))
    elif prior == "ignored":
        with ctx.db.user_db() as u:
            u.execute("INSERT INTO tombstone_ledger(user_id,canonical_key,created_at) "
                      "VALUES(1,?,'2026-01-01')", (key,))
    else:
        history(ctx, "queued", key)
    view = planned(c, draft)
    assert view["service"] and view["folder"]
    if prior == "cleared":
        assert view["can_confirm"]
    else:
        assert not view["can_confirm"], (prior, view.get("note"))
        if prior == "owned":
            assert "已有该版本" in view["note"]
        elif prior == "history":
            assert view.get("history_review") and "旧版" in view["note"]
        else:
            assert not view.get("history_review") and "核对" in view["note"]
    assert not sent(receiver)


def test_two_spellings_old_history_requires_exactly_one_fresh_confirmation(api):
    from test_download_history_review import (attach, connect, store, resource, LEFT, planned, history,
                                              submit, sent, wake, counts)
    c, ctx = api
    receiver = attach(ctx)
    connect(c)
    key, alt = "GHMT-36", "GHMT-036"
    draft = dict(link_id=store(c, resource(key)), provider=LEFT)
    history(ctx, "queued", alt)
    first = planned(c, draft)
    assert first["history_review"]["stage"] == "queued"
    assert not submit(c, draft, first["revision"]).is_success
    history(ctx, "verify", key)
    assert not submit(c, draft, first["revision"], confirm_history=True).is_success
    second = planned(c, draft)
    assert second["history_review"]["stage"] == "verify"
    assert submit(c, draft, second["revision"], confirm_history=True).is_success
    assert not submit(c, draft, second["revision"], confirm_history=True).is_success
    assert counts(ctx)[:3] == (1, 1, 1)
    ctx.downloads.dispatch.enabled = True
    wake(ctx)
    wake(ctx)
    assert len(sent(receiver)) == 1


@pytest.mark.parametrize("new_file", [False, True])
def test_verified_edition_rechecked_before_dispatch_across_spellings(api, new_file):
    from test_download_history_review import attach, connect, store, resource, LEFT, planned, submit, sent, wake
    c, ctx = api
    receiver = attach(ctx)
    connect(c)
    key, alt = "GHMT-36", "GHMT-036"
    original = _catalog(ctx, key)
    _source(ctx, original, "ordinary")
    draft = dict(link_id=store(c, resource(alt, tags="-4K")), provider=LEFT)
    view = planned(c, draft)
    assert view["can_confirm"] and view["purpose"] == "补版本"
    assert submit(c, draft, view["revision"]).is_success
    if new_file:
        _source(ctx, original, "other-4K", ["4K"])
    ctx.downloads.dispatch.enabled = True
    wake(ctx)
    wake(ctx)
    assert len(sent(receiver)) == (0 if new_file else 1)
