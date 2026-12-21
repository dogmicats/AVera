"""Name evidence for scan admission. Never a deletion or cleanup rule."""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
import re
import unicodedata

from server.db.canonical import _AD_TLD, extract_disc_part


_SITE = re.compile(
    rf"(?<![a-z0-9])(?:[a-z0-9][a-z0-9-]{{0,62}}\.){{1,4}}{_AD_TLD}(?![a-z0-9])",
    re.ASCII | re.I,
)
_PROTECTED = re.compile(
    r"(?<![a-z0-9])(?:fc2[-_ ]?(?:ppv[-_ ]?)?\d{5,9}|(?:\d{3})?[a-z]{2,8}[-_ ]?\d{2,7}"
    r"|(?:s\d+)?(?:ep?|part|disc|cd)\s*\d+|\d{6}[-_]\d{2,3})(?!\d)"
    r"|第\s*\d+\s*[集话話期]|特典|花絮|预告|預告|幕后|幕後|trailer|sample|behind.the.scenes",
    re.I,
)
_SALES = re.compile(
    r"(?:[扫掃][码碼]|立即|赶紧|趕緊|点击|點擊)(?:下[载載]|安[装裝]|[领領]取|[注註][册冊])"
    r"|(?:无效|無效|不满意|不滿意)(?:可退|退款|包退)|(?:[注註][册冊]|充值|首充)(?:即送|就送|有礼|有禮)"
    r"|(?:[线線]上|在[线線])[现現][场場]直播.{0,10}(?:表演|平台|大秀)"
)
_OFFER = re.compile(
    r"直播(?:大秀|平台)|[线線]上美女聊天|(?:激情|高清)[随隨][时時]看|下[载載]地址"
    r"|(?:成人|手机|手機|热门|熱門|18\+|h)(?:黄[游遊]|黃[游遊]|手[游遊]|[游遊][戏戲])"
    r"|手[游遊]下[载載]|[游遊][戏戲]合集|h版|app下[载載]",
    re.I,
)
_PITCH = re.compile(
    r"(?P<chat>ai(?:女友|伴侣|伴侶))|(?P<game>成人色[游遊])|(?P<offer>(?:男人|男性)必[备備])", re.I
)


def promotion_names(video_names: Iterable[str]) -> set[str]:
    """Classify the video leaves of ONE directory, never its path, sizes or other media."""
    result: set[str] = set()
    pitches: dict[str, str] = {}
    slogans: dict[str, str] = {}
    for name in video_names:
        path = Path(name)
        if path.suffix.lower() == ".strm":
            continue
        stem = unicodedata.normalize("NFKC", path.stem).strip()
        if "@" in stem or extract_disc_part(stem) or _PROTECTED.search(_SITE.sub(" ", stem)):
            continue
        text = re.sub(r"[\s\u200b-\u200f\ufeff]+", "", stem).replace("。", ".")
        site = _SITE.search(text)
        if _SALES.search(text) or (site and _OFFER.search(text)):
            result.add(name)
        elif site and site.group() == text and text != stem:
            # Obfuscated address, with no title. Ordinary domain prefixes are common on films.
            result.add(name)
        elif site and re.fullmatch(r"[\u3400-\u9fff]{1,4}", _SITE.sub("", text)):
            slogans[name] = site.group().casefold()
        elif pitch := _PITCH.fullmatch(text):
            pitches[name] = pitch.lastgroup or ""
    # A lone title is not evidence. Require three distinct pitches or advertised sites.
    # Never include unrelated siblings, even a tiny "视频1" in the very same package.
    if len(set(slogans.values())) >= 3:
        result.update(slogans)
    if len(set(pitches.values())) >= 3:
        result.update(pitches)
    return result
