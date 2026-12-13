"""Warm reads must match a fresh scan, including after rotation or a clock change."""
from datetime import timedelta
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from cli_anything.wechat.core import group_log, memory
from cli_anything.wechat.core.request import Refused, packet
from cli_anything.wechat.tests import test_memory


class Incremental(unittest.TestCase):
    setUp = test_memory.GroupMemoryTests.setUp
    put = test_memory.GroupMemoryTests.put

    def test_cutoff_future_and_clock_rollback(self):
        step = timedelta(seconds=1)
        self.put(self.time - memory.PERIOD, "临界")
        self.put(self.time, "现在")
        self.put(self.time + step, "未来")
        self.mem.maintain(self.time, self.proc)
        for when, expected, notes in [(self.time, ["临界", "现在"], []), (self.time+step, ["现在", "未来"], ["摘要临界"]),
                                      (self.time+memory.PERIOD+step, ["未来"], ["摘要临界"]),
                                      (self.time-step, ["临界"], [])]:
            raw, points = self.mem.context(when)
            self.assertEqual((raw, [p["text"] for p in points]), (expected, notes))

    def test_batch_then_append_at_exact_budget(self):
        tail = ['有引号"\n', "末尾🙂"]
        budget = sum(len(packet(text))+1 for text in tail)
        with patch.object(memory, "CONTEXT_BYTES", budget), patch.object(group_log, "datetime") as clock:
            clock.now.return_value = self.time
            self.log.sync(["开头"])
            self.assertEqual(self.mem.context(self.time)[0], ["开头"])
            self.log.recover(["开头", "次条", tail[0]], 1)
            self.assertEqual(self.mem.context(self.time)[0], ["次条", tail[0]])
            self.log.append(tail[1])
            self.assertEqual(self.mem.context(self.time)[0], tail)
            clock.now.return_value = self.time - timedelta(seconds=1)
            self.log.append("晚到")
            self.assertEqual(self.mem.context(self.time)[0], [tail[1], "晚到"])
            self.assertEqual(self.mem.context(self.time + memory.PERIOD)[0], tail)

    def test_failed_recovery_keeps_tail_in_sync(self):
        with self.assertRaises(Refused):
            self.log.recover(["有效", None], 0)
        self.assertEqual(list(self.log.recent), [r["text"] for r in self.mem.raw()])

    def test_external_rewrite_replace_and_permissions(self):
        self.put(self.time, "甲")
        path = self.log.path
        before = path.stat()
        self.assertEqual(self.mem.context(self.time)[0], ["甲"])
        for old, new, write in [("甲", "乙", Path.write_bytes), ("乙", "丙", memory.atomic_write)]:
            write(path, path.read_bytes().replace(old.encode(), new.encode()))
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertEqual(self.mem.context(self.time)[0], [new])
        path.chmod(0o644)
        with self.assertRaises(Refused):
            self.mem.context(self.time)

    def test_prune_then_rewind_and_invalidate_day(self):
        self.put(self.time, "甲")
        self.assertEqual(self.mem.context(self.time)[0], ["甲"])
        later = self.time + memory.KEEP
        self.mem.maintain(later, self.proc)
        self.assertEqual(self.mem.context(self.time), ([], []))
        path = self.mem.day(self.time.date())[0]
        self.assertEqual(self.mem.context(later)[1][0]["text"], "摘要甲")
        memory.atomic_write(path, path.read_bytes().replace("甲".encode(), "乙".encode()))
        self.assertEqual(self.mem.context(later)[1][0]["text"], "摘要乙")
        path.chmod(0o644)
        self.assertEqual(self.mem.context(later), ([], []))
        memory.atomic_write(path, b"{")
        self.assertEqual(self.mem.context(later), ([], []))

    def test_damaged_point_does_not_hide_prior_valid_result(self):
        old = (self.time - memory.PERIOD - timedelta(seconds=1)).isoformat()
        valid = {"at": old, "text": "保留"}
        path = self.mem.day(self.time.date())[0]
        for points in ([{"at": old, "text": "\r"}, valid], [valid, {"at": self.time.isoformat()}]):
            memory.atomic_write(path, packet({"06": {"points": points}}))
            self.assertEqual(self.mem.context(self.time), ([], [valid]))
