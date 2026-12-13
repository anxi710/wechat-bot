"""Reconcile the host log and track the questions that are still safe to replay."""
import json
import re

from .group_log import HISTORY_LIMIT
from .jobs import MAX_PENDING
from .memory import atomic_write, digest, local_time
from .protocol import STOP, WAKE, parse, read, send, supplement
from .request import Refused, checked, packet


def reconnect(proc, log, baseline):
    if not isinstance(baseline, list) or len(baseline) > HISTORY_LIMIT:
        raise Refused("历史记录大小异常。")
    rows = [checked(text) for text in baseline]
    boundary = log.boundary(rows)
    for _ in range(32):
        if boundary is not None or len(rows) >= HISTORY_LIMIT:
            break
        send(proc.stdin, history="older")
        older = read(proc.stdout)
        chunk = older.get("rows")
        if (older.get("event") != "older" or not isinstance(chunk, list)
                or len(chunk) > HISTORY_LIMIT or type(older.get("end")) is not bool):
            raise Refused("历史记录响应异常。")
        rows = ([checked(text) for text in chunk] + rows)[-HISTORY_LIMIT:]
        boundary = log.boundary(rows)
        if older["end"]:
            break
    send(proc.stdin, history="done")
    if read(proc.stdout) != {"event": "restored"}:
        raise Refused("未回到原群底部，未写入补读内容。")
    if boundary is None:
        return "历史未接续，保留原记录，未重放旧指令", None
    count = log.recover(rows, boundary)
    if boundary == 0:
        return "已建立原群起点", []
    return (f"已接续，补入 {count} 条" if count else "历史已核对"), rows[-count:] if count else []


class Recovery:
    """Save only request fingerprints. Retire a question before permitting the first write."""
    def __init__(self, path, group):
        self.path, self.group = path, group
        self.last, self.waiting = 0, {}
        self.singles = {}
        self._resume = []
        if path and path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o077:
            try:
                data = json.loads(path.read_bytes())
                if (data["group"] == group and 0 <= local_time().timestamp()-data["last"] <= 1800
                        and isinstance(data["waiting"], dict) and len(data["waiting"]) <= MAX_PENDING
                        and all(re.fullmatch("[0-9a-f]{64}", v) for v in data["waiting"].values())):
                    # Older records were created exclusively during continuous chats.
                    self.last = data["last"] if data.get("awake", True) is True else 0
                    self.waiting = data["waiting"]
            except (KeyError, TypeError, ValueError):
                pass

    def save(self):
        if not self.path:
            return
        if self.last or self.waiting:
            atomic_write(self.path, packet(dict(group=self.group, last=self.last or local_time().timestamp(),
                                                awake=bool(self.last), waiting=self.waiting)))
        else:
            self.path.unlink(missing_ok=True)

    def chat(self, active):
        self.last = local_time().timestamp() if active else 0
        if not active:
            self.waiting.clear()
        self.save()

    def add(self, key, row, offset=0):
        tag = digest(row)
        if offset in self.singles:
            old = self.singles[offset]
            if self.waiting.get(old) != tag or (key != old and key in self.waiting):
                raise Refused("单次补答的原记录已变化。")
            del self.waiting[old]
        self.waiting[key] = tag
        if self.last:
            self.last = local_time().timestamp()
        self.save()

    def retire(self, key):
        if self.waiting.pop(key, None):
            self.save()

    def restore(self, proc, log, baseline, awake):
        detail, missing = reconnect(proc, log, baseline)
        plan = self.plan(log, missing, baseline, awake)
        send(proc.stdin, **plan)
        return detail + " · ", plan["awake"]

    def plan(self, log, missing, baseline, awake):
        self.singles.clear()
        if missing is None or any(STOP.fullmatch(t) for t in missing):
            self.chat(False)
            awake = False
            self._resume = []
        else:
            self._resume = self._pending(log, missing, baseline, awake)
            if self._resume and self.last:
                awake = True
            if awake and not self.last:
                self.chat(True)
        plan = dict(resume=self._resume, awake=awake, connected=missing is not None)
        if self.singles:
            plan["singles"] = list(self.singles)
        return plan

    def _pending(self, log, missing, baseline, awake):
        length = len(missing)
        previous = {tag: key for key, tag in self.waiting.items()}
        self.waiting.clear()
        standby = not (awake or self.last)
        if standby and not previous:
            return []
        if length > len(baseline) or (length and missing != baseline[-length:]):
            return []
        # Stop at every settled question, including repeated commands with identical text.
        if previous:
            rows = log.tail(len(baseline))
            for offset in range(length+1, min(len(baseline), len(rows))+1):
                row = rows[-offset]
                text = row["text"]
                if baseline[-offset] != text or STOP.fullmatch(text) or WAKE.fullmatch(text):
                    break
                if parse(text, standby=standby):
                    if (tag := digest(row)) in previous:
                        length = offset
                        if standby:
                            # Keep each old ID until the guest confirms its replacement.
                            self.singles[offset] = previous[tag]
                            self.waiting[previous[tag]] = tag
                    elif not supplement(text):
                        break
        tail = baseline[-length:] if length else []
        if (standby and not self.singles) or not any(parse(text) for text in tail):
            if not awake:
                self.chat(False)
            return []
        return tail

    def offset(self, data):
        offset = data.get("offset")
        if (type(offset) is not int or not 0 < offset <= len(self._resume)
                or self._resume[-offset] != data["text"] or not data.get("id")
                or (self.singles and offset not in self.singles)):
            raise Refused("补答与原群断点不符。")
        return offset

    def consume(self, history, offset):
        if history[-offset:] != self._resume[-offset:]:
            raise Refused("补答记录已改变。")
        # Invalidate this offset before another request can claim it.
        self._resume[-offset] = None
        return history[:-offset]
