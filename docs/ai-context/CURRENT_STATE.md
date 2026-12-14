# AVera 当前研发态与交接摘要（活索引）

## 连续交付 · 两端共同接续

- **用户决定**　完成一份自动留存可运行、可回退的成品并立即继续下一份。五份成品与内部阶段命名分开，[开发记录](acks/web-delivery.md)优先于下面的历史进度。保留已打磨体验，用户不承担中间验收。
- **01 已留存**　2026-12-14 18:49:52，Windows 本机版。主线与本机未提交的既有 Web 变更分开保管。Neon 实作前端并独立复核，Codex 负责服务端、整合及运行态证据。第二份进行时第一份不再写入。
- **02 接续**　持续到达、授权和云地融合。按[STRM 专项全文](../DESIGN_STRM.md)和旧 self 源码逐项对照，用本机最新未提交规划。禁止从摘要另起设计。其后依次为发现与挑片，探索、欣赏、收藏和记忆，主要客户端一致与全面验收。未发布、未切正式流量。

## 两端共用的当前交接 · 2026-12-14

- **目标与起点**　保留成熟操作，先查迁移与追更是否真正可用。后端与正式 Web 的起点为 0.3.5-m3.5.1（2026-12-14 14:35 完成，香港时间）`83c6336`。阶段 0 仍在进行。接手先核对 HEAD、工作区与[任务登记](acks/avera-baseline.md)。不从历史段落重启 M4。
- **职责**　从 Codex 或 Antigravity 接单均按根目录 AGENTS.md 第 0 节执行。本轮由 Codex 整合，Neon 主审前端，Codex 主审后端。已实测 Neon 由交接自行选中下一项并经 CLI 调回 Codex 意见。换端按同一职责接续。[产品取舍](../DESIGN_PRODUCT_VISION.md) · [验收场景](../DESIGN_PRODUCT_ACCEPTANCE.md) · [源码对照与恢复点](../DESIGN_AMANE_PARITY.md)。本机原始证据在 `.avera-local/baseline-83c6336/`，不进 Git。
- **共同意见与分歧**　Neon 要求覆盖切源时旧请求晚到、历史和续播，保留已打磨的页面状态。Codex 要求查全量和反复增量、旧版本信息缺失、暂时离线与取消追更。原评审为有条件认可。弹幕按下文用户决定收口。Neon 建议一轮未决即交用户，整合决定先用同样本对照，普通争议内部解决。只有涉及已满意行为、权限或无法裁定的重大取舍才请用户判断。
- **实测**　已保存四分支源码历史和正式 Web 六页。双版本弹幕按用户决定收口。[追更与实际入库](acks/subscription-inventory.md) 已排除“仅建档即已入库”的原始反例。隔离 Chrome 从粘贴番号、想看到扫描两秒视频后入库，HTTP PASS 19 / FAIL 0。历史误判未自动重新推送。原工具数量、网盘读取、字幕来源、视觉索引等无关问题未判通过。
- **交接与下一项**　[弹幕放行](acks/dual-version-danmaku.md)仅限该项。[新盘前十分钟](acks/first-ten-minutes.md)已在[Web 与后端局部实测](acks/first-run-baseline.md)。首批可播、无模型入口、可见及邻近排序、追更失败恢复已接入。Neon 仅认可局部收口。NAS 隔离新库已撤，不是正式部署。保留真实多来源时效、跨端、冷盘及整库后处理复核。按用户追加的决策档案核对阶段去向，不将候选、否决或已满意行为直接变成改造任务。

## 历史摘录 · 2026-12-09 至 10

当时的沙盒地址为 `http://127.0.0.1:8780`，数据隔离在 `.avera-sandbox/`。运行状态须重新确认。

  1. **2026-12-09 22:24**：在 `main` 补通 `DESIGN_CARETAKER_ECOSYSTEM.md §1.5` **新片入库全自动飞轮（Auto-Ingest Flywheel）**，提交 `7e67eab`。
  2. **2026-12-09 22:31**：在 `main` 补通订阅池分池 `auto_push`/批量 `batch-decide`、`PluginHostAPI` 4 项原子能力与 MCP 4 项自然语言造插件工具，提交 `60d66bf`。
  3. **2026-12-09 22:46**：在 `main` 完成 `DESIGN_CLIENTS_PARITY.md §4.3.1` **Emby 级零配置局域网自动发现**，提交 `ee7e911`。
  4. **2026-12-09 23:21**：修复真实 NAS Docker 部署 4 项问题（`Dockerfile` flat-layout、`:ro` WAL `user.db` 安全快照、独立 `amane-resources` 挂载迁移、自动识别折叠路径），提交 `d79cfa1`/`df242df`。
  5. **2026-12-10 08:57**：在 `main` 落地 `DESIGN_CLIENTS_PARITY.md §4.2.1` **Emby 级多用户管理、分库授权与细粒度能力开关**（`user.db` v6 安全增量升级、完整管理员与自助用户接口、免登录选人外网隐藏防泄露、全链路服务端分库硬过滤与五大能力开关拦截、`openapi-v1.json` 同步 440 paths）。
- **已知注意事项**：
  - 任何修改 `packages/design-tokens/tokens.json` 后必须跑 `python tools/gen_tokens.py`（已加 6 位 `#RRGGBB` 强校验）；
  - 碰真机/模拟器前必须先跑 `python tools/device_gate.py`（当前默认 `DENIED`）；
  - 当时计划启动 M4。当前各分支以实际提交和上方交接为准。
