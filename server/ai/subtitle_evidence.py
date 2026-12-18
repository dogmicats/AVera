"""Dialogue and timeline evidence independent of a provider's file name or language label."""
from __future__ import annotations

from collections import Counter
import re
import unicodedata

_TAG = re.compile(r"<[^>]{0,256}>|{\\[^}]{0,256}}|\[[^\]]{1,90}]|【[^】]{1,90}】")
_HAN = re.compile(r"[\u3400-\u9fff]")
_KANA = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
_LATIN = re.compile("[a-zA-Z]")
_WORDS = frozenset("a the an am are is was were my me i you can could do it that be why yes no not this will then at here there don't what like want again would when please to now for up out of all is come have hello thank thanks let stop go".split())
_SIMPLIFIED = set("这们说吗会里么对还现没动来过时开实为给从点话后东学见着问爱亲样间谁听发个帮让难准备带经只车别两风电")
_TRADITIONAL = set("這們說嗎會裡麼對還現沒動來過時開實為給從點話後東學見著問愛親樣間誰聽發個幫讓難準備帶經隻車別兩風電")


def facts(cues):
    languages, spelling = Counter(), Counter()
    intervals = []
    noise = words = english = count = letters = 0
    for cue in cues:
        if cue.start_ms < 0 or cue.end_ms <= cue.start_ms:
            continue
        text = _TAG.sub("", unicodedata.normalize("NFKC", str(cue.text))).strip()
        han, kana, latin = len(_HAN.findall(text)), len(_KANA.findall(text)), len(_LATIN.findall(text))
        if not text or not any(ch.isalpha() for ch in text):
            continue
        count += 1
        letters += len(text)
        noise += sum(ch == "\ufffd" or "\ue000" <= ch <= "\uf8ff" or ord(ch) < 32 and ch not in "\n\t\r"
                     for ch in text)
        intervals.append((int(cue.start_ms), int(cue.end_ms)))
        if kana:
            languages["ja"] += 1
        if han and (not kana or any(_HAN.search(line) and not _KANA.search(line) for line in text.splitlines())):
            languages["zh"] += 1
            spelling["chs"] += len(set(text) & _SIMPLIFIED)
            spelling["cht"] += len(set(text) & _TRADITIONAL)
        english_line = any(len(_LATIN.findall(line)) >= 2 and not _HAN.search(line)
                           and not _KANA.search(line) for line in text.splitlines())
        if latin >= 2 and (latin >= (han + kana) * 2 or english_line):
            languages["en"] += 1
            tokens = re.findall("[a-z']+", text.lower())
            words += len(tokens)
            english += sum(token in _WORDS for token in tokens)
    if not intervals:
        return {"dialogue": 0}
    intervals.sort()
    start = end = intervals[0][0]
    shown = gap = 0
    for a, b in intervals:
        gap = max(gap, a - end)
        shown += max(0, b - max(end, a))
        end = max(end, b)
    family = max(("ja", "zh", "en"), key=lambda key: languages[key])
    if languages[family] < count * .40 or family == "en" and (not english or english / max(1, words) < .025):
        family = ""
    script = ""
    if family == "zh" and spelling:
        winner, n = spelling.most_common(1)[0]
        if n >= 3 and n >= sum(spelling.values()) * .75:
            script = winner
    return dict(dialogue=count, ratios={k: round(languages[k] / count, 3) for k in ("zh", "ja", "en")},
                language=family, script=script, first=round(start / 1000, 3), last=round(end / 1000, 3),
                shown=round(shown / 1000, 3), longest_gap=round(gap / 1000, 3), garbled=noise / max(letters, 1) > .005)


def family(tag):
    return {"chs": "zh", "cht": "zh", "chs&eng": "zh", "eng": "en", "jpn": "ja"}.get(tag, "")


def check(evidence, tag, *, require_language=False):
    if not evidence["dialogue"] or evidence.get("garbled"):
        raise ValueError("没有可核对的有效对白，或正文有较多乱码。")
    expected = family(tag)
    actual = evidence["language"]
    if tag == "chs&eng":
        # A bilingual filename alone is not evidence of either language.
        if actual == "ja" and evidence["ratios"]["zh"] < .12:
            raise ValueError("正文语言与标注不符，未保存。请换一份字幕。")
        if actual == "zh" and evidence["ratios"]["en"] < .12:
            return evidence["script"] or "chs"
        if actual == "en" and evidence["ratios"]["zh"] < .12:
            return "eng"
    if expected and expected != actual and tag != "chs&eng":
        if actual and evidence["ratios"].get(expected, 0) < .12:
            raise ValueError("正文语言与标注不符，未保存。请换一份字幕。")
        if require_language:
            raise ValueError("没有足够的正文证据核实该语言，未保存。")
    if actual == "zh" and expected in ("", "zh") and tag != "chs&eng" and evidence["script"]:
        return evidence["script"]
    return tag if expected else {"zh": "chs", "ja": "jpn", "en": "eng"}.get(actual, tag)
