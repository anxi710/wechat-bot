#!/bin/sh
set -eu
umask 077
export DBUS_SESSION_BUS_ADDRESS="$(cat /tmp/xdg/session.bus)"
python=/usr/bin/python3
case "$1" in
    probe) exec "$python" -IB /session/wechat-hermes-cli/wx-ask probe ;;
    bind) exec "$python" -IB /session/wechat-hermes-cli/wx-ask "$@" ;;
    ask) exec "$python" -IB /session/wechat-hermes-cli/wx-ask guest ;;
    diagnose) set -- --diagnose ;;
    test-reply)
        if [ -e /tmp/xdg/fixed-reply.attempted ] || [ -e /session/ask.anchor ]; then
            echo '本次临时会话已尝试发送，不会再次发送。' >&2
            exit 1
        fi
        set -- --test-reply --private-x11 ;;
    *) exit 2 ;;
esac
exec "$python" -IB /session/wechat-hermes-cli/wx-hermes --json watch --terminal "$@"
