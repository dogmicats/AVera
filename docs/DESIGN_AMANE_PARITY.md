# 旧体验与迁移对照 · 第一批

## 起点

用户指定后端和正式 Web **0.3.5-m3.5.1（2026-12-14 14:35 完成，香港时间）**。以当时无未提交改动的 Git 对象为恢复依据，不能只靠版本号。另三个分支记录各自原貌，不视为已合入或已验收。

| 范围 | 提交 | 说明 |
|---|---|---|
| main | `83c633690b5f0b78970b627e3078ca8945c6ca83` | 服务端与正式 Web，含现行桌面源码 |
| m4/harmony | `d68790744e2ec9f361e15ef1b7c195a67b246351` | 鸿蒙分支独立快照 |
| m4/mobile | `99d8953b0ae4d5a1ba577a8a8ca96ba8533717fb` | Flutter 分支独立快照 |
| m4/desktop | `6f70f45919a513367cf08ba6acc04a69a72a5374` | 早期桌面分支，禁止覆盖更新的 main |

本机忽略目录 `.avera-local/baseline-83c6336/` 保存 Git 完整历史包 `baseline.bundle` 和证据。已从包独立还原裸仓，核对四个引用并运行完整性检查。仅有已提交源码，不含运行数据、依赖、媒体及个人配置。恢复时先在独立位置检查，禁止覆盖活动工作区。跨机器不假设这些文件存在。

## 这份基线怎样使用

下表保留起点的实际反例，不能把历史打回直接套到今天。按[接入与搬家](ROADMAP_VISION.md#接入与搬家)分别核查 A04、D01、D02，沿用[弹幕单项决定](ai-context/acks/dual-version-danmaku.md)。B02 的无片源反例另见[库存复查](ai-context/acks/subscription-inventory.md)，后续覆盖范围见[新盘和追更恢复](ai-context/acks/first-run-baseline.md)。已核实的改进同样受保护。

## 对照记录

表内行号指起点源码。旧版定位相对 Amane 的 `amane-hap/entry/src/main/ets/`。发现差异不等于已经证明退化。必须保留原始反例。

| 路径 | 应保留的细节 | 证据与裁定 |
|---|---|---|
| 首页 | 全幅主视觉与续播、挑片范围和换一批、每日影片与桥段及用户编排 | `apps/web/src/pages/HomePage.tsx:319,562,924`。已拍 Web 首屏。合成旧库中续播出现缺图，不作为视觉通过依据。弹层打开时的轮换及恢复位置待验证 |
| 片库与站外榜 | 片库只呈现已拥有。外跳发现后，默认未收录并区分已收状态 | `apps/web/src/components/media/CreatorWallView.tsx:533`、`CreatorDiscoverView.tsx:316`。Neon 静态主审，真实来源与普通账号待验证 |
| 弹幕搬家 | 旧 `pages/MyAnnotationsPage.ets:152,407` 按文件归组与跳转。保留同一作品不同版本的独立记录 | **打回**。`server/db/migrate_v3.py:1603–1623` 以作品、毫秒、正文去重，遗漏文件版本。两个版本在第 45 秒各一条同文记录，导入后 2 → 1，两次增量仍为 1。修复须验证老数据无版本时的兼容与幂等 |
| 从不同入口看同一条弹幕 | 跳到原版本原时间。切源后读写都跟随当前版本 | `apps/web/src/pages/MinePage.tsx:1052` 带版本参数，`DetailPage.tsx:1424` 缺参数，`PlayerPage.tsx:156,173,1306` 当前源与批注所用标识有差异。Neon 和 Codex 已交叉核查源码，点播与切源竞态待实测 |
| 收藏与个人表达 | 旧 `ext/collections/CollectionSheet.ets:14` 可不分类、可多选。`pages/MyCommentsPage.ets:28` 可编辑删除。评分、评价、弹幕各自保留 | 尚需真库对照归属、可编辑性、版本和跳转。数量相同不构成通过 |
| 关注到实际入库 | 想看不能因建档结束。已拥有但暂时离线保留归属 | **打回**。`server/ingest/pool.py:299–301,724–734` 无片源也可能转为 fulfilled，`apps/web/src/pages/RadarPage.tsx:108` 显示已入库。隔离样本确认片源数 0 仍转为已完成。须分开核验归属、满足条件和在线可用性 |
| 挑片连续性 | 返回时保留筛选、滚动、待审池视图。找相似应抵达目标画面 | Neon 提出 `LibraryPage.tsx:234`、`RadarPage.tsx:240` 和 `DetailPage.tsx:1227` 的状态风险。先复现再决定方案，不直接替换页面 |

## 证据范围

- `login.png`、`home.png`、`library.png`、`discover.png`、`radar.png`、`mine.png` 来自起点源码构建的正式 Web，在 1440×900 无头 Chrome 使用临时账号、回环地址、独立数据库及合成样本拍摄。未用个人资料。没有验证真实视频质量、真机和外部来源。播放器参数静态核对不等于播放通过。
- `http.txt` 为同一隔离实例的真实 HTTP 冒烟结果。22 项通过，0 项失败。两项专项反例另记 `counterexamples.txt`。从目标仓根目录以项目环境运行留在本机的 `repro.py` 时把当前仓根加入 Python 模块路径，只在临时库中操作。
- 同批检查另有三处在原始快照复现的失败。`tests/test_design_49b5545_features.py:235`、`tests/test_m3_ai_caretaker_eco.py:619` 对工具数量分别期望 25、13，实际 28、14。需核实新增能力和权限范围。`tests/test_m3_ai_caretaker_eco.py:1165` 对单块上游读取期望 1，实际 5。需分别查预读、并发与缓存命中。现保留原测试，未裁定原因。
- 下一批优先复验两条已打回的路径，再补真实库、设备与版本差异。禁止将未验证项标成完整继承。
