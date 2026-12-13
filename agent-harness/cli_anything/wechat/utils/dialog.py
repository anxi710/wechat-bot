"""A foreground Qt dialog with separate submit and copy decisions."""
import os
import subprocess

from PyQt6.QtCore import Qt, QSocketNotifier, QTimer
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QInputDialog, QLabel,
                             QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout)

from ..core.request import Request, TTL, Refused, now, reserve, trigger, mark_time
from ..core.draft import MANUAL, NOTICE, WAIT, drafting
from ..core.identity import BOT_NAME
from . import wechat_backend as backend


def dialog(title, note, *texts, passive=False):
    box = QDialog(windowTitle=title)
    box.resize(540, 360)
    if passive:
        box.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    layout = QVBoxLayout(box)
    layout.addWidget(QLabel(note, textFormat=Qt.TextFormat.PlainText, wordWrap=True))
    for text in texts:
        layout.addWidget(QPlainTextEdit(text, readOnly=True))
    return box


def button(box, caption, slot, **options):
    btn = QPushButton(caption, autoDefault=False, clicked=slot, **options)
    box.layout().addWidget(btn)
    return btn


def wait_for_draft(req, poll, manual):
    def copy_code():
        try:
            backend.copy(req.key)
        except (OSError, subprocess.SubprocessError):
            QMessageBox.warning(box, "未复制", "请手动复制上方取件码。")
    if manual:
        box = dialog("等待 MCP 客户端", "只把下方取件码交给独立的 MCP 客户端。"
                     "关闭窗口会停止等待，已领取的原文无法撤回。", req.key)
        button(box, "复制取件码（替换剪贴板）", copy_code)
    else:
        box = dialog("等待 WeChat Bot", WAIT)
    button(box, "取消等待", box.reject, default=True)
    error = None

    def receive():
        nonlocal error
        try:
            poll()
        except (Refused, OSError) as exc:
            error = exc
            box.reject()
        if req.draft is not None:
            box.accept()

    if manual:
        notifier = QSocketNotifier(req.server.fileno(), QSocketNotifier.Type.Read, box)
        notifier.activated.connect(receive)
    timer = QTimer(box, timeout=receive)
    timer.start(100)
    result = box.exec()
    timer.stop()
    if manual:
        notifier.setEnabled(False)
    if error:
        raise error
    req.fresh()
    return result


def prompt(file, manual, candidate=None):
    recent = float(file.read() or 0) > now()
    text = backend.clipboard() if candidate is None else candidate
    deadline = now() + TTL
    if candidate is None:
        box = dialog("微信选区 · 预览", MANUAL if manual else NOTICE, text)
        confirm = QCheckBox("已核对选区和原群")
    else:
        box = dialog("疑似 @ · 已停止监听", "无法验证真实提及、发信人或群身份。下方仅为去掉昵称后的问题。"
                     "请回群核对，排除历史、引用、自发和手打昵称。" + NOTICE, text, passive=True)
        confirm = QCheckBox("我确认这是原群他人刚刚 @ 我的问题")
    box.layout().addWidget(confirm)
    actions = ("提交并起草回复",) if candidate is not None else ("提交并起草回复", "提交并总结")
    for i, label in enumerate(actions, 1):
        btn = button(box, label, lambda _, n=i: box.done(n), enabled=False)
        confirm.toggled.connect(btn.setEnabled)
    if candidate is not None:
        button(box, "跳过，继续监听同一群", lambda: box.done(3))
    button(box, "取消", box.reject, default=True)
    choice = box.exec()
    if candidate is not None and choice == 3:
        return None
    if not choice or not confirm.isChecked():
        return "已取消"
    if recent:
        options = QMessageBox.StandardButton
        if QMessageBox.question(None, "避免重复", "五分钟内已提交过。确认这是新任务？",
                                options.Yes | options.No, options.No) != options.Yes:
            return "已取消"
    action = "reply" if choice == 1 else "summary"
    req = Request(text, action, deadline)
    with drafting(req, manual) as poll:
        mark_time(file)
        if not wait_for_draft(req, poll, manual):
            return "已取消等待"
    box = dialog("草稿审核", "上方是原文，下方是草稿。请回原群核对收件人，再手动粘贴发送。",
                 text, req.draft, passive=candidate is not None)
    button(box, "已核对原群，仅复制草稿", box.accept)
    if candidate is not None:
        button(box, "不复制，继续监听同一群", lambda: box.done(2))
        button(box, "仅复制，继续监听同一群", lambda: box.done(3))
    button(box, "关闭，不复制", box.reject, default=True)
    result = box.exec()
    if result in (1, 3):
        req.fresh()
        backend.copy(req.draft)
    if candidate is not None and result in (2, 3):
        return None
    return "已复制" if result == 1 else "未复制"


def test_selection():
    title, ok = QInputDialog.getText(None, "仅限已隔离的备用号",
                                     "请输入唯一测试窗口的完整标题。确定后有 8 秒切回该窗口，选中一条测试消息。")
    if not ok or not title.strip():
        return "已取消"
    import time
    time.sleep(8)
    try:
        text = backend.selected(title)
    except Exception:
        raise Refused("无法确认唯一的活动测试窗口和选区，请改用手动复制。") from None
    prefix = "有" if trigger(text) else "无"
    box = dialog("只读测试", f"可见 /{BOT_NAME} 前缀：{prefix}。无法验证真实提及、发信人或群身份。不会提交。", text)
    button(box, "结束", box.reject)
    box.exec()
    return "已在本地预览"


def run(probe=False, manual=False):
    if not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        raise Refused("没有可用的图形桌面。")
    app = QApplication.instance() or QApplication(["wx-hermes"])
    try:
        if probe:
            return test_selection()
        with reserve() as file:
            return prompt(file, manual)
    except (Refused, ValueError, OSError, subprocess.SubprocessError) as exc:
        message = str(exc) if isinstance(exc, Refused) else "请检查剪贴板、文本格式和运行目录。"
        QMessageBox.warning(None, "无法继续", message)
        raise
