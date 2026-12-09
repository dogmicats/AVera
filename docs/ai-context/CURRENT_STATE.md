# AVera 当前研发态与交接摘要（活索引）

- **当前批次版本**：`0.3.0-m3`（M0 + M1 + M2 已验收并提交 `78e633d`，M3 全场景 AI 体验、本地文件规范整理、自治管家与开放生态已完成待验收）
- **当前运行沙盒**：本机 `http://127.0.0.1:8780`（数据隔离在 `.avera-sandbox/`，全量列入 `.gitignore`）
- **最近交接摘要（≤5 条）**：
  1. **2026-12-09 16:48**：对齐 `DESIGN_ENGINEERING_GOVERNANCE.md` 与 `DESIGN_UI_RULES.md`（FUSE `ENOENT` 精判、统一服务端 `marks`、四大治理 CLI 工具、活索引）。
  2. **2026-12-09 17:02**：完成 Web 四页真实场景引导重构与原版 `1024×1024` 3D 蔷薇丝带 Logo，M0+M1 获用户验收通过。
  3. **2026-12-09 18:02**：完成 M2 17 路多源扩容、23 样本外网实刮、YuNet v3 真人脸裁图与红队收口，提交干净本地 commit `78e633d`。
  4. **2026-12-09 18:50**：完成 M3 全量交付与红队收口——`user.db` 自动快照升级至 v2；全场景 AI 体验（OKLCH 色卡、三级字幕与行号拆解/视觉轻小说、隐形波浪刷一刷、真外挂 ML 多模态通道 + 零误召回严格降级、三维检索/智能与片段片单/雷达合集折叠）；本地文件规范整理引擎（默认关闭/干跑预览/伴生搬迁/一键撤销）；7 项内置片库自治管家 + 真后台 lifespan SLA 看门狗 + 去重真实 Webhook 告警；独立 5 通道订阅池 + 墓碑台账 + 主动按需磁力/ED2K 嗅探与 Wanted RSS；6 槽位插件引擎（含动态 `config_schema` 表单及 `ok_rating`/`caretaker_notify`/`local_delete`/`favorite_ingest` 四款外部插件）、原生 13 工具 MCP Server 与油猴伴侣 v0.3.1（多页温和翻页 + 详情直达）。
- **已知注意事项**：
  - 任何修改 `packages/design-tokens/tokens.json` 后必须跑 `python tools/gen_tokens.py`；
  - 碰真机/模拟器前必须先跑 `python tools/device_gate.py`（当前默认 `DENIED`）；
  - 下一步验收通过后进入 **M4（五端全平台齐步拉齐：HarmonyOS / React+Tauri 2 / Flutter Android+iOS / 油猴伴侣）**。
