"""Hiding metadata must not mutate a shared work, subscription or a different account."""
import pytest

from server.domains.catalog_visibility import remember
from test_source_clues import viewer
from test_subscription_inventory import api, _catalog, _source

HIDDEN = "/api/v1/hidden-metadata/"
OWNER = {"expected_user_id": 1}


def apply(ctx, selected):
    with ctx.db.user_db() as u, ctx.db.catalog_db() as c:
        u.execute("BEGIN IMMEDIATE")
        return remember(u, c, 1, selected)


def test_hide_only_me_and_restore_preserves_decision(api):
    client, ctx = api
    other = viewer(client)
    uid = client.get("/api/v1/auth/me", headers=other).json()["user_id"]
    records = [(_catalog(ctx, f"FILM-{i}"), f"FILM-{i}") for i in range(101, 135)]
    visible, key = records[-1]
    with ctx.db.user_db() as u:
        from server.db.connection import utc_now_iso
        u.execute("INSERT INTO tombstone_ledger(user_id,canonical_key,reason,created_at) VALUES(?,?,?,?)",
                  (1, key, "legacy_skipped", utc_now_iso()))

    def count(headers=None):
        return client.get("/api/user/browse?stock=missing", headers=headers or {}).json()["total"]

    assert count() == 34
    assert apply(ctx, records) == 34 and apply(ctx, records) == 0
    assert count() == 0 and count(other) == 34
    assert client.get("/api/user/config").json()["hidden_metadata_count"] == 34
    assert client.get("/api/user/config", headers=other).json()["hidden_metadata_count"] == 0
    res = client.post(HIDDEN + "list", json=OWNER)
    assert res.is_success and "no-store" in res.headers["cache-control"]
    assert len(res.json()["items"]) == 30 and res.json()["total"] == 34
    items = client.post(HIDDEN + "list", json={**OWNER, "offset": 30}).json()["items"]
    assert len(items) == 4 and items[-1]["id"] == visible
    item, = client.post(HIDDEN + "list", json={**OWNER, "q": key.lower()}).json()["items"]
    assert set(item) == {"id", "canonical_key", "number", "title"}
    assert client.post(HIDDEN + "list", headers=other, json=OWNER).status_code == 403
    args = {**OWNER, "item_id": visible}
    assert client.post(HIDDEN + "restore", headers=other, json=args).status_code == 403
    assert client.post(HIDDEN + "restore", headers=other, json={**args, "expected_user_id":uid}).status_code == 409
    secret = ctx.auth.create_scoped_token(1, "Catalog", "mcp:admin")
    token = {"Authorization": "Bearer " + secret["token"]}
    assert client.post(HIDDEN + "list", headers=token, json=OWNER).status_code == 403
    assert client.post(HIDDEN + "restore", headers=token, json=args).status_code == 403
    assert count() == 0
    assert client.post(HIDDEN + "restore", json=args).is_success
    assert count() == 1 and count(other) == 34
    assert client.post(HIDDEN + "restore", json=args).status_code == 409
    with ctx.db.user_db() as u:
        assert u.execute("SELECT reason FROM tombstone_ledger WHERE user_id=1 AND canonical_key=?", (key,)).fetchone()[0] == "legacy_skipped"


def test_hidden_is_automatic_only_until_any_file_and_not_on_reused_id(api):
    client, ctx = api
    k = "FILM-112"
    i = _catalog(ctx, k)
    assert apply(ctx, [(i,k)]) == 1
    assert ctx.smart_groups.hidden_metadata_ids(1) == {i}
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET canonical_key='FILM-210' WHERE id=?", (i,))
    assert not ctx.smart_groups.hidden_metadata_ids(1)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET canonical_key=? WHERE id=?", (k, i))
    assert ctx.smart_groups.hidden_metadata_ids(1) == {i}
    _source(ctx, i, k, online=False)
    assert client.get("/api/user/config").json()["hidden_metadata_count"] == 0
    assert client.get("/api/user/browse?stock=owned").json()["total"] == 1
    assert client.post(HIDDEN + "list", json=OWNER).json()["items"] == []


def test_stale_batch_fails_closed_and_group_members_remain_shared(api):
    client, ctx = api
    first = _catalog(ctx,"FILM-113")
    second = _catalog(ctx,"FILM-114")
    _source(ctx, second, "second")
    with pytest.raises(ValueError):
        apply(ctx, [(first, "FILM-113"), (second, "FILM-114")])
    assert not ctx.smart_groups.hidden_metadata_ids(1)
    payload = {"filter": {"library_query": {"stock":"missing"}}}
    grp = client.post("/api/v1/groups", json={"name":"catalog", **payload}).json()["group"]
    assert grp["item_count"] == 1
    assert apply(ctx, [(first, "FILM-113")]) == 1
    assert client.post("/api/v1/groups/preview", json=payload).json()["total"] == 0
    assert client.post("/api/v1/groups/recompute").is_success
    def result(user):
        return next(row["item_count"] for row in ctx.smart_groups.list_groups(user_id=user)
                    if row["group_key"]==grp["group_key"])
    assert result(1) == 0 and result(2) == 1


def test_removed_subscriptions_across_batches_are_owner_only(api):
    from server.db.connection import utc_now_iso
    from test_subscription_inventory import upsert_catalog_item

    _, ctx = api
    ids = []
    with ctx.db.catalog_db() as c:
        for i in range(502):
            key = f"TEST-{i}"
            iid = upsert_catalog_item(c, canonical_key=key, number=key, title=key)
            ids.append(iid)
            c.execute("INSERT INTO removed_review_sources VALUES(?,?,'sample',?,1,'',0,'{}','1')",
                      (i + 1, iid, key))
    with ctx.db.user_db() as u:
        now = utc_now_iso()
        for i in (0, 501, 999):
            u.execute("INSERT INTO personal_works(id,user_id,canonical_key,first_origin,created_at,updated_at) "
                      "VALUES(?,1,?,'sample',?,?)", ((1 << 46) + i, f"TEST-{i}", now, now))
    hidden = ctx.smart_groups.get_hidden_item_ids
    assert hidden(user_id=1) == set(ids[1:-1])
    assert hidden(user_id=2) == set(ids)
    assert not hidden(user_id=1, include_removed=True)
