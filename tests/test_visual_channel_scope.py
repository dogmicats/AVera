"""Shared templates, private creations and unclaimed legacy rows."""
from test_subscription_inventory import api
from test_source_clues import viewer


def test_channel_scope(api):
    c, ctx = api
    other = viewer(c)
    ctx.vision._auto_backfill_kicked = True
    compat = "/api/user/visual-channels"
    native = "/api/v1/ai/visual-channels"
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO visual_channels(slug,name,prompt_text,created_at) VALUES(?,?,?,?)",
                   ("custom-123456789a", "旧定义", "unknown-owner", "then"))
    a = c.post(compat, json={"name": "同名", "prompt": "private-alpha"}).json()
    assert a["id"]
    assert "private-alpha" not in c.get(native, headers=other).text
    b = c.post(native, headers=other, json={"name": "同名", "prompt": "private-beta"}).json()
    for path in [compat, native, "/api/user/ai/visual-channels"]:
        for headers, own, foreign in [({}, a, b), (other, b, a), ({}, a, b)]:
            response = c.get(path, headers=headers)
            assert response.is_success and "no-store" in response.headers["cache-control"]
            assert own["prompt"] in response.text and foreign["prompt"] not in response.text
            assert "unknown-owner" not in response.text
            assert any(it["is_preset"] for it in response.json()["items"])
    for ref in [a["id"], a["slug"]]:
        assert c.get(f"{compat}/{ref}/stills", headers=other).status_code == 404
        assert c.delete(f"{compat}/{ref}", headers=other).status_code == 404
        assert "同名" not in c.get(native + "/query", params={"q":ref}, headers=other).text
    assert c.delete(f"{compat}/{b['id']}", headers=other).is_success
    assert "private-beta" not in c.get(compat, headers=other).text
    assert "private-alpha" in c.get(compat).text
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM visual_channels WHERE name='旧定义'").fetchone()[0] == 1


def test_imported_templates_are_distinct_from_membership_and_keep_links(api, monkeypatch):
    c, ctx = api
    other = viewer(c)
    ctx.vision._auto_backfill_kicked = True
    monkeypatch.setattr(ctx.vision, "text_embeddings", lambda *_: ("", []))
    url = "/api/user/visual-channels"
    with ctx.db.user_db() as db:
        ids = []
        for n, name, prompt, preset in [
            ("17", "旧组合", "同一组", 1), ("18", "旧组合", "同一组", 1),
            ("19", "旧组合", "不同规则", 1), ("20", "原解锁", "私人原定义", 2),
            ("21", "手选", "同一组", 0), ("22", "手选", "同一组", 0),
            ("23-unknown", "无法确认", "待核对", 2),
        ]:
            ids.append(db.execute(
                "INSERT INTO visual_channels(user_id,slug,name,prompt_text,is_preset,created_at) "
                "VALUES(1,?,?,?,?,'then')", ("legacy-vc-"+n, name, prompt, preset)
            ).lastrowid)
    for path in [url, "/api/v1/ai/visual-channels", "/api/user/ai/visual-channels"]:
        own = c.get(path).json()["items"]
        old = [row for row in own if row["slug"].startswith("legacy-vc-")]
        assert {row["id"] for row in old} == {ids[x] for x in (0, 2, 3, 4, 5)}
        assert not any(row["slug"].startswith("legacy-vc-") for row in c.get(path, headers=other).json()["items"])
    for ref in (ids[1], "legacy-vc-18", ids[3], "legacy-vc-20"):
        assert c.get(f"{url}/{ref}/stills").is_success
        assert c.get(f"{url}/{ref}/stills", headers=other).status_code == 404
    with ctx.db.user_db() as db:
        assert db.execute("SELECT COUNT(*) FROM visual_channels WHERE slug LIKE 'legacy-vc-%'").fetchone()[0] == 7
