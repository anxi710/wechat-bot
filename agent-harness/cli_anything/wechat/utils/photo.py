"""Copy a specific WeChat photo in the private X server. Never read a file URI."""
import ctypes as c
import re
import subprocess
import time
from ..core.protocol import ALBUM_LIMIT, MAX_PHOTOS, PHOTO_LIMIT, PHOTOS
from ..core.request import Refused, now
from . import wechat_backend as ui
from .continuity import overlap
from .private_x11 import click_once, server_pid, target_point, window_info, x, xdisplay
from .watch import row_keys

QUESTION = re.compile(r"图|照片|相片|画面|拍的|这是什么|看一下|描述一下|识别一下|[几这多两一二三四五六七八九1-9]张|photo|image|picture|what is this", re.I)
MULTIPLE = re.compile(r"多张|几张|[两二三四五六七八九2-9]张|每张|各张|分别|对比|比较|这些|组图|合照|photos|images|pictures|compare", re.I)
ADJACENT = re.compile(r"给你了|发你了|发好了|发完了|就是这个|你看下|总结|概括|分析一下|翻译|说了什么|讲什么|怎么看|summari[sz]e|translate", re.I)
FAILED = "未能核对图片或复制菜单。"


def pixel_point(watch, row):
    A = watch.A
    screen = A.CoordType.SCREEN
    rect = rectangle(watch, row)
    view = rectangle(watch, watch.messages)
    start = max(view.y+5, rect.y+44)
    end = min(view.y+view.height-5, rect.y+rect.height-14)
    if rect.height < 104 or rect.width < 340 or end-start < 28:
        raise Refused(FAILED)
    # Compare the two possible thumbnail positions, excluding the author and avatars.
    with xdisplay(FAILED) as (lib, display):
        lib.XGetImage.restype = c.c_void_p
        lib.XGetPixel.restype = c.c_ulong
        root = c.c_ulong(lib.XDefaultRootWindow(display))
        image = c.c_void_p(lib.XGetImage(display, root, round(rect.x*1.5), round(start*1.5),
                                         round(rect.width*1.5), round((end-start)*1.5), c.c_ulong(-1), 2))
        if not image:
            raise Refused(FAILED)
        try:
            def score(xs):
                return len({lib.XGetPixel(image, round(x*1.5), round(y*1.5))
                            for x in xs for y in range(4, end-start-4, 4)})
            offsets = (81, 91, 103, 116)
            left, right = score(offsets), score(rect.width-dx for dx in offsets)
        finally:
            lib.XDestroyImage(image)
    if max(left, right) < 5 or abs(left-right) < 3:
        raise Refused(FAILED)
    cx = rect.x+(100 if left > right else rect.width-100)
    cy = (start+end)//2
    if A.Component.get_accessible_at_point(watch.frame, cx, cy, screen) != row:
        raise Refused(FAILED)
    return round(cx*1.5), round(cy*1.5)


def clear_clipboard():
    with xdisplay(FAILED) as (lib, display):
        atom = lib.XInternAtom(display, b"CLIPBOARD", 0)
        lib.XSetSelectionOwner(display, atom, 0, 0)
        if lib.XGetSelectionOwner(display, atom):
            raise Refused(FAILED)


def menu_point(watch, scale):
    A, S = watch.A, watch.A.StateType
    watch.app.clear_cache()
    menu = ui.single([w for w in ui.children(watch.app) if w.get_role() == A.Role.POPUP_MENU
                      and ui.has(w, S.VISIBLE, S.SHOWING)], FAILED)
    entries = ui.children(menu)
    copy = ui.single([r for r in entries if r.get_role() == A.Role.MENU_ITEM
                      and r.get_name() in ("Copy", "复制")], FAILED)
    if not entries or copy != entries[0] or not ui.has(copy, S.ENABLED, S.SENSITIVE, S.SHOWING, S.VISIBLE):
        raise Refused(FAILED)
    box = rectangle(watch, menu)
    item = rectangle(watch, copy)
    if not (box.x <= item.x < item.x+item.width <= box.x+box.width and item.height >= 16
            and box.y <= item.y < item.y+item.height <= box.y+box.height):
        raise Refused(FAILED)
    sx, sy = scale
    return (round((item.x+item.width//2)*sx), round((item.y+item.height//2)*sy),
            round(box.x*sx), round(box.y*sy), round(box.width*sx), round(box.height*sy))


def copy_photo(watch, row):
    if (watch.desktop.simulate or server_pid(False) != watch.desktop.pid
            or row.get_name() not in PHOTOS or not watch.plain(row)):
        raise Refused(FAILED)
    before = target_point(watch, chat=row)
    frame = rectangle(watch, watch.frame)
    scale = before[3]/frame.width, before[4]/frame.height
    px, py = pixel_point(watch, row)
    x("mousemove", px, py)
    if (target_point(watch, chat=row) != before or row.get_name() not in PHOTOS
            or watch.header.get_name() != watch.title or row.get_parent() != watch.messages):
        raise Refused(FAILED)
    click_once(before[0], px, py, None, watch, button=3)
    time.sleep(.14)
    point = menu_point(watch, scale)
    x("mousemove", *point[:2])
    popup, pid, active, shape = window_info(popup=True)
    if (pid != watch.app.get_process_id() or active != before[0] or popup == before[0]
            or any(abs(actual-expected) > 2 for actual, expected in zip(shape, point[2:]))
            or server_pid(False) != watch.desktop.pid or menu_point(watch, scale) != point):
        raise Refused(FAILED)
    clear_clipboard()
    try:
        click_once(popup, *point[:2], None, watch, popup_focus=before[0])
        time.sleep(.16)
        try:
            return subprocess.check_output(["/usr/bin/xclip", "-selection", "clipboard", "-o", "-target", "image/png"],
                                           stderr=subprocess.DEVNULL, timeout=2, env=ui.helper_env())
        except subprocess.SubprocessError:
            raise Refused(FAILED) from None
    finally:
        clear_clipboard()


def rectangle(watch, node):
    return watch.A.Component.get_extents(node, watch.A.CoordType.SCREEN)


class Pages:
    """Track the top visible message across short wheel movements in the bound chat."""
    def __init__(self, watch, *, startup=False):
        self.watch = watch
        self.rows = watch.snapshot()
        self.first = 0
        self.steps = 0
        self.stride = 8 if startup else 2
        self.limit = 32 if startup else 12
        self.until = now() + (32 if startup else 6)

    def wheel(self, count, direction):
        w = self.watch
        if (w.desktop.simulate or server_pid(False) != w.desktop.pid or w.invalid or w.stopped
                or w.header.get_name() != w.title or direction not in (4, 5)):
            raise Refused(FAILED)
        pos = target_point(w, w.messages, history=True)
        x("mousemove", *pos[-2:])
        if target_point(w, w.messages, history=True) != pos:
            raise Refused(FAILED)
        x("click", "--repeat", count, "--delay", 45, direction)
        time.sleep(.20)
        self.rows = w.snapshot()
        w.last = now()

    def older(self):
        if not self.rows or self.steps >= self.limit or now() >= self.until:
            raise Refused("超出本次可补读范围。")
        rect = rectangle(self.watch, self.rows[0])
        old = row_keys(self.rows, self.watch.row_key)
        self.steps += 1
        self.wheel(self.stride, 4)
        current = row_keys(self.rows, self.watch.row_key)
        candidates = []
        for i, row in enumerate(self.rows):
            after = rectangle(self.watch, row)
            if after.y-rect.y > 78*self.stride:
                break
            if (after.height == rect.height and after.y >= rect.y
                    and current[i:] == old[:len(current)-i]):
                candidates.append((i, after.y))
        i, y = ui.single(candidates, "无法确认相邻消息的顺序。")
        self.first -= i
        return y > rect.y or i > 0

    def restore(self):
        if self.steps:
            # Downward scrolling is clamped at the latest message.
            for _ in range((self.steps*self.stride+7)//8):
                self.wheel(8, 5)
            for _ in range(2):
                if self.rows:
                    last = rectangle(self.watch, self.rows[-1])
                    view = rectangle(self.watch, self.watch.messages)
                    if last.y+last.height <= view.y+view.height+1:
                        return
                self.wheel(8, 5)
            raise Refused("未能回到最新消息。")


def selection(texts, question, name=str):
    """Only follow explicit photo requests across intervening messages."""
    end = len(texts)
    plural = MULTIPLE.search(question)
    if not QUESTION.search(question) and not (
            (plural or question == "/ask" or ADJACENT.search(question)) and end and name(texts[-1]) in PHOTOS):
        return []
    if plural or re.search(r"刚才|之前|上一组|前面|刚发|上面的|刚刚|earlier", question, re.I):
        stop = max(0, end-20)
        while end > stop and name(texts[end-1]) not in PHOTOS:
            end -= 1
        if end == stop:
            return []
    start = end
    while start and name(texts[start-1]) in PHOTOS:
        start -= 1
        if end-start > MAX_PHOTOS:
            raise Refused("一次最多支持连续 9 张图片。")
    if end-start > 1 and re.search(r"最后一张|这张|最新一张|last (?:photo|picture|image)", question, re.I):
        start = end-1
    return list(range(start, end))


def album(watch, rows, question):
    """Copy a contiguous set in original order. Never return a partial set."""
    indices = selection(rows, question, lambda row: row.get_name())
    if not indices:
        return []

    def locate(index):
        items = watch.snapshot()
        pairs = [(r, k) for r, k in zip(items, row_keys(items, watch.row_key)) if not k[1]]
        keys = tuple(k for r, k in pairs)
        shifted = len(watch.rows) - overlap(watch.rows, keys, allow_trim=True)
        if index < shifted:
            raise Refused(FAILED)
        row = pairs[index-shifted][0]
        if row.get_name() not in PHOTOS or not watch.plain(row):
            raise Refused(FAILED)
        return row

    pictures = []
    total = 0
    for index in indices:
        # Reacquire a shifted row once. Only the private copy operation is repeatable.
        for attempt in range(2):
            row = locate(index)
            y = rectangle(watch, row).y
            watch.last = now()
            png = copy_photo(watch, row)
            if rectangle(watch, locate(index)).y == y:
                break
        else:
            raise Refused("图片位置改变。")
        total += len(png)
        if not png or len(png) > PHOTO_LIMIT or total > ALBUM_LIMIT:
            raise Refused("图片为空或本次照片过大。")
        pictures.append(png)
    return pictures
