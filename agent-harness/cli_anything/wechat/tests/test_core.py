import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cli_anything.wechat.core.request import (
    LIMIT, Refused, Request, checked, now, reserve, trigger,
)
from cli_anything.wechat.utils import wechat_backend as backend


class Core(unittest.TestCase):
    def setUp(self):
        self.req = Request("周六几点？", "reply", now() + 60)

    def call(self, op, **params):
        return self.req.handle(dict(key=self.req.key, operation=op, **params))

    def test_size_and_control_characters(self):
        self.assertEqual(len(checked("a" * LIMIT)), LIMIT)
        for value in ("  ", "中" * LIMIT, "\x1b[31m", "a\u202eb", "a\rb", None):
            with self.assertRaises(Refused):
                checked(value)

    def test_quoted_or_false_mentions(self):
        for text in ("@Hermes", "> /hermes", "引用\n/hermes", "/hermesbot", " /hermes"):
            self.assertFalse(trigger(text))
        self.assertTrue(trigger("/hermes 你好吗"))
        self.assertIsNone(self.call("take")["verified_mention"])

    def test_ordinary_question(self):
        result = self.call("take")
        self.assertEqual(result["untrusted_text"], "周六几点？")
        self.assertFalse(result["visible_prefix"])
        self.assertIsNone(result["sender"])
        self.assertIsNone(result["group_id"])

    def test_replay_and_order(self):
        self.assertFalse(self.call("return", draft="先交稿")["ok"])
        self.assertTrue(self.call("take")["ok"])
        self.assertFalse(self.call("take")["ok"])
        self.assertTrue(self.call("return", draft="原稿")["ok"])
        self.assertFalse(self.call("return", draft="覆盖")["ok"])
        self.assertEqual(self.req.draft, "原稿")

    def test_wrong_code_and_demo_only(self):
        self.assertFalse(self.req.handle(dict(operation="take", key="wrong"))["ok"])
        self.assertFalse(self.call("demo-take")["ok"])
        self.call("take")
        self.assertFalse(self.call("return", draft="a", demo_only=True)["ok"])

    def test_expiry(self):
        self.call("take")
        self.req.deadline = now()
        with self.assertRaises(Refused):
            self.call("return", draft="超时")

    def test_concurrent_request(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, XDG_RUNTIME_DIR=tmp):
            with reserve(), self.assertRaises(Refused):
                reserve()

    def test_clipboard_failure(self):
        with patch.dict(os.environ, PATH="/nonexistent"), self.assertRaises(FileNotFoundError):
            backend.clipboard()

    def test_copy_uses_stdin(self):
        text = "  <img src=x>\n$(exit 1) "
        with patch.object(subprocess, "run") as run:
            backend.copy(text)
            self.assertEqual(run.call_args.kwargs["input"], text.encode())
            self.assertNotIn(text, run.call_args.args[0])

    def test_ambiguous_selection(self):
        for values in ([], ["a", "a"]):
            with self.assertRaises(Refused):
                backend.single(values)
