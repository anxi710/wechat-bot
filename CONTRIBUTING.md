# 参与 WeChat Bot 开发

## 在本地复测

建议使用 Linux 系统 Python 3.12 或更高版本。启动脚本固定调用 `/usr/bin/python3`，请为系统 Python 安装依赖。Ubuntu 24.04 上的 CI 使用 `python3-click`、`python3-pyqt6`、`tzdata` 和 `desktop-file-utils`。

在仓库根目录运行与 CI 相同的命令。测试使用合成消息，模拟模型和系统服务，无需登录微信或 Codex，也无需启动 Podman。构建步骤会更新 `desktop/wechat-hermes-cli-watch.tar.gz`。

```sh
env -i PATH=/usr/bin LANG=C.UTF-8 HOME=/nonexistent PYTHONPATH="$PWD/agent-harness" sh -eu -c '
  test -x agent-harness/cli_anything/wechat/tests/fixture_codex.py
  /usr/bin/python3 -B -m unittest discover -s agent-harness/cli_anything/wechat/tests -v
  ./desktop/build-cli.sh
  ./desktop/test-package
  ./desktop/test-service
  ./desktop/test-install
'
```

改动窗口定位、消息监听或剪贴板时，在 Fedora 45 上运行 `./test`。它先跑单元测试，再用独立的 D-Bus 会话和临时用户目录跑六组桌面测试。CI 跳过这六组。

- 无障碍和窗口测试需要 PyGObject、dbus-python、AT-SPI 2.0、`dbus-run-session`、`xvfb-run`、`xauth`、`xdotool`、`xrandr` 和 libXtst。
- 模拟私有桌面还需要 `g++`、`pkg-config` 以及 Qt6Widgets 和 X11 开发包。剪贴板测试需要 `kwin_wayland`、Qt Wayland 和 `wl-clipboard`。

## 提交改动

请把微信账号卷、群记录和调试副本放在仓库外。`.gitignore` 只帮助排除未跟踪的文件，无法清除已有提交或拦住 `git add -f`。推送前运行 `git ls-files -ci --exclude-per-directory=.gitignore`。如果有输出，先停止推送并核对相关文件和历史。

1. 用合成数据复现问题，给行为变化补上离线测试。涉及发送时，验证切换群聊会停止操作，发送结果不明时不会重试。
2. 只暂存相关源码和文档。用 `git status --short`、`git diff --cached --check` 和 `git diff --cached` 检查待提交内容。不要提交生成的压缩包、群绑定文件、聊天记录、图片、登录缓存或密钥。
3. 在拉取请求中写明复现步骤、改动和实际运行的测试。若改动影响消息发送、对外传输或本地保存，说明具体变化。公开问题和测试输出中也只用合成示例。
