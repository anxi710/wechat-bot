"""Replay reconnects against a private synthetic log and the desktop protocol."""
from datetime import datetime
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core import ask, group_log, memory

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

    def test_offline_copy_cannot_hide_or_claim_interrupted_standby_singles(self):
        second = dict(event="line", text="@hermes /ask 几点集合？", id="b"*32)
        self.connect(BASE, FIRST, second)
        screen = BASE + [QUESTION, second["text"], QUESTION, "@hermes /chat"]
        first = dict(event="resume", text=QUESTION, id="c"*32, offset=4)
        self.connect(screen, first)
        plan = self.connect(screen)
        self.assertEqual(sorted(plan["singles"]), [3, 4])
        self.assertFalse(plan["awake"])

    def test_sent_duplicate_from_same_second_is_not_replayed(self):
        self.connect(BASE, awake=True)
        question, echo = "/ask A", "合成答复"
        screen = BASE + [question, question]
        with patch.object(group_log, "datetime") as clock:
            clock.now.return_value = datetime.now()
            self.connect(screen,
                         dict(event="resume", text=question, offset=2, id="a"*32),
                         dict(event="resume", text=question, offset=1, id="b"*32),
                         dict(event="resumed"),
                         dict(event="ask", id="a"*32), dict(event="writing", id="a"*32),
                         dict(event="line", text=echo), dict(event="sent", id="a"*32))
        self.assertEqual(self.connect(screen + [echo])["resume"], [question, echo])

    def test_interrupted_chat_resume_keeps_both_pending_questions(self):
        first, second = "/ask A", "/ask B"
        self.connect(BASE, dict(event="line", text=first, id="a"*32),
                     dict(event="line", text=second, id="b"*32), awake=True)
        screen = BASE + [first, second]
        self.connect(screen, dict(event="resume", text=first, offset=2, id="c"*32))
        self.assertEqual(self.connect(screen)["resume"], [first, second])

    def test_offline_questions_survive_partial_handoff_and_new_arrivals(self):
        self.connect(BASE, awake=True)
        gap = ["/ask 第一题", "群友插话", "/ask 第二题"]
        screen = BASE + gap
        self.connect(screen, dict(event="resume", text=gap[0], offset=3, id="a"*32))
        self.assertNotIn(gap[0], self.checkpoint.read_text())
        extra = ["/ask 第三题"]
        self.assertEqual(self.connect(screen + extra)["resume"], gap + extra)

    def test_completed_handoff_only_keeps_questions_accepted_by_desktop(self):
        self.connect(BASE, awake=True)
        screen = BASE + ["/ask 先问", "/ask 跳过"]
        key = "a"*32
        self.connect(screen, dict(event="resume", text=screen[-2], offset=2, id=key),
                     dict(event="skip"), dict(event="resumed"), dict(event="ask", id=key),
                     dict(event="writing", id=key))
        self.assertFalse(self.connect(screen)["resume"])

    def test_ambiguous_legacy_rows_are_not_replayed(self):
        self.connect(BASE, awake=True)
        log = group_log.GroupLog("desktop", "c"*64)
        row = dict(observed_at=datetime.now().astimezone().isoformat(), source="recovered", text="/ask A")
        with log.path.open("a") as file:
            file.write((json.dumps(row) + "\n") * 2)
        state = json.loads(self.checkpoint.read_bytes())
        state.pop("awake")
        state["waiting"] = {"a"*32: memory.digest(row)}
        self.checkpoint.write_text(json.dumps(state))
        self.assertFalse(self.connect(BASE + [row["text"]]*2)["resume"])

    def test_changed_handoff_is_rejected_even_if_the_text_still_matches(self):
        self.connect(BASE, awake=True)
        screen = BASE + ["/ask 第一题", "/ask 第二题"]
        self.connect(screen)
        state = json.loads(self.checkpoint.read_bytes())
        state["handoff"]["digest"] = "0"*64
        self.checkpoint.write_text(json.dumps(state))
        plan = self.connect(screen, awake=True)
        self.assertFalse(plan["awake"] or plan["resume"] or self.checkpoint.exists())

    def test_stop_during_interrupted_handoff_clears_the_entire_batch(self):
        self.connect(BASE, awake=True)
        screen = BASE + ["/ask 第一题", "/ask 第二题"]
        self.connect(screen, dict(event="resume", text=screen[-2], offset=2, id="a"*32))
        stopped = screen + ["/stop"]
        plan = self.connect(stopped, awake=True)
        self.assertFalse(plan["awake"] or plan["resume"])
        self.assertFalse(self.checkpoint.exists())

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
