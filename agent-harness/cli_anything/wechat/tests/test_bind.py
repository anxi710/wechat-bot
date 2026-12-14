import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.utils import ask


TITLE = "测试 组 （12）"
LINE = (TITLE + "\n").encode()


class BindTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", HOME=str(self.home), WX_PERSIST="1"))
        self.server = self.enterContext(patch.object(ask, "server_pid", return_value=31))
        self.ui = self.enterContext(patch.object(ask.ui, "accessibility")).return_value
        self.ui.Text.get_text.return_value = ""
        self.app, self.frame, self.messages, self.header = Mock(), Mock(), Mock(), Mock()
        self.app.get_process_id.return_value = 71
        self.header.get_name.return_value = TITLE
        self.messages.get_child_count.return_value = 0
        self.edit, self.button = Mock(), Mock()
        self.edit.get_character_count.return_value = 0
        self.button.is_editable_text.return_value = False
        self.button.get_role.return_value = self.ui.Role.PUSH_BUTTON
        self.button.get_name.return_value = "发送"
        self.window = self.enterContext(patch.object(ask.ui, "window"))
        self.window.return_value = self.app, self.frame, self.messages, [self.edit, self.button], self.header
        self.switch = self.enterContext(patch.object(ask, "open_from_empty"))

    def invoke(self, data=LINE, *, ok=False):
        entry = Path(__file__).resolve().parents[4] / "wx-ask"
        output = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", write_through=True)
        error = io.StringIO()
        with (patch.object(sys, "argv", [str(entry), "bind"]), patch.object(sys, "path", sys.path.copy()),
              patch.object(sys, "stdin", Mock(buffer=io.BytesIO(data))),
              patch.object(sys, "stdout", output), patch.object(sys, "stderr", error),
              patch("os.umask"), self.assertRaises(SystemExit) as result):
            runpy.run_path(str(entry))
        self.assertEqual(result.exception.code == 0, ok)
        self.assertEqual(error.getvalue(), "")
        self.switch.assert_not_called()
        self.edit.set_text_contents.assert_not_called()
        self.button.do_action.assert_not_called()
        raw = output.buffer.getvalue()
        if not ok:
            self.assertEqual(raw, b"")
        return raw

    def test_only_fingerprints_and_pid_without_fixed_reply_or_writes(self):
        raw = self.invoke(ok=True)
        self.assertEqual(raw.count(b"\n"), 1)
        self.assertEqual(json.loads(raw), dict(pid=71, binding=ask.fingerprint(self.app, TITLE),
                                              sidebar=ask.fingerprint(self.app, "测试 组")))
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertGreaterEqual(self.edit.get_character_count.call_count, 2)
        self.server.assert_called_with(False)
        self.header.get_name.return_value = "测试 组 (12)"
        ascii_pin = json.loads(self.invoke("测试 组 (12)\n".encode(), ok=True))
        self.assertEqual(ascii_pin["sidebar"], json.loads(raw)["sidebar"])
        self.assertNotEqual(ascii_pin["binding"], json.loads(raw)["binding"])

    def test_bad_input_and_temporary_session_do_not_inspect_the_window(self):
        for data in (b"", b"\xff\n", b"name\n", LINE + b"\n", LINE + LINE, b" " * 9000 + b"(2)\n"):
            self.invoke(data)
        with patch.dict("os.environ", WX_PERSIST="0"):
            self.invoke()
        self.window.assert_not_called()

    def test_hidden_draft_or_inactive_window(self):
        self.ui.Text.get_text.return_value = "未发送的草稿"
        self.invoke()
        self.ui.Text.get_text.return_value = ""
        self.edit.get_character_count.return_value = 1
        self.invoke()
        self.edit.get_character_count.return_value = 0
        self.frame.get_state_set.return_value.contains.return_value = False
        self.invoke()

    def test_pending_send_and_server_errors_are_private(self):
        with patch.object(Path, "exists", return_value=True):
            self.invoke()
        self.server.assert_not_called()
        self.server.side_effect = OSError(TITLE)
        self.invoke()
        self.window.assert_not_called()

    def test_login_requires_an_actionable_prompt_on_the_private_client(self):
        roles = self.ui.Role
        root = self.ui.get_desktop.return_value
        for parent, child in ((root, self.app), (self.app, self.frame)):
            parent.get_child_count.return_value = 1
            parent.get_child_at_index.return_value = child
        self.frame.get_role.return_value = roles.FRAME
        self.frame.get_name.return_value = "WeChat"
        size = self.ui.Component.get_extents.return_value
        size.width = 280

        def probe(*labels, enabled=True, visible=True, rows=1):
            nodes = []
            for role, name in labels:
                node = Mock()
                node.get_role.return_value = role
                node.get_name.return_value = name
                node.get_child_count.return_value = rows
                node.get_state_set.return_value.contains.side_effect = (
                    lambda state: enabled if state == self.ui.StateType.ENABLED else visible)
                nodes.append(node)
            self.frame.get_child_count.return_value = len(nodes)
            self.frame.get_child_at_index.side_effect = nodes.__getitem__
            return ask.probe()

        login = (roles.PUSH_BUTTON, "登录")
        scan = (roles.LABEL, "Scan the QR code to log in")
        with (patch.object(ask.ui, "OFFICIAL") as client, patch.object(ask, "PrivateDesktop") as desktop,
              patch.object(ask, "AskWatch", side_effect=ask.Refused("no group"))):
            self.assertEqual(probe((roles.PUSH_BUTTON, "Network proxy settings")), 14)
            self.assertEqual(probe((roles.LABEL, "Network disconnected"), (roles.PUSH_BUTTON, "Scan again")), 14)
            self.assertEqual(probe(login, (roles.LABEL, "网络连接失败")), 14)
            self.assertEqual(probe((roles.LABEL, "正在登录")), 14)
            for prompt in ("请在手机上确认登录", "Confirm in Weixin on your phone", "Scan to log in", "扫码登录"):
                self.assertEqual(probe((roles.LABEL, prompt)), 10)
            for caption in ("进入微信", "Enter Weixin", "Log In", "Log in to WeChat"):
                self.assertEqual(probe((roles.PUSH_BUTTON, caption)), 10)
            self.assertEqual(probe(scan, (roles.PUSH_BUTTON, "Network proxy settings")), 10)
            self.assertEqual(probe(login), 10)
            self.assertEqual(probe(login, enabled=False), 14)
            self.assertEqual(probe(scan, visible=False), 14)
            size.width = 1100
            self.assertEqual(probe(login), 11)
            self.assertEqual(probe((roles.LIST, "会话")), 15)
            self.assertEqual(probe((roles.LIST, "会话"), rows=0), 11)
            self.assertEqual(probe((roles.LIST, "其他列表")), 11)
            size.width = 280
            client.samefile.return_value = False
            self.assertNotEqual(probe(login), 10)
            client.samefile.return_value = True
            desktop.side_effect = ask.Refused("unverified display")
            self.assertEqual(probe(login), 1)
            pending = self.home/".local/state/hermes/ask.pending"
            pending.parent.mkdir(parents=True)
            pending.touch()
            self.assertEqual(probe(login), 12)
        self.window.assert_not_called()

    def test_wrong_ambiguous_or_changed_target(self):
        self.header.get_name.return_value = "另一群 （12）"
        self.invoke()
        self.header.get_name.return_value = TITLE
        self.window.side_effect = lambda *args, **kwargs: ask.ui.single(
            [self.window.return_value] * (2 if args[1] is None else 1), TITLE)
        self.invoke()
        self.window.side_effect = None
        self.server.side_effect = [31, 32]
        self.invoke()
        self.server.side_effect = None
        self.app.get_process_id.return_value = 0
        self.invoke()
        self.app.get_process_id.return_value = 71
        self.header.get_name.side_effect = [TITLE, "变更 （12）"]
        self.invoke()
        self.header.get_name.side_effect = None
        self.messages.get_child_count.side_effect = [0, 1]
        self.invoke()
        self.messages.get_child_at_index.return_value.get_name.assert_not_called()
