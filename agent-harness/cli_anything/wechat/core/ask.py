"""Coordinate desktop events, group history and model calls for one connection."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import socket
import subprocess
from threading import Event

from .chat import ChatSession, ChatWindow
from .draft import drafting
from .harness import HARNESS, ModelFailure, check_host
from .group_log import GroupLog, group_tag, read_anchor
from .intent import IntentBatch, MAX_BATCH, valid_labels
from .identity import BOT_NAME
from .jobs import AnswerJobs, Question
from .memory import DailyMemory, local_time, slot
from .protocol import (HELP, STATUS, WAKE, checked_details, checked_photos, parse,
                       parse_numbered_question, read, read_ready, reply, send, supplement)
from .recovery import RETRY_DELAYS, Recovery, reconnect
from .voice import HELP_TEXT, farewell, greeting, status_reply
from .web import public_query, sourced_reply, supplemental
from .request import LIMIT, Refused, Request, checked, encode_json, now, packet

PHOTO_ERROR = "这组图我没能完整读到。请把照片连续发完再提问，每组最多 9 张，单张不超过 12 MiB。"
STOP_REASONS = {
    "uncertain": "发送状态不明，请核对群内回显和输入框。不会重试。",
    "stop": "微信窗口或群聊状态变化，监听已停止。",
    "window": "群标题、焦点或窗口已变化，监听已停止。",
    "history": "无法确认原群消息仍然连续，监听已停止。",
    "expired": "等待超时或桌面暂停，监听已停止。",
}
JOURNAL_SOCKET = "/run/systemd/journal/socket"
DESKTOP_SKIPS = {"cancelled": "queue", "recalled": "queue", "queue_full": "queue",
                 "source_unverified": "pre_send"}
PROBE_TEXT = "WeChat Bot connectivity test."
PROBE_TIMEOUT = 12
PROBE_TTL = 60


def log_skip(key, phase, reason, exit_code=None):
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
        return
    message = f"request={key} phase={phase} reason={reason}"
    if type(exit_code) is int and -255 <= exit_code <= 255:
        message += f" exit_code={exit_code}"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK) as journal:
            journal.sendto(f"SYSLOG_IDENTIFIER=wechat-ask-skip\nPRIORITY=6\nMESSAGE={message}\n".encode(),
                           JOURNAL_SOCKET)
    except OSError:
        pass


def model_text(proc, cancel, request, **context):
    try:
        if cancel and cancel.is_set():
            raise ModelFailure("本轮已结束。", "cancelled")
        with drafting(request, False, **context) as poll:
            while request.draft is None:
                if cancel and cancel.is_set():
                    raise ModelFailure("本轮已结束。", "cancelled")
                if proc.poll() is not None:
                    raise ModelFailure("微信监听已退出。", "desktop_disconnected")
                poll()
        if cancel and cancel.is_set():
            raise ModelFailure("本轮已结束。", "cancelled")
    except ModelFailure:
        raise
    except (Refused, OSError) as exc:
        reason = "model_timeout" if now() >= request.deadline else "model_failed"
        message = str(exc) if isinstance(exc, Refused) else "无法启动本机模型。"
        raise ModelFailure(message, reason) from None
    return request.draft.strip()


def probe_model(proc, cancel):
    try:
        draft = model_text(proc, cancel, Request(PROBE_TEXT, "probe", now() + PROBE_TIMEOUT))
        return "ok" if draft == "WX_MODEL_OK" else "failed"
    except ModelFailure as exc:
        return {"model_timeout": "timeout", "cancelled": "busy"}.get(exc.reason, "failed")


def classify(proc, context, parent, lines, cancel):
    """Return labels only. The model cannot supply text or commands for the queue."""
    silent = "-" * len(lines)
    payload = {"context": [s[:220] for s in context[-12:]], "pending": parent[:400],
               "lines": [s[:360] for s in lines]}
    while len(body := packet(payload)) > LIMIT:
        if len(payload["context"]) > 2:
            payload["context"].pop(0)
        else:
            payload["lines"] = [s[:max(1,len(s)//2)] for s in payload["lines"]]
    try:
        labels = model_text(proc, cancel, Request(body.decode(), "intent", now()+24))
        if valid_labels(labels, len(lines)):
            return labels
    except Refused:
        pass
    return silent


def web_reply(query, draft, on_search=None):
    result = sourced_reply(query, draft)
    if result is None:
        start = query["published_from"]
        period = f"{start} 至 {query['published_to']} " if start else ""
        return f"没找到{period}能核实原文和发布日期的资料。"
    line = reply(result)
    if on_search:
        on_search(query["keywords"])
    return line


def generate(text, process, history, photos=(), memories=(), cancel=None, details=(), recovered=False, *,
             inferred=False, public_topic="", on_search=None):
    deadline = now() + 95

    # Only the first, tool-free call gets group context.
    draft = model_text(process, cancel, Request(text, "ask", deadline), history=history, photos=photos,
                       details=details, recovered=recovered, inferred=inferred, public_topic=public_topic,
                       memories=memories)
    if draft == "NO_REPLY":
        return None
    if not draft.startswith("WEB_LOOKUP"):
        return reply(draft)
    query = public_query(draft, text, details, local_time().date(), public_topic)
    if not query:
        return "请补充要查的公开名称和条件，别带个人信息。"
    leads = supplemental(query)
    if leads:
        query["leads"] = leads
    search = Request(encode_json(query), "web", deadline)
    return web_reply(query, model_text(process, cancel, search), on_search)


def deliver(proc, key, question, limited, photos, cancel, details):
    session = question.session
    answer = None
    searched = []
    if not limited:
        try:
            answer = generate(question.text, proc, question.history, photos, question.memories, cancel, details,
                              question.recovered, inferred=question.inferred,
                              public_topic=session.topic if session.awake else question.standby_topic,
                              on_search=searched.append)
            if answer is None and not (cancel and cancel.is_set()):
                log_skip(key, "model", "no_reply")
        except ModelFailure as exc:
            if exc.reason != "cancelled" and not (cancel and cancel.is_set()):
                log_skip(key, "model", exc.reason, exc.exit_code)
        except Refused:
            if not (cancel and cancel.is_set()):
                log_skip(key, "model", "invalid_result")
    if proc.poll() is None:
        session.stage(key, answer, searched, question.text)
        send(proc.stdin, id=key, answer=answer)


def admitted(times):
    instant = now()
    while times and times[0] < instant-60:
        times.popleft()
    if len(times) >= 10:
        return False
    times.append(instant)
    return True


class HostEvents:
    """Dispatch one desktop connection in order while model calls run in the pool."""

    def __init__(self, proc, pool, status, heartbeat, log, recovery_path, probes):
        self.proc = proc
        self.pool = pool
        self.probes = probes
        self.status = status
        self.heartbeat = heartbeat
        self.log = log
        self.memory = DailyMemory(log)
        self.recovery = Recovery(recovery_path, log.path.stem)
        self.jobs = AnswerJobs()
        self.intents = IntentBatch(parse)
        self.answer_times = deque()
        self.route_times = deque()
        self.sent = self.skipped = 0
        self.probe = None
        self.probe_until = 0
        self.probe_cancel = Event()

    def report(self, state):
        self.status(state, self.sent, self.skipped, self.detail)

    def start(self, ready):
        awake = ready["awake"]
        self.binding = ready["binding"] if ready["history"] else None
        self.rechecks = 0
        if ready["history"]:
            self.connection, awake = self.recovery.restore(self.proc, self.log, ready["baseline"], awake)
        else:
            self.connection = ""
            self.log.sync(ready["baseline"])
        self.session = ChatSession(awake)
        self.report_history()
        self.schedule_maintenance(local_time())

    def report_history(self):
        self.detail = self.connection + f"近 6 小时可用 {len(self.memory.context(local_time())[0])} 条原文"
        self.report(self.session.status)

    def recheck(self, data):
        if (not self.binding or data.get("binding") != self.binding or self.session.awake
                or self.jobs.pending_ids or self.rechecks >= len(RETRY_DELAYS) or not self.log.gap.exists()):
            raise Refused("无法确认空闲原群历史复核。")
        self.rechecks += 1
        detail, _ = reconnect(self.proc, self.log, data.get("baseline"))
        send(self.proc.stdin, connected=not self.log.gap.exists())
        self.connection = f"{detail} · 复核 {self.rechecks}/{len(RETRY_DELAYS)} · "
        self.report_history()

    def schedule_maintenance(self, instant):
        self.probe_cancel.set()
        self.period = slot(instant)
        self.maintenance = self.pool.submit(self.memory.maintain, instant, self.proc)

    def tick(self):
        if self.heartbeat:
            self.heartbeat()
        instant = local_time()
        if self.maintenance.done() and slot(instant) != self.period:
            self.schedule_maintenance(instant)
        if self.maintenance.done() and self.maintenance.exception():
            self.report("摘要失败，保留原文并继续监听")

    def route(self, data):
        if not self.session.awake:
            raise Refused("会话判断批次无效。")
        context = self.intents.begin(data.get("lines"), self.jobs.pending_ids, *self.memory.context(local_time()))
        if context is None or not admitted(self.route_times):
            return
        parent = self.jobs.parent_text(data["parent"])
        self.session.mark_answer(context)
        self.probe_cancel.set()
        self.intents.submit(self.pool, classify, self.proc, context, parent)
        if not self.jobs.pending_ids:
            self.report("判断是否需要接话")

    def select(self, key):
        if not self.jobs.can_add(key) or not self.session.awake:
            raise Refused("待接话的消息已变化。")
        question, text, history, memories = self.intents.select(key)
        self.jobs.register(key, question, text, history, memories, self.session, inferred=True)

    def record_message(self, data, key):
        text = checked(data["text"])
        offset = self.recovery.offset(data) if data["event"] == "resume" else 0
        if key is not None:
            question = parse_numbered_question(text, key, standby=not self.session.awake)
            if not question or not self.jobs.can_add(key):
                raise Refused("原群问题序号或正文不符。")
            history, memories = self.memory.context(local_time())
            if offset:
                history = self.recovery.consume(history, offset)
            self.jobs.register(key, question, text, history, memories, self.session, recovered=bool(offset))
        record = self.log.tail(offset)[0] if offset else self.log.append(text, request_id=key)
        if key:
            self.recovery.add(key, record, offset)

    def ask(self, data, key):
        self.probe_cancel.set()
        task = self.jobs.begin(key)
        try:
            details = checked_details(data.get("details", []))
        except Refused:
            log_skip(key, "input", "invalid_details")
            raise
        limited = not admitted(self.answer_times)
        if limited:
            log_skip(key, "queue", "rate_limited")
        self.detail = self.connection + f"最近一问附带 {len(task.history)} 条原文、{len(task.memories)} 条摘要要点"
        try:
            photos = checked_photos(data.get("photos", []))
        except Refused:
            # Do not ask a text-only model to infer a missing album.
            send(self.proc.stdin, id=key, answer=None if limited else reply(PHOTO_ERROR))
            return
        if photos:
            self.detail += f"、{len(photos)} 张图片"
        if details:
            self.detail += f"、{len(details)} 条补充"
        if task.recovered:
            self.detail += " · 断线补答"
        self.report("模型回答中")
        self.jobs.submit(self.pool, deliver, self.proc, limited, photos, details)

    def model_status(self):
        instant = now()
        if self.probe is not None:
            if not self.probe.done():
                return "testing"
            try:
                result = self.probe.result()
            except Exception:
                result = "failed"
            if result != "busy" and instant < self.probe_until:
                return result
        if self.jobs.pending_ids or self.intents.busy or not self.maintenance.done():
            return "busy"
        self.probe_cancel = Event()
        self.probe = self.probes.submit(probe_model, self.proc, self.probe_cancel)
        self.probe_until = instant + PROBE_TTL
        return "testing"

    def prepare_write(self, key):
        if key:
            # Retire replay eligibility before the desktop gets permission to write.
            self.jobs.require_write(key)
            self.recovery.retire(key)
            send(self.proc.stdin, write=key)
        self.report("正在核对原群")

    def finish(self, key, *, sent):
        self.jobs.finish(key)
        if sent:
            self.sent += 1
            self.session.confirm(key)
        else:
            self.recovery.retire(key)
            self.skipped += 1
        self.report("模型回答中" if sent and self.jobs.busy else self.session.status)

    def dispatch(self, data):
        kind = data.get("event")
        key = data.get("id")
        match kind:
            case "chat" | "discard":
                if kind == "chat":
                    self.session = ChatSession(data["awake"])
                    self.recovery.chat(self.session.awake)
                self.intents.discard()
            case "route":
                self.route(data)
            case "labels":
                labels = self.intents.labels()
                send(self.proc.stdin, labels=labels)
                if labels is not None and not self.jobs.pending_ids:
                    self.report(self.session.status)
            case "selected":
                self.select(key)
            case "cancel":
                self.jobs.cancel(key)
            case "resumed":
                self.recovery.resumed()
            case "tick":
                self.tick()
            case "recheck":
                self.recheck(data)
            case "line" | "resume":
                self.record_message(data, key)
            case "ask":
                self.ask(data, key)
            case "sync":
                self.log.sync(data["baseline"])
                self.report("已重新核对原群，等待新指令")
            case "sent" | "skip":
                if kind == "skip":
                    reason = data.get("reason")
                    if isinstance(reason, str) and reason in DESKTOP_SKIPS:
                        log_skip(key, DESKTOP_SKIPS[reason], reason)
                self.finish(key, sent=kind == "sent")
            case "send_guard":
                if isinstance(key, str) and key in self.jobs.pending_ids:
                    log_skip(key, "pre_send", "source_unverified")
            case "model_status":
                send(self.proc.stdin, model=self.model_status())
            case "writing":
                self.prepare_write(key)
            case _:
                raise Refused(STOP_REASONS.get(kind, "监听数据格式不符。"))


def bridge(proc, status, container, anchor=None, heartbeat=None, recovery_path=None):
    ready = read_ready(proc.stdout)
    if anchor and group_tag(anchor["container"], ready["binding"]) != anchor["tag"]:
        raise Refused("原群记录与本次绑定不符。")
    log = GroupLog(anchor["container"] if anchor else container, ready["binding"])
    with ThreadPoolExecutor(max_workers=3) as pool, ThreadPoolExecutor(max_workers=1) as probes:
        events = HostEvents(proc, pool, status, heartbeat, log, recovery_path, probes)
        try:
            events.start(ready)
            del ready
            while True:
                events.dispatch(read(proc.stdout))
        finally:
            events.probe_cancel.set()


def host(container):
    if not re.fullmatch("[a-f0-9]{64}", container):
        raise Refused("临时桌面标识无效。")
    root = "hermes-wechat-service" if os.environ.get("WX_PERSIST") == "1" else "hermes-wechat"
    path = Path(os.environ["XDG_RUNTIME_DIR"]) / root / "ask.status"
    error = path.with_suffix(".error")

    def notify(message):
        destination = os.environ.get("NOTIFY_SOCKET")
        if destination:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                if destination.startswith("@"):
                    destination = "\0" + destination[1:]
                sock.sendto(message, destination)

    def status(state, sent, skipped, detail):
        path.write_text(f"{state} · 群内回显 {sent} 条 · 跳过 {skipped} 条 · {detail}\n")
        if state in ("待唤醒", "就绪") and not sent and not skipped:
            notify(b"READY=1\nWATCHDOG=1")
    command = ["/usr/bin/podman", "exec", "-i", "--env", f"WX_BOT_NAME={BOT_NAME}",
               "--env", f"WX_HARNESS={HARNESS}", container, "/bin/sh", "/session/cli.sh", "ask"]
    try:
        check_host()
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            try:
                pin = read_anchor(path.with_name("ask.anchor"))
                if root == "hermes-wechat-service" and not pin:
                    raise Refused("原群校验记录缺失。")
                recovery_path = Path.home()/".config/hermes-wechat/catchup" if root == "hermes-wechat-service" else None
                bridge(proc, status, container, pin, lambda: notify(b"WATCHDOG=1"), recovery_path)
            finally:
                proc.stdin.close()
                try:
                    proc.wait(3)
                except subprocess.TimeoutExpired:
                    proc.terminate()
    except Refused as exc:
        error.write_text(str(exc) + "\n")
        raise
    except Exception:
        error.write_text("本机连接或模型服务不可用，已停止。\n")
        raise
