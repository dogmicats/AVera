"""Creator Hub, Alias Auto-Claim, Cold-Start Clustering & Social Sidecar Absorption (Knife 1).

Designed from first principles for uncoded UGC / Creator-driven media:
  - Twitter / X 网黄 (`cn_selfie`), OnlyFans / Fansly, Telegram dumps, 91 / 国产自拍, 3D/MMD artists, FC2 sellers.
  - Zero dependence on external JAV scraping sites:
      1. Absorbs `yt-dlp` / `gallery-dl` `.info.json` and `.txt` sidecars when present.
      2. Cleans chaotic uploader filenames and extracts scene/style tags + watermark penalty.
      3. Automatically binds known Creators via filename OR parent-folder alias matching (`XYHH 2024合集/01.mp4` -> `XYHH`).
      4. Cold-start frequency clustering discovers recurring creator tokens across dumped files for 1-click claiming.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable

from server.db.connection import DatabaseManager, utc_now_iso

VALID_CREATOR_KINDS = ("jav_actor", "cn_selfie", "cn_studio", "twitter_creator", "onlyfans", "3d_artist", "fc2_seller")

# Noise phrases stripped from chaotic uploader filenames
_NOISE_BRACKET_RE = re.compile(
    r"[\[【\(（]\s*(?:91大神|91原创|推特|twitter|tg|telegram|电报|微信群|泄密|流出|完整版|无水印|高清|原画|"
    r"1080p|720p|4k|2160p|60fps|hevc|x264|x265|mp4|mkv|vip|精品|推荐|最新|国产|自拍|网黄|网红|福利姬|"
    r"[a-z0-9.-]+\.(?:com|cc|net|org|tv|me|xyz|vip|top))\s*[\]】\)）]",
    re.I,
)
_NOISE_WORD_RE = re.compile(
    r"(?:(?<![a-z0-9])(?:1080p|720p|480p|2160p|4k|60fps|30fps|hevc|h264|h265|x264|x265|aac|mp4|mkv|mov|"
    r"webrip|bdrip|raw|hd|fhd|uhd|twitter|telegram|onlyfans|fansly|pornhub|91porn|video|clip|movie|download)(?![a-z0-9])|"
    r"高清无水印|无水印版|完整版|未删减|原画质|高清版|极品反差|推特网黄|推特网红|推特大神|推特福利姬|"
    r"微信群流出|电报流出|tg流出|内部流出|最新流出|重磅泄密|全网首发|91大神|国产自拍|国产原创|国产精品|"
    r"福利资源|精品合集|合集打包|资源合集)",
    re.I,
)
_WATERMARK_PENALTY_RE = re.compile(
    r"(?:澳门|赌场|博彩|棋牌|体育|(?<![无無去])水印|试看|预览版|体验版|低清|压缩版|福利导航|广告|威尼斯人|葡京|开云|91porny)",
    re.I,
)
_HASHTAG_RE = re.compile(r"#([^\s#\[\]【】()（）,，。!！?？]{2,20})")
_HANDLE_RE = re.compile(r"@([a-zA-Z0-9_]{3,32})")

# Common scene / outfit / vibe keywords extracted cleanly as tags
_SCENE_TAG_KEYWORDS: tuple[str, ...] = (
    "酒店", "黑丝", "白丝", "肉丝", "渔网", "JK", "汉服", "旗袍", "反差", "合集", "定制",
    "露脸", "丝袜", "制服", "女仆", "学姐", "学妹", "人妻", "少妇", "私拍", "户外", "车震",
    "Cosplay", "情趣", "内衣", "蕾丝", "泳装", "比基尼", "眼镜", "双马尾", "办公室", "OL",
    "浴室", "温泉", "足交", "口交", "后入", "骑乘", "双飞", "3P", "调教", "捆绑", "足控",
    "白虎", "巨乳", "美腿", "蜜桃臀", "纯欲", "御姐", "萝莉", "伪娘", "情侣", "居家",
)

# Stopwords excluded from cold-start creator token clustering
_CLUSTER_STOPWORDS: set[str] = {
    "国产", "国产自拍", "国产厂牌", "自拍", "推特", "网黄", "网红", "福利姬", "合集", "视频", "小视频",
    "完整版", "无水印", "高清", "原画", "流出", "泄密", "反差", "反差婊", "酒店", "黑丝", "白丝",
    "制服", "私拍", "户外", "露脸", "定制", "精选", "打包", "最新", "极品", "女神", "大神", "91大神",
    "电报", "微信群", "内部", "未删减", "第一部", "第二部", "第三部", "第1集", "第2集", "part", "vol",
    "media", "media2", "local", "downloads", "download", "video", "videos", "clips", "shorts", "new",
    "cn", "selfie", "twitter", "telegram", "onlyfans", "fansly", "jav", "fc2", "anime", "western",
    "mp4", "mkv", "mov", "avi", "ts", "1080p", "720p", "2160p", "4k", "60fps", "hevc", "h264", "x264",
    "img", "vid", "mov", "pxl", "dcim", "mmexport", "wechat", "screen", "record", "copy", "final",
    "其他嘿嘿", "杂项", "未分类", "新番", "里番", "破解", "无码", "中字",
}
_TOKEN_EXTRACT_RE = re.compile(r"@[a-zA-Z0-9_]{3,28}|[a-zA-Z][a-zA-Z0-9_]{2,20}|[\u4e00-\u9fff]{2,8}")
_PURE_DATE_OR_CODE_RE = re.compile(r"^(?:\d{4,12}|(?:20|19)\d{2}[-_.]?\d{2}[-_.]?\d{0,2}|ep\d+|ova\d+|cd\d+|part\d+)$", re.I)


def detect_watermark_penalty(text: str) -> int:
    return 1 if _WATERMARK_PENALTY_RE.search(text or "") else 0


def clean_selfie_filename(stem: str, parent_name: str = "") -> dict[str, Any]:
    """Clean chaotic uploader filename -> readable title + extracted tags + handles + watermark flag."""
    raw = str(stem or "").strip()
    handles = [f"@{m.group(1)}" for m in _HANDLE_RE.finditer(f"{parent_name} {raw}")]
    hashtags = [m.group(1).strip() for m in _HASHTAG_RE.finditer(raw)]

    had_noise = bool(_NOISE_BRACKET_RE.search(raw) or _NOISE_WORD_RE.search(raw))
    if had_noise:
        cleaned = _NOISE_BRACKET_RE.sub(" ", raw)
        cleaned = _NOISE_WORD_RE.sub(" ", cleaned)
        cleaned = re.sub(r"[\[\]【】]+", " ", cleaned)
        cleaned = re.sub(r"[\s._\-]+", " ", cleaned).strip()
        if not cleaned:
            cleaned = raw
    else:
        cleaned = raw

    hay = f"{parent_name} {raw}"
    tags: list[str] = list(dict.fromkeys(hashtags))
    hay_low = hay.lower()
    for kw in _SCENE_TAG_KEYWORDS:
        if kw.lower() in hay_low and kw not in tags:
            tags.append(kw)

    return {
        "clean_title": cleaned[:160],
        "tags": tags[:16],
        "handles": list(dict.fromkeys(handles)),
        "watermark_penalty": detect_watermark_penalty(raw),
    }


def parse_sidecar_social_meta(video_path: Path) -> dict[str, Any]:
    """Absorb `yt-dlp` / `gallery-dl` `.info.json`, `.json`, or `.txt` tweet sidecars if present next to video."""
    parent = video_path.parent
    stem = video_path.stem
    out: dict[str, Any] = {}

    # 1. Try yt-dlp `<stem>.info.json` or gallery-dl `<filename>.json` / `<stem>.json`
    json_cands = [
        parent / f"{stem}.info.json",
        parent / f"{video_path.name}.json",
        parent / f"{stem}.json",
    ]
    for jc in json_cands:
        if not jc.is_file():
            continue
        try:
            data = json.loads(jc.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue

        # Author / Creator fields across yt-dlp & gallery-dl (Twitter/X, OnlyFans, Fansly, Telegram)
        author_obj = data.get("author") if isinstance(data.get("author"), dict) else {}
        user_obj = data.get("user") if isinstance(data.get("user"), dict) else {}
        creator = (
            str(data.get("uploader") or "").strip()
            or str(data.get("channel") or "").strip()
            or str(data.get("creator") or "").strip()
            or str(author_obj.get("nick") or author_obj.get("name") or "").strip()
            or str(user_obj.get("nick") or user_obj.get("name") or "").strip()
        )
        handle = (
            str(data.get("uploader_id") or "").strip()
            or str(author_obj.get("name") or "").strip()
            or str(user_obj.get("name") or "").strip()
        )
        if handle and not handle.startswith("@") and re.match(r"^[a-zA-Z0-9_]{2,32}$", handle):
            handle = f"@{handle}"

        title = str(data.get("title") or data.get("fulltitle") or "").strip()
        desc = str(data.get("description") or data.get("content") or data.get("text") or "").strip()
        if not title and desc:
            title = desc.splitlines()[0][:120].strip()

        raw_date = str(data.get("upload_date") or data.get("date") or data.get("created_at") or "").strip()
        rel_date = ""
        m8 = re.match(r"^(\d{4})(\d{2})(\d{2})$", raw_date)
        m10 = re.match(r"^(\d{4}-\d{2}-\d{2})", raw_date)
        if m8:
            rel_date = f"{m8.group(1)}-{m8.group(2)}-{m8.group(3)}"
        elif m10:
            rel_date = m10.group(1)

        tags: list[str] = []
        for t in (data.get("tags") or data.get("hashtags") or []):
            ts = str(t or "").strip().lstrip("#")
            if ts and ts not in tags:
                tags.append(ts)
        for hm in _HASHTAG_RE.finditer(f"{title} {desc}"):
            ts = hm.group(1).strip()
            if ts and ts not in tags:
                tags.append(ts)

        ext_plat = str(data.get("extractor_key") or data.get("extractor") or data.get("category") or "").lower()
        platform = ""
        if "twitter" in ext_plat or ext_plat == "x":
            platform = "twitter"
        elif "onlyfans" in ext_plat:
            platform = "onlyfans"
        elif "fansly" in ext_plat:
            platform = "fansly"
        elif "telegram" in ext_plat:
            platform = "telegram"

        dur = 0
        try:
            dur = int(float(data.get("duration") or 0))
        except (TypeError, ValueError):
            dur = 0

        out = {
            "creator": creator or handle.lstrip("@"),
            "social_handle": handle,
            "platform": platform,
            "title": title[:160],
            "plot": desc[:1000],
            "release_date": rel_date,
            "tags": tags[:20],
            "duration_sec": dur,
            "source_kind": "sidecar_json",
        }
        break

    # 2. Optional companion `.txt` tweet / caption file
    txt_cand = parent / f"{stem}.txt"
    if not out and txt_cand.is_file():
        try:
            txt = txt_cand.read_text(encoding="utf-8", errors="ignore").strip()
        except Exception:
            txt = ""
        if txt:
            handles = [f"@{m.group(1)}" for m in _HANDLE_RE.finditer(txt)]
            tags = [m.group(1).strip() for m in _HASHTAG_RE.finditer(txt)]
            first_line = txt.splitlines()[0].strip()[:140]
            out = {
                "creator": handles[0].lstrip("@") if handles else "",
                "social_handle": handles[0] if handles else "",
                "platform": "twitter" if handles else "",
                "title": first_line,
                "plot": txt[:1000],
                "release_date": "",
                "tags": list(dict.fromkeys(tags))[:20],
                "duration_sec": 0,
                "source_kind": "sidecar_txt",
            }
    return out


def _alias_matches_text(alias: str, text_hay: str) -> bool:
    """Case-insensitive boundary-safe match so `XYHH` hits `[91]推特XYHH酒店.mp4` & `XYHH合集/01.mp4` without false positives."""
    a = (alias or "").strip()
    if not a or len(a) < 2:
        return False
    low_hay = (text_hay or "").lower()
    low_a = a.lower()
    if low_a.startswith("@"):
        bare = low_a[1:]
        if len(bare) < 2:
            return False
        return bool(re.search(rf"(?<![a-z0-9_]){re.escape(bare)}(?![a-z0-9_])", low_hay))
    if all(ord(ch) < 128 for ch in low_a):
        if len(low_a) < 3:
            return False
        # ASCII word boundary: allows CJK characters directly adjacent (`推特XYHH酒店`) while blocking `AxyhhB`!
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(low_a)}(?![a-z0-9])", low_hay))
    # CJK / Unicode alias (length >= 2)
    return low_a in low_hay


def _parse_aliases_json(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        arr = json.loads(str(raw))
        if isinstance(arr, list):
            return [str(x).strip() for x in arr if str(x).strip()]
    except Exception:
        pass
    return []


def _parse_bio_text(raw: Any) -> str:
    if not raw:
        return ""
    try:
        obj = json.loads(str(raw))
        if isinstance(obj, dict):
            return str(obj.get("bio") or obj.get("note") or "")
        if isinstance(obj, str):
            return obj
    except Exception:
        pass
    return str(raw)


def match_creators_for_path(
    conn: sqlite3.Connection,
    file_path: str | Path,
    *,
    title: str = "",
    only_non_jav_creators: bool = True,
) -> list[str]:
    """Return matching Creator `canonical_name`s for a file path (filename + 2 parent folders) and title."""
    p = Path(str(file_path or ""))
    parts = [p.stem]
    if p.parent and p.parent.name:
        parts.append(p.parent.name)
        if p.parent.parent and p.parent.parent.name:
            parts.append(p.parent.parent.name)
    if title:
        parts.append(title)
    hay = " / ".join(x for x in parts if x)
    if not hay.strip():
        return []

    where = "WHERE auto_match_enabled = 1"
    if only_non_jav_creators:
        where += " AND creator_kind != 'jav_actor'"

    rows = conn.execute(
        f"SELECT id, canonical_name, aliases_json, social_handle FROM actors {where}"
    ).fetchall()
    if not rows:
        return []

    matched: list[str] = []
    for r in rows:
        cname = str(r["canonical_name"] or "").strip()
        if not cname:
            continue
        cands = [cname]
        sh = str(r["social_handle"] or "").strip()
        if sh:
            cands.append(sh)
            cands.append(sh.lstrip("@"))
        cands.extend(_parse_aliases_json(r["aliases_json"]))
        if any(_alias_matches_text(c, hay) for c in cands):
            if cname not in matched:
                matched.append(cname)
    return matched


class CreatorHubService:
    """Manages Creator/网黄 profiles, aliases, retroactive claiming & cold-start clustering."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.image_url_fn: Callable[[str], str] | None = None

    def _pub_url(self, raw: str) -> str:
        s = str(raw or "").strip()
        if not s:
            return ""
        return str(self.image_url_fn(s)) if callable(self.image_url_fn) else s

    def list_creators(
        self,
        *,
        creator_kind: str = "",
        content_type: str = "",
        q: str = "",
        sort: str = "count",
        limit: int = 60,
        offset: int = 0,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """List creators/performers with live work counts, duration, aliases, previews & duplicate badges."""
        q_low = (q or "").strip().lower()
        ct_filter = (content_type or "").strip().lower()
        kind_filter = (creator_kind or "").strip().lower()

        with self.db.catalog_db() as cconn:
            # Aggregate item stats per actor_id
            actor_items: dict[int, list[dict[str, Any]]] = defaultdict(list)
            for row in cconn.execute(
                "SELECT ia.actor_id, ci.id AS item_id, ci.canonical_key, ci.content_type, "
                "ci.runtime_sec, ci.poster_path, ci.fanart_path, ci.updated_at "
                "FROM item_actors ia JOIN catalog_items ci ON ci.id = ia.item_id "
                "ORDER BY ci.updated_at DESC"
            ).fetchall():
                if ct_filter and str(row["content_type"] or "jav").lower() != ct_filter:
                    continue
                actor_items[int(row["actor_id"])].append(dict(row))

            # Count open perceptual duplicates per item_id
            dup_by_item: Counter[int] = Counter()
            for dr in cconn.execute(
                "SELECT item_a_id, item_b_id FROM duplicate_candidates WHERE status = 'open'"
            ).fetchall():
                dup_by_item[int(dr["item_a_id"])] += 1
                dup_by_item[int(dr["item_b_id"])] += 1

            actor_rows = [dict(r) for r in cconn.execute("SELECT * FROM actors").fetchall()]

        out: list[dict[str, Any]] = []
        for a in actor_rows:
            aid = int(a["id"])
            ckind = str(a.get("creator_kind") or "jav_actor")
            if kind_filter and kind_filter != "all":
                if kind_filter == "creators":
                    if ckind == "jav_actor":
                        continue
                elif ckind != kind_filter:
                    continue
            items = actor_items.get(aid, [])
            if ct_filter and not items:
                continue
            cname = str(a.get("canonical_name") or "")
            sh = str(a.get("social_handle") or "")
            als = _parse_aliases_json(a.get("aliases_json"))
            if q_low:
                hay = f"{cname} {sh} {' '.join(als)}".lower()
                if q_low not in hay:
                    continue

            previews: list[str] = []
            tot_dur = 0
            dup_hits = 0
            seen_dup_pairs = 0
            for it in items:
                tot_dur += int(it.get("runtime_sec") or 0)
                if dup_by_item.get(int(it["item_id"]), 0) > 0:
                    seen_dup_pairs += 1
                if len(previews) < 4 and (it.get("poster_path") or it.get("fanart_path")):
                    u = (
                        (sign_fn(int(it["item_id"])).get("thumb_sm") or "")
                        if sign_fn
                        else self._pub_url(str(it.get("poster_path") or it.get("fanart_path") or ""))
                    )
                    if u:
                        previews.append(u)
            dup_hits = seen_dup_pairs // 2 if seen_dup_pairs >= 2 else seen_dup_pairs

            out.append({
                "id": aid,
                "name": cname,
                "creator_kind": ckind,
                "social_handle": sh,
                "platform": str(a.get("platform") or ""),
                "auto_match_enabled": bool(a.get("auto_match_enabled", 1)),
                "aliases": als,
                "avatar_url": self._pub_url(str(a.get("avatar_path") or "")) or (previews[0] if previews else ""),
                "preview_posters": previews,
                "item_count": len(items),
                "total_duration_sec": tot_dur,
                "open_duplicates": dup_hits,
                "bio": _parse_bio_text(a.get("bio_json")),
            })

        if sort == "name":
            out.sort(key=lambda x: x["name"].lower())
        elif sort == "duration":
            out.sort(key=lambda x: (-x["total_duration_sec"], -x["item_count"]))
        else:
            out.sort(key=lambda x: (-x["item_count"], x["name"].lower()))

        total = len(out)
        page = out[offset : offset + limit]
        return {"ok": True, "items": page, "total": total, "offset": offset, "limit": limit}

    def get_creator_detail(
        self,
        creator_id: int,
        *,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT * FROM actors WHERE id = ?", (creator_id,)).fetchone()
            if not row:
                raise FileNotFoundError(f"创作者不存在：#{creator_id}")
            als = _parse_aliases_json(row["aliases_json"])
            items = [
                dict(r)
                for r in cconn.execute(
                    "SELECT ci.id, ci.canonical_key, ci.number, ci.title, ci.content_type, ci.runtime_sec, "
                    "ci.poster_path, ci.updated_at FROM item_actors ia "
                    "JOIN catalog_items ci ON ci.id = ia.item_id WHERE ia.actor_id = ? ORDER BY ci.updated_at DESC",
                    (creator_id,),
                ).fetchall()
            ]
            item_ids = [int(x["id"]) for x in items]
            open_dups = 0
            if item_ids:
                ph = ",".join("?" * len(item_ids))
                open_dups = int(
                    cconn.execute(
                        f"SELECT COUNT(*) FROM duplicate_candidates WHERE status = 'open' "
                        f"AND (item_a_id IN ({ph}) OR item_b_id IN ({ph}))",
                        (*item_ids, *item_ids),
                    ).fetchone()[0]
                )

        works = []
        for it in items:
            iid = int(it["id"])
            poster = (
                (sign_fn(iid).get("thumb_sm") or "")
                if sign_fn
                else self._pub_url(str(it.get("poster_path") or ""))
            )
            works.append({
                "id": iid,
                "canonical_key": str(it["canonical_key"]),
                "number": str(it["number"]),
                "title": str(it["title"]),
                "content_type": str(it.get("content_type") or "jav"),
                "runtime_sec": int(it.get("runtime_sec") or 0),
                "poster": poster,
            })

        return {
            "ok": True,
            "creator": {
                "id": int(row["id"]),
                "name": str(row["canonical_name"]),
                "creator_kind": str(row["creator_kind"] or "jav_actor"),
                "social_handle": str(row["social_handle"] or ""),
                "platform": str(row["platform"] or ""),
                "auto_match_enabled": bool(row["auto_match_enabled"]),
                "aliases": als,
                "bio": _parse_bio_text(row["bio_json"]),
                "avatar_url": self._pub_url(str(row["avatar_path"] or "")) or (works[0]["poster"] if works else ""),
                "item_count": len(works),
                "open_duplicates": open_dups,
            },
            "works": works,
        }

    def _bind_creator_to_item(self, cconn: sqlite3.Connection, item_id: int, actor_id: int, creator_name: str, now: str) -> bool:
        row = cconn.execute(
            "SELECT canonical_key, number, title, plot, actors_json, tags_json, studio, series "
            "FROM catalog_items WHERE id = ?",
            (item_id,),
        ).fetchone()
        if not row:
            return False
        actors = json.loads(row["actors_json"] or "[]")
        changed = False
        if creator_name not in actors:
            actors.append(creator_name)
            cconn.execute(
                "UPDATE catalog_items SET actors_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(actors, ensure_ascii=False), now, item_id),
            )
            cconn.execute("DELETE FROM catalog_fts WHERE canonical_key = ?", (row["canonical_key"],))
            cconn.execute(
                "INSERT INTO catalog_fts(canonical_key, number, title, plot, actors_text, tags_text, studio, series) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    row["canonical_key"],
                    row["number"],
                    row["title"],
                    row["plot"],
                    " ".join(actors),
                    " ".join(json.loads(row["tags_json"] or "[]")),
                    row["studio"],
                    row["series"],
                ),
            )
            changed = True
        cur = cconn.execute(
            "INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?, ?)",
            (item_id, actor_id),
        )
        return changed or (cur.rowcount > 0)

    def create_or_update_creator(
        self,
        *,
        name: str,
        creator_kind: str = "cn_selfie",
        aliases: list[str] | None = None,
        social_handle: str = "",
        platform: str = "",
        bio: str = "",
        auto_match_enabled: bool = True,
        retroactive_claim: bool = True,
        explicit_item_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Create/update a Creator profile with alias pool and immediately claim matching works."""
        cname = (name or "").strip()
        if not cname:
            raise ValueError("创作者名称不能为空")
        ckind = creator_kind if creator_kind in VALID_CREATOR_KINDS else "cn_selfie"
        sh = (social_handle or "").strip()
        if sh and not sh.startswith("@") and re.match(r"^[a-zA-Z0-9_]{2,32}$", sh):
            sh = f"@{sh}"
        now = utc_now_iso()

        clean_aliases = []
        for a in (aliases or []):
            as_ = str(a or "").strip()
            if as_ and as_.lower() != cname.lower() and as_ not in clean_aliases:
                clean_aliases.append(as_)

        claimed_ids: set[int] = set()
        with self.db.catalog_db() as cconn:
            existing = cconn.execute(
                "SELECT id, aliases_json, bio_json FROM actors WHERE canonical_name = ?",
                (cname,),
            ).fetchone()
            bio_val = json.dumps({"bio": bio.strip()}, ensure_ascii=False) if bio.strip() else "{}"
            if existing:
                actor_id = int(existing["id"])
                merged_al = list(dict.fromkeys([*_parse_aliases_json(existing["aliases_json"]), *clean_aliases]))
                final_bio = bio_val if bio.strip() else str(existing["bio_json"] or "{}")
                cconn.execute(
                    "UPDATE actors SET aliases_json = ?, creator_kind = ?, social_handle = ?, platform = ?, "
                    "bio_json = ?, auto_match_enabled = ?, updated_at = ? WHERE id = ?",
                    (
                        json.dumps(merged_al, ensure_ascii=False),
                        ckind,
                        sh,
                        platform.strip(),
                        final_bio,
                        1 if auto_match_enabled else 0,
                        now,
                        actor_id,
                    ),
                )
                clean_aliases = merged_al
            else:
                cur = cconn.execute(
                    "INSERT INTO actors(canonical_name, aliases_json, creator_kind, social_handle, platform, bio_json, auto_match_enabled, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (
                        cname,
                        json.dumps(clean_aliases, ensure_ascii=False),
                        ckind,
                        sh,
                        platform.strip(),
                        bio_val,
                        1 if auto_match_enabled else 0,
                        now,
                    ),
                )
                actor_id = int(cur.lastrowid)

            # Bind explicit item IDs first
            for iid in (explicit_item_ids or []):
                if self._bind_creator_to_item(cconn, int(iid), actor_id, cname, now):
                    claimed_ids.add(int(iid))

            # Retroactively scan existing non-JAV catalog items & paths for alias matches
            if retroactive_claim and auto_match_enabled:
                match_terms = [cname, *clean_aliases]
                if sh:
                    match_terms.extend([sh, sh.lstrip("@")])
                paths_by_item: dict[int, list[str]] = defaultdict(list)
                for sr in cconn.execute("SELECT item_id, file_path FROM catalog_sources WHERE file_path != ''").fetchall():
                    paths_by_item[int(sr["item_id"])].append(str(sr["file_path"]))

                for ir in cconn.execute(
                    "SELECT id, title, number, content_type FROM catalog_items"
                ).fetchall():
                    iid = int(ir["id"])
                    ct = str(ir["content_type"] or "jav").lower()
                    if ckind != "jav_actor" and ct == "jav":
                        continue
                    cand_texts = [str(ir["title"] or ""), str(ir["number"] or "")]
                    for fp in paths_by_item.get(iid, []):
                        p = Path(fp)
                        cand_texts.append(p.stem)
                        if p.parent and p.parent.name:
                            cand_texts.append(p.parent.name)
                            if p.parent.parent and p.parent.parent.name:
                                cand_texts.append(p.parent.parent.name)
                    hay = " / ".join(x for x in cand_texts if x)
                    if any(_alias_matches_text(term, hay) for term in match_terms):
                        if self._bind_creator_to_item(cconn, iid, actor_id, cname, now):
                            claimed_ids.add(iid)

        return {
            "ok": True,
            "creator_id": actor_id,
            "name": cname,
            "creator_kind": ckind,
            "social_handle": sh,
            "aliases": clean_aliases,
            "claimed_count": len(claimed_ids),
            "claimed_item_ids": sorted(claimed_ids),
        }

    def suggest_unclaimed_creators(
        self,
        *,
        content_types: tuple[str, ...] = ("cn_selfie", "cn", "clip", "comic_3d", "western"),
        min_count: int = 2,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Cold-start clustering: discover recurring creator names/handles across unclaimed UGC files."""
        ct_set = {c.lower() for c in content_types}
        with self.db.catalog_db() as cconn:
            known_names: set[str] = set()
            for r in cconn.execute("SELECT canonical_name, aliases_json, social_handle FROM actors").fetchall():
                cn = str(r["canonical_name"] or "").strip().lower()
                if cn:
                    known_names.add(cn)
                sh_r = str(r["social_handle"] or "").strip().lower()
                if sh_r:
                    known_names.add(sh_r)
                    known_names.add(sh_r.lstrip("@"))
                for al in _parse_aliases_json(r["aliases_json"]):
                    known_names.add(al.lower())
            claimed_item_ids = {
                int(r["item_id"]) for r in cconn.execute("SELECT DISTINCT item_id FROM item_actors").fetchall()
            }
            paths_by_item: dict[int, list[str]] = defaultdict(list)
            for sr in cconn.execute("SELECT item_id, file_path FROM catalog_sources WHERE file_path != ''").fetchall():
                paths_by_item[int(sr["item_id"])].append(str(sr["file_path"]))

            unclaimed_rows = [
                dict(r)
                for r in cconn.execute(
                    "SELECT id, canonical_key, title, number, content_type FROM catalog_items"
                ).fetchall()
                if int(r["id"]) not in claimed_item_ids and str(r["content_type"] or "jav").lower() in ct_set
            ]

        token_items: dict[str, set[int]] = defaultdict(set)
        token_display: dict[str, Counter[str]] = defaultdict(Counter)
        title_by_id: dict[int, str] = {}

        for r in unclaimed_rows:
            iid = int(r["id"])
            title_by_id[iid] = str(r["title"] or r["number"] or r["canonical_key"])
            texts = [str(r["title"] or "")]
            for fp in paths_by_item.get(iid, []):
                p = Path(fp)
                texts.append(p.stem)
                if p.parent and p.parent.name:
                    texts.append(p.parent.name)
            cleaned_joined = _NOISE_WORD_RE.sub(" ", _NOISE_BRACKET_RE.sub(" ", " ".join(texts)))
            seen_tok_here: set[str] = set()
            for m in _TOKEN_EXTRACT_RE.finditer(cleaned_joined):
                raw_tok = m.group(0).strip().strip("_-")
                norm_tok = raw_tok.lstrip("@").lower()
                if len(norm_tok) < 2 or norm_tok in _CLUSTER_STOPWORDS or norm_tok in known_names:
                    continue
                if all(ord(c) < 128 for c in norm_tok) and len(norm_tok) < 3:
                    continue
                if _PURE_DATE_OR_CODE_RE.match(norm_tok):
                    continue
                if norm_tok in seen_tok_here:
                    continue
                seen_tok_here.add(norm_tok)
                token_items[norm_tok].add(iid)
                token_display[norm_tok][raw_tok] += 1

        ranked = sorted(
            [(tok, iids) for tok, iids in token_items.items() if len(iids) >= max(2, int(min_count))],
            key=lambda kv: (-len(kv[1]), kv[0]),
        )

        suggestions: list[dict[str, Any]] = []
        for tok, iids in ranked[:limit]:
            best_disp = token_display[tok].most_common(1)[0][0]
            disp_variants = [v for v, _ in token_display[tok].most_common(4) if v != best_disp]
            handle = best_disp if best_disp.startswith("@") else ""
            clean_name = best_disp.lstrip("@")
            sorted_ids = sorted(iids)
            suggestions.append({
                "suggested_key": tok,
                "name": clean_name,
                "social_handle": handle,
                "aliases": [v.lstrip("@") for v in disp_variants if v.lstrip("@").lower() != clean_name.lower()],
                "count": len(sorted_ids),
                "item_ids": sorted_ids,
                "sample_titles": [title_by_id[i] for i in sorted_ids[:4]],
                "creator_kind": "cn_selfie",
            })
        return suggestions
