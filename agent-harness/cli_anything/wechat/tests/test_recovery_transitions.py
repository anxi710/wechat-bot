"""Replay reconnects against a private synthetic log and the desktop protocol."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core import ask

BASE = ["甲", "乙"]
QUESTION = "@hermes /ask 周末去哪？"
FIRST = dict(event="line", text=QUESTION, id="a"*32)


class RecoveryTransitions(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.enterContext(patch.object(ask.DailyMemory, "maintain"))
        self.enterContext(patch.object(ask, "generate", return_value="合成答复"))
        self.checkpoint = home / "catchup"

    def connect(self, screen, *events, awake=False, older=False, output=None, error="监听已停止"):
        child = Mock(stdout=io.BytesIO(), stdin=output or io.BytesIO())
        child.poll.return_value = None
        ask.send(child.stdout, event="ready", binding="c"*64, baseline=screen, history=True, awake=awake)
        if older:
            ask.send(child.stdout, event="older", rows=[], end=True)
        ask.send(child.stdout, event="restored")
        for event in events:
            ask.send(child.stdout, **event)
        ask.send(child.stdout, event="stop")
        child.stdout.seek(0)
        with self.assertRaisesRegex(ask.Refused, error):
            ask.bridge(child, Mock(), "desktop", recovery_path=self.checkpoint)
        return next(msg for msg in map(json.loads, child.stdin.getvalue().splitlines()) if "resume" in msg)

    def test_identical_offline_question_cannot_claim_pending_single(self):
        self.connect(BASE, FIRST, dict(event="ask", id=FIRST["id"]))
        screen = BASE + [QUESTION, QUESTION]
        wrong = dict(event="resume", text=QUESTION, offset=1, id="b"*32)
        plan = self.connect(screen, wrong, error="补答与原群断点不符")
        self.assertEqual(plan["singles"], [2])
        self.assertFalse(plan["awake"])

    def test_lost_write_ack_retires_only_the_authorized_question(self):
        class BrokenAck(io.BytesIO):
            def write(self, data):
                if json.loads(data) == {"write": FIRST["id"]}:
                    raise BrokenPipeError
                return super().write(data)

        second = dict(event="line", text="@hermes /ask 几点集合？", id="b"*32)
        with self.assertRaises(BrokenPipeError):
            self.connect(BASE, FIRST, second, dict(event="ask", id=FIRST["id"]),
                         dict(event="writing", id=FIRST["id"]), output=BrokenAck())
        plan = self.connect(BASE + [QUESTION, second["text"]])
        self.assertEqual(plan["resume"], [second["text"]])
        self.assertEqual(plan["singles"], [1])

    def test_offline_stop_overrides_awake_and_later_wake(self):
        self.connect(BASE, FIRST, awake=True)
        screen = BASE + [QUESTION, "/stop", "@hermes /chat", "/ask 新问题"]
        plan = self.connect(screen, awake=True)
        self.assertEqual(plan, {"connected": True, "awake": False, "resume": []})
        self.assertEqual(self.connect(screen), plan)

    def test_ambiguous_overlap_revokes_pending_even_if_next_view_is_unique(self):
        self.connect(BASE, FIRST)
        screen = BASE + [QUESTION]
        self.assertEqual(self.connect(screen * 2, older=True),
                         {"connected": False, "awake": False, "resume": []})
        self.assertEqual(self.connect(screen), {"connected": True, "awake": False, "resume": []})
