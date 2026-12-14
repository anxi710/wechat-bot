"""Reconcile the host log and track the questions that are still safe to replay."""
import json
import re

from .group_log import HISTORY_LIMIT
from .jobs import MAX_PENDING
from .memory import atomic_write, digest, local_time
from .protocol import STOP, WAKE, parse, read, send, supplement
from .request import Refused, checked, packet


RETRY_DELAYS = (10, 30, 90)


def unique_start(rows, anchor):
    if len(set(anchor)) < 2:
        return None
    hits = [i for i in range(len(rows)-len(anchor)+1) if rows[i:i+len(anchor)] == anchor]
    return hits[0] if len(hits) == 1 else None


def late_join(log, gap, rows):
    if gap.before:
        start = unique_start(rows, gap.before)
        if start is None:
            return None
        left = start + len(gap.before)
    else:
        left = log.expired_boundary(rows)
        if not left:
            return None
    if not gap.after:
        return rows[left:], []
    right = unique_start(rows, gap.after)
    if right is None or right < left:
        return None
    return rows[left:right], rows[right+len(gap.after):]


def reconnect(proc, log, baseline):
    if not isinstance(baseline, list) or len(baseline) > HISTORY_LIMIT:
        raise Refused("历史记录大小异常。")
    rows = [checked(text) for text in baseline]
    pending = log.gap.exists()
    gap = log.pending() if pending else None

    def match():
        if pending:
            return late_join(log, gap, rows) if gap else None
        return log.boundary(rows)

    boundary = match()
    for _ in range(32):
        if boundary is not None or len(rows) >= HISTORY_LIMIT or (pending and not gap):
            break
        send(proc.stdin, history="older")
        older = read(proc.stdout)
        chunk = older.get("rows")
        if (older.get("event") != "older" or not isinstance(chunk, list)
                or len(chunk) > HISTORY_LIMIT or type(older.get("end")) is not bool):
            raise Refused("历史记录响应异常。")
        rows = ([checked(text) for text in chunk] + rows)[-HISTORY_LIMIT:]
        boundary = match()
        if older["end"]:
            break
    send(proc.stdin, history="done")
    if read(proc.stdout) != {"event": "restored"}:
        raise Refused("未回到原群底部，未写入补读内容。")
    if boundary is None or (pending and not log.repair(gap, *boundary)):
        log.defer()
        return "历史未接续，保留原记录，未重放旧指令", None
    if pending:
        missing, newer = boundary
        # A replay can only end at a known live row, never inside a late import.
        eligible = [] if gap.after and log.tail(1)[0]["source"] == "live" else None
        return f"历史已接续，补入 {len(missing)+len(newer)} 条，未重放旧指令", eligible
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
        self._interrupted = None
        if path and path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o077:
            try:
                data = json.loads(path.read_bytes())
                if (data["group"] == group and 0 <= local_time().timestamp()-data["last"] <= 1800
                        and isinstance(data["waiting"], dict) and len(data["waiting"]) <= MAX_PENDING
                        and all(re.fullmatch("[0-9a-f]{64}", v) for v in data["waiting"].values())):
                    # Older records were created exclusively during continuous chats.
                    self.last = data["last"] if data.get("awake", True) is True else 0
                    self.waiting = data["waiting"]
                    self._interrupted = data.get("handoff")
            except (KeyError, TypeError, ValueError):
                pass

    def save(self, *, handoff=None):
        if not self.path:
            return
        if self.last or self.waiting:
            state = dict(group=self.group, last=self.last or local_time().timestamp(),
                         awake=bool(self.last), waiting=self.waiting)
            if handoff:
                state["handoff"] = handoff
            atomic_write(self.path, packet(state))
        else:
            self.path.unlink(missing_ok=True)

    def chat(self, active):
        self.last = local_time().timestamp() if active else 0
        if not active:
            self.waiting.clear()
            self.singles.clear()
            self._resume = []
            self._interrupted = None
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
        # Active replays replace the whole checkpoint together, after the guest finishes.
        # Standby singles retain their original IDs until individually claimed.
        if not offset or self.singles:
            self.save()

    def retire(self, key):
        if self.waiting.pop(key, None):
            self.save()

    def restore(self, proc, log, baseline, awake):
        detail, missing = reconnect(proc, log, baseline)
        if missing is not None and self._interrupted is not None:
            missing = self._restore_handoff(log, baseline, missing)
            if missing is None:
                detail = "补答交接未能核对，未重放旧指令"
        self._interrupted = None
        plan = self.plan(log, missing, baseline, awake)
        plan["connected"] = not log.gap.exists()
        send(proc.stdin, **plan)
        return detail + " · ", plan["awake"]

    def _restore_handoff(self, log, baseline, missing):
        saved = self._interrupted
        length = saved.get("length") if isinstance(saved, dict) else None
        if not self.last or type(length) is not int or not 0 < length <= len(baseline)-len(missing):
            return None
        total = length + len(missing)
        rows = log.tail(total)
        if (digest(rows[:length]) != saved.get("digest")
                or [row["text"] for row in rows] != baseline[-total:]):
            return None
        return baseline[-total:]

    def resumed(self):
        if not self._resume:
            raise Refused("没有待交接的补答。")
        if not self.singles:
            self.save()
        self._resume = []
        self.singles.clear()

    def plan(self, log, missing, baseline, awake):
        self.singles.clear()
        if missing is None or any(STOP.fullmatch(t) for t in missing):
            self.chat(False)
            awake = False
        else:
            self._resume = self._pending(log, missing, baseline, awake)
            if self._resume and self.last:
                awake = True
            if awake and self._resume:
                rows = log.tail(len(self._resume))
                if [row["text"] for row in rows] != self._resume:
                    raise Refused("补答记录已改变。")
                # The log already includes this gap. Save its exact extent before sending it.
                self.last = self.last or local_time().timestamp()
                self.save(handoff={"length": len(rows), "digest": digest(rows)})
            elif awake and not self.last:
                self.chat(True)
        plan = dict(resume=self._resume, awake=awake, connected=missing is not None)
        if self.singles:
            plan["singles"] = list(self.singles)
        return plan

    def _pending(self, log, missing, baseline, awake):
        length = len(missing)
        previous = {tag: key for key, tag in self.waiting.items()}
        if len(previous) != len(self.waiting):
            previous.clear()
        self.waiting.clear()
        standby = not (awake or self.last)
        if standby and not previous:
            return []
        if length > len(baseline) or (length and missing != baseline[-length:]):
            return []
        # Stop at every settled question, including repeated commands with identical text.
        if previous:
            rows = log.tail(HISTORY_LIMIT)
            for offset in range(length+1, min(len(baseline), len(rows))+1):
                row = rows[-offset]
                text = row["text"]
                if baseline[-offset] != text or STOP.fullmatch(text):
                    break
                # Offline rows never open a standby chat or own an accepted single.
                if standby and row.get("source") == "recovered":
                    continue
                if WAKE.fullmatch(text):
                    break
                if parse(text, standby=standby):
                    if (tag := digest(row)) in previous:
                        # Legacy rows without a unique ID can share a fingerprint.
                        if rows.count(row) != 1:
                            break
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
