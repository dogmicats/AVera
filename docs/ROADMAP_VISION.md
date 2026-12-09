# AVera 产品愿景、战略定位与完全体 V1.0 演进总纲

> **文档归属**：统筹 / 策划角色维护 · 全局最高层级规划总纲。  
> **发布哲学**：**单轨私有孵化（`private` 仓内 M0 → M5 逐层验收冻结，全程严守 100% 公开 MIT 纯净标准、零私密历史），对外一鸣惊人（待 M5 完全体 `AVera v1.0.0` 验收签字后一键转 `public` 正式发布，绝不发半成品）**。

---

## 1. 北极星愿景（North Star）

> **AVera = AI 时代的全场景私人影音全能管理与高定观影 OS——把“文件刮削治理、片库自治维护、深度内容理解（剧情/画面/色彩/人设）、开放插件与 MCP 生态”全部收口在轻量云端大脑，向五端原生级交付同一套暗夜液态玻璃体验。**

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
├── AGENTS.md                     # 跨角色协作宪章与 8 条黄金红线
├── docs/                         # 总策划权威蓝图（愿景 / 数据刮削 / 管家生态 / AI 体验 / 五端契约）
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

## 4. 旧仓纯净资产继承边界（先读旧源码，绝不盲目重造轮子，绝不污染新仓）

> **强制前置规范**：开发与前端在迁移或重构任何旧仓已有模块前，必须先通读旧仓（`amane-harmony`）对应源码与开发文档，在充分理解已验证细节的基础上再优化，严禁凭策划文档凭空重写导致功能丢失或体验走样。

- **在保留体验基线前提下继承并允许工程级重构**：
  1. **鸿蒙原生端 → `apps/harmony/`**：以旧仓公版 `v3.0.1` 原生端为体验与功能基线（包名切换为 `io.github.dogmicats.avera`，**严格保留已冻结的 `mpv` 播放内核、3D 蔷薇丝带图标与已验证的页面 UI/UX 手感**），同时**允许像服务端一样对代码架构、状态管理、API 适配与 Design Token 驱动进行彻底的工程化优化重构**；
  2. **第一版完工的 `amane-desktop` → 拆入 `apps/web/` + `apps/desktop/`**：同上，保留已验证成果并按 AVera 规范重构演进；
  3. **旧 `Theme.ets` + `EdgeLight.ets`** → 提炼为 `packages/design-tokens/tokens.json`；
  4. **旧安卓端 `amane-android` 正式废弃不迁入**：改为在 `apps/mobile/` 以 Flutter + `media_kit(libmpv)` 彻底统一重建 Android & iOS。
- **抽离算法、换新骨架（`server/`）**：废弃旧单文件 `logic.py` 与 `ThreadingHTTPServer`，用 `FastAPI + Uvicorn` + `catalog.db/user.db` 重建骨架，先通读旧源码后完整继承 8 块已验证核心算法（字幕 v3 与任务中心、SRT 行号拆解 + 7 道保险丝、刷一刷 4 档隐形波浪升温与内联字幕、OKLCH 4 色色卡、剧照 `sqlite-vec` 零样本拆解、多源演员雷达与合集降噪、拼音/简繁/三维融合检索、双维口味画像）以及旧 `self` 版的智能洗版与翻译补全实践经验。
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

> 对外只发「完全体 `AVera v1.0.0`」，但对内严禁“闭门憋黑盒”，必须按以下 6 个可运行、可验收、可冻结的里程碑步步为营：

| 内部里程碑 | 核心交付目标 | 硬性验收门禁（不通过不进下一阶段） |
|---|---|---|
| **M0 · 创世建制** | 初始化 Monorepo、MIT LICENSE、根目录 `AGENTS.md`、顶层 5 份设计总纲、`packages/design-tokens` 自动生成器、`packages/api-schema` Golden 基准、版本与 `pre-push` 密钥扫描门禁、`compose.dev-sandbox.yml` | CI 绿灯、Token 三端生成跑通、零私密文件 |
| **M1 · 双库大脑、三源底座与无痛迁移** | `FastAPI + Uvicorn`、`catalog.db` & `user.db`（`canonical_key` + 多版本 + `user_id` 预留）、冷热目录解耦（`/data/db` vs `/data/assets`）与多级 WebP 缩略图管线、`LocalDir/NFO/STRM` & `EmbyJellyfin` & `LegacyAmane` Provider + 跨环境路径前缀映射、四通道精细化分流代理、安全会话（Cookie/429/CSRF/HMAC 签名 URL）、`/api/user/*` 兼容层、**全量旧版数据无痛迁移引擎（Web 向导 + `migrate_v3.py`：覆盖 30+ 用户表/手工覆盖转锁/字幕与封面文件/AI 与翻译缓存/幂等增量追平）**、自动定时热备与升级前强制快照、Web Direct Stream Remux | `:8780` 只读挂真片库 + 跑通旧版全量迁移与增量追平后，对账单零遗漏、Golden 回归与旧服一致；多源切换与升级回滚验证通过 |
| **M2 · 自研抗脆弱刮削与治理引擎** | 番号与多版本解析器、Tier 0/1/2 可扩展分级刮削 + 字段级确定性优先级链、规则包热更机制、演员实体统一 + 标签清洗 + 人脸感知裁图、异常分诊收件箱与前后缀自学习、LLM 统一计价补译、预告片底层多源按需流式能力（默认功能开关隐藏，不作为 V1.0 必发项）、智能洗版与多版本管家 | 实测真片库（含正常片、脏命名片、多版本、冷盘、单源 403 故障注入）：单源挂掉不卡入库、产出格式高度一致、异常条目均带可执行解法 |
| **M3 · 全场景 AI 体验、自治管家与开放生态** | 完整搬运并升级 AI 体验（字幕三级兜底 + 行号拆解 + 7 道保险丝、视觉轻小说故事模式、OKLCH 动态色卡、刷一刷隐形波浪升温、剧照 `sqlite-vec` 零样本拆解、人设衣橱、视觉频道、反差翻卡盲盒、三维融合检索、动态智能片单与片段精选、多源雷达）；落地**片库自治管家（SLA 看门狗 + 战报卡片与次级处理页 + 外部心跳）**、**分来源订阅池（物理分离+库存实时联动+滑卡审片）**、磁力/ED2K 嗅探、**六槽位插件引擎（同步把旧 `self` 私有能力以 `/plugins` 外部插件形式平滑接过来）**与**原生 MCP Server** | 自治管家能静默跑通并交成果战报卡片，故障超 SLA 必告警并可一键交由 MCP AI 诊断调优；插件热加载与旧 `self` 插件接入验收通过 |
| **M4 · 五端全平台齐步拉齐（方案 A）** | ① `apps/harmony/` 迁入重构并补齐 M2/M3 新体验；<br>② `apps/web/` + `apps/desktop/`（Tauri 2 + `libmpv` + 钥匙串 + 老板键 + 局域网 SMB 直通 + Eagle/Stash 效率交互）全量成型；<br>③ `apps/mobile/`（**Flutter Impeller + `media_kit(libmpv)`**）完整实现离线下载/缓存、LAN-WAN 双线切换、投屏及《旧版功能全量继承基线》，完成 Android 真机验收并由 CI 产出 iOS 无签 `.ipa`；<br>④ `apps/userscript/` 油猴伴侣（含 JavDB 想看/片单零风控一键全导）上线 | **三端同页并排视觉对比验收通过** + **《旧版功能全量继承基线》逐项勾齐零遗漏**；刷一刷与正片播放在三端 `mpv` 均丝滑零闪烁；iOS 通过内测志愿者真机复核 |
| **M5 · 压测封版与一鸣惊人首发（`v1.0.0`）** | 万级大库压测与风控压测、一键部署模板（含冷热卷分离示例）与新手 30 秒开箱实测、**老用户一键无痛迁移全流程终验（含并行期增量追平与零数据丢失核对）**、双口径文档/展示资产/Wiki 与安装指南收口、iOS 无签 `.ipa`（+ 中性客户端合规检查）/Android/Desktop/Harmony/Docker 全平台产物校验 | 用户亲自签字确认 → **一键转 `PUBLIC` 并正式发布 `AVera v1.0.0`** |

---

## 7. 五大全局风险护栏

| 风险 | 强制护栏 |
|---|---|
| **R1 · 爬虫反爬维护拖垮作者** | 采集规则与主程序解耦为热更规则包 + 字段级确定性降级链 + 开源规则借力 + 支持外接 MetaTube 等成熟源 + MCP 辅助用户自助调优，杜绝作者天天盯盘修爬虫 |
| **R2 · 换源/重扫丢多年观影记忆** | `canonical_key` 业务主键自 Day 1 立死；跨源同步、多版本合并、冷盘离线、备份恢复一律认 `canonical_key` |
| **R3 · 跨端再次分裂掉队** | 方案 A 压减为「鸿蒙原生 + Flutter(Android/iOS) + React/Tauri(Web/桌面)」三套渲染端 + `tokens.json` 自动生成 + 逐页 Parity Matrix 与并排截图强制门禁 |
| **R4 · 自动化静默卡死十来天无人知** | 自治管家强制为全部内置任务及外部接入脚本建立 SLA 看门狗 + 状态机升级 + 推送告警 + 一键脱敏 MCP 诊断交接 |
| **R5 · 破坏用户原盘或网盘风控** | 默认「只读无损托管」；`.strm` 零内容探测；写回 NFO/洗版删旧版强制显式开启与二次确认 |
