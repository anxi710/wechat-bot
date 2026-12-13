"""Select a trusted client and enforce the same execution and output rules for each adapter."""
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import tempfile

from . import claude, codex
from .request import Refused, checked, now

TIMEOUT = 90
ADAPTERS = {"codex": codex, "claude": claude}
HARNESS = os.environ.get("WX_HARNESS", "codex")
if HARNESS not in ADAPTERS:
    raise SystemExit("WX_HARNESS 只支持 " + " 或 ".join(ADAPTERS) + "。")
backend = ADAPTERS[HARNESS]
PROVIDER = backend.PROVIDER
MODEL = backend.MODEL


def executable(adapter):
    for directory in (Path.home() / ".local/bin", Path("/usr/local/bin"), Path("/usr/bin")):
        path = directory / adapter.BINARY
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    raise Refused(f"找不到 {adapter.NAME}。可使用 --manual 手动交接。")


def check_host():
    return executable(backend), backend.credentials()


def answer(adapter, raw, *, web=False):
    """A citation must appear in tool results, not just in the generated text."""
    text, sources = adapter.parse(raw, web=web)
    text = checked(text)
    if web:
        fields = text.split(maxsplit=2)
        if len(fields) != 3 or fields[1] not in sources:
            return "NO_SOURCE"
    return text


@contextmanager
def run(req, instruction, payload, photos, *, web):
    binary, credentials = check_host()
    with tempfile.TemporaryDirectory(prefix="wx-draft-", dir="/dev/shm" if photos else "/tmp") as directory:
        root = Path(directory)
        env = {k: os.environ[k] for k in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY") if k in os.environ}
        env.update(HOME=directory, PATH="/usr/bin", LANG="C.UTF-8")
        try:
            args, data = backend.prepare(binary, root, env, instruction, payload, photos, web=web)
            env.update(credentials)
            req.fresh()
            proc = subprocess.Popen(args, cwd=root, env=env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except (OSError, ValueError, KeyError, TypeError, StopIteration, subprocess.SubprocessError):
            raise Refused(backend.FAILED) from None
        deadline = now() + TIMEOUT

        def poll():
            nonlocal data
            req.fresh()
            if now() >= deadline:
                raise Refused(f"{backend.NAME} 起草超时。没有复制或发送。")
            try:
                raw, _ = proc.communicate(data, timeout=0.03)
                if proc.returncode:
                    raise Refused(backend.FAILED)
                req.draft = answer(backend, raw, web=web)
            except subprocess.TimeoutExpired:
                data = None
            except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
                raise Refused(backend.FAILED) from None

        with proc:
            try:
                yield poll
            finally:
                if proc.poll() is None:
                    proc.kill()
