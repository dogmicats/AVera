"""Still Vision Intelligence, Optional Multimodal ML Container Client, Visual Channels, Actor Wardrobe & Blindbox.

Design invariants (M3 P0-2):
  - ZERO process-salted `hash()` fake vectors.
  - When an optional external multimodal ML container (`ml_base_url`: Immich ML / OpenAI-compatible `/v1/embeddings`)
    is configured, computes and stores real L2-normalized float32 CLIP/SigLIP image & text embeddings.
  - In zero-ML degraded mode (no `ml_base_url`), uses strict deterministic keyword/tag/mood matching so unrelated
    or empty-shell films (e.g. `REMUX-303`) ALWAYS score 0.0 and are NEVER falsely recalled.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import struct
from pathlib import Path
from typing import Any

import httpx

from server.ai.palette import PaletteService, classify_palette_mood
from server.config import ProxyRouter, mask_secret
from server.db.connection import DatabaseManager, utc_now_iso
from server.db.text_norm import norm_query
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount

# 14 curated preset Visual Channels (DESIGN_AI_EXPERIENCE.md §5.3)
PRESET_VISUAL_CHANNELS: list[dict[str, Any]] = [
    {"id": "stockings", "name": "黑丝与高跟", "keywords": ["黑丝", "丝袜", "パンスト", "美腿", "高跟"], "mood": "rose"},
    {"id": "glasses_ol", "name": "眼镜与白衬衫", "keywords": ["眼镜", "眼鏡", "白衬衫", "职场", "OL", "女教师", "女秘书"], "mood": "cool"},
    {"id": "warm_home", "name": "暖光居家", "keywords": ["人妻", "居家", "温柔", "治愈", "新婚", "家庭"], "mood": "warm"},
    {"id": "neon_night", "name": "霓虹夜景", "keywords": ["夜", "酒店", "旅馆", "出差", "约会"], "mood": "neon"},
    {"id": "school_uniform", "name": "制服校园", "keywords": ["制服", "学生", "大学生", "校园", "清纯"], "mood": "cool"},
    {"id": "yukata_kimono", "name": "浴衣与和服", "keywords": ["和服", "浴衣", "温泉", "着物", "古风"], "mood": "warm"},
    {"id": "maid_cos", "name": "女仆与侍奉", "keywords": ["女仆", "メイド", "角色扮演", "COS", "兔女郎"], "mood": "rose"},
    {"id": "tokusatsu_suit", "name": "特摄与战衣", "keywords": ["特摄", "战衣破坏", "战斗堕落", "漆皮长靴", "面罩战损", "GIGA"], "mood": "neon"},
    {"id": "slender_grace", "name": "纤细高挑美学", "keywords": ["纤细", "高挑", "美腿", "美乳", "美少女"], "mood": "rose"},
    {"id": "rain_wet", "name": "湿身与雨夜", "keywords": ["雨", "湿", "汗", "温泉", "潮吹", "水着"], "mood": "cool"},
    {"id": "drama_tension", "name": "禁忌戏剧张力", "keywords": ["剧情", "NTR", "隐瞒", "反转", "禁忌", "出轨"], "mood": "neon"},
    {"id": "sweet_romance", "name": "纯爱高甜特写", "keywords": ["纯爱", "约会", "甜", "单体作品", "美少女"], "mood": "warm"},
    {"id": "sport_active", "name": "运动与活力", "keywords": ["运动", "健身", "竞泳", "泳装", "汗"], "mood": "cool"},
    {"id": "mature_elegance", "name": "熟韵与礼服", "keywords": ["人妻", "熟女", "痴女", "女上司", "礼服"], "mood": "rose"},
]

WARDROBE_GROUPS: list[tuple[str, list[str]]] = [
    ("职场 OL", ["职场", "OL", "女上司", "女秘书", "スーツ"]),
    ("制服校园", ["制服", "学生", "大学生", "校园"]),
    ("眼镜反差", ["眼镜", "眼鏡", "女教师"]),
    ("丝袜高跟", ["黑丝", "丝袜", "パンスト", "美腿"]),
    ("和服浴衣", ["和服", "浴衣", "着物", "温泉"]),
    ("特摄战衣", ["战衣破坏", "漆皮长靴", "特摄", "面罩战损"]),
    ("居家温柔", ["人妻", "居家", "新婚", "温柔"]),
]

_MOOD_ONLY_WORDS: dict[str, str] = {
    "暖光": "warm",
    "暖黄": "warm",
    "暖色调": "warm",
    "冷蓝": "cool",
    "冷光": "cool",
    "清冷": "cool",
    "霓虹": "neon",
    "暗夜": "neon",
    "柔粉": "rose",
}


def l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm <= 1e-12:
        return []
    return [float(x) / norm for x in vec]


def cosine_sim(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def pack_embedding(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def unpack_embedding(blob: bytes) -> list[float]:
    if not blob or len(blob) % 4 != 0:
        return []
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob))


class VisionIntelligenceService:
    """Powers Still indexing/dedupe (real ML container or strict deterministic fallback), Channels, Wardrobe & Blindbox."""

    def __init__(
        self,
        db: DatabaseManager,
        palettes: PaletteService,
        *,
        proxy_router: ProxyRouter | None = None,
        default_ml_base_url: str = "",
        default_ml_model: str = "ViT-B-32",
        default_ml_api_key: str = "",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.palettes = palettes
        self.proxy_router = proxy_router
        self._default_ml_base_url = default_ml_base_url.strip().rstrip("/")
        self._default_ml_model = default_ml_model.strip() or "ViT-B-32"
        self._default_ml_api_key = default_ml_api_key.strip()
        self._transport = transport
        self.image_url_fn: Any = None
        self._seed_visual_channels()

    def _pub_url(self, raw: str) -> str:
        s = (raw or "").strip()
        if not s:
            return ""
        return str(self.image_url_fn(s)) if callable(self.image_url_fn) else s

    def _seed_visual_channels(self) -> None:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            for ch in PRESET_VISUAL_CHANNELS:
                uconn.execute(
                    "INSERT OR IGNORE INTO visual_channels(slug, name, prompt_text, is_preset, created_at) VALUES(?,?,?,1,?)",
                    (ch["id"], ch["name"], " ".join(ch["keywords"]), now),
                )

    # ------------------------------------------------------------------
    # Optional External Multimodal ML Container (Immich ML / OpenAI-compatible)
    # ------------------------------------------------------------------

    def get_ml_config(self, *, include_secret: bool = False) -> dict[str, Any]:
        cfg = {
            "ml_base_url": self._default_ml_base_url,
            "protocol": "auto",  # auto | openai | immich
            "model": self._default_ml_model,
            "api_key": self._default_ml_api_key,
        }
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT value_json FROM app_settings WHERE key = 'ml_vision'").fetchone()
        if row:
            try:
                saved = json.loads(row["value_json"] or "{}")
                if saved.get("ml_base_url") is not None:
                    cfg["ml_base_url"] = str(saved["ml_base_url"]).strip().rstrip("/")
                if saved.get("protocol"):
                    cfg["protocol"] = str(saved["protocol"]).strip()
                if saved.get("model"):
                    cfg["model"] = str(saved["model"]).strip()
                if saved.get("api_key"):
                    cfg["api_key"] = str(saved["api_key"]).strip()
            except Exception:
                pass
        cfg["enabled"] = bool(cfg["ml_base_url"])
        if not include_secret:
            cfg["has_api_key"] = bool(cfg["api_key"])
            cfg["api_key_masked"] = mask_secret(cfg["api_key"])
            cfg.pop("api_key", None)
        return cfg

    def save_ml_config(
        self,
        *,
        ml_base_url: str | None = None,
        protocol: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        cur = self.get_ml_config(include_secret=True)
        if ml_base_url is not None:
            cur["ml_base_url"] = ml_base_url.strip().rstrip("/")
        if protocol is not None and protocol in ("auto", "openai", "immich"):
            cur["protocol"] = protocol
        if model is not None and model.strip():
            cur["model"] = model.strip()
        if api_key is not None and api_key.strip():
            cur["api_key"] = api_key.strip()
        payload = {
            "ml_base_url": cur["ml_base_url"],
            "protocol": cur["protocol"],
            "model": cur["model"],
            "api_key": cur["api_key"],
        }
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                "VALUES('ml_vision', ?, 1, ?)",
                (json.dumps(payload, ensure_ascii=False), utc_now_iso()),
            )
        return self.get_ml_config(include_secret=False)

    def _ml_client_kwargs(self, url: str) -> dict[str, Any]:
        kw: dict[str, Any] = {"timeout": 15.0}
        if self._transport is not None:
            kw["transport"] = self._transport
        elif self.proxy_router is not None:
            _ch, px = self.proxy_router.resolve(url, channel="ai_proxy")
            kw["trust_env"] = False
            if px:
                kw["proxy"] = px
        return kw

    def _extract_embedding_from_json(self, data: Any) -> list[float]:
        if isinstance(data, dict):
            # OpenAI-compatible {"data": [{"embedding": [...]}]}
            if isinstance(data.get("data"), list) and data["data"]:
                emb = data["data"][0].get("embedding")
                if isinstance(emb, list) and emb:
                    return l2_normalize([float(x) for x in emb])
            # Immich ML {"clip": [...]} or {"clip": "[...]"}
            clip = data.get("clip")
            if isinstance(clip, str):
                try:
                    clip = json.loads(clip)
                except Exception:
                    clip = None
            if isinstance(clip, list) and clip:
                return l2_normalize([float(x) for x in clip])
            # Generic {"embedding": [...]}
            if isinstance(data.get("embedding"), list) and data["embedding"]:
                return l2_normalize([float(x) for x in data["embedding"]])
        return []

    def embed_text_via_ml(self, text: str) -> list[float]:
        cfg = self.get_ml_config(include_secret=True)
        base = cfg["ml_base_url"]
        if not base or not text.strip():
            return []
        headers = {"Content-Type": "application/json"}
        if cfg["api_key"]:
            headers["Authorization"] = f"Bearer {cfg['api_key']}"

        proto = cfg["protocol"]
        try:
            if proto in ("immich",):
                url = f"{base}/predict"
                body = {"entries": json.dumps({"clip": {"textual": {"modelName": cfg["model"]}}}), "text": text}
                with httpx.Client(**self._ml_client_kwargs(url)) as client:
                    r = client.post(url, data=body)
                if r.status_code == 200:
                    return self._extract_embedding_from_json(r.json())
                return []

            # OpenAI-compatible `/v1/embeddings` (default & auto primary)
            url = f"{base}/v1/embeddings" if not base.endswith("/v1/embeddings") else base
            with httpx.Client(**self._ml_client_kwargs(url)) as client:
                r = client.post(url, headers=headers, json={"model": cfg["model"], "input": text})
                if r.status_code == 200:
                    vec = self._extract_embedding_from_json(r.json())
                    if vec:
                        return vec
                if proto == "auto":
                    # Auto-fallback to Immich ML `/predict`
                    imm_url = f"{base}/predict"
                    r2 = client.post(
                        imm_url,
                        data={"entries": json.dumps({"clip": {"textual": {"modelName": cfg["model"]}}}), "text": text},
                    )
                    if r2.status_code == 200:
                        return self._extract_embedding_from_json(r2.json())
        except Exception:
            return []
        return []

    def embed_image_via_ml(self, still_ref: str) -> list[float]:
        cfg = self.get_ml_config(include_secret=True)
        base = cfg["ml_base_url"]
        if not base or not still_ref:
            return []

        raw_bytes: bytes | None = None
        if not still_ref.startswith(("http://", "https://")):
            _ckeys, cloud_roots = get_cloud_mount_scope(self.db)
            if is_path_on_cloud_mount(still_ref, cloud_roots):
                # Anti-ban guard: NEVER pull raw still files directly from a CD2/Rclone cloud mount during warmup
                return []
            p = Path(still_ref)
            if p.is_file():
                try:
                    raw_bytes = p.read_bytes()
                except OSError:
                    raw_bytes = None
        if not raw_bytes and not still_ref.startswith(("http://", "https://")):
            return []

        headers: dict[str, str] = {}
        if cfg["api_key"]:
            headers["Authorization"] = f"Bearer {cfg['api_key']}"

        proto = cfg["protocol"]
        try:
            if proto == "immich" and raw_bytes:
                url = f"{base}/predict"
                with httpx.Client(**self._ml_client_kwargs(url)) as client:
                    r = client.post(
                        url,
                        data={"entries": json.dumps({"clip": {"visual": {"modelName": cfg["model"]}}})},
                        files={"image": ("still.webp", raw_bytes, "image/webp")},
                    )
                if r.status_code == 200:
                    return self._extract_embedding_from_json(r.json())
                return []

            # OpenAI-compatible multimodal embedding payload (base64 data URI or image URL)
            img_input = (
                f"data:image/webp;base64,{base64.b64encode(raw_bytes).decode('ascii')}"
                if raw_bytes
                else still_ref
            )
            url = f"{base}/v1/embeddings" if not base.endswith("/v1/embeddings") else base
            with httpx.Client(**self._ml_client_kwargs(url)) as client:
                r = client.post(
                    url,
                    headers={**headers, "Content-Type": "application/json"},
                    json={"model": cfg["model"], "input": [{"type": "image_url", "image_url": {"url": img_input}}]},
                )
                if r.status_code == 200:
                    vec = self._extract_embedding_from_json(r.json())
                    if vec:
                        return vec
                if proto == "auto" and raw_bytes:
                    r2 = client.post(
                        f"{base}/predict",
                        data={"entries": json.dumps({"clip": {"visual": {"modelName": cfg["model"]}}})},
                        files={"image": ("still.webp", raw_bytes, "image/webp")},
                    )
                    if r2.status_code == 200:
                        return self._extract_embedding_from_json(r2.json())
        except Exception:
            return []
        return []

    # ------------------------------------------------------------------
    # Still Indexing & Visual Channel Recall
    # ------------------------------------------------------------------

    def index_item_stills(self, canonical_key: str) -> dict[str, Any]:
        """Index official extrafanart stills: real ML vectors if `ml_base_url` configured, else strict metadata-only."""
        with self.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT canonical_key, title, actors_json, tags_json, extrafanart_json FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
        if not row:
            return {"ok": False, "canonical_key": canonical_key, "indexed": 0}

        stills = [u for u in json.loads(row["extrafanart_json"] or "[]") if u]
        tags = json.loads(row["tags_json"] or "[]")
        pal = self.palettes.get_or_extract(canonical_key)
        mood = pal.get("mood", "rose")
        ml_cfg = self.get_ml_config(include_secret=False)
        ml_enabled = bool(ml_cfg["enabled"])
        now = utc_now_iso()

        kept_vecs: list[list[float]] = []
        indexed = 0
        embedded = 0
        deduped = 0

        with self.db.user_db() as uconn:
            for idx, url in enumerate(stills[:20]):
                sfw_score = 0.85 if idx < 2 else (0.55 if idx < 5 else 0.25)
                if ml_enabled:
                    vec = self.embed_image_via_ml(url)
                    if vec:
                        if any(cosine_sim(vec, kv) > 0.96 for kv in kept_vecs):
                            deduped += 1
                            continue
                        kept_vecs.append(vec)
                        uconn.execute(
                            "INSERT INTO still_embeddings(canonical_key, still_ref, model, vector_blob, updated_at) "
                            "VALUES(?, ?, ?, ?, ?) "
                            "ON CONFLICT(canonical_key, still_ref) DO UPDATE SET model=excluded.model, "
                            "vector_blob=excluded.vector_blob, updated_at=excluded.updated_at",
                            (canonical_key, url, ml_cfg["model"], pack_embedding(vec), now),
                        )
                        embedded += 1

                attrs = {
                    "mood": mood,
                    "tags": tags[:10],
                    "sfw_score": sfw_score,
                    "aspect_ratio": 1.5,
                    "is_portrait": False,
                    "quality_score": round(0.7 + (1.0 / (idx + 2)), 3),
                }
                uconn.execute(
                    "INSERT INTO still_attrs(canonical_key, still_ref, attrs_json, updated_at) "
                    "VALUES(?, ?, ?, ?) "
                    "ON CONFLICT(canonical_key, still_ref) DO UPDATE SET attrs_json=excluded.attrs_json, updated_at=excluded.updated_at",
                    (canonical_key, url, json.dumps(attrs, ensure_ascii=False), now),
                )
                indexed += 1

        return {
            "ok": True,
            "canonical_key": canonical_key,
            "mode": "ml_embeddings" if ml_enabled else "keyword_only",
            "indexed": indexed,
            "embedded": embedded,
            "deduped": deduped,
        }

    def list_visual_channels(self) -> list[dict[str, Any]]:
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT id, slug, name, prompt_text AS prompt, is_preset, created_at FROM visual_channels ORDER BY is_preset DESC, id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def create_custom_channel(self, name: str, prompt: str) -> dict[str, Any]:
        nm = (name or "").strip()
        pr = (prompt or "").strip()
        if not nm or not pr:
            raise ValueError("请填写视觉频道名称与描述词")
        now = utc_now_iso()
        slug = "custom-" + hashlib.sha256(f"{nm}|{now}".encode("utf-8")).hexdigest()[:10]
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "INSERT INTO visual_channels(slug, name, prompt_text, is_preset, created_at) VALUES(?,?,?,0,?)",
                (slug, nm, pr, now),
            )
            cid = int(cur.lastrowid)
        return {"ok": True, "id": cid, "slug": slug, "name": nm, "prompt": pr, "is_preset": 0}

    def query_visual_channel(
        self, prompt_or_channel: str, *, limit: int = 24, allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        """Visual channel recall: true ML cosine when `ml_base_url` is configured, else strict deterministic matching."""
        raw_q = (prompt_or_channel or "").strip()
        preset = next(
            (c for c in PRESET_VISUAL_CHANNELS if c["id"] == raw_q or c["name"] == raw_q),
            None,
        )
        raw_terms = list(preset["keywords"]) if preset else [w for w in re.split(r"[\s,，、/]+", raw_q) if w]
        target_mood = preset["mood"] if preset else ""
        keywords: list[str] = []
        for t in raw_terms:
            if not preset and t in _MOOD_ONLY_WORDS:
                target_mood = target_mood or _MOOD_ONLY_WORDS[t]
            else:
                keywords.append(t)

        # Check optional real ML container embeddings
        ml_cfg = self.get_ml_config(include_secret=False)
        q_vec = self.embed_text_via_ml(" ".join(raw_terms)) if ml_cfg["enabled"] else []
        emb_by_ck: dict[str, list[list[float]]] = {}
        with self.db.user_db() as uconn:
            pal_map = {
                r["canonical_key"]: r["dominant"]
                for r in uconn.execute("SELECT canonical_key, dominant FROM media_palettes").fetchall()
            }
            if q_vec:
                for er in uconn.execute(
                    "SELECT canonical_key, vector_blob FROM still_embeddings WHERE model != 'avera-lite-v1'"
                ).fetchall():
                    vec = unpack_embedding(er["vector_blob"])
                    if vec and len(vec) == len(q_vec):
                        emb_by_ck.setdefault(er["canonical_key"], []).append(vec)

        with self.db.catalog_db() as cconn:
            # Scan full catalog (ZERO hardcoded LIMIT 300 cutoff!) so 10k-film libraries recall deeply
            items = cconn.execute(
                "SELECT id, canonical_key, number, title, plot, actors_json, tags_json, poster_path, extrafanart_json "
                "FROM catalog_items ORDER BY updated_at DESC"
            ).fetchall()
            if allowed_library_keys is not None:
                allowed_ids = {
                    int(s["item_id"]) for s in cconn.execute("SELECT item_id, library_key FROM catalog_sources")
                    if str(s["library_key"] or "") in allowed_library_keys
                }
                items = [r for r in items if int(r["id"]) in allowed_ids]

        scored: list[tuple[float, dict[str, Any]]] = []
        norm_kws = [norm_query(kw) for kw in keywords if kw.strip()]
        used_ml = bool(q_vec and emb_by_ck)

        for r in items:
            ck = r["canonical_key"]
            tags = json.loads(r["tags_json"] or "[]")
            actors = json.loads(r["actors_json"] or "[]")
            stills = json.loads(r["extrafanart_json"] or "[]")
            hay_norm = norm_query(f"{r['title']} {r['plot']} {' '.join(tags)} {' '.join(actors)}")
            kw_hits = sum(1 for nkw in norm_kws if nkw and nkw in hay_norm)
            mood = classify_palette_mood(pal_map.get(ck, "")) if ck in pal_map else ""

            ml_sim = 0.0
            if used_ml and ck in emb_by_ck:
                ml_sim = max(cosine_sim(q_vec, v) for v in emb_by_ck[ck])

            # Strict anti-false-positive gating:
            # - If ML returned a strong cosine hit (>= 0.22), allow ML recall.
            # - Otherwise in deterministic keyword/mood mode, require at least 1 real keyword hit when keywords exist
            #   (or an exact mood match when query is mood-only). Empty-shell items ALWAYS score 0.0!
            score = 0.0
            if kw_hits > 0:
                score += kw_hits * 3.0
                if target_mood and mood == target_mood:
                    score += 1.0
            elif not norm_kws and target_mood and mood == target_mood:
                score += 2.0

            if ml_sim >= 0.22:
                score += ml_sim * 5.0

            if score > 0.0:
                scored.append((
                    score,
                    {
                        "id": int(r["id"]),
                        "canonical_key": ck,
                        "number": r["number"],
                        "title": r["title"],
                        "actors": actors[:3],
                        "tags": tags[:6],
                        "mood": mood or "rose",
                        "still_preview": self._pub_url(stills[0]) if stills else "",
                        "still_count": len(stills),
                        "match_score": round(score, 2),
                        "ml_similarity": round(ml_sim, 3) if used_ml else None,
                    },
                ))

        scored.sort(key=lambda x: -x[0])
        return {
            "ok": True,
            "mode": "ml_embeddings" if used_ml else "keyword_deterministic",
            "channel": preset["name"] if preset else raw_q,
            "keywords": keywords,
            "items": [x[1] for x in scored[:limit]],
            "total": len(scored),
        }

    def actor_universe(self, actor_name: str) -> dict[str, Any]:
        """Living Actor Universe: career span, co-stars graph, and Wardrobe Showcase (hides <2-item groups)."""
        with self.db.catalog_db() as cconn:
            arow = cconn.execute(
                "SELECT * FROM actors WHERE canonical_name = ? OR aliases_json LIKE ?",
                (actor_name, f'%"{actor_name}"%'),
            ).fetchone()
            canon = arow["canonical_name"] if arow else actor_name
            aliases = json.loads(arow["aliases_json"] or "[]") if arow else []
            films = cconn.execute(
                "SELECT id, canonical_key, number, title, actors_json, tags_json, release_date, poster_path, fanart_path, extrafanart_json "
                "FROM catalog_items WHERE actors_json LIKE ? ORDER BY release_date DESC",
                (f'%"{canon}"%',),
            ).fetchall()

        costars: dict[str, int] = {}
        years: list[int] = []
        wardrobe_buckets: dict[str, list[dict[str, Any]]] = {name: [] for name, _ in WARDROBE_GROUPS}

        film_cards = []
        for f in films:
            actors = json.loads(f["actors_json"] or "[]")
            tags = json.loads(f["tags_json"] or "[]")
            stills = json.loads(f["extrafanart_json"] or "[]")
            rel = str(f["release_date"] or "")
            if len(rel) >= 4 and rel[:4].isdigit():
                years.append(int(rel[:4]))
            for a in actors:
                if a != canon:
                    costars[a] = costars.get(a, 0) + 1
            hay = norm_query(f"{f['title']} {' '.join(tags)}")
            for w_name, kws in WARDROBE_GROUPS:
                if any(norm_query(k) in hay for k in kws):
                    wardrobe_buckets[w_name].append({
                        "id": int(f["id"]),
                        "number": str(f["number"] or f["canonical_key"]),
                        "canonical_key": f["canonical_key"],
                        "title": f["title"],
                        "still_url": self._pub_url((stills[0] if stills else "") or f["fanart_path"] or f["poster_path"] or ""),
                    })
            film_cards.append({
                "id": int(f["id"]),
                "canonical_key": f["canonical_key"],
                "number": f["number"],
                "title": f["title"],
                "release_date": rel,
                "tags": tags[:6],
                "still_count": len(stills),
            })

        # DESIGN_AI_EXPERIENCE.md §5.2: hide wardrobe groups with fewer than 2 items
        wardrobe = []
        for name, items in wardrobe_buckets.items():
            if len(items) < 2:
                continue
            previews = list(dict.fromkeys(i["still_url"] for i in items if i["still_url"]))[:4]
            wardrobe.append({"label": name, "count": len(items), "items": items[:8],
                             "cover": previews[0] if previews else "", "preview_urls": previews})
        top_costars = [
            {"name": k, "shared_films": v}
            for k, v in sorted(costars.items(), key=lambda x: -x[1])[:8]
        ]
        return {
            "ok": True,
            "canonical_name": canon,
            "aliases": aliases,
            "film_count": len(film_cards),
            "career_span": {"from_year": min(years), "to_year": max(years)} if years else None,
            "costars": top_costars,
            "wardrobe": wardrobe,
            "films": film_cards,
        }

    @staticmethod
    def parse_image_size(blob: bytes) -> tuple[int, int] | None:
        """Inherited legacy core/image.py zero-decode header parser for PNG / JPEG / WebP (first 128KB)."""
        if not blob or len(blob) < 16:
            return None
        try:
            if blob[:8] == b"\x89PNG\r\n\x1a\n" and len(blob) >= 24:
                return int.from_bytes(blob[16:20], "big"), int.from_bytes(blob[20:24], "big")
            if blob[:2] == b"\xff\xd8":
                i = 2
                n = len(blob)
                while i + 9 < n:
                    if blob[i] != 0xFF:
                        i += 1
                        continue
                    while i < n and blob[i] == 0xFF:
                        i += 1
                    if i >= n:
                        break
                    marker = blob[i]
                    i += 1
                    if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        if i + 7 <= n:
                            return int.from_bytes(blob[i + 5 : i + 7], "big"), int.from_bytes(blob[i + 3 : i + 5], "big")
                        return None
                    if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                        continue
                    if i + 2 > n:
                        break
                    seg_len = int.from_bytes(blob[i : i + 2], "big")
                    if seg_len < 2:
                        break
                    i += seg_len
                return None
            if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP" and len(blob) >= 30:
                fmt = blob[12:16]
                if fmt == b"VP8X":
                    return (
                        1 + int.from_bytes(blob[24:27], "little"),
                        1 + int.from_bytes(blob[27:30], "little"),
                    )
                if fmt == b"VP8 ":
                    return (
                        int.from_bytes(blob[26:28], "little") & 0x3FFF,
                        int.from_bytes(blob[28:30], "little") & 0x3FFF,
                    )
                if fmt == b"VP8L":
                    bits = int.from_bytes(blob[21:25], "little")
                    return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        except Exception:
            return None
        return None

    def probe_image_dims(self, ref: str, *, allow_remote: bool = True) -> tuple[int, int] | None:
        """Probe image (w, h) using at most 128KB header bytes (local or HTTP Range), cached in still_attrs."""
        if not ref:
            return None
        # Check cache in still_attrs
        with self.db.user_db() as uconn:
            cached = uconn.execute(
                "SELECT attrs_json FROM still_attrs WHERE still_ref = ? LIMIT 1", (ref,)
            ).fetchone()
        if cached:
            try:
                at = json.loads(cached["attrs_json"] or "{}")
                if at.get("w") and at.get("h"):
                    return int(at["w"]), int(at["h"])
            except Exception:
                pass

        blob: bytes | None = None
        if not ref.startswith(("http://", "https://")):
            _ckeys, cloud_roots = get_cloud_mount_scope(self.db)
            if not is_path_on_cloud_mount(ref, cloud_roots):
                p = Path(ref)
                if p.is_file():
                    try:
                        with p.open("rb") as fh:
                            blob = fh.read(131072)
                    except OSError:
                        blob = None
        elif allow_remote:
            try:
                kw: dict[str, Any] = {"timeout": 6.0, "follow_redirects": True}
                if self._transport is not None:
                    kw["transport"] = self._transport
                elif self.proxy_router is not None:
                    _ch, px = self.proxy_router.resolve(ref, channel="scraper_proxy")
                    kw["trust_env"] = False
                    if px:
                        kw["proxy"] = px
                with httpx.Client(**kw) as client:
                    r = client.get(ref, headers={"Range": "bytes=0-131071"})
                if r.status_code in (200, 206):
                    blob = r.content[:131072]
            except Exception:
                blob = None

        dims = self.parse_image_size(blob) if blob else None
        if dims and dims[0] > 0 and dims[1] > 0:
            now = utc_now_iso()
            with self.db.user_db() as uconn:
                uconn.execute(
                    "INSERT INTO still_attrs(canonical_key, still_ref, attrs_json, updated_at) "
                    "VALUES('_dims', ?, ?, ?) "
                    "ON CONFLICT(canonical_key, still_ref) DO UPDATE SET attrs_json=excluded.attrs_json, updated_at=excluded.updated_at",
                    (ref, json.dumps({"w": dims[0], "h": dims[1]}), now),
                )
            return dims
        return None

    def build_contrast_blindbox(
        self,
        *,
        limit: int = 12,
        actor: str = "",
        probe_remote: bool = False,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Dual-Side Contrast Blindbox: forbids single-image self-pairing & matches real aspect ratio via 128KB probe."""
        import random

        with self.db.catalog_db() as cconn:
            if actor:
                rows = list(cconn.execute(
                    "SELECT id, canonical_key, number, title, actors_json, poster_path, fanart_path, extrafanart_json "
                    "FROM catalog_items WHERE actors_json LIKE ? ORDER BY release_date DESC, updated_at DESC",
                    (f'%"{actor}"%',),
                ).fetchall())
            else:
                rows = list(cconn.execute(
                    "SELECT id, canonical_key, number, title, actors_json, poster_path, fanart_path, extrafanart_json "
                    "FROM catalog_items ORDER BY updated_at DESC"
                ).fetchall())
            avatar_map = {
                str(a["canonical_name"]): str(a["avatar_path"])
                for a in cconn.execute("SELECT canonical_name, avatar_path FROM actors WHERE avatar_path != ''").fetchall()
            }

        if refresh and len(rows) > 1:
            random.shuffle(rows)

        with self.db.user_db() as uconn:
            photo_map: dict[str, list[str]] = {}
            for r in uconn.execute("SELECT actor_key, file_path FROM actor_photos ORDER BY id DESC").fetchall():
                photo_map.setdefault(r["actor_key"], []).append(r["file_path"])
            for r in uconn.execute("SELECT actor_key, url FROM actor_gallery ORDER BY id DESC").fetchall():
                if r["url"]:
                    photo_map.setdefault(str(r["actor_key"]), []).append(str(r["url"]))

        pairs: list[dict[str, Any]] = []
        for r in rows:
            if len(pairs) >= limit:
                break
            actors = json.loads(r["actors_json"] or "[]")
            stills = [u for u in json.loads(r["extrafanart_json"] or "[]") if u]
            actor_primary = actor or (actors[0] if actors else "")

            front_cands: list[tuple[str, str]] = []
            for p in photo_map.get(actor_primary, []):
                front_cands.append(("sfw_photo", p))
            if r["poster_path"]:
                front_cands.append(("sfw_poster", str(r["poster_path"])))
            if r["fanart_path"]:
                front_cands.append(("sfw_fanart", str(r["fanart_path"])))
            if avatar_map.get(actor_primary):
                front_cands.append(("sfw_avatar", avatar_map[actor_primary]))
            if stills:
                front_cands.append(("sfw_ambient", stills[0]))

            back_cands = list(reversed(stills))
            if refresh and len(back_cands) > 1:
                random.shuffle(back_cands)
            if not front_cands or not back_cands:
                continue

            best_pair: tuple[float, str, str, str, tuple[int, int] | None, tuple[int, int] | None, float] | None = None
            for f_kind, f_url in front_cands[:3]:
                f_dims = self.probe_image_dims(f_url, allow_remote=probe_remote)
                f_ar = (f_dims[0] / float(f_dims[1])) if f_dims else None
                for b_url in back_cands[:4]:
                    # Strictly FORBID single-image self-pairing!
                    if b_url == f_url:
                        continue
                    b_dims = self.probe_image_dims(b_url, allow_remote=probe_remote)
                    b_ar = (b_dims[0] / float(b_dims[1])) if b_dims else None
                    if f_ar is not None and b_ar is not None:
                        diff = abs(f_ar - b_ar)
                        # Reject mismatched portrait vs landscape pairings (e.g. 0.67 vs 1.78)
                        if diff > 0.55:
                            continue
                        ar_use = round((f_ar + b_ar) / 2.0, 3)
                    else:
                        diff = 0.25
                        ar_use = round(f_ar or b_ar or 1.5, 3)
                    if best_pair is None or diff < best_pair[0]:
                        best_pair = (diff, f_kind, f_url, b_url, f_dims, b_dims, ar_use)

            if best_pair is None:
                continue
            _diff, f_kind, front_url, back_url, f_dims, b_dims, ar_use = best_pair
            pairs.append({
                "id": int(r["id"]),
                "canonical_key": r["canonical_key"],
                "number": r["number"],
                "title": r["title"],
                "actor": actor_primary,
                "aspect_ratio": ar_use,
                "front": {"kind": f_kind, "url": self._pub_url(front_url), "dims": list(f_dims) if f_dims else None},
                "back": {"kind": "nsfw_still", "url": self._pub_url(back_url), "dims": list(b_dims) if b_dims else None},
            })
        return {"ok": True, "items": pairs, "total": len(pairs)}

    # ------------------------------------------------------------------
    # P0-9: Vision Status, Async Local Backfill & Similar-Still Search
    # ------------------------------------------------------------------

    def vision_status(self) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            emb_cnt = int(uconn.execute("SELECT COUNT(*) FROM still_embeddings").fetchone()[0])
            attr_cnt = int(uconn.execute("SELECT COUNT(*) FROM still_attrs").fetchone()[0])
        with self.db.catalog_db() as cconn:
            with_stills = int(
                cconn.execute("SELECT COUNT(*) FROM catalog_items WHERE extrafanart_json != '[]' AND extrafanart_json != ''").fetchone()[0]
            )
        ml_cfg = self.get_ml_config(include_secret=False)
        bf = getattr(self, "_vision_bf_state", None) or {
            "running": False, "total": 0, "done": 0, "indexed": 0, "skipped_cloud": 0, "errors": 0,
        }
        return {
            "ok": True,
            "ml_enabled": bool(ml_cfg.get("ml_base_url")),
            "ml_model": ml_cfg.get("model", ""),
            "indexed_embeddings": emb_cnt,
            "indexed_attrs": attr_cnt,
            "catalog_items_with_stills": with_stills,
            "backfill": bf,
        }

    def start_vision_backfill(self, *, limit: int = 50, stop: bool = False) -> dict[str, Any]:
        import threading

        if stop:
            ev = getattr(self, "_vision_bf_stop", None)
            if ev is not None:
                ev.set()
            return {"ok": True, "stop_requested": True, **self.vision_status()}
        if getattr(self, "_vision_bf_running", False):
            return {"ok": True, "already_running": True, **self.vision_status()}

        self._vision_bf_stop = threading.Event()
        self._vision_bf_running = True
        self._vision_bf_state: dict[str, Any] = {
            "running": True, "total": 0, "done": 0, "indexed": 0, "skipped_cloud": 0, "errors": 0,
        }
        lim = max(1, min(500, int(limit or 50)))

        from server.media.cloud_guard import get_cloud_mount_scope

        cloud_keys, _cloud_roots = get_cloud_mount_scope(self.db)
        with self.db.catalog_db() as cconn:
            cloud_item_ids: set[int] = set()
            if cloud_keys:
                ph = ",".join("?" * len(cloud_keys))
                cloud_item_ids = {
                    int(r[0])
                    for r in cconn.execute(f"SELECT DISTINCT item_id FROM catalog_sources WHERE library_key IN ({ph})", tuple(cloud_keys))
                }
            rows = cconn.execute(
                "SELECT id, canonical_key, extrafanart_json FROM catalog_items "
                "WHERE extrafanart_json != '[]' AND extrafanart_json != '' ORDER BY id DESC"
            ).fetchall()

        targets: list[tuple[str, list[str]]] = []
        skipped_cloud = 0
        for r in rows:
            if int(r["id"]) in cloud_item_ids:
                skipped_cloud += 1
                continue
            stills = [str(u) for u in json.loads(r["extrafanart_json"] or "[]") if u]
            if stills:
                targets.append((str(r["canonical_key"]), stills[:6]))
            if len(targets) >= lim:
                break
        self._vision_bf_state["total"] = len(targets)
        self._vision_bf_state["skipped_cloud"] = skipped_cloud

        def _worker() -> None:
            try:
                for ck, stills in targets:
                    if self._vision_bf_stop.is_set():
                        break
                    try:
                        for su in stills:
                            if self._vision_bf_stop.is_set():
                                break
                            self.probe_image_dims(su, allow_remote=False)
                        res = self.index_item_stills(ck)
                        if res.get("ok"):
                            self._vision_bf_state["indexed"] += int(res.get("indexed") or 0)
                    except Exception:
                        self._vision_bf_state["errors"] += 1
                    self._vision_bf_state["done"] += 1
            finally:
                self._vision_bf_running = False
                self._vision_bf_state["running"] = False

        threading.Thread(target=_worker, name="avera-vision-backfill", daemon=True).start()
        return {"ok": True, **self.vision_status()}

    def find_similar_stills(
        self,
        *,
        still_url: str = "",
        canonical_key: str = "",
        limit: int = 12,
    ) -> dict[str, Any]:
        """Find visually/palette-similar stills across the full catalog (P0-9)."""
        lim = max(1, min(40, int(limit or 12)))
        target_vec: list[float] | None = None
        target_tags: set[str] = set()
        target_mood = ""
        target_ck = (canonical_key or "").strip()

        def _decode_vec(blob: Any) -> list[float] | None:
            if not blob:
                return None
            if isinstance(blob, (bytes, bytearray, memoryview)):
                vec = unpack_embedding(bytes(blob))
                return vec if vec else None
            return None

        with self.db.user_db() as uconn:
            if still_url:
                er = uconn.execute(
                    "SELECT canonical_key, vector_blob FROM still_embeddings WHERE still_ref = ? LIMIT 1",
                    (still_url.strip(),),
                ).fetchone()
                if er:
                    target_ck = target_ck or str(er["canonical_key"])
                    target_vec = _decode_vec(er["vector_blob"])
            if target_vec is None and target_ck:
                er = uconn.execute(
                    "SELECT vector_blob FROM still_embeddings WHERE canonical_key = ? LIMIT 1",
                    (target_ck,),
                ).fetchone()
                if er:
                    target_vec = _decode_vec(er["vector_blob"])
            all_embs = uconn.execute("SELECT canonical_key, still_ref, vector_blob FROM still_embeddings").fetchall()
            pal_map = {str(r["canonical_key"]): str(r["dominant"] or "") for r in uconn.execute("SELECT canonical_key, dominant FROM media_palettes")}

        if target_ck:
            with self.db.catalog_db() as cconn:
                tr = cconn.execute("SELECT tags_json FROM catalog_items WHERE canonical_key = ?", (target_ck,)).fetchone()
                if tr:
                    target_tags = {str(t).lower() for t in json.loads(tr["tags_json"] or "[]")}
            target_mood = classify_palette_mood(pal_map.get(target_ck, "")) if pal_map.get(target_ck) else ""

        scored: list[tuple[float, dict[str, Any]]] = []
        if target_vec and len(target_vec) >= 4:
            t_norm = l2_normalize(target_vec)
            for r in all_embs:
                su = str(r["still_ref"] or "")
                ck = str(r["canonical_key"] or "")
                if not su or su == still_url or (target_ck and ck == target_ck and not still_url):
                    continue
                v = _decode_vec(r["vector_blob"])
                if not v or len(v) != len(t_norm):
                    continue
                v_norm = l2_normalize(v)
                sim = cosine_sim(t_norm, v_norm)
                if sim > 0.05:
                    scored.append((sim, {"canonical_key": ck, "url": self._pub_url(su), "score": round(sim, 4), "mode": "embedding"}))

        if not scored:
            with self.db.catalog_db() as cconn:
                rows = cconn.execute(
                    "SELECT id, canonical_key, number, title, tags_json, extrafanart_json FROM catalog_items "
                    "WHERE extrafanart_json != '[]' AND extrafanart_json != '' ORDER BY updated_at DESC"
                ).fetchall()
            for r in rows:
                ck = str(r["canonical_key"])
                if ck == target_ck:
                    continue
                stills = [str(u) for u in json.loads(r["extrafanart_json"] or "[]") if u]
                if not stills:
                    continue
                tags = {str(t).lower() for t in json.loads(r["tags_json"] or "[]")}
                overlap = len(tags & target_tags) if target_tags else 0
                mood_match = 1.0 if (target_mood and pal_map.get(ck) and classify_palette_mood(pal_map[ck]) == target_mood) else 0.0
                sc = overlap * 0.4 + mood_match * 0.5 + (0.1 if not target_tags and not target_mood else 0.0)
                if sc > 0:
                    scored.append((
                        sc,
                        {
                            "id": int(r["id"]),
                            "canonical_key": ck,
                            "number": str(r["number"]),
                            "title": str(r["title"]),
                            "url": self._pub_url(stills[0]),
                            "score": round(sc, 3),
                            "mode": "palette_tag_fallback",
                        },
                    ))
        scored.sort(key=lambda x: -x[0])
        return {"ok": True, "items": [x[1] for x in scored[:lim]], "total": len(scored)}
