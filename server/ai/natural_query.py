"""Structured language search, ported from the Amane self 3.0.1 vision extension.

Actor aliases and plot names come from a scoped AVera snapshot. An exclusion
or a removed condition must never re-enter retrieval through the raw prompt.
"""
from __future__ import annotations

import re
import time

from server.db.text_norm import norm_query as _norm_cjk

_VISUAL_MOOD_MAP: dict[str, tuple[str, list[str]]] = {
    "dark": ("暗调", ["暗调", "暗黑", "黑夜", "夜景", "昏暗", "阴影", "深色"]),
    "bright": ("明亮", ["明亮", "阳光", "通透", "纯白", "洁白"]),
    "warm": ("暖光", ["暖光", "暖色调", "暖色", "暖黄", "暖调", "黄昏", "日落", "复古"]),
    "cool": ("冷调", ["冷调", "冷色调", "冷色", "冷光", "清冷", "蓝调", "冷艳"]),
    "neon": ("霓虹", ["霓虹", "赛博", "夜店", "酒吧"]),
}


_NSFW_SYNONYM_GROUPS: list[tuple[str, list[str], list[str]]] = [
    # (展示概念名, 用户可能输入的中文高频词, 数据库 tags/plot_tags 扩展匹配词)
    ("黑丝", ["黑丝", "黑丝袜", "黑裤袜", "黑色连裤袜", "黑色丝袜"], ["黑丝袜", "黑丝", "连裤袜", "丝袜", "丝袜、过膝袜", "连裤袜破损"]),
    ("白丝", ["白丝", "白色连裤袜", "白袜", "白袜子", "白色丝袜"], ["白色连裤袜", "白袜子", "白丝", "过膝袜"]),
    ("丝袜美腿", ["丝袜", "网袜", "连裤袜", "过膝袜", "美腿", "腿控", "恋腿", "裤袜"], ["连裤袜", "丝袜", "黑丝袜", "网袜", "过膝袜", "丝袜、过膝袜", "恋腿癖", "美腿"]),
    ("学生制服", ["学生制服", "学生服", "校服", "水手服", "JK", "jk", "高中女生", "女高中生", "校园", "学园", "女子校生", "制服少女"], ["高中女生", "水手服", "学生服", "校服", "JK", "女高中生", "女子校生", "校园", "学园"]),
    ("情趣内衣", ["情趣内衣", "蕾丝内衣", "情趣", "内衣", "蕾丝", "透视装", "透视", "吊带袜"], ["内衣", "蕾丝", "情趣", "透视"]),
    ("女仆兔女郎", ["女仆", "女佣", "兔女郎", "侍奉", "仆人"], ["女佣", "女仆", "兔女郎", "角色扮演"]),
    ("汗湿油光", ["汗湿", "湿身", "油光", "推油", "精油", "按摩", "流汗", "出汗", "乳液"], ["流汗", "乳液", "按摩理疗", "按摩"]),
    ("束缚调教", ["束缚", "捆绑", "拘束", "调教", "紧缚", "监禁", "囚禁", "性奴", "SM", "sm", "凌辱"], ["拘束", "手部绑带", "监禁", "性奴", "囚禁调教", "凌辱", "调教"]),
    ("恶堕反差", ["恶堕", "反差", "堕落", "快乐堕落", "催眠", "洗脑", "战败", "摘面具", "面具"], ["恶堕", "快乐堕落", "摘下面具", "战队", "催眠"]),
    ("职场女上司", ["女上司", "女社长", "秘书", "职场", "办公室", "加班", "OL", "ol", "职业装", "西装"], ["OL", "女上司", "职场前辈", "上下级", "独处加班", "秘书"]),
    ("人妻出轨", ["绿帽", "NTR", "ntr", "出轨", "偷情", "寝取", "人妻", "少妇", "已婚", "娇妻", "新婚", "婚外"], ["出轨", "白天出轨", "已婚妇女", "新娘、年轻妻子", "绿帽癖", "婚外禁忌"]),
    ("短裙绝对领域", ["短裙", "迷你裙", "超短裙", "走光", "绝对领域"], ["迷你裙", "走光", "短裙", "超短裙"]),
    ("蜜桃美臀", ["美臀", "翘臀", "大屁股", "巨尻", "美尻", "后入", "蜜桃臀"], ["美臀", "大屁股", "后入"]),
    ("玉足恋足", ["足控", "恋足", "玉足", "美脚", "光脚", "裸足", "赤脚", "足交"], ["光脚", "恋腿癖", "美脚", "足交"]),
    ("丰腴御姐", ["御姐", "熟女", "姐姐", "丰满", "肉感", "巨乳", "大姐姐", "轻熟"], ["成熟的女人", "熟女", "姐姐", "肉感", "巨乳"]),
    ("主观沉浸", ["POV", "pov", "主观", "第一人称", "沉浸视角", "男友视角"], ["主观视角", "第一人称摄影"]),
    ("百合双姝", ["百合", "女同", "双飞", "双姝", "姐妹"], ["女同性恋", "百合"]),
    ("温泉出差", ["温泉", "相部屋", "出差", "同住", "旅馆", "酒店", "混浴", "浴衣", "和服"], ["温泉", "温泉调教", "和服", "浴衣", "旅馆", "酒店", "出差"]),
    ("师生教师", ["女教师", "老师", "家教", "家庭教师", "师生", "女大", "女大学生", "学姐"], ["女教师", "师生关系", "女大学生", "高中女生"]),
    ("白衣护士", ["护士", "医生", "女医", "诊所", "医院", "诊疗", "白大褂"], ["护士", "医患关系"]),
    ("电车密室", ["电车", "痴汉", "公交", "地铁", "密室", "更衣室"], ["电车痴汉", "电车", "痴汉"]),
    ("浓情深吻", ["舌吻", "深吻", "接吻", "湿吻", "纯爱", "甜宠", "告白"], ["接吻", "舌吻", "纯爱甜宠", "深情告白"]),
    ("痴女主动", ["痴女", "主动", "反攻", "骑乘", "荡妇", "花痴", "口交", "深喉", "淫语"], ["荡妇", "花痴", "骑乘位", "口交", "深喉", "淫语", "主动反攻"]),
    ("偶像反差", ["偶像", "艺人", "网红", "模特", "明星", "旗袍", "空姐", "泳装", "比基尼", "死库水", "瑜伽", "健身"], ["偶像艺人", "旗袍", "空姐", "泳装", "比基尼", "死库水"]),
]


_COMPILATION_KEYWORDS: tuple[str, ...] = (
    "合集", "总集", "总集编", "精选", "精选集", "作品集", "剪辑", "拼盘", "4小时", "8小时", "12小时", "ベスト", "総集編",
)


_SPELLINGS = (
    ("黑丝", "黑色丝袜", "黑丝袜", "黑裤袜", "黑色连裤袜"),
    ("白丝", "白色丝袜", "白色连裤袜"), ("办公室", "オフィス"),
    ("老师", "教师"), ("温泉", "温泉旅行"), ("车站", "车站站台", "站台", "駅前"),
    ("雨天", "下雨", "雨中", "雨夜", "阴雨"), ("重逢", "再会", "再次相遇", "久别重逢"),
    ("身代", "身代わり", "替身"), ("出差", "出張"), ("旅馆", "旅店", "旅館"),
    ("青梅竹马", "幼馴染", "幼なじみ"), ("同学会", "同窓会"), ("眼镜", "メガネ", "眼鏡"),
    ("暖光", "暖色", "暖黄", "暖色调"), ("清冷", "冷调", "冷光", "冷色调"),
)


def equivalent_terms(term: str) -> tuple[str, ...]:
    term = _norm_cjk(term)
    for spellings in _SPELLINGS:
        if term in spellings:
            return tuple(dict.fromkeys([term, *map(_norm_cjk, spellings)]))
    return (term,)


def _actor_span(k: str, work: str, primary: bool) -> tuple[int, str] | None:
    # A Latin name must not turn up in the middle of an English word.
    if k.isascii() and k.isalnum():
        exact = re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", work)
        return (exact.start(), k) if exact else None
    offset = work.find(k)
    if offset >= 0:
        return offset, k
    if primary and len(k) >= 4:
        # Partial names in sentences. A bare two-character prefix is
        # handled separately, ordered by the number of visible works.
        for n in range(min(len(k) - 1, 6), 2, -1):
            prefix = k[:n]
            offset = work.find(prefix)
            if offset >= 0 and (not work[offset + n:] or work[offset + n] in "的和与或演主出拍在有未没不想穿去带，, "):
                return offset, prefix
    return None


def _parse_natural_query(raw_q: str, actor_index, plot_names=()) -> dict:
    """结构化优先 + 布尔否定排除 + 实体验证 + 中文 NSFW 自然语言解析：
    0) 精确番号；
    0.5) 布尔否定排除（不要/不看/排除/除了/以外/-，支持排合集、排演员、排标签/题材）；
    1) 真实演员（含 actor_aliases / 简繁 / 日中别名）；
    2) 真实结构化硬条件（出演年龄 / 罩杯 / 身高 / 年份 / 中文字幕 / 无码破解 / 时长 / 评分）；
    3) NSFW 高频概念 + 剧情桥段 + 可选氛围 + 剩余自由词；
    输出带确定性 id 的白盒 chip_objs，供前端一键删除微调。
    """
    q = raw_q.strip()
    work = _norm_cjk(q)
    chip_objs: list[dict] = []
    seen_cids: set[str] = set()

    def _add_chip(cid: str, kind: str, label: str, negated: bool = False) -> None:
        if cid not in seen_cids and label:
            seen_cids.add(cid)
            chip_objs.append({"id": cid, "kind": kind, "label": label, "negated": negated})

    # 0. 精确番号检测
    if re.fullmatch(r"[A-Za-z]{2,10}[-_\s]?\d{1,6}[A-Za-z]?", q):
        code_query = q.upper().replace(" ", "-")
        _add_chip(f"code:{code_query}", "code", code_query)
        return {
            "code_query": code_query,
            "terms": [code_query],
            "free_terms": [],
            "concepts": [],
            "concept_chips": {},
            "actors": [],
            "actor_objs": [],
            "plot_tags": [],
            "moods": [],
            "mood_labels": [],
            "constraints": {},
            "exclude": {"compilations": False, "actor_ids": [], "actor_names": [], "tags": [], "uncensored": False, "items": []},
            "chips": [code_query],
            "chip_objs": chip_objs,
            "year": "",
            "pure_structured": True,
        }

    actor_by_id, actor_pairs = actor_index

    # Protect a quoted phrase before parsing negation, actor names or time limits.
    prompt = re.sub(r"^只记得[\s：:]*", "", q, count=1)
    spoken = re.fullmatch(r"(?:台词|原话)(?:是|为)?(?:[\s：:]+|(?=[“「『\"‘]))(.+)", prompt)
    phrase = spoken[1].strip() if spoken else prompt
    quoted = len(phrase) > 2 and (phrase[0], phrase[-1]) in (
        ("“", "”"), ("「", "」"), ("『", "』"), ('"', '"'), ("‘", "’"),
    )
    literal = phrase[1:-1].strip() if quoted else (phrase if spoken else "")
    if literal:
        work = ""
    else:
        work = re.sub(r"^只记得\s*(?=在|.+(?:那段|那一幕|画面))", "", work)
    negative = r"(?:没有|不带|无|不要|不含)\s*"
    no_zh = negative + r"(?:中文字幕|中字)"
    without_zh = bool(re.search(no_zh, work))
    work = re.sub(no_zh, " ", work)
    no_subs = negative + "字幕"
    without_subtitles = bool(re.search(no_subs, work))
    work = re.sub(no_subs, " ", work)

    # 0.5 布尔否定排除（不要/不看/排除/不含/去掉/别看/除了/以外/-）
    exclude: dict = {
        "compilations": False,
        "actor_ids": [],
        "actor_names": [],
        "tags": [],
        "uncensored": False,
        "items": [],
    }
    neg_raw_tokens: list[str] = []

    def _collect_neg(m: re.Match) -> str:
        tok = (m.group(1) or "").strip()
        if tok:
            neg_raw_tokens.append(tok)
        return " "

    neg_prefix = r"(?:不要看|不想看|不要|不看|排除|不含|去掉|剔除|别看|除了)\s*"
    work = re.sub(
        neg_prefix + r"(合集|总集|精选|作品集|拼盘|无码|無碼|破解|流出)(?=的|但)",
        _collect_neg, work,
    )
    work = re.sub(neg_prefix + r"([^\s,，、。;；]+)", _collect_neg, work)
    work = re.sub(r"([^\s,，、。;；]{2,10})\s*(?:以外|除外)", _collect_neg, work)
    work = re.sub(r"(?:^|\s)-([^\s,，、。;；\d][^\s,，、。;；]{0,12})", _collect_neg, work)

    def _register_exclusion(tok: str) -> None:
        t = re.sub(r"(?:的片子|的影片|的作品|的|以外|除外)$", "", tok.strip())
        if not t:
            return
        t_norm = _norm_cjk(t)
        # a) 合集/总集编快捷排除
        if any(ck in t for ck in ("合集", "总集", "精选", "作品集", "剪辑", "拼盘")):
            exclude["compilations"] = True
            ex_id = "ex:compilations"
            if not any(it["id"] == ex_id for it in exclude["items"]):
                exclude["items"].append({"id": ex_id, "kind": "compilations", "label": "合集", "tags": list(_COMPILATION_KEYWORDS)})
                _add_chip(ex_id, "exclude", "排除 合集", negated=True)
            return
        # b) 无码排除
        if t in ("无码", "無碼", "破解", "流出"):
            exclude["uncensored"] = True
            ex_id = "ex:uncensored"
            if not any(it["id"] == ex_id for it in exclude["items"]):
                exclude["items"].append({"id": ex_id, "kind": "uncensored", "label": "无码", "tags": []})
                _add_chip(ex_id, "exclude", "排除 无码", negated=True)
            return
        # c) 排除演员（单人或由明确连接词串起的已知演员）。
        actor_terms = [t_norm]
        if not any(k == t_norm for k, _ in actor_pairs):
            actor_terms = re.split(r"\s*(?:或者|以及|或|和|与)\s*", t_norm)
        matched_aids = [next((aid for k, aid in actor_pairs if k == term), None) for term in actor_terms]
        if all(aid is not None for aid in matched_aids):
            for aid in matched_aids:
                ao = actor_by_id[aid]
                if aid not in exclude["actor_ids"]:
                    exclude["actor_ids"].append(aid)
                    exclude["actor_names"].append(ao["name"])
                    ex_id = f"ex:actor:{aid}"
                    exclude["items"].append({"id": ex_id, "kind": "actor", "actor_id": aid, "label": ao["name"], "tags": []})
                    _add_chip(ex_id, "exclude", f"排除 {ao['name']}", negated=True)
            return
        # d) 排除同义词组或普通标签/关键词（如 不要NTR -> 排除 NTR/出轨/绿帽/寝取/白天出轨）
        # A related setting is not necessarily the excluded subject.
        exp_tags = list(equivalent_terms(t))
        ex_id = f"ex:tag:{t}"
        if not any(it["id"] == ex_id for it in exclude["items"]):
            exclude["items"].append({"id": ex_id, "kind": "tag", "label": t, "tags": exp_tags[:10]})
            for tg in exp_tags[:10]:
                if tg not in exclude["tags"]:
                    exclude["tags"].append(tg)
            _add_chip(ex_id, "exclude", f"排除 {t}", negated=True)

    for nt in neg_raw_tokens:
        _register_exclusion(nt)

    # 1. 真实演员识别（actors.name + actor_aliases + 简繁归一，最优先命中！）
    hit_actor_objs: list[dict] = []
    hit_actor_ids: set[int] = set()
    work_norm = _norm_cjk(work)
    actor_text = work_norm
    actor_spans: list[tuple[int, int, int]] = []
    actor_groups: list[list[int]] = []

    if work_norm:
        for k, aid in actor_pairs:
            if k == work_norm and aid not in hit_actor_ids and aid not in exclude["actor_ids"]:
                hit_actor_ids.add(aid)
                hit_actor_objs.append(actor_by_id[aid])
                work = ""
                work_norm = ""
                break
    if work_norm:
        # Prefer a complete name over a prefix regardless of dictionary order.
        for primary in (False, True):
            for k, aid in actor_pairs:
                if len(k) < 2 or (k.isascii() and len(k) < 4) or aid in exclude["actor_ids"]:
                    continue
                if primary and k != actor_by_id[aid]["norm"]:
                    continue
                pos = _actor_span(k, work_norm, primary)
                if not pos:
                    continue
                offset, found = pos
                if aid not in hit_actor_ids:
                    hit_actor_ids.add(aid)
                    hit_actor_objs.append(actor_by_id[aid])
                actor_spans.append((offset, offset + len(found), aid))
                work_norm = work_norm[:offset] + " " * len(found) + work_norm[offset + len(found):]
            work = work_norm
    if not hit_actor_objs and not exclude["items"] and 2 <= len(work_norm) <= 8 and not re.search(r"\d", work_norm):
        prefix_cands: dict[int, tuple[int, int, int, int, dict]] = {}
        for k, aid in actor_pairs:
            if len(k) < 2 or not k.startswith(work_norm) or aid in exclude["actor_ids"]:
                continue
            ao = actor_by_id.get(aid)
            if not ao:
                continue
            pname_norm = _norm_cjk(str(ao.get("name") or ""))
            is_primary = 0 if pname_norm.startswith(work_norm) else 1
            cnt = int(ao.get("count") or 0)
            rank_key = (is_primary, -cnt, len(pname_norm or k), aid, ao)
            prev = prefix_cands.get(aid)
            if prev is None or rank_key[:4] < prev[:4]:
                prefix_cands[aid] = rank_key
        if prefix_cands:
            ordered_p = sorted(prefix_cands.values(), key=lambda x: x[:4])
            if any(x[1] < 0 for x in ordered_p):
                ordered_p = [x for x in ordered_p if x[1] < 0]
            for _, _, _, aid, ao in ordered_p[:6]:
                hit_actor_ids.add(aid)
                hit_actor_objs.append(ao)
            work = ""
            work_norm = ""
            actor_groups = [[int(ao["id"]) for ao in hit_actor_objs]]

    if actor_spans:
        last_end = 0
        for start, end, aid in sorted(actor_spans):
            connector = actor_text[last_end:start].strip()
            if actor_groups and connector in ("或", "或者", "or"):
                actor_groups[-1].append(aid)
                work = work[:last_end] + " " * (start - last_end) + work[start:]
            else:
                actor_groups.append([aid])
            last_end = end

    for ao in hit_actor_objs:
        _add_chip(f"actor:{ao['id']}", "actor", ao["name"])

    # 2. 真实结构化硬条件解析（年龄 / 罩杯 / 身高 / 年份 / 字幕 / 无码破解 / 时长 / 高分）
    constraints: dict = {}
    if without_subtitles:
        constraints["has_subtitle"] = False
        _add_chip("sub", "filter", "无字幕", negated=True)
    elif without_zh:
        constraints["has_zh_subtitle"] = False
        _add_chip("sub", "filter", "无中字", negated=True)
    cur_year = time.localtime().tm_year

    for key, pattern, label in (
        ("unwatched", r"从没看过|还没看过|没看过|没有看过|未观看|未看过|未看|unwatched", "未看过"),
        ("watched", r"已看过|已经看过|看过的|看过了", "看过"),
        ("favorite", r"我收藏过的|我收藏的|已收藏|收藏过的|收藏的", "已收藏"),
        ("available", r"能直接播放|能播放|可以播放|能看的|可播放|有片源|已经入库|有资源", "可播放"),
        ("single_cast", r"单人出演|单体作品|只有一位女演员", "单人出演"),
        ("multi_cast", r"两位女演员|两名女演员|多人共演|双人共演", "多人共演"),
    ):
        if re.search(pattern, work):
            constraints[key] = True
            work = re.sub(pattern, " ", work)
            _add_chip(key, key, label)

    m_age_rng = re.search(r"(\d{2})\s*[-~到至]\s*(\d{2})\s*岁", work)
    if m_age_rng:
        a1, a2 = int(m_age_rng.group(1)), int(m_age_rng.group(2))
        constraints["age_min"], constraints["age_max"] = min(a1, a2), max(a1, a2)
        _add_chip("age", "filter", f"{constraints['age_min']}–{constraints['age_max']}岁")
        work = work.replace(m_age_rng.group(0), " ")
    else:
        m_age_max = re.search(r"(?:小于|不到|不超过|低于|未满)\s*(\d{2})\s*岁|(\d{2})\s*岁\s*(?:以下|以内|之下|之前)", work)
        if m_age_max:
            val = int(m_age_max.group(1) or m_age_max.group(2))
            constraints["age_max"] = val
            _add_chip("age", "filter", f"≤ {val}岁")
            work = work.replace(m_age_max.group(0), " ")
        m_age_min = re.search(r"(?:大于|超过|高于|满)\s*(\d{2})\s*岁|(\d{2})\s*岁\s*(?:以上|之后|之上)", work)
        if m_age_min:
            val = int(m_age_min.group(1) or m_age_min.group(2))
            constraints["age_min"] = val
            _add_chip("age", "filter", f"≥ {val}岁")
            work = work.replace(m_age_min.group(0), " ")
        if "age_min" not in constraints and "age_max" not in constraints:
            m_age_eq = re.search(r"(\d{2})\s*岁", work)
            if m_age_eq:
                val = int(m_age_eq.group(1))
                constraints["age_min"] = val
                constraints["age_max"] = val
                _add_chip("age", "filter", f"{val}岁")
                work = work.replace(m_age_eq.group(0), " ")

    m_cup_rng = re.search(r"([A-Ka-k])\s*[-~到至]\s*([A-Ka-k])\s*(?:罩杯|杯)", work)
    if m_cup_rng:
        c1, c2 = m_cup_rng.group(1).upper(), m_cup_rng.group(2).upper()
        constraints["cup_min"], constraints["cup_max"] = min(c1, c2), max(c1, c2)
        _add_chip("cup", "filter", f"{constraints['cup_min']}–{constraints['cup_max']}杯")
        work = work.replace(m_cup_rng.group(0), " ")
    else:
        m_cup_min = re.search(r"([A-Ka-k])\s*(?:罩杯|杯)\s*(?:以上|\+)", work)
        if m_cup_min:
            c1 = m_cup_min.group(1).upper()
            constraints["cup_min"] = c1
            _add_chip("cup", "filter", f"≥ {c1}杯")
            work = work.replace(m_cup_min.group(0), " ")
        else:
            m_cup_max = re.search(r"([A-Ka-k])\s*(?:罩杯|杯)\s*(?:以下)", work)
            if m_cup_max:
                c1 = m_cup_max.group(1).upper()
                constraints["cup_max"] = c1
                _add_chip("cup", "filter", f"≤ {c1}杯")
                work = work.replace(m_cup_max.group(0), " ")
            else:
                m_cup_eq = re.search(r"([A-Ka-k])\s*(?:罩杯|杯)", work)
                if m_cup_eq:
                    c1 = m_cup_eq.group(1).upper()
                    constraints["cup_min"] = c1
                    constraints["cup_max"] = c1
                    _add_chip("cup", "filter", f"{c1}杯")
                    work = work.replace(m_cup_eq.group(0), " ")

    m_h_min = re.search(r"(?:身高)?\s*(1[4-9]\d)\s*(?:cm|厘米)?\s*(?:以上|\+)", work, flags=re.IGNORECASE)
    if m_h_min:
        constraints["height_min"] = int(m_h_min.group(1))
        _add_chip("height", "filter", f"≥ {constraints['height_min']}cm")
        work = work.replace(m_h_min.group(0), " ")
    m_h_max = re.search(r"(?:身高)?\s*(1[4-9]\d)\s*(?:cm|厘米)?\s*(?:以下)", work, flags=re.IGNORECASE)
    if m_h_max:
        constraints["height_max"] = int(m_h_max.group(1))
        _add_chip("height", "filter", f"≤ {constraints['height_max']}cm")
        work = work.replace(m_h_max.group(0), " ")

    year_filter = ""
    m_yr_rng = re.search(r"(20\d{2})\s*[-~到至]\s*(20\d{2})\s*年?", work)
    if m_yr_rng:
        y1, y2 = int(m_yr_rng.group(1)), int(m_yr_rng.group(2))
        constraints["year_min"], constraints["year_max"] = min(y1, y2), max(y1, y2)
        _add_chip("year", "filter", f"{constraints['year_min']}–{constraints['year_max']}")
        work = work.replace(m_yr_rng.group(0), " ")
    else:
        m_yr_min = re.search(r"(20\d{2})\s*年?\s*(?:以后|之后|以来|以上|后)", work)
        if m_yr_min:
            constraints["year_min"] = int(m_yr_min.group(1))
            _add_chip("year", "filter", f"{constraints['year_min']}+")
            work = work.replace(m_yr_min.group(0), " ")
        else:
            m_yr_max = re.search(r"(20\d{2})\s*年?\s*(?:以前|之前|以下|前)", work)
            if m_yr_max:
                constraints["year_max"] = int(m_yr_max.group(1))
                _add_chip("year", "filter", f"≤ {constraints['year_max']}")
                work = work.replace(m_yr_max.group(0), " ")
            else:
                m_yr = re.search(r"(20\d{2}|19\d{2})\s*年?", work)
                if m_yr:
                    year_filter = m_yr.group(1)
                    constraints["year_min"] = int(year_filter)
                    constraints["year_max"] = int(year_filter)
                    _add_chip("year", "filter", year_filter)
                    work = work.replace(m_yr.group(0), " ")
                elif any(w in work for w in ("近两年", "近2年", "最近两年")):
                    constraints["year_min"] = cur_year - 1
                    _add_chip("year", "filter", f"{cur_year - 1}+")
                    work = re.sub(r"近两年|近2年|最近两年", " ", work)
                elif "今年" in work:
                    constraints["year_min"] = constraints["year_max"] = cur_year
                    _add_chip("year", "filter", f"{cur_year}")
                    work = work.replace("今年", " ")

    for mark, pattern in (
        ("中字", r"中文字幕|有中字|带字幕|有字幕|中字|字幕"),
        ("破解", r"无码破解|破解|去码"),
        ("无码", r"无码|無碼"),
        ("流出", r"流出"),
        ("4K", r"4k|2160p"),
    ):
        if re.search(pattern, work, flags=re.I):
            constraints.setdefault("marks", []).append(mark)
            _add_chip("mark:" + mark, "mark", mark)
            work = re.sub(pattern, " ", work, flags=re.I)

    # Accept complete, bounded durations. A bare expression can be a film title.
    def duration(m):
        prefix, hours, half, rest, tail, standalone, total, bound = m.groups()
        if not (prefix or bound) or (prefix and bound == "以上"):
            return m[0]
        hours = {"一": "1", "两": "2", "二": "2"}.get(hours, hours)
        if hours and "." in hours and (rest or half or tail):
            return m[0]
        if rest and not rest.isdecimal():
            # Spoken minutes below sixty, such as 十五、三十、四十五.
            digits = "零一二三四五六七八九"
            tens, unit, ones = rest.replace("两", "二").partition("十")
            rest = ((digits.index(tens or "一") * 10 + digits.index(ones or "零"))
                    if unit else digits.index(tens))
        if rest and int(rest) >= 60:
            return m[0]
        extra = 30 if half or tail or standalone else int(rest or total or 0)
        minutes = round(float(hours or 0) * 60 + extra, 6)
        if minutes.is_integer():
            minutes = int(minutes)
        if bound == "以上":
            constraints["runtime_min"] = minutes
            _add_chip("runtime", "filter", f"≥ {minutes}分")
        else:
            constraints["runtime_max"] = minutes
            _add_chip("runtime_max", "filter", f"≤ {minutes} 分钟")
        return " "

    minute_part = r"(?:\d{1,2}|[一二三四五]?十[一二三四五六七八九]?|[一二两三四五六七八九])"
    work = re.sub(
        r"(?<![\d.零一二两三四五六七八九十百])((?:不超过|最多)\s*)?"
        r"(?:(\d{1,3}(?:\.\d{1,3})?|[一二两])\s*(?:个\s*)?"
        rf"(?:(半)\s*小时|小时(?:\s*(?:({minute_part})\s*分钟|(半)))?)"
        r"(?!\s*[\d.零一二两三四五六七八九十百]+\s*分)"
        r"|(半)\s*(?:个\s*)?小时|(\d{1,4})\s*分钟)"
        r"\s*(以内|内|以下|以上)?", duration, work)
    m_sc = re.search(r"(\d(?:\.\d)?)\s*分以上", work)
    if m_sc:
        constraints["score_min"] = float(m_sc.group(1))
        _add_chip("score", "filter", f"≥ {m_sc.group(1)}分")
        work = work.replace(m_sc.group(0), " ")
    elif re.search(r"高分|口碑|好评", work):
        constraints["sort_by_score"] = True
        _add_chip("score", "filter", "高分")
        work = re.sub(r"高分|口碑|好评", " ", work)

    # 3. 剩余语义：NSFW 高频概念 + 同义展开
    concepts: list[str] = []
    concept_chips: dict[str, str] = {}
    expanded_terms: list[str] = []
    # Keep the word that actually occurred. A business trip, a hot spring
    # and a hotel belong to the same legacy recall group, but are three
    # different requests when the user explicitly mentions all of them.
    for label, triggers, expansions in _NSFW_SYNONYM_GROUPS:
        for kw in sorted(triggers, key=lambda s: -len(s)):
            pattern = re.escape(_norm_cjk(kw))
            if kw.isascii():
                pattern = r"(?<![a-z])" + pattern + r"(?![a-z])"
            if not re.search(pattern, work):
                continue
            work = re.sub(pattern, " ", work)
            key = label if label not in concept_chips else label + "/" + kw
            concepts.append(key)
            concept_chips[key] = kw
            expanded_terms.extend(equivalent_terms(kw))
            _add_chip(f"concept:{key}", "concept", kw)
            # Retain the broader terms only as secondary ranking evidence.
            expanded_terms.extend(expansions)

    # 4. 剧情桥段子串匹配
    hit_plot_tags: list[str] = []
    if work.strip():
        for nm in plot_names:
            if len(nm) >= 2 and nm in work:
                hit_plot_tags.append(nm)
                _add_chip(f"plot:{nm}", "plot", nm)
                work = work.replace(nm, " ")

    # 5. 可选视觉氛围词
    moods: list[str] = []
    mood_labels: list[str] = []
    if work.strip():
        for mkey, (mlabel, kws) in _VISUAL_MOOD_MAP.items():
            for kw in kws:
                if kw in work:
                    if mkey not in moods:
                        moods.append(mkey)
                        mood_labels.append(mlabel)
                        _add_chip(f"mood:{mkey}", "mood", mlabel)
                    work = work.replace(kw, " ")

    # 6. 剩余自由分片 + 去停用词
    stop = {"的", "里", "在", "有", "和", "与", "及", "以及", "带", "被", "住", "风格", "画风", "质感", "片", "影片", "电影", "那种", "一个", "一些", "画面", "场景", "想要", "找", "搜", "看", "作品", "演员", "女优", "但是", "但", "而且", "并且", "然后", "很", "非常"}
    work = re.sub(r"(?:想要|我想|我要|给我|帮我|请|麻烦|有没有|能不能|来几部|来一部|推荐几部|推荐一部|找一些|帮忙|找一找|搜一下|找一下|查一下|找点|搜点|找几部|找一部|找部|找|搜|看看|想看|看一下|推荐|来点|那部|那一部|那种|那个|那一段|那段|所有的|最好是|最好有|最好|必须要|主演的|演过的|演的|出演的|拍的|合作的|共同出演|一起演|共演|合作|同框|一起出演|作品|片子|影片|电影|那场|叫什么|都行|都可以|吧$|吗$|[\s？?！!]+)", " ", work)
    work = re.sub(r"(?:标题|片名|名字)(?:中|里)?(?:带有|包含|含有|有|带|是)", " ", work)
    work = re.sub(r"(?:的|里的|里面|里面的|带有|并且|而且|还有|或者|[和与且及在])", " ", work)
    stop.update({"有", "要", "要有", "我", "还", "看", "部", "能", "过", "了", "并", "没有", "又", "都", "就", "就行", "都要", "只要", "过", "或", "的那", "主演", "演过", "演", "出演", "想", "给", "还要", "有的", "一部", "看过", "内容", "给我", "请"})
    work = re.sub(r"(?:然后|接着|再一起|再去|先是|之前先|随后|之后再|最后|一起)", " ", work)
    work = re.sub(r"(?:^|\s)(?:先|再|才)(?=\S)", " ", work)
    stop.update({"先", "再", "一起", "最后"})
    work = re.sub(r"(?:剧情|情节|剧照|这一幕|时刻|画面|场景|片段|两人|他们|她们)", " ", work)
    rem_tokens = [w.strip() for w in re.split(r"[\s,，、。/+\-_]+", work) if len(w.strip()) >= 1]
    free_terms: list[str] = [literal] if literal else []
    for t in rem_tokens:
        if t in stop or t == year_filter:
            continue
        if len(t) >= 5 and all("\u4e00" <= ch <= "\u9fff" for ch in t):
            parts = [p.strip() for p in re.split(r"[的在里和与带被住]+", t) if len(p.strip()) >= 2 and p.strip() not in stop]
            for p0 in (parts or [t]):
                if p0 not in free_terms:
                    free_terms.append(p0)
        else:
            if t not in free_terms:
                free_terms.append(t)
    for ft in free_terms:
        if len(ft) >= 2:
            _add_chip(f"free:{ft}", "free", ft)

    has_hard = bool(hit_actor_objs or constraints or exclude["items"])
    has_sem = bool(concepts or hit_plot_tags or moods or free_terms)
    pure_structured = has_hard and not has_sem

    hit_actors = [ao["name"] for ao in hit_actor_objs]
    all_terms = list(dict.fromkeys(hit_actors + hit_plot_tags + expanded_terms + free_terms))
    if not all_terms and not moods and not has_hard and not exclude["items"]:
        all_terms = [q]
    return {
        "code_query": "",
        "terms": all_terms[:16],
        "free_terms": free_terms,
        "literal": literal,
        "concepts": concepts,
        "concept_chips": concept_chips,
        "actors": hit_actors,
        "actor_objs": hit_actor_objs,
        "actor_groups": actor_groups,
        "plot_tags": hit_plot_tags,
        "moods": moods,
        "mood_labels": mood_labels,
        "constraints": constraints,
        "exclude": exclude,
        "chips": [c["label"] for c in chip_objs],
        "chip_objs": chip_objs,
        "year": year_filter,
        "pure_structured": pure_structured,
        "ai_tag_groups": [],
    }


def _apply_drop_chips(parsed: dict, drop_ids: list[str]) -> dict:
    """支持前端白盒胶囊一键点 × 剔除任意条件后零改字重查。"""
    drops = {str(x).strip() for x in (drop_ids or []) if str(x).strip()}
    if not drops:
        return parsed
    cons = dict(parsed.get("constraints") or {})
    if "code:" + parsed.get("code_query", "") in drops:
        parsed["code_query"] = ""
    for key in ("watched", "unwatched", "available", "favorite", "single_cast", "multi_cast", "runtime_max"):
        if key in drops:
            cons.pop(key, None)
    marks = [m for m in cons.get("marks", []) if f"mark:{m}" not in drops]
    if marks:
        cons["marks"] = marks
    else:
        cons.pop("marks", None)
    if "age" in drops:
        cons.pop("age_min", None)
        cons.pop("age_max", None)
    if "cup" in drops:
        cons.pop("cup_min", None)
        cons.pop("cup_max", None)
    if "height" in drops:
        cons.pop("height_min", None)
        cons.pop("height_max", None)
    if "year" in drops:
        cons.pop("year_min", None)
        cons.pop("year_max", None)
        parsed["year"] = ""
    if "sub" in drops:
        cons.pop("has_subtitle", None)
        cons.pop("has_zh_subtitle", None)
    if "uncensored" in drops:
        cons.pop("uncensored", None)
    if "runtime" in drops:
        cons.pop("runtime_min", None)
    if "score" in drops:
        cons.pop("score_min", None)
        cons.pop("sort_by_score", None)
    parsed["constraints"] = cons

    # 剔除演员
    actor_objs = [ao for ao in (parsed.get("actor_objs") or []) if f"actor:{ao['id']}" not in drops]
    parsed["actor_objs"] = actor_objs
    parsed["actors"] = [ao["name"] for ao in actor_objs]
    kept_actor_ids = {int(ao["id"]) for ao in actor_objs}
    parsed["actor_groups"] = [
        remaining for group in (parsed.get("actor_groups") or [])
        if (remaining := [aid for aid in group if aid in kept_actor_ids])
    ]

    # 剔除概念 / 剧情桥段 / 氛围 / 自由词 / AI 分组
    concepts = [c for c in (parsed.get("concepts") or []) if f"concept:{c}" not in drops]
    parsed["concepts"] = concepts
    plot_tags = [pt for pt in (parsed.get("plot_tags") or []) if f"plot:{pt}" not in drops]
    parsed["plot_tags"] = plot_tags
    moods = []
    mood_labels = []
    for mk, ml in zip(parsed.get("moods") or [], parsed.get("mood_labels") or []):
        if f"mood:{mk}" not in drops:
            moods.append(mk)
            mood_labels.append(ml)
    parsed["moods"] = moods
    parsed["mood_labels"] = mood_labels
    free_terms = [ft for ft in (parsed.get("free_terms") or []) if f"free:{ft}" not in drops]
    parsed["free_terms"] = free_terms
    ai_groups = [g for g in (parsed.get("ai_tag_groups") or []) if f"ai:{g[0]}" not in drops]
    parsed["ai_tag_groups"] = ai_groups
    vis_clauses = [vc for vc in (parsed.get("visual_clauses") or []) if isinstance(vc, dict) and f"vis:{vc.get('label','')}" not in drops]
    parsed["visual_clauses"] = vis_clauses
    story_clauses = [sc for sc in (parsed.get("story_clauses") or []) if isinstance(sc, dict) and f"story:{sc.get('label','')}" not in drops]
    parsed["story_clauses"] = story_clauses

    # 剔除布尔排除项
    ex = parsed.get("exclude") or {}
    kept_ex = [it for it in (ex.get("items") or []) if it.get("id") not in drops]
    new_ex = {
        "compilations": any(it.get("kind") == "compilations" for it in kept_ex),
        "actor_ids": [int(it["actor_id"]) for it in kept_ex if it.get("kind") == "actor" and it.get("actor_id")],
        "actor_names": [str(it["label"]) for it in kept_ex if it.get("kind") == "actor"],
        "tags": list(dict.fromkeys([tg for it in kept_ex if it.get("kind") == "tag" for tg in (it.get("tags") or [])])),
        "uncensored": any(it.get("kind") == "uncensored" for it in kept_ex),
        "items": kept_ex,
    }
    parsed["exclude"] = new_ex

    # 重算 expanded terms & chip_objs
    exp_terms: list[str] = []
    for label, triggers, expansions in _NSFW_SYNONYM_GROUPS:
        if label in concepts:
            for x in triggers[:3] + expansions:
                if x not in exp_terms:
                    exp_terms.append(x)
    for _, kws in ai_groups:
        for kw in kws:
            if kw not in exp_terms:
                exp_terms.append(kw)
    for sc in story_clauses:
        for kw in (sc.get("keywords") or []):
            if kw not in exp_terms:
                exp_terms.append(kw)
    parsed["terms"] = list(dict.fromkeys(parsed["actors"] + plot_tags + exp_terms + free_terms + (parsed.get("soft_tags") or [])))[:16]
    chip_objs = [c for c in (parsed.get("chip_objs") or []) if c.get("id") not in drops]
    parsed["chip_objs"] = chip_objs
    parsed["chips"] = [c["label"] for c in chip_objs]
    has_hard = bool(actor_objs or cons or kept_ex)
    has_sem = bool(concepts or plot_tags or moods or free_terms or ai_groups or vis_clauses or story_clauses)
    parsed["pure_structured"] = has_hard and not has_sem
    return parsed
