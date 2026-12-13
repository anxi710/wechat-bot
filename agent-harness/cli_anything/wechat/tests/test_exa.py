"""Offline checks for the optional public search provider."""
from datetime import date
import json
import unittest
from unittest.mock import patch

from cli_anything.wechat.core import web


TODAY = date(2026, 8, 7)
URL = "https://example.org/news"


def hit(url=URL, day="2026-08-07"):
    published = f"Published: {day}T23:30:00.000Z\n" if day else ""
    return f"Title: 西湖游览\nURL: {url}\n{published}Author: 测试作者\nHighlights:\n不应转交的正文"


def response(*items):
    content = [dict(type="text", text=item) for item in items]
    message = dict(jsonrpc="2.0", id=1, result=dict(content=content))
    return ("event: message\ndata: " + json.dumps(message, ensure_ascii=False) + "\n\n").encode()


class ExaTests(unittest.TestCase):
    def setUp(self):
        self.host = self.enterContext(patch.object(web, "HTTPSConnection", autospec=True))
        self.connection = self.host.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = response(hit())
        self.query = web.public_query("WEB_LOOKUP tips 杭州 西湖", "杭州西湖怎么逛，密码：测试口令",
                                      ("只看近半年",), TODAY)

    def test_only_fixed_tool_public_terms_and_dates(self):
        self.assertEqual(web.supplemental(self.query), [dict(title="西湖游览", url=URL, date="2026-08-07")])
        self.host.assert_called_once()
        self.assertEqual(self.host.call_args.args[0], "mcp.exa.ai")
        self.connection.request.assert_called_once()
        args, kwargs = self.connection.request.call_args
        self.assertEqual(args[:2], ("POST", "/mcp"))
        call = json.loads(args[2] if len(args) > 2 else kwargs["body"])
        self.assertEqual(call["method"], "tools/call")
        self.assertEqual(call["params"]["name"], "web_search_exa")
        sent = json.dumps(call["params"]["arguments"], ensure_ascii=False)
        for value in ("杭州 西湖", "2026-02-07", "2026-08-07"):
            self.assertIn(value, sent)
        for value in ("怎么逛", "测试口令", "只看近半年"):
            self.assertNotIn(value, sent)
        self.assertGreater(self.response.read.call_args.args[0], 0)
        self.connection.close.assert_called_once()

    def test_unbounded_and_sensitive_queries_do_not_leave_the_process(self):
        past = web.public_query("WEB_LOOKUP stable 旧闻", "旧闻", (), TODAY)
        for query in (past, dict(self.query, keywords="密码：测试口令")):
            self.assertEqual(web.supplemental(query), [])
        self.host.assert_not_called()

    def test_invalid_results_do_not_hide_valid_boundary_dates(self):
        self.response.read.return_value = response(
            hit(URL + "/undated", None), hit(URL + "/old", "2026-02-06"),
            hit(URL + "/future", "2026-08-08"), hit(URL + "/invalid", "2026-02-30"),
            hit("https://127.0.0.1/private"), hit("https://example.org/2018/12/post"),
            hit("https://example.org/?token=private"), hit("http://example.org/not-https"),
            hit(URL + "/start", "2026-02-07"), hit(), hit())
        self.assertCountEqual(web.supplemental(self.query), [
            dict(title="西湖游览", url=URL + "/start", date="2026-02-07"),
            dict(title="西湖游览", url=URL, date="2026-08-07")])

    def test_at_most_three_unique_links(self):
        self.response.read.return_value = response(*[hit(URL + suffix) for suffix in ("1", "1", "2", "3", "4")])
        results = web.supplemental(self.query)
        self.assertEqual(len(results), 3)
        self.assertEqual(len({row["url"] for row in results}), 3)

    def test_site_restriction_rejects_lookalike_domain(self):
        query = web.public_query("WEB_LOOKUP tips 西湖", "西湖", ("只看大众点评",), TODAY)
        allowed = "https://m.dianping.com/discovery/123"
        self.response.read.return_value = response(hit(), hit("https://dianping.com.example.org/"), hit(allowed))
        self.assertEqual(web.supplemental(query), [dict(title="西湖游览", url=allowed, date="2026-08-07")])

    def test_unavailable_service_returns_no_hints(self):
        for status in (302, 429, 503):
            with self.subTest(status=status):
                self.response.status = status
                self.assertEqual(web.supplemental(self.query), [])
        self.response.status = 200
        self.response.read.side_effect = TimeoutError()
        self.assertEqual(web.supplemental(self.query), [])
        self.connection.request.side_effect = ConnectionResetError()
        self.assertEqual(web.supplemental(self.query), [])

    def test_broken_responses_return_no_hints(self):
        for data in (b"", b"\xff", b"data: {", b"data: null\n\n", b'data: {"error":{"code":-1}}\n\n',
                     b'data: {"result":{"content":[null]}}\n\n', response("missing fields")):
            with self.subTest(data=data):
                self.response.read.return_value = data
                self.assertEqual(web.supplemental(self.query), [])

    def test_invalid_rpc_and_oversize_response_cannot_supply_links(self):
        good = response(hit())
        for bad in (good.replace(b'"id": 1', b'"id": 2'),
                    good.replace(b'"content":', b'"isError": true, "content":'),
                    good + b"x" * 256001):
            self.response.read.return_value = bad
            self.assertEqual(web.supplemental(self.query), [])
