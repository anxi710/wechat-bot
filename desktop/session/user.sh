#!/bin/sh
set -eu
umask 077
printf '%s' "$DBUS_SESSION_BUS_ADDRESS" > "$XDG_RUNTIME_DIR/session.bus"
openbox --sm-disable > /tmp/wm.log 2>&1 &
/usr/libexec/at-spi-bus-launcher --launch-immediately > /tmp/a11y.log 2>&1 &
for i in $(seq 1 80); do
    if xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | grep -q "window id"; then break; fi
    sleep 0.1
done
cd /opt/wechat
export QT_SCALE_FACTOR=1.5
echo 'Launching the official client'
if [ "${WX_PERSIST:-0}" = 1 ]; then
    # Restart the client without losing its private display, profile or pending-send guard.
    delay=4
    while :; do
        started=$(date +%s)
        /opt/wechat/wechat >/tmp/client.log 2>&1 || true
        echo 'WeChat exited. Restoring the private session.'
        if [ "$(($(date +%s) - started))" -ge 120 ]; then delay=4; fi
        sleep "$delay"
        if [ "$delay" -lt 60 ]; then delay=$((delay*2)); fi
        xrandr --output VNC-0 --mode 1600x1050 >/dev/null 2>&1 || exit 1
    done
fi
/opt/wechat/wechat > /tmp/client.log 2>&1 || true
# Keep the login volume and the pending-send marker if the client crashes.
touch /tmp/xdg/desktop.standby
exec sleep infinity
