"""Exercise the host message protocol, model subprocess and private journal fields."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core import ask, harness


class HostDiagnostics(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = home
        self.enterContext(patch.object(Path, "home", return_value=home))
        model = home / ".local/bin/codex"
        model.parent.mkdir(parents=True)
        model.symlink_to(Path(__file__).with_name("fixture_codex.py").resolve())

        self.journal = self.enterContext(socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM))
        journal_path = str(home / "journal")
        self.journal.bind(journal_path)
        self.journal.settimeout(2)
        self.enterContext(patch.object(ask, "JOURNAL_SOCKET", journal_path))
        self.enterContext(patch.object(harness, "TIMEOUT", .6))
        sender, receiver = [self.enterContext(sock) for sock in socket.socketpair()]
        sender.settimeout(3)
        self.pipe = self.enterContext(sender.makefile("rwb", buffering=0))
        wire = self.enterContext(receiver.makefile("rwb", buffering=0))
        child = Mock(stdout=wire, stdin=wire)
        child.poll.return_value = None
        self.heartbeat = Mock()
        self.status = Mock()
        self.send(event="ready", binding="b"*64, baseline=["私有历史"], awake=True, history=False)
        worker = self.enterContext(ThreadPoolExecutor(max_workers=1))
        self.addCleanup(self.stop_host, sender, worker.submit(
            ask.bridge, child, self.status, "test", heartbeat=self.heartbeat))

    def stop_host(self, sender, future):
        sender.shutdown(socket.SHUT_WR)
        with self.assertRaises(ask.Refused):
            future.result(4)

    def send(self, **event):
        ask.send(self.pipe, **event)

    def journal_message(self):
        wire = self.journal.recv(1024).decode()
        self.assertRegex(wire, r"\ASYSLOG_IDENTIFIER=wechat-ask-skip\nPRIORITY=6\n"
                               r"MESSAGE=request=[a-f0-9]{32} phase=[a-z_]+ reason=[a-z_]+"
                               r"(?: exit_code=-?[0-9]+)?\n\Z")
        return wire.splitlines()[-1].removeprefix("MESSAGE=")

    def test_actual_model_skips_and_desktop_causes_share_the_journal(self):
        for i, (question, reason) in enumerate((
                ("fail", "model_failed exit_code=1"), ("timeout", "model_timeout"),
                ("silent", "no_reply"), ("invalid", "invalid_result"))):
            key = f"{i:032x}"
            self.send(event="line", id=key, text="/ask " + question)
            self.send(event="ask", id=key)
            self.assertEqual(ask.read(self.pipe), {"id": key, "answer": None})
            self.send(event="skip", id=key)
            self.assertEqual(self.journal_message(), f"request={key} phase=model reason={reason}")

        for i, reason in enumerate(("cancelled", "recalled", "queue_full", "source_unverified"), 4):
            key = f"{i:032x}"
            if reason != "queue_full":
                self.send(event="line", id=key, text="/ask 私有原文")
            self.send(event="skip", id=key, reason=reason)
            phase = "pre_send" if reason == "source_unverified" else "queue"
            self.assertEqual(self.journal_message(), f"request={key} phase={phase} reason={reason}")

        key = "c"*32
        self.send(event="line", id=key, text="/ask 私有原文")
        self.send(event="send_guard", id=key, reason="私有错误")
        self.assertEqual(self.journal_message(), f"request={key} phase=pre_send reason=source_unverified")

    def probe(self):
        self.send(event="model_status")
        return ask.read(self.pipe)["model"]

    def test_probe_results_and_cache_use_the_real_adapter(self):
        mode = self.home / "probe-mode"
        calls = self.home / "probe-calls"
        with patch.object(ask, "PROBE_TTL", 2):
            for i, (fixture, expected) in enumerate((("ok", "ok"), ("invalid", "failed"),
                                                      ("fail", "failed"), ("timeout", "timeout")), 1):
                mode.write_text(fixture)
                limit = time.monotonic() + 4
                while self.probe() != "testing":
                    self.assertLess(time.monotonic(), limit)
                    time.sleep(.02)
                result = self.probe()
                while result == "testing":
                    self.send(event="tick")
                    self.assertLess(time.monotonic(), limit)
                    time.sleep(.02)
                    result = self.probe()
                self.assertEqual(result, expected)
                self.assertEqual(self.probe(), expected)
                self.assertEqual(calls.read_text(), "1"*i)
        self.heartbeat.assert_called()

    def test_normal_answer_can_preempt_the_probe(self):
        (self.home / "probe-mode").write_text("timeout")
        limit = time.monotonic() + 2
        while self.probe() == "busy":
            self.assertLess(time.monotonic(), limit)
            time.sleep(.01)
        self.assertEqual(self.probe(), "testing")
        key = "c"*32
        self.send(event="line", id=key, text="/ask 6*7")
        self.send(event="ask", id=key)
        self.assertEqual(ask.read(self.pipe), {"id": key, "answer": "42。"})
        result = self.probe()
        while result == "testing":
            self.assertLess(time.monotonic(), limit)
            time.sleep(.01)
            result = self.probe()
        self.assertEqual(result, "busy")
        self.send(event="writing", id=key)
        self.assertEqual(ask.read(self.pipe), {"write": key})
        self.send(event="sent", id=key)

    def test_unavailable_journal_does_not_stop_diagnostics_caller(self):
        with patch.object(ask, "JOURNAL_SOCKET", str(self.home / "missing")):
            ask.log_skip("a"*32, "model", "model_failed")
