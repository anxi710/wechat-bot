import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cli_anything.wechat.utils.private_x11 import podman

from cli_anything.wechat.core.request import Refused, now
from cli_anything.wechat.utils.watch import Watch, question, row_signals, overlap


class WatchTests(unittest.TestCase):
    def test_prefix_only(self):
        for text in ("@小助", " @小助 x", "@小助理 x", "@所有人 x", "@小助 @大家 x",
                     "> @小助 x", "@小助 「引用」", "@小助 x\n转发", "@小助\t问", "@小助 \u202e问"):
            self.assertIsNone(question("小助", text), text)
        for gap in (" ", "\u2005", "\u3000"):
            self.assertEqual(question("小助", "@小助" + gap + "几点？"), "几点？")

    def test_hint_does_not_expose_attribute_or_verify_mention(self):
        row = Mock()
        row.get_attributes.return_value = {"secret_author": "secret", "secret": "secret"}
        row.is_text.return_value = True
        row.get_character_count.return_value = 4
        row.get_attribute_run.return_value = ({"mention": "secret"}, 1, 4)
        row.get_description.return_value = "有人@我 secret"
        row.is_hypertext.return_value = False
        info = row_signals(row)
        self.assertTrue(info["mention_hint"] and info["notice_hint"] and info["sender_hint"])
        self.assertNotIn("secret", str(info))
        self.assertNotIn("verified_mention", info)

    def test_silent_append_for_review_only(self):
        for auto in (False, True):
            watcher = Mock(rows=("old",), pending=None, row_key=None, inserts=[], clicked=False, dirty=False, test_reply=False, wrote=False,
                           request=None, auto=auto, diagnose=False)
            watcher.name = "测试"
            item = Mock(path="new")
            item.get_role.return_value = watcher.A.Role.LIST_ITEM
            item.get_name.return_value = "@测试 几点？"
            watcher.snapshot.return_value = [Mock(path="old"), item]
            if auto:
                with self.assertRaises(Refused):
                    Watch.advance(watcher)
                watcher.finish.assert_not_called()
            else:
                Watch.advance(watcher)
                watcher.status.assert_called_once_with("疑似 @ · 转入人工复核", source="定时核对", verified_mention=None)
                self.assertEqual(watcher.candidate, "几点？")

    def test_sliding_anchors(self):
        old = [(v, False) for v in "abcde"]
        self.assertEqual(overlap(old, old[1:] + [("x", True), ("f", False)]), 4)
        self.assertEqual(overlap(old, old[2:], allow_trim=True), 3)
        with self.assertRaises(Refused):
            overlap(old, old[-1:], allow_trim=True)
        for new in (old[1:], old[-1:] + [("a", False)], old[::-1], old[2:4] + [("x", False)]):
            with self.assertRaises(Refused):
                overlap(old, new)
        repeated = [(v, False) for v in "ababab"]
        with self.assertRaises(Refused):
            overlap(repeated, repeated[2:] + [("x", False)])

    def test_write_refused_stays_read_only(self):
        watcher = Mock(test_reply=True)
        watcher.edit.set_text_contents.return_value = False
        watcher.edit.get_character_count.return_value = 0
        Watch.write(watcher, "测试")
        self.assertFalse(watcher.test_reply or watcher.wrote)
        self.assertTrue(watcher.diagnose)
        self.assertIsNone(watcher.command)
        watcher.send.do_action.assert_not_called()

    def test_stale(self):
        watcher = Mock(last=now()-10, expires=None)
        Watch.tick(watcher)
        watcher.advance.assert_not_called()
        self.assertIn("过期", str(watcher.error))

    def test_focus_action_never_sends(self):
        watch = Mock(invalid=False, stopped=False, desktop=None)
        watch.send.get_n_actions.return_value = 1
        watch.send.get_action_name.return_value = "SetFocus"
        with self.assertRaises(Refused):
            Watch.press(watch)
        watch.send.do_action.assert_not_called()

    def test_private_desktop_guards(self):
        env = {"DISPLAY": ":9", "container": "oci"}
        mapping = "0 1 1000\n1000 0 1\n1001 1001 64536"
        with (patch.dict("os.environ", env, clear=True), patch("os.getuid", return_value=1000) as uid,
              patch.object(Path, "read_text", return_value=mapping) as read,
              patch.object(Path, "is_file", autospec=True, return_value=True) as exists,
              patch.object(Path, "is_socket", return_value=True) as sock):
            podman()
            with patch.dict("os.environ", container="podman"):
                podman()
            for bad in ({"container": "docker"}, {"container": ""}, {"DISPLAY": ":0"},
                        {"DISPLAY": "localhost:9"}, {"WAYLAND_DISPLAY": "wayland-0"}):
                with patch.dict("os.environ", bad), self.assertRaises(Refused):
                    podman()
            for missing in ("/run/.containerenv", "/tmp/xdg/session.bus"):
                exists.side_effect = lambda p, path=missing: str(p) != path
                with self.assertRaises(Refused):
                    podman()
            exists.side_effect = None
            sock.return_value = False
            with self.assertRaises(Refused):
                podman()
            sock.return_value = True
            for user in (0, 999, 1001):
                uid.return_value = user
                with self.assertRaises(Refused):
                    podman()
            uid.return_value = 1000
            for bad in ("", "0 0 4294967295", "0 0 1\n1 100000 65536", "1000 0 2", "0 1 1000"):
                read.return_value = bad
                with self.assertRaises(Refused):
                    podman()

    def test_no_live_auto_send(self):
        cli = Path(__file__).resolve().parents[4] / "wx-hermes"
        for args in (["--private-x11"], ["--diagnose", "--terminal", "--private-x11"], ["--auto"], ["--auto", "--diagnose"], ["--terminal"]):
            proc = subprocess.run([cli, "--json", "watch", *args], capture_output=True, timeout=3)
            self.assertEqual(proc.returncode, 1)
            self.assertIn(b'"error"', proc.stdout)
