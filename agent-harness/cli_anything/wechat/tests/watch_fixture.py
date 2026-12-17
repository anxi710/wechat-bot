"""Private Xvfb desktop. Drive the unchanged launcher via real Qt controls."""
import ctypes
import json
import os
from pathlib import Path
import re
import select
import shutil
import socket
import subprocess
import sys
import time

from cli_anything.wechat.core.ask import HELP_TEXT
from cli_anything.wechat.utils import wechat_backend as ui

home = Path.home()
assert os.environ["WX_ISOLATED_FIXTURE"] == "1" and str(home) == os.environ["XDG_RUNTIME_DIR"]
assert os.environ.get("WX_HARNESS", "codex") == "codex"
assert not os.environ.get("WAYLAND_DISPLAY")
cli = Path(__file__).resolve().parents[4] / "wx-hermes"
exe = home / "fake-wechat"
private = os.environ.get("WX_PRIVATE_FIXTURE")
TITLE = "演练群 (3)"
NAME = "小助手"
TEXT = "@小助手\u2005周六十点开会，几点开始？"
DRAFT = "周六十点开始。"


def desktop():
    from PyQt6.QtCore import QSocketNotifier, Qt, QTimer
    from PyQt6.QtWidgets import (QApplication, QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                                 QSplitter, QStackedWidget,
                                 QMainWindow, QPushButton, QVBoxLayout, QWidget)
    app = QApplication(["fixture"])
    if private:
        native = ctypes.CDLL(str(home / "button.so"))
        native.install_button()
    frame = QMainWindow()
    center = QWidget()
    def nest(widget, layers):
        for kind in reversed(layers):
            container = kind()
            if kind == QWidget:
                QVBoxLayout(container).addWidget(widget)
            else:
                container.addWidget(widget)
            widget = container
        return widget

    # Reproduce the observed main window. The label and message list diverge at depth 12.
    filler, stack, split = QWidget, QStackedWidget, QSplitter
    sidebar = QListWidget()
    sidebar.setAccessibleName("会话")
    sidebar.addItem("演练群\n上一次回复" if private == "ask" else TITLE)
    root = split()
    root.addWidget(sidebar)
    root.addWidget(nest(center, [split, stack, filler, split, stack]))
    frame.setCentralWidget(nest(root, [filler, stack, filler, filler, filler]))
    layout = QVBoxLayout(center)
    extra_button = QPushButton("Send")
    extra_button.hide()
    layout.addWidget(extra_button)
    header = QLabel(TITLE)
    def choose(item):
        assert item == sidebar.item(0)
        header.setText(TITLE)
        center.show()
        print("opened", flush=True)
    sidebar.itemClicked.connect(choose)
    layout.addWidget(nest(header, [filler] * 8))
    messages = QListWidget()
    messages.setAccessibleName("消息")
    layout.addWidget(nest(messages, [split, filler, filler]))
    edit = QLineEdit()
    edit.setAccessibleName("输入文字")
    send = QPushButton("Send")
    if private:
        label = QLabel("Send", send)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        QVBoxLayout(send).addWidget(label)
        frame.resize(580, 540)
        frame.move(80, 40)
    send.setEnabled(False)
    edit.textChanged.connect(lambda text: send.setEnabled(bool(text) and not send.property("disabled")))
    for widget in (edit, send):
        layout.addWidget(widget)
    frame.setWindowTitle(TITLE)
    popup = QDialog(frame)
    other = QMainWindow()
    other.setWindowTitle("其他群")
    other.setCentralWidget(QListWidget())
    other.centralWidget().setAccessibleName("消息")
    other.show()
    role = Qt.ItemDataRole.AccessibleDescriptionRole
    state = {"group": "A", "account": "me"}
    def append(text, **extra):
        item = QListWidgetItem(text)
        if messages.accessibleDescription():
            record = dict(state, seq=messages.count()+1, sender="peer", targets=["me"], kind="text")
            item.setData(role, json.dumps(record | extra))
        messages.addItem(item)
        messages.scrollToBottom()

    def reset(structured):
        if private:
            native.overlay(-1)
        extra_button.hide()
        popup.hide()
        messages.clear()
        send.setProperty("mute", False)
        send.setProperty("disabled", False)
        frame.setAccessibleDescription(json.dumps(state) if structured else "")
        messages.setAccessibleDescription(frame.accessibleDescription())
        append("10:00", kind="time", targets=[])
        append("@小助手 之前的问题？")
        edit.clear()
        other.setWindowTitle("其他群")
        frame.setWindowTitle(TITLE)
        frame.show()
        frame.activateWindow()
        edit.setFocus()

    def sent():
        assert frame.isActiveWindow() == (bool(private) or frame.windowTitle() == TITLE) and header.text() == TITLE
        if private == "ask":
            last = messages.item(messages.count()-1).text()
            if last == "@hermes /help":
                assert edit.text() == HELP_TEXT and "@hermes /ask" in HELP_TEXT and "@hermes /help" in HELP_TEXT
            elif last == "@hermes /ask 6*7":
                assert edit.text() == "42。"
            elif re.fullmatch(r"@hermes[ \u2005]/status", last):
                (home / "status-rendered").write_text(edit.text())
            else:
                assert edit.text().startswith("「HERMES · ") or edit.text() in (DRAFT, "请写下问题。", "42。", "我记住了。")
        else:
            assert edit.text() == (DRAFT if frame.windowTitle() == TITLE else "Hermes 测试成功，已收到指令。")
        if private:
            assert send.isDown() is False and send.property("pressed")
        print("clicked", flush=True)
        if not send.property("mute"):
            append(edit.text(), sender="me", targets=[])
        edit.clear()
    send.pressed.connect(lambda: send.setProperty("pressed", True))
    send.clicked.connect(sent)

    def alter_draft(text):
        if text and send.property("change") == "tamper":
            send.setProperty("change", "")
            edit.setText("已被替换")
    edit.textChanged.connect(alter_draft)
    def change():
        # QSocketNotifier cannot see commands prefetched by TextIOWrapper.
        command = sys.stdin.buffer.raw.readline().decode().strip()
        if command == "embedded":
            reset(False)
            header.setText(TITLE)
            frame.setWindowTitle("WeChat")
            messages.setAccessibleName("Messages")
            for text in ("上午好", "地点？", "已确认", "测试甲", "测试乙"):
                append(text)
            if private == "ask":
                append("@hermes /ask 1234abcd")
                append("Hermes 测试成功，已收到指令。")
                append("@hermes /ask 旧问题")
        elif command == "mute-ask":
            send.setProperty("mute", True)
            append("@hermes /ask 6*7")
        elif command == "blank":
            center.hide()
            sidebar.clearSelection()
            sidebar.setCurrentRow(-1)
        elif command == "ask-pair":
            messages.takeItem(0)
            append("@hermes\u2005/ask 周六十点开会，几点开始？")
            append("/ask 6*7")
            QTimer.singleShot(160, lambda: messages.insertItem(messages.count()-1, "22:07"))
        elif command == "redraw":
            messages.clear()
            for text in ("旧消息甲", "旧消息乙", "@hermes /ask 6*7"):
                append(text)
        elif command.startswith("fixed "):
            _, mode, code = command.split()
            send.setProperty("disabled", mode == "disabled")
            send.setProperty("change", mode)
            send.setProperty("mute", mode == "silent")
            if mode == "ambiguous":
                extra_button.show()
            if mode in ("overlay", "foreign"):
                native.overlay(int(mode == "foreign"))
            prefix = "@hermes /ask " if mode == "disabled" else "@hermes\u2005/ask "
            if mode in ("rebuild", "changed"):
                rows = [messages.item(i).text() for i in range(messages.count())]
                messages.clear()
                if mode == "changed":
                    rows[0] = "其他群消息"
                for text in rows:
                    append(text)
            if mode in ("slide", "weak"):
                for _ in range(1 if mode == "slide" else 6):
                    messages.takeItem(0)
                append("21:37")
            if mode == "batch":
                append("其他消息")
            if mode == "busy":
                edit.setText("未发草稿")
            if mode == "popup":
                popup.show()
            if mode == "switch":
                header.setText("另一群")
            append(prefix + code)
            if mode == "late":
                def late():
                    messages.takeItem(0)
                    messages.insertItem(messages.count()-1, "22:07")
                QTimer.singleShot(180, late)
            if mode == "duplicate":
                append(prefix + code)
            if mode == "quote":
                messages.item(messages.count()-1).setData(role, "引用")
        elif command.startswith("reject "):
            append(json.loads(command[7:]))
        elif command == "shrink":
            messages.takeItem(0)
        elif command == "draft":
            assert edit.text() == "Hermes 测试成功，已收到指令。"
            print("draft", flush=True)
        elif command == "wrong-header":
            header.setText("其他群")
        elif command in ("structured", "plain"):
            reset(command == "structured")
        elif command == "active":
            subprocess.run(["xdotool", "windowfocus", str(int(frame.winId()))], check=True)
            edit.setFocus()
        elif command == "mention":
            append(TEXT)
        elif command == "history":
            messages.insertItem(0, TEXT)
        elif command == "focus":
            subprocess.run(["xdotool", "windowfocus", str(int(other.winId()))], check=True)
        elif command == "mute":
            send.setProperty("mute", True)
            append(TEXT)
        elif command == "marker":
            frame.setAccessibleDescription('{"account":"me","group":"B"}')
        elif command == "normal":
            append("今天有空吗？", targets=[])
        elif command == "title":
            frame.setWindowTitle("不同群")
        elif command == "duplicate":
            other.setWindowTitle(TITLE)
        elif command == "busy":
            edit.setText("未发草稿")
        elif command == "race":
            append(TEXT)
            append("@小助手 另一条问题？")
        elif command == "replay":
            append(TEXT, seq=2)
        elif command == "self":
            append(TEXT, sender="me")
        elif command == "quote":
            append(TEXT, kind="quote")
        elif command == "all":
            append(TEXT, targets=["all"])
        elif command == "typed":
            append(TEXT, targets=[])
        else:
            raise AssertionError(command)
    notifier = QSocketNotifier(0, QSocketNotifier.Type.Read)
    notifier.activated.connect(change)
    reset(True)
    if private:
        other.hide()
        native.decorate(int(frame.winId()))
    print("ready", flush=True)
    sys.exit(app.exec())


if len(sys.argv) > 1:
    desktop()


def tell(command):
    child.stdin.write((command + "\n").encode())
    child.stdin.flush()


def read(proc):
    assert select.select([proc.stdout], [], [], 5)[0], "timeout"
    line = proc.stdout.readline().decode().strip()
    assert line and not any(value in line for value in (TITLE, NAME, "周六", "之前的问题", "未发草稿")), line
    return line


def exercise():
    assert read(child) == "ready"
    time.sleep(.5)
    A = ui.accessibility()
    import signal
    from gi.repository import GLib
    def find(title):
        deadline = time.monotonic()+4
        while time.monotonic() < deadline:
            time.sleep(.04)
            context = GLib.MainContext.default()
            while context.pending():
                context.iteration(False)
            for target in ui.children(A.get_desktop(0)):
                if target.get_process_id() != proc.pid:
                    continue
                target.clear_cache()
                for window in ui.children(target):
                    if title in window.get_name() and ui.has(window, A.StateType.SHOWING):
                        return ui.children(window)
        raise AssertionError((title, proc.poll()))

    def press(nodes, name):
        widget = ui.single([node for node in nodes if node.get_name().startswith(name)])
        assert widget.do_action(0)
        time.sleep(.07)

    def output():
        return json.loads(read(proc))

    def start(*flags, structured=False):
        nonlocal proc
        tell("structured" if structured else "plain")
        proc = subprocess.Popen([cli,"--json","watch","--simulate",*flags], stdout=subprocess.PIPE, bufsize=0)
        nodes = find("前台单群")
        edits = [node for node in nodes if node.is_editable_text()]
        assert len(edits) == 2
        assert edits[0].set_text_contents(TITLE)
        assert edits[1].set_text_contents(NAME)
        press(nodes, "我同意" if "--auto" in flags else "我已")
        press(nodes, "开始监听")
        find("单群监听")
        time.sleep(.15)
        tell("active")
        result = output()
        assert result["baseline"] == 2 and result["auto_send"] == ("--auto" in flags)

    def terminal(flag, early=False, opt_in=True):
        nonlocal proc
        import fcntl
        import pty
        import termios
        master, slave = pty.openpty()
        tell("embedded")
        def attach():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
        environment = dict(os.environ, QT_QPA_PLATFORM="no-display-test")
        extra = ["--private-x11"] if private and opt_in else []
        if not private:
            environment.pop("DISPLAY")
        assert "WAYLAND_DISPLAY" not in environment
        proc = subprocess.Popen([cli, "--json", "watch", "--simulate", flag, "--terminal", *extra],
                                stdin=slave, stderr=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                                preexec_fn=attach, env=environment)
        try:
            nickname = NAME if flag == "--diagnose" else "hermes"
            for label, value in (("完整群标题", TITLE), ("我的群昵称", nickname), ("YES", "YES")):
                buf = b""
                while label.encode() not in buf:
                    assert select.select([master], [], [], 4)[0]
                    buf += os.read(master, 4096)
                assert TITLE.encode() not in buf and NAME.encode() not in buf
                if value != "YES":
                    for _ in range(100):
                        if not termios.tcgetattr(slave)[3] & termios.ECHO:
                            break
                        time.sleep(.01)
                    assert not termios.tcgetattr(slave)[3] & termios.ECHO
                os.write(master, (value+"\n").encode())
            code = None
            if flag == "--test-reply":
                buf = b""
                while b"ARM" not in buf:
                    assert select.select([master], [], [], 4)[0]
                    buf += os.read(master, 4096)
                code = re.search(r"@hermes /ask ([a-f0-9]{8})".encode(), buf)[1].decode()
                if early:
                    tell("reject "+json.dumps("@hermes /ask "+code))
                time.sleep(.15)
                assert not select.select([proc.stdout], [], [], 0)[0]
                os.write(master, b"ARM\n")
            if private:
                tell("active")
            else:
                subprocess.run(["xdotool", "windowfocus", foreign_id], check=True)
            ready = output()
            if not private:
                assert subprocess.check_output(["xdotool", "getwindowfocus"]).strip() == foreign_id
            if early:
                assert "就绪前" in ready.get("error", "") and proc.wait(3) != 0
                return
            assert ready.get("layout") == "嵌入", ready
            if code:
                assert code not in json.dumps(ready) and ready["baseline"] == 7
            assert not select.select([proc.stderr], [], [], .05)[0]
            return code
        finally:
            terminals.extend([master, slave])

    proc = None
    terminals = []
    if private == "ask":
        from cli_anything.wechat.core.group_log import GroupLog
        from cli_anything.wechat.utils.ask import fingerprint
        journal = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        journal.bind(str(home / "journal"))
        journal.settimeout(2)

        def diagnostic(expected):
            packet = journal.recv(1024).decode()
            assert re.fullmatch(r"SYSLOG_IDENTIFIER=wechat-ask-skip\nPRIORITY=6\nMESSAGE=request=[a-f0-9]{32} "
                                + re.escape(expected) + "\n", packet), packet

        def launch(blank=False, seconds=300):
            nonlocal proc
            tell("embedded")
            tell("active")
            if blank:
                time.sleep(.15)
                tell("blank")
            proc = subprocess.Popen([sys.executable, "-B", "-c", """
import subprocess, sys
from cli_anything.wechat.core import ask
from cli_anything.wechat.core.request import Refused
ask.JOURNAL_SOCKET = sys.argv[2]
with subprocess.Popen([sys.executable, "-B", "-c",
    "import cli_anything.wechat.core.chat as c; c.CHAT_SECONDS=" + sys.argv[1] +
    "; import cli_anything.wechat.core.recovery as r; r.RETRY_DELAYS=(3, 5, 10)" +
    "; from cli_anything.wechat.utils.photo import Pages; Pages.older=lambda self: False" +
    "; from cli_anything.wechat.utils.ask import guest; raise SystemExit(guest(True))"],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE) as watcher:
    try:
        ask.bridge(watcher, lambda *s: print(*s[:3], flush=True), "fixture")
    except Refused as exc:
        print(str(exc), flush=True)
""", str(seconds), str(home / "journal")], stdout=subprocess.PIPE, bufsize=0,
                env=dict(os.environ, WX_PERSIST="0" if blank else "1"))
            state = read(proc)
            assert state == "待唤醒 0 0", state
            if blank:
                assert read(child) == "opened"

        def wake(sent=0, skipped=0):
            tell("reject " + json.dumps("@hermes\u2005/chat"))
            assert read(proc) == f"正在核对原群 {sent} {skipped}"
            assert read(child) == "clicked"
            assert read(proc) == f"就绪 {sent+1} {skipped}"

        marker = home / "fixed-reply.attempted"
        marker.touch()
        try:
            log = GroupLog("fixture", fingerprint(None, TITLE, {"pid": child.pid}))
            log.sync(["旧消息甲", "旧消息乙"])
            launch()
            assert log.gap.exists()
            live = ["后来甲", "后来乙"]
            for text in live:
                tell("reject " + json.dumps(text))
            for _ in range(40):
                if [r["text"] for r in log.tail(2)] == live:
                    break
                time.sleep(.05)
            else:
                raise AssertionError("waiting for live rows")
            tell("redraw")
            for text in live:
                tell("reject " + json.dumps(text))
            assert read(proc) == "已重新核对原群，等待新指令 0 0"
            assert read(proc) == "待唤醒 0 0"
            assert not log.gap.exists() and not (home / "invoked").exists()
            assert [r["text"] for r in log.tail(10)] == ["旧消息甲", "旧消息乙", "@hermes /ask 6*7"] + live
            assert not select.select([child.stdout], [], [], .1)[0]
            print("Private history: delayed sync, live rows and no replay OK", flush=True)
            for text in ("你好", "/ask 6*7", "/chat", "> @hermes /chat", "接着说",
                         "刚刚的 /ask", "/askx", "> /ask 6*7", "@hermes /问 测试",
                         "@hermes /askx", "@hermes /ask\n引用", "> @hermes /ask"):
                tell("reject " + json.dumps(text))
            tell("fixed quote 87654321")
            time.sleep(.8)
            assert not (home / "invoked").exists()
            tell("redraw")
            assert read(proc) == "已重新核对原群，等待新指令 0 0"
            wake()
            tell("reject " + json.dumps("@hermes /chat"))
            assert not (home / "invoked").exists()
            tell("ask-pair")
            assert read(proc) == "模型回答中 1 0"
            tell("shrink")
            time.sleep(.1)
            tell("normal")
            for n in (1, 2):
                if n == 2:
                    assert read(proc) == "模型回答中 2 0"
                assert read(proc) == f"正在核对原群 {n} 0"
                assert read(child) == "clicked"
                assert read(proc) == f"就绪 {n+1} 0"
            assert marker.exists() and not (home / "ask.pending").exists()
            tell("reject " + json.dumps("@hermes /ask fail"))
            assert read(proc) == "模型回答中 3 0"
            assert read(proc) == "就绪 3 1"
            diagnostic("phase=model reason=model_failed exit_code=1")
            tell("reject " + json.dumps("@hermes /ask"))
            assert read(proc) == "模型回答中 3 1"
            state = read(proc)
            assert state == "正在核对原群 3 1", state
            assert read(child) == "clicked"
            assert read(proc) == "就绪 4 1"
            tell("reject " + json.dumps("/ask timeout"))
            assert read(proc) == "模型回答中 4 1"
            tell("reject " + json.dumps("/ask 6*7"))
            tell("reject " + json.dumps("/stop"))
            assert read(proc) == "待唤醒 4 2"
            assert read(proc) == "待唤醒 4 3"
            diagnostic("phase=queue reason=cancelled")
            diagnostic("phase=queue reason=cancelled")
            assert read(proc) == "正在核对原群 4 3"
            assert read(child) == "clicked"
            assert read(proc) == "待唤醒 5 3"
            tell("reject " + json.dumps("/stop"))
            tell("reject " + json.dumps("/ask 6*7"))
            assert not select.select([child.stdout, proc.stdout], [], [], 1.2)[0]
            tell("reject " + json.dumps("@hermes /status"))
            assert read(proc) == "正在核对原群 5 3"
            assert read(child) == "clicked"
            assert read(proc) == "待唤醒 6 3"
            assert "模型 codex · 正在测试" in (home / "status-rendered").read_text()
            wake(6, 3)
            tell("reject " + json.dumps("/ask timeout"))
            assert read(proc) == "模型回答中 7 3"
            tell("reject " + json.dumps("@hermes\u2005/status"))
            assert read(proc) == "正在核对原群 7 3"
            assert read(child) == "clicked"
            assert read(proc) == "模型回答中 8 3"
            assert "模型 codex · 连通" in (home / "status-rendered").read_text()
            assert (home / "probe-calls").read_text() == "1"
            tell("reject " + json.dumps("/stop"))
            assert read(proc) == "待唤醒 8 4"
            diagnostic("phase=queue reason=cancelled")
            assert read(proc) == "正在核对原群 8 4"
            assert read(child) == "clicked"
            assert read(proc) == "待唤醒 9 4"
            wake(9, 4)
            tell("reject " + json.dumps("/ask timeout"))
            assert read(proc) == "模型回答中 10 4"
            tell("reject " + json.dumps("我说的是六乘七"))
            assert read(proc) == "模型回答中 10 4"
            assert read(proc) == "正在核对原群 10 4"
            assert read(child) == "clicked"
            assert read(proc) == "就绪 11 4"
            for text in ("帮我算个乘法", "六份每份七个", "老王明天记得带水"):
                tell("reject " + json.dumps(text))
            assert read(proc) == "判断是否需要接话 11 4"
            assert read(proc) == "就绪 11 4"
            assert read(proc) == "模型回答中 11 4"
            assert read(proc) == "正在核对原群 11 4"
            assert read(child) == "clicked"
            assert read(proc) == "就绪 12 4"
            tell("reject " + json.dumps("@hermes /ask 周六十点开会，几点开始？"))
            assert read(proc) == "模型回答中 12 4"
            tell("wrong-header")
            assert "停止" in read(proc)
            diagnostic("phase=pre_send reason=source_unverified")
            assert proc.wait(3) == 0
            assert not select.select([child.stdout], [], [], .3)[0]
            launch(blank=True, seconds=4)
            tell("reject " + json.dumps("@hermes /ask 6*7"))
            assert read(proc) == "模型回答中 0 0"
            assert read(proc) == "正在核对原群 0 0"
            assert read(child) == "clicked"
            assert read(proc) == "待唤醒 1 0"
            for text in ("/help", "/ask 6*7", "这个结果再翻个倍"):
                tell("reject " + json.dumps(text))
            assert not select.select([child.stdout, proc.stdout], [], [], 4.5)[0]
            tell("reject " + json.dumps("@hermes /help"))
            assert read(proc) == "正在核对原群 1 0"
            assert read(child) == "clicked"
            assert read(proc) == "待唤醒 2 0"
            wake(2)
            tell("normal")
            assert read(proc) == "判断是否需要接话 3 0"
            assert read(proc) == "就绪 3 0"
            assert read(proc) == "正在核对原群 3 0"
            assert read(child) == "clicked"
            assert read(proc) == "待唤醒 4 0"
            assert not select.select([child.stdout, proc.stdout], [], [], 1.2)[0]
            wake(4)
            tell("reject " + json.dumps("hermes 6*7"))
            assert read(proc) == "模型回答中 5 0"
            assert read(proc) == "正在核对原群 5 0"
            assert read(child) == "clicked"
            assert read(proc) == "就绪 6 0"
            tell("reject " + json.dumps("这回你可得长点记性"))
            assert read(proc) == "判断是否需要接话 6 0"
            assert read(proc) == "就绪 6 0"
            assert read(proc) == "模型回答中 6 0"
            assert read(proc) == "正在核对原群 6 0"
            assert read(child) == "clicked"
            assert read(proc) == "就绪 7 0"
            tell("mute-ask")
            assert read(proc) == "模型回答中 7 0"
            assert read(proc) == "正在核对原群 7 0"
            assert read(child) == "clicked"
            assert "不明" in read(proc)
            assert proc.wait(3) == 0
            assert marker.exists() and (home / "ask.pending").exists()
            assert not select.select([child.stdout], [], [], .3)[0]
            print("Private model: single ask, wake, queue, named help, status, revision, cancel, farewell, switch and no echo OK")
            return
        finally:
            journal.close()
            if proc and proc.poll() is None:
                proc.kill()
                proc.wait()
    if private:
        try:
            if private != "silent":
                terminal("--test-reply", early=True)
                for mode, reason in (("normal", "Press"), ("disabled", "未启用"), ("switch", "群标题"),
                                     ("ambiguous", "唯一发送按钮"), ("tamper", "固定草稿"),
                                     ("overlay", "遮挡"), ("foreign", "活动"), ("duplicate", "同时")):
                    code = terminal("--test-reply", opt_in=mode != "normal")
                    tell(f"fixed {mode} {code}")
                    result = output()
                    assert reason in result.get("error", ""), (mode, result)
                    assert proc.wait(3) != 0
                    assert not (home / "fixed-reply.attempted").exists()
                    assert not select.select([child.stdout], [], [], .05)[0]
            code = terminal("--test-reply")
            tell(f"fixed {private} {code}")
            result = output()
            if private == "silent":
                assert "不明" in result.get("error", "") and proc.wait(3) != 0, result
            else:
                assert "回显" in result.get("result", "") and proc.wait(3) == 0, result
            assert read(child) == "clicked"
            assert (home / "fixed-reply.attempted").exists()
            replay = subprocess.run([cli, "--json", "watch", "--simulate", "--test-reply", "--terminal",
                                     "--private-x11"], capture_output=True, timeout=4)
            assert replay.returncode == 1 and "禁止重发" in json.loads(replay.stdout)["error"]
            assert not select.select([child.stdout], [], [], .1)[0]
            assert not (home / "invoked").exists()
            print("Private X11 SetFocus, 1.5 scale, reparented pointer, one physical click, no repeat OK", private)
            return
        finally:
            if proc and proc.poll() is None:
                proc.kill()
                proc.wait()
            for fd in terminals:
                os.close(fd)
    foreign = subprocess.Popen([sys.executable, "-c",
        "from PyQt6.QtWidgets import QApplication,QWidget; app=QApplication([]); "
        "w=QWidget(); w.show(); print(int(w.winId()), flush=True); app.exec()"], stdout=subprocess.PIPE)
    foreign_id = foreign.stdout.readline().strip()
    try:
        terminal("--diagnose")
        time.sleep(1.3)
        assert proc.poll() is None
        for sample in ("typed", "mention"):
            tell(sample)
            event = output()
            assert event["candidate"] and not event["description"] and event["verified_mention"] is None
        tell("wrong-header")
        assert "error" in output() and proc.wait(3) != 0
        print("Terminal hidden input, deep embedded group, identical text vs mention and switched header OK", flush=True)
        terminal("--test-reply", early=True)
        for mode in ("rebuild", "slide", "late", "weak", "changed", "disabled", "batch", "shrink",
                     "duplicate", "busy", "switch", "popup", "quote", "success"):
            code = terminal("--test-reply")
            if mode == "success":
                for invalid in ("@hermes /问 "+code, "> @hermes /ask "+code, "@hermes /ask "+code+"\n另一行",
                                "@hermes /ask "+code+"x", "@hermes /ask "+previous):
                    tell("reject "+json.dumps(invalid))
                    time.sleep(.2)
                    assert proc.poll() is None
            previous = code
            tell("shrink" if mode == "shrink" else f"fixed {mode} {code}")
            result = output()
            assert code not in json.dumps(result)
            if mode in ("rebuild", "slide", "late", "success"):
                assert subprocess.check_output(["xdotool", "getwindowfocus"]).strip() == foreign_id
                assert "回显" in result.get("result", ""), result
                assert read(child) == "clicked" and proc.wait(3) == 0
            else:
                assert "error" in result and proc.wait(3) != 0, (mode, result)
                if mode == "disabled":
                    assert "未点击发送" in result["error"], result
                    tell("draft")
                    assert read(child) == "draft"
            assert not select.select([child.stdout], [], [], .1)[0]
            assert not (home / "invoked").exists()
        print("Unfocused /ask, rebuilt rows, sliding history, late times, no replay, no model and one echo OK", flush=True)
        start("--diagnose")
        tell("normal")
        assert not output()["candidate"]
        tell("mention")
        result = output()
        assert result["candidate"] and result["source"] == "row-inserted"
        proc.send_signal(signal.SIGINT)
        assert output()["result"] == "已停止监听"
        assert proc.wait(3) == 0
        start()
        tell("mention")
        assert output()["verified_mention"] is None
        press(find("疑似 @"), "取消")
        assert output()["result"] == "已取消" and proc.wait(3) == 0
        assert not (home / "invoked").exists()
        start()
        tell("mention")
        assert output()["verified_mention"] is None
        nodes = find("疑似 @")
        assert not (home / "invoked").exists()
        press(nodes, "我确认")
        press(nodes, "提交并起草")
        nodes = find("草稿审核")
        assert [A.Text.get_text(node, 0, -1) for node in nodes if node.is_text() and node.get_role() == A.Role.TEXT] == [
            "周六十点开会，几点开始？", DRAFT]
        press(nodes, "不复制，继续")
        time.sleep(.15)
        tell("active")
        assert output()["baseline"] == 3
        tell("mention")
        assert output()["verified_mention"] is None
        press(find("疑似 @"), "取消")
        assert output()["result"] == "已取消"
        assert proc.wait(3) == 0
        start("--auto", structured=True)
        tell("mention")
        assert output()["source"] == "row-inserted"
        assert read(child) == "clicked"
        assert "确认一次" in output()["result"]
        assert proc.wait(3) == 0
        assert (home/"calls").read_text() == "11"
        print("CLI diagnostic, Ctrl+C, cancel, single review and simulated one-shot reply OK", flush=True)
        for case in ("history", "race", "duplicate", "typed", "quote", "self", "all", "replay", "busy"):
            start("--auto", structured=True)
            tell(case)
            assert "error" in output(), case
            assert proc.wait(3) != 0
            assert (home/"calls").read_text() == "11", case
        for case in ("focus", "title", "marker", "busy", "mention"):
            start("--auto", structured=True)
            tell("mention")
            assert output()["source"] == "row-inserted"
            tell(case)
            assert "error" in output(), case
            assert proc.wait(3) != 0
            assert not select.select([child.stdout], [], [], .05)[0], case
        start("--auto", structured=True)
        tell("mute")
        assert output()["source"] == "row-inserted"
        assert read(child) == "clicked"
        assert "不明" in output()["error"] and proc.wait(3) != 0
        assert not select.select([child.stdout], [], [], .1)[0]
        start("--diagnose")
        press(find("单群监听"), "停止监听")
        assert output()["result"] == "已停止监听" and proc.wait(3) == 0
        print("Private GUI history, concurrency, replay, ambiguity, focus, changes, no retry and stop OK")
    finally:
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait()
        foreign.terminate()
        foreign.wait()
        for fd in terminals:
            os.close(fd)

import dbus
if private:
    flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "Qt6Widgets", "x11"], text=True)
    subprocess.run(["g++", "-shared", "-fPIC", "-o", home / "button.so",
                    Path(__file__).with_name("private_button.cpp"), *flags.split()], check=True)
binary = home / ".local/bin/codex"
binary.parent.mkdir(parents=True)
binary.symlink_to(Path(__file__).resolve().with_name("fixture_codex.py"))
assert os.access(binary, os.X_OK)
shutil.copy(sys.executable, exe)
bus = dbus.SessionBus()
with subprocess.Popen(["/usr/libexec/at-spi-bus-launcher", "--launch-immediately"]) as launcher:
    try:
        for _ in range(40):
            if bus.name_has_owner("org.a11y.Bus"):
                break
            time.sleep(.05)
        with subprocess.Popen(["/usr/libexec/at-spi2-registryd"]) as registry:
            try:
                time.sleep(.4)
                with subprocess.Popen([exe, __file__, "child"], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, bufsize=0) as child:
                    try:
                        exercise()
                    finally:
                        child.terminate()
            finally:
                registry.terminate()
    finally:
        launcher.terminate()
