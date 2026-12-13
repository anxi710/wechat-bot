"""Model setup must not reuse a request directory or stale tool settings."""
import json
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cli_anything.wechat.core import codex
from cli_anything.wechat.core.web import PERIOD, PRIVATE, public_query


class ModelSetup(unittest.TestCase):
    def test_cached_catalog_follows_binary_and_keeps_request_files_private(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(codex.subprocess, "run") as run:
            root = Path(tmp)
            binary = root / "codex"
            binary.touch()
            model = dict(slug=codex.MODEL, tool_mode="code", shell_type="shell", apply_patch_tool_type="patch",
                         experimental_supported_tools=["shell"], node_repl_disabled=False, supports_search_tool=True)
            run.return_value.stdout = json.dumps({"models": [model]})
            for name in ("ask", "web"):
                folder = root / name
                folder.mkdir()
                args, _ = codex.prepare(str(binary), folder, {}, "test", {}, (), web=name == "web")
                file = folder / "catalog.json"
                self.assertIn(f"model_catalog_json={file}", args)
                self.assertIn("web_search=live" if name == "web" else "web_search=disabled", args)
                self.assertEqual(json.loads(file.read_bytes())["models"][0]["shell_type"], "disabled")
                file.write_text("changed")
            run.assert_called_once()
            (root / "upgrade").touch()
            (root / "upgrade").replace(binary)
            run.return_value.stdout = json.dumps({"models": [{"slug": codex.MODEL}]})
            with self.assertRaises(codex.Refused):
                codex.prepare(str(binary), root, {}, "test", {}, (), web=False)
            self.assertEqual(run.call_count, 2)

    def test_long_email_redaction(self):
        address = "甲" * 2000 + ".foo-bar@example.org"
        self.assertEqual(PRIVATE.sub(" ", "杭州，" + address + "。"), "杭州， 。")

    def test_incomplete_site_name_keeps_earlier_restriction(self):
        query = public_query("WEB_LOOKUP tips 西湖", "西湖只看小红书", ("只看大近三个月众点评",), date(2026, 12, 13))
        self.assertEqual(query["only_sites"], ["xiaohongshu.com"])

    def test_whitespace_between_period_parts(self):
        text = "西湖 近  3 个 月内，  14  天以内"
        self.assertEqual(PERIOD.findall(text), [("近", "3", "月", "内"), ("", "14", "天", "以内")])
