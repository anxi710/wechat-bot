"""Six-hour group history and confirmed daily notes, scoped to one private log."""
from collections import defaultdict, deque
from datetime import datetime, timedelta
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import tempfile
from zoneinfo import ZoneInfo

from .draft import drafting
from .request import LIMIT, Refused, Request, checked, encode_json, now, packet, revision

ZONE = ZoneInfo("Asia/Shanghai")
PERIOD = timedelta(hours=6)
KEEP = timedelta(days=3)
CONTEXT_BYTES = 200_000


def local_time():
    return datetime.now(ZONE)


def slot(instant):
    t = instant.astimezone(ZONE)
    return t.replace(hour=t.hour//6*6, minute=0, second=0, microsecond=0)


def atomic_write(path, raw):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        source = Path(tmp.name)
        try:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(source, path)
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            source.unlink(missing_ok=True)


def batches(rows):
    batch, size = [], 0
    for row in rows:
        text = row["text"]
        while text:
            piece, text = text[:1400], text[1400:]
            entry = {"i": len(batch)+1, "text": piece}
            if size + len(packet(entry)) + 2 > LIMIT-200:
                yield batch
                batch, size = [], 0
                entry["i"] = 1
            batch.append((entry, row["observed_at"]))
            size += len(packet(entry)) + 2
    if batch:
        yield batch


def summarize(day, batch, proc):
    payload = encode_json({"date": day, "messages": [entry for entry, _ in batch]})
    req = Request(payload, "daily", now()+95)
    with drafting(req, False) as poll:
        while req.draft is None:
            if proc.poll() is not None:
                raise Refused("监听已结束。")
            poll()
    result = json.loads(req.draft)
    points = result["points"]
    if not isinstance(points, list) or not 1 <= len(points) <= 10:
        raise Refused("摘要不完整。")
    notes = []
    for point in points:
        i = point["i"]
        text = checked(point["text"])
        if type(i) is not int or not 1 <= i <= len(batch) or len(text) > 200:
            raise Refused("摘要无法对应到原消息。")
        notes.append({"at": batch[i-1][1], "text": text})
    return notes


def stamp(row):
    return datetime.fromisoformat(row["observed_at"]).astimezone(ZONE)


def by_slot(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[slot(stamp(row))].append(row)
    return grouped


def digest(rows):
    return sha256(packet(rows)).hexdigest()


def private_day(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        raise Refused("日记文件权限异常。")
    return revision(info)


def read_day(path, version):
    day = json.loads(path.read_bytes())
    if not isinstance(day, dict):
        raise Refused("日记文件不完整。")
    return day


# Retention always rereads the original. Only prompt construction uses this cache.
cached_day = lru_cache(maxsize=365)(read_day)


@lru_cache(maxsize=4096)
def note_size(at, text):
    return len(packet({"at": at, "text": checked(text)}))+1


class DailyMemory:
    def __init__(self, log):
        self.log = log
        self.directory = log.path.with_suffix(".days")
        self.directory.mkdir(mode=0o700, exist_ok=True)
        if self.directory.is_symlink() or self.directory.stat().st_mode & 0o077:
            raise Refused("日记目录必须为本人私有目录。")

    def raw(self):
        with self.log.lock, self.log.open() as file:
            file.seek(0)
            return [json.loads(line) for line in file]

    def day(self, date):
        path = self.directory / f"{date}.json"
        try:
            return path, read_day(path, private_day(path))
        except FileNotFoundError:
            return path, {}

    @staticmethod
    def valid(block, rows):
        return (isinstance(block, dict) and block.get("messages") == len(rows)
                and isinstance(block.get("points"), list) and bool(block["points"])
                and block.get("digest") == digest([rows, block["points"]]))

    def maintain(self, instant, proc):
        window = slot(instant)
        expired = {}
        for key, rows in sorted(by_slot(self.raw()).items()):
            if key >= window:
                break
            date, hour = key.date().isoformat(), f"{key.hour:02}"
            path, sections = self.day(date)
            if not self.valid(sections.get(hour), rows):
                notes = [p for batch in batches(rows) for p in summarize(date, batch, proc)]
                notes.sort(key=lambda p: p["at"])
                sections[hour] = {"messages": len(rows), "points": notes, "digest": digest([rows, notes])}
                atomic_write(path, json.dumps(sections, ensure_ascii=False, indent=2).encode()+b"\n")
                _, saved = self.day(date)
                if not self.valid(saved.get(hour), rows):
                    raise Refused("摘要未能核对，保留原文。")
            if all(stamp(row) <= instant-KEEP for row in rows):
                expired[key] = rows
        if expired:
            with self.log.lock:
                current = self.raw()
                grouped = by_slot(current)
                # Include new arrivals in the replacement and keep any changed block intact.
                safe = set()
                for key, rows in expired.items():
                    _, saved = self.day(key.date().isoformat())
                    if self.valid(saved.get(f"{key.hour:02}"), rows) and grouped[key] == rows:
                        safe.add(key)
                if safe:
                    kept = b"".join(packet(r)+b"\n" for r in current if slot(stamp(r)) not in safe)
                    if not kept:
                        # Keep one sequence fingerprint so idle groups can rejoin after raw text expires.
                        tail = [r["text"] for r in current[-6:]]
                        atomic_write(self.log.path.with_suffix(".tail"),
                                     packet({"length": len(tail), "digest": digest(tail)}))
                    atomic_write(self.log.path, kept)
                    self.log.reload()

    def recent(self, instant):
        """Reuse a verified prefix only while both file and clock advance normally."""
        cutoff = instant - PERIOD
        with self.log.lock, self.log.open() as file:
            cached = self.log.window
            self.log.window = None
            if cached and cached[0] <= instant:
                _, offset, rows, budget = cached
                while rows and rows[0][0] < cutoff:
                    budget += rows.popleft()[2]
            else:
                offset, rows, budget = 0, deque(), CONTEXT_BYTES
            file.seek(offset)
            ordered = True
            for line in file:
                row = json.loads(line)
                time = stamp(row)
                if time > instant or (rows and time < rows[-1][0]):
                    ordered = False
                if cutoff <= time <= instant:
                    size = len(packet(row["text"]))+1
                    rows.append((time, row["text"], size))
                    budget -= size
                    while budget < 0:
                        budget += rows.popleft()[2]
            if ordered:
                self.log.window = instant, file.tell(), rows, budget
            return [t for _, t, _ in rows], budget

    def context(self, instant):
        cutoff = instant - PERIOD
        raw, budget = self.recent(instant)
        notes = []
        for path in sorted(self.directory.glob("????-??-??.json"), reverse=True):
            try:
                day = cached_day(path, private_day(path))
                for hour in sorted(day, reverse=True):
                    for p in reversed(day[hour]["points"]):
                        if datetime.fromisoformat(p["at"]) >= cutoff:
                            continue
                        budget -= note_size(p["at"], p["text"])
                        if budget < 0:
                            return raw, notes[::-1]
                        notes.append({"at": p["at"], "text": p["text"]})
            except (OSError, ValueError, KeyError, TypeError, Refused):
                # A damaged archive cannot authorize cleanup or stop live replies.
                continue
        return raw, notes[::-1]
