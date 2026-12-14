# 追更与实际入库 · 2026-12-14 15:32（香港）

1. 功能归属：Codex 接手后端与整合，起点 b918fe2。用户希望持续收到感兴趣的作品，只有资料不能结束等待。
2. 本批：订阅池、自动入库、追更雷达、批量查缺对齐实际可见片源。保留离线归属，已选升级须满足同一版本，重复扫描不重复推送。按实际入口验证。
3. 路径：`server/ingest/pool.py`、`server/ingest/inventory.py`、`server/ingest/pipeline.py`、`server/rbac.py`、`server/ai/search_and_curate.py`、`server/compat/m35_compat.py`、`server/api/v1/router.py`、`server/api/v1/m3_router.py`、`tests/test_m3_ai_caretaker_eco.py`、`tests/test_subscription_inventory.py`、本登记、`docs/ai-context/CURRENT_STATE.md`、`CHANGELOG.md` 和 `CHANGELOG.user.md`。
4. 公共件：后端库存判定与订阅统计。保留已有播放、评分公式、页面布局和筛选。不为修复历史误判而自动恢复旧任务或重发外部动作。
5. 并发：本次只有后端写入。保留前端和策划未提交内容。Neon 已建议用同一服务端结果区分建档、离线和拥有，本轮五小时剩余额度为零，独立复核待补。仅用隔离合成样本。

补充登记：`tests/test_design_49b5545_features.py` 原测试以无片源建档断言已在库。保留其对有片源及可升级的正向断言，同时补未入库可搜的反例。

## 2026-12-14 15:42（香港）本机结果

- 起点反例已排除。原 `server/ingest/pool.py:299–301,724–734` 把资料行也当成拥有，转成想看后又丢失了升级要求。改为可见片源举证，按同一份片源检查已知版本等级、中文字幕与清晰度，原排序公式与发现阈值保留。只有资料时仍能搜到，未授权的片源不会参与。是否在线取扫描状态，不在列表里探测网盘。
- 原 `server/ai/search_and_curate.py:1715,1926,2055,2482,2673` 与 `server/api/v1/router.py:1700` 也把建档计为收录，现用同一片源条件。雷达待审记录进入待审筛选。重复拉取保留想看、延后和原目标，忽略按账号隔离。
- 本机 `.avera-local/subscription-inventory/` 保存正式 Web、Chrome、隔离测试库、回环 8780 下的 `wanted.png`、`fulfilled.png`、`http.txt` 与复现脚本。HTTP PASS 19 / FAIL 0。生成两秒本地样片，按只读库扫描，1 份片源，Range 返回的 64 字节与文件相符。重复对账仅继承 1 条备注。临时离线/恢复和质量组合用隔离记录模拟。早期试验的 sample 目录会被当作样片目录过滤，正式验证使用独立 media 目录。
- 前序错误结束的记录没有保留原决定，可能是已主动移除的旧藏。本批不批量复活、不重发。没有真实外站全量漏报率、真实 NAS 断挂及独立 Neon 复核证据。影响限于本次订阅与查缺判定，未添加新页面或后台抓取。释放本批公共件。
