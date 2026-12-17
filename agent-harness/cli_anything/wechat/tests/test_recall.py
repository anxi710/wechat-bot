import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core.request import Refused, now
from cli_anything.wechat.tests.test_burst import items, keys
from cli_anything.wechat.utils import ask


NOTICE = "张三 撤回了一条消息"
QUESTION = "/ask 周末去哪？"


class WatchCase(unittest.TestCase):
    def setUp(self):
        desktop = Mock(simulate=True)
        with patch.object(ask, "bound_title"), patch.object(ask.Watch, "__init__", return_value=None):
            w = self.w = ask.AskWatch(desktop, None)
        w.desktop, w.row_key = desktop, b"test"
        w.timer, w.edit, w.snapshot = Mock(), Mock(), Mock()
        w.inserts, w.wrote, w.clicked = [], False, False
        w.plain = lambda row: True
        w.rows = keys(["甲", "乙"])
        w.chat.accept("@hermes /chat", now())
        self.pipe = self.enterContext(patch.object(ask, "send"))
        self.enterContext(patch.object(ask.select, "select", return_value=([], [], [])))
        w.model_status = Mock(return_value="testing")

    def events(self, name):
        return [c.kwargs for c in self.pipe.call_args_list if c.kwargs["event"] == name]

    def show(self, texts):
        self.w.snapshot.return_value = items(texts)
        self.assertTrue(self.w.refresh())


class RecallTests(WatchCase):
    def test_append_reads_old_rows_only_for_their_keys(self):
        screen = items(["甲", "乙", QUESTION])
        self.w.snapshot.return_value = screen
        self.assertTrue(self.w.refresh())
        for row in screen[:2]:
            row.get_name.assert_called_once_with()
        self.assertEqual([event["text"] for event in self.events("line")], [QUESTION])

    def test_echo_after_redraw_syncs_only_the_prefix(self):
        w = self.w
        w.clicked = w.wrote = True
        w.draft = "合成回复"
        w.edit.get_character_count.return_value = 0
        self.show(["丙", w.draft, QUESTION])
        events = [c.kwargs for c in self.pipe.call_args_list]
        self.assertEqual([e["event"] for e in events], ["sync", "line", "line"])
        self.assertEqual(events[0]["baseline"], ["丙"])
        self.assertEqual([e["text"] for e in events[1:]], [w.draft, QUESTION])
        self.assertTrue(w.echo)

    def test_recall_and_resend_in_one_poll_after_top_trim(self):
        w = self.w
        previous = ["/ask 旧问题", "@hermes /chat"] + [f"旧消息{i}" for i in range(13)]
        w.rows = keys(previous + ["周末去哪？"])
        latest = previous[1:] + ["12:34", NOTICE, QUESTION]
        self.show(latest)
        self.show(latest)
        self.assertEqual([e["text"] for e in self.events("line")], [NOTICE, QUESTION])
        self.assertIsNone(self.events("line")[0]["id"])
        self.assertEqual([entry[1] for entry in w.tasks.rows], [QUESTION])
        self.assertTrue(w.source())
        self.assertEqual(w.sequence, 1)
        self.assertFalse(self.events("sync") or self.events("chat"))

    def test_recall_discards_pending_classification_before_later_resend(self):
        w = self.w
        self.show(["甲", "乙", "周末去哪？"])
        with patch.object(ask, "now", return_value=now()+2):
            self.assertTrue(w.route())
        self.assertTrue(w.candidates.waiting)
        self.show(["甲", "乙", NOTICE])
        self.assertFalse(w.candidates or w.tasks.rows)
        self.assertEqual(len(self.events("discard")), 1)
        self.show(["甲", "乙", NOTICE, QUESTION])
        self.assertEqual([entry[1] for entry in w.tasks.rows], [QUESTION])

    def test_recalled_queued_question_does_not_replay_following_command(self):
        w = self.w
        self.show(["甲", "乙", QUESTION, "/ask 保留"])
        removed, kept = w.tasks.rows
        self.show(["甲", "乙", NOTICE, "/ask 保留", "/ask 新问题"])
        self.assertEqual([e["id"] for e in self.events("skip")], [removed[-1]])
        self.assertEqual(self.events("skip")[0]["reason"], "recalled")
        self.assertEqual(w.tasks.rows[0], kept)
        self.assertTrue(w.source())
        self.assertEqual([entry[1] for entry in w.tasks.rows], ["/ask 保留", "/ask 新问题"])

    def test_cancellation_drains_the_old_answer_and_keeps_new_question(self):
        w = self.w
        self.show(["甲", "乙", QUESTION])
        key = w.tasks.begin()
        self.show(["甲", "乙", NOTICE, "/ask 新问题"])
        self.assertEqual([e["id"] for e in self.events("cancel")], [key])
        w.held = {"id": key, "answer": "已作废"}
        w.advance()
        self.assertEqual([e["id"] for e in self.events("skip")], [key])
        self.assertEqual([entry[1] for entry in w.tasks.rows], ["/ask 新问题"])
        self.assertFalse(w.tasks.active or w.tasks.cancelling or self.events("writing"))
        w.desktop.click.assert_not_called()

    def test_ready_answer_is_skipped_without_waiting_for_another_model_result(self):
        w = self.w
        self.show(["甲", "乙", QUESTION])
        key = w.tasks.begin()
        w.tasks.ready("已作废")
        w.snapshot.return_value = items(["甲", "乙", NOTICE])
        w.advance()
        self.assertEqual([e["id"] for e in self.events("skip")], [key])
        self.assertFalse(w.tasks.rows or w.tasks.active or self.events("writing"))
        w.edit.set_text_contents.assert_not_called()
        w.desktop.click.assert_not_called()

    def test_withdrawn_detail_cannot_be_used_in_an_answer(self):
        w = self.w
        self.show(["甲", "乙", QUESTION, "/ask 补充一下只看周六"])
        key = w.tasks.rows[0][-1]
        self.assertIn(key, w.tasks.additions)
        self.show(["甲", "乙", QUESTION, NOTICE, "/ask 下周呢？"])
        self.assertEqual([e["id"] for e in self.events("skip")], [key])
        self.assertNotIn(key, w.tasks.additions)
        self.assertEqual([entry[1] for entry in w.tasks.rows], ["/ask 下周呢？"])

    def redraw(self, screen):
        w = self.w
        w.snapshot.return_value = items(screen)
        self.assertFalse(w.refresh())
        with patch.object(ask, "now", return_value=now()+2):
            self.assertTrue(w.refresh())

    def test_withdrawn_detail_after_redraw_skips_the_question(self):
        detail = "/ask 补充一下只看周六"
        self.show(["甲", "乙", QUESTION, detail])
        key = self.events("line")[0]["id"]
        self.redraw(["丙", "丁", QUESTION, detail])
        self.assertTrue(self.w.source())
        self.show(["丙", "丁", QUESTION, NOTICE])
        with patch.object(ask, "now", return_value=now()+2):
            self.w.advance()
        self.assertFalse(self.events("ask"))
        self.assertEqual([e["id"] for e in self.events("skip")], [key])

    def test_redraw_cannot_reuse_a_detail_at_a_different_distance(self):
        detail = "/ask 补充一下只看周六"
        self.show(["甲", "乙", QUESTION, detail])
        self.redraw(["丙", "丁", QUESTION, NOTICE, detail])
        with patch.object(ask, "now", return_value=now()+2):
            self.w.advance()
        self.assertFalse(self.events("ask"))
        self.assertEqual(len(self.events("skip")), 1)

    def test_redraw_keeps_both_attached_photos_in_the_album(self):
        rows = ["/ask 对比这两张照片", "图片", "图片"]
        self.show(["甲", "乙"] + rows)
        key = self.events("line")[0]["id"]
        self.redraw(["丙", "丁"] + rows)
        with patch.object(ask, "now", return_value=now()+2), patch.object(ask, "album", return_value=[]) as album:
            self.w.advance()
        album.assert_called_once()
        self.assertEqual([r.get_name() for r in album.call_args.args[1]], ["丙", "丁"] + rows)
        self.assertEqual([e["id"] for e in self.events("ask")], [key])

    def test_redraw_cannot_expand_an_album_with_an_unattached_photo(self):
        question = "/ask 对比图片"
        self.show(["甲", "乙", question, "普通文字", "图片"])
        self.redraw(["丙", "丁", question, "图片", "图片"])
        with patch.object(ask, "now", return_value=now()+2), patch.object(ask, "album", return_value=[]) as album:
            self.w.advance()
        album.assert_not_called()
        self.assertFalse(self.events("ask"))
        self.assertEqual(len(self.events("skip")), 1)

    def test_duplicate_echo_after_redraw_cannot_confirm_send(self):
        w = self.w
        screen = ["甲", "乙", QUESTION]
        self.show(screen)
        w.tasks.begin()
        w.tasks.ready("合成回复")
        w.draft = w.tasks.answer
        w.wrote = w.clicked = True
        w.deadline = now()+2
        w.edit.get_character_count.return_value = len(w.draft)
        w.snapshot.return_value = items(screen + [w.draft])
        w.advance()
        w.edit.get_character_count.return_value = 0
        w.snapshot.return_value = items(["丙", "丁", w.draft, w.draft])
        w.advance()
        self.assertFalse(self.events("sent"))
        w.deadline = now()-1
        with self.assertRaisesRegex(Refused, "回复没有回显"):
            w.advance()
        self.assertFalse(self.events("sent"))
        w.desktop.marker.unlink.assert_not_called()

    def test_revision_before_status_write_preserves_deadline_and_requeues(self):
        w = self.w
        screen = ["甲", "乙", QUESTION, "@hermes /status"]
        detail = "/ask 补充一下只看周六"
        self.show(screen)
        key = w.tasks.begin()
        w.tasks.ready("旧答案")
        w.stopped = w.invalid = False
        w.last, w.expires = now(), now()+100
        w.snapshot.side_effect = [items(screen), items(screen + [detail])]
        w.advance()
        self.assertGreater(w.expires, now())
        status = w.edit.set_text_contents.call_args.args[0]
        self.assertIn("在线", status)
        w.snapshot.side_effect = None
        w.snapshot.return_value = items(screen + [detail, status])
        w.clicked = True
        w.edit.get_character_count.return_value = 0
        w.advance()
        self.assertIsNone(w.expires)
        with patch.object(ask, "now", return_value=now()+2):
            w.advance()
        self.assertEqual([(e["id"], e["details"]) for e in self.events("ask")], [(key, [detail])])

    def test_verified_unsent_draft_is_cleared_without_clicking(self):
        w = self.w
        self.show(["甲", "乙", QUESTION])
        w.tasks.begin()
        w.wrote = True
        w.draft = "已作废"
        w.tasks.ready(w.draft)
        w.snapshot.return_value = items(["甲", "乙", NOTICE])
        w.advance()
        w.snapshot.assert_called_with("已作废")
        w.edit.set_text_contents.assert_called_once_with("")
        w.desktop.click.assert_not_called()
        self.assertFalse(w.tasks.rows or self.events("sent"))

    def test_typed_notice_appended_after_question_does_not_cancel(self):
        w = self.w
        self.show(["甲", "乙", QUESTION])
        original = w.tasks.rows[0]
        self.show(["甲", "乙", QUESTION, NOTICE])
        self.assertEqual(list(w.tasks.rows), [original])
        self.assertTrue(w.source())
        self.assertFalse(self.events("skip") or self.events("cancel") or w.candidates)

    def test_uncertain_replacement_never_replays(self):
        w = self.w
        for old, new in [
            (["甲", "旧"], ["甲", NOTICE]),
            (["甲", "甲", "旧"], ["甲", "甲", NOTICE]),
            (["甲", "乙", "旧", "甲", "乙", "前"], ["甲", "乙", NOTICE]),
            (["甲", "/ask 旧题", "旧", "甲", "/ask 旧题"], ["甲", "/ask 旧题", NOTICE, "甲", "/ask 旧题"]),
            (["甲", "/ask 旧题", "甲", "/ask 旧题", NOTICE], ["甲", "/ask 旧题", NOTICE, "/ask 旧题", NOTICE]),
            (["甲", "乙", "旧"], ["甲", "乙", NOTICE, "甲", "乙"]),
            (["甲", "乙", "旧"], ["甲", "乙", NOTICE, "旧"]),
            (["甲", "乙", "旧", "后"], ["甲", "乙", NOTICE, "改"]),
            (["甲", "乙", "旧"], ["甲", "乙", "/ask " + NOTICE]),
            (["甲", "乙", "旧"], ["甲", "乙", "普通改动"]),
        ]:
            with self.subTest(new=new):
                w.rows = keys(old)
                w.snapshot.return_value = items(new + [QUESTION])
                self.assertFalse(w.refresh())
                w.rebuilding = (w.rebuilding[0], now()-1)
                self.assertTrue(w.refresh())
                self.assertFalse(w.tasks.rows or self.events("line"))

    def test_group_or_rows_changing_during_recheck_cannot_authorize_a_write(self):
        w = self.w
        self.show(["甲", "乙", QUESTION])
        w.snapshot.side_effect = [items(["甲", "乙", NOTICE]), items(["甲", "乙", "变动"]),
                                  items(["甲", "乙", NOTICE]), Refused("已切群")]
        self.assertFalse(w.refresh())
        with self.assertRaises(Refused):
            w.refresh()
        self.assertFalse(self.events("skip") or self.events("cancel") or self.events("sync"))
        w.desktop.click.assert_not_called()
