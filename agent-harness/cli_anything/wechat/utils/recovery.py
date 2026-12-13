"""Restore the original desktop view before accepting the host's replay plan."""
from ..core.group_log import HISTORY_LIMIT
from ..core.identity import BOT_NAME
from ..core.jobs import MAX_PENDING
from ..core.protocol import STOP, parse, read
from ..core.request import Refused, now
from .photo import Pages
from .watch import matched_end, overlap, row_keys


def gap_boundary(old, extra, current):
    """Find a unique end of the old screen in the recovered prefix."""
    return matched_end(old, extra + current[:1], len(extra)+1)


def check_history(watch, stream, emit):
    pages = None
    try:
        while True:
            request = read(stream)
            if request == {"history": "done"}:
                break
            if request != {"history": "older"}:
                raise Refused("历史补读请求无效。")
            if pages is None:
                pages = Pages(watch, startup=True)
                if watch.visible(pages.rows) != watch.rows:
                    raise Refused("历史补读前微信视图已变化。")
            first = pages.first
            try:
                while pages.first == first and pages.older():
                    pass
                rows = pages.rows[:first-pages.first]
            except Refused:
                rows = []
            emit("older", rows=watch.readable(rows, HISTORY_LIMIT), end=not rows)
    finally:
        if pages:
            pages.restore()
    latest = watch.visible(watch.snapshot())
    end = overlap(watch.rows, latest, allow_trim=True)
    watch.last = now()
    emit("restored")
    plan = read(stream)
    batch = plan.get("resume")
    singles = plan.pop("singles", None)
    if (set(plan) != {"resume", "awake", "connected"} or type(plan["awake"]) is not bool
            or type(plan["connected"]) is not bool
            or (singles is not None) != (bool(batch) and not plan["awake"])
            or not isinstance(batch, list) or len(batch) > HISTORY_LIMIT):
        raise Refused("无法确认补答范围。")
    watch.connected = plan["connected"]
    if not plan["awake"]:
        watch.chat.update(0)
    if batch:
        resume(watch, batch, end, singles=singles)


def resume(watch, batch, end, *, singles=None):
    # The host identified the gap. Independently match every visible row before enqueuing.
    rows = watch.items[end-len(batch):end]
    if (len(batch) > end or len(rows) != len(batch) or not any(parse(t) for t in batch)
            or any(not watch.plain(row) or row.get_name() != text or STOP.fullmatch(text)
                   for row, text in zip(rows, batch))):
        raise Refused("原群补答的消息顺序不符。")
    if singles is None:
        watch.chat.accept(f"@{BOT_NAME} /chat", now())
    elif (watch.chat.until or not isinstance(singles, list) or not 1 <= len(singles) <= MAX_PENDING
          or any(type(n) is not int or not 1 <= n <= len(batch) or not parse(batch[-n], standby=True)
                 for n in singles) or len(set(singles)) != len(singles)):
        raise Refused("单次补答与原群问题不符。")
    watch.sequence = len(watch.rows)-len(batch)
    for index, text in enumerate(batch):
        offset = len(batch)-index
        watch.ingest(text, singles is None or offset in singles, recovered=offset)


def backfill(watch, current):
    pages = Pages(watch)
    if watch.visible(pages.rows) != current:
        return None
    extra = []
    try:
        while True:
            first = pages.first
            if not pages.older():
                return None
            rows = pages.rows[:first-pages.first]
            extra[:0] = [(key, row.get_name() or "", watch.plain(row))
                         for key, row in zip(row_keys(rows, watch.row_key), rows) if not key[1]]
            keys = tuple(k for k, _, _ in extra)
            end = gap_boundary(watch.rows, keys, current)
            if end is not None:
                return extra[end:], max(0, end-len(extra))
    except Refused:
        return None
    finally:
        pages.restore()
