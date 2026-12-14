# AVera 五端全平台架构与四统一体验契约（方案 A 定案）

> **文档归属**：统筹 / 策划角色维护。  
> **核心铁律**：**拒绝手机端套壳浏览器，绝不重演独立重写导致的功能缺失与 UI 跑偏**；通过「三套原生级渲染端（鸿蒙 ArkTS + Flutter 统一双移动 + React/Tauri 2 桌面与 Web）+ 唯一视觉真相生成 + 逐页 Parity Matrix 强制视觉验收」，实现**视觉 100% 同源、交互逻辑一致、状态无缝接力、全端原生播放手感**。

**逐端核对用户路径**　逐页矩阵与四条完整路径一起使用。A01–A04 分开记录新装、迁移、无模型、普通账号和管理员。C、D 先比原入口、返回位置、当前版本和编辑能力。E01–E03 随每批核对切号、系统预览、耳机、关闭、锁屏、主动后台播放和外部接管，保持下文既有默认值。F01 只在装有插件的端评估附加体验，卸载后复查原入口。 [条目与阶段](ROADMAP_VISION.md#按体验接续开发) · [验收反例](DESIGN_PRODUCT_ACCEPTANCE.md#承诺与打回条件)

---

## 1. 方案 A 全平台矩阵定案

| 终端 | 代码目录 | 技术栈与渲染引擎 | 播放内核 | 定位与验收路径 |
|---|---|---|---|---|
| **HarmonyOS Next** | `apps/harmony/` | **原生 ArkTS + ArkUI**（承袭已验证公版 `v3.0.1` 旗舰基线） | 原生 **`mpv`**（冻结参数） | 移动端审美源头与主力旗舰；真机直接验收 |
| **Android** | `apps/mobile/` | **Flutter（Impeller 120Hz GPU 自绘，非 WebView！）** | **`media_kit`（原生 `libmpv` GPU 纹理直出）** | 彻底取代旧独立 Kotlin 端；本机真机/模拟器逐像素对照鸿蒙验收 |
| **iOS / iPadOS** | `apps/mobile/` | **与 Android 100% 同源 Flutter 代码**（零独立重写） | **`media_kit`（原生 `libmpv`）** | 经 Android 验收完备后由 CI（macOS Runner）产出无签 `.ipa` 供 AltStore/SideStore/TrollStore 自签安装（+ Web 端零门槛兜底）；发布前由 iPhone 内测志愿者复核手势/音频 |
| **Desktop（Win/macOS）** | `apps/desktop/` + `apps/web/` | **Tauri 2 + React 19 + Vite 7 + Tailwind v4**（承袭完工首版 `amane-desktop`） | 嵌入原生 **`libmpv`** 全格式零转码 | 大屏效率与画质巅峰：键鼠红利 + 钥匙串 + 老板键 + 无边框沉浸窗 |
| **Web 全平台** | `apps/web/` | **同源 React 19 SPA**（`server/` 同源静态托管，零 CORS） | `Artplayer`/`Vidstack` + `JASSUB` + Direct Play / Remux / 外部播放器逃生舱 | 零安装全设备可达 + 管理工作台 |
| **浏览器伴侣** | `apps/userscript/` | **标准油猴脚本**（Tampermonkey / Violentmonkey） | 唤起 AVera 桌面/Web 播片 | 浏览 JavDB / JavBus 实时库内徽章 + 单片拉入 + **想看/片单页一键全量导入订阅池（零爬虫风控）** |

> **为什么方案 A 是唯一同时兼顾“顶级手感”与“零掉队”的最优解？**
> - **移动端零套壳**：Flutter Impeller 提供 120Hz 硬件光栅化、真正的弹簧物理手势、自定义 Shader 渲染四层光学描边与动态氛围光；`media_kit` 以零拷贝纹理直接嵌入原生 `libmpv`，**鸿蒙 / 安卓 / iOS / 桌面四端实现统一 `mpv` 内核**，刷一刷上下滑 0ms 切源绝不出现 WebView 穿帮与掉帧。
> - **研发面高度收敛**：全局仅需维护「鸿蒙原生」「Flutter 统一双移动」「React/Tauri 桌面与 Web」三套高品质渲染端，全部薄壳消费 `server/` 统一大脑。
> - **iOS 合规分发预案**：鉴于 App Store 严审成人向应用，客户端外壳与默认文案一律保持**「通用私人影音库体验层」的中性设计**（站点刮削规则全部位于服务端外部规则包）；主力分发走 GitHub Releases 自动构建的无签 `.ipa`（兼容自签生态）+ iOS Safari Web 端兜底，同时为未来若尝试 TestFlight/商店留出合规余地。

---

## 2. 视觉唯一真相源（`packages/design-tokens/`）

**严禁套用任何后台模板皮肤（Ant Design / DaisyUI / 传统 Emby 表单风），严禁任何端手抄色值。**
所有视觉参数集中定义在 `packages/design-tokens/tokens.json`，由 `tools/` 自动编译输出为：
- Web / Desktop → `tokens.css`（CSS Variables）
- HarmonyOS → `ThemeTokens.ets`
- Android / iOS（Flutter）→ `avera_tokens.dart`

### 2.1 黑曜石根底与 8 套受控宝石色系
恒定黑曜石根底 `--bg-root: #0B0B0F`、主文字 `--text-primary: #F4F4F7`，每套宝石色均带 3–5% 同色相温度偏移的浮层与卡片底，彻底消除暖色主题贴冷灰卡片的割裂感：

| key | 名称 | `accent` | `accent2` | `ink`（暗底亮字） | `soft` | `onAccent` | `bgRaised` / `card` / `cardHi` |
|---|---|---|---|---|---|---|---|
| `rose`（默认） | 蔷薇 | `#D95382` | `#F28CB0` | `#FF9EBF` | `#331724` | `#FFFFFF` | `#161215` / `#1E181C` / `#282026` |
| `violet` | 暮紫 | `#7E62E8` | `#B197FC` | `#C2B0FF` | `#251D44` | `#FFFFFF` | `#13121B` / `#1A1824` / `#242131` |
| `indigo` | 深海 | `#4E7AE6` | `#80B3FF` | `#96BEFF` | `#18243E` | `#FFFFFF` | `#11141C` / `#171B26` / `#202635` |
| `teal` | 松石 | `#2BA89C` | `#6ADBD0` | `#78E2D7` | `#11302E` | `#071D1B` | `#111718` / `#161F20` / `#1F2B2C` |
| `mint` | 青苔 | `#45B075` | `#86E0AC` | `#8EE6B4` | `#142F20` | `#081E12` | `#111714` / `#161F1A` / `#1F2B24` |
| `amber` | 琥珀 | `#D4913B` | `#F4C97E` | `#F6CD84` | `#332512` | `#1A1105` | `#171410` / `#201B15` / `#2B241C` |
| `coral` | 赤陶 | `#D96857` | `#F6A192` | `#FFA798` | `#361C18` | `#FFFFFF` | `#171212` / `#201918` / `#2B2120` |
| `graphite` | 月银 | `#B8BFC9` | `#E4E8F0` | `#DFE4EC` | `#22252C` | `#0B0B0F` | `#131418` / `#1B1C22` / `#25272F` |

### 2.2 四项标志性视觉语言全端 1:1 复刻
1. **`EdgeLight` 四层光学描边**：① 顶边 18%→0 竖直柔光；② 4px 内衬微光（8%）；③ 内侧 1px 暗断面（`rgba(0,0,0,0.20)`）；④ 外圈 1px 头发丝亮边（30%）。在 ArkUI、CSS 与 Flutter CustomPainter/Shader 中像素级一致。
2. **`GlassKit` 分工**：导航与分段为整条磨砂玻璃；次级动作为圆角液态玻璃胶囊；主 CTA 为 `accent → accent2`（详情页吃动态色卡 `dominant → secondary`）线性渐变 + `onAccent` 自动对比度字色 + 同色柔光外晕。
3. **Dynamic Ambient Glass**：封面三段无边界羽化 + 上半屏双色 OKLCH 径向柔光色斑 + 450ms 平滑切场。
4. **品牌图标**：全端统一使用 3D 蔷薇丝带 `A` 图标。

---

## 3. 统一信息架构、交互契约与屏幕红利

### 3.1 五端共享的统一导航心智（学会一端，五端秒懂）
- **一级领域（全端名称与层级一致）**：
  1. **`首页`**：动态氛围 Hero 横幅 · 继续观看 · 每日推荐（`影片 | 桥段` 两段切换）· 媒体库入口；
  2. **`片库`**：多维筛选（含 OKLCH 色彩情绪条、刮削/离线/字幕状态）· 动态智能片单 · 片段精选；
  3. **`演员`**：演员墙 · 活体演员详情（生涯年龄曲线 / 人设衣橱 / 反差翻卡盲盒 / 共演关系）；
  4. **`发现`**：分类（含 AI 剧情桥段墙）· 视觉频道画廊 · 剧照抽卡 · **分来源订阅池 & 追更雷达**（与正式库存物理分离且实时联动，含卡片墙 / 极速滑卡审片与磁力·ED2K 嗅探）；
  5. **`刷一刷`**：纯后台隐形波浪升温短视频流（前台零温度标签不破坏沉浸）+ 原生内联台词 + 一键从当前幕进正片；
  6. **`我的`**：收藏 / 稍后再看 / 片单 / 统计与双维口味 / **工作台与自治管家**（管理员可见：战报卡片与次级详情处理页、刮削收件箱、洗版、插件市场、分池 LLM 账本、设备会话、MCP 令牌）。
- 手机端采用经典底栏 + 沉浸手势；桌面/Web 采用可折叠纤细玻璃侧轨（窄屏自动响应退回底栏）+ 右上角管理工作台入口。

### 3.2 桌面与 Web 端专属效率交互（吸收 Stash / Eagle / IINA 精华）
在 100% 保留同一设计语言与心智的前提下，大屏端自然释放键鼠生产力：
- **全局指挥框 `Ctrl/Cmd + K`**：一键呼出三维智能搜索（影片 / 剧照瀑布流 / 桥段跳秒）与快捷跳转，角落附极克制 **`[交给我的 AI 助手 ↗]`** 入口（同步当前上下文并唤起外部已连 MCP 的 AI 助手，不内置弱化聊天循环）。
- **悬停擦洗预览**：悬停海报 300ms 按横向位移擦洗雪碧图/关键帧（预告片动态预览随 `trailers.enabled` 默认隐藏预留）。
- **空格键 QuickLook**：选中任意影片或剧照按 `Space` 浮层速览（大图/梗概/桥段/快速试看），`←/→` 连翻，再按空格秒关不丢滚动位置。
- **悬停快捷键整理与右键效率菜单**：指针悬停卡片直接按 `F`（收藏）、`L`（稍后再看）、`1–5`（打分）、`T`（快捷打标）；右键菜单直达复制番号/标题、在系统文件管理器定位文件（桌面端）、快捷重刮与编辑信息。
- **零上下文丢失的大库浏览体验**：跨页面悬浮演员名即时弹出带头像与作品数的轻量资料浮卡（免反复进退页面）；从影片/演员详情返回来源页时零重请求瞬间恢复筛选条件、排序、已加载结果与精确滚动位置；万级列表默认启用卡片 memo 与 `content-visibility` 保障丝滑滚动。
- **多形态布局与无边画布**：`Alt+1/2/3/4` 切瀑布流 / 等高行 / 海报墙 / 列表；`Tab` 一键收起侧栏；左侧栏支持固定 **Saved Views**。
- **务实实用体验**：桌面一键**老板键**（瞬间静音 + 最小化）、独立置顶迷你小窗画中画、滚轮调音量/倍速、一键截高清帧入亮点、**播放器一键截取 3s / 5s / 8s 720p 高清 GIF**（不做低价值的假计算器/伪装图标）。

---

## 4. 跨端状态同步边界与 Web 安全底座

### 4.1 极简同步边界（云端单一真相 vs 留本机）
- **云端实时同步（`user.db`）**：播放进度（强制携带 `client_ts` 防旧端回退覆盖）、收藏、评分、稍后再看、静态与动态片单、片段精选、亮点与影评、字幕选择、封面/元数据锁定覆盖、**片库卡片展示标题模板（默认 `番号 + 翻译标题 + 演员`）**、演员雷达关注与想看/墓碑台账、自定义视觉频道、自治管家策略与插件配置；支持手机扫码一键授权登录 Web/桌面，支持在「刷一刷」标记后换大屏从该秒续播。
- **严格留本机**：各端播放硬解参数、本地离线缓存、窗口尺寸与快捷键、Saved Views（可选云同步）、主题配色（默认独立，可选跟随云端）。

### 4.2 Web 与跨端安全底座
1. **彻底废除 URL `?token=`**：Web 端改用 `HttpOnly + Secure + SameSite=Strict` Session Cookie + CSRF/Origin 校验；桌面与移动端凭证一律存入系统原生钥匙串（Windows Credential Manager / macOS Keychain / Android Keystore / iOS Keychain / HarmonyOS HUKS），绝不落明文 JSON 或 `localStorage`。
2. **暴破与媒体链接保护**：同 IP 登录连续失败 5 次锁定 15 分钟返回 `429`；媒体流与图片统一使用短期只读 HMAC 签名 URL（`?exp=&sig=`）；建立设备会话表支持管理员一键吊销任意在线设备；权限拆为 `viewer` / `admin`（改配置、填 API Key、洗版删文件仅限管理员）。
3. **只写不回显 & 子路径兼容**：全部敏感 Key/Cookie 只写不回显明文（返回掩码）；前端严格转义防存储型 XSS；全相对路径 `./api/...` 兼容任意反代子路径部署。
4. **前端抽象层**：`apps/web` 与 `apps/desktop` 严格隔离 `TransportAdapter`（Web Cookie vs Tauri 钥匙串 Bearer）与 `PlayerAdapter`（Web Artplayer/Remux vs Desktop `libmpv` IPC），确保 95%+ UI 代码同源复用。

#### 4.2.1 Emby 级多用户管理、首次启动向导、分库授权与细粒度能力开关
在既有 `admin` / `viewer` 双角色与 `user_id` 数据隔离底座之上，吸收 Emby 成熟的多用户心智，补齐完整服务端与跨端体验：
1. **默认首次启动界面向导建号（禁止在默认 `.env` 中配置明文密码）**：
   - 全新安装启动后默认进入未初始化状态（`setup_required: true`），**不要求用户通过环境变量填写账号密码**；首次打开 Web 或任意客户端即进入 Emby 式欢迎向导：自定义管理员用户名/显示名/密码 → 选择新增媒体库或从旧版一键搬家 → 进入主界面；
   - 首个管理员创建完成后，初始化接口（`/api/v1/auth/setup`）**永久锁死返回 `409`** 防抢注；
   - `AVERA_ADMIN_PASSWORD` 仅作为面向无人值守自动化部署的隐藏可选兜底，**严禁出现在默认 `.env.example` 生效配置中，服务端亦须拒绝明显占位符（如 `<SET_YOUR_PASSWORD>`）**防止误建弱口令账号跳过引导。
2. **完整用户生命周期管理**：
   - 管理员可在工作台「用户」页执行：新增、查看列表、编辑（显示昵称 / 头像 / 角色 `admin | viewer`）、启用/停用（停用时**立即吊销全部在线会话强制踢下线**）、重置他人密码、删除用户；服务端强制保护**最后一位有效管理员不可被删除、降级或停用**；
   - 普通用户仅可在「我的」中修改个人昵称/头像/密码与管理**自己的**登录设备，后台工作台及他人数据对其完全不可见。
3. **分媒体库授权（服务端强过滤）**：
   - 每个普通用户支持配置可访问的媒体库列表（`allowed_library_ids`：`null` 表示全库可见，或精确勾选开放指定媒体库，隐藏私人库）；
   - 首页推荐、片库列表、搜索、刷一刷、演员页、详情、图片与视频流接口一律由服务端按授权范围硬过滤（绝不仅靠前端隐藏，越权访问直接返回 `403`）。
4. **Emby 式直观能力开关（无需复杂权限组）**：
   - `can_download`：是否允许离线下载/缓存原片（防普通账号拖盘）；
   - `can_use_ai` + `ai_daily_budget_usd`：是否允许使用 AI 消费型能力（字幕拆解/AI 搜索/补译）及个人每日预算上限（AVera 专属刚需，防刷爆管理员 LLM 额度）；
   - `can_cast`：是否允许 DLNA 投屏与生成临时分享直链（`CastToken`）；
   - `can_edit_meta`：是否允许手改元数据/封面（默认仅管理员开启）；
   - `max_concurrent_sessions`：同时在线设备/并发上限（`0` 为不限，防单账号外借滥用）。
5. **头像点选登录 + 隐藏账号防暴露**：
   - 支持 Emby 经典的头像点选登录（适合家用大屏/平板快速切人），同时每个账号内置 **`hidden_on_login`（在登录页隐藏此用户）** 开关，并支持全局「外网访问自动隐藏用户列表」策略；
   - `GET /api/v1/auth/public-users` 仅在允许公开展示时返回未隐藏用户的最小脱敏信息（`{ id, username, display_name, avatar_url }`），**严禁返回角色、最后活跃时间或隐藏账号**；始终保留手动输入用户名密码与扫码登录入口。
6. **管理员全服在线监控**：管理员可在工作台查看全服活跃账号与设备（设备名、客户端类型、当前在播/最近活跃状态）并支持一键强制下线或停用；
7. **标准接口契约**：`GET/POST /api/v1/users`、`PATCH/DELETE /api/v1/users/{id}`、`POST /api/v1/users/{id}/reset-password`、`POST /api/v1/users/{id}/disable`、`PUT /api/v1/users/me/profile`、`POST /api/v1/users/me/password`、`GET /api/v1/auth/public-users`、`GET /api/v1/admin/sessions`。

### 4.3 多端连接、局域网自动发现、离线看片、投屏与自升级基础设施
1. **Emby 级零配置局域网自动发现（点选即连 + 换 IP 自愈）**：
   - **三路并发秒搜（兼顾 NAS `host` 与 Docker 默认 `bridge` 模式）**：服务端同时提供 `UDP 8781` 广播应答（`AVERA_DISCOVER_V1`，客户端 `0ms / 300ms / 800ms` 三轮错峰 + 子网定向广播防 Wi-Fi 丢包，收到即流式上屏）、标准 **mDNS / Bonjour（`_avera._tcp.local.`）**（顺应 iOS `NSBonjourServices` / macOS / Android NSD / 鸿蒙原生发现），以及 400ms 未搜满时的 **`/24` 子网并发 HTTP `:8780/api/v1/discover` 兜底**（即使 Docker 默认 `bridge` 未映射 UDP 或路由器禁组播也能 1.5 秒内稳搜出）；
   - **容器假 IP 自动纠偏与按 `server_id` 去重/自愈**：服务端支持 `AVERA_ADVERTISE_URL` 显式声明，若报出不可达容器内网 IP 则由客户端自动取 UDP 回包来源 IP + 端口纠偏并测通；按服务端永久 `server_id` 去重防双网卡重复卡，且当 NAS 路由器重启换 IP 导致直连失败时，客户端后台 1 秒按同一 `server_id` 自动找回新 IP 无感续连；
   - **免登录最小脱敏红线**：`GET /api/v1/discover` 与广播回包**仅返回** `{ service: "AVera", server_id, server_name, version, port, sandbox_mode, setup_required }`（及管理员显式允许下发时的可选 `wan_url`），**严禁暴露片库数、影片名、用户名或任何私密信息**；支持 `AVERA_DISCOVERY_ENABLED=0` 一键关闭；
   - **统一交互体验**：鸿蒙、Flutter（Android/iOS，声明中性 `NSLocalNetworkUsageDescription` 与 `NSBonjourServices: ["_avera._tcp"]`）与 Tauri 2 桌面端在首次打开与「连接设置」自动列出局域网服务玻璃卡片（服务名 + 地址 + 版本 + 延迟），点选即自动填入 LAN 地址（若有则顺手带出 WAN，绝不覆盖用户已填外网地址）并直接进登录/扫码；保留手动输入兜底；纯 Web 端同源直连免扫。
2. **LAN / WAN 双线智能切换**：各客户端支持同时配置「局域网直连地址」与「公网反代/域名地址」，启动及网络变化时自动并行测通，在家秒切内网直连（省公网流量与延迟），出门无感切公网。
3. **移动端离线下载与精细缓存管理**：HarmonyOS 与 Flutter（Android/iOS）均原生支持将影片连同外挂字幕、封面/章节信息缓存至本机离线观看（支持断点续传、后台队列、**仅 Wi-Fi 下载开关**、独立空间配额与按片/按图缓存一键清理）。
4. **投屏与外部播放器接力**：完整继承旧版 `cast` 能力——支持局域网 DLNA 投屏、生成临时短期投屏直链/口令（`CastToken`），以及桌面/移动端一键唤起外部播放器（PotPlayer / IINA / Infuse / mpv）。
5. **统一版本检查与双口径更新日志**：各端对接统一的 `releases.json` 版本清单实现静默新版本提示，并在 App 内「更新日志」页直接读取用户向 `CHANGELOG.user.md`（不暴露内部表名/接口/端口）。

### 4.4 移动端播放连续性与字幕精调契约（浮窗 · 系统画中画 PiP · 后台音频 · 锁屏停播）
承袭旧仓鸿蒙真机实测验证过的播放连续性产品规则，HarmonyOS 与 Flutter 双移动端统一遵守：
1. **应用内悬浮小窗（In-App Float）**：仅由播放器内按钮显式触发（退出详情页**绝不**自动弹浮窗打扰浏览）；外层悬浮 `Stack` 必须透传触控（鸿蒙 `HitTestMode.Transparent`）确保外部列表照常滚动；复用原生 `Player` 实例切换至小窗 surface 时，须主动调用 `openMedia()` 防黑屏；
2. **系统画中画（PiP）**：鸿蒙侧必须走官方 `PiPController.setAutoStartEnabled(true)` 在前台 surface 就绪后预挂（**严禁退后台后再手调 `startPiP()`**，否则触发系统 `1300013` 错误），仅按 Home 切后台时由系统拉起；
3. **后台音频与「锁屏即停」三条产品铁律**：
   - 鸿蒙侧须配置 `KEEP_BACKGROUND_RUNNING` + `backgroundModes: ["audioPlayback"]` 并在**退后台前于前台创建 `AVSession`**（否则退后台后音频焦点被系统收回导致无声）；
   - **默认全关**：`player_pip_auto`（退后台自动画中画）与 `player_bg_play`（退后台继续听声）出厂均**默认关闭**，由用户在播放设置显式开启；
   - **严格互斥**：同时开启时以 PiP 优先，PiP 预挂生效期间自动压制后台音频任务（仅 PiP 启动异常时优雅兜底）；
   - **锁屏立刻停播**：无论后台音频或小窗是否开启，**一旦锁屏必须立即停止播放**（鸿蒙侧在后台轮询 `display.state` 兜底「先按 Home 再锁屏」路径，杜绝口袋误播社死）；
4. **播放内字幕样式与时间微调**：全端播放页完整保留外挂字幕字号、颜色、描边、垂直位置定制，以及提前/延迟时间轴微调与一键归零（承袭旧仓 `SubStyle` / `SubtitleOps`）；若当前影片仅有 `avsubtitles.com` 日语原轴字幕，字幕菜单额外露出 **`[AI 精译为中字 / 中日双语]`** 按需按钮。

### 4.5 Windows / macOS 零 Docker 桌面一体机模式（Desktop All-in-One · M5 随 V1.0 一次性交付）
针对“没有 NAS、不想碰 Docker、只想在 Windows/macOS 直接管理本地文件夹”的庞大单机用户群，桌面端在不分裂代码的前提下通过 **Tauri 2 Sidecar 内置同一份 `server/` 运行时**（基础包保持 ~150MB 轻量，内含 SQLite + 静态 `ffmpeg` + 227KB YuNet ONNX，零 Docker、零 Python 依赖）：
1. **首次启动极简二选一**：① **`本机直接管理（单机免 Docker）`**（自动拉起内置本机服务，首次主动引导将大容量冷资产/缓存目录 `assets` 放到非 C 盘防爆盘，直接点选本地影片目录 30 秒开扫开看）；② **`连接 NAS / 局域网服务器`**（Emby 级秒搜直连）；两者 100% 走同一套 `/api/v1/*` 协议；
2. **桌面自适应闲时调度（不卡游戏、不假设 7×24 开机、关机不断裂）**：
   - 检测到前台全屏应用/游戏模式或 CPU 持续高负载 → **自动静默暂停**一切后台重任务；仅在亮屏且键鼠空闲 ≥ 10 分钟（或用户手动点「整理一轮」）时以系统低优先级 CPU/IO 轻柔推进，键鼠一动毫秒让路；
   - **开机 60 秒补偿窗口**：昨晚关机错过的每日追更/热备，下次开机稳定后限速补跑，不卡开机；
   - **单部粒度断点续跑 + 托盘策略**：SQLite WAL 原子提交，随时关机/强退零坏库、下次续跑；关窗支持选择「最小化到托盘（保持手机局域网看片 & 空闲整理）」或「彻底退出停止本机服务」；
3. **重 AI 能力随 V1.0 一次性打通（零 Docker 原生 GPU 加速）**：
   - 刮削、五维追更、`libmpv`、GIF 截取、OKLCH 氛围光、YuNet 人脸裁图、`xunlei`/`javzimu`/`avsubtitles.com` 字幕、LLM 剧情拆解/补译（云端 API 或本机 Ollama）全部开箱即用；
   - 针对重视觉向量模型（`SigLIP2`），基础包不塞 3GB，而是在「设置 → 本地 AI 扩展」随 V1.0 首发提供**一键免 Docker 下载独立 ONNX 视觉推理包（ONNX Runtime + int8 量化 `SigLIP2`，约 400–600MB；Windows 自动走 DirectML 调 N/A/核显加速免装 CUDA，macOS 自动走 CoreML / Apple Silicon 加速）**，未下载前静默降级、点一下即解锁本机以文搜剧照/视觉频道/衣橱；
4. **Windows 系统现实坑全防御 & 无缝升迁 NAS**：
   - **默认 `127.0.0.1` 免弹窗**：单机默认仅监听本机回环（不触发 Windows 防火墙拦截弹窗、免繁琐建号直进）；勾选「开启局域网共享供手机连接」或「多用户」时，强制先设管理员密码再开放 `0.0.0.0:8780` + UDP `8781` 自动发现；
   - **移动硬盘盘符飘移自动认卷**：记录磁盘 Volume Serial / GUID + 相对路径，拔盘自动标离线护记忆，下次 `E:\` 变 `G:\` 一键重绑免重扫；
   - **防僵尸/长路径/文件锁**：Tauri 主进程与 Sidecar 双向心跳（主进程异常退出 5 秒内自杀释放端口与 DB 锁，端口冲突自动顺延）；全面启用 `\\?\` 长路径兼容；整理/洗版遇 `WinError 32` 播放占用优雅释放或排队；未来添置 NAS 时一键导出 `canonical_key` 备份包 100% 无损迁入 Docker 版。

---

## 5. 强制跨端验收门禁：逐页对齐矩阵（Parity Matrix）

为彻底根绝“某端悄悄丢功能、UI 走样”的历史教训，M4 验收及后续每个版本收口必须逐项打钩，**并将 HarmonyOS + Desktop/Web + Android(Flutter) 同页面截图并排验收**（iOS 与 Android 同源构建，外加发布前真机手势/音频复核）：

| 页面 / 核心体验模块 | HarmonyOS (ArkTS) | Desktop / Web (React+Tauri) | Android / iOS (Flutter) | 硬性验收要点 |
|---|---|---|---|---|
| **视觉基底 & 8 套主题 & `EdgeLight`** | 必齐 | 必齐 | 必齐 | 全部消费 `tokens.json` 生成物；深底不发灰，四层光学描边一致 |
| **首页（Hero / 续播 / 影片\|桥段切换）** | 必齐 | 必齐 | 必齐 | 动态氛围光 450ms 平滑过渡，零加载白闪 |
| **片库 & 创作者中枢 & 智能分组（四层片库-媒体库 / 8+ 大类 / 按影片\|按创作者双视图 / AI 漫剧系列折叠 / 物化智能分组与隐私隔离 / 批量整理 / 可配置展示标题）** | 必齐 | 必齐（+ 悬停擦洗 / QuickLook / 快捷键 / 管理员多选批量整理 / 视觉查重 4 帧对比） | 必齐 | 同番号多版本可切、冷盘离线清晰标注；「按创作者」彻底去 JAV 隔离且统一网黄/自拍与实时分类计数，支持冷启动认领/拉黑/重裁头像/直达视觉查重；支持 `private` 隐藏分组隔离与 AI 漫剧系列折叠；卡片展示标题支持自定义元素顺序（默认 `番号 + 翻译标题 + 演员`） |
| **详情页（严格 1:1 复用旧仓鸿蒙设计 / 动态氛围光 / 完整剧情时间线 / 故事模式 / 3秒重刮）** | 必齐（基线源头，先读旧源码） | 必齐 | 必齐 | 严禁自由发挥改变版式；不做防剧透折叠；轻小说关键帧与台词同步；预告片入口 V1.0 默认隐藏 |
| **正片播放（统一 `mpv` / 分色进度条 / 章节抽屉 `只看剧情` / 720p GIF / 日字精译）** | 必齐（原生 `mpv`） | 桌面 `libmpv` / Web Remux+逃生舱（+ 一键截 3/5/8s 720p GIF） | 必齐（`media_kit` `libmpv`） | `mpv` 参数验收后入冻结清单；`只看剧情` 跳段带 1.5s 回看胶囊；支持 `avsubtitles` 日字一键按需精译中字/双语 |
| **刷一刷（后台隐形升温 / 内联字幕 / 0ms 切源）** | 必齐 | 必齐 | 必齐 | **前台不外露任何升温档位标签**；字幕原生叠于视频下方留白，`hardsub: true` 隐去防重影；无缝预加载 |
| **活体演员页（生涯曲线 / 人设衣橱 / 反差 3D 翻卡盲盒 / 共演）** | 必齐 | 必齐 | 必齐 | 反差翻卡 40–60ms 阶梯波浪 Y 轴翻转，预解码 0ms 零闪烁零重排 |
| **发现页（AI 桥段墙 / 视觉频道画廊 / 剧照抽卡 / 三维搜）** | 必齐 | 必齐（+ `Ctrl+K` 全局呼出） | 必齐 | 影片视图可空降章节秒数，剧照视图支持以图找图 |
| **分来源订阅池 & 五维追更雷达（库存分离联动 / 只追新作与噪音预设 / 聚合搜直标在库 / 池级自动推与滑卡 / 磁力 ED2K）** | 必齐 | 必齐 | 必齐 | 与正式库存严格分离；支持演员（联动 AVWIKI 曾用名）/关键词/厂牌/导演/系列五维订阅与 `BEST/合集/写真/VR` 一键过滤；支持按子池配置 `manual_review`/`auto_push`；命中低配（含可升 `LTX`）自动亮对比条；支持多选批量操作与极速滑卡；Top 3 磁力/ED2K 一键复制 |
| **动态智能片单 & 片段级精选** | 必齐 | 必齐 | 必齐 | 支持片段连播与规则动态刷新 |
| **工作台 & 自治管家（战报卡片+次级处理页 / 异常聚类分诊 / 洗版与 3 模式视觉查重 / 11 类空间账本与 WebP 瘦身 / 开放元数据源测通与 gfriends / 镜像一键测速 / 多用户 / Amane & Jvedio 迁入 / 清空目录）** | 战报卡片、次级处理与在线会话管理必齐 | 全功能管理工作台必齐（含四层资源库/自建媒体库挂载下拉、Emby 选库防混入、用户分库授权、视觉查重 4 帧并排、11 类空间账本与 WebP 瘦身、开放元数据实时测通、Amane & Jvedio 迁入、30 秒 MCP 向导） | 战报卡片、次级处理与在线会话管理必齐 | 一级只呈克制战报卡，明细与存疑在次级页处理；异常支持按前缀/目录聚类批处理；普通用户完全不可见工作台；扫描截断显式告警；旧 Amane（断点分片直跳 + 单趟 WebP）与 Jvedio 均支持干跑预检无损迁入 |
| **MCP 9 类全场景实时推送 & 外部 AI 联动（零切换画布 / `avera://` 深链 / 带上下文唤起）** | 必齐（SSE 实时承接 9 类视图 + 深链） | 必齐（SSE 实时承接 9 类视图 + 深链 + `[交给我的 AI 助手 ↗]` 一键带上下文唤起） | 必齐（SSE 实时承接 9 类视图 + 深链） | 外部 AI 调 `present_to_client` 0.2 秒弹出对应交互视图（分组专题/活筛选页/演员专场/片段连播/直达次级页/滑卡/审批抽屉/空降起播/洞察页），全程零复制番号、零额外 API 费用 |
| **多用户登录与个人账号（Emby 式 2 步极简登录 / 首次界面引导建号 / 头像选人 / 隐藏账号 / 分库隔离 / 自助改密与设备管理）** | 必齐（2 步极简登录，与网络设置解耦） | 必齐（+ 首次启动欢迎向导、Rust 原生局域网代理永久绕开 WebView2 LNA、管理员全量用户管理与全服在线踢人） | 必齐（2 步极简登录） | 全新部署免配环境变量密码，首次进入直接界面引导建管理员并永久锁死初始化入口；局域网支持头像点选与隐藏账号手输兜底；普通用户仅见授权媒体库且严格受下载/AI/投屏/并发开关约束；支持自助改密、换头像与管理本人设备 |
| **连接与离线基建（局域网自动发现点选 / LAN-WAN 自动切换 / 离线下载与缓存 / 投屏与口令 / 版本更新与日志）** | 必齐（UDP 8781 + 子网兜底） | 桌面支持局域网自动发现/双线切换/SMB 直通/投屏/更新（Web 同源直连免扫） | 必齐（UDP 8781 + 子网兜底 + 离线看片与缓存配额） | 打开即扫出局域网服务点选直连（零手输、不覆写 WAN 地址）；在家切内网、出门切公网无感衔接；移动端无网可离线播已下载影片与字幕 |
| **个人资产与招牌小功能（天梯榜 / 年度报告 / 划卡选片选演员 / 番号前缀索引 / 亮点与影评墙 / 手改元数据 / 首页模块排序）** | 必齐（继承旧源码） | 必齐 | 必齐 | 严格对照下方 §6《旧版功能全量继承基线》，零静默丢失 |

---

## 6. 旧版功能全量继承基线与 M4 保真重构铁律（严禁遗漏、严禁走样）

基于对旧仓 `amane-hap/pages/`（57 页）、`ext/`（36 组件）、`widget/`（桌面服务卡片）、`amane-user/api/`（17 个路由模块）与 `amane-desktop/`（39 文件成品首版）的穷举源码审计，以下**已在旧版打磨验证的招牌功能**必须 100% 完整继承进 AVera（开发开工前必须先回读旧仓对应源码再重构）：

| 类别 | 旧版源码原型 | AVera 继承要求 |
|---|---|---|
| **个人策展与娱乐** | `TierPage` / `TierManagePage`（天梯榜 S/A/B/C 分级）、`YearReportPage`（年度观影报告）、`MediaSwipePage` & `ActorSwipePage`（划卡选片/选演员）、`GachaWall`（剧照抽卡墙）、`ExploreRatio`（每日推荐多样性与探索滑杆） | 全端完整继承；天梯榜、年度报告、抽卡墙与每日推荐均对接 M3.5 补齐后的统一后端 |
| **六类收藏与关联导航** | `FavoritesTab` 六类收藏分段（影片 / `LikedStillsView` 剧照 / `FavoriteActorsView` 演员 / `FavoriteFacetsView` 导演·标签·系列）、`SeriesByTagPage`（按标签找系列）、`ItemFacetBlocks`（详情页同片商/系列/导演关联块）、`CastFinderPage`（共演交集筛选） | 完整保留收藏六类分段与全部交叉发现链路，绝不退化成仅支持“收藏影片” |
| **高频检索与索引** | `PrefixPage`（番号前缀/厂牌字母字典）、`AliasPage`（自定义搜索别名）、`Suggest` 联想与搜索历史、`amane-user/data/{jp2s,t2s,pinyin,alias}.tsv`（日文汉字转简/简繁/拼音/别名四字典） | 词典资产与联想/别名管理接口 100% 继承，毫秒检索体验绝不倒退 |
| **个人内容沉淀墙** | `MyAnnotationsPage`（时间轴亮点批注墙）、`FramePicksPage`（高光截帧墙）& 进度条雪碧图预览、`MyCommentsPage`（我的影评）、`MyLikedShortsPage`（赞过的刷一刷）、静态收藏夹 `Collections` 与 `WatchLater` | 在「我的」与播控体系中完整保留全部历史入口与交互，与智能片单/片段精选并存 |
| **手工编辑与定制** | `MetaEditPage`（App 内手改元数据）、`CoverOverride`（手换封面与清空）、`SelfFacetPage`（自建分类管理）、`SettingsHomePage`（首页模块自由开关与排序）、`OrganizePage`（存储空间分析与整理）、完整在线字幕管理工作台（`SubtitleManagerPage`） | `MetaEdit`/`CoverOverride` 保存后自动写入 `locked_fields` 防重刮覆盖；首页保持可自定义编排 |
| **移动基建与桌面卡片** | `OfflinePage`（离线下载看片）、`CachePage`（精细缓存清理）、`SettingsConnectionPage`（LAN/WAN 双线切换）、`CastTokenPage`（投屏与令牌吊销）、`BackupPage`（备份还原）、`UpdatePage`/`ChangelogPage`（更新与双口径日志）、**鸿蒙桌面服务卡片 `widget/pages/Card.ets`** | 全部纳入 M3.5/M4 强制验收门禁，鸿蒙桌面卡片严禁在重构中遗漏 |

### 6.1 M4 鸿蒙端「源码直迁 + 原地拆屎山（Copy-First, Refactor-In-Place）」保真铁律
> **目标：重构后的 AVera 鸿蒙应用在用户眼里「看起来一模一样、手感丝毫不减」，但内部代码结构彻底脱胎换骨、零功能丢失。**  
> **红线：重构 = 直接拷入旧源码跑通后原地手术优化，绝不是抛弃旧源码、照着策划总结文字从空目录重新敲一遍！**

1. **三步原地手术顺序（严禁跳步重写）**：
   - **Step 1（原包直拷先跑通）**：把旧仓 `v3.0.1` `amane-hap/`（全部 57 页 + 36 个 `ext/` 组件 + `widget/pages/Card.ets` + 3D 图标 + 已冻结 `mpv` 内核）直接整包迁入 `apps/harmony/`，仅换包名 `io.github.dogmicats.avera` 与连向 `:8780`，确认原样编过、跑通；
   - **Step 2（接新底座保手感）**：原地替换 `Theme.ets` 底层接 `ThemeTokens.ets`、收口 `ApiClient` 对齐 `/api/v1/*` + `capabilities`；
   - **Step 3（小步原地拆屎山）**：在每步可验证的前提下原地拆分超大单文件与清零旧审计债，完整保留以下已验证的**原生旗舰打磨能力与工程清单契约**：
   - 多形态声明 `deviceTypes: ["phone", "tablet", "2in1"]` 与 `ohos.arkui.UIMaterial.state = enable`；
   - 桌面服务卡片 `EntryFormAbility` 三件套配置（`extensionAbilities` + `metadata` + `form_config.json`，缺一则卡片静默消失）；
   - 智能单手握持感知（`GripSense`：`DETECT_GESTURE` API 20+ / `ACTIVITY_MOTION` API 15+，不支持设备静默降级）、重力感应智能解锁全屏（`ACCELEROMETER`）、触觉反馈（`Haptics` + `VIBRATE`）、剧照/截帧保存至系统相册（`Gallery`）、共享元素转场（`Motion`）、骨架屏（`Skeleton`）与观影热力日历（`HeatCalendar`）；
2. **严格限定 4 项工程优化重构**：
   - **视觉源归一**：`Theme.ets` 底层接 `packages/design-tokens/generated/ThemeTokens.ets`（色值与原来 100% 一致）；
   - **拆旧包袱、清零审计债与超大文件治理**：移除旧 `PUBLIC STUB`、双轨 `BuildConfig.ENABLE_*` 残余与临时 `HdsProbePage`；逐项清零 [DESIGN_UI_RULES.md §3.5](./DESIGN_UI_RULES.md) 记录的旧仓前端审计 P0/P1 债务，并将 **TOP 8 超大单文件**（`StatsPage` / `DetailPage` / `CastFinderPage` / `SearchPage` / `FacetPage` / `HomeTab` / `Reason` / `ShortsView`）按高内聚子组件拆分治理（严禁触碰冻结 `mpv` 与 `ImmersiveMaterial` 真机红线）；
   - **网络层收口**：将散落手拼 HTTP 收口为强类型 `ApiClient`，逐步平滑对齐 `/api/v1/*` + `canonical_key` + `capabilities` 动态插件槽位，并沿用 `GlassKit` + `EdgeLight` 接入 AVera 新页面（自治管家战报卡、分来源订阅池与滑卡、刮削收件箱、自定义展示标题）；
   - **12 页视觉基线像素对照**：M4 收口时，必须把旧版 `amane-hap` 的 **12 个核心老页面真机/模拟器截图**（首页、片库、详情页、播放页、刷一刷、演员墙、演员详情、收藏六类页、分类墙、搜索页、统计/天梯页、我的/设置页）与 AVera 鸿蒙端并排对比，老页面出现肉眼可见走样或丢功能一律打回。

### 6.2 M4 Web & Desktop 端「原包直迁 `amane-desktop` + 原地演进」铁律
- M1–M3 期间的 `apps/web/index.html` 仅为临时沙盒调试台；进入 M4 后，**必须原样整包拷入旧仓完工首版 `amane-desktop/`（39 个 React 19 + Vite 7 + Tailwind v4 文件，含 `AppShell`、`GlassKit`、`PosterCard`、`MiniPlayerBar`、`LightboxModal`、`GlobalOverlays`、`adapters/{desktop,player,transport}.ts` 与 11 个核心页面）作为 `apps/web/` 正式起点，绝不允许抛弃源码对着文档从零重写**；在此基础上原地接通 AVera `/api/v1/*` + Tauri 2 原生 `libmpv` + 补齐全部 M2/M3/M3.5 新老页面与可配置展示标题；
- **显式剔除与更名**：旧 `amane-desktop` 中的老板键伪装假界面必须精简为纯「瞬间静音 + 暂停 + 最小化/黑屏」（不做假计算器/表格伪装）；Tauri 钥匙串 IPC 命令统一更名为 `avera_keyring_{get,set,delete}`。

### 6.3 M4 Flutter（`apps/mobile/`）跨语言「对照真源码 1:1 翻译」铁律
- Flutter（Dart）与鸿蒙（ArkTS）跨语言无法直接拷文件，但同样**严禁只看策划文字总结凭空发挥界面与交互**：每实现一个页面或公共组件（如详情页、播放页、刷一刷、反差盲盒、高级筛选、筛选抽屉），**必须直接打开 `apps/harmony/` 对应真源码文件逐布局、逐状态机、逐边界保护 1:1 翻译为 Dart**，确保老版经过真机血泪磨出来的细节分支一个不落。

---

## 7. 全平台发布构包、签名与分发矩阵（M4–M5 收口必过）

| 平台 | 构建环境 | 正式发布产物 | 签名与安装路径 |
|---|---|---|---|
| **Server (Docker)** | GitHub Actions (`buildx`) | `ghcr.io/dogmicats/avera:latest` & `vX.Y.Z`（**强制 `linux/amd64` + `linux/arm64` 双架构**） | 内置 `ffmpeg`、`tzdata`、MIT 开源人脸模型（YuNet ONNX）；用户零构建 `docker compose up -d` 30 秒开箱 |
| **飞牛 NAS (fnOS)** | GitHub Actions (`buildx` + FPK 打包) | `AVera-vX.Y.Z-fnos-x86_64.fpk`（附离线镜像导入指南） | 飞牛应用中心一键手动安装 + 飞牛官方目录授权接入，降低国内 NAS 新手门槛 |
| **HarmonyOS Next** | 本机 DevEco / HVigor | `AVera-vX.Y.Z-harmony.hap`（包名 `io.github.dogmicats.avera`） | 提供标准签名指引与本机调试签名分离（签证书与密码绝不入仓） |
| **Android** | GitHub Actions (`ubuntu-latest`) | `AVera-vX.Y.Z-android-arm64.apk`（及 universal APK） | Release Keystore 仅存 GitHub Actions Encrypted Secrets，CI 自动签发直装 |
| **iOS / iPadOS** | GitHub Actions (`macos-latest`) | `AVera-vX.Y.Z-ios-unsigned.ipa`（无签包） | 供 AltStore / SideStore / TrollStore 自签安装；壳与默认文案 100% 中性；另提供 iOS Safari PWA/Web 零门槛兜底 |
| **Desktop（Win / macOS 零 Docker 一体机 & 瘦客户端双模）** | GitHub Actions (`windows-latest` / `macos-latest`) | Win `.exe`(NSIS)/`.msi` + macOS `.dmg`（Apple Silicon + Intel）+ 按需下载 ONNX DirectML/CoreML 视觉扩展包 | 内置原生 `libmpv`、Tauri 2 钥匙串与 `avera-server` Sidecar（零 Docker/零 Python），支持单机免密直用、一键局域网共享与连 NAS 双模式切换 |
| **油猴伴侣** | 静态产物同步发布 | `avera-companion.user.js`（附 `@updateURL` / `@downloadURL`） | Tampermonkey / Violentmonkey 一键安装与自动静默更新 |


