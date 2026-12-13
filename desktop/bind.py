"""Confirm the open group without passing its title in arguments or saving it."""
import fcntl
import getpass
import json
import os
from pathlib import Path
import re
import subprocess
import sys

config = Path.home() / ".config/hermes-wechat"
runtime = Path(os.environ["XDG_RUNTIME_DIR"]) / "hermes-wechat-service"
stage = runtime / "stage"
sys.path.insert(0, str(stage / "wechat-hermes-cli/agent-harness"))

from cli_anything.wechat.core.draft import LOCAL_RISK
from cli_anything.wechat.core.harness import PROVIDER
from cli_anything.wechat.core.group_log import group_tag
from cli_anything.wechat.core.memory import atomic_write
from cli_anything.wechat.core.request import packet
from cli_anything.wechat.utils.ask import fingerprint, sidebar_name
from cli_anything.wechat.utils.wechat_backend import GROUP_TITLE


def bind(container):
    if not sys.stdin.isatty() or not sys.stderr.isatty() or not re.fullmatch("[a-f0-9]{64}", container):
        sys.exit("请在私有终端运行 wx-desk bind。")
    if (config / "ask.anchor").exists():
        sys.exit("已有绑定，未覆盖。")
    title = getpass.getpass("输入当前群的完整标题，含人数和空格，输入不回显。")
    if not GROUP_TITLE.fullmatch(title) or not sidebar_name(title):
        sys.exit("请输入含人数的完整群标题。")
    print(LOCAL_RISK)
    print("请确认当前备用号和测试群。无法区分同名同人数的群，也无法验证发信人。"
          f"绑定不发消息。执行 wx-desk ask 后会记录、自动回复并将相关内容交给 {PROVIDER}，公开搜索词可发给 Exa。")
    if input("确认成员知情并绑定此群，输入 BIND，回车取消。") != "BIND":
        return
    result = subprocess.run(["podman", "exec", "-i", container, "/bin/sh", "/session/cli.sh", "bind"],
                            input=(title+"\n").encode(), capture_output=True, timeout=15, check=True)
    data = json.loads(result.stdout)
    if (not isinstance(data, dict) or set(data) != {"pid", "binding", "sidebar"}
            or type(data["pid"]) is not int or data["pid"] <= 0
            or data["binding"] != fingerprint(None, title, data)
            or data["sidebar"] != fingerprint(None, sidebar_name(title), data)
            or (runtime/"id").read_text().strip() != container or not (config/"paused").is_file()):
        sys.exit("校验结果不符，未绑定。")
    sidebar = config / "ask.sidebar"
    if sidebar.exists() and sidebar.read_text() != data["sidebar"]:
        sys.exit("上次绑定中断，群校验值不符，未覆盖。")
    pin = packet(dict(container=container, pid=data["pid"], tag=group_tag(container, data["binding"])))
    for root in (stage, runtime, config):
        atomic_write(root / "ask.sidebar", data["sidebar"].encode())
        atomic_write(root / "ask.anchor", pin)
    print("绑定完成，仍在暂停。用 wx-desk ask 开始监听和自动回复。")


try:
    with (config/"paused").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        bind(sys.argv[1])
except (OSError, EOFError, ValueError, subprocess.SubprocessError):
    sys.exit("无法完成绑定。请核对私有桌面、当前测试群、空输入框和上次发送状态。")
