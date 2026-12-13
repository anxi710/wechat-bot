"""Exercise the real Wayland clipboard only inside the private test compositor."""
import json
import os
from pathlib import Path
import subprocess

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QCheckBox, QPlainTextEdit, QPushButton

from cli_anything.wechat.utils import dialog, wechat_backend as backend

assert os.environ.get("WX_ISOLATED_FIXTURE") == "1"
assert os.environ.get("WX_HARNESS", "codex") == "codex"
assert os.environ["WAYLAND_DISPLAY"] == "wx-fixture"
assert os.environ["XDG_RUNTIME_DIR"] == os.environ["HOME"]
assert Path(os.environ["HOME"], "wx-fixture").is_socket()
source = "  群里提问\n<b>集合地点？</b>\n$(exit 1)  "
draft = "还没定地点。\n请等通知。"
app = QApplication(["fixture"])
backend.copy(source)
assert backend.clipboard() == source
stages = []
manual = True


def click():
    box = app.activeModalWidget()
    if not box:
        return
    buttons = box.findChildren(QPushButton)
    fields = [v.toPlainText() for v in box.findChildren(QPlainTextEdit)]
    if box.windowTitle().endswith("预览"):
        assert fields == [source] and not buttons[0].isEnabled()
        if not stages:
            stages.append("cancel")
            box.reject()
        else:
            stages.append("approve")
            box.findChild(QCheckBox).click()
            buttons[0].click()
    elif manual and box.windowTitle() == "等待 MCP 客户端" and stages[-1] == "approve":
        stages.append("take")
        buttons[0].click()
        key = backend.clipboard()
        assert fields == [key]
        for i, (method, params) in enumerate([
                ("initialize", {"protocolVersion": "2025-11-25"}),
                ("notifications/initialized", {}),
                ("tools/call", {"name": "take", "arguments": {"code": key}}),
                ("tools/call", {"name": "submit_draft", "arguments": {"draft": draft}})]):
            msg = dict(jsonrpc="2.0", method=method, params=params)
            if i != 1:
                msg["id"] = i
            client.stdin.write(json.dumps(msg).encode() + b"\n")
        client.stdin.close()
    elif box.windowTitle() == "草稿审核":
        stages.append("review")
        assert fields == [source, draft]
        assert backend.clipboard() != draft
        buttons[0 if manual else 1].click()


timer = QTimer()
timer.timeout.connect(click)
timer.start(50)
assert dialog.run() == "已取消"
assert backend.clipboard() == source
cli = Path(__file__).resolve().parents[4] / "wx-hermes"
with subprocess.Popen([cli, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as client:
    assert dialog.run(manual=True) == "已复制"
    assert client.wait(3) == 0
    replies = [json.loads(line)["result"] for line in client.stdout]
    payload = json.loads(replies[1]["content"][0]["text"])
    assert payload["untrusted_text"] == source and payload["action"] == "reply"
    assert not replies[2]["isError"]
assert stages == ["cancel", "approve", "take", "review"]
assert backend.clipboard() == draft
manual = False
binary = Path.home() / ".local/bin/codex"
binary.parent.mkdir(parents=True, exist_ok=True)
binary.symlink_to(Path(__file__).resolve().with_name("fixture_codex.py"))
assert os.access(binary, os.X_OK)
(Path.home() / "wx-hermes.recent").unlink()
backend.copy(source)
assert dialog.run() == "未复制"
assert stages[-2:] == ["approve", "review"]
assert backend.clipboard() == source
print("Private Wayland clipboard, Qt review, MCP and direct approval OK", flush=True)
