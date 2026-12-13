#!/usr/bin/env bash
set -euo pipefail
umask 077
base=$(dirname "$(readlink -f -- "${BASH_SOURCE[0]}")")
"$base/build-cli.sh"
runtime=${XDG_RUNTIME_DIR:?请在已登录的 Fedora 桌面内运行}/hermes-wechat
mkdir -p "$runtime"
[[ $(podman info --format '{{.Host.Security.Rootless}}') == true ]] || { echo '请使用普通用户的 Podman。' >&2; exit 1; }
if ! command -v vncviewer >/dev/null && [[ ! -x "$runtime/viewer/usr/bin/vncviewer" ]]; then
    packages=$(mktemp -d "$runtime/viewer.XXXXXXXX")
    (
        cd "$packages"
        dnf5 --repo=fedora --repo=updates download --resolve tigervnc
        rpmkeys --checksig ./*.rpm
        for file in ./*.rpm; do rpm2cpio "$file" | cpio --quiet -id --no-absolute-filenames; done
        test -x usr/bin/vncviewer
    )
    mkdir -p "$runtime/viewer"
    cp -R "$packages/usr" "$runtime/viewer/"
    rm -r -- "$packages"
fi
test -x /opt/wechat/wechat || { echo '请先安装官方 Linux 微信。' >&2; exit 1; }
podman build --http-proxy=false --layers --tag localhost/hermes-wechat-temporary:45 \
    -f "$base/Containerfile" /opt/wechat
printf '%s\n' '镜像和本机查看器已就绪。此步骤不会登录微信。'
