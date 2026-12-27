---
name: avera-plugin-builder
description: 为 AVera 开发、检查、试跑或安装用户自己的插件。适用于新增片库分类、接入资料或字幕来源、订阅更新、添加详情页按钮、编写自动任务和排查插件无法加载。Use for AVera plugin development and testing, including MCP drafts. 普通查片、筛选和订阅优先用现有功能。
---

# 帮用户做一个 AVera 插件

把用户的话落实成一个能看到结果的小功能。先说清它出现在哪里、用户做什么、会看到什么。能从当前安装和现有配置查到的信息自己查。只在需要用户决定的地方停下，例如选择私人目录、确认外发范围、授权写入或启用。

## 先确认现有能力

- 已连接 AVera 时，调用 `get_plugin_sdk_spec` 和 `list_plugins`，核实版本支持、当前权限、同名插件和已有功能。已有设置能满足时直接指出入口。`needs` 只传能力名称。
- 没连服务也可以完成本地开发和交付。查 [接口说明](references/host_api.md) 和 [示例](references/templates.md)，有源码时核对 `server/plugins/manager.py` 的实际注册方法。别让用户为了写一个草稿先开管理权限。
- 用最小权限。插件能执行 Python，安装来源要可信。不要在对话里收密码、登录码或会话，不读取他人的配置。需要密钥的输入框声明 `format: "password"`，不放默认值，让用户在 AVera 内填写。

## 编写与验证

1. 在独立工作目录生成 `<插件标识>/manifest.json` 与 `plugin.py`。标识与文件夹同名，匹配 `^[a-z0-9][a-z0-9_-]{1,48}$`。新插件明确设 `default_enabled: false`。旧插件先核对当前文件与用户改动，保留设置和关闭状态，避免覆盖同名目录。
2. 入口用同步 `def setup(host):`。这里只注册功能。涉及读取目录、联网或写入的操作留到用户触发或明确授权的任务。按需用 `host.get_config`、`host.http_client` 和注册方法。不要绕过宿主直接改数据库、连接个人服务或操作媒体。对外发送前说明目标和需要的字段，只发送批准的内容。下载回执不明时保留原记录，先核对，禁止自动重发。
3. 分类示例见发行包内的 `assets/custom_category_asmr/`，从源码工作时在仓库的 `plugins-examples/custom_category_asmr/`。写新分类时同时更换插件标识与分类键。卡片上的按钮要在 `actions` 声明并在 `setup` 注册，受限动作标明 `requires_admin`。先核对当前界面是否支持目标位置。
4. 在本技能目录运行 `python -B scripts/validate_plugin.py <插件目录>`。它只检查文件。再用独立片库验证一条正常输入、一条缺配置或空结果、一条错误输入，检查重载后只执行一次、停用后停止。没有宿主时给出本地验证结果，把待验证项说清。

## 安装和交付

- **已连接且用户允许安装**。先用 `write_plugin_draft` 预览，参数包含 `plugin_id`、`manifest` 和 `plugin_py`。核对会写入的文件、已有内容及权限。只有管理员允许 AI 写插件且用户确认该预览，才用相同内容和 `dry_run=false, confirm=true` 写入。内容变动先重新预览。不要代开权限。
- `test_plugin_sandbox` 会在服务进程中执行 Python，即使模拟了部分回调也只能试跑已审阅的代码。禁用真实提交、删除和网络外发。确认允许重载后用 `reload_plugins`、`list_plugins` 核对目标。用户需要启用时用 `configure_plugin` 设置 `enabled=true`，检查实际入口和结果。已有同名插件若在运行，先停下确认替换影响。
- **无写权限或离线交付**。给出只含该插件目录的压缩包。安装到当前实例的外部插件目录，按 `AVERA_PLUGINS_DIR` 或实际挂载位置核实。Docker 内通常是 `/plugins`。禁止覆盖内置目录。管理员可通过 `POST /api/v1/plugins/reload` 重新扫描，再到管理台的插件管理页启用。
- 交付时用用户的语言告诉他在哪里用、试过什么、还有什么没试、如何停用。不要把工具调用清单、内部错误堆栈或英文参数当操作说明。
