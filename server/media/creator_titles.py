"""Display-only titles for independent creator releases. Never identify, merge or move files."""
from __future__ import annotations

import json
import re
from collections import defaultdict

from server.media.cn_parser import strip_ad_domains
from server.media.metadata_common import is_address_token

# Narrow tokens with strong evidence of advertising. No broad replacement of
# Unicode substrings, handles belonging to a performer, dates or meaningful text.
_MARKETING = re.compile(
    r"(?i)(?:最[快新]|每日|每天|持[续續]|全[网網])更[新]|"
    r"(?:S[+＋]*[级級])?[网網][红紅](?:[资資]源|合集[资資]源)|"
    r"(?:^|[\s_【\[(（-])(?:TG|Telegram)\s*[:：]?\s*@[a-z0-9_]{3,32}(?=$|[ _\-】\])）])"
)
_BRACKETS = re.compile(
    r"(?i)[(（【\[]\s*(?:(?:\d{1,5}\s*[pPvV]\s*)+(?:\d+(?:\.\d+)?\s*[GM]B?)?"
    r"|[248]K|[0-9]{3,4}p|高清|超清|原[画畫]|无水印|無水印|[资資]源分享|收藏版|广告|廣告)?\s*[)）】\]]"
)
_END = re.compile(r"(?i)\.(?:mp4|mkv|mov|wmv|flv|avi|webm|strm|m4v)$")
_REPEATED = re.compile(r"(?<!\S)([^\s]{2,48})(?:\s+\1)+(?=\s|$)", re.I)
_SUFFIX = re.compile(r"(?:[（(]\s*(\d{1,6})\s*[)）]|#\s*(\d{1,6}))$")
_GENERIC = re.compile(
    r"(?i)(?:[0-9]|v|mp4|mkv|mov|videos?|vid|film|clip|img|image|"
    r"photo|作品|[视視][频頻]|短[视視][频頻]|[资資]源|原[档檔]|完整版|合集)"
)
_BARE = re.compile(r"(?i)(?:(?:mp4|vid|video|v|作品)[\-_\s]*)?(\d{1,3})$")
_UNUSABLE = re.compile(
    r"(?i)^(?:full|hd|4k|[0-9]{3,4}p|[0-9]{1,4}|"
    r"[网網][红紅]|国产|[图圖]片|自拍|[压壓][缩縮]包|download|[视視][频頻]合集|"
    r"www|telegram|tg|福利|精[选選]|[目清]录|成品|解压后|未命名(?:文件夹)?|新建文件夹)$"
)
_CREDENTIAL = re.compile(r"(?i)(?:[?&]|\b(?:token|key|sign(?:ature)?|password|cookie|auth)\s*=|://|[/\\])")


def _clean(value: str) -> str:
    value = strip_ad_domains(_END.sub("", value.strip()))
    value = _BRACKETS.sub(" ", _MARKETING.sub(" ", value))
    value = re.sub(r"^(?:@[-_ ]+|(?:✅|⚡|🔥|⭐|★)+\s*)", "", value.strip())
    value = re.sub(r"\s+", " ", value).strip(" _-·~")
    return _REPEATED.sub(r"\1", value)


def _sequential(text: str, creators=()) -> int | None:
    if m := _BARE.fullmatch(text):
        return int(m[1])
    match = _SUFFIX.search(text)
    if not match:
        return None
    base = text[:match.start()].strip(" #@_-·~")
    if not base or _GENERIC.fullmatch(base) or base.casefold() in {
        name.casefold() for name in creators if isinstance(name, str)
    }:
        return int(match[1] or match[2])
    return None


def presentation_title(value: str, creators=()) -> str:
    """Give numbered files a stable caption. The number is never their catalog ID."""
    raw = str(value or "").strip()
    if _CREDENTIAL.search(raw):
        return ""
    cleaned = _clean(raw)
    n = _sequential(cleaned, creators)
    if n is not None:
        return f"作品 {n:02d}"
    return cleaned


def locked_title(raw: str) -> bool:
    try:
        locks = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return True
    return not isinstance(locks, (dict, list)) or "title" in locks


def folder_label(parts: list[str], used: set[str]) -> str:
    """Select one useful relative folder inside the admin projection, never a full path."""
    for raw in reversed(parts[-4:-1]):
        if _CREDENTIAL.search(raw) or raw in {"", ".", ".."}:
            continue
        part = _clean(raw)
        if not 2 <= len(part) <= 32 or is_address_token(part) or _UNUSABLE.fullmatch(part):
            continue
        if _GENERIC.fullmatch(part) or _sequential(part) is not None or not re.search(r"\w", part):
            continue
        if part.casefold() in {s.casefold() for s in used if s}:
            return ""
        if re.search(r"(?:打包|[解压提取]码|资源群|[加进]群|加[微群]|[资資]源[库庫]|[0-9]+[VvPp]\d|\d{8,})", part):
            continue
        return part
    return ""


def serial_order(items: list[dict], creator: str) -> list[dict]:
    """Keep recency between groups, sort *within* explicit numbered bundles before paging."""
    groups: dict[tuple, list] = defaultdict(list)
    for it in items:
        text = it["title"]
        if it["content_type"] == "cn_selfie" and not locked_title(it.get("locked_fields_json")):
            text = presentation_title(text, [creator]) or text
            it["title"] = text
        else:
            groups[(it["id"],)].append((0, it))
            continue
        m = _SUFFIX.search(text)
        n = _sequential(text)
        if n is not None or m:
            prefix = "" if n is not None else text[:m.start()].strip().casefold()
            num = n if n is not None else int(m[1] or m[2])
            groups[(it.get("release_date"), it.get("_bundle"), prefix)].append((num, it))
        else:
            groups[(it["id"],)].append((0, it))
    return [work for group in groups.values() for _, work in sorted(group, key=lambda p: p[0])]
