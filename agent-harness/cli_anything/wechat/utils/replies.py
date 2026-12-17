"""A FIFO for questions and an independent slot for local help and status replies."""
from collections import deque
from enum import Enum, auto
from itertools import islice
import secrets

from ..core.jobs import MAX_PENDING
from ..core.harness import HARNESS
from ..core.protocol import HELP, MAX_DETAILS, MAX_PHOTOS, MODEL_STATUS, PHOTOS, parse, reply, supplement
from ..core.intent import can_follow
from ..core.request import Refused
from ..core.voice import HELP_TEXT, status_reply
from .photo import QUESTION


class ReportPhase(Enum):
    IDLE = auto()
    QUEUED = auto()
    WRITING = auto()
    CANCELLING = auto()


class LocalReport:
    def __init__(self):
        self.row = None
        self.phase = ReportPhase.IDLE

    @property
    def active(self):
        return self.phase in (ReportPhase.WRITING, ReportPhase.CANCELLING)

    @property
    def cancelling(self):
        return self.phase is ReportPhase.CANCELLING

    def queue(self, position, text, instant):
        if self.phase is ReportPhase.IDLE:
            self.row = (position, text, instant, secrets.token_hex(16))
            self.phase = ReportPhase.QUEUED

    def begin(self):
        self.phase = ReportPhase.WRITING

    def cancel(self, *, position=None, clicked=False):
        if not self.row or (position is not None and self.row[0] != position):
            return
        if not self.active:
            self.finish()
        elif not clicked:
            # The editor still belongs to this report until its draft is cleared.
            self.phase = ReportPhase.CANCELLING

    def finish(self):
        key = self.row[-1]
        self.row = None
        self.phase = ReportPhase.IDLE
        return key

    def render(self, tasks, until, connected, model=None):
        if HELP.fullmatch(self.row[1]):
            return HELP_TEXT
        line = status_reply(until, tasks.waiting, tasks.busy, connected)
        if model is not None:
            line += f" 模型 {HARNESS} · {MODEL_STATUS[model]}。"
        return reply(line)


class Phase(Enum):
    IDLE = auto()
    WAITING = auto()
    READY = auto()
    REVISING = auto()
    CANCELLING = auto()


class ReplyQueue:
    def __init__(self, emit):
        self.emit = emit
        self.rows = deque()
        self.additions = {}
        self.before_chat = set()
        self._reset()

    def _reset(self):
        self.phase = Phase.IDLE
        self.answer = None
        self.skip_reason = None

    @property
    def active(self):
        return None if self.phase is Phase.IDLE else self.rows[0][-1]

    @property
    def cancelling(self):
        return self.phase is Phase.CANCELLING

    @property
    def full(self):
        return len(self.rows) >= MAX_PENDING

    @property
    def busy(self):
        return bool(self.active and parse(self.rows[0][1], natural=True))

    @property
    def waiting(self):
        start = int(bool(self.active))
        return sum(bool(parse(row[1], natural=True)) for row in islice(self.rows, start, None))

    def append(self, row, *, wake=False):
        self.rows.append(row)
        if wake:
            # Message positions can change after a redraw. The original IDs are stable.
            self.before_chat = {key for *_, key in self.rows}

    def rebase(self, visible, offset):
        for slot, (start, text, received, key) in enumerate(self.rows):
            if visible.count(text) != 1 or sum(row[1] == text for row in self.rows) != 1:
                continue
            index = visible.index(text)
            details = [(index + pos - start, t, at) for pos, t, at in self.additions.get(key, ())]
            # Keep the old, invalid position unless the question and its details moved together.
            if any(i >= len(visible) or visible[i] != detail for i, detail, _ in details):
                continue
            # Album selection walks backwards. A new neighbor must not join a known photo group.
            photos = {i for i, t, _ in details if t in PHOTOS}
            if any(visible[i-1] in PHOTOS and i-1 not in photos for i in photos):
                continue
            self.rows[slot] = (offset + index + 1, text, received, key)
            if details:
                self.additions[key] = [(offset + i + 1, t, at) for i, t, at in details]

    def begin(self):
        if not self.rows or self.phase is not Phase.IDLE:
            raise Refused("无法启动队首任务。")
        self.phase = Phase.WAITING
        return self.active

    def ready(self, text):
        self.answer = reply(text)
        self.phase = Phase.READY

    def receive(self, data):
        if not self.active or set(data) != {"id", "answer"} or data["id"] != self.active:
            raise Refused("模型答复与问题不符。")
        if self.phase is Phase.REVISING:
            # Drain even a null answer before reusing this ID for a revised question.
            self._reset()
        elif self.cancelling or data["answer"] is None:
            self.phase = Phase.CANCELLING
        else:
            self.ready(data["answer"])

    def attach(self, text, position, instant, relation, writing):
        if not self.rows:
            return False
        # A late intent decision can put an earlier question at the tail.
        key, position, instant = relation or (max(self.rows, key=lambda row: row[0])[-1], position, instant)
        row = next((row for row in self.rows if row[-1] == key), None)
        if not row or key in self.before_chat:
            return False
        start, original, received, _ = row
        if (not original or not (question := parse(original, natural=True))
                or not can_follow(position - start, instant - received)
                or (key == self.active and (writing or self.cancelling))):
            return False
        photo = text in PHOTOS and (QUESTION.search(question) or question == "/ask")
        if not photo and not relation and not supplement(text):
            return False
        details = self.additions.setdefault(key, [])
        if (len(details) >= MAX_DETAILS + MAX_PHOTOS
                or (not photo and sum(t not in PHOTOS for _, t, _ in details) >= MAX_DETAILS)):
            return False
        details.append((position, text, instant))
        details.sort()
        if key == self.active:
            if self.phase is Phase.READY:
                self._reset()
            elif self.phase is Phase.WAITING:
                self.phase = Phase.REVISING
                self.emit("cancel", id=key)
        return True

    def _cancel(self, reason):
        self.skip_reason = reason
        self.phase = Phase.CANCELLING
        self.emit("cancel", id=self.active)

    def _skip(self, row, reason):
        _, original, _, key = row
        self.additions.pop(key, None)
        self.emit("skip", id=key, **({"reason": reason} if parse(original, natural=True) else {}))

    def recall(self, position):
        for slot, row in enumerate(self.rows):
            pos, original, _, key = row
            if not original or (pos != position and not any(p == position for p, _, _ in self.additions.get(key, ()))):
                continue
            if key == self.active:
                self._cancel("recalled")
            else:
                del self.rows[slot]
                self._skip(row, "recalled")
            break

    def stop(self, *, clicked):
        while len(self.rows) > int(bool(self.active)):
            self._skip(self.rows.pop(), "cancelled")
        if self.active and not clicked:
            self._cancel("cancelled")

    def finish(self):
        key = self.rows.popleft()[-1]
        self.additions.pop(key, None)
        self._reset()
        return key
