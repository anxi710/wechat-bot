# WeChat Bot 后台安装

使用 [实机环境表](../COMPATIBILITY.md) 核对版本。以下命令从源码根目录运行。只在 Fedora 45 KDE 和 Linux 微信 4.1.13.29 上做过实机验证。其他组合请先用 [Agent Harness 自行适配](../COMPATIBILITY.md#其他版本自行适配)。

## 准备环境

- 使用已登录图形桌面的普通 Linux 用户。需要可用的用户级 systemd、rootless Podman、pasta 网络、Bash、GNU coreutils、GNU tar 和普通用户的本机终端。
- 安装官方 Linux 微信，确认主程序位于 `/opt/wechat/wechat`。镜像构建会把该目录复制进本地镜像。不要把镜像推到注册表。
- 使用系统 Python 3，安装 Click、PyQt6、PyGObject、dbus-python、AT-SPI 和时区数据。前台剪贴板需要 wl-clipboard。图形菜单入口需要 desktop-file-utils。Fedora 包名见下方检查命令。
- 查看器用 `flock` 防止重复打开。自动弹窗用 `xdpyinfo` 检查本机显示，用 `awk` 检查 TigerVNC 的连接诊断。建议安装 TigerVNC 查看器。找不到 `vncviewer` 时，准备脚本会通过 dnf5 下载并校验 Fedora 包，再用 rpm2cpio 和 cpio 解压到用户目录。
- 在宿主机安装所选的命令行程序。先核对[模型与工具限制](../COMPATIBILITY.md#模型与工具限制)，再按下节用合成问题验证起草。若模型无法工作，先不要启用监听。

```sh
rpm -q wechat podman systemd python3 python3-click python3-pyqt6-base python3-gobject python3-dbus at-spi2-core tzdata
podman info --format '{{.Host.Security.Rootless}}'
./wechat-bot --json status
```

`podman info` 应输出 `true`。如果只想手动起草，不需要安装后台服务。

## 选择模型服务

| 服务 | 宿主机准备 | 前台起草 |
| --- | --- | --- |
| Codex（默认） | 安装 Codex CLI 并登录 ChatGPT，使用 OpenAI 账号额度。 | `./wechat-bot stdin` 或 `WX_HARNESS=codex ./wechat-bot stdin` |
| Claude Code | 安装 Claude Code 并配置 Anthropic API 密钥。程序固定传入模型别名 `sonnet`，单独使用 API 额度，不使用 Claude 订阅。 | `WX_HARNESS=claude ./wechat-bot stdin` |

Claude Code 2.1.346 只在隔离容器里连接过本机模拟 API，尚未实测真实云端调用。前台优先读取 `ANTHROPIC_API_KEY`，未设置时才读 `~/.config/hermes-wechat/anthropic.key`。常驻和临时后台只读宿主机上的这个文件。请使用当前用户拥有、权限为 `0600` 或 `0400` 的普通文件，内容只放一行密钥，不要用符号链接。请在私有环境中配置，避免把密钥写在命令行、聊天、日志或源码里。详见[凭据与隔离风险](../SECURITY.md#claude-code-凭据)。

可先用 `WX_HARNESS=claude ./wechat-bot --json status` 检查本次选择的 `harness` 和 `model`。这一步不调用模型，无法验证密钥和额度。前台命令中的 `WX_HARNESS` 只对该次调用生效，不改变常驻服务的配置。

在交互终端执行表中的前台命令，输入一段虚构文字后按 Ctrl+D。核对预览和服务名称后，输入 `OK` 会实际提交给所选服务并消耗额度。收到草稿后可直接回车结束，不复制、不发送。

## 首次安装

1. 阅读[隐私与安全说明](../SECURITY.md)。确认群成员了解哪些内容会交给外部服务。准备镜像和后台程序。

   ```sh
   ./desktop/prepare.sh
   ./desktop/install-service.sh
   export PATH="$HOME/.local/bin:$PATH"
   wx-desk status
   ```

   `prepare.sh` 会联网下载 Fedora 容器和软件包。`install-service.sh` 安装到当前用户目录。首次安装默认暂停，不注册开机启用，不启动微信。新终端找不到命令时，使用 `~/.local/bin/wx-desk`。

2. 首次安装默认使用 Codex。若要使用 Claude Code，在暂停状态下执行 `wx-desk harness claude`，然后再绑定群。Bot 名称默认为 `hermes`，想保留时只需查看。改名示例为 `wx-desk name 小助手`。名称可以包含汉字、英文字母和数字，首字符后也可用 `-`、`_`，总长 1 至 24 个字符。不能用全体称呼。名称保存到 `~/.config/hermes-wechat/bot-name`。

   ```sh
   wx-desk name
   wx-desk start
   wx-desk status
   ```

3. 等私有桌面运行后执行 `wx-desk open`。也可用应用菜单里的「WeChat Bot 微信登录」。本人扫码登录备用号，只打开指定的测试群。用微信把自己的群昵称设为刚才的名称。记下含人数和空格的完整群标题，停在最新一条消息，保持输入框为空。可关闭查看器，微信仍运行。登录可能导致同一账号的其他电脑端下线。

4. 在宿主机私有终端执行 `wx-desk bind`。按提示输入完整群标题，输入不回显。核对当前账号与群后，输入 `BIND`。直接回车可以取消。程序两次检查目标和空输入框，只存校验值和进程标识，不往群里发消息。绑定完成后仍然暂停。

5. 确认愿意开始记录群消息、使用模型额度并自动回复时，再执行以下命令。

   ```sh
   wx-desk ask
   wx-desk status
   ```

   首次建立基线时程序会读取可见历史。看到待唤醒后，可以在已获授权的群里发 `@hermes /help`。若改过名称，请用实际昵称。主机启动监听和群里开启五分钟对话是两个独立操作。

## 切换常驻服务

切换前确认没有待答问题或结果不明的发送。暂停会清除待补答队列，不会清空群记录或每日摘要。恢复后，问答、意图判断、照片和摘要均由所选服务处理。历史文字、旧摘要和待汇总的记录可能提交给新服务。请先向群成员说明变更并取得同意。

已安装并绑定的常驻服务按以下步骤切换到 Claude Code。请先按[选择模型服务](#选择模型服务)准备密钥文件。前台验证时先取消 `ANTHROPIC_API_KEY` 环境变量，确保读取的是后台使用的文件。

```sh
wx-desk pause &&
wx-desk harness claude &&
wx-desk ask &&
wx-desk status
```

若任一步失败，请停下核对。选择保存在 `~/.config/hermes-wechat/harness`，常驻服务忽略当前终端的 `WX_HARNESS`。要切回 Codex，请依次执行 `wx-desk pause`、`wx-desk harness codex` 和 `wx-desk ask`。请求失败时程序不会自动切换到另一家服务。切回 Codex 不会删除 Anthropic 密钥文件。

## 日常操作

| 命令 | 作用 |
| --- | --- |
| `wx-desk status` | 查看桌面、监听、名称、模型服务、自启动和历史接续状态。回显数只统计当前监听进程。 |
| `wx-desk pause` | 暂停监听和自动回复，清除待补答队列，保留微信登录和本地记忆。 |
| `wx-desk harness` | 查看常驻服务的模型选择。暂停后可加 `claude` 或 `codex` 切换，确认后用 `wx-desk ask` 恢复。 |
| `wx-desk name 小助手` | 暂停后改名。同步调整微信里的群昵称，再运行 `wx-desk ask`。 |
| `wx-desk diagnose` | 暂停后在已打开的私有群窗口做只读校准，按 Ctrl+C 停止。 |
| `wx-desk ask` | 恢复已绑定群的监听、记忆和自动回复。 |
| `wx-desk stop` | 停止本次监听和私有桌面，保留数据卷和自启动设置。 |
| `wx-desk start` | 重启桌面。已暂停或尚未绑定时只启动桌面。 |
| `wx-desk open` | 打开本机查看器。关闭窗口不退出账号，查看器禁用双向剪贴板。 |

需要登录后自启时，执行 `systemctl --user enable hermes-wechat.service`。取消用 `systemctl --user disable hermes-wechat.service`。用户服务何时启动取决于系统的用户会话和驻留设置。安装脚本不修改驻留设置。微信仍可能要求本人扫码。

已绑定且未暂停时，监听服务连续两次检测到微信需要登录，才在当前用户解锁的本机图形桌面打开查看器。服务先启动时会等桌面就绪。正常监听或等待同步时不会弹窗，无需另设 KDE 自启动项。

请本人扫码或在手机上确认。确认已登录后，程序只收起自动打开的窗口。原群核对通过、输入框为空且消息就绪后，后台继续补读和监听。提前关闭窗口后，本轮不会再弹，可从应用菜单「WeChat Bot 微信登录」或用 `wx-desk open` 重新打开。手动暂停后仍须用 `wx-desk ask` 恢复。

## 排查与升级

- `wx-desk open` 提示桌面尚未就绪时，先用 `wx-desk status` 检查状态。首次启动需要数秒。账号退出后用查看器登录。
- 只收到本地帮助、提问无响应时，先检查昵称和所选服务。Codex 需要可用的登录、模型目录和额度。Claude Code 需要有效的 API 密钥文件、权限和额度。前台仅用环境变量成功，无法证明后台能读取密钥文件。待机时用完整 `@hermes /ask 问题`。单发 `/ask` 只在连聊中生效。
- 在宿主机运行 `journalctl --user -u hermes-wechat.service -t wechat-ask-skip --since today --no-pager` 查看问答跳过原因。记录含时间、请求号、阶段、原因及可取得的进程退出码，沿用系统 journal 的留存设置。群消息、草稿、原始错误输出和登录凭据不会写入此日志。也可在群内发送 `@hermes /status` 查看当前模型后端的 30 秒异步连通探测结果（60 秒内复用，问答优先）。
- 完整群标题含人数。群名、人数或账号发生变化时，先暂停并人工核对。当前版本单群绑定，`bind` 不覆盖已有配置。不要复制别人的绑定文件或手工改校验值。目标无法确认时改用手动起草。
- 若提示上次发送未确认，核对手机和私有桌面。不要清除 `ask.pending` 或重发。
- 若 `wx-desk status` 显示历史未接续，程序会保留断点并继续记录新消息。保持原群停在最新消息，留空输入框。每次连接空闲时最多复核三次。补录不会触发旧指令。复核耗尽后，未决断点保留到下次连接。恢复规则见[实现说明](../agent-harness/WECHAT.md)。
- 如果只更新登录窗口，可以在服务运行时执行 `./desktop/install-service.sh --viewer-only`。安装程序核对服务文件和 `wx-desk` 的其他操作后，只替换 `wx-desk`。新逻辑从下次打开窗口起生效，当前窗口、微信登录和监听保持不变。
- 若只更新监听与问答 CLI（不改动服务单元、会话脚本和 `wx-desk`），可先停止监听 `systemctl --user stop hermes-wechat.service`，再运行 `./desktop/install-service.sh --cli-only`，最后启动 `systemctl --user start hermes-wechat.service`。该入口保留现有容器、登录状态、原群绑定与 `wx-desk` 不变。
- 全量升级前确认没有待答或结果不明的发送。先执行 `wx-desk pause` 和 `wx-desk stop`。在新源码目录重新运行 `./desktop/prepare.sh` 和 `./desktop/install-service.sh`。再执行 `wx-desk start`，核对群和账号后用 `wx-desk ask` 恢复。全量安装会拒绝覆盖运行中的服务。回退时按相同步骤安装保留的旧版源码，勿删除数据卷。

### 代理与校时配置

用户级 systemd 服务不会自动继承交互式终端里的环境变量。`desktop/install-service.sh` 升级时只覆盖基础 `.service` 文件，会保留已有的 `*.service.d/` drop-in 目录不变。修改 drop-in 后请运行 `systemctl --user daemon-reload`，并在合适时机重启对应服务。

- **宿主机模型代理（`hermes-wechat.service.d`）**：宿主机调用 `codex` 或 `claude` 时会传递 `HTTP_PROXY`、`HTTPS_PROXY`、`NO_PROXY`，而私有微信容器固定禁用宿主机代理（`--http-proxy=false`）。如需为模型请求设置本地代理，可在 `~/.config/systemd/user/hermes-wechat.service.d/` 添加 `.conf` 文件，在 `[Service]` 中配置 `Environment=HTTP_PROXY=http://127.0.0.1:<代理端口>`、`HTTPS_PROXY=...`、`NO_PROXY=127.0.0.1,localhost,::1`，勿将个人端口或凭据提交到仓库。
- **开机或唤醒后校时（`hermes-wechat-desktop.service.d`）**：群记录时间、6 小时摘要分段（上海时间）、72 小时清理与 `/chat`、`/status` 计时均依赖准确的宿主机系统时间。若服务在开机后早于网络对时启动，可在 `~/.config/systemd/user/hermes-wechat-desktop.service.d/` 添加 `.conf` 文件，在 `[Service]` 中先清空 `ExecStart=`，再等待时间同步后启动桌面（例如 `ExecStart=/bin/sh -c '/usr/bin/chronyc -n waitsync 0 0.1 0 2 >/dev/null && exec "%h/.local/lib/hermes-wechat/wx-desk" desktop'`）。

## 开发与旧入口

`./desktop/build-cli.sh` 从源码清单生成本地运行包 `desktop/wechat-hermes-cli-watch.tar.gz`。无需 Git。包里没有微信程序和测试工具。请从源码根目录执行 [离线测试](../CONTRIBUTING.md)。

服务、数据目录和内部命令保留 `hermes-wechat`、`wechat-hermes` 等历史名称，便于识别已有安装。改 Bot 名称不迁移这些目录。单机单用户只使用一套安装。

未安装用户服务时，`./desktop/wx-desk` 进入临时桌面模式。`start` 创建临时登录，`open` 打开查看器，`diagnose` 只读校准。`stop` 会删除临时容器内的登录和缓存。`test-reply` 会在单独授权并核实口令后尝试一次真实固定发送。临时模式不用于首次常驻绑定。具体边界见[适配说明](../agent-harness/WECHAT.md)。

已完成授权和群校验的临时桌面可以用 `WX_HARNESS=claude ./desktop/wx-desk ask` 启动 Claude Code 监听。密钥仍只从宿主机文件读取。先前已有监听时，先用 `./desktop/wx-desk pause` 暂停。显式选用 Codex 可执行 `WX_HARNESS=codex ./desktop/wx-desk ask`。
