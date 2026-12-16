"""Deterministic Western scene parser. No network, model, or media reads."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from server.media.metadata_common import (
    ascii_tag_matches, clean_technical, extract_date, is_address_token, path_context, without_domains,
)

# Canonical display spellings; longest match wins (BlackedRaw before Blacked).
STUDIOS = (
    "Deeper", "Blacked", "BlackedRaw", "Vixen", "Tushy", "TushyRaw", "Slayed", "Brazzers",
    "NaughtyAmerica", "BangBros", "RealityKings", "EvilAngel", "JulesJordan", "LegalPorno",
    "PornWorld", "BackRoomCastingCouch", "MissaX", "PrimalFetish", "Wicked", "TeamSkeet",
    "PureTaboo", "AdultTime", "OnlyFans", "Fansly", "DickDrainers", "ManyVids", "DigitalPlayground",
    "NewSensations", "ElegantAngel", "GirlfriendsFilms", "SweetSinner", "SweetheartVideo",
    "HardX", "DarkX", "EroticaX", "Lesbea", "MetArt", "SexArt", "TheArtOfBlowjob", "WowGirls",
    "WowPorn", "XArt", "TeenFidelity", "MommyBlowsBest", "FamilyStrokes", "SisLovesMe",
    "MyPervyFamily", "MyDirtyMaid", "FakeHub", "FakeTaxi", "FakeAgent", "PublicAgent",
    "CzechCasting", "CzechStreets", "WoodmanCastingX", "Private", "MarcDorcel", "DorcelClub",
    "21Sextury", "21Naturals", "DDFNetwork", "VideoMarcDorcel", "Kink", "KinkCom", "SexuallyBroken",
    "InfernalRestraints", "BrattySis", "Shoplyfter", "PropertySex", "PassionHD", "Exotic4K",
    "Nubiles", "NubilesPorn", "NubileFilms", "Babes", "BabesNetwork", "TeenDreams", "ATKGirlfriends",
    "ATKExotics", "Scoreland", "Bang", "PornPros", "Wankz", "WankzVR", "SexLikeReal", "VRBangers",
    "VRConk", "BadoinkVR", "Oculus", "LetsDoeIt", "JacquieEtMichel", "TheRatBastards", "Girlsway",
)
_STUDIO_RE = re.compile(
    r"(?<![A-Za-z])(" + "|".join(re.escape(s) for s in sorted(STUDIOS, key=len, reverse=True)) + r")(?![A-Za-z])", re.I
)
_STUDIO_CASE = {s.lower(): s for s in STUDIOS}
_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z'’-]*(?: [A-Za-z][A-Za-z'’-]*){0,2}$")
_NOT_NAMES = {"the", "a", "an", "new", "scene", "episode", "wonder", "endless", "save", "suicide", "very", "best", "sire", "blonde"}


def _performers(text: str) -> list[str]:
    names = []
    for value in re.split(r"\s*(?:&|\band\b|,)\s*", text, flags=re.I):
        value = clean_technical(value)
        compact = re.sub(r"\s+", "", value)
        if not _NAME_RE.fullmatch(value) or _STUDIO_RE.search(value) or _STUDIO_RE.search(compact):
            return []
        if is_address_token(value) or any(
            w.lower() in _NOT_NAMES or w.lower() in {"com", "www", "https", "http"} for w in value.split()
        ):
            return []
        names.append(value.title())
    return names


def _parse_scene(raw: str) -> dict[str, Any]:
    raw = without_domains(raw).strip()
    result: dict[str, Any] = {"title": "", "studio": "", "actors": [], "release_date": "", "tags": [], "series": ""}
    for tag in ("Anal", "Cosplay", "OnlyFans", "Casting", "POV", "MILF", "Blonde", "Threesome", "Homemade"):
        if ascii_tag_matches(tag, raw) or (tag == "Casting" and "castingcouch" in raw.lower()):
            result["tags"].append(tag)
    if re.search(r"AI[ ._-]*Upscal(?:e|ed)", raw, re.I):
        result["tags"].append("AI Upscale")
    result["release_date"], text = extract_date(raw)
    sm = _STUDIO_RE.search(text)
    if sm:
        result["studio"] = _STUDIO_CASE[sm[1].lower()]
        text = text[:sm.start()] + " " + text[sm.end():]
    # Release IDs are meaningful to registries, not display titles or performers.
    text = re.sub(r"(?<![A-Za-z0-9])[A-Z]{1,4}\d{3,7}(?![A-Za-z0-9])", " ", text)
    text = text.replace("@", "")
    text = re.sub(r"[\[【][^\]】]*[\]】]", " ", text)
    if "--" in text:
        segments = [clean_technical(t) for t in re.split(r"\s*--+\s*", text)]
    else:
        segments = [clean_technical(t) for t in re.split(r"\s+-\s+", text)]
    segments = [t for t in segments if t]
    if len(segments) >= 2:
        result["actors"] = _performers(segments[0])
        result["title"] = " - ".join(segments[1:]) if result["actors"] else " - ".join(segments)
    else:
        cleaned = clean_technical(text)
        words = cleaned.split()
        # Dot releases explicitly place the performer after studio/date. Consume
        # two name tokens; leave the scene title intact (no title-as-actor guesses).
        dot_scene = bool(sm and sm.start() == 0 and raw[sm.end():].startswith("."))
        if dot_scene and len(words) >= 2:
            result["actors"] = _performers(" ".join(words[:2]))
            result["title"] = " ".join(words[2:]) if result["actors"] else cleaned
        elif sm and _performers(cleaned):
            result["actors"] = _performers(cleaned)
        else:
            result["title"] = cleaned
    series_m = re.search(r"^(.*?)\s+(?:Episode|Ep)\s*\d+\b", result["title"], re.I)
    if series_m:
        result["series"] = series_m[1].strip()
    return result


def parse_western_metadata(file_path: str | Path, library_root: str | Path = "") -> dict[str, Any]:
    stem, parents = path_context(file_path, library_root)
    result = _parse_scene(stem)
    junk = not result["title"] or result["title"].isdigit() or bool(re.fullmatch(r"\d[\d _-]*|[A-Za-z]+\d+p?", stem, re.I))
    for folder in parents:
        inherited = _parse_scene(folder)
        for field in ("studio", "release_date", "series"):
            if not result[field] and inherited[field]:
                result[field] = inherited[field]
        result["tags"] = list(dict.fromkeys([*result["tags"], *inherited["tags"]]))
        if not result["actors"]:
            folder_names = _performers(clean_technical(folder)) if len(clean_technical(folder).split()) >= 2 else []
            result["actors"] = inherited["actors"] or folder_names
        if junk and inherited["title"] and (inherited["actors"] or " - " in folder):
            result["title"] = inherited["title"]
            junk = False
        if not result["series"] and re.fullmatch(r"InvadingUranus(?:\d+p?)?", folder, re.I):
            result["series"] = "InvadingUranus"
    if junk:
        result["title"] = ""
    if not result["title"] and result["actors"]:
        result["title"] = " & ".join(result["actors"])
    return result
