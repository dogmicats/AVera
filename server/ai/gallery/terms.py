"""The gallery vocabulary describes *possible* observations, not classifier output.

An ID is stable across display-name changes. A word is never an observation.
Keep even rare concepts searchable without putting empty categories on the shelf.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

GROUPS = {"scene": "场景", "outfit": "穿搭", "look": "外观", "state": "状态",
          "action": "玩法", "angle": "视角"}
CLASSICS = ("office", "home", "bathroom", "car", "pov", "mirror-selfie",
            "uniform", "hosiery", "cosplay", "effects")


@dataclass(frozen=True, slots=True)
class Term:
    uid: str
    name: str
    group: str
    person: bool
    aliases: tuple[str, ...]
    discoverable: bool = True


TERMS: dict[str, Term] = {}
ALIASES: dict[str, str] = {}


def norm(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def add(group: str, words: str, *, person=False, visible=True):
    for token in words.split():
        key, name, *extra = token.split("/")
        words = [name, key.replace("-", " "), *[s.replace("_", " ") for s in extra]]
        if key in TERMS or any(norm(s) in ALIASES and ALIASES[norm(s)] != key for s in words):
            raise ValueError(f"duplicate gallery concept {key}")
        TERMS[key] = Term(key, name, group, person, tuple(words[1:]), visible)
        for alias in words:
            ALIASES[norm(alias)] = key


add("scene", """
home/居家/家中 bedroom/卧室/臥室/寝室 living-room/客厅/客廳 kitchen/厨房/廚房/台所 hall/玄关/玄關
balcony/阳台/陽台 study/书房/書房 stairs/楼梯/樓梯 sofa/沙发/沙發 window/窗边/窗邊 bedside/床边/床邊
bathroom/浴室/風呂 bathtub/浴缸 shower/淋浴间/淋浴間 spring/温泉/溫泉 sauna/桑拿/サウナ changing/更衣室
hotel/酒店/ホテル love-hotel/情趣酒店/ラブホテル ryokan/日式旅馆/旅館 lodging/民宿 washitsu/和室 tatami/榻榻米
office/办公室/辦公室/オフィス desk/办公桌/辦公桌 meeting/会议室/會議室 lobby/前台 warehouse/仓库/倉庫
clinic/诊室/診室 ward/病房 massage-room/按摩房 studio/摄影棚/攝影棚 gym/健身房 bar/酒吧
restaurant/餐厅/餐廳 convenience/便利店 fitting/试衣间/試衣間 karaoke/KTV stage/舞台
car/车内/車內/車内 elevator/电梯/電梯 parking/停车场/停車場 train/列车/列車 station/车站/車站
street/街头/街頭 park/公园/公園 sea/海边/海邊/海辺 pool/泳池 forest/树林/樹林 grass/草地 terrace/露台
basement/地下室 closed-room/密室 effects-set/特摄布景/特攝布景 fantasy/幻想场景/幻想場景
outdoors/户外/戶外 effects/特摄/特攝/特撮
""")

add("outfit", """
t-shirt/T恤/短袖T恤 shirt/衬衫/襯衫/シャツ white-shirt/白衬衫/白襯衫/白シャツ camisole/吊带/吊帶
knit/针织衫/針織衫 sweater/毛衣 dress/连衣裙/連衣裙 loose-shirt/宽松衬衫/寬鬆襯衫
miniskirt/短裙/迷你裙/ミニスカート pencil-skirt/包臀裙 pleated/百褶裙 shorts/短裤/短褲
jeans/牛仔裤/牛仔褲 tights/紧身裤/緊身褲 uniform/制服 ol/OL装/OL裝/职业装/職業裝/オフィスレディ
suit/西装/西裝 nurse/护士服/護士服/ナース服 cabin-crew/空乘制服/空姐制服 police/警服 maid/女仆装/女僕裝/メイド服
bunny/兔女郎 qipao/旗袍 kimono/和服/着物 yukata/浴衣 wedding/婚纱/婚紗 gown/礼服/禮服 cosplay/Cosplay/コスプレ
swimsuit/泳装/泳裝/水着 bikini/比基尼/ビキニ one-piece/连体泳衣/連體泳衣 yoga/瑜伽服 sports-top/运动背心/運動背心
leggings/健身裤/健身褲 pajamas/睡衣 nightdress/睡裙 bathrobe/浴袍 apron/围裙/圍裙 towel/浴巾
bra/文胸 lace-lingerie/蕾丝内衣/蕾絲內衣 lingerie/情趣内衣/情趣內衣 corset/束身衣 sheer/透视装/透視裝
hosiery/丝袜/絲襪/ストッキング black-stockings/黑丝/黑絲/黑丝袜/黑絲襪/黒スト/黒ストッキング
nude-stockings/肉丝/肉絲/肉色丝袜 white-stockings/白丝/白絲/白丝袜/白ストッキング fishnets/网袜/網襪
pantyhose/连裤袜/連褲襪 garter/吊带袜/吊帶襪 knee-high/过膝袜/過膝襪 socks/短袜/短襪
heels/高跟鞋/高跟/ハイヒール stiletto/细高跟/細高跟 boots/长靴/長靴 ankle-boots/短靴 barefoot/赤足/光脚/光腳/裸足
trainers/运动鞋/運動鞋 leather/皮革 latex/乳胶/乳膠 patent/漆皮 lace/蕾丝/蕾絲 gauze/薄纱/薄紗 satin/缎面/緞面
battlesuit/战斗服/戰鬥服 catsuit/紧身战衣/緊身戰衣 warrior/女战士造型/女戰士造型 armor/机甲/機甲
mask/面罩 long-gloves/长手套/長手套 glasses/眼镜/眼鏡/メガネ/めがね sunglasses/墨镜/墨鏡 collar/项圈/項圈
tie/领带/領帶 choker/颈带/頸帶 gloves/手套 earrings/耳饰/耳飾 red-heels/红色高跟鞋/紅色高跟鞋
blue-swimsuit/蓝色泳装/藍色泳裝
""", person=True)

add("look", """
long-hair/长发/長髮 short-hair/短发/短髮 medium-hair/中长发/中長髮 straight-hair/直发/直髮
curly-hair/卷发/捲髮 ponytail/马尾/馬尾/ポニーテール updo/盘发/盤髮 pigtails/双马尾/雙馬尾 bangs/刘海/瀏海
black-hair/黑发/黑髮 brown-hair/棕发/棕髮 blonde/金发/金髮 silver-hair/银发/銀髮 dyed-hair/彩发/彩髮
light-makeup/淡妆/淡妝 heavy-makeup/浓妆/濃妝 red-lips/红唇/紅唇 smokey/烟熏妆/煙燻妝
slim/纤细/纖細 tall/高挑 petite/娇小/嬌小 full/丰满/豐滿 curves/肉感 athletic/健美
bust/巨乳/大胸/爆乳/丰胸/豐胸 waist/纤腰/纖腰 long-legs/长腿/長腿 hips/美臀 abs/腹肌 tan/晒痕/曬痕
tattoo/纹身/紋身 piercing/穿孔 cultured/知性 gentle/温柔/溫柔 cool/冷艳/冷豔 sweet/甜美
mature/成熟/成熟感 bold/强势/強勢 confident/御姐/御姊 gyaru/辣妹/ギャル neighbor/邻家/鄰家
pure/清纯/清純 dignified/端庄/端莊 sexy/性感
""", person=True)

add("state", """
wet-hair/湿发/濕髮/濡れ髪 wet/湿身/濕身 sweat/汗湿/汗濕 oil/油光 clothed/着衣 half-off/半脱/半脫
partly-dressed/半裸 bare/全裸 messy/衣衫不整 unbuttoned/敞开/敞開 lifted/掀起 slipped/滑落 ripped/破损/破損
obscured/半遮 towel-cover/浴巾遮挡/浴巾遮擋 sheet-cover/被褥遮挡/被褥遮擋 see-through/透视/透視
bare-makeup/素颜感/素顏感 smudged/妆花/妝花 messy-hair/凌乱发型/凌亂髮型
""", person=True)

add("action", """
kiss/接吻/亲吻 deep-kiss/深吻 cuddle/贴身拥吻/拥抱/擁抱 caress/爱抚/愛撫 tease/挑逗 massage/按摩
alone/单人/單人 pair/双人/雙人 crowd/多人 threesome/3P group/群交 women/女女
self/自慰 hand/手交 oral/口交 chest/乳交 foot/足交 sixty-nine/69 missionary/正常位 riding/骑乘位/騎乘位
behind/后入/後入 lying/卧床缠绵/侧卧/側臥 standing/站立 seated/坐姿/坐在 toys/玩具 massager/按摩棒 blindfold/眼罩
handcuffs/手铐/手銬 rope/绳缚/繩縛 bound/束缚/束縛 shiatsu/油压/油壓 feet/恋足/戀足
role/角色扮演 maid-service/女仆侍奉/女僕侍奉 dominant/主导/主導 submissive/服从/服從 bdsm/BDSM
""")

add("angle", """
pov/第一视角/第一視角/主观视角 third/第三视角/第三視角 mirror/镜中/鏡中 selfie/自拍视角/自拍視角
close/近景 half-body/半身 full-body/全身 wide/远景/遠景 overhead/俯拍 upwards/仰拍 eye-level/平视/平視
side/侧面/側面 back/背面 top/顶视/頂視 expression/表情特写/表情特寫 detail/局部特写/局部特寫
leg-detail/腿部特写/腿部特寫 foot-detail/足部特写/足部特寫 chest-detail/胸部特写/胸部特寫 hip-detail/臀部特写/臀部特寫
landscape/横屏/橫屏 portrait/竖屏/豎屏 two-shot/双人同框/雙人同框 group-shot/多人同框
fixed/固定机位/固定機位 handheld/手持拍摄/手持拍攝 tracking/跟拍 long-take/长镜头/長鏡頭 mirror-selfie/镜前自拍/鏡前自拍
""")

# These are searchable, including within a saved personal selection. Never surface
# them from a generic shelf, co-occurrence or preference recommendation.
add("scene", """
backlight/逆光 rainy-night/雨夜 warm-light/暖光/暖灯 daylight/日光 dusk/黄昏/黃昏 haze/朦胧
film/胶片/膠片 neon/霓虹/霓虹灯 retro/复古/復古 cold-light/冷光/冷色调/冷色調 cinematic/电影感/電影感
red-light/红光/紅光 blue-light/蓝光/藍光 dim/昏暗 mono/黑白 contrast/强反差/強反差
""", visible=False)

# A direct collection, not a label, for pictures that do not yet have analysis.
UNTHEMED = "without-theme"
ALL_PICTURES = "all-stills"
add("angle", "all-stills/全部剧照/全部劇照 without-theme/未归类剧照/未歸類劇照", visible=False)

PARENTS = {
    "white-shirt": "shirt", "loose-shirt": "shirt", "long-gloves": "gloves",
    "black-stockings": "hosiery", "white-stockings": "hosiery", "nude-stockings": "hosiery",
    "pantyhose": "hosiery", "fishnets": "hosiery", "red-heels": "heels", "stiletto": "heels",
    "one-piece": "swimsuit", "bikini": "swimsuit", "blue-swimsuit": "swimsuit", "deep-kiss": "kiss",
}
SEQUENCE = frozenset({"fixed", "handheld", "tracking", "long-take"})
CONTEXT = frozenset({"role", "maid-service", "dominant", "submissive", "bdsm", "feet"})
ACTIVE_ONLY = frozenset(k for k, t in TERMS.items() if not t.discoverable)
_KEYWORDS = re.compile("|".join(re.escape(s) for s in sorted(ALIASES, key=len, reverse=True)))


FIXED = SEQUENCE | CONTEXT | frozenset({"portrait", "landscape", ALL_PICTURES, UNTHEMED})


def parse(text: str) -> tuple[tuple[str, ...], str]:
    """Exact aliases, longest first. Unexplained input must not broaden the result."""
    found = []
    value = norm(text)
    def take(match):
        name = match.group(0)
        if name.isascii() and ((match.start() and value[match.start()-1].isascii() and
                               value[match.start()-1].isalnum()) or
                              (match.end() < len(value) and value[match.end()].isascii() and
                               value[match.end()].isalnum())):
            return name
        found.append(ALIASES[name])
        return " "
    rest = _KEYWORDS.sub(take, value)
    rest = re.sub(r"[\s,、和与與+×，。的/&]+", "", rest)
    return tuple(dict.fromkeys(found)), rest
