# Sourced by wx-desk only on hosts with the private service installed.
name=hermes-wechat-assistant
volume=hermes-wechat-account
label=io.hermes.wechat=private-v1
listener=hermes-wechat.service
desktop=hermes-wechat-desktop.service
viewerroot=$base
login_viewer=$runtime/login-viewer
WX_HARNESS=codex
if [[ $action != pause && $action != stop && ! ( $action == harness && $# == 2 ) ]]; then
    [[ -x "$config" ]] || fail '无法读取服务配置目录。'
    if [[ -e "$config/harness" || -L "$config/harness" ]]; then read_harness "$config/harness"; fi
fi
export WX_BOT_NAME=hermes
if [[ -f "$config/bot-name" ]]; then
    WX_BOT_NAME=$(<"$config/bot-name")
    if [[ $action != name && $action != pause && $action != stop ]]; then
        /usr/bin/python3 -IB "$base/identity.py"
    fi
fi
service() { systemctl --user "$@"; }
require_paused() {
    [[ -f "$config/paused" ]] || fail '请先运行 wx-desk pause。'
    case "$(service is-active "$listener")" in
        inactive|failed) ;;
        *) fail '无法确认监听已停止，请核对用户服务。' ;;
    esac
}
save_setting() {
    local tmp
    tmp=$(mktemp "$config/.$1.XXXXXXXX")
    printf '%s\n' "$2" > "$tmp"
    mv -T "$tmp" "$config/$1"
}
bound() { [[ -s "$config/ask.anchor" && -s "$config/ask.sidebar" ]]; }
same_binding() {
    local file
    check_stage "$runtime/stage"
    for file in ask.anchor ask.sidebar; do
        cmp -s "$config/$file" "$runtime/$file" && cmp -s "$config/$file" "$runtime/stage/$file" ||
            fail '原群标记已变化，请停止桌面并核对绑定。'
    done
}
container_id() {
    [[ -f "$runtime/id" ]] || return 1
    id=$(<"$runtime/id")
    [[ $id =~ ^[0-9a-f]{64}$ && -S $runtime/bridge/desktop.sock ]] || return 1
    local state
    state=$(podman inspect --type container --format '{{.Name}} {{.State.Running}} {{index .Config.Labels "io.hermes.wechat"}} {{range .Mounts}}{{if eq .Destination "/home/helper"}}{{.Name}}{{end}}{{end}}' "$id" 2>/dev/null) || return 1
    [[ $state == "$name true private-v1 $volume" ]]
}

prepare_volume() {
    if ! podman volume exists "$volume"; then
        podman volume create --label "$label" "$volume" >/dev/null
    fi
    [[ $(podman volume inspect --format '{{.Driver}} {{index .Labels "io.hermes.wechat"}}' "$volume") == 'local private-v1' ]] ||
        fail '同名数据卷不属于本服务，已停止。'
    if podman container exists "$name"; then fail '已有同名容器，不会覆盖。'; fi
    # Podman requires a new cidfile after an unclean host shutdown.
    if [[ -f $runtime/id ]]; then unlink "$runtime/id"; fi
    if [[ -S $runtime/bridge/desktop.sock ]]; then unlink "$runtime/bridge/desktop.sock"; fi
    if bound; then
        install -m600 "$config/ask.anchor" "$config/ask.sidebar" "$runtime/"
    fi
}

show_login() {
    local session info
    [[ ! -e $login_viewer && ! -f $config/paused ]] || return 0
    service is-active --quiet graphical-session.target || return 0
    session=$(loginctl show-user "$UID" -p Display --value) || return 0
    [[ -n $session ]] || return 0
    info=$(loginctl show-session "$session" -p Active -p Remote -p Type -p LockedHint) || return 0
    [[ $info == *Active=yes* && $info == *Remote=no* && $info == *LockedHint=no* &&
       ( $info == *Type=wayland* || $info == *Type=x11* ) ]] || return 0
    # A fresh user unit inherits KDE's display even when the listener started at boot.
    if systemd-run --user --quiet --collect --unit="hermes-wechat-login-$INVOCATION_ID.service" \
        --property=Type=notify --property=NotifyAccess=all --property=TimeoutStartSec=12s \
        --property=TimeoutStopSec=3s --property=PartOf=graphical-session.target \
        --property=StandardOutput=null --property=StandardError=null --property=LimitCORE=0 \
        --property='UnsetEnvironment=ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN' \
        --setenv=PATH=/usr/bin:/bin --setenv=WX_PERSIST=1 \
        --setenv="WX_LOGIN_SESSION=$session" --setenv="WX_LOGIN_VIEWER=$id" \
        "$base/wx-desk" open; then
        # Keep the episode marked even if the user dismisses the viewer or the listener restarts.
        printf '%s\n' "$INVOCATION_ID" > "$login_viewer"
    fi
}

hide_login() {
    local owner
    [[ -f $login_viewer ]] || return 0
    owner=$(<"$login_viewer")
    if [[ $owner =~ ^[0-9a-f]{32}$ ]]; then
        service stop "hermes-wechat-login-$owner.service" 2>/dev/null || :
    fi
    unlink "$login_viewer"
}

watch_group() {
    local code state login_candidate=''
    : > "$runtime/ask.status"
    while :; do
        systemd-notify WATCHDOG=1
        code=1
        if [[ -f $config/paused ]]; then
            state='已暂停，保留登录'
        elif ! bound; then
            state='尚未绑定群，请先用 wx-desk pause 暂停，再用 wx-desk bind。'
        elif service is-active --quiet hermes-wechat-ask.service; then
            state='等待临时监听退出'
        elif container_id; then
            same_binding
            code=0
            timeout -k 2s 12s podman exec "$id" /bin/sh /session/cli.sh probe >/dev/null 2>&1 || code=$?
            case "$code" in
                0)
                    [[ ! -f $config/paused ]] || continue
                    same_binding
                    hide_login
                    printf '%s\n' '正在核对原群历史' > "$runtime/state"
                    : > "$runtime/ask.error"
                    export WX_HARNESS
                    exec /usr/bin/python3 -IB "$runtime/stage/wechat-hermes-cli/wx-ask" host "$id" "$WX_HARNESS"
                    ;;
                10)
                    if [[ $login_candidate == "$id" ]]; then show_login; fi
                    state='等待手机确认登录。可从应用菜单打开「WeChat Bot 微信登录」，或运行 wx-desk open。'
                    ;;
                11) state='等待原群和空输入框，未发送' ;;
                12) state='上次发送未确认，暂停回复，不会重试' ;;
                13) state='等待微信同步原群记录' ;;
                14) state='等待微信连接网络或加载登录界面' ;;
                15) hide_login; state='微信已登录，等待原群和空输入框，未发送' ;;
                *) state='微信探测失败，等待服务重试' ;;
            esac
        else
            state='等待私有桌面启动'
        fi
        login_candidate=''
        if [[ $code == 10 ]]; then login_candidate=$id; fi
        printf '%s\n' "$state" > "$runtime/state"
        sleep 7
    done
}

case "$action" in
    name)
        if [[ $# == 1 ]]; then printf '%s\n' "$WX_BOT_NAME"; exit 0; fi
        [[ $# == 2 ]] || fail '用法 wx-desk name 小助手'
        require_paused
        WX_BOT_NAME="$2" /usr/bin/python3 -IB "$base/identity.py"
        save_setting bot-name "$2"
        printf '名称已保存为 %s。请自行设置微信的群昵称。监听仍暂停。\n' "$2"
        exit 0
        ;;
    harness)
        if [[ $# == 1 ]]; then printf '%s\n' "$WX_HARNESS"; exit 0; fi
        [[ $# == 2 ]] || fail '用法 wx-desk harness [codex|claude]'
        require_paused
        check_harness "$2"
        save_setting harness "$2"
        printf '模型后端已保存为 %s。监听仍暂停。\n' "$2"
        exit 0
        ;;
    bind)
        require_paused
        container_id || fail '请先启动私有桌面，登录备用号并打开目标群。'
        check_stage "$runtime/stage"
        export WX_HARNESS
        exec /usr/bin/python3 -IB "$base/bind.py" "$id"
        ;;
    desktop|listen)
        [[ ${WX_PERSIST:-0} == 1 && -n ${INVOCATION_ID:-} ]] || fail '请用 wx-desk start。'
        if [[ $action == listen ]]; then watch_group; fi
        action=start
        ;;
    status)
        active=1
        state=$(service is-active "$listener") || active=0
        printf '微信桌面 %s · 监听服务 %s · 自启动 %s\n' "$(service is-active "$desktop")" "$state" "$(service is-enabled "$listener")"
        printf 'Bot %s · 后端 %s · ' "$WX_BOT_NAME" "$WX_HARNESS"
        if ! bound; then echo '尚未绑定。登录并打开目标群后运行 wx-desk bind。'
        elif [[ -f $config/paused ]]; then
            echo '监听已暂停，wx-desk ask 恢复。'
        elif (( active )); then
            if ! container_id; then echo '等待私有桌面。'
            elif [[ -s $runtime/ask.status ]]; then cat "$runtime/ask.status"
            elif [[ -s $runtime/state ]]; then cat "$runtime/state"; fi
        elif [[ -s $runtime/ask.error ]]; then cat "$runtime/ask.error"; fi
        exit 0
        ;;
    open) container_id || fail '私有桌面尚未就绪，请先查看 wx-desk status。' ;;
    start|ask)
        if [[ $action == ask ]]; then
            bound || fail '请先运行 wx-desk bind 绑定群。'
            if container_id; then same_binding; fi
            warn_ask
            if [[ -f $config/paused ]]; then unlink "$config/paused"; fi
        elif [[ -f $config/paused ]] || ! bound; then
            service start "$desktop"
            echo '仅启动私有桌面，未监听。请用 wx-desk open 登录。'
            exit 0
        fi
        service start "$desktop" "$listener"
        echo '已启动。wx-desk status 可查看登录和监听状态。'
        exit 0
        ;;
    pause)
        touch "$config/paused"
        service stop "$listener"
        if [[ -f $config/catchup ]]; then unlink "$config/catchup"; fi
        if container_id; then podman exec "$id" /bin/sh -c 'printf 0 > /tmp/xdg/ask.until'; fi
        echo '已暂停监听，保留微信登录。'
        exit 0
        ;;
    stop)
        service stop "$listener" "$desktop"
        if [[ -f $config/catchup ]]; then unlink "$config/catchup"; fi
        echo '已停止本次运行，保留私有卷和自启动设置。'
        exit 0
        ;;
    diagnose)
        require_paused
        container_id || fail '私有桌面尚未就绪。'
        ;;
    -h|--help)
        echo 'wx-desk start | open | name [昵称] | harness [codex|claude] | bind | ask | pause | status | diagnose | stop'
        echo "仅限已绑定群。@$WX_BOT_NAME /ask <问题> 单问，@$WX_BOT_NAME /chat 连聊，/stop 结束，@$WX_BOT_NAME /status 查状态，@$WX_BOT_NAME /help 看用法。"
        exit 0
        ;;
    *) fail '常驻版不支持此操作。请运行 wx-desk --help。' ;;
esac
