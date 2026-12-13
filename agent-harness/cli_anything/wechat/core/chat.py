"""Guest chat deadlines and host context for a single conversation."""
from enum import Enum, auto

from .identity import DISPLAY
from .protocol import STOP, WAKE, parse
from .request import now

CHAT_SECONDS = 300


class Action(Enum):
    WAKE = auto()
    ASK = auto()
    STOP = auto()
    SKIP = auto()


class ChatWindow:
    def __init__(self, path=None):
        self.path = path
        self.until = 0
        if path and path.exists():
            saved = float(path.read_text() or 0)
            if 0 < saved-now() <= CHAT_SECONDS:
                self.until = saved

    @property
    def awake(self):
        # Expiry is settled once, when the desktop can also queue the farewell.
        return bool(self.until)

    def active_at(self, instant):
        return instant < self.until

    def update(self, until):
        self.until = until
        if self.path:
            self.path.write_text(str(until))

    def expired(self, instant):
        if not self.awake or self.active_at(instant):
            return False
        self.update(0)
        return True

    def wake(self, instant):
        if not self.active_at(instant):
            self.update(instant + CHAT_SECONDS)

    def renew(self, instant):
        # An inferred turn can finish after a newer command extended the deadline.
        if self.active_at(instant):
            self.update(max(self.until, instant + CHAT_SECONDS))

    def accept(self, text, instant):
        return self.transition(text, instant) is not None

    def transition(self, text, instant, *, full=False):
        if not self.active_at(instant):
            if WAKE.fullmatch(text):
                if full and not self.awake:
                    return Action.SKIP
                self.wake(instant)
                return Action.SKIP if full else Action.WAKE
            if not parse(text, standby=True):
                return None
        elif STOP.fullmatch(text):
            self.update(0)
            return Action.STOP
        elif parse(text):
            # An explicit question renews an active chat even if the queue is full.
            self.renew(instant)
        else:
            return None
        return Action.SKIP if full else Action.ASK


class ChatSession:
    """Host context. A late worker keeps its old session after a stop or wake."""

    def __init__(self, awake):
        self.awake = bool(awake)
        self.topic = ""
        self._draft = self._answer = self._question = None
        self._expires = 0

    @property
    def status(self):
        return "就绪" if self.awake else "待唤醒"

    def standby_topic(self, history):
        # Take the snapshot on arrival, before a queued answer can change the subject.
        if (self.awake or not self.topic or now() >= self._expires or len(history) < 2
                or history[-1] != self._answer or parse(history[-2], standby=True) != self._question):
            return ""
        return self.topic if self.mark_answer(history) else ""

    def stage(self, key, answer, searched, question=None):
        self._draft = key, answer, searched, question

    def confirm(self, key):
        # Only a matching echo can make a draft available to follow-up questions.
        if self._draft and self._draft[0] == key and self._draft[1]:
            _, self._answer, searched, self._question = self._draft
            self._draft = None
            if not self.awake:
                self.topic = ""
                self._expires = now() + CHAT_SECONDS
            if searched:
                self.topic = searched[-1]

    def mark_answer(self, context):
        if self._answer and context.count(self._answer) == 1:
            context[context.index(self._answer)] = f"{DISPLAY} 上次已确认的回答：" + self._answer
            return True
        return False
