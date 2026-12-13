import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import time

from ..core.request import Refused, LIMIT, checked

OFFICIAL = Path("/opt/wechat/wechat")
GROUP_TITLE = re.compile(r"[^\n]{1,65}[(（][0-9]+[）)]\s*")
CLIENT = Path("/usr/bin/wechat")
if not CLIENT.is_file():
    CLIENT = OFFICIAL


def helper_env():
    return {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}


def status():
    version = None
    if CLIENT.is_file() and shutil.which("rpm"):
        result = subprocess.run(["rpm", "-qf", "--qf", "%{VERSION}", str(CLIENT.resolve())],
                                capture_output=True, timeout=5, text=True, env=helper_env())
        if result.returncode == 0:
            version = result.stdout
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
        available = True
    except (ImportError, ValueError):
        available = False
    bus = None
    if os.getenv("DBUS_SESSION_BUS_ADDRESS"):
        try:
            import dbus
            bus = bool(dbus.SessionBus().name_has_owner("org.a11y.Bus"))
        except (ImportError, RuntimeError):
            pass
        except dbus.DBusException:
            pass
    return dict(wechat=os.access(CLIENT, os.X_OK), version=version,
                wayland=bool(os.getenv("WAYLAND_DISPLAY")), atspi=available,
                accessibility_bus_owned=bus, wechat_accessibility="未探测",
                clipboard_read=bool(shutil.which("wl-paste")),
                clipboard_write=bool(shutil.which("wl-copy")),
                watch="前台校准、单条复核或显式一次口令测试", verified_mention=None, auto_send=False)


def clipboard():
    with subprocess.Popen(["wl-paste", "--no-newline", "--type", "text"],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=helper_env()) as proc:
        end = time.monotonic() + 4
        raw = bytearray()
        try:
            while len(raw) <= LIMIT:
                if not select.select([proc.stdout], [], [], max(0, end - time.monotonic()))[0]:
                    raise Refused("读取剪贴板超时。")
                block = os.read(proc.stdout.fileno(), LIMIT + 1 - len(raw))
                if not block:
                    if proc.wait(timeout=1):
                        raise Refused("无法读取纯文本，请重新复制。")
                    return checked(raw.decode())
                raw.extend(block)
            raise Refused("选区超过 8192 字节。")
        finally:
            if proc.poll() is None:
                proc.kill()


def copy(text):
    subprocess.run(["wl-copy", "--type", "text/plain;charset=utf-8"],
                   input=text.encode(), check=True, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=4, env=helper_env())


def single(items, error="无法确认唯一的活动测试窗口和消息选区，请改用手动复制。"):
    if len(items) != 1:
        raise Refused(error)
    return items[0]


def accessibility():
    import dbus
    if not dbus.SessionBus().name_has_owner("org.a11y.Bus"):
        raise Refused("无障碍总线未运行。")
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi as A
    A.set_timeout(1000, 2000)
    return A


def children(node):
    count = node.get_child_count()
    if count < 0 or count > 512:
        raise Refused("控件数量异常。")
    return [node.get_child_at_index(i) for i in range(count)]


def has(node, *states):
    return all(map(node.get_state_set().contains, states))


def window(A, title, executable=CLIENT, *, embedded=False, empty_sidebar=False):
    R, S = A.Role, A.StateType
    matches = []
    for app in children(A.get_desktop(0)):
        pid = app.get_process_id()
        try:
            if executable.samefile(f"/proc/{pid}/exe"):
                matches.append(app)
        except (FileNotFoundError, PermissionError):
            continue
    app = single(matches, "无障碍总线上未找到唯一的微信进程。")
    app.clear_cache()
    windows = children(app)
    if embedded and any(has(w, S.SHOWING) and (w.get_role() in (R.DIALOG, R.ALERT, R.POPUP_MENU)
                                                or has(w, S.MODAL)) for w in windows):
        raise Refused("微信存在可见弹窗，无法确认唯一目标。")
    frames = [w for w in windows if w.get_role() in (R.FRAME, R.FILLER, R.WINDOW, R.DIALOG)]
    main_titles = ("微信", "WeChat", "Weixin")
    exact = [w for w in frames if title and w.get_name() == title and title not in main_titles]
    main = embedded and not exact
    if main:
        frame = single([w for w in frames if w.get_name() in main_titles],
                       "未找到标题完全匹配的独立群窗口或唯一微信主窗口。")
    else:
        frame = single(exact, "未找到标题完全匹配的唯一独立群窗口。")
    frame.clear_cache()
    state = frame.get_state_set().contains
    if not state(S.SHOWING) or not state(S.VISIBLE) or state(S.ICONIFIED):
        raise Refused("测试会话已隐藏或最小化。")
    if not embedded and not state(S.ACTIVE):
        raise Refused("测试会话不在前台。")
    pending = [(frame, ())]
    lists, labels, controls, sidebars = [], [], [], []
    depth = list_count = named = 0
    rows = (R.LIST, R.LIST_BOX)
    inputs = (R.TEXT, R.ENTRY, R.PUSH_BUTTON)
    fields = inputs + (R.LABEL, R.STATIC, R.HEADING, R.TITLE_BAR)
    leaves = (R.LIST_ITEM, R.PASSWORD_TEXT, R.TABLE, R.TREE, R.TREE_TABLE, R.DOCUMENT_WEB, R.IMAGE)
    seen = set()
    while pending:
        node, ancestors = pending.pop()
        if node.path in seen:
            continue
        seen.add(node.path)
        depth = max(depth, len(ancestors))
        if len(seen) > 1024:
            raise Refused("测试界面结构不明确。")
        role = node.get_role()
        if role in rows:
            list_count += 1
            name = node.get_name()
            if name in ("消息", "Messages"):
                named += 1
                if has(node, S.SHOWING, S.VISIBLE):
                    lists.append((node, ancestors))
            elif empty_sidebar and name in ("会话", "聊天", "Chats") and has(node, S.SHOWING, S.VISIBLE):
                sidebars.append(node)
        elif role in fields:
            state = node.get_state_set().contains
            if not state(S.SHOWING) or not state(S.VISIBLE):
                continue
            if role in inputs:
                controls.append((node, ancestors))
            if main and role not in (R.ENTRY, R.PUSH_BUTTON) and not state(S.EDITABLE):
                labels.append((node, ancestors))
        elif role not in leaves:
            if main and not has(node, S.SHOWING):
                continue
            branch = ancestors + ((node.path, role),)
            pending.extend((child, branch) for child in children(node))
    if empty_sidebar:
        if (not main or lists or not has(frame, S.ACTIVE)
                or any(node.is_editable_text() and has(node, S.EDITABLE)
                       and node.get_character_count() for node, _ in controls)):
            raise Refused("请保留当前会话，拒绝自动切换。")
        return app, frame, single(sidebars, "缺少唯一会话列表。")
    if not lists:
        reason = "“消息”列表不可见" if named else "未找到名为“消息”的列表"
        raise Refused(f"{reason}。遍历深度 {depth}，列表数 {list_count}。")
    messages, branch = single(lists, "存在多个可见的“消息”列表，无法唯一定位。")
    header, section = None, ()
    if main:
        # The header can sit beside a nested splitter containing the message list.
        headers = []
        for node, path in labels:
            common = branch if path == branch else os.path.commonprefix((branch, path))
            if len(common) > 1 and common[-1][1] != R.SPLIT_PANE:
                name = node.get_name()
                if (name == title if title is not None else GROUP_TITLE.fullmatch(name or "")):
                    headers.append((node, common))
        header, section = single(headers, "未在消息区找到唯一匹配的可见群标题，请改用独立群窗口。")
    controls = [node for node, path in controls if path[:len(section)] == section]
    return app, frame, messages, controls, header


def selected(title, executable=CLIENT):
    A = accessibility()
    R, S = A.Role, A.StateType

    def snapshot():
        app, frame, messages, _, _ = window(A, title, executable)
        item = single([child for child in children(messages) if has(child, S.SELECTED)])
        if (item.get_role() != R.LIST_ITEM or not has(item, S.VISIBLE, S.SHOWING)
                or not (has(item, S.FOCUSED) or has(messages, S.FOCUSED))):
            raise Refused("消息选区没有焦点。")
        return app.get_process_id(), frame.path, messages.path, item.path, checked(item.get_name())

    first = snapshot()
    if first != snapshot():
        raise Refused("窗口或选区已变化。")
    return first[-1]
