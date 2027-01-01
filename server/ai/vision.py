"""Still Vision Intelligence, Optional Multimodal ML Container Client, Visual Channels, Actor Wardrobe & Blindbox.

Design invariants (M3 P0-2):
  - ZERO process-salted `hash()` fake vectors.
  - When an optional external multimodal ML container (`ml_base_url`: Immich ML / OpenAI-compatible `/v1/embeddings`)
    is configured, computes and stores real L2-normalized float32 CLIP/SigLIP image & text embeddings.
  - In zero-ML degraded mode (no `ml_base_url`), uses strict deterministic keyword/tag/mood matching so unrelated
    or empty-shell films (e.g. `REMUX-303`) ALWAYS score 0.0 and are NEVER falsely recalled.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import math
import re
import struct
import io
import os
import time
import threading
import urllib.parse
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, wait
from PIL import Image, ImageOps
from server.cache import TTLCache
from server.media import wardrobe_portrait
from server.ai import siglip_engine as siglip, still_index
from server.ai.siglip_models import ModelStore
from server.media.image_proxy import ALLOWED_IMAGE_EXTS, is_safe_public_url, referer_for_url

from pathlib import Path
from random import shuffle as _shuffle_stills
from typing import Any, Callable

import httpx

from server.ai.palette import PaletteService, classify_palette_mood
from server.config import ProxyRouter, mask_secret
from server.ai.idle import idle_stats
from server.db.connection import DatabaseManager, utc_now_iso
from server.db.text_norm import norm_query
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount


def _wardrobe_with_covers(entries):
    result = []
    for entry in entries:
        cover = entry.get("cover")
        if not isinstance(cover, str) or not cover.strip():
            cover = next((str(s.get("portrait_url") or s.get("url") or "").strip()
                          for s in entry.get("stills", [])
                          if isinstance(s, dict) and str(s.get("portrait_url") or s.get("url") or "").strip()), "")
        if cover:
            entry["cover"] = cover
            result.append(entry)
    return result

# 16 curated preset Visual Channels (DESIGN_AI_EXPERIENCE.md §5.3)
PRESET_VISUAL_CHANNELS: list[dict[str, Any]] = [
    {"id": "stockings", "name": "黑丝与高跟", "keywords": ["黑丝", "丝袜", "パンスト", "美腿", "高跟"], "mood": "rose", "color": "#D95382", "vtags": ["dark"], "styles": ["暗调胶片", "霓虹夜景"]},
    {"id": "glasses_ol", "name": "眼镜与白衬衫", "keywords": ["眼镜", "眼鏡", "白衬衫", "职场", "OL", "女教师", "女秘书"], "mood": "cool", "color": "#5B8DEF", "vtags": ["cool", "bright"], "styles": ["清冷通勤", "纯白极简"]},
    {"id": "warm_home", "name": "暖光居家", "keywords": ["人妻", "居家", "温柔", "治愈", "新婚", "家庭"], "mood": "warm", "color": "#E69A53", "vtags": ["warm"], "styles": ["暖光居家", "复古暖调"]},
    {"id": "neon_night", "name": "霓虹夜景", "keywords": ["夜", "酒店", "旅馆", "出差", "约会"], "mood": "neon", "color": "#A855F7", "vtags": ["neon", "dark"], "styles": ["霓虹夜景", "暗调胶片"]},
    {"id": "school_uniform", "name": "制服校园", "keywords": ["制服", "学生", "大学生", "校园", "清纯", "JK", "水手服"], "mood": "cool", "color": "#38BDF8", "vtags": ["bright"], "styles": ["日系柔光", "纯白极简"]},
    {"id": "yukata_kimono", "name": "浴衣与和服", "keywords": ["和服", "浴衣", "温泉", "着物", "古风", "旅館"], "mood": "warm", "color": "#F59E0B", "vtags": ["warm", "vivid"], "styles": ["复古暖调", "暖光居家"]},
    {"id": "maid_cos", "name": "女仆与侍奉", "keywords": ["女仆", "メイド", "角色扮演", "COS", "兔女郎", "旗袍"], "mood": "rose", "color": "#EC4899", "vtags": ["vivid"], "styles": ["高饱和艳丽"]},
    {"id": "tokusatsu_suit", "name": "特摄与战衣", "keywords": ["特摄", "战衣破坏", "战斗堕落", "漆皮长靴", "面罩战损", "GIGA", "皮衣", "紧身衣"], "mood": "neon", "color": "#8B5CF6", "vtags": ["dark", "vivid"], "styles": ["暗调胶片", "霓虹夜景"]},
    {"id": "slender_grace", "name": "纤细高挑美学", "keywords": ["纤细", "高挑", "美腿", "美乳", "美少女", "模特"], "mood": "rose", "color": "#F472B6", "vtags": ["bright"], "styles": ["日系柔光"]},
    {"id": "rain_wet", "name": "湿身与雨夜", "keywords": ["雨", "湿", "汗", "温泉", "潮吹", "水着", "泳装"], "mood": "cool", "color": "#06B6D4", "vtags": ["cool"], "styles": ["清冷通勤", "暗调胶片"]},
    {"id": "drama_tension", "name": "禁忌戏剧张力", "keywords": ["剧情", "NTR", "隐瞒", "反转", "禁忌", "出轨"], "mood": "neon", "color": "#EF4444", "vtags": ["dark"], "styles": ["暗调胶片", "复古暖调"]},
    {"id": "sweet_romance", "name": "纯爱高甜特写", "keywords": ["纯爱", "约会", "甜", "单体作品", "美少女", "恋人"], "mood": "warm", "color": "#FB7185", "vtags": ["bright", "warm"], "styles": ["日系柔光", "暖光居家"]},
    {"id": "sport_active", "name": "运动与活力", "keywords": ["运动", "健身", "竞泳", "泳装", "汗", "体操服", "瑜伽"], "mood": "cool", "color": "#10B981", "vtags": ["vivid", "bright"], "styles": ["高饱和艳丽", "日系柔光"]},
    {"id": "mature_elegance", "name": "熟韵与礼服", "keywords": ["人妻", "熟女", "痴女", "女上司", "礼服", "婚纱", "晚礼服"], "mood": "rose", "color": "#C084FC", "vtags": ["warm", "dark"], "styles": ["复古暖调", "暗调胶片"]},
    {"id": "jp_softlight", "name": "日系柔光氛围", "keywords": ["清纯", "美少女", "写真", "纯爱", "白衬衫", "日常"], "mood": "warm", "color": "#FDE68A", "vtags": ["bright"], "styles": ["日系柔光", "纯白极简"]},
    {"id": "dark_cinema", "name": "暗调电影胶片", "keywords": ["搜查官", "夜", "剧情", "黑丝", "酒吧", "神秘"], "mood": "neon", "color": "#6366F1", "vtags": ["dark"], "styles": ["暗调胶片", "霓虹夜景"]},
]

WARDROBE_PROFILES: list[dict] = [
    {"key": "ol", "name": "职场 OL", "tags": ["OL", "女上司", "秘书", "秘書", "女社长", "女社長", "オフィス", "スーツ", "职业装", "スーツ・制服", "女白领", "女职员", "礼仪小姐", "上班族", "办公室"], "title_kw": ["OL", "女上司", "秘书", "秘書", "女社長", "スーツ", "职业装", "职场", "礼仪小姐"], "visual": "cool_clean"},
    {"key": "student", "name": "清纯制服", "tags": ["女子校生", "高中女生", "女高中生", "制服", "JK", "水手服", "校服", "学生服", "セーラー服", "ブレザー", "女学生", "学生妹", "制服诱惑"], "title_kw": ["女子校生", "高中女生", "女高中生", "JK", "水手服", "セーラー服", "制服", "校服", "学生服", "学生妹"], "visual": "bright"},
    {"key": "glasses", "name": "眼镜知性", "tags": ["眼镜", "眼鏡", "メガネ", "めがね", "眼镜娘", "眼镜美女"], "title_kw": ["眼镜", "眼鏡", "メガネ", "めがね"], "visual": "clean"},
    {"key": "kimono", "name": "和服浴衣", "tags": ["和服", "浴衣", "着物", "和装", "振袖", "和服・浴衣"], "title_kw": ["和服", "浴衣", "着物", "和装", "振袖"], "visual": "warm"},
    {"key": "stockings", "name": "黑丝高跟", "tags": ["黑丝", "丝袜", "パンスト", "ストッキング", "タイツ", "网袜", "ニーハイ", "连裤袜", "过膝袜", "长筒袜", "白丝", "肉丝", "高跟鞋", "ピンヒール", "恋腿癖"], "title_kw": ["黑丝", "パンスト", "ストッキング", "丝袜", "タイツ", "连裤袜", "过膝袜", "ニーハイ", "高跟鞋"], "visual": "dark_mood"},
    {"key": "nurse", "name": "白衣护士", "tags": ["护士", "ナース", "白衣", "女医", "女医生", "看護婦", "看护", "看护师", "白衣天使"], "title_kw": ["护士", "ナース", "女医", "看護婦", "白衣天使"], "visual": "bright"},
    {"key": "teacher", "name": "女教师", "tags": ["女教师", "女教師", "家庭教师", "家庭教師", "塾講師", "女老师", "班主任"], "title_kw": ["女教师", "女教師", "家庭教師", "家庭教师", "女老师", "班主任"], "visual": "clean"},
    {"key": "wife", "name": "人妻居家", "tags": ["人妻", "若妻", "新婚", "主妇", "主婦", "家政妇", "家政婦", "围裙", "エプロン", "人妻・主婦", "白天出轨"], "title_kw": ["围裙", "エプロン", "家政婦", "家政妇", "主妇", "主婦", "新婚", "人妻", "若妻"], "visual": "warm"},
    {"key": "sport", "name": "运动活力", "tags": ["体操服", "ブルマ", "競泳", "スクール水着", "死库水", "瑜伽", "ヨガ", "运动装", "スポーツウェア", "网球", "健身", "ジム", "运动少女", "拉拉队", "チアガール"], "title_kw": ["体操服", "ブルマ", "競泳", "スクール水着", "死库水", "瑜伽", "ヨガ", "运动装", "健身", "拉拉队"], "visual": "vivid"},
    {"key": "detective", "name": "搜查特工", "tags": ["搜查官", "捜査官", "潜入捜査官", "女警", "ミニスカポリス", "特工", "女间谍", "スパイ", "警官", "秘密捜査官"], "title_kw": ["搜查官", "捜査官", "女警", "特工", "ポリス"], "visual": "dark_mood"},
    {"key": "maid", "name": "女仆侍奉", "tags": ["女仆", "メイド", "メイド服", "女佣", "ウェイトレス", "女服务员", "女侍"], "title_kw": ["女仆", "メイド", "メイド服", "ウェイトレス"], "visual": "vivid"},
    {"key": "swim", "name": "泳装假日", "tags": ["泳装", "水着", "比基尼", "ビキニ", "泳池", "プール", "海滩", "ビーチ", "泳衣"], "title_kw": ["泳装", "水着", "比基尼", "ビキニ", "泳衣"], "visual": "bright", "relaxed_skin": True},
    {"key": "bunny", "name": "兔女郎派对", "tags": ["兔女郎", "バニーガール", "バニー", "陪酒", "キャバ嬢", "バニーちゃん"], "title_kw": ["兔女郎", "バニーガール", "バニー", "キャバ嬢"], "visual": "dark_mood"},
    {"key": "stewardess", "name": "空姐制服", "tags": ["空姐", "CA", "スチュワーデス", "キャビンアテンダント", "客室乗務員", "乘务员", "空乘"], "title_kw": ["空姐", "スチュワーデス", "キャビンアテンダント", "客室乗務員", "空乘"], "visual": "cool_clean"},
    {"key": "qipao", "name": "旗袍华服", "tags": ["旗袍", "チャイナドレス", "チャイナ", "中国服", "汉服"], "title_kw": ["旗袍", "チャイナドレス", "チャイナ", "汉服"], "visual": "vivid"},
    {"key": "dress", "name": "婚纱礼服", "tags": ["婚纱", "ウェディング", "花嫁", "礼服", "ドレス", "晚礼服"], "title_kw": ["婚纱", "ウェディング", "花嫁", "礼服", "ドレス", "晚礼服"], "visual": "bright"},
    {"key": "gyaru", "name": "辣妹潮搭", "tags": ["辣妹", "ギャル", "黒ギャル", "白ギャル", "赛车女郎", "レースクイーン", "豹纹", "辣妹装"], "title_kw": ["辣妹", "ギャル", "レースクイーン", "赛车女郎", "豹纹"], "visual": "vivid"},
    {"key": "shrine", "name": "巫女修女", "tags": ["巫女", "修女", "シスター"], "title_kw": ["巫女", "修女", "シスター"], "visual": "clean"},
    {"key": "catsuit", "name": "紧身战衣", "tags": ["皮衣", "ボンテージ", "ラバー", "キャットスーツ", "特摄", "ヒロイン", "战衣", "紧身衣", "レオタード", "漆皮", "乳胶"], "title_kw": ["ボンテージ", "キャットスーツ", "ヒロイン", "战衣", "皮衣", "紧身衣", "特摄", "乳胶"], "visual": "dark_mood"},
    {"key": "lingerie", "name": "蕾丝居家", "tags": ["ランジェリー", "ネグリジェ", "下着", "内衣", "蕾丝", "睡衣", "情趣内衣", "吊带", "丝质睡衣", "性感内衣", "透视"], "title_kw": ["ランジェリー", "ネグリジェ", "下着", "内衣", "蕾丝", "睡衣"], "visual": "warm", "relaxed_skin": True},
    {"key": "casual", "name": "约会私服", "tags": ["私服", "连衣裙", "ワンピース", "针织", "毛衣", "ニット"], "title_kw": ["私服", "连衣裙", "ワンピース", "针织", "毛衣", "ニット"], "visual": "warm"},
    {"key": "idol", "name": "偶像舞台", "tags": ["偶像", "アイドル", "写真偶像", "模特", "モデル", "舞台"], "title_kw": ["アイドル", "偶像", "模特", "舞台"], "visual": "bright"},
    {"key": "onsen", "name": "温泉浴袍", "tags": ["温泉", "混浴", "浴袍", "バスローブ", "露天風呂"], "title_kw": ["温泉", "混浴", "露天風呂", "浴袍"], "visual": "warm", "relaxed_skin": True},
    {"key": "cosplay", "name": "幻想角色", "tags": ["コスプレ", "COS", "角色扮演", "ロリータ", "哥特", "ゴスロリ", "军装", "魔法少女", "吸血鬼", "精灵"], "title_kw": ["コスプレ", "角色扮演", "ロリータ", "ゴスロリ", "魔法少女"], "visual": "vivid"},
]
# Profile-to-gallery bridge; keys deliberately remain the stable profile keys.
WARDROBE_GALLERY_TERMS: dict[str, tuple[str, ...]] = {
    "ol": ("ol", "pencil-skirt"),
    "student": ("uniform", "pleated"), "glasses": ("glasses",),
    "kimono": ("kimono", "yukata"),
    "stockings": ("black-stockings", "pantyhose", "garter", "heels", "hosiery"),
    "nurse": ("nurse",), "teacher": (), "wife": ("apron",),
    "sport": ("yoga", "sports-top", "leggings"), "detective": ("police",),
    "maid": ("maid",), "swim": ("swimsuit", "bikini", "one-piece"),
    "bunny": ("bunny",), "stewardess": ("cabin-crew",), "qipao": ("qipao",),
    "dress": ("wedding", "gown"), "gyaru": ("gyaru",), "shrine": (),
    "catsuit": ("catsuit", "battlesuit", "armor", "mask"),
    "lingerie": ("lingerie", "lace-lingerie", "bra", "pajamas", "nightdress"),
    "casual": ("dress", "knit", "sweater"), "idol": (),
    "onsen": ("bathrobe", "towel", "spring"), "cosplay": ("cosplay",),
}

_MALE_PRONE_GALLERY_OUTFITS = frozenset({"suit", "white-shirt"})
_WARDROBE_GROUPS = ("outfit", "look", "state", "scene", "angle")
_WARDROBE_DIM_CUES = {
    "bust": {"巨乳", "爆乳", "美乳", "Gカップ", "Hカップ", "Iカップ", "Jカップ"},
    "slim": {"スレンダー", "纤细", "苗条", "纖細"}, "tall": {"高身長", "高挑", "长身", "長身"},
    "petite": {"小柄", "娇小", "ミニ系", "嬌小"}, "long-legs": {"美脚", "美腿", "长腿", "長腿"},
    "hips": {"美尻", "巨尻", "美臀", "翘臀"}, "waist": {"くびれ", "纤腰", "细腰"},
    "tan": {"日焼け", "晒痕", "小麦肌", "曬痕"}, "gyaru": {"ギャル", "辣妹", "黒ギャル", "白ギャル"},
    "mature": {"熟女", "美熟女"}, "pure": {"清楚", "清纯", "清純", "美少女"},
    "short-hair": {"ショートカット", "ショートヘア", "短发", "短髮"}, "black-hair": {"黒髪", "黑发", "黑髮"},
    "blonde": {"金髪", "金发", "金髮"}, "pigtails": {"ツインテール", "双马尾", "雙馬尾"},
    "ponytail": {"ポニーテール", "马尾", "馬尾"}, "tattoo": {"タトゥー", "刺青", "纹身", "紋身"},
    "athletic": {"筋肉", "アスリート", "健美"}, "sweat": {"汗だく", "汗湿", "発汗"},
    "oil": {"オイル", "ローション・オイル", "油光"}, "spring": {"温泉", "露天風呂"},
    "office": {"オフィス", "会社", "办公室", "職場"}, "hotel": {"ホテル", "ラブホ", "ラブホテル", "酒店", "情趣酒店"},
    "pool": {"プール", "泳池"}, "sea": {"海", "ビーチ", "海边", "海滩"},
    "car": {"カーセックス", "車内", "车内"}, "clinic": {"病院", "クリニック", "医院", "诊室"},
    "gym": {"ジム", "スポーツジム", "健身房"}, "massage-room": {"エステ", "マッサージ店", "按摩房"},
    "outdoors": {"野外", "露出", "户外", "野外・露出"}, "pov": {"主観", "POV", "主观视角", "第一视角"},
    "selfie": {"自撮り", "ハメ撮り", "自拍", "自拍视角"}, "close": {"顔面特化", "クローズアップ", "表情特写"},
}
_RELAXED_GALLERY_OUTFITS = frozenset({"swimsuit", "bikini", "one-piece", "lingerie", "lace-lingerie",
                                     "bra", "pajamas", "nightdress", "bathrobe", "towel"})

_RELAXED_SKIN_OUTFITS = {p["name"] for p in WARDROBE_PROFILES if p.get("relaxed_skin")}

_NOW_PRINTING_MD5S = {"f591f3826a"}

def _is_placeholder_bytes(img_bytes: bytes) -> bool:
    """识别 DMM/FANZA 'NOW PRINTING'（90x122 / 2,732B / MD5 f591f3826a）与通用灰白文字占位图。"""
    if not img_bytes or len(img_bytes) < 4200:
        return True
    if hashlib.md5(img_bytes).hexdigest()[:10] in _NOW_PRINTING_MD5S:
        return True
    try:
        from PIL import Image
        import numpy as np
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        w, h = im.size
        if w < 180 or h < 140:
            return True
        small = im.resize((64, 48), Image.Resampling.BILINEAR)
        arr = np.asarray(small, dtype=np.float32) / 255.0
        hsv = np.asarray(small.convert("HSV"), dtype=np.float32) / 255.0
        luma = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
        sat = float(np.mean(hsv[:, :, 1]))
        white_r = float(np.mean((arr[:, :, 0] > 0.86) & (arr[:, :, 1] > 0.86) & (arr[:, :, 2] > 0.86)))
        std_l = float(np.std(luma))
        if sat < 0.025 and white_r > 0.65 and std_l < 0.14:
            return True
    except Exception:
        pass
    return False


def _extract_visual_features(img_bytes: bytes) -> tuple[list[float], float, float, list[str]]:
    """从图片字节提取 64维 L2 归一化向量 + clean_score + mood_score + 视觉色彩词。"""
    if _is_placeholder_bytes(img_bytes):
        return [], 0.05, 0.05, ["placeholder"]
    try:
        from PIL import Image
        import numpy as np
    except Exception:
        return [], 0.78, 0.55, []
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        w, h = im.size
        if w < 80 or h < 80:
            return [], 0.25, 0.2, []
        small = im.resize((96, 64), Image.Resampling.BILINEAR)
        arr = np.asarray(small, dtype=np.float32) / 255.0

        # 1. 亮度、对比度、边缘清晰度（检测废图 / 纯白文字占位图 / 极暗黑屏）
        luma = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
        mean_l = float(np.mean(luma))
        std_l = float(np.std(luma))
        gx = np.abs(luma[:, 1:] - luma[:, :-1])
        gy = np.abs(luma[1:, :] - luma[:-1, :])
        sharp = float(np.mean(gx) + np.mean(gy))

        # 2. HSV 色彩直方图 (24 bins hue + 8 sat + 8 val = 40d)
        hsv = np.asarray(small.convert("HSV"), dtype=np.float32) / 255.0
        h_hist, _ = np.histogram(hsv[:, :, 0], bins=24, range=(0.0, 1.0))
        s_hist, _ = np.histogram(hsv[:, :, 1], bins=8, range=(0.0, 1.0))
        v_hist, _ = np.histogram(hsv[:, :, 2], bins=8, range=(0.0, 1.0))

        # 3. 3x3 空间网格平均 RGB/Luma (9x2 = 18d) + 全局统计 6d -> 总计 64d
        grid_feats: list[float] = []
        for r in range(3):
            for c in range(3):
                patch_l = luma[r * 21:(r + 1) * 21, c * 32:(c + 1) * 32]
                patch_s = hsv[r * 21:(r + 1) * 21, c * 32:(c + 1) * 32, 1]
                grid_feats.append(float(np.mean(patch_l)))
                grid_feats.append(float(np.mean(patch_s)))

        warm_ratio = float(np.mean(arr[:, :, 0] > arr[:, :, 2] + 0.08))
        cool_ratio = float(np.mean(arr[:, :, 2] > arr[:, :, 0] + 0.08))
        sat_mean = float(np.mean(hsv[:, :, 1]))
        dark_ratio = float(np.mean(luma < 0.22))
        bright_ratio = float(np.mean(luma > 0.78))

        raw_vec = np.concatenate([
            h_hist.astype(np.float32) / (h_hist.sum() + 1e-6),
            s_hist.astype(np.float32) / (s_hist.sum() + 1e-6),
            v_hist.astype(np.float32) / (v_hist.sum() + 1e-6),
            np.asarray(grid_feats, dtype=np.float32),
            np.asarray([mean_l, std_l, sharp, warm_ratio, cool_ratio, sat_mean], dtype=np.float32),
        ])
        norm = float(np.linalg.norm(raw_vec))
        if norm > 1e-6:
            raw_vec = raw_vec / norm

        # clean_score: 剔除纯白/纯黑占位图、低对比度糊图
        clean = 0.85
        if std_l < 0.08 or sharp < 0.025:
            clean = 0.25
        elif bright_ratio > 0.85 or dark_ratio > 0.88:
            clean = 0.35
        else:
            clean = min(1.0, 0.55 + std_l * 1.4 + min(0.25, sharp * 2.0))

        mood = min(1.0, 0.35 + std_l * 1.6 + sat_mean * 0.45)

        vtags: list[str] = []
        if dark_ratio > 0.42:
            vtags.append("dark")
        if bright_ratio > 0.38:
            vtags.append("bright")
        if warm_ratio > 0.45:
            vtags.append("warm")
        if cool_ratio > 0.35:
            vtags.append("cool")
        if sat_mean > 0.42 and dark_ratio > 0.28:
            vtags.append("neon")
        if sat_mean > 0.38:
            vtags.append("vivid")
        return [float(x) for x in raw_vec.tolist()], round(clean, 3), round(mood, 3), vtags
    except Exception:
        return [], 0.75, 0.5, []


def _still_key(mid: int, url: str) -> str:
    h = hashlib.md5(f"{mid}:{url}".encode("utf-8", errors="ignore")).hexdigest()[:12]
    return f"{mid}_{h}"


def _parse_json_list_str(raw: str) -> list[str]:
    if not raw:
        return []
    s = str(raw).strip()
    if s.startswith("["):
        try:
            arr = json.loads(s)
            return [str(x).strip() for x in arr if isinstance(x, str) and x.strip()]
        except Exception:
            pass
    return [x.strip() for x in re.split(r"[,，、;/|]+", s) if x.strip()]


_PORTRAIT_VERSION = "face2"


def _face_crop(im: Image.Image) -> tuple[float, float, float, float, float] | None:
    """Prefer the DVD front. Rank and frame faces in source pixels."""
    try:
        import numpy as np
        from server.scraper.cropper import _get_yunet_detector, _YUNET_LOCK

        detector = _get_yunet_detector()
        if detector is None:
            return None
        w, h = im.size
        offsets = (int(w * 0.48), 0) if 1.38 <= w / h <= 1.58 else (0,)
        for left in offsets:
            roi = im.crop((left, 0, w, h))
            roi.thumbnail((640, 640), Image.Resampling.BILINEAR)
            bgr = np.ascontiguousarray(np.asarray(roi)[:, :, ::-1])
            sx, sy = (w - left) / roi.width, h / roi.height
            with _YUNET_LOCK:
                detector.setInputSize(roi.size)
                _, faces = detector.detect(bgr)
            if faces is None:
                continue
            candidates = [
                (float(f[0]) * sx + left, float(f[1]) * sy, float(f[2]) * sx,
                 float(f[3]) * sy, float(f[-1]))
                for f in faces if f[2] > 0 and f[3] > 0
            ]
            if not candidates:
                continue
            fx, fy, fw, fh, conf = max(
                candidates, key=lambda f: f[2] * f[3] * f[4] * (1.4 if f[1] < h * 0.55 else 0.75)
            )
            py0 = max(0.0, fy - 0.58 * fh)
            crop_h = max(0.56 * h, min(float(h), 5.2 * fh))
            if py0 + crop_h > h:
                py0 = min(max(0.0, h - crop_h), max(0.0, fy - 0.25 * fh))
                crop_h = min(crop_h, h - py0)
            crop_w = crop_h * (2.0 / 3.0)
            if crop_w > w:
                crop_w = float(w)
                crop_h = min(h - py0, crop_w * 1.5)
            px0 = max(0.0, min(w - crop_w, fx + fw * 0.5 - crop_w * 0.5))
            score = min(0.99, max(0.78, 0.78 + min(0.21, conf * 0.22)))
            return px0 / w, py0 / h, (px0 + crop_w) / w, min(h, py0 + crop_h) / h, score
    except Exception:
        # OpenCV and its native backend are optional.
        return None
    return None


def _usable_stills(refs: list[str], cloud_roots: list[str]) -> list[str]:
    return [ref for ref in refs if isinstance(ref, str) and ref and (
        ref.lower().startswith(("http://", "https://"))
        or not is_path_on_cloud_mount(Path(os.path.normpath(ref)), cloud_roots)
    )]


def _detect_person_and_garment(img_bytes: bytes) -> tuple[str, float, dict]:
    """单容器剧照/封面人物主体定位 + 2:3 竖版框选 + 人物衣着视觉特征提取（Pillow + NumPy）。
    返回: (crop_box_str 'x0,y0,x1,y1', person_score 0..1, garment_feats dict)
    """
    try:
        from PIL import Image
        import numpy as np
    except Exception:
        return "0.18,0.0,0.82,1.0", 0.5, {}
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        W, H = im.size
        if W < 80 or H < 80:
            return "0.0,0.0,1.0,1.0", 0.1, {}
        sw, sh = 128, max(64, min(128, int(round(128 * H / float(W)))))
        small = im.resize((sw, sh), Image.Resampling.BILINEAR)
        rgb255 = np.asarray(small, dtype=np.float32)
        rgb = rgb255 / 255.0
        R, G, B = rgb255[:, :, 0], rgb255[:, :, 1], rgb255[:, :, 2]
        mx = np.maximum(np.maximum(R, G), B)
        mn = np.minimum(np.minimum(R, G), B)
        ycbcr = np.asarray(small.convert("YCbCr"), dtype=np.float32)
        Y, cb, cr = ycbcr[:, :, 0], ycbcr[:, :, 1], ycbcr[:, :, 2]
        luma = Y / 255.0

        # 1. 校准版 Kovac RGB + 紧缩 YCbCr 真实肤色掩码（彻底排除米黄墙面/木地板/暖灯/白衬衫误判！）
        skin = (
            (R > 105) & (G > 50) & (B > 30) &
            (R > G) & (G > B) &
            ((R - G) >= 12) & ((R - G) <= 75) &
            ((mx - mn) >= 18) & ((mx - mn) <= 125) &
            (cb >= 86) & (cb <= 123) &
            (cr >= 136) & (cr <= 168) &
            (Y >= 60) & (Y <= 235)
        ).astype(np.float32)
        gx = np.abs(np.diff(luma, axis=1, prepend=luma[:, :1]))
        gy = np.abs(np.diff(luma, axis=0, prepend=luma[:1, :]))
        edge = np.clip((gx + gy) * 3.0, 0.0, 1.0)
        face = _face_crop(im)
        if face:
            x0, y0, x1, y1, person_score = face
        else:
            ys = np.linspace(0.0, 1.0, sh, dtype=np.float32)[:, None]
            head_prior = np.exp(-((ys - 0.30) ** 2) / 0.10)  # 脸/肩典型高度带
            sal = skin * (1.6 + 1.4 * head_prior) + edge * 0.45 * (0.6 + 0.6 * head_prior)

            # 2. 按目标 2:3 竖版框宽做水平滑动窗口，精确锁住人物主体中心（横版封面右半人物也能自动框正！）
            target_ratio = 2.0 / 3.0
            src_ratio = W / float(H)
            if src_ratio > target_ratio * 1.04:
                box_w_norm = min(1.0, target_ratio / src_ratio)
                win_w = max(8, int(round(sw * box_w_norm)))
                col_e = sal.mean(axis=0)
                csum = np.concatenate([[0.0], np.cumsum(col_e)])
                win_scores = csum[win_w:] - csum[:-win_w]
                # 对略靠近中心/黄金分割位给微小平局偏好
                centers = (np.arange(len(win_scores)) + win_w * 0.5) / float(sw)
                # DMM 横版封面常见人物在右侧 0.65，普通剧照常见 0.35~0.65，均不惩罚
                tie = 1.0 - 0.08 * np.abs(centers - 0.52)
                best_x = int(np.argmax(win_scores * tie))
                x0 = best_x / float(sw)
                x1 = min(1.0, (best_x + win_w) / float(sw))
                y0, y1 = 0.0, 1.0
            elif src_ratio < target_ratio * 0.92:
                # 极细长竖图：按 2:3 垂直滑窗偏上锁人头+上身
                box_h_norm = min(1.0, src_ratio / target_ratio)
                win_h = max(8, int(round(sh * box_h_norm)))
                row_e = sal.mean(axis=1)
                rsum = np.concatenate([[0.0], np.cumsum(row_e)])
                win_scores = rsum[win_h:] - rsum[:-win_h]
                best_y = int(np.argmax(win_scores))
                x0, x1 = 0.0, 1.0
                y0 = best_y / float(sh)
                y1 = min(1.0, (best_y + win_h) / float(sh))
            else:
                x0, y0, x1, y1 = 0.0, 0.0, 1.0, 1.0

        # 3. 提取框内人物区域的皮肤占比与衣着视觉特征（上身衣着区 + 下身区 + 场景氛围）
        ix0, ix1 = max(0, int(x0 * sw)), min(sw, max(1, int(x1 * sw)))
        iy0, iy1 = max(0, int(y0 * sh)), min(sh, max(1, int(y1 * sh)))
        crop_rgb = rgb[iy0:iy1, ix0:ix1]
        crop_skin = skin[iy0:iy1, ix0:ix1]
        crop_luma = luma[iy0:iy1, ix0:ix1]
        crop_edge = edge[iy0:iy1, ix0:ix1]

        skin_ratio = float(np.mean(crop_skin))
        upper_skin = float(np.mean(crop_skin[: max(1, crop_skin.shape[0] // 2), :]))
        ch_s, cw_s = crop_skin.shape[0], crop_skin.shape[1]
        # 躯干/身体区（排除顶部 30% 脸部自然肤色带）+ 2x3 局部最高肤色块：精准区分穿好衣服特写与裸露 NSFW
        ty0, ty1 = int(ch_s * 0.30), max(int(ch_s * 0.92), 1)
        tx0, tx1 = int(cw_s * 0.14), max(int(cw_s * 0.86), 1)
        body_slice = crop_skin[ty0:ty1, tx0:tx1] if ty1 > ty0 and tx1 > tx0 else crop_skin
        torso_skin = float(np.mean(body_slice)) if body_slice.size > 0 else skin_ratio
        max_block_skin = torso_skin
        bh = max(1, body_slice.shape[0] // 2)
        bw = max(1, body_slice.shape[1] // 3)
        for bi in range(2):
            for bj in range(3):
                blk = body_slice[bi * bh: min(body_slice.shape[0], (bi + 1) * bh), bj * bw: min(body_slice.shape[1], (bj + 1) * bw)]
                if blk.size > 0:
                    bv = float(np.mean(blk))
                    if bv > max_block_skin:
                        max_block_skin = bv
        edge_mean = float(np.mean(crop_edge))
        if not face:
            # 人物清晰度/存在感评分：有合理肤色占比且画面有足够细节
            if skin_ratio < 0.025 or edge_mean < 0.04:
                person_score = 0.18
            elif skin_ratio > 0.82:
                person_score = 0.42
            else:
                person_score = min(1.0, 0.48 + min(0.32, upper_skin * 1.4) + min(0.22, edge_mean * 1.2))

        # 4. 非皮肤衣着像素特征（上身 25%~72% 高度、下身 65%~98% 高度）
        ch = crop_rgb.shape[0]
        torso = crop_rgb[int(ch * 0.24): max(int(ch * 0.72), 1), :]
        torso_sk = crop_skin[int(ch * 0.24): max(int(ch * 0.72), 1), :] < 0.5
        lower = crop_rgb[int(ch * 0.62):, :]
        lower_sk = crop_skin[int(ch * 0.62):, :] < 0.5

        hsv_all = np.asarray(small.convert("HSV"), dtype=np.float32) / 255.0
        crop_hsv = hsv_all[iy0:iy1, ix0:ix1]
        t_hsv = crop_hsv[int(ch * 0.24): max(int(ch * 0.72), 1), :]

        def _ratio(mask_arr, cond_arr) -> float:
            denom = float(np.sum(mask_arr))
            if denom < 5:
                return 0.0
            return float(np.sum(mask_arr & cond_arr)) / denom

        t_luma = 0.299 * torso[:, :, 0] + 0.587 * torso[:, :, 1] + 0.114 * torso[:, :, 2]
        l_luma = 0.299 * lower[:, :, 0] + 0.587 * lower[:, :, 1] + 0.114 * lower[:, :, 2]

        torso_white = _ratio(torso_sk, (t_luma > 0.74) & (t_hsv[:, :, 1] < 0.18))
        torso_dark = _ratio(torso_sk, t_luma < 0.26)
        torso_navy = _ratio(torso_sk, (t_hsv[:, :, 0] > 0.52) & (t_hsv[:, :, 0] < 0.74) & (t_hsv[:, :, 1] > 0.22) & (t_luma < 0.58))
        torso_red_warm = _ratio(torso_sk, ((t_hsv[:, :, 0] < 0.11) | (t_hsv[:, :, 0] > 0.88)) & (t_hsv[:, :, 1] > 0.34))
        lower_dark = _ratio(lower_sk, l_luma < 0.24)
        global_bright = float(np.mean(crop_luma > 0.72))
        global_dark = float(np.mean(crop_luma < 0.24))
        warm_bg = float(np.mean(crop_rgb[:, :, 0] > crop_rgb[:, :, 2] + 0.08))
        cool_bg = float(np.mean(crop_rgb[:, :, 2] > crop_rgb[:, :, 0] + 0.06))
        sat_mean = float(np.mean(crop_hsv[:, :, 1]))

        feats = {
            "skin": round(skin_ratio, 3),
            "torso_skin": round(torso_skin, 3),
            "max_block_skin": round(max_block_skin, 3),
            "t_white": round(torso_white, 3),
            "t_dark": round(torso_dark, 3),
            "t_navy": round(torso_navy, 3),
            "t_warm": round(torso_red_warm, 3),
            "l_dark": round(lower_dark, 3),
            "bright": round(global_bright, 3),
            "dark": round(global_dark, 3),
            "warm": round(warm_bg, 3),
            "cool": round(cool_bg, 3),
            "sat": round(sat_mean, 3),
        }
        if face:
            feats["face_detected"] = True
            return f"{x0:.8f},{y0:.8f},{x1:.8f},{y1:.8f}", person_score, feats
        box_s = f"{x0:.3f},{y0:.3f},{x1:.3f},{y1:.3f}"
        return box_s, round(person_score, 3), feats
    except Exception:
        return "0.18,0.0,0.82,1.0", 0.5, {}


def _classify_still_styles(feats: dict, vtags: list[str], clean: float = 0.75, person: float = 0.5) -> list[str]:
    """根据单张剧照真实像素光影、色彩、饱和度与主体特征拆解视觉画风标签。"""
    styles: list[str] = []
    vt = set(vtags or [])
    br = float(feats.get("bright", 0.0))
    dk = float(feats.get("dark", 0.0))
    wm = float(feats.get("warm", 0.0))
    cl = float(feats.get("cool", 0.0))
    st = float(feats.get("sat", 0.0))
    tw = float(feats.get("t_white", 0.0))
    if "neon" in vt or (dk > 0.34 and st > 0.36):
        styles.append("霓虹夜景")
    if ("dark" in vt or dk > 0.38) and "霓虹夜景" not in styles:
        styles.append("暗调胶片")
    if ("warm" in vt or wm > 0.42) and dk < 0.36:
        styles.append("暖光居家")
    elif wm > 0.40 and dk >= 0.36:
        styles.append("复古暖调")
    if "cool" in vt or cl > 0.28:
        styles.append("清冷通勤")
    if ("bright" in vt or br > 0.34) and st < 0.40:
        styles.append("日系柔光")
    if tw > 0.34 and br > 0.24:
        styles.append("纯白极简")
    if "vivid" in vt or st > 0.42:
        styles.append("高饱和艳丽")
    if person >= 0.62 and clean >= 0.60:
        styles.append("人物特写")
    return styles[:4]


def _still_outfit_matches(feats: dict, vtags: list[str], film_cues: dict[str, float],
                          *, observed: set[str] | None = None) -> list[tuple[str, float]]:
    """严格双门控剧照/封面造型判断（覆盖 24 种细分人设风格，彻底剔除脱衣后期剧照与纯色误猜）：
      1. 衣着完整度门控：常规着装要求整体肤色 <= 0.36 且躯干肤色 <= 0.34；泳装/蕾丝/温泉允许 <= 0.54；
      2. 影片官方造型线索 + 单张剧照人物框内衣着与光影视觉双路校准；
      3. 仅保留高置信度命中的单张剧照/封面（最多归入 2 个高契合造型，避免重复刷屏）。
    """
    if not film_cues:
        return []
    if not feats:
        return [(k, v * 0.6) for k, v in sorted(film_cues.items(), key=lambda kv: -kv[1]) if v >= 2.5][:1]

    tw = feats.get("t_white", 0.0)
    td = feats.get("t_dark", 0.0)
    tn = feats.get("t_navy", 0.0)
    tr = feats.get("t_warm", 0.0)
    ld = feats.get("l_dark", 0.0)
    br = feats.get("bright", 0.0)
    dk = feats.get("dark", 0.0)
    wm = feats.get("warm", 0.0)
    cl = feats.get("cool", 0.0)
    sk = feats.get("skin", 0.0)
    tsk = feats.get("torso_skin", sk)
    st = feats.get("sat", 0.0)

    vis: dict[str, float] = {
        "职场 OL": (0.85 if (td > 0.22 and tw > 0.10) else 0.0) + (0.45 if cl > 0.20 else 0.0) + (0.35 if td > 0.30 else 0.0),
        "清纯制服": (0.95 if (tw > 0.20 and (tn > 0.07 or td > 0.14)) else 0.0) + (0.45 if br > 0.24 else 0.0),
        "眼镜知性": (0.75 if (0.05 <= sk <= 0.34 and (tw > 0.14 or td > 0.16 or br > 0.22)) else 0.0),
        "和服浴衣": (1.00 if (tr > 0.18 and wm > 0.34 and st > 0.24) else 0.0) + (0.40 if wm > 0.46 else 0.0),
        "黑丝高跟": (1.05 if (ld > 0.28 and sk >= 0.05) else 0.0) + (0.45 if dk > 0.26 else 0.0),
        "白衣护士": (1.15 if (tw > 0.32 and br > 0.26) else 0.0),
        "女教师": (0.80 if (td > 0.18 and tw > 0.14) else 0.0) + (0.35 if br > 0.18 else 0.0),
        "人妻居家": (0.95 if (wm > 0.38 and br > 0.14 and dk < 0.38) else 0.0),
        "运动活力": (0.85 if ((tn > 0.15 or tw > 0.18) and st > 0.24) else 0.0) + (0.30 if br > 0.22 else 0.0),
        "搜查特工": (1.00 if (td > 0.36 and dk > 0.30) else 0.0) + (0.30 if cl > 0.18 else 0.0),
        "女仆侍奉": (0.95 if (td > 0.22 and tw > 0.18) else 0.0) + (0.30 if st > 0.24 else 0.0),
        "泳装假日": (1.15 if (sk > 0.22 and (br > 0.22 or st > 0.26)) else 0.0),
        "兔女郎派对": (0.95 if ((td > 0.24 or tr > 0.18) and (dk > 0.26 or st > 0.30)) else 0.0),
        "空姐制服": (0.95 if ((tn > 0.14 or td > 0.22) and (tw > 0.12 or cl > 0.20)) else 0.0),
        "旗袍华服": (1.05 if ((tr > 0.20 or st > 0.34) and wm > 0.28) else 0.0),
        "婚纱礼服": (1.10 if ((tw > 0.30 and br > 0.26) or (br > 0.34 and sk <= 0.32)) else 0.0),
        "辣妹潮搭": (0.95 if (st > 0.34 and (wm > 0.32 or br > 0.22)) else 0.0),
        "巫女修女": (1.05 if ((tw > 0.24 and tr > 0.18) or (td > 0.34 and tw > 0.12)) else 0.0),
        "紧身战衣": (1.05 if ((td > 0.34 or st > 0.36) and dk > 0.28) else 0.0),
        "诱惑御姐": (0.85 if ((wm > 0.24 or dk > 0.20) and sk <= 0.40) else 0.0),
        "紧身束缚": (1.05 if (dk > 0.34 and (td > 0.24 or st > 0.20)) else 0.0),
        "蕾丝居家": (0.95 if ((tw > 0.16 or td > 0.16 or tr > 0.14) and wm > 0.24 and sk <= 0.54) else 0.0),
        "约会私服": (0.85 if ((br > 0.22 or wm > 0.32) and sk <= 0.32 and dk < 0.42) else 0.0),
        "偶像舞台": (0.95 if (br > 0.26 and st > 0.26) else 0.0),
        "温泉浴袍": (1.00 if (wm > 0.34 and (tw > 0.14 or sk > 0.20)) else 0.0),
        "幻想角色": (0.95 if (st > 0.30 and (tr > 0.14 or tn > 0.14 or td > 0.20)) else 0.0),
    }

    matched: list[tuple[str, float]] = []
    for prof in WARDROBE_PROFILES:
        pname = prof["name"]
        c_sc = film_cues.get(pname, 0.0)
        if c_sc < 1.5:
            continue
        relaxed = pname in _RELAXED_SKIN_OUTFITS
        if relaxed:
            if sk > 0.56:
                continue
        else:
            if sk > 0.36 or tsk > 0.34:
                continue
        v_sc = vis.get(pname, 0.0)
        if c_sc >= 2.5 and v_sc >= 0.35:
            if observed is not None:
                observed.add(pname)
            matched.append((pname, round(c_sc * 0.8 + v_sc * 1.15, 3)))
        elif c_sc >= 4.0 and sk <= (0.48 if relaxed else 0.30):
            matched.append((pname, round(c_sc * 0.65 + v_sc * 0.6, 3)))
    matched.sort(key=lambda x: -x[1])
    return matched[:2]


def _film_outfit_cues(title: str, tags_str: str, original_title: str = "", series: str = "", plot: str = "") -> dict[str, float]:
    """影片造型线索打分：严格依据官方服装/职业标签与标题关键词，绝不用泛剧情词牵强归类。"""
    _ = plot  # Never drag unrelated films into outfits because of casual mentions in plot text
    tag_lows = [t.lower() for t in _parse_json_list_str(tags_str)]
    title_low = f"{title or ''} {original_title or ''} {series or ''}".lower()
    out: dict[str, float] = {}
    for prof in WARDROBE_PROFILES:
        sc = 0.0
        for kw in prof["tags"]:
            kl = kw.lower()
            for tl in tag_lows:
                if tl == kl or (len(kl) >= 2 and kl in tl and len(tl) <= len(kl) + 3):
                    sc += 2.5
                    break
        for kw in prof["title_kw"]:
            kl = kw.lower()
            if len(kl) >= 2 and kl in title_low:
                sc += 2.0
                break
        if sc >= 2.0:
            out[prof["name"]] = sc
    return out


_RE_COMPILATION = re.compile(r"BEST|総集編|ベスト|4時間|8時間|12時間|COMPLETE|BOX|オムニバス|全\d+タイトル|合集|总集篇|VR", re.I)


def public_fetch(router, url, *, method="GET", timeout=8.0, limit=12 << 20, headers=None, transport=None,
                 follow_redirects=True):
    """Check every hop before routing. Bound decoded response bytes, including chunked bodies."""
    for _ in range(5):
        parsed = urllib.parse.urlsplit(url)
        if parsed.username is not None or "\\" in url or not is_safe_public_url(url, fail_closed_on_dns=True)[0]:
            raise PermissionError("只允许公开站点的图片和资料")
        proxy = router.resolve(url, channel="scraper_proxy")[1] if router else None
        with httpx.Client(proxy=proxy if transport is None else None, transport=transport,
                          trust_env=False, timeout=timeout, follow_redirects=False) as client:
            with client.stream(method, url, headers=headers) as resp:
                if resp.has_redirect_location:
                    if not follow_redirects:
                        return resp.status_code, resp.headers, b""
                    url = urllib.parse.urljoin(url, resp.headers["location"])
                    continue
                buf = bytearray()
                if method != "HEAD" and resp.is_success:
                    for chunk in resp.iter_bytes():
                        if len(buf) + len(chunk) > limit:
                            raise ValueError("远端资源过大")
                        buf.extend(chunk)
                return resp.status_code, resp.headers, bytes(buf)
    raise ValueError("重定向过多")


def wiki_image(url):
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(host == domain or host.endswith("." + domain) for domain in ("wikimedia.org", "wikipedia.org"))


_MOOD_ONLY_WORDS: dict[str, str] = {
    "暖光": "warm",
    "暖黄": "warm",
    "暖色调": "warm",
    "冷蓝": "cool",
    "冷光": "cool",
    "清冷": "cool",
    "霓虹": "neon",
    "暗夜": "neon",
    "柔粉": "rose",
}


def l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm <= 1e-12:
        return []
    return [float(x) / norm for x in vec]


def cosine_sim(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def pack_embedding(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def unpack_embedding(blob: bytes) -> list[float]:
    if not blob or len(blob) % 4 != 0:
        return []
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob))


class VisionIntelligenceService:
    """Powers Still indexing/dedupe (real ML container or strict deterministic fallback), Channels, Wardrobe & Blindbox."""

    def __init__(
        self,
        db: DatabaseManager,
        palettes: PaletteService,
        *,
        proxy_router: ProxyRouter | None = None,
        assets_dir: Path | None = None,
        legacy_model_roots: tuple[Path, ...] = (),
        default_ml_base_url: str = "",
        default_ml_model: str = "ViT-B-32",
        default_ml_api_key: str = "",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.palettes = palettes
        self.assets_dir = assets_dir or db.user_path.parent / "assets"
        self.local_encoder = siglip.SiglipEngine(ModelStore(self.assets_dir, legacy_model_roots, proxy_router))
        self.proxy_router = proxy_router
        self._default_ml_base_url = default_ml_base_url.strip().rstrip("/")
        self._default_ml_model = default_ml_model.strip() or "ViT-B-32"
        self._default_ml_api_key = default_ml_api_key.strip()
        self._transport = transport
        self.image_url_fn: Any = None
        self._portrait_lock = threading.Lock()
        self._wardrobe_lock = threading.Lock()
        self._wardrobe_inflight = set()
        self._wardrobe_cache = TTLCache(180, 128)
        self._wardrobe_refs = TTLCache(600, 64)
        self._wardrobe_matches = TTLCache(1200, 512)
        self.still_vectors = TTLCache(120, 1)
        self.still_looks = TTLCache(120, 1)
        self._channel_attrs = TTLCache(60, 1)
        self._coverage = TTLCache(30, 8)
        self._wardrobe_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="wardrobe")
        self.actor_photos = None
        self._vc_summary_cache = TTLCache(120, 32)
        self._auto_backfill_kicked = False
        self._vision_start_lock = threading.Lock()
        self._gallery_reviewing = False
        self.browse_priority = lambda: ([], [])
        self.hidden_gallery_items = lambda uid: set()
        self.yield_to_playback = lambda: None
        self._seed_visual_channels()

    def _pub_url(self, raw: str) -> str:
        s = (raw or "").strip()
        if not s:
            return ""
        return str(self.image_url_fn(s)) if callable(self.image_url_fn) else s

    def _seed_visual_channels(self) -> None:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            for ch in PRESET_VISUAL_CHANNELS:
                uconn.execute(
                    "INSERT OR IGNORE INTO visual_channels(slug, name, prompt_text, is_preset, created_at) VALUES(?,?,?,1,?)",
                    (ch["id"], ch["name"], " ".join(ch["keywords"]), now),
                )

    # ------------------------------------------------------------------
    # Optional External Multimodal ML Container (Immich ML / OpenAI-compatible)
    # ------------------------------------------------------------------

    def get_ml_config(self, *, include_secret: bool = False) -> dict[str, Any]:
        cfg = {
            "ml_base_url": self._default_ml_base_url,
            "protocol": "auto",  # auto | openai | immich
            "model": self._default_ml_model,
            "api_key": self._default_ml_api_key,
        }
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT value_json FROM app_settings WHERE key = 'ml_vision'").fetchone()
        if row:
            try:
                saved = json.loads(row["value_json"] or "{}")
                if saved.get("ml_base_url") is not None:
                    cfg["ml_base_url"] = str(saved["ml_base_url"]).strip().rstrip("/")
                if saved.get("protocol"):
                    cfg["protocol"] = str(saved["protocol"]).strip()
                if saved.get("model"):
                    cfg["model"] = str(saved["model"]).strip()
                if saved.get("api_key"):
                    cfg["api_key"] = str(saved["api_key"]).strip()
            except Exception:
                pass
        cfg["enabled"] = bool(cfg["ml_base_url"])
        if not include_secret:
            cfg["has_api_key"] = bool(cfg["api_key"])
            cfg["api_key_masked"] = mask_secret(cfg["api_key"])
            cfg.pop("api_key", None)
        return cfg

    def save_ml_config(
        self,
        *,
        ml_base_url: str | None = None,
        protocol: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        cur = self.get_ml_config(include_secret=True)
        if ml_base_url is not None:
            cur["ml_base_url"] = ml_base_url.strip().rstrip("/")
        if protocol is not None and protocol in ("auto", "openai", "immich"):
            cur["protocol"] = protocol
        if model is not None and model.strip():
            cur["model"] = model.strip()
        if api_key is not None and api_key.strip():
            cur["api_key"] = api_key.strip()
        payload = {
            "ml_base_url": cur["ml_base_url"],
            "protocol": cur["protocol"],
            "model": cur["model"],
            "api_key": cur["api_key"],
        }
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                "VALUES('ml_vision', ?, 1, ?)",
                (json.dumps(payload, ensure_ascii=False), utc_now_iso()),
            )
        return self.get_ml_config(include_secret=False)

    def _ml_client_kwargs(self, url: str) -> dict[str, Any]:
        kw: dict[str, Any] = {"timeout": 15.0}
        if self._transport is not None:
            kw["transport"] = self._transport
        elif self.proxy_router is not None:
            _ch, px = self.proxy_router.resolve(url, channel="ai_proxy")
            kw["trust_env"] = False
            if px:
                kw["proxy"] = px
        return kw

    def _extract_embedding_from_json(self, data: Any) -> list[float]:
        if isinstance(data, dict):
            # OpenAI-compatible {"data": [{"embedding": [...]}]}
            if isinstance(data.get("data"), list) and data["data"]:
                emb = data["data"][0].get("embedding")
                if isinstance(emb, list) and emb:
                    return l2_normalize([float(x) for x in emb])
            # Immich ML {"clip": [...]} or {"clip": "[...]"}
            clip = data.get("clip")
            if isinstance(clip, str):
                try:
                    clip = json.loads(clip)
                except Exception:
                    clip = None
            if isinstance(clip, list) and clip:
                return l2_normalize([float(x) for x in clip])
            # Generic {"embedding": [...]}
            if isinstance(data.get("embedding"), list) and data["embedding"]:
                return l2_normalize([float(x) for x in data["embedding"]])
        return []

    def embed_text_via_ml(self, text: str) -> list[float]:
        cfg = self.get_ml_config(include_secret=True)
        base = cfg["ml_base_url"]
        if not base or not text.strip():
            return []
        headers = {"Content-Type": "application/json"}
        if cfg["api_key"]:
            headers["Authorization"] = f"Bearer {cfg['api_key']}"

        proto = cfg["protocol"]
        try:
            if proto in ("immich",):
                url = f"{base}/predict"
                body = {"entries": json.dumps({"clip": {"textual": {"modelName": cfg["model"]}}}), "text": text}
                with httpx.Client(**self._ml_client_kwargs(url)) as client:
                    r = client.post(url, data=body)
                if r.status_code == 200:
                    return self._extract_embedding_from_json(r.json())
                return []

            # OpenAI-compatible `/v1/embeddings` (default & auto primary)
            url = f"{base}/v1/embeddings" if not base.endswith("/v1/embeddings") else base
            with httpx.Client(**self._ml_client_kwargs(url)) as client:
                r = client.post(url, headers=headers, json={"model": cfg["model"], "input": text})
                if r.status_code == 200:
                    vec = self._extract_embedding_from_json(r.json())
                    if vec:
                        return vec
                if proto == "auto":
                    # Auto-fallback to Immich ML `/predict`
                    imm_url = f"{base}/predict"
                    r2 = client.post(
                        imm_url,
                        data={"entries": json.dumps({"clip": {"textual": {"modelName": cfg["model"]}}}), "text": text},
                    )
                    if r2.status_code == 200:
                        return self._extract_embedding_from_json(r2.json())
        except Exception:
            return []
        return []

    def embed_image_via_ml(self, still_ref: str, *, allow_remote: bool = True, raw_bytes: bytes | None = None) -> list[float]:
        cfg = self.get_ml_config(include_secret=True)
        base = cfg["ml_base_url"]
        if not base or not still_ref:
            return []

        if raw_bytes is None:
            raw_bytes = self._read_local_or_cached_still_bytes(still_ref, allow_remote=allow_remote)
        if not raw_bytes and not (allow_remote and still_ref.lower().startswith(("http://", "https://"))):
            return []

        headers: dict[str, str] = {}
        if cfg["api_key"]:
            headers["Authorization"] = f"Bearer {cfg['api_key']}"

        proto = cfg["protocol"]
        try:
            if proto == "immich" and raw_bytes:
                url = f"{base}/predict"
                with httpx.Client(**self._ml_client_kwargs(url)) as client:
                    r = client.post(
                        url,
                        data={"entries": json.dumps({"clip": {"visual": {"modelName": cfg["model"]}}})},
                        files={"image": ("still.webp", raw_bytes, "image/webp")},
                    )
                if r.status_code == 200:
                    return self._extract_embedding_from_json(r.json())
                return []

            # OpenAI-compatible multimodal embedding payload (base64 data URI or image URL)
            img_input = (
                f"data:image/webp;base64,{base64.b64encode(raw_bytes).decode('ascii')}"
                if raw_bytes
                else still_ref
            )
            url = f"{base}/v1/embeddings" if not base.endswith("/v1/embeddings") else base
            with httpx.Client(**self._ml_client_kwargs(url)) as client:
                r = client.post(
                    url,
                    headers={**headers, "Content-Type": "application/json"},
                    json={"model": cfg["model"], "input": [{"type": "image_url", "image_url": {"url": img_input}}]},
                )
                if r.status_code == 200:
                    vec = self._extract_embedding_from_json(r.json())
                    if vec:
                        return vec
                if proto == "auto" and raw_bytes:
                    r2 = client.post(
                        f"{base}/predict",
                        data={"entries": json.dumps({"clip": {"visual": {"modelName": cfg["model"]}}})},
                        files={"image": ("still.webp", raw_bytes, "image/webp")},
                    )
                    if r2.status_code == 200:
                        return self._extract_embedding_from_json(r2.json())
        except Exception:
            return []
        return []

    # ------------------------------------------------------------------
    # Still Indexing & Visual Channel Recall
    # ------------------------------------------------------------------

    def text_embeddings(self, texts: list[str], *, local_only: bool = False) -> tuple[str, list[list[float]]]:
        """Keep all clauses in one encoder space. A broken external service can fall back locally."""
        cfg = self.get_ml_config(include_secret=False)
        if cfg["enabled"] and not local_only:
            queries = [self.embed_text_via_ml(text) for text in texts]
            if queries and all(queries):
                return still_index.external_name(cfg["model"]), queries
        if self.get_vision_engine_settings()["enabled"]:
            vectors = self.local_encoder.encode_texts(texts)
            if vectors:
                return siglip.MODEL, vectors
        return "", []

    def _is_ref_locally_readable(self, ref: str) -> bool:
        if ref.lower().startswith(("http://", "https://")):
            return self.portrait_cache_path(ref, "", "raw").is_file()
        return True

    def _read_local_or_cached_still_bytes(self, ref: str, *, allow_remote: bool = False) -> bytes | None:
        if not ref:
            return None
        if ref.lower().startswith(("http://", "https://")):
            cpath = self.portrait_cache_path(ref, "", "raw")
            if cpath.is_file():
                try:
                    return cpath.read_bytes()
                except OSError:
                    pass
            if allow_remote:
                try:
                    return self.image_bytes(ref, timeout=5.0)
                except Exception:
                    return None
            return None
        _ckeys, cloud_roots = get_cloud_mount_scope(self.db)
        if is_path_on_cloud_mount(ref, cloud_roots):
            return None
        try:
            p = Path(ref)
            if p.is_file():
                return p.read_bytes()
        except OSError:
            pass
        return None

    def index_item_stills(self, canonical_key: str, *, allow_remote: bool = False,
                          cancel: threading.Event | None = None, pending: set[str] | None = None,
                          should_stop: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Index official stills. Prefer the configured encoder, then local SigLIP, then HSV."""
        with self.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT id, canonical_key, title, actors_json, tags_json, extrafanart_json FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
        if not row:
            return {"ok": False, "canonical_key": canonical_key, "indexed": 0}

        mid = int(row["id"])
        _, cloud_roots = get_cloud_mount_scope(self.db)
        from server.media.scene_art import still_refs
        stills = _usable_stills(still_refs(row["extrafanart_json"]), cloud_roots)
        tags = json.loads(row["tags_json"] or "[]")
        cues = _film_outfit_cues(str(row["title"] or ""), str(row["tags_json"] or "[]"))
        pal = self.palettes.get_or_extract(canonical_key)
        mood = pal.get("mood", "rose")
        ml_cfg = self.get_ml_config(include_secret=False)
        ml_enabled = bool(ml_cfg["enabled"])
        now = utc_now_iso()

        use_local = self.get_vision_engine_settings()["enabled"] and bool(self.local_encoder.store.locate())
        kept_ml_vecs: dict[str, list[tuple[str, list[float]]]] = {}
        kept_local_vecs: list[tuple[str, list[float]]] = []
        indexed = 0
        embedded = 0
        deduped = 0
        placeholders = 0

        embeddings = []
        attributes = []
        failures = []
        for idx, url in enumerate(stills[:20]):
            if pending is not None and url not in pending:
                continue
            if (cancel is not None and cancel.is_set()) or (should_stop and should_stop()):
                break
            sfw_score = 0.85 if idx < 2 else (0.55 if idx < 5 else 0.25)
            raw_bytes = self._read_local_or_cached_still_bytes(url, allow_remote=allow_remote)
            if not raw_bytes:
                remote = url.lower().startswith(("http://", "https://"))
                if raw_bytes is None and ((remote and allow_remote) or (not remote and not Path(url).is_file())) and not (
                    (cancel is not None and cancel.is_set()) or (should_stop and should_stop())
                ):
                    failed_at = utc_now_iso()
                    failures.append((canonical_key, url, failed_at, failed_at))
                continue
            vec = []
            model = ""
            attrs: dict[str, Any] = {
                "still_key": _still_key(mid, url),
                "fetch_failed_at": None,
                "content_sha256": hashlib.sha256(raw_bytes).hexdigest(),
                "mood": mood,
                "dup_of": None,  # clear a stale relation when the other image has changed
                "tags": tags[:10],
                "sfw_score": sfw_score,
                "aspect_ratio": 1.5,
                "is_portrait": False,
                "quality_score": round(0.7 + (1.0 / (idx + 2)), 3),
            }
            lvec, clean, mscore, vtags = _extract_visual_features(raw_bytes)
            if "placeholder" in vtags or clean <= 0.1:
                placeholders += 1
                attrs["clean_score"] = 0.05
                attrs["visual_tags"] = ["placeholder"]
                attrs["style_tags"] = []
            else:
                if ml_enabled:
                    vec = self.embed_image_via_ml(url, allow_remote=allow_remote, raw_bytes=raw_bytes)
                    model = still_index.external_name(ml_cfg["model"])
                if not vec and use_local:
                    vec = self.local_encoder.encode_image_bytes(raw_bytes)
                    model = self.local_encoder.model_id
                if vec or lvec:
                    # A similar histogram is not grounds for rejecting a different scene
                    # when an encoder can actually compare their content.
                    vector = vec or lvec
                    prior = kept_ml_vecs.setdefault(model, []) if vec else kept_local_vecs
                    cutoff = .96 if vec else .965
                    dup = next((s for s, v in prior if cosine_sim(vector, v) > cutoff), None)
                    if dup:
                        deduped += 1
                        attrs["dup_of"] = dup
                    else:
                        prior.append((url, vector))
                        actual_model = model if vec else siglip.LIGHT
                        blob = siglip.pack_sem_vec(vector) if still_index.family(actual_model) == siglip.MODEL else pack_embedding(vector)
                        if vec:
                            # Bind fresh semantics to both the bytes and the actual vector. A later
                            # light-only refresh must not certify a vector of an older still.
                            attrs["semantic_proof"] = {
                                "image": attrs["content_sha256"], "model": actual_model,
                                "digest": hashlib.sha256(blob).hexdigest(),
                            }
                        embeddings.append((canonical_key, url, actual_model, blob, now))
                        embedded += 1
                box, person, feats = _detect_person_and_garment(raw_bytes)
                styles = _classify_still_styles(feats, vtags, clean, person)
                observed: set[str] = set()
                outfits = [nm for nm, _ in _still_outfit_matches(feats, vtags, cues, observed=observed)]
                dims = self.parse_image_size(raw_bytes)
                if dims and dims[1] > 0:
                    attrs["w"] = dims[0]
                    attrs["h"] = dims[1]
                    attrs["aspect_ratio"] = round(dims[0] / float(dims[1]), 3)
                    attrs["is_portrait"] = dims[1] > dims[0]
                attrs.update({
                    "crop_box": box, "crop_ver": 2,
                    "clean_score": clean,
                    "mood_score": mscore,
                    "person_score": person,
                    "skin_ratio": float(feats.get("skin", 0.0)) if feats else 0.0,
                    "visual_tags": vtags,
                    "style_tags": styles,
                    "outfit_tags_json": json.dumps(outfits, ensure_ascii=False),
                    "picture_outfits": [name for name in outfits if name in observed],
                    "cues": cues,
                    "sfw_score": round(max(0.05, min(0.98, 1.0 - float(feats.get("torso_skin", 0.25)) * 1.4)), 3) if feats else sfw_score,
                    "quality_score": round(min(1.0, clean * 0.6 + mscore * 0.25 + person * 0.15), 3),
                })
            attributes.append((canonical_key, url, json.dumps(attrs, ensure_ascii=False), now))
            indexed += 1

        # Hold the writer only while flushing. Remote reads can take several seconds per image.
        with self.db.user_db() as uconn:
            uconn.executemany(
                "INSERT INTO still_attrs(canonical_key,still_ref,attrs_json,updated_at) "
                "VALUES(?,?,json_object('fetch_failed_at',?,'fetch_fail_count',1),?) "
                "ON CONFLICT(canonical_key,still_ref) DO UPDATE SET attrs_json=json_patch("
                "CASE WHEN json_valid(still_attrs.attrs_json) THEN still_attrs.attrs_json ELSE '{}' END, "
                "json_object('fetch_failed_at',excluded.updated_at,'fetch_fail_count', "
                "coalesce(CASE WHEN json_valid(still_attrs.attrs_json) THEN "
                "CAST(json_extract(still_attrs.attrs_json,'$.fetch_fail_count') AS INTEGER) END,0)+1)), "
                "updated_at=excluded.updated_at", failures,
            )
            uconn.executemany(
                "INSERT INTO still_embeddings(canonical_key, still_ref, model, vector_blob, updated_at) "
                "VALUES(?, ?, ?, ?, ?) ON CONFLICT(canonical_key, still_ref) DO UPDATE SET model=excluded.model, "
                "vector_blob=excluded.vector_blob, updated_at=excluded.updated_at "
                "WHERE excluded.model!='local-hsv64-v1' OR still_embeddings.model IN "
                "('local-hsv64-v1','avera-lite-v1','legacy_vec')", embeddings,
            )
            uconn.executemany(
                "INSERT INTO still_attrs(canonical_key, still_ref, attrs_json, updated_at) VALUES(?, ?, ?, ?) "
                "ON CONFLICT(canonical_key, still_ref) DO UPDATE SET "
                "attrs_json=json_patch(CASE WHEN json_valid(still_attrs.attrs_json) "
                "THEN still_attrs.attrs_json ELSE '{}' END,excluded.attrs_json), updated_at=excluded.updated_at",
                attributes,
            )

        self._vc_summary_cache.clear()
        return {
            "ok": True,
            "canonical_key": canonical_key,
            "mode": "ml_embeddings" if any(kept_ml_vecs.values()) else ("local_visual_64d" if embedded > 0 else "keyword_only"),
            "indexed": indexed,
            "embedded": embedded,
            "deduped": deduped,
            "placeholders": placeholders,
        }

    @staticmethod
    def _channel_scope(user_id):
        # Original custom-* inserts omitted user_id, whose SQL default was 1.
        # They have no ownership proof. Leave the rows intact for later reconciliation.
        # Migrated templates and unlocked channels belong to the importing
        # account. A historical identifier is still safe as a deep link for it.
        legacy = "(slug GLOB 'legacy-vc-[1-9]*' AND substr(slug,11) NOT GLOB '*[^0-9]*')"
        return ("((is_preset=1 AND slug NOT GLOB 'legacy-vc-*') OR (user_id=? AND "
                f"((is_preset IN (1,2) AND {legacy}) OR (is_preset=0 AND "
                "(slug GLOB 'personal-*' OR slug GLOB 'legacy-vc-*' OR user_id<>1)))))",
                (user_id,))

    def list_visual_channels(self, *, user_id: int | None = None, with_previews: bool = True,
                             allowed_library_keys: set[str] | None = None,
                             group_item_ids: set[int] | None = None,
                             include_hidden: bool = False) -> list[dict[str, Any]]:
        key = (user_id, None if allowed_library_keys is None else tuple(sorted(allowed_library_keys)),
               None if group_item_ids is None else tuple(sorted(group_item_ids)), with_previews, include_hidden)
        version = self.db.version("visual_channels", "facet_hidden", "catalog_items", "catalog_sources", "still_attrs",
                                  "media_palettes", "personal_hidden_metadata", "smart_groups", "group_members",
                                  "personal_works")
        return self._vc_summary_cache.get_or_create(
            key, lambda: self._load_visual_channels(user_id=user_id, with_previews=with_previews,
                                                    allowed_library_keys=allowed_library_keys,
                                                    group_item_ids=group_item_ids, include_hidden=include_hidden), version=version)

    def _load_visual_channels(self, *, user_id, with_previews, allowed_library_keys, group_item_ids, include_hidden):
        scope, owner = self._channel_scope(user_id)
        preset_by_slug = {c["id"]: c for c in PRESET_VISUAL_CHANNELS}
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT id, slug, name, prompt_text AS prompt, is_preset, created_at FROM visual_channels "
                f"WHERE {scope} ORDER BY is_preset DESC, id ASC", owner
            ).fetchall()
            hidden_slugs = {r[0] for r in uconn.execute(
                "SELECT facet_key FROM facet_hidden WHERE user_id=? AND kind='visual_channel'", (user_id,)
            )}
            attr_cnt = int(uconn.execute("SELECT COUNT(*) FROM still_attrs WHERE canonical_key != '_dims' "
                "AND (NOT json_valid(attrs_json) OR json_extract(attrs_json,'$.fetch_failed_at') IS NULL "
                "OR json_remove(attrs_json,'$.fetch_failed_at','$.fetch_fail_count') != '{}')").fetchone()[0])

        # Gentle one-shot background warmup for local stills if visual index is still cold
        if (with_previews and allowed_library_keys is None and group_item_ids is None and not self._auto_backfill_kicked and attr_cnt < 24
                and self.get_vision_engine_settings()["idle_warmup"]):
            self._auto_backfill_kicked = True
            try:
                self.start_vision_backfill(limit=60, automatic=True)
            except Exception:
                pass

        out: list[dict[str, Any]] = []
        used_covers: set[str] = set()
        imported = set()
        for r in rows:
            d = dict(r)
            slug = str(d.get("slug") or "")
            preset = preset_by_slug.get(slug)
            if not preset and slug.startswith("legacy-vc-") and d["is_preset"] in (1, 2):
                # Migration omits hidden entries. Imported rows without built-in
                # rules match by their exact prompt and fallback name only.
                identity = (d["is_preset"], d["name"], d["prompt"])
                if identity in imported:
                    continue
                imported.add(identity)
            # Filter after grouping so a hidden imported template cannot reappear under its duplicate ID.
            d["hidden"] = bool(d["is_preset"] and slug in hidden_slugs)
            if d["hidden"] and not include_hidden:
                continue
            color_hint = (preset or {}).get("color") or "#D95382"
            d["prompt_text"] = str(d.get("prompt") or "")
            d["color_hint"] = color_hint
            d["is_builtin"] = int(d.get("is_preset") or 0)
            # The original definitions remain reachable from an explicit
            # archive or deep link. Never promote lighting as a default taste.
            d["compatibility_only"] = bool(d["is_builtin"] and (
                slug in {"neon_night", "warm_home", "rain_wet", "jp_softlight", "dark_cinema"}
                or re.search(r"逆光|雨夜|暖[灯光]|红光|蓝光|冷光|暗调|霓虹|日光|朦胧|暗夜|电影感|胶片|复古|冷色调|黄昏|氛围|暮紫|柔光",
                             d.get("name") or "")
            ))
            d["count"] = 0
            d["cover"] = ""
            d["covers"] = []
            out.append(d)

        if with_previews and out:
            try:
                from server.media.scene_art import still_refs
                where = ""
                args = ()
                if group_item_ids is not None:
                    where += "AND ci.id IN (SELECT value FROM json_each(?)) "
                    args = (json.dumps(list(group_item_ids)),)
                if allowed_library_keys is not None:
                    where += ("AND EXISTS(SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ci.id AND "
                             "cs.library_key IN (SELECT value FROM json_each(?))) ")
                    args = (*args, json.dumps(list(allowed_library_keys)))
                if user_id is not None:
                    hidden = self.hidden_gallery_items(user_id)
                    if hidden:
                        where += "AND ci.id NOT IN (SELECT value FROM json_each(?)) "
                        args = (*args, json.dumps(list(hidden)))
                with (self.db.catalog_for_user(user_id) if user_id is not None else self.db.catalog_db()) as cconn:
                    cat_rows = cconn.execute(
                        "SELECT canonical_key, title, tags_json, actors_json, fanart_path, poster_path, extrafanart_json "
                        "FROM catalog_items ci WHERE extrafanart_json NOT IN ('[]','') "
                        f"{where}ORDER BY ci.updated_at DESC LIMIT 3000", args,
                    ).fetchall()
                visible = {r["canonical_key"]: still_refs(r["extrafanart_json"]) for r in cat_rows}
                with self.db.user_db() as uconn:
                    pal_map = {
                        str(r["canonical_key"]): str(r["dominant"] or "")
                        for r in uconn.execute("SELECT canonical_key, dominant FROM media_palettes").fetchall()
                    }
                    style_still_by_ck: dict[str, tuple[str, set[str], set[str]]] = {}
                    for ck_a, sref, raw in uconn.execute(
                        "SELECT canonical_key, still_ref, attrs_json FROM still_attrs "
                        "WHERE canonical_key IN (SELECT value FROM json_each(?))", (json.dumps(list(visible)),),
                    ):
                        if ck_a in style_still_by_ck:
                            continue
                        try:
                            att = json.loads(raw)
                            actual = still_index.resolve(sref, att, visible[ck_a])
                            if actual and still_index.usable(att):
                                style_still_by_ck[ck_a] = (
                                    actual, set(att.get("visual_tags") or []), set(att.get("style_tags") or [])
                                )
                        except (ValueError, TypeError):
                            continue
                # Fast single-pass C-level substring match (zero per-row regex/json overhead -> <200ms for 55 channels!)
                specs = []
                for d in out:
                    _, kws, tmood, tvtags, tstyles = self._resolve_channel_spec(str(d["id"]), user_id=user_id)
                    low_kws = tuple(dict.fromkeys(k.strip().lower() for k in kws if k.strip()))
                    specs.append((d, low_kws, tmood, tvtags, tstyles, []))

                for r in cat_rows:
                    ck = str(r["canonical_key"])
                    best_ref, vtags, stags = style_still_by_ck.get(ck, ("", set(), set()))
                    hay = f"{r['title'] or ''} {r['tags_json'] or ''} {r['actors_json'] or ''}".lower()
                    mood = classify_palette_mood(pal_map.get(ck, "")) if ck in pal_map else ""
                    preview_raw = None
                    for d, nkws, tmood, tvtags, tstyles, bucket in specs:
                        hit = False
                        if nkws:
                            for k in nkws:
                                if k in hay:
                                    hit = True
                                    break
                        elif tmood and mood == tmood:
                            hit = True
                        if not hit and ((tstyles and (stags & tstyles)) or (tvtags and (vtags & tvtags))):
                            hit = True
                        if hit:
                            d["count"] = int(d["count"]) + 1
                            if len(bucket) < 8:
                                if preview_raw is None:
                                    stills = visible[ck]
                                    preview_raw = best_ref or (stills[0] if stills else str(r["fanart_path"] or r["poster_path"] or ""))
                                if preview_raw:
                                    bucket.append(self._pub_url(preview_raw))
                for d, _, _, _, _, bucket in specs:
                    chosen = [u for u in bucket if u not in used_covers][:2]
                    if len(chosen) < 2:
                        for u in bucket:
                            if u not in chosen:
                                chosen.append(u)
                            if len(chosen) >= 2:
                                break
                    used_covers.update(chosen)
                    d["covers"] = chosen
                    d["cover"] = chosen[0] if chosen else ""
            except Exception:
                pass
        return out

    def create_custom_channel(self, name: str, prompt: str, color_hint: str = "#D95382", *, user_id: int) -> dict[str, Any]:
        nm = (name or "").strip()
        pr = (prompt or "").strip()
        if not nm or not pr:
            raise ValueError("请填写视觉频道名称与描述词")
        now = utc_now_iso()
        import secrets
        slug = "personal-" + secrets.token_hex(16)
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "INSERT INTO visual_channels(user_id, slug, name, prompt_text, is_preset, created_at) VALUES(?,?,?,?,0,?)",
                (user_id, slug, nm, pr, now),
            )
            cid = int(cur.lastrowid)
        self._vc_summary_cache.clear()
        return {
            "ok": True, "id": cid, "slug": slug, "name": nm, "prompt": pr, "prompt_text": pr,
            "color_hint": color_hint or "#D95382", "is_preset": 0, "is_builtin": 0,
        }

    def create_visual_channel(
        self,
        *,
        name: str,
        query_text: str = "",
        prompt_text: str = "",
        color_hint: str = "#D95382",
        seed_still_urls: list[str] | None = None,
        user_id: int,
    ) -> dict[str, Any]:
        pr = (prompt_text or query_text or "").strip()
        return self.create_custom_channel(name=name, prompt=pr, color_hint=color_hint, user_id=user_id)

    def _channel_for_change(self, uconn, channel_id, user_id):
        ref = str(channel_id or "").strip()
        field = "id" if ref.isascii() and ref.isdigit() else "slug"
        scope, owner = self._channel_scope(user_id)
        row = uconn.execute(f"SELECT id,slug,is_preset FROM visual_channels WHERE {field}=? AND {scope}",
                            (ref, *owner)).fetchone()
        if not row:
            raise FileNotFoundError("视觉频道不存在")
        return row

    def update_visual_channel(self, channel_id: int | str, *, user_id: int, name: str = "",
                              prompt_text: str = "", hidden: bool | None = None) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            uconn.execute("BEGIN IMMEDIATE")
            row = self._channel_for_change(uconn, channel_id, user_id)
            cid = int(row["id"])
            if row["is_preset"]:
                if hidden is None:
                    raise ValueError("内置视觉频道只可隐藏或恢复")
                key = (user_id, row["slug"])
                if hidden:
                    uconn.execute("INSERT OR IGNORE INTO facet_hidden(user_id,kind,facet_key,created_at) "
                                  "VALUES(?,'visual_channel',?,?)", (*key, utc_now_iso()))
                else:
                    uconn.execute("DELETE FROM facet_hidden WHERE user_id=? AND kind='visual_channel' AND facet_key=?", key)
                saved = uconn.execute("SELECT 1 FROM facet_hidden WHERE user_id=? AND kind='visual_channel' AND facet_key=?",
                                      key).fetchone() is not None
                if saved != hidden:
                    raise ValueError("频道显示状态未保存，请刷新后重试")
                return {"ok": True, "id": cid, "hidden": saved}

            if hidden is not None:
                raise ValueError("自定义视觉频道不支持隐藏")
            name, prompt_text = name.strip(), prompt_text.strip()
            if not name or not prompt_text:
                raise ValueError("请填写视觉频道名称与描述词")
            uconn.execute("UPDATE visual_channels SET name=?,prompt_text=? WHERE id=? AND user_id=? AND is_preset=0",
                          (name, prompt_text, cid, user_id))
            updated = uconn.execute("SELECT name,prompt_text FROM visual_channels WHERE id=? AND user_id=? AND is_preset=0",
                                    (cid, user_id)).fetchone()
            if not updated or tuple(updated) != (name, prompt_text):
                raise ValueError("频道修改未保存，请刷新后重试")
            return {"ok": True, "id": cid, **dict(updated)}

    def delete_visual_channel(self, channel_id: int | str, *, user_id: int) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            uconn.execute("BEGIN IMMEDIATE")
            row = self._channel_for_change(uconn, channel_id, user_id)
            if row["is_preset"]:
                raise ValueError("内置视觉频道不可删除")
            uconn.execute("DELETE FROM visual_channels WHERE id=? AND user_id=? AND is_preset=0",
                          (row["id"], user_id))
        self._vc_summary_cache.clear()
        return {"ok": True, "deleted_id": int(row["id"])}

    def _resolve_channel_spec(self, prompt_or_channel: str, *, user_id=None, required=False) -> tuple[str, list[str], str, set[str], set[str]]:
        raw_q = (prompt_or_channel or "").strip()
        preset = next(
            (c for c in PRESET_VISUAL_CHANNELS if c["id"] == raw_q or c["name"] == raw_q),
            None,
        )
        ch_name = preset["name"] if preset else raw_q
        if preset is None and raw_q:
            scope, owner = self._channel_scope(user_id)
            field = "id=?" if raw_q.isascii() and raw_q.isdigit() else "(slug=? OR name=?)"
            params = (raw_q,) if field == "id=?" else (raw_q, raw_q)
            with self.db.user_db() as uconn:
                db_ch = uconn.execute(
                    f"SELECT slug,name,prompt_text FROM visual_channels WHERE {field} AND {scope} ORDER BY id LIMIT 1",
                    (*params, *owner),
                ).fetchone()
            if not db_ch and required:
                raise FileNotFoundError("视觉频道不存在")
            if db_ch:
                slug = str(db_ch["slug"] or "")
                ch_name = str(db_ch["name"] or raw_q)
                preset = next((c for c in PRESET_VISUAL_CHANNELS if c["id"] == slug), None)
                if preset is None:
                    raw_q = str(db_ch["prompt_text"] or ch_name)

        raw_terms = list(preset["keywords"]) if preset else [w for w in re.split(r"[\s,，、/]+", raw_q) if w]
        target_mood = str(preset["mood"]) if preset else ""
        target_vtags = set(preset.get("vtags") or []) if preset else set()
        target_styles = set(preset.get("styles") or []) if preset else set()
        keywords: list[str] = []
        for t in raw_terms:
            if not preset and t in _MOOD_ONLY_WORDS:
                target_mood = target_mood or _MOOD_ONLY_WORDS[t]
            else:
                keywords.append(t)
        return ch_name, keywords, target_mood, target_vtags, target_styles

    def query_visual_channel(
        self, prompt_or_channel: str, *, limit: int = 24, allowed_library_keys: set[str] | None = None,
        user_id: int | None = None, require_channel: bool = False, group_item_ids: set[int] | None = None,
        shuffle: bool = False,
    ) -> dict[str, Any]:
        """Visual channel recall: fuses per-still visual style tags/features, ML cosine (when enabled), and film cues."""
        ch_name, keywords, target_mood, target_vtags, target_styles = self._resolve_channel_spec(
            prompt_or_channel, user_id=user_id, required=require_channel)
        raw_terms = keywords or ([ch_name] if ch_name else [])

        model, queries = self.text_embeddings([" ".join(raw_terms)]) if raw_terms else ("", [])
        emb_by_ck: dict[str, tuple[float, str]] = {}
        with self.db.user_db() as uconn:
            pal_map = {
                r["canonical_key"]: r["dominant"]
                for r in uconn.execute("SELECT canonical_key, dominant FROM media_palettes").fetchall()
            }
        def load_attrs():
            attrs = {}
            with self.db.user_db() as conn:
                for ck, ref, raw in conn.execute("SELECT canonical_key, still_ref, attrs_json FROM still_attrs WHERE canonical_key != '_dims'"):
                    try:
                        att = json.loads(raw or "{}")
                        if isinstance(att, dict):
                            attrs.setdefault(str(ck), []).append((str(ref), att))
                    except (TypeError, ValueError):
                        continue
            return attrs
        attrs_by_ck = self._channel_attrs.get_or_create(("attrs",), load_attrs, version=self.db.version("still_attrs"), shared=True)
        with (self.db.catalog_for_user(user_id) if user_id is not None else self.db.catalog_db()) as cconn:
            items = cconn.execute(
                "SELECT id, canonical_key, number, title, plot, actors_json, tags_json, poster_path, fanart_path, extrafanart_json "
                "FROM catalog_items ORDER BY updated_at DESC"
            ).fetchall()
            if group_item_ids is not None:
                items = [r for r in items if int(r["id"]) in group_item_ids]
            if allowed_library_keys is not None:
                allowed_ids = {
                    int(s["item_id"]) for s in cconn.execute("SELECT item_id, library_key FROM catalog_sources")
                    if str(s["library_key"] or "") in allowed_library_keys
                }
                items = [r for r in items if int(r["id"]) in allowed_ids]

        if user_id is not None:
            hidden = self.hidden_gallery_items(user_id)
            items = [r for r in items if r["id"] not in hidden]
        scored: list[tuple[float, str, dict[str, Any]]] = []
        norm_kws = [norm_query(kw) for kw in keywords if kw.strip()]
        low_kws = tuple(dict.fromkeys(kw.strip().lower() for kw in keywords if kw.strip()))
        references = {r["canonical_key"]: set(_parse_json_list_str(r["extrafanart_json"])) for r in items}
        if queries:
            for sim, key, ref in still_index.scores(self.db, references, model, queries, text=True):
                if sim > emb_by_ck.get(key, (0, ""))[0]:
                    emb_by_ck[key] = sim, ref
        used_ml = bool(emb_by_ck)

        for r in items:
            ck = str(r["canonical_key"])
            raw_hay = f"{r['title'] or ''} {r['plot'] or ''} {r['tags_json'] or ''} {r['actors_json'] or ''}".lower()
            quick_hits = sum(1 for k in low_kws if k in raw_hay) if low_kws else 0
            has_attrs = ck in attrs_by_ck
            has_ml = used_ml and ck in emb_by_ck
            mood = classify_palette_mood(pal_map.get(ck, "")) if ck in pal_map else ""
            if quick_hits == 0 and not has_attrs and not has_ml and (norm_kws or not target_mood or mood != target_mood):
                continue

            tags = json.loads(r["tags_json"] or "[]")
            actors = json.loads(r["actors_json"] or "[]")
            stills = [str(u) for u in json.loads(r["extrafanart_json"] or "[]") if u]
            kw_hits = quick_hits
            if kw_hits == 0 and norm_kws:
                hay_norm = norm_query(f"{r['title']} {r['plot']} {' '.join(tags)} {' '.join(actors)}")
                kw_hits = sum(1 for nkw in norm_kws if nkw and nkw in hay_norm)

            ml_sim, best_ml_still = emb_by_ck.get(ck, (0.0, ""))

            # Pick the best visually-analyzed still for this channel (using per-still style_tags / visual_tags / outfit_tags)
            best_still = best_ml_still
            best_still_bonus = 0.0
            best_styles: list[str] = []
            still_attr_list = attrs_by_ck.get(ck) or []
            if still_attr_list:
                best_cand_score = -1.0
                for sref, att in still_attr_list:
                    sref = still_index.resolve(sref, att, references[ck])
                    if not sref or (best_ml_still and best_ml_still != sref):
                        continue
                    if att.get("dup_of") or float(att.get("clean_score") or 0.7) < 0.42:
                        continue
                    vtags = set(att.get("visual_tags") or [])
                    stags = list(att.get("style_tags") or [])
                    otags = still_index.picture_outfits(att)
                    sb = 0.0
                    if target_styles and any(s in target_styles for s in stags):
                        sb += 1.8
                    if target_vtags and (vtags & target_vtags):
                        sb += 1.0
                    if norm_kws and otags:
                        ohay = norm_query(" ".join(otags))
                        if any(nkw in ohay for nkw in norm_kws):
                            sb += 1.6
                    qscore = float(att.get("quality_score") or 0.6) + float(att.get("mood_score") or 0.4) * 0.4
                    total_s = sb + qscore
                    if total_s > best_cand_score:
                        best_cand_score = total_s
                        best_still = sref
                        best_still_bonus = sb
                        best_styles = stags

            if not best_still:
                best_still = stills[0] if stills else str(r["fanart_path"] or r["poster_path"] or "")

            score = 0.0
            if kw_hits > 0:
                score += kw_hits * 3.0 + best_still_bonus
                if target_mood and mood == target_mood:
                    score += 1.0
            elif not norm_kws and target_mood and mood == target_mood:
                score += 2.0 + best_still_bonus
            elif best_still_bonus >= 1.8 and (target_styles or target_vtags):
                # Pure per-still visual style recall when still pixel analysis strongly matched the channel style!
                score += best_still_bonus * 1.4

            if best_ml_still:
                score += ml_sim * 5.0

            if score > 0.0:
                pub_still = self._pub_url(best_still) if best_still else ""
                scored.append((
                    score, best_still,
                    {
                        "id": int(r["id"]),
                        "metadata_id": int(r["id"]),
                        "canonical_key": ck,
                        "number": r["number"],
                        "title": r["title"],
                        "actors": actors[:3],
                        "tags": tags[:6],
                        "mood": mood or "rose",
                        "style_tags": best_styles,
                        "url": pub_still,
                        "still_preview": pub_still,
                        "still_count": len(stills),
                        "match_score": round(score, 2),
                        "ml_similarity": round(ml_sim, 3) if used_ml else None,
                    },
                ))

        if shuffle:
            _shuffle_stills(scored)
        else:
            scored.sort(key=lambda x: -x[0])
        page = []
        for _, raw_ref, row in scored[:limit]:
            if require_channel and raw_ref:
                row["still_key"] = _still_key(row["metadata_id"], raw_ref)
            page.append(row)
        return {
            "ok": True,
            "mode": "ml_embeddings" if used_ml else "keyword_deterministic",
            "channel": ch_name,
            "keywords": keywords,
            "items": page,
            "total": len(scored),
        }

    def portrait_url(self, src: str, box: str = "", mode: str = "crop") -> str:
        query = {"src": src, "mode": mode, "v": _PORTRAIT_VERSION}
        if box:
            query["box"] = box
        return self._pub_url("/api/user/vision/portrait?" + urllib.parse.urlencode(query))

    def _wardrobe_url(self, src: str, item_id: int, ref: wardrobe_portrait.Reference, others=(), *, original=False) -> str:
        keys = ".".join(wardrobe_portrait.source_id(raw) for raw in [src, *others])
        query = {"src": keys, "actor_id": ref.actor_id, "item_id": item_id,
                 "mode": "wardrobe-full" if original else "wardrobe",
                 "v": f"{wardrobe_portrait.VERSION}-{ref.version}"}
        return self._pub_url("/api/user/vision/portrait?" + urllib.parse.urlencode(query))

    def portrait_cache_path(self, src, box="", mode="raw"):
        key = hashlib.md5(f"{_PORTRAIT_VERSION}|{mode}|{src}|{box}".encode()).hexdigest()
        return self.assets_dir / "portrait_cache" / f"{key}.jpg"

    def local_image_path(self, src):
        if src.startswith("/api/user/photo/"):
            name = src.split("?", 1)[0].removeprefix("/api/user/photo/")
            if not name or Path(name).name != name:
                raise PermissionError("无效的写真路径")
            path = self.assets_dir / "photos" / name
        else:
            if src.startswith(("//", "\\\\")):
                raise PermissionError("禁止访问未映射的网络路径")
            path = self.local_resolver(src)
        path = path.resolve()
        photos = Path(os.environ.get("ACTOR_PHOTOS_DIR") or "/photos").resolve()
        if path.suffix.lower() not in ALLOWED_IMAGE_EXTS or not (
            photos in path.parents or self.local_image_allowed(path)
        ):
            raise PermissionError("图片不在可访问的媒体目录内")
        return path

    def image_bytes(self, src, timeout=8.0):
        if src.lower().startswith(("http://", "https://")):
            headers = {"User-Agent": "Mozilla/5.0 AVera/1.0", "Referer": referer_for_url(src)}
            if wiki_image(src):
                headers["User-Agent"] = "AVeraMediaLibrary/1.0 (https://github.com/dogmicats/AVera; personal-library)"
                if "/Special:FilePath/" in src and "width=" not in src:
                    src += ("&" if "?" in src else "?") + "width=900"
            status, _, data = public_fetch(self.proxy_router, src, timeout=timeout, headers=headers,
                                           transport=self._transport)
            if status != 200:
                raise FileNotFoundError("远端图片暂不可用")
        else:
            with self.local_image_path(src).open("rb") as stream:
                data = stream.read((12 << 20) + 1)
        if len(data) > 12 << 20:
            raise ValueError("图片过大")
        with Image.open(io.BytesIO(data)) as img:
            if img.width * img.height > 32_000_000:
                raise ValueError("图片尺寸过大")
            img.verify()
        return data

    def render_portrait(self, src, box_q="", mode="crop", *, actor_id: int = 0, item_id: int = 0):
        ref = None
        if mode == "wardrobe" and actor_id > 0 and item_id > 0:
            src, ref = self.wardrobe_image(src, actor_id, item_id)
            box_q = f"{wardrobe_portrait.VERSION}|{item_id}|{ref.version}"
        elif mode not in ("crop", "raw") or not src:
            raise ValueError("请指定图片和有效的裁切方式")
        if not src.lower().startswith(("https://", "http://")):
            path = self.local_image_path(src)
            if ref:
                box_q += f"|{path.stat().st_mtime_ns}"
        cpath = self.portrait_cache_path(src, box_q, mode)
        with self._portrait_lock:
            if cpath.is_file():
                os.utime(cpath, None)
                return cpath.read_bytes()
        raw_bytes = self.image_bytes(src)
        with Image.open(io.BytesIO(raw_bytes)) as img:
            im = (ImageOps.exif_transpose(img) if ref else img).convert("RGB")
        W, H = im.size
        if ref:
            features = self._wardrobe_features(ref)
            cropped = wardrobe_portrait.frame(im, features, self.assets_dir)
        elif mode == "raw":
            im.thumbnail((720, 1080), Image.Resampling.LANCZOS)
            cropped = im
        else:
            if not box_q:
                box_q, _, _ = _detect_person_and_garment(raw_bytes)
            parts = [float(p) for p in box_q.split(",")]
            if len(parts) != 4 or not all(0 <= p <= 1 for p in parts):
                raise ValueError("裁切范围应在 0 到 1 之间")
            x0, y0, x1, y1 = parts
            if x0 >= x1 or y0 >= y1:
                raise ValueError("裁切范围无效")
            px0 = max(0, min(W - 2, int(round(x0 * W))))
            py0 = max(0, min(H - 2, int(round(y0 * H))))
            px1 = max(px0 + 2, min(W, int(round(x1 * W))))
            py1 = max(py0 + 2, min(H, int(round(y1 * H))))
            cropped = im.crop((px0, py0, px1, py1))
            cropped = ImageOps.fit(cropped, (420, 630), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        cropped.save(buf, format="JPEG", quality=86, optimize=True)
        out_bytes = buf.getvalue()
        with self._portrait_lock:
            try:
                cpath.parent.mkdir(parents=True, exist_ok=True)
                tmp = cpath.with_suffix(".tmp")
                tmp.write_bytes(out_bytes)
                tmp.replace(cpath)
                files = sorted(cpath.parent.glob("*.jpg"), key=lambda f: f.stat().st_mtime_ns)
                for old in files[:-1500]:
                    old.unlink(missing_ok=True)
            except OSError:
                pass  # Cache failure must not hide an otherwise valid portrait.
        return out_bytes

    def _analyze_actor_stills_batch(self, films, max_new=24, time_budget=12.0):
        deadline = time.monotonic() + time_budget
        attrs = {}
        if not films:
            return attrs
        cues_by_key = {f["canonical_key"]: f["cues"] for f in films}
        with self.db.user_db() as conn:
            for ck, ref, raw in conn.execute(
                f"SELECT canonical_key, still_ref, attrs_json FROM still_attrs WHERE canonical_key IN ({','.join('?' * len(films))})",
                tuple(cues_by_key),
            ):
                try:
                    att = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if not isinstance(att, dict):
                    continue
                if att.get("crop_ver") == 2 and att.get("crop_box") and att.get("cues", cues_by_key[ck]) == cues_by_key[ck]:
                    attrs[ck, ref] = att

        if max_new <= 0:
            return attrs

        def analyze(f, raw):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            img = self.image_bytes(raw, timeout=min(3.5, remaining))
            lvec, clean, mood, tags = _extract_visual_features(img)
            box, person, feats = _detect_person_and_garment(img)
            if not feats:
                return None
            observed: set[str] = set()
            names = [name for name, _ in _still_outfit_matches(feats, tags, f["cues"], observed=observed)]
            styles = _classify_still_styles(feats, tags, clean, person)
            return {"still_key": _still_key(f["id"], raw), "crop_box": box, "crop_ver": 2,
                    "outfit_tags_json": json.dumps(names, ensure_ascii=False), "cues": f["cues"],
                    "picture_outfits": [name for name in names if name in observed],
                    "clean_score": clean, "mood_score": mood, "person_score": person,
                    "skin_ratio": feats["skin"], "visual_tags": tags, "style_tags": styles,
                    "_vec": lvec}

        pending = {}
        for f in films:
            for raw, _ in f["candidates"]:
                key = f["canonical_key"], raw
                if key not in attrs and len(pending) < max_new:
                    pending[self._wardrobe_workers.submit(analyze, f, raw)] = key
        if not pending:
            return attrs
        done, late = wait(pending, timeout=max(0, deadline - time.monotonic()))
        for future in late:
            future.cancel()
        rows = []
        emb_rows = []
        now_iso = utc_now_iso()
        for future in done:
            try:
                att = future.result()
            except (OSError, ValueError, httpx.HTTPError, Image.DecompressionBombError, SyntaxError):
                continue
            if att:
                key = pending[future]
                lvec = att.pop("_vec", None)
                attrs[key] = att
                rows.append((*key, json.dumps(att, ensure_ascii=False), now_iso))
                if lvec:
                    emb_rows.append((key[0], key[1], "local-hsv64-v1", pack_embedding(lvec), now_iso))
        if rows:
            with self.db.user_db() as conn:
                conn.executemany(
                    "INSERT INTO still_attrs(canonical_key, still_ref, attrs_json, updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(canonical_key,still_ref) DO UPDATE SET "
                    "attrs_json=json_patch(CASE WHEN json_valid(still_attrs.attrs_json) "
                    "THEN still_attrs.attrs_json ELSE '{}' END,excluded.attrs_json), updated_at=excluded.updated_at", rows)
                if emb_rows:
                    conn.executemany(
                        "INSERT OR IGNORE INTO still_embeddings(canonical_key, still_ref, model, vector_blob, updated_at) "
                        "VALUES(?,?,?,?,?)", emb_rows)
        return attrs

    def _kick_actor_wardrobe_bg(self, aid, films):
        with self._wardrobe_lock:
            if aid in self._wardrobe_inflight:
                return
            self._wardrobe_inflight.add(aid)

        def warm():
            try:
                self._analyze_actor_stills_batch(films, 80, 40.0)
                try:
                    from server.ai.gallery import tagger as gallery_tagger
                    gallery_tagger.tag_existing_stills(db=self.db, vision=self, assets_dir=self.assets_dir,
                        canonical_keys=[f["canonical_key"] for f in films if f.get("canonical_key")], limit=400)
                except Exception:
                    pass
            finally:
                with self._wardrobe_lock:
                    self._wardrobe_inflight.discard(aid)
                self.invalidate_wardrobe_cache(aid)

        threading.Thread(target=warm, daemon=True, name=f"wd-{aid}").start()

    def _wardrobe_features(self, ref):
        return self._wardrobe_refs.get_or_create(
            (ref.actor_id,), lambda: wardrobe_portrait.read_features(ref, self.assets_dir), version=ref.version
        )

    def _prefer_wardrobe_stills(self, outfits, candidates, ref):
        """Pass at most two already-imported alternatives. Never examine pixels in a page request."""
        if not ref.path:
            return
        for outfit in outfits:
            for entry in outfit["stills"]:
                mid = entry["metadata_id"]
                options = candidates.get((outfit["name"], mid), [])
                if len(options) < 2 or entry["is_poster"]:
                    continue
                options = sorted(options, key=lambda pair: -pair[0])
                raw = options[0][1]
                if not wardrobe_portrait.managed(raw, self.assets_dir):
                    continue
                others = [u for _, u in options[1:] if wardrobe_portrait.managed(u, self.assets_dir)][:2]
                if others:
                    entry["portrait_url"] = self._wardrobe_url(raw, mid, ref, others)
                    entry["url"] = self._wardrobe_url(raw, mid, ref, others, original=True)
            outfit["cover"] = outfit["stills"][0]["portrait_url"]

    def wardrobe_image(self, keys, actor_id, item_id):
        """The thumbnail and lightbox must agree, including when the original top choice is ambiguous."""
        items, ref = wardrobe_portrait.resolve_source(self.db, self.assets_dir, actor_id, item_id, keys)
        if len(items) > 1 and ref.path:
            refs = self._wardrobe_features(ref)
            if refs:
                for src in items:
                    path = Path(src)
                    try:
                        st = path.stat()
                        if st.st_size > 12 << 20:
                            continue
                        matched = self._wardrobe_matches.get_or_create(
                            (ref.version, src),
                            lambda: wardrobe_portrait.matches_file(path, refs, self.assets_dir),
                            version=(st.st_mtime_ns, st.st_size),
                        )
                        if matched:
                            return src, ref
                    except (OSError, ValueError, RuntimeError):
                        continue
        return items[0], ref

    def invalidate_wardrobe_cache(self, actor_id: int | None = None) -> None:
        self._wardrobe_cache.clear(None if actor_id is None else lambda key: key[0] == actor_id)

    def build_actor_wardrobe(self, actor_id: int, *, user_id: int = 1, allowed_library_keys=None):
        scope = None if allowed_library_keys is None else tuple(sorted(allowed_library_keys))
        from server.ai.gallery.library import StillChecks

        def load():
            checks = StillChecks(self.db)
            result = self._build_wardrobe(actor_id, user_id=user_id, scope=scope, checks=checks)
            return result, checks.locations

        key = (actor_id, user_id, scope)
        version = self.db.version("actors", "catalog_items", "catalog_sources", "item_actors", "actor_gallery",
                                  "actor_photos", "still_attrs", "gallery_links", "gallery_runs", "users",
                                  "smart_groups", "group_members", "personal_works", "libraries")
        result, stamps = self._wardrobe_cache.get_or_create(key, load, version=version)
        if stamps:
            current = StillChecks(self.db)
            if any(current.locate(ref) != stamp for ref, stamp in stamps.items()):
                self._wardrobe_cache.clear(lambda entry: entry == key)
                result, _ = self._wardrobe_cache.get_or_create(key, load, version=version)
        return result

    def _build_wardrobe(self, actor_id: int, *, user_id: int, scope=None, checks=None):
        with self.db.catalog_db() as conn:
            ar = conn.execute("SELECT canonical_name,gender,avatar_path,updated_at FROM actors WHERE id=?",
                              (actor_id,)).fetchone()
            name = ar[0] if ar else ""
            if ar and str(ar[1] or "").strip().lower() in ("male", "m", "男"):
                return {"ok": True, "actor_id": actor_id, "actor_name": name, "outfits": [], "items": [], "dimensions": {g: [] for g in _WARDROBE_GROUPS}}
            restrict = "" if scope is None else (
                "AND EXISTS(SELECT 1 FROM catalog_sources s WHERE s.item_id=i.id "
                "AND s.library_key IN (SELECT value FROM json_each(?))) "
            )
            params = (actor_id, name, name) + (() if scope is None else (json.dumps(scope),))
            films = [dict(row) for row in conn.execute(
                "SELECT i.id,i.canonical_key,i.number,i.title,i.original_title,i.series,i.plot,i.tags_json,"
                "i.poster_path,i.fanart_path,i.extrafanart_json, "
                "(SELECT count(*) FROM item_actors ia JOIN actors a ON a.id=ia.actor_id "
                " WHERE ia.item_id=i.id AND lower(COALESCE(a.gender,'female'))!='male') AS female_cast_count "
                "FROM catalog_items i WHERE (i.id IN (SELECT item_id FROM item_actors WHERE actor_id=?) "
                "OR ((instr(i.actors_json, json_quote(?))>0 OR instr(i.actors_json,char(92))>0) AND EXISTS("
                "SELECT 1 FROM json_each(i.actors_json) WHERE value=?))) "
                + restrict + "ORDER BY i.release_date DESC, i.id DESC LIMIT 360", params)] if name else []
        ref = wardrobe_portrait.reference(self.assets_dir, actor_id, str(ar[2] or "") if ar else "",
                                          str(ar[3] or "") if ar else "")
        eligible = []
        _, cloud_roots = get_cloud_mount_scope(self.db)
        for f in films:
            tags_str = str(f.get("tags_json") or "[]")
            if _RE_COMPILATION.search(f"{f.get('title') or ''} {f.get('original_title') or ''} {tags_str}"):
                continue
            # Count FEMALE co-stars only (male co-stars in 3P/multi-actor solo works must NEVER drop a solo actress film!)
            is_solo_tag = any(k in tags_str for k in ("单体作品", "単体作品"))
            if not is_solo_tag and int(f.get("female_cast_count") or 0) >= 4:
                continue
            cues = _film_outfit_cues(
                str(f.get("title") or ""),
                tags_str,
                str(f.get("original_title") or ""),
                str(f.get("series") or ""),
                str(f.get("plot") or ""),
            )
            if not cues:
                continue
            covers = tuple(u for u in (f["poster_path"], f["fanart_path"]) if isinstance(u, str) and u)
            # Prioritize actual scene stills (extrafanart[:6] — early clothed costume shots!) ahead of film covers
            stills_list = [u for u in json.loads(f["extrafanart_json"] or "[]")[:6] if isinstance(u, str) and u]
            stills_list = _usable_stills(stills_list, cloud_roots)
            covers = _usable_stills(list(covers), cloud_roots)
            stills_set = set(stills_list)
            cover_set = set(covers) - stills_set
            urls = [*stills_list, *covers]
            f["candidates"] = [(url, url in cover_set) for url in dict.fromkeys(urls)]
            f["stills_list"] = stills_list
            f["cues"] = cues
            eligible.append(f)
        attrs = self._analyze_actor_stills_batch(eligible, max_new=0, time_budget=0.0)
        if any((f["canonical_key"], url) not in attrs for f in eligible for url, _ in f["candidates"]):
            self._kick_actor_wardrobe_bg(actor_id, eligible)
        # Keep ONLY the single best matching STILL per (outfit, film) so film_count === len(stills) ALWAYS!
        best_per_outfit_film: dict[str, dict[int, dict[str, Any]]] = {}
        alternatives: dict[tuple[str, int], list[tuple[float, str]]] = {}
        for f in eligible:
            mid, cues = int(f["id"]), f["cues"]
            sorted_cues = sorted(cues.items(), key=lambda kv: -kv[1])
            primary_outfit = sorted_cues[0][0]
            # Strict top-2 clear wardrobe personas per film (score >= 2.0)
            film_target_outfits = [k for k, v in sorted_cues if v >= 2.0][:2]
            if not film_target_outfits:
                continue
            has_any_still = bool(f.get("stills_list"))
            film_matched_outfits: set[str] = set()
            fallback_still: tuple[str, bool, dict[str, Any] | None] | None = None

            for idx_cand, (raw_u, is_cov) in enumerate(f["candidates"]):
                att = attrs.get((f["canonical_key"], raw_u))
                # Best fallback prefers first non-cover still over poster cover
                if fallback_still is None or (fallback_still[1] and not is_cov):
                    fallback_still = (raw_u, is_cov, att)
                if att and is_cov and att.get("clean_score") == 0.05 and att.get("skin_ratio", 0) <= 0.42:
                    att = None
                if att:
                    if att.get("dup_of") or float(att.get("clean_score") or 1.0) < 0.45:
                        continue
                    if float(att.get("person_score") or 0.5) < 0.36:
                        continue
                    try:
                        outfits_hit = json.loads(att.get("outfit_tags_json") or "[]")
                    except Exception:
                        outfits_hit = []
                    skin_r = float(att.get("skin_ratio") or 0.0)
                    # Strict clothing-integrity gate: reject high-skin nude stills for clothed outfits!
                    outfits_hit = [
                        n for n in outfits_hit
                        if n in film_target_outfits
                        and (skin_r <= (0.55 if n in _RELAXED_SKIN_OUTFITS else 0.36))
                    ]
                    if not outfits_hit and not is_cov and skin_r <= (0.48 if primary_outfit in _RELAXED_SKIN_OUTFITS else 0.32):
                        # Clean clothed early still (0..2) from a strongly tagged film qualifies for its primary outfit
                        if idx_cand <= 2 and cues.get(primary_outfit, 0.0) >= 2.5:
                            outfits_hit = [primary_outfit]
                    pscore = float(att.get("person_score") or 0.65)
                    clean = float(att.get("clean_score") or 0.75)
                    mood = float(att.get("mood_score") or 0.55)
                    verified = True
                else:
                    # Unanalyzed candidate: prefer early still[0] (or cover only if film has zero stills) while bg warms
                    if is_cov and has_any_still:
                        continue
                    if not is_cov and idx_cand > 0:
                        continue
                    if cues.get(primary_outfit, 0.0) < 2.5:
                        continue
                    outfits_hit = [primary_outfit]
                    pscore = 0.58
                    clean = 0.70
                    mood = 0.50
                    skin_r = 0.28
                    verified = False
                if not outfits_hit:
                    continue
                p_url = self._wardrobe_url(raw_u, mid, ref)
                for pname in outfits_hit:
                    exclusivity = 0.55 if pname == primary_outfit else 0.0
                    cue_bonus = min(0.50, cues.get(pname, 0.0) * 0.10)
                    clothed_bonus = max(0.0, 0.45 * (1.0 - min(1.0, skin_r)))
                    # Strictly reward verified non-poster scene stills over film posters!
                    still_bonus = (0.75 if verified else 0.35) if not is_cov else 0.0
                    score = round(
                        pscore * 1.25 + clean * 0.55 + mood * 0.35 + still_bonus + exclusivity + cue_bonus + clothed_bonus,
                        3,
                    )
                    ent = {
                        "url": self._pub_url(raw_u),
                        "id": mid,
                        "portrait_url": p_url,
                        "metadata_id": mid,
                        "number": str(f.get("number") or ""),
                        "title": str(f.get("title") or ""),
                        "score": score,
                        "is_poster": is_cov,
                    }
                    if not is_cov:
                        alternatives.setdefault((pname, mid), []).append((score, raw_u))
                    by_film = best_per_outfit_film.setdefault(pname, {})
                    prev_ent = by_film.get(mid)
                    if prev_ent is None or score > prev_ent["score"]:
                        by_film[mid] = ent
                    film_matched_outfits.add(pname)

            # High-confidence cue fallback (>= 2.5 official tag): only if not matched yet, pick lowest-skin still (or cover if no stills)
            if fallback_still is not None and primary_outfit not in film_matched_outfits and cues.get(primary_outfit, 0.0) >= 2.5:
                fb_u, fb_is_cov, fb_att = fallback_still
                fb_skin = float((fb_att or {}).get("skin_ratio") or 0.28)
                pub = self._pub_url(fb_u)
                by_film = best_per_outfit_film.setdefault(primary_outfit, {})
                if mid not in by_film:
                    skin_pen = 0.0 if fb_skin <= (0.58 if primary_outfit in _RELAXED_SKIN_OUTFITS else 0.42) else -0.45
                    by_film[mid] = {
                        "url": pub,
                        "id": mid,
                        "portrait_url": self._wardrobe_url(fb_u, mid, ref),
                        "metadata_id": mid,
                        "number": str(f.get("number") or ""),
                        "title": str(f.get("title") or ""),
                        "score": round(1.10 + (0.25 if not fb_is_cov else 0.0) + skin_pen, 3),
                        "is_poster": fb_is_cov,
                    }

        outfits = []
        for pname, by_film in best_per_outfit_film.items():
            if not by_film:
                continue
            per_film_best = sorted(by_film.values(), key=lambda x: (-x["score"], -int(x["metadata_id"])))
            outfits.append({
                "name": pname,
                "count": len(per_film_best),
                "film_count": len(per_film_best),
                "cover": per_film_best[0]["portrait_url"],
                "stills": per_film_best,
            })
        outfits.sort(key=lambda x: (-x["film_count"], -x["count"]))
        self._prefer_wardrobe_stills(outfits[:24], alternatives, ref)
        shelves = []
        photos = self.actor_photos(actor_id, name, user_id) if name and self.actor_photos else []
        # Only include dedicated local /photos/<actor>/sns folders; do NOT duplicate actor_gallery (already shown in 「写真」 above!).
        for kind, label in (("sns", "日常 · SNS"),):
            stills = []
            for raw, source, category, path in photos:
                if source == "photo" and path and category == kind:
                    url = self.portrait_url(raw, mode="raw")
                    stills.append({"id": 0, "url": url, "is_poster": False,
                                   "portrait_url": self.portrait_url(raw), "metadata_id": 0,
                                   "number": label, "title": f"{name} · {label}", "score": 0.7})
            if len(stills) >= 2:
                shelves.append({"name": label, "film_count": 0, "count": len(stills),
                                "cover": stills[0]["portrait_url"], "stills": stills[:24]})
        outfits = _wardrobe_with_covers(outfits + shelves)[:24]
        for item in outfits:
            item.update(label=item["name"],
                        preview_urls=[s.get("portrait_url") or s.get("url", "") for s in item["stills"][:4]])
        profiles = {p["name"]: p for p in WARDROBE_PROFILES}
        for item in outfits:
            profile = profiles.get(item["name"], {})
            item.update(group="outfit", term_ids=list(WARDROBE_GALLERY_TERMS.get(profile.get("key", ""), ())))
        dimensions = self._wardrobe_dimensions(actor_id, name, outfits, scope, user_id, ref, checks)
        return {"ok": True, "actor_id": actor_id, "actor_name": name,
                "outfits": outfits, "items": outfits, "dimensions": dimensions}

    def _wardrobe_solo_films(self, scope, user_id):
        """Use only unambiguous female credits, within the requested libraries."""
        with self.db.catalog_for_user(user_id) as conn:
            actors = {str(r[1]): (int(r[0]), str(r[2] or ""), str(r[3] or "")) for r in conn.execute(
                "SELECT id, canonical_name, gender, avatar_path FROM actors")}
            restrict = "" if scope is None else (" WHERE EXISTS(SELECT 1 FROM catalog_sources s "
                "WHERE s.item_id=i.id AND s.library_key IN (SELECT value FROM json_each(?)))")
            rows = [dict(r) for r in conn.execute(
                "SELECT i.id,i.canonical_key,i.number,i.title,i.original_title,i.series,i.plot,i.tags_json,"
                "i.actors_json,i.extrafanart_json,i.poster_path FROM catalog_items i" + restrict,
                () if scope is None else (json.dumps(list(scope)),))]
            links = {}
            for mid, name in conn.execute("SELECT ia.item_id,a.canonical_name FROM item_actors ia "
                                          "JOIN actors a ON a.id=ia.actor_id"):
                links.setdefault(int(mid), set()).add(str(name))
        films = []
        hidden = self.hidden_gallery_items(user_id)
        for f in rows:
            if f["id"] in hidden:
                continue
            if _RE_COMPILATION.search(f"{f['title'] or ''} {f['original_title'] or ''} {f['tags_json'] or ''}"):
                continue
            try:
                names = json.loads(f["actors_json"] or "[]")
                if not isinstance(names, list):
                    continue
                names = {n.strip() for n in names if isinstance(n, str) and n.strip()} | links.get(int(f["id"]), set())
                refs = json.loads(f["extrafanart_json"] or "[]")
            except (TypeError, ValueError):
                continue
            # Unknown credits cannot safely be assumed to be male.
            if not names or any(n not in actors for n in names):
                continue
            female = [n for n in names if actors[n][1].strip().lower() not in ("male", "m", "\u7537")]
            if len(female) != 1:
                continue
            f["actor_name"] = female[0]
            f["actor_id"], _, f["avatar"] = actors[female[0]]
            f["refs"] = {r for r in refs if isinstance(r, str)} if isinstance(refs, list) else set()
            films.append(f)
        return films

    def _wardrobe_observations(self, films, *, user_id=1, scope=None, checks=None):
        from server.ai.gallery.library import StillChecks, still_proof
        checks = checks or StillChecks(self.db)
        from server.ai.gallery.terms import ACTIVE_ONLY, FIXED, TERMS
        from server.ai.gallery.curation import LAYOUT
        by_key = {f["canonical_key"]: f for f in films}
        observations = []
        with self.db.user_db() as conn:
            rows = conn.execute("SELECT canonical_key,still_ref,attrs_json FROM still_attrs "
                                "WHERE canonical_key IN (SELECT value FROM json_each(?))", (json.dumps(list(by_key)),))
            for ck, ref, raw in rows:
                f = by_key.get(ck)
                if not f or ref not in f["refs"]:
                    continue
                try:
                    attrs = json.loads(raw or "{}")
                    if attrs.get("dup_of") or float(attrs.get("clean_score", 1.0)) < 0.35:
                        continue
                    skin_ratio = float(attrs.get("skin_ratio") or 0.0)
                    proof = attrs.get("gallery_v1", {})
                    labels = proof.get("labels", [])
                    subjects = proof.get("subjects", [])
                    values = list(labels) if isinstance(labels, list) else []
                    if isinstance(subjects, list):
                        for subject in subjects:
                            if isinstance(subject, list):
                                values.extend(subject)
                    found = {t for t in values if isinstance(t, str) and t in TERMS and
                             TERMS[t].group in _WARDROBE_GROUPS and (TERMS[t].person or TERMS[t].group in ("scene", "angle")) and
                             (TERMS[t].group != "outfit" or float(attrs.get("clean_score", 1.0)) >= 0.45) and
                             t not in ACTIVE_ONLY and t not in FIXED and t not in LAYOUT and
                             (TERMS[t].group != "outfit" or (t not in _MALE_PRONE_GALLERY_OUTFITS and
                              (t in _RELAXED_GALLERY_OUTFITS or skin_ratio <= 0.38)))}
                except (ValueError, TypeError, AttributeError):
                    continue
                if found and checks.valid(still_proof(ref, attrs)):
                    observations.append((f, ref, found))
        # Reuse the gallery's owner, album, proof and current-file checks for
        # supplemental classifications; raw gallery_links alone are not proof.
        if films:
            with self.db.user_db() as conn:
                has_overlay = conn.execute(
                    "SELECT 1 FROM gallery_links WHERE owner=? AND work IN "
                    "(SELECT value FROM json_each(?)) LIMIT 1", (user_id, json.dumps(list(by_key))),
                ).fetchone()
            if has_overlay:
                from types import SimpleNamespace
                from server.ai.gallery import library
                ctx = SimpleNamespace(db=self.db, settings=SimpleNamespace(assets_dir=self.assets_dir), vision=self)
                gallery_scope = (user_id, None if scope is None else frozenset(scope),
                                 frozenset(self.hidden_gallery_items(user_id)))
                photos = library._load(ctx, gallery_scope)
                for picture in photos.values():
                    f = by_key.get(picture.key)
                    if (not picture.supplement or not f or picture.iid != f["id"]
                            or picture.original not in f["refs"] or picture.quality < .35
                            or picture.stale_vector or not library.confirm(ctx, photos, picture)):
                        continue
                    terms = set(picture.derived.labels) | (set().union(*picture.derived.subjects) if picture.derived.subjects else set())
                    found = {t for t in terms if t in TERMS and TERMS[t].group in ("look", "state", "scene", "angle")
                             and t not in ACTIVE_ONLY and t not in FIXED and t not in LAYOUT}
                    if found:
                        checks.locate(picture.original)
                        observations.append((f, picture.original, found))
        return observations

    def _wardrobe_catalog_cues(self, films):
        """Film-level hints for wardrobe only; never persist them as image proof."""
        _, cloud_roots = get_cloud_mount_scope(self.db)
        with self.db.user_db() as conn:
            for f in films:
                try:
                    tags = json.loads(f["tags_json"] or "[]")
                    tags = {t.strip() for t in tags if isinstance(t, str) and t.strip()} if isinstance(tags, list) else set()
                    terms = {term for term, cues in _WARDROBE_DIM_CUES.items() if tags & cues}
                    if not terms:
                        continue
                    refs = json.loads(f["extrafanart_json"] or "[]")
                    refs = _usable_stills(refs if isinstance(refs, list) else [], cloud_roots)
                except (ValueError, TypeError):
                    continue
                raw = ""
                for candidate in refs:
                    row = conn.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key=? AND still_ref=?",
                                       (f["canonical_key"], candidate)).fetchone()
                    if row:
                        try:
                            attrs = json.loads(row[0] or "{}")
                            if attrs.get("dup_of") or float(attrs.get("clean_score", 1.0)) < .45:
                                continue
                        except (ValueError, TypeError, AttributeError):
                            continue
                    raw = candidate
                    break
                is_poster = not raw
                if is_poster:
                    raw = next(iter(_usable_stills([f["poster_path"]], cloud_roots)), "")
                if raw:
                    yield f, raw, terms, is_poster

    def _wardrobe_dimensions(self, actor_id, name, outfits, scope, user_id, ref, checks):
        from server.ai.gallery.terms import TERMS
        films = [f for f in self._wardrobe_solo_films(scope, user_id) if f["actor_id"] == actor_id]
        observed = {}
        observed_alternatives = {}
        for f, raw, terms in self._wardrobe_observations(films, user_id=user_id, scope=scope, checks=checks):
            for term in terms:
                by_film = observed.setdefault(term, {})
                observed_alternatives.setdefault((term, f["id"]), []).append((1.0, raw))
                by_film.setdefault(f["id"], {"still_key": _still_key(f["id"], raw), "metadata_id": f["id"],
                    "url": self._pub_url(raw), "portrait_url": self._wardrobe_url(raw, f["id"], ref),
                    "number": str(f["number"] or ""), "title": str(f["title"] or ""), "is_poster": False})
        for f, raw, terms, is_poster in self._wardrobe_catalog_cues(films):
            for term in terms:
                observed.setdefault(term, {}).setdefault(f["id"], {
                    "still_key": _still_key(f["id"], raw), "metadata_id": f["id"],
                    "url": self._pub_url(raw), "portrait_url": self._wardrobe_url(raw, f["id"], ref),
                    "number": str(f["number"] or ""), "title": str(f["title"] or ""), "is_poster": is_poster})
        dimensions = {"outfit": [{**o, "stills": [dict(s) for s in o["stills"]]} for o in outfits],
                      "look": [], "state": [], "scene": [], "angle": []}
        for term, works in observed.items():
            info = TERMS[term]
            entries = dimensions[info.group]
            match = next((o for o in entries if term in o.get("term_ids", [])), None) if info.group == "outfit" else None
            if match:
                known = {x["metadata_id"] for x in match["stills"]}
                match["stills"] = list(match["stills"]) + [v for k, v in works.items() if k not in known]
                match["count"] = match["film_count"] = len({x["metadata_id"] for x in match["stills"]})
                continue
            stills = list(works.values())
            profile = next((p for p in WARDROBE_PROFILES
                            if info.group == "outfit" and term in WARDROBE_GALLERY_TERMS[p["key"]]), None)
            entries.append({"key": profile["key"] if profile else term,
                            "name": profile["name"] if profile else info.name, "term_id": term,
                            "term_ids": list(WARDROBE_GALLERY_TERMS[profile["key"]]) if profile else [term],
                            "group": info.group, "count": len(stills), "film_count": len(stills),
                            "cover": stills[0]["portrait_url"], "stills": stills})
        for group in dimensions:
            alternatives = {}
            for entry in dimensions[group]:
                for term in entry.get("term_ids", []):
                    for still in entry["stills"]:
                        key = (entry["name"], still["metadata_id"])
                        alternatives.setdefault(key, []).extend(observed_alternatives.get((term, still["metadata_id"]), []))
            alternatives = {key: list(dict.fromkeys(values)) for key, values in alternatives.items()}
            self._prefer_wardrobe_stills(dimensions[group], alternatives, ref)
            dimensions[group] = _wardrobe_with_covers(dimensions[group])
            dimensions[group].sort(key=lambda o: (-o["film_count"], o["name"]))
            if group != "outfit":
                dimensions[group] = dimensions[group][:24]
        return dimensions

    def find_wardrobe_peers(self, actor_id: int, *, group="outfit", term_ids=(), name="", user_id=1,
                            allowed_library_keys=None, limit=16):
        from server.ai.gallery.terms import ACTIVE_ONLY, FIXED, TERMS
        from server.ai.gallery.curation import LAYOUT
        if group not in _WARDROBE_GROUPS:
            group = "outfit"
        profile = next((p for p in WARDROBE_PROFILES if name in (p["key"], p["name"])), None)
        if not term_ids and profile:
            term_ids = WARDROBE_GALLERY_TERMS.get(profile["key"], ())
        resolved = list(dict.fromkeys(t for t in term_ids if t in TERMS and TERMS[t].group == group
                                      and t not in ACTIVE_ONLY and t not in FIXED and t not in LAYOUT))
        films = [f for f in self._wardrobe_solo_films(allowed_library_keys, user_id) if f["actor_id"] != actor_id]
        hits = {}
        for f, raw, terms in self._wardrobe_observations(films, user_id=user_id, scope=allowed_library_keys):
            if set(resolved) & terms:
                entry = hits.setdefault(f["actor_id"], {"film": {}, "stills": set()})
                entry["film"].setdefault(f["id"], (f, raw))
                entry["stills"].add((f["id"], raw))
        if group in ("look", "state", "scene", "angle"):
            for f, raw, terms, is_poster in self._wardrobe_catalog_cues(films):
                if set(resolved) & terms:
                    entry = hits.setdefault(f["actor_id"], {"film": {}, "stills": set()})
                    entry["film"].setdefault(f["id"], (f, raw))
                    if not is_poster:
                        entry["stills"].add((f["id"], raw))
        if group == "outfit" and profile:
            for f in films:
                cues = _film_outfit_cues(str(f["title"] or ""), str(f["tags_json"] or "[]"),
                                          str(f["original_title"] or ""), str(f["series"] or ""), str(f["plot"] or ""))
                if cues.get(profile["name"], 0) >= 2.0:
                    entry = hits.setdefault(f["actor_id"], {"film": {}, "stills": set()})
                    entry["film"].setdefault(f["id"], (f, ""))
        peers = []
        for aid, data in hits.items():
            f, raw = next(iter(data["film"].values()))
            peers.append({"actor_id": aid, "name": f["actor_name"], "avatar": self._pub_url(f["avatar"]),
                          "film_count": len(data["film"]), "still_count": len(data["stills"]),
                          "cover": self._pub_url(raw or str(f["poster_path"] or "")),
                          "sample_item_id": f["id"], "sample_number": str(f["number"] or ""),
                          "sample_title": str(f["title"] or "")})
        peers.sort(key=lambda p: (-p["film_count"], p["name"]))
        return {"ok": True, "group": group, "name": name, "term_ids": resolved,
                "total_actors": len(peers), "actors": peers[:max(1, min(100, int(limit)))],
                "gallery_query": {"groups": [[t] for t in resolved[:4]]}}

    def actor_universe(self, actor_name: str, *, user_id: int = 1, allowed_library_keys: set[str] | None = None) -> dict[str, Any]:
        """Living Actor Universe: career span, co-stars graph, and Wardrobe Showcase (hides <2-item groups)."""
        with self.db.catalog_for_user(user_id) as cconn:
            arow = cconn.execute(
                "SELECT * FROM actors WHERE canonical_name = ? OR aliases_json LIKE ?",
                (actor_name, f'%"{actor_name}"%'),
            ).fetchone()
            canon = arow["canonical_name"] if arow else actor_name
            aliases = json.loads(arow["aliases_json"] or "[]") if arow else []
            films = cconn.execute(
                "SELECT id, canonical_key, number, title, actors_json, tags_json, release_date, poster_path, fanart_path, extrafanart_json "
                "FROM catalog_items WHERE actors_json LIKE ? AND (? OR EXISTS "
                "(SELECT 1 FROM catalog_sources cs WHERE cs.item_id=catalog_items.id AND cs.library_key IN (SELECT value FROM json_each(?)))) ORDER BY release_date DESC",
                (f'%"{canon}"%', allowed_library_keys is None, json.dumps(list(allowed_library_keys or []))),
            ).fetchall()

        if allowed_library_keys is not None and not films:
            raise FileNotFoundError("演员不存在")

        costars: dict[str, int] = {}
        years: list[int] = []
        film_cards = []
        for f in films:
            actors = json.loads(f["actors_json"] or "[]")
            tags = json.loads(f["tags_json"] or "[]")
            stills = json.loads(f["extrafanart_json"] or "[]")
            rel = str(f["release_date"] or "")
            if len(rel) >= 4 and rel[:4].isdigit():
                years.append(int(rel[:4]))
            for a in actors:
                if a != canon:
                    costars[a] = costars.get(a, 0) + 1
            film_cards.append({
                "id": int(f["id"]),
                "canonical_key": f["canonical_key"],
                "number": f["number"],
                "title": f["title"],
                "release_date": rel,
                "tags": tags[:6],
                "still_count": len(stills),
            })

        wardrobe = self.build_actor_wardrobe(int(arow["id"]), user_id=user_id, allowed_library_keys=allowed_library_keys)["outfits"] if arow else []
        wardrobe = [item for item in wardrobe if item["count"] >= 2]
        top_costars = [
            {"name": k, "shared_films": v}
            for k, v in sorted(costars.items(), key=lambda x: -x[1])[:8]
        ]
        return {
            "ok": True,
            "canonical_name": canon,
            "aliases": aliases,
            "film_count": len(film_cards),
            "career_span": {"from_year": min(years), "to_year": max(years)} if years else None,
            "costars": top_costars,
            "wardrobe": wardrobe,
            "films": film_cards,
        }

    @staticmethod
    def parse_image_size(blob: bytes) -> tuple[int, int] | None:
        """Inherited legacy core/image.py zero-decode header parser for PNG / JPEG / WebP (first 128KB)."""
        if not blob or len(blob) < 16:
            return None
        try:
            if blob[:8] == b"\x89PNG\r\n\x1a\n" and len(blob) >= 24:
                return int.from_bytes(blob[16:20], "big"), int.from_bytes(blob[20:24], "big")
            if blob[:2] == b"\xff\xd8":
                i = 2
                n = len(blob)
                while i + 9 < n:
                    if blob[i] != 0xFF:
                        i += 1
                        continue
                    while i < n and blob[i] == 0xFF:
                        i += 1
                    if i >= n:
                        break
                    marker = blob[i]
                    i += 1
                    if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        if i + 7 <= n:
                            return int.from_bytes(blob[i + 5 : i + 7], "big"), int.from_bytes(blob[i + 3 : i + 5], "big")
                        return None
                    if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                        continue
                    if i + 2 > n:
                        break
                    seg_len = int.from_bytes(blob[i : i + 2], "big")
                    if seg_len < 2:
                        break
                    i += seg_len
                return None
            if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP" and len(blob) >= 30:
                fmt = blob[12:16]
                if fmt == b"VP8X":
                    return (
                        1 + int.from_bytes(blob[24:27], "little"),
                        1 + int.from_bytes(blob[27:30], "little"),
                    )
                if fmt == b"VP8 ":
                    return (
                        int.from_bytes(blob[26:28], "little") & 0x3FFF,
                        int.from_bytes(blob[28:30], "little") & 0x3FFF,
                    )
                if fmt == b"VP8L":
                    bits = int.from_bytes(blob[21:25], "little")
                    return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        except Exception:
            return None
        return None

    def probe_image_dims(self, ref: str, *, allow_remote: bool = True) -> tuple[int, int] | None:
        """Cache header measurements separately from searchable image attributes."""
        if not ref:
            return None
        remote = ref.lower().startswith(("http://", "https://"))
        prefix = "avera-probe-v1:" + hashlib.sha256(ref.encode()).hexdigest() + ":"
        cache_key = prefix + "remote"
        path = None
        stamp = None

        def identity(info):
            # Windows path stat and fstat may disagree on the meaning of ctime.
            changed = info.st_ctime_ns if os.name == "posix" else getattr(info, "st_birthtime_ns", 0)
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, changed

        def cached(db, name):
            row = db.execute("SELECT w,h FROM img_dims WHERE url=?", (name,)).fetchone()
            if row and all(type(n) is int and n > 0 for n in row):
                return row[0], row[1]

        if not remote:
            _, cloud_roots = get_cloud_mount_scope(self.db)
            if not is_path_on_cloud_mount(ref, cloud_roots):
                import stat
                path = Path(ref)
                try:
                    meta = path.stat()
                except OSError:
                    return None
                if not stat.S_ISREG(meta.st_mode):
                    return None
                stamp = identity(meta)
                # A restored mtime cannot hide a POSIX content change. Where a
                # change time isn't available, read the short header each time.
                cache_key = (prefix + hashlib.sha256(repr(stamp).encode()).hexdigest()
                             if os.name == "posix" and stamp[-1] > 0 else None)

        if cache_key or path is None:
            with self.db.user_db() as db:
                if dims := cached(db, cache_key):
                    return dims
                if path is None:
                    # Historical remote/cloud measurements are keyed by the full
                    # reference, including any version. They never validate a local replacement.
                    old = db.execute("SELECT attrs_json FROM still_attrs WHERE canonical_key='_dims' "
                                     "AND still_ref=?", (ref,)).fetchone()
                    if not old:
                        old = db.execute("SELECT attrs_json FROM still_attrs WHERE still_ref=? LIMIT 1",
                                         (ref,)).fetchone()
                    if old:
                        try:
                            data = json.loads(old[0])
                            width, height = int(data["w"]), int(data["h"])
                            if width > 0 and height > 0:
                                return width, height
                        except (ValueError, TypeError, KeyError, OverflowError):
                            pass
                    if dims := cached(db, ref):
                        return dims

        blob = None
        if path is not None:
            try:
                with path.open("rb") as fh:
                    if identity(os.fstat(fh.fileno())) != stamp:
                        return None
                    blob = fh.read(131072)
                    if identity(os.fstat(fh.fileno())) != stamp or identity(path.stat()) != stamp:
                        return None
            except OSError:
                return None
        elif remote and allow_remote:
            try:
                status, _, data = public_fetch(
                    self.proxy_router, ref, timeout=6.0, headers={"Range": "bytes=0-131071"},
                    transport=self._transport,
                )
                if status in (200, 206):
                    blob = data[:131072]
            except Exception:
                pass
        dims = self.parse_image_size(blob) if blob else None
        if not dims or min(dims) <= 0:
            return None
        if cache_key:
            with self.db.user_db() as db:
                # Replace only our own prior generation. Preserve legacy rows.
                db.execute("DELETE FROM img_dims WHERE url GLOB ?", (prefix + "*",))
                stored = db.execute("INSERT INTO img_dims(url,w,h,updated_at) VALUES(?,?,?,?)",
                                    (cache_key, *dims, utc_now_iso()))
                if stored.lastrowid % 256 == 0:
                    db.execute("DELETE FROM img_dims WHERE rowid IN (SELECT rowid FROM img_dims "
                               "WHERE url GLOB 'avera-probe-v1:*' ORDER BY rowid DESC LIMIT -1 OFFSET 65536)")
        return dims

    def build_contrast_blindbox(
        self,
        *,
        limit: int = 12,
        actor: str = "",
        probe_remote: bool = False,
        refresh: bool = False,
        allowed_library_keys: set[str] | None = None,
        user_id: int = 1,
        ctx: Any = None,
    ) -> dict[str, Any]:
        """Screen artwork before applying the original ratio and distinct-image tests."""
        import random

        from server.media.scene_art import actor_motion, inspect_file, still_art, still_refs, still_route, valid_ref

        if allowed_library_keys is not None and not allowed_library_keys:
            return {"ok": True, "items": [], "total": 0}
        where = ["ci.extrafanart_json != '[]'"]
        args: list[Any] = []
        if actor:
            where.append(
                "(instr(ci.actors_json, ?) > 0 OR ci.id IN "
                "(SELECT ia.item_id FROM item_actors ia JOIN actors a ON a.id=ia.actor_id WHERE a.canonical_name=?))"
            )
            args.extend([json.dumps(actor, ensure_ascii=False), actor])
        if allowed_library_keys is not None:
            keys = sorted(allowed_library_keys)
            slots = ",".join("?" for _ in keys)
            where.append(f"ci.id IN (SELECT item_id FROM catalog_sources WHERE library_key IN ({slots}))")
            args.extend(keys)
        order = "ci.release_date DESC, ci.updated_at DESC" if actor else "ci.updated_at DESC"
        with self.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT id, canonical_key, number, title, actors_json, poster_path, fanart_path, extrafanart_json "
                "FROM catalog_items ci WHERE " + " AND ".join(where) + " ORDER BY " + order,
                args,
            ).fetchall()
            actor_rows = cconn.execute("SELECT id, canonical_name, avatar_path FROM actors").fetchall()
            avatar_map = {
                str(a["canonical_name"]): str(a["avatar_path"])
                for a in actor_rows if str(a["avatar_path"] or "")
            }
            actor_id_map = {
                str(a["canonical_name"]): int(a["id"])
                for a in actor_rows if str(a["canonical_name"] or "")
            }

        if refresh and len(rows) > 1:
            random.shuffle(rows)

        with self.db.user_db() as uconn:
            photo_map: dict[str, list[str]] = {}
            for r in uconn.execute("SELECT actor_key, file_path FROM actor_photos ORDER BY id DESC").fetchall():
                if r["file_path"]:
                    photo_map.setdefault(str(r["actor_key"]), []).append(str(r["file_path"]))
            for r in uconn.execute(
                "SELECT actor_key, url FROM actor_gallery WHERE user_id=? ORDER BY id DESC", (user_id,)
            ).fetchall():
                if r["url"]:
                    photo_map.setdefault(str(r["actor_key"]), []).append(str(r["url"]))

        _, roots = get_cloud_mount_scope(self.db)
        photo_pools: dict[str, list[tuple[str, tuple[int, int] | None]]] = {}
        photo_cursor: dict[str, int] = {}

        def _actor_photo_pool(actor_name: str) -> list[tuple[str, tuple[int, int] | None]]:
            if not actor_name:
                return []
            if actor_name in photo_pools:
                return photo_pools[actor_name]
            aid = actor_id_map.get(actor_name, 0)
            raw_entries: list[tuple[str, Path | None]] = []
            seen_raw: set[str] = set()
            if self.actor_photos:
                try:
                    for raw_u, _src, _kind, local_p in self.actor_photos(aid, actor_name, user_id):
                        u_str = str(raw_u or "").strip()
                        if u_str and u_str not in seen_raw:
                            seen_raw.add(u_str)
                            raw_entries.append((u_str, local_p))
                except Exception:
                    pass
            for lookup_key in (actor_name, str(aid) if aid else ""):
                if not lookup_key:
                    continue
                for u_str in photo_map.get(lookup_key, []):
                    u_clean = str(u_str or "").strip()
                    if u_clean and u_clean not in seen_raw:
                        seen_raw.add(u_clean)
                        raw_entries.append((u_clean, None))
            pool: list[tuple[str, tuple[int, int] | None]] = []
            seen_out: set[str] = set()
            for raw_u, local_p in raw_entries[:64]:
                if not valid_ref(raw_u):
                    continue
                low = raw_u.lower()
                if low.startswith(("http://", "https://")):
                    if raw_u not in seen_out:
                        seen_out.add(raw_u)
                        pool.append((raw_u, None))
                    continue
                try:
                    p = local_p if local_p is not None else self.local_image_path(raw_u)
                except (PermissionError, ValueError, OSError):
                    continue
                dims = inspect_file(p)
                if not dims:
                    continue
                served = raw_u if raw_u.startswith("/api/user/photo/") else (
                    self.portrait_url(raw_u, mode="raw") if ctx else raw_u
                )
                if served not in seen_out:
                    seen_out.add(served)
                    pool.append((served, dims))
            if refresh and len(pool) > 1:
                random.shuffle(pool)
            photo_pools[actor_name] = pool
            return pool

        pairs: list[dict[str, Any]] = []
        for r in rows:
            if len(pairs) >= limit:
                break
            stills = still_refs(r["extrafanart_json"])
            if not stills:
                continue
            try:
                actors = json.loads(r["actors_json"] or "[]")
            except (TypeError, ValueError):
                actors = []
            primary = actors[0] if isinstance(actors, list) and actors else ""
            actor_primary = actor or (primary if isinstance(primary, str) else "")
            iid = int(r["id"])

            back_cands = list(reversed(stills))
            if refresh and len(back_cands) > 1:
                random.shuffle(back_cands)
            # Keep the original 3 x 4 ranking window, but don't spend it on
            # missing files, blank "printing" cards or offline cloud mounts.
            art: dict[str, tuple[tuple[int, int] | None, str] | None] = {}

            def candidates(entries, size):
                selected = []
                for kind, url in entries:
                    if not valid_ref(url):
                        continue
                    if url not in art:
                        art[url] = still_art(ctx, url, roots)
                    if art[url] is not None:
                        selected.append((kind, url))
                        if len(selected) == size:
                            break
                return selected

            backs = candidates((("", url) for url in back_cands[:48]), 4)
            if not backs:
                continue

            # Front of ContrastFlipCard MUST prioritize the actor's real gravure/SNS photos (写真)
            # rather than movie posters/covers, rotating distinct photos across cards.
            # Portrait photo (front) + landscape still (back) is the intended contrast design
            # (ContrastFlipCard renders front with `ratio` and back with `back_ratio` independently).
            actor_pool = _actor_photo_pool(actor_primary)
            best_pair: tuple[float, str, str, str, tuple[int, int] | None, tuple[int, int] | None, float] | None = None
            if actor_pool:
                cur_i = photo_cursor.get(actor_primary, 0)
                f_url, f_dims = actor_pool[cur_i % len(actor_pool)]
                photo_cursor[actor_primary] = cur_i + 1
                f_ar = (f_dims[0] / float(f_dims[1])) if f_dims else None
                for _, b_url in backs:
                    if b_url == f_url:
                        continue
                    b_dims = art[b_url][0] if ctx else self.probe_image_dims(b_url, allow_remote=probe_remote)
                    b_ar = (b_dims[0] / float(b_dims[1])) if b_dims else None
                    # Prefer a back still with verified pixel dims; never reject portrait-front vs landscape-back.
                    score = 0.0 if b_dims else 0.5
                    ar_use = round(f_ar or b_ar or 0.74, 3)
                    if best_pair is None or score < best_pair[0]:
                        best_pair = (score, "sfw_photo", f_url, b_url, f_dims, b_dims, ar_use)
            else:
                front_cands: list[tuple[str, str]] = []
                if r["poster_path"]:
                    front_cands.append(("sfw_poster", str(r["poster_path"])))
                if r["fanart_path"]:
                    front_cands.append(("sfw_fanart", str(r["fanart_path"])))
                if avatar_map.get(actor_primary):
                    front_cands.append(("sfw_avatar", avatar_map[actor_primary]))
                fronts = candidates(front_cands[:24], 3)
                if len(fronts) < 3:
                    fronts.extend(candidates((("sfw_ambient", url) for url in stills[:48]), 1))
                if not fronts:
                    continue
                for f_kind, f_url in fronts:
                    f_dims = art[f_url][0] if ctx else self.probe_image_dims(f_url, allow_remote=probe_remote)
                    f_ar = (f_dims[0] / float(f_dims[1])) if f_dims else None
                    for _, b_url in backs:
                        # Strictly FORBID single-image self-pairing!
                        if b_url == f_url:
                            continue
                        b_dims = art[b_url][0] if ctx else self.probe_image_dims(b_url, allow_remote=probe_remote)
                        b_ar = (b_dims[0] / float(b_dims[1])) if b_dims else None
                        if f_ar is not None and b_ar is not None:
                            diff = abs(f_ar - b_ar)
                            # Reject mismatched portrait vs landscape pairings (e.g. 0.67 vs 1.78)
                            if diff > 0.55:
                                continue
                            ar_use = round((f_ar + b_ar) / 2.0, 3)
                        else:
                            diff = 0.25
                            ar_use = round(f_ar or b_ar or 1.5, 3)
                        if best_pair is None or diff < best_pair[0]:
                            best_pair = (diff, f_kind, f_url, b_url, f_dims, b_dims, ar_use)

            if best_pair is None:
                continue
            _diff, f_kind, front_url, back_url, f_dims, b_dims, ar_use = best_pair
            if ctx:
                # Never hand a client raw CDN or disk references. The image
                # handler checks remote pixels too, including unnamed placeholders.
                if front_url in stills:
                    front_url = still_route(iid, front_url, art[front_url][1])
                back_url = still_route(iid, back_url, art[back_url][1])
            pub_front = front_url if ("sig=" in front_url and front_url.startswith("/api/")) else self._pub_url(front_url)
            pairs.append({
                "id": iid,
                "canonical_key": r["canonical_key"],
                "number": r["number"],
                "title": r["title"],
                "actor": actor_primary,
                "aspect_ratio": ar_use,
                "front": {"kind": f_kind, "url": pub_front, "dims": list(f_dims) if f_dims else None},
                "back": {"kind": "nsfw_still", "url": self._pub_url(back_url), "dims": list(b_dims) if b_dims else None},
            })
        return {"ok": True, "items": pairs, "total": len(pairs)}

    # ------------------------------------------------------------------
    # P0-9: Vision Status, Async Local Backfill & Similar-Still Search
    # ------------------------------------------------------------------

    def get_vision_engine_settings(self) -> dict[str, Any]:
        default = {"enabled": True, "idle_warmup": True, "onboard_dismissed": False}
        try:
            with self.db.user_db() as uconn:
                row = uconn.execute("SELECT value_json FROM app_settings WHERE key = 'vision_engine_settings'").fetchone()
                if row and row["value_json"]:
                    parsed = json.loads(row["value_json"])
                    if isinstance(parsed, dict):
                        return {
                            "enabled": bool(parsed.get("enabled", True)),
                            "idle_warmup": bool(parsed.get("idle_warmup", True)),
                            "onboard_dismissed": bool(parsed.get("onboard_dismissed", False)),
                        }
        except Exception:
            pass
        return default

    def set_vision_engine_settings(
        self, *, enabled: bool | None = None, idle_warmup: bool | None = None,
        onboard_dismissed: bool | None = None,
    ) -> dict[str, Any]:
        cur = self.get_vision_engine_settings()
        if enabled is not None:
            cur["enabled"] = bool(enabled)
        if idle_warmup is not None:
            cur["idle_warmup"] = bool(idle_warmup)
        if onboard_dismissed is not None:
            cur["onboard_dismissed"] = bool(onboard_dismissed)
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO app_settings(key, value_json, updated_at) VALUES('vision_engine_settings', ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso()),
            )
        if idle_warmup is False:
            with self._vision_start_lock:
                if (getattr(self, "_vision_bf_running", False)
                        and self._vision_bf_state.get("automatic")):
                    self._vision_bf_stop.set()
            self._auto_backfill_kicked = False
        if enabled is False:
            self.local_encoder.store.stop()
            self.local_encoder.unload()
        return {"ok": True, **cur, **self.vision_status()}

    def install_visual_model(self) -> dict[str, Any]:
        hw = siglip.detect_hardware()
        if not hw["tiers"]:
            return {**self.vision_status(), "ok": False, "error": hw["reason"]}
        self.local_encoder.store.start_download(self.local_encoder.unload)
        self.set_vision_engine_settings(enabled=True, onboard_dismissed=False)
        status = self.vision_status()
        if status["download"]["error"] and not status["files_ready"]:
            status.update(ok=False, error=status["download"]["error"])
        return status

    def uninstall_visual_model(self) -> dict[str, Any]:
        self.local_encoder.unload()
        try:
            freed = self.local_encoder.store.uninstall()
        except (OSError, ValueError):
            return {**self.vision_status(), "ok": False, "error": "只能移除由 AVera 安装并校验过的视觉模型。请先暂停分析或下载。"}
        return {**self.set_vision_engine_settings(enabled=False), "freed_mb": round(freed / 1048576, 1), "cleared": 0}

    def close(self) -> None:
        ev = getattr(self, "_vision_bf_stop", None)
        if ev is not None:
            ev.set()
        self.local_encoder.store.stop()
        self.local_encoder.unload()

    def vision_reader_status(self, allowed_library_keys: set[str] | None) -> dict[str, Any]:
        """Only count current, usable references for the reader's progress bar."""
        status = self.vision_status()
        restricted = allowed_library_keys is not None
        scope = tuple(sorted(allowed_library_keys)) if restricted else None
        versions = self.db.version("catalog_items", "catalog_sources", "still_attrs", "still_embeddings")
        # During a batch the progress counter stays live, the heavier coverage
        # measurement refreshes at most twice per minute and once at completion.
        version = ("busy", *versions[:2]) if status["backfilling"] else versions
        current = self._coverage.get_or_create((scope,), lambda: still_index.coverage(
            self.db, allowed_library_keys), version=version)
        status.update(current)
        if restricted:
            status.update(sem_stills=current["linked_sem_stills"], indexed_embeddings=current["linked_vectors"],
                          indexed_attrs=current["linked_attrs"], total_stills=current["indexed_stills"],
                          output_mb=round(current["linked_bytes"] / 1048576, 1),
                          backfilling=False, backfill={"running": False, "current_number": "", "total": 0, "done": 0})
        return status

    def _vision_engine_inputs(self):
        ml_cfg = self.get_ml_config(include_secret=False)
        cfg = self.get_vision_engine_settings()
        local = self.local_encoder.status(cfg["enabled"])
        needed = bool(not cfg["onboard_dismissed"] and cfg["enabled"] and not ml_cfg["enabled"]
                      and not local["files_ready"] and local["hardware"]["tiers"]
                      and not local["download"]["downloading"])
        return ml_cfg, cfg, local, needed

    def vision_onboarding_hint(self) -> dict[str, Any]:
        """Search and gallery need only the prompt, without catalogue or index counts."""
        _, _, local, needed = self._vision_engine_inputs()
        return {
            "need_onboarding": needed,
            "free_mb": local["free_mb"],
            "hardware": {"best_tier_label": local["hardware"]["best_tier_label"]},
        }

    def vision_status(self) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            emb_cnt, sem_cnt, size = uconn.execute(
                "SELECT count(*), count(*) FILTER(WHERE model NOT IN "
                "('local-hsv64-v1','avera-lite-v1','legacy_vec') AND length(vector_blob)>0), "
                "coalesce(sum(length(vector_blob)),0) FROM still_embeddings"
            ).fetchone()
            counted = ("canonical_key!='_dims' AND (NOT json_valid(attrs_json) OR "
                       "json_extract(attrs_json,'$.fetch_failed_at') IS NULL OR "
                       "json_remove(attrs_json,'$.fetch_failed_at','$.fetch_fail_count') != '{}')")
            attr_cnt = int(uconn.execute("SELECT COUNT(*) FROM still_attrs WHERE " + counted).fetchone()[0])
            indexed_movies = int(
                uconn.execute("SELECT COUNT(DISTINCT canonical_key) FROM still_attrs WHERE " + counted).fetchone()[0]
            )
        with self.db.catalog_db() as cconn:
            with_stills = int(
                cconn.execute("SELECT COUNT(*) FROM catalog_items WHERE extrafanart_json != '[]' AND extrafanart_json != ''").fetchone()[0]
            )
        ml_cfg, cfg, local, needed = self._vision_engine_inputs()
        bf = getattr(self, "_vision_bf_state", None) or {
            "running": False, "total": 0, "done": 0, "indexed": 0, "skipped_cloud": 0, "errors": 0, "current_number": "",
        }
        return {
            "ok": True,
            "enabled": bool(cfg.get("enabled", True)),
            "idle_warmup": bool(cfg.get("idle_warmup", True)),
            "idle_stats": idle_stats(self.db),
            **local,
            "local_ready": local["ready"], "external_configured": bool(ml_cfg.get("enabled")),
            "onboard_dismissed": cfg["onboard_dismissed"],
            "need_onboarding": needed,
            "output_mb": round(size/1048576, 1), "sem_stills": sem_cnt, "total_stills": max(attr_cnt, emb_cnt),
            "backfilling": bool(bf.get("running")),
            "ml_enabled": bool(ml_cfg.get("ml_base_url")),
            "ml_model": ml_cfg.get("model", ""),
            "indexed_embeddings": emb_cnt,
            "indexed_attrs": attr_cnt,
            "indexed_movies": indexed_movies,
            "indexed_stills": max(attr_cnt, emb_cnt),
            "catalog_items_with_stills": with_stills,
            "backfill": {**bf, "target": bf.get("total", 0)},
        }

    def warmup_status(self) -> dict[str, Any]:
        batch = getattr(self, "_vision_bf_state", {}) or {}
        return {
            "paused": not self.get_vision_engine_settings()["idle_warmup"],
            "running": bool(batch.get("running")), "automatic": bool(batch.get("automatic")),
            "done": int(batch.get("done", 0)), "total": int(batch.get("total", 0)),
        }

    @contextmanager
    def gallery_review_slot(self):
        # Reserve a batch without holding the start/stop gate during inference.
        granted = False
        if self._vision_start_lock.acquire(blocking=False):
            try:
                if not self._gallery_reviewing and not getattr(self, "_vision_bf_running", False):
                    self._gallery_reviewing = granted = True
            finally:
                self._vision_start_lock.release()
        try:
            yield granted
        finally:
            if granted:
                with self._vision_start_lock:
                    self._gallery_reviewing = False

    def start_vision_backfill(self, *, limit: int = 50, stop: bool = False,
                              automatic: bool = False) -> dict[str, Any]:
        import threading

        if stop:
            ev = getattr(self, "_vision_bf_stop", None)
            if ev is not None:
                ev.set()
            return {"ok": True, "stop_requested": True, **self.vision_status()}
        with self._vision_start_lock:
            if self._gallery_reviewing:
                if automatic:
                    self._auto_backfill_kicked = False
                return {"ok": False, "scheduled": 0, "already_running": True,
                        "reason": "画廊正在核对剧照，请稍后再试。"}
            if getattr(self, "_vision_bf_running", False):
                return {"ok": True, "already_running": True, **self.vision_status()}
            if automatic and not self.get_vision_engine_settings()["idle_warmup"]:
                return {"ok": True, "scheduled": 0, "paused": True}
            return self._start_vision_batch(limit, automatic=automatic)

    def _indexed_stills(self, preferred: str, keys: list[str] | None = None, *, include_cooldown: bool = True) -> set[tuple[str, str]]:
        """A partial result or an index from the previous engine still needs work."""
        done: set[tuple[str, str]] = set()
        if keys == []:
            return done
        match = " AND a.canonical_key IN (" + ",".join("?" for _ in keys) + ")" if keys else ""
        with self.db.user_db() as uconn:
            for ck, ref, complete, model, cooldown in uconn.execute(
                "SELECT a.canonical_key,a.still_ref, CASE WHEN json_valid(a.attrs_json) THEN "
                "CASE WHEN json_extract(a.attrs_json, '$.clean_score')<=0.1 OR "
                "length(json_extract(a.attrs_json, '$.dup_of'))>0 THEN 2 "
                "WHEN json_extract(a.attrs_json, '$.crop_ver')=2 "
                "OR (json_extract(a.attrs_json, '$.gallery_v1.method')='verified_still' "
                "AND length(json_extract(a.attrs_json, '$.gallery_v1.sha256'))=64) THEN 1 ELSE 0 END ELSE 0 END, "
                "e.model, CASE WHEN json_valid(a.attrs_json) THEN "
                "julianday(json_extract(a.attrs_json,'$.fetch_failed_at')) > "
                "julianday('now') - CASE WHEN coalesce(json_extract(a.attrs_json,'$.fetch_fail_count'),0)>=2 "
                "THEN 30 ELSE 7 END ELSE 0 END FROM still_attrs a LEFT JOIN still_embeddings e USING(canonical_key,still_ref) "
                "WHERE a.canonical_key!='_dims'" + match, keys or (),
            ):
                if (include_cooldown and cooldown) or complete == 2 or (complete and (not preferred or still_index.family(model) == preferred)):
                    done.add((ck, ref))
        return done

    def _vision_candidates(
        self, preferred: str, limit: int, subset: dict[str, int] | None = None, *, allow_remote: bool = True,
    ) -> tuple[dict[str, tuple[str, list[str]]], dict[str, int], int]:
        """Keep an ordinary queue and only IDs for the rest of the original batch scope."""
        from server.domains.queue_scope import auto_queue_eligible_keys
        from server.media.scene_art import still_refs

        _, cloud_roots = get_cloud_mount_scope(self.db)
        selected: dict[str, tuple[str, list[str]]] = {}
        reserve: dict[str, int] = {}
        if subset == {}:
            return selected, reserve, 0
        eligible_keys = auto_queue_eligible_keys(self.db) if subset is None else None
        done = self._indexed_stills(preferred, list(subset) if subset else None)
        done_items = {ck for ck, _ in self._indexed_stills(preferred, list(subset) if subset else None,
                                                           include_cooldown=False)}
        buckets: list[list[tuple[str, int, str, list[str]]]] = [[], [], []]
        skipped_cloud = 0
        by_id = " AND id IN (" + ",".join("?" for _ in subset) + ")" if subset else ""
        with self.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT id, canonical_key, number, extrafanart_json FROM catalog_items "
                "WHERE extrafanart_json != '[]' AND extrafanart_json != ''" + by_id + " ORDER BY id DESC",
                tuple(subset.values()) if subset else (),
            )
            for row in rows:
                ck = str(row["canonical_key"])
                if eligible_keys is not None and ck not in eligible_keys:
                    continue
                if subset is not None and subset.get(ck) != row["id"]:
                    continue
                refs = still_refs(row["extrafanart_json"])
                stills = _usable_stills(refs, cloud_roots)[:20]
                if refs and not stills:
                    skipped_cloud += 1
                pending = [ref for ref in stills if (ck, ref) not in done]
                local_pending = [ref for ref in pending if self._is_ref_locally_readable(ref)]
                if not allow_remote:
                    pending = local_pending
                if pending:
                    priority = 0 if local_pending and ck not in done_items else 1 if local_pending else 2
                    buckets[priority].append((ck, row["id"], str(row["number"] or ck), pending))
        for bucket in buckets:
            for ck, item_id, number, pending in bucket:
                if len(selected) < limit:
                    selected[ck] = (number, pending)
                else:
                    reserve[ck] = item_id
        return selected, reserve, skipped_cloud

    def idle_vision_batch(self, should_stop: Callable[[], bool]) -> tuple[int, int]:
        cfg = self.get_vision_engine_settings()
        if not cfg["idle_warmup"] or should_stop() or not self._vision_start_lock.acquire(blocking=False):
            return 0, 0
        try:
            if self._gallery_reviewing or getattr(self, "_vision_bf_running", False):
                return 0, 0
            if not self.get_ml_config()["enabled"] and not self.local_encoder.status(cfg["enabled"])["ready"]:
                return 0, 0
            # Reserve under the same lock as manual starts, then release it before inference.
            run, batch = self._prepare_vision_batch(25, automatic=True, should_stop=should_stop)
        finally:
            self._vision_start_lock.release()
        if run:
            run()
        return batch["indexed"], batch["errors"]

    def _start_vision_batch(self, limit: int, *, automatic: bool = False) -> dict[str, Any]:
        run, _ = self._prepare_vision_batch(limit, automatic=automatic)
        if not run:
            return {"ok": True, "nothing_to_do": True, "scheduled": 0, **self.vision_status()}
        try:
            threading.Thread(target=run, name="avera-vision-backfill", daemon=True).start()
        except Exception:
            self._vision_bf_state["running"] = self._vision_bf_running = False
            raise
        return {"ok": True, **self.vision_status()}

    def _prepare_vision_batch(self, limit: int, *, automatic: bool,
                              should_stop: Callable[[], bool] | None = None):
        self._vision_bf_stop = threading.Event()
        stop = self._vision_bf_stop

        def cancelled():
            return stop.is_set() or bool(should_stop and should_stop())

        batch: dict[str, Any] = {
            "running": True, "total": 0, "done": 0, "indexed": 0, "skipped_cloud": 0, "errors": 0, "current_number": "",
        }
        lim = max(1, min(500, int(limit or 50)))

        cfg = self.get_ml_config()
        preferred = still_index.external_name(cfg["model"]) if cfg["enabled"] else ""
        if not preferred and self.local_encoder.status(self.get_vision_engine_settings()["enabled"])["ready"]:
            preferred = siglip.MODEL
        targets, reserve, skipped_cloud = self._vision_candidates(preferred, lim, allow_remote=not automatic)
        batch["total"] = len(targets)
        batch["automatic"] = automatic
        batch["skipped_cloud"] = skipped_cloud

        # A second check often follows a just-completed automatic warmup.
        # No new job means no replacement for the last real progress report.
        if not targets and not skipped_cloud and not batch["errors"]:
            return None, batch
        self._vision_bf_state = batch
        self._vision_bf_running = True
        def _worker() -> None:
            try:
                remaining = targets.copy()
                promoted: dict[str, tuple[str, list[str]]] = {}
                while remaining and batch["done"] < batch["total"]:
                    self.yield_to_playback()
                    if cancelled():
                        break
                    ck = next(iter(remaining))
                    if batch["done"] % 5 != 4:
                        active, visible = self.browse_priority()
                        ordered = list(dict.fromkeys(active + visible))
                        # A page can change after the worker starts. Recheck just the
                        # newly visible records, never extending the batch's budget.
                        for offset in range(0, len(ordered), 48):
                            window = ordered[offset:offset + 48]
                            extra = {k: reserve[k] for k in window if k in reserve}
                            if extra:
                                try:
                                    possible, _, ignored = self._vision_candidates(preferred, len(extra), extra,
                                                                                   allow_remote=not automatic)
                                except sqlite3.Error:
                                    # The normal work must remain possible when a read is busy.
                                    break
                                batch["skipped_cloud"] += ignored
                                promoted.update(possible)
                                for key in extra:
                                    del reserve[key]
                            choice = next((k for k in window if k in remaining or k in promoted), None)
                            if choice:
                                ck = choice
                                break
                    num, stills = promoted.pop(ck) if ck in promoted else remaining.pop(ck)
                    if cancelled():
                        break
                    self._vision_bf_state["current_number"] = num
                    try:
                        for su in stills[:6]:
                            if cancelled():
                                break
                            self.probe_image_dims(su, allow_remote=not automatic and su.lower().startswith(("http://", "https://")))
                        if cancelled():
                            break
                        res = self.index_item_stills(ck, allow_remote=not automatic,
                                                     cancel=stop, pending=set(stills),
                                                     **({"should_stop": should_stop} if should_stop else {}))
                        if res.get("ok"):
                            self._vision_bf_state["indexed"] += int(res.get("indexed") or 0)
                    except Exception:
                        self._vision_bf_state["errors"] += 1
                    self._vision_bf_state["done"] += 1
            finally:
                batch["running"] = False
                batch["current_number"] = ""
                self._vision_bf_running = False

        return _worker, batch

    def find_similar_stills(
        self,
        *,
        still_url: str = "",
        metadata_id: int = 0,
        canonical_key: str = "",
        query_text: str = "",
        limit: int = 12,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        """Find visually/palette-similar stills across the full catalog using 64-dim HSV+spatial / ML embeddings (P0-9)."""
        lim = max(1, min(40, int(limit or 12)))
        empty = {"ok": True, "items": [], "total": 0}
        target_ck = (canonical_key or "").strip()
        raw = (still_url or "").strip()
        if not raw and not target_ck and not metadata_id:
            if query_text:
                return self.query_visual_channel(query_text, limit=lim, allowed_library_keys=allowed_library_keys)
            return empty
        # Decode AVera's own signed wrapper only to match an authorized catalog
        # ref. Never open a filesystem path or download a user-supplied URL.
        from server.media.image_proxy import b64url_decode
        from server.media.scene_art import still_refs
        from server.ingest.inventory import source_condition
        try:
            parts = urllib.parse.urlsplit(raw)
            if parts.path.endswith(("/api/user/img", "/api/user/vision/portrait", "/api/v1/media/proxy", "/api/v1/media/asset")):
                qs = urllib.parse.parse_qs(parts.query, max_num_fields=32)
                raw = (qs["src"][0] if "src" in qs else b64url_decode((qs.get("p") or qs["b"])[0])).strip()
                if not raw:
                    return empty
        except (ValueError, KeyError, IndexError, UnicodeError):
            return empty

        condition, args = source_condition(allowed_library_keys)
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT id, canonical_key, number, title, actors_json, tags_json, extrafanart_json FROM catalog_items ci "
                "WHERE extrafanart_json NOT IN ('[]','') AND EXISTS(SELECT 1 FROM catalog_sources cs "
                f"WHERE cs.item_id=ci.id AND cs.is_online=1 AND {condition}) ORDER BY updated_at DESC", args,
            ).fetchall()
        references = {row["canonical_key"]: set(still_refs(row["extrafanart_json"])) for row in rows}
        candidates = [row for row in rows if (not target_ck or row["canonical_key"] == target_ck)
                      and (not metadata_id or metadata_id == row["id"])
                      and (not raw or raw in references[row["canonical_key"]])]
        if len(candidates) != 1:
            return empty

        target_ck = candidates[0]["canonical_key"]
        target_tags = {t.lower() for t in _parse_json_list_str(candidates[0]["tags_json"])}
        model, target_vec = still_index.lookup(self.db, target_ck, references[target_ck], raw)
        if raw and not target_vec:
            return self._by_elements(candidates[0], raw, allowed_library_keys, lim)

        with self.db.user_db() as uconn:
            pal_map = {} if raw else dict(uconn.execute("SELECT canonical_key, dominant FROM media_palettes"))
            style_map = {}
            for ck, ref, blob in uconn.execute(
                "SELECT canonical_key, still_ref, attrs_json FROM still_attrs WHERE canonical_key IN "
                "(SELECT value FROM json_each(?)) AND json_valid(attrs_json) AND instr(attrs_json, 'style_tags')",
                (json.dumps(list(references)),),
            ):
                data = json.loads(blob)
                if actual := still_index.resolve(ref, data, references.get(ck)):
                    style_map[ck, actual] = data.get("style_tags") or [] if isinstance(data, dict) else []

        target_mood = classify_palette_mood(pal_map[target_ck]) if pal_map.get(target_ck) else ""
        scored: list[tuple[float, dict[str, Any]]] = []
        if target_vec and len(target_vec) >= 4:
            raw_matches = [(sim, ck, su) for sim, ck, su in still_index.similar(
                self.db, references, model, target_vec, cache=self.still_vectors,
            ) if ck != target_ck and su != raw]
            raw_matches.sort(key=lambda x: -x[0])
            top_matches = raw_matches[: lim * 3]
            ck_set = list({ck for _, ck, _ in top_matches})
            meta_by_ck: dict[str, dict[str, Any]] = {}
            if ck_set:
                with self.db.catalog_db() as cconn:
                    ph = ",".join("?" * len(ck_set))
                    for mr in cconn.execute(
                        f"SELECT id, canonical_key, number, title, actors_json FROM catalog_items WHERE canonical_key IN ({ph})",
                        tuple(ck_set),
                    ):
                        meta_by_ck[str(mr["canonical_key"])] = {
                            "id": int(mr["id"]),
                            "metadata_id": int(mr["id"]),
                            "number": str(mr["number"] or ""),
                            "title": str(mr["title"] or ""),
                            "actors": json.loads(mr["actors_json"] or "[]")[:3],
                        }
            seen_per_ck: dict[str, int] = {}
            for sim, ck, su in top_matches:
                if seen_per_ck.get(ck, 0) >= 2:
                    continue
                seen_per_ck[ck] = seen_per_ck.get(ck, 0) + 1
                m = meta_by_ck.get(ck) or {}
                scored.append((
                    sim,
                    {
                        "id": m.get("id", 0),
                        "metadata_id": m.get("metadata_id", 0),
                        "canonical_key": ck,
                        "number": m.get("number", ""),
                        "title": m.get("title", ""),
                        "actors": m.get("actors", []),
                        "style_tags": style_map.get((ck, su), []),
                        "url": self._pub_url(su),
                        "score": round(sim, 4),
                        "mode": "embedding",
                    },
                ))

        if raw and not scored:
            return self._by_elements(candidates[0], raw, allowed_library_keys, lim)
        if not scored and not raw:
            for r in rows[:2000]:
                ck = str(r["canonical_key"])
                if ck == target_ck:
                    continue
                stills = [str(u) for u in json.loads(r["extrafanart_json"] or "[]") if u]
                if not stills:
                    continue
                tags = {str(t).lower() for t in json.loads(r["tags_json"] or "[]")}
                overlap = len(tags & target_tags) if target_tags else 0
                mood_match = 1.0 if (target_mood and pal_map.get(ck) and classify_palette_mood(pal_map[ck]) == target_mood) else 0.0
                sc = overlap * 0.4 + mood_match * 0.5 + (0.1 if not target_tags and not target_mood else 0.0)
                if sc > 0:
                    scored.append((
                        sc,
                        {
                            "id": int(r["id"]),
                            "metadata_id": int(r["id"]),
                            "canonical_key": ck,
                            "number": str(r["number"]),
                            "title": str(r["title"]),
                            "actors": json.loads(r["actors_json"] or "[]")[:3],
                            "style_tags": style_map.get((ck, stills[0]), []),
                            "url": self._pub_url(stills[0]),
                            "score": round(sc, 3),
                            "mode": "palette_tag_fallback",
                        },
                    ))
        scored.sort(key=lambda x: -x[0])
        return {"ok": True, "items": [x[1] for x in scored[:lim]], "total": len(scored)}

    def _by_elements(self, origin, ref, allowed, limit):
        # The gallery button and the expanded lightbox use the same evidence.
        from server.domains.still_exploration import related

        result = related(self, self._pub_url, allowed, int(origin["id"]), ref=ref, include_vectors=False)
        seen = set()
        out = []
        for group in result["groups"]:
            for r in group["items"]:
                mid = r["item_id"]
                if mid not in seen:
                    out.append({**r, "id": mid, "metadata_id": mid, "mode": "still_elements"})
                    seen.add(mid)
        return {"ok": True, "items": out[:limit], "total": len(out)}

    def search_similar_stills(
        self,
        *,
        still_url: str = "",
        metadata_id: int = 0,
        canonical_key: str = "",
        query_text: str = "",
        limit: int = 24,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        return self.find_similar_stills(
            allowed_library_keys=allowed_library_keys,
            still_url=still_url,
            metadata_id=metadata_id,
            canonical_key=canonical_key,
            query_text=query_text,
            limit=limit,
        )
