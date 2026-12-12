# Agent B (Web / Tauri 2 Desktop / Userscript) 并行施工登记（M4）

- **Worktree / 分支**：`..\AVera-wt-desktop`（分支 `m4/desktop`，基于 `main @ a8c313f`）
- **登记时间**：2026-12-09 21:55

## 5 项必填登记

1. **功能归属**：AVera M4 桌面端（Tauri 2 + 原生 `libmpv` + 系统钥匙串 + 老板键）、Web 全平台端（整包直迁 `amane-desktop` 演进为 95%+ 同源 React 19 SPA + 全功能管理工作台 + 旧版全量功能拉齐）、油猴伴侣收尾（`avera-companion.user.js`）以及 Desktop CI 构包流水线（Win `.exe`/`.msi` + macOS `.dmg`）。
2. **手上任务**：
   - Wave 1：整包直迁 `amane-desktop/` 39 个源码文件到 `apps/web/`，100% 接入 `packages/design-tokens/generated/tokens.css` 8 套宝石色与 AVera `/api/v1/*`（Cookie + `X-AVera-CSRF` + 手机扫码登录 / Desktop Keyring Bearer）；搭建 `apps/desktop/` Tauri 2 工程打通内嵌原生 `libmpv` 硬解播 MKV HEVC 10bit + ASS 字幕、`avera_keyring_{get,set,delete}`、无边框沉浸窗、置顶迷你窗、SMB 直通、外部播放器逃生舱、纯静音最小化老板键与完整桌面键鼠交互。
   - Wave 2：补齐全部管理工作台（Amane 旧版三步迁移向导、自治管家战报与次级页、刮削异常分诊收件箱、智能洗版与回收站、本地整理干跑与撤销、分来源订阅池与 Y/N/S 极速滑卡、插件市场 Schema 自动表单、分池 LLM 账本与多 Profile、设备会话与 MCP 令牌、冷热存储与备份还原）与《旧版功能全量继承基线》全部页面；收尾油猴脚本；配通 `.github/workflows/build-desktop.yml` 并完成 `:8780` 真实同源托管与桌面实播截图验收。
3. **计划改动路径（严格限定独占目录）**：
   - `apps/web/**`（整包迁入与演进，替代临时调试台，构建产物接入 `apps/web/index.html` 与 `apps/web/dist/`）
   - `apps/desktop/**`（Tauri 2 + Rust 原生 `libmpv` / Keyring / 窗口控制工程）
   - `apps/userscript/avera-companion.user.js`
   - `.github/workflows/build-desktop.yml`
   - `docs/ai-context/acks/agent-desktop.md`
4. **是否触碰公共件**：**否**。严格遵守禁区红线，零改动 `server/`、`packages/`、`deploy/`、`apps/harmony/`、`apps/mobile/`、`VERSION`、`CHANGELOG*.md`、`AGENTS.md`、`docs/DESIGN_*.md` 与 `docs/ai-context/{MODULE_MAP,API_CONTRACTS,ARCHITECTURE_DECISIONS,CURRENT_STATE}.md`。
5. **已知并发风险与隔离措施**：
   - 与 HarmonyOS（`AVera-wt-harmony`）、Mobile（`AVera-wt-mobile`）并行施工，各自独立 worktree + 独占目录，零代码冲突；
   - 开发期前端 dev server 跑在独立临时端口，仅终验验证 `:8780` 同源访问时遵循只读不污库原则；
   - 严禁 `git add -A`，所有提交显式列路径并复核 `git diff --cached --name-only`。
