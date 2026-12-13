import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core.request import Refused
from cli_anything.wechat.tests import test_recall
from cli_anything.wechat.utils import ask
from cli_anything.wechat.utils.recovery import gap_boundary
from cli_anything.wechat.utils.photo import album
from cli_anything.wechat.utils.watch import overlap


class GuestSpeedTests(unittest.TestCase):
    def test_text_question_does_not_read_atspi_for_photos(self):
        row = Mock()
        row.get_name.return_value = "无关文字"
        rows = [row] * 512
        self.assertEqual(album(None, rows, "明天去杭州路况如何"), [])
        row.get_name.assert_not_called()
        self.assertEqual(album(None, rows, "帮我总结"), [])
        row.get_name.assert_called_once_with()

    def test_blank_and_time_rows_are_not_distinct_anchors(self):
        a, b, blank, clock = (b"a", False), (b"b", False), (None, False), (b"10:00", True)
        old = a, b, blank, clock, b
        self.assertEqual(overlap((b,) + old, old + (a,)), 5)
        with self.assertRaises(Refused):
            overlap(old, old[1:] + (a,))
        self.assertIsNone(gap_boundary(old, old[1:], (a,)))
        self.assertIsNone(gap_boundary(old, old + old, (a,)))


class TimingTests(test_recall.WatchCase):
    def test_wake_from_idle_keeps_delay_and_rechecks_before_writing(self):
        w = self.w
        w.chat.update(0)
        w.snapshot.return_value = test_recall.items(["甲", "乙", "@hermes /chat"])
        w.desktop.notes = ask.Path(".")
        with patch.object(ask, "now", return_value=100) as clock, patch.object(ask, "greeting", return_value="你好"):
            w.advance()
            self.assertIn(w.timer.start.call_args.args[0], (400, 401))
            clock.return_value = 100.399
            w.advance()
            self.assertIsNone(w.tasks.answer)
            clock.return_value = 100.401
            w.advance()
            self.assertEqual(w.tasks.answer, "你好")
            w.timer.start.assert_called_with(1)
            w.snapshot.return_value = test_recall.items(["甲", "乙", "@hermes /chat", "/stop"])
            w.advance()
            self.assertFalse(self.events("writing"))
            w.edit.set_text_contents.assert_not_called()
