"""Public MCP surface and product-language boundaries, independent of the HTTP route count."""
from __future__ import annotations

from server.config import VERSION

TEXT = {"type": "string", "minLength": 1, "maxLength": 180}
KEY = {"canonical_key": TEXT}
FLAG = {"type": "boolean"}
SCORE = {"type": "integer", "minimum": 0, "maximum": 5}
PAGE = {"limit": {"type": "integer", "minimum": 1, "maximum": 60, "default": 20},
        "offset": {"type": "integer", "minimum": 0, "maximum": 1_000_000, "default": 0}}
TASK = {"task_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}}
REV = {"revision": {"type": "integer", "minimum": 1, "maximum": 2**53 - 1}}


def enum(*values):
    return {"type": "string", "enum": list(values)}


def _tool(name, description, props=None, *, required=(), scope="read"):
    return dict(name=name, scope=scope, description=description, inputSchema={
        "type": "object", "properties": props or {}, "additionalProperties": False, "required": list(required),
    })


EXTENSIONS = [
    _tool("get_access_guide", "按当前授权查看可用工具、必须回主站处理的事和需求反馈模板。"),
    _tool("search_library", "与片库共用关键词查找，可组合演员、片名和标签。不会调用模型。",
          {**PAGE, "query": TEXT, "actor": TEXT, "tag": TEXT, "library_key": TEXT, "online_only": FLAG}),
    _tool("list_catalog_tags", "统计可见影片的资料标签或筛选指定标签，和我的标签完全分开。", {**PAGE, "query": TEXT}),
    _tool("get_related_items", "按原片查同系列和相似作品。只返回授权范围内的结果。",
          {**KEY, "limit": {"type": "integer", "minimum": 1, "maximum": 24}}, required=KEY),
    _tool("list_personal_updates", "读取已有的追更和入库动态摘要。不会触发核对任务或清除未读。",
          {"period": enum("today", "unread"), "before": {"type": "integer", "minimum": 0, "maximum": 2**53-1},
           "offset_min": {"type": "integer", "minimum": -840, "maximum": 840}}),
    _tool("get_viewing_summary", "授权范围内实际记录的本人观影时长和趋势，最多按最近 90 天汇总。无逐次观看时间。",
          {"days": {"type": "integer", "minimum": 1, "maximum": 90}}),
    _tool("list_my_saved", "列出本人收藏、稍后看或已评分的可见影片。",
          {**PAGE, "section": enum("favorites", "later", "rated")}),
    _tool("get_my_progress", "查看这部作品的个人进度、收藏、稍后看和评分，不返回播放地址。", KEY, required=KEY),
    _tool("list_continue_watching", "从本人未看完的影片中查找进度，核对原版本。", PAGE),
    _tool("inspect_item_features", "检查可用片源、字幕、章节和已登记的画面。不下载、不生成。", KEY, required=KEY),
    _tool("browse_creators", "查看授权片库已收录的创作者与作品数量，无外站请求。", {**PAGE, "query": TEXT}),
    _tool("list_my_collections", "本人智能片单、片段清单的摘要，不包含私人备注和筛选原文。"),
    _tool("list_subscription_pool", "分页查看自己的待审、想看、延后或已入库条目，不返回资源链接。",
          {**PAGE, "state": enum("new", "wanted", "deferred", "fulfilled", "tombstoned"), "query": TEXT}),
    _tool("read_subscriptions", "列出本人追更对象和更新状态，隐藏站点地址和原始资料。", PAGE),
    _tool("list_drama_updates", "检查自己已关注短剧的新集、上次检查与来源状态。", {**PAGE, "unread_only": FLAG}),
    _tool("get_download_queue", "本人下载队列和等待原因，不含地址、目录、账号或登录内容。",
          {**PAGE, "tab": enum("active", "review", "completed", "all")}),
    _tool("get_download_receipts", "按任务查看状态变化。回执不明时只核对，不重投。",
          {**PAGE, **TASK}, required=TASK),
    _tool("inspect_offline_catalog", "查看离线资料的就绪、版本、数量和更新状态。不会联网。"),
    _tool("list_background_jobs", "查询后台任务上次成功时间、当前状态和建议处理位置。不唤醒任务。"),
    _tool("check_library_health", "按可见媒体库查看有片源、暂离线、缺封面和字幕情况。不读取挂载内容。"),
    _tool("set_my_mark", "按原状态修改本人收藏或稍后看。重复调用不会反转状态。",
          {**KEY, "mark": enum("favorite", "later"), "previous": FLAG, "selected": FLAG},
          required=("canonical_key", "mark", "previous", "selected"), scope="curate"),
    _tool("set_my_rating", "按原评分更新本人评分，0 表示未评分。先用 get_my_progress 核对。",
          {**KEY, "score": SCORE, "previous": SCORE}, required=("canonical_key", "score", "previous"), scope="curate"),
    _tool("pause_download", "暂停本人尚未投递的任务。只暂停，恢复和取消由本人在下载中心确认。",
          {**TASK, **REV}, required=("task_id", "revision"), scope="curate"),
    _tool("mark_drama_seen", "只标记本人已查看的这一批更新，后到的新集保留提醒。",
          {"key": TEXT, **REV}, required=("key", "revision"), scope="curate"),
]
NEW = {t["name"]: t for t in EXTENSIONS}


def _group(key, title, level, tools, examples, hint):
    return dict(id=key, title=title, level=level, tools=tools.split(), examples=examples, hint=hint)


GROUPS = [
    _group("library", "查片与片源", "read",
           "search_library search_smart query_catalog_advanced list_catalog_tags get_related_items get_item_detail inspect_item_features list_libraries_and_groups",
           ["演员和片名一起搜", "查标签和相似片", "哪些片只有资料", "有没有字幕和章节"], "仅限账号可见资料。不给出路径、播放签名或原文件。"),
    _group("people", "演员与创作者", "read", "get_actor_profile browse_creators",
           ["查已收录的作品", "了解合作演员"], "只看已收录资料，不代替用户登录外站。"),
    _group("me", "我的记录", "read",
           "list_my_saved list_my_collections get_viewing_summary get_my_progress list_continue_watching get_taste_profile get_client_context",
           ["上次看到哪里", "本月观看时长", "找回收藏", "当前设备在看哪一页"], "个人进度和偏好会交给你连接的助手。仅连接信任的客户端。"),
    _group("arrivals", "订阅与追更", "read", "read_subscriptions list_subscription_pool list_drama_updates list_personal_updates",
           ["最近有什么更新", "哪些条目还没审"], "只读已有结果，不代点链接或提交文件。"),
    _group("queue", "下载情况", "read", "get_download_queue get_download_receipts",
           ["为什么排队", "对方是否已接收"], "核对本人任务，无法确认的提交不会自动再发。"),
    _group("health", "片库与后台健康", "read",
           "check_library_health find_upgrade_and_dedup inspect_offline_catalog list_background_jobs get_caretaker_digest "
           "inspect_scrape_diagnostics get_sanitized_incident test_scraper_rules",
           ["离线资料是否可用", "哪次任务没完成", "有哪些疑似重复"], "脱敏摘要。全局故障和管理细节仅管理员可查。"),
    _group("guide", "插件开发与能力清单", "read", "get_access_guide get_plugin_sdk_spec list_plugins",
           ["插件能否挂页面", "当前能用哪些能力"], "先查现成能力。清单只说明权限，不会自行提高授权。"),
    _group("mine", "整理我的片库", "curate", "set_my_mark set_my_rating manage_collections present_to_client",
           ["加入稍后看", "改评分", "做片单并送到当前设备"], "只操作自己的记录。评分和标记会先核对原状态。"),
    _group("follow", "我的追更与任务", "curate", "manage_subscriptions manage_wanted mark_drama_seen pause_download",
           ["关注演员", "延后处理下载", "把本次更新标为已看"], "暂停只限未投递任务。不会交接或启动下载。"),
    _group("assist", "字幕与后台协助", "curate", "search_and_fetch_subtitles trigger_caretaker_job",
           ["按编号搜索字幕", "预览后台操作"], "搜索会把查询发给字幕来源。付费处理回主站操作。"),
    _group("maintenance", "管理与诊断", "admin", "run_housekeeping_preview update_scraper_config fix_item_match",
           ["预览可清理空间", "修正刮削匹配"], "清理仅预览。修改公共规则要先核对预览。"),
    _group("development", "可信插件开发", "admin",
           "write_plugin_draft test_plugin_sandbox reload_plugins configure_plugin invoke_plugin_action",
           ["预览插件改动", "试跑可信代码", "更新非敏感选项"],
           "写入还要单独打开开发开关。Python 插件与服务同进程，试跑只模拟部分接口，切勿运行不可信代码。"),
    _group("owner", "需本人操作", "owner", "",
           ["扫码登录和选择目录", "确认投递、恢复或取消任务", "改令牌和插件开发权限", "移除资料和还原备份"],
           "返回 AVera 的对应页面处理。聊天中的确认不能代替主站操作。"),
    _group("host", "需要宿主支持", "owner", "",
           ["完整滑卡页面", "旧队列的一次性导入", "另一个执行器的交接"],
           "需可信客户端组件或独立迁移流程。缺少接口时可复制需求模板给项目维护者评估。"),
    _group("boundary", "不向助手提供", "blocked", "",
           ["读取凭据和他人记录", "原始数据库、任意文件或命令", "注入页面代码", "绕开权限改动媒体和主机任务"],
           "不能用自担崩溃风险代替权限。需要新能力时只描述目标、必要范围和撤销方式。"),
]


def catalog(scope="admin"):
    levels = {"read": 1, "curate": 2, "admin": 3}
    return {"version": VERSION, "groups": [
        {**g, "tools": list(g["tools"]), "examples": list(g["examples"])} for g in GROUPS
        if levels.get(g["level"], 0) <= levels.get(scope, 0)
    ]}


def validate_extension(name, args):
    import re
    schema = NEW[name]["inputSchema"]
    if not set(schema["required"]) <= set(args) <= schema["properties"].keys():
        raise ValueError("参数与工具声明不符。")
    for k, v in args.items():
        field = schema["properties"][k]
        if field["type"] == "integer":
            valid = type(v) is int and field["minimum"] <= v <= field["maximum"]
        elif field["type"] == "boolean":
            valid = type(v) is bool
        else:
            valid = (isinstance(v, str) and 0 < len(v.strip()) <= field.get("maxLength", 180)
                     and ("enum" not in field or v in field["enum"])
                     and ("pattern" not in field or re.fullmatch(field["pattern"], v)))
        if not valid:
            raise ValueError("请核对参数类型和范围。")
