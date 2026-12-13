"""Run as separate processes, just as the listener and desktop do."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class IdentityTests(unittest.TestCase):
    def run_as(self, name, script):
        return subprocess.run([sys.executable, "-B", "-c", script], timeout=8,
                              cwd=Path(__file__).resolve().parents[3], capture_output=True,
                              env=dict(os.environ, WX_BOT_NAME=name), text=True)

    def test_custom_name_reaches_every_group_command(self):
        for name in ("小助手", "Panda_7", "阿布-2"):
            with self.subTest(name=name):
                result = self.run_as(name, """
import os
from cli_anything.wechat.core import ask
from cli_anything.wechat.core.request import trigger
from cli_anything.wechat.utils.watch import FIXED
n = os.environ["WX_BOT_NAME"]
at = "@" + n
w = ask.ChatWindow()
assert w.accept(at+"\\u2005/ask 你好",1) and not w.until
assert not w.accept("@hermes /ask 你好",1)
assert w.accept(at+" /chat",2) and w.until == 302
assert w.accept(n+"，你觉得呢？",3) and w.until == 303
assert not w.accept("@hermes /ask 旧名",4)
assert ask.parse("@hermes /ask 旧名", natural=True) is None
assert ask.parse(n, natural=True) is None
assert ask.HELP.fullmatch(at+" /help") and not ask.HELP.fullmatch("/help")
assert ask.STATUS.fullmatch(at+" /status") and not ask.STATUS.fullmatch("@hermes /status")
assert not ask.WAKE.fullmatch("@hermes /chat")
assert trigger("/"+n+" 你好") and not trigger("/hermes 你好")
for line in (ask.HELP_TEXT,ask.status_reply(0,0,False,True),ask.greeting(),ask.farewell(True,None),FIXED):
    assert n in line and "hermes" not in line.lower(), line
assert at+" /ask" in ask.HELP_TEXT and w.accept("/stop",5) and not w.until
""")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_explicit_mention_cannot_match_a_longer_nickname(self):
        result = self.run_as("想", """
from cli_anything.wechat.core.ask import parse, ChatWindow
w = ChatWindow()
assert w.accept("@想 /chat", 1)
for other in ("@想你\\u2005/ask 问题", "@想你 还在吗？", "@想请问，你好", "@想帮我一下"):
    assert not w.accept(other, 2), other
    assert parse(other, natural=True) is None
assert w.until == 301
assert w.accept("@想\\u2005你觉得呢？", 3)
assert w.accept("想你觉得呢？", 4)
""")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_names_do_not_enable_fallback(self):
        for name in ("", "@bot", "所有人", "ALL", "a b", "/chat", "x.*", "ab\ncd", "a"*25):
            with self.subTest(name=name):
                result = self.run_as(name, "from cli_anything.wechat.core import identity")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("名称", result.stderr)
