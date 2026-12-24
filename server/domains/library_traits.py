"""Browse and group filters. Classify registered references without probing a video."""
from __future__ import annotations

from typing import Any

from server.media.cloud_guard import is_path_on_cloud_mount

STOCK = frozenset({"all", "owned", "missing", "online", "offline", "local", "no_local", "remote", "strm", "mixed"})
DETAIL_FLAGS = ("has_cover", "has_stills", "has_plot", "has_cast", "has_tags", "has_episode", "has_trailer")
LIBRARY_PARAMS = frozenset({
    "q", "qmode", "content_type", "content_types", "libs", "marks", "myrating", "min_score",
    "year_from", "year_to", "prefix", "studio", "series", "director", "tag_names", "actor_id",
    "state", "multi", "online_only", "facet_kind", "facet_name", "group_key",
    "cast_age_min", "cast_age_max", "cast_age_gender", "female_n", "female_min", "male_n", "male_min",
    "stock", "has_metadata", "sub", "orientation", "duration_bucket", "non_standard",
    "file_min_bytes", "file_max_bytes", "file_min_seconds", "file_max_seconds",
    "file_size_known", "file_duration_known",
    "exclude_director", "exclude_studio", "exclude_series", "exclude_actor_id", "exclude_tag_names",
    "visual_terms", "visual_mode", "exclude_visual_terms",
    "plot_tags", "plot_mode", "exclude_plot_tags", "has_story", "has_chapters", "has_visual",
    *DETAIL_FLAGS,
})


PERSONAL_LIBRARY_PARAMS = frozenset({"satisfied", "min_satisfaction", "has_picks", "watchlater"})

def saved_params(flt: dict, *, allow_personal: bool = False) -> dict | None:
    """Only new library groups opt in. No group recursion or transfer of personal tags/lists."""
    if "library_query" not in flt:
        return None
    params = flt["library_query"]
    if isinstance(params, dict) and not allow_personal and set(params) & PERSONAL_LIBRARY_PARAMS:
        raise ValueError("包含个人记录条件，请勾选「设为私密」后保存。")
    allowed = LIBRARY_PARAMS | PERSONAL_LIBRARY_PARAMS if allow_personal else LIBRARY_PARAMS
    if (not isinstance(params, dict) or not params or not set(params) <= allowed
            or not all(isinstance(v, str) and 0 < len(v) <= 2048 for v in params.values())
            or params.get("facet_kind", "").startswith("user_")):
        raise ValueError("这组条件不能共享，请清除私人条件后重试。")
    return params


def file_kind(row, cloud_keys: set, roots: list[str]) -> str:
    if not row["owned"]:
        return ""
    if row["is_strm"]:
        return "strm"
    path = row["file_path"] or ""
    if (row["provider"] in ("local", "legacy_amane") and row["library_key"] not in cloud_keys
            and path and not path.startswith(("//", "\\\\")) and not is_path_on_cloud_mount(path, roots)):
        return "local"
    return "remote"


def stock_matches(key: str, info: dict) -> bool:
    if key in ("", "all"):
        return True
    count = info.get("count", 0)
    if key == "owned":
        return bool(count)
    if key == "missing":
        return not count
    if key in ("online", "offline"):
        return bool(count) and bool(info.get("online")) == (key == "online")
    kinds = info.get("kinds") or set()
    if key == "no_local":
        return bool(count) and "local" not in kinds
    if key == "strm":
        return "strm" in kinds
    if key == "local":
        return "local" in kinds
    remote = bool({"strm", "remote"} & kinds)
    return remote if key == "remote" else remote and "local" in kinds


def detail_flags(row: dict[str, Any]) -> set[str]:
    return {key for key, present in (
        ("has_cover", row.get("poster_path") or row.get("fanart_path")),
        ("has_stills", row.get("has_stills")),
        ("has_plot", str(row.get("plot") or "").strip()),
        ("has_cast", row.get("_actors")),
        ("has_tags", row.get("_tags")),
        ("has_episode", row.get("episode_group_key") or row.get("episode_no")),
        ("has_trailer", row.get("has_trailer")),
    ) if present}
