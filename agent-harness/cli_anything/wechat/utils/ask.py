"""One private WeChat process, one pinned title and one model request at a time."""
from collections import deque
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

from ..core.ask import (ChatWindow, HELP, HELP_TEXT, MAX_BATCH, MAX_DETAILS, MAX_PENDING, RECALL, STATUS, STOP, WAKE,
                        farewell, greeting, parse, read, reply, send, status_reply, supplement)
from ..core.group_log import CONTEXT, HISTORY_LIMIT, group_tag, read_anchor, recordable
from ..core.identity import BOT_NAME
from ..core.request import LIMIT, Refused, checked, now
from . import wechat_backend as ui
from .private_x11 import PrivateDesktop, click_once, fit_history, server_pid, target_point, x
from .watch import FIXED, TIME_ROW, Watch, matched_end, overlap, row_keys, target
from .photo import PHOTOS, QUESTION, Pages, album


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


def gap_boundary(old, extra, current):
    """Find a unique end of the old screen in the recovered prefix."""
    return matched_end(old, extra + current[:1], len(extra)+1)


class CancelWrite(Exception):
    pass


class AskWatch(Watch):
    def __init__(self, desktop, client):
        super().__init__(bound_title(desktop, client), BOT_NAME, None, client,
                         False, False, None, sys.stderr, desktop)
        self.queue = deque()
        self.before_chat = set()
        self.candidates = deque(maxlen=MAX_BATCH)
        self.additions = {}
        self.routing = self.held = None
        self.active = self.answer = None
        self.revising = self.cancelling = False
        self.report = None
        self.reporting = self.cancel_report = False
        self.connected = True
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
                   awake=bool(self.chat.until), history=resume)
        if resume:
            self.check_history()

    def check_history(self):
        pages = None
        try:
            while True:
                request = read(sys.stdin.buffer)
                if request == {"history": "done"}:
                    break
                if request != {"history": "older"}:
                    raise Refused("历史补读请求无效。")
                if pages is None:
                    pages = Pages(self, startup=True)
                    if self.visible(pages.rows) != self.rows:
                        raise Refused("历史补读前微信视图已变化。")
                first = pages.first
                try:
                    while pages.first == first and pages.older():
                        pass
                    rows = pages.rows[:first-pages.first]
                except Refused:
                    rows = []
                emit_event("older", rows=self.readable(rows, HISTORY_LIMIT), end=not rows)
        finally:
            if pages:
                pages.restore()
        latest = self.visible(self.snapshot())
        end = overlap(self.rows, latest, allow_trim=True)
        self.last = now()
        emit_event("restored")
        plan = read(sys.stdin.buffer)
        batch = plan.get("resume")
        singles = plan.pop("singles", None)
        if (set(plan) != {"resume", "awake", "connected"} or type(plan["awake"]) is not bool
                or type(plan["connected"]) is not bool
                or (singles is not None) != (bool(batch) and not plan["awake"])
                or not isinstance(batch, list) or len(batch) > HISTORY_LIMIT):
            raise Refused("无法确认补答范围。")
        self.connected = plan["connected"]
        if not plan["awake"]:
            self.chat.update(0)
        if batch:
            self.resume(batch, end, singles=singles)

    def resume(self, batch, end, *, singles=None):
        # The host identified the gap. Independently match every visible row before enqueuing.
        rows = self.items[end-len(batch):end]
        if (len(batch) > end or len(rows) != len(batch) or not any(parse(t) for t in batch)
                or any(not self.plain(row) or row.get_name() != text or STOP.fullmatch(text)
                       for row, text in zip(rows, batch))):
            raise Refused("原群补答的消息顺序不符。")
        if singles is None:
            self.chat.accept(f"@{BOT_NAME} /chat", now())
        elif (self.chat.until or not isinstance(singles, list) or not 1 <= len(singles) <= MAX_PENDING
              or any(type(n) is not int or not 1 <= n <= len(batch) or not parse(batch[-n], standby=True)
                     for n in singles) or len(set(singles)) != len(singles)):
            raise Refused("单次补答与原群问题不符。")
        self.sequence = len(self.rows)-len(batch)
        for index, text in enumerate(batch):
            offset = len(batch)-index
            self.ingest(text, singles is None or offset in singles, recovered=offset)

    def plain(self, row):
        S = self.A.StateType
        return (row.get_role() == self.A.Role.LIST_ITEM and not row.get_description()
                and row.get_child_count() == 0 and ui.has(row, S.SHOWING, S.VISIBLE))

    def visible(self, items):
        keys = row_keys(items, self.row_key)
        self.items = [item for item, key in zip(items, keys) if not key[1]]
        return tuple(key for key in keys if not key[1])

    def backfill(self, current):
        pages = Pages(self)
        if self.visible(pages.rows) != current:
            return None
        extra = []
        try:
            while True:
                first = pages.first
                if not pages.older():
                    return None
                rows = pages.rows[:first-pages.first]
                extra[:0] = [(key, row.get_name() or "", self.plain(row))
                             for key, row in zip(row_keys(rows, self.row_key), rows) if not key[1]]
                keys = tuple(k for k, _, _ in extra)
                end = gap_boundary(self.rows, keys, current)
                if end is not None:
                    return extra[end:], max(0, end-len(extra))
        except Refused:
            return None
        finally:
            pages.restore()

    def recall_boundary(self, current):
        """A notice must replace exactly one row after a unique, unchanged prefix."""
        for i in range(2, min(len(current), len(self.rows))):
            text = self.items[i].get_name() or ""
            if not RECALL.fullmatch(text) or not recordable(text) or parse(text) or not self.plain(self.items[i]):
                continue
            prefix = current[:i]
            if len({key for key, timed in prefix if key and not timed}) < 2:
                continue
            starts = [j for j in range(len(self.rows)-i) if self.rows[j:j+i] == prefix]
            if len(starts) != 1 or any(current[j:j+i] == prefix for j in range(1, len(current)-i+1)):
                continue
            old = self.rows[starts[0]:]
            # An inserted lookalike must not make the displaced command appear new.
            if old[i][0] and old[i] not in current[i:] and old[i+1:] == current[i+1:len(old)]:
                return len(old), i, text

    def recalled(self, position, text):
        self.forget_candidates()
        if self.report and self.report[0] == position:
            if self.reporting:
                self.cancel_report = True
            else:
                self.report = None
        for slot, (pos, original, _, key) in enumerate(self.queue):
            if not original or (pos != position and not any(p == position for p, _, _ in self.additions.get(key, ()))):
                continue
            if key == self.active:
                self.cancelling = True
                emit_event("cancel", id=key)
            else:
                del self.queue[slot]
                self.additions.pop(key, None)
                emit_event("skip", id=key)
            break
        # The notice occupies an existing position, so it must not advance sequence.
        emit_event("line", text=text, id=None)

    def refresh(self, expected=""):
        current = self.visible(self.snapshot(expected))
        self.inserts.clear()
        self.dirty = False
        rebase = False
        try:
            # Qt can prune the top one layout pass after an insertion.
            n = overlap(self.rows, current, allow_trim=True)
            # A repeated tail before a notice could also be the start of the old screen.
            if (n < min(len(self.rows), len(current))
                    and any(self.rows[j:j+2] == current[:2] for j in range(len(self.rows)-n))
                    and any(RECALL.fullmatch(row.get_name() or "") for row in self.items[2:len(self.rows)])):
                raise Refused("撤回提示前的重叠不唯一。")
        except Refused:
            replacement = None if self.clicked else self.recall_boundary(current)
            if replacement:
                n, index, text = replacement
                if self.visible(self.snapshot(expected)) != current or not self.plain(self.items[index]):
                    return False
                self.recalled(self.sequence - (n-1-index), text)
                if self.wrote and not (self.reporting or self.cancelling):
                    raise
            elif self.wrote and not self.clicked:
                raise
            elif self.clicked:
                # A photo can leave only one previous row visible after our click.
                hits = [i for i, row in enumerate(self.items) if row.get_name() == self.draft]
                if (len(hits) != 1 or current[hits[0]] in self.rows
                        or self.edit.get_character_count() != 0 or not self.plain(self.items[hits[0]])):
                    return False
                n = hits[0]
                rebase = True
            else:
                # The same bound list may redraw every row. Never treat this batch as new.
                if not current or self.rebuilding is None or self.rebuilding[0] != current:
                    self.rebuilding = (current, now())
                    return False
                if now() - self.rebuilding[1] < .6:
                    return False
                recovered = None
                if not self.desktop.simulate and len(set(self.rows)) >= 2:
                    recovered = self.backfill(current)
                    if self.visible(self.snapshot()) != current:
                        self.rebuilding = None
                        return False
                if recovered is None:
                    n = len(current)
                    rebase = True
                else:
                    older, n = recovered
                    for _, text, plain in older:
                        self.ingest(text, plain)
        if rebase:
            self.forget_candidates()
            self.since_sync = self.sequence
            self.sequence += n
            # A command still visible after a redraw can retain its original context.
            visible = [item.get_name() for item in self.items]
            for slot, (_, original, received, key) in enumerate(self.queue):
                if visible.count(original) == 1 and sum(q[1] == original for q in self.queue) == 1:
                    position = self.since_sync + visible.index(original) + 1
                    self.queue[slot] = (position, original, received, key)
            emit_event("sync", baseline=self.readable(self.items[:n]))
        self.rebuilding = None
        self.rows = current
        for row in self.items[n:]:
            self.ingest(row.get_name() or "", self.plain(row))
        return True

    def forget_candidates(self):
        self.candidates.clear()
        if self.routing:
            emit_event("discard")
            self.routing = None

    def route(self):
        if not self.routing:
            rows = list(self.candidates)
            if not rows:
                return False
            if now()-rows[-1][2] < .75 and now()-rows[0][2] < 2:
                return True
            # A later explicit question starts its own batch of possible additions.
            stop = min((pos for pos, *_ in self.queue if pos > rows[0][0]), default=self.sequence+1)
            rows = [self.candidates.popleft() for row in rows if row[0] < stop]
            _, parent = max(((pos, key) for pos, text, at, key in self.queue
                             if 0 < rows[0][0]-pos <= 12 and rows[0][2]-at <= 25
                             and key not in self.before_chat and parse(text, natural=True)), default=(0, None))
            self.routing = (rows, parent)
            emit_event("route", parent=parent, lines=[(k,t) for _,t,_,k in rows])
            return True
        # The completed answer can arrive just before the requested labels. Avoid read-ahead.
        emit_event("labels")
        result = read(sys.stdin.buffer.raw)
        if "answer" in result:
            if self.held is not None or not self.active or result["id"] != self.active:
                raise Refused("判断接话期间的问题序号变化。")
            self.held = result
            result = read(sys.stdin.buffer.raw)
        labels = result["labels"]
        if labels is None:
            return True
        rows, parent = self.routing
        self.routing = None
        if not isinstance(labels, str) or len(labels) != len(rows) or set(labels)-set("QD-"):
            raise Refused("无法核对接话判断。")
        for row, label in zip(rows, labels):
            pos, text, at, key = row
            if label == "Q":
                parent = None
            if pos <= self.since_sync or now()-at >= 120 or now() >= self.chat.until:
                continue
            if label == "D" and parent:
                self.attach(text, relation=(parent, pos, at))
            elif label == "Q" and len(self.queue) < MAX_PENDING:
                emit_event("selected", id=key)
                self.queue.append(row)
                parent = key
        return bool(self.candidates)

    def attach(self, text, relation=None):
        if not self.queue or not self.chat.until:
            return False
        target, seq, instant = relation or (max(self.queue, key=lambda row: row[0])[-1], self.sequence, now())
        row = next((r for r in self.queue if r[-1] == target), None)
        if not row or target in self.before_chat:
            return False
        position, original, received, key = row
        if (not original or not (question := parse(original, natural=True)) or instant-received > 25
                or not 0 < seq-position <= 12 or (key == self.active and (self.clicked or self.wrote or self.cancelling))):
            return False
        photo = text in PHOTOS and (QUESTION.search(question) or question == "/ask")
        if not photo and not relation and not supplement(text):
            return False
        details = self.additions.setdefault(key, [])
        if len(details) >= MAX_DETAILS + 9 or (not photo and sum(t not in PHOTOS for _, t, _ in details) >= MAX_DETAILS):
            return False
        details.append((seq, text, instant))
        details.sort()
        if parse(text):
            self.chat.accept(text, now())
        if key == self.active and not self.revising:
            if self.answer is not None:
                self.active = self.expires = self.answer = None
            else:
                self.revising = True
                emit_event("cancel", id=key)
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
            if not recovered and not self.report:
                self.report = (self.sequence, text, now(), secrets.token_hex(16))
        elif self.queue and (recovered or text in PHOTOS or "@" in text or parse(text)) and self.attach(text):
            pass
        elif not self.chat.until and len(self.queue) >= MAX_PENDING and WAKE.fullmatch(text):
            emit_event("skip")
        elif self.chat.accept(text, now()):
            if STOP.fullmatch(text):
                self.close_chat(text)
            elif len(self.queue) >= MAX_PENDING:
                emit_event("skip")
            else:
                key = secrets.token_hex(16)
                self.queue.append((self.sequence, text, now(), key))
                if WAKE.fullmatch(text):
                    # A redraw or a recalled /chat can move the boundary. Keep the original IDs.
                    self.before_chat = {row[-1] for row in self.queue}
                    emit_event("chat", awake=True)
                    key = None
        elif not recovered and now() < self.chat.until and parse(text, natural=True):
            self.candidates.append((self.sequence, text, now(), secrets.token_hex(16)))
        if recovered:
            if key:
                emit_event("resume", text=text, id=key, offset=recovered)
        elif recordable(text):
            emit_event("line", text=text, id=key)

    def close_chat(self, command=None):
        self.forget_candidates()
        if not self.reporting:
            self.report = None
        elif not self.clicked:
            self.cancel_report = True
        emit_event("chat", awake=False)
        while len(self.queue) > int(bool(self.active)):
            key = self.queue.pop()[-1]
            self.additions.pop(key, None)
            emit_event("skip", id=key)
        if self.active and (self.reporting or not self.clicked):
            self.cancelling = True
            emit_event("cancel", id=self.active)
        self.queue.append((self.sequence, command, now(), secrets.token_hex(16)))

    def source(self):
        position, original, received, _ = self.report if self.reporting else self.queue[0]
        if original is None:
            return not self.chat.until and now()-received < 5 and position >= self.since_sync
        index = len(self.items) - 1 - (self.sequence - position)
        if now() - received > 120 or position <= self.since_sync:
            return False
        # Older rows can leave a small viewport while a reply is being generated.
        return index < 0 or (self.plain(self.items[index]) and self.items[index].get_name() == original)

    def unchanged(self, expected=""):
        stable = self.refresh(expected)
        cancelled = self.cancel_report if self.reporting else self.cancelling
        if cancelled:
            # snapshot verified the exact, unsent draft in the same editor.
            if self.wrote and not self.clicked and expected == self.draft:
                if not self.edit.set_text_contents(""):
                    raise Refused("无法撤回未发送的草稿。")
            raise CancelWrite
        incoming = select.select([sys.stdin.buffer], [], [], 0)[0]
        if incoming and self.reporting and self.active and self.held is None:
            # A completed model answer can cross a local status click. Keep its original ID.
            self.held = read(sys.stdin.buffer)
            if self.held.get("id") != self.active:
                raise Refused("状态查询期间的问题序号变化。")
            incoming = False
        if (not stable or not (self.active or self.reporting) or self.stopped or self.invalid or now() >= self.expires
                or now() - self.last > 4 or not self.source()
                or incoming):
            raise Refused("发送前原问题或连接已变化。")

    def complete(self, sent):
        if sent:
            # Only an exact local echo releases this request. Never touch the fixed test marker.
            self.desktop.marker.unlink()
        if self.reporting:
            key = self.report[-1]
            self.report = None
            self.reporting = self.cancel_report = False
            if not self.active:
                self.expires = None
        else:
            key = self.queue.popleft()[-1]
            self.additions.pop(key, None)
            self.active = self.expires = self.answer = None
            self.cancelling = self.revising = False
        self.wrote = self.clicked = self.echo = False
        self.draft = None
        emit_event("sent" if sent else "skip", id=key)

    def advance(self):
        try:
            self.step()
        except CancelWrite:
            self.complete(False)

    def step(self):
        fast = self.report or self.queue or self.routing or self.candidates or now() < self.fast_until
        interval = 180 if fast else 450 if self.chat.until else 900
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
            if self.echo and self.edit.get_character_count() == 0:
                self.complete(True)
            elif now() >= self.deadline:
                raise Refused("回复没有回显。")
            return
        if self.held is not None or select.select([sys.stdin.buffer], [], [], 0)[0]:
            data = self.held if self.held is not None else read(sys.stdin.buffer)
            self.held = None
            if not self.active or set(data) != {"id", "answer"} or data["id"] != self.active:
                raise Refused("模型答复与问题不符。")
            if self.revising and not self.cancelling:
                self.revising = False
                self.active = self.expires = self.answer = None
                return
            if self.cancelling or data["answer"] is None:
                return self.complete(False)
            self.answer = reply(data["answer"])
        if not stable:
            return
        if self.report and not self.cancelling:
            self.reporting = True
            if not self.source():
                return self.complete(False)
            self.expires = self.expires or now()+8
            emit_event("writing")
            if HELP.fullmatch(self.report[1]):
                return self.write(HELP_TEXT)
            busy = bool(self.active)
            waiting = sum(bool(parse(row[1], natural=True)) for row in self.queue) - int(busy)
            return self.write(reply(status_reply(self.chat.until, waiting, busy, self.connected)))
        if not self.report and self.chat.until and (self.candidates or self.routing):
            # Explicit commands keep their priority even in a burst of unrelated messages.
            pending = self.route()
            if (pending and self.answer is not None and self.active not in self.before_chat
                    and parse(self.queue[0][1], natural=True)):
                if ((self.routing and self.routing[1] == self.active)
                        or (self.candidates and self.sequence-self.queue[0][0] <= 12)):
                    return
        if self.answer is not None:
            if self.cancelling or not self.source():
                return self.complete(False)
            _, original, received, _ = self.queue[0]
            key = self.active if parse(original, natural=True) else None
            if key and not parse(original):
                # Only a confirmed conversational turn renews the window.
                self.chat.accept("/ask", received)
            emit_event("writing", id=key)
            if key and read(sys.stdin.buffer) != {"write": key}:
                raise Refused("问题未能安全移出补答队列。")
            return self.write(self.answer)
        if self.queue and not self.active:
            position, original, received, key = self.queue[0]
            extra = self.additions.get(key, [])
            question = parse(original, natural=True)
            due = (extra[-1][2] if extra else received) + (1.25 if question else .4)
            instant = now()
            if instant < due:
                if due < next_poll:
                    self.timer.start(1 + int((due - instant) * 1000))
                return
            if not self.source():
                return self.complete(False)
            self.active = key
            self.expires = now() + 100
            if original is None or STOP.fullmatch(original) or WAKE.fullmatch(original):
                self.answer = reply(greeting(self.desktop.notes/"greetings.json") if original and WAKE.fullmatch(original)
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
                if not self.refresh() or self.cancelling or not self.source():
                    return self.complete(False)
            self.last = now()
            self.expires = self.last+100
            emit_event("ask", id=self.active,
                       details=[text for _, text, _ in extra if text not in PHOTOS],
                       photos=None if photos is None else [base64.b64encode(p).decode("ascii") for p in photos])
            self.last = now()


def probe():
    """Return only a health code. Select the pinned row only from an empty chat."""
    app = QCoreApplication(["wx-probe"])
    try:
        watcher = AskWatch(PrivateDesktop(False, ask=True), ui.OFFICIAL)
        return 0 if watcher.snapshot() else 13
    except Refused:
        if (Path.home()/".local/state/hermes/ask.pending").exists():
            return 12
        A = ui.accessibility()
        for client in ui.children(A.get_desktop(0)):
            if not ui.OFFICIAL.samefile(f"/proc/{client.get_process_id()}/exe"):
                continue
            for frame in ui.children(client):
                if (frame.get_role() == A.Role.FRAME and ui.has(frame, A.StateType.SHOWING)
                        and A.Component.get_extents(frame, A.CoordType.SCREEN).width < 420):
                    return 10
        return 11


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
