# Agent Ack — Agent A（鸿蒙原生旗舰重构手）

- **登记时间**：2026-12-09 21:55（更新：2026-12-10 18:59）
- **分支 / Worktree**：`m4/harmony` @ `..\AVera-wt-harmony`（基线 `main @ a8c313f`）
- **角色边界**：M4 开发角色（HarmonyOS Next 原生端），严守只写 `apps/harmony/` 与本登记文件，绝不触碰 `server/`、`packages/`、`deploy/`、`apps/{web,desktop,mobile}/`、`VERSION`、`CHANGELOG*.md`、`AGENTS.md`、`docs/DESIGN_*.md`。

## 5 项范围登记

1. **功能归属**：
   - AVera 鸿蒙原生客户端（HarmonyOS Next，包名 `io.github.dogmicats.avera`，3D 蔷薇丝带 `A` 图标）的源码直迁、原地重构与全功能对齐；
   - 接入 `ThemeTokens.ets` 8 套宝石色、HUKS 硬件钥匙串（AES-256-GCM）+ 扫码短码授权/账号登录 + 短期 HMAC 签名流/图（全代码零 `?token=`）、`ApiClient` 强类型收口；
   - 实现 AVera 4 个全新旗舰界面（自治管家战报卡片 `CaretakerDigestCard` + 次级详情处理页 `CaretakerPage`、分来源订阅池 + 极速滑卡审片 + 磁力/ED2K 一键复制 `SubscriptionPoolPage`、刮削异常分诊收件箱 + 前后缀自学习 `TriageInboxPage`、外观与列表设置中的可配置卡片展示标题编辑器 `CardTitleEditorCard` 含拖拽排序/实时预览/云端同步）；
   - 清零 `DESIGN_UI_RULES.md §3.5` 全部旧审计 P0/P1 债务、原地拆分 TOP 8 超大单文件、补齐全部全屏 `Grid` 底条（`cachedCount(6, true)` + `clipContent(ContentClipMode.SAFE_AREA)`）与共享弹簧滑动底栏指示器（`SharedTabIndicator`）。

2. **手上任务与完成状态**：
   - **Wave 1**：原包直拷 `amane-hap/` 入 `apps/harmony/`、切换包名与 3D 图标、移除 `BuildConfig.ets` 并以 `/api/v1/capabilities` 驱动 `AppConfig.ets`、接入 `ThemeTokens.ets` + `SecureVault`（HUKS）+ `ApiClient` + 全站零 `?token=`、落地 4 个 AVera 全新界面 — **代码与构建全部完成**；
   - **Wave 2**：清零旧审计 P0/P1 债务（`TimerBag` 统一清理全量定时器、`ForEach` 选中态 key 全修复、`Theme.ON_ACCENT` 修复、`SubtitleManagerPage` 5 处大列表升级 `LazyForEach` + `SimpleDataSource`、彻底清除 `pending_pick` 硬编码中文标签）、原地拆分 TOP 8 超大单文件、补齐全屏 `Grid` 底条与共享弹簧底栏指示器 — **代码与 HAP 构包验证完成**；
   - **Wave 3（v3.0.1.0 全量对齐 + 三项新能力接齐）**：
     1. 以 `amane-wt/agent-fe`（`v3.0.1.0`）为底本全量合入全部 10 个 3.0 新增页面与 31 个升级页面，并修复 `CaretakerDigestCard`/`CaretakerPage`/`TriageInboxPage`/`SubscriptionPoolPage` 的 `EdgeLight` 撑高布局问题；
     2. 接齐 **Emby 级零配置局域网自动发现**（`common/LanDiscovery.ets`：UDP 8781 三轮错峰广播 + 本机 rport + `/24` 子网 HTTP 兜底 + 按 `server_id` 换 IP 无感自愈，绝不覆写外网地址）；
     3. 接齐 **订阅池分池管理与批量审片**（`GET/PUT /api/v1/pool/channels` 按子池配置 `manual_review`/`auto_push` 及护栏、`POST /api/v1/pool/items/batch-decide` 卡片墙多选批量想要/入墓碑/复制磁力）；
     4. 接齐 **Emby 级多用户登录、个人账号中心与管理员工作台**（连接页头像选人登录 + 隐藏账号手输、`AccountProfilePage.ets` 自助改资料/改密/在线设备管理/切换账号、`UserAdminPage.ets` 管理员新建用户/分库隔离/4 项能力开关/AI 日限/并发上限/全服踢人/登录安全与局域网发现策略、`ProfileTab.ets` 严格 RBAC 显隐门禁）。

3. **实际改动路径（100% 位于独占边界内）**：
   - `apps/harmony/`（全目录：原包直迁 + 新增 `AppConfig.ets` / `ThemeTokens.ets` / `SecureVault.ets` / `ApiClient.ets` / `CardTitle.ets` / `TimerBag.ets` / `SimpleDataSource.ets` / `CaretakerDigestCard.ets` / `CaretakerPage.ets` / `SubscriptionPoolPage.ets` / `TriageInboxPage.ets` / `CardTitleEditorCard.ets` / TOP 8 拆分子模块 14 个 / `tools/fix_mpv_har.py` / 3D 图标资源 / 干净无密钥 `build-profile.json5`）；
   - `docs/ai-context/acks/agent-harmony.md`。

4. **是否触碰公共件**：
   - **否**。经 `git status --porcelain` 逐项核验，零修改任何禁区文件。

5. **已知并发风险与后端对接记录**：
   - `:8780` 只读沙盒健康（`AVera 0.3.5-m3.5.1`），UDP 8781 发现、`/api/v1/discover`、`/api/v1/auth/public-users`、`/api/v1/auth/me`、`/api/v1/pool/channels`、`/api/v1/users`、`/api/v1/admin/sessions`、`/api/v1/admin/auth-settings`、`/api/v1/network/discovery` 实测 `PASS 10 / FAIL 0`；
   - 已通过 `tools/check_frozen.py` 与 `tools/check_secrets.py --all`，签名 HAP 编译成功（69 个页面路由，0 缺失、0 可执行 `?token=`）。
