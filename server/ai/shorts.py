"""Shorts (刷一刷) Invisible 4-Tier Wave Warming & Inline Subtitle Cues (DESIGN_AI_EXPERIENCE.md §4).

Immersion invariant:
  - Heat 1/2/3/4 is STRICTLY backend scheduling metadata (NEVER rendered as foreground badges/bars).
  - Each clip embeds inline `cues: [{s, e, t}]` inside [start_ms, end_ms] plus `hardsub` guard.
"""

from __future__ import annotations

import heapq
import json
from collections import Counter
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
        self.sign_media_fn: Any = None
        self.image_url_fn: Any = None

    def _pub_url(self, raw: str) -> str:
        s = (raw or "").strip()
        if not s:
            return ""
        return str(self.image_url_fn(s)) if callable(self.image_url_fn) else s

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
            event = uconn.execute(
                "INSERT INTO shorts_feedback(user_id, canonical_key, heat_level, action, watch_ms, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (user_id, canonical_key, int(heat_level), action, int(watch_ms), now),
            )
        return {"ok": True, "canonical_key": canonical_key, "action": action, "feedback_id": event.lastrowid}

    def withdraw_like(self, user_id: int, feedback_id: int, canonical_key: str) -> dict[str, Any]:
        # Only retract the precise signal returned when this device saved this moment.
        with self.db.user_db() as conn:
            conn.execute("DELETE FROM shorts_feedback WHERE user_id=? AND id=? AND canonical_key=? AND action='like'",
                         (user_id, feedback_id, canonical_key))
        return {"ok": True}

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
        dur_sec: int = 15,
        pace: str = "balanced",
        seed: int = 0,
        user_id: int = 1,
        allow_cloud: bool = False,
        pool: str = "",
        plib: str = "",
        ptag: str = "",
        pactor: str = "",
        pyear_from: int = 0,
        pyear_to: int = 0,
        pmin_score: float = 0.0,
        pstate: str = "",
        group_key: str = "",
        group_item_ids: set[int] | None = None,
        content_type: str = "",
        allowed_library_keys: set[str] | None = None,
        mode: str = "highlights",
        creator_id: int = 0,
        play_full: bool = False,
        max_dur_sec: int = 0,
    ) -> dict[str, Any]:
        """Build an ordered Shorts clip stream with inline subtitle cues, signed media URLs & ambient palette."""
        if mode == "cn_clips" and not content_type.strip() and not group_key.strip() and group_item_ids is None and not creator_id:
            content_type = "cn_selfie,clip"
        newest_first = mode == "cn_clips" and creator_id > 0 and seed == 0
        if allowed_library_keys is not None and len(allowed_library_keys) == 0:
            return {"ok": True, "items": [], "pace": pace, "show_heat_ui": False}
        if group_key.strip() and group_item_ids is None:
            groups = getattr(self, "smart_groups", None)
            group, members = groups.get_group_member_ids(group_key.strip()) if groups is not None else (None, set())
            # Without a principal, private group access cannot be established.
            group_item_ids = members if group and group.get("visibility_mode") != "private" else set()
        if group_item_ids is not None and not group_item_ids:
            return {"ok": True, "items": [], "pace": pace, "show_heat_ui": False}
        rng = random.Random(seed or None)
        clip_dur_sec = max(5, min(60, int(dur_sec or 15)))
        clip_dur_ms = clip_dur_sec * 1000
        schedule = self._compute_wave_schedule(limit, user_id, pace=pace)

        from server.media.cloud_guard import get_cloud_mount_scope

        cloud_libs, _cloud_roots = get_cloud_mount_scope(self.db)
        home_hidden_ids = (
            self.smart_groups.get_hidden_item_ids(scope="home", user_id=user_id)
            if getattr(self, "smart_groups", None) is not None
            else set()
        )
        with self.db.catalog_db() as cconn:
            src_sql = (
                "SELECT id, item_id, library_key, is_online, is_strm, version_tags_json, duration_sec "
                "FROM catalog_sources WHERE is_online = 1"
            )
            if not allow_cloud:
                src_sql += " AND is_strm = 0"
            creator_ids = None
            if creator_id > 0:
                creator_ids = {int(r["item_id"]) for r in cconn.execute(
                    "SELECT item_id FROM item_actors WHERE actor_id = ?", (creator_id,)
                )}
                if not creator_ids:
                    return {"ok": True, "items": [], "pace": pace, "show_heat_ui": False}
            src_map: dict[int, dict[str, Any]] = {}
            lib_filter = {x.strip() for x in (plib or "").split(",") if x.strip()}
            if lib_filter:
                lib_filter |= {str(r["library_key"]) for r in cconn.execute("SELECT id, library_key FROM libraries")
                               if str(r["id"]) in lib_filter}
            for s in cconn.execute(src_sql).fetchall():
                iid_s = int(s["item_id"])
                if creator_ids is not None and iid_s not in creator_ids:
                    continue
                if group_item_ids is not None and iid_s not in group_item_ids:
                    continue
                if iid_s in home_hidden_ids:
                    continue
                lkey = str(s["library_key"] or "")
                if allowed_library_keys is not None and lkey not in allowed_library_keys:
                    continue
                if not allow_cloud and lkey in cloud_libs:
                    continue
                if lib_filter and lkey not in lib_filter:
                    continue
                src_map.setdefault(int(s["item_id"]), dict(s))

            if not src_map:
                return {"ok": True, "items": [], "pace": pace, "show_heat_ui": False}

            all_items: list[dict[str, Any]] = []
            eligible_ids = list(src_map.keys())
            for i in range(0, len(eligible_ids), 500):
                chunk = eligible_ids[i : i + 500]
                ph = ",".join("?" for _ in chunk)
                for r in cconn.execute(
                    f"SELECT id, canonical_key, number, title, content_type, actors_json, tags_json, release_date, "
                    f"studio, scores_json, runtime_sec, poster_path, fanart_path FROM catalog_items WHERE id IN ({ph})",
                    tuple(chunk),
                ).fetchall():
                    all_items.append(dict(r))

            # Build actor name -> (id, avatar_path) map for主演 metadata
            actor_meta: dict[str, tuple[int, str]] = {}
            for ar in cconn.execute("SELECT id, canonical_name, avatar_path FROM actors").fetchall():
                actor_meta[str(ar["canonical_name"])] = (int(ar["id"]), str(ar["avatar_path"] or ""))

        with self.db.user_db() as uconn:
            fav_cks = {str(r["canonical_key"]) for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (user_id,))}
            liked = fav_cks | {
                str(r[0]) for r in uconn.execute(
                    "SELECT canonical_key FROM user_ratings WHERE user_id = ? AND score >= 4 "
                    "UNION SELECT canonical_key FROM shorts_feedback WHERE user_id = ? AND action = 'like'",
                    (user_id, user_id),
                )
            }
            hist_fin = {
                str(r["canonical_key"]): bool(r["finished"])
                for r in uconn.execute("SELECT canonical_key, finished FROM history WHERE user_id = ?", (user_id,))
            }
            # Fallback actor gallery photo when actors.avatar_path is empty
            actor_gallery_first: dict[str, str] = {}
            for gr in uconn.execute("SELECT actor_key, url FROM actor_gallery WHERE user_id = ? ORDER BY id DESC", (user_id,)):
                actor_gallery_first.setdefault(str(gr["actor_key"]), str(gr["url"] or ""))

        # Apply optional free-pool filters (aligned with home free-pool)
        want_tag = (ptag or "").strip().lower()
        want_actor = (pactor or "").strip().lower()
        want_state = (pstate or pool or "").strip().lower()
        want_types = {part.strip().lower() for part in (content_type or "").split(",") if part.strip()}
        filtered_items: list[dict[str, Any]] = []
        for it in all_items:
            ck = str(it["canonical_key"])
            actual_duration = int(src_map[int(it["id"])].get("duration_sec") or it.get("runtime_sec") or 0)
            if max_dur_sec > 0 and (actual_duration > max_dur_sec or (actual_duration <= 0 and mode != "cn_clips")):
                continue
            if want_types and str(it.get("content_type") or "").strip().lower() not in want_types:
                continue
            if want_tag:
                tags_l = [str(t).lower() for t in json.loads(it.get("tags_json") or "[]")]
                if not any(want_tag in t for t in tags_l):
                    continue
            if want_actor:
                actors_l = [str(a).lower() for a in json.loads(it.get("actors_json") or "[]")]
                if not any(want_actor in a for a in actors_l):
                    continue
            if pyear_from or pyear_to:
                rel = str(it.get("release_date") or "")
                yr = int(rel[:4]) if len(rel) >= 4 and rel[:4].isdigit() else 0
                if pyear_from and yr < int(pyear_from):
                    continue
                if pyear_to and (yr == 0 or yr > int(pyear_to)):
                    continue
            if pmin_score and float(pmin_score) > 0:
                sc_obj = json.loads(it.get("scores_json") or "{}")
                best_sc = max((float(v) for v in sc_obj.values() if isinstance(v, (int, float))), default=0.0)
                if best_sc < float(pmin_score):
                    continue
            if want_state in ("fav", "favorite", "favorites"):
                if ck not in fav_cks:
                    continue
            elif want_state in ("unwatched", "new"):
                if ck in hist_fin:
                    continue
            elif want_state in ("watched", "finished"):
                if not hist_fin.get(ck):
                    continue
            filtered_items.append(it)

        if not filtered_items:
            return {"ok": True, "items": [], "pace": pace, "show_heat_ui": False}

        actor_hits: Counter[str] = Counter()
        studio_hits: Counter[str] = Counter()
        for it in all_items:
            if it["canonical_key"] in liked:
                actor_hits.update(json.loads(it["actors_json"] or "[]"))
                if it["studio"]:
                    studio_hits[it["studio"]] += 1

        def affinity(item: dict[str, Any]) -> float:
            actors = json.loads(item["actors_json"] or "[]")
            return 1.0 + 2 * sum(actor_hits[a] for a in actors) + studio_hits[item["studio"]]

        # Exponential races sample without replacement. Reserve uniform draws even
        # when the heat schedule consumes only the first few clips in a pool.
        size = max(120, limit * 12)
        if newest_first:
            items = sorted(filtered_items, key=lambda it: int(it["id"]), reverse=True)
        elif len(filtered_items) > size:
            rng.shuffle(filtered_items)
            explore = (size * 3 + 9) // 10
            items = filtered_items[:explore] + heapq.nsmallest(
                size - explore, filtered_items[explore:], key=lambda it: rng.expovariate(affinity(it)),
            )
        else:
            items = filtered_items

        with self.db.user_db() as uconn:
            chap_map = {
                r["canonical_key"]: json.loads(r["chapters_json"] or "[]")
                for r in uconn.execute(
                    "SELECT canonical_key, chapters_json FROM media_chapters WHERE status = 'ok' "
                    "AND canonical_key IN (SELECT value FROM json_each(?))",
                    (json.dumps([it["canonical_key"] for it in items]),))
            }

        pools: dict[int, list[dict[str, Any]]] = {1: [], 2: [], 3: [], 4: []}
        for it in items:
            ck = it["canonical_key"]
            src = src_map.get(int(it["id"]))
            if not src:
                continue
            vtags = json.loads(src["version_tags_json"] or "[]")
            hardsub = "中字" in vtags
            runtime_sec = int(src.get("duration_sec") or it.get("runtime_sec") or 0)
            is_full_play = (play_full or (mode == "cn_clips" and (runtime_sec == 0 or runtime_sec <= 300))
                            or 0 < runtime_sec <= 180)
            runtime_ms = max(clip_dur_ms, runtime_sec * 1000 if runtime_sec > 0 else 3600_000)
            chapters = chap_map.get(ck) or []

            if is_full_play:
                pools[3].append({
                    "item": it, "runtime_sec": runtime_sec, "source_id": int(src["id"]),
                    "start_ms": 0, "end_ms": runtime_sec * 1000 if runtime_sec > 0 else 0,
                    "chapter_title": "", "hardsub": hardsub, "heat_internal": 3, "full_play": True,
                })
            elif chapters:
                for ch in chapters:
                    if ch.get("kind") == "plot":
                        heat = 1 if int(ch.get("idx", 1)) == 1 else 2
                    else:
                        heat = 3 if int(ch.get("start_ms", 0)) < runtime_ms * 0.6 else 4
                    s_ms = max(0, min(runtime_ms - clip_dur_ms, int(ch.get("quote_ms") or ch.get("start_ms") or 0) - 500))
                    e_ms = min(runtime_ms, s_ms + clip_dur_ms)
                    pools[heat].append({
                        "item": it,
                        "runtime_sec": runtime_sec,
                        "source_id": int(src["id"]),
                        "start_ms": s_ms,
                        "end_ms": e_ms,
                        "chapter_title": str(ch.get("title") or ""),
                        "hardsub": hardsub,
                        "heat_internal": heat,
                    })
            else:
                # Unsubtitled / legacy films cleanly enter Heat 3/4 using segmented 0.25..0.90 sampling
                for _slot_idx, heat in ((0, 3), (1, 4)):
                    lo = int(runtime_ms * (0.25 if heat == 3 else 0.58))
                    hi = int(runtime_ms * (0.55 if heat == 3 else 0.90))
                    hi = min(hi, max(lo, runtime_ms - clip_dur_ms))
                    s_ms = rng.randint(lo, max(lo, hi))
                    pools[heat].append({
                        "item": it,
                        "runtime_sec": runtime_sec,
                        "source_id": int(src["id"]),
                        "start_ms": s_ms,
                        "end_ms": min(runtime_ms, s_ms + clip_dur_ms),
                        "chapter_title": "",
                        "hardsub": hardsub,
                        "heat_internal": heat,
                    })

        weights = {it["id"]: affinity(it) for it in items}
        for clips in pools.values():
            # Combine uniform and affinity probabilities within each heat level.
            mean = sum(weights[c["item"]["id"]] for c in clips) / max(1, len(clips))
            if not newest_first:
                clips.sort(key=lambda c: rng.expovariate(0.3 * mean + 0.7 * weights[c["item"]["id"]]), reverse=True)

        ordered_clips = sorted((clip for clips in pools.values() for clip in clips),
                               key=lambda clip: int(clip["item"]["id"]), reverse=True) if newest_first else []

        feed: list[dict[str, Any]] = []
        used_keys: set[tuple[str, int]] = set()
        for target_heat in schedule:
            chosen = None
            if newest_first:
                while ordered_clips:
                    cand = ordered_clips.pop(0)
                    sig = (cand["item"]["canonical_key"], 0)
                    if sig not in used_keys:
                        used_keys.add(sig)
                        chosen = cand
                        break
            for cand_h in (() if newest_first else (target_heat, 3, 4, 2, 1)):
                while pools[cand_h]:
                    cand = pools[cand_h].pop()
                    sig = (cand["item"]["canonical_key"], cand["start_ms"] // max(1000, clip_dur_ms))
                    if sig not in used_keys:
                        used_keys.add(sig)
                        chosen = cand
                        break
                if chosen:
                    break
            if not chosen:
                break

            it = chosen["item"]
            iid = int(it["id"])
            sid = int(chosen["source_id"])
            ck = it["canonical_key"]
            cues_raw, _sha, analysis_only = self.subtitles.load_cues(ck)
            inline_cues: list[dict[str, Any]] = []
            if cues_raw and not chosen["hardsub"] and not analysis_only:
                for c in cues_raw:
                    if c.end_ms >= chosen["start_ms"] and (chosen["end_ms"] == 0 or c.start_ms <= chosen["end_ms"]):
                        inline_cues.append({
                            "s": max(0, c.start_ms - chosen["start_ms"]),
                            "e": max(0, c.end_ms - chosen["start_ms"]),
                            "t": c.text,
                        })

            pal = self.palettes.get_or_extract(ck)
            actors = json.loads(it["actors_json"] or "[]")[:3]
            primary_actor = str(actors[0]) if actors else ""
            aid, raw_aimg = actor_meta.get(primary_actor, (0, ""))
            if not raw_aimg and primary_actor:
                raw_aimg = actor_gallery_first.get(primary_actor, "")
            media_urls = self.sign_media_fn(iid, sid) if callable(self.sign_media_fn) else {}
            start_ms = int(chosen["start_ms"])
            end_ms = int(chosen["end_ms"])
            dur_ms_actual = max(0, end_ms - start_ms)
            feed.append({
                "id": iid,
                "canonical_key": ck,
                "number": it["number"],
                "title": it["title"],
                "content_type": str(it.get("content_type") or ""),
                "full_play": bool(chosen.get("full_play", False)),
                "actors": actors,
                "actor": primary_actor,
                "actor_id": aid,
                "actor_img": self._pub_url(raw_aimg) if raw_aimg else "",
                "runtime_sec": int(chosen["runtime_sec"]),
                "source_id": sid,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "duration_ms": dur_ms_actual,
                "start_sec": int(round(start_ms / 1000.0)),
                "duration_sec": int(round(dur_ms_actual / 1000.0)),
                "play_direct": media_urls.get("play_direct", ""),
                "play_remux": media_urls.get("play_remux", ""),
                "poster": media_urls.get("thumb_md", "") if it.get("poster_path") else "",
                "cover": self._pub_url(str(it.get("fanart_path") or "")) or media_urls.get("thumb_md", ""),
                "chapter_title": chosen["chapter_title"],
                "hardsub": chosen["hardsub"],
                "cues": inline_cues,
                "palette": pal,
                # Purely for feedback telemetry; clients MUST NEVER display a foreground Heat badge
                "wave_slot": chosen["heat_internal"],
            })

        return {"ok": True, "items": feed, "pace": pace, "show_heat_ui": False}
