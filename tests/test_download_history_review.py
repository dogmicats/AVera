"""Owner-only, single saved-link review. All providers here are in-process fixtures."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import threading

import pytest

from server.downloads import queue as q
from server.ingest import work_index
from test_download_center import BASE, LEFT, attach, connect, put, txn
from test_download_intents import planned, resource, store
from test_download_selection import bind, grant, scoped, selection, sent, wake
from test_source_clues import HINT, KEY, keep, viewer
from test_subscription_inventory import _catalog, _item, _source, api


WHEN = "2024-09-15T16:24:12Z"
REF = hashlib.sha256(b"earlier order").hexdigest()


def history(ctx, stage="queued", key=KEY):
    with txn(ctx) as c:
        c.execute("INSERT INTO work_prior_choices VALUES(1,?,?,?,?)", (key, REF, stage, WHEN))


def picked(c, iid, uri=HINT):
    r = c.post(BASE+"/links/save", json=dict(item_id=iid, selected_uri=uri))
    assert r.is_success
    return dict(link_id=r.json()["id"], provider=LEFT)


def submit(c, draft, revision, **options):
    return c.post(BASE+"/selections", json={**draft, "plan_revision": revision, **options})


def counts(ctx):
    with ctx.db.user_db() as c:
        return tuple(c.execute("SELECT COUNT(*) FROM "+t).fetchone()[0] for t in (
            "download_tasks", "download_intents", "work_decisions", "download_receipts"))


def test_preview_preserves_specific_safe_reason_and_does_not_leak(api, monkeypatch):
    c, ctx = api
    receiver = attach(ctx)
    connect(c)
    draft = dict(link_id=store(c, resource()), provider=LEFT)
    blocked = planned(c, draft, folder_key="obsolete")
    assert not blocked["can_confirm"] and not blocked["service"] and not blocked["folder"]
    assert "请选择该账号已经绑定的目录" in blocked["note"]
    blocked = planned(c, draft, once_folder_id="never-browsed")
    assert "文件夹或服务已变化" in blocked["note"]
    monkeypatch.setattr(ctx.downloads.links, "resolve",
                        lambda *_: (_ for _ in ()).throw(ValueError("bad input "+HINT)))
    assert not planned(c, draft)["can_confirm"]
    assert counts(ctx) == (0, 0, 0, 0) and not sent(receiver)


@pytest.mark.parametrize("stage,label", [("queued", "已排队"), ("verify", "待核对")])
def test_history_requires_a_fresh_explicit_single_review(api, stage, label):
    c, ctx = api
    receiver = attach(ctx)
    connect(c)
    draft = dict(link_id=store(c, resource()), provider=LEFT)
    history(ctx, stage)
    view = planned(c, draft)
    assert view["service"] == LEFT and view["folder"] == "已选目录"
    assert not view["can_confirm"] and not view["existing"]
    assert label in view["note"] and "当前片库暂无文件" in view["note"]
    assert view["history_review"] == dict(stage=stage, observed_at=WHEN)
    assert REF not in json.dumps(view)
    rev = view["revision"]
    assert rev and not submit(c, draft, rev).is_success
    assert not submit(c, draft, "", confirm_history=True).is_success
    assert not submit(c, draft, rev, confirm_history="true").is_success
    with pytest.raises(ValueError, match="预览已变化"):
        ctx.downloads.planning.select(1, session="different-session", plan_revision=rev,
                                      confirm_history=True, **draft)
    assert not c.post(BASE+"/preview", json={"picks":[dict(draft, confirm_history=True)]}).is_success
    multi = c.post(BASE+"/preview", json={"picks":[draft, draft]}).json()
    assert not multi["groups"] and not any(row.get("history_review") for row in multi["items"])
    assert not submit(c, draft, multi["items"][0]["revision"], confirm_history=True).is_success
    assert counts(ctx) == (0, 0, 0, 0)
    result = submit(c, dict(draft, folder_key=view["folder_key"]), rev, confirm_history=True)
    assert result.is_success and result.json()["created"]
    assert not submit(c, draft, rev, confirm_history=True).is_success
    assert not sent(receiver)
    with ctx.db.user_db() as db:
        assert db.execute("SELECT stage FROM work_prior_choices").fetchone()[0] == stage
        assert db.execute("SELECT decision FROM work_decisions WHERE user_id=1 AND canonical_key=?", (KEY,)).fetchone()[0] == "wanted"
        assert db.execute("SELECT count(*) FROM download_tasks").fetchone()[0] == 1
    ctx.downloads.dispatch.enabled = True
    wake(ctx)
    wake(ctx)
    assert len(sent(receiver)) == 1


def test_fulfilled_bookmarks_compare_the_selected_edition(api):
    c, ctx = api
    receiver = attach(ctx)
    connect(c)
    another = resource(tags="-4K", char="f")
    keep(c)
    iid = _item(c, KEY)["id"]
    with txn(ctx) as db:
        db.execute("UPDATE subscription_pool_items SET meta_json=? WHERE id=?",
                   (json.dumps({"links":[HINT, another]}), iid))
    same, other = picked(c, iid), picked(c, iid, another)
    original = _catalog(ctx, KEY)
    _source(ctx, original, "ordinary")
    with txn(ctx) as db:
        db.execute("UPDATE subscription_pool_items SET decision='fulfilled' WHERE id=?", (iid,))
    present = planned(c, same)
    assert "片库已有该版本，不会重复提交" in present["note"] and present["existing"]
    assert not submit(c, same, present["revision"], confirm_history=True).is_success
    different = planned(c, other)
    assert different["can_confirm"] and different["purpose"] == "补版本"
    assert not submit(c, other, different["revision"], confirm_history=True).is_success
    assert submit(c, other, different["revision"]).is_success
    assert not c.post(BASE+"/preview", json={"picks":[dict(item_id=iid, selected_uri=another, provider=LEFT)]}).is_success
    with ctx.db.user_db() as db:
        assert db.execute("SELECT decision FROM subscription_pool_items WHERE id=?", (iid,)).fetchone()[0] == "fulfilled"
    ctx.downloads.dispatch.enabled = True
    wake(ctx)
    assert len(sent(receiver)) == 1


def test_live_hint_and_changed_reference_never_reuse_review(api, monkeypatch):
    c, ctx = api
    receiver = attach(ctx)
    connect(c)
    draft = dict(link_id=store(c, resource()), provider=LEFT)
    hint = {"stage": "verify", "decision": "wanted", "reference": REF}
    def prior(uid, keys):
        return {KEY: [hint]} if uid == 1 and KEY in keys else {}
    monkeypatch.setattr(ctx.plugins, "review_history", prior)
    view = planned(c, draft)
    assert view["history_review"] == dict(stage="verify", observed_at="")
    hint["reference"] = hashlib.sha256(b"another receipt").hexdigest()
    assert submit(c, draft, view["revision"], confirm_history=True).status_code == 409
    fresh = planned(c, draft)
    assert fresh["revision"] != view["revision"]
    assert not submit(c, draft, fresh["revision"]).is_success
    assert not sent(receiver) and not any(counts(ctx))
    assert submit(c, draft, fresh["revision"], confirm_history=True).is_success


def test_concurrent_double_click_and_rollback_do_not_consume_review(api, monkeypatch):
    c, ctx = api
    receiver = attach(ctx)
    connect(c)
    draft = dict(link_id=store(c, resource()), provider=LEFT)
    history(ctx)
    rev = planned(c, draft)["revision"]
    def fail(conn, *args, **kwargs):
        assert conn.in_transaction and conn.execute("SELECT COUNT(*) FROM download_tasks").fetchone()[0] == 1
        raise ValueError("中断写入")
    with monkeypatch.context() as patch:
        patch.setattr(work_index, "record", fail)
        assert submit(c, draft, rev, confirm_history=True).status_code == 409
    assert not any(counts(ctx))
    gate = threading.Barrier(2)
    def click():
        gate.wait(timeout=5)
        return submit(c, draft, rev, confirm_history=True).status_code
    with ThreadPoolExecutor(2) as pool:
        codes = [f.result(timeout=15) for f in [pool.submit(click), pool.submit(click)]]
    assert sorted(codes) == [200, 409]
    assert counts(ctx)[:3] == (1, 1, 1)
    ctx.downloads.dispatch.enabled = True
    wake(ctx)
    wake(ctx)
    assert len(sent(receiver)) == 1


@pytest.mark.parametrize("changed", [
    "account", "receipt", "task", "same_resource", "stopped", "completed", "offline", "ignored",
    "uncertain", "tombstone", "folder", "service", "same_version", "removed", "other_user",
])
def test_history_never_overrides_other_guards(api, changed):
    c, ctx = api
    receiver = attach(ctx)
    connect(c)
    draft = dict(link_id=store(c, resource(tags="-4K")), provider=LEFT)
    history(ctx)
    rev = planned(c, draft)["revision"]
    if changed == "account":
        receiver.service = "another"
        # Interactive status refuses a new identity. Simulate an independent
        # account change between the preview and the guarded write as well.
        assert c.post(BASE+"/providers/"+LEFT+"/status", json={}).status_code == 503
        with txn(ctx) as db:
            db.execute("UPDATE download_accounts SET account_ref='another-1'")
    elif changed == "receipt":
        with txn(ctx) as db:
            iid = db.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,"
                             "created_at,updated_at) VALUES(1,?,'from_test','pending',?,?)", (KEY, WHEN, WHEN)).lastrowid
            db.execute("INSERT INTO pool_deliveries(user_id,item_id,action,state,updated_at) "
                       "VALUES(1,?,'receive','unknown',?)", (iid, WHEN))
    elif changed in ("task", "same_resource", "stopped", "completed"):
        if changed == "same_resource":
            put(ctx, ck="OTHER-819", link=resource(tags="-4K"))
        else:
            put(ctx, link=resource(tags="-4K", char="b"))
            with txn(ctx) as db:
                if changed == "stopped":
                    db.execute("UPDATE download_tasks SET state='cancelled',issue='stopped_tracking'")
                elif changed == "completed":
                    iid = _catalog(ctx, KEY)
                    _source(ctx, iid, "earlier")
                    db.execute("UPDATE download_tasks SET state='completed',item_id=?", (iid,))
    elif changed in ("offline", "same_version"):
        _source(ctx, _catalog(ctx, KEY), "feature-4K", ["4K"], online=changed!="offline")
    elif changed == "other_user":
        headers = viewer(c)
        r = c.post(BASE+"/selections", headers=headers, json=dict(draft, plan_revision=rev, confirm_history=True))
        assert r.status_code in (403,409)
        assert not any(counts(ctx))
        return
    else:
        with txn(ctx) as db:
            if changed == "removed":
                db.execute("DELETE FROM download_saved_links")
            elif changed == "tombstone":
                db.execute("INSERT INTO tombstone_ledger(user_id,canonical_key,created_at) VALUES(1,?,?)", (KEY, WHEN))
            elif changed == "folder":
                db.execute("DELETE FROM download_destinations")
            elif changed == "service":
                ctx.plugins._download_providers.clear()
            else:
                db.execute("UPDATE work_prior_choices SET stage=?", (changed,))
    before = counts(ctx)
    fresh = planned(c, draft)
    assert not fresh["can_confirm"] and "history_review" not in fresh
    assert not submit(c, draft, rev, confirm_history=True).is_success
    assert not submit(c, draft, fresh["revision"], confirm_history=True).is_success
    assert counts(ctx) == before and not sent(receiver)


def test_scoped_saved_pool_review_rechecks_grant_and_original_route(scoped):
    c, ctx, receiver, iid = scoped
    grant(ctx)
    bind(c)
    current = selection(c, iid)
    with txn(ctx) as db:
        db.execute("DELETE FROM work_decisions")
        db.execute("UPDATE subscription_pool_items SET decision='pending' WHERE id=?", (iid,))
    draft = dict(picked(c, iid), selection_revision=current["selection_revision"])
    history(ctx, "verify")
    view = planned(c, draft)
    assert view["history_review"]["stage"] == "verify"
    for payload in [dict(current), dict(current, confirm_history=True, plan_revision=view["revision"])]:
        assert not c.post(BASE+"/selections", json=payload).is_success
    grant(ctx, False)
    assert not submit(c, draft, view["revision"], confirm_history=True).is_success
    grant(ctx)
    draft["selection_revision"] = selection(c, iid)["selection_revision"]
    assert not submit(c, draft, view["revision"], confirm_history=True).is_success
    assert not any(counts(ctx))
    fresh = planned(c, draft)
    assert submit(c, draft, fresh["revision"], confirm_history=True).is_success
    with ctx.db.user_db() as db:
        assert db.execute("SELECT item_id,decision FROM work_decisions").fetchone()[:] == (iid, "wanted")
        assert db.execute("SELECT pool_item_id FROM download_confirmations").fetchone()[0] == iid
    wake(ctx)
    assert len(sent(receiver)) == 1


@pytest.mark.parametrize("change", ["unchanged", "source", "grant", "saved", "arrived"])
def test_scoped_fulfilled_bookmark_requires_current_source_until_dispatch(scoped, change):
    c, ctx, receiver, iid = scoped
    grant(ctx)
    bind(c)
    uri = resource(tags="-4K", char="e")
    with txn(ctx) as db:
        db.execute("UPDATE subscription_pool_items SET meta_json=? WHERE id=?",
                   (json.dumps({"links":[HINT, uri]}), iid))
    draft = dict(picked(c, iid, uri), selection_revision=selection(c, iid)["selection_revision"])
    original = _catalog(ctx, KEY)
    _source(ctx, original, "normal")
    with txn(ctx) as db:
        db.execute("UPDATE subscription_pool_items SET decision='fulfilled' WHERE id=?", (iid,))
        # A completed other resource is not permission to re-send that old copy.
        old = q.enqueue(db, dict(user_id=1, canonical_key=KEY, provider=LEFT, source="pool",
                        source_ref=f"pool:{iid}", destination_key="manual", uri=HINT), origin="pool")
        db.execute("UPDATE download_tasks SET state='completed',item_id=? WHERE task_id=?", (original, old["task_id"]))
    view = planned(c, draft)
    assert view["can_confirm"] and not view.get("history_review")
    assert submit(c, draft, view["revision"]).is_success
    if change == "grant":
        grant(ctx, False)
    elif change == "arrived":
        _source(ctx, original, "now-4K", ["4K"])
    elif change in ("saved", "source"):
        with txn(ctx) as db:
            if change == "saved":
                db.execute("DELETE FROM download_saved_links WHERE id=?", (draft["link_id"],))
            else:
                db.execute("UPDATE subscription_pool_items SET meta_json='{}' WHERE id=?", (iid,))
    wake(ctx)
    wake(ctx)
    assert len(sent(receiver)) == int(change == "unchanged")
    with ctx.db.user_db() as db:
        assert db.execute("SELECT decision FROM subscription_pool_items WHERE id=?", (iid,)).fetchone()[0] == "fulfilled"


def test_missing_folder_must_be_chosen_again_before_confirming_history(api):
    c, ctx = api
    receiver = attach(ctx)
    history(ctx)
    draft = dict(link_id=store(c, resource()), provider=LEFT)
    pending = planned(c, draft)
    assert not pending["can_confirm"] and not pending.get("history_review")
    assert "先连接服务并选好文件夹" in pending["note"]
    assert not submit(c, draft, pending["revision"], confirm_history=True).is_success
    connect(c)
    explicit = dict(draft, once_folder_id="6")
    view = planned(c, explicit)
    assert view["history_review"]["observed_at"] == WHEN and view["folder"] == "已选目录"
    assert not submit(c, draft, view["revision"], confirm_history=True).is_success
    assert not submit(c, explicit, pending["revision"], confirm_history=True).is_success
    assert not any(counts(ctx)) and not sent(receiver)
    assert submit(c, explicit, view["revision"], confirm_history=True).is_success


def test_mutated_observation_invalidates_and_cancelled_unsent_does_not_lock_forever(api):
    c, ctx = api
    receiver = attach(ctx)
    connect(c)
    task = put(ctx, link=resource())
    with txn(ctx) as db:
        db.execute("UPDATE download_tasks SET state='cancelled' WHERE task_id=?", (task["task_id"],))
    _source(ctx, _catalog(ctx, KEY), "basic")
    draft = dict(link_id=store(c, resource(tags="-4K", char="d")), provider=LEFT)
    history(ctx)
    view = planned(c, draft)
    assert "暂无该版本" in view["note"] and "history_review" in view
    with txn(ctx) as db:
        db.execute("UPDATE work_prior_choices SET observed_at='bad-input-never-display'")
    assert submit(c, draft, view["revision"], confirm_history=True).status_code == 409
    changed = planned(c, draft)
    assert changed["history_review"]["observed_at"] == "" and "bad-input" not in json.dumps(changed)
    assert submit(c, draft, changed["revision"], confirm_history=True).is_success
    assert not sent(receiver)


def test_rebound_and_removed_fulfilled_source_never_grant_delivery(scoped):
    c, ctx, receiver, iid = scoped
    grant(ctx)
    bind(c)
    draft = dict(picked(c, iid), selection_revision=selection(c, iid)["selection_revision"])
    with txn(ctx) as db:
        db.execute("UPDATE subscription_pool_items SET decision='fulfilled',canonical_key='DEMO-222' WHERE id=?", (iid,))
    changed = planned(c, draft)
    assert "原作品或链接已变化" in changed["note"] and not changed["can_confirm"]
    with txn(ctx) as db:
        db.execute("UPDATE subscription_pool_items SET canonical_key=?,meta_json='{}' WHERE id=?", (KEY, iid))
        db.execute("DELETE FROM work_origins WHERE canonical_key=?", (KEY,))
        db.execute("DELETE FROM sniff_scoped WHERE canonical_key=?", (KEY,))
    missing = planned(c, draft)
    assert "所选链接已变化" in missing["note"] and not missing["can_confirm"]
    with txn(ctx) as db:
        db.execute("DELETE FROM subscription_pool_items WHERE id=?", (iid,))
    assert not planned(c, draft)["can_confirm"]
    assert not sent(receiver)
