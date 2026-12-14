"""3D Hybrid Search (Structured + FTS5/Plot + Vision RRF), Dual-Axis Taste, Smart & Moment Playlists, Multi-Source Actor Radar."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
import threading
import time
import urllib.parse

import httpx
from server.cache import TTLCache
from server.ai.vision import public_fetch
import re
from collections import Counter
from typing import Any, Callable

from server.ai.palette import PaletteService, classify_palette_mood
from server.ai.vision import VisionIntelligenceService
from server.db.connection import DatabaseManager, utc_now_iso
from server.db.text_norm import norm_query, rel_score
from server.ingest.inventory import inventory_scope, owned_condition, source_condition
from server.media.classifier import catalog_content_type, content_type_filter
from server.providers.base import compute_marks
from server.scraper.rule_packs import RulePackManager

_YEAR_AFTER_RE = re.compile(r"(20\d{2})\s*年?(?:以后|之后|后|\+)")
_YEAR_EXACT_RE = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_COMPILATION_TITLE_RE = re.compile(
    r"(BEST|ベスト|総集編|合集|精选|精選|COMPLETE|コンプリート|8時間|12時間|4時間|240分|480分|大全集|豪華版|BOX|"
    r"\bcompilation\b|\bbest\s+of\b|\bmega\s*pack\b|\bbehind\s+the\s+scenes\b|\bbts\b|\btrailer\b|\bpreview\b|"
    r"\bteaser\b|\bhighlights?\b|\brecap\b|\banthology\b|\bbonus\s+clip\b)",
    re.I,
)


DEFAULT_NOISE_EXCLUDE_PRESET: tuple[str, ...] = (
    "BEST", "合集", "精选", "精選", "写真", "寫真", "VR", "総集編", "総集编", "ベスト", "BOX", "コンプリート", "4時間", "8時間", "12時間",
)
VALID_RADAR_SUB_KINDS: tuple[str, ...] = ("actor", "keyword", "studio", "director", "series")
_KNOWN_FORMER_NAMES: list[tuple[str, ...]] = [
    ("河北彩伽", "河北彩花", "Saika Kawakita"),
    ("三上悠亜", "鬼頭桃菜", "Yua Mikami"),
    ("深田えいみ", "天海こころ", "Eimi Fukada"),
    ("楓カレン", "田中レモン", "Karen Kaede"),
    ("美園和花", "矢田美紀子", "Waka Misono"),
    ("七ツ森りり", "松本鈴香", "Riri Nanatsumori"),
    ("伊藤舞雪", "Mayuki Ito"),
    ("桜空もも", "Momo Sakura"),
    ("架乃ゆら", "Yura Kano"),
    ("本郷愛", "二階堂夢", "Ai Hongo"),
    ("宮下玲奈", "Rena Miyashita"),
    ("石川澪", "Mio Ishikawa"),
]


_UA = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36"

def watch_weight(row: Any, today: dt.date) -> float:
    duration = float(row["duration"] or 0)
    ratio = float(row["position"] or 0) / duration if duration > 0 else 0
    weight = 0.0
    if row["finished"] or ratio >= 0.85:
        weight = 0.8
    elif ratio >= 0.4:
        weight = 0.35
    elif 0 < ratio < 0.15:
        weight = -0.5
    plays = int(row["plays"] or 0)
    if plays >= 2:
        weight += min(0.5, 0.15 * (plays - 1))
    try:
        age = (today - dt.date.fromisoformat(str(row["played_at"])[:10])).days
    except ValueError:
        age = 0
    return weight * (1.0 if age <= 30 else 0.6 if age <= 90 else 0.25)


def era_and_prefix(release: str, number: str) -> tuple[str, str]:
    year = (release or "")[:4]
    era = f"{int(year) // 10 * 10}s" if year.isdecimal() else ""
    prefix = re.match(r"[A-Z]+", (number or "").strip().upper())
    return era, prefix.group() if prefix else ""


def _norm_number(num: str) -> str:
    s = re.sub(r"[^A-Za-z0-9\-]", "", str(num or "").upper()).strip("-")
    m = re.match(r"^([A-Z]{2,8})[-]?(\d{2,5})$", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    return s


def _parse_js_date(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1)
    # e.g. "Fri Dec 25 2026 09:00:00 GMT+0900 (Japan Standard Time)"
    try:
        parts = s.split()
        if len(parts) >= 4:
            parsed_date = dt.datetime.strptime(" ".join(parts[:4]), "%a %b %d %Y")
            return parsed_date.strftime("%Y-%m-%d")
    except Exception:
        pass
    return ""


# ---- 多源抓取器：AVBase / JavDB / JavBus / r18.dev --------------------------

_JAVDB_RESERVED = {"censored", "uncensored", "western", "fc2", "ranking", "list", "search", "actors", "makers", "series"}


def _radar_defaults():
    return {
        "avbase_base": "https://www.avbase.net",
        "javdb_mirrors": ["https://javdb.com"],
        "javbus_mirrors": ["https://www.javbus.com"],
        "r18dev_base": "https://r18.dev",
        "noise_prefixes": ["OFJE", "MIZD", "IDBD", "PBD", "ATFB", "JUSD", "SIVR", "DSVR", "SAVR"],
        "noise_tags": ["ベスト・総集編", "4時間以上作品", "オムニバス", "VR専用", "総集編", "ベスト"],
        "noise_title_regex": r"(BEST|総集編|ベスト|4時間|8時間|12時間|COMPLETE|BOX|\bVR\b|【VR】)",
    }


def detect_noise(number: str, title: str, runtime: int = 0,
                 tags: list[str] | None = None, cast_count: int = 1) -> str:
    mf = _radar_defaults()
    norm = _norm_number(number)
    prefix = norm.split("-")[0] if "-" in norm else norm
    for p in mf.get("noise_prefixes") or []:
        pu = str(p).upper()
        if prefix == pu or norm.startswith(pu):
            return f"合集/VR厂牌前缀({pu})"
    t_set = {str(x).strip() for x in (tags or []) if x}
    for nt in mf.get("noise_tags") or []:
        if nt in t_set:
            return f"原站标签({nt})"
    rx = str(mf.get("noise_title_regex") or "")
    if rx and title:
        m = re.search(rx, title, re.IGNORECASE)
        if m:
            return f"标题合集词({m.group(0)})"
    if runtime and runtime > 180:
        return f"超长片长({runtime}分钟)"
    if cast_count >= 4 and "単体作品" not in t_set:
        return f"多人拼盘({cast_count}人)"
    return ""


class SearchAndCurateService:
    def __init__(
        self,
        db: DatabaseManager,
        palettes: PaletteService,
        vision: VisionIntelligenceService,
        rules: RulePackManager,
    ) -> None:
        self.db = db
        self._daily_cache = TTLCache(300, 64)
        self.palettes = palettes
        self.vision = vision
        self.rules = rules
        self.image_url_fn: Any = None
        self.creator_enrichment: Any = None
        self.proxy_router = vision.proxy_router
        self._sync_lock = threading.Lock()
        self._sync_queue = []
        self._sync_user = 0
        self._SYNC_STATE: dict = {
            "running": False,
            "current_actor": "",
            "done": 0,
            "total": 0,
            "fetched_total": 0,
            "failed_actors": 0,
            "last_finished_at": "",
            "last_status": "idle",      # idle | running | ok | error
            "last_message": "",
            "last_error": "",
        }

    def _pub_url(self, raw: str) -> str:
        s = (raw or "").strip()
        if not s:
            return ""
        return str(self.image_url_fn(s)) if callable(self.image_url_fn) else s

    # ------------------------------------------------------------------
    # 1. 3D Hybrid Smart Search (Structured + Plot/FTS5 + Visual RRF)
    # ------------------------------------------------------------------

    def parse_natural_query(self, raw_query: str, *, drop_chips: list[str] | None = None) -> dict[str, Any]:
        q = (raw_query or "").strip()
        dropped = {str(c).strip().lower() for c in (drop_chips or []) if str(c).strip()}
        parsed: dict[str, Any] = {
            "raw": q,
            "min_year": None,
            "unwatched": False,
            "required_marks": [],
            "mood": "",
            "keywords": [],
            "parsed_chips": [],
            "dropped_chips": sorted(dropped),
        }
        if not q:
            return parsed

        def _is_dropped(chip_id: str, kind: str, label: str, val: str = "") -> bool:
            cands = {chip_id.lower(), kind.lower(), label.lower()}
            if val:
                cands.add(f"{kind}:{val}".lower())
                cands.add(val.lower())
            return bool(cands & dropped)

        m_after = _YEAR_AFTER_RE.search(q)
        if m_after:
            yr = int(m_after.group(1))
            cid = f"min_year:{yr}"
            lbl = f"{yr}年后"
            if not _is_dropped(cid, "min_year", lbl, str(yr)):
                parsed["min_year"] = yr
                parsed["parsed_chips"].append({"id": cid, "kind": "min_year", "label": lbl, "value": yr})
            q = _YEAR_AFTER_RE.sub(" ", q)
        else:
            m_yr = _YEAR_EXACT_RE.search(q)
            if m_yr:
                yr = int(m_yr.group(1))
                cid = f"min_year:{yr}"
                lbl = f"{yr}年+"
                if not _is_dropped(cid, "min_year", lbl, str(yr)):
                    parsed["min_year"] = yr
                    parsed["parsed_chips"].append({"id": cid, "kind": "min_year", "label": lbl, "value": yr})

        if any(k in q for k in ("未看过", "没看过", "未看", "unwatched")):
            cid = "unwatched"
            if not _is_dropped(cid, "unwatched", "未看过"):
                parsed["unwatched"] = True
                parsed["parsed_chips"].append({"id": cid, "kind": "unwatched", "label": "未看过", "value": True})
            for k in ("未看过", "没看过", "未看", "unwatched"):
                q = q.replace(k, " ")

        for mark, triggers in (
            ("中字", ("中字", "字幕", "中文")),
            ("破解", ("破解", "无码破解")),
            ("无码", ("无码", "無碼")),
            ("4K", ("4K", "4k")),
        ):
            if any(t in q for t in triggers):
                cid = f"mark:{mark}"
                if not _is_dropped(cid, "mark", mark, mark):
                    parsed["required_marks"].append(mark)
                    parsed["parsed_chips"].append({"id": cid, "kind": "mark", "label": mark, "value": mark})
                for t in triggers:
                    q = q.replace(t, " ")

        for mood, triggers in (
            ("warm", ("暖光", "暖黄", "暖色调", "温馨")),
            ("cool", ("冷光", "冷色调", "清冷")),
            ("neon", ("霓虹", "夜景", "暗夜")),
        ):
            if any(t in q for t in triggers):
                cid = f"mood:{mood}"
                if not _is_dropped(cid, "mood", triggers[0], mood):
                    parsed["mood"] = mood
                    parsed["parsed_chips"].append({"id": cid, "kind": "mood", "label": triggers[0], "value": mood})

        tokens = [t.strip() for t in re.split(r"[\s,，、/]+", q) if len(t.strip()) >= 1]
        kws: list[str] = []
        for t in tokens:
            if t.isdigit():
                continue
            cid = f"kw:{t}"
            if _is_dropped(cid, "keyword", t, t):
                continue
            kws.append(t)
            parsed["parsed_chips"].append({"id": cid, "kind": "keyword", "label": t, "value": t})
        parsed["keywords"] = kws
        return parsed

    def search_3d(
        self,
        raw_query: str,
        *,
        limit: int = 30,
        user_id: int = 1,
        drop_chips: list[str] | None = None,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        """3D Hybrid Recall (Structured Filters ∩ RRF(Metadata/Plot + Visual Channel))."""
        qspec = self.parse_natural_query(raw_query, drop_chips=drop_chips)
        if allowed_library_keys is not None and len(allowed_library_keys) == 0:
            return {
                "ok": True,
                "query": qspec,
                "parsed_chips": qspec.get("parsed_chips", []),
                "films": [],
                "stills": [],
                "total": 0,
            }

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

        # Visual channel recall scores (computed first so visual-only hits join 10k-catalog candidate pool)
        vis_res = self.vision.query_visual_channel(raw_query, limit=60) if raw_query.strip() else {"items": []}
        vis_rank = {it["canonical_key"]: idx + 1 for idx, it in enumerate(vis_res["items"])}

        # Build 10k-catalog-safe candidate set via catalog_fts + direct key/chapter/visual hits (ZERO hardcoded LIMIT 400!)
        with self.db.catalog_db() as cconn:
            cand_ids: set[int] = set()
            if qspec["keywords"]:
                for kw in qspec["keywords"]:
                    safe_kw = re.sub(r'["\'*():^]', " ", kw).strip()
                    if safe_kw:
                        try:
                            for fr in cconn.execute(
                                "SELECT rowid FROM catalog_fts WHERE catalog_fts MATCH ? LIMIT 500",
                                (f'"{safe_kw}"',),
                            ).fetchall():
                                cand_ids.add(int(fr[0]))
                        except Exception:
                            pass
                        like_pat = f"%{safe_kw}%"
                        for lr in cconn.execute(
                            "SELECT id FROM catalog_items WHERE canonical_key LIKE ? OR number LIKE ? "
                            "OR title LIKE ? OR actors_json LIKE ? OR tags_json LIKE ? LIMIT 500",
                            (like_pat, like_pat, like_pat, like_pat, like_pat),
                        ).fetchall():
                            cand_ids.add(int(lr["id"]))
                extra_cks = set(vis_rank.keys())
                for ck, ch_info in chap_map.items():
                    ch_blob = f"{ch_info.get('summary', '')} " + " ".join(
                        f"{c.get('title', '')} {c.get('detail', '')} {c.get('quote_text', '')}"
                        for c in (ch_info.get("chapters") or [])
                    )
                    if any(rel_score(ch_blob, norm_query(kw)) is not None for kw in qspec["keywords"]):
                        extra_cks.add(ck)
                if extra_cks:
                    ck_list = list(extra_cks)
                    for i in range(0, len(ck_list), 500):
                        chunk = ck_list[i : i + 500]
                        ph = ",".join("?" for _ in chunk)
                        for r in cconn.execute(f"SELECT id FROM catalog_items WHERE canonical_key IN ({ph})", tuple(chunk)).fetchall():
                            cand_ids.add(int(r["id"]))

                items = []
                id_list = sorted(cand_ids)
                for i in range(0, len(id_list), 500):
                    chunk = id_list[i : i + 500]
                    ph = ",".join("?" for _ in chunk)
                    items.extend(
                        dict(r)
                        for r in cconn.execute(
                            f"SELECT id, canonical_key, number, title, original_title, plot, actors_json, tags_json, "
                            f"studio, series, release_date, scores_json, poster_path, extrafanart_json "
                            f"FROM catalog_items WHERE id IN ({ph}) ORDER BY updated_at DESC",
                            tuple(chunk),
                        ).fetchall()
                    )
            else:
                where_sql = []
                params: list[Any] = []
                if qspec["min_year"]:
                    where_sql.append("substr(release_date, 1, 4) >= ?")
                    params.append(str(qspec["min_year"]))
                w_clause = f"WHERE {' AND '.join(where_sql)}" if where_sql else ""
                items = [
                    dict(r)
                    for r in cconn.execute(
                        f"SELECT id, canonical_key, number, title, original_title, plot, actors_json, tags_json, "
                        f"studio, series, release_date, scores_json, poster_path, extrafanart_json "
                        f"FROM catalog_items {w_clause} ORDER BY updated_at DESC",
                        tuple(params),
                    ).fetchall()
                ]

            vtags_by_item: dict[int, tuple[list[str], bool]] = {}
            libs_by_item: dict[int, set[str]] = {}
            if items:
                id_list = [int(x["id"]) for x in items]
                for i in range(0, len(id_list), 500):
                    chunk = id_list[i : i + 500]
                    ph = ",".join("?" for _ in chunk)
                    for s in cconn.execute(
                        f"SELECT item_id, library_key, version_tags_json, has_external_sub FROM catalog_sources WHERE item_id IN ({ph})",
                        tuple(chunk),
                    ).fetchall():
                        iid = int(s["item_id"])
                        libs_by_item.setdefault(iid, set()).add(str(s["library_key"] or ""))
                        prev_tags, prev_sub = vtags_by_item.get(iid, ([], False))
                        prev_tags.extend(json.loads(s["version_tags_json"] or "[]"))
                        vtags_by_item[iid] = (prev_tags, prev_sub or bool(s["has_external_sub"]))

        # Structured filter + text/plot scoring
        private_hidden_ids = (
            self.smart_groups.get_hidden_item_ids(scope="catalog")
            if getattr(self, "smart_groups", None) is not None
            else set()
        )
        text_scored: list[tuple[float, dict[str, Any], dict[str, Any] | None]] = []
        for it in items:
            ck = it["canonical_key"]
            iid = int(it["id"])
            if iid in private_hidden_ids:
                continue
            if allowed_library_keys is not None and not (libs_by_item.get(iid, set()) & allowed_library_keys):
                continue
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
                    "url": self._pub_url(stills[0]),
                    "rrf_score": round(rrf, 4),
                })

        return {
            "ok": True,
            "query": qspec,
            "parsed_chips": qspec.get("parsed_chips", []),
            "films": films_out,
            "stills": stills_out[:limit],
            "total": len(fused),
            "strict_hits": sum(1 for score, _, _ in text_scored if score > 0 or not qspec["keywords"]),
        }

    smart_search = search_3d

    def search_recommendations(self, *, limit: int = 12, user_id: int = 1) -> dict[str, Any]:
        """Return personalized + catalog search recommendation chips for Smart Search UI (P0-9)."""
        chips: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _add(text: str, kind: str, reason: str) -> None:
            t = (text or "").strip()
            if not t or t.lower() in seen or len(chips) >= limit:
                return
            seen.add(t.lower())
            chips.append({"query": t, "kind": kind, "reason": reason})

        with self.db.user_db() as uconn:
            for r in uconn.execute(
                "SELECT q FROM search_history WHERE user_id = ? ORDER BY used_at DESC LIMIT 4",
                (user_id,),
            ).fetchall():
                _add(str(r["q"]), "history", "近期常搜")
            for r in uconn.execute(
                "SELECT name FROM plot_tags WHERE hit_count > 0 ORDER BY hit_count DESC LIMIT 4"
            ).fetchall():
                _add(str(r["name"]), "plot_tag", "高能剧情")
        with self.db.catalog_db() as cconn:
            for r in cconn.execute(
                "SELECT a.canonical_name FROM actors a JOIN item_actors ia ON ia.actor_id = a.id "
                "GROUP BY a.id ORDER BY COUNT(*) DESC LIMIT 4"
            ).fetchall():
                _add(f"{r['canonical_name']} 中字", "actor", "片库常驻演员")
        for ch in self.vision.list_visual_channels()[:4]:
            _add(str(ch.get("name") or ""), "visual_channel", "视觉氛围频道")
        for default_q in ("2024年后 未看过 中字", "4K 破解", "暖光 职场"):
            _add(default_q, "preset", "三维组合示例")
        return {"ok": True, "items": chips[:limit]}

    # ------------------------------------------------------------------
    # 2. Dual-Axis Taste Profile (Plot × Visual) & Legacy-Faithful Daily Picks
    # ------------------------------------------------------------------

    DAILY_PRESETS: dict[str, dict[str, int]] = {
        "taste": {"taste": 5, "similar": 3, "series": 2, "studio": 1, "explore": 1},
        "balanced": {"taste": 4, "similar": 2, "series": 2, "studio": 1, "fresh": 1, "explore": 2},
        "explore": {"taste": 2, "similar": 1, "fresh": 2, "top": 2, "explore": 5},
    }

    @classmethod
    def compute_daily_quotas(
        cls,
        limit: int,
        preset: str = "balanced",
        explore_ratio: float | None = None,
    ) -> dict[str, int]:
        """Inherited legacy largest-remainder quota allocator honoring user `explore_ratio` (0.0–0.5)."""
        weights = dict(cls.DAILY_PRESETS.get(preset, cls.DAILY_PRESETS["balanced"]))
        if explore_ratio is not None:
            ratio = max(0.0, min(0.5, float(explore_ratio)))
            ex = max(0, min(limit, int(round(limit * ratio))))
            base = {k: v for k, v in weights.items() if k != "explore" and v > 0}
            tot = sum(base.values()) or 1
            rest = limit - ex
            raw = {k: (rest * v / tot) for k, v in base.items()}
            out: dict[str, int] = {k: int(v) for k, v in raw.items()}
            out["explore"] = ex
            gap = limit - sum(out.values())
            for k, _v in sorted(raw.items(), key=lambda kv: -(kv[1] - int(kv[1])))[: max(0, gap)]:
                out[k] = out.get(k, 0) + 1
            return {k: v for k, v in out.items() if v > 0}
        tot = sum(w for w in weights.values() if w > 0) or 1
        raw = {k: (limit * w / tot) for k, w in weights.items() if w > 0}
        out = {k: int(v) for k, v in raw.items()}
        gap = limit - sum(out.values())
        for k, _v in sorted(raw.items(), key=lambda kv: -(kv[1] - int(kv[1])))[: max(0, gap)]:
            out[k] = out.get(k, 0) + 1
        return {k: v for k, v in out.items() if v > 0}

    def invalidate_daily_recommendations_cache(self, user_id: int | None = None) -> None:
        self._daily_cache.clear(None if user_id is None else lambda key: key[0] == user_id)

    def build_daily_recommendations(
        self,
        *,
        limit: int = 12,
        preset: str = "balanced",
        explore_ratio: float | None = None,
        date_iso: str = "",
        user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        day = date_iso or dt.date.today().isoformat()
        libs = None if allowed_library_keys is None else tuple(sorted(allowed_library_keys))
        key = (user_id, day, preset, round(explore_ratio, 3) if explore_ratio is not None else None, libs)
        # Limit affects the quota allocation, not just the final slice.
        version = (limit, self.db.version(
            "favorites", "history", "user_ratings", "tombstone_ledger", "media_plot_tags",
            "catalog_items", "catalog_sources", "smart_groups", "group_members",
        ))
        return self._daily_cache.get_or_create(
            key, lambda: self._compute_daily_recommendations(
                limit=limit, preset=preset, explore_ratio=explore_ratio, date_iso=day,
                user_id=user_id, allowed_library_keys=allowed_library_keys,
            ), version=version,
        )

    def _compute_daily_recommendations(
        self,
        *,
        limit: int = 12,
        preset: str = "balanced",
        explore_ratio: float | None = None,
        date_iso: str = "",
        user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Inherited legacy logic.py:4316 daily recommender fused with AVera dual-axis taste (Plot × Visual)."""
        if allowed_library_keys is not None and len(allowed_library_keys) == 0:
            return []
        day = date_iso or dt.date.today().isoformat()
        with self.db.user_db() as uconn:
            favs = {r["canonical_key"] for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (user_id,)).fetchall()}
            hist_rows = uconn.execute("SELECT canonical_key, position, duration, finished, plays, played_at FROM history WHERE user_id = ?", (user_id,)).fetchall()
            ratings = {r["canonical_key"]: int(r["score"]) for r in uconn.execute("SELECT canonical_key, score FROM user_ratings WHERE user_id = ?", (user_id,)).fetchall()}
            tombstones = {r["canonical_key"] for r in uconn.execute("SELECT canonical_key FROM tombstone_ledger WHERE user_id = ?", (user_id,)).fetchall()}
            pal_map = {r["canonical_key"]: r["dominant"] for r in uconn.execute("SELECT canonical_key, dominant FROM media_palettes").fetchall()}

        seen = {r["canonical_key"] for r in hist_rows}
        disliked = {ck for ck, sc in ratings.items() if sc <= 2} | tombstones
        exclude = seen | disliked

        as_of = dt.date.fromisoformat(day)
        ck_weight: Counter[str] = Counter()
        for ck in favs:
            ck_weight[ck] += 3.0
        for h in hist_rows:
            ck_weight[h["canonical_key"]] += watch_weight(h, as_of)
        for ck, sc in ratings.items():
            if sc >= 4:
                ck_weight[ck] += float(sc)

        with self.db.catalog_db() as cconn:
            allowed_item_ids: set[int] | None = None
            if allowed_library_keys is not None:
                lkeys = sorted(allowed_library_keys)
                ph = ",".join("?" * len(lkeys))
                allowed_item_ids = {
                    int(r["item_id"])
                    for r in cconn.execute(
                        f"SELECT DISTINCT item_id FROM catalog_sources WHERE library_key IN ({ph})",
                        tuple(lkeys),
                    ).fetchall()
                }
                if not allowed_item_ids:
                    return []
            home_hidden_ids = (
                self.smart_groups.get_hidden_item_ids(scope="home")
                if getattr(self, "smart_groups", None) is not None
                else set()
            )
            all_rows = [
                dict(r)
                for r in cconn.execute(
                    "SELECT id, canonical_key, number, title, content_type, actors_json, tags_json, studio, series, "
                    "release_date, scores_json, (fanart_path != '' OR trim(extrafanart_json) NOT IN ('','[]','null')) "
                    "AS banner_ok, created_at FROM catalog_items ORDER BY id DESC"
                )
                if (allowed_item_ids is None or int(r["id"]) in allowed_item_ids)
                and int(r["id"]) not in home_hidden_ids
                and str(r["content_type"] or "").strip().lower() != "clip"
            ]

        # Only tags present in positive evidence can affect a candidate's score.
        plot_map: dict[str, list[str]] = {}
        positives = [r["canonical_key"] for r in all_rows if ck_weight.get(r["canonical_key"], 0) > 0]
        if positives:
            with self.db.user_db() as uconn:
                for ck, tag in uconn.execute(
                    "SELECT canonical_key, tag_name FROM media_plot_tags WHERE tag_name IN ("
                    "SELECT tag_name FROM media_plot_tags WHERE canonical_key IN (SELECT value FROM json_each(?)))",
                    (json.dumps(positives),),
                ):
                    plot_map.setdefault(ck, []).append(tag)

        actor_w: Counter[str] = Counter()
        tag_w: Counter[str] = Counter()
        studio_w: Counter[str] = Counter()
        series_w: Counter[str] = Counter()
        mood_w: Counter[str] = Counter()
        plot_w: Counter[str] = Counter()
        known_actors: set[str] = set()
        era_w: Counter[str] = Counter()
        prefix_w: Counter[str] = Counter()
        actor_views: Counter[str] = Counter()
        actor_ratings: dict[str, tuple[int, str, str]] = {}

        candidates: list[dict[str, Any]] = []
        for r in all_rows:
            ck = r["canonical_key"]
            w = ck_weight.get(ck, 0.0)
            if ck in exclude and w <= 0:
                continue
            actors = json.loads(r.pop("actors_json") or "[]")
            tags = json.loads(r.pop("tags_json") or "[]")
            mood = classify_palette_mood(pal_map[ck]) if ck in pal_map else ""
            ptags = plot_map.get(ck, [])
            era, prefix = era_and_prefix(r["release_date"], r["number"])
            if ck in seen:
                actor_views.update(set(actors))
            if ratings.get(ck, 0) >= 4:
                for a in actors:
                    evidence = (ratings[ck], r["title"] or r["number"] or ck, ck)
                    actor_ratings[a] = max(actor_ratings.get(a, evidence), evidence)
            if w:
                if era:
                    era_w[era] += w
                if prefix:
                    prefix_w[prefix] += w
                for a in actors:
                    actor_w[a] += w
                    known_actors.add(a)
                for t in tags:
                    tag_w[t] += w
                if r["studio"]:
                    studio_w[r["studio"]] += w
                if r["series"]:
                    series_w[r["series"]] += w
                if mood:
                    mood_w[mood] += w
                for pt in ptags:
                    plot_w[pt] += w

            if ck in exclude:
                continue
            scores = json.loads(r.pop("scores_json") or "{}")
            rating_val = 0.0
            for v in scores.values():
                try:
                    rating_val = max(rating_val, float(v))
                except (TypeError, ValueError):
                    pass
            r.update({
                "actors": actors,
                "tags": tags,
                "era": era,
                "prefix": prefix,
                "ptags": ptags,
                "mood": mood,
                "rating_val": rating_val,
                "banner_ok": bool(r["banner_ok"]),
            })
            candidates.append(r)

        if not candidates:
            return []

        def _det_shuffle(pool: list[dict[str, Any]], salt: str) -> list[dict[str, Any]]:
            seed_int = int(hashlib.sha256(f"{day}:{user_id}:{preset}:{salt}".encode("utf-8")).hexdigest()[:12], 16)
            out_list = list(pool)
            random.Random(seed_int).shuffle(out_list)
            return out_list

        def _taste_score(item: dict[str, Any]) -> float:
            s = sum(actor_w.get(a, 0.0) * 2.0 for a in item["actors"])
            s += sum(tag_w.get(t, 0.0) for t in item["tags"])
            s += sum(plot_w.get(pt, 0.0) * 1.5 for pt in item["ptags"])
            if item["mood"]:
                s += mood_w.get(item["mood"], 0.0) * 0.8
            s += era_w[item["era"]] * 0.3 + prefix_w[item["prefix"]] * 0.6
            s += item["rating_val"] * 0.5
            return s

        quotas = self.compute_daily_quotas(limit, preset=preset, explore_ratio=explore_ratio)
        picked: list[dict[str, Any]] = []
        picked_cks: set[str] = set()

        actor_hits: Counter[str] = Counter()
        series_hits: Counter[str] = Counter()
        prefix_hits: Counter[str] = Counter()

        def fresh_reason(item: dict[str, Any]) -> str:
            try:
                days = max(0, (as_of - dt.date.fromisoformat(item["created_at"][:10])).days)
                label = f"新入库 {days} 天" if days <= 30 else f"入库 {days} 天"
            except ValueError:
                label = "尚未看过"
            return f"{label} · {item['rating_val']:g} 分" if item["rating_val"] else label

        def taste_reason(item: dict[str, Any]) -> str:
            for actor in item["actors"]:
                if actor in actor_ratings:
                    stars, title, source = actor_ratings[actor]
                    if source != item["canonical_key"]:
                        return f"你给《{title}》打了 {stars} 星 · 同演员"
            for actor in item["actors"]:
                if actor_views[actor]:
                    return f"你看过 {actor} 的 {actor_views[actor]} 部"
            for tag in item["tags"]:
                if tag_w[tag] > 0:
                    return f"偏好题材 · {tag}"
            if prefix_w[item["prefix"]] > 0:
                return f"同番号前缀 · {item['prefix']}"
            if era_w[item["era"]] > 0:
                return f"偏好年代 · {item['era']}"
            return fresh_reason(item)

        def _take(pool: list[dict[str, Any]], reason: str, text_fn: Callable[[dict[str, Any]], str],
                  n: int, *, diversify: bool = True) -> int:
            got = 0
            for item in pool:
                if got >= n or len(picked) >= limit:
                    break
                ck = item["canonical_key"]
                if ck in picked_cks:
                    continue
                series, prefix = item["series"], item["prefix"]
                if diversify and (
                    (series and series_hits[series] >= 1) or (prefix and prefix_hits[prefix] >= 2)
                    or any(actor_hits[a] >= 2 for a in item["actors"])
                ):
                    continue
                actor_hits.update(set(item["actors"]))
                series_hits[series] += 1
                prefix_hits[prefix] += 1
                picked_cks.add(ck)
                picked.append({
                    "id": int(item["id"]),
                    "canonical_key": ck,
                    "number": item["number"],
                    "title": item["title"],
                    "actors": item["actors"][:3],
                    "tags": item["tags"][:5],
                    "release_date": item["release_date"],
                    "mood": item["mood"] or "rose",
                    "banner_ok": item["banner_ok"],
                    "reason": reason,
                    "reason_text": text_fn(item),
                })
                got += 1
            return got

        taste_pool = sorted(_det_shuffle(candidates, "taste"), key=lambda x: -_taste_score(x))
        if quotas.get("taste", 0):
            _take(
                taste_pool,
                "taste",
                taste_reason,
                quotas["taste"],
            )
        if quotas.get("similar", 0):
            top_tags = {t for t, w in tag_w.most_common(6) if w > 0}
            sim_pool = [x for x in taste_pool if set(x["tags"]) & top_tags] or taste_pool
            _take(sim_pool, "similar", taste_reason, quotas["similar"])
        if quotas.get("series", 0):
            top_ser = {s for s, w in series_w.most_common(4) if w > 0}
            ser_pool = _det_shuffle([x for x in candidates if x["series"] in top_ser], "series")
            _take(ser_pool, "series", lambda x: f"《{x['series']}》同一系列", quotas["series"])
        if quotas.get("studio", 0):
            top_st = {s for s, w in studio_w.most_common(3) if w > 0}
            st_pool = _det_shuffle([x for x in candidates if x["studio"] in top_st], "studio")
            _take(st_pool, "studio", lambda x: f"同片商 · {x['studio']}", quotas["studio"])
        if quotas.get("fresh", 0):
            fresh_pool = sorted(candidates, key=lambda x: x["created_at"], reverse=True)[: max(30, limit * 3)]
            _take(_det_shuffle(fresh_pool, "fresh"), "fresh", fresh_reason, quotas["fresh"])
        if quotas.get("top", 0):
            top_pool = sorted([x for x in candidates if x["rating_val"] > 0], key=lambda x: -x["rating_val"])
            _take(_det_shuffle(top_pool[: max(30, limit * 3)], "top"), "top", lambda x: f"库内高分 {x['rating_val']:.1f} · 你还没看", quotas["top"])
        if quotas.get("explore", 0):
            strangers = [x for x in candidates if not (set(x["actors"]) & known_actors)]
            exp_pool = _det_shuffle(strangers or candidates, "explore")
            _take(
                exp_pool,
                "explore",
                fresh_reason,
                quotas["explore"],
            )

        if len(picked) < limit:
            fallback = _det_shuffle(candidates, "fallback")
            _take(fallback, "explore", fresh_reason, limit - len(picked))
            # Preserve the requested shelf size for catalogs with too few distinct credits.
            if len(picked) < limit:
                _take(fallback, "explore", fresh_reason, limit - len(picked), diversify=False)

        return picked

    def build_taste_profile(
        self,
        *,
        user_id: int = 1,
        preset: str = "balanced",
        explore_ratio: float | None = None,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            favs = {r["canonical_key"] for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (user_id,)).fetchall()}
            hist = uconn.execute("SELECT canonical_key, position, duration, finished, plays, played_at FROM history WHERE user_id = ?", (user_id,)).fetchall()
            ratings = {r["canonical_key"]: int(r["score"]) for r in uconn.execute("SELECT canonical_key, score FROM user_ratings WHERE user_id = ?", (user_id,)).fetchall()}
            pal_map = {r["canonical_key"]: r["dominant"] for r in uconn.execute("SELECT canonical_key, dominant FROM media_palettes").fetchall()}
            plot_tags = uconn.execute(
                "SELECT mpt.canonical_key, pt.name FROM media_plot_tags mpt JOIN plot_tags pt ON pt.name = mpt.tag_name"
            ).fetchall()

        weights: Counter[str] = Counter()
        for ck in favs:
            weights[ck] += 3.0
        for h in hist:
            weights[h["canonical_key"]] += watch_weight(h, dt.date.today())
        for ck, sc in ratings.items():
            if sc >= 4:
                weights[ck] += float(sc)

        actor_scores: Counter[str] = Counter()
        tag_scores: Counter[str] = Counter()
        mood_scores: Counter[str] = Counter()
        plot_axis: Counter[str] = Counter()

        with self.db.catalog_db() as cconn:
            all_items = cconn.execute(
                "SELECT canonical_key, number, title, actors_json, tags_json, scores_json FROM catalog_items"
            ).fetchall()

        for r in all_items:
            ck = r["canonical_key"]
            w = weights.get(ck, 0.25)
            for a in json.loads(r["actors_json"] or "[]"):
                actor_scores[a] += w
            for t in json.loads(r["tags_json"] or "[]"):
                tag_scores[t] += w
            if ck in pal_map:
                mood_scores[classify_palette_mood(pal_map[ck])] += w

        for pt in plot_tags:
            plot_axis[pt["name"]] += weights.get(pt["canonical_key"], 1.0)

        daily_films = self.build_daily_recommendations(
            limit=12, preset=preset, explore_ratio=explore_ratio, user_id=user_id, allowed_library_keys=allowed_library_keys
        )

        return {
            "ok": True,
            "preset": preset,
            "explore_ratio": explore_ratio,
            "plot_axis": {
                "top_tropes": [{"name": k, "weight": round(v, 1)} for k, v in plot_axis.most_common(8)],
                "top_tags": [{"name": k, "weight": round(v, 1)} for k, v in tag_scores.most_common(10)],
            },
            "visual_axis": {
                "top_moods": [{"mood": k, "weight": round(v, 1)} for k, v in mood_scores.most_common(5)],
                "top_actors": [{"name": k, "weight": round(v, 1)} for k, v in actor_scores.most_common(8)],
            },
            "daily_picks": {
                "date": dt.date.today().isoformat(),
                "films": daily_films,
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

    def update_smart_collection(
        self, collection_id: int, *, user_id: int, name: str | None = None, rules: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.db.user_db() as conn:
            row = conn.execute(
                "UPDATE smart_collections SET name=COALESCE(?,name), rules_json=COALESCE(?,rules_json), updated_at=? "
                "WHERE id=? AND user_id=? RETURNING name, rules_json",
                (name.strip() if name is not None else None, json.dumps(rules, ensure_ascii=False) if rules is not None else None,
                 utc_now_iso(), collection_id, user_id),
            ).fetchone()
        if not row:
            raise FileNotFoundError("智能片单不存在")
        return {"ok": True, "id": collection_id, "name": row["name"], "rules": json.loads(row["rules_json"])}

    def delete_smart_collection(self, collection_id: int, *, user_id: int) -> dict[str, Any]:
        with self.db.user_db() as conn:
            removed = conn.execute("DELETE FROM smart_collections WHERE id=? AND user_id=?", (collection_id, user_id)).rowcount
        if not removed:
            raise FileNotFoundError("智能片单不存在")
        return {"ok": True, "removed": removed}

    def smart_collection_items(
        self, collection_id: int, *, user_id: int, sign_fn: Callable[[int], dict[str, Any]],
        allowed_library_keys: set[str] | None, private_hidden_ids: set[int],
    ) -> dict[str, Any]:
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT rules_json FROM smart_collections WHERE id=? AND user_id=?", (collection_id, user_id),
            ).fetchone()
        if not row:
            raise FileNotFoundError("智能片单不存在")
        items = self.evaluate_smart_collection(
            json.loads(row[0]), user_id=user_id, sign_fn=sign_fn,
            allowed_library_keys=allowed_library_keys, private_hidden_ids=private_hidden_ids,
        )
        return {"ok": True, "items": items, "total": len(items), "match_count": len(items), "matched_count": len(items)}

    def list_smart_collections(
        self, *, user_id: int = 1, allowed_library_keys: set[str] | None = None, private_hidden_ids: set[int] | None = None,
    ) -> list[dict[str, Any]]:
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT * FROM smart_collections WHERE user_id = ? ORDER BY id DESC",
                (user_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["rules"] = json.loads(d.pop("rules_json", "{}") or "{}")
            d["match_count"] = d["matched_count"] = len(self.evaluate_smart_collection(
                d["rules"], user_id=user_id, allowed_library_keys=allowed_library_keys, private_hidden_ids=private_hidden_ids,
            ))
            out.append(d)
        return out

    def evaluate_smart_collection(
        self, rules: dict[str, Any], *, user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None, private_hidden_ids: set[int] | None = None,
    ) -> list[dict[str, Any]]:
        if allowed_library_keys is not None and not allowed_library_keys:
            return []
        if private_hidden_ids is None and getattr(self, "smart_groups", None):
            private_hidden_ids = self.smart_groups.get_hidden_item_ids(scope="catalog")
        min_rating = float(rules.get("min_rating") or 0)
        types = content_type_filter(str(rules.get("content_type") or ""))
        min_score = float(rules.get("min_score") or 0)
        actor = str(rules.get("actor") or "").strip()
        tag = str(rules.get("tag") or "").strip()
        req_marks = rules.get("marks") or []
        if isinstance(req_marks, str):
            req_marks = [m.strip() for m in req_marks.split(",") if m.strip()]
        mood_want = str(rules.get("mood") or "").strip()
        unwatched = bool(rules.get("unwatched", False))
        min_year = int(rules.get("min_year") or 0)

        with self.db.user_db() as uconn:
            ratings = dict(uconn.execute(
                "SELECT canonical_key, score FROM user_ratings WHERE user_id = ?", (user_id,),
            )) if min_rating else {}
            watched = {r["canonical_key"] for r in uconn.execute("SELECT canonical_key FROM history WHERE user_id = ?", (user_id,)).fetchall()}
            pal_map = {r["canonical_key"]: r["dominant"] for r in uconn.execute("SELECT canonical_key, dominant FROM media_palettes").fetchall()}

        with self.db.catalog_db() as cconn:
            items = cconn.execute(
                "SELECT id, canonical_key, number, title, actors_json, tags_json, release_date, scores_json, "
                "content_type, poster_path FROM catalog_items ORDER BY updated_at DESC"
            ).fetchall()
            vmap: dict[int, tuple[list[str], bool]] = {}
            for s in cconn.execute("SELECT item_id, library_key, version_tags_json, has_external_sub FROM catalog_sources"):
                if allowed_library_keys is not None and s["library_key"] not in allowed_library_keys:
                    continue
                iid = int(s["item_id"])
                pt, ps = vmap.get(iid, ([], False))
                pt.extend(json.loads(s["version_tags_json"] or "[]"))
                vmap[iid] = (pt, ps or bool(s["has_external_sub"]))

        matched = []
        for r in items:
            ck = r["canonical_key"]
            iid = int(r["id"])
            if (private_hidden_ids and iid in private_hidden_ids) or (allowed_library_keys is not None and iid not in vmap):
                continue
            if min_rating and ratings.get(ck, 0) < min_rating:
                continue
            if types and catalog_content_type(r["content_type"]) not in types:
                continue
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
            top_sc = 0.0
            for score in scores.values():
                try:
                    top_sc = max(top_sc, float(score))
                except (ValueError, TypeError):
                    continue
            if min_score > 0 and top_sc < min_score:
                continue
            vt, hs = vmap.get(int(r["id"]), ([], False))
            marks = compute_marks(vt, has_external_sub=hs)
            if any(m not in marks for m in req_marks):
                continue
            if mood_want and classify_palette_mood(pal_map.get(ck, "")) != mood_want:
                continue
            matched.append({
                "id": iid,
                "poster": sign_fn(iid).get("thumb_md", "") if sign_fn and r["poster_path"] else "",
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
        user_id: int = 1,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            owner = uconn.execute("SELECT user_id FROM moment_playlists WHERE id = ?", (playlist_id,)).fetchone()
            if not owner or int(owner["user_id"]) != user_id:
                raise PermissionError("Moment playlist does not belong to the current user")
            cur = uconn.execute(
                "INSERT INTO moment_playlist_items(playlist_id, canonical_key, label, start_ms, end_ms, quote_text, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (playlist_id, canonical_key, label, int(start_ms), int(end_ms), quote_text, now),
            )
            mid = int(cur.lastrowid)
        return {"ok": True, "id": mid, "playlist_id": playlist_id, "canonical_key": canonical_key}

    def update_moment_playlist(
        self, playlist_id: int, *, user_id: int, name: str | None = None, description: str | None = None,
    ) -> dict[str, Any]:
        with self.db.user_db() as conn:
            row = conn.execute(
                "UPDATE moment_playlists SET name=COALESCE(?,name), description=COALESCE(?,description), updated_at=? "
                "WHERE id=? AND user_id=? RETURNING name, description",
                (name.strip() if name is not None else None, description.strip() if description is not None else None,
                 utc_now_iso(), playlist_id, user_id),
            ).fetchone()
        if not row:
            raise FileNotFoundError("片段合辑不存在")
        return {"ok": True, "id": playlist_id, **dict(row)}

    def delete_moment_playlist(self, playlist_id: int, *, user_id: int) -> dict[str, Any]:
        with self.db.user_db() as conn:
            removed = conn.execute("DELETE FROM moment_playlists WHERE id=? AND user_id=?", (playlist_id, user_id)).rowcount
        if not removed:
            raise FileNotFoundError("片段合辑不存在")
        return {"ok": True, "removed": removed}

    def remove_moment_playlist_item(self, playlist_id: int, item_id: int, *, user_id: int) -> dict[str, Any]:
        with self.db.user_db() as conn:
            removed = conn.execute(
                "DELETE FROM moment_playlist_items WHERE id=? AND playlist_id=? "
                "AND EXISTS (SELECT 1 FROM moment_playlists WHERE id=? AND user_id=?)",
                (item_id, playlist_id, playlist_id, user_id),
            ).rowcount
        if not removed:
            raise FileNotFoundError("片段不存在")
        return {"ok": True, "removed": removed}

    def list_moment_playlists(
        self, *, user_id: int = 1, sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None, private_hidden_ids: set[int] | None = None,
    ) -> list[dict[str, Any]]:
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
        keys = list({item["canonical_key"] for pl in pls for item in pl["items"]})
        films: dict[str, dict[str, Any]] = {}
        with self.db.catalog_db() as conn:
            for i in range(0, len(keys), 500):
                batch = keys[i:i + 500]
                ph = ",".join("?" * len(batch))
                sql = f"SELECT id, canonical_key, number, title, poster_path FROM catalog_items WHERE canonical_key IN ({ph})"
                if allowed_library_keys is not None:
                    sql += " AND id IN (SELECT item_id FROM catalog_sources WHERE library_key IN (SELECT value FROM json_each(?)))"
                    batch.append(json.dumps(sorted(allowed_library_keys)))
                for iid, ck, number, title, poster in conn.execute(sql, batch):
                    if private_hidden_ids and iid in private_hidden_ids:
                        continue
                    films[ck] = {
                        "item_id": iid, "number": number, "title": title,
                        "poster": sign_fn(iid).get("thumb_md", "") if sign_fn and poster else "",
                    }
        for pl in pls:
            visible = []
            for item in pl["items"]:
                film = films.get(item["canonical_key"])
                if not film and (allowed_library_keys is not None or private_hidden_ids):
                    continue
                item.update(film or {"item_id": 0, "number": "", "title": "", "poster": ""})
                visible.append(item)
            pl["items"] = visible
        return pls

    # ------------------------------------------------------------------
    # 4. Multi-Source Actor Radar with Multi-Factor Compilation Denoising
    # ------------------------------------------------------------------

    def _manifest(self):
        config = self.mirrors.get_pools() if getattr(self, "mirrors", None) else {}
        mf = _radar_defaults()
        for sid in ("javdb", "javbus"):
            bases = config.get("pools", {}).get(sid) or mf[sid + "_mirrors"]
            active = config.get("active", {}).get(sid)
            mf[sid + "_mirrors"] = list(dict.fromkeys(b for b in (active, *bases) if b))
        return mf

    def _http_fetch(self, url, headers=None, timeout=12):
        hdrs = {"User-Agent": _UA, "Accept-Language": "ja,zh-CN;q=0.9,en;q=0.8", **(headers or {})}
        try:
            status, _, data = public_fetch(self.proxy_router, url, timeout=timeout, headers=hdrs)
            return status, data.decode("utf-8", errors="replace")
        except (OSError, ValueError, httpx.HTTPError):
            return 0, ""

    def _actor_source_hints(self, aid, name):
        with self.db.catalog_db() as conn:
            actor = conn.execute("SELECT external_ids_json FROM actors WHERE id=?", (aid,)).fetchone()
        ids = json.loads(actor[0] or "{}") if actor else {}
        if not isinstance(ids, dict):
            ids = {}
        with self.db.user_db() as conn:
            for key, val in conn.execute(
                "SELECT coalesce(provider,source),coalesce(ext_id,source_id) FROM actor_source_ids "
                "WHERE actor_id=? OR actor_key IN (?,?) ORDER BY actor_id IS NOT NULL", (aid, str(aid), name)):
                ids[key] = val
        hints = {}
        for key in ("javdb", "javbus"):
            val = str(ids.get(key) or ids.get(key + "_id") or "").strip().strip("/").split("/")[-1]
            if re.fullmatch("[A-Za-z0-9]+", val) and val.lower() not in _JAVDB_RESERVED:
                hints[key + "_id"] = val
        url = str(ids.get("avbase_url") or ids.get("avbase") or "")
        if url.startswith("https://www.avbase.net/talents/"):
            hints["avbase_url"] = url
        return hints

    def _save_provider_id(self, aid, provider, ext_id):
        if aid:
            with self.db.user_db() as conn:
                conn.execute("INSERT INTO actor_source_ids(actor_id,provider,ext_id,updated_at) VALUES(?,?,?,?) "
                             "ON CONFLICT(actor_id,provider) DO UPDATE SET ext_id=excluded.ext_id,updated_at=excluded.updated_at",
                             (aid, provider, ext_id, utc_now_iso()))

    def _provider_ok(self, provider: str) -> bool:
        try:
            with self.db.user_db() as conn:
                r = conn.execute("SELECT cooldown_until FROM radar_provider_health WHERE provider=?", (provider,)).fetchone()
                if r and float(r["cooldown_until"] or 0) > time.time():
                    return False
        except Exception:
            pass
        return True


    def _provider_mark(self, provider: str, ok: bool, err: str = "") -> None:
        now = time.time()
        iso = utc_now_iso()
        try:
            with self.db.user_db() as conn:
                r = conn.execute("SELECT fail_count FROM radar_provider_health WHERE provider=?", (provider,)).fetchone()
                fails = int(r["fail_count"] or 0) if r else 0
                if ok:
                    conn.execute(
                        "INSERT INTO radar_provider_health(provider, fail_count, cooldown_until, last_error, updated_at) "
                        "VALUES(?, 0, 0, '', ?) "
                        "ON CONFLICT(provider) DO UPDATE SET fail_count=0, cooldown_until=0, last_error='', updated_at=excluded.updated_at",
                        (provider, iso),
                    )
                else:
                    fails += 1
                    cooldown = 0.0
                    if fails >= 2:
                        # 15m -> 1h -> 4h
                        step = min(fails - 2, 2)
                        cooldown = now + (900, 3600, 14400)[step]
                    conn.execute(
                        "INSERT INTO radar_provider_health(provider, fail_count, cooldown_until, last_error, updated_at) "
                        "VALUES(?, ?, ?, ?, ?) "
                        "ON CONFLICT(provider) DO UPDATE SET fail_count=excluded.fail_count, cooldown_until=excluded.cooldown_until, "
                        "last_error=excluded.last_error, updated_at=excluded.updated_at",
                        (provider, fails, cooldown, err[:160], iso),
                    )
                conn.commit()
        except Exception:
            pass


    def _fetch_avbase_actor(self, actor_id: int, actor_name: str, local_nums: set[str], hints: dict[str, str], max_pages: int = 10) -> tuple[list[dict], str]:
        """首选源：avbase.net 演员页 __NEXT_DATA__ 结构化 JSON（支持增量 1 页与全量多页）。"""
        if not self._provider_ok("avbase"):
            return [], "AVBase 处于失败冷却期"
        mf = self._manifest()
        base = str(mf.get("avbase_base") or "https://www.avbase.net").rstrip("/")
        urls = []
        if hints.get("avbase_url"):
            urls.append(hints["avbase_url"].split("?")[0].rstrip("/"))
        by_name = f"{base}/talents/{urllib.parse.quote(actor_name)}"
        if by_name not in urls:
            urls.append(by_name)

        last_err = ""
        max_pages = max(1, min(int(max_pages), 10))
        for base_u in urls:
            items: list[dict] = []
            seen: set[str] = set()
            total_reported = 0
            interrupted = False
            for page in range(1, max_pages + 1):
                u = base_u if page == 1 else f"{base_u}?page={page}"
                if page > 1:
                    est_pages = min(max_pages, max(page, (total_reported + 29) // 30)) if total_reported > 0 else max_pages
                    self._SYNC_STATE["last_message"] = f"正在深度扫描「{actor_name}」完整履历（第 {page}/{est_pages} 页）…"
                code, html = self._http_fetch(u, timeout=15)
                if code != 200 or not html:
                    interrupted = True
                    if page == 1:
                        last_err = f"AVBase 请求失败(HTTP {code or '超时'})"
                    break
                m_next = re.search(r'<script[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
                if not m_next:
                    interrupted = True
                    if page == 1:
                        last_err = "AVBase 页面结构变化（无 __NEXT_DATA__）"
                    break
                try:
                    nd = json.loads(m_next.group(1))
                    pp = (nd.get("props") or {}).get("pageProps") or {}
                    works = pp.get("works") or []
                    if page == 1:
                        total_reported = int(pp.get("total") or 0)
                except Exception as exc:
                    interrupted = True
                    if page == 1:
                        last_err = f"AVBase JSON 解析失败({str(exc)[:60]})"
                    break
                if not works:
                    break
                page_new = 0
                for w in works:
                    if not isinstance(w, dict):
                        continue
                    num = _norm_number(w.get("work_id") or "")
                    if not num or num in seen:
                        continue
                    seen.add(num)
                    page_new += 1
                    prods = [p for p in (w.get("products") or []) if isinstance(p, dict)]
                    p0 = {**w, **(prods[0] if prods else {})}
                    rdate = _parse_js_date(w.get("min_date") or p0.get("date") or "")
                    title = str(w.get("title") or p0.get("title") or "").strip()
                    cover = str(p0.get("image_url") or p0.get("thumbnail_url") or "").strip()
                    stills: list[str] = []
                    for s in (p0.get("sample_image_urls") or [])[:8]:
                        if isinstance(s, dict):
                            su = str(s.get("l") or s.get("s") or "").strip()
                            if su:
                                stills.append(su)
                        elif isinstance(s, str) and s:
                            stills.append(s)
                    runtime = 0
                    iteminfo = p0.get("iteminfo") or p0
                    if isinstance(iteminfo, dict) and iteminfo.get("volume"):
                        m_vol = re.search(r"\d+", str(iteminfo.get("volume")))
                        if m_vol:
                            runtime = int(m_vol.group(0))
                    tags = [str(g.get("name") or "") for g in (p0.get("genres") or []) if isinstance(g, dict) and g.get("name")]
                    casts = p0.get("casts") or []
                    cast_cnt = len(casts) if isinstance(casts, list) and len(casts) > 0 else 1
                    items.append({
                        "number": num, "title": title, "release_date": rdate,
                        "cover": cover, "stills": stills, "runtime": runtime,
                        "tags": tags, "cast_count": cast_cnt, "source": "avbase",
                    })
                # 本页全部重复或已达官网标注总数，提前结束分页
                if page_new == 0 or (total_reported > 0 and len(seen) >= total_reported):
                    break
            if items:
                self._provider_mark("avbase", True)
                return items, "后续页面读取失败，请稍后重试补齐" if interrupted else ""
            if not last_err:
                last_err = "AVBase 未收录该演员作品"
        err_msg = last_err or "AVBase 不可达"
        self._provider_mark("avbase", False, err_msg)
        return [], err_msg


    def _fetch_javdb_actor(self, actor_id: int, actor_name: str, local_nums: set[str], hints: dict[str, str], max_pages: int = 4) -> tuple[list[dict], str]:
        if not self._provider_ok("javdb"):
            return [], "JavDB 处于失败冷却期"
        mf = self._manifest()
        mirrors = mf.get("javdb_mirrors") or ["https://javdb.com"]
        ext_id = hints.get("javdb_id", "")
        last_err = ""
        if ext_id.lower() in _JAVDB_RESERVED:
            ext_id = ""

        for base in mirrors:
            base = base.rstrip("/")
            if not ext_id:
                code, html = self._http_fetch(f"{base}/search?q={urllib.parse.quote(actor_name)}&f=actor")
                if code != 200 or not html:
                    last_err = f"JavDB 搜索失败(HTTP {code or '超时'})"
                    continue
                if "登入 | JavDB" in html or 'action="/users/sign_in"' in html:
                    last_err = "JavDB 搜索触发登录限制（但已关联 ID 的演员可直连）"
                    continue
                # 仅从演员搜索结果卡片提取，跳过导航栏 /actors/censored 等保留路径
                found_id = ""
                for cand in re.findall(r'href="/actors/([A-Za-z0-9]+)"', html):
                    if cand.lower() not in _JAVDB_RESERVED:
                        found_id = cand
                        break
                if found_id:
                    ext_id = found_id
                    self._save_provider_id(actor_id, "javdb", ext_id)
                else:
                    last_err = "JavDB 未检索到该演员"
            if not ext_id:
                continue
            # 注意：不能带 ?t=d 参数，JavDB 对带筛选参数的演员页会强制重定向到 /login；支持多页抓取
            items: list[dict] = []
            seen_jdb: set[str] = set()
            interrupted = False
            for page in range(1, max(1, min(int(max_pages), 4)) + 1):
                pu = f"{base}/actors/{ext_id}" if page == 1 else f"{base}/actors/{ext_id}?page={page}"
                code, html = self._http_fetch(pu)
                if code != 200 or not html:
                    interrupted = True
                    if page == 1:
                        last_err = f"JavDB 演员页异常(HTTP {code or '超时'})"
                    break
                if "登入 | JavDB" in html or "movie-list" not in html:
                    interrupted = True
                    if page == 1:
                        last_err = "JavDB 演员页触发登录限制或无作品列表"
                    break
                blocks = re.split(r'<div class="item">', html)[1:45]
                if not blocks:
                    break
                page_new = 0
                for blk in blocks:
                    m_num = re.search(r'<strong>([^<]+)</strong>', blk)
                    if not m_num:
                        continue
                    num = _norm_number(m_num.group(1))
                    if not num or num in seen_jdb:
                        continue
                    seen_jdb.add(num)
                    page_new += 1
                    m_title = re.search(r'title="([^"]+)"', blk)
                    title = (m_title.group(1) if m_title else "").strip()
                    m_date = re.search(r'(\d{4}-\d{2}-\d{2})', blk)
                    rdate = m_date.group(1) if m_date else ""
                    m_img = re.search(r'<img[^>]+src="([^"]+)"', blk)
                    cover = urllib.parse.urljoin(base, m_img.group(1)) if m_img else ""
                    items.append({
                        "number": num, "title": title, "release_date": rdate,
                        "cover": cover, "runtime": 0, "tags": [], "cast_count": 1, "source": "javdb",
                    })
                if page_new == 0:
                    break
            if items:
                self._provider_mark("javdb", True)
                return items, "后续页面读取失败，请稍后重试补齐" if interrupted else ""
        err_msg = last_err or "JavDB 节点均不可达"
        self._provider_mark("javdb", False, err_msg)
        return [], err_msg


    def _fetch_javbus_actor(self, actor_id: int, actor_name: str, local_nums: set[str]) -> tuple[list[dict], str]:
        if not self._provider_ok("javbus"):
            return [], "JavBus 处于失败冷却期"
        mf = self._manifest()
        mirrors = mf.get("javbus_mirrors") or ["https://www.javbus.com"]
        ext_id = self._actor_source_hints(actor_id, actor_name).get("javbus_id", "")
        last_err = ""
        for base in mirrors:
            base = base.rstrip("/")
            if not ext_id:
                code, html = self._http_fetch(f"{base}/searchstar/{urllib.parse.quote(actor_name)}")
                if code != 200 or not html:
                    last_err = f"JavBus 搜索失败(HTTP {code or '超时'})"
                    continue
                if "driver-verify" in html or "Age Verification" in html:
                    last_err = "JavBus 触发 18+ 年龄确认页"
                    continue
                m = re.search(r'href="[^"]*/star/([A-Za-z0-9]+)"', html)
                if m:
                    ext_id = m.group(1)
                    self._save_provider_id(actor_id, "javbus", ext_id)
                else:
                    last_err = "JavBus 未匹配到该演员或触发验证"
            if not ext_id:
                continue
            code, html = self._http_fetch(f"{base}/star/{ext_id}")
            if code != 200 or "movie-box" not in html:
                last_err = f"JavBus 演员页异常(HTTP {code or '超时'})"
                continue
            items: list[dict] = []
            blocks = re.split(r'class="movie-box"', html)[1:45]
            for blk in blocks:
                dates = re.findall(r'<date>([^<]+)</date>', blk)
                if not dates:
                    continue
                num = _norm_number(dates[0])
                rdate = dates[1].strip() if len(dates) > 1 else ""
                m_title = re.search(r'title="([^"]+)"', blk)
                title = (m_title.group(1) if m_title else "").strip()
                m_img = re.search(r'<img[^>]+src="([^"]+)"', blk)
                cover = urllib.parse.urljoin(base, m_img.group(1)) if m_img else ""
                if cover.startswith("/"):
                    cover = base + cover
                if num:
                    items.append({
                        "number": num, "title": title, "release_date": rdate,
                        "cover": cover, "runtime": 0, "tags": [], "cast_count": 1, "source": "javbus",
                    })
            if items:
                self._provider_mark("javbus", True)
                return items, ""
        err_msg = last_err or "JavBus 镜像均不可达"
        self._provider_mark("javbus", False, err_msg)
        return [], err_msg


    def _enrich_r18dev(self, item: dict) -> None:
        """用 r18.dev 补全精确 runtime、DMM 原生合集标签与 sample 剧照。"""
        if not self._provider_ok("r18dev"):
            return
        base = str(self._manifest().get("r18dev_base") or "https://r18.dev").rstrip("/")
        num = _norm_number(item.get("number") or "")
        if not num:
            return
        code, body = self._http_fetch(f"{base}/videos/vod/movies/detail/-/dvd_id={urllib.parse.quote(num)}/json", timeout=8)
        if code != 200 or not body.lstrip().startswith("{"):
            if code != 404:
                self._provider_mark("r18dev", False, f"详情请求失败（HTTP {code}）")
            return
        try:
            data = json.loads(body)
            if data.get("runtime_mins"):
                item["runtime"] = int(data["runtime_mins"])
            if data.get("release_date") and not item.get("release_date"):
                item["release_date"] = str(data["release_date"])[:10]
            if data.get("title_ja") and not item.get("title"):
                item["title"] = str(data["title_ja"])
            if data.get("jacket_full_url") and not item.get("cover"):
                item["cover"] = str(data["jacket_full_url"])
            cats = [str(c.get("name_ja") or c.get("name_en") or "") for c in (data.get("categories") or []) if isinstance(c, dict)]
            if cats:
                item["tags"] = cats
            acts = data.get("actresses") or []
            if isinstance(acts, list) and len(acts) > 0:
                item["cast_count"] = len(acts)
            gal = [str(g.get("image_full") or g.get("image_thumb") or "") for g in (data.get("gallery") or []) if isinstance(g, dict)]
            gal = [u for u in gal if u][:8]
            if gal:
                item["stills"] = gal
            self._provider_mark("r18dev", True)
        except (ValueError, TypeError, AttributeError):
            self._provider_mark("r18dev", False, "详情格式已变化")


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
        reason = detect_noise(canonical_key, title, runtime_sec // 60, tags, len(actors or []))
        if reason:
            return True, reason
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
        if actors and len(actors) >= 5 and not tag_set.intersection({"单体作品", "単体作品"}):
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
        studio: str = "",
        cover_url: str = "",
        search_query: str = "",
        external_id: str = "",
        stills: list[str] | None = None,
        cast_count: int = 0,
    ) -> dict[str, Any]:
        is_comp, reason = self.classify_compilation_noise(
            canonical_key, title, runtime_sec=runtime_sec, actors=actors, tags=tags
        )
        now = utc_now_iso()
        meta = {
            "title": title, "tags": tags or [], "cast_count": cast_count or len(actors or []),
            "stills": stills or [],
            "release_date": release_date,
            "is_compilation": is_comp,
            "noise_reason": reason,
            "runtime_sec": runtime_sec,
            "studio": studio,
            "cover_url": cover_url,
            "search_query": search_query,
            "external_id": external_id,
        }
        with self.db.user_db() as uconn:
            return self._store_radar(uconn, actor_key, canonical_key, source, meta, now)

    def _store_radar(self, conn, actor, ck, source, meta, now):
        prev = conn.execute("SELECT state, meta_json FROM radar_items WHERE actor_key=? AND canonical_key=?",
                            (actor, ck)).fetchone()
        state = prev[0] if prev else "new"
        old = json.loads(prev[1]) if prev else {}
        merged = {**old, **{k: v for k, v in meta.items() if v}}
        reason = detect_noise(ck, merged.get("title", ""), int(merged.get("runtime_sec", 0)) // 60,
                              merged.get("tags"), int(merged.get("cast_count", 1))) or meta.get("noise_reason", "")
        if state in ("legit", "promoted_regular") or old.get("legit"):
            reason = ""
            merged["legit"] = True
        merged.update(is_compilation=bool(reason), noise_reason=reason)
        if state in ("new", "folded_compilation"):
            state = "folded_compilation" if reason else "new"
        conn.execute(
            "INSERT INTO radar_items(canonical_key,actor_key,source,meta_json,state,updated_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(canonical_key,actor_key) DO UPDATE SET source=excluded.source,meta_json=excluded.meta_json,"
            "state=excluded.state,updated_at=excluded.updated_at",
            (ck, actor, source, json.dumps(merged, ensure_ascii=False), state, now))
        return dict(ok=True, canonical_key=ck, is_compilation=bool(reason), noise_reason=reason, state=state)

    def get_radar_feed(self, *, user_id: int = 1) -> dict[str, Any]:
        owned_sql, args = owned_condition(inventory_scope(self.db, user_id))
        with self.db.catalog_db() as cconn:
            owned = {r["canonical_key"]: (int(r["id"]), r["number"]) for r in cconn.execute(
                f"SELECT id, canonical_key, number FROM catalog_items ci WHERE {owned_sql}", args,
            )}
        owned.update({_norm_number(number): (iid, number) for iid, number in owned.values() if number})
        with self.db.user_db() as uconn:
            follows = [
                r["actor_key"]
                for r in uconn.execute("SELECT actor_key FROM radar_follows WHERE user_id = ? ORDER BY created_at DESC", (user_id,)).fetchall()
            ]
            tombstones = {r["canonical_key"] for r in uconn.execute(
                "SELECT canonical_key FROM tombstone_ledger WHERE user_id = ?", (user_id,)
            )}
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
            it["studio"] = str(meta.get("studio") or "")
            it["cover_url"] = str(meta.get("cover_url") or "")
            it["search_query"] = str(meta.get("search_query") or "")
            it["external_id"] = str(meta.get("external_id") or "")
            it["is_compilation"] = bool(meta.get("is_compilation", it["state"] == "folded_compilation"))
            it["noise_reason"] = str(meta.get("noise_reason") or "")
            it["runtime"] = int(meta.get("runtime_sec") or 0) // 60 or int(meta.get("runtime") or 0)
            it["stills"] = meta.get("stills") or []
            it["tags"] = meta.get("tags") or []
            it["cast_count"] = int(meta.get("cast_count") or 1)
            if it["state"] in ("legit", "promoted_regular") or meta.get("legit"):
                it.update(is_compilation=False, noise_reason="")
            it["owned"] = (ck in owned) or (_norm_number(ck) in owned)
            it["metadata_id"], number = owned.get(ck) or owned.get(_norm_number(ck), (0, ""))
            it["number"] = number or meta.get("number") or ck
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

    def set_radar_state(
        self,
        canonical_key: str,
        state: str,
        *,
        actor_key: str = "",
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Override radar item state (`promoted_regular`, `ignored`, `folded_compilation`, `new`) (P0-9)."""
        st = (state or "").strip().lower()
        if st not in ("promoted_regular", "ignored", "folded_compilation", "new", "legit", "wanted"):
            raise ValueError("不支持此雷达状态")
        ck = (canonical_key or "").strip().upper()
        if not ck:
            raise ValueError("canonical_key 必填")
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            sql = "UPDATE radar_items SET state=?, updated_at=?"
            if st in ("legit", "promoted_regular"):
                sql += ", meta_json=json_set(meta_json,'$.is_compilation',0,'$.noise_reason','','$.legit',1)"
            elif st == "folded_compilation":
                sql += ", meta_json=json_set(meta_json,'$.is_compilation',1,'$.noise_reason','手动折叠','$.legit',0)"
            args = [st, now, ck]
            sql += " WHERE canonical_key=?"
            if actor_key.strip():
                sql += " AND actor_key=?"
                args.append(actor_key.strip())
            cur = uconn.execute(sql, args)
        return {"ok": True, "canonical_key": ck, "number": ck, "state": st, "updated": cur.rowcount}

    @staticmethod
    def _western_scene_dedup_sig(studio: str, release_date: str, title: str) -> str:
        """Cross-source deduplication signature so StashDB & TPDB same scene never produces 2 radar cards."""
        st = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (studio or "").lower())
        rd = (release_date or "").strip()[:10]
        ti = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (title or "").lower())[:36]
        return f"{st}|{rd}|{ti}"

    def _fetch_western_creator_releases(self, actor_name: str, *, limit: int = 20) -> list[dict[str, Any]]:
        """Query StashDB / FansDB / ThePornDB for Western performer & creator release calendars with cross-source dedup."""
        enrich = getattr(self, "creator_enrichment", None)
        if enrich is None or not actor_name.strip():
            return []
        clients = enrich._build_clients()
        stash_clients = clients.get("stash_clients") or []
        tpdb = clients.get("tpdb")
        if not stash_clients and tpdb is None:
            return []

        # Look up cached external IDs for this actor if present in DB
        cached_eids: dict[str, str] = {}
        with self.db.catalog_db() as cconn:
            arow = cconn.execute(
                "SELECT external_ids_json FROM actors WHERE lower(canonical_name) = lower(?)",
                (actor_name.strip(),),
            ).fetchone()
            if arow and arow["external_ids_json"]:
                try:
                    cached_eids = json.loads(arow["external_ids_json"]) or {}
                except Exception:
                    cached_eids = {}

        raw_scenes: list[dict[str, Any]] = []
        for sc_cli in stash_clients:
            pid = str(cached_eids.get(sc_cli.source_name) or "").strip()
            if not pid:
                hits = sc_cli.find_performers(actor_name.strip(), per_page=3)
                if hits:
                    pid = str(hits[0].get("external_id") or "")
            if pid:
                raw_scenes.extend(sc_cli.get_performer_scenes(pid, per_page=limit))

        if tpdb is not None:
            tpid = str(cached_eids.get("tpdb") or "").strip()
            if not tpid:
                thits = tpdb.search_performers(actor_name.strip(), limit=3)
                if thits:
                    tpid = str(thits[0].get("external_id") or "")
            if tpid:
                raw_scenes.extend(tpdb.get_performer_scenes(tpid, limit=limit))

        # Cross-source dedup across StashDB / FansDB / TPDB!
        seen_sigs: set[str] = set()
        out: list[dict[str, Any]] = []
        for sc in raw_scenes:
            title = str(sc.get("title") or "").strip()
            studio = str(sc.get("studio") or "").strip()
            rel = str(sc.get("release_date") or "").strip()[:10]
            sig = self._western_scene_dedup_sig(studio, rel, title)
            if sig in seen_sigs:
                continue
            seen_sigs.add(sig)
            ck_hash = hashlib.sha1(sig.encode("utf-8")).hexdigest()[:10].upper()
            ck = f"WSC-{ck_hash}"
            out.append({
                "canonical_key": ck,
                "number": ck,
                "title": f"[{studio}] {title}" if studio and studio.lower() not in title.lower() else (title or ck),
                "release_date": rel,
                "runtime_sec": int(sc.get("runtime_sec") or 0),
                "studio": studio,
                "cover_url": str(sc.get("cover_url") or ""),
                "search_query": str(sc.get("search_query") or f"{studio} {rel} {actor_name} {title}".strip()),
                "external_id": f"{sc.get('source')}:{sc.get('scene_id')}",
                "source": f"radar_{sc.get('source') or 'stashdb'}",
                "actors": sc.get("actors") or [actor_name],
                "tags": sc.get("tags") or [],
                "is_western": True,
            })
        out.sort(key=lambda x: x.get("release_date") or "", reverse=True)
        return out[:limit]

    def _actor_releases(self, aid, ak, local_nums, full, limit=300):
        # Route Western / OF / English-named performers to StashDB / FansDB / TPDB first!
        is_non_jav_actor = False
        with self.db.catalog_db() as cconn:
            arow = cconn.execute(
                "SELECT creator_kind, external_ids_json FROM actors WHERE lower(canonical_name) = lower(?)",
                (ak,),
            ).fetchone()
            if arow:
                ckind = str(arow["creator_kind"] or "jav_actor")
                eids = json.loads(arow["external_ids_json"] or "{}") if arow["external_ids_json"] else {}
                if ckind != "jav_actor" or any(k in eids for k in ("stashdb", "fansdb", "tpdb")):
                    is_non_jav_actor = True
        if not is_non_jav_actor and all(ord(ch) < 128 for ch in ak):
            # Pure ASCII English name (e.g. "Lana Rhoades") -> try Western registries first
            is_non_jav_actor = True

        if is_non_jav_actor:
            try:
                west_res = self._fetch_western_creator_releases(ak, limit=limit)
            except (OSError, ValueError, RuntimeError, httpx.HTTPError):
                west_res = []
            if west_res:
                return west_res, ""

        hints = self._actor_source_hints(aid, ak)
        items, err1 = self._fetch_avbase_actor(aid, ak, local_nums, hints, max_pages=10 if full else 1)
        error = err1
        err2 = err3 = ""
        if not items:
            items, err2 = self._fetch_javdb_actor(aid, ak, local_nums, hints, max_pages=4 if full else 1)
            error = err2
        if not items:
            items, err3 = self._fetch_javbus_actor(aid, ak, local_nums)
            error = err3
        if not items:
            return [], " / ".join(x for x in (err1, err2, err3) if x) or "所有外部数据源均不可达"
        missing = [it for it in items if it["number"] not in local_nums and not it.get("stills")]
        for item in missing[:8]:
            self._enrich_r18dev(item)
        return items, error

    def _actor_id(self, name):
        with self.db.catalog_db() as conn:
            actor = conn.execute("SELECT id FROM actors WHERE canonical_name=? COLLATE NOCASE", (name,)).fetchone()
        return actor[0] if actor else 0

    def _owned_numbers(self, user_id: int = 1):
        owned_sql, args = owned_condition(inventory_scope(self.db, user_id))
        with self.db.catalog_db() as conn:
            return {_norm_number(value) for row in conn.execute(
                f"SELECT number,canonical_key FROM catalog_items ci WHERE {owned_sql}", args,
            ) for value in row if value}

    def _record_radar_poll(self, name: str, uid: int, fetched: int, error: str) -> None:
        # last_sync represents a successful check. A failed attempt must not
        # advance the recovery point, including if some pages were readable.
        with self.db.user_db() as conn:
            conn.execute(
                "UPDATE radar_follows SET last_sync=CASE WHEN ? THEN last_sync ELSE ? END, "
                "last_status=?,last_error=?,last_fetched=? WHERE user_id=? AND actor_key=?",
                (bool(error), utc_now_iso(), "error" if error else "ok", error[:200], fetched, uid, name),
            )

    def _sync_one(self, name, mode, pool, uid):
        aid = self._actor_id(name)
        with self.db.user_db() as conn:
            count = conn.execute("SELECT count(*) FROM radar_items WHERE actor_key=?", (name,)).fetchone()[0]
            conn.execute("UPDATE radar_follows SET last_status='syncing',last_error='' WHERE actor_key=? AND user_id=?",
                         (name, uid))
        saved, error = 0, ""
        try:
            owned = self._owned_numbers(uid)
            items, error = self._actor_releases(aid, name, owned, mode == "full" or count < 15)
            batch = []
            with self.db.user_db() as conn:
                tombstones = {row[0] for row in conn.execute(
                    "SELECT canonical_key FROM tombstone_ledger WHERE user_id=?", (uid,))}
                for item in items:
                    ck = item["number"]
                    meta = {**item, "runtime_sec": item.get("runtime_sec") or 60 * int(item.get("runtime") or 0),
                            "cover_url": item.get("cover") or item.get("cover_url", "")}
                    if item.get("is_western"):
                        _, meta["noise_reason"] = self.classify_compilation_noise(
                            ck, item["title"], runtime_sec=meta["runtime_sec"], tags=item.get("tags"))
                    result = self._store_radar(conn, name, ck, item["source"], meta, utc_now_iso())
                    if not result["is_compilation"] and result["state"] != "ignored" and ck not in owned and ck not in tombstones:
                        batch.append(dict(number=ck, title=item["title"], state="pending",
                                          ingest_note=f"演员雷达追更：{name}"))
                saved = len(items)
                followed = conn.execute("SELECT 1 FROM radar_follows WHERE user_id=? AND actor_key=?", (uid, name)).fetchone()
            if batch and pool is not None and followed:
                pool.ingest_items(batch, source_channel="actor_radar", user_id=uid)
        except Exception as exc:
            error = f"同步未完成（{type(exc).__name__}），请检查数据源与代理后重试"
        self._record_radar_poll(name, uid, saved, error)
        return saved, error

    def start_radar_sync_bg(self, actor_id=0, mode="incremental", pool_service=None, user_id=1,
                            *, manual=False, actor_name=""):
        if manual:
            with self.db.user_db() as conn:
                conn.execute("UPDATE radar_provider_health SET cooldown_until=0, fail_count=0, last_error=''")
        if actor_id:
            with self.db.catalog_db() as conn:
                row = conn.execute("SELECT canonical_name FROM actors WHERE id=?", (actor_id,)).fetchone()
            if not row:
                return dict(ok=False, syncing=False, error="演员不存在")
            names = [row[0]]
        elif actor_name:
            names = [actor_name]
        else:
            with self.db.user_db() as conn:
                names = [r[0] for r in conn.execute("SELECT actor_key FROM radar_follows WHERE user_id=? "
                                                    "ORDER BY created_at DESC", (user_id,))]
        with self._sync_lock:
            state = self._SYNC_STATE
            if not state["running"]:
                self._sync_user = user_id
                state.update(running=True, current_actor="", done=0, total=0, fetched_total=0,
                             failed_actors=0, last_status="running", last_message="正在核对关注演员…", last_error="")
                threading.Thread(target=self._sync_batch_bg, name="radar-sync", daemon=True).start()
            for name in names:
                job = (user_id, name, mode, pool_service)
                if job not in self._sync_queue:
                    self._sync_queue.append(job)
                    state["total"] += 1
            return dict(ok=True, syncing=True, actor_id=actor_id, mode=mode, sync_state=dict(state))

    def _sync_batch_bg(self):
        state = self._SYNC_STATE
        while True:
            with self._sync_lock:
                if not self._sync_queue:
                    total, failed = state["total"], state["failed_actors"]
                    status = "idle" if not total else "error" if failed else "ok"
                    message = f"已核对 {total} 位演员共 {state['fetched_total']} 条记录，{failed} 位失败" if total else "暂无关注演员"
                    state.update(running=False, current_actor="", last_finished_at=utc_now_iso(),
                                 last_status=status, last_message=message)
                    return
                uid, name, mode, pool = self._sync_queue.pop(0)
                self._sync_user = uid
                label = "全量深扫" if mode == "full" else "增量更新"
                state.update(current_actor=name, last_message=f"正在{label}第 {state['done']+1}/{state['total']} 位（{name}）…")
            try:
                saved, error = self._sync_one(name, mode, pool, uid)
            except Exception as exc:
                saved, error = 0, f"同步中断（{type(exc).__name__}），请重试"
            state["done"] += 1
            state["fetched_total"] += saved
            if error:
                state["failed_actors"] += 1
                state["last_error"] = error
            if self._sync_queue:
                time.sleep(1.2)

    def poll_followed_actors(
        self,
        *,
        fetcher: Any | None = None,
        pool_service: Any | None = None,
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Active Actor Radar Polling merged directly into SearchAndCurateService (Audit #18, M3.5c & P0-8)."""
        with self.db.user_db() as uconn:
            follows = [
                str(r["actor_key"])
                for r in uconn.execute(
                    "SELECT actor_key FROM radar_follows WHERE user_id = ? ORDER BY created_at DESC",
                    (user_id,),
                ).fetchall()
            ]
            tombstones = {
                str(r["canonical_key"])
                for r in uconn.execute("SELECT canonical_key FROM tombstone_ledger WHERE user_id = ?", (user_id,))
            }
        owned_sql, args = owned_condition(inventory_scope(self.db, user_id))
        with self.db.catalog_db() as cconn:
            owned: set[str] = set()
            owned_ext_ids: set[str] = set()
            owned_west_sigs: set[str] = set()
            for r in cconn.execute(
                "SELECT canonical_key, external_ids_json, studio, release_date, title "
                f"FROM catalog_items ci WHERE {owned_sql}", args,
            ):
                owned.add(str(r["canonical_key"]))
                if r["external_ids_json"] and r["external_ids_json"] != "{}":
                    try:
                        for ek, ev in (json.loads(r["external_ids_json"]) or {}).items():
                            if ev:
                                owned_ext_ids.add(f"{ek}:{ev}")
                    except Exception:
                        pass
                if r["studio"] and r["release_date"]:
                    owned_west_sigs.add(self._western_scene_dedup_sig(str(r["studio"]), str(r["release_date"]), str(r["title"] or "")))

        # Merge 5D radar_subscriptions (with AVWIKI aliases, new_only baseline & noise preset!) + legacy radar_follows
        subs_info = self.list_radar_subscriptions(user_id=user_id)["items"]
        sub_by_actor: dict[str, dict[str, Any]] = {}
        poll_targets: list[tuple[str, dict[str, Any]]] = []
        seen_poll: set[str] = set()
        for sub in subs_info:
            tv = str(sub.get("target_value") or "").strip()
            if not tv:
                continue
            kind = str(sub.get("kind") or "actor")
            if kind == "actor":
                sub_by_actor[tv.lower()] = sub
                for name_q in [tv] + list(sub.get("aliases") or []):
                    nk = f"actor:{name_q.lower()}"
                    if nk not in seen_poll:
                        seen_poll.add(nk)
                        poll_targets.append((name_q, sub))
            else:
                nk = f"{kind}:{tv.lower()}"
                if nk not in seen_poll:
                    seen_poll.add(nk)
                    poll_targets.append((tv, sub))

        failed = 0
        partial_results = 0
        with self.db.user_db() as conn:
            retry = {r[0] for r in conn.execute(
                "SELECT actor_key FROM radar_follows WHERE user_id=? AND last_status='error'", (user_id,)
            )}
        owned_numbers = self._owned_numbers(user_id) if not callable(fetcher) else set()
        checked = 0
        ingested = 0
        folded = 0
        filtered_out = 0
        enqueued = 0
        enqueued_cks: set[str] = set()
        for actor, sub_rule in poll_targets:
            checked += 1
            discovered: list[dict[str, Any]] = []
            error = ""
            try:
                if callable(fetcher):
                    discovered = list(fetcher(actor) or [])
                else:
                    discovered, error = self._actor_releases(
                        self._actor_id(actor), actor, owned_numbers, actor in retry, 300 if actor in retry else 12,
                    )
            except Exception:
                error = "来源访问失败"
            # The user may have unfollowed while the external request was in flight.
            if sub_rule.get("legacy_follow"):
                with self.db.user_db() as conn:
                    if not conn.execute("SELECT 1 FROM radar_follows WHERE actor_key=? AND user_id=?",
                                        (actor, user_id)).fetchone():
                        continue
            elif sub_rule.get("id"):
                with self.db.user_db() as conn:
                    if not conn.execute("SELECT 1 FROM radar_subscriptions WHERE id=? AND user_id=?",
                                        (sub_rule["id"], user_id)).fetchone():
                        continue
            if error:
                failed += 1
                partial_results += int(bool(discovered))
                error = "未能查完该来源，已保留原有记录。请检查连接后重试。"
            for cand in discovered:
                ck = str(cand.get("canonical_key") or cand.get("number") or "").strip().upper()
                ext_id = str(cand.get("external_id") or "").strip()
                w_sig = self._western_scene_dedup_sig(
                    str(cand.get("studio") or ""),
                    str(cand.get("release_date") or ""),
                    str(cand.get("title") or ""),
                )
                if not ck or ck in owned or ck in tombstones or (ext_id and ext_id in owned_ext_ids) or (cand.get("studio") and cand.get("release_date") and w_sig in owned_west_sigs):
                    continue
                ok_sub, _filter_reason = self.matches_subscription_filters(
                    sub_rule,
                    title=str(cand.get("title") or ck),
                    tags=cand.get("tags") or [],
                    release_date=str(cand.get("release_date") or ""),
                )
                if not ok_sub:
                    filtered_out += 1
                    continue
                res = self.ingest_radar_candidate(
                    actor_key=actor,
                    canonical_key=ck,
                    title=str(cand.get("title") or ck),
                    release_date=str(cand.get("release_date") or ""),
                    source=str(cand.get("source") or "caretaker_radar"),
                    runtime_sec=int(cand.get("runtime_sec") or 60 * int(cand.get("runtime") or 0)),
                    stills=cand.get("stills") or [], cast_count=int(cand.get("cast_count") or 0),
                    actors=cand.get("actors") or [actor],
                    tags=cand.get("tags") or [],
                    studio=str(cand.get("studio") or ""),
                    cover_url=str(cand.get("cover_url") or cand.get("cover") or ""),
                    search_query=str(cand.get("search_query") or ""),
                    external_id=ext_id,
                )
                ingested += 1
                if res["is_compilation"]:
                    folded += 1
                elif pool_service is not None and res["state"] != "ignored":
                    sq = str(cand.get("search_query") or "").strip()
                    note_txt = f"欧美/创作者追更：{actor}" + (f" · 搜词：{sq}" if sq else "")
                    pool_ch = "western_radar" if cand.get("is_western") else "actor_radar"
                    pr = pool_service.ingest_items(
                        [{
                            "number": ck,
                            "title": str(cand.get("title") or ck),
                            "ingest_note": note_txt if cand.get("is_western") else f"演员雷达追更：{actor}",
                            "state": "pending",
                        }],
                        source_channel=pool_ch,
                        user_id=user_id,
                    )
                    enqueued += int(pr.get("inserted_new") or 0)
                    enqueued_cks.add(ck)

            if actor in follows:
                self._record_radar_poll(actor, user_id, len(discovered), error)

        # Reconcile existing radar_items against owned/tombstones and auto-sync unqueued fresh items into pool
        if pool_service is not None and follows:
            feed = self.get_radar_feed(user_id=user_id)
            fresh_batch = [
                {
                    "number": it["canonical_key"],
                    "title": it["title"],
                    "ingest_note": f"演员雷达追更：{it['actor_key']}",
                    "state": "pending",
                }
                for it in feed["regular_items"]
                if not it["owned"] and it["canonical_key"] not in tombstones and it["canonical_key"] not in enqueued_cks
            ]
            if fresh_batch:
                pr = pool_service.ingest_items(fresh_batch[:30], source_channel="actor_radar", user_id=user_id)
                enqueued += int(pr.get("inserted_new") or 0)

        return {
            "ok": not failed,
            "actors_checked": checked,
            "failed_checks": failed,
            "partial": bool(failed and (failed < checked or partial_results)),
            "error": (f"有 {failed} 项追更未查完，已保留查到的内容。请检查来源连接后重试。" if failed else ""),
            "discovered": ingested,
            "folded_compilations": folded,
            "enqueued_to_pool": enqueued,
            "polled_at": utc_now_iso(),
        }

    # ==================================================================
    # 5D Follow Radar (Actor+AVWIKI / Keyword / Studio / Director / Series)
    # + Noise Exclusion Presets + Multi-Source Federated Discovery Search
    # ==================================================================

    def lookup_avwiki_aliases(
        self,
        actor_name: str,
        *,
        persist: bool = True,
        transport: Any | None = None,
    ) -> dict[str, Any]:
        """Discover former/alternate stage names from local actors table, built-in rename map & AVWIKI."""
        import httpx
        from urllib.parse import quote

        nm = (actor_name or "").strip()
        if not nm:
            raise ValueError("演员名不能为空")
        aliases: list[str] = []
        seen: set[str] = {nm.lower()}

        def _add(cand: str) -> None:
            c = (cand or "").strip()
            if c and len(c) <= 48 and c.lower() not in seen:
                seen.add(c.lower())
                aliases.append(c)

        # 1. Built-in high-frequency rename dictionary
        for grp in _KNOWN_FORMER_NAMES:
            if any(g.lower() == nm.lower() for g in grp):
                for g in grp:
                    _add(g)

        # 2. Existing catalog actors table aliases
        with self.db.catalog_db() as cconn:
            for r in cconn.execute(
                "SELECT id, canonical_name, aliases_json FROM actors WHERE lower(canonical_name) = lower(?) OR aliases_json LIKE ?",
                (nm, f"%{nm}%"),
            ).fetchall():
                _add(str(r["canonical_name"] or ""))
                try:
                    for al in json.loads(r["aliases_json"] or "[]"):
                        _add(str(al))
                except Exception:
                    pass

        # 3. Online AVWIKI lookup (graceful offline fallback via ProxyRouter)
        avwiki_hit = False
        try:
            url = f"https://av-wiki.net/?s={quote(nm)}"
            kw: dict[str, Any] = {
                "timeout": 8.0,
                "follow_redirects": True,
                "headers": {"User-Agent": "Mozilla/5.0 AVera-Radar/1.0"},
            }
            if transport is not None:
                kw["transport"] = transport
            elif getattr(self, "proxy_router", None) is not None:
                _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
                kw["trust_env"] = False
                if px:
                    kw["proxy"] = px
            with httpx.Client(**kw) as hc:
                resp = hc.get(url)
            if resp.status_code == 200 and resp.text:
                # Extract "別名：xxx / 旧名：xxx" or parenthetical former names near actor_name
                for m in re.finditer(r"(?:別名|旧名|改名|名義|别名)[：:\s]*([^<\n\r]{2,80})", resp.text):
                    raw_seg = re.sub(r"<[^>]+>", "", m.group(1))
                    for tok in re.split(r"[/／、,，・\s]+", raw_seg):
                        tok = tok.strip("()（）[]【】")
                        if 2 <= len(tok) <= 24:
                            _add(tok)
                            avwiki_hit = True
        except Exception:
            pass

        # Persist merged aliases into catalog actors table if actor exists
        if persist and aliases:
            now = utc_now_iso()
            with self.db.catalog_db() as cconn:
                arow = cconn.execute(
                    "SELECT id, aliases_json FROM actors WHERE lower(canonical_name) = lower(?)",
                    (nm,),
                ).fetchone()
                if arow:
                    cur = []
                    try:
                        cur = json.loads(arow["aliases_json"] or "[]")
                    except Exception:
                        cur = []
                    merged = list(dict.fromkeys([str(x) for x in cur if str(x).strip()] + aliases))
                    cconn.execute(
                        "UPDATE actors SET aliases_json = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(merged, ensure_ascii=False), now, int(arow["id"])),
                    )
        return {
            "ok": True,
            "actor_name": nm,
            "aliases": aliases,
            "avwiki_hit": avwiki_hit,
        }

    def list_radar_subscriptions(self, *, user_id: int = 1) -> dict[str, Any]:
        """List all 5D follow subscriptions (actor/keyword/studio/director/series) + legacy actor follows."""
        with self.db.user_db() as uconn:
            rows = [
                dict(r)
                for r in uconn.execute(
                    "SELECT * FROM radar_subscriptions WHERE user_id = ? ORDER BY updated_at DESC, id DESC",
                    (user_id,),
                ).fetchall()
            ]
            sub_actors = {str(r["target_value"]).lower() for r in rows if r["kind"] == "actor"}
            legacy_follows = [
                dict(r)
                for r in uconn.execute(
                    "SELECT actor_key, created_at FROM radar_follows WHERE user_id = ? ORDER BY created_at DESC",
                    (user_id,),
                ).fetchall()
            ]
        out: list[dict[str, Any]] = []
        for r in rows:
            r["exclude_keywords"] = json.loads(r.pop("exclude_keywords_json", "[]") or "[]")
            r["aliases"] = json.loads(r.pop("aliases_json", "[]") or "[]")
            r["noise_preset_enabled"] = bool(r.get("noise_preset_enabled", 1))
            out.append(r)
        for lf in legacy_follows:
            ak = str(lf["actor_key"])
            if ak.lower() not in sub_actors:
                out.append({
                    "id": 0,
                    "user_id": user_id,
                    "kind": "actor",
                    "target_value": ak,
                    "mode": "full_backfill",
                    "noise_preset_enabled": False,
                    "exclude_keywords": [],
                    "aliases": [],
                    "baseline_date": "",
                    "created_at": str(lf.get("created_at") or ""),
                    "updated_at": str(lf.get("created_at") or ""),
                    "legacy_follow": True,
                })
        return {
            "ok": True,
            "items": out,
            "total": len(out),
            "default_noise_preset": list(DEFAULT_NOISE_EXCLUDE_PRESET),
            "supported_kinds": list(VALID_RADAR_SUB_KINDS),
        }

    def upsert_radar_subscription(
        self,
        *,
        kind: str,
        target_value: str,
        mode: str = "new_only",
        noise_preset_enabled: bool = True,
        exclude_keywords: list[str] | None = None,
        fetch_avwiki: bool = True,
        baseline_date: str = "",
        user_id: int = 1,
    ) -> dict[str, Any]:
        k = (kind or "actor").strip().lower()
        if k not in VALID_RADAR_SUB_KINDS:
            raise ValueError(f"不支持的订阅维度：{k}（仅支持 {'/'.join(VALID_RADAR_SUB_KINDS)}）")
        tv = (target_value or "").strip()
        if not tv:
            raise ValueError("订阅目标不能为空")
        m = "full_backfill" if str(mode or "").strip().lower() == "full_backfill" else "new_only"
        excl = [str(x).strip() for x in (exclude_keywords or []) if str(x).strip()]
        bdate = (baseline_date or "").strip()
        if not bdate and m == "new_only":
            bdate = (dt.date.today() - dt.timedelta(days=14)).isoformat()

        aliases: list[str] = []
        if k == "actor" and fetch_avwiki:
            try:
                av = self.lookup_avwiki_aliases(tv, persist=True)
                aliases = list(av.get("aliases") or [])
            except Exception:
                aliases = []

        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO radar_subscriptions "
                "(user_id, kind, target_value, mode, noise_preset_enabled, exclude_keywords_json, aliases_json, baseline_date, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(user_id, kind, target_value) DO UPDATE SET "
                "mode=excluded.mode, noise_preset_enabled=excluded.noise_preset_enabled, "
                "exclude_keywords_json=excluded.exclude_keywords_json, aliases_json=excluded.aliases_json, "
                "baseline_date=CASE WHEN excluded.baseline_date != '' THEN excluded.baseline_date ELSE radar_subscriptions.baseline_date END, "
                "updated_at=excluded.updated_at",
                (
                    user_id,
                    k,
                    tv,
                    m,
                    1 if noise_preset_enabled else 0,
                    json.dumps(excl, ensure_ascii=False),
                    json.dumps(aliases, ensure_ascii=False),
                    bdate,
                    now,
                    now,
                ),
            )
            row = uconn.execute(
                "SELECT * FROM radar_subscriptions WHERE user_id = ? AND kind = ? AND target_value = ?",
                (user_id, k, tv),
            ).fetchone()
            if k == "actor":
                uconn.execute(
                    "INSERT OR IGNORE INTO radar_follows(user_id, actor_key, created_at) VALUES(?,?,?)",
                    (user_id, tv, now),
                )
        d = dict(row) if row else {}
        d["exclude_keywords"] = json.loads(d.pop("exclude_keywords_json", "[]") or "[]")
        d["aliases"] = json.loads(d.pop("aliases_json", "[]") or "[]")
        d["noise_preset_enabled"] = bool(d.get("noise_preset_enabled", 1))
        return {"ok": True, "subscription": d}

    def delete_radar_subscription(self, sub_id: int, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT kind, target_value FROM radar_subscriptions WHERE id = ? AND user_id = ?",
                (int(sub_id), user_id),
            ).fetchone()
            if not row:
                return {"ok": False, "deleted": False}
            uconn.execute("DELETE FROM radar_subscriptions WHERE id = ? AND user_id = ?", (int(sub_id), user_id))
            if row["kind"] == "actor":
                uconn.execute(
                    "DELETE FROM radar_follows WHERE user_id = ? AND actor_key = ?",
                    (user_id, str(row["target_value"])),
                )
        return {"ok": True, "deleted": True, "id": int(sub_id)}

    def matches_subscription_filters(
        self,
        sub: dict[str, Any],
        *,
        title: str = "",
        tags: list[str] | None = None,
        release_date: str = "",
    ) -> tuple[bool, str]:
        """Check whether a candidate passes 5D subscription's `new_only` baseline & noise exclusion filters."""
        mode = str(sub.get("mode") or "new_only")
        bdate = str(sub.get("baseline_date") or "").strip()
        rdate = (release_date or "").strip()[:10]
        if mode == "new_only" and bdate and rdate and re.match(r"^\d{4}-\d{2}-\d{2}$", rdate):
            if rdate < bdate:
                return False, f"早于只追新作基准日 ({bdate})"

        blob = f"{title} {' '.join(tags or [])}".lower()
        excl: list[str] = list(sub.get("exclude_keywords") or [])
        if sub.get("noise_preset_enabled", True):
            excl = list(DEFAULT_NOISE_EXCLUDE_PRESET) + excl
        for kw in excl:
            k_low = str(kw).strip().lower()
            if k_low and k_low in blob:
                return False, f"命中噪音排除词：{kw}"
        return True, ""

    def federated_discover_search(
        self,
        query: str,
        *,
        user_id: int = 1,
        allowed_library_keys: list[str] | None = None,
        sources: list[str] | None = None,
        limit: int = 30,
        scraper_engine: Any | None = None,
        enrichment_service: Any | None = None,
    ) -> dict[str, Any]:
        """Multi-source concurrent federated discovery search with live ownership status badges
        (`in_library` + `marks` + `can_upgrade_ltx`, `in_pool`, `tombstoned`, or `new`)."""
        from concurrent.futures import ThreadPoolExecutor, as_completed

        q = (query or "").strip()
        if not q:
            return {"ok": True, "query": "", "items": [], "total": 0, "sources_queried": []}

        # Preload ownership, pool, and tombstone state for instant zero-copy status tagging
        catalog: dict[str, dict[str, Any]] = {}
        owned_map: dict[str, dict[str, Any]] = {}
        allowed = inventory_scope(self.db, user_id)
        if allowed_library_keys is not None:
            allowed = set(allowed_library_keys) if allowed is None else allowed.intersection(allowed_library_keys)
        visible, scope = source_condition(allowed)
        with self.db.catalog_db() as cconn:
            # Metadata stays searchable. Restricted accounts only see items with a granted source.
            tags_by_item: dict[int, set[str]] = {}
            for sr in cconn.execute(
                f"SELECT item_id, version_tags_json FROM catalog_sources cs WHERE {visible}", scope,
            ):
                tags = tags_by_item.setdefault(int(sr["item_id"]), set())
                try:
                    tags.update(json.loads(sr["version_tags_json"] or "[]"))
                except (TypeError, ValueError):
                    continue
            for r in cconn.execute("SELECT id, canonical_key, title, release_date, studio FROM catalog_items"):
                ck = str(r["canonical_key"]).upper()
                if r["id"] in tags_by_item:
                    owned_map[ck] = {"id": r["id"], "marks": compute_marks(tags_by_item[r["id"]])}
                elif allowed is not None:
                    continue
                catalog[ck] = dict(r)

        with self.db.user_db() as uconn:
            pool_map = {
                str(r["canonical_key"]).upper(): str(r["decision"])
                for r in uconn.execute(
                    "SELECT canonical_key, decision FROM subscription_pool_items WHERE user_id = ?", (user_id,)
                ).fetchall()
            }
            tombstones = {
                str(r["canonical_key"]).upper()
                for r in uconn.execute("SELECT canonical_key FROM tombstone_ledger WHERE user_id = ?", (user_id,)).fetchall()
            }

        wanted_sources = [s.strip().lower() for s in (sources or ["local", "scraper", "open_registries"]) if s.strip()]
        hits: list[dict[str, Any]] = []
        queried: list[str] = []

        def _q_local() -> list[dict[str, Any]]:
            ql = q.lower()
            out: list[dict[str, Any]] = []
            for ck, info in catalog.items():
                if ql in ck.lower() or ql in str(info.get("title") or "").lower() or ql in str(info.get("studio") or "").lower():
                    out.append({
                        "canonical_key": ck,
                        "title": str(info.get("title") or ck),
                        "studio": str(info.get("studio") or ""),
                        "release_date": str(info.get("release_date") or ""),
                        "cover_url": "",
                        "source": "local",
                        "item_id": int(info["id"]),
                    })
                    if len(out) >= limit:
                        break
            return out

        def _q_scraper() -> list[dict[str, Any]]:
            if scraper_engine is None:
                return []
            out: list[dict[str, Any]] = []
            # If query looks like a code, probe Tier 0 metadata (without persisting!)
            from server.db.canonical import normalize_number

            ck = normalize_number(q)
            if ck and "-" in ck:
                try:
                    raw = scraper_engine.fetch_single_source_preview(ck) if hasattr(scraper_engine, "fetch_single_source_preview") else None
                    if raw and raw.get("title"):
                        out.append({
                            "canonical_key": ck,
                            "title": str(raw.get("title") or ck),
                            "studio": str(raw.get("studio") or ""),
                            "release_date": str(raw.get("release_date") or ""),
                            "cover_url": str(raw.get("cover_url") or ""),
                            "source": str(raw.get("source") or "scraper"),
                        })
                except Exception:
                    pass
            return out

        def _q_open_registries() -> list[dict[str, Any]]:
            if enrichment_service is None:
                return []
            out: list[dict[str, Any]] = []
            try:
                clients = enrichment_service._build_clients()
                if clients.get("bgm") is not None:
                    for it in (clients["bgm"].search_subject(q, limit=6) or []):
                        sid = str(it.get("id") or "")
                        out.append({
                            "canonical_key": f"BGM-{sid}" if sid else q.upper(),
                            "title": str(it.get("name_cn") or it.get("name") or ""),
                            "studio": "",
                            "release_date": str(it.get("date") or ""),
                            "cover_url": str((it.get("images") or {}).get("common") or ""),
                            "source": "bangumi",
                        })
                for sc in (clients.get("stash_clients") or [])[:1]:
                    for sp in (sc.search_scenes(q, limit=6) or []):
                        sid = str(sp.get("id") or "")
                        out.append({
                            "canonical_key": f"STASH-{sid[:12].upper()}" if sid else q.upper(),
                            "title": str(sp.get("title") or ""),
                            "studio": str((sp.get("studio") or {}).get("name") or ""),
                            "release_date": str(sp.get("release_date") or ""),
                            "cover_url": str(sp.get("cover_url") or ""),
                            "source": sc.source_name,
                        })
            except Exception:
                pass
            return out

        tasks: dict[str, Any] = {}
        with ThreadPoolExecutor(max_workers=3) as pool_ex:
            if "local" in wanted_sources:
                queried.append("local")
                tasks[pool_ex.submit(_q_local)] = "local"
            if "scraper" in wanted_sources and scraper_engine is not None:
                queried.append("scraper")
                tasks[pool_ex.submit(_q_scraper)] = "scraper"
            if "open_registries" in wanted_sources and enrichment_service is not None:
                queried.append("open_registries")
                tasks[pool_ex.submit(_q_open_registries)] = "open_registries"
            for fut in as_completed(tasks):
                try:
                    hits.extend(fut.result() or [])
                except Exception:
                    pass

        # Deduplicate & attach authoritative ownership / pool / tombstone / LTX-upgradeable badges
        merged_by_ck: dict[str, dict[str, Any]] = {}
        for h in hits:
            ck = str(h.get("canonical_key") or "").strip().upper()
            if not ck:
                continue
            if ck not in merged_by_ck:
                merged_by_ck[ck] = {**h, "sources": [h.get("source") or ""]}
            else:
                if h.get("source") and h["source"] not in merged_by_ck[ck]["sources"]:
                    merged_by_ck[ck]["sources"].append(h["source"])
                if not merged_by_ck[ck].get("cover_url") and h.get("cover_url"):
                    merged_by_ck[ck]["cover_url"] = h["cover_url"]

        final_items: list[dict[str, Any]] = []
        for ck, it in list(merged_by_ck.items())[: max(1, min(100, int(limit)))]:
            if ck in owned_map:
                marks = owned_map[ck].get("marks") or []
                it["status"] = "in_library"
                it["status_label"] = "已在库"
                it["item_id"] = int(owned_map[ck]["id"])
                it["marks"] = marks
                it["can_upgrade_ltx"] = not any(m in marks for m in ("无码", "流出", "LTX"))
            elif ck in tombstones:
                it["status"] = "tombstoned"
                it["status_label"] = "墓碑已屏蔽"
                it["marks"] = []
                it["can_upgrade_ltx"] = False
            elif ck in pool_map:
                it["status"] = "in_pool"
                it["status_label"] = f"订阅池中 ({pool_map[ck]})"
                it["marks"] = []
                it["can_upgrade_ltx"] = False
            else:
                it["status"] = "new"
                it["status_label"] = "未入库"
                it["marks"] = []
                it["can_upgrade_ltx"] = False
            final_items.append(it)

        return {
            "ok": True,
            "query": q,
            "items": final_items,
            "total": len(final_items),
            "sources_queried": queried,
        }


def compute_actor_radar_progress(
    db: DatabaseManager,
    *,
    actor_name: str,
    actor_id: int = 0,
    user_id: int = 1,
    fallback_sync: str = "",
) -> dict[str, Any]:
    """Single source of truth for actor radar counts shared by ActorDetailPage & RadarPage.

    Matches `get_radar_feed` + `compat_ai_radar` identically:
    - Excludes ignored items, tombstones, and folded compilations/VR noise (unless promoted/legit).
    - Normalizes numbers via `_norm_number` so zero-padded variants never double-count.
    - Unions local `item_actors` films with matched radar owned items.
    """
    nm = str(actor_name or "").strip()
    aid = int(actor_id or 0)
    owned_by_key: dict[str, int] = {}
    owned_ids: set[int] = set()
    owned_sql, args = owned_condition(inventory_scope(db, user_id))
    with db.catalog_db() as cconn:
        for r in cconn.execute(f"SELECT id, canonical_key, number FROM catalog_items ci WHERE {owned_sql}", args):
            iid = int(r["id"])
            ck = str(r["canonical_key"] or "")
            num = str(r["number"] or "")
            if ck:
                owned_by_key[ck] = iid
                owned_by_key[_norm_number(ck)] = iid
            if num:
                owned_by_key[_norm_number(num)] = iid
        if aid <= 0 and nm:
            ar = cconn.execute(
                "SELECT id FROM actors WHERE lower(canonical_name) = lower(?) LIMIT 1",
                (nm,),
            ).fetchone()
            if ar:
                aid = int(ar["id"])
        if aid > 0:
            for (iid,) in cconn.execute(
                "SELECT ci.id FROM item_actors ia JOIN catalog_items ci ON ci.id=ia.item_id "
                f"WHERE ia.actor_id=? AND {owned_sql}", (aid, *args),
            ):
                owned_ids.add(int(iid))

    keys_lower = {k.lower() for k in (nm, str(aid) if aid > 0 else "") if k}
    missing_keys: set[str] = set()
    latest_sync = str(fallback_sync or "")
    with db.user_db() as uconn:
        tombstones = {
            str(r["canonical_key"])
            for r in uconn.execute("SELECT canonical_key FROM tombstone_ledger WHERE user_id = ?", (user_id,))
        }
        tombstones_norm = {_norm_number(k) for k in tombstones}
        f_row = uconn.execute(
            "SELECT last_sync, created_at FROM radar_follows WHERE user_id = ? AND lower(actor_key) IN (?, ?) "
            "ORDER BY created_at DESC LIMIT 1",
            (user_id, nm.lower(), str(aid)),
        ).fetchone()
        if f_row:
            latest_sync = str(f_row["last_sync"] or f_row["created_at"] or latest_sync)
        rows = uconn.execute(
            "SELECT actor_key, canonical_key, state, meta_json, updated_at FROM radar_items "
            "WHERE lower(actor_key) IN (?, ?) ORDER BY updated_at DESC",
            (nm.lower(), str(aid)),
        ).fetchall()
        for r in rows:
            if str(r["actor_key"] or "").lower() not in keys_lower:
                continue
            ck = str(r["canonical_key"] or "")
            ck_norm = _norm_number(ck) or ck
            state = str(r["state"] or "")
            if not ck or ck in tombstones or ck_norm in tombstones_norm or state == "ignored":
                continue
            try:
                meta = json.loads(r["meta_json"] or "{}")
            except Exception:
                meta = {}
            is_comp = bool(meta.get("is_compilation", state == "folded_compilation"))
            if state in ("legit", "promoted_regular") or meta.get("legit"):
                is_comp = False
            if is_comp and state != "promoted_regular":
                continue
            upd = str(r["updated_at"] or "")
            if upd and upd > latest_sync:
                latest_sync = upd
            mid = owned_by_key.get(ck) or owned_by_key.get(ck_norm)
            if mid:
                owned_ids.add(int(mid))
            else:
                missing_keys.add(ck_norm)

    owned_count = len(owned_ids)
    missing_count = len(missing_keys)
    return {
        "owned_count": owned_count,
        "missing_count": missing_count,
        "total_count": owned_count + missing_count,
        "last_sync": latest_sync,
    }
