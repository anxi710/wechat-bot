# WeChat Bot 实机范围与 Agent Harness 适配

2026 年 12 月 12 至 13 日，开发版在以下环境使用官方 Linux 微信和一个已获授权的备用号测试。发布候选版沿用这套实现。实机记录和本次发布测试分开列出。

## 已核实的实机环境

| 组件 | 版本和运行方式 |
| --- | --- |
| 宿主系统 | Fedora Linux 45 KDE Plasma Desktop Edition，x86_64 |
| 桌面 | KDE Plasma 6.8.4、KWin 6.8.4、Wayland |
| 微信 | 官方 Linux WeChat 4.1.13.29，RPM `wechat-4.1.13.29-1.x86_64`。容器的 `/opt/wechat/wechat` 与宿主机安装的可执行文件逐字节相同。 |
| 容器与进程管理 | 普通用户运行的 Podman 6.2.1、Fedora 45 容器、systemd 262.2 用户服务 |
| 私有桌面 | TigerVNC Xvnc 1.16.2、Openbox 3.6.1、X11、Qt xcb、缩放 1.5 倍。初始 1600 × 1050，监听时尝试扩大历史区。 |
| 无障碍接口 | AT-SPI 2.62.2、PyGObject 3.58.1、dbus-python 1.5.1 |
| 宿主机运行环境 | 系统 Python 3.15.2、PyQt6 6.12.1、Click 8.4.2 |
| 模型 | 起草实测 Codex CLI 0.177.3，`gpt-6.3-astra`。复核时本机为 0.177.4，只离线检查了它的内置模型目录和工具限制参数。 |

## 验证到了哪一步

| 证据 | 范围 |
| --- | --- |
| 真实群验收 | 手机发送一次性指令后只收到一条固定回复。后台问答、唤醒、追问、手动停止、状态查询、引用、单图和连续五图问答均有客户端回显。关掉查看器后监听仍运行。重新登录后核对并接续了群记录。 |
| 本次候选版 | 使用合成消息、模拟服务或隔离窗口验证首次安装默认暂停、只读绑定、改名、待机单问、点名帮助、切群拒发和断线重复保护。本次没有在真实群再次发送测试消息。 |
| 未验证 | 九张图是程序上限。未用九张实拍图完成收发测试。没有验证永久免扫码、任意刷屏零漏读或每次点击都送达。没有在干净机器上从头构建并登录完整发布镜像。 |

曾出现微信客户端崩溃，恢复时可能仍要手机确认。客户端回显只能说明本地界面出现了文字。同名同人数的群不能靠标题可靠区分，也无法验证谁发了指令。

实机运行的旧镜像从宿主机补充 `xclip` 和 `xrandr`。候选版 [Containerfile](desktop/Containerfile) 在构建时安装并检查这两个程序。用 `./desktop/prepare.sh` 构建本地镜像，不要依赖旧镜像。

## 核对本机版本

在源码根目录运行。这些命令不读取群聊，不启动监听。

```sh
cat /etc/os-release
uname -m
rpm -q wechat podman systemd plasma-desktop kwin python3 python3-pyqt6-base at-spi2-core
./wechat-bot --json status
codex --version  # 使用 Codex 时运行
claude --version  # 使用 Claude Code 时运行
```

没有 RPM 的系统请用本机包管理器确认微信版本。`version` 为空表示未识别。Ubuntu 的 CI 任务只覆盖离线测试。没有验证其他发行版、其他微信版本、ARM、Windows、macOS、Wine 或宿主机原生 Wayland 窗口的自动发送。

## 模型与工具限制

程序按顺序在 `~/.local/bin`、`/usr/local/bin`、`/usr/bin` 查找所选客户端 `codex` 或 `claude`。只需安装所选的一种。后端在进程启动时确定。请先核对[账号、费用和切换步骤](desktop/README.md#选择模型服务)。

### Codex CLI

默认后端使用 ChatGPT 登录。以下检查只读取 Codex 内置模型目录，确认能生成受限参数，不读取微信或调用云端模型。

```sh
WX_HARNESS=codex PYTHONPATH=agent-harness /usr/bin/python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from cli_anything.wechat.core import codex
from cli_anything.wechat.core.harness import executable

with TemporaryDirectory() as path:
    env = dict(HOME=path, PATH="/usr/bin", LANG="C.UTF-8")
    codex.prepare(executable(codex), Path(path), env, "test", {}, (), web=False)
    print(codex.MODEL, "本地模型目录检查通过")
PY
```

目录字段、登录权限、模型名或 CLI 参数不匹配时，模型任务会失败或跳过。目录检查不能证明账号有调用权限。可用 `./wechat-bot stdin` 和一条虚构问题单独核实。确认提交后会使用模型额度。

### Claude Code

在断网容器中运行了 Claude Code 2.1.346，使用回环地址上的模拟 Anthropic API 验证回复、选区总结、意图判断、每日摘要、双图问答和网页检索的请求及响应。没有使用真实密钥、云端搜索结果或真实微信群。`sonnet` 是模型别名，具体版本由服务决定。

常规请求使用 [`--bare` 非交互模式](https://code.claude.com/docs/en/headless)和空工具列表。该版本在 `--bare` 下无法使用 `WebSearch`。独立检索请求因此省略 `--bare`，只允许 `WebSearch`，不传群历史或照片。程序检查[启动参数](https://code.claude.com/docs/en/cli-reference)对应的工具列表、权限和结束事件。升级客户端后请重新验证。

### 接入其他 Agent Harness

[draft.py](agent-harness/cli_anything/wechat/core/draft.py) 组装提示词和上下文。[harness.py](agent-harness/cli_anything/wechat/core/harness.py) 统一管理进程、取消、超时、文本校验和检索来源核对。适配器只处理客户端协议。参考 [Claude Code 适配器](agent-harness/cli_anything/wechat/core/claude.py) 实现三个函数。

| 接口 | 职责 |
| --- | --- |
| `credentials()` | 检查凭据，返回仅供模型子进程使用的环境变量。 |
| `prepare(binary, root, env, instruction, payload, photos, *, web)` | 设置工具权限，返回参数列表和标准输入字节。用户消息和密钥不得进入命令行。 |
| `parse(raw, *, web)` | 检查完成事件和工具使用，返回文本与本轮检索工具给出的网址集合。协议异常时拒绝输出。 |

在 `harness.py` 的 `ADAPTERS` 和 [wx-desk](desktop/wx-desk) 中显式注册名称，同步更新[打包清单](desktop/build-cli.sh)。不要把选择值当作可执行命令。补齐[协议测试](agent-harness/cli_anything/wechat/tests/test_harness.py)、打包和服务切换测试，再用隔离环境验证客户端。

## 其他版本自行适配

版本不一致时，先不要开启自动回复。请用自己的编程代理在本地 [Agent Harness](agent-harness/WECHAT.md) 里适配。将下面这段指令交给能访问源码的代理。

```text
请在 WeChat Bot 源码根目录按 COMPATIBILITY.md 和 agent-harness/WECHAT.md 适配我的版本。
先列出本机系统、架构、微信、桌面、无障碍接口和所选模型客户端版本，和实机表逐项比对。
先用合成数据和隔离窗口写出失败用例。不要读取账号、私聊、群记录、凭据或现有绑定。
以下路径相对 agent-harness/cli_anything/wechat/。
窗口和控件看 utils/wechat_backend.py 与 utils/watch.py，群绑定和接续看 utils/ask.py。
图片和点击坐标看 utils/photo.py 与 utils/private_x11.py。
模型选择看 core/harness.py，工具权限看 core/codex.py 或 core/claude.py。
只修改出现差异的适配层。保留唯一窗口、完整群标题、空输入框和写入前复核。
失焦或切群时停发，回显不明时不重试。不要用固定屏幕坐标或放宽校验来通过测试。
不要给模型终端或文件权限，不启动真实监听，不点击发送，不调用真实模型，不修改现有服务。
依照 CONTRIBUTING.md 运行离线测试、打包和安装检查，以及适用的隔离图形测试。
列出实际版本、改动、失败项、测试证据和仍需本人验证的部分。不能可靠识别时保持停发。
```

本人确认要在备用号做只读校准后，再运行 `./wechat-bot --json watch --diagnose --terminal`。它探测当前桌面会话。微信运行在本项目的私有桌面时，先暂停监听，再用 `wx-desk diagnose`。确认标题、列表、编辑框和发送按钮是否唯一，模拟错群、撤回、切换和无回显。任何一步无法核实时，留在手动起草模式。
