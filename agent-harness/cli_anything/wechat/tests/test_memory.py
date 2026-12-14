import io
import json
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core.ask import bridge, send
from cli_anything.wechat.core.recovery import Recovery, reconnect
from cli_anything.wechat.core.group_log import GroupLog, continuation, group_tag, read_anchor
from cli_anything.wechat.utils.ask import fingerprint
from cli_anything.wechat.core.memory import DailyMemory, PERIOD, ZONE, batches, local_time, slot
from cli_anything.wechat.core.request import LIMIT, Refused, packet


class GroupMemoryTests(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(Path, "home", return_value=Path(home)))
        self.log = GroupLog("desktop", "a"*64)
        self.mem = DailyMemory(self.log)
        self.time = datetime(2026, 12, 13, 14, 30, tzinfo=ZONE)
        self.proc = Mock()
        self.summarize = self.enterContext(patch("cli_anything.wechat.core.memory.summarize",
            side_effect=lambda day, batch, proc: [{"at": at, "text": "摘要"+entry["text"]} for entry, at in batch]))

    def put(self, time, text):
        with self.log.open() as file:
            file.write(packet(dict(observed_at=time.isoformat(), text=text, source="live"))+b"\n")

    def test_rolling_cutoff_inside_summary_and_all_recent_text(self):
        self.put(self.time-PERIOD-timedelta(seconds=1), "之前")
        self.put(self.time-PERIOD, "刚好六小时")
        for i in range(45):
            self.put(self.time-timedelta(minutes=45-i), f"文字{i}")
        self.put(self.time+timedelta(seconds=1), "未来")
        self.mem.maintain(self.time, self.proc)
        raw, notes = self.mem.context(self.time)
        self.assertEqual(raw, ["刚好六小时"] + [f"文字{i}" for i in range(45)])
        self.assertEqual([n["text"] for n in notes], ["摘要之前"])

    def test_incremental_windows_and_restart(self):
        start = slot(self.time)
        self.put(start-PERIOD, "上午")
        self.put(start, "下午")
        self.mem.maintain(start, self.proc)
        self.mem.maintain(self.time, self.proc)
        self.assertEqual(self.summarize.call_count, 1)
        other = DailyMemory(GroupLog("desktop", "a"*64))
        other.maintain(start+PERIOD, self.proc)
        self.assertEqual(self.summarize.call_count, 2)
        self.assertEqual(set(other.day("2026-12-13")[1]), {"06", "12"})
        self.assertEqual(other.raw(), self.mem.raw())

    def test_rollover_and_prune_only_confirmed_expired(self):
        first = self.time.replace(hour=0, minute=0)
        self.put(first-timedelta(days=3,seconds=1), "过期内容")
        self.put(first-timedelta(days=3)+timedelta(seconds=1), "仍在三天内")
        self.put(first-timedelta(seconds=1), "跨天")
        self.put(first, "当天")
        self.mem.maintain(first, self.proc)
        self.assertEqual([r["text"] for r in self.mem.raw()], ["仍在三天内", "跨天", "当天"])
        self.assertIn("18", self.mem.day("2026-12-12")[1])
        self.assertIn("18", self.mem.day("2026-12-09")[1])
        self.assertFalse(self.mem.day("2026-12-13")[0].exists())
        self.assertEqual(self.log.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.mem.day("2026-12-09")[0].stat().st_mode & 0o777, 0o600)

    def test_failed_summary_or_unconfirmed_write_keeps_original(self):
        self.put(self.time-timedelta(days=5), "保留我")
        self.summarize.side_effect = Refused("failed")
        with self.assertRaises(Refused):
            self.mem.maintain(self.time, self.proc)
        self.summarize.side_effect = None
        self.summarize.return_value = [{"at": self.time.isoformat(), "text": "模拟摘要"}]
        with patch("cli_anything.wechat.core.memory.atomic_write"), self.assertRaises(Refused):
            self.mem.maintain(self.time, self.proc)
        self.assertEqual(self.mem.raw()[0]["text"], "保留我")

    def test_new_arrival_during_summary_and_wrong_group(self):
        self.put(self.time-timedelta(days=8), "已过期")
        def summarize(day, batch, proc):
            self.log.append("正在收集的新消息")
            return [{"at":batch[0][1], "text": "旧事"}]
        self.summarize.side_effect = summarize
        self.mem.maintain(self.time, self.proc)
        self.assertEqual([row["text"] for row in self.mem.raw()], ["正在收集的新消息"])
        self.assertEqual(DailyMemory(GroupLog("desktop", "b"*64)).raw(), [])
        self.assertEqual(DailyMemory(GroupLog("other", "a"*64)).raw(), [])

    def test_corrupt_summary_does_not_disable_current_chat_or_prune_raw(self):
        self.put(self.time-timedelta(days=5), "保留旧消息")
        self.put(self.time, "新消息")
        note = self.mem.directory/"2026-12-08.json"
        note.write_bytes(b"{")
        note.chmod(0o600)
        self.assertEqual(self.mem.context(self.time), (["新消息"], []))
        with self.assertRaises(ValueError):
            self.mem.maintain(self.time, self.proc)
        self.assertEqual(len(self.mem.raw()), 2)

    def test_record_permissions_and_baseline_replay(self):
        self.log.sync(["甲", "乙", "丙"])
        self.log.sync(["乙", "丙"])
        other = GroupLog("desktop", "a"*64)
        other.sync(["乙", "丙", "丁"])
        self.assertEqual([r["text"] for r in self.mem.raw()], list("甲乙丙丁"))
        self.assertEqual(other.path.stat().st_mode & 0o777, 0o600)
        other.path.chmod(0o644)
        with self.assertRaises(Refused):
            GroupLog("desktop","a"*64)

    def test_startup_backfill_and_restart_never_replay(self):
        self.log.sync(["甲", "乙", "丙"])
        before = ["乙", "丙", "@hermes /chat", "丁"]
        after = ["/ask 开会吗", "/stop", "戊"]
        for restart in (False, True):
            child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
            send(child.stdout, event="ready", binding="a"*64, history=True, awake=False, baseline=after)
            if not restart:
                send(child.stdout, event="older", rows=before[2:], end=False)
                send(child.stdout, event="older", rows=before[:2], end=True)
            send(child.stdout, event="restored")
            send(child.stdout, event="tick")
            send(child.stdout, event="stop")
            child.stdout.seek(0)
            beat = Mock()
            with (patch("cli_anything.wechat.core.ask.generate") as generate, self.assertRaises(Refused)):
                bridge(child, Mock(), "desktop", heartbeat=beat)
            generate.assert_not_called()
            beat.assert_called_once()
            requests = [json.loads(line) for line in child.stdin.getvalue().splitlines()]
            self.assertEqual(requests, [{"history":"older"}]*(0 if restart else 2)
                             +[{"history":"done"}, {"resume":[], "awake":False, "connected":True}])
            self.assertEqual([r["text"] for r in self.mem.raw()], ["甲"]+before+after)
            self.assertEqual([r["source"] for r in self.mem.raw()[3:]], ["recovered"]*5)

    def test_uncertain_gaps_and_changed_view_do_not_write(self):
        self.log.sync(["甲", "乙"])
        for rows in (["Image"]*10, ["乙", "丙"], ["甲", "乙", "甲", "乙", "丙"]):
            child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
            send(child.stdout, event="older", rows=[], end=True)
            send(child.stdout, event="restored")
            child.stdout.seek(0)
            self.assertIn("未接续", reconnect(child, self.log, rows)[0])
        self.assertIsNone(continuation(["Image"]*4, ["Image"]*5))
        for result in ("stop", "window", "line"):
            child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
            send(child.stdout, event=result)
            child.stdout.seek(0)
            with self.assertRaises(Refused):
                reconnect(child, self.log, ["甲", "乙", "丙"])
        self.assertEqual([r["text"] for r in self.mem.raw()], ["甲", "乙"])

    def test_interleaved_append_and_repeated_commit_preserve_every_row(self):
        with patch("cli_anything.wechat.core.group_log.datetime") as clock:
            clock.now.return_value = self.time
            self.log.sync(["甲", "乙"])
            self.log.defer()
            self.log.append("丙")
            stale = self.log.pending()
            self.log.append("丁")
            self.assertFalse(self.log.repair(stale, ["不可写"], []))
            self.assertEqual(self.mem.context(self.time)[0], list("甲乙丙丁"))
            marker = self.log.gap.read_bytes()
            original = self.log.path.read_bytes().splitlines(keepends=True)
            gap = self.log.pending()
            self.assertEqual((gap.before, gap.after), (list("甲乙"), list("丙丁")))
            self.assertTrue(self.log.repair(gap, ["重", "重"], []))
            self.assertFalse(self.log.repair(gap, ["重", "重"], []))
            self.assertEqual(self.mem.context(self.time)[0], list("甲乙重重丙丁"))
            current = self.log.path.read_bytes().splitlines(keepends=True)
            self.assertEqual(current[:2]+current[4:], original)
            # A crash can leave the marker behind after the replacement reached disk.
            self.log.gap.write_bytes(marker)
            self.log.gap.chmod(0o600)
            child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
            send(child.stdout, event="restored")
            child.stdout.seek(0)
            self.assertEqual(reconnect(child, self.log, list("甲乙重重丙丁"))[1], [])
            self.assertFalse(self.log.gap.exists())
            self.assertEqual(self.log.path.read_bytes().splitlines(keepends=True), current)

    def test_trimmed_prefix_preserves_cut_and_expired_anchor_cannot_move_it(self):
        self.put(self.time-timedelta(days=5), "已到清理期")
        self.put(self.time, "甲")
        self.put(self.time, "乙")
        self.log.reload()
        self.log.defer()
        self.put(self.time+timedelta(days=2), "丙")
        self.put(self.time+timedelta(days=2), "丁")
        self.mem.maintain(self.time, self.proc)
        gap = self.log.pending()
        self.assertEqual((gap.cut, gap.before, gap.after), (2, list("甲乙"), list("丙丁")))
        self.mem.maintain(self.time+timedelta(days=4), self.proc)
        self.assertIsNone(self.log.pending())
        self.assertEqual([r["text"] for r in self.mem.raw()], ["丙", "丁"])

    def test_corrupt_or_foreign_marker_cannot_replace_the_log(self):
        self.log.sync(["甲", "乙"])
        self.log.defer()
        gap = self.log.pending()
        other = GroupLog("desktop", "d"*64)
        other.sync(["甲", "乙"])
        other.defer()
        self.log.gap.write_bytes(other.gap.read_bytes())
        self.assertIsNone(self.log.pending())
        self.assertFalse(self.log.repair(gap, ["错误"], []))
        self.log.gap.write_bytes(b"{")
        self.assertIsNone(self.log.pending())
        self.log.append("丙")
        self.assertEqual([r["text"] for r in self.mem.raw()], ["甲", "乙", "丙"])

    def test_resume_only_verified_questions_from_interrupted_chat(self):
        self.log.sync(["甲","乙"])
        gap = ["Image", "/ask 给你了", "/ask 是这几个人 @甲\u2005@乙", "/ask 掉线了？"]
        self.log.recover(gap, 0)
        recovery = Recovery(self.log.path.with_suffix(".session"), self.log.path.stem)
        self.assertFalse(recovery.plan(self.log, gap, gap, False)["resume"])
        self.assertEqual(recovery.plan(self.log, gap, gap, True)["resume"], gap)
        self.assertFalse(recovery.plan(self.log, gap+["/stop"], gap+["/stop"], True)["resume"])
        self.assertFalse(recovery.plan(self.log, gap, gap[:-1], True)["resume"])
        recovery.chat(True)
        self.assertEqual(Recovery(recovery.path, recovery.group).plan(self.log, gap, gap, False)["resume"], gap)
        self.assertFalse(Recovery(recovery.path, "different").plan(self.log, gap, gap, False)["resume"])
        with patch("cli_anything.wechat.core.recovery.local_time",return_value=local_time()+timedelta(hours=1)):
            self.assertFalse(Recovery(recovery.path, recovery.group).plan(self.log, gap, gap, False)["resume"])

    def replay(self, events, baseline, awake=False):
        child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
        child.poll.return_value = None
        send(child.stdout, event="ready", binding="a"*64, history=True, awake=awake, baseline=baseline)
        send(child.stdout, event="restored")
        for event in events:
            send(child.stdout, **event)
        send(child.stdout, event="stop")
        child.stdout.seek(0)
        status = Mock()
        with (self.assertRaisesRegex(Refused, "监听已停止"),
              patch("cli_anything.wechat.core.ask.generate", return_value="回答")):
            bridge(child, status, "desktop", recovery_path=self.log.path.with_suffix(".session"))
        replies = [json.loads(line) for line in child.stdin.getvalue().splitlines()]
        self.assertEqual(status.call_args_list[0].args[0], "就绪" if replies[1]["awake"] else "待唤醒")
        return replies

    def test_crash_before_write_resumes_pending_and_after_write_never_retries(self):
        path = self.log.path.with_suffix(".session")
        self.log.sync(["甲", "乙"])
        original = "/ask 相同问题"
        key = "c"*32
        self.replay([dict(event="line",text=original,id=key),dict(event="ask",id=key)],["甲","乙"],True)
        self.assertNotIn(original, path.read_text())
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        after = ["甲","乙",original,"补充说明"]
        result = self.replay([dict(event="resume",text=original,offset=2,id=key),dict(event="ask",id=key),
                              dict(event="writing",id=key)],after)
        self.assertEqual(result[1]["resume"], after[-2:])
        self.assertTrue(result[1]["awake"])
        self.assertIn({"write":key}, result)
        self.assertEqual(self.replay([],after,True)[1]["resume"], [])
        self.assertEqual([r["text"] for r in self.mem.raw()],after)

    def test_standby_second_disconnect_during_handoff_preserves_both_questions(self):
        self.log.sync(["甲", "乙"])
        first, second = "@hermes /ask 题一", "@hermes /ask 题二"
        screen = ["甲", "乙", first, second]
        self.replay([dict(event="line",text=first,id="a"*32), dict(event="line",text=second,id="b"*32)],
                    screen[:2])
        self.replay([dict(event="resume",text=first,offset=2,id="c"*32)], screen)
        plan = self.replay([], screen)[1]
        self.assertEqual(plan["resume"], screen[-2:])
        self.assertFalse(plan["awake"])
        self.assertEqual(sorted(plan["singles"]), [1, 2])
        self.replay([dict(event="resume",text=first,offset=2,id="d"*32),
                     dict(event="resume",text=second,offset=1,id="e"*32),
                     dict(event="ask",id="d"*32), dict(event="writing",id="d"*32)], screen)
        self.assertEqual(self.replay([], screen)[1]["resume"], [second])

    def test_standby_reconnect_only_restores_accepted_questions_and_never_a_chat(self):
        path = self.log.path.with_suffix(".session")
        self.log.sync(["甲", "乙"])
        first, second = "@hermes /ask 题一", "@hermes /ask 题二"
        self.replay([dict(event="line",text=first,id="a"*32), dict(event="line",text="/ask 不回答"),
                     dict(event="line",text=second,id="b"*32)], ["甲","乙"])
        self.assertNotIn(first, path.read_text())
        screen = ["甲","乙",first,"/ask 不回答",second,"@hermes /ask 离线未接收","@hermes /chat"]
        plan = self.replay([dict(event="resume",text=first,offset=5,id="c"*32),
                            dict(event="resume",text=second,offset=3,id="d"*32),
                            dict(event="ask",id="c"*32), dict(event="writing",id="c"*32),
                            dict(event="skip",id="d"*32)], screen)
        self.assertFalse(plan[1]["awake"])
        self.assertEqual(plan[1]["resume"], screen[2:])
        self.assertEqual(sorted(plan[1]["singles"]), [3, 5])
        self.assertIn({"write":"c"*32}, plan)
        self.assertFalse(path.exists())
        self.assertEqual(self.replay([],screen+["/ask 还在吗", "@hermes /ask 旧题"])[1],
                         {"resume":[], "awake":False, "connected":True})

    def test_recovered_ask_only_sees_preceding_messages_and_supplement(self):
        self.log.sync(["甲", "乙"])
        gap = ["Image", "/ask 给你了", "/ask 是这几个人 @甲\u2005@乙", "/ask 掉线了？"]
        child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
        child.poll.return_value = None
        send(child.stdout, event="ready", binding="a"*64, history=True, awake=True, baseline=["甲","乙"]+gap)
        send(child.stdout, event="restored")
        for offset in (3, 1):
            send(child.stdout, event="resume", text=gap[-offset], offset=offset, id=str(offset)*32)
        for offset in (3, 1):
            send(child.stdout, event="ask", id=str(offset)*32, details=[gap[2]] if offset == 3 else [])
            send(child.stdout, event="sent", id=str(offset)*32)
        send(child.stdout, event="stop")
        child.stdout.seek(0)
        def immediate(fn, *args):
            fn(*args)
            return Mock(**{"done.return_value": True, "exception.return_value": None})
        with (patch("cli_anything.wechat.core.ask.generate", return_value="回来了") as answer,
              patch("concurrent.futures.ThreadPoolExecutor.submit", side_effect=immediate),
              self.assertRaises(Refused)):
            bridge(child, Mock(), "desktop")
        self.assertEqual(answer.call_count, 2)
        self.assertEqual(answer.call_args_list[0].args[2], ["甲","乙","Image"])
        self.assertEqual(answer.call_args_list[0].args[-2:], (["是这几个人 甲 乙"], True))
        self.assertEqual(answer.call_args_list[1].args[2][-1], gap[2])
        self.assertEqual([r["text"] for r in self.mem.raw()], ["甲","乙"]+gap)

    def test_history_bound_and_wrong_group_reject_before_writing(self):
        child = Mock(stdout=io.BytesIO(), stdin=io.BytesIO())
        send(child.stdout, event="ready", binding="a"*64, baseline=["甲"], awake=True, history=True)
        child.stdout.seek(0)
        with self.assertRaises(Refused):
            bridge(child, Mock(), "desktop", {"tag":"b"*24, "container":"c"*64})
        for rows in (["甲"]*257, ["乙", None], "丙"):
            with self.assertRaises(Refused):
                reconnect(child, self.log, rows)
        self.assertEqual(child.stdin.getvalue(), b"")
        self.assertEqual(self.mem.raw(), [])

    def test_larger_viewport_and_expired_history_are_not_reimported(self):
        self.log.sync(["甲", "乙", "丙"])
        self.log.sync(["更早", "甲", "乙", "丙", "丁"])
        self.assertEqual([r["text"] for r in self.mem.raw()], list("甲乙丙丁"))
        self.mem.maintain(local_time()+timedelta(days=4), self.proc)
        self.assertEqual(self.mem.raw(), [])
        other = GroupLog("desktop", "a"*64)
        other.sync(["甲", "乙", "丙", "丁"])
        marker = other.path.with_suffix(".tail")
        self.assertNotIn("丙", marker.read_text())
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        self.assertIsNone(other.boundary(["甲","乙","丙","另一个"]))
        self.assertIsNone(other.boundary(["甲","乙","丙","丁"]*2))
        restored = ["更早","甲","乙","丙","丁","断线时到达"]
        self.assertEqual(other.boundary(restored), 5)
        self.assertEqual(other.recover(restored, 5), 1)
        other.append("新消息")
        self.assertEqual([r["text"] for r in self.mem.raw()], ["断线时到达", "新消息"])

    def test_restore_requires_the_original_complete_title(self):
        app = Mock()
        app.get_process_id.return_value = 31
        signature = fingerprint(app, "原群 (3)")
        path = self.log.path.parent/"ask.anchor"
        self.assertIsNone(read_anchor(path))
        tag = group_tag("d"*64, signature)
        path.write_bytes(packet({"container": "d"*64, "pid": 31, "tag": tag}))
        saved = read_anchor(path)
        app.get_process_id.return_value = 44
        self.assertEqual(fingerprint(app, "原群 (3)", saved), signature)
        for title in ("另群 (3)", "原群 (4)"):
            self.assertNotEqual(group_tag("d"*64, fingerprint(app, title, saved)), tag)
        path.write_bytes(packet({"container":"d"*64,"pid":0,"tag":tag}))
        with self.assertRaises(Refused):
            read_anchor(path)

    def test_summary_batch_size(self):
        text = "中"*2600
        records = [{"text": text, "observed_at": local_time().isoformat()}]*10
        chunks = list(batches(records))
        self.assertTrue(all(len(packet([msg for msg, _ in batch])) < LIMIT for batch in chunks))
        self.assertEqual("".join(msg["text"] for batch in chunks for msg, _ in batch), text*10)
