from contextlib import contextmanager
from datetime import date
import json
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core.ask import generate, web_reply
from cli_anything.wechat.core import codex, harness
from cli_anything.wechat.core.web import public_query, publication_window, sourced_reply


TODAY = date(2024, 8, 31)
URL = "https://example.org/article"


class WebTests(unittest.TestCase):
    def test_calendar_bounds_and_corrections(self):
        for words, expected in (("只看最近半年", "2024-02-29"), ("近3个月", "2024-05-31"),
                                ("过去六个月", "2024-02-29"), ("三个月以内", "2024-05-31"),
                                ("近两周", "2024-08-17"), ("近十二个月", "2023-08-31"),
                                ("本月", "2024-08-01"), ("今天", "2024-08-31")):
            with self.subTest(words=words):
                self.assertEqual(publication_window(("近一年", words), TODAY), (date.fromisoformat(expected), TODAY))
        self.assertEqual(publication_window(("近半年",), date(2025, 8, 31))[0], date(2025, 2, 28))
        self.assertEqual(publication_window(("昨天",), TODAY), (date(2024, 8, 30),) * 2)

    def test_dining_date_is_not_a_publication_date(self):
        for words, start in (("今天去西湖吃什么", "2024-06-02"), ("本周末去西湖", "2024-06-02"),
                             ("西湖只看今天的帖子", "2024-08-31"), ("西湖本月发布的攻略", "2024-08-01"),
                             ("近半年西湖攻略，今天去", "2024-02-29")):
            with self.subTest(words=words):
                query = public_query("WEB_LOOKUP tips 西湖", words, (), TODAY)
                self.assertEqual(query["published_from"], start)

    def test_recent_default_and_historical_exception(self):
        recent = public_query("WEB_LOOKUP recent 美食", "美食推荐", (), TODAY)
        self.assertEqual(recent["published_from"], "2024-06-02")
        old = f"2018-08-22 {URL} 旧闻。"
        self.assertIsNone(sourced_reply(recent, old))
        past = public_query("WEB_LOOKUP stable 2018年 旧闻", "2018年的旧闻", (), TODAY)
        self.assertIn("2018-08-22", sourced_reply(past, old))
        override = public_query("WEB_LOOKUP stable 旧闻", "旧闻", ("只看近半年",), TODAY)
        self.assertIsNone(sourced_reply(override, old))
        self.assertIn(URL, sourced_reply(override, f"2024-02-29 {URL} 内容。"))

    def test_date_and_link_must_belong_to_source(self):
        query = public_query("WEB_LOOKUP tips 西湖", "西湖近半年", (), TODAY)
        callback = Mock()
        for draft in ("NO_SOURCE", "无来源。", f"2024-02-28 {URL} 提到 2024-08-30。",
                      f"2024-02-30 {URL} 内容。", f"2024-09-01 {URL} 内容。",
                      f"2024-08-31 {URL} 已交叉验证。", f"2024-08-31 {URL} 见 https://example.org/2018/",
                      "2024-08-31 https://example.org/2018/12/01/news 内容。",
                      "2024-08-31 https://example.org/20240228/news 内容。",
                      "2024-08-31 https://127.0.0.1/p 内容。", "2024-08-31 https://u:pwd@example.org/ 内容。",
                      "2024-08-31 https://example.org/?token=PRIVATE 内容。"):
            with self.subTest(draft=draft):
                self.assertIsNone(sourced_reply(query, draft))
                self.assertNotIn("https", web_reply(query, draft, callback))
        callback.assert_not_called()

    def test_explicit_site_only(self):
        for details, permitted in (((), True), (("只看小红书",), False), (("仅限大众点评",), True),
                                   (("只看近3个月的小红书",), False)):
            query = public_query("WEB_LOOKUP tips 小吃", "有什么小吃", details, TODAY)
            draft = "2024-08-31 https://m.dianping.com/discovery/123 小吃推荐。"
            self.assertEqual(bool(sourced_reply(query, draft)), permitted)
            if details:
                self.assertIsNone(sourced_reply(query, draft.replace("dianping.com", "dianping.com.example.org")))

    def test_no_private_context_or_unverified_tokens(self):
        for marker in ("WEB_LOOKUP", "WEB_LOOKUP recent 秘密", "WEB_LOOKUP tips 12345678901",
                       "WEB_LOOKUP recent example.com", "WEB_LOOKUP stable /ask", "WEB_LOOKUP junk 杭州"):
            self.assertIsNone(public_query(marker, "杭州 12345678901 example.com /ask", (), TODAY))
        for original, secret in (("验证码是4829，杭州天气", "4829"), ("dev@example.org", "dev"),
                                 ("杭州，密码：ABCD", "ABCD"), ("https://example.org/private", "private")):
            self.assertIsNone(public_query(f"WEB_LOOKUP recent {secret}", original, (), TODAY))
        self.assertEqual(public_query("WEB_LOOKUP recent 杭州", "杭州，密码：ABCD", (), TODAY)["keywords"], "杭州")

    def test_public_followup_only_exposes_approved_terms(self):
        @contextmanager
        def fake(req, manual, **context):
            if req.action == "ask":
                self.assertEqual(context["public_topic"], "杭州 西湖")
                self.assertEqual(context["details"], ("只看近3个月", "更正，预算是100元"))
                req.draft = "WEB_LOOKUP tips 西湖 美食 100元"
            else:
                self.assertEqual(req.action, "web")
                self.assertFalse(any(context.values()))
                self.assertEqual(json.loads(req.text), dict(keywords="西湖 美食 100元", today="2024-08-31",
                                 published_from="2024-05-31", published_to="2024-08-31", only_sites=[]))
                req.draft = f"2024-06-02 {URL} 推荐。"
            yield None

        callback = Mock()
        with (patch("cli_anything.wechat.core.ask.drafting", fake),
              patch("cli_anything.wechat.core.ask.supplemental", return_value=[]),
              patch("cli_anything.wechat.core.ask.local_time") as now):
            now.return_value.date.return_value = TODAY
            result = generate("那美食呢", Mock(), ["私有历史"], [b"private"], ["旧摘要"],
                              details=("只看近3个月", "更正，预算是100元"), public_topic="杭州 西湖", on_search=callback)
        self.assertIn(URL, result)
        callback.assert_called_once_with("西湖 美食 100元")

    def test_native_events_bind_citation_without_requiring_open_page(self):
        for url in (URL, "https://example.org/made-up"):
            events = [dict(type="item.started", item=dict(type="web_search", id="w")),
                      dict(type="item.completed", item=dict(type="web_search", id="w",
                           action=dict(type="search"), results=[dict(url=URL)])),
                      dict(type="item.completed", item=dict(type="agent_message", phase="final_answer",
                           text=f"2024-06-01 {url} 内容。")), dict(type="turn.completed")]
            draft = harness.answer(codex, "\n".join(map(json.dumps, events)).encode(), web=True)
            self.assertEqual(draft == "NO_SOURCE", url != URL)
