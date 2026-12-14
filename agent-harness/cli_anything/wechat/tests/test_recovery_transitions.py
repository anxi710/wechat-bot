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
        self.generate = self.enterContext(patch.object(ask, "generate", return_value="合成答复"))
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

    def test_failed_join_survives_live_tail_and_restart_without_replay(self):
        self.connect(BASE)
        missed = ["@hermes /chat", QUESTION, "重复", "重复"]
        live = [f"新消息{i}" for i in range(24)]
        events = [dict(event="line", text=text) for text in live]
        self.assertFalse(self.connect(missed[-2:], *events, older=True)["connected"])
        screen = BASE + missed + live
        log = group_log.GroupLog("desktop", "c"*64)
        for _ in range(2):
            self.assertEqual(self.connect(screen), {"connected": True, "awake": False, "resume": []})
            self.assertEqual([row["text"] for row in log.tail(100)], screen)
            self.assertEqual([row["source"] for row in log.tail(len(live))], ["live"] * len(live))

    def test_idle_retry_after_two_failures_only_repairs_history(self):
        self.connect(BASE, FIRST)
        missed = ["@hermes /chat", QUESTION, QUESTION, "/stop"]
        live = [f"新行{i}" for i in range(22)]
        retry = dict(event="recheck", binding="c"*64, baseline=live)
        restored = dict(event="restored")
        output = io.BytesIO()
        plan = self.connect(missed[-2:], *(dict(event="line", text=t) for t in live),
                            retry, dict(event="older", rows=[], end=True), restored,
                            dict(event="sync", baseline=missed),
                            retry, dict(event="older", rows=missed, end=False),
                            dict(event="older", rows=BASE+[QUESTION], end=True), restored,
                            dict(event="line", text="随后抵达"), output=output, older=True)
        self.assertEqual(plan, {"connected": False, "awake": False, "resume": []})
        plans = [p for p in map(json.loads, output.getvalue().splitlines()) if "connected" in p]
        self.assertEqual(plans, [plan, {"connected": False}, {"connected": True}])
        log = group_log.GroupLog("desktop", "c"*64)
        records = log.tail(60)
        self.assertEqual([row["text"] for row in records], BASE+[QUESTION]+missed+live+["随后抵达"])
        self.assertEqual(records[2]["request_id"], FIRST["id"])
        self.assertEqual(len({r["row_id"] for r in records[3:7]}), len(missed))
        self.assertFalse(log.gap.exists() or self.checkpoint.exists())
        self.generate.assert_not_called()

    def test_missing_ambiguous_or_reversed_boundaries_leave_the_gap_open(self):
        self.connect(BASE)
        right = ["新甲", "新乙"]
        self.connect(right, *(dict(event="line", text=t) for t in right), older=True)
        log = group_log.GroupLog("desktop", "c"*64)
        marker, original = log.gap.read_bytes(), log.path.read_bytes()
        self.assertEqual(log.gap.stat().st_mode & 0o777, 0o600)
        for text in BASE + right:
            self.assertNotIn(text, marker.decode())
        for history in (right, BASE, right + BASE, BASE * 2 + right, BASE + right * 2,
                        BASE + ["新甲", "被替换", "新乙"]):
            with self.subTest(history=history):
                self.assertFalse(self.connect(history, older=True)["connected"])
                self.assertEqual((log.gap.read_bytes(), log.path.read_bytes()), (marker, original))
        self.assertTrue(self.connect(BASE + right)["connected"])
        self.assertFalse(log.gap.exists())
        self.assertEqual(log.path.read_bytes(), original)

    def test_wrong_group_or_lost_restore_never_commits_a_retry(self):
        self.connect(BASE)
        live = ["后甲", "后乙"]
        screen = BASE + [QUESTION] + live
        self.connect(live, *(dict(event="line", text=t) for t in live), older=True)
        log = group_log.GroupLog("desktop", "c"*64)
        original = log.path.read_bytes()
        self.connect(live, dict(event="recheck", binding="d"*64, baseline=screen),
                     older=True, error="空闲原群")
        self.connect(live, dict(event="recheck", binding="c"*64, baseline=screen),
                     dict(event="window"), older=True, error="未回到原群底部")
        self.assertTrue(log.gap.exists())
        self.assertEqual(log.path.read_bytes(), original)
        self.assertTrue(self.connect(screen)["connected"])
        self.assertEqual([row["text"] for row in log.tail(10)], screen)
        self.generate.assert_not_called()

    def test_late_stop_and_old_supplement_never_enter_a_live_handoff(self):
        self.connect(BASE)
        live = ["@hermes /chat", "/ask 已经收到"]
        self.connect(["待同步"], dict(event="chat", awake=True),
                     dict(event="line", text=live[0]),
                     dict(event="line", text=live[1], id="a"*32), older=True)
        screen = BASE + [QUESTION] + live + ["/ask 补充一下细节", "/stop"]
        self.assertEqual(self.connect(screen, awake=True), {"connected": True, "awake": False, "resume": []})
        self.assertFalse(self.checkpoint.exists())
        self.generate.assert_not_called()

    def test_confirmed_live_single_after_gap_keeps_its_own_offset(self):
        self.connect(BASE)
        live = ["新消息", QUESTION]
        self.connect(["待同步"], dict(event="line", text=live[0]), FIRST, older=True)
        plan = self.connect(BASE + [QUESTION, "/stop"] + live)
        self.assertEqual(plan, {"connected": True, "awake": False, "resume": [QUESTION], "singles": [1]})
