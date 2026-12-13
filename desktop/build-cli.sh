#!/usr/bin/env bash
set -eu
umask 077
[[ $# == 0 ]] || { echo '用法：build-cli.sh' >&2; exit 1; }
exec /usr/bin/python3 -IB - "$0" <<'PY'
import gzip
from pathlib import Path
import sys
import tarfile
import tempfile

desktop = Path(sys.argv[1]).resolve().parent
package = "agent-harness/cli_anything/wechat"
files = ["wx-hermes", "wx-ask", "LICENSE"]
for folder, modules in (
    ("", "__init__ __main__ wechat_cli"),
    ("core/", "__init__ ask chat claude codex draft group_log harness identity intent jobs mcp memory protocol recovery request voice web"),
    ("utils/", "__init__ ask continuity dialog photo private_x11 recovery replies watch wechat_backend"),
):
    files.extend(f"{package}/{folder}{module}.py" for module in modules.split())

with tempfile.TemporaryDirectory(dir=desktop) as tmp:
    archive = Path(tmp) / "wechat-hermes-cli-watch.tar.gz"
    with (gzip.GzipFile(archive, "wb", compresslevel=9, mtime=0) as stream,
          tarfile.open(fileobj=stream, mode="w") as tar):
        for name in files:
            path = desktop.parent / name
            if not path.is_file() or path.resolve() != path:
                sys.exit(f"缺少普通文件或路径包含符号链接：{name}")
            info = tarfile.TarInfo("wechat-hermes-cli/" + name)
            info.mode = 0o755 if name in ("wx-hermes", "wx-ask") else 0o644
            info.size = path.stat().st_size
            with path.open("rb") as src:
                tar.addfile(info, src)
    archive.replace(desktop / archive.name)
PY
