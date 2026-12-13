# WeChat Bot 的微信适配与安全边界

实机适配范围为 **Fedora 45 和官方 Linux 微信 4.1.13.29**。其他系统或微信版本请按[版本边界与 Agent Harness 适配指南](../COMPATIBILITY.md)自行适配。先用合成数据复现界面差异，再验证只读识别、错群停发和发送结果不明时不重试。

[命令行源码](cli_anything/wechat/) 通过 Linux 桌面无障碍接口和剪贴板与外部微信客户端交互。[桌面端](../desktop/README.md) 在独立的 Podman 容器里运行微信，后台助手通过本机管道与宿主机通信。主命令为 `./wechat-bot`，兼容别名 `./wx-hermes`。文中的命令从仓库根目录运行。

**只有一次性口令测试和后台自动回复会向实际微信发送消息。** 微信窗口标题和消息文字无法验证发信人、原生提及或全局群身份。请只在获授权的账号和成员知情同意的群里启用。脚本自动回复可能导致账号受限。

| 入口 | 读取或处理的内容 | 发送边界 |
| --- | --- | --- |
| `./wechat-bot status` 或 `inspect` | 软件包、可执行文件、GI 和 D-Bus 名称 | 不读聊天或剪贴板，不能判断登录状态 |
| `./wechat-bot clipboard` 或 `stdin` | 本次剪贴板文字或标准输入 | 确认后提交给所选的 OpenAI 或 Anthropic 服务，审核后可复制，由用户手动发送 |
| `./wechat-bot test-ui` | 隔离备用账号中指定会话的单一选中项 | 仅供检查选区和可见前缀 |
| `./wechat-bot watch` | 指定窗口中新追加的疑似提及 | 默认复核一条，确认后只起草 |
| `./wechat-bot watch --diagnose --terminal` | 消息列表变化和无障碍接口能力 | 只读，输出脱敏线索 |
| `./wechat-bot watch --terminal --test-reply` | 指定群的一次性口令 | 单独授权后只发固定文字，不调用模型 |
| `wx-desk ask` | 已绑定群的可见消息、记录和关联照片 | 启用后台监听，符合条件时自动回复 |

## 单次起草与手动交稿

前台先显示原文和服务信息。用户确认后，选区以 `untrusted_text` 放入标准输入中的 JSON，由宿主机上的命令行程序提交给选定的服务。取消等待无法撤回已经提交的内容。

- Codex 是默认选项，也可显式执行 `WX_HARNESS=codex ./wechat-bot stdin`。程序在临时目录运行 [Codex exec](https://developers.openai.com/codex/noninteractive/)，使用现有 ChatGPT 登录和额度、临时主目录、只读沙箱以及 `--ephemeral` 和 `--ignore-user-config`。程序从 `codex debug models --bundled` 读取模型定义，生成临时[模型目录配置](https://developers.openai.com/codex/config-reference/)，禁用命令、文件编辑、代码执行、搜索、插件、浏览器、MCP 服务和子代理。
- Claude Code 可用 `WX_HARNESS=claude ./wechat-bot stdin` 选择。程序固定传入 `sonnet`，使用 Anthropic API，不使用 Claude 订阅登录。前台优先读取 `ANTHROPIC_API_KEY`，未设置时才读[宿主机密钥文件](../SECURITY.md#claude-code-凭据)。实际云端调用尚未实测。

[Claude Code 适配层](cli_anything/wechat/core/claude.py)使用[非交互模式](https://code.claude.com/docs/en/headless)和临时 `HOME`。起草、问答、意图判断和摘要使用 `--bare --restricted --tools ''`。程序还传入 `--disable-slash-commands`、`--no-session-persistence`、`--strict-mcp-config`、`--disallowedTools 'mcp__*'`、`--setting-sources ''` 和 `--permission-mode dontAsk`，并禁用 hooks 和自动记忆。独立检索的工具设置见下文。详见 [Claude Code 参数说明](https://code.claude.com/docs/en/cli-reference)。两种命令行程序都在宿主机上运行，工具限制无法替代系统权限隔离。请阅读[本地文件与凭据风险](../SECURITY.md)。

单次起草只接受完整的纯文本答复。模型配置不兼容、调用出错、出现工具事件或等待超过 90 秒时，程序拒绝交稿，不会自动把原文改交另一家服务。正常结束或取消后清理请求临时目录。

加上 `--manual` 时，前台通过 Linux 本地套接字等待同一系统用户用一次性取件码交接。MCP 服务通过标准输入输出处理一单，请求最多有效 5 分钟。关闭前台会停止等待，但已领取的内容无法撤回。详见[手动交稿技能](../skills/cli-anything-wechat/SKILL.md)。

## 前台监听

程序只连接与系统微信可执行文件对应的唯一 AT-SPI 应用。它优先使用独立会话窗口，也能检查主窗口中嵌入的会话。它沿可见分支查找唯一的消息列表，通过共同祖先核对标题和输入控件。完整标题必须一致，窗口、列表和输入框须保持可见。普通监听允许切换到其他应用。

收到消息行变化事件后，程序重新读取已绑定窗口的消息列表。没有事件时也会定期核对。行摘要用随机密钥计算，只留在进程内存中。行对象重建后，已有内容必须保持原序。顶部旧行移出时，旧列表末尾与新列表开头必须有唯一连续重叠，且包含至少两条内容不同的非时间消息。仅收缩、重排或重叠不明确时停止。

`--simulate` 只连接隔离测试目录中的 Qt 窗口和模拟 Codex。`--auto` 依赖该模拟窗口提供的群、账号、发信人、消息序号和目标等元数据，仅供离线演练。真实微信暴露的描述和属性只能用于只读诊断。

### 一次性口令测试

授权后，控制终端显示随机指令。输入 `ARM` 并稳定绑定窗口后建立基线。只有就绪后 120 秒内新增的唯一一条完整匹配指令可触发固定回复。任何知道该口令且能在群中发言的人都可能触发。

程序先核对空输入框，再通过 EditableText 填入固定草稿。写入后重新核对群、列表、指令、草稿和唯一发送按钮，默认只调用可用的 Press 或 Click 动作。没有回显或结果不明时不重试。

### 私有 X11 桌面

当发送按钮只暴露 SetFocus 时，`--private-x11` 需要另行授权，并与 `watch --terminal --test-reply` 一起使用。SetFocus 本身不会发送消息。

- 桌面使用 rootless Podman 和独立的用户映射、D-Bus 及 AT-SPI 会话。不要挂载宿主显示服务或设置 `WAYLAND_DISPLAY`。
- 容器内为 `DISPLAY=:9`。Xvnc 使用本机 Unix 套接字 `/bridge/desktop.sock`，关闭 TCP 监听。私有桌面使用 1.5 倍缩放和能查询活动窗口的窗口管理器。
- 点击依赖 `/opt/wechat/wechat`、`/usr/bin/xdotool`、`libX11.so.6` 和 `libXtst.so.6`。微信须保持在私有桌面前台。

程序核对微信进程、窗口、焦点及按钮位置，移动指针后再次核对目标与草稿。点击前独占创建 `/tmp/xdg/fixed-reply.attempted`。记录只在当前临时运行目录内有效。即使未收到回显，也应保留记录并停止操作。

## 后台模式

按[桌面端说明](../desktop/README.md)完成登录和群绑定。启动器通过 `wx-ask` 连接容器与宿主机。发送前核对微信进程、窗口、完整群标题、消息列表、空编辑框和发送按钮。如果启动时会话区为空，程序可按绑定信息定位唯一匹配的侧栏项，打开后再次核对完整标题。同名群或群人数变化可能影响识别。

常驻服务默认使用 Codex。切换前先用 `wx-desk pause` 暂停，执行 `wx-desk harness claude` 或 `wx-desk harness codex`，确认群成员同意后再用 `wx-desk ask` 恢复。临时桌面可用 `WX_HARNESS=claude ./desktop/wx-desk ask`。两种后台入口都只从宿主机密钥文件读取 Anthropic 凭据。详见[切换常驻服务](../desktop/README.md#切换常驻服务)。

后台实例默认昵称为 `hermes`。安装后先用 `wx-desk pause` 暂停监听，再用 `wx-desk name 小助手` 修改昵称。确认目标群后用 `wx-desk ask` 恢复监听，将下表中的 `@hermes` 换成 `@小助手`。昵称只用于匹配文字，群内任何人都能输入相同指令。

| 群内消息 | 行为 |
| --- | --- |
| `@hermes /ask 问题` | 待机时只答这一问，不发问候或退场语。待机时单发 `/ask 问题` 无效。 |
| `@hermes /chat` | 开启 5 分钟连续对话。可直接点名、用 `/ask 问题` 或自然追问。每个有效提问续时 5 分钟。 |
| `@hermes /help`、`@hermes /status` | 在本机生成命令表或状态，不调用问答模型，也不唤醒或续时。 |
| `/stop` | 结束连续对话，取消排队和生成中的回答。已经点击发送的内容无法撤回。 |

连续对话期间，独立模型会结合近期文字和待答问题，判断普通发言是提问、反馈、补充还是闲聊。多人同时发言时可能误判或漏答。明确点名或用 `/ask` 可以省去一次意图判断。闲聊和重复唤醒不续时。超时后助手退场，监听回到待机。**待机仍会记录和汇总群文字。** 要暂停监听并保留登录，请在本机运行 `wx-desk pause`。

### 连聊的开始与结束

桌面端的 [ChatWindow](cli_anything/wechat/core/chat.py) 用截止时间管理待机和连聊。待机单问不改变截止时间。队列已满时，待机不会唤醒，连聊中的有效提问仍能续时，`/stop` 仍能结束会话。自然提问在准备写入回答时才续时，按收到问题的时刻计算。迟到的回答不会缩短已经延长的时限。

宿主机的 [ChatSession](cli_anything/wechat/core/chat.py) 为每次唤醒和每个待机单问隔离上下文。只有收到对应问题的发送回显，才会沿用回答和公开检索主题。停止或重新唤醒后，上一轮的结果不会覆盖新会话。

### 自然接话的状态转换

[core/intent.py](cli_anything/wechat/core/intent.py) 只管理一批自然发言的判断过程。桌面端 `Candidates` 在等待结果时继续收集新消息。后来的显式提问会把两批发言分开，避免把补充接到错误的问题上。

宿主机 `IntentBatch` 按下表处理同一批发言。`Q` 表示提问，`D` 表示补充，`-` 表示忽略。

| 当前状态 | 事件 | 结果 |
| --- | --- | --- |
| 空闲或可选 | `route` | 保存每条发言之前的上下文，丢弃上一批未选问题，进入等待。 |
| 等待 | `labels` | 模型仍在判断时返回 `null`。历史缺失或限流时每条返回 `-`。判断完成后，有 `Q` 则进入可选，否则回到空闲。 |
| 可选 | `selected` | 每个 `Q` 只能领取一次。最后一个问题被领取后回到空闲。 |
| 任意 | `discard` 或 `chat` | 取消本批判断，清空候选并回到空闲。迟到的结果不再生效。 |

[bridge()](cli_anything/wechat/core/ask.py) 负责与桌面通信、提交模型任务和维护待答队列。[AskWatch](cli_anything/wechat/utils/ask.py) 负责核对可见消息、合并补充和发送。分类期间先到的答案仍按原问题编号暂存。修改这条路径时，先运行[批次转换测试](cli_anything/wechat/tests/test_batch_context.py)和[并发测试](cli_anything/wechat/tests/test_intent_races.py)。

### 回复队列与取消

桌面端 [ReplyQueue](cli_anything/wechat/utils/replies.py) 按入队顺序处理问题。补充按原消息位置匹配，保留同一个问题编号。只有队首可以生成或发送回复。`AskWatch` 负责读写微信、核对回显和暂存交错到达的报文。帮助和状态查询不占用问题队列。

| 队首状态 | 发生的事 | 下一步 |
| --- | --- | --- |
| 空闲 | 队首到达处理时间 | 开始处理，进入等待。 |
| 等待 | 收到有效答案 | 保留草稿，等待写入前复核。 |
| 等待 | 收到补充 | 通知宿主机取消，进入修改状态。后续补充合并，不重复请求重算。 |
| 修改中 | 收到旧结果，包括空结果 | 丢弃旧结果，保留队首和补充，重新排入处理。 |
| 已有草稿 | 写入前收到补充 | 丢弃草稿，直接重算。 |
| 等待、修改中或已有草稿 | 原问题撤回或关闭连聊 | 取消优先于重算。跳过未发出的答案。已点击的回复只等回显。 |

宿主机 [AnswerJobs](cli_anything/wechat/core/jobs.py) 保存每个问题的上下文和当前任务的取消信号。收到取消请求后，仍须等原任务结束。重算沿用问题编号，使用新的取消信号。`bridge()` 先移除补答资格，再向桌面确认可以写入。发送或跳过后才移除问题快照。

### 掉线和补答

常驻版通过用户级 systemd 分开管理微信和监听。微信登录状态和缓存保存在当前用户的 Podman 私有卷。关闭查看窗口后后台仍可运行。需要重新登录时，从应用菜单打开「WeChat Bot 微信登录」并自行确认。

重新连接时，程序比对原记录末尾与可见消息，必要时在已绑定群内上翻，最多 32 次、256 条文字。只有唯一匹配并返回底部才补入原记录。首次启动且没有可信记录时，首屏只作基线。未能确认连续性的历史不触发回复。

宿主机的 [Recovery](cli_anything/wechat/core/recovery.py) 根据断点、待答记录和连聊状态生成补答计划。[桌面端](cli_anything/wechat/utils/recovery.py) 回到底部后逐条核对原文、顺序和待机单问的位置。双方共用[消息解析和通信格式](cli_anything/wechat/core/protocol.py)。宿主机在接收补答时再次核对历史，每个位置只能领取一次。

待机单问须在断线前已经收到，且尚未允许写入微信，才可从已核对的记录中恢复。连续对话的恢复信息最多采用 30 分钟。程序先取消问题的补答资格，再允许桌面写入，因此中断时可能漏答。`/stop`、正常超时和主动暂停会清空补答资格。

桌面端对每个任务只尝试发送一次。出现唯一回显且输入框清空后，程序才移除 `ask.pending`。客户端回显无法证明对方收到消息。发送结果不明时不要重发或清除标记。

连续对话如果反复断线，补答有两项已知限制。同一批补读的两条同文问题可能无法区分，再次断线时可能重复补答。多题补答只交接了一部分就再次断线时，也可能漏答。

### 引用、补充和照片

程序将已识别引用的第一行作为问题，其余引用内容只作不可信上下文。连续对话中，写入回答前可合并提问后 25 秒内且相隔不超过 12 条消息的补充，最多 6 条文字。若已开始生成，程序可取消等待并按补充后的内容重新生成。独立问题按顺序排队。最多排队 10 条，每分钟最多受理 10 个模型问题，等待超过 120 秒的问题会跳过。

图片问题可关联最近一组连续照片。程序在私有桌面核对缩略图和复制动作，用 `xclip` 读取私有剪贴板中的 PNG，不跟随文件路径或读取宿主桌面剪贴板。按显示顺序最多提交 9 张，每张最多 12 MiB，合计最多 40 MiB。Codex 读取 `/dev/shm` 中的临时图片文件。Claude Code 通过标准输入接收 Base64 编码的图片。无法核实整组图片时不提交残缺图片。

### 记录、模型与检索

- 宿主机在 `~/.local/share/wechat-hermes/` 下按群校验值保存文字记录和每日摘要。目录权限为 `0700`，记录文件权限为 `0600`。图片只留占位文字，模型的文字回答也会进入记录。微信自身的客户端缓存单独保存。
- 程序按上海时间每天 0、6、12、18 时分段，将新增群文字交给模型生成摘要。每日摘要长期保留。只有整个时段的原文全都满 72 小时、摘要核对通过且原文未变，才会在后续维护时清理该时段的原文。暂停期间不汇总，恢复后补齐已记录时段。
- 语义判断、问答、关联照片和摘要由所选服务处理。Codex 使用 OpenAI 账号额度，Claude Code 消耗 Anthropic API 额度。提问时可附最近 6 小时的原文、更早的摘要和关联照片。文字上下文按 200,000 字节预算优先保留较新的内容。即使助手最后没有回复，唤醒期间的普通发言也可能已提交给所选服务。切换服务保留已有记录，历史文字和摘要可能交给新服务。
- 上述模型不能调用终端、文件工具、浏览器或插件。独立检索从本题、补充和同轮已公开检索的关键词中选词，不接收整段群历史、摘要或照片。关键词仍可能包含敏感信息，请避免在提问中写入私人信息。
- 近期查询可向 Exa 的 `mcp.exa.ai` 提交公开关键词、日期和站点限制，默认回看 90 天。程序最多取三条带日期的线索，再由所选服务单独查证。回答中的链接须出现在本轮搜索结果中。网页发布日期依赖模型读取，登录后才能看到的内容可能无法核实。
- 独立检索使用 Codex 原生搜索或 Claude Code 的 `WebSearch`。在 Claude Code 2.1.346 的隔离测试中，启用 `--bare` 后无法使用该工具。仅检索请求省略 `--bare`，使用 `--tools WebSearch --allowedTools WebSearch`，保留 `--restricted`、空设置来源、严格 MCP 配置，并禁用 hooks、斜杠命令和会话保存。程序核对本轮工具调用事件和 `tool_use_result.results` 中的来源链接。

Claude Code 的验证使用官方 2.1.346 客户端和隔离容器内的本机回环模拟 API。该验证覆盖本地调用方式，未验证真实 Anthropic 云端登录、额度或搜索质量。

## 参考与致谢

- 命令映射、Click 命名空间、后端组织和测试流程参考 HKUDS 的 [CLI-Anything Codex 指引](https://github.com/HKUDS/CLI-Anything/blob/main/codex-skill/SKILL.md)、[构建命令](https://github.com/HKUDS/CLI-Anything/blob/main/cli-anything-plugin/commands/cli-anything.md) 和 [HARNESS](https://github.com/HKUDS/CLI-Anything/blob/main/cli-anything-plugin/HARNESS.md)。本项目手工实现适配层，未运行第三方生成脚本。
- 独立会话窗口和消息列表的结构参考 [pywechat 的 Linux 说明](https://github.com/Hello-Mr-Crab/pywechat/blob/main/docs/LINUX.md)。项目未导入该库。
