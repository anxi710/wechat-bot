"""Drive AskWatch through screen changes, host replies and simulated echoes."""
from unittest.mock import call, patch

from cli_anything.wechat.core.voice import HELP_TEXT
from cli_anything.wechat.tests.test_recall import NOTICE, QUESTION, WatchCase, items
from cli_anything.wechat.utils import ask


class QueueRaceTests(WatchCase):
    def setUp(self):
        super().setUp()
        self.clock = self.enterContext(patch.object(ask, "now", return_value=ask.now()))
        self.w.stopped = self.w.invalid = False
        self.w.edit.get_character_count.return_value = 0
        self.w.desktop.click.side_effect = lambda watch: setattr(watch, "clicked", True)
        self.screen = ["甲", "乙", QUESTION]
        self.show(self.screen)
        self.clock.return_value += 2
        self.w.advance()
        self.first = self.events("ask")[0]["id"]

    def receive(self, *messages):
        inbox = list(messages)
        with (patch.object(ask.select, "select", return_value=(inbox, [], [])),
              patch.object(ask, "read", side_effect=lambda stream: inbox.pop(0))):
            self.w.advance()
        self.assertFalse(inbox)

    def ids(self, event):
        return [e["id"] for e in self.events(event)]

    def test_revise_once_and_skip_a_recalled_queued_question(self):
        details = ["/ask 补充一下只看周六", "/ask 预算500元"]
        screen = self.screen + details + ["/ask 第二问", "/ask 更正时间", "/ask 第三问"]
        self.show(screen)
        _, second, third = [e["id"] for e in self.events("line") if e["id"]]
        self.show(screen[:-2] + [NOTICE, screen[-1]])
        self.assertEqual(self.ids("cancel"), [self.first])
        self.assertEqual(self.ids("skip"), [second])

        self.clock.return_value += 2
        self.receive({"id": self.first, "answer": "过期答复"})
        self.w.advance()
        self.assertEqual(self.ids("ask"), [self.first, self.first])
        self.assertEqual(self.events("ask")[-1]["details"], details)
        self.receive({"id": self.first, "answer": None})
        self.w.advance()
        self.assertEqual(self.ids("skip"), [second, self.first])
        self.assertEqual(self.ids("ask"), [self.first, self.first, third])
        self.assertEqual(self.events("ask")[-1]["details"], [])
        self.w.edit.set_text_contents.assert_not_called()

    def test_recall_overrides_revision_before_old_answer_arrives(self):
        self.show(self.screen + ["/ask 补充一下只看周六"])
        self.show(self.screen + [NOTICE, "/ask 新问题"])
        new = self.events("line")[-1]["id"]
        self.assertFalse(self.events("skip"))
        self.receive({"id": self.first, "answer": "过期答复"})
        self.clock.return_value += 2
        self.w.advance()
        self.assertEqual(self.ids("skip"), [self.first])
        self.assertEqual(self.ids("ask"), [self.first, new])
        self.w.edit.set_text_contents.assert_not_called()

    def test_help_click_holds_the_answer_until_the_local_echo(self):
        screen = self.screen + ["@hermes /help"]
        self.show(screen)
        self.w.advance()
        self.receive({"id": self.first, "answer": "去公园。"})
        self.w.edit.set_text_contents.assert_called_once_with(HELP_TEXT)
        self.w.snapshot.return_value = items(screen + [HELP_TEXT])
        self.w.advance()
        self.assertEqual(len(self.events("sent")), 1)
        self.assertNotEqual(self.ids("sent")[0], self.first)
        self.receive({"write": self.first})
        self.assertEqual(self.w.edit.set_text_contents.call_args_list, [call(HELP_TEXT), call("去公园。")])
        self.assertEqual(self.ids("ask"), [self.first])
        self.assertFalse(self.events("cancel") or self.events("skip"))

    def test_stop_after_click_skips_only_the_unstarted_question(self):
        screen = self.screen + ["/ask 第二问"]
        self.show(screen)
        second = self.events("line")[-1]["id"]
        self.receive({"id": self.first, "answer": "去公园。"}, {"write": self.first})
        self.w.advance()
        self.w.snapshot.return_value = items(screen + ["/stop", "去公园。"])
        self.w.advance()
        self.assertEqual(self.ids("skip"), [second])
        self.assertEqual(self.ids("sent"), [self.first])
        self.assertFalse(self.events("cancel"))
        self.w.desktop.click.assert_called_once_with(self.w)

    def test_only_first_local_command_is_kept_until_its_echo(self):
        screen = self.screen + ["@hermes /help", "@hermes /status"]
        self.show(screen)
        self.w.advance()
        self.w.advance()
        screen += ["@hermes /status", HELP_TEXT]
        self.show(screen)
        self.w.advance()
        self.w.advance()
        self.w.edit.set_text_contents.assert_called_once_with(HELP_TEXT)
        self.assertEqual(len(self.events("sent")), 1)

        self.show(screen + ["@hermes /status"])
        self.w.advance()
        self.assertIn("正在答题", self.w.edit.set_text_contents.call_args.args[0])
        self.assertEqual(self.events("writing"), [{"event": "writing"}] * 2)
        self.assertEqual(self.ids("ask"), [self.first])

    def test_recalling_help_before_click_releases_the_ready_model_answer(self):
        self.show(self.screen + ["@hermes /help"])
        self.receive({"id": self.first, "answer": "去公园。"})
        self.w.snapshot.return_value = items(self.screen + [NOTICE])
        self.w.advance()
        with patch.object(ask, "read", return_value={"write": self.first}):
            self.w.advance()
        self.assertEqual(self.w.edit.set_text_contents.call_args_list,
                         [call(HELP_TEXT), call(""), call("去公园。")])
        self.assertEqual(self.events("writing")[-1]["id"], self.first)
        self.assertNotIn(self.first, self.ids("skip"))
        self.assertFalse(self.events("cancel") or self.events("sent"))
        self.w.desktop.click.assert_not_called()

    def test_stop_after_help_click_keeps_the_echo_but_discards_the_held_answer(self):
        screen = self.screen + ["@hermes /help"]
        self.show(screen)
        self.w.advance()
        self.receive({"id": self.first, "answer": "过期答复"})
        self.w.snapshot.return_value = items(screen + ["/stop", HELP_TEXT])
        self.w.advance()
        self.w.advance()
        self.assertEqual(len(self.events("sent")), 1)
        self.assertNotEqual(self.ids("sent")[0], self.first)
        self.assertEqual(self.ids("cancel"), [self.first])
        self.assertEqual(self.ids("skip"), [self.first])
        self.w.edit.set_text_contents.assert_called_once_with(HELP_TEXT)
        self.w.desktop.click.assert_called_once_with(self.w)
