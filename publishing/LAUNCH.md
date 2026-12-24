# AVera 首发前核对与上线顺序

**暂缓转公开。** 本地 README 和官网已接入长短两版产品影片。对外发布前，仍需核准发行候选、第三方授权与远端状态。

## 本轮发布展示

本轮仅调整展示材料。范围到 README 与首页视频可播放、旧入口校正、导览方案可评议为止。沿用已确认的长片剪辑，不改正式应用，不替换功能导览为小视频。详细差异、覆盖条件和后续镜头见[内容核对与拍摄提案](SHOWCASE_REVIEW.md)。

- [仓库首页](../README.md) 先看完整 30 秒静音预览，点击进入有声 MP4。支持减少动态效果的阅读环境使用静帧。保留相对文件路径与命名锚点。
- [官网首页](../showcase/index.html#film) 横幅下是可跳章的完整版。可切换[30 秒版](../showcase/index.html#trailer)，再用五张功能卡进入导览。第四张卡保留[原片试读](../showcase/index.html#novel)。
- 演示库的截图和片段只作本地预览。公开发行需单独确认长片、短片、动图、封面、剧照和声音等材料的使用范围，并在目标平台核验实际渲染。权限和发布状态以最新的放行记录为准。

## 前次本地复核记录

香港时间 **2026-12-24 01:05**，在准备正式发布到 GitHub 前完成全量代码门禁审计与交付件更新：
- **产品与文案同步（12 月 21 日 – 24 日）**：补齐故事书架（已成书 / 选稿台分离与阅读器三档无声高清短动图）、国产/网黄独立频道与片源误识别安全纠错、短剧专注本地片库追更与分集差额嗅探（下线旧外部榜单）、刮削中心重构与过期云盘目录自动清理、下载中心右侧抽屉与通道失败自动转备用、字幕管理实时健康灯与原地解锁、15 分钟统一空闲 AI 自动补齐（观影自动避让）、系统设置台全面白话化与独立「空间占用」页（180 张数据表中文明细）、追更雷达高清封面与全部关注演员真实作品数统计，以及多端同步（Web / Windows 桌面端 / 鸿蒙真机已签装 / Android 源码同步）。
- **代码、隐私与合规审计**：补齐 `tools/mcp_permissions.json` 全量新增路由审核并通过 `tools/check_mcp_surface.py`；为 5 份可选视觉单测加上 `pytest.importorskip("numpy")` 修复无 `[vision]` 时的 CI 收集报错；清理鸿蒙客户端中遗留的代理占位内网地址、旧外链与过时署名文案；核验全仓 Python / npm / Rust / Dart / ArkTS 依赖零 GPL 静态混入并产出根级 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)；`pyproject.toml`、`deploy/Dockerfile` 与 `tools/release_files.py` 均已对齐 `README.md`。
- **转公开前仍需用户拍板的 2 项**：① 是否将 `VERSION` 及各端版本号统一升为正式版（如 `1.0.0`）并执行 `publishing/check.py --release`；② 历史提交 `ebc8d19` 中曾包含已从当前工作树清理的鸿蒙代理占位内网地址，公开发布前需决定洗历史或另起干净公开提交线，再执行远端推送、建标签与转公开。这份历史记录对应当时的素材清单。本轮新增宣传片及派生文件见[素材记录](ART.md)。以下首次快照为较早记录，公开前以最新审计为准。

**展示范围**　五个内容页、一个旧链接跳转页、一个 404 页和七份文档。总览用播放器、视觉小说和全库搜索实拍介绍 AVera。下方五个功能模块使用四幅正片画面、一幅指定写真和相应的 NAS 操作截图，见[取景清单](ART.md)。全库挑片展示真实结果，单片操作统一用 IPX-643。五段之后单列 [AI Native](../showcase/index.html#ai-native)，给出[接入步骤](../showcase/features.html#mcp)。站点可看大图、读原文和点插图播放。

**外部 AI 接入**　授权页取自 NAS 隔离验收环境，三张局部图只保留导航和权限面板。另用本机临时库直连 MCP 接口，核对按连接授权与撤销。只读能查询，不能建片单。用整理权限建立「还没看的中字片」，并用同一账号通过网页片单接口核对结果。看完后原片退出，目录新扫到无中文字幕的文件不加入，扫到带中文字幕的文件才加入。管理员另开写入后，核对私有插件草稿、试跑、重载和启用。测试订阅源含三部，跳过已有片源的两部，只把缺的一部送入待审池。此例用临时可写插件目录，未连接用户的片库或外部助手。发布前再从目标客户端连一次正式候选。

**字幕（12 月 15 日）**　NAS 上 IPX-643 的手动在线搜索返回 14 个候选，选了「正文已验」的 84 分与 54 分两份用于[对照](../showcase/assets/score.png)。当前工作区另在临时库里核对了入库自动流程。两份匹配分同为 82 的同源字幕，完整稿 465 条，正文 95 分，综合 90 分。截到前 15 分钟的一份有 122 条，正文 45 分，综合 60 分。自动保存的 465 条与完整稿一致。新片入库时，读不到正文或未到默认 75 分不保存。旧片自动巡检默认 60 分。重扫已有缓存时没再请求候选。正式候选还要用实际字幕来源复核一遍后台自动任务。

**本地图像分析（12 月 15 日）**　工作区的内置 SigLIP 2 引擎可按需安装约 393 MiB 模型。复核过三份模型文件的摘要。在隔离库限定使用 CPU 后，三张图各得到一条 768 维向量，文字查询和按图查相似均有结果。模拟内存受限和空闲不足、缺模型、外部服务不可用时，分别验证了本地引擎和轻量 64 维找图的回退路径。正式候选仍需在目标 NAS 上核对首次下载、索引与内存限制。画廊截图只说明已有界面和内容。

**分组与批注**　当前工作区在临时库核对了年份条件预览、分组保存、重算与新增条目。批注可按个人记录里的文字找回，重播前核对原文件。文件离线或版本不明时保留记录。单独区分「按描述找」里的剧情台词和「我的观影记录」里的个人批注。

## 首次核对快照

香港时间 **2026-12-15 00:27** 复查远端，**00:30** 复查本地主线 `a54efa9`。发布时须以最终选定的干净提交重新核验。

| 范围 | 当时看到的事实 | 公开前的处理 |
| --- | --- | --- |
| GitHub 仓库 | 私有。默认分支 `main` 头为 `2307837`，只有治理入口和 5 份设计文档。本地同一分支领先 145 个提交，远端未识别根许可。 | 明确选定一份经整合验收的候选。复核远端默认分支实际包含源码、[PolyForm Noncommercial 1.0.0 许可](../LICENSE)、说明、必要声明和文档。仅推一次首页会漏掉其依赖。 |
| 公开范围 | 还有 `m4/mobile` 开发分支。4 次 Actions 运行，3 次成功、1 次失败，6 份尚未过期的构建附件，含 Android 安装包和未签名 iOS 文件。 | 在私有阶段检查所有分支、PR、历史运行日志、附件、提交信息、议题和外链。转公开会公开 Actions 历史与日志，见 [GitHub 可见性说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility#making-a-repository-public)。需清理时先列对象并另外确认。 |
| 对外入口 | 0 个标签，0 个 Releases，Pages 未开启。仓库有描述，Homepage 未填写，Topics 为空。Issues 开启，Wiki 和 Discussions 未开启。 | 先保留一个教程来源，避免 Wiki 复制过期。正式站验证后填写 Website。仅在有维护人时增加独立讨论区。 |
| 历史与公开内容 | 本机 pre-push 与仓内脚本相同。159 个本地可达提交的作者和提交者符合项目身份规则。现有规则覆盖核对了 732 个已跟踪路径、2,351 份历史文本对象及提交说明，未命中既有拦截规则。 | 同期 29 份二进制对象、截图内容、地址示例、固定盘符、内部讨论、未提交文件和远端附件仍须按用途复读。规则未命中不代表全部历史都能发布。 |
| 版本 | 现有根版本、双日志、冻结项与样式检查在当时的工作区可通过。根版本仍是内部版本。各端的版本基础数字与根版本不同。 | 用下面的跨端补充检查定位。不要把研发阶段、留存序号或模拟器运行结果写成正式支持。 |
| 物料与使用证据 | 本机 Windows 留存样本能对上归档散列，ZIP 完整性可读。尚未确认最终安装包、公开容器拉取、移动端实机同版回归或所有外部来源。 | 见[第三方核对](NOTICES.md)和[项目验收契约](../docs/DESIGN_PRODUCT_ACCEPTANCE.md)。最终安装包要从实际下载入口重测。 |

### 需要整合端处理的具体位置

1. `tools/check_version.py:30–49` 只比较根版本和 Python 基础版本，后续主要核对双日志。它没有覆盖 `apps/web/package.json:4`、`apps/desktop/package.json:4`、`apps/desktop/src-tauri/Cargo.toml:3`、`apps/desktop/src-tauri/tauri.conf.json:4`、`apps/harmony/AppScope/app.json5:5–6`、`apps/mobile/pubspec.yaml:4` 和 `apps/userscript/avera-companion.user.js:4`。让统一版本脚本提供正式值，再比对应用内显示、递增构建号、安装包文件名、镜像版本和标签。当前差异可能属于分阶段开发，不能据此判定安装故障。
2. `tools/check_secrets.py:105,117,153` 的全树模式检查已跟踪文件并跳过部分文件，推送模式的端点差异也无法代表每个历史对象。保留现有门禁，另审所有拟公开历史、二进制、构建上下文及发布附件。只记录文件、位置和类别。遇到真实私密材料停发，处理方案单独确认，不擅改历史。
3. `tools/build_portable.py`、`deploy/Dockerfile`（现已通过 `tools/release_files.py` 统一带入 `LICENSE`、`YuNet-MIT.txt`、`tokenizers-Apache-2.0.txt` 及依赖清单）与 `.github/workflows/build-desktop.yml` 仍须在最终正式包产出后逐件复核模型与播放库许可。完整分工见[材料表](NOTICES.md)。
4. `deploy/compose.standalone.yml:5,26–32` 保留了浮动标签和只读媒体挂载。发布时给出对应固定标签或镜像摘要的说明。对最终镜像另查包可见性，并在未登录环境验证能拉取。[GitHub 容器注册表的权限和可见性](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)可与仓库分开设置。

### 早期搜索界面的桥段检索记录

在 NAS 网页全库搜索切到「按描述找」，搜「养育」。[桥段结果](../showcase/assets/dialogue.png)指向 IPX-643 第一幕「姐弟困境」，章首为 00:11，命中的代表台词在 00:14。点进[版本选择](../showcase/assets/pick-version.png)，选定可播放的文件后，[播放器](../showcase/assets/play-14.png)在约 14.14 秒处打开。展示站把这三个原生界面按顺序放在一起。

较早的独立测试库另核对过按标题、梗概、代表台词检索，缺少台词时间时采用章首。正式候选要同时验证两种时间来源，避免把章首、台词时间与小说插图播放位置混用。

### 真实片库的画面与发布范围

独立浏览器在 NAS 已部署的 AVera 网页上取景。包括演员资料、衣橱、出品曲线、共演、画廊、分类入口、筛选、相似画面、剧情搜索、推荐、盲盒、刷一刷、今晚候选、选版本、播放器、记一笔和口味画像。未提交收藏、评分、批注、订阅或配置，未触发字幕保存或重生成小说。窄屏图来自浏览器。见[原图与拍摄范围](ART.md)。

- [ ] 逐件核准画面、演员资料与照片、剧情梗概、台词、小说原文、插图、选段、原声和译文的展示权限。用实际封面与素材复核 Pages 和仓库的公开内容要求，再决定托管位置与对外范围。
- [ ] 在同一正式候选检查取景中的入口和结果。补拍各端差异。网页端补拍「我的 → 收藏 → 我的观影记录」搜索批注和「回到这一幕」的结果。现有实拍仅展示记一笔、足迹分类与高光截帧。
- [ ] 用授权测试账号核对旧笔记、不同版本、文件离线和版本无法确认时的去向。分别验证普通想看与特定版本的匹配，防止混用不同文件的画质和字幕。
- [ ] 开放下载时，同步更新 README、Release 和教程里的筹备提示、入口、日期与截图。

## 每个入口只承担一件事

仓内图文用[相对链接和命名锚点](https://docs.github.com/en/get-started/writing-on-github/getting-started-with-writing-and-formatting-on-github/basic-writing-and-formatting-syntax#custom-anchors)。[仓库首页](../README.md)用短片和多版本示例解释作品档案。[官网](../showcase/index.html)用长片展示挑片过程。[导览](../showcase/features.html)保留可查的操作说明。[仓内上手说明](START.md)为离线下载和未开站阶段提供入口。[首版正文](RELEASE.md)只讲本版的变化、选择文件、升级风险和已知限制。[反馈说明](COMMUNITY.md)给出最少披露的报告方式。[选图说明](ART.md)包含配图用途、来源和后续取景要求。

| GitHub 位置 | 建议填写或操作 |
| --- | --- |
| About | AI 时代的自托管成人影音库。按作品管理收藏，随时重温标记过的片段，根据观影足迹推荐影片。可通过 MCP 让 AI 助手订阅新作、管理片单和定制插件。 |
| Website | 仅在匿名访问验证后填 `https://dogmicats.github.io/AVera/`。保留仓库名大小写。 |
| Topics | `self-hosted` · `media-library` · `media-server` · `video` · `nas` · `docker` · `mcp` · `react` · `python`。仅保留实际相符项。[主题设置](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/classifying-your-repository-with-topics)。 |
| Social preview | 上传[分享图](../showcase/assets/social.jpg)，在明暗模式预览确认标题完整。[官方尺寸及入口](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/customizing-your-repositorys-social-media-preview)。 |
| Issues / Security | 普通问题使用[脱敏模板](COMMUNITY.md)。公开前准备支持范围和私密报告说明，公开后确认[私密报告入口](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository)是否可用。没有实际入口时不要承诺已开启。 |
| Wiki | 现阶段保持单一教程来源。以后确有需要时 Wiki 首页只放「第一次使用、追更与挑片、故障排查、版本更新」四个直达链接。 |

## 发布顺序

### 1. 私有阶段选定准备公开的内容

- [ ] 主线整合端锁定同一提交。逐项完成[首发路线](../docs/ROADMAP_VISION.md)要求的跨端、迁移、真库、容量、升级回退与授权验收，交给用户决定是否放行。交付批次不能代替里程碑放行。
- [ ] 核实所有可达分支、标签、历史文件和讨论内容。逐页检查文字、封面、片名、内网地址和截图。即使站点只上传一个目录，仓库公开后其他已提交文件也能被访问。以[内容政策](https://docs.github.com/en/site-policy/acceptable-use-policies/github-sexually-obscene-content)复核公开用途。不得使用未授权或露骨画面。
- [ ] 逐件检查依赖清单、二进制来源、署名、许可证和商标。重新核对所有准备分发的包，不把应用自有代码的许可扩大到每个依赖。
- [ ] 冻结版本脚本、双日志、构包输入与日期。发布检查在最终干净提交上重跑，记录精确完成时间。只选定本批文件，不批量暂存并行工作区。

本机检查均为只读。前四项沿用项目脚本。第五项核对展示站，第六项补查正式版字段，内部开发版本会按预期被拦下。

```sh
python -B tools/check_secrets.py --all
python -B tools/gen_tokens.py --check
python -B tools/check_version.py
python -B tools/check_frozen.py
python -B tools/check_mcp_surface.py
python -B tools/check_native_parity.py
python -B publishing/check.py
python -B publishing/check.py --release
```

### 2. 准备正式附件与文案

- [ ] 每份附件明确系统、处理器、用途、文件名、大小、签名状态、SHA-256 和升级前动作。已知限制放在下载附近。校验值防止拿错文件，不能替代可信签名。用最终附件验证干净安装、已有库升级、故障恢复与卸载后的资料去向。
- [ ] 核实各架构镜像、只读挂载、空卷首次进入和旧卷回退。单独记录镜像摘要、支持架构、最低配置、持久化目录和服务日志。没有匿名拉取证据不写成可直接使用。
- [ ] 用[首版正文](RELEASE.md)起草。正式标题带实际标签，正文开头加准确完成时间与时区。把「系统 / 架构 / 文件 / 校验值 / 限制」实际清单放到第一屏。发布页用完整的公开地址，不能直接粘贴仓内相对图片路径。教程应指向已通过匿名验证的 Pages 地址，仍未开站时指向相同提交的仓内上手文档。图片可用对应标签的原始文件地址。不要在 Release 使用内部留存版本称呼。
- [ ] 在实际公开前取得对远端推送、正式标签、镜像推送、可见性变更、网站发布和正式 Release 各自范围的明确确认。只有计划、草稿或技术核验不构成授权。

### 3. 先核对 GitHub，再开 Pages

1. 经授权把选定候选同步到私有主线，核实远端提交、CI 和候选实物。远端运行日志和构建结果也须复看。检查默认分支、现存开发分支及保护设置。
2. 经授权准备正式标签和 Release 草稿，核对目标提交，先附加实物再发布。[GitHub 发布管理](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)还说明了不可变发布的限制。镜像单独经确认推送，核对关联仓库和包可见性。
3. 取得正式放行后再转公开。按无登录状态查看默认分支、README、许可证、旧分支和可见的 Actions 历史。先完成匿名拉取核查，再开放安装说明。出现意外公开材料时暂停后续动作，报告范围并按授权止损。
4. 仅在网站发布也获确认后启用项目站。默认目标是 `https://dogmicats.github.io/AVera/`，按[项目站地址规则](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages)确定。不要在私有孵化阶段试开公众站。[GitHub 官方明确提醒](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)，私有仓库的 Pages 也可能对互联网公开。
5. 按下节验证站点，补齐关于页和分享预览。首个正式 Release 在草稿内核对后按确认发布。用干净浏览器逐一下载、验散列、检查镜像、回看主线与版本，再将网页和 README 的筹备状态一起切换为实际可用入口。任何情况下都不要先放失效按钮。

## 项目站部署卡

- **本地预览**　浏览器直接打开 `showcase/index.html`。交互脚本和素材随站点提供，无需安装依赖。离线时仅外部链接需要网络。
- **导出检查**　例如 `python -B publishing/check.py --export .avera-local/AVera-Pages-export`，目标目录由检查脚本新建。检查通过才复制白名单文件。拒绝未审图片和影片、硬链接、符号链接、悬空引用及额外文件。它不修改 GitHub 设置。
- **手动启用**　由有权限的整合端审阅[手动工作流模板](pages.yml.example)，经批准放入 `.github/workflows/pages.yml` 并同步主线。按 [GitHub 自定义 Pages 流程](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages)，在 Settings → Pages → Build and deployment 选择 GitHub Actions，确认 `github-pages` 环境只放行主线。模板不响应普通推送。它仅在目标公开仓库的主线手动运行，上传已审核的静态文件。不要选整个 `docs`、仓库根目录或应用构建目录作为发布源。
- **模板依赖**　本次按 GitHub 发布记录把模板的直接依赖固定到提交，分别是[checkout v7.0.1](https://github.com/actions/checkout/releases/tag/v7.0.1)、[setup-python v7.1.0](https://github.com/actions/setup-python/releases/tag/v7.1.0)、[configure-pages v6.0.0](https://github.com/actions/configure-pages/releases/tag/v6.0.0)、[upload-pages-artifact v5.0.0](https://github.com/actions/upload-pages-artifact/releases/tag/v5.0.0)、[deploy-pages v5.0.1](https://github.com/actions/deploy-pages/releases/tag/v5.0.1)。构建阶段只读仓库和 Pages，部署阶段才声明写 Pages 和签发身份令牌所需的权限。启用前复看上游版本和仓库允许的 Actions。没有在远端运行过此模板。
- **站点验收**　取得发布授权后，在 Actions 中选定已核准的主线提交。退出登录核对项目根路径、子页刷新、各节锚点、手机菜单、旧链接跳转、问答搜索和 404。用无登录窗口看 README 的动图、静帧回退与有声原片入口。核对分享图与发布状态。
- **播放验收**　首页只展示封面，点击才请求影片。核对实际返回的视频类型和分段请求，分别试首屏按钮、按章跳转、手机全屏、长短切换、无脚本、播放失败时的 MP4 直链。静音时能读懂。核对首次访问不会请求私人地址或原片。
- **导览验收**　横幅的播放器、小说、剧情章节应能查看原图。切换所有摄影卡，核对入口确实到达对应使用方法。用「看片」打开小说，核对 00:11、01:52、03:32 三张插图的选段、字幕、主片暂停与关闭后焦点。保留问答、教程和按章可查的目录。
- **正式发布时替换**　README 的筹备提示和本机预览入口换成已验证的教程站、`index.html#novel` 与正式 Release 链接。站点逐页检索「准备」「尚未」「没有公开」「暂未」「仍在验证」「发布进度」「首发预览」「较早」「还没发布」「未开放下载」和英文 `in preparation`，逐项核实内容。更新 `release.html`、教程、问答、分享元数据和下载前提，不做全局文字替换。
- **回退**　留存上一次已验过的静态导出和提交编号。若站点有误，在准备好的修订提交恢复那套文件，重新检查后按授权手动发布。首次上线无旧版时可由管理员暂停发布。对于隐私材料，要另查仓库、历史和缓存。仅下架站点不能撤回已经被下载的文件。
