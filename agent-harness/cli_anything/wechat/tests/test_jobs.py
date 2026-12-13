"""Exercise host queue admission and cancellation without any live model or file access."""
from concurrent.futures import Future
from inspect import signature
import io
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core import ask
from cli_anything.wechat.core.jobs import MAX_PENDING


class HostJobs(unittest.TestCase):
    def replay(self, events, *, history=(), stalled=False, error="监听已停止"):
        source, target = io.BytesIO(), io.BytesIO()
        ask.send(source, event="ready", binding="c"*64, awake=True, history=False, baseline=[])
        for event in events:
            if isinstance(event, dict):
                ask.send(source, **event)
                continue
            kind, key = event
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
            future.set_result("Q" if fn is ask.classify else None)
            return future

        retired = []
        with (patch.object(ask, "GroupLog"), patch.object(ask, "DailyMemory") as memory,
              patch.object(ask, "Recovery") as recovery,
              patch.object(ask.ThreadPoolExecutor, "submit", side_effect=submit),
              self.assertRaisesRegex(ask.Refused, error)):
            memory.return_value.context.return_value = (list(history), [])
            self.recovery = recovery.return_value
            self.recovery.offset.return_value = 1
            self.recovery.retire.side_effect = lambda key: retired.append((key, target.tell()))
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

    def test_duplicate_line_cannot_register_the_same_id_twice(self):
        key = "a"*32
        self.replay([("line", key), ("line", key)], error="原群问题序号或正文不符")
        self.recovery.add.assert_called_once()

    def test_line_claiming_a_candidate_id_blocks_selection_before_consumption(self):
        key, text = "a"*32, "几点出发？"
        route = dict(event="route", lines=[[key, text]], parent=None)
        with patch.object(ask.IntentBatch, "select") as select:
            _, _, output = self.replay([route, ("labels", None), ("line", key), ("selected", key)],
                                       history=[text], error="待接话的消息已变化")
        self.assertEqual(ask.read(io.BytesIO(output)), {"labels": "Q"})
        select.assert_not_called()

    def test_full_queue_rejects_resume_before_consuming_offset(self):
        pending = [("line", f"{i:032x}") for i in range(MAX_PENDING)]
        resume = dict(event="resume", id="f"*32, text="/ask 补答", offset=1)
        self.replay(pending + [resume], error="原群问题序号或正文不符")
        self.assertEqual(self.recovery.add.call_count, MAX_PENDING)
        self.recovery.consume.assert_not_called()

    def test_ask_checks_id_then_details_before_reporting_a_bad_album(self):
        key = "a"*32
        invalid = dict(event="ask", id="b"*32, details=None, photos=None)
        self.assertEqual(self.replay([("line", key), invalid], error="待答的问题序号不符"),
                         ([], [], b""))
        for details in (None, ["只看周末"] * 7, ["只看周末", "/ask 另一个问题"], ["/stop"]):
            with self.subTest(details=details):
                request = dict(invalid, id=key, details=details)
                self.assertEqual(self.replay([("line", key), request], error="问题补充不符合要求"),
                                 ([], [], b""))

    def test_invalid_photos_use_only_the_local_reply_and_respect_rate_limits(self):
        key = "a"*32
        request = dict(event="ask", id=key, photos=["!"])
        flags, retired, output = self.replay([("line", key)] + [request] * 11)
        self.assertFalse(flags or retired)
        stream = io.BytesIO(output)
        for _ in range(10):
            response = ask.read(stream)
            self.assertEqual(response["id"], key)
            self.assertIn("没能完整读到", response["answer"])
        self.assertEqual(ask.read(stream), {"id": key, "answer": None})
        self.assertFalse(stream.read())

    def test_terminal_events_abort_before_the_next_request(self):
        key = "a"*32
        for kind, error in (("uncertain", "发送状态不明"), ("window", "群标题"),
                            ("history", "无法确认原群消息"), ("expired", "等待超时"),
                            ("unknown", "监听数据格式不符")):
            with self.subTest(kind=kind):
                events = [("line", key), dict(event=kind), ("ask", key)]
                self.assertEqual(self.replay(events, error=error), ([], [], b""))
