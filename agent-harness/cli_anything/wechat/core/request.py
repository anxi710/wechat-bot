"""One foreground request. No chat content is written to disk."""
import fcntl
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import time
import unicodedata

from .identity import BOT_NAME

LIMIT = 8192
TTL = 300
DEMO = "演练群的读书会从周五晚上改到周六上午十点。请问现在几点开始？"
encode_json = json.JSONEncoder(ensure_ascii=False).encode


class Refused(Exception):
    pass


def now():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def revision(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def checked(text):
    if not isinstance(text, str) or not text.strip() or len(text.encode()) > LIMIT:
        raise Refused("请使用 1 至 8192 字节的非空 UTF-8 文本。")
    if not text.isprintable():
        # Skip common WeChat separators before the slower Unicode category check.
        plain = text.replace("\n", "").replace("\t", "").replace("\u200d", "").replace("\u2005", "").replace("\u3000", "")
        if not plain.isprintable() and any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in plain):
            raise Refused("文本含控制符或隐藏方向符，请重新选择。")
    return text


def trigger(text):
    return bool(re.match(rf"^/{re.escape(BOT_NAME)}(?:\s|$)", text))


def mark_time(file):
    file.seek(0)
    file.truncate()
    file.write(str(now() + TTL))
    file.flush()


def reserve():
    root = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Refused("需要仅本人可访问的运行目录。")
    path = root / "wx-hermes.recent"
    file = open(path, "a+", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW, 0o600))
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        raise Refused("另一个请求尚未结束。")
    file.seek(0)
    return file


def address(key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise Refused("取件码无效。")
    # Only the routing prefix is visible in the Linux socket namespace.
    return f"\0wx-hermes-{os.getuid()}-{key[:8]}"


def same_user(conn):
    _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return uid == os.getuid()


def packet(data):
    return encode_json(data).encode()


def exchange(key, operation, **args):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
        conn.settimeout(3)
        conn.connect(address(key))
        if not same_user(conn):
            raise Refused("本地用户不匹配。")
        conn.sendall(packet(dict(key=key, operation=operation, **args)))
        result = json.loads(conn.recv(32768))
        if not result.get("ok"):
            raise Refused("取件码、操作顺序或时效不符。")
        return result


class Request:
    def __init__(self, text, action, deadline, *, demo=False):
        self.text = checked(text)
        self.action = action
        self.deadline = deadline
        self.demo = demo
        self.key = os.urandom(16).hex()
        self.taken = False
        self.draft = None

    def __enter__(self):
        self.fresh()
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            self.server.bind(address(self.key))
            self.server.listen(2)
            self.server.setblocking(False)
        except BaseException:
            self.server.close()
            raise
        return self

    def __exit__(self, *exc):
        self.server.close()

    def fresh(self):
        if now() >= self.deadline:
            raise Refused("请求已过期，请重新选择消息。")

    def handle(self, data):
        self.fresh()
        if not isinstance(data, dict) or data.get("key") != self.key or self.draft is not None:
            return {"ok": False}
        op = data.get("operation")
        if not self.taken and (op == "take" or (op == "demo-take" and self.demo)):
            self.taken = True
            return dict(ok=True, action=self.action, untrusted_text=self.text,
                        sender=None, group_id=None, verified_mention=None,
                        visible_prefix=trigger(self.text))
        if self.taken and op == "return" and (self.demo or not data.get("demo_only")):
            self.draft = checked(data.get("draft"))
            return {"ok": True}
        return {"ok": False}

    def poll(self):
        self.fresh()
        try:
            conn, _ = self.server.accept()
        except BlockingIOError:
            return
        with conn:
            conn.settimeout(0.4)
            try:
                if same_user(conn):
                    try:
                        result = self.handle(json.loads(conn.recv(32768)))
                    except (ValueError, Refused, RecursionError):
                        result = {"ok": False}
                    conn.sendall(packet(result))
            except OSError:
                pass
