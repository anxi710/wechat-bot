"""Synthetic Claude Code streams and private credential checks. No provider is contacted."""
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core import ask, claude, draft, harness
from cli_anything.wechat.core.request import Refused, Request, now, packet
from cli_anything.wechat.utils import wechat_backend


INIT = dict(type="system", subtype="init", permissionMode="dontAsk", tools=[], mcp_servers=[],
            apiKeySource="ANTHROPIC_API_KEY")
OK = dict(type="result", subtype="success", stop_reason="end_turn", permission_denials=[], is_error=False)
URL = "https://example.org/post"
CITATION = f"2026-01-01 {URL} 示例"


def assistant(**block):
    return dict(type="assistant", message={"role": "assistant", "content": [block]})


def stream(*events):
    return b"\n".join(map(packet, events)) + b"\n"


TEXT = assistant(type="text", text=CITATION)
SEARCH = assistant(type="tool_use", id="w", name="WebSearch", input={"query": "test"})
SOURCE = dict(type="user", message={"content": [dict(type="tool_result", tool_use_id="w")]},
              tool_use_result={"query": "test", "results": [{"content": [{"url": URL}]}]})


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}, clear=True))

    def test_private_key_rejects_symlink_mode_multiline_and_empty_override(self):
        key = self.home / ".config/hermes-wechat/anthropic.key"
        key.parent.mkdir(parents=True)
        with self.assertRaises(Refused):
            claude.credentials()["ANTHROPIC_API_KEY"]
        key.write_text("fixture\n")
        for mode in (0o400, 0o600):
            key.chmod(mode)
            self.assertEqual(claude.credentials()["ANTHROPIC_API_KEY"], "fixture")
        key.chmod(0o644)
        with self.assertRaises(Refused):
            claude.credentials()["ANTHROPIC_API_KEY"]
        key.chmod(0o600)
        key.write_text("one\ntwo")
        with self.assertRaises(Refused):
            claude.credentials()["ANTHROPIC_API_KEY"]
        key.write_text("fixture")
        key.symlink_to(key.rename(self.home / "other"))
        with self.assertRaises(Refused):
            claude.credentials()["ANTHROPIC_API_KEY"]
        os.environ.update(ANTHROPIC_API_KEY="synthetic", ANTHROPIC_AUTH_TOKEN="synthetic")
        self.assertEqual(claude.credentials()["ANTHROPIC_API_KEY"], "synthetic")
        self.assertNotIn("synthetic", wechat_backend.helper_env().values())
        os.environ["ANTHROPIC_API_KEY"] = ""
        with self.assertRaises(Refused):
            claude.credentials()["ANTHROPIC_API_KEY"]

    def test_data_stays_in_stdin_and_tools_are_scoped_to_separate_search(self):
        os.environ.update(ANTHROPIC_API_KEY="fixture-key", ANTHROPIC_BASE_URL="ignored", CODEX_HOME="ignored")
        with (patch.object(harness, "backend", claude), patch.object(harness, "executable", return_value="/test/claude"),
              patch.object(subprocess, "Popen") as launch):
            proc = launch.return_value
            proc.returncode = 0
            for task in ("reply", "summary", "intent", "daily", "ask", "web"):
                web = task == "web"
                photos = [b"one", b"two"] if task == "ask" else []
                tools = ["WebSearch"] if web else []
                events = [SEARCH, SOURCE] if web else []
                proc.communicate.return_value = (stream(INIT | dict(tools=tools), *events, TEXT,
                                                        OK | dict(result=CITATION)), None)
                req = Request("输入文字", task, now()+10)
                with draft.drafting(req, False, history=["历史"], memories=["日记"], photos=photos) as poll:
                    poll()
                self.assertEqual(req.draft, CITATION)
                args, = launch.call_args.args
                env = launch.call_args.kwargs["env"]
                self.assertEqual(env["ANTHROPIC_API_KEY"], "fixture-key")
                self.assertNotIn("ignored", env.values())
                self.assertFalse(Path(env["HOME"]).exists())
                self.assertFalse(any(x in str(args) for x in ("输入文字", "fixture-key")))
                self.assertTrue({"--restricted", "--strict-mcp-config", "--disable-slash-commands",
                                 "--no-session-persistence"} <= set(args))
                for flag, value in (("--tools", ",".join(tools)), ("--permission-mode", "dontAsk"),
                                    ("--setting-sources", ""), ("--model", "sonnet")):
                    self.assertEqual(args[args.index(flag)+1], value)
                self.assertEqual("--bare" in args, not web)
                self.assertEqual("--allowedTools" in args, web)
                content = json.loads(proc.communicate.call_args.args[0])["message"]["content"]
                payload = json.loads(content[0]["text"])
                self.assertEqual([base64.b64decode(b["source"]["data"]) for b in content[1:]], photos)
                if task == "ask":
                    self.assertEqual(payload["prior_group_messages"], ["历史"])
                    self.assertEqual(payload["earlier_group_summaries"], ["日记"])
                else:
                    self.assertEqual(payload, {"untrusted_text": "输入文字"})

    def test_reject_incomplete_or_untrusted_turn(self):
        end = OK | dict(result=CITATION)
        for field in (dict(tools=["Bash"]), dict(permissionMode="default"), dict(mcp_servers=["x"]),
                      dict(apiKeySource="unknown"), dict(plugins=[{"path": "external"}])):
            with self.assertRaises(Refused):
                harness.answer(claude, stream(INIT | field, TEXT, end))
        for events in ((TEXT, end), (INIT, end), (INIT, TEXT), (INIT, INIT, TEXT, end),
                       (INIT, TEXT, TEXT, end), (INIT, TEXT, end, end), (INIT, SEARCH, TEXT, end),
                       (INIT, TEXT | {"error": "bad"}, end), (INIT, TEXT, end | {"result": "changed"}),
                       (INIT, TEXT, end | {"permission_denials": ["Read"]}),
                       (INIT, TEXT, end | {"stop_reason": "max_tokens"}), (INIT, TEXT, end | {"is_error": True})):
            with self.assertRaises(Refused):
                harness.answer(claude, stream(*events))

    def test_citation_requires_a_matching_search_then_an_answer(self):
        start = INIT | dict(tools=["WebSearch"])
        end = OK | dict(result=CITATION)
        for events in ((), (SEARCH,), (SOURCE,), (SEARCH, SEARCH, SOURCE), (SEARCH, SOURCE, SOURCE),
                       (SEARCH, SOURCE | dict(tool_use_result=dict(query="other", results=[])))):
            with self.assertRaises(Refused):
                harness.answer(claude, stream(start, *events, TEXT, end), web=True)
        with self.assertRaises(Refused):
            harness.answer(claude, stream(start, SEARCH, TEXT, SOURCE, end), web=True)
        fake = SOURCE | dict(tool_use_result=dict(query="test", results=[URL]))
        self.assertEqual(harness.answer(claude, stream(start, SEARCH, fake, TEXT, end), web=True), "NO_SOURCE")

    def test_no_secondary_request_or_send_after_failure(self):
        os.environ["ANTHROPIC_API_KEY"] = "synthetic"
        text = "WEB_LOOKUP recent 测试"
        child = Mock(stdin=io.BytesIO(), **{"poll.return_value": None})
        with (patch.object(harness, "backend", claude), patch.object(harness, "executable", return_value="/test/claude"),
              patch.object(subprocess, "Popen") as launch, patch.object(ask, "supplemental") as exa):
            for code, guard in [(1, INIT), (0, INIT | dict(tools=["Read"]))]:
                launch.return_value.returncode = code
                launch.return_value.communicate.return_value = (
                    stream(guard, assistant(type="text", text=text), OK | dict(result=text)), None)
                question = ask.Question("测试", [], [], ask.ChatSession(False))
                ask.deliver(child, "id", question, False, (), None, ())
            exa.assert_not_called()
            self.assertEqual(launch.call_count, 2)
            self.assertEqual(child.stdin.getvalue(), stream(dict(id="id", answer=None))*2)

    def test_host_uses_only_private_file_and_forwards_name_without_key(self):
        root = Path(__file__).resolve().parents[4]
        (self.home/"hermes-wechat").mkdir()
        binary = self.home/".local/bin/claude"
        binary.parent.mkdir(parents=True)
        binary.touch(mode=0o700)
        env = dict(os.environ, WX_HARNESS="claude", XDG_RUNTIME_DIR=str(self.home), ANTHROPIC_API_KEY="inherited")
        # Import the host in a fresh interpreter to exercise the startup selection.
        probe = """\
import os, runpy, sys
from unittest.mock import patch
sys.path.insert(0, "agent-harness")
from cli_anything.wechat.core import ask
sys.argv = ["wx-ask", "host", "a"*64, "claude"]
with patch("subprocess.Popen") as start, patch.object(ask, "bridge") as bridge:
    try:
        runpy.run_path("wx-ask")
    except ask.Refused as exc:
        assert "anthropic.key" in str(exc)
        start.assert_not_called()
        sys.exit(3)
    except SystemExit as exc:
        assert exc.code == 0
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert "Anthropic" in ask.HELP_TEXT and "WX_HARNESS=claude" in start.call_args.args[0]
    assert "fixture-key" not in str(start.call_args)
    bridge.assert_called_once()
"""
        def run():
            return subprocess.run([sys.executable, "-IB", "-c", probe], cwd=root, env=env, timeout=5).returncode

        self.assertEqual(run(), 3)
        key = self.home/".config/hermes-wechat/anthropic.key"
        key.parent.mkdir(parents=True)
        key.write_text("fixture-key")
        key.chmod(0o600)
        self.assertEqual(run(), 0)

    def test_unknown_harness_cannot_be_a_command(self):
        cli = Path(__file__).resolve().parents[4] / "wx-hermes"
        env = dict(os.environ, WX_HARNESS="claude --tools Bash")
        result = subprocess.run([sys.executable, "-IB", cli, "status"], env=env, capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"WX_HARNESS", result.stderr)
