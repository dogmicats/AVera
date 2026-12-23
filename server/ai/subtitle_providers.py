"""Pluggable Online Subtitle Providers & Exact Scoring Engine (M3.5b).

Pre-installed & enabled by default:
  - `xunlei`: Xunlei Oracle subtitle API (`api-shoulei-ssl.xunlei.com`)
  - `javzimu`: Javzimu API (`javzimu.com`) with shared cookie-jar captcha challenge/verify flow
  - `avsubtitles`: AVSubtitles movie pages, language-specific tracks and timed download forms

Inherits exact metadata confidence (0..82) + 10-segment timeline content scoring (0..100),
HMAC-signed candidate refs, and WebVTT conversion from legacy `extensions/public/subtitles/server_ext.py`.
"""

from __future__ import annotations

import base64
import difflib
import html
import hashlib
import hmac
import json
import os
import re
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

import httpx

from server.plugins.site_adapters import sites
from server.ai import subtitle_evidence as language

from server.config import ProxyRouter
from server.db.canonical import code_matches_text
from server.db.connection import utc_now_iso

META_ONLY_REASON = "未下载校验正文（仅标题初筛，上限 82 分）"
MAX_SUB_BYTES = 2 * 1024 * 1024
SEARCH_TIMEOUT = 8.0
FETCH_TIMEOUT = 12.0
_SCORE_REF_KEY = os.urandom(32)

_CN_TAGS = ("chs", "sc", "cn", "zh", "cht", "tc", "chi", "简", "繁", "中")
_FOREIGN_TAGS = ("eng", "en", "jpn", "jp", "ja", "kor", "ko")
_HAN_RE = re.compile(r"[\u4e00-\u9fff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_ASCII_ALPHA_RE = re.compile(r"[A-Za-z]")

_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}


def _norm_alnum(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def lang_rank(lang: str) -> int:
    lo = (lang or "").lower()
    if any(k in lo for k in ("简体", "简中", "zh-cn", "chs")):
        return 0
    if any(k in lo for k in ("双语", "chs&eng")):
        return 1
    if any(k in lo for k in ("繁體", "繁体", "zh-tw", "cht")):
        return 2
    if any(k in lo for k in ("日", "jpn", "ja", "jp")):
        return 3
    if any(k in lo for k in ("英文", "eng", "en")):
        return 4
    return 9


def lang_tag_of(lang: str, name: str = "") -> str:
    explicit = (lang or "").strip().casefold()
    known = {"en": "eng", "eng": "eng", "english": "eng", "英语": "eng", "英文": "eng",
             "ja": "jpn", "jp": "jpn", "jpn": "jpn", "japanese": "jpn", "日语": "jpn", "日文": "jpn",
             "zh": "chs", "zh-hans": "chs", "zh-hant": "cht", "chinese": "chs"}
    if explicit in known:
        return known[explicit]
    blob = f"{lang} {name}".lower()
    if any(k in blob for k in ("双语", "chs&eng")):
        return "chs&eng"
    if any(k in blob for k in ("繁體", "繁体", "zh-tw", "cht")):
        return "cht"
    if any(k in blob for k in ("简体", "简中", "zh-cn", "chs", "中字", "中文")):
        return "chs"
    if any(k in blob for k in ("英", "eng", ".en.")):
        return "eng"
    if any(k in blob for k in ("日", "jpn", ".jp.", ".ja.")):
        return "jpn"
    return "und"


def sign_candidate_ref(provider: str, ref_obj: dict[str, Any]) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(ref_obj, separators=(",", ":")).encode("utf-8")).decode("ascii")
    sig = hmac.new(_SCORE_REF_KEY, f"{provider}\0{payload}".encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def decode_candidate_ref(provider: str, token: str, *, require_sig: bool = False) -> dict[str, Any]:
    raw = (token or "").strip()
    if "." in raw:
        payload, sig = raw.rsplit(".", 1)
    else:
        payload, sig = raw, ""
    if require_sig:
        expected = hmac.new(_SCORE_REF_KEY, f"{provider}\0{payload}".encode("utf-8"), hashlib.sha256).hexdigest()
        if not sig or not hmac.compare_digest(sig, expected):
            raise ValueError("无效的字幕候选签名")
    pad = "=" * ((4 - len(payload) % 4) % 4)
    data = json.loads(base64.urlsafe_b64decode(payload + pad).decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("字幕候选载荷格式错误")
    return data


def match_confidence(number: str, title: str, cand: dict[str, Any]) -> tuple[int, list[str]]:
    """Inherited legacy metadata confidence score (0..82) with explicit human-readable reasons."""
    score = 0
    reasons: list[str] = []
    num = _norm_alnum(number)
    cname = str(cand.get("name") or "")
    cnorm = _norm_alnum(cname)
    tnorm = _norm_alnum(title)

    if (num and num in cnorm) or code_matches_text(number, cname):
        score += 60
        reasons.append(f"番号匹配 {number}")
    elif len(num) >= 6 and tnorm and num[:5] in cnorm:
        score += 40
        reasons.append("番号前缀近似")

    lblob = f"{cand.get('lang', '')} {cname}".lower()
    if any(t in lblob for t in _CN_TAGS):
        score += 30
        reasons.append("中文字幕")
    elif any(t in lblob for t in _FOREIGN_TAGS):
        score += 8
        reasons.append("外语字幕")
    else:
        reasons.append("语言未标注")

    if tnorm and cnorm:
        ratio = difflib.SequenceMatcher(None, tnorm[:80], cnorm[:80]).ratio()
        if ratio >= 0.5:
            score += 10
            reasons.append(f"文件名相似 {int(ratio * 100)}%")
    return min(82, score), reasons


def _cn_ratio(s: str) -> float:
    han = len(_HAN_RE.findall(s))
    kana = len(_KANA_RE.findall(s))
    asc = len(_ASCII_ALPHA_RE.findall(s))
    denom = han + kana + asc
    return (han / float(denom)) if denom > 0 else 0.0


def _jp_ratio(s: str) -> float:
    """Effective Japanese character coverage (kana + kanji) so quality JP subtitles aren't penalized."""
    han = len(_HAN_RE.findall(s))
    kana = len(_KANA_RE.findall(s))
    asc = len(_ASCII_ALPHA_RE.findall(s))
    denom = han + kana + asc
    if denom <= 0:
        return 0.0
    return (han + kana) / float(denom)


def content_score(
    cues: list[Any],
    decode_quality: float,
    *,
    film_sec: float = 0.0,
    site_duration: float = 0.0,
    lang_tag: str = "",
    evidence: dict | None = None,
) -> dict[str, Any]:
    """Inherited legacy full content score (0..100):
      - 10-segment coverage: max 40 (+6 / -8 site_duration cross-check)
      - Target language dialogue evidence: max 25
      - Cue density per min: max 20
      - Decode health: max 15
    """
    score = 0
    reasons: list[str] = []
    n_cues = len(cues)
    evidence = evidence or language.facts(cues)

    # 1. 10-segment coverage & consecutive empty run detection (1:1 legacy parity)
    seg_hits = 0
    seg_empty_run = 0
    if film_sec > 0 and n_cues > 0:
        buckets = [False] * 10
        for c in cues:
            s_sec = max(0.0, c.start_ms / 1000.0)
            e_sec = max(s_sec, c.end_ms / 1000.0)
            if s_sec >= film_sec or e_sec <= s_sec:
                continue
            b0 = max(0, min(9, int(s_sec / film_sec * 10)))
            b1 = max(0, min(9, int(e_sec / film_sec * 10)))
            for bi in range(b0, b1 + 1):
                buckets[bi] = True
        seg_hits = sum(1 for x in buckets if x)
        run = best_run = 0
        for x in buckets:
            run = 0 if x else run + 1
            best_run = max(best_run, run)
        seg_empty_run = best_run
        seg_ratio = seg_hits / 10.0
        if seg_ratio >= 0.8:
            score += 40
            reasons.append(f"{seg_hits}/10 段有字幕，未逐句核对同步")
        elif seg_ratio >= 0.6:
            score += 32
            reasons.append(f"覆盖较广（{seg_hits}/10 时间段）")
        elif seg_ratio >= 0.4:
            score += 22
            reasons.append(f"覆盖约半片（{seg_hits}/10 时间段）")
        elif seg_ratio >= 0.2:
            score += 10
            reasons.append(f"覆盖偏少（{seg_hits}/10 时间段）")
        else:
            score -= 3
            reasons.append("字幕只集中在少数片段")
        if site_duration > 0:
            diff = abs(site_duration - film_sec) / film_sec
            if diff <= 0.05:
                score += 6
                reasons.append("站点片长与本地一致")
            elif diff > 0.25:
                score -= 8
                reasons.append("站点片长与本地不符")
    elif n_cues > 0:
        score += 20
        reasons.append("片长未知，无法判断全片覆盖和同步")
    else:
        score -= 10
        reasons.append("解析不出字幕条目")

    # 2. Score the actual dialogue, keeping the old response key for existing clients.
    ratios = evidence.get("ratios", {})
    cue_cn = ratios.get("zh", 0)
    if lang_tag == "eng":
        ratio = ratios.get("en", 0) if evidence.get("language") == "en" else 0
        score += 25 if ratio >= .8 else 20 if ratio >= .6 else 12 if ratio >= .4 else 0
        reasons.append(f"英文对白约 {ratio:.0%}" if ratio else "没有足够的英文对白证据")
    elif lang_tag == "jpn":
        cue_lang = ratios.get("ja", 0)
        if cue_lang >= 0.80:
            score += 25
            reasons.append(f"日文原轴候选，含假名 {int(cue_lang * 100)}%，制作者和同步情况待核对")
        elif cue_lang >= 0.60:
            score += 20
            reasons.append(f"日文对白为主（{int(cue_lang * 100)}%）")
        elif cue_lang >= 0.40:
            score += 12
            reasons.append(f"部分日文对白（{int(cue_lang * 100)}%）")
        elif cue_lang >= 0.15:
            score += 6
            reasons.append(f"少量日文对白（{int(cue_lang * 100)}%）")
        else:
            reasons.append("绝大多数条目非日文")
    else:
        if cue_cn >= 0.80:
            score += 25
            reasons.append(f"几乎每条都是中文（{int(cue_cn * 100)}% 条含中文）")
        elif cue_cn >= 0.60:
            score += 20
            reasons.append(f"中文为主（{int(cue_cn * 100)}% 条含中文）")
        elif cue_cn >= 0.40:
            score += 12
            reasons.append(f"约四成条目含中文（{int(cue_cn * 100)}%）")
        elif cue_cn >= 0.15:
            score += 6
            reasons.append(f"少量中文条目（{int(cue_cn * 100)}%）")
        else:
            reasons.append("绝大多数条目无中文")

    # 3. Cue density
    count = int(evidence["dialogue"])
    if count > 0:
        per_min = count / max(1.0, film_sec / 60.0)
        if film_sec <= 0:
            score += 12
            reasons.append(f"{count} 条有效对白，未按每分钟密度计分")
        elif per_min >= 2.0:
            score += 20
            reasons.append(f"字幕条目充足（{n_cues} 条）")
        elif per_min >= 0.5:
            score += 16
            reasons.append(f"条目偏少（{n_cues} 条）")
        else:
            score += 12
            reasons.append(f"条目稀少（{n_cues} 条）")
    else:
        score -= 10

    if evidence.get("longest_gap", 0) >= 180:
        reasons.append(f"字幕中间最长约 {round(evidence['longest_gap'] / 60)} 分钟留空，请比对片源")
    if film_sec > 0 and evidence.get("last", 0) > film_sec * 1.06 + 10:
        reasons.append("字幕时间超出影片时长，可能属于其他剪辑")
        score = min(score, 25)
    # 4. Decode health
    if decode_quality >= 0.5:
        score += 15
        reasons.append("解码正常")
    elif decode_quality >= 0.0:
        score += 10
    elif decode_quality >= -0.3:
        score += 4
        reasons.append("解码质量偏低")
    else:
        score -= 10
        reasons.append("疑似乱码")

    # 5. Severe gap cap (legacy parity: >= 3 consecutive empty segments = 30% missing)
    if film_sec > 0 and seg_empty_run >= 3:
        if score > 45:
            score = 45
        reasons.append(f"连续 {seg_empty_run} 个时间段无字幕，请核对是否缺漏")

    clamped = max(0, min(100, score))
    return {
        "content": clamped,
        "cues": n_cues,
        "seg_hits": seg_hits,
        "seg_empty_run": seg_empty_run,
        "cn_cue_ratio": round(cue_cn, 3),
        "language_ratio": ratios.get(language.family(lang_tag), 0),
        "reasons": reasons,
    }


def _parse_site_duration(item: dict[str, Any]) -> float:
    for k in ("duration", "movie_duration", "video_duration", "length", "runtime", "seconds", "duration_sec"):
        val = item.get(k)
        if val is None or val == "":
            continue
        if isinstance(val, (int, float)):
            fv = float(val)
            if 60 <= fv <= 21600:
                return fv
            if 1 <= fv <= 300:
                return fv * 60.0
        s = str(val).strip()
        m = re.match(r"^(\d+):(\d{2}):(\d{2})$", s)
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        m2 = re.match(r"^(\d{1,3}):(\d{2})$", s)
        if m2:
            return int(m2.group(1)) * 60 + int(m2.group(2))
        if s.isdigit() and 60 <= int(s) <= 21600:
            return float(int(s))
    return 0.0


def cues_to_vtt(cues: list[Any]) -> str:
    """Format parsed SubtitleCues into strict WebVTT (with blank lines between every cue per §5.3!)."""
    def _fmt(ms: int) -> str:
        ms = max(0, int(ms))
        h = ms // 3_600_000
        rem = ms % 3_600_000
        m = rem // 60_000
        rem %= 60_000
        s = rem // 1000
        f = rem % 1000
        return f"{h:02d}:{m:02d}:{s:02d}.{f:03d}"

    lines = ["WEBVTT", ""]
    for c in cues:
        lines.append(f"{_fmt(c.start_ms)} --> {_fmt(c.end_ms)}")
        lines.append(str(c.text))
        lines.append("")
    return "\n".join(lines)


@dataclass
class SubtitleCandidate:
    provider: str
    name: str
    lang: str
    ext: str
    note: str = ""
    site_duration: float = 0.0
    ref_payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self, number: str = "", title: str = "") -> dict[str, Any]:
        d = {
            "provider": self.provider,
            "name": self.name,
            "lang": self.lang or "未知",
            "ext": self.ext or "srt",
            "note": self.note,
            "rank": lang_rank(self.lang),
            "ref": sign_candidate_ref(self.provider, self.ref_payload),
            "site_duration": self.site_duration,
            "lang_tag": lang_tag_of(self.lang, self.name),
        }
        meta_sc, reasons = match_confidence(number, title, d)
        d["score"] = meta_sc
        d["meta"] = meta_sc
        d["score_kind"] = "meta"
        d["match_confidence"] = meta_sc
        d["reasons"] = reasons + [META_ONLY_REASON]
        return d


class SubtitleProvider(ABC):
    """Pluggable online subtitle provider base class (M3.5b)."""

    provider_id: str = ""
    display_name: str = ""
    note: str = ""
    enabled_by_default: bool = True
    daily_quota: bool = False

    def __init__(
        self,
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.proxy_router = proxy_router
        self._transport = transport
        self._cookies = httpx.Cookies()

    def _client(self, url: str, timeout: float = SEARCH_TIMEOUT) -> httpx.Client:
        kw: dict[str, Any] = {
            "timeout": timeout,
            "follow_redirects": True,
            "headers": dict(_BROWSER_HEADERS),
            "cookies": self._cookies,
        }
        if self._transport is not None:
            kw["transport"] = self._transport
        elif self.proxy_router is not None:
            _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
            kw["trust_env"] = False
            if px:
                kw["proxy"] = px
        return httpx.Client(**sites(self.proxy_router).client_options(self.provider_id, url, kw))

    @abstractmethod
    def search(self, query: str) -> list[SubtitleCandidate]:
        ...

    @abstractmethod
    def download(self, ref_payload: dict[str, Any]) -> bytes:
        ...


class XunleiSubtitleProvider(SubtitleProvider):
    """Built-in default-enabled Xunlei Oracle subtitle provider."""

    provider_id = "xunlei"
    display_name = "迅雷字幕（内置）"
    note = "免验证码、响应快，覆盖大量常见番号中文字幕"
    enabled_by_default = True

    def search(self, query: str) -> list[SubtitleCandidate]:
        query = query.strip()
        if not query:
            return []
        compact = re.sub(r"[-\s]+", "", query)
        variants = [query]
        if compact and compact != query:
            variants.append(compact)
        fc2 = re.fullmatch(r"FC2PPV(\d+)", compact, re.I)
        if fc2:
            variants.extend([f"FC2-{fc2[1]}", fc2[1]])
        lower = query.lower()
        if lower not in variants:
            variants.append(lower)

        view = sites(self.proxy_router)
        url = view.url("xunlei", "https://api-shoulei-ssl.xunlei.com/oracle/subtitle")
        seen: set[str] = set()
        out: list[SubtitleCandidate] = []
        with self._client(url, timeout=SEARCH_TIMEOUT) as client:
            for index, variant in enumerate(variants):
                if index and variant == lower and out:
                    break
                try:
                    resp = client.get(url, params={"name": variant}, headers={"Referer": sites(self.proxy_router).origin("xunlei") + "/"})
                    resp.raise_for_status()
                    data = resp.json()
                except (httpx.HTTPError, ValueError):
                    if out:
                        break
                    raise
                for it in data.get("data") or []:
                    link = str(it.get("url") or "").strip()
                    if not link.startswith("http") or link in seen:
                        continue
                    ext = str(it.get("ext") or "").lower().lstrip(".")
                    if ext not in ("srt", "ass", "ssa", "vtt"):
                        ext = link.split("?", 1)[0].rsplit(".", 1)[-1].lower()
                    if ext not in ("srt", "ass", "ssa", "vtt"):
                        continue
                    seen.add(link)
                    langs = it.get("languages") or []
                    lang = "/".join(str(x) for x in langs if x) if isinstance(langs, list) else str(langs or "")
                    out.append(SubtitleCandidate(
                        provider=self.provider_id,
                        name=str(it.get("simple_name") or it.get("name") or query),
                        lang=lang or "未知",
                        ext=ext,
                        note=str(it.get("extra_name") or ""),
                        ref_payload={"url": link},
                    ))
                    if len(out) >= 24:
                        return out
                if len(out) >= (3 if index == 0 else 5):
                    break
        return out

    def download(self, ref_payload: dict[str, Any]) -> bytes:
        link = str(ref_payload.get("url") or "")
        if not link.startswith("http"):
            raise ValueError("缺少有效字幕下载链接")
        with self._client(link, timeout=FETCH_TIMEOUT) as client:
            resp = client.get(link, headers={"Referer": sites(self.proxy_router).origin("xunlei") + "/"})
            resp.raise_for_status()
            if len(resp.content) > MAX_SUB_BYTES:
                raise ValueError("字幕文件超过 2 MiB 上限")
            return resp.content


class JavzimuSubtitleProvider(SubtitleProvider):
    """Built-in default-enabled Javzimu subtitle provider with shared cookie-jar captcha flow."""

    provider_id = "javzimu"
    display_name = "Javzimu 专库（内置）"
    note = "专精番号中文字幕与时间轴校对，支持内置验证码续期"
    enabled_by_default = True

    def __init__(
        self,
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(proxy_router=proxy_router, transport=transport)
        self.state: dict[str, Any] = {
            "verified": False,
            "remaining": 0,
            "verified_at": "",
            "last_error": "",
        }
        self._last_captcha_id: str = ""

    def status(self) -> dict[str, Any]:
        need = (not self.state["verified"]) or int(self.state["remaining"] or 0) <= 0
        return {
            **self.state,
            "need_captcha": need,
            "hint": "请在字幕工作台完成一次图形验证码即可续期检索配额。" if need else "验证码会话有效，可直接搜索与下载。",
        }

    def fetch_captcha(self) -> dict[str, Any]:
        url = "https://javzimu.com/api/captcha/challenge"
        with self._client(url, timeout=SEARCH_TIMEOUT) as client:
            resp = client.get(url, headers={"Referer": "https://javzimu.com/"})
            resp.raise_for_status()
            data = resp.json()
        cid = str(data.get("captchaId") or "")
        self._last_captcha_id = cid
        return {"captchaId": cid, "image": str(data.get("image") or "")}

    def verify_captcha(self, captcha_id: str, answer: str) -> dict[str, Any]:
        cid = (captcha_id or self._last_captcha_id or "").strip()
        ans = (answer or "").strip()
        if not cid or not ans:
            raise ValueError("验证码编号或输入内容不能为空，请重新获取验证码后再提交")
        url = "https://javzimu.com/api/captcha/verify"
        with self._client(url, timeout=SEARCH_TIMEOUT) as client:
            resp = client.post(
                url,
                json={"captchaId": cid, "answer": ans},
                headers={"Referer": "https://javzimu.com/", "Origin": "https://javzimu.com"},
            )
            resp.raise_for_status()
            data = resp.json()
        ok = bool(data.get("success") or data.get("ok"))
        rem = int(data.get("remaining") or (20 if ok else 0))
        if ok:
            self.state.update({"verified": True, "remaining": rem, "verified_at": utc_now_iso(), "last_error": ""})
        else:
            self.state.update({"verified": False, "remaining": 0, "last_error": "验证码校验未通过"})
        return {"ok": ok, "remaining": rem}

    def submit_captcha(self, code: str, captcha_id: str = "") -> dict[str, Any]:
        return self.verify_captcha(captcha_id or self._last_captcha_id, code)

    def search(self, query: str) -> list[SubtitleCandidate]:
        url = f"https://javzimu.com/api/search?name={quote(query)}"
        with self._client(url, timeout=SEARCH_TIMEOUT) as client:
            resp = client.get(url, headers={"Referer": "https://javzimu.com/", "Origin": "https://javzimu.com"})
            if resp.status_code >= 400:
                body = resp.text[:400]
                if "captcha_required" in body or "verification required" in body.lower():
                    self.state.update({"verified": False, "remaining": 0, "last_error": "站点启用了搜索验证码"})
                    raise RuntimeError("captcha_required: 站点启用了搜索验证码，请在字幕管理页验证一次")
                if resp.status_code == 429:
                    raise RuntimeError("javzimu 限流（429），稍后再试")
                raise RuntimeError(f"javzimu 拒绝访问（{resp.status_code}）")
            data = resp.json()

        out: list[SubtitleCandidate] = []
        for it in (data.get("data") or [])[:24]:
            cid = str(it.get("cid") or "").strip()
            if not cid:
                continue
            name = str(it.get("name") or query)
            ext = str(it.get("ext") or "srt").lower().lstrip(".")
            lang = str(it.get("language") or it.get("lang") or "简体")
            ts = str(it.get("_ts") or "")
            sig = str(it.get("_sig") or "")
            dl_url = f"https://javzimu.com/api/download?cid={quote(cid)}&ext={quote(ext)}&name={quote(name)}"
            if ts and sig:
                dl_url += f"&_ts={quote(ts)}&_sig={quote(sig)}"
            out.append(
                SubtitleCandidate(
                    provider=self.provider_id,
                    name=name,
                    lang=lang,
                    ext=ext,
                    site_duration=_parse_site_duration(it),
                    ref_payload={"url": dl_url, "ts": ts, "sig": sig},
                )
            )
        return out

    def download(self, ref_payload: dict[str, Any]) -> bytes:
        link = str(ref_payload.get("url") or "")
        if not link.startswith("http"):
            raise ValueError("缺少有效 javzimu 字幕下载链接")
        with self._client(link, timeout=FETCH_TIMEOUT) as client:
            resp = client.get(link, headers={"Referer": "https://javzimu.com/", "Origin": "https://javzimu.com"})
            resp.raise_for_status()
            if len(resp.content) > MAX_SUB_BYTES:
                raise ValueError("字幕文件超过 2 MiB 上限")
            return resp.content


class AvsubtitlesSubtitleProvider(SubtitleProvider):
    """Language-specific, signed tracks. Follow the public site form in a single session."""

    provider_id = "avsubtitles"
    display_name = "AVSubtitles"
    note = "按影片编号查找中文、日语及英语字幕。同一种语言可有多个版本。"
    enabled_by_default = True
    BASE_URL = "https://avsubtitles.com"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._slot = threading.BoundedSemaphore(1)
        self._limited_until = 0.0
        self._daily = False
        self._limit_store = None

    def bind_limits(self, db):
        # A single non-secret timestamp per origin, shared by manual and background work.
        self._limit_store = db
        with db.user_db() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key='avsubtitles_pause_v1'"
            ).fetchone()
        if row is not None:
            try:
                record = json.loads(row[0])
                if (type(record.get("until")) is int and record["until"] > time.time()
                        and type(record.get("daily")) is bool):
                    self._daily = record["daily"]
                    self._limited_until = time.monotonic() + record["until"] - time.time()
            except (ValueError, TypeError, AttributeError, OverflowError):
                return

    def _pause(self, exc):
        import math
        import sqlite3
        delay = getattr(exc, "retry_after", 90)
        self._daily = bool(getattr(exc, "daily", False))
        self._limited_until = time.monotonic() + delay
        if self._limit_store is not None:
            record = json.dumps(dict(until=math.ceil(time.time() + delay), daily=self._daily))
            try:
                with self._limit_store.user_db() as conn:
                    conn.execute(
                        "INSERT INTO app_settings(key,value_json,updated_at) "
                        "VALUES('avsubtitles_pause_v1',?,strftime('%Y-%m-%dT%H:%M:%SZ','now')) "
                        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, "
                        "updated_at=excluded.updated_at WHERE json_extract(value_json,'$.until') IS NULL "
                        "OR json_extract(value_json,'$.until') < json_extract(excluded.value_json,'$.until')",
                        (record,))
            except sqlite3.Error:
                # Keep the original response and in-memory wait even if the database is busy.
                pass

    def cooldown_seconds(self) -> int:
        import math
        return max(0, math.ceil(self._limited_until - time.monotonic()))

    def _call(self, fn, *args):
        from server.ai.avsubtitles_site import SiteIssue, _limited
        if not self._slot.acquire(timeout=0.5):
            raise SiteIssue("busy", "这个来源正在处理另一份字幕，请稍后单独重试。")
        try:
            left = self.cooldown_seconds()
            if left > 0:
                raise _limited(daily=self._daily, delay=left)
            try:
                return fn(self, *args)
            except SiteIssue as exc:
                if exc.state == "limited":
                    self._pause(exc)
                raise
        finally:
            self._slot.release()

    def _client(self, url: str, timeout: float = SEARCH_TIMEOUT) -> httpx.Client:
        kw: dict[str, Any] = {
            "timeout": timeout,
            "follow_redirects": True,
            "headers": dict(_BROWSER_HEADERS),
            "cookies": self._cookies,
        }
        if self._transport is not None:
            kw["transport"] = self._transport
        elif self.proxy_router is not None:
            _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
            kw["trust_env"] = False
            if px:
                kw["proxy"] = px
        return httpx.Client(**sites(self.proxy_router).client_options(self.provider_id, url, kw))

    @classmethod
    def _extract_links_from_html(cls, html_text: str, query: str, *, base: str = "") -> list[SubtitleCandidate]:
        base = base or cls.BASE_URL
        out: list[SubtitleCandidate] = []
        seen: set[str] = set()
        # Match direct .srt/.vtt/.ass download hrefs or /download/... endpoints
        for m in re.finditer(
            r'href=["\']([^"\']+(?:\.(?:srt|vtt|ass)|/download[^"\']*))["\']',
            html_text or "",
            re.I,
        ):
            href = m.group(1).strip()
            if not href or href.startswith("javascript:"):
                continue
            if href.startswith("//"):
                full = "https:" + href
            elif href.startswith("/"):
                full = base + href
            elif href.startswith("http"):
                full = href
            else:
                full = base + "/" + href.lstrip("/")
            if full in seen:
                continue
            seen.add(full)
            ext = "srt"
            low = full.lower()
            for cand_ext in ("vtt", "ass", "ssa", "srt"):
                if f".{cand_ext}" in low:
                    ext = cand_ext
                    break
            fname = full.rsplit("/", 1)[-1].split("?", 1)[0] or f"{query}.jpn.{ext}"
            if "." not in fname:
                fname = f"{query}.jpn.{ext}"
            out.append(
                SubtitleCandidate(
                    provider=cls.provider_id,
                    name=fname,
                    lang={"jpn": "日语", "eng": "英语", "chs": "简体中文", "cht": "繁体中文"}.get(
                        lang_tag_of("", fname), "未知"),
                    ext=ext,
                    note="已配置的站点直链",
                    ref_payload={"url": full},
                )
            )
            if len(out) >= 10:
                break
        return out

    def search(self, query: str) -> list[SubtitleCandidate]:
        from server.ai.avsubtitles_site import search
        q = (query or "").strip()
        return self._call(search, q, SubtitleCandidate, SEARCH_TIMEOUT) if q else []

    def download(self, ref_payload: dict[str, Any], *, progress=None) -> bytes:
        from server.ai.avsubtitles_site import download
        return self._call(download, ref_payload, MAX_SUB_BYTES, FETCH_TIMEOUT, progress)


class SubtitleCatProvider(SubtitleProvider):
    """Resolve a signed result page to a Chinese SRT only during content verification."""

    provider_id = "subtitlecat"
    display_name = "SubtitleCat"
    enabled_by_default = False  # Opt in via title-based routes, preserve the legacy default provider list.
    note = "按片名搜索里番及欧美作品，下载时检查是否提供中文字幕"
    base = "https://www.subtitlecat.com/"
    links = re.compile(r"""href\s*=\s*["']([^"']+)["'][^>]*>(.*?)</a>""", re.I | re.S)

    def _link(self, page: str, href: str) -> str:
        view = sites(self.proxy_router)
        url = urljoin(page, html.unescape(href))
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.username is not None or not parts.path.startswith("/subs/"):
            return ""
        if "subtitlecat" in view.overrides:
            if parts.netloc in ("www.subtitlecat.com", "subtitlecat.com") and not parts.query and not parts.fragment:
                return view.url("subtitlecat", self.base.rstrip("/") + parts.path)
            if url.startswith(view.origin("subtitlecat") + "/"):
                return url
        elif parts.netloc in ("www.subtitlecat.com", "subtitlecat.com"):
            return url
        return ""

    def search(self, query: str) -> list[SubtitleCandidate]:
        url = sites(self.proxy_router).url("subtitlecat", self.base + "index.php?search=" + quote(query))
        with self._client(url) as client:
            resp = client.get(url, follow_redirects=False)
            resp.raise_for_status()
        results = {}
        for href, label in self.links.findall(resp.text):
            link = self._link(url, href)
            if link and urlsplit(link).path.lower().endswith(".html"):
                name = html.unescape(re.sub("<[^>]*>", "", label)).strip()
                results[link] = SubtitleCandidate(self.provider_id, name or query, "未知", "srt", ref_payload={"page": link})
                if len(results) >= 24:
                    break
        return list(results.values())

    def download(self, ref_payload: dict[str, Any]) -> bytes:
        page = self._link(self.base, str(ref_payload.get("page") or ""))
        if not page:
            raise ValueError("无效的 SubtitleCat 字幕页")
        with self._client(page, timeout=FETCH_TIMEOUT) as client:
            resp = client.get(page, follow_redirects=False)
            resp.raise_for_status()
            for href, _ in self.links.findall(resp.text):
                url = self._link(page, href)
                if not url or not re.search(r"[-.]zh(?:[-_](?:cn|tw|hans|hant))?\.srt$", urlsplit(url).path, re.I):
                    continue
                with client.stream("GET", url, follow_redirects=False) as sub:
                    sub.raise_for_status()
                    data = bytearray()
                    for piece in sub.iter_bytes():
                        data.extend(piece)
                        if len(data) > MAX_SUB_BYTES:
                            raise ValueError("字幕文件超过 2 MiB 上限")
                    return bytes(data)
        raise ValueError("该版本暂无中文字幕，可尝试其他版本或上传外挂字幕")



class SubtitleProviderRegistry:
    """Registry for built-in (`xunlei` + `javzimu` + `avsubtitles`) and plugin-contributed subtitle providers."""

    def __init__(
        self,
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._providers: dict[str, SubtitleProvider] = {}
        self.register(XunleiSubtitleProvider(proxy_router=proxy_router, transport=transport))
        self.register(JavzimuSubtitleProvider(proxy_router=proxy_router, transport=transport))
        self.register(AvsubtitlesSubtitleProvider(proxy_router=proxy_router, transport=transport))
        self.register(SubtitleCatProvider(proxy_router=proxy_router, transport=transport))

    def register(self, provider: SubtitleProvider) -> None:
        self._providers[provider.provider_id] = provider

    def unregister(self, provider_id: str) -> None:
        self._providers.pop(provider_id, None)

    def get(self, provider_id: str) -> SubtitleProvider | None:
        return self._providers.get(provider_id)

    def all(self) -> list[SubtitleProvider]:
        return list(self._providers.values())

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "id": p.provider_id,
                "provider_id": p.provider_id,
                "name": p.display_name,
                "label": p.display_name,
                "note": p.note,
                "enabled": True,
            }
            for p in self._providers.values() if p.enabled_by_default
        ]
