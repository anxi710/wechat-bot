// Xvfb fixture only. Qt's Python bindings do not expose the accessibility factory.
#include <QAccessibleWidget>
#include <QPushButton>
#include <X11/Xatom.h>
#include <X11/Xlib.h>

class FocusButton final : public QAccessibleWidget {
public:
    explicit FocusButton(QPushButton *widget) : QAccessibleWidget(widget, QAccessible::Button, "Send") {}
    QStringList actionNames() const override { return {"SetFocus"}; }
};

extern "C" void install_button() {
    QAccessible::installFactory([](const QString &, QObject *object) -> QAccessibleInterface * {
        auto button = qobject_cast<QPushButton *>(object);
        return button ? new FocusButton(button) : nullptr;
    });
}

// Give the Xvfb client a decoration parent and the EWMH property used by Openbox.
extern "C" void decorate(Window client) {
    auto d = XOpenDisplay(nullptr);
    auto root = DefaultRootWindow(d);
    auto active = XInternAtom(d, "_NET_ACTIVE_WINDOW", False);
    auto supported = XInternAtom(d, "_NET_SUPPORTED", False);
    auto parent = XCreateSimpleWindow(d, root, 120, 60, 940, 890, 0, 0, 0);
    XMapWindow(d, parent);
    XReparentWindow(d, client, parent, 0, 0);
    XMapWindow(d, client);
    XChangeProperty(d, root, supported, XA_ATOM, 32, PropModeReplace, (unsigned char *)&active, 1);
    XChangeProperty(d, root, active, XA_WINDOW, 32, PropModeReplace, (unsigned char *)&client, 1);
    XSetInputFocus(d, client, RevertToParent, CurrentTime);
    XSync(d, False);
}

static Display *overlay_display;
extern "C" void overlay(int steal_focus) {
    if (overlay_display)
        XCloseDisplay(overlay_display);
    overlay_display = nullptr;
    if (steal_focus < 0)
        return;
    auto d = overlay_display = XOpenDisplay(nullptr);
    auto cover = XCreateSimpleWindow(d, DefaultRootWindow(d), 0, 0, 1280, 1024, 0, 0, 0);
    XMapRaised(d, cover);
    if (steal_focus)
        XSetInputFocus(d, cover, RevertToParent, CurrentTime);
    XSync(d, False);
}
