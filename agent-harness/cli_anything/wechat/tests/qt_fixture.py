"""Run only in a fresh dbus-run-session and Xvfb."""
import os
from pathlib import Path
import subprocess
import sys
import time

from cli_anything.wechat.utils.wechat_backend import selected
from cli_anything.wechat.core.request import Refused

TITLE = "演练群 (3)"
MESSAGE = "周六几点集合？"

if __name__ == "__main__":
    assert os.environ.get("WX_ISOLATED_FIXTURE") == "1"
    assert not os.environ.get("WAYLAND_DISPLAY")
    if len(sys.argv) > 1:
        from PyQt6.QtWidgets import QApplication, QListWidget, QMainWindow
        from PyQt6.QtCore import QTimer, QSocketNotifier
        app = QApplication(["fixture"])
        app.setApplicationName("wx-test")
        w = QListWidget()
        w.setWindowTitle(TITLE)
        w.setAccessibleName("消息")
        w.addItems(["未选中", MESSAGE])
        frame = QMainWindow()
        frame.setWindowTitle(TITLE)
        frame.setCentralWidget(w)
        frame.show()
        frame.activateWindow()
        w.setFocus()
        w.setCurrentRow(1)
        other = QMainWindow()
        other.setWindowTitle("其他群")
        def change():
            if sys.stdin.readline().strip() == "multi":
                w.setSelectionMode(w.SelectionMode.MultiSelection)
                w.selectAll()
            else:
                w.setCurrentRow(1)
                w.clearSelection()
                w.item(1).setSelected(True)
                other.show()
                other.activateWindow()
            QTimer.singleShot(250, lambda: print("changed", flush=True))
        notifier = QSocketNotifier(0, QSocketNotifier.Type.Read)
        notifier.activated.connect(change)
        QTimer.singleShot(800, lambda: print("ready", flush=True))
        sys.exit(app.exec())
    import dbus
    bus = dbus.SessionBus()
    launcher = subprocess.Popen(["/usr/libexec/at-spi-bus-launcher", "--launch-immediately"])
    for _ in range(40):
        if bus.name_has_owner("org.a11y.Bus"):
            break
        time.sleep(.05)
    assert bus.name_has_owner("org.a11y.Bus")
    registry = subprocess.Popen(["/usr/libexec/at-spi2-registryd"])
    time.sleep(.4)
    with subprocess.Popen([sys.executable, __file__, "child"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        try:
            assert child.stdout.readline() == b"ready\n"
            exe = Path(sys.executable)
            try:
                selected("错误群", exe)
            except Refused:
                pass
            else:
                raise AssertionError("wrong group")
            assert selected(TITLE, exe) == MESSAGE
            for case in (b"multi", b"focus"):
                child.stdin.write(case + b"\n")
                child.stdin.flush()
                assert child.stdout.readline() == b"changed\n"
                try:
                    selected(TITLE, exe)
                except Refused:
                    pass
                else:
                    raise AssertionError(case)
            print("Qt / AT-SPI selection, wrong title, multiple selections and lost focus OK")
        finally:
            child.terminate()
            registry.terminate()
            registry.wait()
            launcher.terminate()
            launcher.wait()
