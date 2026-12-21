"""Offline structured Chinese studio / creator metadata from filenames and folders."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from server.media.metadata_common import (
    AD_DOMAIN, ascii_tag_matches, extract_date, is_address_token, path_context,
    without_domains, without_numbered_hosts,
)


_AD_SERIAL = re.compile(rf"{AD_DOMAIN}[\s_-]*(?:[(（]\s*(\d+)\s*[)）]|(\d+))", re.I)
_PROMO_BRACKET_RE = re.compile(
    r"[【\[][^】\]]*(?:推荐|推薦|稀缺|资源|資源|画质|畫質|增强|增強|修复|修復|超清|高清|中文字幕|无水印|無水印|原版|收藏|泄密|降噪|帧率|幀率|至尊|极品探花\s*AI|AI高清|\b\d{8}\b)[^】\]]*[】\]]",
    re.I,
)
_BAD_CREATOR_TOKENS: frozenset[str] = frozenset({
    "com", "net", "org", "cc", "tv", "xyz", "vip", "top", "club", "site", "cn", "io", "me", "co", "info", "app", "gg",
    "hd", "uhd", "4k", "2k", "ai", "mp4", "mkv", "mov", "avi", "raw", "full", "new", "hot", "sex", "xxx", "porn",
    "onlyfans", "fansly", "twitter", "telegram", "video", "videos", "collection", "part", "vol", "ep", "ova",
})
_GENERIC_TANHUA: frozenset[str] = frozenset({
    "极品探花", "高端探花", "全国探花", "午夜探花", "约炮探花", "大神探花", "精品探花", "国产探花",
    "顶级探花", "经典探花", "真实探花", "老司机探花", "酒店探花", "外围探花", "重磅探花", "最新探花",
    "高清探花", "热门探花", "精选探花", "全网探花", "独家探花",
})
_GENERIC_91: frozenset[str] = frozenset({
    "91大神", "91原创", "91制片厂", "91精品", "91国产", "91自拍", "91系列", "91合集",
    "91视频", "91资源", "91泄密", "91流出", "91精选", "91传媒",
})
_T2S_MAP = str.maketrans(
    "網推薦資源夥愛強導多個絕對妳劉玥國際極騷貨留學級視頻傳畫質滿體經典臉門絲襪壓裝攝錄選編檔專區內軟華語說話課藝術樂號碼頭髮腳褲處婦妹姐媽師醫院館店廳場園街省市縣鎮鄉村樓層室",
    "网推荐资源伙爱强导多个绝对你刘玥国际极骚货留学级视频传画质满体经典脸门丝袜压装摄录选编档专区内软华语说话课艺术乐号码头发脚裤处妇妹姐妈师医院馆店厅场园街省市县镇乡村楼层室",
)


def to_simplified_zh(text: str) -> str:
    return str(text or "").translate(_T2S_MAP)


def strip_ad_domains(text: str) -> str:
    cleaned = without_domains(text)
    if cleaned != text:
        cleaned = re.sub(r"(?:号上传)?HD增强版", " ", cleaned, flags=re.I)
        cleaned = cleaned.strip(" -_").lstrip(".")
    return cleaned


@lru_cache(maxsize=1)
def studio_prefixes() -> dict[str, str]:
    seed = Path(__file__).resolve().parents[1] / "domains" / "cn_studios_seed.json"
    return json.loads(seed.read_text(encoding="utf-8"))["studios"]


def _creator(text: str) -> tuple[str, list[str], str]:
    simp = to_simplified_zh(text)
    if re.search(r"HongKongDoll|玩偶姐姐", simp, re.I):
        return "HongKongDoll", ["玩偶姐姐"], "onlyfans"
    if re.search(r"nana[_ -]?taipei|娜娜", simp, re.I):
        return "nana_taipei", ["娜娜"], "onlyfans"
    if re.search(r"YuzuKitty|柚子猫", simp, re.I):
        return "YuzuKitty", ["柚子猫"], "onlyfans"
    if re.search(r"刘\s*玥", simp):
        return "刘玥", ["劉玥", "Liu Yue"], "onlyfans"
    if re.search(r"七天(?:极品)?探花", simp):
        return "七天探花", ["七天极品探花"], ""
    if re.search(r"小七小天探花", simp):
        return "小七小天探花", [], ""
    if re.search(r"(?:极品探花|探花郎)李寻欢", simp):
        return "探花郎李寻欢", ["李寻欢"], ""
    if re.search(r"小飞探花", simp):
        return "小飞探花", [], ""
    platform = "onlyfans" if re.search(r"onlyfans|(?<![A-Za-z])OF(?![A-Za-z])", text, re.I) else ("fansly" if "fansly" in text.lower() else "")
    m = re.search(r"(?:onlyfans|fansly)[ _-]+([A-Za-z][A-Za-z0-9_.]*?)(?:[- ](?:Collection|合集)|$)", text, re.I)
    if m and m[1].strip(".").lower() not in _BAD_CREATOR_TOKENS:
        return m[1], [], platform
    m = re.search(r"『\s*([^』]{2,18}?)\s*』", simp)
    if m:
        cand = re.sub(r"\s+", "", m[1]) if re.search(r"[\u4e00-\u9fff]", m[1]) else m[1].strip()
        if 2 <= len(cand) <= 16 and cand.lower() not in _BAD_CREATOR_TOKENS:
            return cand, [], platform
    m = re.search(r"[【\[]([A-Za-z][A-Za-z0-9_]{2,30})[】\]]([\u4e00-\u9fff]{2,8})?", text)
    if m and m[1].lower() not in _BAD_CREATOR_TOKENS:
        return m[1], [m[2]] if m[2] else [], platform
    m = re.search(r"Mr[.]rich", text, re.I)
    if m:
        return "Mr.rich", [], platform
    m = re.search(r"(探花郎[\u4e00-\u9fff]{2,5})(?=\d|[-_ ]|$)", simp)
    if m:
        return m[1], [], platform
    m = re.search(r"(?<![\u4e00-\u9fff])([\u4e00-\u9fff]{2,5}探花)", simp)
    if m and m[1] not in _GENERIC_TANHUA:
        return m[1], [], platform
    m = re.search(r"(?<![A-Za-z0-9])(91[\u4e00-\u9fff]{2,4})(?=[\s_\-【\[\(（]|$)", simp)
    if m and m[1] not in _GENERIC_91:
        return m[1], [], platform
    m = re.search(r"(?<![A-Za-z0-9.])@([A-Za-z][A-Za-z0-9_]{2,31})", text)
    if m and m[1].lower() not in _BAD_CREATOR_TOKENS:
        return m[1], [], "twitter"
    return "", [], platform


def _strip_promo_bracket(m: re.Match[str]) -> str:
    compact = re.sub(r"\s+", "", m.group(1))
    return " " if _PROMO_BRACKET_RE.fullmatch("【" + compact + "】") else m.group(0)


def parse_cn_metadata(file_path: str | Path, library_root: str | Path = "") -> dict[str, Any]:
    stem, parents = path_context(file_path, library_root)
    prefixes = studio_prefixes()
    code_re = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(re.escape(p) for p in sorted(prefixes, key=len, reverse=True)) + r")[ _.-]?(\d{2,5})(?!\d)", re.I)
    # A domain can consume the whole hyphenated/dotted label, including a studio code.
    cm = code_re.search(without_numbered_hosts(" / ".join([stem, *parents])))
    serial = _AD_SERIAL.fullmatch(stem.strip())
    stem = strip_ad_domains(stem)
    parents = [strip_ad_domains(parent) for parent in parents]
    texts = [stem, *parents]
    hay = " / ".join(texts)
    result: dict[str, Any] = dict(title="", studio="", actors=[], creator_name="", creator_aliases=[], platform="", release_date="", tags=[], cn_code="", upgraded_content_type="")
    if cm:
        result.update(cn_code=f"{cm[1].upper()}-{cm[2]}", studio=prefixes[cm[1].upper()], upgraded_content_type="cn_studio")
    else:
        for studio in dict.fromkeys(prefixes.values()):
            if studio in hay:
                result.update(studio=studio, upgraded_content_type="cn_studio")
                break
    for text in texts:
        name, aliases, platform = _creator(text)
        if platform and not result["platform"]:
            result["platform"] = platform
        if name and not is_address_token(name):
            aliases = [v for v in aliases if not is_address_token(v)]
            result.update(creator_name=name, creator_aliases=aliases, platform=platform, actors=[name])
            break
    for tag in ("肉丝", "白丝", "黑丝", "JK", "OL", "泳装", "反差", "调教", "白虎", "蜜桃臀", "酒店", "NTR", "ASMR", "纯爱", "寸止", "探花", "OnlyFans", "国语对白", "制服", "女仆", "学妹", "人妻", "御姐"):
        if (ascii_tag_matches(tag, hay) if tag.isascii() else tag in hay):
            result["tags"].append(tag)
    if result["platform"] == "onlyfans" and "OnlyFans" not in result["tags"]:
        result["tags"].append("OnlyFans")
    text = stem
    fallback_parent = bool(serial or re.fullmatch(r"(?:\d+|v?ideo\d+)", text.strip(), re.I))
    if fallback_parent:
        text = next(
            (p for p in parents if not re.fullmatch(r"[\d _-]+|(?:vol|part|cd|disc)\.?\s*\d+", p.strip(), re.I)),
            parents[0] if parents else "",
        )
    result["release_date"], text = extract_date(text)
    if not result["release_date"]:
        m_yd = re.search(r"(?<!\d)(2[0-6])\s*[.-]\s*(0?[1-9]|1[0-2])\s*[.-]\s*(0?[1-9]|[12]\d|3[01])(?:号(?:上传)?)?(?!\d)", text)
        if m_yd:
            result["release_date"] = f"20{m_yd[1]}-{int(m_yd[2]):02d}-{int(m_yd[3]):02d}"
            text = text[:m_yd.start()] + " " + text[m_yd.end():]
    text = code_re.sub(" ", text)
    if result["studio"]:
        text = text.replace(result["studio"], " ")
    name = result["creator_name"]
    if name and not (fallback_parent and name == "Mr.rich"):
        # Remove the promotional prefix *through* the creator and alias, retaining
        # the scene subtitle, Chinese parentheses, and punctuation.
        pos = re.search(re.escape(name), text, re.I)
        if pos:
            before, after = text[:pos.start()], text[pos.end():]
            after = after.lstrip("】]")
            for alias in result["creator_aliases"]:
                after = re.sub(r"^" + re.escape(alias), "", after)
            if (not before.strip("【[ -_") or re.search(r"网红|极品|美少女|娜娜", before)) and after.strip(" -_~【】[]"):
                text = after
    text = re.sub(
        r"[【\[]([^】\]]{2,40})[】\]]",
        _strip_promo_bracket,
        text,
    )
    if name:
        # Also remove repeated leading creator/alias prefix if substantive scene text follows
        for cand_n in (name, *result["creator_aliases"]):
            m_pre = re.match(r"^\s*[【\[]?" + re.escape(cand_n) + r"[】\]]?\s*[-_·:：]?\s*(.+)$", text, re.I)
            if m_pre and len(m_pre.group(1).strip(" -_~")) >= 4:
                text = m_pre.group(1)
                break
    text = re.sub(r"^\s*\d{1,2}[-.]\d{1,2}", "", text)
    text = re.sub(r"^\s*\d+(?:[.-]\d+)?[-_ ]+", "", text)
    text = re.sub(r"(?<![A-Za-z])(?:\d{3,4}p|[248]k|hevc|x26[45]|hls)(?![A-Za-z])", " ", text, flags=re.I)
    text = re.sub(r"([\u4e00-\u9fff]\d+)(?=[\u4e00-\u9fff])", r"\1 ", text)
    text = re.sub(r"\.{2,}", "...", text)
    text = text.replace("~", " ")
    text = re.sub(r"\s+", " ", text).strip(" -_~")
    if text.startswith(("【", "[")) and text.endswith(("】", "]")) and text.count("【") + text.count("[") == 1:
        text = text[1:-1].strip()
    result["title"] = text
    if serial:
        base = result["title"]
        if not base or re.fullmatch(r"\d+", base):
            base = name or result["cn_code"] or result["studio"] or base
        result["title"] = f"{base} #{serial[1] or serial[2]}".strip()
    return result
