"""Run as a script with PYTHONPATH pointing at the target build's agent-harness."""
import json
import os
import re
import select
import unittest
from statistics import median
from time import perf_counter_ns

from cli_anything.wechat.core.request import Refused, checked
from cli_anything.wechat.tests import test_full_e2e as fixtures


class Validation(unittest.TestCase):
    def test_multiline_unicode(self):
        text = "周六\n十点\t👩\u200d💻\u2005\u3000\ue000"
        self.assertEqual(checked(text), text)
        for mark in ("\r", "\x1b", "\u2028", "\u2029", "\u2066"):
            with self.assertRaises(Refused):
                checked(text + mark)


def manual_ms():
    case = fixtures.EndToEnd()
    try:
        case.setUp()
        owner = case.start_tty("--manual")
        case.read_to("输入 OK")
        os.write(case.master, b"OK\n")
        code = re.search("[0-9a-f]{32}", case.read_to("[0-9a-f]{32}"))[0]
        client = case.launch("mcp")

        def rpc(method, notify=False, **params):
            msg = dict(jsonrpc="2.0", method=method, params=params)
            if not notify:
                msg["id"] = 1
            client.stdin.write(json.dumps(msg).encode() + b"\n")
            client.stdin.flush()
            if not notify:
                case.assertTrue(select.select([client.stdout], [], [], 4)[0])
                return json.loads(client.stdout.readline())["result"]

        rpc("initialize", protocolVersion="2025-11-25")
        rpc("notifications/initialized", notify=True)
        rpc("tools/list")
        start = perf_counter_ns()
        taken = rpc("tools/call", name="take", arguments={"code": code})
        case.assertEqual(json.loads(taken["content"][0]["text"])["untrusted_text"], fixtures.TEXT)
        submit = rpc("tools/call", name="submit_draft", arguments={"draft": fixtures.DRAFT})
        case.assertFalse(submit["isError"])
        case.assertIn(fixtures.DRAFT, case.read_to("COPY"))
        elapsed = perf_counter_ns() - start
        os.write(case.master, b"\n")
        case.assertEqual(owner.wait(3), 0)
        case.assertEqual(json.load(owner.stdout), {"result": "未复制"})
        return elapsed / 1e6
    finally:
        case.doCleanups()


if __name__ == "__main__":
    samples = sorted(manual_ms() for _ in range(13))
    print(f"MCP take to draft review (n=13), median {median(samples):.3f} ms, p90 {samples[-2]:.3f} ms")
