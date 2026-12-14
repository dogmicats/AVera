# 新盘接入的前十分钟 · 共同策划记录

1. 2026-12-14（香港），起点 ea4b80e。用户提出新装场景和可回退的 NAS 测试授权。Codex 整合本轮策划，Gemini 4 Neon 负责前端评审。
2. 当前仅落实首发标准和先后顺序。扫描调度、跨端能力展示及 NAS 实测尚未执行。独立开发批次另登记。
3. 仅写本登记、`docs/ROADMAP_VISION.md`、`docs/DESIGN_PRODUCT_ACCEPTANCE.md`、`docs/ai-context/CURRENT_STATE.md`。
4. 公共件为首发标准、NAS 验收边界与下一项。保留原迁移验收、追更外站覆盖计划、前端及策划未提交改动。
5. 本轮没有并发写入、正式部署或 NAS 资源占用。Neon 通过本机订阅 CLI 对脱敏材料给出独立策划意见，未授权其读取私人媒体。

## 对照与裁决

- Codex 核对 `server/providers/local_dir.py:544,619` 和 `server/api/v1/router.py:1275`。普通全盘扫描先收集文件再逐项处理，前端 `apps/web/src/components/admin/MigrationWizardPanel.tsx:303` 等待扫描返回。仅给队列排序无法解除第一屏等待。
- `server/ingest/pipeline.py:549–559` 先取最早创建的任务。不能因第一部进入了长耗时步骤，就把后续所有首屏条目挡住。优先考虑边发现边发布、分阶段让出执行机会、批次中断可续，不改播放内核。
- `server/ai/llm_core.py:208` 按任务配置判断，`server/ingest/pipeline.py:1089,1170` 已有部分跳过策略。`apps/web/src/pages/HomePage.tsx:531`、`DetailPage.tsx:415,632,801`、`StoryModePage.tsx:491` 的入口条件不同。已有章节和已有小说是两种成果。保留可用的离线能力，不能靠是否有密钥决定所有入口。
- Neon 同意先保首次可播，再核验外站漏报。明确反对仅把全量枚举后的条目提权，指出快速滚动淹没详情、封面补齐导致误点、已有成果误藏等反例。采纳为首发打回条件。退出可见区撤销优先级，保留共享工作和已完成成果。其他端仍待逐一核实。
- 用户允许后续各批在其真实 NAS 上做可回退测试。按[验收契约](../../DESIGN_PRODUCT_ACCEPTANCE.md)使用隔离实例。授权无需重复询问，不能推定 NAS 已备份、已通过回退演练或允许不可逆操作。
