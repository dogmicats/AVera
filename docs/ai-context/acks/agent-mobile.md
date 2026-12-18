# Agent Mobile (`m4/mobile` · `AVera-wt-mobile`) 并行施工登记

- **登记时间**：2026-12-09 21:54
- **分支 / 基线**：`m4/mobile` @ `a8c313f`

## 1. 功能归属（用户视角）
- AVera 跨平台移动端 App（Android + iOS 共用一套 Flutter 源码），原生 Impeller 120Hz GPU 渲染 + `media_kit`（原生 `libmpv`）零转码硬解播放，视觉与交互对照鸿蒙真源码 1:1 拉齐，同时配通 GitHub Actions 自动产出 Android APK 与 iOS 无签 `.ipa`。

## 2. 手上任务
- **Wave 1**：初始化 `apps/mobile/`（统一包名 `io.github.dogmicats.avera` + 3D 蔷薇丝带 `A` 图标）；接入 `avera_tokens.dart`、`EdgeLight`、`GlassKit`、LAN/WAN 双线自动切换 + 扫码登录 + Keystore/Keychain 凭据、`formatDisplayTitle`、`MarkBadges` / `SortSheet` / `FilterSheet`；攻克三大硬骨头（`media_kit(libmpv)` MKV HEVC 10bit + ASS 字幕 + 分色章节/只看剧情 1.5s 回看 + 字幕样式微调 + 浮窗/PiP/后台音频/锁屏即停；刷一刷 0ms 预加载切源 + 内联台词 `hardsub` 防重影；反差 3D 翻卡盲盒按 `aspect_ratio` 锁槽位 + 背面预解码 + 阶梯波浪翻转）；跑通核心 5 页（首页 / 片库 / 详情 / 播放 / 刷一刷）并配通 `.github/workflows/build-mobile.yml` 在 Ubuntu + macOS Runner 编出 Android APK 与 iOS 无签 `.ipa`。
- **Wave 2**：补齐全部 6 大一级领域与《旧版功能全量继承基线》全部页面（活体演员页/衣橱/写真/共演、发现/AI 桥段墙/视觉频道/剧照抽卡/三维搜、分来源订阅池与滑卡/追更雷达/磁力 ED2K 复制、六类收藏、动态智能片单与片段精选、天梯榜、14 项统计与年度报告、视觉轻小说故事模式、高级筛选、在线字幕工作台、离线下载与 Wi-Fi 开关及缓存配额、投屏与口令、自治管家战报卡与次级处理页、设置与云端偏好同步、双口径更新日志）；完成 8 套宝石色巡检与四种边界态验证。

## 3. 计划改动路径（严格限于独占边界）
- `docs/ai-context/acks/agent-mobile.md`
- `apps/mobile/**`（完整 Flutter Android/iOS 项目源码、测试、图标资产与原生平台配置）
- `.github/workflows/build-mobile.yml`

## 4. 是否触碰公共件
- **否**。严格只读消费 `packages/design-tokens/generated/avera_tokens.dart`、`packages/design-tokens/assets/`、`packages/api-schema/openapi-v1.json` 与 `server/` 接口；绝不修改 `server/`、`packages/`、`deploy/`、`apps/harmony/`、`apps/web/`、`apps/desktop/`、`VERSION`、`CHANGELOG*.md`、`AGENTS.md` 或 `docs/DESIGN_*.md`。

## 5. 已知并发风险
- 当前 `device_gate.py` 状态为 `DENIED`，操作任何安卓真机/模拟器 `adb` 前须先校验 `python tools/device_gate.py`；
- 如需共享 `:8780` 沙盒服务，仅执行只读联调或在修改本地登录会话/偏好测试前注意与并行会话隔离，不破坏主库；
- `.github/workflows/build-mobile.yml` 推送远端触发 CI 验证前需确认分支推送边界（或先就地做完整本地校验并按规则处理远端推送）。

### 2026-12-18 21:07:23 香港 · 小屏大字下保留首页常用入口

N09-mobile-header、N09-mob-verify。旧版和加入更新能力的隔离副本均复现六处失败。原始顶栏在 320 × 1.8 溢出 2.8 个逻辑像素。前端同题候选缩减品牌、保留读屏标识和搜索目标区。主线补满 24 项后再现中间计数溢出 9.9 个逻辑像素，按动态字级和上限保留空间。320、360、390、600、720、840、1024 宽度分别使用 1、1.35、1.8、2 倍，核对无溢出、两个操作区不重叠和逐次点击搜索，只在隔离环境使用合成数据。有字体的截图另验 320 与 390。

另外四种版本选择原断言漏了既有“文件”前缀，一处未区分普通用户可下载权限。保留旧断言中的时长、版本、未知时不自动选、无写入及无权时不读选项，增加有权但未配置下载器的相反样本。移动全套 246 项在本机 Flutter 测试引擎通过，实体设备、发行包安装待验。没有连接用户手机或真实账号。
