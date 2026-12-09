# AUDIT_M0_M35_REMEDIATION.md — M0–M3.5 全量代码审计与 M4 准入前（M3.5.1）整改清单

> **审计基准版本**：`0.3.5-m3.5`（commit `f61c7f1`）
> **审计时间**：`2026-12-09`
> **准入判定**：**`No-Go`（暂缓直接并行切入 M4）→ 需先在主线执行 `M3.5.1` 服务端契约封板批次，清零下方 P0/P1 缺陷并重导 OpenAPI 契约后放行进入 M4（`Conditional Go`）。**
> **对照依据**：`AGENTS.md`、`docs/ROADMAP_VISION.md`、`docs/DESIGN_*.md` 及旧仓（`amane-user` / `extensions` / `amane-hap` / `amane-desktop`）真实源码。

---

## 1. 总体评估与整改原则

1. **已验证底座成色**：双库物理隔离（`catalog.db` + `user.db`）、`canonical_key` 唯一身份、17 源三级刮削与源级熔断、4 MiB 对齐 `CloudBlockCache` 网盘防风控、双源在线字幕工作台（迅雷 + JavZimu）、14 项观影统计公式（含快进/倒带/重复过滤）、五档天梯榜、6 类存储配额保护、设备锁与跨 worktree 资源锁均已真实落地。
2. **阻断 M4 的根因**：当前存在 **9 项 P0 级阻断缺陷**（跨域拦截、1h 签名断流与逐秒 `exp` 击穿全端图片缓存、裸返服务端磁盘路径与缺 `/img` 防盗链代理、便携备份 `replace` 清空 9 张用户表、`/api/v1/user/history` 不写统计采样、云端偏好写错 5 套官方主题 Key、刷一刷秒/毫秒错位 1000 倍且未滤网盘、管家 3 项内置任务与雷达轮询空转、以及桌面端强依赖的多项 AI 契约与参数不兼容）与 **11 项 P1 级高危缺陷**。若不先封板直接拉 `git worktree` 并行开发五端，五端将被迫各写脏补丁并在联调时集体返工。
3. **开发执行红线**：
   - 严禁抛弃已有验证实现重写；仅在既有模块上做精准闭合与契约对齐；
   - 凡改动前序已交付接口字段或默认行为，必须在 `CHANGELOG.md` 顶段单列 `> 影响前序版本：…` 并在交付汇报显式说明（`AGENTS.md §3.3`）；
   - `M3.5.1` 收口必须重新运行 `python tools/export_openapi.py`、同步 `docs/ai-context/{MODULE_MAP,API_CONTRACTS,CURRENT_STATE}.md`，并在 `:8780` 跑通实测冒烟与门禁脚本。

---

## 2. P0 级阻断项整改清单（进入 M4 前必须 100% 清零 · 共 9 项）

### [ ] P0-1：挂载受控 CORS 中间件，打通 Tauri 2 WebView 与前端跨源请求
- **问题位置**：[`server/app.py`](../server/app.py#L61-L75)（对照旧桌面端 `amane-desktop/src/adapters/transport.ts:229-263`）。
- **根因**：`create_app()` 未配置 `CORSMiddleware`。Tauri 2 桌面端运行于 `http://tauri.localhost`（Windows）或 `tauri://localhost`（macOS/Linux），开发态运行于 `http://localhost:5173`，携带 `Authorization: Bearer` 或 `X-AVera-CSRF` 请求 `:8780` 时触发浏览器 `OPTIONS` 预检失败。
- **整改要求**：
  1. 在 `server/config.py` 增加可配置 `cors_allowed_origins`（默认包含 `tauri://localhost`、`http://tauri.localhost`、`https://tauri.localhost`、`http://localhost:5173`、`http://127.0.0.1:5173`、`http://localhost:1420`、`http://127.0.0.1:1420`，支持环境变量追加自定义反代源；严禁在 `allow_credentials=True` 下配 `*`）。
  2. 在 `server/app.py` 挂载 `CORSMiddleware`，放行 `GET/POST/PUT/DELETE/HEAD/OPTIONS`，允许请求头 `Authorization`、`X-AVera-CSRF`、`Content-Type`、`Range`，暴露响应头 `Content-Range`、`Accept-Ranges`、`Content-Length`、`ETag`。
- **验收标准**：模拟 `Origin: http://tauri.localhost` 发起带 `Authorization` 头的 `OPTIONS` 预检与 `GET /api/v1/catalog/items` 均返回合法 `Access-Control-Allow-Origin` 且状态码 200。

### [ ] P0-2：媒体签名 URL 分桶量化与长片播放 TTL 扩容，修复满 60 分钟断流与 0% 图片缓存命中
- **问题位置**：[`server/media/signing.py`](../server/media/signing.py#L11-L25)、[`server/context.py`](../server/context.py#L215-L225)、[`server/api/v1/router.py`](../server/api/v1/router.py#L678-L679) & [`L964-L972`](../server/api/v1/router.py#L964-L972) & [`L1130-L1132`](../server/api/v1/router.py#L1130-L1132)。
- **根因**：
  1. `default_ttl_sec = 3600`（1 小时）直接用于 `play_direct` / `play_remux`，120–240 分钟正片播过 60 分钟后发起新 `Range` 请求或拖动进度条即收 `HTTP 403 Media URL signature expired` 断流。
  2. `exp = int(time.time()) + 3600` 每秒变化，导致每次刷新列表生成的缩略图 URL 全变，浏览器、鸿蒙 `ImgCache.ets`（以完整 URL 为磁盘缓存 key）与 Flutter `CachedNetworkImage` 缓存命中率归零，服务端 `ETag/304` 完全失效。
- **整改要求**：
  1. 在 `MediaSigner.signed_url(raw_url, ttl_sec=..., bucket_sec=...)` 支持过期时间向上取整分桶：图片与静态派生资产默认 `ttl_sec=86400, bucket_sec=21600`（同一 6 小时窗口内生成的 `exp` 与 `sig` 恒定不变，且至少剩余 ≥18 小时有效期）。
  2. 视频播放流（`play_direct` / `play_remux` / 预告片流）默认 `ttl_sec=43200`（12 小时，分桶 `3600` 秒）。
- **验收标准**：间隔 5 秒连续两次请求 `/api/v1/catalog/items`，同一影片返回的 `thumb_sm/thumb_md` URL 字符串逐字完全一致，二次请求带 `If-None-Match` 必返 `304`；视频流签名 `exp - now >= 39600`。

### [ ] P0-3：收口全部裸磁盘路径/无签名 401 图片路径，并补齐防盗链外链图片代理（含 `/img` 兼容）
- **问题位置**：
  - 裸吐本地文件系统路径或未代理防盗链外链：[`server/ai/vision.py`](../server/ai/vision.py#L507) & [`L560`](../server/ai/vision.py#L560) & [`L732-L739`](../server/ai/vision.py#L732-L739) & [`L777-L778`](../server/ai/vision.py#L777-L778)、[`server/ai/search_and_curate.py`](../server/ai/search_and_curate.py#L285)、[`server/domains/discovery.py`](../server/domains/discovery.py#L1042)、[`server/domains/media_experience.py`](../server/domains/media_experience.py#L865)、[`server/api/v1/router.py`](../server/api/v1/router.py#L731-L733)、[`server/compat/router.py`](../server/compat/router.py#L290-L291)。
  - `/api/v1/*` 混返无签名鉴权路径 `/api/user/*`：[`server/domains/media_experience.py`](../server/domains/media_experience.py#L165) & [`L223`](../server/domains/media_experience.py#L223) & [`L394`](../server/domains/media_experience.py#L394) & [`L926`](../server/domains/media_experience.py#L926) & [`L1009`](../server/domains/media_experience.py#L1009)、[`server/domains/discovery.py`](../server/domains/discovery.py#L1218)，而对应二进制端点 [`server/compat/m35_compat.py`](../server/compat/m35_compat.py#L497-L575) 强制 `Depends(require_user)`（跨源 `<img>` 与 CSS `background-image` 无 Bearer 头且无跨源 Cookie，必返 `401`）。
  - 缺失 `/img` 外链代理（旧鸿蒙 `Store.ets:389-391` 与旧桌面 `transport.ts:151-163` 强依赖）。
- **整改要求**：
  1. 在 `AppContext` 建立统一的公开媒体地址转换器 `public_image_url(raw_ref)`：
     - 若为本地受管文件（位于合法媒体库根目录或 `assets_dir` 下），签发分桶 HMAC 签名的 `/api/v1/media/asset?...&v=...&exp=...&sig=...`（严格复用 `resolve_local_media_path` 防目录穿越；网盘挂载库遵守 `cloud_guard` 防风控策略）；
     - 若为远程 `http(s)://` URL，签发带源站域名白名单 / SSRF 拦截（禁私网/环回/元数据 IP）、经 `ProxyRouter(scraper_proxy/site_proxy)` + 源站对应 Referer 代取并带本地磁盘缓存上限的签名代理 URL `/api/v1/media/proxy?b=<b64url>&exp=...&sig=...`，同时挂载顶层 `/img` 兼容路由（支持签名或已认证会话/投屏令牌，兼容 `?url=` 与 `?b=`）。
  2. 为 `photo`、`highlights`、`highlights/pick`、`preview/{fid}/sprite.jpg`、`tempcover`、`studio-logo` 同步提供 `/api/v1/media/...` 签名访问支持（兼容层端点同时接受 HMAC `?exp=&sig=`、`?ct=` 或常规鉴权，下发 URL 默认带分桶 HMAC 签名，确保跨源 `<img>` 零 Header 直拉必返 200）。
  3. 详情接口 `/api/v1/catalog/items/{ck}` 保留管理端只读元数据的同时，下发客户端可直接渲染的已签名 `stills`、`poster`、`fanart` URL，绝不要求客户端自己拼接服务端磁盘路径。
- **验收标准**：遍历详情、剧照扭蛋、演员剧照/写真/衣橱、视觉频道、反差盲盒、三维搜片、高光截帧、雪碧图接口返回的每一个图片 URL，使用**不带任何 Cookie 与 Authorization 头**的匿名 HTTP 客户端直接 `GET`，100% 返回 `HTTP 200` 图片字节流，且响应 JSON 中零 `/data/`、`C:\`、`F:\` 等磁盘路径残留。

### [ ] P0-4：修复便携备份导入（`BackupImportPayload` 与 Web 控制台）丢弃 9 张用户资产表的毁灭性缺陷
- **问题位置**：[`server/api/v1/router.py`](../server/api/v1/router.py#L159-L165) & [`L1269-L1281`](../server/api/v1/router.py#L1269-L1281)、[`apps/web/app.js`](../apps/web/app.js#L1193-L1201) 对照 [`server/db/backup.py`](../server/db/backup.py#L356-L379)。
- **根因**：`export_portable()` 导出 15 类资产，但 `BackupImportPayload` 与 `app.js` 仅透传 `items` 与 `tombstones`；当 `mode="replace"` 时，`backup.py:358-378` 先 `DELETE FROM` 全部 10 张表再从空字典恢复 0 条，永久清空天梯快照、批注、影评、精选截帧、AI 章节、智能片单、心动片段、演员追更与手工锁定。
- **整改要求**：
  1. 在 `BackupImportPayload` 补齐 `tier_snapshots`、`annotations`、`user_comments`、`frame_picks`、`ai_chapters`、`smart_collections`、`moment_playlists`、`radar_follows`、`meta_overrides` 及可选 `tables: list[str] | None = None`，并在 `/api/v1/backup/import` 与 `/api/user/backup/import` 完整透传给 `ctx.backups.import_portable()`。
  2. 修改 `apps/web/app.js:1193-1201`，将解析出的完整备份对象连同 `mode` / `dry_run` 原样提交，不再手写白名单截断字段。
- **验收标准**：写入全部 11 类用户表数据 → 调 `GET /api/v1/backup/export` → 清库或改库后调 `POST /api/v1/backup/import`（`mode="replace"`），断言 11 类表记录数 100% 原样恢复无一丢失。

### [ ] P0-5：`POST /api/v1/user/history` 同步接入观影统计采样（`add_play_sample`）
- **问题位置**：[`server/api/v1/router.py`](../server/api/v1/router.py#L118-L124) & [`L851-L899`](../server/api/v1/router.py#L851-L899) 对照 [`server/compat/router.py`](../server/compat/router.py#L467-L480)。
- **根因**：`/api/v1/user/history` 未接收 `local_date`/`local_hour`/`src` 且未调用 `ctx.search_stats_tier.add_play_sample()`，M4 客户端迁往 `/api/v1/*` 后 14 项观影统计报表将完全断流。
- **整改要求**：在 `HistoryUpsert` 增加可选 `local_date: str = ""`、`local_hour: int = -1`、`src: str = "app"`，在 `v1_upsert_history` 落库后同步调用 `ctx.search_stats_tier.add_play_sample()`。
- **验收标准**：仅通过 `POST /api/v1/user/history` 上报有效播放进度后，`GET /api/v1/stats/overview`、`stats/when`、`stats/heat` 立即统计出真实观影秒数。

### [ ] P0-6：云端用户偏好接口对齐 `tokens.json` 八大主题、补入 `series` 卡片元素并解耦剧照列数
- **问题位置**：[`server/domains/preferences_qr.py`](../server/domains/preferences_qr.py#L16-L70) 对照 [`packages/design-tokens/tokens.json`](../packages/design-tokens/tokens.json#L70-L175) 与 [`docs/DESIGN_UI_RULES.md`](../docs/DESIGN_UI_RULES.md#L16-L52)。
- **根因**：① 第 68 行硬编码了错误的主题名（`dusk/ocean/moss/terracotta/silver`），拒绝 `tokens.json` 正式定义的 `violet/indigo/mint/coral/graphite`；② 第 59 行 `allowed_title_fields` 漏掉 `"series"`（且未兼容 `"year"` / `"release_date"`）；③ 缺少与海报列数 `grid_columns`（`2..4`）独立记忆的剧照列数 `still_columns`（`1..4`）。
- **整改要求**：
  1. 直接从 `packages/design-tokens/tokens.json` 动态加载合法主题 Key 集合（同时对旧非法测试值回退到 `defaultTheme` `"rose"`）。
  2. `allowed_title_fields` 完整覆盖 `{"number", "title", "original_title", "actors", "release", "release_date", "year", "studio", "series"}`。
  3. 默认偏好新增 `"still_columns": 2`（校验范围 `1..4`），与 `"grid_columns": 3`（校验范围 `2..4`）严格解耦；更新 `tests/test_m35_domains_and_compat.py:468` 改测真实官方主题（如 `"indigo"`、`"amber"`、`"graphite"`）。
- **验收标准**：对 `tokens.json` 中全部 8 个 `palettes[*].key` 逐一 `PUT /api/v1/user/preferences` 均成功持久化；`series` 与 `still_columns=1..4` 可独立读写。

### [ ] P0-7：修复「刷一刷（Shorts）」秒/毫秒 1000 倍错位、过滤网盘与离线片源并补齐 `/api/v1/shorts/feed` 可播流契约
- **问题位置**：[`server/compat/m35_compat.py`](../server/compat/m35_compat.py#L133-L164)、[`server/ai/shorts.py`](../server/ai/shorts.py#L119-L214)（对照旧鸿蒙 `ShortsView.ets:23, 124-129` 与旧桌面 `ShortsPage.tsx:60-66`）。
- **根因**：
  1. 旧客户端消费 `/api/user/shorts` 的 `start` 与 `dur` 单位均为**秒**，而 `m35_compat.py:136,148-149` 下发毫秒 `start_ms`（如 `1800000`）和默认 `dur=10000`，导致播放器直接 Seek 到 500 小时处瞬间结束。
  2. `ShortsService.build_feed()` 未过滤 `source_id IS NULL`（拔盘离线）以及 `is_cloud_mount=1` / `.strm` 网盘源，高频刷片会卡死或触发网盘风控封禁；且未支持 `plib/ptag/pactor/pyear_from/pyear_to/pmin_score/pstate/pool` 挑片范围过滤。
  3. `/api/v1/shorts/feed` 未下发签名 `play_direct`、`play_remux`、`poster`、`cover`、`palette` 与主演 `actor_id` / `actor_img`。
- **整改要求**：
  1. `ShortsService.build_feed()` 默认仅选择 `is_online = 1 AND is_strm = 0` 且所属媒体库 `is_cloud_mount = 0` 的本地物理盘片源（支持可选 `allow_cloud: bool = False`），并接入与首页 Hero 自由池一致的 `plib/ptag/pactor/pyear_*/pmin_score/pstate/pool` 过滤参数。
  2. `/api/v1/shorts/feed` 每条返回同时包含明确带单位的 `start_ms`、`duration_ms`、`start_sec`、`duration_sec` 及已分桶签名的 `play_direct`、`play_remux`、`poster`、`cover`、`palette`、`actor`、`actor_id`、`actor_img`。
  3. `/api/user/shorts` 默认 `dur: int = Query(default=15, ge=5, le=60)`（兼容若传入 `>=1000` 自动折算为秒），下发 `"start": int(round(start_ms / 1000.0))` 与 `"dur": dur_sec`，补齐真实 `actor_id` 与签名 `actor_img`。
- **验收标准**：同时接入本地库与 `is_cloud_mount=1` 网盘库时，刷一刷 100% 只返回本地在线片源；`/api/user/shorts` 返回 `0 <= start < runtime` 且 `5 <= dur <= 60`（秒）；`/api/v1/shorts/feed` 返回的 `play_direct` 可直接 `Range` 拉流返回 `206`。

### [ ] P0-8：自治管家 3 个占位内置任务与夜间演员雷达轮询真实接线（红队打假收口）
- **问题位置**：[`server/caretaker/service.py`](../server/caretaker/service.py#L251-L325) & [`L678`](../server/caretaker/service.py#L678)、[`server/ai/search_and_curate.py`](../server/ai/search_and_curate.py#L852-L946)、[`server/api/v1/m35_router.py`](../server/api/v1/m35_router.py#L897-L900)、[`server/ingest/pool.py`](../server/ingest/pool.py#L27) & [`L191`](../server/ingest/pool.py#L191)。
- **根因**：
  - `subtitle_backfill`、`metadata_enrich`、`cover_polish` 三个内置任务当前仅做 `SELECT COUNT(*)` 或读盘计数，未执行任何字幕提取/下载、刮削补齐/LLM 补译或远程封面下载/人脸重裁；
  - `actor_radar_poll` 在生产代码中调用 `poll_followed_actors(pool_service=ctx.pool)` 时 `fetcher=None`，永远发现 `0` 部作品；且传入 `source_channel="radar"`（不在 `POOL_CHANNELS` 中，被降级为 `"manual_mcp"`），并错误读取 `pr.get("added")`（真实返回键为 `"inserted_new"`）。
- **整改要求**：
  1. `subtitle_backfill`：对缺字幕且非网盘挂载（`is_cloud_mount=0`）的条目，先尝试 `ffmpeg` 探测/提取内嵌文本软字幕，仍缺失的批量调用 `SubtitlePlotService` 在线双源择优入库（单轮设批上限防超时）。
  2. `metadata_enrich`：对 `pending_enrich` 条目分批调用 `ScraperEngine` 补齐缺失字段，并在预算与时间窗允许下调用 `LLMTranslator.backfill_batch()` 真实落库翻译。
  3. `cover_polish`：对仅有远程 URL 封面的条目经 `ProxyRouter` 下载落盘，对未生成 v3 人脸裁剪海报的横图调用 `SmartPosterCropper` 生成竖版海报。
  4. `poll_followed_actors`：实现默认多源演员作品抓取器（复用 `ScraperEngine` 的 JavDB / JavBus / r18 通道与熔断/代理配置按演员名拉取近期番号列表），将 `source_channel` 修正为 `"actor_radar"`，并将统计字段修正为 `int(pr.get("inserted_new") or 0)`。
- **验收标准**：在不注入任何测试 lambda 的真实运行态下，手动触发上述 4 个任务均能产生可验证的数据库/资产文件实质变更（而非仅返回统计文案）。

### [ ] P0-9：补齐 M4 多端强依赖的 AI 交互端点（`drop_chips`、剧情标签秒级聚合、视觉/章节批量回填、雷达状态覆写）并修复危险参数不兼容
- **问题位置**：[`server/ai/search_and_curate.py`](../server/ai/search_and_curate.py#L216-L302) & [`L831-L843`](../server/ai/search_and_curate.py#L831-L843)、[`server/ai/vision.py`](../server/ai/vision.py#L353-L433)、[`server/ai/subtitles.py`](../server/ai/subtitles.py)、[`server/api/v1/m3_router.py`](../server/api/v1/m3_router.py#L189-L422)、[`server/api/v1/m35_router.py`](../server/api/v1/m35_router.py#L100-L132) & [`L233-L250`](../server/api/v1/m35_router.py#L233-L250) & [`L424-L428`](../server/api/v1/m35_router.py#L424-L428) & [`L859-L870`](../server/api/v1/m35_router.py#L859-L870)（对照 `docs/DESIGN_AI_EXPERIENCE.md §2.2, §5, §6.1, §7` 与 `amane-desktop/src/api/client.ts`）。
- **整改要求**：
  1. **三维搜片 `drop_chips` 胶囊剔除**：`GET/POST /api/v1/search/smart` 接收 `drop_chips`（逗号分隔或数组），返回结构化 `parsed_chips` 列表并在用户剔除指定 chip 时跳过对应解析条件，同时补充 `/api/v1/search/recommendations` 搜索推荐词接口。
  2. **剧情标签跨片秒级直达**：新增 `GET /api/v1/ai/plot-tags` 与 `GET /api/v1/ai/plot-tags/{tag}/scenes`（聚合已拆解章节中的剧情标签、代表台词 `quote_text`、`start_ms`/`end_ms` 与签名缩略图，支持点击直跳播放秒数）。
  3. **视觉索引引擎状态/批量回填与以图搜图**：新增 `GET /api/v1/ai/vision/status`、`POST /api/v1/ai/vision/backfill`（后台异步批量索引本地非网盘剧照，带 `stop` 取消开关与进度计数）以及 `POST /api/v1/ai/stills/similar`（基于已建视觉特征/色卡哈希返回相似剧照）。
  4. **章节已拆解影片墙、后台批量拆解与 LLM 多 Profile / 雷达状态覆写**：新增 `GET /api/v1/ai/chapters`（分页列出已生成章节/故事的影片）、`POST /api/v1/ai/chapters/backfill`（后台异步批量拆解 + `stop`）、`LLMConfig` 多 Profile 保存/激活列表（`/api/v1/llm/profiles`），以及 `POST /api/v1/radar/state`（允许将折叠合集误判条目改为 `promoted_regular` 或将噪音标为 `ignored`）。
  5. **修复 4 处参数名不兼容（含缓存全删高危隐患）**：
     - `POST .../storage/clean`：同时兼容 `age_days` 与 `days`（若传入无法解析的非空 `days`/`age_days` 抛 `400`，绝不静默回退为 `None` 全量删除！）；
     - `POST .../highlights/{id}/snap`：同时支持秒 `t` 与毫秒 `ms`（当 `'ms' in body and 't' not in body` 时按 `float(body['ms']) / 1000.0` 换算）；
     - `POST .../stills/like`：同时兼容 `canonical_key | id | metadata_id` 与 `liked | like`（正确处理 `like: false` 取消点赞）；
     - `GET .../actors` 与 `GET .../facets/{kind}`：同时兼容查询参数 `search | q` 与 `sort_by | sort`。
- **验收标准**：逐一调用上述新端点与别名参数组合均通过契约单测；传 `{"key": "play", "days": 30}` 仅清理 30 天前旧块，绝不误删近期缓存文件。

---

## 3. P1 级高危功能、数据迁移与安全缺陷整改清单（共 11 项）

### [ ] P1-1：修复管家「异名演员合并」级联删空 `item_actors` 并孤立 `user.db` 演员资产
- **问题位置**：[`server/caretaker/service.py`](../server/caretaker/service.py#L200-L232)。
- **根因**：`DELETE FROM actors WHERE canonical_name = ?` 触发外键 `ON DELETE CASCADE` 删除 `item_actors` 记录却未向目标 `actor_id` 回插关联、未刷新 `catalog_fts`，也未归并 `user.db` 中 `actor_favorites`、`actor_gallery`、`actor_photos`、`radar_follows`。
- **整改要求**：删除重复演员行前，在 `catalog.db` 执行 `INSERT OR IGNORE INTO item_actors(item_id, actor_id)` 迁移作品关联并更新受影响影片的 `catalog_fts`；在 `user.db` 归并上述 4 张表的演员键（冲突项 `INSERT OR IGNORE` 后删旧键）。

### [ ] P1-2：修复旧版 V3 迁移 `translations.db` 缓存 100% 漏命中与分面星级/隐藏标签 ID 未转名称
- **问题位置**：[`server/db/migrate_v3.py`](../server/db/migrate_v3.py#L336) & [`L699-L715`](../server/db/migrate_v3.py#L699-L715)、[`server/scraper/translator.py`](../server/scraper/translator.py#L73)、[`server/domains/discovery.py`](../server/domains/discovery.py#L37-L40) & [`L250-L257`](../server/domains/discovery.py#L250-L257)。
- **根因**：① 迁移写入 `prompt_ver='legacy_v1'` 而 `translator.py` 只查 `prompt_ver='v1'`；② 旧 `user.db` 的 `facet_hidden/facet_rating` 存的是旧 `amane.db` 自增整数 `facet_id`（如 `"42"`），迁移未反查旧库转换成真实分面名称，导致与新库按名称/`crc32(kind:name)` 的查询完全失联。
- **整改要求**：① `translator.py` 查询兼容 `prompt_ver IN ('v1', 'legacy_v1')`；② `migrate_v3.py` 从旧 `amane.db` 读取 `tags/series/studios/publishers/directors` 构建 `(kind, id) -> name` 映射，将 `facet_key` 翻译为真实名称落库（并对已迁移出纯数字 `facet_key` 的库提供一次性修复辅助或兼容解析）。

### [ ] P1-3：LLM 非标 `thinking` 参数自动降级重试与回填配额按去重影片计数
- **问题位置**：[`server/ai/llm_core.py`](../server/ai/llm_core.py#L228) & [`L244-L245`](../server/ai/llm_core.py#L244-L245)。
- **根因**：默认对所有 `disable_thinking=True` 端点注入非 OpenAI 标准字段 `thinking: {"type": "disabled"}`，严格校验 Schema 的服务端返回 HTTP 400 后无剥离重试，连续 3 次误触发全局熔断；且第 228 行拿 API 调用次数 `calls`（每部片标题+简介算 2 次，失败也计）充当影片部数比对 `daily_backfill_item_limit`。
- **整改要求**：遇 HTTP 400 且请求体含 `thinking` 时自动剥离 `thinking` 重试一次（不计入熔断失败次数）并在内存标记该 `base_url+model` 不支持 `thinking`；回填池每日部数上限改为按当日成功或实际处理的去重 `canonical_key` 计数。

### [ ] P1-4：字幕工作台 4 处缺陷修复（URL 导入 SSRF、硬字幕双层重影、上传字幕列表不可见、批量任务同步阻塞）
- **问题位置**：[`server/ai/subtitles.py`](../server/ai/subtitles.py#L402-L406) & [`L822-L826`](../server/ai/subtitles.py#L822-L826) & [`L952-L962`](../server/ai/subtitles.py#L952-L962) & [`L1275-L1306`](../server/ai/subtitles.py#L1275-L1306)。
- **整改要求**：
  1. `import_subtitle_url`：校验目标 URL（并禁用自动跨域跳转到私网，或逐跳校验 DNS 解析后的 IP）严禁访问环回/局域网/链路本地元数据地址（`127.0.0.0/8`、`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`、`169.254.0.0/16`、`::1`），请求统一走 `ProxyRouter` 并限制响应体大小（如 `<= 5 MiB`）。
  2. `_store_cached_subtitle`：若关联影片片源带有内嵌中字硬字幕标记（`-C` / `version_tags` 含 `中字` 且 `has_external_sub=0`），自动将新抓取字幕默认设为 `analysis_only=1`（仅供章节拆解与轻小说使用，播放器默认不自动挂载，防双层字幕重影；用户手动点选切换时仍可挂载）。
  3. `save_uploaded_subtitle`：改为 `INSERT OR REPLACE INTO subtitle_owned` 并同步写入 `subtitle_item`，使播放页 `list_item_subtitles()` 立即可见。
  4. `auto_create_task`：改为后台线程异步执行，支持最多 200 部排队而 HTTP 接口立即返回 `task_id`，并在每部循环前检查 `active` 标志使 `auto_cancel_task` 真正生效。

### [ ] P1-5：加固登录防爆破 IP 识别、过期计数重置与只读范围令牌（`mcp:read` / `userscript`）权限边界
- **问题位置**：[`server/api/v1/router.py`](../server/api/v1/router.py#L35-L49)、[`server/auth.py`](../server/auth.py#L98-L116) & [`L316-L323`](../server/auth.py#L316-L323)。
- **整改要求**：
  1. `client_ip_of`：默认只取 `request.client.host`；仅当直连对端位于显式配置的受信任反代 IP/网段（`trusted_proxies`，如本机 `127.0.0.1`/`::1` 或容器网关）时才解析 `X-Forwarded-For`。
  2. `record_login_failure`：若上一轮 `locked_until` 已过期（或距 `last_failed_at` 已超过 `LOGIN_LOCKOUT_SECONDS`），先将 `fail_count` 重置为 `1` 再累计，避免历史锁定过的 IP 今后单次输错即瞬锁 15 分钟。
  3. 范围令牌最小权限校验：在 `authenticate_request` 中强制约束 `scope == "mcp:read"` 仅能访问 `/mcp`（只读工具）或只读 `GET/HEAD` 接口；`scope == "userscript"` 仅能访问 `/api/v1/catalog/check-batch`、`/api/v1/pool/import-batch` 与 `/api/v1/capabilities`，调用其他用户写接口一律返 `403`。

### [ ] P1-6：油猴伴侣 `POST /api/v1/catalog/check-batch` 补齐服务端统一 `marks` 字段
- **问题位置**：[`server/api/v1/router.py`](../server/api/v1/router.py#L813-L819) 对照 [`apps/userscript/avera-companion.user.js`](../apps/userscript/avera-companion.user.js#L139-L141)。
- **整改要求**：查询 `catalog_sources.has_external_sub` 并调用 `compute_marks()`，在 `check-batch` 每个命中项中返回标准 `"marks"` 数组（遵守 `docs/DESIGN_UI_RULES.md §2.2`）。

### [ ] P1-7：将仅挂在 `/api/user/*` 的 20+ 条字幕工作台/投屏/搜索端点全量补齐至 `/api/v1/*`（并按需补齐 `/api/user/*` AI 薄转发）
- **问题位置**：[`server/compat/m35_compat.py`](../server/compat/m35_compat.py#L692-L702) & [`L812-L995`](../server/compat/m35_compat.py#L812-L995) & [`L1031-L1060`](../server/compat/m35_compat.py#L1031-L1060) & [`L1249-L1302`](../server/compat/m35_compat.py#L1249-L1302) 对照 [`server/api/v1/m35_router.py`](../server/api/v1/m35_router.py)。
- **整改要求**：在 `/api/v1` 补齐 `facet-gif/{kind}/{key}`、`cast/link`、`cast/cover/{canonical_key}`、`search/misses`（GET/DELETE）、`search/expand`、`subtitles/captcha`（GET/POST）、`subtitles/auto`、`subtitles/auto/tasks`、`subtitles/auto/task`、`subtitles/auto/task/cancel`、`subtitles/owned`（GET/DELETE）、`subtitles/queue/set`、`subtitles/queue/clear-dead`、`subtitles/queue/match`、`subtitles/queue/confirm`、`subtitles/versions`、`subtitles/local`、`subtitles/import`、`subtitles/url`、`subtitles/choice`（GET/PUT）、`subtitle/{sid}`（GET/HEAD，支持 HMAC 签名与 `?ct=` 投屏令牌），确保 `/api/v1/*` 成为完整无缺口的正式契约超集；同时在 `m35_compat.py` 为桌面端旧路径补上 M3 AI 薄转发别名，便于新旧端对照验收。

### [ ] P1-8：`UnifiedQueryBuilder` 列表卡片合并 `cover_override` 与 `temp_cover` 兜底
- **问题位置**：[`server/domains/query_builder.py`](../server/domains/query_builder.py#L859-L883)。
- **整改要求**：对当前分页结果集批量预取 `user.db` 的 `cover_override` 与无海报项的 `temp_cover`，按 `cover_override > poster_path > temp_cover` 优先级签发卡片封面 URL（手工换封面后带更新时间版本戳破客户端图片缓存）。

### [ ] P1-9：同步 `docs/ai-context/` 活索引并在切出 M4 `git worktree` 前固化工作区 8 份设计总纲
- **问题位置**：[`docs/ai-context/MODULE_MAP.md`](../docs/ai-context/MODULE_MAP.md)、[`docs/ai-context/API_CONTRACTS.md`](../docs/ai-context/API_CONTRACTS.md) 及工作区未提交的 `AGENTS.md` / `docs/*.md`。
- **整改要求**：更新 `MODULE_MAP.md` 与 `API_CONTRACTS.md` 以完整反映 M3/M3.5/M3.5.1 的 `server/ai/`、`server/caretaker/`、`server/domains/`、`server/compat/` 模块与最新 OpenAPI 路径数；经用户/统筹确认后将工作区 8 份规范文档先行提交入 `main`，防止后续 M4 子 `worktree` 检出旧版 `HEAD` 漏读规范。

### [ ] P1-10：预告片代理流支持 HMAC 签名并在 `/api/v1` 与 `/api/user` 详情接口闭环
- **问题位置**：[`server/api/v1/m2_router.py`](../server/api/v1/m2_router.py#L436-L445)、[`server/api/v1/router.py`](../server/api/v1/router.py#L748)、[`server/compat/router.py`](../server/compat/router.py#L252-L315)。
- **整改要求**：当 `trailers_enabled=True` 时，`/api/v1/media/trailer/{canonical_key}` 支持 `MediaSigner` HMAC `?exp=&sig=` 免 Header 校验，`/api/v1/catalog/items/{ck}` 与 `/api/user/item/{id}` 统一下发指向该签名代理端点的 `trailers` 列表（保留原始外链在独立诊断字段中备查），并在 `m35_compat.py` 补齐 `/api/user/trailer/{mid}` 与 `/api/user/trailers` 盲盒接口。

### [ ] P1-11：修复搜索联想（`suggest`）演员 `crc32` 假 ID 导致跳转 404，并补齐鸿蒙兼容层 `libraries[].count`、`reason_kind` 与 `rows`
- **问题位置**：[`server/domains/search_stats_tier.py`](../server/domains/search_stats_tier.py#L335-L345)、[`server/compat/router.py`](../server/compat/router.py#L114-L142) & [`L153-L156`](../server/compat/router.py#L153-L156) & [`L208-L225`](../server/compat/router.py#L208-L225)（对照旧鸿蒙 `Safe.ets:79-83, 367-450`）。
- **根因**：① `suggest()` 对演员返回了 `crc32` 哈希而非 `actors.id`，客户端点击联想演员跳 `/actors/{id}` 必报 `404`；且返回 `via_alias` 而非 `Safe.ets:448` 读取的 `alias`，缺 `image`/`gender`。② `/api/user/config`、`/api/user/libraries`、`/api/user/home` 的 `libraries` 漏了 `"count"`（鸿蒙显示 `0 部`），`/api/user/config` 漏了 `"image_token": ""`，`/api/user/home` 的 `recommend` 输出 `"reason"` 而非 `"reason_kind"`，且漏了按媒体库分栏的 `"rows"`。
- **整改要求**：`suggest()` 在 `ekind == "actor"` 时查询 `actors` 表返回真实主键 `id`、`gender` 与签名头像 `image`，并同时输出 `alias` 与 `via_alias`；在 `compat_config` / `compat_libraries` / `compat_home` 补齐每个库的在线/总影片数 `count`、`image_token: ""`、`reason_kind` 及各媒体库最新影片横栏 `rows`。

---

## 4. P2 级性能与工程加固项（建议在 M3.5.1 一并顺手收口 · 共 4 项）

- [ ] **P2-1：消除 `query_items()` 与 `suggest()` 的无条件全表扫描**（[`server/domains/query_builder.py`](../server/domains/query_builder.py#L470-L506)、[`server/domains/search_stats_tier.py`](../server/domains/search_stats_tier.py#L268-L295)）：优先通过 SQLite 索引/`catalog_fts`/`item_actors` 下推过滤，或维护基于片库更新版本戳自动失效的进程内轻量已解析字典缓存，保障万级片库高频打字联想与抽屉筛选低延迟。
- [ ] **P2-2：`crash-reports.log` 增加文件体积上限轮转**（[`server/domains/search_stats_tier.py`](../server/domains/search_stats_tier.py#L1784-L1791)）：限制单文件上限（如 `5 MiB`，超限原子轮转为 `.1`），严格落实 `AGENTS.md §4.5`「凡落盘必带上限清理」。
- [ ] **P2-3：`tools/gen_tokens.py` 增加调色板 Hex 位数校验**（[`tools/gen_tokens.py`](../tools/gen_tokens.py#L21-L28)）：强制断言 `palettes[*]` 色值为 6 位 `#RRGGBB`（或显式处理 `#AARRGGBB -> rgba()`），防止 CSS 与 ArkTS/Dart 的 8 位 Hex 透明度字节序反转。
- [ ] **P2-4：`tools/regress_api.py` 增加「返回媒体 URL 无 Header 直拉 200/206」端到端校验**（[`tools/regress_api.py`](../tools/regress_api.py#L163-L193)）：从首页、详情、剧照扭蛋、刷一刷、高光截帧接口抽取返回的媒体 URL，以无 `Authorization`/无 Cookie 客户端实拉断言 `200/206`，永久锁死裸磁盘路径与跨源 401 回归。

---

## 5. `M3.5.1` 封板放行门禁（全部打钩后正式开启 M4）

1. [ ] 上述 **9 项 P0** 与 **11 项 P1** 全部修复并补齐针对性非 Mock 回归单测，`pytest` 全绿。
2. [ ] 运行 `python tools/export_openapi.py` 更新 `packages/api-schema/openapi-v1.json`，确认新增 `/api/v1/*` 路由全部入表。
3. [ ] 运行 `python tools/check_secrets.py --all`、`python tools/gen_tokens.py --check`、`python tools/check_version.py`、`python tools/check_frozen.py` 四大门禁全绿。
4. [ ] 在独立沙盒 `:8780` 实跑 `python tools/regress_api.py --all`（含无 Header 直拉图片与视频 `Range` 流校验）达到 `FAIL 0`。
5. [ ] 更新 `CHANGELOG.md`（若修改前序字段/默认行为须单列 `> 影响前序版本：…`）、`CHANGELOG.user.md`、`docs/ai-context/{MODULE_MAP,API_CONTRACTS,CURRENT_STATE}.md`，并将工作区规范文档与 `M3.5.1` 基线统一提交入 `main`，随后方可切出 `git worktree` 启动 M4 五端并行开发。
