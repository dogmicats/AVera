"""External plugin attestation and cross-database reconciliation for upgrades."""
from contextlib import closing
import copy
import hashlib
import json
import sqlite3
import time

import pytest

from deploy.upgrade import remote_orders
from deploy.upgrade.adopt import Ineligible, _idle
from deploy.upgrade.plugins import PluginUnverified, fingerprint_tree, verify_plugins
from deploy.upgrade.reconcile import (ReconciliationError, assess_downgrade,
                                      capture_basis, verify_reconciliation)

EMPTY_COMMITMENT = hashlib.sha256(b"avera-plugins-empty-v1").hexdigest()


def _make_data(root):
    root.mkdir(parents=True, mode=0o700)
    for name in ("db", "assets", "plugins"):
        (root / name).mkdir(mode=0o700)
    with closing(sqlite3.connect(root / "db/catalog.db")) as db:
        db.executescript("""
            CREATE TABLE schema_migrations(version INTEGER);
            CREATE TABLE libraries(library_key TEXT, provider TEXT, root_path TEXT,
                                   read_only INTEGER, writeback_enabled INTEGER);
            CREATE TABLE catalog_items(id INTEGER PRIMARY KEY, canonical_key TEXT, title TEXT);
            CREATE TABLE catalog_sources(id INTEGER PRIMARY KEY, item_id INTEGER, library_key TEXT,
                                         provider TEXT, is_online INTEGER, is_strm INTEGER,
                                         file_path TEXT);
        """)
        db.execute("INSERT INTO schema_migrations VALUES (1)")
        db.execute("INSERT INTO libraries VALUES ('lib1','local','/private/media/Secret Library',0,0)")
        db.execute("INSERT INTO catalog_items VALUES (1,'ck1','Secret Title')")
        db.execute("INSERT INTO catalog_sources VALUES "
                   "(1,1,'lib1','local',0,0,'/private/media/Secret Library/film.mkv')")
        db.commit()
    with closing(sqlite3.connect(root / "db/user.db")) as db:
        db.executescript("""
            CREATE TABLE schema_migrations(version INTEGER);
            CREATE TABLE users(id INTEGER PRIMARY KEY, role TEXT, is_disabled INTEGER, username TEXT);
            CREATE TABLE favorites(user_id INTEGER, canonical_key TEXT, created_at TEXT);
            CREATE TABLE user_ratings(user_id INTEGER, canonical_key TEXT, score INTEGER);
            CREATE TABLE history(user_id INTEGER, canonical_key TEXT, position INTEGER);
            CREATE TABLE download_tasks(
                id INTEGER PRIMARY KEY, task_id TEXT, user_id INTEGER, state TEXT,
                request_id TEXT, remote_id TEXT, revision INTEGER, provider_plugin TEXT,
                issue TEXT, paused INTEGER, migration_hold INTEGER, legacy_order INTEGER,
                item_id INTEGER, progress INTEGER, account_ref TEXT, provider TEXT,
                canonical_key TEXT, resource_id TEXT, uri TEXT, source_ref TEXT, origin TEXT,
                folder_id TEXT, destination_key TEXT, checked_at INTEGER, not_before INTEGER);
            CREATE TABLE local_copy_jobs(user_id INTEGER, job_id TEXT, item_id INTEGER,
                                         source_id INTEGER, state TEXT, manifest_json TEXT, failure TEXT NOT NULL DEFAULT '');
            CREATE TABLE reading_jobs(user_id INTEGER, ticket TEXT, canonical_key TEXT, state TEXT);
            CREATE TABLE plugin_registry(plugin_id TEXT PRIMARY KEY, version TEXT, slot TEXT,
                                         status TEXT, enabled INTEGER);
            CREATE TABLE pool_deliveries(id INTEGER PRIMARY KEY, state TEXT);
            CREATE TABLE download_receipts(task_id TEXT, user_id INTEGER, revision INTEGER,
                                           state TEXT, event TEXT, occurred_at INTEGER);
            CREATE TABLE download_accounts(user_id INTEGER, provider TEXT, account_ref TEXT,
                                           plugin_id TEXT, state TEXT);
            CREATE TABLE download_destinations(user_id INTEGER, provider TEXT, account_ref TEXT,
                                               destination_key TEXT, folder_id TEXT);
            CREATE TABLE download_receiver_pins(task_id TEXT, provider TEXT, revision TEXT);
            CREATE TABLE cast_tokens(expires_at TEXT);
            CREATE TABLE play_progress(id INTEGER PRIMARY KEY, at TEXT, trusted INTEGER);
            CREATE TABLE subtitle_auto_tasks(state TEXT);
            CREATE TABLE ingest_pipeline_jobs(state TEXT);
        """)
        db.execute("INSERT INTO schema_migrations VALUES (1)")
        db.execute("INSERT INTO users VALUES (1,'admin',0,'alice')")
        db.execute("INSERT INTO favorites VALUES (1,'ck1','2026-01-01')")
        db.execute("INSERT INTO user_ratings VALUES (1,'ck1',5)")
        db.execute("INSERT INTO history VALUES (1,'ck1',10)")
        db.execute("INSERT INTO reading_jobs VALUES (1,'ticket1','ck1','done')")
        db.execute("INSERT INTO local_copy_jobs VALUES (1,'job1',1,1,'ready','{}','')")
        db.commit()
    return root


def _add_plugin(root, pid="pcloud", *, version="1.0", slot="main", idle_mode="stateless",
                supports_handoff=True, manifest=True, registry=True,
                registry_version=None, registry_slot=None, status="loaded", enabled=1):
    pdir = root / "plugins" / pid
    pdir.mkdir(mode=0o700)
    if manifest:
        data = {"id": pid, "version": version, "slot": slot,
                "upgrade_policy": {"supports_handoff": supports_handoff, "idle_mode": idle_mode}}
        (pdir / "plugin.json").write_text(json.dumps(data), encoding="utf-8")
        (pdir / "runtime.bin").write_bytes(b"never executed by verification")
    if registry:
        with closing(sqlite3.connect(root / "db/user.db")) as db:
            db.execute("INSERT INTO plugin_registry VALUES (?,?,?,?,?)",
                       (pid, version if registry_version is None else registry_version,
                        slot if registry_slot is None else registry_slot, status, enabled))
            db.commit()
    return pdir


def _add_simple_task(root, pid, state, task_id="task1"):
    with closing(sqlite3.connect(root / "db/user.db")) as db:
        db.execute(
            "INSERT INTO download_tasks(id,task_id,user_id,state,request_id,remote_id,revision,"
            "provider_plugin,account_ref,provider,canonical_key,resource_id,uri,source_ref,origin,"
            "folder_id,destination_key,checked_at,not_before,migration_hold,paused) VALUES "
            "(1,?,1,?,'req1','remote-secret',1,?,'acct-secret','pcloud','ck1',?,'uri1','src1',"
            "'origin1','folder1','dest1',1,2,0,0)",
            (task_id, state, pid, "b" * 64))
        db.commit()


def _add_valid_order(root, pid, *, now):
    pin, txid = "a" * 64, "c" * 64
    with closing(sqlite3.connect(root / "db/user.db")) as db:
        db.execute("INSERT INTO download_receipts VALUES ('task1',1,1,'sending','reserve',?)", (now,))
        db.execute("INSERT INTO download_receipts VALUES ('task1',1,2,'submitted','refresh',?)", (now,))
        db.execute("INSERT INTO download_accounts VALUES (1,'pcloud','acct-secret',?,'ready')", (pid,))
        db.execute("INSERT INTO download_destinations VALUES "
                   "(1,'pcloud','acct-secret','dest1','folder1')")
        db.execute("INSERT INTO download_receiver_pins VALUES ('task1','pcloud',?)", (pin,))
        db.execute(
            "INSERT INTO download_tasks(id,task_id,user_id,state,request_id,remote_id,revision,"
            "provider_plugin,issue,paused,migration_hold,legacy_order,item_id,progress,account_ref,"
            "provider,canonical_key,resource_id,uri,source_ref,origin,folder_id,destination_key,"
            "checked_at,not_before) VALUES "
            "(1,'task1',1,'submitted','req1','remote-secret',2,?,NULL,0,0,NULL,NULL,NULL,"
            "'acct-secret','pcloud','ck1',?,'uri1','src1','origin1','folder1','dest1',?,?)",
            (pid, "b" * 64, now - 10, now - 10 + 30))
        db.commit()
    return pin, txid


def _order_attest(pin, txid):
    def attest(task):
        return remote_orders.Witness(pin, txid)
    return attest


def _always_true(*args):
    return True


def test_clean_public_edition_needs_no_external_attestation(tmp_path):
    root = _make_data(tmp_path.resolve() / "data")
    snap = verify_plugins(root)
    assert snap.plugins == ()
    assert snap.orders_count == 0 and snap.orders_commitment == ""
    assert snap.commitment == EMPTY_COMMITMENT
    assert snap.public_summary() == {"count": 0, "orders_count": 0,
                                     "orders_commitment": "", "commitment": EMPTY_COMMITMENT}
    basis = capture_basis(root, plugin_snapshot=snap)
    assert basis["plugins"] == snap.public_summary()
    assert basis["schema"] == {"catalog": 1, "user": 1}
    assert len(basis["digest"]) == 64


@pytest.mark.parametrize("case", [
    "no_attest", "stray_file", "missing_manifest", "no_handoff", "version_mismatch",
    "attest_false", "attest_raises", "bad_name",
])
def test_unverified_plugins_fail_closed(tmp_path, case):
    root = _make_data(tmp_path.resolve() / case)
    attest = _always_true
    if case == "no_attest":
        _add_plugin(root)
        attest = None
    elif case == "stray_file":
        (root / "plugins" / "stray.txt").write_text("x", encoding="utf-8")
    elif case == "missing_manifest":
        _add_plugin(root, manifest=False)
    elif case == "no_handoff":
        _add_plugin(root, supports_handoff=False)
    elif case == "version_mismatch":
        _add_plugin(root, registry_version="2.0")
    elif case == "attest_false":
        _add_plugin(root)
        attest = lambda *args: False
    elif case == "attest_raises":
        _add_plugin(root)
        def attest(*args):
            raise RuntimeError("/private/secret/path")
    else:
        (root / "plugins" / "Bad Name").mkdir(mode=0o700)
    with pytest.raises(PluginUnverified) as err:
        verify_plugins(root, plugin_attest=attest)
    assert str(err.value) == "当前安装包含尚未核对或仍在执行的外部插件，已保留原版本并继续等待。"
    assert "private" not in str(err.value)


def test_provably_idle_stateless_plugin(tmp_path):
    root = _make_data(tmp_path.resolve() / "stateless")
    pdir = _add_plugin(root, "pcloud", idle_mode="stateless")
    calls = []

    def attest(pid, version, digest):
        calls.append((pid, version, digest))
        return True

    snap = verify_plugins(root, plugin_attest=attest)
    assert len(snap.plugins) == 1
    proof = snap.plugins[0]
    assert (proof.plugin_id, proof.version, proof.slot, proof.enabled, proof.idle_mode) == (
        "pcloud", "1.0", "main", True, "stateless")
    assert proof.tree_digest == fingerprint_tree(pdir)
    assert calls == [("pcloud", "1.0", proof.tree_digest)]
    assert snap.orders_count == 0 and snap.orders_commitment == ""

    _add_simple_task(root, "pcloud", "running")
    with pytest.raises(PluginUnverified):
        verify_plugins(root, plugin_attest=attest)


def test_receipt_attested_plugin_requires_matching_receipts(tmp_path):
    base = tmp_path.resolve()
    now = 1_000_000
    root = _make_data(base / "valid")
    _add_plugin(root, "pcloud", idle_mode="receipt_attested")
    pin, txid = _add_valid_order(root, "pcloud", now=now)
    attest_order = _order_attest(pin, txid)

    with pytest.raises(PluginUnverified):
        verify_plugins(root, plugin_attest=_always_true, now=now)

    snap = verify_plugins(root, plugin_attest=_always_true, order_attest=attest_order, now=now)
    assert snap.orders_count == 1
    assert len(snap.plugins) == 1 and snap.plugins[0].idle_mode == "receipt_attested"
    with closing(sqlite3.connect((root / "db/user.db").as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("PRAGMA query_only=1")
        conn.execute("BEGIN")
        expected = remote_orders.checkpoint(conn, attest_order, now=now)
    assert expected.count == 1 and snap.orders_commitment == expected.commitment

    for state in ("sending", "needs_review"):
        blocked = _make_data(base / state)
        _add_plugin(blocked, "pcloud", idle_mode="receipt_attested")
        _add_simple_task(blocked, "pcloud", state)
        with pytest.raises(PluginUnverified):
            verify_plugins(blocked, plugin_attest=_always_true,
                           order_attest=attest_order, now=now)

    drift = _make_data(base / "drift")
    _add_plugin(drift, "pcloud", idle_mode="receipt_attested")
    _add_valid_order(drift, "pcloud", now=now)
    with closing(sqlite3.connect(drift / "db/user.db")) as conn:
        conn.execute("DELETE FROM download_receipts WHERE revision=2")
        conn.commit()
    with pytest.raises(PluginUnverified):
        verify_plugins(drift, plugin_attest=_always_true, order_attest=attest_order, now=now)

    with pytest.raises(PluginUnverified):
        verify_plugins(root, plugin_attest=_always_true,
                       order_attest=lambda task: (_ for _ in ()).throw(RuntimeError("drift")),
                       now=now)


def test_reconciliation_forward_migration_and_failures(tmp_path):
    base = tmp_path.resolve()
    root = _make_data(base / "forward")
    before = capture_basis(root)
    for name in ("catalog.db", "user.db"):
        with closing(sqlite3.connect(root / "db" / name)) as db:
            db.execute("UPDATE schema_migrations SET version=2")
            db.commit()
    after = capture_basis(root)
    assert after["schema"] == {"catalog": 2, "user": 2}
    assert after["cross_db"] == {"matched_favorites": 1, "matched_ratings": 1,
                                 "matched_history": 1, "matched_local_copies": 1}
    verify_reconciliation(before, after, mode="upgrade")

    dropped_library = _make_data(base / "no_library")
    before = capture_basis(dropped_library)
    with closing(sqlite3.connect(dropped_library / "db/catalog.db")) as db:
        db.execute("DELETE FROM libraries")
        db.commit()
    with pytest.raises(ReconciliationError, match="catalog"):
        verify_reconciliation(before, capture_basis(dropped_library), mode="upgrade")

    dropped_favorite = _make_data(base / "no_favorite")
    before = capture_basis(dropped_favorite)
    with closing(sqlite3.connect(dropped_favorite / "db/user.db")) as db:
        db.execute("DELETE FROM favorites")
        db.commit()
    with pytest.raises(ReconciliationError, match="user"):
        verify_reconciliation(before, capture_basis(dropped_favorite), mode="upgrade")

    shifted = _make_data(base / "shifted")
    before = capture_basis(shifted)
    with closing(sqlite3.connect(shifted / "db/user.db")) as db:
        db.execute("UPDATE favorites SET canonical_key='shifted-key'")
        db.commit()
    with pytest.raises(ReconciliationError):
        verify_reconciliation(before, capture_basis(shifted), mode="upgrade")

    cross_root = _make_data(base / "cross_db")
    cross_before = capture_basis(cross_root)
    tampered = copy.deepcopy(cross_before)
    tampered["cross_db"]["matched_favorites"] -= 1
    with pytest.raises(ReconciliationError, match="cross_db"):
        verify_reconciliation(cross_before, tampered, mode="upgrade")

    downgrade = copy.deepcopy(after)
    downgrade["schema"]["user"] = 1
    with pytest.raises(ReconciliationError, match="schema"):
        verify_reconciliation(after, downgrade, mode="upgrade")

    plugin_root = _make_data(base / "plugin_deleted")
    pdir = _add_plugin(plugin_root, "pcloud", idle_mode="stateless")
    snap = verify_plugins(plugin_root, plugin_attest=_always_true)
    before = capture_basis(plugin_root, plugin_snapshot=snap)
    (pdir / "plugin.json").unlink()
    (pdir / "runtime.bin").unlink()
    pdir.rmdir()
    after = capture_basis(plugin_root, plugin_snapshot=verify_plugins(plugin_root))
    with pytest.raises(ReconciliationError, match="plugins"):
        verify_reconciliation(before, after, mode="upgrade")


def test_rollback_requires_exact_match_and_assess_downgrade(tmp_path):
    root = _make_data(tmp_path.resolve() / "rollback")
    before = capture_basis(root)
    after = capture_basis(root)
    verify_reconciliation(before, after, mode="rollback")
    with closing(sqlite3.connect(root / "db/user.db")) as db:
        db.execute("UPDATE schema_migrations SET version=2")
        db.commit()
    drifted = capture_basis(root)
    with pytest.raises(ReconciliationError, match="回退"):
        verify_reconciliation(before, drifted, mode="rollback")
    with pytest.raises(ValueError):
        verify_reconciliation(before, after, mode="other")

    same = assess_downgrade(after, {"catalog": 1, "user": 1})
    assert same["lossless"] is True and same["blocked_dbs"] == []
    assert same["current_schema"] == {"catalog": 1, "user": 1}
    assert same["target_schema"] == {"catalog": 1, "user": 1}
    assert same["preserved_counts"] == {
        "favorites": 1, "user_ratings": 1, "history": 1,
        "download_tasks": 0, "reading_jobs": 1}
    assert same["message"] == "目标版本与当前数据结构兼容，可保留新增记录安全回退。"

    older = assess_downgrade(drifted, {"catalog": 1, "user": 1})
    assert older["lossless"] is False and older["blocked_dbs"] == ["user"]
    assert older["preserved_counts"]["favorites"] == 1
    assert older["message"] == "目标版本数据结构旧于当前版本，直接回退可能无法读取新数据；已保留最新状态。"


def test_public_summaries_and_basis_do_not_expose_private_values(tmp_path):
    root = _make_data(tmp_path.resolve() / "private-root")
    pdir = _add_plugin(root, "secret-plugin", idle_mode="receipt_attested")
    now = 1_000_000
    pin, txid = _add_valid_order(root, "secret-plugin", now=now)
    snap = verify_plugins(root, plugin_attest=_always_true,
                          order_attest=_order_attest(pin, txid), now=now)
    basis = capture_basis(root, plugin_snapshot=snap)
    payload = json.dumps([snap.public_summary(), basis], sort_keys=True, ensure_ascii=False)
    for private in (str(root), str(pdir), "Secret Library", "Secret Title", "alice",
                    "acct-secret", "remote-secret", "secret-plugin"):
        assert private not in payload


def test_adopt_idle_backwards_compatibility_and_receipt_orders(tmp_path):
    base = tmp_path.resolve()
    cfg = {"host": "127.0.0.1", "port": 0}

    clean = _make_data(base / "clean")
    assert _idle(clean, cfg) is None

    unverified = _make_data(base / "unverified")
    _add_plugin(unverified, "pcloud")
    with pytest.raises(Ineligible, match="外部插件"):
        _idle(unverified, cfg)

    stateless = _make_data(base / "stateless")
    _add_plugin(stateless, "pcloud", idle_mode="stateless")
    assert _idle(stateless, cfg, plugin_attest=_always_true) is None

    receipt = _make_data(base / "receipt")
    _add_plugin(receipt, "pcloud", idle_mode="receipt_attested")
    now = int(time.time())
    pin, txid = _add_valid_order(receipt, "pcloud", now=now)
    with pytest.raises(Ineligible, match="外部插件"):
        _idle(receipt, cfg, plugin_attest=_always_true)
    assert _idle(receipt, cfg, plugin_attest=_always_true,
                 order_attest=_order_attest(pin, txid)) is None
