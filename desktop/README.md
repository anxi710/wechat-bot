# WeChat Bot 后台安装

使用 [实机环境表](../COMPATIBILITY.md) 核对版本。以下命令从源码根目录运行。只在 Fedora 45 KDE 和 Linux 微信 4.1.13.29 上做过实机验证。其他组合请先用 [Agent Harness 自行适配](../COMPATIBILITY.md#其他版本自行适配)。

## 准备环境

- 使用已登录图形桌面的普通 Linux 用户。需要可用的用户级 systemd、rootless Podman、pasta 网络、Bash、GNU coreutils、GNU tar 和普通用户的本机终端。
- 安装官方 Linux 微信，确认主程序位于 `/opt/wechat/wechat`。镜像构建会把该目录复制进本地镜像。不要把镜像推到注册表。
- 使用系统 Python 3，安装 Click、PyQt6、PyGObject、dbus-python、AT-SPI 和时区数据。前台剪贴板需要 wl-clipboard。图形菜单入口需要 desktop-file-utils。Fedora 包名见下方检查命令。
- 建议安装 TigerVNC 查看器。找不到 `vncviewer` 时，准备脚本会通过 dnf5 下载并校验 Fedora 包，再用 rpm2cpio 和 cpio 解压到用户目录。
- 在宿主机登录自己的 Codex CLI。先做[本地模型目录检查](../COMPATIBILITY.md#模型与工具限制)，再用虚构问题试一次 `./wechat-bot stdin`。若模型无法工作，先不要启用监听。

```sh
rpm -q wechat podman systemd python3 python3-click python3-pyqt6-base python3-gobject python3-dbus at-spi2-core tzdata
podman info --format '{{.Host.Security.Rootless}}'
./wechat-bot --json status
```

`podman info` 应输出 `true`。如果只想手动起草，不需要安装后台服务。

## 首次安装

1. 阅读[隐私与安全说明](../SECURITY.md)。确认群成员了解哪些内容会交给外部服务。准备镜像和后台程序。

   ```sh
   ./desktop/prepare.sh
   ./desktop/install-service.sh
   export PATH="$HOME/.local/bin:$PATH"
   wx-desk status
   ```

   `prepare.sh` 会联网下载 Fedora 容器和软件包。`install-service.sh` 安装到当前用户目录。首次安装默认暂停，不注册开机启用，不启动微信。新终端找不到命令时，使用 `~/.local/bin/wx-desk`。

2. 设置 Bot 名称。默认 `hermes`，想保留时只需查看。改名示例为 `wx-desk name 小助手`。名称可以包含汉字、英文字母和数字，首字符后也可用 `-`、`_`，总长 1 至 24 个字符。不能用全体称呼。名称保存到 `~/.config/hermes-wechat/bot-name`。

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

## 日常操作

| 命令 | 作用 |
| --- | --- |
| `wx-desk status` | 查看桌面、监听、名称、自启动和历史接续状态。回显数只统计当前监听进程。 |
| `wx-desk pause` | 暂停监听和自动回复，清除待补答队列，保留微信登录和本地记忆。 |
| `wx-desk name 小助手` | 暂停后改名。同步调整微信里的群昵称，再运行 `wx-desk ask`。 |
| `wx-desk diagnose` | 暂停后在已打开的私有群窗口做只读校准，按 Ctrl+C 停止。 |
| `wx-desk ask` | 恢复已绑定群的监听、记忆和自动回复。 |
| `wx-desk stop` | 停止本次监听和私有桌面，保留数据卷和自启动设置。 |
| `wx-desk start` | 重启桌面。已暂停或尚未绑定时只启动桌面。 |
| `wx-desk open` | 打开本机查看器。关闭窗口不退出账号，查看器禁用双向剪贴板。 |

需要登录后自启时，执行 `systemctl --user enable hermes-wechat.service`。取消用 `systemctl --user disable hermes-wechat.service`。用户服务何时启动取决于系统的用户会话和驻留设置。安装脚本不修改驻留设置。微信仍可能要求本人扫码。

## 排查与升级

- `wx-desk open` 提示桌面尚未就绪时，先用 `wx-desk status` 检查状态。首次启动需要数秒。账号退出后用查看器登录。
- 只收到本地帮助、提问无响应时，先检查昵称、模型目录、登录和额度。待机时用完整 `@hermes /ask 问题`。单发 `/ask` 只在连聊中生效。
- 完整群标题含人数。群名、人数或账号发生变化时，先暂停并人工核对。当前版本单群绑定，`bind` 不覆盖已有配置。不要复制别人的绑定文件或手工改校验值。目标无法确认时改用手动起草。
- 若提示上次发送未确认，核对手机和私有桌面。不要清除 `ask.pending` 或重发。历史无法唯一衔接时，程序保留原记录并跳过无法核实的旧指令。恢复规则见[实现说明](../agent-harness/WECHAT.md)。
- 升级前确认没有待答或结果不明的发送。先执行 `wx-desk pause` 和 `wx-desk stop`。在新源码目录重新运行 `./desktop/prepare.sh` 和 `./desktop/install-service.sh`。再执行 `wx-desk start`，核对群和账号后用 `wx-desk ask` 恢复。安装程序拒绝覆盖运行中的服务。回退时按相同步骤安装保留的旧版源码，勿删除数据卷。

## 开发与旧入口

`./desktop/build-cli.sh` 从源码清单生成本地运行包 `desktop/wechat-hermes-cli-watch.tar.gz`。无需 Git。包里没有微信程序和测试工具。请从源码根目录执行 [离线测试](../CONTRIBUTING.md)。

服务、数据目录和内部命令保留 `hermes-wechat`、`wechat-hermes` 等历史名称，便于识别已有安装。改 Bot 名称不迁移这些目录。单机单用户只使用一套安装。

未安装用户服务时，`./desktop/wx-desk` 进入临时桌面模式。`start` 创建临时登录，`open` 打开查看器，`diagnose` 只读校准。`stop` 会删除临时容器内的登录和缓存。`test-reply` 会在单独授权并核实口令后尝试一次真实固定发送。临时模式不用于首次常驻绑定。具体边界见[适配说明](../agent-harness/WECHAT.md)。
