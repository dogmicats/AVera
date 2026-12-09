"""3-Tier Subtitle Cascade, Encoding Scorer, Line-Number Plot Chapters & Visual Light-Novel Story Mode.

Directly inherits legacy amane-user subtitle encoding scoring (BOM -> UTF-16 -> UTF-8 -> scored GBK/Big5/Shift-JIS)
and non-recursive `os.scandir` local discovery (safe on CD2 FUSE mounts).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from server.ai.llm_core import LLMCore, LLMFuseTrippedError
from server.db.connection import DatabaseManager, utc_now_iso
from server.media.cloud_guard import get_cloud_mount_scope

SUB_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub")
MIN_PLOT_LINES = 30
PLOT_PROMPT_VER = "avera_plot_v1"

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

    def __init__(self, db: DatabaseManager, llm: LLMCore, subtitles_dir: Path) -> None:
        self.db = db
        self.llm = llm
        self.subtitles_dir = Path(subtitles_dir)
        self.subtitles_dir.mkdir(parents=True, exist_ok=True)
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

    def save_uploaded_subtitle(
        self,
        canonical_key: str,
        filename: str,
        raw_bytes: bytes,
        *,
        analysis_only: bool = False,
        source: str = "upload",
    ) -> dict[str, Any]:
        ext = Path(filename).suffix.lower()
        if ext not in SUB_EXTS:
            raise ValueError(f"不支持的字幕格式 {ext}，仅支持 {', '.join(SUB_EXTS)}")
        if len(raw_bytes) > 4 * 1024 * 1024:
            raise ValueError("字幕文件超过 4MB 上限")
        text, encoding = decode_subtitle_bytes(raw_bytes)
        cues = parse_subtitle_cues(text)
        safe_name = f"{re.sub(r'[^A-Za-z0-9._-]+', '_', canonical_key)}{ext}"
        dst = self.subtitles_dir / safe_name
        dst.write_text(text, encoding="utf-8")
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO subtitle_owned(canonical_key, filename, source, provider, analysis_only, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (canonical_key, safe_name, source, "local", 1 if analysis_only else 0, now),
            )
        return {
            "ok": True,
            "canonical_key": canonical_key,
            "filename": safe_name,
            "encoding": encoding,
            "cue_count": len(cues),
            "analysis_only": analysis_only,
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

    def analyze_chapters(self, canonical_key: str, *, force: bool = False) -> dict[str, Any]:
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
        llm_cfg = self.llm.cfg
        parsed_data: dict[str, Any] | None = None

        if llm_cfg.base_url:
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
                    ignore_window=True,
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
        llm_cfg = self.llm.cfg

        if llm_cfg.base_url:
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
                )
                m = re.search(r"\[[\s\S]*\]", res.get("text") or "")
                if m:
                    arr = json.loads(m.group(0))
                    for idx, p in enumerate(arr[:8], 1):
                        c_idx = int(p.get("chapter_idx") or idx)
                        ref_ch = chapters[min(len(chapters) - 1, max(0, c_idx - 1))]
                        pages.append({
                            "page": idx,
                            "chapter_idx": ref_ch["idx"],
                            "narration": str(p.get("narration") or ref_ch["detail"]),
                            "quote_text": str(p.get("quote_text") or ref_ch.get("quote_text") or ""),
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
                    "page": idx,
                    "chapter_idx": ch["idx"],
                    "narration": f"【{ch['title']}】{ch['detail'] or ch_data.get('summary') or '故事在此悄然推进。'}",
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
