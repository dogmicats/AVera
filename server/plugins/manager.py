"""Six-Slot Plugin Engine with Manifest Validation, Fault Isolation & Hot Reload (DESIGN_CARETAKER_ECOSYSTEM.md §5)."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso

VALID_SLOTS = ("sources", "scrapers", "enrichers", "actions", "automations", "themes_widgets")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")


class PluginManifestError(ValueError):
    """Raised when a plugin manifest fails schema validation."""


def validate_plugin_manifest(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise PluginManifestError("manifest.json 必须是 JSON 对象")
    pid = str(data.get("id") or "").strip()
    if not _SLUG_RE.match(pid):
        raise PluginManifestError(f"非法插件 ID：{pid!r}（仅允许小写字母、数字、连字符或下划线）")
    name = str(data.get("name") or "").strip()
    if not name:
        raise PluginManifestError("manifest.json 缺少插件名称 name")
    slot = str(data.get("slot") or "").strip()
    if slot not in VALID_SLOTS:
        raise PluginManifestError(f"不支持的插槽类型 {slot!r}，必须为 {VALID_SLOTS}")
    version = str(data.get("version") or "0.1.0").strip()
    entry = str(data.get("entry") or "plugin.py").strip()
    if ".." in entry or entry.startswith(("/", "\\")):
        raise PluginManifestError(f"非法入口路径：{entry!r}")
    return {
        "id": pid,
        "name": name,
        "version": version,
        "slot": slot,
        "description": str(data.get("description") or ""),
        "author": str(data.get("author") or ""),
        "entry": entry,
        "config_schema": data.get("config_schema") if isinstance(data.get("config_schema"), dict) else {},
        "actions": data.get("actions") if isinstance(data.get("actions"), list) else [],
        "hooks": data.get("hooks") if isinstance(data.get("hooks"), list) else [],
    }


class PluginManager:
    """Scans `/plugins` (and optional examples), loads plugins in strict fault boundaries, and hot-reloads cleanly."""

    def __init__(self, db: DatabaseManager, plugins_dir: Path, *, examples_dir: Path | None = None) -> None:
        self.db = db
        self.plugins_dir = Path(plugins_dir)
        self.examples_dir = Path(examples_dir) if examples_dir else None
        self._loaded_modules: dict[str, Any] = {}
        self._action_handlers: dict[str, dict[str, Any]] = {}
        self._event_hooks: dict[str, list[tuple[str, Any]]] = {}

    def _host_api(self, plugin_id: str, config: dict[str, Any]) -> SimpleNamespace:
        def register_action(action_id: str, fn: Any) -> None:
            self._action_handlers[f"{plugin_id}:{action_id}"] = {
                "plugin_id": plugin_id,
                "action_id": action_id,
                "fn": fn,
            }

        def on_event(event_name: str, fn: Any) -> None:
            self._event_hooks.setdefault(event_name, []).append((plugin_id, fn))

        return SimpleNamespace(
            plugin_id=plugin_id,
            config=dict(config),
            db=self.db,
            now_iso=utc_now_iso,
            register_action=register_action,
            on_event=on_event,
        )

    def _discover_dirs(self) -> list[tuple[str, Path]]:
        dirs: list[tuple[str, Path]] = []
        seen_ids: set[str] = set()
        for src_type, root in (("local", self.plugins_dir), ("builtin_example", self.examples_dir)):
            if not root or not root.is_dir():
                continue
            for child in sorted(root.iterdir()):
                if child.is_dir() and (child / "manifest.json").is_file():
                    if child.name not in seen_ids:
                        seen_ids.add(child.name)
                        dirs.append((src_type, child))
        return dirs

    def reload_all(self) -> dict[str, Any]:
        """Scan plugin directories, validate manifests, load enabled plugins with full fault isolation."""
        self._loaded_modules.clear()
        self._action_handlers.clear()
        self._event_hooks.clear()

        now = utc_now_iso()
        loaded_n = 0
        failed_n = 0
        disabled_n = 0

        with self.db.user_db() as uconn:
            existing_rows = {
                r["plugin_id"]: dict(r)
                for r in uconn.execute("SELECT plugin_id, enabled, config_json FROM plugin_registry").fetchall()
            }

            for src_type, pdir in self._discover_dirs():
                manifest_file = pdir / "manifest.json"
                raw_id = pdir.name
                try:
                    raw_data = json.loads(manifest_file.read_text(encoding="utf-8"))
                    manifest = validate_plugin_manifest(raw_data)
                except Exception as exc:
                    failed_n += 1
                    uconn.execute(
                        "INSERT INTO plugin_registry(plugin_id, name, version, slot, enabled, source_type, source_path, manifest_json, config_json, status, last_error, updated_at) "
                        "VALUES(?, ?, '0.0.0', 'actions', 0, ?, ?, '{}', '{}', 'error', ?, ?) "
                        "ON CONFLICT(plugin_id) DO UPDATE SET status='error', last_error=excluded.last_error, updated_at=excluded.updated_at",
                        (raw_id, raw_id, src_type, str(pdir), str(exc), now),
                    )
                    continue

                pid = manifest["id"]
                ex = existing_rows.get(pid)
                enabled = bool(ex["enabled"]) if ex is not None else True
                cfg = json.loads(ex["config_json"] or "{}") if ex is not None else {}

                status = "disabled"
                last_error = ""
                if not enabled:
                    disabled_n += 1
                else:
                    entry_file = (pdir / manifest["entry"]).resolve()
                    try:
                        if not entry_file.is_file():
                            raise FileNotFoundError(f"入口文件不存在：{manifest['entry']}")
                        mod_name = f"avera_plugin_{pid.replace('-', '_')}"
                        spec = importlib.util.spec_from_file_location(mod_name, str(entry_file))
                        if spec is None or spec.loader is None:
                            raise RuntimeError("无法创建插件模块加载器")
                        mod = importlib.util.module_from_spec(spec)
                        sys.modules[mod_name] = mod
                        spec.loader.exec_module(mod)
                        setup_fn = getattr(mod, "setup", None) or getattr(mod, "install", None)
                        if callable(setup_fn):
                            setup_fn(self._host_api(pid, cfg))
                        self._loaded_modules[pid] = mod
                        status = "loaded"
                        loaded_n += 1
                    except Exception as exc:
                        status = "error"
                        last_error = f"{type(exc).__name__}: {exc}"
                        failed_n += 1

                uconn.execute(
                    "INSERT INTO plugin_registry(plugin_id, name, version, slot, enabled, source_type, source_path, manifest_json, config_json, status, last_error, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(plugin_id) DO UPDATE SET name=excluded.name, version=excluded.version, slot=excluded.slot, "
                    "source_type=excluded.source_type, source_path=excluded.source_path, manifest_json=excluded.manifest_json, "
                    "status=excluded.status, last_error=excluded.last_error, updated_at=excluded.updated_at",
                    (
                        pid,
                        manifest["name"],
                        manifest["version"],
                        manifest["slot"],
                        1 if enabled else 0,
                        src_type,
                        str(pdir),
                        json.dumps(manifest, ensure_ascii=False),
                        json.dumps(cfg, ensure_ascii=False),
                        status,
                        last_error,
                        now,
                    ),
                )

        return {"ok": True, "loaded": loaded_n, "disabled": disabled_n, "failed": failed_n}

    def list_plugins(self) -> list[dict[str, Any]]:
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT * FROM plugin_registry ORDER BY slot ASC, plugin_id ASC"
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["enabled"] = bool(d["enabled"])
            manifest = json.loads(d.pop("manifest_json", "{}") or "{}")
            cfg = json.loads(d.pop("config_json", "{}") or "{}")
            props = (manifest.get("config_schema") or {}).get("properties") or {}
            safe_cfg: dict[str, Any] = {}
            for k, v in cfg.items():
                if isinstance(props.get(k), dict) and props[k].get("format") == "password" and str(v):
                    safe_cfg[k] = ""
                    safe_cfg[f"_has_{k}"] = True
                else:
                    safe_cfg[k] = v
            d["manifest"] = manifest
            d["config"] = safe_cfg
            out.append(d)
        return out

    def update_plugin(
        self,
        plugin_id: str,
        *,
        enabled: bool | None = None,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        updates: list[str] = []
        params: list[Any] = []
        if enabled is not None:
            updates.append("enabled = ?")
            params.append(1 if enabled else 0)
        if config is not None:
            with self.db.user_db() as uconn:
                ex = uconn.execute(
                    "SELECT manifest_json, config_json FROM plugin_registry WHERE plugin_id = ?",
                    (plugin_id,),
                ).fetchone()
            merged_cfg = json.loads(ex["config_json"] or "{}") if ex else {}
            manifest = json.loads(ex["manifest_json"] or "{}") if ex else {}
            props = (manifest.get("config_schema") or {}).get("properties") or {}
            for k, v in config.items():
                if k.startswith("_has_"):
                    continue
                if isinstance(props.get(k), dict) and props[k].get("format") == "password" and str(v or "") == "":
                    # Keep existing write-only secret when left blank
                    continue
                merged_cfg[k] = v
            updates.append("config_json = ?")
            params.append(json.dumps(merged_cfg, ensure_ascii=False))
        if not updates:
            return {"ok": True, "plugin_id": plugin_id}
        updates.append("updated_at = ?")
        params.extend([utc_now_iso(), plugin_id])
        with self.db.user_db() as uconn:
            cur = uconn.execute(f"UPDATE plugin_registry SET {', '.join(updates)} WHERE plugin_id = ?", tuple(params))
            if cur.rowcount == 0:
                raise FileNotFoundError(f"插件 {plugin_id} 不存在")
        rel = self.reload_all()
        return {"ok": True, "plugin_id": plugin_id, "reload": rel}

    def invoke_action(self, plugin_id: str, action_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        key = f"{plugin_id}:{action_id}"
        entry = self._action_handlers.get(key)
        if not entry:
            raise FileNotFoundError(f"插件动作 {key} 未加载或不存在")
        try:
            res = entry["fn"](payload)
            return {"ok": True, "plugin_id": plugin_id, "action_id": action_id, "result": res}
        except Exception as exc:
            return {"ok": False, "plugin_id": plugin_id, "action_id": action_id, "error": f"{type(exc).__name__}: {exc}"}

    def emit_event(self, event_name: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Dispatch lifecycle event (`on_ingest`/`on_scrape_done`/`on_favorite`/`on_wanted`/`on_watch_done`) safely."""
        results: list[dict[str, Any]] = []
        for pid, fn in self._event_hooks.get(event_name, []):
            try:
                out = fn(payload)
                results.append({"plugin_id": pid, "ok": True, "result": out})
            except Exception as exc:
                results.append({"plugin_id": pid, "ok": False, "error": str(exc)})
        return results

    def capabilities_summary(self) -> dict[str, Any]:
        plugins = self.list_plugins()
        loaded = [p for p in plugins if p["status"] == "loaded"]
        actions = []
        for p in loaded:
            for a in (p["manifest"].get("actions") or []):
                actions.append({"plugin_id": p["plugin_id"], **a})
        return {
            "slots": list(VALID_SLOTS),
            "loaded_count": len(loaded),
            "total_count": len(plugins),
            "actions": actions,
        }
