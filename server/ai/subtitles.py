"""3-Tier Subtitle Cascade, Encoding Scorer, Line-Number Plot Chapters & Visual Light-Novel Story Mode.

Directly inherits legacy amane-user subtitle encoding scoring (BOM -> UTF-16 -> UTF-8 -> scored GBK/Big5/Shift-JIS)
and non-recursive `os.scandir` local discovery (safe on CD2 FUSE mounts).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from server.ai.llm_core import LLMCore, LLMFuseTrippedError
from server.ai.subtitle_providers import (
    MAX_SUB_BYTES,
    JavzimuSubtitleProvider,
    SubtitleProviderRegistry,
    content_score,
    cues_to_vtt,
    decode_candidate_ref,
    lang_tag_of,
    match_confidence,
)
from server.config import ProxyRouter
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.query_builder import visible_categories
from server.media.classifier import catalog_content_type, content_type_filter
from server.media.cloud_guard import get_cloud_mount_scope

SUB_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub")
MIN_PLOT_LINES = 30
PLOT_PROMPT_VER = "avera_plot_v1"

AUTO_PLOT_TYPES = frozenset({"jav", "cn", "cn_studio", "anime", "comic_3d", "western", "fc2"})


def is_auto_plot_split_eligible(content_type: str, *, config_override: list[str] | None = None) -> bool:
    allowed = AUTO_PLOT_TYPES if config_override is None else config_override
    return catalog_content_type(content_type) in allowed


# Curated 60+ high-signal seed plot tropes (DESIGN_AI_EXPERIENCE.md §2.3)
SEED_PLOT_TAGS: list[tuple[str, str]] = [
    ("职场上下级", "关系"), ("出差同房", "场景"), ("人妻出轨", "关系"), ("青梅竹马", "关系"),
    ("重逢旧爱", "剧情"), ("师生禁忌", "关系"), ("邻里越界", "场景"), ("家庭内部", "关系"),
    ("隐瞒伴侣", "张力"), ("借宿留宿", "场景"), ("酒后失控", "触发"), ("雨夜避雨", "场景"),
    ("温泉旅馆", "场景"), ("加班独处", "场景"), ("误会反转", "剧情"), ("秘密把柄", "张力"),
    ("债务妥协", "剧情"), ("温柔治愈", "氛围"), ("纯爱甜宠", "氛围"), ("双向奔赴", "氛围"),
    ("反差痴女", "人设"), ("高冷融化", "人设"), ("傲娇服软", "人设"), ("强势主导", "人设"),
    ("羞涩被动", "人设"), ("时间静止", "幻想"), ("催眠暗示", "幻想"), ("特摄战损", "幻想"),
    ("制服诱惑", "造型"), ("眼镜反差", "造型"), ("黑丝高跟", "造型"), ("和服浴衣", "造型"),
    ("女仆侍奉", "造型"), ("护士诊疗", "场景"), ("健身私教", "场景"), ("按摩推油", "场景"),
    ("深夜电车", "场景"), ("校园回忆", "场景"), ("家庭教师", "关系"), ("女上司", "人设"),
    ("女秘书", "人设"), ("新婚人妻", "人设"), ("未亡人", "人设"), ("合租室友", "关系"),
    ("青涩初体验", "剧情"), ("禁忌试探", "张力"), ("情感拉扯", "张力"), ("甜蜜约会", "氛围"),
    ("旅行记录", "场景"), ("伪纪录片", "叙事"), ("视角沉浸", "叙事"), ("多段短篇", "叙事"),
    ("角色扮演", "玩法"), ("羞耻任务", "张力"), ("竞泳水着", "造型"), ("旗袍古风", "造型"),
    ("运动汗湿", "造型"), ("居家日常", "氛围"), ("反转结局", "剧情"), ("高甜售后", "氛围"),
]

_SRT_TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)
_ASS_DIALOG_RE = re.compile(
    r"^Dialogue:\s*\d+,(\d+):(\d{2}):(\d{2})\.(\d{2}),(\d+):(\d{2}):(\d{2})\.(\d{2}),[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,(.*)$"
)
_NSFW_HINT_RE = re.compile(r"(啊啊|不要停|好深|舒服|受不了|射|高潮|快一点|用力|湿了|いっく|だめ|きもち|あんっ)", re.I)


@dataclass
class SubtitleCue:
    line_no: int
    start_ms: int
    end_ms: int
    text: str


_COMMON_ZH = set(
    "的一是在不了有人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种面而方后多定行学法所民得经"
    "今明晚加班留公一起整理文件你好吗谢谢什么怎么为什么知道可以不要喜欢非常真的没有这里那里时间开始结束故事姐姐妹妹老师同学老板"
)
_CJK_PUNCT = set("。，！？、：“”（）《》—…")


def _score_decoded_text(text: str, *, allow_kana_bonus: bool = True) -> float:
    """Inherited legacy encoding scorer separating GBK/Big5 from Shift-JIS mojibake."""
    if not text:
        return -99.0
    score = 0
    for ch in text:
        o = ord(ch)
        if ch in _CJK_PUNCT:
            score += 4
        elif ch in _COMMON_ZH:
            score += 3
        elif 0x3040 <= o <= 0x30FF:
            score += 3 if allow_kana_bonus else -3
        elif 0x4E00 <= o <= 0x9FFF:
            score += 1
        elif 0xFF61 <= o <= 0xFF9F:
            score -= 6
        elif o == 0xFFFD or 0xE000 <= o <= 0xF8FF:
            score -= 8
        elif o < 0x20 and ch not in "\r\n\t":
            score -= 8
    return score / float(len(text))


def decode_subtitle_bytes(raw: bytes) -> tuple[str, str]:
    """Decode raw subtitle bytes reliably: BOM -> UTF-16 -> UTF-8 -> scored GBK/Big5/Shift-JIS."""
    if not raw:
        return "", "empty"
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace"), "UTF-8-BOM"
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        enc = "utf-16-le" if raw[:2] == b"\xff\xfe" else "utf-16-be"
        try:
            return raw.decode(enc), enc.upper()
        except UnicodeDecodeError:
            pass
    if len(raw) >= 8 and raw.count(b"\x00") > len(raw) // 4:
        for enc in ("utf-16-le", "utf-16-be"):
            try:
                t = raw.decode(enc)
                if _score_decoded_text(t) > -0.3:
                    return t, enc.upper()
            except UnicodeDecodeError:
                pass
    try:
        return raw.decode("utf-8"), "UTF-8"
    except UnicodeDecodeError:
        pass
    best, best_sc, best_lbl = "", -100.0, "latin1"
    for enc, lbl in (("gb18030", "GBK"), ("big5", "BIG5"), ("shift_jis", "Shift-JIS"), ("euc-kr", "EUC-KR")):
        try:
            txt = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        sc = _score_decoded_text(txt, allow_kana_bonus=(lbl == "Shift-JIS"))
        if sc > best_sc:
            best, best_sc, best_lbl = txt, sc, lbl
    return (best or raw.decode("utf-8", errors="replace")), best_lbl


def _hms_to_ms(h: str, m: str, s: str, frac: str, *, centi: bool = False) -> int:
    ms = int(frac) * 10 if centi else int(frac.ljust(3, "0")[:3])
    return ((int(h) * 3600) + (int(m) * 60) + int(s)) * 1000 + ms


_ASS_TIME_RE = re.compile(r"^(\d+):(\d{2}):(\d{2})[.,](\d{2,3})$")


def _parse_ass_cues(text: str) -> list[SubtitleCue]:
    """Dynamically parse ASS/SSA [Events] Format: column order (DESIGN_ENGINEERING_GOVERNANCE.md §5.3)."""
    cues: list[SubtitleCue] = []
    in_events = False
    start_idx, end_idx, text_idx = 1, 2, 9
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            in_events = line.lower() == "[events]"
            continue
        if not in_events:
            continue
        if line.lower().startswith("format:"):
            cols = [c.strip().lower() for c in line.split(":", 1)[1].split(",")]
            if "start" in cols:
                start_idx = cols.index("start")
            if "end" in cols:
                end_idx = cols.index("end")
            if "text" in cols:
                text_idx = cols.index("text")
            continue
        if not line.lower().startswith("dialogue:"):
            continue
        body = line.split(":", 1)[1].lstrip()
        max_col = max(start_idx, end_idx, text_idx)
        parts = body.split(",", max_col)
        if len(parts) <= max_col:
            continue
        sm = _ASS_TIME_RE.match(parts[start_idx].strip())
        em = _ASS_TIME_RE.match(parts[end_idx].strip())
        if not sm or not em:
            continue
        s_ms = _hms_to_ms(sm.group(1), sm.group(2), sm.group(3), sm.group(4), centi=(len(sm.group(4)) == 2))
        e_ms = _hms_to_ms(em.group(1), em.group(2), em.group(3), em.group(4), centi=(len(em.group(4)) == 2))
        clean = re.sub(r"\{[^}]*\}", "", parts[text_idx]).replace("\\N", " ").replace("\\n", " ").strip()
        if clean:
            cues.append(SubtitleCue(len(cues) + 1, s_ms, max(s_ms + 500, e_ms), clean))
    return cues


def parse_subtitle_cues(text: str) -> list[SubtitleCue]:
    """Parse SRT / VTT / ASS text into clean numbered SubtitleCues."""
    cues: list[SubtitleCue] = []
    if "[events]" in text.lower() and "dialogue:" in text.lower():
        return _parse_ass_cues(text)

    blocks = re.split(r"\r?\n\r?\n+", text.strip())
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if not lines:
            continue
        t_idx = -1
        tm = None
        for idx, ln in enumerate(lines[:3]):
            tm = _SRT_TIME_RE.search(ln)
            if tm:
                t_idx = idx
                break
        if t_idx < 0 or tm is None:
            continue
        s_ms = _hms_to_ms(tm.group(1), tm.group(2), tm.group(3), tm.group(4))
        e_ms = _hms_to_ms(tm.group(5), tm.group(6), tm.group(7), tm.group(8))
        body = " ".join(lines[t_idx + 1 :])
        body = re.sub(r"<[^>]+>", "", body).strip()
        if body:
            cues.append(SubtitleCue(len(cues) + 1, s_ms, max(s_ms + 500, e_ms), body))
    return cues


def compress_cues_for_llm(cues: list[SubtitleCue], max_chars: int = 22000) -> str:
    """Compress cues into `#line_no text` format (4k-9k tokens for 2h films, 0 timestamp hallucination)."""
    lines: list[str] = []
    total = 0
    for c in cues:
        row = f"#{c.line_no} {c.text}"
        if total + len(row) + 1 > max_chars:
            break
        lines.append(row)
        total += len(row) + 1
    return "\n".join(lines)


class SubtitlePlotService:
    """Manages 3-tier subtitle discovery, plot chapter splitting, controlled plot tags & Story Mode."""

    def __init__(
        self,
        db: DatabaseManager,
        llm: LLMCore,
        subtitles_dir: Path,
        *,
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.llm = llm
        self.subtitles_dir = Path(subtitles_dir)
        self.subtitles_dir.mkdir(parents=True, exist_ok=True)
        self.proxy_router = proxy_router
        self.providers = SubtitleProviderRegistry(proxy_router=proxy_router, transport=transport)
        self._seed_plot_tags()

    def _seed_plot_tags(self) -> None:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            for name, _cat in SEED_PLOT_TAGS:
                uconn.execute(
                    "INSERT OR IGNORE INTO plot_tags(name, status, hit_count, created_at) "
                    "VALUES(?, 'seed', 0, ?)",
                    (name, now),
                )

    def _record_plot_tags(self, tags: list[str], *, canonical_key: str = "") -> None:
        """Persist controlled plot tags & auto-promote candidate tags once hit_count reaches >= 3 films."""
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            for tag_name in tags:
                tn = str(tag_name or "").strip()
                if not tn:
                    continue
                uconn.execute(
                    "INSERT OR IGNORE INTO plot_tags(name, status, hit_count, created_at) "
                    "VALUES(?, 'candidate', 0, ?)",
                    (tn, now),
                )
                if canonical_key:
                    uconn.execute(
                        "INSERT OR IGNORE INTO media_plot_tags(canonical_key, tag_name, confidence, created_at) VALUES(?,?,1.0,?)",
                        (canonical_key, tn, now),
                    )
                    cnt = int(
                        uconn.execute("SELECT COUNT(*) FROM media_plot_tags WHERE tag_name = ?", (tn,)).fetchone()[0]
                    )
                else:
                    row = uconn.execute("SELECT hit_count FROM plot_tags WHERE name = ?", (tn,)).fetchone()
                    cnt = int(row["hit_count"]) + 1 if row else 1
                uconn.execute(
                    "UPDATE plot_tags SET hit_count = ?, "
                    "status = CASE WHEN status = 'seed' THEN 'seed' WHEN ? >= 3 THEN 'promoted' ELSE 'candidate' END "
                    "WHERE name = ?",
                    (cnt, cnt, tn),
                )

    def discover_subtitles(self, canonical_key: str, *, include_cloud: bool = False) -> list[dict[str, Any]]:
        """Non-recursive 3-tier discovery: (1) local sidecar (os.scandir, skips cloud mounts unless manual), (2) AVera cached."""
        found: list[dict[str, Any]] = []
        seen: set[str] = set()
        cloud_keys, _cloud_roots = get_cloud_mount_scope(self.db)

        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            srcs = (
                cconn.execute(
                    "SELECT id, library_key, file_path, is_online, is_strm, version_tags_json FROM catalog_sources WHERE item_id = ?",
                    (row["id"],),
                ).fetchall()
                if row
                else []
            )

        hardsub = any("中字" in json.loads(s["version_tags_json"] or "[]") for s in srcs)

        # Tier 1: Local sidecar via non-recursive os.scandir (skips .strm AND cloud mounts by default to prevent QPS spikes!)
        for s in srcs:
            if not s["is_online"] or s["is_strm"] or not s["file_path"]:
                continue
            if not include_cloud and str(s["library_key"] or "") in cloud_keys:
                continue
            vp = Path(s["file_path"])
            if not vp.parent.is_dir():
                continue
            stem_low = vp.stem.lower()
            try:
                with os.scandir(vp.parent) as it:
                    for entry in it:
                        if not entry.is_file():
                            continue
                        ep = Path(entry.path)
                        if ep.suffix.lower() not in SUB_EXTS:
                            continue
                        if ep.stem.lower().startswith(stem_low) or canonical_key.lower() in ep.stem.lower():
                            if str(ep) not in seen:
                                seen.add(str(ep))
                                found.append({
                                    "source": "local",
                                    "path": str(ep),
                                    "filename": ep.name,
                                    "analysis_only": False,
                                })
            except OSError:
                continue

        # Tier 2: AVera /data/assets/subtitles/ cached subtitles (from migration, upload, or analysis_only)
        with self.db.user_db() as uconn:
            owned = uconn.execute(
                "SELECT filename, source, provider, analysis_only FROM subtitle_owned WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchall()
        for o in owned:
            p = self.subtitles_dir / o["filename"]
            if p.is_file() and str(p) not in seen:
                seen.add(str(p))
                found.append({
                    "source": o["source"] or "cached",
                    "path": str(p),
                    "filename": o["filename"],
                    "analysis_only": bool(o["analysis_only"]) or hardsub,
                })

        # Also check direct canonical_key filename in subtitles_dir
        try:
            with os.scandir(self.subtitles_dir) as it:
                for entry in it:
                    if entry.is_file() and Path(entry.name).suffix.lower() in SUB_EXTS:
                        if canonical_key.lower() in entry.name.lower() and entry.path not in seen:
                            seen.add(entry.path)
                            found.append({
                                "source": "cached",
                                "path": entry.path,
                                "filename": entry.name,
                                "analysis_only": hardsub,
                            })
        except OSError:
            pass

        return found

    def _item_has_hardsub_zh(self, canonical_key: str) -> bool:
        """Detect if item has embedded Chinese hardsubs (-C / version_tags='中字' with has_external_sub=0) (P1-4)."""
        if not canonical_key:
            return False
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            if not row:
                return False
            srcs = cconn.execute(
                "SELECT file_path, version_tags_json, has_external_sub FROM catalog_sources WHERE item_id = ?",
                (int(row["id"]),),
            ).fetchall()
        for s in srcs:
            if int(s["has_external_sub"] or 0):
                continue
            vtags = json.loads(s["version_tags_json"] or "[]")
            fp = str(s["file_path"] or "")
            if "中字" in vtags or re.search(r"[-_ ]C(?:[-_ .]|$)", Path(fp).stem, re.I):
                return True
        return False

    def save_uploaded_subtitle(
        self,
        canonical_key: str,
        filename: str,
        raw_bytes: bytes,
        *,
        analysis_only: bool | None = None,
        source: str = "upload",
    ) -> dict[str, Any]:
        ext = Path(filename).suffix.lower()
        if ext not in SUB_EXTS:
            raise ValueError(f"不支持的字幕格式 {ext}，仅支持 {', '.join(SUB_EXTS)}")
        if len(raw_bytes) > 5 * 1024 * 1024:
            raise ValueError("字幕文件超过 5MB 上限")
        text, encoding = decode_subtitle_bytes(raw_bytes)
        cues = parse_subtitle_cues(text)
        eff_analysis_only = self._item_has_hardsub_zh(canonical_key) if analysis_only is None else bool(analysis_only)
        sid = hashlib.sha256(raw_bytes).hexdigest()[:24]
        stored_name = f"{sid}{ext}"
        dst = self.subtitles_dir / stored_name
        dst.write_text(text, encoding="utf-8")
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            # P1-4: Write both subtitle_owned (INSERT OR REPLACE) and subtitle_item so list_item_subtitles sees it!
            uconn.execute(
                "INSERT OR IGNORE INTO subtitle_item(subtitle_id, canonical_key, created_at) VALUES(?,?,?)",
                (sid, canonical_key, now),
            )
            uconn.execute(
                "INSERT OR REPLACE INTO subtitle_owned(canonical_key, filename, source, provider, analysis_only, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (canonical_key, stored_name, source, "local", 1 if eff_analysis_only else 0, now),
            )
            uconn.execute(
                "INSERT INTO subtitle_version(canonical_key, filename, source, provider, sid, action, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (canonical_key, filename, source, "local", sid, "upload", now),
            )
        return {
            "ok": True,
            "id": sid,
            "subtitle_id": sid,
            "canonical_key": canonical_key,
            "filename": stored_name,
            "encoding": encoding,
            "cue_count": len(cues),
            "analysis_only": eff_analysis_only,
        }

    def extract_embedded_soft_sub(self, canonical_key: str) -> dict[str, Any]:
        """Extract first embedded soft subtitle from a local non-cloud video and cache it (Caretaker P0-8)."""
        cloud_keys, _cloud_roots = get_cloud_mount_scope(self.db)
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            if not row:
                return {"ok": False, "reason": "item_not_found"}
            srcs = cconn.execute(
                "SELECT file_path, library_key, is_strm, is_online FROM catalog_sources WHERE item_id = ? AND is_online = 1",
                (int(row["id"]),),
            ).fetchall()
        for s in srcs:
            if int(s["is_strm"] or 0) or str(s["library_key"] or "") in cloud_keys:
                continue
            vp = Path(str(s["file_path"] or ""))
            if not vp.is_file():
                continue
            extracted = self.extract_embedded_subtitle(vp)
            if extracted and len(extracted.strip()) >= 20:
                stored = self._store_cached_subtitle(
                    extracted.encode("utf-8"),
                    canonical_key=canonical_key,
                    filename=f"{canonical_key}.embedded.srt",
                    source="embedded",
                    provider="ffmpeg",
                )
                return {"ok": True, **stored}
        return {"ok": False, "reason": "no_embedded_sub"}

    def auto_match_one(self, canonical_key: str, *, min_score: int = 60, lang: str = "chs") -> dict[str, Any]:
        """Search enabled online providers and save best candidate >= min_score (Caretaker P0-8)."""
        sr = self.search_online(canonical_key=canonical_key)
        best = next((c for c in sr["items"] if int(c["score"]) >= min_score), None)
        if not best:
            return {"ok": False, "saved": False, "reason": f"未找到评分 >= {min_score} 的候选字幕"}
        saved = self.save_online_subtitle(
            canonical_key=canonical_key,
            provider=best["provider"],
            ref=best["ref"],
            lang=lang or best["lang_tag"],
            name=best["name"],
        )
        return {
            "ok": True,
            "saved": True,
            "provider": best["provider"],
            "subtitle_id": saved["subtitle_id"],
            "analysis_only": bool(saved.get("analysis_only")),
        }

    def extract_embedded_subtitle(self, video_path: Path) -> str:
        """Tier 2: Extract first embedded soft subtitle track via ffmpeg in <1s without touching original file."""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not video_path.is_file():
            return ""
        try:
            proc = subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(video_path), "-map", "0:s:0", "-f", "srt", "pipe:1"],
                capture_output=True,
                timeout=15,
            )
            if proc.returncode == 0 and proc.stdout:
                txt, _ = decode_subtitle_bytes(proc.stdout)
                return txt
        except Exception:
            pass
        return ""

    def load_cues(self, canonical_key: str) -> tuple[list[SubtitleCue], str, bool]:
        """Return (cues, sha256, analysis_only) across the 3-tier cascade."""
        subs = self.discover_subtitles(canonical_key)
        for s in subs:
            p = Path(s["path"])
            if p.is_file():
                raw = p.read_bytes()
                txt, _ = decode_subtitle_bytes(raw)
                cues = parse_subtitle_cues(txt)
                if cues:
                    sha = hashlib.sha256(txt.encode("utf-8")).hexdigest()
                    return cues, sha, bool(s.get("analysis_only"))

        # Tier 2: Try MKV/MP4 embedded soft sub extraction (STRICTLY FORBIDDEN on .strm and cloud mounts — prevents multi-GB 115 downloads!)
        cloud_keys, _cloud_roots = get_cloud_mount_scope(self.db)
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            srcs = (
                cconn.execute(
                    "SELECT library_key, file_path FROM catalog_sources WHERE item_id = ? AND is_online = 1 AND is_strm = 0",
                    (row["id"],),
                ).fetchall()
                if row
                else []
            )
        for s in srcs:
            if str(s["library_key"] or "") in cloud_keys:
                continue
            txt = self.extract_embedded_subtitle(Path(s["file_path"]))
            if txt:
                cues = parse_subtitle_cues(txt)
                if cues:
                    sha = hashlib.sha256(txt.encode("utf-8")).hexdigest()
                    return cues, sha, False
        return [], "", False

    def _heuristic_chapters(self, cues: list[SubtitleCue], canonical_key: str) -> dict[str, Any]:
        """Zero-token deterministic fallback chapterizer when LLM is unconfigured."""
        if not cues:
            return {"summary": "", "ai_tags": [], "candidate_tags": [], "chapters": []}
        total_ms = max(c.end_ms for c in cues)
        bucket_n = min(6, max(3, len(cues) // 12))
        step = max(1, len(cues) // bucket_n)
        chapters: list[dict[str, Any]] = []
        for idx in range(bucket_n):
            seg = cues[idx * step : (idx + 1) * step if idx < bucket_n - 1 else len(cues)]
            if not seg:
                continue
            nsfw_hits = sum(1 for c in seg if _NSFW_HINT_RE.search(c.text))
            kind = "nsfw" if (nsfw_hits >= max(2, len(seg) * 0.35) or idx >= bucket_n - 2 and nsfw_hits > 0) else "plot"
            quote = max(seg, key=lambda c: len(c.text))
            chapters.append({
                "idx": idx + 1,
                "start_ms": max(0, seg[0].start_ms - 2000),
                "end_ms": min(total_ms, seg[-1].end_ms + 2000),
                "kind": kind,
                "title": f"第 {idx + 1} 幕 · {'高能正戏' if kind == 'nsfw' else '剧情铺陈'}",
                "detail": " / ".join(c.text for c in seg[:3])[:140],
                "quote_ms": quote.start_ms,
                "quote_text": quote.text[:90],
                "thumb_ms": quote.start_ms,
            })
        # Merge adjacent plot gaps < 15s
        merged: list[dict[str, Any]] = []
        for ch in chapters:
            if merged and merged[-1]["kind"] == ch["kind"] == "plot" and ch["start_ms"] - merged[-1]["end_ms"] < 15000:
                merged[-1]["end_ms"] = ch["end_ms"]
                merged[-1]["detail"] = (merged[-1]["detail"] + " " + ch["detail"])[:180]
            else:
                ch["idx"] = len(merged) + 1
                merged.append(ch)
        summary = f"{canonical_key} 共解析 {len(cues)} 条对白，划分为 {len(merged)} 个连续章节。"
        return {"summary": summary, "ai_tags": ["剧情铺陈"], "candidate_tags": [], "chapters": merged}

    def analyze_chapters(
        self,
        canonical_key: str,
        *,
        force: bool = False,
        ignore_window: bool = True,
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Split subtitle into exact-ms chapters via line-number indexing (0 timestamp hallucination)."""
        cues, sha, analysis_only = self.load_cues(canonical_key)
        now = utc_now_iso()

        if len(cues) < MIN_PLOT_LINES:
            with self.db.user_db() as uconn:
                uconn.execute(
                    "INSERT INTO media_chapters(canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at) "
                    "VALUES(?,?,?,?,?,'no_plot',?) "
                    "ON CONFLICT(canonical_key, subtitle_sha256, prompt_ver) DO UPDATE SET status='no_plot', updated_at=excluded.updated_at",
                    (canonical_key, sha or "empty", PLOT_PROMPT_VER, "", "[]", now),
                )
            return {
                "ok": True,
                "canonical_key": canonical_key,
                "status": "no_plot",
                "cue_count": len(cues),
                "analysis_only": analysis_only,
                "chapters": [],
                "note": f"有效台词不足 {MIN_PLOT_LINES} 行（当前 {len(cues)} 行），已本地标记 no_plot（0 Token 消耗）。",
            }

        if not force:
            with self.db.user_db() as uconn:
                cached = uconn.execute(
                    "SELECT summary, chapters_json, status, updated_at FROM media_chapters "
                    "WHERE canonical_key = ? AND subtitle_sha256 = ? AND prompt_ver = ? AND status = 'ok'",
                    (canonical_key, sha, PLOT_PROMPT_VER),
                ).fetchone()
            if cached:
                return {
                    "ok": True,
                    "canonical_key": canonical_key,
                    "status": "ok",
                    "cached": True,
                    "analysis_only": analysis_only,
                    "summary": cached["summary"],
                    "chapters": json.loads(cached["chapters_json"] or "[]"),
                }

        cue_by_line = {c.line_no: c for c in cues}
        parsed_data: dict[str, Any] | None = None

        if self.llm.is_configured("plot_split"):
            compressed = compress_cues_for_llm(cues)
            seed_names = ", ".join(n for n, _ in SEED_PLOT_TAGS[:40])
            sys_prompt = (
                "你是资深电影场记，根据带行号的字幕把影片划分为 3-7 个连续章节（plot 或 nsfw）。"
                "必须严格输出 JSON：{\"summary\":\"80字内中文梗概\",\"ai_tags\":[\"从种子词选2-4个\"],"
                "\"candidate_tags\":[\"最多2个新词\"],\"chapters\":[{\"start_line\":1,\"end_line\":20,"
                "\"quote_line\":8,\"kind\":\"plot\",\"title\":\"章节名\",\"detail\":\"50字内概述\"}]}。"
                f"优先从以下种子词选 ai_tags：{seed_names}"
            )
            try:
                res = self.llm.chat_complete(
                    system_prompt=sys_prompt,
                    user_prompt=compressed,
                    task_type="plot_split",
                    pool="backfill",
                    max_tokens=1536,
                    ignore_window=ignore_window,
                    item_key=canonical_key,
                    user_id=user_id,
                )
                raw_json = re.search(r"\{[\s\S]*\}", res.get("text") or "")
                if raw_json:
                    obj = json.loads(raw_json.group(0))
                    chapters_out: list[dict[str, Any]] = []
                    for idx, ch in enumerate(obj.get("chapters") or [], 1):
                        sl = int(ch.get("start_line") or 1)
                        el = int(ch.get("end_line") or sl)
                        ql = int(ch.get("quote_line") or sl)
                        c_start = cue_by_line.get(sl) or cues[0]
                        c_end = cue_by_line.get(el) or cues[-1]
                        c_quote = cue_by_line.get(ql) or c_start
                        chapters_out.append({
                            "idx": idx,
                            "start_ms": max(0, c_start.start_ms - 2000),
                            "end_ms": c_end.end_ms + 2000,
                            "kind": "nsfw" if str(ch.get("kind")).lower() == "nsfw" else "plot",
                            "title": str(ch.get("title") or f"第 {idx} 章"),
                            "detail": str(ch.get("detail") or ""),
                            "quote_ms": c_quote.start_ms,
                            "quote_text": c_quote.text[:90],
                            "thumb_ms": c_quote.start_ms,
                        })
                    if chapters_out:
                        parsed_data = {
                            "summary": str(obj.get("summary") or ""),
                            "ai_tags": list(obj.get("ai_tags") or []),
                            "candidate_tags": list(obj.get("candidate_tags") or [])[:2],
                            "chapters": chapters_out,
                        }
            except LLMFuseTrippedError as exc:
                return {
                    "ok": False,
                    "canonical_key": canonical_key,
                    "status": "fuse_tripped",
                    "fuse_tripped": True,
                    "detail": str(exc),
                }
            except Exception:
                parsed_data = None

        if parsed_data is None:
            parsed_data = self._heuristic_chapters(cues, canonical_key)

        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO media_chapters(canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at) "
                "VALUES(?,?,?,?,?,'ok',?) "
                "ON CONFLICT(canonical_key, subtitle_sha256, prompt_ver) DO UPDATE SET "
                "summary=excluded.summary, chapters_json=excluded.chapters_json, status='ok', updated_at=excluded.updated_at",
                (
                    canonical_key,
                    sha,
                    PLOT_PROMPT_VER,
                    parsed_data["summary"],
                    json.dumps(parsed_data["chapters"], ensure_ascii=False),
                    now,
                ),
            )
        # Persist controlled plot tags & auto-promote candidates hitting >= 3 films
        self._record_plot_tags(
            list(parsed_data.get("ai_tags") or []) + list(parsed_data.get("candidate_tags") or []),
            canonical_key=canonical_key,
        )

        return {
            "ok": True,
            "canonical_key": canonical_key,
            "status": "ok",
            "cached": False,
            "analysis_only": analysis_only,
            "summary": parsed_data["summary"],
            "ai_tags": parsed_data.get("ai_tags") or [],
            "chapters": parsed_data["chapters"],
        }

    def get_chapters(self, canonical_key: str) -> dict[str, Any] | None:
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT summary, chapters_json, status, updated_at FROM media_chapters "
                "WHERE canonical_key = ? ORDER BY updated_at DESC LIMIT 1",
                (canonical_key,),
            ).fetchone()
            tags = [
                r["name"]
                for r in uconn.execute(
                    "SELECT pt.name FROM media_plot_tags mpt JOIN plot_tags pt ON pt.name = mpt.tag_name "
                    "WHERE mpt.canonical_key = ? AND pt.status IN ('seed', 'promoted')",
                    (canonical_key,),
                ).fetchall()
            ]
        if not row:
            return None
        return {
            "canonical_key": canonical_key,
            "status": row["status"],
            "summary": row["summary"],
            "ai_tags": tags,
            "chapters": json.loads(row["chapters_json"] or "[]"),
            "updated_at": row["updated_at"],
        }

    def get_or_generate_story(
        self,
        canonical_key: str,
        *,
        style: str = "cinematic",
        regenerate: bool = False,
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Lazy Visual Light-Novel Story Mode: generates 5-8 glass storyboard pages on first click & caches permanently."""
        if not regenerate:
            with self.db.user_db() as uconn:
                row = uconn.execute(
                    "SELECT pages_json, updated_at FROM story_scripts WHERE canonical_key = ? AND style = ?",
                    (canonical_key, style),
                ).fetchone()
            if row:
                return {
                    "ok": True,
                    "canonical_key": canonical_key,
                    "style": style,
                    "cached": True,
                    "pages": json.loads(row["pages_json"] or "[]"),
                    "updated_at": row["updated_at"],
                }

        ch_data = self.get_chapters(canonical_key)
        if not ch_data or not ch_data.get("chapters"):
            return {
                "ok": False,
                "canonical_key": canonical_key,
                "detail": "尚未生成字幕剧情章节，请先挂载字幕并执行剧情拆解后再开启故事模式。",
            }

        chapters = ch_data["chapters"]
        pages: list[dict[str, Any]] = []

        if self.llm.is_configured("story"):
            try:
                brief = "\n".join(
                    f"第{c['idx']}幕({c['kind']}): {c['title']} - {c['detail']} | 金句: {c.get('quote_text', '')}"
                    for c in chapters[:8]
                )
                res = self.llm.chat_complete(
                    system_prompt=(
                        f"将以下影片章节润色为 {style} 风格视觉轻小说分镜脚本（每页 40-70 字中文叙事）。"
                        "输出 JSON 数组：[{\"page\":1,\"chapter_idx\":1,\"narration\":\"...\",\"quote_text\":\"...\"}]。"
                    ),
                    user_prompt=brief,
                    task_type="story_novel",
                    pool="light",
                    max_tokens=1024,
                    ignore_window=True,
                    item_key=canonical_key,
                    user_id=user_id,
                )
                m = re.search(r"\[[\s\S]*\]", res.get("text") or "")
                if m:
                    arr = json.loads(m.group(0))
                    for idx, p in enumerate(arr[:8], 1):
                        c_idx = int(p.get("chapter_idx") or idx)
                        ref_ch = chapters[min(len(chapters) - 1, max(0, c_idx - 1))]
                        pages.append({
                            "idx": idx,
                            "page": idx,
                            "chapter_idx": ref_ch["idx"],
                            "title": str(p.get("title") or ref_ch.get("title") or f"第 {idx} 幕"),
                            "start_ms": int(ref_ch.get("start_ms") or 0),
                            "end_ms": int(ref_ch.get("end_ms") or 0),
                            "narration": str(p.get("narration") or ref_ch["detail"]),
                            "quote": str(p.get("quote_text") or p.get("quote") or ref_ch.get("quote_text") or ""),
                            "quote_text": str(p.get("quote_text") or p.get("quote") or ref_ch.get("quote_text") or ""),
                            "quote_ms": int(ref_ch.get("quote_ms") or ref_ch["start_ms"]),
                            "kind": ref_ch["kind"],
                        })
            except LLMFuseTrippedError as exc:
                return {
                    "ok": False,
                    "canonical_key": canonical_key,
                    "style": style,
                    "fuse_tripped": True,
                    "detail": str(exc),
                }
            except Exception:
                pages = []

        if not pages:
            for idx, ch in enumerate(chapters[:8], 1):
                pages.append({
                    "idx": idx,
                    "page": idx,
                    "chapter_idx": ch["idx"],
                    "title": str(ch.get("title") or f"第 {idx} 幕"),
                    "start_ms": int(ch.get("start_ms") or 0),
                    "end_ms": int(ch.get("end_ms") or 0),
                    "narration": f"【{ch['title']}】{ch['detail'] or ch_data.get('summary') or '故事在此悄然推进。'}",
                    "quote": ch.get("quote_text") or "",
                    "quote_text": ch.get("quote_text") or "",
                    "quote_ms": int(ch.get("quote_ms") or ch["start_ms"]),
                    "kind": ch["kind"],
                })

        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO story_scripts(canonical_key, style, pages_json, updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(canonical_key, style) DO UPDATE SET pages_json=excluded.pages_json, updated_at=excluded.updated_at",
                (canonical_key, style, json.dumps(pages, ensure_ascii=False), now),
            )
        return {
            "ok": True,
            "canonical_key": canonical_key,
            "style": style,
            "cached": False,
            "pages": pages,
            "updated_at": now,
        }

    # ==================================================================
    # M3.5b Organic Merge: Complete Online Subtitle Workbench
    # (Pluggable Providers: default xunlei + javzimu, scoring, choice,
    #  owned files, URL/base64 import, health scan, queue & batch auto)
    # ==================================================================

    def _item_meta(self, canonical_key: str) -> dict[str, Any]:
        with self.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT id, canonical_key, number, title, runtime_sec FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
        return dict(row) if row else {"id": 0, "canonical_key": canonical_key, "number": canonical_key, "title": "", "runtime_sec": 0}

    def _store_cached_subtitle(
        self,
        raw: bytes,
        *,
        canonical_key: str = "",
        filename: str = "subtitle.srt",
        source: str = "import",
        provider: str = "",
        lang: str = "",
        analysis_only: bool | None = None,
    ) -> dict[str, Any]:
        max_lim = max(MAX_SUB_BYTES, 5 * 1024 * 1024)
        if not raw or len(raw) > max_lim:
            raise ValueError("字幕文件为空或超过 5 MiB 上限")
        text, enc = decode_subtitle_bytes(raw)
        cues = parse_subtitle_cues(text)
        sid = hashlib.sha256(raw).hexdigest()[:24]
        ext = Path(filename).suffix.lower() or ".srt"
        if ext not in SUB_EXTS:
            ext = ".srt"
        stored_name = f"{sid}{ext}"
        dst = self.subtitles_dir / stored_name
        dst.write_bytes(text.encode("utf-8"))

        safe_lang = lang or lang_tag_of("", filename)
        # P1-4: Auto-mark analysis_only=1 when item has Chinese hardsub (-C / 中字 with no external sub)
        eff_analysis_only = self._item_has_hardsub_zh(canonical_key) if analysis_only is None else bool(analysis_only)
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            if canonical_key:
                uconn.execute(
                    "INSERT OR IGNORE INTO subtitle_item(subtitle_id, canonical_key, created_at) VALUES(?,?,?)",
                    (sid, canonical_key, now),
                )
                uconn.execute(
                    "INSERT INTO subtitle_owned(canonical_key, filename, source, provider, analysis_only, created_at) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(canonical_key, filename) DO UPDATE SET "
                    "source=excluded.source, provider=excluded.provider, analysis_only=excluded.analysis_only",
                    (canonical_key, stored_name, source, provider, 1 if eff_analysis_only else 0, now),
                )
                uconn.execute(
                    "INSERT INTO subtitle_version(canonical_key, filename, source, provider, sid, action, created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (canonical_key, filename, source, provider, sid, "save", now),
                )
        sample = " / ".join(c.text for c in cues[:3])[:160]
        return {
            "id": sid,
            "subtitle_id": sid,
            "name": filename,
            "stored_name": stored_name,
            "ext": ext.lstrip("."),
            "source": source,
            "provider": provider,
            "lang": safe_lang,
            "analysis_only": eff_analysis_only,
            "size": dst.stat().st_size,
            "cues": len(cues),
            "sample": sample,
            "encoding": enc,
            "created_at": now,
        }

    def list_providers(self) -> dict[str, Any]:
        return {
            "providers": self.providers.describe(),
            "note": "默认启用内置迅雷、Javzimu（中字）与 avsubtitles.com（日语原轴）三源，支持插件扩展更多来源。",
        }

    def search_online(
        self,
        *,
        query: str = "",
        canonical_key: str = "",
        provider_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        meta = self._item_meta(canonical_key) if canonical_key else {"number": query, "title": ""}
        q = (query or "").strip() or str(meta.get("number") or "")
        provs = [p for p in self.providers.all() if not provider_ids or p.provider_id in provider_ids]
        if not q:
            return {"q": "", "items": [], "total": 0, "errors": [], "providers": [p.provider_id for p in provs]}
        items: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for prov in provs:
            try:
                cands = prov.search(q)
                for c in cands:
                    items.append(c.to_dict(number=str(meta.get("number") or q), title=str(meta.get("title") or "")))
            except Exception as exc:
                msg = str(exc)
                errors.append({
                    "provider": prov.provider_id,
                    "error": msg,
                    "captcha": "captcha" in msg.lower() or "验证码" in msg,
                })
        items.sort(key=lambda x: (-int(x["score"]), int(x["rank"]), x["name"]))
        return {
            "q": q,
            "items": items,
            "total": len(items),
            "errors": errors,
            "providers": [p.provider_id for p in provs],
        }

    def score_candidates(self, candidates: list[dict[str, Any]], *, canonical_key: str = "") -> dict[str, Any]:
        meta = self._item_meta(canonical_key) if canonical_key else {"number": "", "title": "", "runtime_sec": 0}
        film_sec = float(meta.get("runtime_sec") or 0)
        scores: dict[str, Any] = {}
        for cand in (candidates or [])[:8]:
            ref_tok = str(cand.get("ref") or "")
            prov_id = str(cand.get("provider") or "")
            prov = self.providers.get(prov_id)
            if not prov or not ref_tok:
                continue
            try:
                ref_obj = decode_candidate_ref(prov_id, ref_tok, require_sig=True)
                raw = prov.download(ref_obj)
                text, enc = decode_subtitle_bytes(raw)
                cues = parse_subtitle_cues(text)
                dec_q = _score_decoded_text(text)
                meta_sc, meta_reasons = match_confidence(str(meta.get("number") or ""), str(meta.get("title") or ""), cand)
                ltag = str(cand.get("lang_tag") or lang_tag_of(str(cand.get("lang") or ""), str(cand.get("name") or "")))
                cs = content_score(
                    cues,
                    dec_q,
                    film_sec=film_sec,
                    site_duration=float(cand.get("site_duration") or 0),
                    lang_tag=ltag,
                )
                final_sc = int(round(meta_sc * 0.35 + cs["content"] * 0.65))
                scores[ref_tok] = {
                    "score": final_sc,
                    "meta": meta_sc,
                    "content": cs["content"],
                    "score_kind": "full",
                    "lang_tag": ltag,
                    "reasons": meta_reasons + cs["reasons"],
                    "detail": {"cues": cs["cues"], "seg_hits": cs["seg_hits"], "cn_cue_ratio": cs["cn_cue_ratio"], "encoding": enc},
                }
            except Exception as exc:
                scores[ref_tok] = {"score": 0, "meta": 0, "content": 0, "score_kind": "error", "reasons": [str(exc)], "detail": {}}
        return {"ok": True, "scores": scores}

    def save_online_subtitle(
        self,
        *,
        canonical_key: str,
        provider: str,
        ref: str,
        lang: str = "",
        name: str = "",
    ) -> dict[str, Any]:
        prov = self.providers.get(provider)
        if not prov:
            raise ValueError(f"未知字幕来源：{provider}")
        ref_obj = decode_candidate_ref(provider, ref, require_sig=False)
        raw = prov.download(ref_obj)
        fname = (name or f"{canonical_key}.srt").strip()
        if "." not in fname:
            fname += ".srt"
        stored = self._store_cached_subtitle(
            raw,
            canonical_key=canonical_key,
            filename=fname,
            source="online",
            provider=provider,
            lang=lang,
        )
        return {
            "ok": True,
            "kind": "cache",
            "files": [stored["stored_name"]],
            "reason": "已保存到 AVera 字幕缓存并关联至影片（原媒体目录保持只读不动）",
            **stored,
        }

    def import_subtitle_base64(self, *, content_b64: str, filename: str = "subtitle.srt", canonical_key: str = "") -> dict[str, Any]:
        raw = base64.b64decode(content_b64.strip(), validate=True)
        return self._store_cached_subtitle(raw, canonical_key=canonical_key, filename=filename, source="import")

    def import_subtitle_url(self, *, url: str, canonical_key: str = "") -> dict[str, Any]:
        from server.media.image_proxy import is_safe_public_url

        u = (url or "").strip()
        ok, reason = is_safe_public_url(u)
        if not ok:
            raise ValueError(f"已拦截不安全的字幕链接（{reason}）")
        max_bytes = 5 * 1024 * 1024  # 5 MiB cap (P1-4)
        cur_url = u
        for _hop in range(4):
            client_kwargs: dict[str, Any] = {
                "timeout": 12.0,
                "follow_redirects": False,
                "headers": {"User-Agent": "AVera/1.0"},
            }
            if self.proxy_router is not None:
                _ch, px = self.proxy_router.resolve(cur_url, channel="scraper_proxy")
                client_kwargs["trust_env"] = False
                if px:
                    client_kwargs["proxy"] = px
            with httpx.Client(**client_kwargs) as client:
                with client.stream("GET", cur_url) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location", "").strip()
                        if not loc:
                            raise ValueError("远程字幕重定向目标为空")
                        nxt = urllib.parse.urljoin(cur_url, loc)
                        ok_hop, reason_hop = is_safe_public_url(nxt)
                        if not ok_hop:
                            raise ValueError(f"已拦截不安全的字幕跳转地址（{reason_hop}）")
                        cur_url = nxt
                        continue
                    resp.raise_for_status()
                    buf = bytearray()
                    for chunk in resp.iter_bytes():
                        buf.extend(chunk)
                        if len(buf) > max_bytes:
                            raise ValueError("远程字幕文件超过 5 MiB 上限")
                    fname = Path(cur_url.split("?")[0]).name or "subtitle.srt"
                    return self._store_cached_subtitle(bytes(buf), canonical_key=canonical_key, filename=fname, source="url")
        raise ValueError("远程字幕重定向次数过多")

    def list_item_subtitles(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        disc = self.discover_subtitles(canonical_key, include_cloud=True)
        local_list = []
        for d in disc:
            if d["source"] == "local":
                p = Path(d["path"])
                sz = p.stat().st_size if p.is_file() else 0
                local_list.append({"name": d["filename"], "size": sz, "lang": lang_tag_of("", d["filename"])})

        cached_list = []
        with self.db.user_db() as uconn:
            sids = [
                (str(r["subtitle_id"]), str(r["created_at"]))
                for r in uconn.execute(
                    "SELECT subtitle_id, created_at FROM subtitle_item WHERE canonical_key = ? ORDER BY created_at DESC",
                    (canonical_key,),
                )
            ]
            ch_row = uconn.execute(
                "SELECT subtitle_id, updated_at FROM subtitle_choice WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            ).fetchone()
        for sid, cat in sids:
            p = self._find_cached_file(sid)
            if p and p.is_file():
                with self.db.user_db() as uconn:
                    orow = uconn.execute(
                        "SELECT analysis_only FROM subtitle_owned WHERE canonical_key = ? AND filename = ?",
                        (canonical_key, p.name),
                    ).fetchone()
                cached_list.append({
                    "id": sid,
                    "name": p.name,
                    "ext": p.suffix.lstrip("."),
                    "source": "cache",
                    "lang": lang_tag_of("", p.name),
                    "analysis_only": bool(orow["analysis_only"]) if orow else False,
                    "size": p.stat().st_size,
                    "created_at": cat,
                })
        choice = {"subtitle_id": str(ch_row["subtitle_id"]), "updated_at": str(ch_row["updated_at"])} if ch_row else None
        return {
            "local": local_list,
            "cached": cached_list,
            "choice": choice,
            "providers": self.providers.describe(),
            "hint": "支持本地外挂字幕、已缓存字幕以及内置迅雷/Javzimu 在线检索。",
        }

    def _find_cached_file(self, sid: str) -> Path | None:
        if not re.match(r"^[0-9a-f]{24}$", sid or ""):
            return None
        for ext in SUB_EXTS:
            p = self.subtitles_dir / f"{sid}{ext}"
            if p.is_file():
                return p
        return None

    def load_local_subtitle_to_cache(self, canonical_key: str, filename: str) -> dict[str, Any]:
        for d in self.discover_subtitles(canonical_key, include_cloud=True):
            if d["source"] == "local" and d["filename"] == filename:
                raw = Path(d["path"]).read_bytes()
                return self._store_cached_subtitle(raw, canonical_key=canonical_key, filename=filename, source="local")
        raise FileNotFoundError(f"未找到本地字幕文件：{filename}")

    def get_subtitle_content(self, sid: str, *, fmt: str = "") -> tuple[str, str]:
        p = self._find_cached_file(sid)
        if not p:
            raise FileNotFoundError(f"字幕 {sid} 不存在")
        text, _enc = decode_subtitle_bytes(p.read_bytes())
        if fmt.lower() == "vtt":
            cues = parse_subtitle_cues(text)
            return cues_to_vtt(cues), "text/vtt; charset=utf-8"
        if p.suffix.lower() in (".ass", ".ssa"):
            return text, "text/x-ssa; charset=utf-8"
        if p.suffix.lower() == ".vtt":
            return text, "text/vtt; charset=utf-8"
        return text, "text/plain; charset=utf-8"

    def get_choice(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            r = uconn.execute(
                "SELECT subtitle_id, updated_at FROM subtitle_choice WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            ).fetchone()
        if not r:
            return {}
        return {"canonical_key": canonical_key, "subtitle_id": str(r["subtitle_id"]), "updated_at": str(r["updated_at"]), "detail": None}

    def set_choice(self, canonical_key: str, subtitle_id: str, *, user_id: int = 1) -> dict[str, Any]:
        sid = (subtitle_id or "").strip()
        with self.db.user_db() as uconn:
            if not sid:
                uconn.execute("DELETE FROM subtitle_choice WHERE user_id = ? AND canonical_key = ?", (user_id, canonical_key))
            else:
                uconn.execute(
                    "INSERT INTO subtitle_choice(user_id, canonical_key, subtitle_id, updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(user_id, canonical_key) DO UPDATE SET subtitle_id=excluded.subtitle_id, updated_at=excluded.updated_at",
                    (user_id, canonical_key, sid, utc_now_iso()),
                )
        return {"ok": True}

    def list_owned(self, canonical_key: str = "", *, q: str = "", limit: int = 200) -> dict[str, Any]:
        lim = max(1, min(500, int(limit or 200)))
        ck_clean = str(canonical_key or "").strip()
        q_low = str(q or "").strip().lower()
        with self.db.user_db() as uconn:
            if ck_clean:
                rows = uconn.execute(
                    "SELECT canonical_key, filename, source, provider, created_at FROM subtitle_owned WHERE canonical_key = ? ORDER BY created_at DESC LIMIT ?",
                    (ck_clean, lim),
                ).fetchall()
                total_owned = len(rows)
            else:
                total_owned = int(uconn.execute("SELECT COUNT(*) FROM subtitle_owned").fetchone()[0])
                if q_low:
                    like = f"%{q_low}%"
                    rows = uconn.execute(
                        "SELECT canonical_key, filename, source, provider, created_at FROM subtitle_owned "
                        "WHERE LOWER(canonical_key) LIKE ? OR LOWER(filename) LIKE ? ORDER BY created_at DESC LIMIT ?",
                        (like, like, lim),
                    ).fetchall()
                else:
                    rows = uconn.execute(
                        "SELECT canonical_key, filename, source, provider, created_at FROM subtitle_owned ORDER BY created_at DESC LIMIT ?",
                        (lim,),
                    ).fetchall()
        items = []
        for r in rows:
            fn = str(r["filename"])
            p = self.subtitles_dir / fn
            exists = p.is_file()
            cues_n = 0
            sample = ""
            enc = ""
            if exists and ck_clean:
                txt, enc = decode_subtitle_bytes(p.read_bytes())
                cues = parse_subtitle_cues(txt)
                cues_n = len(cues)
                sample = " / ".join(c.text for c in cues[:2])[:120]
            sid = Path(fn).stem if re.match(r"^[0-9a-f]{24}$", Path(fn).stem) else ""
            items.append({
                "canonical_key": str(r["canonical_key"]),
                "filename": fn,
                "source": str(r["source"]),
                "provider": str(r["provider"]),
                "created_at": str(r["created_at"]),
                "exists": exists,
                "lang": lang_tag_of("", fn),
                "cues": cues_n,
                "sample": sample,
                "encoding": enc,
                "subtitle_id": sid,
                "subtitle_ids": [sid] if sid else [],
            })
        return {
            "canonical_key": ck_clean,
            "total": total_owned,
            "items": items,
            "dirs": 1,
            "hint": "所有在线保存的字幕均托管于独立目录，绝不改动原盘。",
        }

    def delete_owned(self, canonical_key: str, filename: str) -> dict[str, Any]:
        fn = Path(filename or "").name
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT 1 FROM subtitle_owned WHERE canonical_key = ? AND filename = ?",
                (canonical_key, fn),
            ).fetchone()
            if not row:
                raise PermissionError(f"字幕文件 {fn} 不属于已托管清单，已拒绝删除")
            uconn.execute("DELETE FROM subtitle_owned WHERE canonical_key = ? AND filename = ?", (canonical_key, fn))
            uconn.execute(
                "INSERT INTO subtitle_version(canonical_key, filename, source, provider, sid, action, created_at) "
                "VALUES(?, ?, 'owned', '', '', 'delete', ?)",
                (canonical_key, fn, utc_now_iso()),
            )
        p = self.subtitles_dir / fn
        if p.is_file():
            p.unlink(missing_ok=True)
        return {"ok": True, "removed": 1, "name": fn}

    def list_versions(self, canonical_key: str = "") -> dict[str, Any]:
        with self.db.user_db() as uconn:
            if canonical_key:
                rows = uconn.execute(
                    "SELECT * FROM subtitle_version WHERE canonical_key = ? ORDER BY id DESC LIMIT 100",
                    (canonical_key,),
                ).fetchall()
            else:
                rows = uconn.execute("SELECT * FROM subtitle_version ORDER BY id DESC LIMIT 200").fetchall()
        return {"items": [dict(r) for r in rows]}

    def health_scan(self, *, limit: int = 500, offset: int = 0, q: str = "", status: str = "") -> dict[str, Any]:
        lim = max(1, min(2000, int(limit or 500)))
        off = max(0, int(offset or 0))
        q_low = str(q or "").strip().lower()
        st_filter = str(status or "").strip().lower()
        with self.db.catalog_db() as cconn:
            all_rows = cconn.execute(
                "SELECT id, canonical_key, number, title FROM catalog_items ORDER BY id DESC"
            ).fetchall()
            sub_by_item: dict[int, bool] = {}
            for s in cconn.execute("SELECT item_id, has_external_sub, version_tags_json FROM catalog_sources"):
                iid = int(s["item_id"])
                if s["has_external_sub"] or "中字" in json.loads(s["version_tags_json"] or "[]"):
                    sub_by_item[iid] = True
        with self.db.user_db() as uconn:
            owned_cks = {str(r[0]) for r in uconn.execute("SELECT DISTINCT canonical_key FROM subtitle_owned")}
            q_states = {str(r["canonical_key"]): str(r["state"]) for r in uconn.execute("SELECT canonical_key, state FROM subtitle_queue")}

        total = len(all_rows)
        counts = {"ok": 0, "none": 0, "foreign": 0}
        matched: list[dict[str, Any]] = []
        now = utc_now_iso()
        for r in all_rows:
            ck = str(r["canonical_key"])
            iid = int(r["id"])
            has_cn = ck in owned_cks or sub_by_item.get(iid, False)
            st = "ok" if has_cn else "none"
            counts[st] = counts.get(st, 0) + 1
            if st_filter and st != st_filter:
                continue
            num_s = str(r["number"] or ck)
            title_s = str(r["title"] or "")
            if q_low and q_low not in num_s.lower() and q_low not in title_s.lower() and q_low not in ck.lower():
                continue
            matched.append({
                "metadata_id": iid,
                "canonical_key": ck,
                "number": num_s,
                "title": title_s,
                "status": st,
                "langs": ["chs"] if has_cn else [],
                "detail": "已有中文字幕" if has_cn else "缺少外挂/缓存中文字幕",
                "checked_at": now,
                "queue_state": q_states.get(ck, ""),
            })
        page_items = matched[off : off + lim]
        return {
            "total": total,
            "with_sub": counts["ok"],
            "missing": counts["none"],
            "matched_total": len(matched),
            "items": page_items,
            "meta": {
                "scanned": total,
                "counts": counts,
                "checked_at": now,
                "stale": False,
                "total": total,
                "returned": len(page_items),
                "scanning": False,
                "scan_done": total,
                "scan_total": total,
                "scan_error": "",
                "scan_mode": "incremental",
                "scan_reused": total,
                "scan_rescanned": 0,
            },
            "started": False,
            "states": ["ok", "none", "foreign"],
            "hint": "可勾选缺字幕影片加入队列，由在线字幕源批量搜索补全。",
        }

    # --- Subtitle Queue & Batch Auto Tasks ---

    def queue_list(self, *, state: str = "") -> dict[str, Any]:
        with self.db.user_db() as uconn:
            if state:
                rows = uconn.execute("SELECT * FROM subtitle_queue WHERE state = ? ORDER BY updated_at DESC", (state,)).fetchall()
            else:
                rows = uconn.execute("SELECT * FROM subtitle_queue ORDER BY updated_at DESC").fetchall()
            all_counts = {
                str(r["state"]): int(r["n"])
                for r in uconn.execute("SELECT state, COUNT(*) AS n FROM subtitle_queue GROUP BY state")
            }
        items = []
        for r in rows:
            d = dict(r)
            d["candidates"] = json.loads(d.pop("candidates_json", "[]") or "[]")
            d["chosen"] = json.loads(d.pop("chosen_json", "{}") or "{}")
            items.append(d)
        return {"items": items, "counts": all_counts}

    def queue_add(self, canonical_keys: list[str], *, lang: str = "chs") -> dict[str, Any]:
        now = utc_now_iso()
        added: list[str] = []
        with self.db.user_db() as uconn:
            for ck in canonical_keys[:500]:
                cks = str(ck).strip()
                if not cks:
                    continue
                uconn.execute(
                    "INSERT INTO subtitle_queue(canonical_key, state, lang, created_at, updated_at) VALUES(?, 'queued', ?, ?, ?) "
                    "ON CONFLICT(canonical_key) DO UPDATE SET state='queued', lang=excluded.lang, updated_at=excluded.updated_at",
                    (cks, lang or "chs", now, now),
                )
                added.append(cks)
        return {"ok": True, "added": added, "skipped": [], "added_count": len(added)}

    def queue_set(self, canonical_key: str, action: str) -> dict[str, Any]:
        act = (action or "").strip().lower()
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            if act == "remove":
                uconn.execute("DELETE FROM subtitle_queue WHERE canonical_key = ?", (canonical_key,))
            elif act in ("skip", "requeue", "fail"):
                st_map = {"skip": "skipped", "requeue": "queued", "fail": "failed"}
                uconn.execute(
                    "UPDATE subtitle_queue SET state = ?, updated_at = ? WHERE canonical_key = ?",
                    (st_map[act], now, canonical_key),
                )
            else:
                raise ValueError(f"不支持的队列操作：{action}")
        return {"ok": True, "canonical_key": canonical_key, "action": act}

    def queue_clear_dead(self, states: list[str] | None = None) -> dict[str, Any]:
        sts = [s for s in (states or ["failed", "skipped"]) if s in ("failed", "skipped")]
        if not sts:
            return {"ok": True, "removed": 0}
        ph = ",".join("?" * len(sts))
        with self.db.user_db() as uconn:
            cur = uconn.execute(f"DELETE FROM subtitle_queue WHERE state IN ({ph})", tuple(sts))
        return {"ok": True, "removed": cur.rowcount}

    def queue_match(self, canonical_key: str, items: list[dict[str, Any]]) -> dict[str, Any]:
        meta = self._item_meta(canonical_key)
        scored = []
        for it in items:
            conf, reasons = match_confidence(str(meta.get("number") or canonical_key), str(meta.get("title") or ""), it)
            scored.append({**it, "confidence": conf, "reasons": reasons})
        scored.sort(key=lambda x: -int(x["confidence"]))
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO subtitle_queue(canonical_key, state, candidates_json, created_at, updated_at) "
                "VALUES(?, 'matched', ?, ?, ?) ON CONFLICT(canonical_key) DO UPDATE SET "
                "state='matched', candidates_json=excluded.candidates_json, updated_at=excluded.updated_at",
                (canonical_key, json.dumps(scored, ensure_ascii=False), now, now),
            )
        return {"ok": True, "canonical_key": canonical_key, "number": meta.get("number") or canonical_key, "candidates": scored}

    def queue_confirm(self, canonical_key: str, *, chosen: dict[str, Any] | None = None, version: str = "") -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO subtitle_queue(canonical_key, state, chosen_json, version, created_at, updated_at) "
                "VALUES(?, 'confirmed', ?, ?, ?, ?) ON CONFLICT(canonical_key) DO UPDATE SET "
                "state='confirmed', chosen_json=excluded.chosen_json, version=excluded.version, updated_at=excluded.updated_at",
                (canonical_key, json.dumps(chosen or {}, ensure_ascii=False), version, now, now),
            )
        return {"ok": True, "canonical_key": canonical_key, "state": "confirmed"}

    def auto_create_task(self, canonical_keys: list[str], *, min_score: int = 60, lang: str = "chs") -> dict[str, Any]:
        """P1-4: Create async background subtitle auto-match task (up to 200 items) with real cancellation checks."""
        cks = [str(x).strip() for x in canonical_keys if str(x).strip()][:200]
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "INSERT INTO subtitle_auto_tasks(state, scope, total, done, ok_count, results_json, note, created_at, updated_at, finished_at) "
                "VALUES('running', ?, ?, 0, 0, '[]', '后台检索中…', ?, ?, '')",
                (f"{len(cks)}部", len(cks), now, now),
            )
            tid = int(cur.lastrowid)

        def _worker() -> None:
            results: list[dict[str, Any]] = []
            ok_n = 0
            done_n = 0
            cancelled = False
            for ck in cks:
                # Check cancellation flag before each item (P1-4)
                with self.db.user_db() as uconn:
                    st_row = uconn.execute("SELECT state FROM subtitle_auto_tasks WHERE id = ?", (tid,)).fetchone()
                if not st_row or str(st_row["state"]) == "cancelled":
                    cancelled = True
                    break
                try:
                    # Staged priority: Chinese providers first, auto-fallback to avsubtitles (JP) only if no CN hit!
                    primary_ids = [p.provider_id for p in self.providers.all() if p.provider_id != "avsubtitles"]
                    sr = self.search_online(canonical_key=ck, provider_ids=primary_ids)
                    best = next((c for c in sr["items"] if int(c["score"]) >= min_score), None)
                    if not best and self.providers.get("avsubtitles") is not None:
                        sr_jp = self.search_online(canonical_key=ck, provider_ids=["avsubtitles"])
                        best = next((c for c in sr_jp["items"] if int(c["score"]) >= min_score), None)
                    if best:
                        saved = self.save_online_subtitle(
                            canonical_key=ck,
                            provider=best["provider"],
                            ref=best["ref"],
                            lang=best["lang_tag"] if best["provider"] == "avsubtitles" else (lang or best["lang_tag"]),
                            name=best["name"],
                        )
                        ok_n += 1
                        results.append({"canonical_key": ck, "ok": True, "provider": best["provider"], "subtitle_id": saved["subtitle_id"]})
                    else:
                        results.append({"canonical_key": ck, "ok": False, "error": f"未找到评分 >= {min_score} 的候选字幕"})
                except Exception as exc:
                    results.append({"canonical_key": ck, "ok": False, "error": str(exc)})
                done_n += 1
                with self.db.user_db() as uconn:
                    uconn.execute(
                        "UPDATE subtitle_auto_tasks SET done = ?, ok_count = ?, results_json = ?, note = ?, updated_at = ? "
                        "WHERE id = ? AND state = 'running'",
                        (done_n, ok_n, json.dumps(results, ensure_ascii=False), f"进度 {done_n}/{len(cks)} · 命中 {ok_n}", utc_now_iso(), tid),
                    )
            fin = utc_now_iso()
            final_state = "cancelled" if cancelled else "done"
            final_note = f"已取消（完成 {done_n}/{len(cks)}，命中 {ok_n}）" if cancelled else f"命中 {ok_n}/{len(cks)}"
            with self.db.user_db() as uconn:
                uconn.execute(
                    "UPDATE subtitle_auto_tasks SET state = ?, done = ?, ok_count = ?, results_json = ?, note = ?, updated_at = ?, finished_at = ? WHERE id = ?",
                    (final_state, done_n, ok_n, json.dumps(results, ensure_ascii=False), final_note, fin, fin, tid),
                )

        th = threading.Thread(target=_worker, name=f"avera-sub-auto-{tid}", daemon=True)
        th.start()
        return {
            "ok": True,
            "task_id": tid,
            "state": "running",
            "total": len(cks),
            "done": 0,
            "ok_count": 0,
            "hint": f"已启动后台批量检索任务 #{tid}（共 {len(cks)} 部），可随时查询进度或取消。",
        }

    def auto_list_tasks(self, *, limit: int = 50) -> dict[str, Any]:
        lim = max(1, min(200, int(limit or 50)))
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT id, state, scope, total, done, ok_count, note, error, created_at, updated_at, finished_at "
                "FROM subtitle_auto_tasks ORDER BY id DESC LIMIT ?",
                (lim,),
            ).fetchall()
            active = int(uconn.execute("SELECT COUNT(*) FROM subtitle_auto_tasks WHERE state IN ('queued','running')").fetchone()[0])
        return {"items": [dict(r) for r in rows], "active": active}

    def auto_get_task(self, task_id: int) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT * FROM subtitle_auto_tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f"任务 #{task_id} 不存在")
        d = dict(row)
        d["results"] = json.loads(d.pop("results_json", "[]") or "[]")
        return d

    def auto_cancel_task(self, task_id: int) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "UPDATE subtitle_auto_tasks SET state = 'cancelled', updated_at = ? WHERE id = ? AND state IN ('queued','running')",
                (utc_now_iso(), task_id),
            )
        return {"ok": cur.rowcount > 0, "task_id": task_id, "state": "cancelled"}

    def javzimu_provider(self) -> JavzimuSubtitleProvider:
        prov = self.providers.get("javzimu")
        assert isinstance(prov, JavzimuSubtitleProvider)
        return prov

    def translate_subtitle_on_demand(
        self,
        *,
        canonical_key: str,
        mode: str = "zh",
        source_sid: str = "",
        max_chunks: int = 25,
    ) -> dict[str, Any]:
        """On-demand AI subtitle translation (`zh` or `bilingual`) for pure Japanese/foreign tracks.

        - Permanently cached by `sha256(src_bytes + mode)` in `/data/subtitles/` (zero repeat LLM cost).
        - Strictly obeys all 7 LLM fuses via `self.llm.chat_complete(..., pool='interactive')`.
        - Never overwrites an explicitly user-pinned track; saves as a new cached track ready for switching.
        """
        m_norm = "bilingual" if str(mode or "").strip().lower() in ("bilingual", "bi", "zh+jp", "中日双语") else "zh"
        src_path: Path | None = None
        if source_sid:
            src_path = self._find_cached_file(source_sid.strip())
        if src_path is None:
            with self.db.user_db() as uconn:
                row = uconn.execute(
                    "SELECT filename FROM subtitle_owned WHERE canonical_key = ? AND source != 'ai_translate' ORDER BY created_at DESC LIMIT 1",
                    (canonical_key,),
                ).fetchone()
            if row and row["filename"]:
                cand = self.subtitles_dir / str(row["filename"])
                if cand.is_file():
                    src_path = cand
        if src_path is None:
            disc = self.discover_subtitles(canonical_key, include_cloud=True)
            for d in disc:
                p_str = str(d.get("path") or "")
                if p_str and Path(p_str).is_file():
                    src_path = Path(p_str)
                    break
        if src_path is None or not src_path.is_file():
            raise FileNotFoundError(f"影片 {canonical_key} 暂未找到可供精译的源字幕文件。")

        raw_bytes = src_path.read_bytes()
        cache_key = hashlib.sha256(raw_bytes + f"::{m_norm}::v1".encode("utf-8")).hexdigest()[:24]
        cached_file = self.subtitles_dir / f"{cache_key}.srt"
        if cached_file.is_file():
            return {
                "ok": True,
                "cached": True,
                "mode": m_norm,
                "subtitle_id": cache_key,
                "stored_name": cached_file.name,
                "lang": "中日双语" if m_norm == "bilingual" else "简体(AI精译)",
                "hint": "已命中本地永久翻译缓存（0 Token 消耗），可直接在播放器切换。",
            }

        if not self.llm or not (
            self.llm.is_configured("translate") if isinstance(self.llm, LLMCore) else self.llm.is_configured()
        ):
            raise RuntimeError("尚未配置 AI 模型接口，无法执行按需精译（请在「洗版与 AI 补译」页配置模型）。")

        text, _enc = decode_subtitle_bytes(raw_bytes)
        cues = parse_subtitle_cues(text)
        if not cues:
            raise ValueError("源字幕中没有解析到有效对白时间轴。")

        def _fmt_srt_ts(ms: int) -> str:
            ms = max(0, int(ms))
            h = ms // 3_600_000
            rem = ms % 3_600_000
            m = rem // 60_000
            rem %= 60_000
            s = rem // 1000
            f = rem % 1000
            return f"{h:02d}:{m:02d}:{s:02d},{f:03d}"

        chunk_size = 40
        translated_map: dict[int, str] = {}
        sys_prompt = (
            "You are a professional Japanese-to-Simplified-Chinese subtitle translator. "
            "Translate each numbered dialogue line naturally and faithfully into idiomatic Simplified Chinese. "
            "Return ONLY a JSON object mapping line index strings (e.g. \"0\", \"1\") to Chinese text. No commentary."
        )
        chunks_run = 0
        for start_i in range(0, len(cues), chunk_size):
            if chunks_run >= max_chunks:
                break
            batch = cues[start_i : start_i + chunk_size]
            lines = [f"{start_i + idx}: {c.text.replace(chr(10), ' ')}" for idx, c in enumerate(batch)]
            res = self.llm.chat_complete(
                sys_prompt,
                "\n".join(lines),
                pool="interactive",
                task_type="subtitle_translate",
                max_tokens=1800,
            )
            chunks_run += 1
            raw_out = str((res or {}).get("text") or "").strip()
            m_obj = re.search(r"\{[\s\S]*\}", raw_out)
            if m_obj:
                try:
                    parsed = json.loads(m_obj.group(0))
                    if isinstance(parsed, dict):
                        for k, v in parsed.items():
                            try:
                                translated_map[int(str(k).strip())] = str(v or "").strip()
                            except ValueError:
                                continue
                except Exception:
                    pass

        srt_blocks: list[str] = []
        for idx, c in enumerate(cues):
            orig = c.text.strip()
            zh = translated_map.get(idx) or orig
            body = f"{zh}\n{orig}" if (m_norm == "bilingual" and zh != orig) else zh
            srt_blocks.append(f"{idx + 1}\n{_fmt_srt_ts(c.start_ms)} --> {_fmt_srt_ts(c.end_ms)}\n{body}\n")
        out_bytes = "\n".join(srt_blocks).encode("utf-8")
        self.subtitles_dir.mkdir(parents=True, exist_ok=True)
        cached_file.write_bytes(out_bytes)
        lang_label = "中日双语" if m_norm == "bilingual" else "简体(AI精译)"
        now = utc_now_iso()
        eff_analysis_only = self._item_has_hardsub_zh(canonical_key)
        with self.db.user_db() as uconn:
            if canonical_key:
                uconn.execute(
                    "INSERT OR IGNORE INTO subtitle_item(subtitle_id, canonical_key, created_at) VALUES(?,?,?)",
                    (cache_key, canonical_key, now),
                )
                uconn.execute(
                    "INSERT INTO subtitle_owned(canonical_key, filename, source, provider, analysis_only, created_at) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(canonical_key, filename) DO UPDATE SET "
                    "source=excluded.source, provider=excluded.provider, analysis_only=excluded.analysis_only",
                    (canonical_key, cached_file.name, "ai_translate", "llm", 1 if eff_analysis_only else 0, now),
                )
                uconn.execute(
                    "INSERT INTO subtitle_version(canonical_key, filename, source, provider, sid, action, created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (canonical_key, f"{canonical_key}.{m_norm}.srt", "ai_translate", "llm", cache_key, "translate", now),
                )
        return {
            "ok": True,
            "cached": False,
            "mode": m_norm,
            "subtitle_id": cache_key,
            "stored_name": cached_file.name,
            "lang": lang_label,
            "cues_translated": len(translated_map),
            "cues_total": len(cues),
            "hint": f"已完成 AI {lang_label} 精译（共 {len(translated_map)}/{len(cues)} 句）并永久缓存。",
        }

    # ==================================================================
    # P0-9: Cross-Film Plot-Tag Scenes, Analyzed Chapters Wall & Batch Backfill
    # ==================================================================

    def list_plot_tags_summary(self, *, limit: int = 80) -> dict[str, Any]:
        """Aggregate controlled plot tags across all analyzed chapters (P0-9)."""
        counts: dict[str, int] = {}
        films_by_tag: dict[str, set[str]] = {}
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT canonical_key, chapters_json FROM media_chapters WHERE status = 'ok'"
            ).fetchall()
            mpt_rows = uconn.execute("SELECT canonical_key, tag_name FROM media_plot_tags").fetchall()
            tag_meta = {
                str(r["name"]): {"status": str(r["status"]), "count": int(r["hit_count"] or 0)}
                for r in uconn.execute("SELECT name, status, hit_count FROM plot_tags").fetchall()
            }
        for r in rows:
            ck = str(r["canonical_key"])
            for ch in json.loads(r["chapters_json"] or "[]"):
                for t in (ch.get("tags") or []):
                    ts = str(t).strip()
                    if ts:
                        counts[ts] = counts.get(ts, 0) + 1
                        films_by_tag.setdefault(ts, set()).add(ck)
        for mr in mpt_rows:
            ts = str(mr["tag_name"] or "").strip()
            if ts:
                counts[ts] = max(counts.get(ts, 0), 1)
                films_by_tag.setdefault(ts, set()).add(str(mr["canonical_key"]))
        items = [
            {
                "tag": t,
                "status": (tag_meta.get(t) or {}).get("status", "seed"),
                "scene_count": cnt,
                "film_count": len(films_by_tag.get(t, set())),
            }
            for t, cnt in sorted(counts.items(), key=lambda x: (-x[1], x[0]))[: max(1, min(200, int(limit or 80)))]
        ]
        return {"ok": True, "items": items, "total": len(items)}

    def list_plot_tag_scenes(
        self,
        tag: str,
        *,
        limit: int = 40,
        sign_fn: Any = None,
    ) -> dict[str, Any]:
        """Return second-level jumpable scenes across films matching a plot tag (P0-9)."""
        want = (tag or "").strip().lower()
        if not want:
            return {"ok": True, "tag": tag, "items": [], "total": 0}
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT canonical_key, chapters_json, updated_at FROM media_chapters "
                "WHERE status = 'ok' ORDER BY updated_at DESC"
            ).fetchall()
            mpt_by_ck: dict[str, set[str]] = {}
            for mr in uconn.execute("SELECT canonical_key, tag_name FROM media_plot_tags").fetchall():
                mpt_by_ck.setdefault(str(mr["canonical_key"]), set()).add(str(mr["tag_name"]).lower())
        matched_raw: list[tuple[str, dict[str, Any]]] = []
        cks: set[str] = set()
        for r in rows:
            ck = str(r["canonical_key"])
            film_tags = mpt_by_ck.get(ck, set())
            chapters = json.loads(r["chapters_json"] or "[]")
            for ch in chapters:
                ch_tags = {str(t).lower() for t in (ch.get("tags") or [])}
                hay = f"{ch.get('title','')} {ch.get('summary','')} {ch.get('quote_text','')}".lower()
                if want in ch_tags or want in film_tags or want in hay:
                    matched_raw.append((ck, ch))
                    cks.add(ck)
                    if len(matched_raw) >= max(1, min(100, int(limit or 40))):
                        break
            if len(matched_raw) >= max(1, min(100, int(limit or 40))):
                break
        meta_map: dict[str, dict[str, Any]] = {}
        if cks:
            with self.db.catalog_db() as cconn:
                ph = ",".join("?" * len(cks))
                for cr in cconn.execute(
                    f"SELECT id, canonical_key, number, title, actors_json, poster_path FROM catalog_items WHERE canonical_key IN ({ph})",
                    tuple(cks),
                ).fetchall():
                    meta_map[str(cr["canonical_key"])] = dict(cr)
        scenes = []
        for ck, ch in matched_raw:
            m = meta_map.get(ck) or {}
            iid = int(m.get("id") or 0)
            s_ms = int(ch.get("quote_ms") or ch.get("start_ms") or 0)
            e_ms = int(ch.get("end_ms") or (s_ms + 30000))
            thumb = sign_fn(iid).get("thumb_md", "") if (callable(sign_fn) and iid and m.get("poster_path")) else ""
            scenes.append({
                "id": iid,
                "canonical_key": ck,
                "number": str(m.get("number") or ck),
                "title": str(m.get("title") or ""),
                "actors": json.loads(m.get("actors_json") or "[]")[:3],
                "chapter_title": str(ch.get("title") or ""),
                "kind": str(ch.get("kind") or "plot"),
                "quote_text": str(ch.get("quote_text") or ch.get("summary") or ""),
                "start_ms": s_ms,
                "end_ms": e_ms,
                "start_sec": int(round(s_ms / 1000.0)),
                "thumb": thumb,
            })
        return {"ok": True, "tag": tag, "items": scenes, "total": len(scenes)}

    def list_chapter_items(self, **kwargs: Any) -> dict[str, Any]:
        return self.list_analyzed_films(**kwargs)

    def list_analyzed_films(
        self, *, limit: int = 30, offset: int = 0, sign_fn: Any = None, content_type: str = "",
        q: str = "", story_only: bool = False,
        allowed_library_keys: set[str] | None = None, hidden_ids: set[int] | None = None,
    ) -> dict[str, Any]:
        """Count visible films before category filtering. Hydrate only the requested page."""
        lim = max(1, min(100, int(limit or 30)))
        off = max(0, int(offset or 0))
        selected = content_type_filter(content_type)
        needle = q.strip().casefold()
        with self.db.catalog_db() as cconn:
            categories = dict(visible_categories(cconn, allowed_library_keys, hidden_ids))
            matching_keys = {
                ck for ck, number, title in cconn.execute("SELECT canonical_key, number, title FROM catalog_items")
                if ck in categories and (needle in (number or "").casefold() or needle in (title or "").casefold())
            } if needle else set()
        counts: dict[str, int] = {}
        total = 0
        rows = []
        story_cks = set()
        mpt_by_ck: dict[str, list[str]] = {}
        with self.db.user_db() as uconn:
            seen = set()
            ids = []
            sql = "SELECT id, canonical_key, " + ("summary" if needle else "NULL") + " FROM media_chapters WHERE status='ok'"
            if story_only:
                sql += " AND canonical_key IN (SELECT canonical_key FROM story_scripts)"
            for rid, ck, summary in uconn.execute(sql + " ORDER BY updated_at DESC, id DESC"):
                if ck in seen or ck not in categories:
                    continue
                seen.add(ck)
                if needle and ck not in matching_keys and needle not in ck.casefold() and needle not in (summary or "").casefold():
                    continue
                ct = categories.get(ck, "")
                if ct:
                    counts[ct] = counts.get(ct, 0) + 1
                if selected and ct not in selected:
                    continue
                if off <= total < off + lim:
                    ids.append(rid)
                total += 1
            if counts.get("cn"):
                counts["cn"] += counts.get("cn_studio", 0)
            if ids:
                ph = ",".join("?" * len(ids))
                rows = uconn.execute(
                    f"SELECT canonical_key, chapters_json, summary, updated_at FROM media_chapters WHERE id IN ({ph}) "
                    "ORDER BY updated_at DESC, id DESC", ids,
                ).fetchall()
                keys = [r["canonical_key"] for r in rows]
                story_cks = {r[0] for r in uconn.execute(
                    f"SELECT canonical_key FROM story_scripts WHERE canonical_key IN ({ph})", keys
                )}
                for ck, name in uconn.execute(
                    f"SELECT canonical_key, tag_name FROM media_plot_tags WHERE canonical_key IN ({ph}) AND tag_name!=''", keys
                ):
                    mpt_by_ck.setdefault(ck, []).append(name)
        cks = [str(r["canonical_key"]) for r in rows]
        meta_map: dict[str, dict[str, Any]] = {}
        if cks:
            with self.db.catalog_db() as cconn:
                ph = ",".join("?" * len(cks))
                for cr in cconn.execute(
                    f"SELECT id, canonical_key, number, title, actors_json, poster_path FROM catalog_items WHERE canonical_key IN ({ph})",
                    tuple(cks),
                ).fetchall():
                    meta_map[str(cr["canonical_key"])] = dict(cr)
        items = []
        for r in rows:
            ck = str(r["canonical_key"])
            m = meta_map.get(ck) or {}
            iid = int(m.get("id") or 0)
            chapters = json.loads(r["chapters_json"] or "[]")
            items.append({
                "id": iid,
                "canonical_key": ck,
                "content_type": categories.get(ck, ""),
                "number": str(m.get("number") or ck),
                "title": str(m.get("title") or ""),
                "actors": json.loads(m.get("actors_json") or "[]")[:3],
                "chapter_count": len(chapters),
                "summary": r["summary"] or "",
                "plot_tags": mpt_by_ck.get(ck, []),
                "has_story": ck in story_cks,
                "poster": sign_fn(iid).get("thumb_md", "") if (callable(sign_fn) and iid and m.get("poster_path")) else "",
                "updated_at": str(r["updated_at"]),
            })
        return {"ok": True, "items": items, "total": total, "type_counts": counts, "limit": lim, "offset": off}

    def start_chapters_backfill(self, *, limit: int = 20, force: bool = False) -> dict[str, Any]:
        """Background batch chapter analysis with cancel switch & live progress (P0-9)."""
        if getattr(self, "_chap_bf_running", False):
            return {"ok": True, "already_running": True, **self.get_chapters_backfill_status()}
        self._chap_bf_stop = threading.Event()
        self._chap_bf_running = True
        self._chap_bf_state: dict[str, Any] = {"running": True, "total": 0, "done": 0, "ok_count": 0, "skipped": 0, "errors": 0, "last_error": ""}
        lim = max(1, min(200, int(limit or 20)))

        with self.db.user_db() as uconn:
            done_cks = set() if force else {str(r[0]) for r in uconn.execute("SELECT canonical_key FROM media_chapters WHERE status = 'ok'")}
        with self.db.catalog_db() as cconn:
            all_cks = [
                ck for ck, ct in cconn.execute("SELECT canonical_key, content_type FROM catalog_items ORDER BY id DESC")
                if is_auto_plot_split_eligible(ct)
            ]
        targets = [ck for ck in all_cks if ck not in done_cks][:lim]
        self._chap_bf_state["total"] = len(targets)

        def _run() -> None:
            try:
                for ck in targets:
                    if self._chap_bf_stop.is_set():
                        break
                    try:
                        res = self.analyze_chapters(ck, force=force)
                        if res.get("ok") and res.get("status") == "ok":
                            self._chap_bf_state["ok_count"] += 1
                        else:
                            self._chap_bf_state["skipped"] += 1
                    except Exception as exc:
                        self._chap_bf_state["errors"] += 1
                        self._chap_bf_state["last_error"] = str(exc)
                    self._chap_bf_state["done"] += 1
            finally:
                self._chap_bf_running = False
                self._chap_bf_state["running"] = False

        threading.Thread(target=_run, name="avera-chapters-backfill", daemon=True).start()
        return {"ok": True, **self.get_chapters_backfill_status()}

    def stop_chapters_backfill(self) -> dict[str, Any]:
        ev = getattr(self, "_chap_bf_stop", None)
        if ev is not None:
            ev.set()
        return {"ok": True, "stop_requested": True, **self.get_chapters_backfill_status()}

    def get_chapters_backfill_status(self) -> dict[str, Any]:
        st = getattr(self, "_chap_bf_state", None) or {
            "running": False, "total": 0, "done": 0, "ok_count": 0, "skipped": 0, "errors": 0, "last_error": ""
        }
        return {"ok": True, **st}
