# AVera 产品愿景、战略定位与完全体 V1.0 演进总纲

> **文档归属**：统筹 / 策划角色维护 · 全局最高层级规划总纲。  
> **发布哲学**：**单轨私有孵化（`private` 仓内 M0 → M5 逐层验收冻结，全程严守 100% 公开 MIT 纯净标准、零私密历史），对外一鸣惊人（待 M5 完全体 `AVera v1.0.0` 验收签字后一键转 `public` 正式发布，绝不发半成品）**。

---

## 1. 北极星愿景（North Star）

> **让每个人都能在自己的成人影音世界里，自由探索性趣，尽情享受欲望。**

[产品愿景与取舍](DESIGN_PRODUCT_VISION.md) · [产品验收契约](DESIGN_PRODUCT_ACCEPTANCE.md) · [旧版体验与保护起点](DESIGN_AMANE_PARITY.md)

库外持续发现与库内欣赏同等重要。优先守住用户已打磨的习惯。下方技术方案与竞品判断是实现路径及历史假设，不能据此替换现有默认体验。

### 首发要让两种人都能马上看起来

从 Amane、Emby、Jvedio 搬来的人，要能找回上次看到的地方。只有一块几百 GB 硬盘、文件名混乱、没配大模型的人，选好目录后十分钟内，也要能认出自己的片、点开看、收藏、关掉再找回来。两条路径独立验收，不能用迁移完成的漂亮片库代替新装体验。

边发现边开放播放，先补用户正在看的那一屏。全盘刮削、视觉指纹和翻译都不能挡住首播。未配置模型时，日常浏览保持完整，已有成果照常可读。见[前十分钟的目标与反例](DESIGN_PRODUCT_ACCEPTANCE.md#新盘接入的前十分钟)。

### 全项目贯穿的设计第一哲学：任天堂式「低门槛、高上限」
小到单个按钮与设置项，大到部署架构与生态体系，AVera 全线遵守**「入门门槛极低（30 秒直觉上手），高阶深度极深（专业能力不封顶）」**的三层渐进披露哲学：
- **表层（默认开箱即巅峰）**：零 Docker 一体机/飞牛 `.fpk`/Docker 一键起，首次界面向导建号与局域网秒搜，默认黄金刮削域名池与只读无损托管、静默优雅降级——新手不看文档也能 30 秒用上 90% 惊艳体验；
- **中层（折叠「高级配置」按需解锁）**：有能力与需求的发烧友随时展开高级抽屉——单站自定义网址覆盖、单站三态代理、热冷卷分离、多用户分库权限、智能分组隐私隔离、3 模式视觉查重、自定义整理模板与回滚台账，专业控制力拉满；
- **深层（开放插件 + MCP 无限上限）**：六槽位热加载插件市场 + 25 个全能 MCP 工具与 9 类 SSE 实时画布——高阶配置、复杂排查、跨维策展甚至私人定制插件，全部支持直接用自然语言交由外部满血 AI 托管完成。

### 与现有工具的代差定位

| 竞品类别 | 典型代表 | 局限与代差天花板 | AVera 的降维突破 |
|---|---|---|---|
| **通用影库播放器** | Emby / Jellyfin / Infuse | 不懂 JAV 语境（番号、厂牌、共演、合集噪音、多版本洗版、演员生态），缺乏 AI 剧情/视觉理解 | 原生 JAV 领域大脑 + 兼容桥接存量 Emby/Jellyfin 零重刮升级 |
| **传统刮削整理器** | MDCx / JavSP / MoviePilot | 纯工具后台，无消费体验；配置繁杂导致数据不一致；失败黑盒、站点改版即瘫痪 | **采集与治理彻底分离**：三层分级渐进刮削 + 唯一黄金默认一致性策略 + 规则热更 + 异常可行动分诊 |
| **极客数据库** | Stash | 界面老旧后台风、几乎无移动原生手感、无中文剧情/情绪策展能力 | 黑曜石 + 四层光学描边 + 一片一色动态氛围光 + 视觉轻小说/刷一刷/反差盲盒/人设衣橱 |
| **单机本地管理器** | JavBoss 等 PC 工具 | 停留在「本地文件夹 + 海报墙」单机时代，缺跨端同步大脑、缺自治维护与开放生态 | 重后端全平台同步 + **片库自治管家** + 智能洗版 + 磁力/ED2K 嗅探 + 油猴伴侣 + 六槽位插件市场 + **原生 MCP** |

---

## 2. 全局系统架构总览

```mermaid
flowchart TD
    subgraph Ingest["对下 · 全源接入与开放采集"]
        S1["本地目录 / SMB / 网盘挂载 / .strm（无 NFO 自动刮削，有 NFO 秒吸收）"]
        S2["存量影库桥接（Emby / Jellyfin / 兼容旧 Amane 只读导入）"]
        S3["离线冷存盘幽灵托管（拔盘保留全部元数据与观影记忆）"]
        S4["外部订阅 / 油猴浏览器伴侣 / 磁力与 ED2K 嗅探（插件化）"]
    end

    subgraph Core["对中 · AVera 统一智能大脑 server/ (MIT · FastAPI + Uvicorn)"]
        Cat["catalog.db · canonical_key 跨源稳定主键 + 多版本 sources"]
        Usr["user.db · 观影记忆 / AI 剧情 / 色卡 / 剧照向量 / 雷达 / 完整度账本"]
        Scrape["自研抗脆弱刮削与六道治理引擎（Tier 0/1/2 分级 + 热更规则包）"]
        Care["片库自治管家（SLA 看门狗 + 闲时自愈 + 成果简报 + 洗版）"]
        AI["AI 预热飞轮（字幕拆解/轻小说/OKLCH色卡/SigLIP2剧照/三维检索）"]
        Eco["六槽位插件引擎 + 外部脚本心跳协议 + 原生 MCP Server"]
        API["冻结 /api/v1/* + /api/user/* 过渡兼容层 + 安全会话/Remux"]
    end

    subgraph Clients["对上 · 方案 A 全平台原生级矩阵（零手机套壳）"]
        C1["HarmonyOS Next · 原生 ArkTS + mpv（旗舰标杆）"]
        C2["Android + iOS · Flutter Impeller 自绘 + media_kit(libmpv)（双端同源原生手感）"]
        C3["Desktop Win/macOS · Tauri 2 + React 19 + 原生 libmpv（效率巅峰）"]
        C4["Web 全平台 · React 19 + Artplayer/JASSUB + Remux（零安装可达）"]
        C5["浏览器伴侣 · 油猴脚本（JavDB/JavBus 状态徽章 + 一键拉入）"]
    end

    S1 --> Scrape --> Cat
    S2 --> Cat
    S3 --> Cat
    S4 --> Care
    Cat --> AI --> Usr
    Cat --> Care --> Usr
    Eco --> Scrape
    Eco --> Care
    Cat --> API
    Usr --> API
    Eco --> API
    API --> C1
    API --> C2
    API --> C3
    API --> C4
    API --> C5
```

---

## 3. Monorepo 顶层目录蓝图

```text
AVera/                            # 100% 纯净 MIT 单轨开源仓 (dogmicats/AVera)
├── AGENTS.md                     # 跨角色协作宪章与 9 条黄金红线
├── docs/                         # 总策划 7 份权威蓝图（愿景 / 数据刮削 / 管家生态 / AI 体验 / 五端契约 / 工程治理 / 全端 UI 规范）
├── packages/
│   ├── design-tokens/            # 唯一视觉真相 tokens.json → 自动生成 CSS / ArkTS / Dart
│   └── api-schema/               # OpenAPI v1 契约 + Golden 回归样本 + 插件/MCP Schema
├── server/                       # 统一服务端 (Python · FastAPI + Uvicorn)
│   ├── app.py                    # ASGI 入口：安全会话 / 429 限流 / CSRF / 静态 SPA / SSE / MCP
│   ├── db/                       # catalog.db / user.db（物理分库 WAL）+ migrate_v3.py 无损迁移
│   ├── providers/                # LocalDir&NFO / STRM / EmbyJellyfin / LegacyAmane
│   ├── scraper/                  # 自研抗脆弱刮削引擎（番号解析 / 三级融合 / 六道治理 / 热更规则 / 预告片）
│   ├── caretaker/                # 片库自治管家（任务调度 / SLA 看门狗 / 洗版 / 成果简报 / 外部心跳）
│   ├── ai/                       # 统一 LLM 底座(7道保险丝+计价) / 字幕拆解 / 轻小说 / 色卡 / 剧照向量 / 三维搜
│   ├── ingest/                   # 通用订阅总线(多番号拆分+墓碑台账) / 演员雷达 / 磁力ED2K嗅探
│   ├── plugins/                  # 六槽位插件加载器与市场订阅管理（含外部 /plugins 卷扫描）
│   ├── mcp/                      # 原生 AVera MCP Server（只读/写分权 + Dry-Run 诊断调优）
│   ├── media/                    # Direct Play / Direct Stream Remux / 短期 HMAC 签名 URL
│   └── compat/                   # /api/user/* 过渡兼容层（保障迁入旧资产零返工连通）
├── apps/
│   ├── web/                      # Vite + React 19 + Tailwind v4（Web 端 + Tauri 桌面 UI 源）
│   ├── desktop/                  # Tauri 2 + 原生 libmpv + 钥匙串 + 老板键（Win / macOS）
│   ├── harmony/                  # 迁入并演进成熟 HarmonyOS Next 原生端（ArkTS + mpv）
│   ├── mobile/                   # Flutter (Impeller + media_kit/libmpv) 统一原生驱动 Android + iOS
│   └── userscript/               # 油猴浏览器伴侣（JavDB / JavBus 实时徽章 + 一键拉入）
├── deploy/                       # Docker 模板（单容器独立版 / Emby 接入版 / 外部 AI 编排 / dev-sandbox）
└── tools/                        # 版本门禁 / pre-push 密钥扫描 / 冻结清单校验 / Token 代码生成
```

---

## 4. 旧仓纯净资产继承边界（源码直迁原地重构，严禁抛弃源码照文字重写）

> **铁律（Copy-First, Refactor-In-Place）**：**重构的目的是拆解优化旧项目里的屎山代码，绝不是把跑通的源代码全部抛弃、只看总结出来的文字说明再从零重写一遍！**凡同语言可承接的旧仓纯净模块（Python 服务端模块与算法、鸿蒙 ArkTS、桌面 React/TS），一律遵循**「① 原样拷入旧源码真实逻辑 → ② 先适配新边界跑通 → ③ 小步原地拆文件、清技术债、去硬编码」**三步法；跨语言端（Flutter）则必须逐页对照鸿蒙真实源码翻译，严禁对着策划文字凭空发挥。

- **同语言客户端：原样直迁 + 原地拆屎山**：
  1. **鸿蒙原生端 → `apps/harmony/`**：直接整包拷入旧仓公版 `v3.0.1` 全部源码（包名切换为 `io.github.dogmicats.avera`，**原样保留冻结 `mpv` 播放内核、3D 蔷薇丝带图标与既有 UI/UX 手感**），先跑通再原地拆分超长巨石文件、接入 Design Token 与清理审计债，**严禁建空目录按文档重写 `.ets`**；
  2. **第一版完工的 `amane-desktop` → 整包迁入 `apps/web/` + `apps/desktop/`**：直接拷入全部 39 个已完工源码文件作为正式起点，接通 AVera API 后原地演进；
  3. **旧 `Theme.ets` + `EdgeLight.ets`** → 提炼为 `packages/design-tokens/tokens.json`（数值 100% 源自旧源码）；
  4. **旧安卓端 `amane-android`（独立 Kotlin 版，曾丢失大量功能）不迁入**：改由 `apps/mobile/`（Flutter + `media_kit(libmpv)`）逐页对照 `apps/harmony/` 真源码 1:1 翻译实现 Android & iOS 双端。
- **服务端（`server/`）：只换外层框架壳，绝不扔掉已验证核心源码**：
  - 仅替换外层 `ThreadingHTTPServer` 与单库耦合壳子为 `FastAPI + Uvicorn` + `catalog.db/user.db`；
  - 对于旧仓 `amane-user/api/*.py`、`extensions/public/*.py`、词典数据与 8 大成熟算法（字幕 v3 与任务中心、SRT 行号拆解 + 7 道保险丝、刷一刷 4 档隐形波浪升温、OKLCH 4 色色卡、剧照 `sqlite-vec` 零样本拆解、多源演员雷达与合集降噪、拼音/简繁/三维融合检索、双维口味画像），**必须以旧源码真实函数、SQL 条件、权重公式与边界保护为直接代码底本迁入并原地拆模块重构**，严禁“看一眼旧文件总结成几句话、扔掉原代码另写一版缩水实现”。
- **旧仓 `self` 私有能力承接与隔离原则（零丢失个人日用能力 + 主仓 100% MIT 纯净）**：
  - 上游 `sqzw-x/amane` GPL-3.0 源码、一切凭据/密钥永不入主仓；
  - 旧 `self` 版私有扩展（`pending_pick`、`favorite_ingest`、`local_delete`、`ok_rating`、`facet_merge` 等）与个人自动化链路**绝不丢弃**：
    - 其中通用高价值能力（如洗版决策滑卡、订阅去重、分类/演员合并、翻译补全）已升维内化进 AVera 核心订阅池与自治管家；
    - 其余强个人化/本地专有能力，**在 M3 阶段同步迁为符合 AVera 六槽位规范的外部插件（挂载于 `/plugins` 卷，零侵入主仓）**，确保用户切到 AVera 后所有个人日用能力 100% 完整接过来。

---

## 5. 单影片仓零风险并行验收规范（贯穿 M0–M5 全程）

开发与验收期间，旧正式服 `:8770` 与既有片库绝对不受干扰：
1. **内核级只读挂载（`deploy/compose.dev-sandbox.yml`）**：本地影片仓 `/media:ro`、网盘挂载 `/media2:ro`、旧参考库 `/upstream-data:ro` 全部只读；唯一可写目录为独立 `/data` 卷。
2. **端口并行 + 真数据快照**：AVera 验收服常驻 **`:8780`**，通过 `migrate_v3.py` 导入旧服 `user.db` 热备快照，在真实片库与真实观影历史上做 Golden 回归与同屏对比。验收初期支持 `AVERA_SANDBOX_LIMIT=100` 与 `AVERA_SKIP_REMOTE_FRAME_WARM=1` 限流保护网盘风控。
3. **包名共存**：新包名 `io.github.dogmicats.avera` 与旧版 App 同机并排安装，互不覆盖。
4. **最终切换（Cutover）**：全部里程碑在真机/桌面验透并确认后，执行最终增量迁移 → 切流量；旧环境完整归档可随时回退。

---

## 6. 完全体 V1.0 内部里程碑节奏（M0 → M5 → 正式首发）

**83c6336 之后的产品审查顺序**与下表技术里程碑并行。以当前交接的实际证据判断是否可交付。原表“已完成”仅描述当时工程记录，不替代产品验收。

1. 保存源码、界面、行为和决策基线。已有缺陷另列。
2. 双方按用户场景共同明确放行标准，核对 Amane 继承情况和用户实际操作结果。
3. 先修复已证实的退化与断点，再按原路径复验。已有功能打磨优先于增加入口。
4. 在隔离环境比较升级方案，核心替换须经用户明确决定。
5. 由未实施对应改动的一方独立走通，再交付给用户体验。

当前先验无模型新盘首播、可见条目优先和各端入口，再回到外站追更，核实漏报、来源失败及恢复后的补齐与去重。两项均保留旧用户体验对照。

> 对外只发「完全体 `AVera v1.0.0`」，但对内严禁“闭门憋黑盒”，必须按以下 7 个可运行、可验收、可冻结的里程碑步步为营：

| 内部里程碑 | 核心交付目标 | 硬性验收门禁（不通过不进下一阶段） |
|---|---|---|
| **M0 · 创世建制** | 初始化 Monorepo、MIT LICENSE、根目录 `AGENTS.md`、顶层 7 份设计总纲与治理规范、`packages/design-tokens` 自动生成器、`packages/api-schema` Golden 基准、版本与 `pre-push` 密钥扫描门禁、`compose.dev-sandbox.yml` | CI 绿灯、Token 三端生成跑通、零私密文件 |
| **M1 · 双库大脑、三源底座与无痛迁移** | `FastAPI + Uvicorn`、`catalog.db` & `user.db`（`canonical_key` + 多版本 + `user_id` 预留）、冷热目录解耦（`/data/db` vs `/data/assets`）与多级 WebP 缩略图管线、`LocalDir/NFO/STRM` & `EmbyJellyfin` & `LegacyAmane` Provider + 跨环境路径前缀映射、四通道精细化分流代理、安全会话（Cookie/429/CSRF/HMAC 签名 URL）、`/api/user/*` 兼容层、**全量旧版数据无痛迁移引擎（Web 向导 + `migrate_v3.py`：覆盖 30+ 用户表/手工覆盖转锁/字幕与封面文件/AI 与翻译缓存/幂等增量追平）**、自动定时热备与升级前强制快照、Web Direct Stream Remux | `:8780` 只读挂真片库 + 跑通旧版全量迁移与增量追平后，对账单零遗漏、Golden 回归与旧服一致；多源切换与升级回滚验证通过 |
| **M2 · 自研抗脆弱刮削与治理引擎** | 番号与多版本解析器、Tier 0/1/2 可扩展分级刮削 + 字段级确定性优先级链、规则包热更机制、演员实体统一 + 标签清洗 + 人脸感知裁图、异常分诊收件箱与前后缀自学习、LLM 统一计价补译、预告片底层多源按需流式能力（默认功能开关隐藏，不作为 V1.0 必发项）、智能洗版与多版本管家 | 实测真片库（含正常片、脏命名片、多版本、冷盘、单源 403 故障注入）：单源挂掉不卡入库、产出格式高度一致、异常条目均带可执行解法 |
| **M3 · 全场景 AI 体验、自治管家与开放生态** | 完整搬运并升级 AI 体验（字幕三级兜底 + 行号拆解 + 7 道保险丝、视觉轻小说故事模式、OKLCH 动态色卡、刷一刷隐形波浪升温、剧照 `sqlite-vec` 零样本拆解、人设衣橱、视觉频道、反差翻卡盲盒、三维融合检索、动态智能片单与片段精选、多源雷达）；落地**刮削后本地文件整理与重命名引擎（Organizer：默认关闭/干跑预览/伴生字幕联动/同盘原子移动与硬链/一键撤销台账）**、**片库自治管家（SLA 看门狗 + 战报卡片与次级处理页 + 外部心跳）**、**分来源订阅池（物理分离+库存实时联动+滑卡审片）**、磁力/ED2K 嗅探、**六槽位插件引擎（同步把旧 `self` 私有能力以 `/plugins` 外部插件形式平滑接过来）**与**原生 MCP Server** | 自治管家能静默跑通并交成果战报卡片，故障超 SLA 必告警并可一键交由 MCP AI 诊断调优；文件整理干跑/伴生搬迁/一键撤销验证零丢片零覆盖；插件热加载与旧 `self` 插件接入验收通过 |
| **M3.5 · 源项目后端能力全量有机对齐（已完成 · `0.3.5-m3.5.1`）** | 全部业务收口在 `server/domains/` 领域服务，`/api/v1/*` 与 `/api/user/*` 共用薄挂载（详见下方 **§6.1**），补齐全部旧仓成熟后端与 6 组原漏写能力、抽象可插拔字幕 Provider、预补 M4 云端偏好/高级筛选/扫码登录小接口 | 老鸿蒙 `amane-hap` 直连 `:8780` 验收通过，服务端基线过关 |
| **M3.6 · 实盘深化与全生态底盘升级（已于 `main @ 7e31890` 全量落地 · 513 API / 213+ 测试全绿）** | 中途按真实 NAS 实操与竞品深挖直接落地的全量后端升级：① **新片入库全自动飞轮** + **订阅池分池自动推/批量挑片** + **Emby 级局域网自动发现（UDP 8781 + mDNS）** + **Emby 级多用户分库/能力开关/首次界面建号向导**；<br>② **四层「资源库-媒体库-片库-片单」架构** + 挂载目录下拉浏览 + Emby 选库防混入与 `memory_only` 元数据互补；<br>③ **工业级搬家与空间治理**：路径样本自动抽检、断点分片直跳/刷新恢复、单趟多核直转 WebP 搬家、10 倍速全用户无损瘦身、11 类空间账本与两段式竖版海报自动补齐；<br>④ **统一媒体底盘 V2（Schema V3–V5）**：8 大内置大类 + 插件自定义大类、OSHash 移动自愈、物化智能分组与 `Deny > Allow` 隐私隔离、聚类分诊与批量整理、AI 漫剧中文集数与系列折叠、去 JAV 化**创作者中枢**、欧美/国产离线+在线双层零手填元数据（StashDB/FansDB/TPDB/Bangumi/DLsite/零点击内置 `gfriends`）+ 欧美追更雷达、**本地 3 模式抗重编码视觉指纹查重（`vhash` + LSH 剪枝 + 入库自动算指纹）**；<br>⑤ **总设计 `49b5545` 五大增强全落**：`avsubtitles.com` 日语字幕飞轮、`LTX` 一级洗版阶梯、五维追更 + AVWIKI + 聚合搜、**25 个 MCP 工具 + SSE 9 类实时推送画布**、镜像池测速 + Jvedio 迁入 + 空目录清理 + 720p GIF；<br>⑥ **两轮第一性原理全仓深度审计加固（30 项深水缺陷清零）**：FTS 显式 `rowid`、Remux 死锁修复、Emby 播放代理防泄 Key、跨库崩溃恢复日志、RBAC/SSRF 封堵与环境代理兜底 | **后端大脑已彻底封板（OpenAPI 513 路径、213+ pytest 全绿、4 项静态门禁全通）**，后续严格冻结后端新特性，全力转向 M4 三端合流与 M5 发布 |
| **M4 · 五端全平台齐步拉齐（进行中 → 进入合流收口期）** | ① `m4/harmony`（已完成原包重构、TOP 8 拆解、Emby 2 步登录、LAN 发现、多池与多用户工作台）、`m4/desktop`（已完成 React 19 正式 Web+Tauri 2、Rust 原生局域网代理绕开 WebView2 LNA、Emby 2 步登录、3 章节 Discover、智能搜索）、`m4/mobile`（已完成 Flutter Android+iOS + `libmpv`、像素对齐、LAN 发现与多用户工作台）均已初具规模；<br>② **当前 M4 收口唯一主线**：**三端合入最新 `main`（告别 `main` 临时控制台与正式 React Web 的割裂）**，统一承接 M3.6 已落地的全量新能力界面（四层片库/媒体库、创作者中枢、智能分组与隐私隔离、视觉查重工作台、11 类空间账本、AI 漫剧系列折叠、`LTX` 徽章、`avsubtitles` 日字精译、五维追更与聚合搜、MCP 9 类 SSE 实时画布 + `[交给我的 AI 助手 ↗]`、Jvedio 迁入与 720p GIF），并上线 `apps/userscript/` 油猴伴侣 | **正式 React Web 替换 `:8780` 临时控制台** + **三端同页并排视觉对比验收通过** + **鸿蒙 12 页老版视觉基线保真对照通过** + **《旧版功能全量继承基线》逐项勾齐零遗漏**；iOS 经内测志愿者真机复核 |
| **M5 · 桌面一体机、压测封版与一鸣惊人首发（`v1.0.0`）** | ① **Windows / macOS 零 Docker 桌面一体机模式（Tauri Sidecar）一次性首发交付**：内置独立 `avera-server` + 静态 `ffmpeg` + YuNet、引导选非 C 盘防爆盘、桌面自适应闲时调度（全屏游戏自动让路/开机 60 秒补跑/关机断点续跑）、移动硬盘卷序列号防盘符飘移、一键开启局域网共享供手机连、**一键按需下载免 Docker 本地 ONNX DirectML/CoreML 视觉推理扩展包**；<br>② **全平台一键分发产物**：Docker 双架构（`amd64`/`arm64`）、**飞牛 fnOS 原生 `.fpk` 安装包**、Win/macOS 一体机安装包、HarmonyOS `.hap`、Android `.apk`、iOS 无签 `.ipa`（+ 中性合规检查）与油猴脚本；<br>③ 万级大库与风控压测、**老 Amane 与 Jvedio 无痛迁移终验**、双口径文档/展示资产/Wiki 与第三方 MIT 许可证净身审计（`THIRD_PARTY_NOTICES.md`） | 用户亲自签字确认 → **一键转 `PUBLIC` 并正式发布 `AVera v1.0.0`** |

### 6.1 M3.5 三批次拆解、领域服务契约与有机取舍清单

为防止 190+ 条旧路由一次堆进兼容层变成新屎山或沦为缩水重写，M3.5 强制遵循**「领域服务先行（`server/domains/` 面向 `canonical_key`）、`/api/v1/*` 与 `/api/user/*` 共用同一 Service 薄挂载」**，按三批次步步验收：

| 子批次 | 核心任务范围（以旧源码为底本，该优化就优化） |
|---|---|
| **M3.5a · 前置清账 + 浏览/发现/演员/收藏底座** | ① 清零 M0–M3 全仓只读审计 18 项问题（含会话泄露/越权/LLM 签名错配/`-C` 误判 `CD3`/Dockerfile 缺件/万级库 `LIMIT` 截断/每日推荐融合/FUSE `probe_path`/备份补全）；<br>② 统一跨库过滤排序器 `server/domains/query_builder.py`（承袭 `browse_where`/`browse_sort`/`marks_extra`，同时驱动 `/api/v1/catalog/items`、`/api/user/browse` 与高级筛选 `cast/find`，并补齐 `libs` 多选、高频 Top-20 分类联想与自建分类覆盖层 `override_ids_for`）；<br>③ 分类墙/评分/隐藏/片商 Logo/自建分类/按标签找系列（`facets` + `virtual_facets`）；<br>④ 演员体系全量（列表/查找/共演/关注/写真画廊 `gallery` 上传拉取与 `/photo` 图床/`stills`/`series`/`co-actors`）；<br>⑤ 详情关联（`item/similar`、`item/siblings`、`item/facets`、`item/cast`、`meta_override` 读写清）、静态收藏夹 `collections`、`watch_later`、`ratings`、`DELETE /history/{id}`、`banners` 与首页自由候选池（`plib`/`ptag`/`pactor`/`pyear_*`/`pmin_score`/`pstate`）。 |
| **M3.5b · 播控体验 / 视觉资产 / 字幕工作台合一** | ① `highlights`（亮点截帧墙、`preview` 进度条雪碧图 `?v=N`、`tempcover` 无海报临时截帧封面）；<br>② 时间轴批注 `annotations`、我的影评 `comments`、剧照抽卡墙与点赞 `stills`；<br>③ 封面体系（手换封面/清空、`cover-any/{kind}/{name}` 通用库·演员·分类封面、动态 `cover/gif` & `facet-gif`）与 **128KB 轻量图片尺寸探测 + `banner_ok` 标志**；<br>④ 多版本流记忆与播放缓存（`streams`/`stream-choice`/`playcache`，`/api/user/streams` 直接吐短期 HMAC 签名 URL，绝不倒退开 `?token=`）；<br>⑤ 完整在线字幕工作台（搜索/打分/队列/选择记忆/URL 导入/健康体检）**直接有机融进现有 `server/ai/subtitles.py`**，底层抽象为可插拔 `SubtitleProvider` 且**出厂默认预装并启用 `xunlei`（迅雷字幕）与 `javzimu` 两个内置源**。 |
| **M3.5c · 检索 / 统计 / 天梯 / 偏好 / 扫码登录 + 老鸿蒙实连终验** | ① 搜索联想/历史/别名/未命中/名称检查（`suggest`、`search/*`、`names/check`）；<br>② 完整观看统计与深度行为分析（`stats/*` 含 `overview`/`trend`/`when`/`heat`/`calendar`/`annual`/`top`/`sample`/`dropoff`/`dropcurve`/`idle`/`funnel`/`tag-hygiene`/`conflict`）；<br>③ 个人天梯榜 `tier/*`、投屏令牌列表与吊销 `cast/token`、存储分析 `storage`、崩溃上报 `crash`、只读版本检查 `update/manifest`；<br>④ 演员雷达接通自治管家定时巡检；<br>⑤ **M4 强依赖小接口**：云端用户偏好 `GET/PUT /api/v1/user/preferences`（卡片展示标题模板默认 `番号+翻译标题+演员`、首页编排、探索度）与**手机扫码授权登录短码端点**（`POST /api/v1/auth/qr/create` → `approve` → `poll`）；<br>⑥ 修复 `compat/router.py` 双 ID（`catalog_items.id` vs `legacy_metadata_id`）潜在撞号问题，完成老版鸿蒙 `amane-hap` 直连 `:8780` 终极试金石验收。 |

- **M3.5 明确不照搬的旧包袱（有机升级替代）**：
  1. **不照搬 `/api/user/upgrade/*` 宿主机散装自升级脚本**：NAS 容器升级统一走「只读版本提醒 + NAS 面板一键更新镜像（启动遇库升级自动热备回滚）+ `compose.standalone.yml` 可选注释的 Watchtower 凌晨自动更新模板」，绝不将高危 `/var/run/docker.sock` 挂入 AVera 主容器；
  2. **不照搬 `/api/user/upstream` 上游 `:8000` 强依赖**：兼容层仅返健康兼容桩；
  3. **不将具体字幕站路由写死在核心骨架**：保留兼容路由映射，但底层走可插拔 `SubtitleProvider`（出厂预置 `xunlei` + `javzimu`）；
  4. **预告片端点统一受 `trailers.enabled=false` 门禁控制**，V1.0 默认隐藏；
  5. **绝不倒退放开 URL `?token=`**。

---

## 7. 五大全局风险护栏

| 风险 | 强制护栏 |
|---|---|
| **R1 · 爬虫反爬维护拖垮作者** | 采集规则与主程序解耦为热更规则包 + 字段级确定性降级链 + 开源规则借力 + 支持外接 MetaTube 等成熟源 + MCP 辅助用户自助调优，杜绝作者天天盯盘修爬虫 |
| **R2 · 换源/重扫丢多年观影记忆** | `canonical_key` 业务主键自 Day 1 立死；跨源同步、多版本合并、冷盘离线、备份恢复一律认 `canonical_key` |
| **R3 · 跨端再次分裂掉队** | 方案 A 压减为「鸿蒙原生 + Flutter(Android/iOS) + React/Tauri(Web/桌面)」三套渲染端 + `tokens.json` 自动生成 + 逐页 Parity Matrix 与并排截图强制门禁 |
| **R4 · 自动化静默卡死十来天无人知** | 自治管家强制为全部内置任务及外部接入脚本建立 SLA 看门狗 + 状态机升级 + 推送告警 + 一键脱敏 MCP 诊断交接 |
| **R5 · 破坏用户原盘或网盘风控** | 默认「只读无损托管」；`.strm` 零内容探测；写回 NFO/洗版删旧版强制显式开启与二次确认 |

---

## 8. 远期产品边界与演进视野（V2.0 / V3.0+）

为避免战线发散、确保每个大版本做到极致，产品演进严格坚守以下边界：
- **V1.0（当前唯一目标）**：全神贯注把核心赛道打磨至完全体、五端对齐并一鸣惊人；严禁提前塞入通用影视/剧集需求稀释核心体验。
- **V2.0**：聚焦主赛道纵深打磨（插件与规则包社区生态、AI 深度体验进化、真实规模片库性能与用户高频反馈闭环）。
- **V3.0 及以后（远期战略储备）**：待主赛道彻底站稳后，再评估拓展「同底座 + 表/里双领域模式」切入主流影视/剧集/番剧管理；若立项，必须以独立领域模型高标准构建（TMDB/豆瓣/Bangumi 刮削、电影合集与剧-季-集层级、演职员角色表、多音轨与特效字幕、与里库相反的防剧透策略、TV 大屏端，并按空间彻底隔离 NSFW 专属功能），绝不做硬揉进单品模型的“四不像”半成品。
