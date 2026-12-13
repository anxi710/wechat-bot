from concurrent.futures import Future
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core import ask


class BatchContext(unittest.TestCase):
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

        def immediate(fn, *args):
            result = Future()
            result.set_result(fn(*args))
            return result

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
