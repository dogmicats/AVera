"""Hot-reloadable scraper rule pack manager with strict schema validation & auto-rollback."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso

DEFAULT_RULES_PATH = Path(__file__).resolve().parent / "default_rules.json"
REQUIRED_TOP_KEYS = {"schema_version", "pack_name", "version", "sources", "field_priority"}


_NEW_SOURCES = ("airav", "fanza", "fc2hub", "bangumi", "dlsite", "tpdb")
_OLD_LABELS = {
    "avbase": "AVBase（DMM 结构化数据）",
    "r18dev": "R18.dev（结构化JSON · 易触发CF盾，按需开启）",
    "mgstage": "MGStage（素人/蚊香社 · 站点独立出口）",
    "giga": "GIGA 官网（Tier 2 厂牌精准路由）",
    "1pondo": "一本道 1Pondo（无码官方JSON）",
    "10musume": "天然むすめ 10musume（无码官方JSON）",
    "pacopacomama": "Pacopacomama（无码官方JSON）",
    "muramura": "Muramura（无码官方JSON）"
}


def source_category(sid: str) -> str:
    if sid.startswith("official_") or sid in ("giga", "mgstage"):
        return "studio"
    if sid in ("1pondo", "10musume", "caribbeancom", "pacopacomama", "muramura", "tokyo_hot", "heyzo"):
        return "uncensored"
    if sid in ("fc2_market", "fc2ppvdb", "fc2hub"):
        return "fc2"
    if sid in ("bangumi", "dlsite", "tpdb"):
        return "anime_western"
    return "plugin" if sid == "metatube" else "main"


class RulePackValidationError(ValueError):
    """Raised when an incoming rule pack fails schema validation."""


def validate_rule_pack(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RulePackValidationError("Rule pack root must be a JSON object")
    missing = REQUIRED_TOP_KEYS - set(data.keys())
    if missing:
        raise RulePackValidationError(f"Rule pack missing required keys: {sorted(missing)}")
    if int(data.get("schema_version") or 0) != 1:
        raise RulePackValidationError(f"Unsupported rule pack schema_version: {data.get('schema_version')}")
    if not isinstance(data.get("sources"), dict) or not data["sources"]:
        raise RulePackValidationError("Rule pack 'sources' must be a non-empty object")
    if not isinstance(data.get("field_priority"), dict) or not data["field_priority"]:
        raise RulePackValidationError("Rule pack 'field_priority' must be a non-empty object")
    for field_name, chain in data["field_priority"].items():
        if not isinstance(chain, list) or not all(isinstance(s, str) and s.strip() for s in chain):
            raise RulePackValidationError(f"Invalid priority chain for field {field_name!r}")
    return data


class RulePackManager:
    """Manages active hot-reloadable rule pack with history & automatic rollback."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self._active: dict[str, Any] = self._load_or_seed()

    def _load_builtin(self) -> dict[str, Any]:
        return validate_rule_pack(json.loads(DEFAULT_RULES_PATH.read_text(encoding="utf-8")))

    def _load_or_seed(self) -> dict[str, Any]:
        builtin = self._load_builtin()
        with self.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id, payload_json FROM rule_pack_versions WHERE active = 1 ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row:
                try:
                    loaded = validate_rule_pack(json.loads(row["payload_json"]))
                except (ValueError, TypeError):
                    pass  # Invalid saved payload. Seed the built-in pack below.
                else:
                    sources = loaded["sources"]
                    official = loaded["pack_name"] == builtin["pack_name"]
                    missing = set(_NEW_SOURCES).difference(sources)
                    changed = False
                    if official:
                        priorities = loaded["field_priority"]
                        old_stills = ["fanza", "giga", "avbase", "r18dev", "javbus", "javdb", "jav321", "mgstage", "1pondo", "caribbeancom", "fc2_market", "metatube"]
                        current_stills = priorities.get("extrafanart")
                        if (isinstance(current_stills, list) and "javbus" in current_stills and "javdb" in current_stills
                                and current_stills == [sid for sid in old_stills if sid in current_stills]):
                            desired = builtin["field_priority"]["extrafanart"]
                            ordered = [sid for sid in desired if sid in current_stills]
                            if ordered != current_stills:
                                priorities["extrafanart"] = ordered
                                changed = True
                        trailers = priorities.get("trailer_urls")
                        if isinstance(trailers, list):
                            for sid in ("jav321", "mgstage", "fanza"):
                                if sid not in trailers:
                                    desired = builtin["field_priority"]["trailer_urls"]
                                    before = next((s for s in desired[desired.index(sid)+1:] if s in trailers), None)
                                    trailers.insert(trailers.index(before) if before else len(trailers), sid)
                                    changed = True
                        mgstage = sources.get("mgstage", {})
                        if mgstage.get("channel") == "site_proxy":
                            mgstage["channel"] = "scraper_proxy"
                            changed = True
                    current_aliases = loaded.setdefault("actor_aliases", {})
                    if isinstance(current_aliases, dict):
                        for key, values in builtin.get("actor_aliases", {}).items():
                            if key not in current_aliases:
                                current_aliases[key] = list(values)
                                changed = True
                            elif isinstance(current_aliases[key], list):
                                for value in values:
                                    if value not in current_aliases[key]:
                                        current_aliases[key].append(value)
                                        changed = True
                    still_chain = loaded["field_priority"].get("extrafanart")
                    if isinstance(still_chain, list) and "mgstage" not in still_chain:
                        still_chain.append("mgstage")
                        changed = True
                    for sid in _NEW_SOURCES:
                        if sid not in sources:
                            sources[sid] = builtin["sources"][sid]
                            changed = True
                    for sid, old_label in _OLD_LABELS.items():
                        if sid in sources and sources[sid].get("label") == old_label:
                            sources[sid]["label"] = builtin["sources"][sid]["label"]
                            changed = True
                    for field, chain in builtin["field_priority"].items():
                        previous = [sid for sid in chain if sid not in _NEW_SOURCES]
                        if missing.intersection(chain) and loaded["field_priority"].get(field) == previous:
                            loaded["field_priority"][field] = chain
                            changed = True
                    legacy = official and (str(loaded["version"]) < "2026.12.21.2" or "avbase" not in sources)
                    if not changed and not legacy and (not official or loaded["version"] == builtin["version"]):
                        return loaded

                    # Preserve user settings, including custom domains and priority order.
                    for source_id, config in (builtin["sources"].items() if legacy else ()):
                        if source_id.startswith("official_") or source_id == "javdatabase":
                            # Upgrade never opts an existing library into contacting new hosts.
                            if source_id not in sources:
                                sources[source_id] = dict(config, enabled=False, pending_opt_in=True)
                                continue
                            current = sources[source_id]
                            # Replace only the unmodified preview routes. Custom settings survive.
                            if loaded["version"] == "2026.12.21.1":
                                old = {"official_mvg": ["MIAA", "MIMK"], "official_rookie": ["ROE", "RKI"]}
                                if source_id in old and current.get("route_prefixes") == old[source_id]:
                                    current["route_prefixes"] = config["route_prefixes"]
                                if source_id in ("official_madonna", "official_wanz") and current.get(
                                        "domains") == [config["domains"][0].replace("https://", "https://www.")]:
                                    current["domains"] = config["domains"]
                        existing_src = sources.setdefault(source_id, config)
                        # Additively merge newly added built-in brand route_prefixes (e.g. expanded GIGA series)
                        builtin_pfxs = config.get("route_prefixes")
                        if isinstance(builtin_pfxs, list) and isinstance(existing_src.get("route_prefixes"), list):
                            cur_upper = {str(p).upper() for p in existing_src["route_prefixes"]}
                            for pfx in builtin_pfxs:
                                if str(pfx).upper() not in cur_upper:
                                    existing_src["route_prefixes"].append(pfx)
                                    cur_upper.add(str(pfx).upper())
                    for field, chain in loaded["field_priority"].items():
                        if legacy and field != "community_score" and "r18dev" in chain and "avbase" not in chain:
                            chain.insert(chain.index("r18dev"), "avbase")

                    if official:
                        loaded["version"] = builtin["version"]
                    raw = json.dumps(loaded, ensure_ascii=False)
                    sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
                    conn.execute(
                        "UPDATE rule_pack_versions SET version = ?, sha256 = ?, payload_json = ?, applied_at = ? "
                        "WHERE id = ?",
                        (loaded["version"], sha, raw, utc_now_iso(), row["id"]),
                    )
                    return loaded
            raw = json.dumps(builtin, ensure_ascii=False)
            sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            conn.execute(
                "INSERT INTO rule_pack_versions(pack_name, version, sha256, payload_json, active, applied_at) "
                "VALUES(?,?,?,?,1,?)",
                (builtin["pack_name"], builtin["version"], sha, raw, utc_now_iso()),
            )
            return builtin

    @property
    def active(self) -> dict[str, Any]:
        return self._active

    def hot_reload(self, incoming_pack: dict[str, Any]) -> dict[str, Any]:
        """Validate & activate new rule pack; on ANY failure keeps previous active pack untouched."""
        previous = self._active
        try:
            validated = validate_rule_pack(incoming_pack)
            raw = json.dumps(validated, ensure_ascii=False)
            sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            now = utc_now_iso()
            with self.db.catalog_db() as conn:
                conn.execute("UPDATE rule_pack_versions SET active = 0 WHERE active = 1")
                conn.execute(
                    "INSERT INTO rule_pack_versions(pack_name, version, sha256, payload_json, active, applied_at) "
                    "VALUES(?,?,?,?,1,?)",
                    (validated["pack_name"], validated["version"], sha, raw, now),
                )
            self._active = validated
            return {
                "ok": True,
                "pack_name": validated["pack_name"],
                "version": validated["version"],
                "previous_version": previous.get("version", ""),
                "sha256": sha[:16],
                "applied_at": now,
            }
        except Exception as exc:
            self._active = previous
            raise RulePackValidationError(
                f"规则包校验失败，已自动保持旧版 {previous.get('version', '')} 运行：{exc}"
            ) from exc

    def rollback_previous(self) -> dict[str, Any]:
        """Roll back to the previous rule pack version in history."""
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT id, pack_name, version, payload_json FROM rule_pack_versions ORDER BY id DESC LIMIT 2"
            ).fetchall()
            if len(rows) < 2:
                raise ValueError("没有可回滚的历史规则包版本")
            prev = rows[1]
            validated = validate_rule_pack(json.loads(prev["payload_json"]))
            conn.execute("UPDATE rule_pack_versions SET active = 0")
            conn.execute("UPDATE rule_pack_versions SET active = 1 WHERE id = ?", (prev["id"],))
        self._active = validated
        return {"ok": True, "rolled_back_to": validated["version"], "pack_name": validated["pack_name"]}

    def list_history(self) -> list[dict[str, Any]]:
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT id, pack_name, version, sha256, active, applied_at "
                "FROM rule_pack_versions ORDER BY id DESC LIMIT 20"
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "pack_name": r["pack_name"],
                "version": r["version"],
                "sha256": r["sha256"][:16],
                "active": bool(r["active"]),
                "applied_at": r["applied_at"],
            }
            for r in rows
        ]

    def actor_alias_map(self) -> dict[str, str]:
        """Map lowercased alias -> canonical actor name."""
        out: dict[str, str] = {}
        for canonical, aliases in (self._active.get("actor_aliases") or {}).items():
            out[canonical.strip().lower()] = canonical.strip()
            for al in aliases or []:
                s = str(al or "").strip()
                if s:
                    out[s.lower()] = canonical.strip()
        return out

    def tag_noise_set(self) -> set[str]:
        return {str(t).strip().lower() for t in (self._active.get("tag_noise") or []) if t}

    def tag_synonym_map(self) -> dict[str, str]:
        return {str(k).strip().lower(): str(v).strip() for k, v in (self._active.get("tag_synonyms") or {}).items() if k and v}
