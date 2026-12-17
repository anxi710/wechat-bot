"""Shared command syntax, message limits and JSON lines for the private desktop."""
import base64
import json
import re

from .identity import BOT_NAME
from .request import Refused, checked, packet

NICK = re.escape(BOT_NAME)
MENTION = rf"@{NICK}[ \u2005\u3000]+"
COMMAND = re.compile(rf"(?:{MENTION})?/ask(?:[ \u2005\u3000]+(.*))?")
NAME = re.compile(rf"(?:@?{NICK}[ \u2005\u3000，,：:！!、]+|{NICK}(?=你|帮我|请问))(.+)", re.I | re.ASCII)
PHOTOS = ("Image", "Photo", "[Image]", "图片", "[图片]", "照片")
RECALL = re.compile(r".{1,80}(?:撤回了一条消息| recalled a message| recalled a message\.)")
QUOTE = re.compile(r"(?:Quote [^\n\t]{1,64}'s message|引用(?:了)?[^\n\t]{1,64}的消息)[:：][ \u2005\u3000]*(\S.*)", re.S)
WAKE = re.compile(MENTION + r"/chat[ \u2005\u3000]*")
STOP = re.compile(r"/stop[ \u2005\u3000]*")
STATUS = re.compile(MENTION + r"/status[ \u2005\u3000]*")
MODEL_STATUS = {"testing": "正在测试，稍后再查 /status", "busy": "等待空闲，稍后再查 /status",
                "ok": "连通", "failed": "测试失败", "timeout": "测试超时"}
HELP = re.compile(MENTION + r"/help[ \u2005\u3000]*")
PHOTO_LIMIT = 12*1024*1024
ALBUM_LIMIT = 40*1024*1024
MAX_PHOTOS = 9
MAX_LINE = ALBUM_LIMIT*4//3+4096
MAX_DETAILS = 6
DETAIL = re.compile(r"(?:补充(?:一下|一句|说)?|更正|纠正|勘误|说错了|打错了|刚才说错|应该是|我说的(?:是|那个)|"
                    r"我的意思是|我是指|指的是|具体是|是这几(?:个|位)|就是这几(?:个|位)|还有这(?:个|张|些)|"
                    r"再加(?:上|个|一条)|漏了(?:个|一条)|对了还有|准确地说|改成|换成|不是.+?是|"
                    r"只(?:要|看|查|搜|考虑|限)|限定(?:在|为)|范围是|时间(?:是|改成|限定)|地点(?:是|改成)|"
                    r"预算(?:是|在|不超过|[0-9一二三四五六七八九十两])|不超过[0-9一二三四五六七八九十两]|"
                    r"(?:最?近|过去)(?:半|[0-9一二三四五六七八九十两]+个?)[天周年月](?:的|内|就行|以内|[。！!])*$)")


def message_parts(text):
    first, separator, rest = checked(text).partition("\n")
    if not separator:
        return first, None
    match = QUOTE.fullmatch(rest)
    return (first, match[1]) if match else ("", None)


def parse(text, *, natural=False, standby=False):
    try:
        first = message_parts(text)[0]
    except (Refused, UnicodeError):
        return None
    match = COMMAND.fullmatch(first)
    if standby and not (match and first.startswith("@")):
        return None
    named = NAME.fullmatch(first) if not match else None
    if match:
        body = (match[1] or "").strip(" \u2005\u3000")
    elif named:
        body = named[1].strip()
        if not body or body.startswith(("/", "／")) or RECALL.fullmatch(first):
            return None
    elif (natural and first and first not in PHOTOS and not RECALL.fullmatch(first)
          and not first.lstrip().startswith(("/", "／", "[", "【", "「", ">", "＞"))
          and not re.search(r"/(?:ask|chat|stop|status|help)\b", first)
          and first.lower() != BOT_NAME.lower()):
        body = first
    else:
        return None
    if re.search(r"[@＠]", body):
        return supplement(text) if match else None
    if re.search(r"[\n\t\u200d]", body) or body.startswith((">", "＞", "「", "引用", "转发", "回复：")):
        return None
    return body or "/ask"


def supplement(text):
    """Only attach explicit corrections to an open question. Never create a request."""
    try:
        match = COMMAND.fullmatch(checked(text)) or NAME.fullmatch(text)
    except (Refused, UnicodeError):
        return None
    body = (match[1] or "") if match else text
    if (not DETAIL.match(body) or len(body) > 600 or re.search(r"[\n\t\r]|/ask|/chat|/stop|[@＠](?:所有人|all\b)", body, re.I)
            or body.endswith(("?", "？"))):
        return None
    if re.search(r"[@＠]", body):
        if not re.fullmatch(r"[^@＠]{1,48}(?:[@＠][^@＠\s]{1,36}[ \u2005\u3000]*){1,12}", body):
            return None
        body = re.sub(r"[@＠]", " ", body)
    return " ".join(body.split())


def parse_numbered_question(text, key, *, standby):
    question = parse(text, standby=standby)
    if question and re.fullmatch("[a-f0-9]{32}", key):
        return question


def checked_details(details):
    if not isinstance(details, list) or len(details) > MAX_DETAILS:
        raise Refused("问题补充不符合要求。")
    parsed = [supplement(text) or (not parse(text) and parse(text, natural=True)) for text in details]
    if not all(parsed):
        raise Refused("问题补充不符合要求。")
    return parsed


def checked_photo(encoded):
    if not isinstance(encoded, str) or len(encoded) > PHOTO_LIMIT*4//3:
        raise Refused("图片数据过长或格式不符。")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise Refused("图片编码无效。") from None
    if (not 32 < len(raw) <= PHOTO_LIMIT or not raw.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
            or not raw.endswith(b"IEND\xaeB\x60\x82")
            or not 0 < int.from_bytes(raw[16:20])*int.from_bytes(raw[20:24]) <= 25_000_000):
        raise Refused("无法确认图片格式或尺寸。")
    return raw


def checked_photos(images):
    if not isinstance(images, list) or len(images) > MAX_PHOTOS:
        raise Refused("图片数量不符。")
    photos = tuple(checked_photo(img) for img in images)
    if sum(map(len, photos)) > ALBUM_LIMIT:
        raise Refused("本次照片过大。")
    return photos


def reply(text):
    line = " ".join(checked(text).split())
    if (len(line) > 500 or re.search(r"[@＠\u200d]", line) or parse(line) is not None
            or STOP.fullmatch(line) or line == "/help"):
        raise Refused("模型输出不适合单条自动发送。")
    return line


def read(stream):
    line = stream.readline(MAX_LINE + 1)
    if not line or len(line) > MAX_LINE or not line.endswith(b"\n"):
        raise Refused("本机连接已断开或数据过长。")
    data = json.loads(line)
    if not isinstance(data, dict):
        raise Refused("本机数据格式不符。")
    return data


def read_ready(stream):
    data = read(stream)
    if set(data) != {"event", "binding", "baseline", "awake", "history"} or data["event"] != "ready":
        raise Refused("未能绑定原测试群，请确认已登录且打开原群，输入框为空。")
    return data


def send(stream, **fields):
    stream.write(packet(fields) + b"\n")
    stream.flush()
