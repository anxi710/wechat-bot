<h1 align="center">WeChat Bot</h1>

<p align="center">Linux 上的个人微信群助手。选一段消息起草回复，或让助手在一个指定群里自动答疑。</p>

<p align="center">
  <a href="https://github.com/anxi710/wechat-bot/releases/latest"><img src="https://img.shields.io/github/v/release/anxi710/wechat-bot?label=Release&amp;color=1168cf" alt="最新正式版"></a>
  <a href="https://github.com/anxi710/wechat-bot/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/anxi710/wechat-bot/ci.yml?branch=main&amp;label=CI&amp;logo=githubactions&amp;logoColor=white" alt="主分支离线测试"></a>
  <a href="COMPATIBILITY.md"><img src="https://img.shields.io/badge/Fedora-45%20KDE-294172?logo=fedora&amp;logoColor=white" alt="实测系统 Fedora 45 KDE"></a>
  <a href="COMPATIBILITY.md"><img src="https://img.shields.io/badge/WeChat-4.1.13.29-148455?logo=wechat&amp;logoColor=white" alt="实测 Linux 微信 4.1.13.29"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/anxi710/wechat-bot?label=License&amp;color=6951ba" alt="MIT 许可证"></a>
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#选择模型后端">选择模型后端</a> ·
  <a href="#群聊命令">群聊命令</a> ·
  <a href="#工作原理">工作原理</a> ·
  <a href="#技术栈">技术栈</a> ·
  <a href="SECURITY.md">安全与隐私</a>
</p>

> [!WARNING]
> 这是一个 AI 辅助开发的非官方项目。请先审查代码和权限，在隔离环境中测试。模型可能误读群聊或给出错误信息，请自行甄别并核实重要结论。
>
> 自动操作微信可能导致账号受限。请使用获授权的备用号，征得群成员同意后再启用。待机时仍记录群聊，相关文字和照片可能发送给所选服务（OpenAI 或 Anthropic）。
>
> 微信在容器内运行，模型客户端在宿主机上运行。程序禁用本地工具。若限制失效，恶意消息可能诱导模型读取或泄露本地文件。建议使用没有私人资料的独立系统用户。

实机验证限于 Fedora Linux 45 KDE（x86_64、Wayland）和官方 Linux 微信 4.1.13.29。其他组合请先按[兼容性与 Agent Harness 适配指南](COMPATIBILITY.md)自行适配并验证。离线测试通过不能证明其他版本支持自动回复。

## 快速开始

当前 `main` 分支的源码版本为 `0.2.0`。正式版请从 [GitHub Releases](https://github.com/anxi710/wechat-bot/releases/latest) 下载。[`v0.1.0`](https://github.com/anxi710/wechat-bot/releases/tag/v0.1.0) 只内置 Codex。

与 `v0.1.0` 相比，`0.2.0` 支持选用 Claude Code。启用监听后，微信需要本人登录时，[常驻服务](desktop/README.md#日常操作)会在已解锁的本机桌面打开登录窗口。登录后只收起自动打开的窗口。若原群历史暂未接续，助手会在空闲时[重试补读](agent-harness/WECHAT.md#掉线和补答)，不会重放迟补的指令。

进入项目根目录，使用系统 Python 3 和 Click 运行以下命令。打包测试还需要 PyQt6。无需登录微信或模型服务。

```sh
./wechat-bot --version
./wechat-bot --help
./wechat-bot --json status
./desktop/test-package
```

`status` 只检查本机环境，不读聊天或剪贴板，也不判断微信是否已登录。最后一条命令用模拟数据检查打包结果。

| 想做什么 | 如何开始 |
| --- | --- |
| 手动起草 | 运行 `./wechat-bot stdin`，输入文本，另起一行按 Ctrl+D。确认原文后才调用模型，草稿由你审核和发送。 |
| 总结聊天 | 在 Wayland 桌面复制消息，运行 `./wechat-bot clipboard`，选择「提交并总结」。终端也可用 `./wechat-bot stdin --summary`。 |
| 后台自动回复 | 按[后台安装指南](desktop/README.md)准备私有桌面、登录并绑定一个群。新安装默认暂停，确认后运行 `wx-desk ask`。 |
| 交给自己的 MCP 客户端 | 使用 `./wechat-bot stdin --manual`，按[单次交稿说明](skills/cli-anything-wechat/SKILL.md)领取原文并交回草稿。 |

## 选择模型后端

| 后端 | 宿主机凭据与用量 | 前台起草 |
| --- | --- | --- |
| Codex CLI（默认，`gpt-6.3-astra`） | 使用已有 ChatGPT 登录和账号额度 | `./wechat-bot stdin` |
| Claude Code（`sonnet`） | 使用 [Anthropic API 密钥](SECURITY.md#claude-code-凭据)，按量计费 | `WX_HARNESS=claude ./wechat-bot stdin` |

前台选择只对本次命令生效。用 `WX_HARNESS=claude ./wechat-bot --json status` 查看选择，不会调用模型。Claude Code 2.1.346 通过了[本地模拟接口测试](COMPATIBILITY.md#模型与工具限制)，尚未验证真实云端调用。

已安装当前版本的常驻服务时，请先按[后台切换指南](desktop/README.md#切换常驻服务)配置凭据。切换会保留群记录，旧消息和摘要可能发给新服务。请先确认群成员同意。

```sh
wx-desk pause && wx-desk harness claude && wx-desk ask
```

切回时将 `claude` 换成 `codex`。调用失败时程序不会自动切换服务。

## 群聊命令

以下示例使用默认昵称 `hermes`。程序匹配窗口里的文字，无法可靠验证原生提及、发信人或群的全局身份。任何群成员手打相同口令都可能触发。

| 发到群里 | 助手的行为 |
| --- | --- |
| `@hermes /ask 周末去杭州，带老人怎么玩？` | 待机时只答一次，不开启连聊。可引用一条消息，或先连续发送 1 至 9 张照片。 |
| `@hermes /chat` | 问候并开启 5 分钟连聊。期间可直接提问、追问或补充条件。 |
| `/ask 只看西湖边的` | 连聊中明确追问。每次有效提问续时 5 分钟。 |
| `/stop` | 提前结束连聊，回到待机。已发出的消息无法撤回。 |
| `@hermes /status` | 查看剩余时间、队列、历史接续与当前模型连通性。 |
| `@hermes /help` | 显示简短命令表。单发 `/help` 不响应。帮助和状态查询都不续时。 |

待机时，收到联网答复后，可在 5 分钟内紧接着发 `@hermes /ask 那周末几点开门`。助手可沿用刚才查过的公开关键词。若中间有人插话，或要查的名称只在答复中出现，请在追问里写明公开名称。

要改名，先用 `wx-desk name` 查看当前名称。运行 `wx-desk pause` 后执行 `wx-desk name 小助手`，再手动把备用号的群昵称改为「小助手」。核对目标群后运行 `wx-desk ask`，即可使用 `@小助手 /ask 你好`。改名不会改变原群绑定。

## 工作原理

容器里的 `wx-ask guest` 读取绑定群的可见消息。宿主机上的 `wx-ask host` 管理记录，调用[选定的模型后端](agent-harness/cli_anything/wechat/core/harness.py)处理问题。两端通过本机管道逐行交换 JSON 消息，无需配置 Webhook 或保持外部助手会话在线。

```mermaid
flowchart TD
    route(["绑定群的新消息"]) -->|普通聊天| quiet["不回复"]
    route -->|提问或追问| ask["Codex 或 Claude Code 生成回答"]
    route -->|帮助或状态| local["本地生成回复"]
    ask -->|需要查证| web["检索公开网页"]
    ask -->|直接回答| guard{"发送前复核"}
    web --> guard
    local --> guard
    guard -->|通过| send(["发送并核对回显"])
    guard -->|未通过| skip["停止发送"]

    classDef model fill:#eaf2ff,stroke:#4e79bd,color:#173e79
    classDef desktop fill:#e1f6ed,stroke:#258568,color:#104e3e
    classDef decision fill:#fff5dc,stroke:#bb8626,color:#61430b
    classDef silent fill:#f1f5f9,stroke:#94a3b8,color:#334155
    class ask,web model
    class route,local,send desktop
    class guard decision
    class quiet,skip silent
```

前台的 `--manual` 走单独的[本机 MCP 接口](agent-harness/WECHAT.md#单次起草与手动交稿)。独立客户端用一次性取件码领取一段经你确认的原文，只能交回草稿。是否发送由你决定。

### 从判断到发送

- 连聊期间，助手结合上下文判断普通发言是新问题、对上一问的补充，还是群友闲聊。即使最终没有回复，相关文字也可能已提交给所选服务。
- 问答可带上最近 6 小时的群文字、更早的摘要、引用和关联照片。需要查证时，程序提取公开关键词，单独调用所选后端的网页搜索工具。近期查询还可能把关键词、日期和站点限制交给 Exa。检索步骤不接收整段群历史或照片。
- 发送前，程序再次核对群标题、原消息和空输入框。为避免断线后重复回复，助手在写入前将问题移出补答队列，最多点击一次发送按钮。结果不明时不重发。本地回显无法证明对方已收到消息。

### 待机时会记录什么

`/stop` 只结束连聊。待机时仍记录群文字，每 6 小时将新增文字交给所选服务生成摘要，跨天补齐。原文满 3 天且摘要核对成功后才清理，每日摘要长期保留。照片在记录里只留占位符，文字回答会保留。微信客户端缓存另计。

要停止记录和自动回复，请在宿主机运行 `wx-desk pause`。详见[数据去向、权限与停用方法](SECURITY.md)。

## 技术栈

| 模块 | 技术 | 用途 |
| --- | --- | --- |
| [命令行与预览](agent-harness/cli_anything/wechat/wechat_cli.py) | Python 3、Click、PyQt6 | 解析命令，预览选区并确认是否提交。 |
| [后台服务](desktop/service.sh) | systemd 用户服务、无特权 Podman | 分别管理私有桌面与监听进程，断线后核对原群并尝试接续。 |
| [私有桌面](desktop/session/start.sh) | Xvnc、Openbox、Qt xcb | 在独立 X11 桌面运行官方 Linux 微信。 |
| [监听](agent-harness/cli_anything/wechat/utils/ask.py)与[发送](agent-harness/cli_anything/wechat/utils/private_x11.py) | D-Bus、AT-SPI、XTest | 通过无障碍接口读写文字，用 XTest 点击发送按钮。 |
| [本地记忆](agent-harness/cli_anything/wechat/core/memory.py) | JSONL、JSON | 按群保存文字，校验每日摘要，清理过期原文。 |
| [模型调用](agent-harness/cli_anything/wechat/core/harness.py) | [Codex CLI](agent-harness/cli_anything/wechat/core/codex.py)、[Claude Code](agent-harness/cli_anything/wechat/core/claude.py) | 共用提示词和超时控制，分别处理权限、图片和返回结果。 |
| [问答](agent-harness/cli_anything/wechat/core/ask.py)与[检索](agent-harness/cli_anything/wechat/core/web.py) | 后端内置搜索、Exa | 判断意图、处理图文问题，按需查证公开资料。 |

[实现与边界](agent-harness/WECHAT.md) · [更新日志](CHANGELOG.md) · [测试指南](agent-harness/cli_anything/wechat/tests/TEST.md) · [性能复测](PERF.md) · [参与开发](CONTRIBUTING.md)

## 致谢与许可

感谢 [HKUDS / CLI-Anything](https://github.com/HKUDS/CLI-Anything) 提供的 Agent Harness 开发指南。项目参考了它的命令映射、后端分层和子进程测试方法，自行实现[微信适配层](agent-harness/WECHAT.md#参考与致谢)。运行时无需安装 CLI-Anything 插件。仍可通过 `./wx-hermes` 和 `./cli-anything-wechat` 使用命令行。

项目自有代码按 [MIT](LICENSE) 授权。© 2026 WeChat Bot Contributors。

本仓库不分发微信客户端、Podman 镜像、Codex、Claude Code、Qt 或 PyQt。第三方软件适用各自的条款，参阅 [PyQt 许可说明](https://www.riverbankcomputing.com/commercial/license-faq)。`desktop/prepare.sh` 使用本机官方客户端构建镜像，请勿上传镜像或客户端压缩包。
