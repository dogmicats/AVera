# AVera 全端性能整改最终落地指导方案（v1.0.2）

> **状态**：已完成独立架构审计与去冗余定型（基线 `daily` `0f263223d642171bf6f213cf1efd25a2f3d98b29`）。本文替代早期草案，作为 **v1.0.2** 前后端协同实施与验收的唯一指导版本。
>
> **分工**：后端（`server/` 与对应 `tests/`）由 Codex CLI 主责实施；前端（`apps/web/`、`apps/mobile/`、`apps/harmony/`、`apps/desktop/` 及文档）由 Gemini Neon 主责实施；验收全部通过后合入 `main` 并发布 `v1.0.2`。

---

## 0. 独立审计结论：砍掉什么，保留什么

原两轮审计稿的问题定位非常扎实（实测数据和 01–16 源码行号准确），但整改方案带有典型的过度基建倾向，如果照搬会把 10 个明确单点病根做成跨季度的复杂系统工程。本终版严格按 `AGENTS.md §5.0` 的「又快又好」原则裁定：

### 明确砍掉的过度设计（本版不做）

1. **不做「服务端有状态多通道游标协议 + 已发页冻结 + 能力协商」**
   - 原文 §3.3 为修网页搜索第 2 页重复（Bug #06）造了一整套服务端会话状态机。
   - **真相**：AVera 是单机自托管应用。分页重复纯属前端把 `browse(36)` 与 `smart(36)` 拼成 72 条后，下一页仍按 `offset=36` 拉 `browse` 所致。在前端把 `browse` 分页偏移与补充结果去重拆清、并禁止迟到结果强行归顶，几十行即可彻底根治，零协议破坏、完美兼容所有旧客户端。
2. **不做「异步变更日志队列 + 断点回填守护进程 + 原子切换代次 + 影子旁路双算 + 7 个灰度开关」**
   - 原文 §4.1/4.2/8/9 为 10 万行 SQLite 库套上了分布式搜索引擎的运维框架，反而引入最终一致性脏读、回填卡死和 7 套开关组合爆炸风险。
   - **真相**：10 万行在 SQLite 里仅几十 MB。14.42 秒的根因是「单次搜索触发 3 套独立全表扫描 + `user.db-wal` 整文件 mtime 误失效 + `tags_json != '[]'` 扫全库 + 无取消机制 + 翻页未缓存有序 ID」。直接用 **SQLite 索引快速召回 + 原规则精判 + 精确表级失效 + 有界结果缓存**，天然强一致、零后台守护进程、零双算开销。
3. **不做「全局优先级任务调度器 + 订阅者引用计数取消框架 + T0–T4 全链路匿名埋点系统」**
   - 客户端用原生 `AbortController` / 取消令牌真正中断过时 HTTP 请求，服务端轻量化快路径（精确编号/联想/统计不触发全库快照）自然不再互相堵塞，无需在 FastAPI 上手写一层调度器与遥测框架。
4. **不做「30 万部增长曲线 × 100 样本 × 20 次冷重启」的过度验收台账**
   - 改为可复现的自动化正确性回归 + 大库基准前后对账 + 真实浏览器端到端实测 + 全端构建/单测门禁。

### 必须保留的红线（绝不妥协）

- **搜索准确性零妥协**：索引/SQL 预筛只负责生成完备候选集，最终匹配、排序、别名、简繁/日文归一化、前导零变体、个人覆盖（`meta_override`）、多库交集、同源条件与 RBAC 权限过滤全部沿用现有权威判定逻辑。无法证明完备的查询条件自动回退既有完整路径。
- **隐私与权限零泄露**：所有缓存键必须带账号/权限域或仅缓存纯公共不可变投影，撤权与隐私隐藏立即生效；不碰冻结的播放内核、流代理与玻璃播控。
- **功能零缩水**：不缩窄搜索范围、不降画质、不砍功能、不移除原有入口和默认行为。

---

## 1. 基线证据摘要（来自 `daily` `0f263223`）

| 场景 | 基线实测 | 核心根因 |
|---|---|---|
| 10 万部浏览器搜精确编号 | **14.42 秒**（普通 14.1s + 综合 11.6s + 联想 8s 中止） | 单次搜索并行触发 3 套独立 10 万行全表快照（`query_builder` / `retrieval` / `search_stats_tier`），英数编号无预筛逐条遍历，预热同时抢资源 |
| 2 万部写搜索历史后查剧情/剧照 | **272ms → 967ms**（每次重读两张整表） | `retrieval.py` 把 `user.db` / `user.db-wal` 文件 mtime 放进缓存键，任何无关表写入都清空 `still_attrs` 与 `media_chapters` 缓存 |
| 2 万部改 1 条片源 `is_online` 后重搜 | **2.24 秒**（首页 7ms → 955ms） | `catalog_sources` 任意单行变化直接作废整份全库快照、联想快照与首页缓存 |
| 10 万部连续翻页（已预热） | **339–997ms / 页**（中位 428ms） | `query_builder._results` 缓存键含 `offset`，每翻一页重复对全量命中排序与剧集折叠 |
| 网页搜索第 2 页（198 部样本） | 第 1 页 1–72，第 2 页 **37–72 重复** | 前端合并 `browse(36)` + `smart` 后，翻页仍按 `offset + 36` 请求 `browse`，且晚到结果会 `scrollTo(0, 0)` |
| 10 万部浏览器首页冷开 | **6.47 秒**（配置串行 1.08s + 首页 5.75s） | 启动瀑布串行等待；`compat/config` 无缓存全表扫；`library_item_counts()` 触发全库快照；`daily_snapshot` 再做第 4 次全表扫；首页仅缓存 1 组 `qp` |
| 卡片动态封面探测 | 48 张卡 **192 次**路径 `stat()` | 每张卡同步查 4 个候选文件路径，无目录缓存 |
| 详情页相似影片 | 2 万部 **401–667ms**（10 万部更慢） | `discovery.py:3374` 的 `tags_json != '[]'` 导致只要有标签就全表扫所有带标签影片并逐条 `json.loads` |
| 详情首屏与客户端阻塞 | Flutter 详情等相似推荐；登录后并发初始化全部 Tab；鸿蒙搜索等实体联想、统计页并发 12 请求 | 客户端未按首屏主体与附加区拆解、未使用惰性挂载与请求取消 |

---

## 2. 最终落地实施清单

### A. 后端实施清单（Codex CLI 主责，限定 `server/` 与 `tests/`）

按收益从高到低拆成 8 项独立、可单测验证的手术级改动，全部保持现有 HTTP 路由与返回契约向后兼容：

#### B1. 精确编号与关键词快速候选召回（治 #01、#02）
- **文件**：`server/domains/query_builder.py`、`server/domains/keyword.py`、`server/db/catalog_schema.py`（或现有迁移入口）
- **改法**：
  1. 在 `catalog_items` 或派生轻索引中提供轻量归一化编号索引（或在 `catalog_db` 建同步维护的编号规范索引表 / 内存按需加载的轻量 `(id, number_compact)` 索引，优先 SQLite 索引表 + 写路径同步更新 / 触发器维护，确保进程重启后冷态首搜同样 < 50ms 且无需扫全表）。
  2. 当 `query_items` 收到纯编号/单编号类关键词（能用 `code_search_variants` 生成完备紧凑编号集合，且无复杂个人覆盖冲突）时：
     - 先用 SQLite 索引（+ `meta_override` 中该用户自定义了 `number`/文本的少量 `canonical_key` 并集）直接拿到精确/前缀候选 ID；
     - 仅加载这些候选行及其 `catalog_sources` / `item_actors`（复用已有的 `focus` 或 `WHERE id IN (...)` 轻量路径），再走 **完全相同的** `KeywordMatch`、权限、筛选、个人覆盖与排序逻辑！
     - 这样冷启动首次精确编号搜索 **完全跳过 10 万行 `_catalog_snapshot` 构建**。
  3. 一般关键词搜索继续在快照内做预筛优化：补齐英数/ASCII 子串预筛（不再只对纯中日汉字启用 `spellings`），避免冷态对 10 万行无差别构造 `_keywords` 元组；同时优化 `keyword.py` 热点分配。

#### B2. 证据缓存精确表级失效，停止被无关写入击穿（治 #03）
- **文件**：`server/ai/retrieval.py`
- **改法**：
  - 移除 `_cached_blobs()` 对 `os.stat(user.db)` / `user.db-wal` 的粗粒度依赖（写 `search_history`/`history`/`favorites` 会改 WAL 文件，导致 `still_attrs` 和 `media_chapters` 每次都被清空重读）。
  - 改为轻量的**表级内容指纹**（例如同进程 `db.version(table)` + 跨进程检测仅在 `PRAGMA data_version` 变化时查询一次 `SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(MAX(updated_at), '') FROM <table>`），耗时 < 0.2ms，既保留跨进程一致性，又彻底杜绝写搜索历史/收藏/播放进度击穿剧情与剧照缓存。

#### B3. 窄化失效范围 + 单条片源变更局部修补（治 #04）
- **文件**：`server/domains/query_builder.py`、`server/domains/search_stats_tier.py`、`server/ingest/inventory.py`
- **改法**：
  1. 区分“全库结构变动”与“单条片源在线态/单条元数据变动”：当 `heal_item_offline_sources` 或单条 `is_online` 变更时，提供定向局部修补钩子（或在 `_catalog_snapshot` 命中时只增量刷新变更的 `item_id` 的 `src_info`），禁止一次单条片源上线/离线清空整份 10 万行快照和联想快照。
  2. `_catalog_ver_token()` 按查询实际用到的条件拆分依赖表（例如不按收藏/评分/历史/剧照筛选或排序的普通浏览，不受无关表写入影响）。
  3. 联想 `_suggest_snapshot()` 与 `query_builder` 共享轻量数据源或避免在冷搜精确编号时同步扫描全库 10 万行 `actors_json`/`tags_json`（按需仅查所需类型：当请求 `types=actor,tag,series,studio,director` 不含 `film` 时，跳过构建 10 万条 `films` 列表！）。

#### B4. 翻页缓存有序折叠结果，消除重复全量排序（治 #08）
- **文件**：`server/domains/query_builder.py`
- **改法**：
  - 将 `self._results` 的核心缓存拆为两层（或新增有界有序结果缓存，如 `TTLCache(60, 64)`）：
    - 缓存键 **不含 `offset` 和 `limit`**，仅存排序 + 剧集折叠后的轻量有序列表（`item_id`、`rel_rank`、`match_reasons`、`series_meta`、`total`）；
    - 请求任意页 `[offset : offset + limit]` 时直接切片，只对当页 48 条批量加载 `overrides` / `collections` / `history` / `live_cover` 并装配卡片。
  - 确保随机排序带 `random_seed` 时同种子翻页完全稳定；权限/过滤依赖表变更时照常失效。

#### B5. 相似影片改为真实倒排召回，根除 `tags_json != '[]'` 全表扫（治 #15）
- **文件**：`server/domains/discovery.py`
- **改法**：
  - 彻底删除 `if base_tags: filters.append("tags_json != '[]'")` 这种全表扫描写法。
  - 改为版本化的轻量内存倒排索引（按 `catalog_items` 版本构建一次，缓存 `tag -> tuple[item_id, ...]`、`actor -> ...`、`series -> ...`、`studio -> ...`、`year -> ...` 及每条影片的精简打分元信息），求候选并集后**严格按原公式 `40*series + 12*actors + 3*tags + 6*studio + 2*year` 与 `(score, release_date, id)` 降序决胜**，再只对 Top `limit` 条补完整卡片与权限过滤。
  - 保持与旧算法 100% 逐条一致的结果与顺序（含仅有 `actors_json` 无 `item_actors` 的旧记录）。

#### B6. 首页、配置与媒体库计数瘦身（治 #07、#09）
- **文件**：`server/compat/router.py`、`server/domains/query_builder.py`、`server/ai/search_and_curate.py`
- **改法**：
  1. `query_builder.library_item_counts()`：实体库直接走 SQL `SELECT library_key, COUNT(DISTINCT item_id) FROM catalog_sources GROUP BY library_key`（配合版本号缓存），仅当存在虚拟库时才计算虚拟库计数，不再为了列表数字去建 10 万条全库快照。
  2. `compat/config`：按 `(allowed_libs, hidden_scope, catalog_version)` 做短时有界缓存，不再每次启动/刷新全表扫 `catalog_sources` + `catalog_items`。
  3. `compat/home` 缓存 `_home_snapshot_cache`：从“每权限域仅留 1 份 `qp`”改为有界 LRU（如最多 32 份 `(cache_key, qp_tuple)`），避免切一次筛选参数互相挤掉。
  4. `search_and_curate._daily_snapshot()`：拆分**跨用户共享的只读目录特征缓存**（按 `catalog_items` 版本缓存一次）与**每用户轻量个人状态**（`favorites`/`history`/`ratings`/`personal_works`），避免 `build_daily_recommendations` 和 `build_daily_decks` 对整库反复 `copy.deepcopy` 或重读；去除无必要的整库深拷贝。

#### B7. 动态封面目录缓存，消灭每页 192 次 `stat()`（治 #11）
- **文件**：`server/media/live_portrait.py`、`server/domains/query_builder.py`
- **改法**：
  - 为 `assets/live_covers` 维护带短 TTL（或目录 `mtime_ns` 校验 + 生成/删除时主动失效）的已存在文件索引 `dict[(item_id, wide), Path]`；卡片装配时 O(1) 内存查找，零无谓文件系统 `stat()`，同时在生成/替换/删除动态封面时立即失效保证新鲜度。

#### B8. 详情接口解耦同步磁盘探测 & 统计并发合并（治 #14、统计补充）
- **文件**：`server/compat/router.py`、`server/api/v1/router.py`、`server/ingest/inventory.py`、`server/domains/search_stats_tier.py`
- **改法**：
  1. `heal_item_offline_sources(ctx, item_id)`：增加每条目短冷却（如 30s 内已核验且未变更则跳过）及同条目单飞去重，避免详情页和悬停/刷新重复同步阻塞探测离线挂载路径；仅在播放前或用户主动核对时强制实测。
  2. `search_stats_tier` 统计重建增加同代单飞锁（single-flight），避免鸿蒙/前端同时请求多个报表接口时在缓存失效瞬间并发重复重建同一份统计快照。

---

### B. 前端与多端实施清单（Gemini Neon 主责，限定 `apps/` 与 `docs/`）

#### F1. Web 搜索体验根治：真取消、修分页重复、不归顶、分阶段响应（治 #01、#05、#06、#12）
- **文件**：`apps/web/src/components/overlays/GlobalOverlays.tsx`、`apps/web/src/api/client.ts`、`apps/web/src/adapters/transport.ts`
- **改法**：
  1. **真正取消过时请求**：给 `transport.request`、`fetchBrowse`、`runSmartSearch`、`fetchSearchSuggest`、`fetchSearchExpand` 透传 `AbortSignal`。输入变化、提交新词、关闭搜索浮层时立刻 `abort()` 上一轮未完成请求。
  2. **禁止失败/取消后的二次风暴**：`fetchSearchSuggest` 捕获 `AbortError` 时直接静默退出，**绝不再自动降级重发 `types=film`**。
  3. **彻底修复分页重复（Bug #06）**：
     - 普通关键词分页固定按 `browse` 的真实分页偏移前进（第 1 页 `offset=0`，第 2 页 `offset=36`...）；
     - 第 1 页后台并入的 `smart` 补充影片单独归类去重展示（或保留独立 `smartExtraMovies` 集合，不污染 `browse` 的 `offset` 和 `total` 计算）；翻到第 2 页及以上时排除第 1 页已通过补充通道展示过的 ID，确保 198 部样本零重复、零遗漏、页码范围准确！
  4. **禁止迟到结果重置滚动条**：当 `browse` 已经渲染且用户已开始浏览/滚动时，`smart` 补充结果到达后静默更新标签计数与补充条目，**不再强制 `resultsPane.current?.scrollTo(0, 0)`**。
  5. **零命中清晰分阶段状态**：当 `browse` 返回 0 条但 `smart` 仍在查找时，立即解除全屏阻塞并展示「片名和编号暂无匹配，正在查找剧情与剧照…」且允许用户继续输入/点选实体联想；待 `smart` 也确认 0 命中后再显示最终无结果。

#### F2. Web 启动、路由预热与列表局部更新（治 #07、#08、#10）
- **文件**：`apps/web/src/api/warmRoutes.ts`、`apps/web/src/state/appStore.tsx`、`apps/web/src/pages/LibraryPage.tsx`
- **改法**：
  1. **对齐预热参数**：`warmRoutes.ts` 预热 `/library` 时补齐 `seriesCollapse: true`（与 `LibraryPage.tsx` 默认参数完全一致），让预热真正命中缓存而不是白算一遍不同条件！
  2. **预热主动让行**：引入轻量的全局忙闲信号（搜索浮层打开或正在查询时跳过首页 2.2s 自动预热）；移除 `warmRoutes.ts` 在非 Demo 模式下对 `['item', id]` 的无效悬停预取（因为 `DetailPage.tsx` 为安全撤权校验使用独立 visit key 且 `refetchOnMount: 'always'`，旧预取 100% 浪费请求）。
  3. **缩短启动串行瀑布**：`appStore.tsx` 连接验证拿到 `me` 后立刻标记已连接并并行拉取 `fetchClientConfig()` 与 `hydrateCloudPrefs()`（先写入 React Query 缓存），不让整页首页干等 `client-config` 串行返回。
  4. **片库快捷收藏/评分局部更新**：`LibraryPage.tsx` 在未按收藏/评分筛选或排序时，优先通过 `qc.setQueriesData` 局部更新当前卡片状态，不再整组失效已滚过的全部无限滚动分页。

#### F3. Windows / macOS 桌面端传输层检查（第一轮补充 · 桌面）
- **文件**：`apps/desktop/src-tauri/src/http_client.rs`
- **改法**：确认仅改文本请求安全项或评估风险——`http_client.rs` 使用零额外 crate 的标准库 `TcpStream`（保持无额外第三方许可证变更与零冻结代理风险），不盲目引入新 Rust 依赖；核对现有测试通过即可，若引入 gzip/keep-alive 须留作独立评估项，不在本次补丁引入额外传输协议风险。

#### F4. Flutter 客户端改造（Android / iOS / iPadOS，治 #13、#14、#16）
- **文件**：`apps/mobile/lib/pages/app_shell.dart`、`apps/mobile/lib/pages/detail_page.dart`、`apps/mobile/lib/pages/discover_page.dart`、`apps/mobile/lib/pages/library_page.dart`
- **改法**：
  1. **Tab 惰性挂载**：`app_shell.dart` 保留 `IndexedStack` 切换状态，但仅在某个 Tab 首次被访问时实例化对应页面（启动只挂载首页，不再同时并发拉取首页 + 片库 + 演员 + 横幅）。
  2. **详情主体零阻塞**：`detail_page.dart` 不再用 `Future.wait` 把 `getItemDetail` 与 `getSimilarItems`/`getChapters`/`getExperienceCapabilities` 绑死在一起——主体到达立刻渲染可操作，章节/相似推荐/能力异步独立回填。
  3. **列表视口虚拟化**：检查 `discover_page.dart` / `library_page.dart` 中的 `shrinkWrap: true` 网格，改为 `CustomScrollView` + `SliverGrid` 按视口懒构建，消除长列表翻页卡顿。

#### F5. HarmonyOS 客户端改造（治 #12、#13、统计补充）
- **文件**：`apps/harmony/entry/src/main/ets/pages/SearchPage.ets`、`HomeTab.ets`、`StatsPage.ets`
- **改法**：
  1. **搜索独立呈现**：`SearchPage.ets` 在 `filmTask` 返回后立即展示影片结果并解除 `loading`（不再阻塞等待 `entTask` 完成），实体联想到达后独立更新顶部实体条；离开页面时递增 `seq` 阻止旧响应回写。
  2. **首页避免重复整包拉取**：`HomeTab.ets` 不在缺少 `library_stats` 时再次请求完整 `/home`。
  3. **统计页分批加载**：`StatsPage.ets` 先加载核心概览，再分批触发次要图表请求，配合后端单飞锁彻底消除冷态统计风暴。

---

## 3. v1.0.2 验收门槛（实证放行）

1. **后端自动化与正确性回归**：
   - 全套既有检索/首页/缓存/权限测试全部绿灯（`test_keyword_search.py`、`test_leading_zero_code_search.py`、`test_spoken_search.py`、`test_qa27_search.py`、`test_catalog_visibility.py`、`test_home_startup_cache.py`、`test_daily_recommendations_rotation.py` 等）；
   - 新增针对 B1–B8 的精准单测（精确编号零全表重建、写历史不击穿 `still_attrs`/`media_chapters`、单条 `is_online` 局部更新、翻页命中排序缓存、相似影片与原公式 100% 逐条一致、动态封面目录缓存失效、权限撤权零泄露）。
2. **大库前后基准对账**：
   - 在隔离合成库（2 万部加强库 + 10 万部片库）上运行基准脚本，记录改前 vs 改后的冷/热耗时对比（精确编号、换词、翻页、写历史后综合检索、单条片源更新后重搜、相似影片、首页冷热）。
3. **前端与多端构建/单测 + 真实浏览器端到端**：
   - `apps/web`: `npm run typecheck` + `npm run build` 绿灯；
   - `apps/mobile`: `flutter test` 绿灯（如本机具备 SDK）；
   - `apps/harmony`: `node --test apps/harmony/tests/*.test.cjs` 绿灯；
   - `apps/desktop`: `cargo test --lib` 绿灯（如本机具备 Rust）；
   - 真实浏览器启动隔离后端，走通「首页 → 搜精确编号 → 连续换词 → 多页翻页验证零重复 → 进详情 → 快捷收藏 → 返回」，确认无报错、无重复页、无强制归顶。
4. **工程门禁全绿**：
   - `check_version.py --release`、`check_secrets.py --all`、`check_frozen.py`、`check_mcp_surface.py`、`export_openapi.py --check`、`gen_tokens.py --check`、`publishing/check.py`。

---

## 4. 源码问题定位索引（沿用基线 01–16 编号）

| 编号 | 问题现象 | 原实现定位 | 本版对应项 |
|---|---|---|---|
| 01 | 默认网页搜索并行触发三套全库数据准备 | `GlobalOverlays.tsx:390–479`、`retrieval.py:292–324`、`search_stats_tier.py:157–239` | B1、B3、F1 |
| 02 | 英数编号无预筛逐条遍历，换编号仍遍历 | `keyword.py:44–118`、`query_builder.py:790–830,1266–1343` | B1 |
| 03 | 写历史导致 `user.db-wal` 变化击穿剧情/剧照缓存 | `retrieval.py:235–290` | B2 |
| 04 | 单条片源变化清空全库、联想与首页缓存 | `query_builder.py:272–274,327–350`、`inventory.py:208–228` | B3 |
| 05 | 换词/关窗仅丢弃 JS 返回值未中断请求；联想超时降级再查影片 | `GlobalOverlays.tsx:315–380`、`client.ts:1943–1997`、`SearchPage.ets:661–664` | F1、F5 |
| 06 | 网页搜索第 1 页合并 72 条、第 2 页重复 37–72；晚到强行归顶 | `GlobalOverlays.tsx:464–553,925–932` | F1 |
| 07 | 首页串行等待、配置无缓存、推荐深拷贝、`qp` 单槽缓存 | `compat/router.py:275–377,549–666`、`search_and_curate.py:510–555`、`appStore.tsx:495–534` | B6、F2 |
| 08 | 翻页重复全量排序折叠；快捷收藏整组失效分页 | `query_builder.py:393–461,1634–1748`、`LibraryPage.tsx:781–806,1400–1405` | B4、F2 |
| 09 | 媒体库计数触发完整快照 | `query_builder.py:1096–1107`、`v1/router.py:1082–1092` | B6 |
| 10 | 首页预热参数与片库默认折叠不一致；悬停预取详情 100% 错位 | `warmRoutes.ts:26–113`、`LibraryPage.tsx:726–735`、`DetailPage.tsx:681–725` | F2 |
| 11 | 动态封面每页 192 次文件系统探测 | `query_builder.py:1956–1969`、`live_portrait.py:971–987` | B7 |
| 12 | 鸿蒙影片等实体；网页零命中等综合检索阻塞界面 | `SearchPage.ets:1200–1357`、`GlobalOverlays.tsx:464–553` | F1、F5 |
| 13 | Flutter 登录后并发初始化全 Tab；鸿蒙缺统计重拉整包首页 | `app_shell.dart:196–246`、`HomeTab.ets:907–935,1051–1097` | F4、F5 |
| 14 | Flutter 详情被相似推荐阻塞；后端详情同步探测离线文件 | `detail_page.dart:369–414`、`compat/router.py:847–861`、`v1/router.py:2049–2064` | B8、F4 |
| 15 | 相似影片 `tags_json != '[]'` 扫描全库所有带标签作品 | `discovery.py:3344–3418` | B5 |
| 16 | Flutter 搜索/片库使用 `shrinkWrap` 嵌套网格 | `discover_page.dart:337–415,2381–2420`、`library_page.dart:476–547` | F4 |
| 补充 | 鸿蒙统计页并发 12 请求触发多次重复重建 | `StatsPage.ets:161–174`、`search_stats_tier.py:851–969` | B8、F5 |
