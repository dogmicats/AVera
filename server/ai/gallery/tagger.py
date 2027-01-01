"""Per-picture semantic tags from existing local image vectors and the local text encoder.

Hard invariants (docs/DESIGN_VISUAL_GALLERY.md V06, V07, G03, VT16):

* Never encode or decode an image, never fetch a remote URL, never probe a cloud
  mount or a video file. Only existing semantic vectors are scored.
* Never read film titles, actors, genres or old film-level tags.
* Never mix incompatible vector spaces. Only embeddings whose space matches the
  active local model are scored.
* Never emit light/atmosphere words, sequence words, context-only words or layout
  words (``ACTIVE_ONLY | FIXED``).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import heapq
import json
import math
import threading
import time
from pathlib import Path
from typing import Any

try:
    import numpy as np
except ImportError:  # base server without optional vision dependencies
    np = None

from server.ai import siglip_engine, still_index
from server.ai.gallery import archive, library, similarity
from server.ai.gallery.terms import ACTIVE_ONLY, CLASSICS, FIXED, GROUPS, TERMS
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.scene_art import still_refs

TAGGER_VER = 3
POLICY = 5
FAMILY_MARGIN = 0.004
_DEBIAS_MIN_BATCH = 32
_DEBIAS_Z_POS = 1.65
_DEBIAS_Z_MARGIN = 2.05
_DEBIAS_MIN_CENTERED_MARGIN = 0.016
_BARE_CONFLICT = frozenset({
    "white-shirt", "ol", "uniform", "maid", "kimono", "yukata", "dress",
    "miniskirt", "suit", "bathrobe", "cosplay", "battlesuit", "unbuttoned",
    "nurse", "cabin-crew", "police", "bunny", "qipao", "wedding", "gown",
    "pajamas", "nightdress", "apron", "sweater", "knit", "jeans",
})
GROUP_CAPS = {"scene": 2, "outfit": 4, "look": 3, "state": 2, "action": 3, "angle": 3}
_FAMILIES = frozenset({"scene_place", "hair_style", "hair_color", "dress_state", "headcount", "framing", "pose"})
_TEXT_CHUNK = 48
_TEXT_CACHE_LIMIT = 8
_NOT_READY = "本地视觉模型未就绪"


@dataclass(frozen=True, slots=True)
class Concept:
    term: str
    pos: tuple[str, ...]
    neg: tuple[str, ...]
    min_pos: float
    min_margin: float
    family: str = ""


CONCEPTS: dict[str, Concept] = {
    "black-hair": Concept("black-hair", ("a woman with dark black hair", "natural jet black hair on her head"), ("bright blonde yellow hair", "light brown or dyed pink hair"), 0.060, 0.013, "hair_color"),
    "brown-hair": Concept("brown-hair", ("warm brown chestnut hair", "a woman with brown colored hair"), ("jet black hair", "platinum blonde yellow hair"), 0.060, 0.013, "hair_color"),
    "blonde": Concept("blonde", ("bright blonde golden hair", "a woman with blonde hair"), ("dark black hair", "dark brown hair"), 0.064, 0.014, "hair_color"),
    "curly-hair": Concept("curly-hair", ("wavy curly perm hair", "a woman with curly wavy hair"), ("pin straight sleek hair", "a shaved bald head"), 0.060, 0.013),
    "bangs": Concept("bangs", ("hair bangs fringe across the forehead", "a woman with front bangs covering her forehead"), ("forehead completely exposed with hair swept back", "center parted hair with bare forehead"), 0.060, 0.013),
    "bust": Concept("bust", ("a busty woman with large full breasts and cleavage", "prominent cleavage and full bust"), ("a flat chested petite torso", "an empty room without people"), 0.062, 0.013),
    "long-legs": Concept("long-legs", ("long slender legs from thighs to ankles", "full view of a woman showing long legs"), ("a tight face portrait showing only the head", "legs hidden under a table or blanket"), 0.058, 0.012),
    "tan": Concept("tan", ("tanned sun-kissed bronze skin with tan lines", "visible swimsuit tan lines on tanned skin"), ("pale porcelain fair white skin", "a person fully covered in winter coat"), 0.064, 0.015),
    # scene ---------------------------------------------------------------
    "office": Concept(
        "office",
        ("an office room with desks and office chairs", "a workplace interior with desks monitors and office furniture"),
        ("a bedroom with a bed and pillows", "an empty outdoor landscape without any office furniture"),
        0.030, 0.018, "scene_place",
    ),
    "home": Concept(
        "home",
        ("a cozy home interior with household furniture and decor", "a lived-in residential room with home furnishings"),
        ("a commercial office or hotel lobby", "an outdoor street or forest"),
        0.028, 0.016, "scene_place",
    ),
    "bedroom": Concept(
        "bedroom",
        ("a bedroom with a bed pillows and bedside furniture", "a private sleeping room with a bed and bedding"),
        ("an office with desks and office chairs", "an outdoor street or park without a bed"),
        0.032, 0.018, "scene_place",
    ),
    "bathroom": Concept(
        "bathroom",
        ("a bathroom with a bathtub shower or sink tiles", "a tiled washroom with a bathtub and shower fixtures"),
        ("a living room with a sofa and television", "an outdoor landscape with trees and sky"),
        0.032, 0.018, "scene_place",
    ),
    "hotel": Concept(
        "hotel",
        ("a hotel room interior with a large bed and lamps", "a hotel bedroom with elegant lighting and neatly made bed"),
        ("a cluttered kitchen or office desk", "an outdoor street scene"),
        0.030, 0.017, "scene_place",
    ),
    "car": Concept(
        "car",
        ("the interior of a car with seats and windows", "inside a vehicle cabin with dashboard and car seats", "a car window and vehicle seat or headrest in a car interior"),
        ("a room with a bed and furniture", "an outdoor street scene viewed from far away", "an indoor room with furniture"),
        0.035, 0.020, "scene_place",
    ),
    "kitchen": Concept(
        "kitchen",
        ("a kitchen with cabinets countertop and appliances", "a domestic kitchen interior with stove and sink"),
        ("a bedroom with a bed", "an outdoor beach scene"),
        0.036, 0.020, "scene_place",
    ),
    "living-room": Concept(
        "living-room",
        ("a living room with a sofa and coffee table", "a residential lounge with couch and television"),
        ('a bedroom with a bed in this scene', 'an outdoor street scene in this scene'),
        0.028, 0.016, "scene_place",
    ),
    "sofa": Concept(
        "sofa",
        ("a sofa or couch with cushions in the frame", "a person sitting on a sofa couch"),
        ("a bedroom bed with pillows", 'an outdoor street without a sofa or couch'),
        0.030, 0.018, "scene_place",
    ),
    "tatami": Concept(
        "tatami",
        ("a japanese room with tatami straw mat flooring", "a washitsu interior with tatami mats and sliding screens"),
        ("a modern bedroom with a bed and carpet", 'an outdoor street without tatami flooring'),
        0.035, 0.020, "scene_place",
    ),
    "outdoors": Concept(
        "outdoors",
        ("an outdoor scene under open sky with natural light", "outside in a natural or urban open environment"),
        ("an indoor room with walls and a ceiling", "a small enclosed bathroom"),
        0.026, 0.015, "scene_place",
    ),
    "pool": Concept(
        "pool",
        ("a swimming pool with blue water and poolside tiles", "an outdoor or indoor pool with still blue water"),
        ("a bedroom with a bed and curtains", "a forest with trees"),
        0.034, 0.019, "scene_place",
    ),
    "spring": Concept(
        "spring",
        ("a hot spring onsen bath with steam and stones", "an outdoor natural hot spring pool with rising steam"),
        ("a modern office room", "a car interior"),
        0.036, 0.020, "scene_place",
    ),
    "effects": Concept(
        "effects",
        ("a tokusatsu special effects scene with a costumed hero and set", "a japanese special effects superhero costume and miniature set", "a costumed armored hero on a fantasy action set"),
        ("a plain bedroom portrait with no costume", "a casual street snapshot", "ordinary indoor bedroom lighting without a superhero costume", "two people eating at a restaurant table", "an audience watching a live stage performance with glow sticks"),
        0.058, 0.026,
    ),
    # outfit --------------------------------------------------------------
    "white-shirt": Concept(
        "white-shirt",
        ('a woman wearing a white blouse with buttons', 'a white collared blouse', 'a white shirt with a visible collar and sleeves'),
        ('a white sweater', 'a white sleeveless dress', 'a black shirt'),
        0.068, 0.012
    ),
    "ol": Concept(
        "ol",
        ("an office lady outfit with a blazer and blouse", "a professional office woman in formal business attire", "a fitted office blazer worn over a buttoned collared shirt"),
        ("casual sportswear or pajamas", "a swimsuit at a beach", "fantasy armor with a full face mask"),
        0.072, 0.014,
    ),
    "uniform": Concept(
        "uniform",
        ('a group of people in matching uniforms', 'matching jackets, neckties and uniforms', 'a formal work uniform'),
        ('casual shirts and jeans', 'everyday streetwear', 'science fiction battle armor'),
        0.08, 0.014
    ),
    "maid": Concept(
        "maid",
        ("a woman wearing a black and white french maid uniform with white apron and frilled headband", "a french maid costume dress with ruffled white apron and maid headdress", "a cosplay french maid outfit with frilly white apron"),
        ("nude bare skin or plain black panties without a maid apron", "a man in a plain white dress shirt collar", "a casual t-shirt or ordinary office suit without apron"),
        0.068, 0.014,
    ),
    "kimono": Concept(
        "kimono",
        ("a traditional japanese kimono with obi sash", "a person wearing a patterned kimono"),
        ("a western business suit", "a bikini swimsuit"),
        0.070, 0.015,
    ),
    "yukata": Concept(
        "yukata",
        ("a light cotton japanese yukata summer robe", "a person in a yukata at a summer festival"),
        ("a modern office suit", "a leather jacket and jeans"),
        0.068, 0.015,
    ),
    "swimsuit": Concept(
        "swimsuit",
        ("a swimsuit worn for swimming at a pool or beach", "a person in a one piece swimsuit", "swimwear worn for swimming"),
        ("a formal business suit", "winter sweater and long pants", "a superhero wearing a bright patterned combat costume"),
        0.060, 0.012,
    ),
    "bikini": Concept(
        "bikini",
        ("a two piece bikini swimsuit", "a person wearing a bikini showing midriff"),
        ("a full business suit", "a long dress covering the body"),
        0.060, 0.012,
    ),
    "lingerie": Concept(
        "lingerie",
        ("lingerie underwear on the body", "a person wearing delicate lingerie"),
        ("a business suit or casual jacket", "a swimsuit at a pool"),
        0.078, 0.012,
    ),
    "lace-lingerie": Concept(
        "lace-lingerie",
        ("lace lingerie with floral lace details", "a person in sheer lace underwear"),
        ("plain cotton pajamas", "a business suit"),
        0.075, 0.013,
    ),
    "bathrobe": Concept(
        "bathrobe",
        ("a bathrobe wrapped around the body", "a soft white bathrobe worn after bathing"),
        ("a business suit and tie", "a swimsuit at the beach"),
        0.065, 0.014,
    ),
    "towel": Concept(
        "towel",
        ("a bath towel wrapped around the body", "a person holding or wearing only a towel"),
        ("a formal dress and jacket", "a business suit in an office"),
        0.062, 0.014,
    ),
    "dress": Concept(
        "dress",
        ("a woman wearing a dress", "a one piece dress outfit"),
        ("a t-shirt and jeans outfit", 'a business suit in this scene'),
        0.062, 0.012,
    ),
    "miniskirt": Concept(
        "miniskirt",
        ("a short miniskirt on a person", "a woman wearing a very short skirt"),
        ("a long floor length skirt", "long trousers and pants"),
        0.064, 0.013,
    ),
    "suit": Concept(
        "suit",
        ("a business suit with blazer and trousers", "a formal suit jacket and dress pants", "a tailored blazer with lapels and a formal collar"),
        ('a bikini swimsuit in this scene', "casual sportswear and sneakers", "a superhero in rigid armor wearing a helmet", "a spandex bodysuit or metallic superhero costume"),
        0.068, 0.013,
    ),
    "black-stockings": Concept(
        "black-stockings",
        ('a photo of legs in black tights', 'a pair of black thigh high socks', 'a woman in sheer black pantyhose'),
        ('a pair of naked feet and toes', 'white tights', 'a pair of black trousers'),
        0.085, 0.01
    ),
    "white-stockings": Concept(
        "white-stockings",
        ('white thigh high socks with a visible band', 'white over the knee socks', 'white tights or white pantyhose on both legs'),
        ('a pair of naked feet and toes in this scene', 'black tights', 'bare knees and uncovered shins'),
        0.072, 0.012
    ),
    "fishnets": Concept(
        "fishnets",
        ('a close up detail of fishnet stockings', 'a diamond mesh pattern on black tights', 'black fishnets'),
        ('black opaque leggings', 'plain stockings', 'bare skin'),
        0.07, 0.013
    ),
    "hosiery": Concept(
        "hosiery",
        ('a photo of legs in tights', 'a pair of thigh high stockings with a visible band', 'a woman wearing pantyhose'),
        ('bare feet and toes without any hosiery', 'a woman wearing trousers and jeans'),
        0.072, 0.012
    ),
    "glasses": Concept(
        "glasses",
        ('a portrait of a woman with black rimmed spectacles', 'a pair of eyeglasses with clear lenses and visible rims', 'a woman wearing prescription glasses'),
        ('a closeup of a face with bare eyes', 'a pair of dark sunglasses', 'a hat shading the eyes'),
        0.07, 0.012
    ),
    "cosplay": Concept(
        "cosplay",
        ("a cosplay costume with wig and character outfit", "a person dressed as an anime or game character"),
        ("a plain business suit", "ordinary casual street clothes"),
        0.070, 0.014,
    ),
    "battlesuit": Concept(
        "battlesuit",
        ("a tight battle suit armor costume with hero style", "a futuristic combat bodysuit costume"),
        ("ordinary casual clothes like a t-shirt", 'a business suit in an office in this scene', "a plain swimsuit or lingerie without futuristic armor"),
        0.070, 0.014,
    ),
    # look ----------------------------------------------------------------
    "long-hair": Concept(
        "long-hair",
        ("long hair flowing past the shoulders", "a person with long straight hair"),
        ("a person with very short hair", "a bald head"),
        0.060, 0.012, "hair_style",
    ),
    "short-hair": Concept(
        "short-hair",
        ("short hair cut above the shoulders", "a person with a short bob haircut", "a visible bob haircut ending by the chin"),
        ('long hair flowing past the shoulders in this scene', "a ponytail with long hair", "a full helmet hiding the head and hair", "a metal mask and a helmet covering the hair"),
        0.062, 0.013, "hair_style",
    ),
    "ponytail": Concept(
        "ponytail",
        ("hair tied in a ponytail at the back of the head", "a person with a single ponytail hairstyle"),
        ("loose hair hanging down", "very short cropped hair", "hair loose on both shoulders with no visible tie"),
        0.066, 0.014, "hair_style",
    ),
    "pigtails": Concept(
        "pigtails",
        ('a portrait of a woman wearing her hair in two bunches', 'a twin tails hairstyle with two hair ties', 'two long ponytails on either side of her face'),
        ('a single high ponytail', 'a woman with long flowing hair', 'a bob haircut'),
        0.068, 0.014, 'hair_style'
    ),
    "updo": Concept(
        "updo",
        ("hair styled up in a bun updo", "a person with hair tied up in a bun", "the back of a head with hair in a visible bun"),
        ("long hair hanging loose down the back", "short hair", "cropped frame with the head out of view", "only the torso is visible, no head"),
        0.066, 0.014, "hair_style",
    ),
    "red-lips": Concept(
        "red-lips",
        ("bright red lipstick on the lips", "a close up of red painted lips", "a face with visible lips wearing bright red lip color"),
        ("natural bare lips without lipstick", "pale colorless lips", "red clothing or a red background without visible lipstick", "a colorful superhero outfit with a face mask"),
        0.062, 0.014,
    ),
    "slim": Concept(
        "slim",
        ("a slim slender body figure", "a thin slender waist and arms"),
        ("a very large heavy body figure", "a loose bulky oversized coat"),
        0.058, 0.012,
    ),
    "full": Concept(
        "full",
        ("a full busty curvy body figure", "a voluptuous woman with full curves"),
        ("a very thin slim flat figure", "a small slender body without curves"),
        0.062, 0.012,
    ),
    # state ---------------------------------------------------------------
    "wet-hair": Concept(
        "wet-hair",
        ("wet hair glistening with water drops", "damp wet hair clinging to the head and neck"),
        ("dry fluffy clean hair", "a completely dry hairstyle"),
        0.055, 0.024,
    ),
    "wet": Concept(
        "wet",
        ("wet skin and clothes soaked with water", "a person glistening wet from water"),
        ("completely dry skin and dry clothing", "a dry indoor portrait"),
        0.058, 0.016,
    ),
    "clothed": Concept(
        "clothed",
        ("a fully clothed person wearing complete outfit", "a person dressed in full clothing covering the body"),
        ("a nude person with no clothes", "a person wearing only underwear"),
        0.055, 0.012, "dress_state",
    ),
    "half-off": Concept(
        "half-off",
        ("clothes half removed slipping off the shoulders", "a half undressed outfit pulled down"),
        ("a fully buttoned neat business outfit", "a completely nude person with no clothes"),
        0.060, 0.012, "dress_state",
    ),
    "bare": Concept(
        "bare",
        ("a nude person with bare skin and no clothes", "a fully naked body without clothing"),
        ("a fully clothed person in a suit", "a person in a thick sweater and pants"),
        0.065, 0.012, "dress_state",
    ),
    "unbuttoned": Concept(
        "unbuttoned",
        ("an unbuttoned shirt open at the chest", "a shirt with buttons undone revealing skin"),
        ("a buttoned up shirt fully closed", "a turtleneck sweater"),
        0.060, 0.014,
    ),
    "towel-cover": Concept(
        "towel-cover",
        ("a towel wrapped around the body covering the chest", "a person covered by a bath towel"),
        ("a nude person with nothing covering the body", "a fully dressed person in a suit"),
        0.060, 0.014,
    ),
    # action --------------------------------------------------------------
    "alone": Concept(
        "alone",
        ("a single person alone in the frame", "only one person standing in the picture"),
        ("two people together in the frame", "a group of many people together"),
        0.040, 0.014, "headcount",
    ),
    "pair": Concept(
        "pair",
        ("two people together in the frame as a couple", "a pair of people facing each other"),
        ('a single person alone in the frame in this scene', "a large crowd of many people"),
        0.045, 0.014, "headcount",
    ),
    "crowd": Concept(
        "crowd",
        ('a group photo with a large number of faces', 'a crowd of people in the background', 'three or more people in a group photo'),
        ('a closeup of one face', 'a portrait of a couple together', 'an empty room'),
        0.05, 0.015, 'headcount'
    ),
    "kiss": Concept(
        "kiss",
        ("two people kissing on the lips", "a close up of a couple kissing"),
        ("two people standing apart without touching", 'only one person visible without a crowd'),
        0.055, 0.014,
    ),
    "cuddle": Concept(
        "cuddle",
        ("two people hugging and cuddling closely", "a couple embracing with arms around each other"),
        ("a person standing alone far from others", "a formal handshake at a distance"),
        0.055, 0.014,
    ),
    "seated": Concept(
        "seated",
        ('a seated woman on the edge of a desk', 'a woman sitting on a bench or chair', 'a person sitting down with knees bent'),
        ('a person upright on their feet', 'a woman lying flat on a bed', 'someone walking outdoors'),
        0.04, 0.013, 'pose'
    ),
    "standing": Concept(
        "standing",
        ('a full length photo of a person on their feet', 'a woman standing next to furniture', 'a woman standing with straight legs'),
        ('a seated person on furniture', 'a woman lying on the floor', 'a seated person at a desk'),
        0.04, 0.013, 'pose'
    ),
    "lying": Concept(
        "lying",
        ("a person lying down on a bed or floor", "a lying pose with the body horizontal"),
        ("a person standing upright", "a person sitting in a chair"),
        0.040, 0.013, "pose",
    ),
    # angle ---------------------------------------------------------------
    "pov": Concept(
        "pov",
        ("a first person point of view shot looking down at the body", "a pov perspective seen from the camera wearer's eyes"),
        ("a third person view of someone from across the room", "a distant wide shot from the side"),
        0.050, 0.014,
    ),
    "mirror-selfie": Concept(
        "mirror-selfie",
        ('a photo with a visible smartphone camera screen showing the same person in the foreground', 'a mirror selfie taken while holding a smartphone'),
        ('a traditional studio portrait with an empty background', 'a phone lying flat on a desk', 'a landscape'),
        0.055, 0.015
    ),
    "close": Concept(
        "close",
        ("a close up portrait showing the face and shoulders", "a tight close shot filling the frame with the subject"),
        ("a distant full body shot of the whole room", "a wide landscape view with tiny subject", "a standing person visible from head to knees"),
        0.040, 0.012, "framing",
    ),
    "half-body": Concept(
        "half-body",
        ("a half body shot from the waist up", "a medium shot showing the upper body and torso", "a portrait framed from waist to head"),
        ("a full body shot from head to toe", "a distant wide shot showing a tiny figure", "a photograph of a face only"),
        0.040, 0.012, "framing",
    ),
    "full-body": Concept(
        "full-body",
        ("a full body shot showing head to toe", "a full length standing view including feet"),
        ("a close up face portrait only", "a half body shot cut at the waist"),
        0.045, 0.013, "framing",
    ),
    "wide": Concept(
        "wide",
        ("a wide shot showing the whole room and environment", "a distant wide angle scene with small figures"),
        ("a close up face portrait filling the frame", "a tight crop on the face only"),
        0.040, 0.012, "framing",
    ),
}

CONCEPTS.update({
    'deep-kiss': Concept('deep-kiss', ('a couple passionately french kissing in close up', 'two lovers tongue kissing with faces close together'), ('two people standing apart without kissing',), 0.075, 0.020),
    'caress': Concept('caress', ('hands intimately caressing a partner breast and bare skin', 'a lover gently stroking another person body skin'), ('a solo standing portrait with hands at sides',), 0.075, 0.020),
    'tease': Concept('tease', ('a seductive pose lifting a skirt to tease a partner', 'a woman teasingly pulling her lingerie strap'), ('a formal passport headshot with neutral expression',), 0.075, 0.020),
    'self': Concept('self', ('a solo woman masturbating on a bed with hand between thighs', 'a woman alone touching herself intimately between her legs'), ('a formal business meeting at a desk',), 0.075, 0.020),
    'oral': Concept('oral', ('a woman performing oral sex with her face close to a partner crotch', 'a close view of a blowjob between adult partners'), ('one person drinking coffee alone from a mug',), 0.075, 0.020),
    'chest': Concept('chest', ('paizuri sex with a penis pressed between breasts', 'a woman pressing her cleavage together for a titjob'), ('a flat empty tabletop with nothing on it',), 0.075, 0.020),
    'foot': Concept('foot', ('a footjob with bare feet pressed against a partner body', 'stockinged feet sensually stroking a partner in a footjob'), ('an empty ceiling with a single lamp',), 0.075, 0.020),
    'missionary': Concept('missionary', ('a couple having sex in missionary position face to face on a bed', 'one partner lying above the other in face to face missionary intercourse'), ('a single person walking on a sidewalk',), 0.075, 0.020),
    'riding': Concept('riding', ('a woman straddling her partner on top in cowgirl sex position', 'a couple having sex with the woman riding on top'), ('one person standing alone by a blank wall',), 0.075, 0.020),
    'behind': Concept('behind', ('a couple having doggy style sex from behind on hands and knees', 'a partner penetrates from behind while the other kneels'), ('a solo front portrait looking straight ahead',), 0.075, 0.020),
    'threesome': Concept('threesome', ('a threesome sex scene with one woman between two men on a bed', 'three adult partners intimately engaged in a sexual threesome'), ('a solo portrait of only one woman alone',), 0.075, 0.020),
    'bound': Concept('bound', ('wrists tied together with bondage rope in a restraint scene', 'adult wrists held in handcuffs as a bondage restraint'), ('a person waving both free hands outdoors',), 0.075, 0.020),
    'toys': Concept('toys', ('an adult vibrator sex toy held against a body', 'a sexual massager wand touching an adult body'), ('an empty kitchen counter without objects',), 0.075, 0.020),
})

for _term, _concept in CONCEPTS.items():
    if (_term != _concept.term or _term not in TERMS or _term in ACTIVE_ONLY | FIXED
            or not _concept.pos or not _concept.neg
            or (_concept.family and _concept.family not in _FAMILIES)):
        raise ValueError(f"invalid gallery concept {_term!r}")
if {TERMS[t].group for t in CONCEPTS} != set(GROUPS):
    raise ValueError("gallery concepts must cover every visual group")
if not set(CLASSICS) <= set(CONCEPTS):
    raise ValueError("gallery concepts must cover every classic theme")

_POS_PROMPTS = tuple(dict.fromkeys(p for c in CONCEPTS.values() for p in c.pos))
_NEG_PROMPTS = tuple(dict.fromkeys(p for c in CONCEPTS.values() for p in c.neg))
_ALL_PROMPTS = tuple(dict.fromkeys((*_POS_PROMPTS, *_NEG_PROMPTS)))
_POS_INDEX = {p: i for i, p in enumerate(_POS_PROMPTS)}
_NEG_INDEX = {p: i for i, p in enumerate(_NEG_PROMPTS)}
_CONCEPTS = tuple(
    (term, tuple(_POS_INDEX[p] for p in c.pos), tuple(_NEG_INDEX[p] for p in c.neg),
     c.min_pos, c.min_margin, c.family, TERMS[term].group)
    for term, c in CONCEPTS.items()
)

_TEXT_LOCK = threading.RLock()
_TEXT_CACHE: dict[tuple[int, str], dict[str, Any]] = {}


def _normalize(raw: Any):
    if raw is None or isinstance(raw, (str, bytes, bytearray, memoryview)):
        return None
    if np is not None:
        try:
            arr = np.asarray(raw, dtype=np.float32).reshape(-1)
        except (TypeError, ValueError):
            return None
        if arr.size == 0 or not np.isfinite(arr).all():
            return None
        norm = float(np.linalg.norm(arr))
        if not math.isfinite(norm) or norm < 1e-8:
            return None
        return (arr / norm).astype(np.float32)
    try:
        values = [float(x) for x in raw]
    except (TypeError, ValueError):
        return None
    if not values or not all(math.isfinite(x) for x in values):
        return None
    norm = math.sqrt(math.fsum(x * x for x in values))
    if norm < 1e-8:
        return None
    return [x / norm for x in values]


def _prompt_embeddings(engine: Any, active_space: str) -> dict[str, Any] | None:
    """Encode unique prompts in small chunks and cache normalized vectors per engine/space."""
    key = (id(engine), active_space)
    with _TEXT_LOCK:
        cache = _TEXT_CACHE.get(key)
        if cache is None:
            cache = {}
            if len(_TEXT_CACHE) >= _TEXT_CACHE_LIMIT:
                _TEXT_CACHE.pop(next(iter(_TEXT_CACHE)))
            _TEXT_CACHE[key] = cache
        missing = [p for p in _ALL_PROMPTS if p not in cache]
        if not missing:
            present = {p: cache.get(p) for p in _ALL_PROMPTS}
            return None if any(v is None for v in present.values()) else present
    encoder = getattr(engine, "encode_texts", None)
    if not callable(encoder):
        return None
    encoded: dict[str, Any] = {}
    for start in range(0, len(missing), _TEXT_CHUNK):
        chunk = missing[start:start + _TEXT_CHUNK]
        try:
            result = encoder(chunk)
        except Exception:
            return None
        if not isinstance(result, (list, tuple)) or len(result) != len(chunk):
            return None
        for prompt, raw in zip(chunk, result):
            vector = _normalize(raw)
            if vector is None:
                return None
            encoded[prompt] = vector
    with _TEXT_LOCK:
        cache = _TEXT_CACHE.get(key)
        if cache is None:
            cache = {}
            if len(_TEXT_CACHE) >= _TEXT_CACHE_LIMIT:
                _TEXT_CACHE.pop(next(iter(_TEXT_CACHE)))
            _TEXT_CACHE[key] = cache
        cache.update(encoded)
        present = {p: cache.get(p) for p in _ALL_PROMPTS}
        return None if any(v is None for v in present.values()) else present


def _select(passing: list[tuple[str, str, float, str]]) -> list[str]:
    chosen: list[tuple[str, str, float]] = []
    families: dict[str, list[tuple[str, str, float]]] = {}
    for term, group, margin, family in passing:
        if family:
            families.setdefault(family, []).append((term, group, margin))
        else:
            chosen.append((term, group, margin))
    for members in families.values():
        members.sort(key=lambda row: (-row[2], row[0]))
        if len(members) == 1 or members[0][2] - members[1][2] >= FAMILY_MARGIN:
            chosen.append(members[0])
    groups: dict[str, list[tuple[str, float]]] = {}
    for term, group, margin in chosen:
        groups.setdefault(group, []).append((term, margin))
    picked: list[str] = []
    for group, rows in groups.items():
        rows.sort(key=lambda row: (-row[1], row[0]))
        picked.extend(term for term, _ in rows[:GROUP_CAPS.get(group, 0)])
    if "bare" in picked:
        picked = [term for term in picked if term not in _BARE_CONFLICT]
    return picked


def _robust_stats(values) -> tuple[float, float]:
    med = float(np.median(values))
    mad = float(np.median(np.abs(values - med))) * 1.4826
    return med, max(mad, 0.008)


def reference_vector(space, blob, attr):
    """A visible, native distribution sample is never authority to label a picture."""
    if space not in (siglip_engine.MODEL, siglip_engine.MODEL_256) or not still_index.usable(attr):
        return
    if "content_sha256" in attr or "semantic_proof" in attr:
        record = archive.recorded("", "", space, blob, attr)
        if not record or record.vector_sha256 != hashlib.sha256(blob).hexdigest():
            return
    # Before per-picture proofs existed, the versioned model ID still identified
    # a distribution. Use only the aggregate median and MAD, never match by it.
    return similarity._vector(space, blob)


def baseline(engine, space, rows):
    """Only trusted, visible reference rows. The items being scored never form a batch baseline."""
    if np is None or len(rows) < _DEBIAS_MIN_BATCH:
        return {}
    table = _prompt_embeddings(engine, space)
    if not table:
        return {}
    mat = np.asarray(rows, dtype=np.float32)
    pos = mat @ np.asarray([table[p] for p in _POS_PROMPTS], dtype=np.float32).T
    neg = mat @ np.asarray([table[p] for p in _NEG_PROMPTS], dtype=np.float32).T
    stats = {}
    for term, pi, ni, *_ in _CONCEPTS:
        best = pos[:, pi].max(axis=1)
        stats[term] = [float(x) for x in (*_robust_stats(best), *_robust_stats(best-neg[:, ni].max(axis=1)))]
    return stats


def _db_reference_baseline(db, engine, space):
    sample = []
    with db.user_db() as conn:
        if conn.execute("SELECT count(*) FROM still_embeddings WHERE model=?", (space,)).fetchone()[0] < _DEBIAS_MIN_BATCH:
            return {}
        rows = conn.execute(
            "SELECT e.canonical_key,e.still_ref,e.vector_blob,a.attrs_json FROM still_embeddings e JOIN still_attrs a "
            "USING(canonical_key,still_ref) WHERE e.model=? ORDER BY e.canonical_key,e.still_ref LIMIT 4096", (space,))
        for _, _, blob, raw in rows:
            try:
                vec = reference_vector(space, blob, json.loads(raw))
            except (TypeError, ValueError, AttributeError):
                continue
            if vec is not None:
                sample.append(vec)
            if len(sample) >= 1536:
                break
    return baseline(engine, space, sample)


def _score(engine: Any, active_space: str, vectors: list[Any], reference=None) -> list[list[str]] | None:
    if not len(vectors):
        return []
    embedded = _prompt_embeddings(engine, active_space)
    if not embedded or any(len(v) != len(vectors[0]) for v in vectors):
        return None
    if any(len(embedded[p]) != len(vectors[0]) for p in _ALL_PROMPTS):
        return None
    if np is not None:
        try:
            # Same reduction order even for a final one-picture slice.
            sims = np.einsum("ij,kj->ik", np.asarray(vectors, dtype=np.float32),
                             np.asarray([embedded[p] for p in _ALL_PROMPTS], dtype=np.float32))
        except (ValueError, TypeError):
            return None
    else:
        sims = ([math.fsum(float(a)*float(b) for a, b in zip(v, embedded[p]))
                 for p in _ALL_PROMPTS] for v in vectors)
    results = []
    for row in sims:
        scores = dict(zip(_ALL_PROMPTS, map(float, row)))
        passing = []
        for term, c in CONCEPTS.items():
            positive = sorted((scores[p] for p in dict.fromkeys(c.pos)), reverse=True)
            best, runner = positive[0], positive[1] if len(positive) > 1 else -math.inf
            negative = max(scores[p] for p in c.neg)
            margin = best - negative
            if not (best >= c.min_pos and margin >= c.min_margin):
                continue
            double = runner >= c.min_pos and runner-negative >= c.min_margin
            stats = (reference or {}).get(term)
            # Common poses and headcounts are not rare outliers in a still library.
            # Require an independent prompt and a clear lead over hard negatives.
            strong = (c.family == "pose" and best >= .055 and runner >= .040
                      and margin >= .020 and runner > negative)
            strong |= (c.family == "headcount" and best >= .055 and runner >= .045
                       and margin >= (.035 if term == "alone" else .020) and runner >= negative+.005)
            strong |= term == "uniform" and runner >= .060 and margin >= .025
            if term == "outdoors":
                if best < .045 or runner < .030:
                    continue
                strong |= margin >= .025 and runner >= negative+.010
            if term == "close" and best < .080:
                continue
            if stats and not strong:
                a, b, d, e = stats
                zp, zm = (best-a)/b, (margin-d)/e
                clear = zp >= _DEBIAS_Z_POS and zm >= _DEBIAS_Z_MARGIN
                if double and c.family in ("pose", "scene_place", "headcount"):
                    clear |= min(zp, zm) >= 1.35 and zp+zm >= 3.35
                if double and c.family != "framing":
                    clear |= min(zp, zm) >= 1.50 and zp+zm >= 3.70
                if not clear or margin-d < _DEBIAS_MIN_CENTERED_MARGIN:
                    continue
                if term == "standing" and zp < 2 and runner < .08:
                    continue
            elif not strong and (best < .09 or margin < .03 or (not double and (best < .25 or margin < .10))):
                continue
            if term in ("white-shirt", "mirror-selfie", "fishnets", "effects") and (not double or runner < .75*best):
                continue
            if term == "mirror-selfie" and runner < .07:
                continue
            if term == "white-shirt" and runner < .065:
                continue
            passing.append((term, TERMS[term].group, margin, c.family))
        results.append(_select(passing))
    return results


def _active_engine(vision: Any):
    engine = getattr(vision, "local_encoder", None) if vision is not None else None
    if engine is None:
        return None, ""
    settings = getattr(vision, "get_vision_engine_settings", None)
    if callable(settings):
        try:
            if not settings().get("enabled", True):
                return None, ""
        except Exception:
            return None, ""
    sync = getattr(engine, "_sync_model", None)
    if callable(sync):
        try:
            sync()
        except Exception:
            return None, ""
    try:
        model = str(getattr(engine, "model_id", "") or "")
    except Exception:
        return None, ""
    active = archive.space(model) if model else ""
    if not active:
        return None, ""
    return engine, active


def _result(ok: bool, space: str, *, scanned: int = 0, tagged: int = 0, labeled: int = 0,
            skipped: int = 0, remaining: int = 0, reason: str = "") -> dict[str, Any]:
    return {"ok": ok, "space": space, "scanned": scanned, "tagged": tagged, "labeled": labeled,
            "skipped": skipped, "remaining": remaining, "reason": reason}


def _first_verified(previous: Any) -> int:
    if isinstance(previous, dict):
        value = previous.get("first_verified")
        if type(value) is int and value > 0:
            return value
    return int(time.time())


def tag_existing_stills(ctx: Any = None, *, db: Any = None, vision: Any = None,
                        assets_dir: Any = None, limit: int = 500, force: bool = False,
                        stop_event: threading.Event | None = None, review: bool = False, owner: Any = None,
                        canonical_keys: list[str] | set[str] | None = None) -> dict[str, Any]:
    """Tag existing stills from already stored vectors without encoding any image."""
    if ctx is not None:
        if db is None:
            db = getattr(ctx, "db", None)
        if vision is None:
            vision = getattr(ctx, "vision", None)
        if assets_dir is None:
            assets_dir = getattr(getattr(ctx, "settings", None), "assets_dir", None)
    if assets_dir is None and vision is not None:
        assets_dir = getattr(vision, "assets_dir", None)
    engine, active_space = _active_engine(vision)
    if engine is None or not active_space or db is None or assets_dir is None:
        return _result(False, active_space, reason=_NOT_READY)

    root = Path(assets_dir).absolute()
    _, clouds = get_cloud_mount_scope(db)
    if is_path_on_cloud_mount(root, clouds) or root.is_symlink() or root.resolve() != root:
        return _result(True, active_space)

    current: dict[str, set[str]] = {}
    if review:
        if ctx is None or owner is None or owner.role != "admin":
            return _result(False, active_space, reason="请用管理员账号重新打开。")
        membership = library._scope(ctx, owner), db.version(*library._MEMBERSHIP)
        visible = library.visible(ctx, owner, membership=membership)
        for photo in visible.values():
            if photo.indexed:
                current.setdefault(photo.key, set()).add(photo.original)
    else:
        with db.user_db() as conn:
            keys = [str(row[0]) for row in conn.execute(
                "SELECT DISTINCT canonical_key FROM still_embeddings" +
                (" WHERE canonical_key IN (SELECT value FROM json_each(?))" if canonical_keys is not None else ""),
                (json.dumps(list(canonical_keys)),) if canonical_keys is not None else ())]
        with db.catalog_db() as conn:
            for key, raw in conn.execute(
                    "SELECT canonical_key, extrafanart_json FROM catalog_items "
                    "WHERE canonical_key IN (SELECT value FROM json_each(?)) "
                    "AND extrafanart_json NOT IN ('', '[]')", (json.dumps(keys),)):
                refs = set(still_refs(str(raw or "")))
                if refs:
                    current[str(key)] = refs

    limit = max(0, int(limit))
    scanned = skipped = remaining = 0
    other_space = False
    if review:
        limit = min(limit, 192)
    # Bound memory by the caller's batch size. New works get a turn before
    # the next picture of a work already represented in the batch.
    queue = []
    depth = {}
    represented = set()
    folders: set[Any] = set()
    seen: set[tuple[str, str]] = set()
    with db.user_db() as conn:
        # Distribute the first pass across still-unrepresented works.
        # This hint affects order only. Every image must pass its own checks.
        represented.update(key for key, in conn.execute(
            "SELECT DISTINCT canonical_key FROM still_attrs WHERE "
            "json_extract(CASE WHEN json_valid(attrs_json) THEN attrs_json ELSE '{}' END,"
            "'$.gallery_v1.method')='verified_still'"))
        rows = conn.execute(
            "SELECT e.canonical_key, e.still_ref, e.model, e.vector_blob, e.updated_at, a.attrs_json "
            "FROM still_embeddings e LEFT JOIN still_attrs a "
            "ON a.canonical_key=e.canonical_key AND a.still_ref=e.still_ref "
            + ("WHERE e.canonical_key IN (SELECT value FROM json_each(?)) " if not review and canonical_keys is not None else "")
            + ("ORDER BY (json_extract(CASE WHEN json_valid(a.attrs_json) THEN a.attrs_json ELSE '{}' END,"
               "'$.gallery_v1.method') IS NOT NULL),"
               "row_number() OVER (PARTITION BY e.canonical_key ORDER BY e.still_ref),"
               "e.canonical_key, e.still_ref" if review else "ORDER BY e.canonical_key, e.still_ref"),
            (json.dumps(list(canonical_keys)),) if not review and canonical_keys is not None else ()
        )
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            chunk = rows.fetchmany(256)
            if not chunk:
                break
            for key, ref, model, blob, emb_updated_at, attrs_raw in chunk:
                key = str(key or "")
                ref = str(ref or "")
                if key not in current:
                    continue
                if archive.space(str(model or "")) != active_space:
                    if review and archive.space(str(model or "")):
                        other_space = True
                    continue
                if not attrs_raw:
                    continue
                try:
                    attr_data = json.loads(attrs_raw)
                except (TypeError, ValueError):
                    continue
                if not isinstance(attr_data, dict):
                    continue
                previous = attr_data.get("gallery_v1")
                if review and previous is not None:
                    # Only revisit machine output. Do not replace edits, newer
                    # policies or proofs in another model's coordinate system.
                    if (not isinstance(previous, dict) or previous.get("method") != "verified_still"
                            or previous.get("ver") not in (2, TAGGER_VER)
                            or previous.get("model") != active_space
                            or previous.get("policy", 0) not in (0, 1, 2, 3)):
                        skipped += 1
                        continue
                original = still_index.resolve(ref, attr_data, current[key])
                if not original or not still_index.usable(attr_data):
                    continue
                if (key, original) in seen:
                    continue
                # Never hash an entire library to refresh a small selection.
                if review and len(queue) >= limit:
                    remaining += 1
                    continue
                location = library._picture(root, original, clouds, folders)
                if not location:
                    continue
                path, stamp = location
                attributes = str(attr_data.get("content_sha256") or "")
                if attributes:
                    proof = attr_data.get("semantic_proof")
                    if (not isinstance(proof, dict) or proof.get("model") != model
                            or proof.get("image") != attributes or not isinstance(blob, bytes)
                            or proof.get("digest") != hashlib.sha256(blob).hexdigest()):
                        continue
                if not library._current_at(stamp, emb_updated_at):
                    continue
                vector = similarity._vector(active_space, blob)
                if vector is None:
                    continue
                try:
                    sha = library._sha(path, stamp)
                except (OSError, ValueError, RuntimeError):
                    continue
                if attributes and attributes != sha:
                    continue
                seen.add((key, original))
                scanned += 1
                previous = attr_data.get("gallery_v1")
                valid = (isinstance(previous, dict) and previous.get("method") == "verified_still"
                         and previous.get("sha256") == sha and previous.get("model") == active_space)
                # A policy upgrade is not permission to rewrite the previous collection.
                if review and previous is not None and not valid:
                    skipped += 1
                    continue
                if valid and not force and not review and previous.get("ver") in (2, TAGGER_VER):
                    skipped += 1
                    continue
                bucket = (key, valid)
                turn = depth.get(bucket, 0)
                depth[bucket] = turn + 1
                priority = (-int(valid), -turn, -int(key in represented), -scanned)
                item = {"key": key, "ref": ref, "vector": vector, "sha": sha,
                        "model": model, "blob": blob, "when": emb_updated_at,
                        "attrs": attrs_raw, "path": path, "stamp": stamp,
                        "first_verified": _first_verified(previous if valid else None)}
                if len(queue) < limit:
                    heapq.heappush(queue, (priority, item))
                else:
                    remaining += 1
                    heapq.heappushpop(queue, (priority, item))

    pending = [item for _, item in sorted(queue, reverse=True)]
    if stop_event is not None and stop_event.is_set():
        return _result(True, active_space, scanned=scanned, skipped=skipped, remaining=remaining + len(pending))

    tagged = labeled = 0
    if pending:
        vectors = [item["vector"] for item in pending]
        reference = {} if review else _db_reference_baseline(db, engine, active_space)
        scored = (review_scores(db, engine, active_space, vectors, visible) if review
                  else _score(engine, active_space, vectors, reference=reference) if reference
                  else _score(engine, active_space, vectors))
        if scored is None or len(scored) != len(pending) or (review and _active_engine(vision)[1] != active_space):
            return _result(False, active_space, scanned=scanned, skipped=skipped,
                           remaining=remaining + len(pending), reason=_NOT_READY)
        updated_at = datetime.now(timezone.utc).isoformat()
        updates = []
        for item, selected in zip(pending, scored):
            try:
                if library._stamp(item["path"].lstat()) != item["stamp"]:
                    skipped += 1
                    continue
            except OSError:
                skipped += 1
                continue
            labels = sorted(t for t in selected if not TERMS[t].person)
            people = sorted(t for t in selected if TERMS[t].person)
            proof = {
                "method": "verified_still",
                "sha256": item["sha"],
                "model": active_space,
                "ver": TAGGER_VER,
                "policy": POLICY,
                "labels": labels,
                "subjects": [people] if people else [],
                "subject_scope": "frame",
                "first_verified": item["first_verified"],
            }
            patch = {"gallery_v1": proof}
            if review:
                prior = json.loads(item["attrs"]).get("gallery_v1")
                if prior:
                    patch["gallery_previous"] = prior
            payload = json.dumps(patch, ensure_ascii=False)
            updates.append((item, payload, bool(labels or people)))
        if stop_event is not None and stop_event.is_set():
            return _result(True, active_space, scanned=scanned, skipped=skipped,
                           remaining=remaining + len(updates))
        if review:
            library.check_access(ctx, owner, membership)
        with db.user_db() as conn:
            if review:
                conn.execute("BEGIN IMMEDIATE")
                if not conn.execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0",
                                    (owner.user_id,)).fetchone():
                    return _result(False, active_space, reason="请用管理员账号重新打开。")
            # Scoring runs outside a write lock. A newer review, a replaced
            # vector or a removed picture wins over this in-flight batch.
            for index, (item, payload, has_labels) in enumerate(updates):
                if stop_event is not None and stop_event.is_set():
                    remaining += len(updates) - index
                    break
                if review:
                    try:
                        if library._stamp(item["path"].lstat()) != item["stamp"]:
                            skipped += 1
                            continue
                    except OSError:
                        skipped += 1
                        continue
                affected = conn.execute(
                    "UPDATE still_attrs SET attrs_json=json_patch(attrs_json, ?), updated_at=? "
                    "WHERE canonical_key=? AND still_ref=? AND attrs_json=? "
                    "AND EXISTS (SELECT 1 FROM still_embeddings e WHERE e.canonical_key=still_attrs.canonical_key "
                    "AND e.still_ref=still_attrs.still_ref AND e.model=? AND e.updated_at=? AND e.vector_blob=?)",
                    (payload, updated_at, item["key"], item["ref"], item["attrs"],
                     item["model"], item["when"], item["blob"]),
                ).rowcount
                if affected:
                    tagged += 1
                    labeled += int(has_labels)
                else:
                    skipped += 1
        if tagged and vision is not None:
            try:
                vision._picture_observations = None
                vision._picture_neighbours = None
            except Exception:
                pass
    result = _result(True, active_space, scanned=scanned, tagged=tagged, labeled=labeled,
                     skipped=skipped, remaining=remaining)
    if review:
        result["other_space"] = other_space
    return result


def upgrade_outdated_policy(ctx: Any, batch_size: int = 512, max_batches: int = 200) -> int:
    """Re-score verified machine proofs from existing vectors, preserving other marks."""
    engine, space = _active_engine(getattr(ctx, "vision", None))
    if engine is None or not space or batch_size <= 0 or max_batches <= 0:
        return 0
    db = ctx.db
    reference = None
    cursor = ("", "")
    changed = 0
    for batch in range(max_batches):
        with db.user_db() as conn:
            rows = conn.execute(
                "SELECT e.canonical_key,e.still_ref,e.model,e.vector_blob,e.updated_at,a.attrs_json "
                "FROM still_embeddings e JOIN still_attrs a USING(canonical_key,still_ref) "
                "WHERE e.model=? AND (e.canonical_key>? OR (e.canonical_key=? AND e.still_ref>?)) "
                "AND json_valid(a.attrs_json) AND json_extract(a.attrs_json,'$.gallery_v1.method')='verified_still' "
                "AND COALESCE(json_extract(a.attrs_json,'$.gallery_v1.policy'),0) < ? "
                "ORDER BY e.canonical_key,e.still_ref LIMIT ?",
                (space, cursor[0], cursor[0], cursor[1], POLICY, batch_size)).fetchall()
        if not rows:
            break
        cursor = (rows[-1][0], rows[-1][1])
        pending = []
        for key, ref, model, blob, when, raw in rows:
            try:
                attrs = json.loads(raw)
                proof = attrs.get("gallery_v1")
                if (not isinstance(proof, dict) or proof.get("method") != "verified_still"
                        or proof.get("model") != space or proof.get("ver") not in (2, TAGGER_VER)
                        or not proof.get("sha256")):
                    continue
                if attrs.get("content_sha256") and attrs["content_sha256"] != proof["sha256"]:
                    continue
                vector = reference_vector(space, blob, attrs)
                if vector is not None:
                    pending.append((key, ref, model, blob, when, raw, proof, vector))
            except (TypeError, ValueError, AttributeError):
                continue
        if pending:
            # Building the reference encodes the entire prompt set on a cold
            # server. Only a batch with valid proofs to upgrade needs it.
            if reference is None:
                reference = _db_reference_baseline(db, engine, space)
            scores = _score(engine, space, [item[-1] for item in pending], reference=reference)
            if scores is None or len(scores) != len(pending) or _active_engine(ctx.vision)[1] != space:
                break
            with db.user_db() as conn:
                for item, selected in zip(pending, scores):
                    key, ref, model, blob, when, raw, old, _ = item
                    proof = dict(old, ver=TAGGER_VER, policy=POLICY,
                                 labels=sorted(t for t in selected if not TERMS[t].person),
                                 subjects=[sorted(t for t in selected if TERMS[t].person)] if any(TERMS[t].person for t in selected) else [],
                                 subject_scope="frame")
                    changed += conn.execute(
                        "UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.gallery_v1',json(?)), updated_at=? "
                        "WHERE canonical_key=? AND still_ref=? AND attrs_json=? "
                        "AND EXISTS (SELECT 1 FROM still_embeddings e WHERE e.canonical_key=still_attrs.canonical_key "
                        "AND e.still_ref=still_attrs.still_ref AND e.model=? AND e.updated_at=? AND e.vector_blob=?)",
                        (json.dumps(proof, ensure_ascii=False), datetime.now(timezone.utc).isoformat(),
                         key, ref, raw, model, when, blob)).rowcount
        if len(rows) < batch_size:
            break
        time.sleep(.05)
    if changed:
        ctx.vision._picture_observations = None
        ctx.vision._picture_neighbours = None
    return changed


def review_scores(db, engine, space, vectors, visible):
    eligible = {(p.key, p.vector_ref): p for p in visible.values() if p.indexed}
    sample = []
    with db.user_db() as conn:
        rows = conn.execute(
            "SELECT e.canonical_key,e.still_ref,e.vector_blob,a.attrs_json FROM still_embeddings e JOIN still_attrs a "
            "USING(canonical_key,still_ref) WHERE e.model=? ORDER BY e.canonical_key,e.still_ref LIMIT 4096",
            (space,))
        for key, ref, blob, raw in rows:
            photo = eligible.get((key, ref))
            if photo is None or photo.stale_vector:
                continue
            try:
                attr = json.loads(raw)
                if photo.original != ref:
                    continue
                vec = reference_vector(space, blob, attr)
            except (TypeError, ValueError, AttributeError):
                continue
            if vec is not None:
                sample.append(vec)
            if len(sample) >= 1536:
                break
    ref = baseline(engine, space, sample)
    return _score(engine, space, vectors, ref) if ref else _score(engine, space, vectors)


def review_existing(ctx, owner, limit):
    with ctx.vision.gallery_review_slot() as granted:
        if not granted:
            return _result(False, "", reason="已有一批正在核对或预热，请稍后再看。")
        return tag_existing_stills(ctx, limit=limit, review=True, owner=owner)
