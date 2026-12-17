#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$(readlink -f -- "${BASH_SOURCE[0]}")")"
app=$HOME/.local/lib/hermes-wechat
units=$HOME/.config/systemd/user
config=$HOME/.config/hermes-wechat
old=${XDG_RUNTIME_DIR:?}/hermes-wechat
fail() { echo "$1" >&2; exit 1; }

if (( $# )); then
    [[ $# == 1 ]] || fail '用法：install-service.sh [--viewer-only|--cli-only]'
    without_viewer() { sed '/^    open)$/,/^        ;;$/c\    open) ;;' "$1"; }
    case "$1" in
        --viewer-only)
            target=$app/wx-desk
            [[ -d $app && ! -L $app && -O $app && -f $target && ! -L $target && -O $target && -x $target &&
               -L $HOME/.local/bin/wx-desk && $HOME/.local/bin/wx-desk -ef $target ]] ||
                fail '未找到当前用户的常驻版 wx-desk。'
            cmp -s service.sh "$app/service.sh" &&
                cmp -s hermes-wechat.service "$units/hermes-wechat.service" &&
                cmp -s hermes-wechat-desktop.service "$units/hermes-wechat-desktop.service" ||
                fail '服务文件版本不一致，不能单独更新查看器。'
            # A running desktop can use a new open branch, but no other launcher changes.
            other_actions=$(without_viewer wx-desk)
            [[ -n $other_actions && $(without_viewer "$target") == "$other_actions" ]] ||
                fail 'wx-desk 的其他操作也有变化，不能单独更新查看器。'
            bash -n wx-desk
            if ! cmp -s wx-desk "$target"; then
                tmp=$(mktemp "$app/.wx-desk.XXXXXXXX")
                trap 'unlink "$tmp"' EXIT
                install -m700 wx-desk "$tmp"
                mv -T "$tmp" "$target"
                trap - EXIT
            fi
            echo '查看器脚本已更新。下次打开窗口时生效，现有服务和窗口保持运行。'
            ;;
        --cli-only)
            runtime=${XDG_RUNTIME_DIR:?}/hermes-wechat-service
            stage=$runtime/stage
            [[ -d $app && ! -L $app && -O $app && -f $app/wx-desk && ! -L $app/wx-desk && -O $app/wx-desk &&
               -x $app/wx-desk && -L $HOME/.local/bin/wx-desk && $HOME/.local/bin/wx-desk -ef $app/wx-desk ]] ||
                fail '未找到当前用户的常驻版 wx-desk。'
            cmp -s service.sh "$app/service.sh" &&
                cmp -s bind.py "$app/bind.py" &&
                cmp -s hermes-wechat.service "$units/hermes-wechat.service" &&
                cmp -s hermes-wechat-desktop.service "$units/hermes-wechat-desktop.service" ||
                fail '服务文件版本不一致，不能仅更新 CLI。'
            for script in session/*.sh; do
                cmp -s "$script" "$app/$script" || fail '会话脚本版本不一致，不能仅更新 CLI。'
                [[ ! -e $stage/${script#session/} ]] || cmp -s "$script" "$stage/${script#session/}" ||
                    fail '运行时会话脚本版本不一致，不能仅更新 CLI。'
            done
            # Keep an independently updated login viewer branch in wx-desk intact, while guarding other actions.
            other_actions=$(without_viewer wx-desk)
            [[ -n $other_actions && $(without_viewer "$app/wx-desk") == "$other_actions" ]] ||
                fail 'wx-desk 的其他操作也有变化，不能仅更新 CLI。'
            for unit in hermes-wechat-ask.service hermes-wechat.service; do
                case "$(systemctl --user is-active "$unit")" in
                    inactive|failed) ;;
                    *) fail "无法确认 $unit 已停止。请先停止监听服务，桌面可保持运行。" ;;
                esac
            done
            if podman container exists hermes-wechat-temporary; then fail '请先核对并关闭临时桌面。'; fi
            ./build-cli.sh
            if [[ -d $stage ]]; then
                [[ ! -L $stage && -O $stage ]] || fail '运行时舞台目录不可用。'
                [[ ! -e $stage/wechat-hermes-cli ||
                   ( -d $stage/wechat-hermes-cli && ! -L $stage/wechat-hermes-cli && -O $stage/wechat-hermes-cli ) ]] ||
                    fail '运行时 CLI 目录状态异常。'
                stage_tmp=$(mktemp -d "$stage/.cli.XXXXXXXX")
                old_stage=""
                cleanup_stage() {
                    if [[ -n ${old_stage:-} && ! -e $stage/wechat-hermes-cli && -d $old_stage ]]; then
                        mv -T "$old_stage" "$stage/wechat-hermes-cli" || :
                    fi
                    rm -rf -- "$stage_tmp" "${old_stage:-}"
                }
                trap cleanup_stage EXIT
                tar -xzf wechat-hermes-cli-watch.tar.gz --no-same-owner -C "$stage_tmp"
                [[ -x $stage_tmp/wechat-hermes-cli/wx-ask && -x $stage_tmp/wechat-hermes-cli/wx-hermes ]] ||
                    fail 'CLI 包缺少可执行入口。'
                if [[ -e $stage/wechat-hermes-cli ]]; then
                    old_stage=$(mktemp -d "$stage/.cli-old.XXXXXXXX")
                    mv -T "$stage/wechat-hermes-cli" "$old_stage"
                fi
                mv -T "$stage_tmp/wechat-hermes-cli" "$stage/wechat-hermes-cli"
                rm -rf -- "$stage_tmp" "${old_stage:-}"
                old_stage=""
                trap - EXIT
            fi
            tmp_tar=$(mktemp "$app/.wechat-hermes-cli-watch.XXXXXXXX")
            tmp_id=$(mktemp "$app/.identity.XXXXXXXX")
            trap 'rm -f -- "$tmp_tar" "$tmp_id"' EXIT
            install -m600 wechat-hermes-cli-watch.tar.gz "$tmp_tar"
            install -m600 ../agent-harness/cli_anything/wechat/core/identity.py "$tmp_id"
            mv -T "$tmp_tar" "$app/wechat-hermes-cli-watch.tar.gz"
            mv -T "$tmp_id" "$app/identity.py"
            trap - EXIT
            echo 'CLI 运行包已更新。服务配置、登录桌面与 wx-desk 未改动；可启动或重启 hermes-wechat.service。'
            ;;
        *)
            fail '用法：install-service.sh [--viewer-only|--cli-only]'
            ;;
    esac
    exit 0
fi

[[ $(podman info --format '{{.Host.Security.Rootless}}') == true ]] || fail '需要普通用户的 Podman。'
podman image exists localhost/hermes-wechat-temporary:45 || fail '请先运行 ./prepare.sh。'
for unit in hermes-wechat-ask.service hermes-wechat.service hermes-wechat-desktop.service; do
    case "$(systemctl --user is-active "$unit")" in
        inactive|failed) ;;
        *) fail "无法确认 $unit 已停止。请核对用户服务、暂停监听并停止桌面。" ;;
    esac
done
if podman container exists hermes-wechat-temporary; then fail '请先核对并关闭临时桌面。'; fi
if [[ -e $HOME/.local/bin/wx-desk ]] && ! [[ $HOME/.local/bin/wx-desk -ef ./wx-desk || $HOME/.local/bin/wx-desk -ef $app/wx-desk ]]; then
    fail '已有其他 wx-desk，未替换。'
fi
./build-cli.sh
install -d -m700 "$config" "$app" "$app/session"
mkdir -p "$units" "$HOME/.local/bin"
if [[ ! -f $units/hermes-wechat.service || ! -s $config/ask.anchor || ! -s $config/ask.sidebar ]]; then
    touch "$config/paused"
fi
if ! command -v vncviewer >/dev/null && [[ ! -x $app/viewer/usr/bin/vncviewer ]]; then
    [[ -x $old/viewer/usr/bin/vncviewer ]] || fail '请先运行 ./prepare.sh。'
    mkdir -p "$app/viewer"
    cp -R "$old/viewer/usr" "$app/viewer/"
fi
install -m700 wx-desk "$app/"
install -m600 service.sh bind.py ../agent-harness/cli_anything/wechat/core/identity.py wechat-hermes-cli-watch.tar.gz "$app/"
install -m600 session/*.sh "$app/session/"
if command -v desktop-file-install >/dev/null; then
    mkdir -p "$HOME/.local/share/applications"
    desktop-file-install --dir="$HOME/.local/share/applications" --set-key=Exec \
        --set-value="\"$app/wx-desk\" open" hermes-wechat.desktop
fi
install -m600 hermes-wechat{,-desktop}.service "$units/"
systemd-analyze --user verify "$units"/hermes-wechat{,-desktop}.service
systemctl --user daemon-reload
ln -sfn "$app/wx-desk" "$HOME/.local/bin/wx-desk"
echo 'WeChat Bot 已安装。本次安装未启动服务。首次使用请运行 ~/.local/bin/wx-desk start，再用 wx-desk open 登录并绑定群。'
