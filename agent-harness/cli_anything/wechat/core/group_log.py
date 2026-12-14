"""Private text history for one verified group."""
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import threading

from .memory import atomic_write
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


def make_entries(rows, source):
    records = [dict(observed_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                    source=source, text=checked(text)) for text in rows]
    if source == "recovered":
        # Identical questions can arrive in the same second before either has a request ID.
        for record in records:
            record["row_id"] = os.urandom(16).hex()
    return records


@dataclass(frozen=True, repr=False)
class HistoryGap:
    version: tuple
    marker: tuple
    cut: int
    before: list
    after: list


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
        self.gap = self.path.with_suffix(".gap")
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
        records = make_entries(rows, source)
        if request_id:
            records[0]["request_id"] = request_id
        with self.lock, self.open() as file:
            end = self.version[2] + file.write(b"\n".join(map(packet, records)) + b"\n")
            file.flush()
            info = os.fstat(file.fileno())
            if end != info.st_size:
                self.window = None
            self.version = revision(info)
            self.recent.extend(rows)
        return records[0]

    def boundary(self, rows):
        if self.recent:
            return continuation(self.recent, rows)
        return self.expired_boundary(rows)

    def expired_boundary(self, rows):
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

    def defer(self):
        """Locate the original cut after appends and retention, without copying chat text."""
        with self.lock, self.open() as file:
            if self.gap.exists():
                return
            file.seek(0)
            at = self.tail(1)[0]["observed_at"] if self.recent else None
            ordinal = sum(json.loads(line)["observed_at"] == at for line in file) if at else 0
            atomic_write(self.gap, packet(dict(group=self.path.stem, at=at, ordinal=ordinal)))

    def pending(self):
        with self.lock, self.open() as file:
            try:
                info = self.gap.lstat()
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_mode & 0o077 or info.st_nlink != 1):
                    return None
                mark = json.loads(self.gap.read_bytes())
                at, ordinal = mark["at"], mark["ordinal"]
                if (mark["group"] != self.path.stem or type(ordinal) is not int
                        or not (at is None and ordinal == 0 or isinstance(at, str) and ordinal > 0)):
                    return None
            except (OSError, KeyError, TypeError, ValueError):
                return None
            file.seek(0)
            before, after = deque(maxlen=CONTEXT), []
            cut = 0
            for line in file:
                row = json.loads(line)
                if ordinal:
                    # Retention removes whole time slots, never part of a single second.
                    ordinal -= row["observed_at"] == at
                    cut += 1
                    before.append(row["text"])
                else:
                    after.append(row["text"])
                if len(after) >= HISTORY_LIMIT:
                    return None
            if not ordinal:
                return HistoryGap(self.version, revision(info), cut, list(before), after)

    def repair(self, gap, missing, newer):
        with self.lock, self.open() as file:
            if (gap.version != self.version or not self.gap.exists()
                    or revision(self.gap.lstat()) != gap.marker):
                return False
            if missing or newer:
                file.seek(0)
                lines = file.readlines()
                lines[gap.cut:gap.cut] = [packet(row)+b"\n" for row in make_entries(missing, "recovered")]
                lines.extend(packet(row)+b"\n" for row in make_entries(newer, "recovered"))
                if revision(self.path.lstat()) != gap.version:
                    return False
                atomic_write(self.path, b"".join(lines))
                self.reload()
            self.gap.unlink()
            return True

    def sync(self, rows):
        """Startup and redraw batches are history, never instructions."""
        if not isinstance(rows, list) or len(rows) > CONTEXT:
            raise Refused("群聊记录超出范围。")
        latest = [checked(row) for row in rows]
        with self.lock:
            old = list(self.recent)
            if self.gap.exists() or not latest or any(latest == old[i:i+len(latest)] for i in range(len(old))):
                return
            if not old and any(self.path.with_suffix(".days").glob("????-??-??.json")):
                # An idle chat can still show messages already removed by retention.
                return
            # A larger viewport can expose older history above the last recorded row.
            _, n = max(((size, end) for end in range(1, len(latest)+1)
                        for size in range(1, min(end, len(old))+1)
                        if old[-size:] == latest[end-size:end]), default=(0, 0))
            self._append(latest[n:], "baseline")
