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
