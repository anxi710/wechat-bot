"""Natural conversation batches. Neither side needs access to the pipe or desktop."""
from collections import deque
from enum import Enum, auto
import re
from threading import Event

from .request import Refused

MAX_BATCH = 32
MAX_DETAIL_DISTANCE = 12
MAX_DETAIL_AGE = 25


def can_follow(distance, age):
    return 0 < distance <= MAX_DETAIL_DISTANCE and age <= MAX_DETAIL_AGE


def valid_labels(labels, size):
    return isinstance(labels, str) and len(labels) == size and set(labels) <= set("QD-")


class Phase(Enum):
    IDLE = auto()
    WAITING = auto()
    SELECTABLE = auto()


class IntentBatch:
    """Host: route -> wait for labels -> select each question at most once."""

    def __init__(self, parse):
        self.parse = parse
        self._decision = None
        self.discard()

    @property
    def busy(self):
        return self._decision is not None and not self._decision.done()

    def discard(self):
        if self._decision is not None:
            self._cancel.set()
        self._decision = None
        self._rows = []
        self._picks = {}
        self.phase = Phase.IDLE

    def begin(self, rows, pending, history, memories):
        if (self.phase is Phase.WAITING or not isinstance(rows, list) or not 1 <= len(rows) <= MAX_BATCH
                or not all(isinstance(row, list) and len(row) == 2 and all(isinstance(v, str) for v in row)
                           for row in rows)):
            raise Refused("会话判断批次无效。")
        # A new batch supersedes unclaimed questions that expired on the desktop.
        self.discard()
        self.phase = Phase.WAITING
        self._rows = rows
        end = len(history)
        for key, text in reversed(rows):
            question = self.parse(text, natural=True)
            if (not question or self.parse(text) or not re.fullmatch("[0-9a-f]{32}", key)
                    or key in pending or key in self._picks):
                raise Refused("候选消息格式不符。")
            while end and history[end-1] != text:
                end -= 1
            if not end:
                return None
            end -= 1
            self._picks[key] = (question, text, history, end, memories)
        return history[max(0, end-12):end]

    def submit(self, pool, classify, proc, context, parent):
        if self.phase is not Phase.WAITING or self._decision is not None or len(self._picks) != len(self._rows):
            raise Refused("会话判断批次无效。")
        self._cancel = Event()
        self._decision = pool.submit(classify, proc, context, parent, [t for _, t in self._rows], self._cancel)

    def labels(self):
        if self.phase is not Phase.WAITING:
            raise Refused("没有待判断的会话。")
        if self._decision is not None and not self._decision.done():
            return None
        # Missing history and rate limits still require one label per row.
        labels = self._decision.result() if self._decision is not None else "-" * len(self._rows)
        if not valid_labels(labels, len(self._rows)):
            raise Refused("无法核对接话判断。")
        self._picks = {k: self._picks[k] for (k, _), label in zip(self._rows, labels) if label == "Q"}
        self._decision = None
        self._rows = []
        self.phase = Phase.SELECTABLE if self._picks else Phase.IDLE
        return labels

    def select(self, key):
        if self.phase is not Phase.SELECTABLE or key not in self._picks:
            raise Refused("待接话的消息已变化。")
        question, text, history, end, memories = self._picks.pop(key)
        if not self._picks:
            self.phase = Phase.IDLE
        # Keep one shared history until the desktop claims a question.
        return question, text, history[:end], memories


class Candidates:
    """Desktop: collect new rows while an earlier batch awaits labels."""

    def __init__(self):
        self._queued = deque(maxlen=MAX_BATCH)
        self._waiting = []
        self._parent = None

    def __bool__(self):
        return bool(self._queued or self._waiting)

    @property
    def waiting(self):
        return bool(self._waiting)

    def append(self, row):
        self._queued.append(row)

    def discard(self):
        notify = self.waiting
        self._queued.clear()
        self._waiting, self._parent = [], None
        return notify

    def begin(self, queue, excluded, instant, parse):
        if self.waiting or not self._queued:
            return None
        first, _, at, _ = self._queued[0]
        if instant - self._queued[-1][2] < .75 and instant - at < 2:
            return None
        # Do not attach a detail across an explicit question.
        stop = min((pos for pos, *_ in queue if pos > first), default=self._queued[-1][0]+1)
        while self._queued and self._queued[0][0] < stop:
            self._waiting.append(self._queued.popleft())
        _, self._parent = max(((pos, key) for pos, text, received, key in queue
                               if can_follow(first - pos, at - received)
                               and key not in excluded and parse(text, natural=True)), default=(0, None))
        return dict(parent=self._parent, lines=[(k, t) for _, t, _, k in self._waiting])

    def finish(self, labels):
        if not self.waiting or not valid_labels(labels, len(self._waiting)):
            raise Refused("无法核对接话判断。")
        rows, parent = self._waiting, self._parent
        self._waiting, self._parent = [], None
        return parent, zip(rows, labels)

    def blocks(self, active, distance):
        return (self.waiting and self._parent == active) or (bool(self._queued) and distance <= MAX_DETAIL_DISTANCE)
