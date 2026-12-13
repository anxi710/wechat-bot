#!/bin/sh
set -eu
umask 077
if [ "${WX_PERSIST:-0}" = 1 ]; then chmod 700 "$HOME"; fi
mkdir -p "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" /tmp/.X11-unix
chmod 700 "$XDG_RUNTIME_DIR"
export XAUTHORITY="$XDG_RUNTIME_DIR/Xauthority"
touch "$XAUTHORITY"
python3 -c 'import os, secrets; print("add",os.environ["DISPLAY"],".",secrets.token_hex(16))' | xauth -q
Xvnc "$DISPLAY" -geometry 1600x1050 -depth 24 -dpi 96 -desktop "WeChat Bot" \
    -rfbunixpath /bridge/desktop.sock -rfbunixmode 0600 -rfbport -1 -localhost \
    -SecurityTypes None -AcceptCutText=0 -SendCutText=0 -SendPrimary=0 -SetPrimary=0 \
    -nolisten tcp -noreset -auth "$XAUTHORITY" > /tmp/display.log 2>&1 &
desktop=$!
for i in $(seq 1 100); do
    if xprop -root >/dev/null 2>&1 && test -S /bridge/desktop.sock; then break; fi
    if ! kill -0 "$desktop" 2>/dev/null; then cat /tmp/display.log >&2; exit 1; fi
    sleep 0.1
done
xprop -root >/dev/null
test -S /bridge/desktop.sock
echo 'Private desktop ready'
exec dbus-run-session -- /bin/sh /session/user.sh
