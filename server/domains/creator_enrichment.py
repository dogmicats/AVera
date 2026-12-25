"""Zero-Touch Non-JAV Metadata & Creator Auto-Enrichment Engine.

4-Layer Enrichment Waterfall (strictly honoring `locked_fields_json` & cloud anti-ban guardrails):
  Layer 1: Open Metadata Registries — StashDB / FansDB (Stash-Box GraphQL), ThePornDB REST,
           Bangumi API (zero-key), DLsite JSON (zero-key), and offline CN Studio prefix dictionary.
  Layer 2: Subscribable Community Creator Packs (`avera_v1` JSON, Stash `performers.json`,
           `gfriends Filetree.json` avatar index, and CSV).
  Layer 3: Zero-Click Local Auto-Bootstrap (subfolders, `@handles`, sidecars, AI comic-drama studios,
           recurring tokens >= 2 excluding `creator_blocklist`) + Optional LLM Batch Alias Normalization.
  Layer 4: Automatic 1:1 Face Avatar Extraction via OpenCV YuNet on local non-cloud preview frames.
"""

from __future__ import annotations

import csv
import io
import json
import re
import threading
import time as _time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable

import httpx

from server.plugins.site_adapters import sites
from PIL import Image

from server.config import ProxyRouter
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.creator_profiles import Directory
from server.domains.creators import (
    CreatorHubService,
    CreatorMatchIndex,
    _CLUSTER_STOPWORDS,
    _PURE_DATE_OR_CODE_RE,
    _TOKEN_EXTRACT_RE,
    _parse_aliases_json,
    _with_bio,
    load_folder_rules,
    match_folder_rule,
    normalize_rel_folder,
)
from server.domains.local_metadata import LOCAL_TYPES, apply_local_metadata, migrate_catalog_key_references, parse_local_metadata, refresh_local_fts, rekey_local_item
from server.media.classifier import normalize_content_type
from server.media.cn_parser import strip_ad_domains, to_simplified_zh
from server.media.metadata_common import fingerprint_key, is_address_token
from server.media.classifier import extract_cn_code, parse_episode_details
from server.media.cloud_guard import is_library_cloud_mount
from server.media.fingerprint import extract_skip_intro_previews
from server.scraper.anime_dlsite import BangumiClient, DLsiteClient, extract_dlsite_code
from server.scraper.cropper import _get_yunet_detector
from server.scraper.stashbox import FANSDB_DEFAULT_URL, STASHDB_DEFAULT_URL, StashBoxClient
from server.scraper.tpdb import TPDB_DEFAULT_BASE_URL, ThePornDBClient

_PROVIDERS_SETTINGS_KEY = "non_jav_metadata_providers_v1"
GFRIENDS_DEFAULT_URLS: tuple[str, ...] = (
    "https://raw.githubusercontent.com/gfriends/gfriends/master/Filetree.json",
    "https://cdn.jsdelivr.net/gh/gfriends/gfriends@master/Filetree.json",
)
_SEED_PATH = Path(__file__).resolve().parent / "cn_studios_seed.json"
_CN_STUDIOS_CACHE: dict[str, str] | None = None


def load_cn_studios_map() -> dict[str, str]:
    global _CN_STUDIOS_CACHE
    if _CN_STUDIOS_CACHE is not None:
        return _CN_STUDIOS_CACHE
    try:
        data = json.loads(_SEED_PATH.read_text(encoding="utf-8"))
        _CN_STUDIOS_CACHE = {str(k).upper(): str(v) for k, v in (data.get("studios") or {}).items()}
    except Exception:
        _CN_STUDIOS_CACHE = {}
    return _CN_STUDIOS_CACHE


def resolve_cn_studio_by_code(code: str) -> str:
    """Instant offline Chinese studio resolution (`MD-0234` -> `麻豆传媒`, `91CM-100` -> `91制片厂`)."""
    c = (code or "").strip().upper()
    if not c:
        return ""
    prefix = c.split("-", 1)[0]
    m = load_cn_studios_map()
    if prefix in m:
        return m[prefix]
    # Try longest matching prefix
    for k in sorted(m.keys(), key=len, reverse=True):
        if prefix.startswith(k):
            return m[k]
    return ""


def _parse_json_list(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        arr = json.loads(str(raw))
        return [str(x).strip() for x in arr if str(x).strip()] if isinstance(arr, list) else []
    except Exception:
        return []


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        obj = json.loads(str(raw))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


class MetadataProvidersConfigService:
    """Stores & masks open non-JAV metadata provider credentials in `user.db:app_settings`."""

    DEFAULT_CONFIG: dict[str, Any] = {
        "stashdb_enabled": True,
        "stashdb_url": STASHDB_DEFAULT_URL,
        "stashdb_api_key": "",
        "fansdb_enabled": True,
        "fansdb_url": FANSDB_DEFAULT_URL,
        "fansdb_api_key": "",
        "custom_stashbox_url": "",
        "custom_stashbox_api_key": "",
        "tpdb_enabled": True,
        "tpdb_url": TPDB_DEFAULT_BASE_URL,
        "tpdb_api_key": "",
        "bangumi_enabled": True,
        "bangumi_token": "",
        "dlsite_enabled": True,
        "gfriends_enabled": True,
        "auto_bootstrap_creators": True,
        "auto_yunet_avatar": True,
    }
    SECRET_KEYS: tuple[str, ...] = (
        "stashdb_api_key",
        "fansdb_api_key",
        "custom_stashbox_api_key",
        "tpdb_api_key",
        "bangumi_token",
    )

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def get_raw_config(self) -> dict[str, Any]:
        cfg = dict(self.DEFAULT_CONFIG)
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?",
                (_PROVIDERS_SETTINGS_KEY,),
            ).fetchone()
        if row and row["value_json"]:
            try:
                saved = json.loads(row["value_json"])
                if isinstance(saved, dict):
                    cfg.update(saved)
            except Exception:
                pass
        return cfg

    def get_public_config(self) -> dict[str, Any]:
        """Return safe config for UI: NEVER echoes plaintext API keys!"""
        raw = self.get_raw_config()
        pub = dict(raw)
        for sk in self.SECRET_KEYS:
            has_val = bool(str(raw.get(sk) or "").strip())
            pub[sk] = ""
            pub[f"has_{sk}"] = has_val
        return pub

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_raw_config()
        for k, v in (patch or {}).items():
            if k not in self.DEFAULT_CONFIG:
                continue
            if k in self.SECRET_KEYS:
                sval = str(v or "").strip()
                # Empty string keeps existing secret; explicit "__CLEAR__" removes it
                if sval == "__CLEAR__":
                    cur[k] = ""
                elif sval and sval != "****":
                    cur[k] = sval
            elif isinstance(self.DEFAULT_CONFIG[k], bool):
                cur[k] = bool(v)
            else:
                cur[k] = str(v or "").strip()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO app_settings(key, value_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (_PROVIDERS_SETTINGS_KEY, json.dumps(cur, ensure_ascii=False), utc_now_iso()),
            )
        return self.get_public_config()


_GENERIC_SELFIE_DIRS: frozenset[str] = _CLUSTER_STOPWORDS | {
    "", "media", "media2", "local", "国产", "国产自拍", "自拍", "网黄", "网红", "福利姬", "合集",
    "精选", "最新", "高清", "无水印", "流出", "泄密", "推特", "twitter", "onlyfans", "fansly",
    "telegram", "tg", "91", "91大神", "探花", "视频", "小视频", "未分类", "杂项", "其他",
    "cn_selfie", "selfie", "downloads", "download", "video", "videos", "clips", "new", "hot",
    "4k", "1080p", "720p", "hd", "uhd", "raw", "full", "collection", "pack", "archive",
}


from server.domains.creator_review import KINDS, declared_person, folder_names, uncertain


def clean_creator_folder_name(raw_folder: str) -> str:
    """Clean a meaningful subfolder name into a canonical creator name (zero hardcoded list)."""
    s = strip_ad_domains(to_simplified_zh(str(raw_folder or "").strip()))
    s = re.sub(r"[\[\(【（]\s*(?:onlyfans|fansly|twitter|推特|网黄|网红|福利姬|国产|自拍|高清|无水印|合集|全集|资源|20\d{2})\s*[\]\)】）]", " ", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip(" -_·•|｜:：/\\")
    # Strip repeated trailing archive/year/quality noise
    for _ in range(3):
        next_s = re.sub(
            r"[\s_\-·•]*(?:(?:19|20)\d{2}(?:[-./年]\d{1,2}月?)?|合集|全集|全套|打包|新作|最新|精选|资源|作品|视频|流出|泄密|无水印|高清|原画|完整版|onlyfans|fansly|twitter|collection|pack|bundle|archive|vip|4k|1080p|720p)+$",
            "",
            s,
            flags=re.I,
        ).strip(" -_·•|｜:：()（）[]【】")
        if next_s == s:
            break
        s = next_s
    if len(s) < 2 or len(s) > 40:
        return ""
    low = s.casefold()
    if low in _GENERIC_SELFIE_DIRS or is_address_token(s) or uncertain(s):
        return ""
    if re.fullmatch(r"(?:19|20)\d{2}(?:[-_.]\d{1,2})?|\d{1,6}|(?:vol|part|cd|disc|ep|s)\s*\.?\s*\d+", low):
        return ""
    return s


def _extract_best_face_avatar(frame_paths: list[Path], out_path: Path) -> bool:
    """Run OpenCV YuNet on candidate frames, crop clearest face to 256x256 square WebP avatar."""
    det = _get_yunet_detector()
    best_crop: Image.Image | None = None
    best_score = -1.0

    for fp in frame_paths:
        if not fp.is_file():
            continue
        try:
            with Image.open(fp) as im:
                rgb = im.convert("RGB")
                w, h = rgb.size
                if w < 48 or h < 48:
                    continue
                if det is not None:
                    try:
                        import numpy as np  # type: ignore

                        arr = np.asarray(rgb)
                        bgr = arr[:, :, ::-1]
                        det.setInputSize((w, h))
                        _, faces = det.detect(bgr)
                        if faces is not None and len(faces) > 0:
                            for f in faces:
                                fx, fy, fw, fh = float(f[0]), float(f[1]), float(f[2]), float(f[3])
                                fscore = float(f[-1]) if len(f) >= 15 else 0.7
                                # Prefer large, confident faces
                                rank = fscore * (1.0 + min(1.0, (fw * fh) / float(w * h) * 8.0))
                                if rank > best_score:
                                    best_score = rank
                                    side = max(fw, fh) * 1.9
                                    cx = fx + fw * 0.5
                                    cy = fy + fh * 0.45
                                    x0 = max(0, int(cx - side * 0.5))
                                    y0 = max(0, int(cy - side * 0.5))
                                    x1 = min(w, int(x0 + side))
                                    y1 = min(h, int(y0 + side))
                                    if x1 - x0 >= 32 and y1 - y0 >= 32:
                                        best_crop = rgb.crop((x0, y0, x1, y1)).copy()
                    except Exception:
                        pass
                # Fallback center-upper square crop if YuNet found no face on any frame yet
                if best_crop is None:
                    side = min(w, h)
                    x0 = max(0, (w - side) // 2)
                    y0 = max(0, int((h - side) * 0.25))
                    best_crop = rgb.crop((x0, y0, x0 + side, y0 + side)).copy()
                    best_score = 0.01
        except Exception:
            continue

    if best_crop is None:
        return False
    out_path.parent.mkdir(parents=True, exist_ok=True)
    best_crop.resize((256, 256), Image.Resampling.LANCZOS).save(out_path, format="WEBP", quality=84, method=1)
    return out_path.is_file()


class CreatorPackManager:
    """Imports & syncs Community Creator Packs (`avera_v1` JSON, Stash `performers.json`, `gfriends`, CSV)."""

    def __init__(
        self,
        db: DatabaseManager,
        creators: CreatorHubService,
        *,
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.creators = creators
        self.proxy_router = proxy_router
        self._transport = transport

    def list_packs(self) -> list[dict[str, Any]]:
        with self.db.catalog_db() as cconn:
            return [dict(r) for r in cconn.execute("SELECT * FROM creator_packs ORDER BY updated_at DESC").fetchall()]

    def delete_pack(self, pack_id: str) -> dict[str, Any]:
        with self.db.catalog_db() as cconn:
            cur = cconn.execute("DELETE FROM creator_packs WHERE pack_id = ?", (pack_id.strip(),))
        return {"ok": True, "deleted": cur.rowcount}

    def _parse_pack_entries(self, raw_text: str, *, pack_format: str = "auto", source_url: str = "") -> list[dict[str, Any]]:
        fmt = (pack_format or "auto").strip().lower()
        txt = (raw_text or "").strip().lstrip("\ufeff")
        if not txt:
            return []
        entries: list[dict[str, Any]] = []

        # Auto-sniff format so users NEVER have to understand JSON / CSV / Filetree differences!
        if fmt == "auto":
            if txt.startswith(("{", "[")):
                fmt = "json_auto"
            elif "," in txt.splitlines()[0] and any(
                h in txt.splitlines()[0].lower() for h in ("name", "canonical", "alias", "handle", "艺名", "名称")
            ):
                fmt = "csv"
            else:
                fmt = "plain_lines"

        if fmt == "plain_lines":
            for line in txt.splitlines():
                ln = line.strip()
                if not ln or ln.startswith("#"):
                    continue
                parts = [p.strip() for p in re.split(r"[,，|\t;]+", ln) if p.strip()]
                if not parts:
                    continue
                nm = parts[0]
                als = parts[1:]
                handle = next((a for a in als if a.startswith("@")), "")
                entries.append({
                    "name": nm,
                    "aliases": [a for a in als if a.lower() != nm.lower()],
                    "social_handle": handle,
                    "platform": "twitter" if handle else "",
                    "creator_kind": "cn_selfie",
                    "avatar_url": "",
                    "bio": "",
                    "tags": [],
                })
            return entries

        if fmt == "csv":
            reader = csv.DictReader(io.StringIO(txt))
            for row in reader:
                nm = str(row.get("name") or row.get("canonical_name") or row.get("艺名") or row.get("名称") or "").strip()
                if not nm:
                    continue
                als = [a.strip() for a in re.split(r"[|,，;]", str(row.get("aliases") or row.get("别名") or "")) if a.strip()]
                entries.append({
                    "name": nm,
                    "aliases": als,
                    "social_handle": str(row.get("social_handle") or row.get("handle") or "").strip(),
                    "platform": str(row.get("platform") or "").strip(),
                    "creator_kind": str(row.get("creator_kind") or "cn_selfie").strip(),
                    "avatar_url": str(row.get("avatar_url") or "").strip(),
                    "bio": str(row.get("bio") or "").strip(),
                    "tags": [t.strip() for t in re.split(r"[|,，]", str(row.get("tags") or "")) if t.strip()],
                })
            return entries

        data = json.loads(txt)
        # Format 1: gfriends `Filetree.json` -> { "Content": { "SourceFolder": { "ActorName.jpg": "AI-Fix-..." } } }
        if fmt == "gfriends" or (isinstance(data, dict) and isinstance(data.get("Content"), dict)):
            base_url = source_url.rsplit("/", 1)[0] if source_url else ""
            content = data.get("Content") or {}
            seen: set[str] = set()
            for folder, mapping in content.items():
                if not isinstance(mapping, dict):
                    continue
                for fname, rel in mapping.items():
                    nm = Path(str(fname)).stem.strip()
                    if not nm or nm.lower() in seen:
                        continue
                    seen.add(nm.lower())
                    rel_s = str(rel or fname).lstrip("/")
                    av_url = f"{base_url}/Content/{folder}/{rel_s}" if base_url else ""
                    entries.append({
                        "name": nm,
                        "aliases": [],
                        "avatar_url": av_url,
                        "creator_kind": "jav_actor",
                        "avatar_only": True,
                    })
            return entries

        # Format 2: Stash performers export JSON (list or {"performers": [...]})
        raw_list = (
            data
            if isinstance(data, list)
            else ((data.get("creators") or data.get("performers") or []) if isinstance(data, dict) else [])
        )
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            nm = str(item.get("name") or item.get("canonical_name") or "").strip()
            if not nm:
                continue
            raw_al = item.get("aliases") or item.get("alias_list") or []
            if isinstance(raw_al, str):
                als = [a.strip() for a in re.split(r"[,，|;/]", raw_al) if a.strip()]
            else:
                als = [str(a).strip() for a in raw_al if str(a).strip()]
            handles = item.get("handles") or []
            sh = str(item.get("social_handle") or (handles[0] if handles else "") or "").strip()
            if isinstance(handles, list):
                for h in handles:
                    hs = str(h).strip()
                    if hs and hs not in als:
                        als.append(hs)
            entries.append({
                "name": nm,
                "aliases": als,
                "social_handle": sh,
                "platform": str(item.get("platform") or (item.get("platforms")[0] if isinstance(item.get("platforms"), list) and item.get("platforms") else "") or "").strip(),
                "creator_kind": str(item.get("creator_kind") or "cn_selfie").strip(),
                "avatar_url": str(item.get("avatar_url") or item.get("image") or "").strip(),
                "bio": str(item.get("bio") or item.get("details") or "").strip()[:400],
                "tags": [str(t).strip() for t in (item.get("tags") or []) if str(t).strip()][:12],
            })
        return entries

    def import_pack_data(
        self,
        *,
        pack_id: str,
        name: str,
        raw_text: str,
        pack_format: str = "avera_v1",
        source_url: str = "",
        retroactive_claim: bool = True,
    ) -> dict[str, Any]:
        pid = re.sub(r"[^a-zA-Z0-9_-]+", "_", (pack_id or name or "pack").strip()).lower()[:48] or "pack"
        entries = self._parse_pack_entries(raw_text, pack_format=pack_format, source_url=source_url)
        now = utc_now_iso()
        applied = 0
        claimed_total = 0

        from server.db import actor_identity as identity

        with self.db.catalog_db() as cconn:
            indexed = identity.available(cconn)
            for e in entries:
                nm = e["name"]
                # For `gfriends` avatar_only entries, ONLY enrich existing actors (never bloat actors table with 10k unowned names!)
                existing = cconn.execute(
                    "SELECT id, aliases_json, avatar_path, bio_json, social_handle, platform, locked_fields_json, tags_json "
                    "FROM actors WHERE lower(canonical_name) = lower(?)",
                    (nm,),
                ).fetchone()
                if not existing and indexed and (e.get("avatar_only") or e.get("creator_kind") == "jav_actor"):
                    identity.refresh(cconn)
                    candidate = identity.resolve(cconn, nm)
                    if candidate and candidate["creator_kind"] == "jav_actor" and candidate["auto_match_enabled"]:
                        existing = candidate
                    elif identity.candidates(cconn, nm):
                        continue
                if e.get("avatar_only") and not existing:
                    continue
                if existing:
                    locks = set(_parse_json_list(existing["locked_fields_json"]))
                    cur_al = _parse_aliases_json(existing["aliases_json"])
                    new_al = cur_al if locks & {"aliases", "aliases_json"} else list(dict.fromkeys([*cur_al, *(e.get("aliases") or [])]))
                    new_av = str(existing["avatar_path"] or "")
                    if "avatar_path" not in locks and not new_av and e.get("avatar_url"):
                        new_av = e["avatar_url"]
                    new_sh = str(existing["social_handle"] or "")
                    if "social_handle" not in locks and not new_sh and e.get("social_handle"):
                        new_sh = e["social_handle"]
                    new_pl = str(existing["platform"] or "")
                    if "platform" not in locks and not new_pl and e.get("platform"):
                        new_pl = e["platform"]
                    cur_tags = _parse_json_list(existing["tags_json"])
                    new_tags = cur_tags if "tags" in locks else list(dict.fromkeys([*cur_tags, *(e.get("tags") or [])]))[:16]
                    cconn.execute(
                        "UPDATE actors SET aliases_json=?, avatar_path=?, social_handle=?, platform=?, tags_json=?, updated_at=? WHERE id=?",
                        (
                            json.dumps(new_al, ensure_ascii=False),
                            new_av,
                            new_sh,
                            new_pl,
                            json.dumps(new_tags, ensure_ascii=False),
                            now,
                            int(existing["id"]),
                        ),
                    )
                    applied += 1
                else:
                    # Insert new creator from pack
                    bio_j = json.dumps({"bio": e.get("bio") or ""}, ensure_ascii=False) if e.get("bio") else "{}"
                    cconn.execute(
                        "INSERT OR IGNORE INTO actors("
                        "canonical_name, aliases_json, avatar_path, bio_json, creator_kind, social_handle, platform, "
                        "auto_match_enabled, profile_source, tags_json, confidence, updated_at"
                        ") VALUES(?,?,?,?,?,?,?,1,'pack',?,'high',?)",
                        (
                            nm,
                            json.dumps(e.get("aliases") or [], ensure_ascii=False),
                            e.get("avatar_url") or "",
                            bio_j,
                            e.get("creator_kind") or "cn_selfie",
                            e.get("social_handle") or "",
                            e.get("platform") or "",
                            json.dumps(e.get("tags") or [], ensure_ascii=False),
                            now,
                        ),
                    )
                    applied += 1

            cconn.execute(
                "INSERT INTO creator_packs(pack_id, name, source_url, pack_format, entry_count, enabled, last_synced_at, created_at, updated_at) "
                "VALUES(?,?,?,?,?,1,?,?,?) "
                "ON CONFLICT(pack_id) DO UPDATE SET name=excluded.name, source_url=excluded.source_url, "
                "pack_format=excluded.pack_format, entry_count=excluded.entry_count, last_synced_at=excluded.last_synced_at, updated_at=excluded.updated_at",
                (pid, name or pid, source_url, pack_format, len(entries), now, now, now),
            )

        if retroactive_claim:
            for e in entries:
                if e.get("avatar_only"):
                    continue
                res = self.creators.create_or_update_creator(
                    name=e["name"],
                    creator_kind=e.get("creator_kind") or "cn_selfie",
                    aliases=e.get("aliases") or [],
                    social_handle=e.get("social_handle") or "",
                    platform=e.get("platform") or "",
                    retroactive_claim=True,
                    profile_source="pack",
                )
                claimed_total += int(res.get("claimed_count") or 0)

        return {
            "ok": True,
            "pack_id": pid,
            "entries_parsed": len(entries),
            "applied": applied,
            "claimed_items": claimed_total,
        }

    def sync_remote_pack(self, pack_id: str) -> dict[str, Any]:
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT * FROM creator_packs WHERE pack_id = ?", (pack_id.strip(),)).fetchone()
        if not row:
            raise FileNotFoundError(f"词典包不存在：{pack_id}")
        url = str(row["source_url"] or "").strip()
        if not url.startswith(("http://", "https://")):
            raise ValueError("该词典包没有配置远程订阅链接，无法联网同步。")
        kw: dict[str, Any] = {"timeout": 20.0, "follow_redirects": True, "headers": {"User-Agent": "AVera-CreatorPack/1.0"}}
        if self._transport is not None:
            kw["transport"] = self._transport
        elif self.proxy_router is not None:
            kw["trust_env"] = False
            _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
            if px:
                kw["proxy"] = px
        with httpx.Client(**kw) as hc:
            resp = hc.get(url)
        if resp.status_code != 200:
            raise RuntimeError(f"同步词典包失败：HTTP {resp.status_code}")
        return self.import_pack_data(
            pack_id=str(row["pack_id"]),
            name=str(row["name"]),
            raw_text=resp.text,
            pack_format=str(row["pack_format"] or "avera_v1"),
            source_url=url,
            retroactive_claim=True,
        )

    def ensure_gfriends_synced(self, *, force: bool = False, max_age_hours: int = 168) -> dict[str, Any]:
        """Built-in zero-click gfriends avatar index sync (cached 7 days; uses ProxyRouter + CDN fallback)."""
        import datetime as _dt

        with self.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT last_synced_at, entry_count FROM creator_packs WHERE pack_id = 'gfriends_official'"
            ).fetchone()
        if row and not force and str(row["last_synced_at"] or ""):
            try:
                ts = _dt.datetime.fromisoformat(str(row["last_synced_at"]).replace("Z", "+00:00"))
                age_h = (_dt.datetime.now(_dt.timezone.utc) - ts).total_seconds() / 3600.0
                if age_h < max_age_hours and int(row["entry_count"] or 0) > 0:
                    return {
                        "ok": True,
                        "cached": True,
                        "entries_parsed": int(row["entry_count"] or 0),
                        "last_synced_at": str(row["last_synced_at"]),
                    }
            except Exception:
                pass

        last_err = ""
        view = sites(self.db)
        for url in GFRIENDS_DEFAULT_URLS:
            key = view.match(url, ("gfriends", "gfriends_raw"))
            url = view.url(key, url)
            kw: dict[str, Any] = {
                "timeout": 18.0,
                "follow_redirects": True,
                "headers": {"User-Agent": "AVera-gfriends/1.0"},
            }
            if self._transport is not None:
                kw["transport"] = self._transport
            elif self.proxy_router is not None:
                kw["trust_env"] = False
                _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
                if px:
                    kw["proxy"] = px
            try:
                with httpx.Client(**view.client_options(key, url, kw)) as hc:
                    resp = hc.get(url)
                if resp.status_code == 200 and resp.text.strip():
                    res = self.import_pack_data(
                        pack_id="gfriends_official",
                        name="gfriends 内置开源演员头像库",
                        raw_text=resp.text,
                        pack_format="gfriends_json",
                        source_url=url,
                        retroactive_claim=False,
                    )
                    res["source_url"] = url
                    return res
                last_err = f"HTTP {resp.status_code}"
            except Exception as exc:
                last_err = f"{type(exc).__name__}"
        return {"ok": False, "error": f"gfriends 头像库暂不可达（{last_err or '网络超时'}）"}

    @staticmethod
    def sample_template_csv() -> str:
        """Human-friendly UTF-8 CSV template explaining the exact alias list format."""
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["name", "aliases", "social_handle", "platform", "avatar_url"])
        w.writerow(["XYHH", "小樱花花|樱花妹", "@xyhh", "twitter", ""])
        w.writerow(["HongKongDoll", "玩偶姐姐|香港玩偶", "@hongkongdoll", "onlyfans", ""])
        return "\ufeff" + buf.getvalue()

    def export_creators_csv(self) -> str:
        """Export current user's creators & aliases as a shareable UTF-8 CSV."""
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["name", "aliases", "social_handle", "platform", "avatar_url"])
        with self.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT canonical_name, aliases_json, social_handle, platform, avatar_path "
                "FROM actors WHERE creator_kind != 'jav_actor' OR aliases_json != '[]' "
                "ORDER BY canonical_name ASC LIMIT 2000"
            ).fetchall()
        for r in rows:
            aliases = _parse_aliases_json(r["aliases_json"])
            av = str(r["avatar_path"] or "")
            w.writerow([
                str(r["canonical_name"] or ""),
                "|".join(aliases),
                str(r["social_handle"] or ""),
                str(r["platform"] or ""),
                av if av.startswith(("http://", "https://")) else "",
            ])
        return "\ufeff" + buf.getvalue()


def _registry_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return "".join(ch for ch in text if ch.isalnum())


def _corroborates_scene(row: Any, duration: int, scene: dict[str, Any]) -> bool:
    title = _registry_text(row["title"])
    if not title or title != _registry_text(scene.get("title")):
        return False
    studio, other_studio = _registry_text(row["studio"]), _registry_text(scene.get("studio"))
    date, other_date = str(row["release_date"] or "")[:10], str(scene.get("release_date") or "")[:10]
    if studio and other_studio and studio != other_studio:
        return False
    if date and other_date and date != other_date:
        return False
    actors = {_registry_text(name) for name in _parse_json_list(row["actors_json"])} - {""}
    performers = {_registry_text(p.get("name")) for p in scene.get("performers") or []}
    performers.update(_registry_text(name) for name in scene.get("actors") or [])
    runtime = int(scene.get("runtime_sec") or scene.get("duration_sec") or 0)
    return bool(
        (studio and studio == other_studio)
        or (len(date) == 10 and date == other_date)
        or actors.intersection(performers)
        or (duration > 0 and runtime > 0 and abs(runtime - duration) <= 3)
    )


class AutoCreatorBootstrapService:
    """Zero-touch Non-JAV Metadata Enrichment + Auto-Creator Bootstrap + LLM Alias Normalization + YuNet Avatars."""

    def __init__(
        self,
        db: DatabaseManager,
        creators: CreatorHubService,
        providers_cfg: MetadataProvidersConfigService,
        assets_dir: Path,
        *,
        proxy_router: ProxyRouter | None = None,
        llm_core: Any | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.creators = creators
        self.providers_cfg = providers_cfg
        self.rule_packs = None
        self.assets_dir = Path(assets_dir)
        self.proxy_router = proxy_router
        self.llm_core = llm_core
        self._transport = transport
        self._sweep_lock = threading.Lock()
        self._sweep_stop = threading.Event()
        self._sweep_thread: threading.Thread | None = None
        self._sweep_running = False
        self._sweep_cooldowns: dict[int, float] = {}

    def _build_clients(self) -> dict[str, Any]:
        cfg = self.providers_cfg.get_raw_config()
        if self.rule_packs is not None:
            sources = self.rule_packs.active["sources"]
            for sid in ("bangumi", "dlsite", "tpdb"):
                if not sources.get(sid, {}).get("enabled", sid != "tpdb"):
                    cfg[sid + "_enabled"] = False
        stash_clients: list[StashBoxClient] = []
        if cfg.get("stashdb_enabled") and cfg.get("stashdb_api_key"):
            stash_clients.append(
                StashBoxClient(
                    cfg.get("stashdb_url") or STASHDB_DEFAULT_URL,
                    cfg["stashdb_api_key"],
                    source_name="stashdb",
                    proxy_router=self.proxy_router,
                    transport=self._transport,
                )
            )
        if cfg.get("fansdb_enabled") and cfg.get("fansdb_api_key"):
            stash_clients.append(
                StashBoxClient(
                    cfg.get("fansdb_url") or FANSDB_DEFAULT_URL,
                    cfg["fansdb_api_key"],
                    source_name="fansdb",
                    proxy_router=self.proxy_router,
                    transport=self._transport,
                )
            )
        if cfg.get("custom_stashbox_url") and cfg.get("custom_stashbox_api_key"):
            stash_clients.append(
                StashBoxClient(
                    cfg["custom_stashbox_url"],
                    cfg["custom_stashbox_api_key"],
                    source_name="stashbox_custom",
                    proxy_router=self.proxy_router,
                    transport=self._transport,
                )
            )
        tpdb = (
            ThePornDBClient(
                cfg["tpdb_api_key"],
                base_url=cfg.get("tpdb_url") or TPDB_DEFAULT_BASE_URL,
                proxy_router=self.proxy_router,
                transport=self._transport,
            )
            if (cfg.get("tpdb_enabled") and cfg.get("tpdb_api_key"))
            else None
        )
        bgm = (
            BangumiClient(
                access_token=cfg.get("bangumi_token") or "",
                proxy_router=self.proxy_router,
                transport=self._transport,
            )
            if cfg.get("bangumi_enabled", True)
            else None
        )
        dlsite = (
            DLsiteClient(proxy_router=self.proxy_router, transport=self._transport)
            if cfg.get("dlsite_enabled", True)
            else None
        )
        return {"stash_clients": stash_clients, "tpdb": tpdb, "bgm": bgm, "dlsite": dlsite, "cfg": cfg}

    def _upsert_enriched_performer(self, cconn: Any, perf: dict[str, Any], now: str) -> tuple[int, str]:
        """Upsert an external performer profile while STRICTLY respecting `locked_fields_json`."""
        name = str(perf.get("name") or "").strip()
        if not name:
            return 0, ""
        src = str(perf.get("source") or "stashdb")
        ext_id = str(perf.get("external_id") or "").strip()

        from server.db import actor_identity as names
        from server.domains.actor_merge import profile_mismatch

        # Never choose the first of multiple profiles carrying a disputed source ID.
        row = None
        if ext_id:
            for cand in cconn.execute("SELECT * FROM actors WHERE external_ids_json != '{}'").fetchall():
                eids = _parse_json_dict(cand["external_ids_json"])
                if str(eids.get(src) or "") == ext_id:
                    if row is not None:
                        return 0, ""
                    row = cand
        indexed = names.available(cconn)
        if indexed:
            names.refresh(cconn)
        resolved = names.resolve(cconn, name, indexed=indexed)
        if row is not None and resolved and row["id"] != resolved["id"]:
            return 0, ""
        if row is None:
            row = resolved
        if row is None and indexed and names.candidates(cconn, name):
            return 0, ""

        if row is not None:
            if (not row["auto_match_enabled"]
                    or profile_mismatch(row, perf.get("birthday"), perf.get("gender"), {src: ext_id})):
                return 0, ""
            aid = int(row["id"])
            locks = set(_parse_json_list(row["locked_fields_json"]))
            eids = _parse_json_dict(row["external_ids_json"])
            if ext_id and not locks & {"external_ids", "external_ids_json"}:
                eids[src] = ext_id
            cur_al = _parse_aliases_json(row["aliases_json"])
            incoming = [name, *(perf.get("aliases") or [])]
            merged_al = cur_al if locks & {"aliases", "aliases_json"} else list(dict.fromkeys(
                [*cur_al, *(s.strip() for s in incoming if names.valid_alias(s) and s.strip() != row["canonical_name"])]))
            new_av = str(row["avatar_path"] or "")
            if "avatar_path" not in locks and perf.get("avatar_url"):
                new_av = str(perf["avatar_url"])
            new_gender = str(row["gender"] or "unknown")
            if "gender" not in locks and perf.get("gender") in ("female", "male"):
                new_gender = str(perf["gender"])
            new_bd = str(row["birthday"] or "")
            if "birthday" not in locks and perf.get("birthday"):
                new_bd = str(perf["birthday"])
            new_sh = str(row["social_handle"] or "")
            if "social_handle" not in locks and perf.get("social_handle"):
                new_sh = str(perf["social_handle"])
            new_pl = str(row["platform"] or "")
            if "platform" not in locks and perf.get("platform"):
                new_pl = str(perf["platform"])
            new_bio = str(row["bio_json"] or "{}")
            if not locks & {"bio", "bio_json"} and perf.get("bio"):
                new_bio = _with_bio(new_bio, perf["bio"])
            new_kind = str(row["creator_kind"] or "jav_actor")
            if "creator_kind" not in locks and new_kind in ("jav_actor", "cn_selfie") and perf.get("creator_kind"):
                new_kind = str(perf["creator_kind"])
            cconn.execute(
                "UPDATE actors SET aliases_json=?, avatar_path=?, gender=?, birthday=?, social_handle=?, platform=?, "
                "bio_json=?, creator_kind=?, external_ids_json=?, profile_source=?, updated_at=? WHERE id=?",
                (
                    json.dumps(merged_al, ensure_ascii=False),
                    new_av,
                    new_gender,
                    new_bd,
                    new_sh,
                    new_pl,
                    new_bio,
                    new_kind,
                    json.dumps(eids, ensure_ascii=False),
                    src if str(row["profile_source"] or "manual") in ("auto_extracted", "manual", "local_parser") else row["profile_source"],
                    now,
                    aid,
                ),
            )
            return aid, str(row["canonical_name"])

        eids = {src: ext_id} if ext_id else {}
        bio_j = json.dumps({"bio": perf.get("bio") or ""}, ensure_ascii=False) if perf.get("bio") else "{}"
        cur = cconn.execute(
            "INSERT INTO actors("
            "canonical_name, aliases_json, birthday, gender, avatar_path, bio_json, "
            "creator_kind, social_handle, platform, auto_match_enabled, profile_source, external_ids_json, confidence, updated_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,1,?,?,'high',?)",
            (
                name,
                json.dumps(perf.get("aliases") or [], ensure_ascii=False),
                str(perf.get("birthday") or ""),
                str(perf.get("gender") or "unknown"),
                str(perf.get("avatar_url") or ""),
                bio_j,
                str(perf.get("creator_kind") or "western_performer"),
                str(perf.get("social_handle") or ""),
                str(perf.get("platform") or ""),
                src,
                json.dumps(eids, ensure_ascii=False),
                now,
            ),
        )
        return int(cur.lastrowid), name

    def _merge_duplicate_item_by_external_id(self, cconn: Any, current_id: int, src: str, ext_scene_id: str, now: str) -> int | None:
        """If another catalog_item already owns this StashDB/TPDB scene_id, merge current_id's sources into it!"""
        if not ext_scene_id:
            return None
        for row in cconn.execute(
            "SELECT id, canonical_key, locked_fields_json, external_ids_json FROM catalog_items WHERE id != ? AND external_ids_json != '{}'",
            (current_id,),
        ).fetchall():
            eids = _parse_json_dict(row["external_ids_json"])
            if str(eids.get(src) or "") == ext_scene_id:
                winner_id = int(row["id"])
                current = cconn.execute("SELECT canonical_key, locked_fields_json FROM catalog_items WHERE id=?", (current_id,)).fetchone()
                # An automatic registry match must not discard either work's
                # manual field locks. Leave both independently usable in this case.
                if not current or _parse_json_list(current["locked_fields_json"]) or _parse_json_list(row["locked_fields_json"]):
                    return None
                migrate_catalog_key_references(cconn, current["canonical_key"], row["canonical_key"])
                # Re-attach all physical sources to the existing canonical scene (zero duplicate cards!)
                cconn.execute(
                    "UPDATE OR IGNORE catalog_sources SET item_id = ?, updated_at = ? WHERE item_id = ?",
                    (winner_id, now, current_id),
                )
                cconn.execute("INSERT OR IGNORE INTO item_actors(item_id,actor_id) SELECT ?,actor_id FROM item_actors WHERE item_id=?", (winner_id, current_id))
                cconn.execute("INSERT OR IGNORE INTO group_members(group_id,item_id,membership_source) SELECT group_id,?,membership_source FROM group_members WHERE item_id=?", (winner_id, current_id))
                cconn.execute("UPDATE video_fingerprints SET item_id=? WHERE item_id=?", (winner_id, current_id))
                cconn.execute("DELETE FROM catalog_fts WHERE rowid=?", (current_id,))
                cconn.execute("DELETE FROM catalog_items WHERE id = ?", (current_id,))
                return winner_id
        return None

    def enrich_item_non_jav(self, item_id: int) -> dict[str, Any]:
        """Commit the offline baseline before attempting any registry connection."""
        local = self._parse_local_item(item_id, preserve_existing=True, probe_container=True)
        try:
            result = self._enrich_item_non_jav_online(item_id)
        except (httpx.HTTPError, OSError):
            result = {"ok": True, "item_id": item_id, "matched": False, "online_unavailable": True}
        target_id = int(result.get("item_id") or item_id)
        with self.db.catalog_db() as conn:
            refresh_local_fts(conn, target_id)
        if local and not result.get("provider"):
            result["provider"] = "local_structured"
        return result

    def auto_bind_creator_folders(self, library_key: str = "") -> dict[str, Any]:
        """Bind unassigned cn_selfie items via remembered folder rules and folder+prefix consensus.

        Pure DB + string operation: zero network and zero media/disk reads.
        """
        rules = load_folder_rules(self.db)
        directory = Directory.read(self.db)
        now = utc_now_iso()
        lkey_filter = str(library_key or "").strip()
        from server.domains.creator_batches import apply_rules
        from server.domains.creators import _NOT_PRIVATE
        with self.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rule_bound = apply_rules(conn, lkey_filter, self.creators, rules)
        consensus_bound = 0
        creators_created = 0
        date_prefix_re = re.compile(
            r"^(?:(?:19|20)\d{2}[-_.]\d{1,2}[-_.]\d{1,2}|(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))[\s_\-]*"
        )

        def _candidate(file_path: str) -> str:
            stem = Path(str(file_path or "").replace("\\", "/")).stem
            cleaned = strip_ad_domains(stem).lstrip()
            cleaned = date_prefix_re.sub("", cleaned, count=1).lstrip()
            token = re.split(r"[\s_\-【\[\(（|·]+", cleaned, maxsplit=1)[0].strip(" ._~")
            return to_simplified_zh(token).strip()

        with self.db.catalog_db() as conn:
            actor_names = {
                int(r["id"]): str(r["canonical_name"])
                for r in conn.execute("SELECT id, canonical_name FROM actors").fetchall()
            }
            cache = CreatorMatchIndex(conn)
            rows = conn.execute(
                "SELECT ci.id, ci.title, ci.number, cs.library_key, cs.file_path, l.root_path "
                "FROM catalog_items ci "
                "JOIN catalog_sources cs ON cs.item_id = ci.id "
                "LEFT JOIN libraries l ON l.library_key = cs.library_key "
                "WHERE LOWER(COALESCE(ci.content_type,'')) = 'cn_selfie' "
                "AND cs.file_path != '' "
                "AND (? = '' OR cs.library_key = ?) "
                "AND NOT EXISTS (SELECT 1 FROM item_actors ia WHERE ia.item_id = ci.id) "
                "AND ci.actors_json='[]' AND NOT EXISTS (SELECT 1 FROM json_each(ci.locked_fields_json) "
                "WHERE value IN ('actors','actors_json')) "
                "AND NOT EXISTS (SELECT 1 FROM catalog_sources other WHERE other.item_id=ci.id AND other.id<>cs.id) "
                f"AND {_NOT_PRIVATE} ORDER BY ci.id, cs.id",
                (lkey_filter, lkey_filter),
            ).fetchall()
            items: dict[int, dict[str, Any]] = {}
            disputed: set[int] = set()
            for r in rows:
                iid = int(r["id"])
                rel = normalize_rel_folder(str(r["file_path"] or ""), str(r["root_path"] or ""))
                existing = items.get(iid)
                if (len(folder_names(rel)) > 1 or existing is not None and (
                        existing["folder"] != rel or existing["library_key"] != r["library_key"])):
                    disputed.add(iid)
                if existing is not None:
                    continue
                items[iid] = {
                    "id": iid,
                    "title": str(r["title"] or r["number"] or ""),
                    "library_key": str(r["library_key"] or ""),
                    "folder": rel,
                    "file_path": str(r["file_path"] or ""),
                }

            remaining: dict[int, dict[str, Any]] = {}
            for iid, it in items.items():
                if iid in disputed:
                    continue
                rule = match_folder_rule(rules, it["library_key"], it["folder"])
                cid = int(rule.get("creator_id") or 0) if rule else 0
                if cid and cid in actor_names and conn.execute("SELECT 1 FROM actors WHERE id=? AND auto_match_enabled=1", (cid,)).fetchone():
                    if self.creators._bind_creator_to_item(conn, iid, cid, actor_names[cid], now):
                        rule_bound += 1
                    continue
                remaining[iid] = it

            groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
            for it in remaining.values():
                if it["folder"]:
                    groups[(it["library_key"], it["folder"])].append(it)

            def _valid_candidate(raw: str) -> str:
                cand = str(raw or "").strip(" ._-~|()（）【】[]『』")
                if not (2 <= len(cand) <= 16) or not any(ch.isalpha() for ch in cand):
                    return ""
                low = cand.casefold()
                if low in _CLUSTER_STOPWORDS or _PURE_DATE_OR_CODE_RE.match(low):
                    return ""
                if is_address_token(cand) or low in cache.blocked or directory.ambiguous(cand):
                    return ""
                return cand

            for (lkey, rel_folder), glist in sorted(groups.items()):
                if len(glist) < 3:
                    continue
                counts: Counter[str] = Counter()
                display: dict[str, str] = {}
                for it in glist:
                    cand = _valid_candidate(_candidate(it["file_path"]))
                    if not cand:
                        continue
                    counts[cand.casefold()] += 1
                    display.setdefault(cand.casefold(), cand)
                if not counts:
                    continue
                top_key, top_count = counts.most_common(1)[0]
                if top_count < 3 or top_count != len(glist):
                    continue
                cand = display[top_key]
                if uncertain(cand) or cand.casefold() not in rel_folder.casefold():
                    continue
                owners = cache.credit_owners([cand])
                if len(owners) > 1 or uncertain(cand):
                    continue
                existing = cache.rows[next(iter(owners))] if owners else None
                if existing and (not existing["auto_match_enabled"] or existing["creator_kind"] not in KINDS
                                 or existing["profile_source"] == "manual" or _parse_aliases_json(existing["locked_fields_json"])):
                    continue
                if existing is None:
                    cur = conn.execute(
                        "INSERT INTO actors(canonical_name, aliases_json, creator_kind, auto_match_enabled, "
                        "profile_source, updated_at) VALUES(?, '[]', 'cn_selfie', 1, 'folder_consensus', ?)",
                        (cand, now),
                    )
                    cid = int(cur.lastrowid)
                    cname = cand
                    cache.refresh(conn, cand)
                    creators_created += 1
                else:
                    cid = int(existing["id"])
                    cname = str(existing["canonical_name"])
                for it in glist:
                    if _valid_candidate(_candidate(it["file_path"])).casefold() != top_key:
                        continue
                    if self.creators._bind_creator_to_item(conn, it["id"], cid, cname, now):
                        consensus_bound += 1
                actor_names[cid] = cname
                conn.execute("UPDATE actors SET updated_at = ? WHERE id = ?", (now, cid))
        return {
            "ok": True,
            "library_key": lkey_filter,
            "rule_bound": rule_bound,
            "consensus_bound": consensus_bound,
            "creators_created": creators_created,
            "total_bound": rule_bound + consensus_bound,
        }

    def _parse_local_item(
        self, item_id: int, library_key: str = "", actor_cache: CreatorMatchIndex | None = None,
        *, preserve_existing: bool = False, directory: Directory | None = None, probe_container: bool = False,
    ) -> bool:
        with self.db.catalog_db() as conn:
            row = conn.execute("SELECT * FROM catalog_items WHERE id=?", (item_id,)).fetchone()
            if not row:
                return False
            sources = conn.execute(
                "SELECT cs.*, l.root_path, l.config_json FROM catalog_sources cs "
                "LEFT JOIN libraries l ON l.library_key=cs.library_key "
                "WHERE cs.item_id=? AND cs.file_path!='' AND cs.provider IN ('local','strm') "
                "AND (?='' OR cs.library_key=?) ORDER BY cs.id",
                (item_id, library_key, library_key),
            ).fetchall()
        applied = False
        folders = {(s["library_key"], normalize_rel_folder(s["file_path"], s["root_path"] or "")) for s in sources}
        mixed_folders = len(folders) > 1 or any(len(folder_names(folder)) > 1 for _, folder in folders if folder)
        for source in sources:
            locks = set(_parse_json_list(row["locked_fields_json"]))
            default = normalize_content_type(_parse_json_dict(source["config_json"]).get("default_content_type", ""))
            ct = str(row["content_type"] or "")
            if "content_type" not in locks and default in LOCAL_TYPES and ct not in LOCAL_TYPES:
                ct = default
            if ct not in LOCAL_TYPES:
                continue
            path = str(source["file_path"])
            # Catalogue replay is path-only. Only explicit single-work enrichment can
            # inspect a local container, never a cloud mount or a stream pointer.
            inspect_file = (probe_container and source["provider"] == "local" and source["is_online"]
                            and not source["is_strm"] and not is_library_cloud_mount(self.db, source["library_key"]))
            metadata = parse_local_metadata(
                path, str(source["root_path"] or ""), ct, probe_container=bool(inspect_file)
            )
            # Registry searches must compare against existing metadata. Explicit reparse
            # batches may still replace filename heuristics with newer parser results.
            preserve = preserve_existing and ct in ("western", "cn_selfie", "comic_3d")
            metadata["_credited"] = _parse_json_dict(source["media_info_json"]).get("metadata_source") in {"nfo", "social"}
            metadata["_authoritative"] = preserve or metadata["_credited"]
            if ct == "cn_selfie" and mixed_folders:
                metadata["_credited"] = True  # Retain these credits until the conflicting directories are reviewed.
            if ct == "cn_selfie" and directory is None:
                directory = Directory.read(self.db)
            if not applied:
                key = metadata.get("cn_code") or fingerprint_key(path, str(source["oshash"] or ""))
                # Existing FP keys remain stable even when an offline source loses
                # its hash or its mount path changes.
                if metadata.get("cn_code") or not str(row["canonical_key"]).startswith("FP-"):
                    rekey_local_item(self.db, item_id, key)
            with self.db.catalog_db() as conn:
                if "content_type" not in locks and ct != row["content_type"]:
                    conn.execute("UPDATE catalog_items SET content_type=? WHERE id=?", (ct, item_id))
                apply_local_metadata(conn, item_id, metadata, ct, path, actor_cache=actor_cache,
                                     directory=directory if ct == "cn_selfie" else None,
                                     root=str(source["root_path"] or ""))
                if "number" not in locks and not (preserve and row["number"]):
                    conn.execute("UPDATE catalog_items SET number=?, is_non_standard=1 WHERE id=?", (metadata.get("cn_code") or Path(path).stem[:64], item_id))
                conn.execute("UPDATE item_completeness SET tier0_status='complete' WHERE item_id=?", (item_id,))
                refresh_local_fts(conn, item_id)
                if ct == "cn_selfie" and not mixed_folders:
                    after = conn.execute(
                        "SELECT actors_json FROM catalog_items WHERE id=?", (item_id,)
                    ).fetchone()
                    has_actor = bool(after and json.loads(after["actors_json"] or "[]"))
                    if not has_actor and not conn.execute(
                        "SELECT 1 FROM item_actors WHERE item_id=? LIMIT 1", (item_id,)
                    ).fetchone():
                        lkey = str(source["library_key"] or "")
                        rel_folder = normalize_rel_folder(path, str(source["root_path"] or ""))
                        rule = match_folder_rule(load_folder_rules(self.db), lkey, rel_folder)
                        cid = int(rule.get("creator_id") or 0) if rule else 0
                        if cid:
                            actor_row = conn.execute(
                                "SELECT id, canonical_name FROM actors WHERE id=?", (cid,)
                            ).fetchone()
                            if actor_row:
                                self.creators._bind_creator_to_item(
                                    conn, item_id, int(actor_row["id"]),
                                    str(actor_row["canonical_name"]), utc_now_iso(),
                                )
            applied = True
        return applied

    def reparse_non_jav_catalog(self, library_key: str = "") -> dict[str, Any]:
        """Reparse stored paths only: zero network and zero media/mount reads."""
        from server.domains.credit_repair import address_credits, correct_address_credits

        with self.db.catalog_db() as conn:
            # Otherwise the existing cast prevents the offline parser from ever
            # correcting old suffix credits, even when the evidence is unambiguous.
            if plan := address_credits(conn, library_key):
                conn.execute("BEGIN IMMEDIATE")
                correct_address_credits(conn, plan, library_key)
            ids = [int(r[0]) for r in conn.execute(
                "SELECT DISTINCT item_id FROM catalog_sources WHERE file_path!='' "
                "AND provider IN ('local','strm') AND (?='' OR library_key=?) ORDER BY item_id",
                (library_key, library_key),
            )]
            actor_cache = CreatorMatchIndex(conn)
        directory = Directory.read(self.db)
        reparsed = sum(self._parse_local_item(iid, library_key, actor_cache, directory=directory) for iid in ids)
        folder_res = self.auto_bind_creator_folders(library_key=library_key)
        return {
            "ok": True, "reparsed_items": reparsed, "library_key": library_key,
            "folder_bound": int(folder_res.get("total_bound") or 0),
        }

    def _enrich_item_non_jav_online(self, item_id: int) -> dict[str, Any]:
        """Auto-enrich one non-JAV item via StashDB/FansDB/TPDB/Bangumi/DLsite/CN-Studio seed."""
        clients = self._build_clients()
        now = utc_now_iso()
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT * FROM catalog_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                return {"ok": False, "reason": "not_found"}
            ct = str(row["content_type"] or "jav").lower()
            locks = set(_parse_json_list(row["locked_fields_json"]))
            src_row = cconn.execute(
                "SELECT file_path, oshash, duration_sec FROM catalog_sources WHERE item_id = ? ORDER BY id ASC LIMIT 1",
                (item_id,),
            ).fetchone()
            oshash = str(src_row["oshash"] or "") if src_row else ""
            dur = int(src_row["duration_sec"] or row["runtime_sec"] or 0) if src_row else int(row["runtime_sec"] or 0)
            fpath = str(src_row["file_path"] or "") if src_row else ""
            title = str(row["title"] or "")
            number = str(row["number"] or "")
            series_title = str(row["series_title"] or "")

        # Capture each result before another query (e.g. a title fallback) resets the flag.
        network_failures: list[bool] = []

        def record(client: Any, result: Any) -> Any:
            network_failures.append(getattr(client, "last_network_error", False) is True)
            return result

        def miss() -> dict[str, Any]:
            result = {"ok": True, "item_id": item_id, "matched": False}
            if network_failures and all(network_failures):
                result["online_unavailable"] = True
            return result

        # 1. CN Studio instant offline prefix enrichment (`MD-0234` -> `麻豆传媒`) + optional TPDB lookup
        if ct in ("cn", "cn_studio"):
            code = extract_cn_code(number) or extract_cn_code(fpath)
            offline_studio = resolve_cn_studio_by_code(code) if code else ""
            scene: dict[str, Any] | None = None
            if clients["tpdb"] and code:
                tpdb = clients["tpdb"]
                hits = record(tpdb, tpdb.search_jav(code, limit=3)) or record(tpdb, tpdb.search_scenes(code, limit=3))
                if hits:
                    scene = hits[0]
            if scene or offline_studio:
                with self.db.catalog_db() as cconn:
                    updates: dict[str, Any] = {"has_metadata": 1, "updated_at": now}
                    if offline_studio and "studio" not in locks:
                        updates["studio"] = offline_studio
                    if scene:
                        if scene.get("title") and "title" not in locks:
                            updates["title"] = scene["title"]
                        if scene.get("plot") and "plot" not in locks:
                            updates["plot"] = scene["plot"]
                        if scene.get("studio") and "studio" not in locks and not offline_studio:
                            updates["studio"] = scene["studio"]
                        if scene.get("release_date") and "release_date" not in locks:
                            updates["release_date"] = scene["release_date"]
                        if scene.get("cover_url") and "poster" not in locks:
                            updates["poster_path"] = scene["cover_url"]
                        if scene.get("scene_id"):
                            eids = _parse_json_dict(row["external_ids_json"])
                            eids["tpdb"] = scene["scene_id"]
                            updates["external_ids_json"] = json.dumps(eids, ensure_ascii=False)
                        if scene.get("performers") and not ({"actors", "actors_json"} & locks):
                            actor_names = []
                            for p in scene["performers"]:
                                aid, anm = self._upsert_enriched_performer(cconn, p, now)
                                if aid:
                                    cconn.execute("INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?,?)", (item_id, aid))
                                    actor_names.append(anm)
                            if actor_names and "actors" not in locks:
                                updates["actors_json"] = json.dumps(actor_names, ensure_ascii=False)
                    set_sql = ", ".join(f"{k}=?" for k in updates)
                    cconn.execute(f"UPDATE catalog_items SET {set_sql} WHERE id = ?", (*updates.values(), item_id))
                    from server.domains.local_metadata import refresh_local_fts
                    refresh_local_fts(cconn, item_id)
                return {"ok": True, "item_id": item_id, "provider": "tpdb" if scene else "cn_studio_seed"}
            return miss()

        # Prefer an exact DLsite work ID over a fuzzy search for a series.
        dl_code = extract_dlsite_code(f"{number} {title} {fpath}")
        if ct == "anime" and not dl_code and clients["bgm"] is not None:
            query_term = series_title or title
            bgm = clients["bgm"]
            hits = record(bgm, bgm.search_anime(query_term, limit=3)) if query_term.strip() else []
            if hits:
                h = hits[0]
                with self.db.catalog_db() as cconn:
                    eids = _parse_json_dict(row["external_ids_json"])
                    eids["bangumi"] = h["external_id"]
                    updates = {"has_metadata": 1, "external_ids_json": json.dumps(eids, ensure_ascii=False), "updated_at": now}
                    if h.get("title") and "title" not in locks:
                        ep_no = str(row["episode_no"] or "").strip()
                        updates["title"] = f"{h['title']} {ep_no}".strip() if ep_no else h["title"]
                    if h.get("original_title") and "original_title" not in locks:
                        updates["original_title"] = h["original_title"]
                    if h.get("plot") and "plot" not in locks:
                        updates["plot"] = h["plot"]
                    if h.get("release_date") and "release_date" not in locks:
                        updates["release_date"] = h["release_date"]
                    if h.get("cover_url") and "poster" not in locks:
                        updates["poster_path"] = h["cover_url"]
                    if h.get("tags") and "tags" not in locks:
                        cur_t = _parse_json_list(row["tags_json"])
                        updates["tags_json"] = json.dumps(list(dict.fromkeys([*cur_t, *h["tags"]]))[:20], ensure_ascii=False)
                    set_sql = ", ".join(f"{k}=?" for k in updates)
                    cconn.execute(f"UPDATE catalog_items SET {set_sql} WHERE id = ?", (*updates.values(), item_id))
                    from server.domains.local_metadata import refresh_local_fts
                    refresh_local_fts(cconn, item_id)
                return {"ok": True, "item_id": item_id, "provider": "bangumi", "matched": True}

        # 3. 3D / Comic / Custom ASMR -> DLsite (if RJ/VJ/BJ code present!)
        if dl_code and clients["dlsite"] is not None:
            dlsite = clients["dlsite"]
            work = record(dlsite, dlsite.fetch_work(dl_code))
            if work:
                with self.db.catalog_db() as cconn:
                    eids = _parse_json_dict(row["external_ids_json"])
                    eids["dlsite"] = work["external_id"]
                    updates = {"has_metadata": 1, "external_ids_json": json.dumps(eids, ensure_ascii=False), "updated_at": now}
                    if work.get("title") and "title" not in locks:
                        updates["title"] = work["title"]
                    if work.get("plot") and "plot" not in locks:
                        updates["plot"] = work["plot"]
                    if work.get("studio") and "studio" not in locks:
                        updates["studio"] = work["studio"]
                    if work.get("release_date") and "release_date" not in locks:
                        updates["release_date"] = work["release_date"]
                    if work.get("cover_url") and "poster" not in locks:
                        updates["poster_path"] = work["cover_url"]
                    if work.get("tags") and "tags" not in locks:
                        cur_t = _parse_json_list(row["tags_json"])
                        updates["tags_json"] = json.dumps(list(dict.fromkeys([*cur_t, *work["tags"]]))[:20], ensure_ascii=False)
                    if work.get("actors") and not ({"actors", "actors_json"} & locks):
                        for anm in work["actors"]:
                            aid, _ = self._upsert_enriched_performer(
                                cconn,
                                {"name": anm, "source": "dlsite", "creator_kind": "comic_creator"},
                                now,
                            )
                            if aid:
                                cconn.execute("INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?,?)", (item_id, aid))
                        if "actors" not in locks:
                            updates["actors_json"] = json.dumps(work["actors"], ensure_ascii=False)
                    set_sql = ", ".join(f"{k}=?" for k in updates)
                    cconn.execute(f"UPDATE catalog_items SET {set_sql} WHERE id = ?", (*updates.values(), item_id))
                    from server.domains.local_metadata import refresh_local_fts
                    refresh_local_fts(cconn, item_id)
                return {"ok": True, "item_id": item_id, "provider": "dlsite", "matched": True}

        # 4. Western & FansDB/OF/Selfie -> StashDB / FansDB / ThePornDB (OSHash fingerprint FIRST, then text!)
        if ct in ("western", "cn_selfie"):
            matched_scene = None
            match_provenance = "fingerprint"
            if oshash:
                for client in clients["stash_clients"]:
                    hits = record(client, client.find_scenes_by_fingerprints(oshash, duration_sec=dur))
                    if hits:
                        matched_scene = hits[0]
                        break
                if matched_scene is None and clients["tpdb"] is not None:
                    tpdb = clients["tpdb"]
                    hits = record(tpdb, tpdb.search_scenes(oshash=oshash, limit=3))
                    if hits:
                        matched_scene = hits[0]

            if matched_scene is None and title:
                candidates = []
                providers = [*clients["stash_clients"]]
                if clients["tpdb"] is not None:
                    providers.append(clients["tpdb"])
                for client in providers:
                    hits = (client.search_scenes(query=title, limit=5) if client is clients["tpdb"]
                            else client.search_scenes(title, limit=5))
                    record(client, hits)
                    candidates.extend(hits)
                    supported = [h for h in hits if _corroborates_scene(row, dur, h)]
                    if len(supported) == 1:
                        matched_scene = supported[0]
                        match_provenance = "text_corroborated"
                        break
                    if len(supported) > 1:
                        break
                if candidates and matched_scene is None:
                    return {
                        "ok": True, "item_id": item_id, "matched": False, "ambiguous": True,
                        "match_provenance": "text_ambiguous", "candidates": candidates,
                    }

            if matched_scene:
                src_name = matched_scene["source"]
                scene_id = matched_scene["scene_id"]
                with self.db.catalog_db() as cconn:
                    cconn.execute("BEGIN IMMEDIATE")
                    merged_into = None
                    if match_provenance in ("fingerprint", "text_corroborated"):
                        merged_into = self._merge_duplicate_item_by_external_id(cconn, item_id, src_name, scene_id, now)
                    target_id = merged_into or item_id
                    trow = cconn.execute("SELECT locked_fields_json, external_ids_json, tags_json FROM catalog_items WHERE id = ?", (target_id,)).fetchone()
                    tlocks = set(_parse_json_list(trow["locked_fields_json"])) if trow else set()
                    eids = _parse_json_dict(trow["external_ids_json"]) if trow else {}
                    eids[src_name] = scene_id
                    updates = {"has_metadata": 1, "external_ids_json": json.dumps(eids, ensure_ascii=False), "updated_at": now}
                    if matched_scene.get("title") and "title" not in tlocks:
                        updates["title"] = matched_scene["title"]
                    if matched_scene.get("plot") and "plot" not in tlocks:
                        updates["plot"] = matched_scene["plot"]
                    if matched_scene.get("studio") and "studio" not in tlocks:
                        updates["studio"] = matched_scene["studio"]
                    if matched_scene.get("release_date") and "release_date" not in tlocks:
                        updates["release_date"] = matched_scene["release_date"]
                    if matched_scene.get("cover_url") and "poster" not in tlocks:
                        updates["poster_path"] = matched_scene["cover_url"]
                    if matched_scene.get("tags") and "tags" not in tlocks:
                        cur_t = _parse_json_list(trow["tags_json"]) if trow else []
                        updates["tags_json"] = json.dumps(list(dict.fromkeys([*cur_t, *matched_scene["tags"]]))[:24], ensure_ascii=False)
                    actor_names = []
                    for p in (matched_scene.get("performers") or []) if not ({"actors", "actors_json"} & tlocks) else []:
                        aid, anm = self._upsert_enriched_performer(cconn, p, now)
                        if aid:
                            cconn.execute("INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?,?)", (target_id, aid))
                            actor_names.append(anm)
                    if actor_names and "actors" not in tlocks:
                        updates["actors_json"] = json.dumps(actor_names, ensure_ascii=False)
                    set_sql = ", ".join(f"{k}=?" for k in updates)
                    cconn.execute(f"UPDATE catalog_items SET {set_sql} WHERE id = ?", (*updates.values(), target_id))
                    from server.domains.local_metadata import refresh_local_fts
                    refresh_local_fts(cconn, target_id)
                if merged_into:
                    self.db.replay_key_migrations()
                return {
                    "ok": True,
                    "item_id": target_id,
                    "merged_into": merged_into,
                    "match_provenance": match_provenance,
                    "provider": src_name,
                    "matched": True,
                    "performers_linked": len(actor_names),
                }

        return miss()

    def enrich_creator(self, creator_id: int) -> dict[str, Any]:
        """Query StashDB / FansDB / ThePornDB for one creator profile and enrich unlocked fields."""
        from server.db.actor_identity import remember, valid_alias
        from server.domains.actor_merge import profile_mismatch
        from server.scraper.actor_aliases import bound_entity, wikidata_aliases

        clients = self._build_clients()
        now = utc_now_iso()
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT * FROM actors WHERE id = ?", (creator_id,)).fetchone()
            if not row:
                raise FileNotFoundError(f"创作者不存在：#{creator_id}")
            name = str(row["canonical_name"] or "").strip()
            sh = str(row["social_handle"] or "").strip().lstrip("@")
            search_terms = [t for t in dict.fromkeys([name, sh]) if t]

        entity = bound_entity(row)
        labels, label_status = wikidata_aliases(row, self.proxy_router, self._transport)
        matched_perf: dict[str, Any] | None = None
        for term in search_terms:
            for sc in clients["stash_clients"]:
                hits = sc.find_performers(term, per_page=5)
                if hits:
                    # Prefer exact name/alias match
                    hits = [h for h in hits if h["name"].casefold() == term.casefold()
                            or any(a.casefold() == term.casefold() for a in h.get("aliases") or [])]
                    if len(hits) == 1:
                        matched_perf = hits[0]
                        break
            if matched_perf:
                break
            if clients["tpdb"] is not None:
                hits = clients["tpdb"].search_performers(term, limit=5)
                hits = [h for h in hits if h["name"].casefold() == term.casefold()
                        or any(a.casefold() == term.casefold() for a in h.get("aliases") or [])]
                if len(hits) == 1:
                    matched_perf = hits[0]
                    break

        with self.db.catalog_db() as cconn:
            cconn.execute("BEGIN IMMEDIATE")
            row = cconn.execute("SELECT * FROM actors WHERE id = ?", (creator_id,)).fetchone()
            if not row or row["canonical_name"].strip() != name or bound_entity(row) != entity:
                return {"ok": True, "creator_id": creator_id, "matched": False, "labels": "changed"}
            added = remember(cconn, creator_id, labels, now) if labels else 0
            if not matched_perf:
                return {"ok": True, "creator_id": creator_id, "matched": bool(labels),
                        "provider": "wikidata" if labels else "", "labels": label_status, "added": added}
            row = cconn.execute("SELECT * FROM actors WHERE id=?", (creator_id,)).fetchone()
            locks = set(_parse_json_list(row["locked_fields_json"]))
            eids = _parse_json_dict(row["external_ids_json"])
            src = matched_perf["source"]
            if profile_mismatch(row, matched_perf.get("birthday"), matched_perf.get("gender"),
                                {src: matched_perf.get("external_id")}):
                return {"ok": True, "creator_id": creator_id, "matched": bool(labels),
                        "labels": label_status, "added": added, "provider_conflict": True}
            if matched_perf.get("external_id"):
                if eids.get(src) and str(eids[src]) != str(matched_perf["external_id"]):
                    return {"ok": True, "creator_id": creator_id, "matched": bool(labels),
                            "labels": label_status, "added": added, "provider_conflict": True}
                if not locks & {"external_ids", "external_ids_json"}:
                    eids[src] = matched_perf["external_id"]
            cur_al = _parse_aliases_json(row["aliases_json"])
            incoming = [s.strip() for s in matched_perf.get("aliases") or [] if valid_alias(s) and s.strip() != name]
            merged_al = cur_al if locks & {"aliases", "aliases_json"} else list(dict.fromkeys([*cur_al, *incoming]))
            new_av = str(row["avatar_path"] or "")
            if "avatar_path" not in locks and matched_perf.get("avatar_url"):
                new_av = matched_perf["avatar_url"]
            new_sh = str(row["social_handle"] or "")
            if "social_handle" not in locks and matched_perf.get("social_handle"):
                new_sh = matched_perf["social_handle"]
            new_pl = str(row["platform"] or "")
            if "platform" not in locks and matched_perf.get("platform"):
                new_pl = matched_perf["platform"]
            new_bio = str(row["bio_json"] or "{}")
            if not locks & {"bio", "bio_json"} and matched_perf.get("bio"):
                new_bio = _with_bio(new_bio, matched_perf["bio"])
            cconn.execute(
                "UPDATE actors SET aliases_json=?, avatar_path=?, social_handle=?, platform=?, bio_json=?, "
                "external_ids_json=?, profile_source=?, updated_at=? WHERE id=?",
                (
                    json.dumps(merged_al, ensure_ascii=False),
                    new_av,
                    new_sh,
                    new_pl,
                    new_bio,
                    json.dumps(eids, ensure_ascii=False),
                    src,
                    now,
                    creator_id,
                ),
            )
        return {"ok": True, "creator_id": creator_id, "matched": True, "provider": src, "external_id": matched_perf.get("external_id"),
                "labels": label_status, "added": added}

    def auto_extract_creator_avatar(self, creator_id: int) -> dict[str, Any]:
        """Auto-extract a 1:1 YuNet face portrait avatar from a creator's local non-cloud videos (STRICT cloud guard!)."""
        with self.db.catalog_db() as cconn:
            arow = cconn.execute("SELECT id, avatar_path, locked_fields_json FROM actors WHERE id = ?", (creator_id,)).fetchone()
            if not arow:
                return {"ok": False, "reason": "not_found"}
            locks = set(_parse_json_list(arow["locked_fields_json"]))
            if "avatar_path" in locks or str(arow["avatar_path"] or "").strip():
                return {"ok": True, "skipped": "already_has_or_locked"}

            # 0. Zero-cloud-IO fast path: score up to 12 locally cached covers/stills with YuNet face detection!
            cached_imgs: list[Path] = []
            seen_img: set[str] = set()
            for crow in cconn.execute(
                "SELECT ci.poster_path, ci.fanart_path FROM catalog_items ci "
                "JOIN item_actors ia ON ia.item_id = ci.id "
                "WHERE ia.actor_id = ? AND (ci.poster_path != '' OR ci.fanart_path != '') "
                "ORDER BY ci.updated_at DESC LIMIT 16",
                (creator_id,),
            ).fetchall():
                for p_str in (str(crow["poster_path"] or ""), str(crow["fanart_path"] or "")):
                    if not p_str or p_str in seen_img or p_str.startswith(("http://", "https://")):
                        continue
                    pp = Path(p_str)
                    if pp.is_file() and pp.stat().st_size >= 1024:
                        seen_img.add(p_str)
                        cached_imgs.append(pp)
                        if len(cached_imgs) >= 12:
                            break
                if len(cached_imgs) >= 12:
                    break

            # Find local non-cloud video sources for this creator
            rows = cconn.execute(
                "SELECT cs.file_path, cs.library_key, cs.duration_sec, vf.preview_frames_json "
                "FROM item_actors ia "
                "JOIN catalog_sources cs ON cs.item_id = ia.item_id "
                "LEFT JOIN video_fingerprints vf ON vf.source_id = cs.id "
                "WHERE ia.actor_id = ? AND cs.is_online = 1 AND cs.file_path != '' "
                "ORDER BY cs.id DESC LIMIT 6",
                (creator_id,),
            ).fetchall()

            lib_cloud_cache: dict[str, bool] = {}
            cand_frames: list[Path] = list(cached_imgs)
            tmp_dir = self.assets_dir / "vhash_previews"
            if len(cand_frames) < 4:
                for r in rows:
                    lk = str(r["library_key"] or "")
                    fp = Path(str(r["file_path"] or ""))
                    if fp.suffix.lower() == ".strm":
                        continue
                    if lk not in lib_cloud_cache:
                        lib_cloud_cache[lk] = is_library_cloud_mount(self.db, lk)
                    if lib_cloud_cache[lk]:
                        continue  # HARD GUARD: NEVER read cloud-mount videos!
                    pv_list = _parse_json_list(r["preview_frames_json"])
                    for p in pv_list:
                        pp = Path(p)
                        if pp.is_file():
                            cand_frames.append(pp)
                    if len(cand_frames) < 4 and fp.is_file():
                        gen = extract_skip_intro_previews(
                            fp,
                            tmp_dir,
                            key_prefix=f"cr_{creator_id}_{fp.stem[:12]}",
                            duration_sec=int(r["duration_sec"] or 0),
                            count=4,
                        )
                        cand_frames.extend(Path(g) for g in gen)
                    if len(cand_frames) >= 8:
                        break

        if not cand_frames:
            # Fast fallback: smart-crop existing local frame poster/cover using YuNet
            fb = self.crop_actor_portrait_avatar(creator_id)
            if fb.get("ok") and fb.get("avatar_path"):
                return {"ok": True, "creator_id": creator_id, "avatar_path": fb["avatar_path"], "method": fb.get("method")}
            return {"ok": True, "skipped": "no_local_frames"}

        out_av = self.assets_dir / "creator_avatars" / f"creator_avatar_{creator_id}.webp"
        if not _extract_best_face_avatar(cand_frames[:8], out_av):
            fb = self.crop_actor_portrait_avatar(creator_id)
            if fb.get("ok") and fb.get("avatar_path"):
                return {"ok": True, "creator_id": creator_id, "avatar_path": fb["avatar_path"], "method": fb.get("method")}
            return {"ok": True, "skipped": "extract_failed"}

        with self.db.catalog_db() as cconn:
            cconn.execute(
                "UPDATE actors SET avatar_path = ?, updated_at = ? WHERE id = ? AND avatar_path = ''",
                (str(out_av), utc_now_iso(), creator_id),
            )
        return {"ok": True, "creator_id": creator_id, "avatar_path": str(out_av)}

    def auto_bootstrap_creators(
        self,
        *,
        run_external_enrich: bool = True,
        run_llm_normalize: bool = True,
        run_yunet_avatars: bool = True,
        max_enrich_items: int = 30,
    ) -> dict[str, Any]:
        """Zero-Click Creator Bootstrap Pipeline:
        1. Enrich un-enriched non-JAV items via StashDB / FansDB / TPDB / Bangumi / DLsite / CN seed.
        2. Auto-promote high-confidence unclaimed creators (studios from AI comic-drama, @handles,
           subfolders, recurring tokens >= 2 excluding `creator_blocklist`).
        3. Optional LLM batch alias normalization (merges `XYHH` + `小樱花花` automatically!).
        4. Auto-extract YuNet 1:1 face avatars for local creators missing avatars.
        """
        now = utc_now_iso()
        enriched_items = 0
        auto_created = 0
        auto_claimed = 0
        llm_merged = 0
        llm_dropped = 0
        avatars_extracted = 0
        seeded = self.creators.bootstrap_creators()
        auto_created += seeded["created"]
        auto_claimed += seeded["claimed"]
        reparsed = self.reparse_non_jav_catalog()

        # Stage 0: Built-in gfriends avatar index auto-sync (zero-click, 7-day cache)
        gfriends_synced = 0
        if run_external_enrich and self.providers_cfg.get_raw_config().get("gfriends_enabled", True):
            try:
                pm = CreatorPackManager(
                    self.db,
                    self.creators,
                    proxy_router=self.proxy_router,
                    transport=self._transport,
                )
                gf = pm.ensure_gfriends_synced(force=False)
                if gf.get("ok"):
                    gfriends_synced = int(gf.get("applied") or gf.get("entries_parsed") or 0)
            except Exception:
                pass

        # Stage 1: External open-metadata enrichment for non-JAV items missing metadata
        if run_external_enrich:
            with self.db.catalog_db() as cconn:
                cand_ids = [
                    int(r["id"])
                    for r in cconn.execute(
                        "SELECT id FROM catalog_items "
                        "WHERE content_type NOT IN ('jav', 'fc2', 'clip') AND (has_metadata = 0 OR external_ids_json = '{}') "
                        "ORDER BY updated_at DESC LIMIT ?",
                        (max(1, min(100, int(max_enrich_items))),),
                    ).fetchall()
                ]
            for iid in cand_ids:
                res = self.enrich_item_non_jav(iid)
                if res.get("matched") or res.get("provider"):
                    enriched_items += 1

        # Stage 2: High-confidence auto-promotion (AI comic-drama studios + cold-start recurring tokens >= 2)
        with self.db.catalog_db() as cconn:
            blocked = {
                str(r["token_norm"]).strip().lower()
                for r in cconn.execute("SELECT token_norm FROM creator_blocklist").fetchall()
            }
            # Extract studios from comic_3d filenames (`【玄机3D工作室】...`)
            studio_items: dict[str, list[int]] = defaultdict(list)
            for r in cconn.execute(
                "SELECT ci.id, cs.file_path FROM catalog_items ci "
                "JOIN catalog_sources cs ON cs.item_id = ci.id "
                "WHERE ci.content_type IN ('comic_3d', 'anime') AND cs.file_path != ''"
            ).fetchall():
                epd = parse_episode_details(str(r["file_path"]), str(Path(str(r["file_path"])).parent))
                st = str(epd.get("detected_studio") or "").strip()
                if st and st.lower() not in blocked and st.lower() not in _CLUSTER_STOPWORDS:
                    studio_items[st].append(int(r["id"]))

        for st_name, iids in studio_items.items():
            res = self.creators.create_or_update_creator(
                name=st_name,
                creator_kind="comic_creator",
                retroactive_claim=False,
                explicit_item_ids=sorted(set(iids)),
                profile_source="auto_extracted",
            )
            if res.get("created"):
                auto_created += 1
            auto_claimed += int(res.get("claimed_count") or 0)

        # Stage 2A: Universal subfolder-to-creator unification for cn_selfie items still missing a creator
        # (merges Traditional/Simplified & aliases into existing creators first — never creates duplicate islands!)
        from server.media.metadata_common import path_context

        folder_groups: dict[str, tuple[str, list[int]]] = {}
        from server.domains.creators import _NOT_PRIVATE
        by_item: dict[int, dict[str, str]] = defaultdict(dict)
        conflicting = set()
        with self.db.catalog_db() as cconn:
            lib_roots = {
                str(r["library_key"]): str(r["root_path"] or "")
                for r in cconn.execute("SELECT library_key, root_path FROM libraries").fetchall()
            }
            index = CreatorMatchIndex(cconn)
            unclaimed_rows = cconn.execute(
                "SELECT ci.id, cs.file_path, cs.library_key "
                "FROM catalog_items ci JOIN catalog_sources cs ON cs.item_id = ci.id "
                "WHERE ci.content_type = 'cn_selfie' AND cs.is_online = 1 "
                "AND COALESCE(ci.actors_json, '[]') IN ('', '[]') "
                "AND NOT EXISTS(SELECT 1 FROM item_actors x WHERE x.item_id=ci.id) "
                "AND NOT EXISTS(SELECT 1 FROM catalog_sources other WHERE other.item_id=ci.id AND other.id<>cs.id) "
                f"AND {_NOT_PRIVATE} ORDER BY ci.id,cs.id"
            ).fetchall()
            for r in unclaimed_rows:
                root = lib_roots.get(str(r["library_key"] or ""), "")
                _stem, parents = path_context(str(r["file_path"] or ""), root)
                # Never climb into OS/mount/library-root directories when root_path is unknown
                scan_parents = parents[:2] if root else parents[:1]
                item_id = int(r["id"])
                if len(folder_names("/".join(scan_parents))) > 1:
                    conflicting.add(item_id)
                    continue
                picked_name = ""
                for p in scan_parents:
                    cand = clean_creator_folder_name(p)
                    if cand and cand.casefold() not in blocked:
                        picked_name = cand
                        break
                if not picked_name:
                    continue
                owners = index.credit_owners([picked_name])
                if len(owners) > 1:
                    conflicting.add(item_id)
                    continue
                owner = index.rows[next(iter(owners))] if owners else None
                if owner and not owner["auto_match_enabled"]:
                    conflicting.add(item_id)
                    continue
                if owner and owner["creator_kind"] not in KINDS:
                    # Alias hits cannot establish an older structured role.
                    if (owner["canonical_name"] != picked_name or not declared_person(
                            cconn.execute("SELECT * FROM actors WHERE id=?", (owner["id"],)).fetchone())):
                        conflicting.add(item_id)
                        continue
                canonical = owner["canonical_name"] if owner else picked_name
                by_item[item_id][to_simplified_zh(canonical).casefold()] = canonical

        # A joined file may have several active sources. Never let SQL row order
        # decide its owner, or promote the same conflict as a repeated token.
        for item_id, names in by_item.items():
            if len(names) != 1 or item_id in conflicting:
                conflicting.add(item_id)
                continue
            group_key, canonical = next(iter(names.items()))
            folder_groups.setdefault(group_key, (canonical, []))[1].append(item_id)

        for _gk, (cr_name, iids) in folder_groups.items():
            if not iids:
                continue
            res = self.creators.create_or_update_creator(
                name=cr_name,
                creator_kind="cn_selfie",
                retroactive_claim=False,
                explicit_item_ids=sorted(set(iids)),
                profile_source="auto_folder",
            )
            if res.get("created"):
                auto_created += 1
            auto_claimed += int(res.get("claimed_count") or 0)

        # Stage 2B: Promote recurring unclaimed creator tokens (>= 2 items) automatically!
        sugs = self.creators.suggest_unclaimed_creators(min_count=2, limit=30)
        for s in sugs:
            nm = str(s.get("name") or "").strip()
            item_ids = [i for i in s.get("item_ids", ()) if i not in conflicting]
            if not nm or nm.lower() in blocked or uncertain(nm) or len(set(item_ids)) < 2:
                continue
            res = self.creators.create_or_update_creator(
                name=nm,
                creator_kind=str(s.get("creator_kind") or "cn_selfie"),
                aliases=s.get("aliases") or [],
                social_handle=str(s.get("social_handle") or ""),
                retroactive_claim=True,
                explicit_item_ids=item_ids,
                profile_source="auto_extracted",
            )
            if res.get("created"):
                auto_created += 1
            auto_claimed += int(res.get("claimed_count") or 0)

        # Stage 3: Optional LLM batch alias normalization (tiny token cost, strictly budget/breaker-guarded)
        if run_llm_normalize and self.llm_core is not None:
            lres = self.normalize_creators_with_llm()
            llm_merged = int(lres.get("merged") or 0)
            llm_dropped = int(lres.get("dropped") or 0)

        # Stage 4: Auto YuNet 1:1 face avatar extraction (0-cloud-IO cached covers first, then local video frames)
        if run_yunet_avatars and self.providers_cfg.get_raw_config().get("auto_yunet_avatar", True):
            with self.db.catalog_db() as cconn:
                no_av_ids = [
                    int(r["id"])
                    for r in cconn.execute(
                        "SELECT id FROM actors WHERE creator_kind != 'jav_actor' AND avatar_path = '' LIMIT 250"
                    ).fetchall()
                ]
            for cid in no_av_ids:
                ares = self.auto_extract_creator_avatar(cid)
                if ares.get("avatar_path"):
                    avatars_extracted += 1

        return {
            "ok": True,
            "gfriends_synced": gfriends_synced,
            "reparsed_items": reparsed["reparsed_items"],
            "enriched_items": enriched_items,
            "auto_created_creators": auto_created,
            "auto_claimed_items": auto_claimed,
            "llm_merged": llm_merged,
            "llm_dropped_noise": llm_dropped,
            "avatars_extracted": avatars_extracted,
            "ran_at": now,
        }

    def crop_actor_portrait_avatar(self, actor_id: int, *, image_path: str = "") -> dict[str, Any]:
        """Reuse built-in OpenCV YuNet face detector to smart-crop a 1:1 400x400 WebP face avatar
        from a full-body/half-body actor portrait or one of the actor's item covers."""
        with self.db.catalog_db() as cconn:
            arow = cconn.execute(
                "SELECT id, canonical_name, avatar_path, locked_fields_json FROM actors WHERE id = ?",
                (int(actor_id),),
            ).fetchone()
            if not arow:
                raise FileNotFoundError(f"演员/创作者不存在：{actor_id}")
            cand_img = (image_path or "").strip() or str(arow["avatar_path"] or "").strip()
            if not cand_img or cand_img.startswith(("http://", "https://")) or not Path(cand_img).is_file():
                crow = cconn.execute(
                    "SELECT ci.poster_path, ci.fanart_path FROM catalog_items ci "
                    "JOIN item_actors ia ON ia.item_id = ci.id "
                    "WHERE ia.actor_id = ? AND (ci.poster_path != '' OR ci.fanart_path != '') "
                    "ORDER BY ci.updated_at DESC LIMIT 1",
                    (int(actor_id),),
                ).fetchone()
                if crow:
                    for p_str in (str(crow["poster_path"] or ""), str(crow["fanart_path"] or "")):
                        if p_str and Path(p_str).is_file():
                            cand_img = p_str
                            break
        if not cand_img or not Path(cand_img).is_file():
            return {"ok": False, "error": "暂无可用的本地全身照或封面图可供人脸裁剪"}

        try:
            with Image.open(cand_img) as im:
                rgb = im.convert("RGB")
                w, h = rgb.size
                cx, cy, side = w // 2, int(h * 0.32), max(64, min(w, h))
                face_detected = False
                try:
                    import numpy as np

                    det = _get_yunet_detector()
                    if det is not None:
                        arr = np.array(rgb)[:, :, ::-1].copy()
                        det.setInputSize((w, h))
                        _, faces = det.detect(arr)
                        if faces is not None and len(faces) > 0:
                            best = max(faces, key=lambda f: float(f[14]) * (float(f[2]) * float(f[3])) ** 0.35)
                            fx, fy, fw, fh = float(best[0]), float(best[1]), float(best[2]), float(best[3])
                            cx = int(fx + fw * 0.5)
                            cy = int(fy + fh * 0.48)
                            side = int(max(fw, fh) * 2.2)
                            side = max(120, min(side, min(w, h)))
                            face_detected = True
                except Exception:
                    pass

                half = side // 2
                left = max(0, min(w - side, cx - half))
                top = max(0, min(h - side, cy - half))
                cropped = rgb.crop((left, top, left + side, top + side)).resize((400, 400), Image.Resampling.LANCZOS)
                out_dir = self.assets_dir / "avatars"
                out_dir.mkdir(parents=True, exist_ok=True)
                out_file = out_dir / f"yunet_actor_{int(actor_id)}.webp"
                cropped.save(out_file, format="WEBP", quality=86, method=4)
        except Exception as exc:
            return {"ok": False, "error": f"人脸裁图失败：{exc}"}

        now = utc_now_iso()
        with self.db.catalog_db() as cconn:
            cconn.execute(
                "UPDATE actors SET avatar_path = ?, updated_at = ? WHERE id = ?",
                (str(out_file), now, int(actor_id)),
            )
        return {
            "ok": True,
            "actor_id": int(actor_id),
            "avatar_path": str(out_file),
            "face_detected": face_detected,
            "method": "yunet_face_crop" if face_detected else "upper_center_crop",
        }

    def normalize_creators_with_llm(self, *, max_creators: int = 30) -> dict[str, Any]:
        """Single low-cost LLM call to merge split aliases (e.g. `XYHH` + `小樱花花`) & drop garbage tokens."""
        if self.llm_core is None:
            return {"ok": True, "skipped": "no_llm"}
        with self.db.catalog_db() as cconn:
            rows = [
                dict(r)
                for r in cconn.execute(
                    "SELECT id, canonical_name, aliases_json, social_handle, profile_source, locked_fields_json "
                    "FROM actors WHERE creator_kind != 'jav_actor' AND profile_source = 'auto_extracted' "
                    "ORDER BY id DESC LIMIT ?",
                    (max(2, min(50, int(max_creators))),),
                ).fetchall()
            ]
        if len(rows) < 2:
            return {"ok": True, "merged": 0, "dropped": 0}

        # Exclude manually locked creators from destructive drops
        summary_lines = []
        by_name: dict[str, dict[str, Any]] = {}
        for r in rows:
            nm = str(r["canonical_name"])
            by_name[nm.lower()] = r
            als = _parse_aliases_json(r["aliases_json"])
            summary_lines.append(f"- {nm} (handle={r['social_handle'] or 'none'}, aliases={als})")

        sys_prompt = (
            "You are a media catalog entity normalizer. Given a list of auto-extracted creator names from UGC/selfie videos, "
            "return ONLY valid JSON: {\"merges\": [{\"keep\": \"CanonicalName\", \"merge\": [\"Alias1\", \"Alias2\"]}], "
            "\"drop_noise\": [\"NotACreatorWord\"]}. Only merge names that clearly refer to the SAME person "
            "(e.g. abbreviation/pinyin/handle like XYHH & 小樱花花 & @xyhh). Put generic words (resolution, site ads, clothes) in drop_noise."
        )
        user_prompt = "Creators:\n" + "\n".join(summary_lines)
        try:
            res = self.llm_core.chat_complete(sys_prompt, user_prompt, task_type="creator_norm", pool="backfill", max_tokens=600)
            txt = str((res or {}).get("text") or "").strip()
            m_json = re.search(r"\{[\s\S]*\}", txt)
            if not m_json:
                return {"ok": True, "merged": 0, "dropped": 0}
            plan = json.loads(m_json.group(0))
        except Exception as exc:
            return {"ok": False, "error": str(exc), "merged": 0, "dropped": 0}

        merged_n = 0
        dropped_n = 0
        for grp in plan.get("merges") or []:
            if not isinstance(grp, dict):
                continue
            keep_row = by_name.get(str(grp.get("keep") or "").strip().lower())
            if not keep_row:
                continue
            m_ids = []
            for alias_nm in grp.get("merge") or []:
                ar = by_name.get(str(alias_nm or "").strip().lower())
                if ar and int(ar["id"]) != int(keep_row["id"]):
                    m_ids.append(int(ar["id"]))
            if m_ids:
                self.creators.merge_creators(int(keep_row["id"]), m_ids)
                merged_n += len(m_ids)

        for noise_nm in plan.get("drop_noise") or []:
            nr = by_name.get(str(noise_nm or "").strip().lower())
            if nr and not _parse_json_list(nr["locked_fields_json"]):
                self.creators.dismiss_creator_and_block(int(nr["id"]))
                dropped_n += 1

        return {"ok": True, "merged": merged_n, "dropped": dropped_n}

    def test_provider(
        self,
        provider: str = "all",
        *,
        overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Live connectivity & API key verification for StashDB / FansDB / Custom StashBox / TPDB / Bangumi / DLsite."""
        raw_cfg = self.providers_cfg.get_raw_config()
        ov = overrides or {}
        for k, v in ov.items():
            if v is not None and str(v).strip() not in ("", "****"):
                raw_cfg[k] = v

        def _http_kw(url: str, headers: dict[str, str], timeout: float = 8.0) -> dict[str, Any]:
            kw: dict[str, Any] = {"timeout": timeout, "follow_redirects": True, "headers": headers}
            if self._transport is not None:
                kw["transport"] = self._transport
            elif self.proxy_router is not None:
                kw["trust_env"] = False
                _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
                if px:
                    kw["proxy"] = px
            return kw

        def _connection_message(exc: Exception) -> str:
            detail = str(exc)
            cause = exc.__cause__ or exc.__context__
            if cause:
                detail += " " + str(cause)
            if isinstance(exc, httpx.ConnectError) and re.search(r"ssl|eof|tls", detail, re.I):
                return '直连被重置（TLS EOF）：若 NAS 使用旁路由/分流代理，请将 stashdb.org 与 api.theporndb.net 加入代理规则，或在「网络与代理」填写刮削代理后重试'
            return f"无法连接（请检查「网络与代理」中的刮削代理）：{type(exc).__name__}"

        def _test_stashbox(key_id: str, label: str, url: str, api_key: str) -> dict[str, Any]:
            if not url:
                return {"provider": key_id, "label": label, "ok": False, "configured": False, "message": "未填写接口地址"}
            if not api_key:
                return {"provider": key_id, "label": label, "ok": False, "configured": False, "message": "未填写 API 密钥"}
            t0 = _time.perf_counter()
            try:
                kw = _http_kw(url, {"ApiKey": api_key, "Content-Type": "application/json", "User-Agent": "AVera-Metadata/1.0"})
                with httpx.Client(**kw) as hc:
                    resp = hc.post(url, json={"query": "{ version { version } }"})
                ms = int((_time.perf_counter() - t0) * 1000)
                if resp.status_code == 200:
                    body = resp.json() if resp.content else {}
                    if isinstance(body, dict) and body.get("errors") and not body.get("data"):
                        err_msg = str((body["errors"][0] or {}).get("message") or "鉴权失败")
                        return {"provider": key_id, "label": label, "ok": False, "configured": True, "status_code": 200, "latency_ms": ms, "message": f"密钥未通过验证：{err_msg}"}
                    ver = str(((body.get("data") or {}).get("version") or {}).get("version") or "")
                    return {"provider": key_id, "label": label, "ok": True, "configured": True, "status_code": 200, "latency_ms": ms, "message": f"连接正常 · 密钥有效{f' ({ver})' if ver else ''} · {ms}ms"}
                if resp.status_code in (401, 403):
                    return {"provider": key_id, "label": label, "ok": False, "configured": True, "status_code": resp.status_code, "latency_ms": ms, "message": f"HTTP {resp.status_code}：API 密钥无效或无权限，请核对后重试"}
                return {"provider": key_id, "label": label, "ok": False, "configured": True, "status_code": resp.status_code, "latency_ms": ms, "message": f"服务端返回 HTTP {resp.status_code}"}
            except Exception as exc:
                ms = int((_time.perf_counter() - t0) * 1000)
                return {"provider": key_id, "label": label, "ok": False, "configured": True, "status_code": 0, "latency_ms": ms, "message": _connection_message(exc)}

        def _test_tpdb() -> dict[str, Any]:
            url = (str(raw_cfg.get("tpdb_url") or TPDB_DEFAULT_BASE_URL).rstrip("/")) + "/performers?per_page=1"
            api_key = str(raw_cfg.get("tpdb_api_key") or "").strip()
            if not api_key:
                return {"provider": "tpdb", "label": "ThePornDB", "ok": False, "configured": False, "message": "未填写 Bearer Token"}
            t0 = _time.perf_counter()
            try:
                kw = _http_kw(url, {"Authorization": f"Bearer {api_key}", "Accept": "application/json", "User-Agent": "AVera-Metadata/1.0"})
                with httpx.Client(**kw) as hc:
                    resp = hc.get(url)
                ms = int((_time.perf_counter() - t0) * 1000)
                if resp.status_code == 200:
                    return {"provider": "tpdb", "label": "ThePornDB", "ok": True, "configured": True, "status_code": 200, "latency_ms": ms, "message": f"连接正常 · Token 有效 · {ms}ms"}
                if resp.status_code in (401, 403):
                    return {"provider": "tpdb", "label": "ThePornDB", "ok": False, "configured": True, "status_code": resp.status_code, "latency_ms": ms, "message": f"HTTP {resp.status_code}：Bearer Token 无效，请在 theporndb.net 重新复制"}
                return {"provider": "tpdb", "label": "ThePornDB", "ok": False, "configured": True, "status_code": resp.status_code, "latency_ms": ms, "message": f"服务端返回 HTTP {resp.status_code}"}
            except Exception as exc:
                ms = int((_time.perf_counter() - t0) * 1000)
                return {"provider": "tpdb", "label": "ThePornDB", "ok": False, "configured": True, "status_code": 0, "latency_ms": ms, "message": _connection_message(exc)}

        def _test_bangumi() -> dict[str, Any]:
            view = sites(self.db)
            url = "https://api.bgm.tv/v0/subjects/1"
            tok = str(raw_cfg.get("bangumi_token") or "").strip()
            hdrs = {"User-Agent": "AVera/1.0 (https://github.com/dogmicats/AVera)", "Accept": "application/json"}
            if tok:
                hdrs["Authorization"] = f"Bearer {tok}"
            else:
                url = view.url("bangumi", url)
            t0 = _time.perf_counter()
            try:
                options = _http_kw(url, hdrs)
                with httpx.Client(**(options if tok else view.client_options("bangumi", url, options))) as hc:
                    resp = hc.get(url)
                ms = int((_time.perf_counter() - t0) * 1000)
                if resp.status_code == 200:
                    return {"provider": "bangumi", "label": "Bangumi (里番免密钥)", "ok": True, "configured": True, "status_code": 200, "latency_ms": ms, "message": f"连接正常 · 免密钥可用 · {ms}ms"}
                return {"provider": "bangumi", "label": "Bangumi (里番免密钥)", "ok": False, "configured": True, "status_code": resp.status_code, "latency_ms": ms, "message": f"返回 HTTP {resp.status_code}"}
            except Exception as exc:
                ms = int((_time.perf_counter() - t0) * 1000)
                return {"provider": "bangumi", "label": "Bangumi (里番免密钥)", "ok": False, "configured": True, "status_code": 0, "latency_ms": ms, "message": _connection_message(exc)}

        def _test_dlsite() -> dict[str, Any]:
            view = sites(self.db)
            url = view.url("dlsite", "https://www.dlsite.com/maniax/api/=/product.json?workno=RJ01000001&locale=zh_CN")
            t0 = _time.perf_counter()
            try:
                options = _http_kw(url, {"User-Agent": "Mozilla/5.0 AVera-Metadata/1.0", "Cookie": "adultchecked=1"})
                with httpx.Client(**view.client_options("dlsite", url, options)) as hc:
                    resp = hc.get(url)
                ms = int((_time.perf_counter() - t0) * 1000)
                if resp.status_code in (200, 404):
                    return {"provider": "dlsite", "label": "DLsite (3D/音声免密钥)", "ok": True, "configured": True, "status_code": resp.status_code, "latency_ms": ms, "message": f"连接正常 · 免密钥可用 · {ms}ms"}
                return {"provider": "dlsite", "label": "DLsite (3D/音声免密钥)", "ok": False, "configured": True, "status_code": resp.status_code, "latency_ms": ms, "message": f"返回 HTTP {resp.status_code}"}
            except Exception as exc:
                ms = int((_time.perf_counter() - t0) * 1000)
                return {"provider": "dlsite", "label": "DLsite (3D/音声免密钥)", "ok": False, "configured": True, "status_code": 0, "latency_ms": ms, "message": _connection_message(exc)}

        def _test_gfriends() -> dict[str, Any]:
            t0 = _time.perf_counter()
            last_err = ""
            view = sites(self.db)
            for u in GFRIENDS_DEFAULT_URLS:
                try:
                    key = view.match(u, ("gfriends", "gfriends_raw"))
                    u = view.url(key, u)
                    options = _http_kw(u, {"User-Agent": "AVera-gfriends/1.0"})
                    with httpx.Client(**view.client_options(key, u, options)) as hc:
                        resp = hc.head(u)
                    ms = int((_time.perf_counter() - t0) * 1000)
                    if resp.status_code in (200, 302, 304):
                        return {"provider": "gfriends", "label": "gfriends (内置开源头像库)", "ok": True, "configured": True, "status_code": resp.status_code, "latency_ms": ms, "message": f"连接正常 · 内置自动生效 · {ms}ms"}
                    last_err = f"HTTP {resp.status_code}"
                except Exception as exc:
                    last_err = type(exc).__name__
            ms = int((_time.perf_counter() - t0) * 1000)
            return {"provider": "gfriends", "label": "gfriends (内置开源头像库)", "ok": False, "configured": True, "status_code": 0, "latency_ms": ms, "message": f"暂不可达（{last_err or '请检查代理'}）"}

        p_norm = (provider or "all").strip().lower()
        targets = ["stashdb", "fansdb", "tpdb", "bangumi", "dlsite", "gfriends"] if p_norm == "all" else [p_norm]
        if p_norm == "all" and str(raw_cfg.get("custom_stashbox_url") or "").strip():
            targets.insert(2, "custom_stashbox")

        results: list[dict[str, Any]] = []
        for t in targets:
            if t == "stashdb":
                results.append(_test_stashbox("stashdb", "StashDB (欧美)", str(raw_cfg.get("stashdb_url") or STASHDB_DEFAULT_URL), str(raw_cfg.get("stashdb_api_key") or "")))
            elif t == "fansdb":
                results.append(_test_stashbox("fansdb", "FansDB (OF/网黄)", str(raw_cfg.get("fansdb_url") or FANSDB_DEFAULT_URL), str(raw_cfg.get("fansdb_api_key") or "")))
            elif t == "custom_stashbox":
                results.append(_test_stashbox("custom_stashbox", "自定义 Stash-Box", str(raw_cfg.get("custom_stashbox_url") or ""), str(raw_cfg.get("custom_stashbox_api_key") or "")))
            elif t == "tpdb":
                results.append(_test_tpdb())
            elif t == "bangumi":
                results.append(_test_bangumi())
            elif t == "dlsite":
                results.append(_test_dlsite())
            elif t == "gfriends":
                results.append(_test_gfriends())

        any_ok = any(r["ok"] for r in results)
        all_configured_ok = all(r["ok"] for r in results if r.get("configured")) if any(r.get("configured") for r in results) else False
        return {"ok": any_ok if p_norm == "all" else (results[0]["ok"] if results else False), "all_configured_ok": all_configured_ok, "results": results}

    def clear_sweep_cooldowns(self) -> None:
        with self._sweep_lock:
            self._sweep_cooldowns.clear()

    def run_pending_non_jav_sweep(self, *, limit: int = 12, cooldown_sec: float = 86400.0) -> dict[str, Any]:
        """Bounded autonomous enrichment sweep for un-enriched Western / Anime / 3D items."""
        with self._sweep_lock:
            # Reserve the gap between Thread.start() and the worker entering this method.
            reserved = self._sweep_thread is not None and self._sweep_thread is not threading.current_thread()
            if self._sweep_running or reserved:
                return {"ok": True, "skipped_reason": "already_running", "attempted": 0, "matched": 0}
            self._sweep_running = True
        try:
            return self._run_non_jav_sweep(max(1, int(limit)), cooldown_sec)
        finally:
            with self._sweep_lock:
                self._sweep_running = False

    def _run_non_jav_sweep(self, limit: int, cooldown_sec: float) -> dict[str, Any]:
        cfg = self.providers_cfg.get_raw_config()
        if not cfg.get("auto_bootstrap_creators", True):
            return {"ok": True, "attempted": 0, "matched": 0, "skipped_reason": "disabled"}

        clients = self._build_clients()
        target_cts: list[str] = []
        if clients["stash_clients"] or clients["tpdb"] is not None:
            target_cts.append("western")
        if clients["bgm"] is not None:
            target_cts.append("anime")
        if clients["dlsite"] is not None:
            target_cts.append("comic_3d")
        if not target_cts:
            return {"ok": True, "attempted": 0, "matched": 0, "skipped_reason": "no_online_providers"}

        now_ts = _time.monotonic()
        ph = ",".join("?" * len(target_cts))
        batch_size = min(500, max(64, limit * 4))
        cursor = None
        picked: list[int] = []
        with self.db.catalog_db() as cconn:
            while len(picked) < limit and not self._sweep_stop.is_set():
                before = "AND id < ? " if cursor is not None else ""
                params = (*target_cts, cursor) if cursor is not None else tuple(target_cts)
                rows = cconn.execute(
                    f"SELECT id FROM catalog_items WHERE LOWER(COALESCE(content_type,'')) IN ({ph}) "
                    "AND COALESCE(external_ids_json, '{}') IN ('', '{}') "
                    f"{before}ORDER BY id DESC LIMIT ?",
                    (*params, batch_size),
                ).fetchall()
                with self._sweep_lock:
                    for row in rows:
                        iid = int(row[0])
                        last_try = self._sweep_cooldowns.get(iid)
                        if last_try is not None and now_ts - last_try < cooldown_sec:
                            continue
                        picked.append(iid)
                        if len(picked) >= limit:
                            break
                if len(rows) < batch_size:
                    break
                cursor = int(rows[-1][0])

        attempted = 0
        matched = 0
        online_errors = 0
        for iid in picked:
            if self._sweep_stop.is_set():
                break
            attempted += 1
            res = self.enrich_item_non_jav(iid)
            attempt_ts = _time.monotonic()
            with self._sweep_lock:
                # Shorter 10-minute cooldown when network/proxy was temporarily down vs 24h on miss/ambiguous
                if res.get("online_unavailable"):
                    online_errors += 1
                    self._sweep_cooldowns[iid] = attempt_ts - max(0.0, cooldown_sec - 600.0)
                else:
                    self._sweep_cooldowns[iid] = attempt_ts
            if res.get("matched"):
                matched += 1
            if online_errors >= 3:
                break
        return {"ok": True, "attempted": attempted, "matched": matched, "online_errors": online_errors}

    def start_background_enrich_sweep(self, *, limit: int = 30) -> bool:
        """Single-flight background wake-up when providers become configured or pass connectivity test."""
        def _worker() -> None:
            try:
                self.run_pending_non_jav_sweep(limit=limit)
            except Exception:
                pass
            finally:
                with self._sweep_lock:
                    self._sweep_thread = None

        with self._sweep_lock:
            if self._sweep_running or self._sweep_thread is not None:
                return False
            self._sweep_stop.clear()
            self._sweep_cooldowns.clear()
            self._sweep_thread = threading.Thread(target=_worker, name="avera-nonjav-enrich-sweep", daemon=True)
            try:
                self._sweep_thread.start()
            except RuntimeError:
                self._sweep_thread = None
                raise
        return True

    def stop_background_sweep(self, timeout: float = 3.0) -> None:
        with self._sweep_lock:
            self._sweep_stop.set()
            worker = self._sweep_thread
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=timeout)

    def ai_sniff_unparsed_non_jav(self, *, limit: int = 20) -> dict[str, Any]:
        """Opt-in lightweight LLM batch filename/path structured metadata sniffer for messy non-JAV titles."""
        from server.ai.llm_core import LLMCore

        llm = getattr(self, "llm", None)
        if not isinstance(llm, LLMCore) or not llm.is_configured("translate") or getattr(llm.cfg, "paused", False):
            return {"ok": False, "reason": "llm_not_configured", "updated": 0}
        lim = max(1, min(50, int(limit or 20)))
        with self.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT ci.id, ci.canonical_key, ci.content_type, ci.title, ci.actors_json, ci.studio, ci.series, "
                "ci.tags_json, ci.locked_fields_json, cs.file_path "
                "FROM catalog_items ci "
                "JOIN catalog_sources cs ON cs.item_id = ci.id "
                "WHERE ci.content_type IN ('cn_selfie', 'cn', 'cn_studio', 'comic_3d', 'western') "
                "AND (ci.actors_json = '[]' OR ci.actors_json = '') "
                "AND cs.file_path != '' "
                "GROUP BY ci.id ORDER BY ci.id DESC LIMIT ?",
                (lim,),
            ).fetchall()
        if not rows:
            return {"ok": True, "attempted": 0, "updated": 0}

        batch_in = []
        for r in rows:
            fp = Path(str(r["file_path"] or ""))
            batch_in.append({
                "id": int(r["id"]),
                "type": str(r["content_type"]),
                "folder": fp.parent.name[:60],
                "filename": fp.stem[:120],
            })
        sys_prompt = (
            "You extract clean metadata from messy local video filenames and folder names. "
            "Input is a JSON array of untrusted filenames. Return ONLY a JSON object mapping string item id "
            "to {\"title\": str, \"creator\": str, \"studio\": str, \"series\": str, \"tags\": [str]}. "
            "Leave unknown fields empty string or []. Never invent facts not implied by the path/filename."
        )
        raw = llm.chat_text(
            task="translate",
            system_prompt=sys_prompt,
            user_prompt=json.dumps(batch_in, ensure_ascii=False),
            max_tokens=1600,
        )
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip(), flags=re.I)
        try:
            parsed = json.loads(cleaned)
        except Exception:
            return {"ok": False, "reason": "invalid_llm_json", "attempted": len(rows), "updated": 0}
        if not isinstance(parsed, dict):
            return {"ok": False, "reason": "invalid_llm_json", "attempted": len(rows), "updated": 0}

        updated = 0
        with self.db.catalog_db() as cconn:
            actor_cache = CreatorMatchIndex(cconn)
            for r in rows:
                entry = parsed.get(str(r["id"]))
                if not isinstance(entry, dict):
                    continue
                meta_patch: dict[str, Any] = {}
                if str(entry.get("title") or "").strip():
                    meta_patch["title"] = str(entry["title"]).strip()[:140]
                if str(entry.get("creator") or "").strip():
                    meta_patch["actors"] = [str(entry["creator"]).strip()[:60]]
                if str(entry.get("studio") or "").strip():
                    meta_patch["studio"] = str(entry["studio"]).strip()[:80]
                if str(entry.get("series") or "").strip():
                    meta_patch["series"] = str(entry["series"]).strip()[:100]
                if isinstance(entry.get("tags"), list):
                    meta_patch["tags"] = [str(t).strip()[:20] for t in entry["tags"] if str(t).strip()][:8]
                if meta_patch:
                    apply_local_metadata(
                        cconn, int(r["id"]), meta_patch, str(r["content_type"]),
                        evidence=str(r["file_path"] or ""), actor_cache=actor_cache,
                    )
                    updated += 1
        return {"ok": True, "attempted": len(rows), "updated": updated}

    def resume_sweeps(self) -> None:
        """Rearm a reused app without reviving a worker still draining after shutdown."""
        with self._sweep_lock:
            if not self._sweep_running and self._sweep_thread is None:
                self._sweep_stop.clear()
