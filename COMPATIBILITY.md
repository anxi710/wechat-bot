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
codex --version
```

没有 RPM 的系统请用本机包管理器确认微信版本。`version` 为空表示未识别。Ubuntu 的 CI 任务只覆盖离线测试。没有验证其他发行版、其他微信版本、ARM、Windows、macOS、Wine 或宿主机原生 Wayland 窗口的自动发送。

## 模型与工具限制

程序依次查找 `~/.local/bin/codex`、`/usr/local/bin/codex`、`/usr/bin/codex`。问答需要本机 ChatGPT 登录和相应模型权限。以下检查只读取 Codex 内置模型目录，确认能生成受限参数，不读取微信或调用云端模型。

```sh
PYTHONPATH=agent-harness /usr/bin/python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from cli_anything.wechat.core.draft import MODEL, command, executable
with TemporaryDirectory() as path:
    command(executable(), Path(path), dict(HOME=path, PATH="/usr/bin", LANG="C.UTF-8"), "ask")
    print(MODEL, "本地模型目录检查通过")
PY
```

目录字段、登录权限、模型名或 CLI 参数不匹配时，模型任务会失败或跳过。目录检查不能证明账号有调用权限。可用 `./wechat-bot stdin` 和一条虚构问题单独核实。确认提交后会使用模型额度。

## 其他版本自行适配

版本不一致时，先不要开启自动回复。请用自己的编程代理在本地 [Agent Harness](agent-harness/WECHAT.md) 里适配。将下面这段指令交给能访问源码的代理。

```text
请在 WeChat Bot 源码根目录按 COMPATIBILITY.md 和 agent-harness/WECHAT.md 适配我的版本。
先列出本机系统、架构、微信、桌面、无障碍接口和 Codex CLI 版本，和实机表逐项比对。
先用合成数据和隔离窗口写出失败用例。不要读取账号、私聊、群记录、凭据或现有绑定。
以下路径相对 agent-harness/cli_anything/wechat/。
窗口和控件看 utils/wechat_backend.py 与 utils/watch.py，群绑定和接续看 utils/ask.py。
图片和点击坐标看 utils/photo.py 与 utils/private_x11.py，模型目录与工具权限看 core/draft.py。
只修改出现差异的适配层。保留唯一窗口、完整群标题、空输入框和写入前复核。
失焦或切群时停发，回显不明时不重试。不要用固定屏幕坐标或放宽校验来通过测试。
不要给模型终端或文件权限，不启动真实监听，不点击发送，不调用真实模型，不修改现有服务。
依照 CONTRIBUTING.md 运行离线测试、打包和安装检查，以及适用的隔离图形测试。
列出实际版本、改动、失败项、测试证据和仍需本人验证的部分。不能可靠识别时保持停发。
```

本人确认要在备用号做只读校准后，再运行 `./wechat-bot --json watch --diagnose --terminal`。它探测当前桌面会话。微信运行在本项目的私有桌面时，先暂停监听，再用 `wx-desk diagnose`。确认标题、列表、编辑框和发送按钮是否唯一，模拟错群、撤回、切换和无回显。任何一步无法核实时，留在手动起草模式。
