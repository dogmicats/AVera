"""Shorts (刷一刷) Invisible 4-Tier Wave Warming & Inline Subtitle Cues (DESIGN_AI_EXPERIENCE.md §4).

Immersion invariant:
  - Heat 1/2/3/4 is STRICTLY backend scheduling metadata (NEVER rendered as foreground badges/bars).
  - Each clip embeds inline `cues: [{s, e, t}]` inside [start_ms, end_ms] plus `hardsub` guard.
"""

from __future__ import annotations

import json
import random
from typing import Any

from server.ai.palette import PaletteService
from server.ai.subtitles import SubtitlePlotService
from server.db.connection import DatabaseManager, utc_now_iso


class ShortsWaveEngine:
    def __init__(
        self,
        db: DatabaseManager,
        subtitles: SubtitlePlotService,
        palettes: PaletteService,
    ) -> None:
        self.db = db
        self.subtitles = subtitles
        self.palettes = palettes

    def record_feedback(
        self,
        canonical_key: str,
        action: str,
        *,
        heat_level: int = 2,
        watch_ms: int = 0,
        user_id: int = 1,
    ) -> dict[str, Any]:
        if action not in ("skip_fast", "complete", "like", "jump_full"):
            raise ValueError(f"Unsupported shorts feedback action: {action}")
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO shorts_feedback(user_id, canonical_key, heat_level, action, watch_ms, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (user_id, canonical_key, int(heat_level), action, int(watch_ms), now),
            )
        return {"ok": True, "canonical_key": canonical_key, "action": action}

    def _compute_wave_schedule(self, count: int, user_id: int, pace: str = "balanced") -> list[int]:
        """Compute invisible background heat wave [1..4] adapting to recent skip_fast/like signals."""
        with self.db.user_db() as uconn:
            recent = uconn.execute(
                "SELECT action, heat_level FROM shorts_feedback WHERE user_id = ? ORDER BY id DESC LIMIT 10",
                (user_id,),
            ).fetchall()
        fast_skips = sum(1 for r in recent[:4] if r["action"] == "skip_fast" and int(r["heat_level"]) <= 2)
        plot_likes = sum(1 for r in recent if r["action"] in ("like", "complete") and int(r["heat_level"]) <= 2)

        # If user quickly swiped past opening plot hooks -> jump straight to Heat 3/4
        if pace == "direct" or fast_skips >= 2:
            base = [3, 4, 3, 4, 2, 4, 3, 4]
        elif pace == "story_first" or plot_likes >= 3:
            base = [1, 2, 2, 3, 1, 2, 3, 4]
        else:
            # Default invisible wave: 1-2 warmup -> 2-3 transition -> 3-4 peak with periodic breather
            base = [1, 2, 2, 3, 3, 4, 3, 2, 4, 4]

        return [base[i % len(base)] for i in range(count)]

    def build_feed(
        self,
        *,
        limit: int = 10,
        pace: str = "balanced",
        seed: int = 0,
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Build an ordered Shorts clip stream with inline subtitle cues & ambient palette."""
        rng = random.Random(seed or None)
        schedule = self._compute_wave_schedule(limit, user_id, pace=pace)

        with self.db.catalog_db() as cconn:
            # Pull full catalog pool (no hardcoded LIMIT 80 cutoff!) and sample deterministically with rng
            all_items = [
                dict(r)
                for r in cconn.execute(
                    "SELECT id, canonical_key, number, title, actors_json, runtime_sec, poster_path "
                    "FROM catalog_items ORDER BY id DESC"
                ).fetchall()
            ]
            if len(all_items) > max(120, limit * 12):
                items = rng.sample(all_items, max(120, limit * 12))
            else:
                items = all_items
            src_map: dict[int, dict[str, Any]] = {}
            if items:
                id_list = [int(it["id"]) for it in items]
                for i in range(0, len(id_list), 500):
                    chunk = id_list[i : i + 500]
                    ph = ",".join("?" for _ in chunk)
                    for s in cconn.execute(
                        f"SELECT id, item_id, is_online, version_tags_json FROM catalog_sources "
                        f"WHERE is_online = 1 AND item_id IN ({ph})",
                        tuple(chunk),
                    ).fetchall():
                        src_map.setdefault(int(s["item_id"]), dict(s))

        if not items:
            return {"ok": True, "items": [], "pace": pace, "show_heat_ui": False}

        with self.db.user_db() as uconn:
            chap_map = {
                r["canonical_key"]: json.loads(r["chapters_json"] or "[]")
                for r in uconn.execute("SELECT canonical_key, chapters_json FROM media_chapters WHERE status = 'ok'").fetchall()
            }

        pools: dict[int, list[dict[str, Any]]] = {1: [], 2: [], 3: [], 4: []}
        for it in items:
            ck = it["canonical_key"]
            src = src_map.get(int(it["id"]))
            vtags = json.loads(src["version_tags_json"] or "[]") if src else []
            hardsub = "中字" in vtags
            runtime_ms = max(180_000, int(it["runtime_sec"] or 3600) * 1000)
            chapters = chap_map.get(ck) or []

            if chapters:
                for ch in chapters:
                    if ch.get("kind") == "plot":
                        heat = 1 if int(ch.get("idx", 1)) == 1 else 2
                    else:
                        heat = 3 if int(ch.get("start_ms", 0)) < runtime_ms * 0.6 else 4
                    s_ms = max(0, int(ch.get("quote_ms") or ch.get("start_ms") or 0) - 500)
                    e_ms = min(runtime_ms, s_ms + 15_000)
                    pools[heat].append({
                        "item": it,
                        "source_id": int(src["id"]) if src else None,
                        "start_ms": s_ms,
                        "end_ms": e_ms,
                        "chapter_title": str(ch.get("title") or ""),
                        "hardsub": hardsub,
                        "heat_internal": heat,
                    })
            else:
                # Unsubtitled / legacy films cleanly enter Heat 3/4 using segmented 0.05..0.93 sampling
                for slot_idx, heat in ((0, 3), (1, 4)):
                    lo = int(runtime_ms * (0.25 if heat == 3 else 0.58))
                    hi = int(runtime_ms * (0.55 if heat == 3 else 0.90))
                    s_ms = rng.randint(lo, max(lo + 1000, hi))
                    pools[heat].append({
                        "item": it,
                        "source_id": int(src["id"]) if src else None,
                        "start_ms": s_ms,
                        "end_ms": min(runtime_ms, s_ms + 15_000),
                        "chapter_title": "",
                        "hardsub": hardsub,
                        "heat_internal": heat,
                    })

        for h in pools:
            rng.shuffle(pools[h])

        feed: list[dict[str, Any]] = []
        used_keys: set[tuple[str, int]] = set()
        for target_heat in schedule:
            chosen = None
            for cand_h in (target_heat, 3, 4, 2, 1):
                while pools[cand_h]:
                    cand = pools[cand_h].pop()
                    sig = (cand["item"]["canonical_key"], cand["start_ms"] // 15000)
                    if sig not in used_keys:
                        used_keys.add(sig)
                        chosen = cand
                        break
                if chosen:
                    break
            if not chosen:
                break

            it = chosen["item"]
            ck = it["canonical_key"]
            cues_raw, _sha, analysis_only = self.subtitles.load_cues(ck)
            inline_cues: list[dict[str, Any]] = []
            if cues_raw and not chosen["hardsub"] and not analysis_only:
                for c in cues_raw:
                    if c.end_ms >= chosen["start_ms"] and c.start_ms <= chosen["end_ms"]:
                        inline_cues.append({
                            "s": max(0, c.start_ms - chosen["start_ms"]),
                            "e": max(0, c.end_ms - chosen["start_ms"]),
                            "t": c.text,
                        })

            pal = self.palettes.get_or_extract(ck)
            feed.append({
                "canonical_key": ck,
                "number": it["number"],
                "title": it["title"],
                "actors": json.loads(it["actors_json"] or "[]")[:3],
                "source_id": chosen["source_id"],
                "start_ms": chosen["start_ms"],
                "end_ms": chosen["end_ms"],
                "chapter_title": chosen["chapter_title"],
                "hardsub": chosen["hardsub"],
                "cues": inline_cues,
                "palette": pal,
                # Purely for feedback telemetry; clients MUST NEVER display a foreground Heat badge
                "wave_slot": chosen["heat_internal"],
            })

        return {"ok": True, "items": feed, "pace": pace, "show_heat_ui": False}
