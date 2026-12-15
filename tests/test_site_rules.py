import copy
import json
import time
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from server.db.connection import DatabaseManager
from server.plugins import site_updates as packs
from server.plugins.site_adapters import DEFAULTS, SiteError, sites, validate
from server.plugins.site_rules import SiteRules
from tools.site_pack import catalogue, make_record, template


@pytest.fixture
def signer():
    key = Ed25519PrivateKey.generate()

    def sign(plugin):
        return make_record(key, "Sample Studio", plugin)
    return sign


def local(tmp):
    db = DatabaseManager(tmp / "db", tmp / "backups")
    db.init_and_migrate()
    router = SimpleNamespace()
    db.site_rules = router.site_rules = SiteRules(db, router)
    return db.site_rules


def select(rules, record):
    rules.check(content=json.dumps(record))
    candidate, = rules.read()["pending"]
    assert candidate["id"] == record["plugin"]["id"]
    return dict(site=candidate["id"], base=candidate["base"], digest=candidate["digest"],
                fingerprint=candidate["fingerprint"])


def test_publish_one_edit_preserves_other_signed_revisions_and_last_nondefault_settings(signer):
    edited = template("javdb")
    edited.update(version=6, origin="https://moved.example", routes={"/v/": "/video/"})
    kept = signer(template("drama.calendar"))
    old = catalogue([kept, signer(edited)])
    changed = template("javdb", old)
    assert changed["origin"] == edited["origin"] and changed["version"] == 7
    assert changed["routes"] == edited["routes"]
    changed.update(note="迁移到新版页面", markers={"cover": "poster"})
    updated = signer(changed)
    rows, bad = packs.decode_index(catalogue([updated], old))
    assert not bad and rows == [kept, updated]
    for wrong in ([updated, updated], [signer(edited)],
                  [make_record(Ed25519PrivateKey.generate(), "Sample Studio", changed)]):
        with pytest.raises(SiteError):
            catalogue(wrong, old)
    with pytest.raises(SiteError):
        template("javbus", old)
    damaged = json.loads(old)
    damaged["packages"][0]["plugin"]["note"] = "无法验证"
    with pytest.raises(SiteError):
        catalogue([updated], packs.canonical(damaged))


def test_every_default_is_exportable_and_individually_signed(signer):
    samples = [signer(template(site)) for site in DEFAULTS]
    index = dict(format=packs.INDEX, packages=samples)
    assert packs.decode_index(packs.canonical(index)) == (samples, 0)
    old = copy.deepcopy(samples)
    samples[0]["plugin"]["origin"] = "https://sub.example"
    kept, errors = packs.decode_index(packs.canonical(index))
    assert kept == old[1:] and errors == 1
    for s in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{', b'X' * (packs.MAX_BYTES+1), b'\xff'):
        with pytest.raises(SiteError):
            packs.decode_index(s)


@pytest.mark.parametrize("field,value", [
    ("origin", "https://a.example/"), ("origin", "http://a.example"), ("version", True),
    ("origin", "https://host.example:443"), ("origin", "https://example.local"), ("origin", "https://192.0.2.1"),
    ("script", "noop"), ("origin", "https://user@a.example"), ("origin", "https://a.example?arg=value"),
    ("origin", "https://a.example#tag"), ("origin", "https://example.com/path"),
    ("name", "another"), ("id", "unknown_client"), ("board", []),
])
def test_only_registered_data_declarations(field, value):
    p = template("drama.ai")
    p[field] = value
    with pytest.raises(SiteError):
        validate(p)


@pytest.mark.parametrize("field,value", [
    ("path", "//a.example"), ("card", "img[src]"), ("episode", "/x/{id}/{episode}/"),
    ("next", "/feeds/{page.attr}/"), ("title", "title?"), ("grid", "script"),
    ("path", "/feed/../index"), ("path", "/feed/%20"), ("path", "/feed/./category"),
    ("detail", "/{id}-{slug}/{id}/"), ("detail", "/path/{id}{slug}/"), ("headers", {"X": "y"}),
    ("next", "/feeds/{page!r}/"), ("card", ["div"]),
])
def test_only_finite_selectors_and_bounded_templates(field, value):
    p = template("drama.ai")
    p["board"][field] = value
    with pytest.raises(SiteError):
        validate(p)


def test_site_isolation_persistence_failure_and_replay(tmp_path, signer, monkeypatch):
    from server.ai import vision
    a = local(tmp_path / "a")
    b = local(tmp_path / "b")
    site = "javdb"
    first = template(site)
    first.update(origin="https://new.example", routes={"/search": "/lookup"})
    record = signer(first)
    args = select(a, record)
    calls = []

    def probe(router, url, **kw):
        assert not kw["follow_redirects"]
        calls.append(url)
        return 200, {}, b"JavDB"

    monkeypatch.setattr(vision, "public_fetch", probe)
    assert calls == []
    assert not a.snapshot.overrides
    assert "未替换" in a.review(**args, action="test")
    assert not a.snapshot.overrides and not b.snapshot.overrides
    a.review(**args, action="apply")
    assert calls == ["https://new.example/"] * 2
    assert a.snapshot.generation != b.snapshot.generation
    original = "https://javdb.com/search?q=A"
    assert sites(a.db).url(site, original) == "https://new.example/lookup?q=A"
    assert sites(b.router).url(site, original) == original
    assert sites(a.router).url(site, "https://personal.example/search?q=A") == "https://personal.example/search?q=A"
    assert sites(a.router).domains(site, ["https://mine.example", "https://javdb.com"]) == [
        "https://mine.example", "https://new.example"]
    a = local(tmp_path / "a")
    assert a.snapshot.origin(site) == first["origin"]
    assert "签名不同" in a.check(content=json.dumps(make_record(
        Ed25519PrivateKey.generate(), "Other Studio", dict(first, version=3))))
    assert "发生变化" in a.check(content=json.dumps(signer(dict(first, note="changed"))))
    assert "更旧" in a.check(content=json.dumps(signer(dict(first, version=1))))
    assert not a.read()["pending"]
    args2 = select(a, signer(dict(first, version=3, origin="https://third.example")))
    monkeypatch.setattr(vision, "public_fetch", lambda *a, **kw: (200, {}, b"sign in"))
    with pytest.raises(SiteError, match="原版"):
        a.review(**args2, action="apply")
    assert a.snapshot.origin(site) == first["origin"]
    monkeypatch.setattr(vision, "public_fetch", probe)
    a.review(**args2, action="apply")
    with pytest.raises(SiteError):
        a.control(site, args2["base"], "rollback")
    current = next(x for x in a.read()["items"] if x["id"] == site)
    a.control(site, current["base"], "rollback")
    a = local(tmp_path / "a")
    assert a.snapshot.origin(site) == first["origin"]
    with pytest.raises(SiteError):
        a.review(**args2, action="apply")
    assert sites(b.router).origin(site) == "https://javdb.com"


def test_feed_pin_cancel_retention_and_signed_offline(tmp_path, signer, monkeypatch):
    mgr = local(tmp_path)
    doc = signer(template("drama.net"))
    addr = "https://maintainer.example/open.json"
    hits = []

    def fetch(router, url):
        hits.append(url)
        return packs.canonical(doc)
    monkeypatch.setattr(packs, "download", fetch)
    mgr.tick()
    assert hits == []
    mgr.check(address=addr)
    offer, = mgr.read()["offers"]
    assert not mgr.read()["feeds"] and hits == [addr]
    with pytest.raises(SiteError):
        mgr.subscription(offer["id"], True, "0"*64)
    mgr.subscription(offer["id"], True, offer["fingerprint"])
    mgr = local(tmp_path)
    mgr.tick()
    mgr.tick()
    assert len(hits) == 2 and len(mgr.read()["pending"]) == 1
    assert not mgr.snapshot.overrides
    doc = make_record(Ed25519PrivateKey.generate(), "Sample Studio", dict(template("drama.net"), version=5))
    mgr.check()
    assert "签名已更换" in mgr.read()["issues"][0]
    assert mgr.read()["pending"][0]["version"] == 2
    mgr.subscription(offer["id"], False, offer["fingerprint"])
    mgr = local(tmp_path)
    folder = mgr.db.db_dir / "site-updates"
    folder.mkdir()
    (folder / "catalog.json").write_bytes(packs.canonical(signer(template("drama.calendar"))))
    mgr.tick()
    assert len(hits) == 3 and mgr.read()["pending"][0]["id"] == "drama.calendar"
    (folder / "catalog.json").write_text('{"broken":true}', encoding="utf-8")
    mgr.check()
    assert mgr.read()["issues"] and not mgr.snapshot.overrides
    assert mgr.read()["pending"][0]["id"] == "drama.calendar"
    assert mgr._next_check > time.monotonic()


def test_maintenance_handover_needs_explicit_reset_and_unpin(tmp_path, signer, monkeypatch):
    from server.ai import vision

    rules = local(tmp_path)
    site = "javdb"
    other = make_record(Ed25519PrivateKey.generate(), "Other Studio", template(site))
    monkeypatch.setattr(vision, "public_fetch", lambda *args, **kw: (200, {}, b"JavDB"))
    rules.review(**select(rules, signer(template(site))), action="apply")

    def current():
        return next(i for i in rules.read()["items"] if i["id"] == site)

    assert not current()["can_unpin"]
    with pytest.raises(SiteError):
        rules.control(site, current()["base"], "unpin")
    rules.control(site, current()["base"], "rollback")
    assert "签名不同" in rules.check(content=json.dumps(other))
    assert current()["can_unpin"] and not current()["installed"] and current()["can_rollback"]
    rules.control(site, current()["base"], "unpin")
    assert not current()["can_unpin"] and not current()["can_rollback"]
    rules.review(**select(rules, other), action="apply")
    assert current()["author"] == "Other Studio"
    assert "签名不同" in rules.check(content=json.dumps(signer(dict(template(site), version=3))))


@pytest.mark.parametrize("damage", ["identity", "old_version", "subscription", "bad_revision"])
def test_damaged_local_entry_does_not_disable_healthy_rules(tmp_path, signer, monkeypatch, damage):
    from server.ai import vision

    mgr = local(tmp_path)
    monkeypatch.setattr(vision, "public_fetch", lambda *a, **kw: (200, {}, b"JavDB"))
    for version in (2, 3):
        item = signer(dict(template("javdb"), version=version, origin="https://next.example"))
        mgr.review(**select(mgr, item), action="apply")
    with mgr.db.user_db() as db:
        key = "site_adapters.v1"
        data = json.loads(db.execute("SELECT value_json FROM app_settings WHERE key=?", (key,)).fetchone()[0])
        if damage == "identity":
            data["sites"]["bad_name"] = dict(active=None, address="https://retired.example", base="4"*24)
        elif damage == "old_version":
            data["sites"]["javdb"]["previous"]["signature"] = "unreadable"
        elif damage == "bad_revision":
            data["sites"]["javbus"] = dict(active=None, highest="unknown", base="4"*24)
        else:
            data["feeds"]["1"*24] = dict(address="https://feeds.example/news", key="3"*64)
        db.execute("UPDATE app_settings SET value_json=? WHERE key=?", (json.dumps(data), key))
    recovered = local(tmp_path)
    info = recovered.read()
    assert recovered.snapshot.origin("javdb") == "https://next.example"
    assert info["issues"] and not info["feeds"] and len(info["items"]) == len(DEFAULTS)
    site = next(r for r in info["items"] if r["id"] == "javdb")
    assert site["installed"] and site["version"] == 3
    assert site["can_rollback"] is (damage != "old_version")
    assert select(recovered, signer(template("javbus")))["site"] == "javbus"
