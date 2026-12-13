"""Keep private context out of public searches and check the returned source."""
from calendar import monthrange
from contextlib import closing
from datetime import date, timedelta
from http.client import HTTPException, HTTPSConnection
import json
import re
from urllib.parse import urlsplit


PERIOD = re.compile(
    r"(?:(最?近|过去|这)|(?<!\s))\s*(半|[0-9]{1,4}|[一二两三四五六七八九十]{1,3})\s*(?:个\s*)?"
    r"(天|周|星期|月|年)(以?内)?|今天|今日|昨天|昨日|本周|本月|今年")
SITES = {"小红书": "xiaohongshu.com", "大众点评": "dianping.com", "携程": "ctrip.com",
         "12306": "12306.cn", "知乎": "zhihu.com", "美团": "meituan.com", "马蜂窝": "mafengwo.cn"}
PRIVATE = re.compile(r"(?<![\w.-])[\w.-]+@[\w.-]+|(?:https?://|[@＠]|sk-|wxid_|验证码|密码|手机号|身份证|微信号|"
                     r"密钥|api[_-]?key|token)\s*[:：=]?\s*[^\s，。；、？！]*|\d{6,}", re.I)


def months_ago(today, count):
    year, month = divmod(today.year * 12 + today.month - 1 - count, 12)
    return date(year, month + 1, min(today.day, monthrange(year, month + 1)[1]))


def publication_window(lines, today, purpose="recent"):
    """A later clarification takes precedence over the original request."""
    for line in reversed(lines):
        for match in reversed(list(PERIOD.finditer(line))):
            prefix, number, unit, suffix = match.groups()
            if number is None:
                # A travel date normally describes the trip, not the age of the review.
                if (purpose == "tips" and not re.search(r"(?:只看|仅限|只搜|只查|限定)\s*$", line[:match.start()])
                        and not re.match(r"\s*的?(?:发布|发的|更新|新发|帖子|笔记|攻略|评论|评价|报道|原文)",
                                         line[match.end():])):
                    continue
                if match[0] in ("昨天", "昨日"):
                    return (today - timedelta(days=1),) * 2
                start = {"本周": today - timedelta(days=today.weekday()),
                         "本月": today.replace(day=1), "今年": today.replace(month=1, day=1)}
                return start.get(match[0], today), today
            if not (prefix or suffix):
                continue
            if number == "半":
                if unit == "年":
                    return months_ago(today, 6), today
                if unit == "月":
                    return today - timedelta(days=15), today
                continue
            if number.isdecimal():
                count = int(number)
            else:
                digits = "零一二三四五六七八九"
                left, ten, right = number.replace("两", "二").partition("十")
                if len(left) > 1 or len(right) > 1 or "十" in right:
                    continue
                count = digits.index(left or "一")
                if ten:
                    count = count * 10 + digits.index(right or "零")
            if not count or count >= today.year:
                continue
            if unit in ("月", "年"):
                return months_ago(today, count * (12 if unit == "年" else 1)), today
            return today - timedelta(days=count * (1 if unit == "天" else 7)), today
    if purpose == "stable" and not re.search("最近|近期|最新|近况|现在|目前|实时|当前", " ".join(lines)):
        return None, today
    return today - timedelta(days=90), today


def public_query(marker, text, details, today, public_topic=""):
    fields = marker.split()
    lines = (text, *details)
    permitted = [PRIVATE.sub(" ", line) for line in (*lines, public_topic)]
    words = fields[2:]
    if (not 1 <= len(words) <= 8 or fields[0] != "WEB_LOOKUP" or fields[1] not in ("tips", "recent", "stable")
            or any(not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9][\u3400-\u9fffA-Za-z0-9.+#-]{0,19}", word)
                   or not any(word in line for line in permitted) for word in words)):
        return None
    keywords = " ".join(words)
    if len(keywords) > 80 or PRIVATE.search(keywords) or re.search(r"[a-z]\.[a-z]{2,}", keywords, re.I):
        return None
    # Only limits selected again by the planner carry over. New corrections take precedence.
    inherited = [word for word in public_topic.split() if word in words]
    lines = (*inherited, *lines)
    start, end = publication_window(lines, today, fields[1])
    sites = []
    for line in reversed(lines):
        limit = re.search(r"(?<![不别])(?:只[看查搜要从用限在]|仅[限看查搜用在]|限定)"
                          r"(?:在|用|来自|参考|搜索)?\s*([^，。；？！]+)", line)
        if limit and PERIOD.sub("", limit[1], count=1).lstrip(" 的").startswith(tuple(SITES)):
            sites = [domain for name, domain in SITES.items() if name in limit[1]]
            if sites:
                break
    return dict(keywords=keywords, today=today.isoformat(), published_from=start and start.isoformat(),
                published_to=end.isoformat(), only_sites=sites)


def sourced_reply(query, draft):
    fields = draft.split(maxsplit=2)
    if len(fields) != 3:
        return None
    published, url, body = fields
    try:
        if date.fromisoformat(published).isoformat() != published:
            return None
        source = urlsplit(url)
    except ValueError:
        return None
    if (published > query["published_to"] or published < (query["published_from"] or "")
            or source.scheme != "https" or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", source.netloc, re.I)
            or source.hostname.endswith((".local", ".internal", ".localhost", ".lan"))
            or re.search(r"(?i)(?:token|auth|secret|signature|key|password)=", source.query)
            or re.search(r"(?i)https?[:：]|www\.|交叉(?:验证|核实)|多方(?:证实|核实)|【turn|", body)):
        return None
    if query["only_sites"] and not any(source.hostname == site or source.hostname.endswith("." + site)
                                       for site in query["only_sites"]):
        return None
    if query["published_from"]:
        for parts in re.findall(r"(?<!\d)((?:19|20)\d\d)[-_/]?(0[1-9]|1[0-2])[-_/]?([0-3]\d)(?!\d)", source.path):
            if not query["published_from"] <= "-".join(parts) <= query["published_to"]:
                return None
        for year in re.findall(r"/((?:19|20)[0-9]{2})(?=[/-]|[01][0-9][0-3][0-9])", source.path):
            if year < query["published_from"][:4]:
                return None
    return f"{body} 来源 {published} {url}"


def supplemental(query):
    """Get public leads from the keyless Exa endpoint. No site controls the destination."""
    terms = query["keywords"]
    if not query["published_from"] or len(terms) > 80 or PRIVATE.search(terms):
        return []
    scope = " ".join("site:"+site for site in query["only_sites"])
    args = dict(query=(terms+" "+scope).strip(), numResults=5,
                objective=f"优先有原始发布日期的中文公开资料和本地一手来源，排除登录墙。日期限于"
                          f"{query['published_from']} 至 {query['published_to']}。")
    rpc = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="web_search_exa", arguments=args))
    try:
        with closing(HTTPSConnection("mcp.exa.ai", timeout=4)) as conn:
            conn.request("POST", "/mcp", body=json.dumps(rpc).encode(),
                         headers={"Content-Type":"application/json", "Accept":"application/json, text/event-stream"})
            response = conn.getresponse()
            if response.status != 200:
                return []
            raw = response.read(256001)
        if len(raw) > 256000:
            return []
        data = json.loads(next((s[5:] for s in raw.splitlines() if s.startswith(b"data:")), raw))
        if data["id"] != 1 or data["result"].get("isError"):
            return []
        leads = {}
        for item in data["result"]["content"]:
            if item.get("type") != "text":
                continue
            pattern = r"^Title: ([^\n]{1,240})\nURL: (https://\S{1,380})\nPublished: (\d{4}-\d\d-\d\d)(?:T|$)"
            for title, url, day in re.findall(pattern, item["text"].replace("\r\n","\n"), re.M):
                if sourced_reply(query, f"{day} {url} 线索") and title.isprintable():
                    leads[url] = dict(title=title[:100],url=url,date=day)
                    if len(leads) == 3:
                        return list(leads.values())
        return list(leads.values())
    except (OSError, HTTPException, ValueError, AttributeError, KeyError, TypeError, RecursionError):
        return []
