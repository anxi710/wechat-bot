# WeChat Bot

一个在 Linux 上运行的个人微信群助手。可以选一段消息起草回复，也可以把备用号放在独立桌面里，只监听一个已绑定的群。项目名是 WeChat Bot，群里叫它什么由你定，默认叫 `hermes`。

> 实机验证范围为 Fedora Linux 45 KDE，x86_64，官方 Linux 微信 4.1.13.29。宿主机使用 Wayland，容器内使用 Xvnc 和 Qt xcb。
>
> 其他发行版、微信版本或桌面组合请先按[兼容性与 Agent Harness 适配指南](COMPATIBILITY.md)自行适配。文中区分实机验证、隔离测试和未验证能力。离线测试通过不能证明某个微信版本支持自动回复。

## 启用前先看风险

- 微信在容器里，Codex 在宿主机上用你的账号运行。程序请求只读沙箱并禁用本地工具。若限制失效、客户端被替换或你额外开放权限，恶意群消息可能诱导助手读取本地文件，把文档、源码或凭据泄露给模型或群成员。建议使用没有私人资料的独立系统用户。
- 待机仍记录群聊并生成摘要。相关文字、引用和照片可能离开本机。任意群成员都可能触发模型调用、消耗额度或诱导助手复述旧消息。详见[数据去向、隔离范围和停用方法](SECURITY.md)。
- 这是非官方桌面自动化工具，微信账号有受限风险。请仅使用有权操作的备用号，在成员知情同意的测试群启用。程序不能验证原生提及、发信人和群的全局身份，手打口令也能触发。

## 先试一下

在项目根目录执行以下命令。前两条只查看帮助和本机能力。最后一条运行离线试验，不用登录微信或 Codex。

```sh
./wechat-bot --help
./wechat-bot --json status
./desktop/test-package
```

命令使用系统的 `/usr/bin/python3`。上面的检查需要 Click，打包测试还需要 PyQt6。完整的[环境要求与复测命令](CONTRIBUTING.md)列出了测试依赖。

| 想做什么 | 从哪里开始 |
| --- | --- |
| 给一段话拟回复 | `./wechat-bot stdin`，输入文字后另起一行按 Ctrl+D。核对预览，确认后才调用模型。 |
| 总结选区 | 复制一段聊天，在 Wayland 桌面执行 `./wechat-bot clipboard`，核对原文后选「提交并总结」。终端使用 `./wechat-bot stdin --summary`。 |
| 在一个群里持续运行 | 按[后台安装指南](desktop/README.md)准备 Podman、登录、绑定并启用。全新安装默认暂停，不自动启动。 |
| 接入自己的 MCP 客户端 | 参阅[仅交接一份草稿](skills/cli-anything-wechat/SKILL.md)。 |

自动起草和后台问答需要宿主机已登录的 Codex CLI，默认模型为 `gpt-6.3-astra`。请先核对[模型与工具限制](COMPATIBILITY.md#模型与工具限制)。使用现有账号额度。

## 群里怎么用

| 默认口令 | 效果 |
| --- | --- |
| `@hermes /ask 周末去杭州，带老人怎么玩？` | 待机时只答一次，不问候、不退场。可以先发 1 至 9 张图，或引用一条消息。 |
| `@hermes /chat` | 问候并开启 5 分钟连续对话。期间可以点名、直接提问或补充条件。 |
| `/ask 只看西湖边的` | 在连聊中明确追问。每次有效提问续时 5 分钟。 |
| `/stop` | 提前结束连聊。已经发出的消息无法撤回。 |
| `@hermes /status` | 查看待机状态、剩余时间、队列和历史接续情况。 |
| `@hermes /help` | 显示简短命令表。单发 `/help` 不响应。 |

安装后可用 `wx-desk name` 查看名称。运行中改名请先 `wx-desk pause`，再执行 `wx-desk name 小助手`。自行把备用号的群昵称改成相同名字。确认目标群后执行 `wx-desk ask`。现在用 `@小助手 /ask 你好`。改名不修改微信账号或原群绑定。

## 消息会去哪里

开启监听后，待机仍记录群文字。问答使用最近 6 小时原文和更早的摘要，关联照片按需提交给 OpenAI。每 6 小时汇总新增文字。原文满 3 天且摘要核对成功后才清理，摘要长期保留。公开搜索可能把关键词、时间范围和站点发给 Exa。`/stop` 只结束对话。要停止记录，请在宿主机用 `wx-desk pause`。

[数据与安全边界](SECURITY.md) · [实机与适配](COMPATIBILITY.md) · [后台安装](desktop/README.md) · [实现说明](agent-harness/WECHAT.md) · [测试指南](agent-harness/cli_anything/wechat/tests/TEST.md) · [性能复测](PERF.md) · [参与开发](CONTRIBUTING.md)

## 许可与来源

项目自有代码按 [MIT](LICENSE) 授权。© 2026 WeChat Bot Contributors。命令行组织方式参考 [HKUDS CLI-Anything](https://github.com/HKUDS/CLI-Anything)，保留 `wx-hermes` 和 `cli-anything-wechat` 入口。

本仓库不分发微信客户端、Podman 镜像、Codex、Qt 或 PyQt。第三方软件适用各自的条款。参阅 [PyQt 许可说明](https://www.riverbankcomputing.com/commercial/license-faq)。`prepare.sh` 使用本机官方客户端在本地构建镜像，请勿把镜像或客户端压缩包上传至本仓库。
