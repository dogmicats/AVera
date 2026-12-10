# AVera 模块地图与影片页登记表（活索引）

> 归属：开发角色按增量维护（仅更新受影响行，严禁整篇重写）。

## 1. 核心模块地图

| 路径 | 职责 |
|---|---|
| `packages/design-tokens/tokens.json` | 唯一视觉真相源（8 套官方宝石色 + `#0B0B0F` + 四层 `EdgeLight`） |
| `packages/design-tokens/assets/` | 原版 `1024×1024` 3D 蔷薇丝带 `A` 品牌图标（深底与透明前景双版本，五端共享） |
| `packages/design-tokens/generated/` | 自动生成的 `tokens.css` / `ThemeTokens.ets` / `avera_tokens.dart`（`gen_tokens.py` 强制 6 位 `#RRGGBB` 校验） |
| `packages/api-schema/` | `openapi-v1.json`、`golden/compat_golden.json`、`schemas/plugin-manifest.schema.json` |
| `server/config.py` | 冷热目录解耦、冻结常量、`cors_allowed_origins`、`trusted_proxies`、`PathMapper`、四通道 `ProxyRouter`、密钥掩码 |
| `server/context.py` | `AppContext` 装配、统一 `public_image_url()`、`sign_media_urls()`、`sign_trailer_urls()` 与每日定时热备/保洁 |
| `server/auth.py` & `server/rbac.py` | Emby 级多用户管理与 RBAC（昵称/头像/停用即刻踢下线/登录选人隐藏与外网自动隐藏/最后管理员硬保护/并发会话限制/用户自助改密）、服务端硬分库过滤与五大能力开关拦截（下载/AI+日预算/投屏/编辑元数据/并发会话）、Session Cookie + 精确 Netloc CSRF/Origin、禁 `?token=`、IP 5 错 429 |
| `server/db/schema.py` & `connection.py` | 物理双库 `catalog.db` / `user.db`（WAL + `busy_timeout=10000` + 启动 `PRAGMA quick_check`）、`user.db` v6（安全幂等 `ALTER TABLE` 兼容升级 `users` 11 项新列与 `llm_usage_log.user_id`）与升级前强制热快照保护 |
| `server/db/canonical.py` & `text_norm.py` | `canonical_key` / 多版本 / 分片解析（`-C` 永不误判 `CD3`）、四字典 CJK 归一与 `avera_rel` |
| `server/db/backup.py` | SQLite 在线热备、三类快照留存上限清理、11 类用户资产表全量可携带导入/选择性 `replace`/非破坏回滚 |
| `server/db/migrate_v3.py` | 旧版 Amane 三步无痛迁移引擎（含多库转正、`translations.db` 兼容与旧分面 ID 反查真实名称） |
| `server/providers/{fs_probe,base,local_dir,emby_jellyfin,legacy_amane}.py` | FUSE 断挂精判（`ENOTCONN(503)` vs `ENOENT(404)`）、统一 `compute_marks()`、目录 `scandir` 缓存防网盘风控与远程 Emby 封面/302 流回放 |
| `server/media/{signing,image_proxy,cloud_guard,thumbs,streaming,housekeeping}.py` | 分桶 HMAC 签名（图片 24h/6h 桶、视频 12h/1h 桶）、SSRF 防护+防盗链图片代理（`/media/asset` `/media/proxy` `/img`）、4 MiB `CloudBlockCache` 网盘防风控、三级 WebP 缩略图与 Direct Play/Remux |
| `server/network/discovery.py` | Emby 级零配置局域网自动发现（永久 `server_id`、`UDP 8781` `AVERA_DISCOVER_V1` 广播应答、标准 mDNS `_avera._tcp.local.`、免登录最小脱敏载荷与一键总闸） |
| `server/scraper/{engine,adapters,normalizer,cropper,rule_packs,affix_learner,circuit_breaker,field_registry,triage,translator,trailers,quality,organizer}.py` | M2/M3 17 源三级刮削、YuNet v3 真人脸裁图、异常收件箱、前后缀自学习、同卷 `.avera_recycle/` 智能洗版、默认关闭的刮削后本地文件整理、预告片代理与 `legacy_v1` 缓存兼容补译 |
| `server/ai/{llm_core,palette,subtitles,subtitle_providers,shorts,vision,search_and_curate}.py` | 7 道保险丝 LLM 底座（`thinking` 400 自动剥离、按去重影片计配额、多 Profile）、OKLCH 动态氛围色卡、融合双源在线字幕工作台（迅雷+JavZimu，SSRF 防护/硬字幕 `analysis_only`/异步可取消）与剧情章节/轻小说、刷一刷（秒/毫秒统一+过滤网盘）、视觉频道/衣橱/反差盲盒/异步回填/相似剧照、三维搜片（`drop_chips`/推荐词）/真每日推荐/智能与片段片单/多源演员雷达与主动巡检 |
| `server/caretaker/service.py` | 片库自治管家（7 大内置真执行任务 + 插件注册定时任务统一调度与 SLA 告警 + 夜间演员雷达巡检 + 4 态看门狗与去重 Webhook 告警 + 融合今日新片飞轮战报） |
| `server/ingest/{pipeline,pool,sniffer}.py` | 新片入库全自动四棒飞轮（持久化重启可续队列、每棒独立策略、本地物理库 10 分钟 `mtime` 差量发现与网盘防风控精准 `/notify`）、5 内置+自定义子池订阅池（每池独立 `manual_review`/`auto_push` 过滤策略与批量多选 `batch-decide` 回执）、滑卡审片、永久墓碑台账、磁力/ED2K 嗅探与 Wanted RSS |
| `server/plugins/manager.py` & `plugins-examples/` | 六槽位插件引擎（故障隔离/热重载/Schema 配置表单/隔离沙盒干跑 + 增强 `PluginHostAPI`：`ingest_pool`/`register_schedule`/`get_http_client`/`get_resources`）+ 4 款开箱示例插件 |
| `server/mcp/{server,router}.py` | 原生 AVera MCP Server（Streamable HTTP + stdio，17 工具三档 RBAC + Cookie CSRF + 高危 Dry-Run 门禁 + 4 项自然语言插件共创工具受 `AVERA_MCP_ALLOW_PLUGIN_WRITE=1` 保护） |
| `server/domains/{query_builder,discovery,media_experience,search_stats_tier,preferences_qr}.py` | M3.5/M3.5.1 统一领域层（跨库筛选与版本戳缓存/`cover_override > poster_path > temp_cover`、分面/虚拟分面/演员/合集/横幅、亮点/雪碧图/批注/剧照/封面/签名流、搜索联想真演员 ID/14 报表统计/五档天梯/6 类存储/投屏/日志轮转、云端 8 主题偏好与移动端扫码短码登录） |
| `server/api/v1/{router,m2_router,m3_router,m35_router}.py` | 完整无缺口的 `/api/v1/*` 正式契约超集 |
| `server/compat/{router,m35_compat}.py` | 覆盖 `amane-hap` 133+ 公开端点与桌面端 AI/预告片兼容的 `/api/user/*` 薄兼容层（支持 HMAC `?exp=&sig=`、`?ct=` 只读投屏与双 ID 防冲突） |
| `server/app.py` | FastAPI 工厂入口 + 受控 `CORSMiddleware` + `/img` 兼容代理 + 后台守护循环 + Web 控制台托管 |
| `apps/web/{index.html,styles.css,app.js}` & `apps/userscript/` | 暗夜玻璃 Web 控制台（公共 `renderMarkBadges`/`renderFilmCard`）与油猴伴侣脚本 |
| `tools/` | `gen_tokens.py`、`check_secrets.py`、`check_version.py`、`check_frozen.py`、`export_openapi.py`、`parallel_lock.py`、`device_gate.py`、`regress_api.py`（含 P2-4 无头媒体/Range 实拉验证）、`cleanup_local.py` |

## 2. 已登记影片渲染页面清单（`DESIGN_UI_RULES.md §2.6`）

| 端 | 页面 / 模块 | 位置 | 公共组件 | 状态 |
|---|---|---|---|---|
| Web | 控制台片库页 | `apps/web/app.js` (`#tab-libraries`) | `renderFilmCard` + `renderMarkBadges` | M1/M2 已对齐（消费服务端 `marks` + 自定义卡片展示标题） |
