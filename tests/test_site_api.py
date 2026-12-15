"""Exercise the administrator-only path through real app and account dependencies."""
import json

from server.plugins import site_updates
from test_site_rules import signer
from test_source_clues import viewer
from test_subscription_inventory import api
from tools.site_pack import template

BASE = "/api/v1/site-rules"


def post(c, path, code=200, **body):
    res = c.post(BASE + "/" + path, json=body)
    assert res.status_code == code, res.text[:200]
    if code in (200, 409):
        assert "no-store" in res.headers["cache-control"]
    return res.json()


def review(c, record):
    package = post(c, "check", content=json.dumps(record))
    entry = next(p for p in package["pending"] if p["id"] == record["plugin"]["id"])
    return dict(site=entry["id"], base=entry["base"], digest=entry["digest"], fingerprint=entry["fingerprint"])


def test_site_board_only_signed_admin_decisions(api, signer, monkeypatch):
    c, ctx = api
    other = viewer(c)
    current = c.get(BASE)
    assert "no-store" in current.headers["cache-control"]
    assert not current.json()["feeds"] and not current.json()["pending"]
    for path in ("check", "subscription", "decide"):
        assert c.post(BASE + "/" + path, json={}, headers=other).status_code == 403
    assert c.get(BASE, headers=other).status_code == 403
    calls = []
    plugin = dict(template("drama.calendar"), origin="https://fresh.example")
    data = signer(plugin)
    from server.ingest import drama_catalog
    def read(router, url):
        calls.append(url)
        return '<article class="poster"><h3>风车</h3><span class="episode">第 2 集</span></article>'.encode()

    monkeypatch.setattr(drama_catalog, "_fetch", read)
    args = review(c, data)
    assert not calls
    assert "密钥" not in str(c.get(BASE).json())
    assert "public_key" not in str(c.get(BASE).json())
    post(c, "decide", 409, **dict(args, digest="a"*64), action="apply")
    post(c, "decide", 409, **dict(args, fingerprint="a"*64), action="test")
    assert not calls
    tested = post(c, "decide", **args, action="test")
    assert tested["pending"][0]["checked"]
    assert not ctx.site_rules.snapshot.overrides
    updated = post(c, "decide", **args, action="apply")
    assert len(calls) == 2 and calls[0] == plugin["origin"] + plugin["board"]["path"]
    assert ctx.site_rules.snapshot.overrides[args["site"]] == plugin
    assert not updated["pending"]
    post(c, "decide", 409, **args, action="apply")
    state = next(r for r in updated["items"] if r["id"] == args["site"])
    assert state["version"] == 2 and state["can_rollback"]
    assert c.get("/api/v1/short-dramas/catalog").json()["active"] is None
    assert not c.get("/api/v1/short-dramas/catalog").json()["items"]
    reverted = post(c, "decide", site=args["site"], action="rollback", base=state["base"])
    assert "v1" in reverted["message"] and "退回" in reverted["message"]
    assert not ctx.site_rules.snapshot.overrides and len(calls) == 2
    back = next(r for r in reverted["items"] if r["id"] == args["site"])
    restored = post(c, "decide", site=args["site"], action="rollback", base=back["base"])
    assert "重新使用 v2" in restored["message"] and "已撤回" not in restored["message"]
    assert ctx.site_rules.snapshot.overrides[args["site"]] == plugin and len(calls) == 2


def test_untrusted_inputs_do_not_reach_network(api, monkeypatch):
    c, ctx = api
    from server.ai import vision
    calls = []
    monkeypatch.setattr(vision, "public_fetch", lambda *a, **kw: calls.append(a))
    for addr in ["http://example.com/s.json", "https://127.0.0.1/", "https://abc.lan/file",
                 "https://host.example:8000/list", "https://host.example/list?foo=bar", "https://test.example/#test"]:
        post(c, "check", 409, address=addr)
    post(c, "check", 409, content=json.dumps(template("drama.ai")))
    post(c, "check", 409, content="not a pack")
    assert not calls
    assert not ctx.site_rules.snapshot.overrides
    assert site_updates.local_index(ctx.db.db_dir) is None


def test_manual_move_is_previewed_bound_and_separate_from_signed_rules(api, monkeypatch):
    c, ctx = api
    from server.ai import vision
    from server.plugins.site_rules import SiteRules
    calls = []

    def landing(router, url, **kw):
        calls.append(url)
        assert not kw["follow_redirects"]
        return 200, {}, b"JavDB"

    monkeypatch.setattr(vision, "public_fetch", landing)
    args = dict(site="javdb", base="builtin", origin="https://new.example")
    post(c, "address", 409, **dict(args, origin="https://new.example/foo"))
    post(c, "address", 409, **dict(args, origin="https://127.0.0.1"))
    assert not calls
    view = post(c, "address", **args)
    proof = view["trial"]["receipt"]
    post(c, "address", 409, **dict(args, origin="https://elsewhere.example"), receipt=proof)
    assert ctx.site_rules.snapshot.origin("javdb") == "https://javdb.com"
    assert len(calls) == 1
    changed = post(c, "address", **args, receipt=proof)
    post(c, "address", 409, **args, receipt=proof)
    assert ctx.site_rules.snapshot.origin("javdb") == "https://new.example"
    assert SiteRules(ctx.db, ctx.proxy_router).snapshot.origin("javdb") == "https://new.example"
    current = next(row for row in changed["items"] if row["id"] == "javdb")
    assert not current["installed"] and current["custom_origin"]
    post(c, "decide", action="clear-address", site="javdb", base=current["base"])
    assert ctx.site_rules.snapshot.origin("javdb") == "https://javdb.com"
    assert len(calls) == 1
