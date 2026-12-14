# AVera 保留现有体验与双入口协作登记

2026-12-14 14:47（香港）从 main 83c6336 开始。用户指定共同策划，Gemini 4 Neon 主责前端，Codex 主责后端。入口可互换，职责固定。

1. 功能归属 — 保留已打磨的 AVera，按用户结果判断升级，允许从任一端继续。
2. 本轮 — 共同策划、保存起点、验证协作和已声明的冻结项、对照迁移与追更。Neon 只读审查前端并给出验收标准，Codex 整合共识、维护后端保护工具。暂不更改产品行为。
3. 写入范围 — 本登记、AGENTS.md（共享入口）、docs/ROADMAP_VISION.md、docs/DESIGN_PRODUCT_VISION.md、docs/DESIGN_PRODUCT_ACCEPTANCE.md、docs/DESIGN_AMANE_PARITY.md、docs/ai-context/CURRENT_STATE.md、tools/check_frozen.py、tests/test_m0_gates.py、CHANGELOG.md。本机快照、协作适配和测试证据仅留在忽略目录。
4. 公共件 — 治理入口、规划和校验，不写业务代码、播放参数、版本、用户向日志与发布物。
5. 并发 — 仅发起端整合本批，另一端只读，移动分支不写入。提交或工作区变化时复核差异。设备、正式服务和个人片库不在本轮测试范围。

## 2026-12-14 15:00（香港）交接

双向 CLI 评审通过。Codex 发起时由 Neon 读正式 Web 副本独立列反例。换端演练中，Neon 只靠当前交接选中双版本弹幕，调用 Codex 并准确引用本轮独立回执。采用分批、单次互评，未开启后台同步。前端关注切源旧请求与多个入口，后端要求追溯来源身份、无版本旧数据不擅自归并。只读评审不代表已验证实际改动。

本轮登记的保护工具和策划资料已整合，无业务文件写入，解除本轮公共件占用。阶段 0 仍待继续。两项产品反例、三项旧检查失败和下一项见[当前交接](../CURRENT_STATE.md)。
