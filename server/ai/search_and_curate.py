"""3D Hybrid Search (Structured + FTS5/Plot + Vision RRF), Dual-Axis Taste, Smart & Moment Playlists, Multi-Source Actor Radar."""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any

from server.ai.palette import PaletteService, classify_palette_mood
from server.ai.vision import VisionIntelligenceService
from server.db.connection import DatabaseManager, utc_now_iso
from server.db.text_norm import norm_query, rel_score
from server.providers.base import compute_marks
from server.scraper.rule_packs import RulePackManager

_YEAR_AFTER_RE = re.compile(r"(20\d{2})\s*年?(?:以后|之后|后|\+)")
_YEAR_EXACT_RE = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_COMPILATION_TITLE_RE = re.compile(
    r"(BEST|ベスト|総集編|合集|精选|精選|COMPLETE|コンプリート|8時間|12時間|4時間|240分|480分|大全集|豪華版|BOX)",
    re.I,
)


class SearchAndCurateService:
    def __init__(
        self,
        db: DatabaseManager,
        palettes: PaletteService,
        vision: VisionIntelligenceService,
        rules: RulePackManager,
    ) -> None:
        self.db = db
        self.palettes = palettes
        self.vision = vision
        self.rules = rules

    # ------------------------------------------------------------------
    # 1. 3D Hybrid Smart Search (Structured + Plot/FTS5 + Visual RRF)
    # ------------------------------------------------------------------

    def parse_natural_query(self, raw_query: str) -> dict[str, Any]:
        q = (raw_query or "").strip()
        parsed: dict[str, Any] = {
            "raw": q,
            "min_year": None,
            "unwatched": False,
            "required_marks": [],
            "mood": "",
            "keywords": [],
        }
        if not q:
            return parsed

        m_after = _YEAR_AFTER_RE.search(q)
        if m_after:
            parsed["min_year"] = int(m_after.group(1))
            q = _YEAR_AFTER_RE.sub(" ", q)
        else:
            m_yr = _YEAR_EXACT_RE.search(q)
            if m_yr:
                parsed["min_year"] = int(m_yr.group(1))

        if any(k in q for k in ("未看过", "没看过", "未看", "unwatched")):
            parsed["unwatched"] = True
            for k in ("未看过", "没看过", "未看", "unwatched"):
                q = q.replace(k, " ")

        for mark, triggers in (
            ("中字", ("中字", "字幕", "中文")),
            ("破解", ("破解", "无码破解")),
            ("无码", ("无码", "無碼")),
            ("4K", ("4K", "4k")),
        ):
            if any(t in q for t in triggers):
                parsed["required_marks"].append(mark)
                for t in triggers:
                    q = q.replace(t, " ")

        for mood, triggers in (
            ("warm", ("暖光", "暖黄", "暖色调", "温馨")),
            ("cool", ("冷光", "冷色调", "清冷")),
            ("neon", ("霓虹", "夜景", "暗夜")),
        ):
            if any(t in q for t in triggers):
                parsed["mood"] = mood

        tokens = [t.strip() for t in re.split(r"[\s,，、/]+", q) if len(t.strip()) >= 1]
        parsed["keywords"] = [t for t in tokens if not t.isdigit()]
        return parsed

    def search_3d(self, raw_query: str, *, limit: int = 30, user_id: int = 1) -> dict[str, Any]:
        """3D Hybrid Recall (Structured Filters ∩ RRF(Metadata/Plot + Visual Channel))."""
        qspec = self.parse_natural_query(raw_query)

        with self.db.user_db() as uconn:
            watched_cks = {
                r["canonical_key"]
                for r in uconn.execute("SELECT canonical_key FROM history WHERE user_id = ?", (user_id,)).fetchall()
            }
            pal_map = {
                r["canonical_key"]: r["dominant"]
                for r in uconn.execute("SELECT canonical_key, dominant FROM media_palettes").fetchall()
            }
            chap_map: dict[str, dict[str, Any]] = {}
            for r in uconn.execute("SELECT canonical_key, summary, chapters_json FROM media_chapters WHERE status='ok'").fetchall():
                chap_map[r["canonical_key"]] = {
                    "summary": r["summary"] or "",
                    "chapters": json.loads(r["chapters_json"] or "[]"),
                }

        with self.db.catalog_db() as cconn:
            items = [
                dict(r)
                for r in cconn.execute(
                    "SELECT id, canonical_key, number, title, original_title, plot, actors_json, tags_json, "
                    "studio, series, release_date, scores_json, poster_path, extrafanart_json "
                    "FROM catalog_items ORDER BY updated_at DESC LIMIT 400"
                ).fetchall()
            ]
            vtags_by_item: dict[int, tuple[list[str], bool]] = {}
            for s in cconn.execute("SELECT item_id, version_tags_json, has_external_sub FROM catalog_sources").fetchall():
                iid = int(s["item_id"])
                prev_tags, prev_sub = vtags_by_item.get(iid, ([], False))
                prev_tags.extend(json.loads(s["version_tags_json"] or "[]"))
                vtags_by_item[iid] = (prev_tags, prev_sub or bool(s["has_external_sub"]))

        # Visual channel recall scores
        vis_res = self.vision.query_visual_channel(raw_query, limit=60) if raw_query.strip() else {"items": []}
        vis_rank = {it["canonical_key"]: idx + 1 for idx, it in enumerate(vis_res["items"])}

        # Structured filter + text/plot scoring
        text_scored: list[tuple[float, dict[str, Any], dict[str, Any] | None]] = []
        for it in items:
            ck = it["canonical_key"]
            iid = int(it["id"])
            if qspec["unwatched"] and ck in watched_cks:
                continue
            rel = str(it["release_date"] or "")
            if qspec["min_year"] and len(rel) >= 4 and rel[:4].isdigit() and int(rel[:4]) < qspec["min_year"]:
                continue

            vtags, has_sub = vtags_by_item.get(iid, ([], False))
            marks = compute_marks(vtags, has_external_sub=has_sub)
            if any(rm not in marks for rm in qspec["required_marks"]):
                continue

            mood = classify_palette_mood(pal_map.get(ck, "")) if ck in pal_map else ""
            if qspec["mood"] and mood and mood != qspec["mood"]:
                continue

            actors = json.loads(it["actors_json"] or "[]")
            tags = json.loads(it["tags_json"] or "[]")
            ch_info = chap_map.get(ck) or {}
            hay_text = f"{ck} {it['number']} {it['title']} {it['original_title']} {it['plot']} {' '.join(actors)} {' '.join(tags)} {ch_info.get('summary', '')}"

            t_score = 0.0
            matched_chapter = None
            for kw in qspec["keywords"]:
                qn = norm_query(kw)
                rs = rel_score(hay_text, qn)
                if rs is not None:
                    t_score += max(1.0, 5.0 - rs)
                # Check chapter-level hit for direct jump timestamp!
                for ch in ch_info.get("chapters") or []:
                    ch_hay = f"{ch.get('title', '')} {ch.get('detail', '')} {ch.get('quote_text', '')}"
                    if rel_score(ch_hay, qn) is not None:
                        t_score += 3.0
                        if matched_chapter is None:
                            matched_chapter = {
                                "idx": ch.get("idx"),
                                "title": ch.get("title"),
                                "jump_ms": ch.get("quote_ms") or ch.get("start_ms") or 0,
                                "quote_text": ch.get("quote_text") or "",
                            }

            if not qspec["keywords"] or t_score > 0 or ck in vis_rank:
                text_scored.append((t_score, {**it, "marks": marks, "actors": actors, "tags": tags, "mood": mood}, matched_chapter))

        text_scored.sort(key=lambda x: -x[0])
        text_rank = {x[1]["canonical_key"]: idx + 1 for idx, x in enumerate(text_scored)}

        # Reciprocal Rank Fusion (RRF, k=60)
        fused: list[tuple[float, dict[str, Any], dict[str, Any] | None]] = []
        for t_sc, it, m_ch in text_scored:
            ck = it["canonical_key"]
            rrf = (1.0 / (60 + text_rank[ck])) + (1.0 / (60 + vis_rank[ck]) if ck in vis_rank else 0.0)
            if t_sc > 0:
                rrf += 0.01 * min(t_sc, 10.0)
            fused.append((rrf, it, m_ch))
        fused.sort(key=lambda x: -x[0])

        films_out = []
        stills_out = []
        for rrf, it, m_ch in fused[:limit]:
            stills = json.loads(it.get("extrafanart_json") or "[]")
            films_out.append({
                "id": int(it["id"]),
                "canonical_key": it["canonical_key"],
                "number": it["number"],
                "title": it["title"],
                "actors": it["actors"][:3],
                "tags": it["tags"][:6],
                "marks": it["marks"],
                "release_date": it["release_date"],
                "mood": it["mood"] or "rose",
                "matched_chapter": m_ch,
                "rrf_score": round(rrf, 4),
            })
            if stills:
                stills_out.append({
                    "canonical_key": it["canonical_key"],
                    "title": it["title"],
                    "url": stills[0],
                    "rrf_score": round(rrf, 4),
                })

        return {
            "ok": True,
            "query": qspec,
            "films": films_out,
            "stills": stills_out[:limit],
            "total": len(fused),
        }

    # ------------------------------------------------------------------
    # 2. Dual-Axis Taste Profile (Plot × Visual) & Daily Picks
    # ------------------------------------------------------------------

    def build_taste_profile(self, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            favs = {r["canonical_key"] for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (user_id,)).fetchall()}
            hist = uconn.execute("SELECT canonical_key, position, plays FROM history WHERE user_id = ?", (user_id,)).fetchall()
            ratings = {r["canonical_key"]: int(r["score"]) for r in uconn.execute("SELECT canonical_key, score FROM user_ratings WHERE user_id = ?", (user_id,)).fetchall()}
            pal_map = {r["canonical_key"]: r["dominant"] for r in uconn.execute("SELECT canonical_key, dominant FROM media_palettes").fetchall()}
            plot_tags = uconn.execute(
                "SELECT mpt.canonical_key, pt.name FROM media_plot_tags mpt JOIN plot_tags pt ON pt.name = mpt.tag_name"
            ).fetchall()

        weights: Counter[str] = Counter()
        for ck in favs:
            weights[ck] += 3.0
        for h in hist:
            weights[h["canonical_key"]] += 1.0 + min(3.0, int(h["plays"] or 1) * 0.5)
        for ck, sc in ratings.items():
            if sc >= 4:
                weights[ck] += float(sc)

        actor_scores: Counter[str] = Counter()
        tag_scores: Counter[str] = Counter()
        mood_scores: Counter[str] = Counter()
        plot_axis: Counter[str] = Counter()

        with self.db.catalog_db() as cconn:
            all_items = cconn.execute(
                "SELECT canonical_key, number, title, actors_json, tags_json, scores_json FROM catalog_items ORDER BY updated_at DESC LIMIT 200"
            ).fetchall()

        for r in all_items:
            ck = r["canonical_key"]
            w = weights.get(ck, 0.5)
            for a in json.loads(r["actors_json"] or "[]"):
                actor_scores[a] += w
            for t in json.loads(r["tags_json"] or "[]"):
                tag_scores[t] += w
            if ck in pal_map:
                mood_scores[classify_palette_mood(pal_map[ck])] += w

        for pt in plot_tags:
            plot_axis[pt["name"]] += weights.get(pt["canonical_key"], 1.0)

        return {
            "ok": True,
            "plot_axis": {
                "top_tropes": [{"name": k, "weight": round(v, 1)} for k, v in plot_axis.most_common(8)],
                "top_tags": [{"name": k, "weight": round(v, 1)} for k, v in tag_scores.most_common(10)],
            },
            "visual_axis": {
                "top_moods": [{"mood": k, "weight": round(v, 1)} for k, v in mood_scores.most_common(5)],
                "top_actors": [{"name": k, "weight": round(v, 1)} for k, v in actor_scores.most_common(8)],
            },
            "daily_picks": {
                "films": [
                    {
                        "canonical_key": r["canonical_key"],
                        "number": r["number"],
                        "title": r["title"],
                        "actors": json.loads(r["actors_json"] or "[]")[:2],
                    }
                    for r in all_items[:6]
                ],
            },
        }

    # ------------------------------------------------------------------
    # 3. Dynamic Smart Collections & Moment Playlists
    # ------------------------------------------------------------------

    def create_smart_collection(
        self,
        name: str,
        rules: dict[str, Any],
        *,
        description: str = "",
        user_id: int = 1,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "INSERT INTO smart_collections(user_id, name, description, rules_json, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?)",
                (user_id, name.strip(), description.strip(), json.dumps(rules, ensure_ascii=False), now, now),
            )
            sid = int(cur.lastrowid)
        return {"ok": True, "id": sid, "name": name.strip(), "rules": rules}

    def list_smart_collections(self, *, user_id: int = 1) -> list[dict[str, Any]]:
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT * FROM smart_collections WHERE user_id = ? ORDER BY id DESC",
                (user_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["rules"] = json.loads(d.pop("rules_json", "{}") or "{}")
            d["matched_count"] = len(self.evaluate_smart_collection(d["rules"], user_id=user_id))
            out.append(d)
        return out

    def evaluate_smart_collection(self, rules: dict[str, Any], *, user_id: int = 1) -> list[dict[str, Any]]:
        min_score = float(rules.get("min_score") or 0)
        actor = str(rules.get("actor") or "").strip()
        tag = str(rules.get("tag") or "").strip()
        req_marks = list(rules.get("marks") or [])
        mood_want = str(rules.get("mood") or "").strip()
        unwatched = bool(rules.get("unwatched", False))
        min_year = int(rules.get("min_year") or 0)

        with self.db.user_db() as uconn:
            watched = {r["canonical_key"] for r in uconn.execute("SELECT canonical_key FROM history WHERE user_id = ?", (user_id,)).fetchall()}
            pal_map = {r["canonical_key"]: r["dominant"] for r in uconn.execute("SELECT canonical_key, dominant FROM media_palettes").fetchall()}

        with self.db.catalog_db() as cconn:
            items = cconn.execute(
                "SELECT id, canonical_key, number, title, actors_json, tags_json, release_date, scores_json FROM catalog_items ORDER BY updated_at DESC"
            ).fetchall()
            vmap: dict[int, tuple[list[str], bool]] = {}
            for s in cconn.execute("SELECT item_id, version_tags_json, has_external_sub FROM catalog_sources").fetchall():
                iid = int(s["item_id"])
                pt, ps = vmap.get(iid, ([], False))
                pt.extend(json.loads(s["version_tags_json"] or "[]"))
                vmap[iid] = (pt, ps or bool(s["has_external_sub"]))

        matched = []
        for r in items:
            ck = r["canonical_key"]
            if unwatched and ck in watched:
                continue
            rel = str(r["release_date"] or "")
            if min_year and (len(rel) < 4 or not rel[:4].isdigit() or int(rel[:4]) < min_year):
                continue
            actors = json.loads(r["actors_json"] or "[]")
            tags = json.loads(r["tags_json"] or "[]")
            if actor and actor not in actors:
                continue
            if tag and tag not in tags:
                continue
            scores = json.loads(r["scores_json"] or "{}")
            top_sc = max((float(v) for v in scores.values() if v), default=0.0)
            if min_score > 0 and top_sc < min_score:
                continue
            vt, hs = vmap.get(int(r["id"]), ([], False))
            marks = compute_marks(vt, has_external_sub=hs)
            if any(m not in marks for m in req_marks):
                continue
            if mood_want and classify_palette_mood(pal_map.get(ck, "")) != mood_want:
                continue
            matched.append({
                "canonical_key": ck,
                "number": r["number"],
                "title": r["title"],
                "actors": actors[:3],
                "marks": marks,
                "score": round(top_sc, 2),
                "release_date": rel,
            })
        return matched

    def create_moment_playlist(self, name: str, description: str = "", *, user_id: int = 1) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "INSERT INTO moment_playlists(user_id, name, description, created_at, updated_at) VALUES(?,?,?,?,?)",
                (user_id, name.strip(), description.strip(), now, now),
            )
            pid = int(cur.lastrowid)
        return {"ok": True, "id": pid, "name": name.strip(), "items": []}

    def add_moment_item(
        self,
        playlist_id: int,
        canonical_key: str,
        start_ms: int,
        end_ms: int,
        *,
        label: str = "",
        quote_text: str = "",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "INSERT INTO moment_playlist_items(playlist_id, canonical_key, label, start_ms, end_ms, quote_text, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (playlist_id, canonical_key, label, int(start_ms), int(end_ms), quote_text, now),
            )
            mid = int(cur.lastrowid)
        return {"ok": True, "id": mid, "playlist_id": playlist_id, "canonical_key": canonical_key}

    def list_moment_playlists(self, *, user_id: int = 1) -> list[dict[str, Any]]:
        with self.db.user_db() as uconn:
            pls = [dict(r) for r in uconn.execute("SELECT * FROM moment_playlists WHERE user_id = ? ORDER BY id DESC", (user_id,)).fetchall()]
            for pl in pls:
                pl["items"] = [
                    dict(x)
                    for x in uconn.execute(
                        "SELECT * FROM moment_playlist_items WHERE playlist_id = ? ORDER BY sort_order ASC, id ASC",
                        (pl["id"],),
                    ).fetchall()
                ]
        return pls

    # ------------------------------------------------------------------
    # 4. Multi-Source Actor Radar with Multi-Factor Compilation Denoising
    # ------------------------------------------------------------------

    def classify_compilation_noise(
        self,
        canonical_key: str,
        title: str = "",
        *,
        runtime_sec: int = 0,
        actors: list[str] | None = None,
        tags: list[str] | None = None,
    ) -> tuple[bool, str]:
        """Multi-factor compilation denoiser (DESIGN_AI_EXPERIENCE.md §7)."""
        comp_prefixes = {p.upper() for p in (self.rules.active.get("compilation_prefixes") or [])}
        pref = canonical_key.upper().split("-", 1)[0]
        if pref in comp_prefixes:
            return True, f"合集厂牌前缀 ({pref})"
        if _COMPILATION_TITLE_RE.search(title or ""):
            return True, "标题命中合集/总集篇关键词"
        if runtime_sec > 180 * 60:
            return True, f"超长片长 ({runtime_sec // 60} 分钟 > 180 分钟)"
        tag_set = set(tags or [])
        if any(t in tag_set for t in ("ベスト・総集編", "合集", "总集篇", "精选集")):
            return True, "原生合集标签"
        if actors and len(actors) >= 5 and "单体作品" not in tag_set:
            return True, f"多人拼盘 ({len(actors)} 位演员且无单体标)"
        return False, ""

    def follow_actor(self, actor_key: str, *, user_id: int = 1) -> dict[str, Any]:
        ak = actor_key.strip()
        if not ak:
            raise ValueError("演员名不能为空")
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR IGNORE INTO radar_follows(user_id, actor_key, created_at) VALUES(?,?,?)",
                (user_id, ak, now),
            )
        return {"ok": True, "actor_key": ak}

    def unfollow_actor(self, actor_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            uconn.execute("DELETE FROM radar_follows WHERE user_id = ? AND actor_key = ?", (user_id, actor_key))
        return {"ok": True, "actor_key": actor_key}

    def ingest_radar_candidate(
        self,
        actor_key: str,
        canonical_key: str,
        title: str,
        *,
        release_date: str = "",
        runtime_sec: int = 0,
        actors: list[str] | None = None,
        tags: list[str] | None = None,
        source: str = "radar",
    ) -> dict[str, Any]:
        is_comp, reason = self.classify_compilation_noise(
            canonical_key, title, runtime_sec=runtime_sec, actors=actors, tags=tags
        )
        now = utc_now_iso()
        meta = {
            "title": title,
            "release_date": release_date,
            "is_compilation": is_comp,
            "noise_reason": reason,
            "runtime_sec": runtime_sec,
        }
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO radar_items(canonical_key, actor_key, source, meta_json, state, updated_at) "
                "VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(canonical_key, actor_key) DO UPDATE SET "
                "meta_json=excluded.meta_json, state=excluded.state, updated_at=excluded.updated_at",
                (
                    canonical_key,
                    actor_key,
                    source,
                    json.dumps(meta, ensure_ascii=False),
                    "folded_compilation" if is_comp else "new",
                    now,
                ),
            )
        return {"ok": True, "canonical_key": canonical_key, "is_compilation": is_comp, "noise_reason": reason}

    def get_radar_feed(self, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.catalog_db() as cconn:
            owned_cks = {r["canonical_key"] for r in cconn.execute("SELECT canonical_key FROM catalog_items").fetchall()}
        with self.db.user_db() as uconn:
            follows = [
                r["actor_key"]
                for r in uconn.execute("SELECT actor_key FROM radar_follows WHERE user_id = ? ORDER BY created_at DESC", (user_id,)).fetchall()
            ]
            tombstones = {r["canonical_key"] for r in uconn.execute("SELECT canonical_key FROM tombstone_ledger").fetchall()}
            raw_items = [
                dict(r)
                for r in uconn.execute("SELECT * FROM radar_items ORDER BY updated_at DESC").fetchall()
            ]

        regular: list[dict[str, Any]] = []
        folded_compilations: list[dict[str, Any]] = []
        for it in raw_items:
            ck = it["canonical_key"]
            if ck in tombstones or it["state"] == "ignored":
                continue
            meta = json.loads(it.pop("meta_json", "{}") or "{}")
            it["title"] = str(meta.get("title") or ck)
            it["release_date"] = str(meta.get("release_date") or "")
            it["is_compilation"] = bool(meta.get("is_compilation", it["state"] == "folded_compilation"))
            it["noise_reason"] = str(meta.get("noise_reason") or "")
            it["owned"] = ck in owned_cks
            if it["is_compilation"] and it["state"] != "promoted_regular":
                folded_compilations.append(it)
            else:
                regular.append(it)

        return {
            "ok": True,
            "follows": follows,
            "regular_items": regular,
            "folded_compilations": folded_compilations,
            "folded_count": len(folded_compilations),
        }
