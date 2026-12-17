"""One private WeChat process, one pinned title and one model request at a time."""
import base64
from hashlib import sha256
from itertools import islice
import os
from pathlib import Path
import re
import secrets
import select
import sys
from types import SimpleNamespace

from PyQt6.QtCore import QCoreApplication, QEventLoop, QTimer

from ..core.chat import Action, ChatWindow
from ..core.group_log import CONTEXT, HISTORY_LIMIT, group_tag, read_anchor, recordable
from ..core.identity import BOT_NAME
from ..core.intent import Candidates
from ..core.protocol import HELP, MODEL_STATUS, PHOTOS, RECALL, STATUS, STOP, WAKE, parse, read, send
from ..core.recovery import RETRY_DELAYS
from ..core.request import LIMIT, Refused, checked, now
from ..core.voice import farewell, greeting
from . import wechat_backend as ui
from .continuity import echo_index, overlap, repeated_prefix, replacement_end
from .photo import album
from .private_x11 import PrivateDesktop, click_once, fit_history, server_pid, target_point, x
from .recovery import backfill, check_history
from .replies import LocalReport, ReplyQueue
from .watch import FIXED, TIME_ROW, Watch, row_keys, target


def emit_event(kind, **fields):
    send(sys.stdout.buffer, event=kind, **fields)


def fingerprint(app, name, anchor=None):
    pid = anchor["pid"] if anchor else app.get_process_id()
    return sha256(f"{pid}:{name}".encode()).hexdigest()


def sidebar_name(title):
    return re.sub(r"\s*[(（][0-9]+[）)]\s*$", "", title)


def bind():
    """Verify the already-open group without selecting a chat or storing a pin."""
    try:
        title = checked(sys.stdin.buffer.read(LIMIT + 2).removesuffix(b"\n").decode())
        if "\n" in title or "\t" in title or not ui.GROUP_TITLE.fullmatch(title):
            return 1
        name = sidebar_name(title)
        if not name or (Path.home()/".local/state/hermes/ask.pending").exists():
            return 1
        # PrivateDesktop also creates state on disk. Binding needs only its server check.
        desktop = SimpleNamespace(pid=server_pid(False))
        qt = QCoreApplication(["wx-bind"])
        watch = Watch(title, None, None, ui.OFFICIAL, True, False, None, sys.stderr, desktop)
        app, _, _, _, header = ui.window(watch.A, None, watch.client, embedded=True)
        pid = app.get_process_id()
        if type(pid) is not int or pid <= 0:
            return 1
        previous = None
        for _ in range(2):
            rows = row_keys(watch.snapshot(), None)
            if (watch.app != app or watch.app.get_process_id() != pid or watch.header != header
                    or header.get_name() != title or watch.A.Text.get_text(watch.edit, 0, -1) != ""
                    or (previous is not None and rows != previous)):
                return 1
            previous = rows
        if server_pid(False) != desktop.pid:
            return 1
        pin = {"pid": pid}
        send(sys.stdout.buffer, pid=pid, binding=fingerprint(app, title, pin),
             sidebar=fingerprint(app, name, pin))
    except Exception:
        return 1
    return 0


def open_from_empty(desktop, client, saved):
    A = ui.accessibility()
    state = SimpleNamespace(A=A, client=client, last=now(), expires=now()+4, stopped=False, invalid=False)

    def locate():
        state.app, state.frame, sidebar = ui.window(A, None, client, embedded=True, empty_sidebar=True)
        rows = ui.children(sidebar)
        if any(ui.has(row, A.StateType.SELECTED) for row in rows):
            raise Refused("已有选中的会话，拒绝切换。")
        row = ui.single([r for r in rows if fingerprint(state.app, (r.get_name() or "").split("\n", 1)[0],
                                                       desktop.anchor) == saved],
                        "列表里没有唯一匹配的原群。")
        if server_pid(desktop.simulate) != desktop.pid:
            raise Refused("私有桌面已更换。")
        return row, target_point(state, chat=row)

    row, point = locate()
    x("mousemove", *point[-2:])
    if locate() != (row, point):
        raise Refused("列表项已移动。")
    marker = desktop.root / "ask.selecting"
    click_once(point[0], *point[-2:], marker, state)
    # Let Qt expose the selected conversation. The full title is checked separately.
    loop = QEventLoop()
    QTimer.singleShot(800, loop.quit)
    loop.exec()


def bound_title(desktop, client):
    desktop.anchor = None if desktop.simulate else read_anchor(Path("/session/ask.anchor"))
    if not desktop.simulate and os.getenv("WX_PERSIST") == "1" and not desktop.anchor:
        raise Refused("私有桌面尚未绑定群。")
    sidebar_pin = desktop.root / "ask.sidebar"
    path = desktop.root / "ask.target"
    try:
        app, _, messages, _, header = ui.window(ui.accessibility(), None, client, embedded=True)
    except Refused:
        saved = sidebar_pin if path.is_file() else Path("/session/ask.sidebar") if desktop.anchor else None
        if not saved or not saved.is_file():
            raise
        open_from_empty(desktop, client, saved.read_text())
        app, _, messages, _, header = ui.window(ui.accessibility(), None, client, embedded=True)
    title = header.get_name()
    pin = fingerprint(app, title, desktop.anchor)
    if desktop.anchor and group_tag(desktop.anchor["container"], pin) != desktop.anchor["tag"]:
        raise Refused("当前群标题与上次确认的测试群不符。")
    if not path.exists():
        if not desktop.anchor:
            # First use requires the owner's earlier, confirmed exchange in this desktop.
            if not (desktop.root / "fixed-reply.attempted").exists():
                raise Refused("缺少原测试群的单次验收记录。")
            texts = [row.get_name() or "" for row in ui.children(messages)]
            command = re.compile("@" + re.escape(BOT_NAME) + r"[ \u2005]/ask[ \u2005][a-f0-9]{8}")
            if texts.count(FIXED) != 1 or not any(b == FIXED and command.fullmatch(a)
                                                 for a, b in zip(texts, texts[1:])):
                raise Refused("未能确认原测试群。")
        with path.open("x") as file:
            file.write(pin)
    if path.read_text() != pin:
        raise Refused("当前窗口与已绑定的测试群不符。")
    if not sidebar_pin.exists():
        name = sidebar_name(title)
        with sidebar_pin.open("x") as file:
            file.write(fingerprint(app, name, desktop.anchor))
    (desktop.root / "ask.selecting").unlink(missing_ok=True)
    return title


class CancelWrite(Exception):
    pass


class AskWatch(Watch):
    def __init__(self, desktop, client):
        super().__init__(bound_title(desktop, client), BOT_NAME, None, client,
                         False, False, None, sys.stderr, desktop)
        self.tasks = ReplyQueue(emit_event)
        self.candidates = Candidates()
        self.held = None
        self.report = LocalReport()
        self.connected = True
        self.rechecks = 0
        self.checking = False
        self.chat = ChatWindow(None if desktop.simulate else desktop.root/"ask.until")
        self.sequence = self.since_sync = 0
        self.echo = False
        self.rebuilding = None
        self.fast_until = 0
        self.pulse = now()+45

    def readable(self, rows, limit=CONTEXT):
        valid = (text for row in reversed(rows) if self.plain(row)
                 and (text := recordable(row.get_name())) and not TIME_ROW.fullmatch(text))
        return list(islice(valid, limit))[::-1]

    def ready(self, items):
        # Use one baseline for both the record and new-message detection.
        self.rows = self.visible(items)
        if not self.rows:
            raise Refused("原群没有可核对的历史。")
        resume = os.getenv("WX_PERSIST") == "1"
        emit_event("ready", binding=fingerprint(self.app, self.title, self.desktop.anchor),
                   baseline=self.readable(self.items, HISTORY_LIMIT if resume else CONTEXT),
                   awake=self.chat.awake, history=resume)
        if resume:
            check_history(self, sys.stdin.buffer, emit_event)

    def plain(self, row):
        S = self.A.StateType
        return (row.get_role() == self.A.Role.LIST_ITEM and not row.get_description()
                and row.get_child_count() == 0 and ui.has(row, S.SHOWING, S.VISIBLE))

    def visible(self, items):
        keys = row_keys(items, self.row_key)
        self.items = [item for item, key in zip(items, keys) if not key[1]]
        return tuple(key for key in keys if not key[1])

    def recall_boundary(self, current):
        for i in range(2, min(len(current), len(self.rows))):
            text = self.items[i].get_name() or ""
            if not RECALL.fullmatch(text) or not recordable(text) or parse(text) or not self.plain(self.items[i]):
                continue
            end = replacement_end(self.rows, current, i)
            if end is not None:
                return end, i, text

    def recalled(self, position, text):
        self.forget_candidates()
        self.report.cancel(position=position)
        self.tasks.recall(position)
        # The notice occupies an existing position, so it must not advance sequence.
        emit_event("line", text=text, id=None)

    def _rebase(self, end):
        self.forget_candidates()
        self.since_sync = self.sequence
        self.sequence += end
        # A command still visible after a redraw can retain its original context.
        self.tasks.rebase([item.get_name() for item in self.items], self.since_sync)
        emit_event("sync", baseline=self.readable(self.items[:end]))

    def _redraw(self, current):
        """Wait for a stable view, then recover the gap or treat the whole screen as history."""
        if not current or self.rebuilding is None or self.rebuilding[0] != current:
            self.rebuilding = (current, now())
            return None
        if now() - self.rebuilding[1] < .6:
            return None
        if self.connected and not self.desktop.simulate and len(set(self.rows)) >= 2:
            recovered = backfill(self, current)
            if self.visible(self.snapshot()) != current:
                self.rebuilding = None
                return None
            if recovered is not None:
                older, end = recovered
                for _, text, plain in older:
                    self.ingest(text, plain)
                return end
        self._rebase(len(current))
        return len(current)

    def refresh(self, expected=""):
        current = self.visible(self.snapshot(expected))
        self.inserts.clear()
        self.dirty = False
        try:
            # Qt can prune the top one layout pass after an insertion.
            end = overlap(self.rows, current, allow_trim=True)
            if (repeated_prefix(self.rows, current, end)
                    and any(RECALL.fullmatch(row.get_name() or "") for row in self.items[2:len(self.rows)])):
                raise Refused("撤回提示前的重叠不唯一。")
        except Refused:
            if self.clicked:
                # A photo can leave only one previous row visible after our click.
                end = echo_index(self.rows, current, (row.get_name() for row in self.items), self.draft)
                if end is None or self.edit.get_character_count() != 0 or not self.plain(self.items[end]):
                    return False
                self._rebase(end)
            elif replacement := self.recall_boundary(current):
                end, index, text = replacement
                if self.visible(self.snapshot(expected)) != current or not self.plain(self.items[index]):
                    return False
                self.recalled(self.sequence - (end-1-index), text)
                if self.wrote and not (self.report.active or self.tasks.cancelling):
                    raise
            elif self.wrote:
                raise
            else:
                end = self._redraw(current)
                if end is None:
                    return False
        self.rebuilding = None
        self.rows = current
        for row in self.items[end:]:
            self.ingest(row.get_name() or "", self.plain(row))
        return True

    def forget_candidates(self):
        if self.candidates.discard():
            emit_event("discard")

    def route(self):
        if not self.candidates.waiting:
            batch = self.candidates.begin(self.tasks.rows, self.tasks.before_chat, now(), parse)
            if batch:
                emit_event("route", **batch)
            return bool(self.candidates)
        labels = self.host_result("labels")["labels"]
        if labels is None:
            return True
        parent, decisions = self.candidates.finish(labels)
        for row, label in decisions:
            pos, text, at, key = row
            if label == "Q":
                parent = None
            if pos <= self.since_sync or now()-at >= 120 or not self.chat.active_at(now()):
                continue
            if label == "D" and parent:
                self.attach(text, relation=(parent, pos, at))
            elif label == "Q" and not self.tasks.full:
                emit_event("selected", id=key)
                self.tasks.append(row)
                parent = key
        return bool(self.candidates)

    def host_result(self, event):
        # A completed answer may precede the requested result. Avoid read-ahead.
        emit_event(event)
        result = read(sys.stdin.buffer.raw)
        if "answer" in result:
            if self.held is not None or not self.tasks.active or result["id"] != self.tasks.active:
                raise Refused("读取本机状态时问题序号变化。")
            self.held = result
            result = read(sys.stdin.buffer.raw)
        return result

    def model_status(self):
        result = self.host_result("model_status")
        code = result.get("model")
        if set(result) != {"model"} or not isinstance(code, str) or code not in MODEL_STATUS:
            raise Refused("模型连通状态格式不符。")
        return code

    def attach(self, text, relation=None):
        if not self.chat.awake:
            return False
        active = self.tasks.active
        if not self.tasks.attach(text, self.sequence, now(), relation, self.clicked or self.wrote):
            return False
        if active and not (self.tasks.active or self.report.active):
            self.expires = None
        if parse(text):
            self.chat.renew(now())
        return True

    def ingest(self, text, plain, *, recovered=0):
        # Settle the previous chat before queuing a new question at its deadline.
        if self.chat.expired(now()):
            self.close_chat()
        self.fast_until = now() + 4
        self.sequence += 1
        key = None
        if self.clicked and text == self.draft:
            if self.echo or not plain:
                raise Refused("无法确认唯一回显。")
            self.echo = True
        elif not plain:
            return
        elif HELP.fullmatch(text) or STATUS.fullmatch(text):
            if not recovered:
                self.report.queue(self.sequence, text, now())
        elif self.tasks.rows and (recovered or text in PHOTOS or "@" in text or parse(text)) and self.attach(text):
            pass
        elif action := self.chat.transition(text, now(), full=self.tasks.full):
            if action is Action.STOP:
                self.close_chat(text)
            elif action is Action.SKIP:
                if parse(text):
                    emit_event("skip", id=secrets.token_hex(16), reason="queue_full")
                else:
                    emit_event("skip")
            else:
                key = secrets.token_hex(16)
                wake = action is Action.WAKE
                self.tasks.append((self.sequence, text, now(), key), wake=wake)
                if wake:
                    emit_event("chat", awake=True)
                    key = None
        elif not recovered and self.chat.active_at(now()) and parse(text, natural=True):
            self.candidates.append((self.sequence, text, now(), secrets.token_hex(16)))
        if recovered:
            if key:
                emit_event("resume", text=text, id=key, offset=recovered)
        elif recordable(text):
            emit_event("line", text=text, id=key)

    def close_chat(self, command=None):
        self.forget_candidates()
        self.report.cancel(clicked=self.clicked)
        emit_event("chat", awake=False)
        self.tasks.stop(clicked=self.clicked and not self.report.active)
        self.tasks.append((self.sequence, command, now(), secrets.token_hex(16)))

    def source(self):
        position, original, received, _ = self.report.row if self.report.active else self.tasks.rows[0]
        if original is None:
            return not self.chat.awake and now()-received < 5 and position >= self.since_sync
        index = len(self.items) - 1 - (self.sequence - position)
        if now() - received > 120 or position <= self.since_sync:
            return False
        # Older rows can leave a small viewport while a reply is being generated.
        return index < 0 or (self.plain(self.items[index]) and self.items[index].get_name() == original)

    def unchanged(self, expected=""):
        stable = self.refresh(expected)
        cancelled = self.report.cancelling if self.report.active else self.tasks.cancelling
        if cancelled:
            # snapshot verified the exact, unsent draft in the same editor.
            if self.wrote and not self.clicked and expected == self.draft:
                if not self.edit.set_text_contents(""):
                    raise Refused("无法撤回未发送的草稿。")
            raise CancelWrite
        incoming = select.select([sys.stdin.buffer], [], [], 0)[0]
        if incoming and self.report.active and self.tasks.active and self.held is None:
            # A completed model answer can cross a local status click. Keep its original ID.
            self.held = read(sys.stdin.buffer)
            if self.held.get("id") != self.tasks.active:
                raise Refused("状态查询期间的问题序号变化。")
            incoming = False
        if (not stable or not (self.tasks.active or self.report.active) or self.stopped or self.invalid or now() >= self.expires
                or now() - self.last > 4 or not self.source()
                or incoming):
            raise Refused("发送前原问题或连接已变化。")

    def complete(self, sent, reason=None):
        if sent:
            # Only an exact local echo releases this request. Never touch the fixed test marker.
            self.desktop.marker.unlink()
        if self.report.active:
            key = self.report.finish()
            reason = None
        else:
            reason = (self.tasks.skip_reason or reason) if parse(self.tasks.rows[0][1], natural=True) else None
            key = self.tasks.finish()
        if not self.tasks.active:
            self.expires = None
        self.wrote = self.clicked = self.echo = False
        self.draft = None
        emit_event("sent" if sent else "skip", id=key, **({"reason": reason} if reason and not sent else {}))

    def advance(self):
        try:
            self.step()
        except CancelWrite:
            self.complete(False)

    def recheck(self):
        if (self.connected or self.checking or self.rechecks >= len(RETRY_DELAYS) or now() < self.retry_at
                or self.chat.awake or self.tasks.rows or self.report.row or self.candidates
                or self.wrote or self.clicked or self.held is not None or now() < self.fast_until):
            return
        self.rechecks += 1
        self.checking = True
        try:
            emit_event("recheck", binding=fingerprint(self.app, self.title, self.desktop.anchor),
                       baseline=self.readable(self.items, HISTORY_LIMIT))
            check_history(self, sys.stdin.buffer, emit_event, retry=True)
            if self.rechecks < len(RETRY_DELAYS):
                self.retry_at = now() + RETRY_DELAYS[self.rechecks]
        finally:
            self.checking = False

    def step(self):
        if self.checking:
            return
        tasks = self.tasks
        fast = self.report.row or tasks.rows or self.candidates or now() < self.fast_until
        interval = 180 if fast else 450 if self.chat.awake else 900
        next_poll = now() + interval / 1000
        self.timer.start(interval)
        if now() >= self.pulse:
            emit_event("tick")
            self.pulse = now()+45
        if self.wrote and not self.clicked:
            self.unchanged(self.draft)
            return self.desktop.click(self)
        stable = self.refresh()
        if stable and self.chat.expired(now()):
            self.close_chat()
        if self.clicked:
            if stable and self.echo and self.edit.get_character_count() == 0:
                self.complete(True)
            elif now() >= self.deadline:
                raise Refused("回复没有回显。")
            return
        if self.held is not None or select.select([sys.stdin.buffer], [], [], 0)[0]:
            data = self.held if self.held is not None else read(sys.stdin.buffer)
            self.held = None
            tasks.receive(data)
            if not tasks.active:
                self.expires = None
                return
            if tasks.cancelling:
                return self.complete(False)
        if not stable:
            return
        self.recheck()
        if self.report.row and not tasks.cancelling:
            self.report.begin()
            if not self.source():
                return self.complete(False)
            self.expires = self.expires or now()+8
            emit_event("writing")
            model = self.model_status() if STATUS.fullmatch(self.report.row[1]) else None
            return self.write(self.report.render(tasks, self.chat.until, self.connected, model))
        if not self.report.row and self.chat.awake and self.candidates:
            # Explicit commands keep their priority even in a burst of unrelated messages.
            pending = self.route()
            if (pending and tasks.answer is not None and tasks.active not in tasks.before_chat
                    and parse(tasks.rows[0][1], natural=True)
                    and self.candidates.blocks(tasks.active, self.sequence - tasks.rows[0][0])):
                return
        if tasks.answer is not None:
            if tasks.cancelling or not self.source():
                return self.complete(False, "source_unverified")
            _, original, received, _ = tasks.rows[0]
            key = tasks.active if parse(original, natural=True) else None
            if key and not parse(original):
                # Only a confirmed conversational turn renews the window.
                self.chat.renew(received)
            emit_event("writing", id=key)
            if key and read(sys.stdin.buffer) != {"write": key}:
                raise Refused("问题未能安全移出补答队列。")
            return self.write(tasks.answer)
        if tasks.rows and not tasks.active:
            position, original, received, key = tasks.rows[0]
            extra = tasks.additions.get(key, [])
            question = parse(original, natural=True)
            due = (extra[-1][2] if extra else received) + (1.25 if question else .4)
            instant = now()
            if instant < due:
                if due < next_poll:
                    self.timer.start(1 + int((due - instant) * 1000))
                return
            if not self.source():
                return self.complete(False, "source_unverified")
            tasks.begin()
            self.expires = now() + 100
            if original is None or STOP.fullmatch(original) or WAKE.fullmatch(original):
                tasks.ready(greeting(self.desktop.notes/"greetings.json") if original and WAKE.fullmatch(original)
                            else farewell(original is not None, self.desktop.notes))
                return self.timer.start(1)
            last_photo = next((n for n, text, _ in reversed(extra) if text in PHOTOS), None)
            index = len(self.items)-self.sequence + (last_photo if last_photo is not None else position-1)
            photos = []
            if index > 0:
                try:
                    photos = album(self, self.items[:index], "/ask" if last_photo else question)
                except Refused:
                    photos = None
                if not self.refresh() or tasks.cancelling or not self.source():
                    return self.complete(False, "source_unverified")
            self.last = now()
            self.expires = self.last+100
            emit_event("ask", id=tasks.active,
                       details=[text for _, text, _ in extra if text not in PHOTOS],
                       photos=None if photos is None else [base64.b64encode(p).decode("ascii") for p in photos])
            self.last = now()


def login_state(A, frame):
    # Loading, offline and interactive login screens share the same small frame.
    R, S = A.Role, A.StateType
    width = A.Component.get_extents(frame, A.CoordType.SCREEN).width
    if width <= 0:
        return 11
    small = width < 420
    pending = [frame]
    waiting = 14 if small else 11
    requested = False
    for _ in range(128):
        if not pending:
            return 10 if requested else waiting
        node = pending.pop()
        if not ui.has(node, S.SHOWING, S.VISIBLE):
            continue
        role = node.get_role()
        if role in (R.FRAME, R.FILLER, R.PANEL, R.LAYERED_PANE, R.SPLIT_PANE):
            pending.extend(ui.children(node))
            continue
        if not small:
            # A populated sidebar confirms login without reading chats or authorizing a different group.
            if (role in (R.LIST, R.LIST_BOX) and node.get_name() in ("会话", "聊天", "Chats")
                    and node.get_child_count() > 0 and ui.has(frame, S.ACTIVE)):
                return 15
            continue
        if role not in (R.PUSH_BUTTON, R.LABEL, R.STATIC):
            continue
        text = " ".join((node.get_name() or "").lower().split())
        if role == R.PUSH_BUTTON:
            if not ui.has(node, S.ENABLED):
                continue
        elif re.search(r"网络|连接中|正在登录|登录中|同步中|加载中|失败|超时|"
                       r"network|connecting|logging in|syncing|loading|failed|timed out", text):
            return 14
        if (text in ("登录", "登录微信", "重新登录", "进入微信", "log in", "log in again", "log in to wechat",
                     "log in to weixin", "enter weixin", "enter wechat", "scan again", "scan to log in")
                or re.search(r"扫码|扫一扫|扫描二维码|手机.*确认|scan .*code|scan with we|confirm .*phone", text)):
            requested = True
    return waiting


def probe():
    """Return only a health code. Select the pinned row only from an empty chat."""
    app = QCoreApplication(["wx-probe"])
    desktop = None
    try:
        desktop = PrivateDesktop(False, ask=True)
        watcher = AskWatch(desktop, ui.OFFICIAL)
        return 0 if watcher.snapshot() else 13
    except Refused:
        if (Path.home()/".local/state/hermes/ask.pending").exists():
            return 12
        if desktop is None:
            return 1
        A = ui.accessibility()
        frames = [frame for client in ui.children(A.get_desktop(0))
                  if ui.OFFICIAL.samefile(f"/proc/{client.get_process_id()}/exe")
                  for frame in ui.children(client) if frame.get_role() == A.Role.FRAME
                  and ui.has(frame, A.StateType.SHOWING, A.StateType.VISIBLE)
                  and frame.get_name() in ("微信", "WeChat", "Weixin")]
        return login_state(A, frames[0]) if len(frames) == 1 else 11


def guest(simulate=False):
    app = QCoreApplication(["wx-ask"])
    watcher = None
    try:
        desktop = PrivateDesktop(simulate, ask=True)
        watcher = AskWatch(desktop, target(True, False) if simulate else ui.OFFICIAL)
        fit_history(watcher)
        watcher.run(None)
    except Exception as exc:
        event = "uncertain" if watcher and watcher.wrote else "stop"
        if (watcher and not watcher.clicked and not watcher.report.active and watcher.tasks.active
                and parse(watcher.tasks.rows[0][1], natural=True)):
            try:
                emit_event("send_guard", id=watcher.tasks.active)
            except OSError:
                pass
        try:
            if event == "stop" and isinstance(exc, Refused):
                if "历史消息" in str(exc):
                    event = "history"
                elif "群标题" in str(exc) or "窗口" in str(exc):
                    event = "window"
                elif "过期" in str(exc):
                    event = "expired"
            emit_event(event)
        except BrokenPipeError:
            pass
        return 1
    return 0
