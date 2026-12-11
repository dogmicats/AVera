"""AVera Example Plugin: Register a Custom Content-Type Category (`asmr`)."""

from __future__ import annotations


def setup(api) -> None:
    cfg = api.config or {}
    api.register_content_type(
        {
            "key": "asmr",
            "label": str(cfg.get("label") or "ASMR / 音声"),
            "icon": str(cfg.get("icon") or "🎧"),
            "default_view": "square_1x1",
            "scraper_mode": "dlsite_comic",
            "creator_centric": True,
            "perceptual_dedup": False,
            "series_collapse": False,
            "dir_keywords": ["asmr", "音声", "同人音声", "耳舐め", "催眠音声"],
            "filename_regex": r"(?<![a-z0-9])(?:RJ|VJ|BJ)\d{6,8}(?!\d)",
            "hint": "自动按 RJ/VJ/BJ 编号匹配 DLsite 音声社团与声优，支持按创作者浏览",
        }
    )
