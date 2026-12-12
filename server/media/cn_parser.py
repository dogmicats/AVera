"""Offline structured Chinese studio / creator metadata from filenames and folders."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from server.media.metadata_common import ascii_tag_matches, extract_date, path_context


_DOMAIN = r"[a-z0-9][a-z0-9.-]*\.(?:com|net|cc|org|tv|xyz|vip|me|top|site|icu|club)(?![a-z0-9])"
_AD_DOMAIN = re.compile(rf"[\[【(（]\s*{_DOMAIN}\s*[\]】)）]|{_DOMAIN}", re.I)
_AD_SERIAL = re.compile(rf"{_DOMAIN}[\s_-]*(?:[(（]\s*(\d+)\s*[)）]|(\d+))", re.I)


def strip_ad_domains(text: str) -> str:
    cleaned, count = _AD_DOMAIN.subn(" ", text)
    if count:
        cleaned = re.sub(r"(?:号上传)?HD增强版", " ", cleaned, flags=re.I)
        cleaned = cleaned.strip(" -_")
    return cleaned


@lru_cache(maxsize=1)
def studio_prefixes() -> dict[str, str]:
    seed = Path(__file__).resolve().parents[1] / "domains" / "cn_studios_seed.json"
    return json.loads(seed.read_text(encoding="utf-8"))["studios"]


def _creator(text: str) -> tuple[str, list[str], str]:
    if re.search(r"HongKongDoll|玩偶姐姐", text, re.I):
        return "HongKongDoll", ["玩偶姐姐"], "onlyfans"
    if re.search(r"nana[_ -]?taipei|娜娜", text, re.I):
        return "nana_taipei", ["娜娜"], "onlyfans"
    platform = "onlyfans" if re.search(r"onlyfans|(?<![A-Za-z])OF(?![A-Za-z])", text, re.I) else ("fansly" if "fansly" in text.lower() else "")
    m = re.search(r"(?:onlyfans|fansly)[ _-]+([A-Za-z][A-Za-z0-9_.]*?)(?:[- ](?:Collection|合集)|$)", text, re.I)
    if m:
        return m[1], [], platform
    m = re.search(r"[【\[]([A-Za-z][A-Za-z0-9_]{2,30})[】\]]([\u4e00-\u9fff]{2,8})?", text)
    if m:
        return m[1], [m[2]] if m[2] else [], platform
    m = re.search(r"Mr[.]rich", text, re.I)
    if m:
        return "Mr.rich", [], platform
    m = re.search(r"(探花郎[\u4e00-\u9fff]{2,5})(?=\d|[-_ ])", text)
    if m:
        return m[1], [], platform
    m = re.search(r"(?<![A-Za-z0-9.])@([A-Za-z][A-Za-z0-9_]{2,31})", text)
    if m:
        return m[1], [], "twitter"
    return "", [], platform


def parse_cn_metadata(file_path: str | Path, library_root: str | Path = "") -> dict[str, Any]:
    stem, parents = path_context(file_path, library_root)
    serial = _AD_SERIAL.fullmatch(stem.strip())
    stem = strip_ad_domains(stem)
    parents = [strip_ad_domains(parent) for parent in parents]
    texts = [stem, *parents]
    hay = " / ".join(texts)
    result: dict[str, Any] = dict(title="", studio="", actors=[], creator_name="", creator_aliases=[], platform="", release_date="", tags=[], cn_code="", upgraded_content_type="")
    prefixes = studio_prefixes()
    code_re = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(re.escape(p) for p in sorted(prefixes, key=len, reverse=True)) + r")[ _.-]?(\d{2,5})(?!\d)", re.I)
    cm = code_re.search(hay)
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
        if name:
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
            if not before.strip("【[ -_") or re.search(r"网红|极品|美少女|娜娜", before):
                text = after
    text = re.sub(r"^\s*\d{1,2}[-.]\d{1,2}", "", text)
    text = re.sub(r"^\s*\d+(?:[.-]\d+)?[-_ ]+", "", text)
    text = re.sub(r"(?<![A-Za-z])(?:\d{3,4}p|[248]k|hevc|x26[45]|hls)(?![A-Za-z])", " ", text, flags=re.I)
    text = re.sub(r"([\u4e00-\u9fff]\d+)(?=[\u4e00-\u9fff])", r"\1 ", text)
    text = re.sub(r"\.{2,}", "...", text)
    text = text.replace("~", " ")
    result["title"] = re.sub(r"\s+", " ", text).strip(" -_~【】[]")
    if serial:
        base = result["title"]
        if not base or re.fullmatch(r"\d+", base):
            base = name or result["cn_code"] or result["studio"] or base
        result["title"] = f"{base} #{serial[1] or serial[2]}".strip()
    return result
