from contextlib import contextmanager
from datetime import date
import io
import json
from threading import Event
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core.ask import deliver, generate, web_reply
from cli_anything.wechat.core.chat import ChatSession
from cli_anything.wechat.core.jobs import AnswerJobs
from cli_anything.wechat.core import codex, harness
from cli_anything.wechat.core.web import public_query, publication_window, sourced_reply


TODAY = date(2024, 8, 31)
URL = "https://example.org/article"


class StandbySearchTests(unittest.TestCase):
    def setUp(self):
        self.session = ChatSession(False)
        self.history = ["无关群聊"]
        self.plans = []
        self.searches = []
        self.exa = self.enterContext(patch("cli_anything.wechat.core.ask.supplemental", return_value=[]))
        self.enterContext(patch("cli_anything.wechat.core.ask.local_time")).return_value.date.return_value = TODAY

    def single(self, text, plan, body="推荐北岸馆。", *, sent=True, recovered=False, photos=()):
        @contextmanager
        def run(req, instruction, payload, photos, *, web):
            if web:
                self.assertFalse(photos)
                self.assertEqual(set(payload), {"untrusted_text"})
                self.searches.append(json.loads(payload["untrusted_text"]))
                req.draft = f"2024-08-31 {URL} {body}"
            else:
                self.plans.append(payload)
                req.draft = plan
            yield None

        line = "@hermes /ask " + text
        jobs = AnswerJobs()
        jobs.register(text, text, line, self.history.copy(), ["旧摘要"], self.session, recovered=recovered)
        self.history.append(line)
        child = Mock(stdin=io.BytesIO())
        child.poll.return_value = None
        with patch.object(harness, "run", run):
            deliver(child, text, jobs.begin(text), False, photos, Event(), ())
        answer = json.loads(child.stdin.getvalue())["answer"]
        if sent:
            self.history.append(answer)
            self.session.confirm(text)
        self.assertFalse(self.session.awake)
        return answer

    def test_standby_followup_selects_confirmed_terms_and_new_conditions(self):
        self.single("查杭州西湖的门票，密码：测试口令", "WEB_LOOKUP tips 杭州 西湖 门票",
                    "西湖门票信息。", photos=(b"private",))
        answer = self.single("那周末几点开门", "WEB_LOOKUP tips 杭州 西湖 周末 开门", "周末九点开门。")
        self.assertIn("周末九点开门", answer)
        self.assertEqual(self.plans[-1]["public_topic"], "杭州 西湖 门票")
        prior = self.plans[-1]["prior_group_messages"]
        self.assertIn("@hermes /ask 查杭州西湖的门票", prior[-2])
        self.assertIn("上次已确认的回答：西湖门票信息", prior[-1])
        expected = dict(keywords="杭州 西湖 周末 开门", today="2024-08-31",
                        published_from="2024-06-02", published_to="2024-08-31", only_sites=[])
        self.assertEqual(self.searches[-1], expected)
        self.exa.assert_called_with(expected)

    def test_new_topic_uses_only_its_own_terms(self):
        self.single("查杭州西湖近半年门票", "WEB_LOOKUP tips 杭州 西湖 近半年 门票")
        self.single("查北京天气", "WEB_LOOKUP recent 北京 天气", "明天晴。")
        self.assertEqual(self.searches[-1]["keywords"], "北京 天气")
        self.assertEqual(self.searches[-1]["published_from"], "2024-06-02")
        self.single("后天呢", "WEB_LOOKUP recent 北京 后天")
        self.assertEqual(self.plans[-1]["public_topic"], "北京 天气")

    def test_answer_only_place_or_private_term_needs_clarification(self):
        for word in ("北岸馆", "测试口令", "旧摘要", "无关群聊", "example"):
            with self.subTest(word=word):
                self.history[:] = ["无关群聊"]
                self.single("查杭州展馆，密码：测试口令", "WEB_LOOKUP tips 杭州 展馆")
                before = self.exa.call_count
                answer = self.single("那家周末呢", f"WEB_LOOKUP tips {word} 周末")
                self.assertIn("北岸馆", self.plans[-1]["prior_group_messages"][-1])
                self.assertIn("公开", answer)
                self.assertEqual(self.exa.call_count, before)
                self.assertEqual(len(self.searches), before)

    def test_only_adjacent_unique_live_echo_within_five_minutes_is_eligible(self):
        for case in ("missing", "unconfirmed", "interruption", "repeat", "expired", "recovery", "non_web"):
            with self.subTest(case=case), patch("cli_anything.wechat.core.chat.now", return_value=1) as clock:
                self.session = ChatSession(False)
                self.history.clear()
                if case != "missing":
                    echo = self.single("查西湖", "WEB_LOOKUP tips 西湖", sent=case != "unconfirmed")
                if case == "unconfirmed":
                    self.history.append(echo)
                elif case == "interruption":
                    self.history.append("另一个人的话")
                elif case == "repeat":
                    self.history.insert(0, echo)
                elif case == "expired":
                    clock.return_value = 301
                elif case == "non_web":
                    self.single("算一加一", "二。")
                before = self.exa.call_count
                answer = self.single("那周末呢", "WEB_LOOKUP tips 西湖 周末", recovered=case == "recovery")
                self.assertNotIn("public_topic", self.plans[-1])
                self.assertIn("公开", answer)
                self.assertEqual(self.exa.call_count, before)

    def test_selected_restrictions_survive_and_new_dates_override_them(self):
        self.single("查西湖近半年门票", "WEB_LOOKUP tips 西湖 近半年 门票")
        self.single("那周末呢", "WEB_LOOKUP tips 西湖 近半年 周末", "周末开放。")
        self.assertEqual(self.searches[-1]["published_from"], "2024-02-29")
        self.single("只看近两周", "WEB_LOOKUP tips 西湖 近两周")
        self.assertEqual(self.searches[-1]["published_from"], "2024-08-17")

    def test_queued_question_cannot_see_a_later_confirmation(self):
        first = "查西湖"
        echo = self.single(first, "WEB_LOOKUP tips 西湖", sent=False)
        self.history.append(echo)
        jobs = AnswerJobs()
        jobs.register("q", "那周末呢", "@hermes /ask 那周末呢", self.history, [], self.session)
        self.session.confirm(first)
        self.assertEqual(jobs.begin("q").standby_topic, "")


class WebTests(unittest.TestCase):
    def test_reselected_site_limit_yields_to_new_conditions(self):
        topic = "西湖 只看携程"
        marker = "WEB_LOOKUP tips 西湖 只看携程 周末"
        query = public_query(marker, "那周末呢", (), TODAY, topic)
        self.assertEqual(query["only_sites"], ["ctrip.com"])
        query = public_query(marker, "那周末呢", ("只看小红书",), TODAY, topic)
        self.assertEqual(query["only_sites"], ["xiaohongshu.com"])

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
