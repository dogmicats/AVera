"""Read-only verification of external plugins before an upgrade or handover.

Third-party plugin code is never imported or executed. A plugin is verifiable
only when its manifest, registry row, tree fingerprint, independent attestation
and (when required) durable order receipts all agree while it is provably idle.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from . import remote_orders
from .packages import digest, regular
from .recovery import _entries, assert_private_tree

_MAX_FILE = 16 * 1024 * 1024
_PLUGIN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_EMPTY_COMMITMENT = hashlib.sha256(b"avera-plugins-empty-v1").hexdigest()


class PluginUnverified(RuntimeError):
    def __init__(self, message=None):
        super().__init__(message or "当前安装包含尚未核对或仍在执行的外部插件，已保留原版本并继续等待。")


@dataclass(frozen=True)
class PluginProof:
    plugin_id: str
    version: str
    slot: str
    enabled: bool
    idle_mode: str
    tree_digest: str
    registration: str = ""


@dataclass(frozen=True)
class PluginSnapshot:
    plugins: tuple[PluginProof, ...]
    orders_count: int
    orders_commitment: str
    commitment: str

    def public_summary(self) -> dict:
        return {"count": len(self.plugins), "orders_count": self.orders_count,
                "orders_commitment": self.orders_commitment, "commitment": self.commitment}


def fingerprint_tree(root: Path) -> str:
    assert_private_tree(root)
    if not root.is_dir() or root.resolve() != root:
        raise ValueError("placement")
    entries = []
    for rel, info in _entries(root):
        rel_posix = rel.as_posix()
        if info is None:
            entries.append(["d", rel_posix])
        else:
            path = root / rel
            size = regular(path, _MAX_FILE).st_size
            entries.append(["f", rel_posix, digest(path), size])
    entries.sort(key=lambda entry: entry[1])
    raw = json.dumps(entries, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (name,)).fetchone() is not None


def _read_object(path):
    regular(path, 64 * 1024)
    obj = json.loads(path.read_bytes())
    if not isinstance(obj, dict):
        raise PluginUnverified()
    return obj


def _installed(conn, folder, registry_root):
    """Check what the host actually loaded, including legitimate directory aliases."""
    manifest = _read_object(folder / "manifest.json")
    pid = manifest.get("id")
    if not isinstance(pid, str) or not re.fullmatch("[a-z0-9][a-z0-9_-]{1,48}", pid):
        raise PluginUnverified()
    entry = manifest.get("entry", "plugin.py")
    if (not isinstance(entry, str) or not entry.endswith(".py") or ":" in entry or "\\" in entry
            or any(name in ("", ".", "..") for name in entry.split("/"))):
        raise PluginUnverified()
    regular(folder / entry, _MAX_FILE)
    companion = folder / "plugin.json"
    if companion.exists() or companion.is_symlink():
        additional = _read_object(companion)
        if any(additional.get(key) != manifest.get(key) for key in ("id", "version", "slot")):
            raise PluginUnverified()
        if any(key in additional and additional[key] != manifest.get(key)
               for key in ("name", "entry", "upgrade_policy") if key in manifest):
            raise PluginUnverified()
        if "entry" in additional and additional["entry"] != entry:
            raise PluginUnverified()
        if "upgrade_policy" not in manifest:
            manifest["upgrade_policy"] = additional.get("upgrade_policy")
    row = conn.execute(
        "SELECT manifest_json,config_json,source_type,source_path,status,enabled "
        "FROM plugin_registry WHERE plugin_id=?", (pid,)).fetchone()
    # Never resolve a path supplied by a registry row. The trusted installation
    # specifies the original root of a staged database.
    allowed = {str(folder), str(registry_root / "plugins" / folder.name)}
    if not row or row[2] != "local" or row[3] not in allowed:
        raise PluginUnverified()
    registered, config = json.loads(row[0]), json.loads(row[1])
    if (not isinstance(config, dict) or registered.get("entry") != entry or
            any(registered.get(k) != manifest.get(k) for k in ("id", "name", "slot", "version")) or
            ("upgrade_policy" in registered and registered["upgrade_policy"] != manifest.get("upgrade_policy"))
            or (row[4], row[5]) not in (("loaded", 1), ("disabled", 0), ("removed", 0))):
        raise PluginUnverified()
    if (_table_exists(conn, "work_sync_sources") and
            conn.execute("SELECT 1 FROM work_sync_sources WHERE plugin_id=? AND last_job<>'' LIMIT 1",
                         (pid,)).fetchone()):
        raise PluginUnverified()
    binding = json.dumps([folder.name, row[4], registered, config], sort_keys=True, ensure_ascii=False,
                         allow_nan=False, separators=(",", ":")).encode()
    return pid, manifest, hashlib.sha256(binding).hexdigest()


def _verify_plugins(data_root: Path, plugin_attest, order_attest, now, registry_root):
    plugins_dir = data_root / "plugins"
    try:
        if not plugins_dir.exists() or plugins_dir.is_symlink() or not plugins_dir.is_dir():
            raise PluginUnverified()
        if plugins_dir.resolve() != plugins_dir:
            raise PluginUnverified()
        assert_private_tree(plugins_dir)
        children = sorted(plugins_dir.iterdir(), key=lambda child: child.name)
    except PluginUnverified:
        raise
    except Exception:
        raise PluginUnverified() from None

    if children and plugin_attest is None:
        raise PluginUnverified()

    for child in children:
        if (not _PLUGIN_NAME.fullmatch(child.name) or child.is_symlink()
                or not child.is_dir() or child.resolve() != child):
            raise PluginUnverified()

    db_path = data_root / "db" / "user.db"
    try:
        regular(db_path)
        conn = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
    except Exception:
        raise PluginUnverified() from None

    try:
        with closing(conn):
            conn.execute("PRAGMA query_only=1")
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("BEGIN")
            column_names = {r[1] for r in conn.execute("PRAGMA table_info(plugin_registry)")}
            required = {"source_type", "source_path", "manifest_json", "config_json"}
            current = required <= column_names
            if not current and required.intersection(column_names):
                raise PluginUnverified()
            present = set()
            if current:
                present = {r[0] for r in conn.execute(
                    "SELECT plugin_id FROM plugin_registry WHERE source_type='local' "
                    "AND (status!='removed' OR enabled!=0)")}
            if not children:
                if present:
                    raise PluginUnverified()
                return PluginSnapshot(plugins=(), orders_count=0, orders_commitment="",
                                      commitment=_EMPTY_COMMITMENT)
            if (_table_exists(conn, "pool_deliveries") and
                    conn.execute("SELECT COUNT(*) FROM pool_deliveries WHERE state='sending'").fetchone()[0] > 0):
                raise PluginUnverified()
            has_registry = _table_exists(conn, "plugin_registry")
            has_tasks = _table_exists(conn, "download_tasks")
            proofs = []
            seen = set()
            needs_orders = False
            for child in children:
                tree_digest = fingerprint_tree(child)
                if current:
                    pid, manifest, registration = _installed(conn, child, registry_root)
                else:
                    # A legacy receipt layout does not identify a current host
                    # package. Never treat a current, incomplete install as one.
                    if (child / "manifest.json").exists():
                        raise PluginUnverified()
                    pid, manifest, registration = child.name, _read_object(child / "plugin.json"), ""
                if pid in seen:
                    raise PluginUnverified()
                seen.add(pid)
                version = manifest.get("version")
                slot = manifest.get("slot")
                policy = manifest.get("upgrade_policy")
                if (manifest.get("id") != pid or not isinstance(version, str) or not version
                        or not isinstance(slot, str) or not slot or not isinstance(policy, dict)
                        or policy.get("supports_handoff") is not True
                        or policy.get("idle_mode") not in ("stateless", "receipt_attested")):
                    raise PluginUnverified()
                idle_mode = policy["idle_mode"]
                if not has_registry:
                    raise PluginUnverified()
                rows = conn.execute(
                    "SELECT version, slot, status, enabled FROM plugin_registry WHERE plugin_id=?",
                    (pid,)).fetchall()
                if len(rows) != 1:
                    raise PluginUnverified()
                row_version, row_slot, status, enabled = rows[0]
                allowed_states = ("loaded", "disabled", "removed") if current else ("loaded", "disabled")
                if row_version != version or row_slot != slot or status not in allowed_states:
                    raise PluginUnverified()
                try:
                    ok = plugin_attest(pid, version, tree_digest)
                except Exception:
                    raise PluginUnverified() from None
                if ok is not True or fingerprint_tree(child) != tree_digest:
                    raise PluginUnverified()
                if has_tasks:
                    states = [row[0] for row in conn.execute(
                        "SELECT state FROM download_tasks WHERE provider_plugin=?", (pid,))]
                    if any(state in ("sending", "needs_review") for state in states):
                        raise PluginUnverified()
                    if idle_mode == "stateless" and any(state in ("submitted", "running") for state in states):
                        raise PluginUnverified()
                if idle_mode == "receipt_attested":
                    needs_orders = True
                proofs.append(PluginProof(pid, version, slot, bool(enabled), idle_mode, tree_digest, registration))

            if present - seen or sorted(plugins_dir.iterdir(), key=lambda p: p.name) != children:
                raise PluginUnverified()

            orders_count, orders_commitment = 0, ""
            if needs_orders:
                if order_attest is None:
                    raise PluginUnverified()
                try:
                    proof = remote_orders.checkpoint(
                        conn, order_attest, now=int(time.time()) if now is None else int(now))
                except Exception:
                    raise PluginUnverified() from None
                orders_count, orders_commitment = proof.count, proof.commitment
    except PluginUnverified:
        raise
    except Exception:
        raise PluginUnverified() from None

    payload = [[asdict(p) for p in proofs], orders_count, orders_commitment]
    commitment = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return PluginSnapshot(tuple(proofs), orders_count, orders_commitment, commitment)


def verify_plugins(data_root: Path, *, plugin_attest=None, order_attest=None,
                   now: int | None = None, registry_root: Path | None = None) -> PluginSnapshot:
    try:
        return _verify_plugins(data_root, plugin_attest, order_attest, now, registry_root or data_root)
    except PluginUnverified:
        raise
    except Exception:
        raise PluginUnverified() from None


def verify_plugin_copy(original: Path, copy: Path, *, plugin_attest=None, order_attest=None,
                       expected: PluginSnapshot | None = None) -> PluginSnapshot:
    """Approve the *copied* bytes before launching a candidate, on a single clock."""
    now = int(time.time())
    args = dict(plugin_attest=plugin_attest, order_attest=order_attest, now=now)
    source = verify_plugins(original, **args)
    candidate = verify_plugins(copy, registry_root=original, **args)
    if source != candidate or (expected is not None and source != expected):
        raise PluginUnverified()
    return candidate
