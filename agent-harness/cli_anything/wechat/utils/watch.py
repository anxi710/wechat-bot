"""Foreground, single-window AT-SPI observation. No global input or clipboard access."""
from contextlib import ExitStack, nullcontext
import filecmp
import getpass
from hashlib import blake2s
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sys

from PyQt6.QtCore import QCoreApplication, QEventLoop, Qt, QTimer

from ..core.draft import drafting, NOTICE
from ..core.harness import HARNESS
from ..core.identity import BOT_NAME, DISPLAY
from ..core.request import Refused, Request, checked, mark_time, now, reserve
from . import wechat_backend as ui


FIXED = f"{DISPLAY} 测试成功，已收到指令。"


def question(name, text):
    try:
        rest = checked(text).removeprefix("@" + name)
    except Refused:
        return None
    if rest == text or not rest.startswith((" ", "\u2005", "\u3000")):
        return None
    body = rest.lstrip(" \u2005\u3000")
    if (not body.strip() or re.search(r"[@＠\n\t\u200d]", body)
            or body.startswith((">", "＞", "「", "“", '"', "引用", "回复", "转发"))):
        return None
    return body


def setup(diagnose, auto, simulate, tty, test_reply, private_x11):
    labels = ("完整群标题（优先独立窗口）", "我的群昵称（不含 @）")
    choice = (tuple(getpass.getpass(label + "：", stream=tty) for label in labels) if tty
              else form(diagnose, auto, simulate, labels))
    if not choice:
        return None
    title, name = map(checked, choice)
    if (name.casefold() in ("所有人", "全体成员", "大家", "all", "everyone")
            or name != name.strip() or re.search(r"[@＠\n\t]", name) or re.search(r"[\n\t]", title)
            or title in ("微信", "WeChat", "Weixin")):
        raise Refused("请填写测试群的完整标题和个人群昵称，昵称不含 @。")
    code = None
    if tty:
        if test_reply and name != BOT_NAME:
            raise Refused(f"一次口令测试仅用于群昵称 {BOT_NAME}。")
        with open("/dev/tty") as reader:
            action = (f"授权当前测试群回复一次「{FIXED}」。不调用模型。知道口令的人均可触发，无法验证真实 @ 或发信人。"
                      if test_reply else "授权只读校准，不提交、不发送。")
            if private_x11:
                action += "允许在隔离 X11 桌面内移动指针并点击 Send 一次。请保持微信为该桌面活动窗口。"
            tty.write("仅限本人隔离备用号。" + action + "\n输入 YES 确认，回车取消。\n")
            if reader.readline().strip() != "YES":
                return None
            if test_reply:
                code = secrets.token_hex(4)
                tty.write("\n完整指令（请等已就绪再发送）\n\n"
                          f"@{BOT_NAME} /ask {code}\n\n"
                          "就绪后 120 秒内有效。读完后输入 ARM，回车取消。\n")
                if reader.readline().strip() != "ARM":
                    return None
            tty.write("请保持私有桌面微信在前台，输入框为空。按 Ctrl+C 停止。\n" if private_x11 else
                      "保持测试群打开、未最小化且输入框为空。可在其他应用工作。按 Ctrl+C 停止。\n")
    return title, name, code


def form(diagnose, auto, simulate, labels):
    from PyQt6.QtWidgets import QCheckBox, QLineEdit
    from .dialog import button, dialog

    note = ("只读校准。不提交、不发送。" if diagnose else
            "演练自动回复一次。" + NOTICE + "仅提交一条经模拟标记验证的问题，并直接发送草稿到模拟群。" if auto else
            "仅复核一条疑似 @。不能验证真实提及、群身份或来源，确认前不提交，不代发。")
    box = dialog("前台单群监听" + (" · 隔离模拟" if simulate else ""), note +
                 "\n请打开测试群，停在最新消息，保持窗口可见且输入框为空。无需切换焦点。")
    fields = [QLineEdit(accessibleName=label, placeholderText=label) for label in labels]
    for field in fields:
        box.layout().addWidget(field)
    consent = QCheckBox("我同意本次模拟提交与发送" if auto else "我已隔离备用号，并只选择了测试群")
    box.layout().addWidget(consent)
    start = button(box, "开始监听", box.accept, enabled=False)
    consent.toggled.connect(start.setEnabled)
    button(box, "取消", box.reject, default=True)
    return tuple(f.text() for f in fields) if box.exec() and consent.isChecked() else None


def target(simulate, auto):
    if not simulate:
        if auto:
            raise Refused("本版微信未验证群、发信人和真实 @ 标记。请用 watch 复核或 --diagnose 校准。")
        return ui.CLIENT
    home = Path.home()
    client = home / "fake-wechat"
    binary = home / ".local/bin/codex"
    if (HARNESS != "codex" or os.getenv("WX_ISOLATED_FIXTURE") != "1" or os.getenv("XDG_RUNTIME_DIR") != str(home)
            or not client.is_file() or client.samefile(sys.executable)
            or not filecmp.cmp(client, sys.executable, shallow=False)
            or not binary.is_file() or not os.access(binary, os.X_OK)
            or binary.resolve() != Path(__file__).resolve().parents[1] / "tests/fixture_codex.py"):
        raise Refused("模拟仅支持项目隔离窗口和可执行的 Codex 测试替身。")
    return client


def signals(item):
    if item is None:
        return {}
    from gi.repository import GLib
    try:
        return row_signals(item)
    except GLib.Error:
        return dict(attributes=None)


def row_signals(item):
    keys = set(item.get_attributes())
    is_text = item.is_text()
    if is_text:
        for offset in range(min(item.get_character_count(), 2)):
            keys.update(item.get_attribute_run(offset, False)[0])
    description = item.get_description() or ""
    return dict(attributes=len(keys), description=bool(description),
                notice_hint=bool(re.search(r"有人\s*@我|提到了我|mentioned you", description, re.I)),
                sender_hint=any(re.search("sender|author|发信人", k, re.I) for k in keys),
                mention_hint=any(re.search("mention|at[-_]?(me|user)|提及|有人@我", k, re.I) for k in keys),
                text_interface=is_text, links=item.is_hypertext() and item.get_n_links() > 0)


EVENTS = ("object:row-inserted", "object:row-deleted", "object:children-changed",
          "object:property-change:accessible-name", "window:deactivate", "window:destroy",
          "object:state-changed:active")
TIME_ROW = re.compile(r"(?:(?:今天|昨天|星期[一二三四五六日])\s*)?(?:上午|下午)?\s*(?:[01]?[0-9]|2[0-3]):[0-5][0-9]")


def matched_end(old, rows, stop):
    """Only test ends at the last old row, after two distinct message anchors."""
    anchors = ((i, key) for i, (key, timed) in enumerate(reversed(old)) if key and not timed)
    _, last = next(anchors, (0, None))
    i = next((i for i, key in anchors if key != last), stop)
    match = None
    while i < stop:
        try:
            i = rows.index(old[-1], i, stop) + 1
        except ValueError:
            break
        if rows[max(0, i-len(old)):i] == old[-i:]:
            if match is not None:
                return None
            match = i
    return match


def overlap(old, new, *, allow_trim=False):
    """Require an unchanged prefix or a unique suffix with two distinct message anchors."""
    if new[:len(old)] == old:
        return len(old)
    end = matched_end(old, new, min(len(old), len(new)))
    if end is None:
        raise Refused("历史消息顺序改变或连续重叠不足，已停止。")
    if end == len(new) and not allow_trim:
        raise Refused("消息列表收缩且没有新行，已停止。")
    return end


def row_keys(items, key):
    if key is None:
        return tuple(row.path for row in items)
    result = []
    for row in items:
        text = row.get_name() or ""
        digest = blake2s(text.encode(), key=key, digest_size=16).digest() if text else None
        result.append((digest, ":" in text and bool(TIME_ROW.fullmatch(text))))
    return tuple(result)


class Watch:
    def __init__(self, title, name, code, client, diagnose, auto, emit, tty, desktop):
        self.desktop = desktop
        self.A = ui.accessibility()
        self.title, self.name, self.client = title, name, client
        self.diagnose, self.auto, self.emit = diagnose, auto, emit
        self.test_reply = code is not None
        self.tty = tty
        self.stopped = self.dirty = False
        self.expires = self.pending = self.stable = None
        self.identity = self.candidate = self.error = self.request = None
        self.invalid = None
        self.wrote = self.clicked = False
        self.row_key = None if auto else secrets.token_bytes(16)
        self.command = re.compile("@" + re.escape(BOT_NAME) + r"[ \u2005]/ask[ \u2005]" + code) if code else None
        self.inserts = []
        self.deadline = now() + 8
        self.loop = QEventLoop()
        if not tty:
            from PyQt6.QtWidgets import QLabel
            from .dialog import button, dialog

            self.box = dialog("单群监听", "正在核对测试群。请保持窗口可见。", passive=True)
            self.box.setWindowFlags(self.box.windowFlags() | Qt.WindowType.WindowDoesNotAcceptFocus
                                    | Qt.WindowType.WindowStaysOnTopHint)
            self.label = self.box.findChild(QLabel)
            button(self.box, "停止监听", self.box.reject)
            self.box.resize(450, 145)
            self.box.finished.connect(self.finish)
        self.timer = QTimer(self.loop, timeout=self.tick)

    def finish(self, accepted=0):
        self.stopped = True
        self.loop.exit(accepted)

    def status(self, state, **details):
        if self.tty:
            self.tty.write(state + "\n")
        else:
            self.label.setText(state + "\n关闭此窗或按 Ctrl+C 停止。")
        self.emit(dict(state=state, **details))

    def event(self, e):
        if self.header is not None and e.source == self.header:
            self.invalid = "群标题控件发生变化，已停止。"
        elif e.source == self.frame:
            if e.type in ("window:destroy", "object:property-change:accessible-name"):
                self.invalid = "微信窗口关闭或标题改变，已停止。"
            elif (self.auto or self.desktop) and (e.type == "window:deactivate" or
                                (e.type == "object:state-changed:active" and not e.detail1)):
                self.invalid = "隔离窗口失焦，已停止。"
        elif e.source == self.messages:
            if e.type == "object:row-inserted":
                self.inserts.append((e.detail1, e.detail2))
            elif e.type == "object:property-change:accessible-name":
                self.invalid = "消息列表名称改变，已停止。"
            elif self.auto and e.type in ("object:row-deleted", "object:children-changed:remove"):
                self.invalid = "模拟消息被移除，已停止。"
            self.dirty = True
        else:
            return
        if self.timer.remainingTime() > 60:
            self.timer.start(60)

    def snapshot(self, expected=""):
        A, S = self.A, self.A.StateType
        app, frame, messages, controls, self.header = ui.window(
            A, self.title, self.client, embedded=not self.auto)
        identity = (app, app.get_process_id(), frame.path, messages.path, self.header)
        editors = [c for c in controls if c.is_editable_text() and ui.has(c, S.EDITABLE)]
        buttons = [c for c in controls if c.get_role() == A.Role.PUSH_BUTTON and c.get_name() in ("发送", "发送(S)", "Send")]
        if self.desktop and (not ui.has(frame, S.ACTIVE) or self.header is None
                             or not ui.GROUP_TITLE.fullmatch(self.title)):
            raise Refused("私有桌面需要活动的微信主窗口和含人数的完整群标题。")
        if self.auto:
            # Only the private Qt fixture defines this metadata. Never parse WeChat descriptions as proof.
            group = json.loads(frame.get_description())
            if (not isinstance(group, dict) or set(group) != {"group", "account"}
                    or not all(isinstance(v, str) and v.strip() for v in group.values())
                    or json.loads(messages.get_description()) != group):
                raise Refused("无法确认模拟群标记。")
            identity += (group,)
            self.group = group
        edit = ui.single(editors, "消息区没有唯一可编辑输入框。")
        if not ui.has(edit, S.ENABLED, S.SENSITIVE) or not edit.is_text():
            raise Refused("测试群输入框不可用，已停止。")
        if self.auto and not ui.has(edit, S.FOCUSED):
            raise Refused("模拟输入框失焦，已停止。")
        identity += (edit.path,)
        if expected or self.clicked:
            actual = A.Text.get_text(edit, 0, -1)
            if actual != expected and not (self.clicked and actual == self.draft):
                raise Refused("输入框与固定草稿不一致，已停止。")
        elif edit.get_character_count() != 0:
            raise Refused("输入框已有草稿或无法确认空白，已停止。")
        if self.auto or self.desktop or self.expires is not None or self.test_reply:
            send = ui.single(buttons, "消息区没有唯一发送按钮。")
            identity += (send.path,)
            self.edit, self.send = edit, send
        if self.invalid:
            raise Refused(self.invalid)
        if self.identity is not None and identity != self.identity:
            raise Refused("微信进程、窗口、群标题、列表或输入控件对象被替换，已停止。")
        self.identity = identity
        self.app, self.frame, self.messages = app, frame, messages
        self.controls = dict(editors=len(editors), send_buttons=len(buttons))
        return ui.children(messages)

    def arm(self):
        try:
            self.snapshot()
        except Refused:
            self.stable = None
            if self.auto and now() < self.deadline:
                return
            raise
        if self.tty:
            if now() >= self.deadline:
                raise Refused("未能稳定绑定测试群窗口。")
            if self.stable is None:
                self.stable = now()
            if now() - self.stable < .6:
                return
        if self.previous_target is not None and self.identity != self.previous_target:
            raise Refused("复核前后的目标不一致，已停止。")
        self.listener = self.A.EventListener.new(self.event)
        for kind in EVENTS:
            if not self.listener.register_with_app(kind, None, self.app):
                raise Refused("无法订阅微信的无障碍事件。")
            self.stack.callback(self.listener.deregister, kind)
        items = self.snapshot()
        self.inserts.clear()
        self.dirty = False
        self.last = now()
        self.timer.start(650)
        self.ready(items)

    def ready(self, items):
        self.rows = row_keys(items, self.row_key)
        mode = "只读校准" if self.diagnose else "模拟自动回复一次" if self.auto else "仅复核"
        if self.test_reply:
            if self.desktop and any(FIXED in (row.get_name() or "") for row in items):
                raise Refused("已存在固定回复，禁止再次发送。")
            if any(self.command.fullmatch(row.get_name() or "") for row in items):
                raise Refused("就绪前已出现本次口令，已停止。请重新启动并使用新口令。")
            mode = "两分钟内仅响应一次口令，不验证真实 @"
            self.expires = now() + 120
        self.status("已就绪 · " + mode, layout="嵌入" if self.header is not None else "独立",
                    baseline=len(items), verified_mention=None, auto_send=self.auto or self.test_reply,
                    **self.controls, **(signals(items[-1]) if self.diagnose and items else {}))

    def unchanged(self, expected=""):
        items = self.snapshot(expected)
        current = row_keys(items, self.row_key)
        if (self.test_reply and not self.late_time and len(current) >= 2 and current[-2][1]
                and current[-1] == self.rows[-1] and current != self.rows
                and overlap(self.rows[:-1], current[:-1]) == len(current) - 2):
            self.rows = current
            self.late_time = True
        if self.stopped or not items or current != self.rows:
            raise Refused("核对指令时消息序列发生变化，已停止。")
        if self.desktop:
            texts = [row.get_name() or "" for row in items]
            if (not self.test_reply or not self.command.fullmatch(texts[-1])
                    or sum(bool(self.command.fullmatch(t)) for t in texts) != 1
                    or any(FIXED in t for t in texts)):
                raise Refused("私有桌面口令不唯一或已存在回复。")
        last = items[-1]
        if last.get_name() != self.original or not ui.has(last, self.A.StateType.VISIBLE, self.A.StateType.SHOWING):
            raise Refused("末行指令不一致或已不可见，已停止。")
        if self.test_reply and (last.get_child_count() != 0 or last.get_description()):
            raise Refused("指令含引用或附加结构，已停止。")
        if self.auto and last.get_description() != self.metadata:
            raise Refused("模拟提及标记改变，已停止。")
        if now() - self.last > 4 or self.messages.get_child_count() != len(self.rows) or self.invalid:
            raise Refused(self.invalid or "状态已过期或消息数量改变，已停止。")
        if self.request:
            self.request.fresh()
        if self.expires and now() >= self.expires:
            raise Refused("测试口令已过期。")

    def write(self, draft):
        self.unchanged()
        self.draft = draft
        self.wrote = True
        if not self.edit.set_text_contents(draft):
            if self.test_reply and self.edit.get_character_count() == 0:
                self.wrote = self.test_reply = False
                self.command = None
                self.diagnose = True
                self.timer.start(650)
                self.status("微信未接受输入框写入，已转为只读校准，不会重试。", auto_send=False)
                return
            raise Refused("微信未接受指定输入框的写入。")
        self.timer.start(200)

    def press(self):
        self.unchanged(self.draft)
        S = self.A.StateType
        if not ui.has(self.send, S.ENABLED, S.SENSITIVE) or not self.send.is_action():
            raise Refused("发送按钮未启用或不提供动作。")
        if self.desktop:
            if not self.test_reply or self.draft != FIXED:
                raise Refused("私有桌面只允许固定测试文案。")
            self.desktop.click(self)
            return
        action = ui.single([i for i in range(self.send.get_n_actions())
                            if self.send.get_action_name(i).casefold() in ("press", "click")],
                           "无法确认唯一的 Press 或 Click 动作。")
        if (self.invalid or self.stopped
                or not ui.has(self.frame, S.SHOWING, S.VISIBLE)
                or not ui.has(self.edit, S.SHOWING, S.VISIBLE, S.EDITABLE)
                or self.A.Text.get_text(self.edit, 0, -1) != self.draft
                or self.messages.get_child_count() != len(self.rows)):
            raise Refused("发送前的窗口、草稿或消息数量改变。")
        self.clicked = True
        self.deadline = now() + 2
        if not self.send.do_action(action):
            raise Refused("发送控件没有确认操作。")

    def advance(self):
        if self.pending is not None:
            if now() >= self.pending:
                self.pending = None
                self.write(FIXED)
            return
        if self.wrote and not self.clicked:
            return self.press()
        if self.request and not self.clicked:
            self.unchanged()
            self.poll()
            draft = self.request.draft
            if draft is not None:
                if len(draft) > 500 or re.search(r"[\n\t@＠]", draft):
                    raise Refused("自动回复只允许一条简短纯文本。")
                self.write(draft)
            return
        items = self.snapshot()
        current = row_keys(items, self.row_key)
        if self.auto:
            n = len(self.rows)
            if current[:n] != self.rows or len(set(current)) != len(current):
                raise Refused("模拟历史行对象改变，已停止。")
        else:
            n = overlap(self.rows, current)
        if self.clicked:
            if current == self.rows and now() < self.deadline:
                return
            if (now() >= self.deadline or self.A.Text.get_text(self.edit, 0, -1) != ""
                    or len(items) != n + 1 or items[-1].get_name() != self.draft
                    or not ui.has(items[-1], self.A.StateType.VISIBLE, self.A.StateType.SHOWING)):
                raise Refused("原群未出现唯一可确认的回显。")
            if self.auto and json.loads(items[-1].get_description()) != dict(
                    self.group, seq=n+1, sender=self.group["account"], kind="text", targets=[]):
                raise Refused("模拟回显的发信人标记不符。")
            return self.finish(1)
        self.timer.start(650)
        if self.inserts == [(n, len(items)-n)]:
            via = "row-inserted"
        elif self.inserts and self.auto:
            raise Refused("模拟插入事件与新增行数不符，已停止。")
        else:
            via = "列表重建" if self.inserts else "其他事件" if self.dirty else "定时核对"
        self.inserts.clear()
        self.dirty = False
        self.rows = current
        candidates = []
        for row in items[n:]:
            text = row.get_name() or ""
            if not self.auto and TIME_ROW.fullmatch(text):
                continue
            if row.get_role() != self.A.Role.LIST_ITEM:
                raise Refused("新增行不是可识别的消息项，已停止。")
            if self.test_reply:
                if self.command.fullmatch(text):
                    self.late_time = len(items) == n + 2 and current[n][1]
                    if row != items[-1] or (len(items) != n + 1 and not self.late_time):
                        raise Refused("口令与其他消息同时出现，已停止。")
                    self.original = text
                    self.pending = now() + .4
                    self.timer.start(100)
                continue
            body = question(self.name, text)
            if self.diagnose:
                self.status("已观察到追加", source=via, candidate=bool(body), verified_mention=None,
                            **signals(row))
            elif body:
                candidates.append((row, text, body))
        if not candidates:
            return
        row, text, body = candidates[0]
        if (len(candidates) != 1 or row != items[-1]
                or not ui.has(row, self.A.StateType.VISIBLE, self.A.StateType.SHOWING)):
            raise Refused("多条候选或候选不可见，已停止。请人工核对。")
        if not self.auto:
            self.candidate = body
            self.status("疑似 @ · 转入人工复核", source=via, verified_mention=None)
            return self.finish(1)
        if via != "row-inserted" or len(items) != n + 1:
            raise Refused("模拟提及没有对应的单行追加事件。")
        self.original, self.metadata = text, row.get_description()
        record = json.loads(self.metadata)
        sender = record.get("sender")
        account = self.group["account"]
        if (not isinstance(sender, str) or not sender.strip() or sender == account
                or type(record.get("seq")) is not int
                or record != dict(self.group, seq=n+1, sender=sender, kind="text", targets=[account])):
            raise Refused("模拟消息标记不完整、重复或非本人的单独提及。")
        self.request = Request(body, "reply", now() + 90)
        self.unchanged()
        self.poll = self.stack.enter_context(drafting(self.request, False))
        mark_time(self.file)
        self.timer.start(120)
        self.status("模拟提及已验证 · 正在起草", source=via)

    def tick(self):
        try:
            if not hasattr(self, "listener"):
                return self.arm()
            instant = now()
            if self.expires and instant >= self.expires:
                raise Refused("测试口令已过期，已停止。")
            if instant - self.last > 4:
                raise Refused("桌面状态已过期，已停止。")
            self.last = instant
            self.advance()
        except Exception as exc:
            phase = ("回显" if self.clicked else "发送前" if self.wrote else
                     "消息核对" if hasattr(self, "listener") else "绑定")
            self.error = exc if isinstance(exc, Refused) else Refused(
                f"{phase}阶段出现 {type(exc).__name__}，已停止。")
            self.finish()

    def run(self, previous_target):
        self.previous_target = previous_target
        with (nullcontext() if self.diagnose else reserve()) as self.file:
            with ExitStack() as self.stack:
                self.timer.start(150)
                if not self.tty:
                    self.box.show()
                result = self.loop.exec()
                self.timer.stop()
                if not self.tty:
                    self.box.hide()
            if self.clicked and not result:
                raise Refused(f"发送结果不明。{self.error or '已取消。'}请核对原群，不会重试。")
            if self.wrote and not self.clicked:
                raise Refused(f"未点击发送。{self.error or '已取消。'}请检查原群是否留下草稿，不会重试。")
            if self.error:
                raise self.error
            if self.candidate and result:
                from .dialog import prompt
                return prompt(self.file, False, self.candidate)
            if self.test_reply and result:
                return "已点击发送一次并观察到原群文案回显。无法验证送达，不会重试。"
            return "模拟群已确认一次回复" if result else "已停止监听"


def run(diagnose, auto, simulate, emit, terminal_setup, test_reply, private_x11):
    client = target(simulate, auto)
    desktop = None
    if private_x11:
        from .private_x11 import PrivateDesktop
        desktop = PrivateDesktop(simulate)
        if not simulate:
            client = ui.OFFICIAL
    if not terminal_setup and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        raise Refused("需要图形桌面。")
    with ExitStack() as stack:
        if terminal_setup:
            try:
                tty = stack.enter_context(open("/dev/tty", "w", buffering=1))
            except OSError:
                raise Refused("终端模式需要可读写的控制终端 /dev/tty，请使用交互终端。") from None
            app = QCoreApplication(["wx-hermes"])
        else:
            from PyQt6.QtWidgets import QApplication
            tty = None
            app = QApplication(["wx-hermes"])
        watch = None

        def interrupt(*_):
            if not tty and app.activeModalWidget():
                app.activeModalWidget().reject()
            elif watch:
                watch.finish()

        # Allow Python to handle SIGINT even while a Qt dialog waits for input.
        timer = QTimer(timeout=lambda: None)
        timer.start(100)
        if not tty:
            stack.callback(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, interrupt))
        choice = setup(diagnose, auto, simulate, tty, test_reply, private_x11)
        if not choice:
            return "已取消"
        if tty:
            stack.callback(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, interrupt))
        previous_target = None
        while True:
            try:
                watch = Watch(*choice, client, diagnose, auto, emit, tty, desktop)
                result = watch.run(previous_target)
            except Refused:
                raise
            except Exception:
                raise Refused("请检查无障碍总线和测试窗口。") from None
            if result is not None:
                return result
            previous_target = watch.identity
