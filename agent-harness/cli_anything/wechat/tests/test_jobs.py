"""Exercise cancellation at the host boundary without any live model or file access."""
from concurrent.futures import Future
from inspect import signature
import io
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core import ask


class HostJobs(unittest.TestCase):
    def replay(self, events, *, stalled=False, error="监听已停止"):
        source, target = io.BytesIO(), io.BytesIO()
        ask.send(source, event="ready", binding="c"*64, awake=True, history=False, baseline=[])
        for kind, key in events:
            data = {"text": "/ask 测试"} if kind == "line" else {}
            ask.send(source, event=kind, id=key, **data)
        ask.send(source, event="stop")
        source.seek(0)
        child = Mock(stdout=source, stdin=target)
        flags = []

        def submit(fn, *args):
            future = Future()
            if fn is ask.deliver:
                flags.append(signature(fn).bind(*args).arguments["cancel"])
                if stalled:
                    return future
            future.set_result(None)
            return future

        retired = []
        with (patch.object(ask, "GroupLog"), patch.object(ask, "DailyMemory") as memory,
              patch.object(ask, "Recovery") as recovery,
              patch.object(ask.ThreadPoolExecutor, "submit", side_effect=submit),
              self.assertRaisesRegex(ask.Refused, error)):
            memory.return_value.context.return_value = ([], [])
            recovery.return_value.retire.side_effect = lambda key: retired.append((key, target.tell()))
            ask.bridge(child, Mock(), "test")
        return flags, retired, target.getvalue()

    def test_revision_gets_a_fresh_cancel_signal_and_write_retires_before_ack(self):
        key, other = "a"*32, "b"*32
        flags, retired, output = self.replay([
            ("line", key), ("ask", key), ("cancel", key), ("ask", key), ("cancel", other),
            ("writing", key), ("sent", key)])
        self.assertEqual([event.is_set() for event in flags], [True, False])
        self.assertEqual(retired, [(key, 0)])
        self.assertEqual(ask.read(io.BytesIO(output)), {"write": key})

    def test_cancel_does_not_release_a_running_job(self):
        key, next_key = "a"*32, "b"*32
        flags, retired, output = self.replay([
            ("line", key), ("line", next_key), ("ask", key), ("cancel", key), ("ask", next_key)],
            stalled=True, error="上一个问题还未结束")
        self.assertEqual([event.is_set() for event in flags], [True])
        self.assertEqual((retired, output), ([], b""))

    def test_cannot_acknowledge_a_different_queued_question(self):
        a, b = "a"*32, "b"*32
        _, retired, output = self.replay([("line", a), ("line", b), ("ask", a), ("writing", b)],
                                         error="准备写入的问题序号不符")
        self.assertEqual((retired, output), ([], b""))

    def test_skipping_another_task_does_not_release_the_active_worker(self):
        a, b = "a"*32, "b"*32
        flags, retired, output = self.replay([
            ("line", a), ("line", b), ("ask", a), ("cancel", b), ("skip", b), ("writing", a)],
            stalled=True)
        self.assertFalse(flags[0].is_set())
        self.assertEqual(retired, [(b, 0), (a, 0)])
        self.assertEqual(ask.read(io.BytesIO(output)), {"write": a})
