"""Host-side question snapshots and the single cancellable answer job."""
from dataclasses import dataclass
from threading import Event

from .chat import ChatSession
from .request import Refused

MAX_PENDING = 10


@dataclass(frozen=True, slots=True, repr=False)
class Question:
    text: str
    history: list
    memories: list
    session: ChatSession
    recovered: bool = False
    inferred: bool = False


class AnswerJobs:
    def __init__(self):
        self.pending = {}
        self._running = self._future = self._cancel = None

    def can_add(self, key):
        return key not in self.pending and len(self.pending) < MAX_PENDING

    def begin(self, key):
        if self._future is not None and not self._future.done():
            raise Refused("上一个问题还未结束。")
        if key not in self.pending:
            raise Refused("待答的问题序号不符。")
        # A revision reuses the question ID but never the old cancellation event.
        self._running = key
        self._cancel = Event()
        self._future = None
        return self.pending[key]

    def submit(self, pool, deliver, proc, limited, photos, details):
        key = self._running
        self._future = pool.submit(deliver, proc, key, self.pending[key], limited, photos, self._cancel, details)

    def cancel(self, key):
        if self._running is not None and key == self._running:
            self._cancel.set()

    def require_write(self, key):
        if key != self._running or key not in self.pending:
            raise Refused("准备写入的问题序号不符。")

    def finish(self, key):
        # A worker can still be returning its result. Only begin() replaces its cancel signal.
        self.pending.pop(key, None)

    @property
    def busy(self):
        return self._running in self.pending and self._future is not None and not self._future.done()
