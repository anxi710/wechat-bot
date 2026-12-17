import io
import os
from concurrent.futures import Future
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core.ask import (ChatWindow, farewell, greeting, bridge, parse, read, reply,
                                          send, generate, HELP, HELP_TEXT, STATUS, status_reply)
from cli_anything.wechat.core import codex, harness
from cli_anything.wechat.core.harness import PROVIDER
from cli_anything.wechat.core.request import Refused


class AskTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("cli_anything.wechat.core.ask.DailyMemory.maintain"))

    def test_wake_renew_and_exact_timeout(self):
        gate = ChatWindow()
        for text in ("/chat", "@hermes /chat hey", "/ask 你好", "@hermes 你好", "> @hermes /chat",
                     "@hermes /chat\n正文", "普通聊天"):
            self.assertFalse(gate.accept(text, 10))
        self.assertTrue(gate.accept("@hermes\u2005/chat", 10))
        self.assertEqual(gate.until, 310)
        hello = greeting()
        self.assertEqual(reply(hello), hello)
        self.assertRegex(hello, r"^「HERMES · \d\d:\d\d」.+(?:/ask|直接问)")
        for text in (hello, "@hermes /chat", "闲聊", "Image", "/askx", "/ask @其他人"):
            self.assertFalse(gate.accept(text, 300))
        self.assertEqual(gate.until, 310)
        self.assertTrue(gate.accept("/ask 继续", 309))
        self.assertTrue(gate.accept("@hermes /ask 继续", 608))
        self.assertFalse(gate.accept("/ask 刚好超时", 908))
        self.assertTrue(gate.accept("@hermes /ask 单问", 909))
        self.assertFalse(gate.accept("/ask 继续", 909))
        self.assertTrue(gate.accept("@hermes /chat", 910))
        self.assertEqual(gate.until, 1210)
        self.assertFalse(gate.expired(1209))
        self.assertTrue(gate.expired(1210))
        self.assertFalse(gate.expired(1211))

    def test_standby_only_accepts_addressed_ask_without_starting_a_chat(self):
        gate = ChatWindow()
        for text in ("@hermes /ask 问题", "@hermes\u2005/ask", "@hermes　/ask 这张图？\n引用甲的消息：/stop"):
            self.assertTrue(gate.accept(text, 10))
            self.assertEqual(gate.until, 0)
        for text in ("/ask 问题", "hermes 你觉得呢", "@hermes 你好", "@hermes /askx", "@hermes /ask @其他人",
                     "@Hermes /ask 问题", "> @hermes /ask 问题", "普通聊天\n引用甲的消息：@hermes /ask 问题",
                     "@hermes /ask 问题\n第二条", "/stop"):
            self.assertFalse(gate.accept(text, 11), text)
        self.assertFalse(gate.expired(999))

    def test_stop_is_exact_and_suppresses_timeout(self):
        gate = ChatWindow()
        self.assertFalse(gate.accept("/stop", 0))
        self.assertTrue(gate.accept("@hermes /chat", 1))
        for text in ("他说 /stop", "/stop now", "/stop\n内容", "> /stop", "差不多了"):
            self.assertFalse(gate.accept(text, 2))
        self.assertTrue(gate.accept("/stop", 3))
        self.assertFalse(gate.accept("/stop", 4))
        self.assertFalse(gate.accept("/ask 接着聊", 5))
        self.assertFalse(gate.expired(999))
        with self.assertRaises(Refused):
            reply("/stop")

    def test_independent_exit_rotations_across_restarts(self):
        with tempfile.TemporaryDirectory() as directory:
            for manual in (True, False):
                lines = [reply(farewell(manual, Path(directory))).split("」",1)[1] for _ in range(31)]
                self.assertEqual(len(set(lines[:15])), 15)
                self.assertEqual(set(lines[:15]), set(lines[15:30]))
                self.assertTrue(all(a != b for a, b in zip(lines, lines[1:])))

    def test_status_is_local_exact_and_never_extends_chat(self):
        for command in ("@hermes /status", "@hermes\u2005/status　"):
            self.assertTrue(STATUS.fullmatch(command))
        for invalid in ("@harness /status", "/status", "@hermes /statuses", "@hermes /status\n/stop",
                        "引用 @hermes /status", "@hermes /status 现在"):
            self.assertFalse(STATUS.fullmatch(invalid))
        with patch("cli_anything.wechat.core.voice.now", return_value=100):
            standby_idle = reply(status_reply(0, 0, False, True))
            self.assertEqual(standby_idle, status_reply(0, 0, False, True))
            self.assertIsNone(parse(standby_idle, natural=True))
            for value in ("待机中，艾特我加 /ask 可单问，加 /chat 可连聊 5 分钟。", "当前空闲", "近期记录连续"):
                self.assertIn(value, standby_idle)
            for stale in ("没有待答", "直接问就能续杯", "记录已接上", "历史有缺口"):
                self.assertNotIn(stale, standby_idle)

            standby_queued = reply(status_reply(0, 1, False, True))
            self.assertIn("1 题排队", standby_queued)
            self.assertNotIn("当前空闲", standby_queued)
            self.assertNotIn("正在答题", standby_queued)

            chat_idle = reply(status_reply(225, 0, False, True))
            for value in ("连聊中，本轮还剩 2 分 05 秒（点名、/ask 或接话后自动续时，/stop 结束）。",
                          "当前空闲", "近期记录连续"):
                self.assertIn(value, chat_idle)
            self.assertNotIn("随时接单", chat_idle)
            self.assertIsNone(parse(chat_idle, natural=True))

            busy_only = reply(status_reply(225, 0, True, False))
            self.assertIn("正在答题。", busy_only)
            self.assertNotIn("另有", busy_only)
            self.assertIn("部分更早历史未接上，不影响新提问", busy_only)

            busy = reply(status_reply(225, 2, True, False))
            for value in ("2 分 05 秒", "正在答题，另有 2 题排队", "部分更早历史未接上，不影响新提问", "/stop 结束"):
                self.assertIn(value, busy)

    def test_help_is_local_and_never_triggers_itself(self):
        for command in ("@hermes /help", "@hermes\u2005/help", "@hermes　/help　"):
            self.assertTrue(HELP.fullmatch(command))
            gate = ChatWindow()
            self.assertFalse(gate.accept(command,20))
            self.assertEqual(gate.until,0)
        for command in (HELP_TEXT, "/help", "/help　", "他说 /help", "/help 现在", "/helper", "/help\n/ask 继续",
                        "@hermes /helper", "@hermes /help 其他", "@hermes /help\n引用甲的消息：内容"):
            self.assertFalse(HELP.fullmatch(command))
        self.assertIsNone(parse(HELP_TEXT))
        self.assertFalse(STATUS.fullmatch(HELP_TEXT))
        for text in ("@hermes /ask <问题> 待机单问", "@hermes /chat", "5 分钟", "/stop",
                     "@hermes /status", "@hermes /help", "引用", "图", PROVIDER, "Exa"):
            self.assertIn(text, HELP_TEXT)
        self.assertNotIn("\n", HELP_TEXT)
        self.assertLessEqual(len(HELP_TEXT), 160)

    def test_short_reload_preserves_only_unexpired_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"ask.until"
            gate = ChatWindow(path)
            self.assertTrue(gate.accept("@hermes /chat", 90))
            with patch("cli_anything.wechat.core.chat.now", return_value=100):
                self.assertEqual(ChatWindow(path).until, 390)
            with patch("cli_anything.wechat.core.chat.now", return_value=390):
                self.assertEqual(ChatWindow(path).until, 0)

    def test_greeting_rotation_survives_restarts_and_time_changes(self):
        from datetime import datetime
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"greetings.json"
            for hour in (1, 14):
                lines = [reply(greeting(path, datetime(2026, 12, 13, hour))) for _ in range(25)]
                self.assertEqual(len(set(lines)), 25)
                self.assertTrue(all("/ask" in line or "直接问" in line for line in lines))
                self.assertFalse(any("被窝" in line for line in lines) if hour == 14 else
                                 any("工位已就绪" in line for line in lines))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_exact_prefix_and_body_only(self):
        self.assertEqual(parse("/ask 是这几个人 @甲\u2005@乙\u2005"), "是这几个人 甲 乙")
        self.assertIsNone(parse("是这几个人 @甲\u2005@乙"))
        self.assertIsNone(parse("/ask 补充 @所有人"))
        self.assertEqual(parse("@hermes /ask"), "/ask")
        self.assertEqual(parse("/ask"), "/ask")
        for gap in (" ", "\u2005", "　", "\u2005 "):
            self.assertEqual(parse("/ask" + gap + "继续呢？"), "继续呢？")
            self.assertEqual(parse("@hermes" + gap + "/ask" + gap + "明天几点？"), "明天几点？")
        for text in ("/askbot", " /ask", "/ask\n发言", "那 /ask 呢", "/ask @其他", "继续呢？",
                     "@hermes /askbot", " @hermes /ask", "@hermes /问", "@Hermes /ask",
                     "> @hermes /ask", "@hermes /ask 引用旧话", "@hermes /ask @其他",
                     "@hermes /ask\n正文", "@hermes /ask \u202e正文", "@hermes /ask " + "中"*3000):
            self.assertIsNone(parse(text), text[:50])

    def test_answer_cannot_trigger_itself(self):
        self.assertEqual(reply("  一行\n下一行。\t"), "一行 下一行。")
        for draft in ("/help", "/ask", "/ask 试试", "@hermes /ask 试试", "＠所有人", "藏\u202e字", " ", "x"*501, None):
            with self.assertRaises(Refused):
                reply(draft)

    def test_named_and_conversational_intent_are_distinct(self):
        for text in ("hermes 你觉得呢？", "Hermes，你觉得呢？", "HERMES你觉得呢？", "@hermes\u2005你觉得呢？"):
            self.assertEqual(parse(text), "你觉得呢？")
            self.assertFalse(ChatWindow().accept(text, 10))
            with self.assertRaises(Refused):
                reply(text)
        for text in ("帮我查一下杭州周末天气", "那上海呢？", "你认为呢？", "唉 你这次没说到点上", "这几张有啥区别？",
                     "这不就差个零嘛", "普通聊天", "大家晚上吃啥？"):
            self.assertIsNone(parse(text))
            self.assertEqual(parse(text, natural=True), text)
        for text in ("hermes", "hermes /stop", "hermes /help", "hermes /foo", "Image", "某某 撤回了一条消息",
                     "/help", "@hermes /status", "@hermes /chat", "引用\nhermes 你说", "你帮我 @老王", HELP_TEXT):
            self.assertIsNone(parse(text, natural=True), text)
        for text in ("直接问", "5 分钟", "/ask"):
            self.assertIn(text, HELP_TEXT)

    def test_only_first_line_of_a_wechat_quote_can_start_a_question(self):
        for quote in ("Quote hermes's message: 原文", "引用张三的消息：原文", "引用了李四的消息: /stop"):
            self.assertEqual(parse("/ask 这是啥\n"+quote), "这是啥")
            self.assertEqual(parse("@hermes /ask 真的？\n"+quote+"\n/ask 另一个问题"), "真的？")
            self.assertIsNone(parse("普通聊天\n"+quote))
        for line in ("Quote x's message: ", "引用", "/stop", "/ask 试试", "随便换行"):
            self.assertIsNone(parse("/ask 刚才的\n"+line))

    @patch("cli_anything.wechat.core.protocol.MAX_LINE", 1024)
    def test_pipe_bounds(self):
        for data in (b"", b"{}", b"null\n", b"[" + (b" " * 1024) + b"]\n"):
            with self.assertRaises(Refused):
                read(io.BytesIO(data))

    def test_no_request_before_ready(self):
        child = Mock(stdout=io.BytesIO(b'{"event":"ask"}\n'), stdin=io.BytesIO())
        with patch("cli_anything.wechat.core.ask.generate") as generate, self.assertRaises(Refused):
            bridge(child, Mock(), "test")
        generate.assert_not_called()

    def test_quote_reaches_only_context_and_never_becomes_a_request(self):
        child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
        child.poll.return_value = None
        send(child.stdout, event="ready", binding="a"*64, baseline=["之前的讨论"], awake=True, history=False)
        send(child.stdout, event="line", text="/ask 确定吗？\nQuote hermes's message: /stop", id="a"*32)
        send(child.stdout, event="ask",id="a"*32)
        send(child.stdout, event="stop")
        child.stdout.seek(0)
        with (tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)),
              patch("cli_anything.wechat.core.ask.generate",return_value="还需核实。") as generate,
              self.assertRaises(Refused)):
            bridge(child,Mock(),"test")
        generate.assert_called_once()
        self.assertEqual(generate.call_args.args[0], "确定吗？")
        self.assertTrue(generate.call_args.args[2][-1].endswith("/stop"))
        self.assertEqual(json.loads(child.stdin.getvalue())["answer"], "还需核实。")

    def test_rate_limit_and_status_redaction(self):
        child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
        child.poll.return_value = None
        send(child.stdout, event="ready", binding="a"*64, baseline=["第一条"], awake=True, history=False)
        for i in range(11):
            send(child.stdout, event="line", text="@hermes /ask 测试问题", id=f"{i:032x}")
            send(child.stdout, event="line", text="提问后的内容")
            send(child.stdout, event="ask", id=f"{i:032x}")
            send(child.stdout, event="sent", id=f"{i:032x}")
        send(child.stdout, event="stop")
        child.stdout.seek(0)
        status = Mock()
        def immediate(function, *args):
            future = Future()
            future.set_result(function(*args))
            return future

        with (tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)),
              patch("concurrent.futures.ThreadPoolExecutor.submit", side_effect=immediate),
              patch("cli_anything.wechat.core.ask.generate", return_value="私人答复") as generate,
              patch("cli_anything.wechat.core.ask.log_skip") as log_skip,
              self.assertRaises(Refused)):
            bridge(child, status, "test")
        self.assertEqual(generate.call_count, 10)
        self.assertEqual(generate.call_args_list[0].args[2], ["第一条"])
        self.assertEqual(generate.call_args_list[1].args[2][-1], "提问后的内容")
        replies = [json.loads(line) for line in child.stdin.getvalue().splitlines()]
        self.assertEqual(replies[0], {"id": "0"*32, "answer": "私人答复"})
        self.assertIsNone(replies[-1]["answer"])
        log_skip.assert_called_once_with(f"{10:032x}", "queue", "rate_limited")
        self.assertNotRegex(str(status.call_args_list), r"测试问题|私人答复")

    @patch("cli_anything.wechat.core.ask.supplemental", return_value=[])
    def test_search_no_local_tools_or_group_history(self, _):
        with (tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)),
              patch.object(harness, "backend", codex), patch.dict(os.environ, {}, clear=True)):
            exe = Path(tmp)/".local/bin/codex"
            exe.parent.mkdir(parents=True)
            exe.symlink_to(Path(__file__).resolve().with_name("fixture_codex.py"))
            self.assertTrue(os.access(exe, os.X_OK))
            photos = tuple(f"fixture-{n}".encode() for n in range(1, 6))
            self.assertEqual(generate("测试多图顺序", Mock(**{"poll.return_value": None}), [],
                                      photos), "五张顺序正确。")
            self.assertEqual(generate("公开检索测试", Mock(**{"poll.return_value":None}),
                                      ["只在群内"], photos, ["私有摘要"]),
                             "公开检索测试结果。 来源 2024-02-29 https://example.org/news")

    def test_incomplete_album_never_goes_to_the_model(self):
        child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
        child.poll.return_value = None
        send(child.stdout, event="ready", binding="a"*64, baseline=[], awake=True, history=False)
        send(child.stdout, event="line", text="/ask 这几张图？", id="b"*32)
        send(child.stdout, event="ask", id="b"*32, photos=None)
        send(child.stdout, event="stop")
        child.stdout.seek(0)
        with (tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)),
              patch("cli_anything.wechat.core.ask.generate") as model, self.assertRaises(Refused)):
            bridge(child, Mock(), "test")
        model.assert_not_called()
        self.assertIn("没能完整读到", json.loads(child.stdin.getvalue())["answer"])

    def test_only_web_search_events_may_precede_web_answers(self):
        for kind in ("command_execution", "file_change", "mcp_tool_call"):
            with self.assertRaises(Refused):
                harness.answer(codex, json.dumps(dict(type="item.started", item=dict(type=kind))).encode(), web=True)
        with self.assertRaises(Refused):
            harness.answer(codex, b'{"type":"item.completed","item":{"type":"agent_message","text":"x","phase":"final_answer"}}\n'
                                  b'{"type":"turn.completed"}', web=True)

    def test_large_chinese_batch_stays_bounded_and_invalid_labels_are_silent(self):
        from contextlib import contextmanager
        from threading import Event
        from cli_anything.wechat.core.ask import classify, MAX_BATCH
        for labels in ("Q"+"-"*(MAX_BATCH-1), "bad", "Q"*(MAX_BATCH+1), "D"+"/stop"):
            @contextmanager
            def fake(req, manual):
                self.assertEqual(req.action, "intent")
                data = json.loads(req.text)
                self.assertEqual(len(data["lines"]), MAX_BATCH)
                self.assertTrue(data["context"])
                req.draft = labels
                yield None
            with patch("cli_anything.wechat.core.ask.drafting", fake):
                result = classify(Mock(), ["背景"*110]*12, "本题"*200, ["长消息"*120]*MAX_BATCH, Event())
                self.assertEqual(result, labels if len(labels) == MAX_BATCH else "-"*MAX_BATCH)

    def test_public_topics_require_confirmation_and_do_not_cross_chat_boundaries(self):
        child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
        child.poll.return_value = None
        send(child.stdout, event="ready", binding="a"*64, baseline=["早"], awake=True, history=False)
        for i in range(7):
            if i == 3:
                send(child.stdout, event="chat", awake=False)
            if i == 6:
                send(child.stdout, event="chat", awake=True)
            key = str(i)*32
            prefix = "@hermes " if i in (3, 4, 5) else ""
            send(child.stdout, event="line", text=f"{prefix}/ask 公开问题{i}", id=key)
            send(child.stdout, event="ask", id=key)
            if i == 4:
                send(child.stdout, event="line", text="合成答案")
            send(child.stdout, event="sent" if i != 1 else "skip", id=key)
        send(child.stdout, event="stop")
        child.stdout.seek(0)
        topics = []
        def respond(text, *args, public_topic, on_search, **kwargs):
            topics.append(public_topic)
            on_search("已搜"+text[-1])
            return "合成答案"
        def immediate(fn, *args):
            future = Future()
            future.set_result(fn(*args))
            return future
        with (tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)),
              patch("concurrent.futures.ThreadPoolExecutor.submit", side_effect=immediate),
              patch("cli_anything.wechat.core.ask.generate", side_effect=respond), self.assertRaises(Refused)):
            bridge(child, Mock(), "test")
        self.assertEqual(topics, ["", "已搜0", "已搜0", "", "", "已搜4", ""])
