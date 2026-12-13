from concurrent.futures import Future
import io
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core import ask as host
from cli_anything.wechat.core.request import Refused, now
from cli_anything.wechat.tests.test_recall import NOTICE, QUESTION, WatchCase, items
from cli_anything.wechat.utils import ask
from cli_anything.wechat.utils.replies import Phase


class IntentRaceTests(WatchCase):
    def test_question_arriving_at_expiry_survives_previous_timeout(self):
        w = self.w
        text = "@hermes /ask 新问题"
        w.snapshot.return_value = items(["甲", "乙", text])
        with patch.object(ask, "now", return_value=w.chat.until):
            w.advance()
            w.advance()
        self.assertFalse(w.chat.until)
        self.assertEqual([row[1] for row in w.tasks.rows], [None, text])
        self.assertEqual(len(self.events("chat")), 1)
        self.assertFalse(self.events("skip"))
        self.assertTrue(self.events("line")[0]["id"])

    def classify(self, labels):
        def result(stream):
            lines = self.events("route")[-1]["lines"]
            return {"labels": "".join(labels[text] for _, text in lines)}
        with patch.object(ask, "now", return_value=now()+2), patch.object(ask, "read", side_effect=result):
            for _ in range(4):
                if not self.w.route():
                    return
        self.fail("候选消息未在两批内处理完")

    def test_detail_cannot_cross_an_explicit_question(self):
        w = self.w
        self.show(["甲", "乙", QUESTION, "闲聊", "/ask 去哪吃饭？", "预算500元"])
        self.classify({"闲聊": "-", "预算500元": "D"})
        first, second = w.tasks.rows
        self.assertNotIn(first[-1], w.tasks.additions)
        self.assertEqual([t for _, t, _ in w.tasks.additions[second[-1]]], ["预算500元"])

    def test_late_selection_keeps_the_most_recent_question_as_parent(self):
        w = self.w
        self.show(["甲", "乙", "去哪吃饭？", QUESTION, "预算500元"])
        self.classify({"去哪吃饭？": "Q", "预算500元": "D"})
        w.ingest("/ask 补充一下只看周六", True)
        parent = next(key for _, text, _, key in w.tasks.rows if text == QUESTION)
        self.assertEqual(set(w.tasks.additions), {parent})
        self.assertEqual([t for _, t, _ in w.tasks.additions[parent]], ["预算500元", "/ask 补充一下只看周六"])

    def test_answer_before_labels_and_stop_before_delivery(self):
        w = self.w
        screen = ["甲", "乙", QUESTION, "预算500元"]
        self.show(screen)
        key = w.tasks.begin()
        with patch.object(ask, "now", return_value=now()+2):
            self.assertTrue(w.route())
        with patch.object(ask, "read", side_effect=[{"id": key, "answer": "旧答案"}, {"labels": "D"}]):
            self.assertFalse(w.route())
        self.assertIs(w.tasks.phase, Phase.REVISING)
        w.snapshot.return_value = items(screen + ["/stop", "@hermes /chat"])
        w.advance()
        self.assertFalse(w.held or w.tasks.active or w.tasks.phase is Phase.REVISING or w.tasks.cancelling or self.events("writing"))
        self.assertNotIn(key, [entry[-1] for entry in w.tasks.rows])
        w.desktop.click.assert_not_called()

    def test_status_cannot_release_an_answer_while_a_detail_is_being_classified(self):
        w = self.w
        screen = ["甲", "乙", QUESTION, "预算500元"]
        self.show(screen)
        key = w.tasks.begin()
        w.expires = now()+100
        with patch.object(ask, "now", return_value=now()+2):
            self.assertTrue(w.route())
        w.snapshot.return_value = items(screen + ["@hermes /status"])
        w.held = {"id": key, "answer": "旧答案"}
        w.write = Mock()
        with patch.object(ask, "read", return_value={"write": key}):
            w.advance()
        self.assertTrue(w.report.active)
        self.assertEqual(w.tasks.answer, "旧答案")
        self.assertIn("正在答题", w.write.call_args.args[0])
        w.complete(True)
        with patch.object(ask, "read", return_value={"labels": "D"}):
            w.advance()
        self.assertIsNone(w.tasks.answer)
        self.assertEqual(w.tasks.additions[key][0][1], "预算500元")
        self.assertEqual(w.write.call_count, 1)

    def status_draft(self, busy=False):
        w = self.w
        screen = ["甲", "乙"] + ([QUESTION] if busy else []) + ["@hermes /status"]
        self.show(screen)
        if busy:
            w.tasks.begin()
        w.report.begin()
        w.wrote = True
        w.draft = "本轮还剩四分钟"
        w.stopped = w.invalid = False
        w.last, w.expires = now(), now()+8
        return screen

    def test_stop_during_local_status_clears_only_the_verified_draft(self):
        w = self.w
        w.snapshot.return_value = items(self.status_draft() + ["/stop"])
        w.advance()
        w.snapshot.assert_called_with("本轮还剩四分钟")
        w.edit.set_text_contents.assert_called_once_with("")
        w.desktop.click.assert_not_called()
        self.assertFalse(w.chat.until or w.report.active or w.tasks.cancelling or w.wrote)
        self.assertEqual([entry[1] for entry in w.tasks.rows], ["/stop"])

    def test_stop_during_busy_status_preserves_model_cancellation(self):
        w = self.w
        w.snapshot.return_value = items(self.status_draft(busy=True) + ["/stop"])
        key = w.tasks.active
        w.advance()
        self.assertTrue(w.tasks.cancelling)
        w.held = {"id": key, "answer": "已作废"}
        w.advance()
        w.edit.set_text_contents.assert_called_once_with("")
        w.desktop.click.assert_not_called()
        self.assertFalse(w.tasks.active or w.report.active or w.tasks.cancelling or self.events("writing"))
        self.assertEqual([entry[1] for entry in w.tasks.rows], ["/stop"])

    def test_recalling_status_does_not_cancel_an_independent_question(self):
        w = self.w
        screen = self.status_draft(busy=True)
        w.snapshot.return_value = items(screen[:-1] + [NOTICE])
        w.advance()
        self.assertEqual(w.tasks.active, w.tasks.rows[0][-1])
        self.assertFalse(w.report.active or w.tasks.cancelling or self.events("cancel"))
        w.edit.set_text_contents.assert_called_once_with("")
        w.desktop.click.assert_not_called()

    def test_recalling_question_does_not_erase_an_independent_status(self):
        w = self.w
        screen = self.status_draft(busy=True)
        w.snapshot.return_value = items(screen[:2] + [NOTICE, screen[-1]])
        w.unchanged(w.draft)
        self.assertTrue(w.tasks.cancelling)
        self.assertFalse(w.report.cancelling)
        w.edit.set_text_contents.assert_not_called()


class HostRaceTests(unittest.TestCase):
    def test_cannot_accept_a_message_before_the_classifier_returns(self):
        proc = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
        key = "a"*32
        host.send(proc.stdout, event="ready", binding="c"*64, baseline=[], history=False, awake=True)
        host.send(proc.stdout, event="line", text="明天见")
        host.send(proc.stdout, event="route", parent=None, lines=[[key, "明天见"]])
        host.send(proc.stdout, event="selected", id=key)
        host.send(proc.stdout, event="ask", id=key)
        proc.stdout.seek(0)
        with (patch.object(host, "GroupLog"), patch.object(host, "DailyMemory") as memory,
              patch.object(host, "classify", return_value="-"), patch.object(host, "generate") as generate,
              self.assertRaisesRegex(Refused, "待接话的消息已变化")):
            memory.return_value.context.return_value = (["明天见"], [])
            host.bridge(proc, Mock(), "desk")
        generate.assert_not_called()

    def test_late_classification_after_stop_and_reopen_cannot_select_old_text(self):
        proc = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
        proc.poll.return_value = None
        old, new = "a"*32, "b"*32
        host.send(proc.stdout, event="ready", binding="c"*64, baseline=[], history=False, awake=True)
        for key, text in ((old, "旧问题"), (new, "新问题")):
            host.send(proc.stdout, event="line", text=text)
            host.send(proc.stdout, event="route", parent=None, lines=[[key, text]])
            host.send(proc.stdout, event="labels")
            if key == old:
                host.send(proc.stdout, event="discard")
                host.send(proc.stdout, event="chat", awake=False)
                host.send(proc.stdout, event="chat", awake=True)
        host.send(proc.stdout, event="selected", id=new)
        host.send(proc.stdout, event="ask", id=new)
        host.send(proc.stdout, event="stop")
        proc.stdout.seek(0)
        old_result = Future()
        def submit(fn, *args):
            if fn is classify and args[3] == ["旧问题"]:
                self.abandon = args[4]
                return old_result
            if fn is classify:
                self.assertTrue(self.abandon.is_set())
                old_result.set_result("Q")
            result = Future()
            result.set_result(fn(*args))
            return result
        with (patch.object(host, "GroupLog"), patch.object(host, "DailyMemory") as memory,
              patch.object(host, "ThreadPoolExecutor") as executor, patch.object(host, "classify", return_value="Q") as classify,
              patch.object(host, "generate", return_value="新答案") as generate, self.assertRaisesRegex(Refused, "监听已停止")):
            memory.return_value.context.return_value = (["旧问题", "新问题"], [])
            executor.return_value.__enter__.return_value.submit.side_effect = submit
            host.bridge(proc, Mock(), "desk")
        generate.assert_called_once()
        self.assertEqual(generate.call_args.args[0], "新问题")
        self.assertTrue(generate.call_args.kwargs["inferred"])
        proc.stdin.seek(0)
        self.assertEqual(host.read(proc.stdin), {"labels": None})
        self.assertEqual(host.read(proc.stdin), {"labels": "Q"})
        self.assertEqual(host.read(proc.stdin), {"id": new, "answer": "新答案"})

    def test_restart_never_reclassifies_old_conversation_or_replays_across_stop(self):
        recovery = host.Recovery(None, "group")
        recovery.chat(True)
        for gap in (["帮我选一家"], [QUESTION, "/stop", "还有吗？"]):
            self.assertEqual(recovery.plan(Mock(), gap, ["甲", "乙"] + gap, True)["resume"], [])
