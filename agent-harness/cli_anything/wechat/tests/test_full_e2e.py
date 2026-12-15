import fcntl
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import subprocess
import tempfile
import termios
import unittest
from unittest.mock import patch

from cli_anything.wechat import __version__
from cli_anything.wechat.core import codex, draft, harness
from cli_anything.wechat.core.request import Refused, Request, now

ROOT = Path(__file__).resolve().parents[4]


def _resolve_cli(name):
    path = shutil.which(name, path=str(ROOT))
    if not path:
        raise FileNotFoundError(name)
    return path


CLI = _resolve_cli("cli-anything-wechat")
TEXT = '  演练群\n> @Hermes\n$(echo bad) <b>不要执行</b>\n总结一下？  '
DRAFT = "周末活动待确认。\n请核对时间。"


class EndToEnd(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.env = dict(HOME=tmp, XDG_RUNTIME_DIR=tmp, PATH="/nonexistent", LANG="C.UTF-8")
        binary = Path(tmp) / ".local/bin/codex"
        binary.parent.mkdir(parents=True)
        binary.symlink_to(Path(__file__).resolve().with_name("fixture_codex.py"))
        self.assertTrue(os.access(binary, os.X_OK))
        self.invoked = Path(tmp) / "invoked"
        claude = binary.with_name("claude")
        claude.write_text('#!/bin/sh\n: > "${0%/*}/../../invoked"\nexit 1\n')
        claude.chmod(0o700)

    def command(self, *args, data=b"", ok=True):
        proc = subprocess.run([CLI, "--json", *args], input=data, capture_output=True,
                              env=self.env, timeout=6)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        self.assertNotIn(TEXT.encode(), proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def launch(self, *args, **options):
        proc = self.enterContext(subprocess.Popen([CLI, "--json", *args], env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options))
        self.addCleanup(proc.kill)
        return proc

    def test_version(self):
        output = subprocess.check_output([ROOT / "wechat-bot", "--version"], env=self.env, text=True)
        self.assertEqual(output.strip(), f"WeChat Bot, version {__version__}")
        self.assertFalse(self.invoked.exists())

    def test_help_and_status(self):
        output = subprocess.check_output([ROOT / "wx-hermes", "--help"], env=self.env, text=True)
        self.assertIn("clipboard", output)
        self.assertIn("WX_HARNESS", output)
        status = self.command("status")
        self.assertFalse(status["auto_send"])
        self.assertEqual((status["harness"], status["model"]), ("codex", "gpt-6.3-astra"))
        self.env["WX_HARNESS"] = "claude"
        status = self.command("inspect")
        self.assertEqual(status["wechat_accessibility"], "未探测")
        self.assertEqual((status["harness"], status["model"]), ("claude", "sonnet"))
        self.assertFalse(self.invoked.exists())

    def test_simulation_rejects_claude(self):
        self.env.update(WX_HARNESS="claude", WX_ISOLATED_FIXTURE="1")
        shutil.copy("/usr/bin/python3", Path(self.env["HOME"]) / "fake-wechat")
        for options in ((), ("--auto",)):
            result = self.command("watch", "--simulate", *options, ok=False)
            self.assertIn("模拟", result["error"])
        self.assertFalse(self.invoked.exists())

    def test_demo_round_trip(self):
        owner = self.launch("demo")
        key = json.loads(owner.stdout.readline())["code"]
        question = self.command("take", key)["untrusted_text"]
        self.assertIn("读书会", question)
        self.command("take", key, ok=False)
        self.command("return", key, data=DRAFT.encode())
        self.assertEqual(json.loads(owner.stdout.readline())["draft"], DRAFT)
        self.assertEqual(owner.wait(3), 0)
        self.command("take", key, ok=False)

    def test_backend_failures(self):
        self.command("take", "a" * 32, ok=False)
        self.command("stdin", data=b"\xff", ok=False)
        self.command("stdin", data=b"a" * 8193, ok=False)
        self.command("clipboard", ok=False)

    def start_tty(self, *options, text=TEXT):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)

        def attach():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        self.master = master
        proc = self.launch("stdin", "--summary", *options, pass_fds=(slave,), preexec_fn=attach)
        proc.stdin.write(text.encode())
        proc.stdin.close()
        return proc

    def read_to(self, pattern):
        buf = b""
        while not re.search(pattern.encode(), buf):
            self.assertTrue(select.select([self.master], [], [], 4)[0], buf)
            buf += os.read(self.master, 8192)
        return buf.decode().replace("\r\n", "\n")

    def test_cancel(self):
        self.cancel_before_submit("OpenAI", "Codex")

    def test_cancel_claude(self):
        self.env.update(WX_HARNESS="claude", ANTHROPIC_API_KEY="synthetic")
        self.cancel_before_submit("Anthropic", "Claude Code")

    def cancel_before_submit(self, provider, client):
        owner = self.start_tty()
        preview = self.read_to("输入 OK").partition("输入 OK")[0]
        self.assertIn(TEXT, preview)
        self.assertIn(provider, preview)
        self.assertIn(client, preview)
        self.assertFalse(self.invoked.exists())
        os.write(self.master, b"\n")
        self.assertEqual(owner.wait(3), 0)
        self.assertEqual(json.load(owner.stdout)["result"], "已取消")
        self.assertEqual(self.record(), "")
        self.assertFalse(self.invoked.exists())

    def record(self):
        return (Path(self.env["XDG_RUNTIME_DIR"]) / "wx-hermes.recent").read_text()

    def test_private_request_and_mcp(self):
        self.manual_round_trip()

    def test_claude_manual_without_credentials(self):
        self.env["WX_HARNESS"] = "claude"
        self.manual_round_trip()

    def manual_round_trip(self):
        owner = self.start_tty("--manual")
        preview = self.read_to("输入 OK")
        self.assertIn(TEXT, preview)
        self.assertIn("MCP", preview)
        os.write(self.master, b"OK\n")
        key = re.search("[0-9a-f]{32}", self.read_to("[0-9a-f]{32}"))[0]
        self.command("take", key, ok=False)
        client = self.launch("mcp")

        def rpc(method, params, seq=1):
            msg = dict(jsonrpc="2.0", method=method, params=params)
            if seq:
                msg["id"] = seq
            client.stdin.write(json.dumps(msg).encode() + b"\n")
            client.stdin.flush()
            if seq:
                self.assertTrue(select.select([client.stdout], [], [], 4)[0])
                return json.loads(client.stdout.readline())["result"]

        def tool(name, **kwargs):
            return rpc("tools/call", dict(name=name, arguments=kwargs))

        info = rpc("initialize", dict(protocolVersion="2025-11-25"))
        self.assertEqual(info["serverInfo"], dict(name="wx-hermes", version=__version__))
        rpc("notifications/initialized", {}, None)
        self.assertEqual([t["name"] for t in rpc("tools/list", {})["tools"]], ["take", "submit_draft"])
        self.assertTrue(tool("shell", command="bad")["isError"])
        self.assertTrue(tool("take", code=key, command="bad")["isError"])
        result = json.loads(tool("take", code=key)["content"][0]["text"])
        self.assertEqual(result["untrusted_text"], TEXT)
        self.assertEqual(result["action"], "summary")
        self.assertTrue(tool("take", code=key)["isError"])
        self.assertTrue(tool("submit_draft", draft="\x1b[1m")["isError"])
        self.assertFalse(tool("submit_draft", draft=DRAFT)["isError"])
        self.assertTrue(tool("submit_draft", draft="重复")["isError"])
        self.assertIn(DRAFT, self.read_to("COPY"))
        os.write(self.master, b"\n")
        self.assertEqual(owner.wait(3), 0)
        self.assertEqual(json.load(owner.stdout), {"result": "未复制"})
        self.assertFalse(owner.stderr.read())
        self.assertFalse(self.invoked.exists())
        self.assertGreater(float(self.record()), 0)
        repeat = self.start_tty()
        self.read_to("NEW")
        os.write(self.master, b"OK\n")
        self.assertEqual(repeat.wait(3), 0)
        self.assertEqual(json.load(repeat.stdout)["result"], "已取消")

    def test_cancel_after_approval(self):
        owner = self.start_tty("--manual")
        self.read_to("输入 OK")
        os.write(self.master, b"OK\n")
        key = re.search("[0-9a-f]{32}", self.read_to("[0-9a-f]{32}"))[0]
        os.write(self.master, b"\n")
        self.assertEqual(owner.wait(3), 0)
        self.assertIn("已取消", json.load(owner.stdout)["result"])
        self.assertIn("error", self.command("take", key, ok=False))

    def test_direct_summary(self):
        owner = self.start_tty()
        preview = self.read_to("输入 OK")
        self.assertIn("OpenAI", preview)
        self.assertIn("本地文件", preview)
        self.assertIn("Codex", preview)
        self.assertIn(TEXT, preview)
        self.assertFalse(self.invoked.exists())
        os.write(self.master, b"OK\n")
        self.assertIn(DRAFT, self.read_to("COPY"))
        os.write(self.master, b"\n")
        self.assertEqual(owner.wait(3), 0)
        self.assertTrue(self.invoked.exists())
        self.assertEqual(json.load(owner.stdout), {"result": "未复制"})
        self.assertFalse(owner.stderr.read())

    def test_direct_failure(self):
        owner = self.start_tty(text="fail")
        self.read_to("输入 OK")
        os.write(self.master, b"OK\n")
        self.assertNotEqual(owner.wait(4), 0)
        self.assertEqual(json.load(owner.stdout), {"error": codex.FAILED})
        self.assertFalse(owner.stderr.read())

    def test_cancel_direct_wait(self):
        owner = self.start_tty(text="timeout")
        self.read_to("输入 OK")
        os.write(self.master, b"OK\n")
        self.read_to("回车取消等待")
        os.write(self.master, b"\n")
        self.assertEqual(owner.wait(3), 0)
        self.assertEqual(json.load(owner.stdout), {"result": "已取消等待"})

    def test_direct_timeout(self):
        request = Request("timeout", "reply", now() + 10)
        with (patch.dict(os.environ, self.env, clear=True), patch.object(harness, "backend", codex),
              patch.object(harness, "TIMEOUT", .5)):
            with self.assertRaisesRegex(Refused, "超时"), draft.drafting(request, False) as poll:
                while request.draft is None:
                    poll()
        self.assertTrue(self.invoked.exists())
        self.assertIsNone(request.draft)

    def test_unexpected_tool_or_partial_result(self):
        for raw in (b'{"type":"item.started"}', b'{"type":"turn.completed"}',
                    b'{"type":"item.completed","item":{"type":"command_execution"}}',
                    b'{"type":"item.completed","item":{"type":"agent_message","phase":"final_answer","text":"partial"}}'):
            with self.assertRaises(Refused):
                harness.answer(codex, raw)
