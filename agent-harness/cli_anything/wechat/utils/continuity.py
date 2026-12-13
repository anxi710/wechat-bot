"""Match visible message rows without reading or changing the desktop."""
from ..core.request import Refused


def matched_end(old, rows, stop):
    """Only test ends at the last old row, after two distinct message anchors."""
    anchors = ((i, key) for i, (key, timed) in enumerate(reversed(old)) if key and not timed)
    _, last = next(anchors, (0, None))
    i = next((i for i, key in anchors if key != last), stop)
    match = None
    while i < stop:
        try:
            i = rows.index(old[-1], i, stop) + 1
        except ValueError:
            break
        if rows[max(0, i-len(old)):i] == old[-i:]:
            if match is not None:
                return None
            match = i
    return match


def overlap(old, new, *, allow_trim=False):
    """Require an unchanged prefix or a unique suffix with two distinct message anchors."""
    if new[:len(old)] == old:
        return len(old)
    end = matched_end(old, new, min(len(old), len(new)))
    if end is None:
        raise Refused("历史消息顺序改变或连续重叠不足，已停止。")
    if end == len(new) and not allow_trim:
        raise Refused("消息列表收缩且没有新行，已停止。")
    return end


def repeated_prefix(previous, current, end):
    """A trimmed tail may also match an earlier pair before a recall notice."""
    return (end < min(len(previous), len(current))
            and any(previous[j:j+2] == current[:2] for j in range(len(previous)-end)))


def replacement_end(previous, current, index):
    """Return the end of the old screen if a notice replaced exactly one row."""
    prefix = current[:index]
    if len({key for key, timed in prefix if key and not timed}) < 2:
        return None
    starts = [j for j in range(len(previous)-index) if previous[j:j+index] == prefix]
    if len(starts) != 1 or any(current[j:j+index] == prefix for j in range(1, len(current)-index+1)):
        return None
    old = previous[starts[0]:]
    # An inserted lookalike must not make the displaced command appear new.
    if old[index][0] and old[index] not in current[index:] and old[index+1:] == current[index+1:len(old)]:
        return len(old)


def echo_index(previous, current, names, draft):
    """After a redraw, only a unique echo absent from the old screen can anchor new rows."""
    hits = [i for i, name in enumerate(names) if name == draft]
    if len(hits) == 1 and current[hits[0]] not in previous:
        return hits[0]
