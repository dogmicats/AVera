# AVera 当前研发态与交接摘要（活索引）

- **当前批次版本**：`0.2.0-m2`（M0 + M1 已验收，M2 自研抗脆弱刮削与治理引擎已完成）
- **当前运行沙盒**：本机 `http://127.0.0.1:8780`（数据隔离在 `.avera-sandbox/`，全量列入 `.gitignore`）
- **最近交接摘要（≤5 条）**：
  1. **2026-12-09 16:37**：完成 M0 + M1（双库大脑、三源只读接入、无痛迁移向导、`?v=1` 派生资产契约与快照留存清理）。
  2. **2026-12-09 16:48**：对齐 `DESIGN_ENGINEERING_GOVERNANCE.md` 与 `DESIGN_UI_RULES.md`（FUSE `ENOENT` 精判、统一服务端 `marks`、四大治理 CLI 工具、活索引）。
  3. **2026-12-09 17:02**：完成 Web 四页真实场景引导重构（真实 `amane/data` + `amane-user/data` 双目录、Emby 动态表单、2×2 四通道网络卡、热备下载还原闭环）并迁入原版 `1024×1024` 3D 蔷薇丝带 Logo，M0+M1 获用户验收通过。
  4. **2026-12-09 17:15**：完成 M2 核心（Schema v2 自动快照升级、热更规则包+自动回滚、前后缀自学习、Tier 0/1/2 刮削、异常收件箱、LLM 七道保险丝+补译、预告片代理、智能洗版回收站）。
  5. **2026-12-09 18:02**：完成 M2 17 路多源扩容 + 23 样本零 Mock 外网实刮 + YuNet v3 真人脸裁图 + 红队收口修复（`streaming.py` 管道防死锁、`quality.py` 同卷原子回收与 `:ro` 导出、`legacy_amane.py` 多库转正、`normalizer` 严校日期、`LocalDirProvider` 接入自学习前缀、`recompute_from_cache` 保本地裁图、Web 卡片展示标题自定义），打 M0–M2 干净本地提交待进 M3。
- **已知注意事项**：
  - 任何修改 `packages/design-tokens/tokens.json` 后必须跑 `python tools/gen_tokens.py`；
  - 碰真机/模拟器前必须先跑 `python tools/device_gate.py`（当前默认 `DENIED`）；
  - 下一步待进入 **M3（全场景 AI 体验、自治管家、分来源订阅池、六槽位插件与原生 MCP）**。
