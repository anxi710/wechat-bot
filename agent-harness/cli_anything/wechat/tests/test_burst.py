import io
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core.ask import ChatWindow, supplement
from cli_anything.wechat.core.intent import Candidates
from cli_anything.wechat.core.protocol import send
from cli_anything.wechat.core.request import Refused, now
from cli_anything.wechat.utils.ask import AskWatch, emit_event
from cli_anything.wechat.utils.recovery import check_history, gap_boundary, resume
from cli_anything.wechat.utils.replies import LocalReport, Phase, ReplyQueue
from cli_anything.wechat.utils.watch import row_keys


def items(texts):
    return [Mock(**{"get_name.return_value": text}) for text in texts]


def keys(texts):
    return row_keys(items(texts), b"test")


class BurstTests(unittest.TestCase):
    def setUp(self):
        w = self.w = AskWatch.__new__(AskWatch)
        w.row_key = b"test"
        w.rows = keys(["早", "上", "好"])
        w.chat = ChatWindow()
        w.desktop = Mock(simulate=False)
        w.tasks = ReplyQueue(emit_event)
        w.candidates = Candidates()
        w.report = LocalReport()
        w.held = None
        w.connected = True
        w.checking = False
        w.rechecks = 0
        w.sequence = w.since_sync = 0
        w.fast_until = 0
        w.clicked = w.wrote = w.dirty = False
        w.rebuilding = None
        w.inserts = []
        w.plain = lambda r: True
        self.pipe = self.enterContext(patch("cli_anything.wechat.utils.ask.send"))

    def events(self, name):
        return [c.kwargs for c in self.pipe.call_args_list if c.kwargs["event"] == name]

    def decide(self, labels):
        w = self.w
        with patch("cli_anything.wechat.utils.ask.now", return_value=now()+2), \
             patch("cli_anything.wechat.utils.ask.read", return_value={"labels":labels}):
            self.assertTrue(w.route())
            self.assertFalse(w.route())

    def test_join_uses_distinct_unambiguous_messages(self):
        self.assertEqual(gap_boundary(self.w.rows, keys(["上", "好", "中间"]), keys(["最新"])), 2)
        self.assertEqual(gap_boundary(self.w.rows, keys(["上"]), keys(["好", "最新"])), 2)
        self.assertEqual(gap_boundary(self.w.rows, keys(["更早", "早", "上", "好"]), keys(["最新"])), 4)
        self.assertIsNone(gap_boundary(keys("AB"), keys("ABAB"), keys("C")))
        self.assertIsNone(gap_boundary(keys(["Image"]*4), keys(["Image"]*3), keys(["新"])))

    def test_gap_is_recovered_in_order_without_replay(self):
        w = self.w
        current = [f"刷屏{i}" for i in range(42)] + ["/ask 第三问"]
        w.snapshot = Mock(return_value=items(current))
        self.assertFalse(w.refresh())
        w.rebuilding = (w.rebuilding[0], now()-1)
        class Pages:
            first = 0
            rows = w.snapshot()
            restore = Mock()
            def older(self):
                prefix = ["上", "好", "@hermes /chat", "/ask 第一问"] if self.first else ["00:12", "/ask 第二问"]
                self.first -= len(prefix)
                self.rows = items(prefix)+self.rows[:-len(prefix)]
                return True
        with patch("cli_anything.wechat.utils.recovery.Pages", return_value=Pages()):
            self.assertTrue(w.refresh())
        Pages.restore.assert_called_once()
        self.assertTrue(w.refresh())
        self.assertEqual([t for _, t, _, _ in w.tasks.rows],
                         ["@hermes /chat", "/ask 第一问", "/ask 第二问", "/ask 第三问"])
        self.assertEqual([e["text"] for e in self.events("line")],
                         ["@hermes /chat", "/ask 第一问", "/ask 第二问"]+current)
        self.assertTrue(w.source())
        self.assertFalse(self.events("sync"))

    def test_unconfirmed_history_never_wakes(self):
        w = self.w
        w.snapshot = Mock(return_value=items(["@hermes /chat", "/ask 历史问题"]))
        self.assertFalse(w.refresh())
        w.rebuilding = (w.rebuilding[0], now()-1)
        with patch("cli_anything.wechat.utils.ask.backfill", return_value=None):
            self.assertTrue(w.refresh())
        self.assertEqual(len(self.events("sync")), 1)
        self.assertFalse(self.events("chat") or w.tasks.rows or w.chat.until)

    def test_idle_only_backoff_does_not_reenter_or_keep_paging(self):
        w = self.w
        w.app, w.title = Mock(), "合成群 (3)"
        w.desktop.anchor = {"pid": 42}
        w.items = items(["早", "上", "好"])
        w.connected, w.retry_at = False, 10
        with (patch("cli_anything.wechat.utils.ask.now") as clock,
              patch("cli_anything.wechat.utils.ask.check_history", side_effect=lambda *a, **k: w.step()) as check):
            clock.return_value = 9
            w.recheck()
            clock.return_value = 10
            w.report.queue(1, "@hermes /status", 10)
            w.recheck()
            w.report.finish()
            w.chat.wake(10)
            w.recheck()
            w.chat.update(0)
            w.tasks.append((1, "/ask 稍后", 10, "k"))
            w.recheck()
            w.tasks.finish()
            check.assert_not_called()
            for instant, count in ((10, 1), (39, 1), (40, 2), (129, 2), (130, 3), (900, 3)):
                clock.return_value = instant
                w.recheck()
                self.assertEqual(check.call_count, count)
        self.assertEqual(len(self.events("recheck")), 3)
        self.assertFalse(self.events("line") or self.events("ask") or w.checking)

    def test_short_retry_restores_after_interrupted_scroll_and_rejects_replay(self):
        w = self.w
        w.connected = False
        w.snapshot = Mock(return_value=items(["早", "上", "好"]))
        for plan in ({"connected": False}, {"connected": True, "resume": ["/ask 旧问题"]}):
            pages = Mock(first=0, rows=w.snapshot())
            pages.older.side_effect = Refused("重叠不唯一")
            stream = io.BytesIO()
            send(stream, history="older")
            send(stream, history="done")
            send(stream, **plan)
            stream.seek(0)
            with patch("cli_anything.wechat.utils.recovery.Pages", return_value=pages):
                if "resume" in plan:
                    with self.assertRaisesRegex(Refused, "不能交接"):
                        check_history(w, stream, emit_event, retry=True)
                else:
                    check_history(w, stream, emit_event, retry=True)
            self.assertEqual(pages.stride, 2)
            pages.restore.assert_called_once()
            self.assertEqual(self.events("older")[-1], dict(event="older", rows=[], end=True))
            self.assertFalse(w.connected or w.tasks.rows or self.events("resume"))

    def test_retry_leaves_arrivals_during_restore_for_one_live_refresh(self):
        w = self.w
        w.connected = False
        w.snapshot = Mock(return_value=items(["早", "上", "好", "新消息"]))
        stream = io.BytesIO()
        send(stream, history="done")
        send(stream, connected=True)
        stream.seek(0)
        check_history(w, stream, emit_event, retry=True)
        self.assertTrue(w.connected)
        self.assertFalse(self.events("line") or self.events("resume"))
        self.assertTrue(w.refresh())
        self.assertTrue(w.refresh())
        self.assertEqual([e["text"] for e in self.events("line")], ["新消息"])

    def test_arrival_before_first_scroll_defers_without_losing_the_live_row(self):
        w = self.w
        w.connected = False
        w.snapshot = Mock(return_value=items(["早", "上", "好", "新行"]))
        stream = io.BytesIO()
        send(stream, history="older")
        send(stream, history="done")
        send(stream, connected=False)
        stream.seek(0)
        pages = Mock(rows=w.snapshot())
        with patch("cli_anything.wechat.utils.recovery.Pages", return_value=pages):
            check_history(w, stream, emit_event, retry=True)
        pages.older.assert_not_called()
        self.assertEqual(self.events("older"), [dict(event="older", rows=[], end=True)])
        self.assertTrue(w.refresh())
        self.assertEqual([e["text"] for e in self.events("line")], ["新行"])

    def test_standby_resume_requires_confirmed_offsets_after_restoring_the_view(self):
        w = self.w
        screen = ["早", "上", "好", "@hermes /ask 周几？"]
        w.rows = keys(screen)
        w.snapshot = Mock(side_effect=lambda: items(screen))
        for approved in (False, True):
            stream = io.BytesIO()
            send(stream, history="done")
            plan = dict(resume=screen[-1:], awake=False, connected=True)
            if approved:
                plan["singles"] = [1]
            send(stream, **plan)
            stream.seek(0)
            if not approved:
                with self.assertRaisesRegex(Refused, "无法确认补答范围"):
                    check_history(w, stream, emit_event)
                self.assertFalse(w.tasks.rows or self.events("resume"))
            else:
                check_history(w, stream, emit_event)
        self.assertEqual([e["offset"] for e in self.events("resume")], [1])
        self.assertEqual(len(self.events("resumed")), 1)
        self.assertFalse(w.chat.until)

    def test_fifty_messages_keep_every_line_and_skip_quoted_commands(self):
        w = self.w
        w.ingest("@hermes /chat", False)
        self.assertFalse(w.tasks.rows)
        batch = ["@hermes /chat"] + [f"插话{i}" for i in range(50)] + ["/ask 新问题"]
        w.snapshot = Mock(return_value=items(["上", "好"] + batch))
        self.assertTrue(w.refresh())
        self.assertTrue(w.refresh())
        self.assertEqual(len(w.tasks.rows), 2)
        self.assertEqual([e["text"] for e in self.events("line")], batch)

    def test_restore_one_photo_two_questions_and_names_without_pinging(self):
        w = self.w
        gap = ["Image", "/ask 给你了", "/ask 是这几个人 @张三\u2005@李四\u2005", "/ask 掉线了？"]
        w.items = items(["旧甲", "旧乙"]+gap)
        w.rows = w.visible(w.items)
        resume(w, gap, len(w.rows))
        self.assertEqual([item[1] for item in w.tasks.rows], [gap[1], gap[3]])
        self.assertTrue(w.source())
        self.assertEqual([e["offset"] for e in self.events("resume")], [3, 1])
        self.assertFalse(self.events("line") or self.events("chat"))
        self.assertEqual(supplement(w.tasks.additions[w.tasks.rows[0][-1]][0][1]), "是这几个人 张三 李四")
        self.assertEqual(w.sequence, len(w.items))
        with self.assertRaises(Refused):
            resume(w, gap[:-1]+["/ask 被改过"], len(w.rows))

    def test_standby_replay_skips_offline_chat_commands_and_unaccepted_question(self):
        w = self.w
        gap = ["@hermes /ask 第一问", "/ask 无效", "@hermes /ask 第二问", "@hermes /ask 未接收", "@hermes /chat"]
        w.items = items(["甲", "乙"] + gap)
        w.rows = w.visible(w.items)
        resume(w, gap, len(w.rows), singles=[3,5])
        self.assertEqual([q[1] for q in w.tasks.rows], [gap[0],gap[2]])
        self.assertEqual([e["offset"] for e in self.events("resume")], [5,3])
        self.assertFalse(self.events("chat") or w.chat.until)
        self.assertTrue(w.source())
        for bad in ([0],[6],[True],[4],[1],[3,3]):
            with self.assertRaises(Refused):
                resume(w, gap, len(w.rows), singles=bad)

    def test_additions_do_not_trigger_or_swallow_a_new_question(self):
        w = self.w
        w.chat.accept("@hermes /chat", now())
        self.assertFalse(w.attach("补充一下明天"))
        w.ingest("/ask 这张图在哪拍的？", True)
        w.tasks.begin()
        for text in ("Image", "我说的是第二张", "/ask 补充一下，按时间排序"):
            w.ingest(text, True)
        self.decide("D")
        self.assertEqual(len(self.events("cancel")), 1)
        self.assertEqual(len(w.tasks.additions[w.tasks.active]), 3)
        self.assertIs(w.tasks.phase, Phase.REVISING)
        for text in ("普通聊天", "引用：补充一下", "补充一下@所有人", "更正 /stop", "指的是哪个？"):
            w.ingest(text, True)
        self.decide("-Q")
        self.assertEqual(len(w.tasks.additions[w.tasks.active]), 3)
        w.ingest("/ask 明天会下雨吗？", True)
        self.assertEqual([r[1] for r in w.tasks.rows], ["/ask 这张图在哪拍的？", "指的是哪个？", "/ask 明天会下雨吗？"])
        w.ingest("/stop", True)
        self.assertTrue(w.tasks.cancelling)
        self.assertFalse(w.chat.until)

    def test_cancel_before_send_only_clears_our_own_verified_draft(self):
        w = self.w
        w.wrote = True
        w.draft = "未发出的草稿"
        w.tasks.append((1, "/ask 题", now(), "id"))
        w.tasks.begin()
        w.chat.accept("@hermes /chat", now())
        w.edit = Mock()
        w.timer = Mock()
        w.pulse = now()+60
        def refresh(expected):
            self.assertEqual(expected, w.draft)
            w.ingest("/stop", True)
            return True
        w.refresh = refresh
        w.advance()
        w.edit.set_text_contents.assert_called_once_with("")
        w.desktop.click.assert_not_called()
        self.assertEqual([t for _, t, _, _ in w.tasks.rows], ["/stop"])
        self.assertFalse(w.chat.until)

    def test_implicit_only_live_when_awake_and_corrections_merge(self):
        w = self.w
        for text in ("hermes 你觉得呢？", "帮我查一下天气", "唉 你这次没说到点上"):
            w.ingest(text, True)
        self.assertFalse(w.tasks.rows)
        w.chat.accept("@hermes /chat", now()-30)
        until = w.chat.until
        w.ingest("唉 你这次没说到点上", True, recovered=1)
        self.assertFalse(w.tasks.rows)
        w.ingest("帮我查一下最近发的游记", True)
        w.ingest("只看最近半年", True)
        w.ingest("预算两千", True)
        self.assertFalse(w.tasks.rows)
        self.decide("QDD")
        self.assertEqual(len(w.tasks.rows), 1)
        self.assertEqual(len(w.tasks.additions[w.tasks.rows[0][-1]]), 2)
        self.assertEqual(until, w.chat.until)
        w.ingest("hermes 你觉得呢？", True)
        self.assertGreater(w.chat.until, until)
        self.assertEqual(len(w.tasks.rows), 2)

    def test_standby_questions_are_independent_and_help_is_addressed_only(self):
        w = self.w
        first, second = "@hermes /ask 明天去哪？", "@hermes\u2005/ask 只看周末"
        for text in (first, "/help", "帮忙说说", "/ask 追问", second, "hermes 你好"):
            w.ingest(text, True)
        self.assertEqual([r[1] for r in w.tasks.rows], [first, second])
        self.assertFalse(w.tasks.additions or w.candidates or w.chat.until or w.report.row or self.events("chat"))
        w.ingest("@hermes /help", True)
        self.assertEqual(w.report.row[1], "@hermes /help")
        self.assertFalse(w.chat.until)
        w.report.cancel()
        w.ingest("@hermes /chat", True)
        until = w.chat.until
        w.ingest("/help", True)
        self.assertFalse(w.report.row or w.candidates)
        w.ingest("@hermes /help", True)
        self.assertEqual(w.report.row[1], "@hermes /help")
        self.assertEqual(w.chat.until, until)

    def test_full_standby_queue_does_not_open_chat_on_one_side(self):
        w = self.w
        for i in range(10):
            w.ingest(f"@hermes /ask 第{i}题", True)
        w.ingest("@hermes /chat", True)
        self.assertFalse(w.chat.until or self.events("chat"))
        self.assertEqual(len(self.events("skip")), 1)
        w.tasks.finish()
        w.ingest("/ask 继续", True)
        self.assertEqual(len(w.tasks.rows), 9)
        w.ingest("@hermes /chat", True)
        self.assertTrue(w.chat.until)
        self.assertEqual([e["awake"] for e in self.events("chat")], [True])

    def test_chat_details_do_not_modify_a_pending_single(self):
        w = self.w
        w.ingest("@hermes /ask 周末去哪玩？", True)
        w.tasks.begin()
        w.ingest("@hermes /chat", True)
        w.ingest("限定西湖区", True)
        self.decide("D")
        self.assertIsNone(self.events("route")[-1]["parent"])
        self.assertFalse(w.tasks.additions or w.tasks.phase is Phase.REVISING or self.events("cancel"))
        w.ingest("/ask 有什么餐厅", True)
        w.ingest("限西湖区", True)
        self.decide("D")
        self.assertEqual(list(w.tasks.additions), [w.tasks.rows[-1][-1]])

    def test_overflow_cannot_attach_to_previous_question(self):
        w = self.w
        w.chat.accept("@hermes /chat", now())
        for i in range(10):
            w.ingest(f"/ask 第{i}家餐厅", True)
        for text in ("帮我规划一次旅行", "长辈膝盖不好"):
            w.ingest(text, True)
        self.decide("QD")
        self.assertFalse(w.tasks.additions)
        self.assertEqual(len(w.tasks.rows), 10)

    def test_stop_and_rebase_drop_interpretation(self):
        w = self.w
        w.chat.accept("@hermes /chat", now())
        w.ingest("唉 你这次没说到点上", True)
        with patch("cli_anything.wechat.utils.ask.now", return_value=now()+2):
            w.route()
        self.assertTrue(w.candidates.waiting)
        w.ingest("/stop", True)
        self.assertFalse(w.candidates or w.chat.until)
        self.assertEqual(len(self.events("discard")), 1)
