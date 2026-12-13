from concurrent.futures import Future
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core import ask
from cli_anything.wechat.core.intent import Candidates, IntentBatch, Phase, can_follow


def immediate(fn, *args):
    result = Future()
    result.set_result(fn(*args))
    return result


class IntentTransitions(unittest.TestCase):
    def test_host_one_batch_at_a_time_and_one_selection_per_question(self):
        batch = IntentBatch(ask.parse)
        a, b = "a"*32, "b"*32
        rows = [[a, "第一问"], [b, "补充说明"]]
        self.assertIs(batch.phase, Phase.IDLE)
        with self.assertRaises(ask.Refused):
            batch.labels()
        batch.begin(rows, {}, ["第一问", "补充说明"], [])
        self.assertIs(batch.phase, Phase.WAITING)
        with self.assertRaises(ask.Refused):
            batch.begin(rows, {}, [], [])
        pool = Mock()
        pool.submit.return_value = job = Future()
        batch.submit(pool, Mock(), None, [], "")
        self.assertIsNone(batch.labels())
        job.set_result("QD")
        self.assertEqual(batch.labels(), "QD")
        self.assertIs(batch.phase, Phase.SELECTABLE)
        with self.assertRaises(ask.Refused):
            batch.select(b)
        self.assertEqual(batch.select(a)[0], "第一问")
        self.assertIs(batch.phase, Phase.IDLE)

    def test_desktop_queues_new_rows_while_waiting_and_discard_clears_both(self):
        rows = Candidates()
        rows.append((1, "第一问", 10, "a"))
        self.assertIsNone(rows.begin([], set(), 10.1, ask.parse))
        self.assertEqual(rows.begin([], set(), 11, ask.parse)["lines"], [("a", "第一问")])
        rows.append((2, "第二问", 12, "b"))
        with self.assertRaises(ask.Refused):
            rows.finish("QQ")
        self.assertTrue(rows.discard())
        self.assertFalse(rows or rows.discard())
        with self.assertRaises(ask.Refused):
            rows.finish("Q")

    def test_detail_window_includes_both_limits(self):
        self.assertTrue(can_follow(12, 25))
        for distance, age in ((0, 1), (13, 1), (1, 25.01)):
            self.assertFalse(can_follow(distance, age))


class BatchContext(unittest.TestCase):
    def run_batch(self, history, events, *decisions, allowed=True):
        proc = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
        ask.send(proc.stdout, event="ready", binding="f"*64, baseline=[], history=False, awake=True)
        for event in events:
            ask.send(proc.stdout, **event)
        proc.stdout.seek(0)

        with (patch.object(ask, "GroupLog"), patch.object(ask, "DailyMemory") as memory,
              patch.object(ask, "admitted", return_value=allowed),
              patch.object(ask, "classify", side_effect=decisions) as classify,
              patch.object(ask.ThreadPoolExecutor, "submit", side_effect=immediate),
              self.assertRaisesRegex(ask.Refused, "待接话的消息已变化")):
            memory.return_value.context.return_value = (history, [])
            ask.bridge(proc, Mock(), "test")
        self.assertEqual(classify.call_count, len(decisions))
        proc.stdin.seek(0)
        return [ask.read(proc.stdin)["labels"] for event in events if event["event"] == "labels"]

    def test_new_batch_invalidates_unselected_questions(self):
        a, b, c = "a"*32, "b"*32, "c"*32
        events = [dict(event="route", lines=[[a, "第一问"], [b, "第二问"]], parent=None),
                  dict(event="labels"), dict(event="selected", id=a),
                  dict(event="route", lines=[[c, "闲聊"]], parent=a),
                  dict(event="labels"), dict(event="selected", id=b)]
        self.assertEqual(self.run_batch(["第一问", "第二问", "闲聊"], events, "QQ", "-"), ["QQ", "-"])

    def test_missing_history_or_rate_limit_still_finishes_the_batch(self):
        a, b = "a"*32, "b"*32
        events = [dict(event="route", lines=[[a, "第一问"], [b, "第二问"]], parent=None),
                  dict(event="labels"), dict(event="selected", id=b)]
        self.assertEqual(self.run_batch(["第二问"], events), ["--"])
        self.assertEqual(self.run_batch(["第一问", "第二问"], events, allowed=False), ["--"])

    def test_selected_question_cannot_be_selected_twice(self):
        key = "a"*32
        events = [dict(event="route", lines=[[key, "提问"]], parent=None), dict(event="labels"),
                  dict(event="selected", id=key), dict(event="skip", id=key), dict(event="selected", id=key)]
        self.assertEqual(self.run_batch(["提问"], events, "Q"), ["Q"])

    def test_deferred_selection_keeps_each_question_cutoff_and_quote(self):
        base = [f"背景{i}" for i in range(18)]
        rows = ["老李明天见", "怎么选？\n引用甲的消息：方案一", "小吴来吗", "怎么选？\n引用乙的消息：方案二"]
        batch = [[str(i)*32, text] for i, text in enumerate(rows)]
        proc = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
        ask.send(proc.stdout, event="ready", binding="f"*64, baseline=base, history=False, awake=True)
        for text in rows:
            ask.send(proc.stdout, event="line", text=text)
        ask.send(proc.stdout, event="route", lines=batch, parent=None)
        ask.send(proc.stdout, event="labels")
        ask.send(proc.stdout, event="line", text="判断后的新消息")
        for key, _ in batch[1::2]:
            for event in ("selected", "ask", "sent"):
                ask.send(proc.stdout, event=event, id=key)
        ask.send(proc.stdout, event="stop")
        proc.stdout.seek(0)

        with (tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)),
              patch.object(ask.DailyMemory, "maintain"), patch.object(ask, "classify", return_value="-Q-Q") as classify,
              patch.object(ask, "generate", return_value="合成回答") as generate,
              patch.object(ask.ThreadPoolExecutor, "submit", side_effect=immediate),
              self.assertRaisesRegex(ask.Refused, "监听已停止")):
            ask.bridge(proc, Mock(), "test")
        self.assertEqual(classify.call_args.args[1][-12:], base[-12:])
        self.assertEqual(generate.call_count, 2)
        for call, cutoff, quote in zip(generate.call_args_list, (1, 3), ("方案一", "方案二")):
            history = call.args[2]
            self.assertEqual(call.args[0], "怎么选？")
            self.assertEqual(history[:-1], base + rows[:cutoff])
            self.assertTrue(history[-1].endswith(quote))
