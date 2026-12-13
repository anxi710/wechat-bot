"""Check chat boundaries through guest events and simulated host replies."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core import request
from cli_anything.wechat.core.chat import Action, ChatSession, ChatWindow
from cli_anything.wechat.tests.test_recall import WatchCase
from cli_anything.wechat.utils import ask


class ChatStateTests(unittest.TestCase):
    def test_full_queue_blocks_wake_but_keeps_renew_and_stop_in_active_chat(self):
        chat = ChatWindow()
        self.assertIs(chat.transition("@hermes /chat", 10, full=True), Action.SKIP)
        self.assertEqual(chat.until, 0)
        self.assertIs(chat.transition("@hermes /chat", 20), Action.WAKE)
        self.assertIs(chat.transition("/ask 怎么走？", 30, full=True), Action.SKIP)
        self.assertEqual(chat.until, 330)
        self.assertIs(chat.transition("/stop", 40, full=True), Action.STOP)
        self.assertEqual(chat.until, 0)

    def test_only_exact_echo_and_unique_context_can_identify_a_previous_answer(self):
        session = ChatSession(True)
        session.stage("q", "带把伞。", ["天气"])
        session.confirm("help")
        unique = ["明天呢？", "带把伞。"]
        session.mark_answer(unique)
        self.assertEqual((session.topic, unique[-1]), ("", "带把伞。"))
        session.confirm("q")
        self.assertEqual(session.topic, "天气")
        twice = ["带把伞。"] * 2
        session.mark_answer(twice)
        self.assertEqual(twice, ["带把伞。"] * 2)
        session.mark_answer(unique)
        self.assertTrue(unique[-1].endswith("上次已确认的回答：带把伞。"))


class ChatTransitions(WatchCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(request, "time")).clock_gettime
        self.clock.return_value = 100
        super().setUp()  # The fixture opens a chat lasting until t=400.
        self.w.write = Mock()
        self.screen = ["甲", "乙"]

    def start_question(self, at):
        self.clock.return_value = at
        self.screen.append("明天出门带什么？")
        self.show(self.screen)
        self.clock.return_value += 2
        self.w.advance()
        with patch.object(ask, "read", return_value={"labels": "Q"}):
            self.w.advance()
        return self.events("ask")[0]["id"]

    def answer(self, key, at):
        self.clock.return_value = at
        with (patch.object(ask.select, "select", return_value=([True], [], [])),
              patch.object(ask, "read", side_effect=[{"id": key, "answer": "带把伞。"}, {"write": key}])):
            self.w.advance()

    def assert_expires_at(self, deadline):
        self.clock.return_value = deadline - 1
        self.w.advance()
        self.assertFalse(self.events("chat"))
        self.clock.return_value = deadline
        self.w.advance()
        self.assertEqual(self.events("chat"), [{"event": "chat", "awake": False}])

    def test_natural_turn_renews_from_the_message_not_the_answer(self):
        key = self.start_question(370)
        self.answer(key, 390)
        self.w.write.assert_called_once_with("带把伞。")
        self.w.complete(True)
        self.assert_expires_at(670)

    def test_older_answer_cannot_shorten_a_later_explicit_renewal(self):
        key = self.start_question(370)
        self.clock.return_value = 380
        self.show(self.screen + ["/ask 后天会下雨吗？"])
        self.answer(key, 390)
        self.w.write.assert_called_once_with("带把伞。")
        self.w.complete(True)
        self.assert_expires_at(680)

    def test_expiry_cancels_a_pending_turn_but_keeps_the_standby_single(self):
        old = self.start_question(395)
        self.answer(old, 400)
        self.assertEqual([e["id"] for e in self.events("cancel")], [old])
        self.assertEqual([e["id"] for e in self.events("skip")], [old])
        self.w.write.assert_not_called()
        self.show(self.screen + ["@hermes /ask 下一班车呢？", "/ask 再问一句"])
        single, ignored = self.events("line")[-2:]
        self.assertTrue(single["id"])
        self.assertIsNone(ignored["id"])
        self.clock.return_value = 406
        self.w.advance()  # The automatic farewell is now too old to send.
        self.w.advance()
        self.assertEqual([e["id"] for e in self.events("ask")], [old, single["id"]])
        self.assertEqual([e["awake"] for e in self.events("chat")], [False])

    def test_immediate_wake_at_expiry_suppresses_the_old_farewell(self):
        self.clock.return_value = 400
        self.show(self.screen + ["/stop", "@hermes /chat", "@hermes /chat"])
        self.assertEqual([e["awake"] for e in self.events("chat")], [False, True])
        self.clock.return_value += 1
        self.w.desktop.notes = Path(".")
        with (patch.object(ask, "greeting", return_value="你好"),
              patch.object(ask, "farewell") as farewell):
            self.w.advance()
            self.w.advance()
            self.w.advance()
        farewell.assert_not_called()
        self.w.write.assert_called_once_with("你好")
        self.assertFalse(self.events("ask"))
