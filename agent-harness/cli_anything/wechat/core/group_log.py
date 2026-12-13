"""Private text history for one verified group."""
from collections import deque
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import threading

from .request import LIMIT, Refused, checked, packet, revision

CONTEXT = 18
HISTORY_LIMIT = 256


def continuation(old, visible):
    """The old tail must identify exactly one boundary, even after a redraw."""
    old = list(old)
    if not old:
        return 0
    for size in range(min(len(old), len(visible)), 1, -1):
        tail = old[-size:]
        if len(set(tail)) < 2:
            break
        ends = [end for end in range(size, len(visible)+1) if visible[end-size:end] == tail]
        if ends:
            return ends[0] if len(ends) == 1 else None
    if old == visible:
        return len(visible)
    return None


def group_tag(container, binding):
    return sha256((container + binding).encode()).hexdigest()[:24]


def read_anchor(path):
    if not path.exists():
        return None
    pin = json.loads(path.read_bytes())
    if (not isinstance(pin, dict) or set(pin) != {"container", "pid", "tag"}
            or type(pin["pid"]) is not int or pin["pid"] <= 0
            or not re.fullmatch("[0-9a-f]{64}", pin["container"])
            or not re.fullmatch("[0-9a-f]{24}", pin["tag"])):
        raise Refused("原群校验记录无效。")
    return pin


def recordable(text):
    try:
        return checked(text)
    except (Refused, UnicodeError):
        return None


class GroupLog:
    def __init__(self, container, binding):
        if not re.fullmatch("[0-9a-f]{64}", binding):
            raise Refused("原群绑定无效。")
        root = Path.home() / ".local/share/wechat-hermes"
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise Refused("记录目录必须为本人私有目录。")
        tag = group_tag(container, binding)
        self.path = root / f"group-{tag}.jsonl"
        self.lock = threading.RLock()
        self.version = self.window = None
        self.reload()

    def reload(self):
        self.recent = deque((checked(r["text"]) for r in self.tail(CONTEXT)), maxlen=CONTEXT)

    def tail(self, count):
        with self.lock, self.open() as file:
            if file.seek(max(0, self.version[2] - (count+1)*(2*LIMIT+256))):
                file.readline()
            return [json.loads(line) for line in deque(file, maxlen=count)]

    def open(self):
        file = open(self.path, "a+b", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW, 0o600))
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            file.close()
            raise Refused("本地群记录权限不安全。")
        current = revision(info)
        if self.version != current:
            self.window = None
            self.version = current
        return file

    def append(self, text, source="live", *, request_id=None):
        return self._append([text], source, request_id)

    def _append(self, rows, source, request_id=None):
        if not rows:
            return
        entries = [dict(observed_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                        source=source, text=checked(text)) for text in rows]
        if source == "recovered":
            # Two identical questions can arrive in the same second, before either has a request ID.
            for entry in entries:
                entry["row_id"] = os.urandom(16).hex()
        if request_id:
            entries[0]["request_id"] = request_id
        with self.lock, self.open() as file:
            end = self.version[2] + file.write(b"\n".join(map(packet, entries)) + b"\n")
            file.flush()
            info = os.fstat(file.fileno())
            if end != info.st_size:
                self.window = None
            self.version = revision(info)
            self.recent.extend(rows)
        return entries[0]

    def boundary(self, rows):
        if self.recent:
            return continuation(self.recent, rows)
        path = self.path.with_suffix(".tail")
        if not path.exists():
            return None if any(self.path.with_suffix(".days").glob("????-??-??.json")) else 0
        try:
            data = json.loads(path.read_bytes())
            n = data["length"]
            if type(n) is not int or not 2 <= n <= CONTEXT:
                return None
            matches = [end for end in range(n, len(rows)+1)
                       if len(set(rows[end-n:end])) >= 2
                       and sha256(packet(rows[end-n:end])).hexdigest() == data["digest"]]
            return matches[0] if len(matches) == 1 else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def recover(self, rows, boundary):
        self._append(rows[boundary:], "recovered")
        return len(rows)-boundary

    def sync(self, rows):
        """Startup and redraw batches are history, never instructions."""
        if not isinstance(rows, list) or len(rows) > CONTEXT:
            raise Refused("群聊记录超出范围。")
        latest = [checked(row) for row in rows]
        with self.lock:
            old = list(self.recent)
            if not latest or any(latest == old[i:i+len(latest)] for i in range(len(old))):
                return
            if not old and any(self.path.with_suffix(".days").glob("????-??-??.json")):
                # An idle chat can still show messages already removed by retention.
                return
            # A larger viewport can expose older history above the last recorded row.
            _, n = max(((size, end) for end in range(1, len(latest)+1)
                        for size in range(1, min(end, len(old))+1)
                        if old[-size:] == latest[end-size:end]), default=(0, 0))
            self._append(latest[n:], "baseline")
