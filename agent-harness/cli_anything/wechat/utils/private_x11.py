"""One physical Send click on the designated private X server only."""
import ctypes as c
from contextlib import contextmanager
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import time

from ..core.request import Refused, now
from . import wechat_backend as ui

BLOCKED = "无法核实独立的 Podman Xvnc :9 桌面，拒绝使用鼠标。"
USED = "本桌面已有固定回复尝试记录，禁止重发。"


def podman():
    if (os.getenv("container") not in ("podman", "oci") or os.getenv("DISPLAY") != ":9"
            or os.getenv("WAYLAND_DISPLAY") or not Path("/run/.containerenv").is_file()
            or not Path("/tmp/xdg/session.bus").is_file()
            or not Path("/bridge/desktop.sock").is_socket()):
        raise Refused(BLOCKED)
    maps = [tuple(map(int, line.split())) for line in Path("/proc/self/uid_map").read_text().splitlines()]
    uid = os.getuid()
    if not any(start <= uid < start + count for start, _, count in maps):
        raise Refused(BLOCKED)
    # In a nested keep-id namespace the outer UID 0 maps only to the invoking user.
    for start, outer, count in maps:
        if outer == 0 and not (uid != 0 and start == uid and count == 1):
            raise Refused(BLOCKED)


def server_pid(simulate):
    display = os.environ.get("DISPLAY", "")
    if simulate:
        if (os.getenv("WX_ISOLATED_FIXTURE") != "1" or not re.fullmatch(r":[0-9]+", display)
                or int(display[1:]) < 99 or os.getenv("WAYLAND_DISPLAY")
                or not Path(os.environ["XAUTHORITY"]).resolve().is_relative_to(Path.home())):
            raise Refused(BLOCKED)
    else:
        podman()
    # Both local X transports must lead to the same private server, never a host bind mount.
    path = "/tmp/.X11-unix/X" + display[1:]
    pids = set()
    for address in (path, "\0" + path):
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(1)
            try:
                sock.connect(address)
            except ConnectionRefusedError:
                if address != path:
                    continue
                raise
            pid, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if pid <= 0 or uid != os.getuid():
                raise Refused(BLOCKED)
            pids.add(pid)
    pid = ui.single(list(pids), BLOCKED)
    process = Path(f"/proc/{pid}")
    binary = "/usr/bin/Xvfb" if simulate else "/usr/bin/Xvnc"
    args = (process / "cmdline").read_bytes().decode().split("\0")
    if not (process / "exe").samefile(binary) or args.count(display) != 1:
        raise Refused(BLOCKED)
    flags = ({"-auth": os.environ["XAUTHORITY"]} if simulate
             else {"-rfbport": "-1", "-rfbunixpath": "/bridge/desktop.sock"})
    flags["-nolisten"] = "tcp"
    for flag, value in flags.items():
        if args.count(flag) != 1 or args[args.index(flag)+1] != value:
            raise Refused(BLOCKED)
    return pid


def x(*args):
    return subprocess.run(["/usr/bin/xdotool", *map(str, args)], timeout=2, check=True, env=ui.helper_env(),
                          capture_output=True, text=True).stdout.strip()


@contextmanager
def xdisplay(error, *, grab=False):
    lib = c.CDLL("libX11.so.6")
    lib.XOpenDisplay.restype = c.c_void_p
    lib.XDefaultRootWindow.restype = c.c_ulong
    display = c.c_void_p(lib.XOpenDisplay(None))
    if not display:
        raise Refused(error)
    try:
        if grab:
            lib.XGrabServer(display)
        yield lib, display
    finally:
        if grab:
            lib.XUngrabServer(display)
        lib.XCloseDisplay(display)


def window_info(*, popup=False):
    # xdotool's %1 is the exact window selected by the first command.
    select, check = ("getmouselocation", "getactivewindow") if popup else ("getactivewindow", "getwindowfocus")
    pid, *fields, owner = x(select, "getwindowpid", "%1", "getwindowgeometry", "--shell", "%1", check).splitlines()
    values = dict(field.split("=") for field in fields)
    return int(values["WINDOW"]), int(pid), int(owner), tuple(int(values[k]) for k in ("X", "Y", "WIDTH", "HEIGHT"))


def fit_history(watch):
    """Enlarge only the bound chat on the private display after the owner logs in."""
    if watch.desktop.simulate:
        return
    watch.snapshot()
    if server_pid(False) != watch.desktop.pid:
        raise Refused(BLOCKED)
    pos = target_point(watch, watch.messages, history=True)
    if pos[4] >= 4700:
        return

    def screen(*args):
        return subprocess.run(["/usr/bin/xrandr", *args], timeout=3, check=True, text=True,
                              capture_output=True, env=ui.helper_env()).stdout

    modes = screen("--query")
    if not re.search(r"^VNC-0 connected 1600x(?:1050|4800)\+0\+0 ", modes, re.M):
        raise Refused("独立桌面分辨率异常。")
    if "1600x4800" not in modes:
        screen("--newmode", "1600x4800", "510.0", "1600", "1648", "1680", "1760",
               "4800", "4803", "4809", "4830")
        screen("--addmode", "VNC-0", "1600x4800")
    screen("--output", "VNC-0", "--mode", "1600x4800")
    time.sleep(.25)
    watch.snapshot()
    if target_point(watch, watch.messages, history=True)[0] != pos[0]:
        raise Refused(BLOCKED)
    x("windowsize", pos[0], pos[3], 4700)
    time.sleep(.5)
    watch.snapshot()
    if target_point(watch, watch.messages, history=True)[4] < 4600:
        raise Refused("微信消息区未能扩展。")


def target_point(watch, chat=None, *, history=False):
    A, S = watch.A, watch.A.StateType
    frame, button = watch.frame, watch.send if chat is None else chat
    if history and chat != watch.messages:
        raise Refused(BLOCKED)
    pid = watch.app.get_process_id()
    if (not watch.client.samefile(f"/proc/{pid}/exe") or not ui.has(frame, S.ACTIVE, S.SHOWING, S.VISIBLE)
            or not ui.has(button, S.ENABLED, S.SENSITIVE, S.SHOWING, S.VISIBLE)
            or (chat is None and (not button.is_action() or button.get_n_actions() != 1
                                  or button.get_action_name(0) != "SetFocus"))
            or (history and chat.get_role() not in (A.Role.LIST, A.Role.LIST_BOX))
            or (chat is not None and not history and chat.get_role() != A.Role.LIST_ITEM)):
        raise Refused("私有桌面窗口未激活或发送按钮状态不符。")
    window, owner, focus, geometry = window_info()
    if owner != pid or focus != window:
        raise Refused("私有桌面活动窗口不属于当前微信。")
    left, top, width, height = geometry
    screen = A.CoordType.SCREEN
    rect = A.Component.get_extents(frame, screen)
    q = A.Component.get_extents(button, screen)
    if (min(rect.width, rect.height, q.width, q.height) <= 0
            or abs(width/rect.width - 1.5) > .01 or abs(height/rect.height - 1.5) > .01
            or abs(left - 1.5*rect.x) > 2 or abs(top - 1.5*rect.y) > 2
            or not (rect.x <= q.x < q.x+q.width <= rect.x+rect.width
                    and rect.y <= q.y < q.y+q.height <= rect.y+rect.height)):
        raise Refused("私有窗口位置、缩放或按钮范围不符。")
    cx, cy = q.x + q.width//2, q.y + q.height//2
    hit = A.Component.get_accessible_at_point(frame, cx, cy, screen)
    direct = hit and hit != button and hit.get_parent() == button and ui.has(hit, S.SHOWING, S.VISIBLE)
    if hit != button and not (history and direct and hit.get_role() == A.Role.LIST_ITEM) and not (
            chat is None and direct and hit.get_role() == A.Role.LABEL and hit.get_name() in ("Send", "发送")):
        raise Refused("私有桌面未能准确命中目标控件。")
    px = round(left + width * (cx-rect.x)/rect.width)
    py = round(top + height * (cy-rect.y)/rect.height)
    return window, left, top, width, height, q.x, q.y, q.width, q.height, px, py


def click_once(window, px, py, marker, watch, *, popup_focus=None, button=1):
    if not ((marker is not None and button == 1 and popup_focus is None)
            or (marker is None and button == 3 and popup_focus is None)
            or (marker is None and button == 1 and popup_focus is not None)):
        raise Refused(BLOCKED)
    test = c.CDLL("libXtst.so.6")
    root, child, focus = c.c_ulong(), c.c_ulong(), c.c_ulong()
    coords = [c.c_int() for _ in range(5)]

    def under(parent):
        if not lib.XQueryPointer(display, c.c_ulong(parent), c.byref(root), c.byref(child),
                                 *(c.byref(v) for v in coords)) or (coords[0].value, coords[1].value) != (px, py):
            raise Refused("私有桌面指针已移动。")
        return child.value

    # Keep other X clients from changing the stack between the final hit test and the click.
    with xdisplay(BLOCKED, grab=True) as (lib, display):
        lib.XGetInputFocus(display, c.byref(focus), c.byref(c.c_int()))
        top = under(lib.XDefaultRootWindow(display))
        if (focus.value != (popup_focus or window) or not top or (top != window and under(top) != window)
                or under(window) or coords[4].value or watch.invalid or watch.stopped
                or now() >= watch.expires or now() - watch.last > 4):
            raise Refused("私有桌面存在遮挡、焦点或指针变化，已停止。")
        if marker is not None:
            try:
                marker.touch(exist_ok=False, mode=0o600)
            except FileExistsError:
                raise Refused(USED) from None
            watch.clicked = True
            watch.deadline = now() + 2
        if not test.XTestFakeButtonEvent(display, button, 1, 0) or not test.XTestFakeButtonEvent(display, button, 0, 0):
            raise Refused("私有桌面未确认单次点击。")


class PrivateDesktop:
    def __init__(self, simulate, *, ask=False):
        self.simulate = simulate
        self.root = Path.home() if simulate else Path("/tmp/xdg")
        self.notes = self.root
        if ask and not simulate and os.getenv("WX_PERSIST") == "1":
            self.notes = Path.home()/".local/state/hermes"
            self.notes.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.marker = self.notes/"ask.pending" if ask else self.root/"fixed-reply.attempted"
        self.pid = server_pid(simulate)
        if self.marker.exists():
            raise Refused("上次模型回复的发送结果不明，请核对原群。" if ask else USED)

    def click(self, watch):
        if self.marker.exists() or server_pid(self.simulate) != self.pid:
            raise Refused("已有尝试记录或私有桌面已变化。")
        before = target_point(watch)
        x("mousemove", *before[-2:])
        watch.unchanged(watch.draft)
        if target_point(watch) != before or server_pid(self.simulate) != self.pid:
            raise Refused("移动指针后目标改变。")
        click_once(before[0], *before[-2:], self.marker, watch)
