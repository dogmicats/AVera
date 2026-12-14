"""Offline, synthetic collection and handoff tests. No remote plugin calls."""
from __future__ import annotations

import secrets

import pytest

from test_subscription_inventory import api, _catalog, _item, _login, _source

KEY = "STUDY-608"
HINT = "magnet:?xt=urn:btih:" + ("0" * 40) + "&dn=" + KEY + ".mp4"
BATCH = "/api/v1/pool/items/batch-decide"


def keep(c, *, uri=HINT, title=KEY, **kwargs):
    result = c.post("/api/v1/pool/clues", json={"title": title, "uri": uri}, **kwargs)
    assert result.is_success, result.text
    return result.json()


def companion(c, note):
    result = c.post("/api/v1/pool/import-batch", json={"source_channel": "userscript_import", "items": [
        {"number": KEY, "links": [HINT + "&xl=598000000"], "state": "wanted", "ingest_note": note},
    ]})
    assert result.is_success
    return result.json()


def viewer(c):
    profile = {"username": "viewer", "password": secrets.token_urlsafe(28)}
    assert c.post("/api/v1/users", json=profile).is_success
    return _login(c, profile)


@pytest.mark.parametrize("creator_first", [True, False])
def test_creator_and_companion_share_the_clue_but_not_the_account(api, creator_first):
    c, ctx = api
    other = viewer(c)
    if creator_first:
        assert keep(c)["state"] == "wanted"
    companion(c, "我的线索")
    assert keep(c)["state"] == "shared"
    assert companion(c, "另一个提醒")["results"][0]["linked"]
    row = _item(c, KEY)
    assert row["state"] == "wanted"
    assert row["clue_notes"] == ["我的线索", "另一个提醒"]
    assert sorted(row["origins"]) == sorted(["创作者", "浏览器伴侣"])
    assert len(row["payload"]["links"]) == 1
    assert len(c.get("/api/v1/pool/items").json()["items"]) == 1
    assert not c.get("/api/v1/pool/items", headers=other).json()["items"]
    listing = f"/api/v1/ingest/sniff/{KEY}"
    assert c.get(listing).json()["items"]
    assert not c.get(listing, headers=other).json()["items"]
    assert keep(c, headers=other)["state"] == "wanted"
    assert _item(c, KEY, headers=other)["origins"] == ["创作者"]
    assert _item(c, KEY, headers=other)["clue_notes"] == []
    assert c.post(f"/api/v1/pool/items/{row['id']}/decide", json={"decision": "defer"}).is_success
    assert keep(c)["state"] == "deferred"
    assert c.post(f"/api/v1/pool/items/{row['id']}/decide", json={"decision": "tombstone"}).is_success
    assert keep(c)["state"] == "ignored"
    assert _item(c, KEY, headers=other)["state"] == "wanted"


def test_ambiguous_resource_never_guesses_a_matching_film_or_persists_a_signed_url(api):
    c, ctx = api
    assert c.post("/api/v1/pool/clues", json={"title": KEY, "uri": "https://test.invalid/view"}).status_code == 409
    assert keep(c, title="STUDY-609 " + KEY, uri=HINT)["state"] == "wanted"
    row, = c.get("/api/v1/pool/items").json()["items"]
    assert row["canonical_key"].startswith("CR-") and not row["matched_item_id"]
    _source(ctx, _catalog(ctx, KEY), KEY)
    assert _item(c, row["canonical_key"])["state"] == "wanted"


def test_failed_handoff_retry_once_never_reports_library_before_file(api):
    c, ctx = api
    other = viewer(c)
    companion(c, "原来的备注")
    row = _item(c, KEY)
    calls = []

    def action(payload):
        calls.append(payload)
        return {"accepted": len(calls) > 1, "error": "private example"}

    ctx.plugins._action_handlers["sample:save"] = {"plugin_id": "sample", "action_id": "save", "fn": action}
    body = {"item_ids": [row["id"]], "decision": "want", "trigger_action": "sample:save"}
    result = c.post(BATCH, json=body)
    assert result.json()["delivery_failed"] == 1 and "private example" not in result.text
    row = _item(c, KEY)
    assert row["state"] == "wanted" and row["delivery"]["can_retry"]
    url = f"/api/v1/pool/items/{row['id']}/retry-delivery"
    assert c.post(url, headers=other).status_code == 409
    assert c.post(url).json()["state"] == "sent"
    assert c.post(url).status_code == 409
    assert c.post(BATCH, json=body).is_success
    assert len(calls) == 2 and calls[0] == calls[1]
    assert calls[0]["ingest_note"] == "原来的备注"
    assert _item(c, KEY)["state"] == "wanted"
    iid = _catalog(ctx, KEY)
    assert _item(c, KEY)["state"] == "wanted"
    sid = _source(ctx, iid, KEY)
    row = _item(c, KEY)
    assert row["state"] == "fulfilled" and not row["delivery"]
    assert row["matched_item_id"] == iid and row["matched_source_id"] == sid
    assert c.post(url).status_code == 409 and len(calls) == 2


def test_lost_receipt_does_not_replay_external_action(api):
    c, ctx = api
    keep(c)
    row = _item(c, KEY)
    calls = []

    def uncertain(payload):
        calls.append(payload)
        raise TimeoutError("no receipt")

    ctx.plugins._action_handlers["sample:save"] = {"plugin_id": "sample", "action_id": "save", "fn": uncertain}
    body = {"item_ids": [row["id"]], "decision": "want", "trigger_action": "sample:save"}
    for _ in range(2):
        assert c.post(BATCH, json=body).json()["delivery_unknown"] == 1
    data = _item(c, KEY)
    assert data["delivery"]["state"] == "unknown" and not data["delivery"]["can_retry"]
    assert "no receipt" not in str(data) and len(calls) == 1


def test_upgrade_scopes_previously_shared_links_with_a_known_owner(api):
    from server.db.schema import USER_SCHEMA_V14

    c, ctx = api
    other = viewer(c)
    keep(c, headers=other)
    unbound = "magnet:?xt=urn:btih:" + ("1" * 40)
    with ctx.db.user_db() as con:
        con.executemany("INSERT INTO sniff_resources(canonical_key,uri,created_at) VALUES(?,?,?)",
                        [(KEY, HINT, "t1"), (KEY, unbound, "t2")])
        con.execute("DELETE FROM sniff_scoped")
        con.executescript(USER_SCHEMA_V14)
        con.executescript(USER_SCHEMA_V14)
        assert con.execute("SELECT COUNT(*) FROM sniff_scoped").fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM sniff_resources").fetchone()[0] == 2
    listing = f"/api/v1/ingest/sniff/{KEY}"
    assert [r["uri"] for r in c.get(listing).json()["items"]] == [unbound]
    assert [r["uri"] for r in c.get(listing, headers=other).json()["items"]] == [HINT]


def test_retry_cannot_switch_to_a_different_plugin_with_the_same_short_action(api):
    c, ctx = api
    keep(c)
    row = _item(c, KEY)
    handlers = ctx.plugins._action_handlers
    handlers["first:save"] = {"plugin_id": "first", "action_id": "save", "fn": lambda _: False}
    response = c.post(BATCH, json={"item_ids": [row["id"]], "decision": "want", "trigger_action": "save"})
    assert response.json()["delivery_failed"] == 1
    handlers.pop("first:save")
    received = []
    handlers["other:save"] = {"plugin_id": "other", "action_id": "save", "fn": received.append}
    retry = c.post(f"/api/v1/pool/items/{row['id']}/retry-delivery")
    assert retry.json()["state"] == "failed"
    assert not received
