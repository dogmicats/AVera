"""Stable purpose labels for finding a plugin. These never grant host capabilities."""

from __future__ import annotations

import json
from typing import Any

OPTIONS = {
    "discover": "来源与发现",
    "metadata": "刮削与补全",
    "transfer": "下载与保存",
    "organize": "片库整理",
    "media": "影片与人物",
    "automation": "自动任务",
    "appearance": "外观",
    "other": "其他工具",
}
SETTING = "plugin_purposes:"
_SLOT = {
    "sources": "discover", "scrapers": "metadata", "enrichers": "metadata",
    "automations": "automation", "themes_widgets": "appearance",
}
# Only apply bundled descriptions to bundled plugins. A user's plugin with the
# same ID need not implement the same actions.
_BUNDLED = {
    "favorite_ingest": ("transfer", "organize"),
    "local_cloud_archive": ("organize",),
    "local_delete": ("organize",),
    "custom_category_asmr": ("organize",),
    "owned_http_export": ("transfer",),
    "creator_trends_feed": ("discover", "media"),
    "download_bridge": ("transfer",),
}


def normalized(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    names = {v for v in raw if isinstance(v, str)}
    return [p for p in OPTIONS if p in names]


def infer(manifest: dict, origin: str) -> list[str]:
    """Use declared and previously verified capabilities, even when disabled."""
    found = set(normalized(manifest.get("purposes")))
    found.update(normalized(manifest.get("_registered_purposes")))
    pid = manifest.get("id", "")
    if origin == "builtin_example":
        found.update(_BUNDLED.get(pid, ()))
    slot = manifest.get("slot", "")
    if slot in _SLOT:
        found.add(_SLOT[slot])
    for action in manifest.get("actions") or []:
        if not isinstance(action, dict):
            continue
        placement = action.get("placement") or action.get("mount")
        if action.get("delivery") is True or placement in ("pool", "pool_batch", "wanted"):
            found.add("transfer")
        elif placement in ("actor", "actor_batch", "detail", "movie", "actor_detail", "item", "detail_batch"):
            found.add("media")
    if manifest.get("hooks"):
        found.add("automation")
    if len(found) > 1:
        found.discard("other")
    return [p for p in OPTIONS if p in found] or ["other"]


def override(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        return normalized(json.loads(raw))
    except (TypeError, ValueError):
        return []


def remember_registration(current: dict, previous: dict) -> None:
    """Never execute disabled or broken plugins just to label them."""
    keys = ("id", "version", "slot", "entry", "actions", "hooks")
    if all(current.get(k) == previous.get(k) for k in keys):
        recorded = normalized(previous.get("_registered_purposes"))
        if recorded:
            current["_registered_purposes"] = recorded
