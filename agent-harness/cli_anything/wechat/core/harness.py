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


class ModelFailure(Refused):
    def __init__(self, message, reason, exit_code=None):
        super().__init__(message)
        self.reason = reason
        self.exit_code = exit_code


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
    try:
        binary, credentials = check_host()
    except Refused as exc:
        raise ModelFailure(str(exc), "model_failed") from None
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
        except subprocess.TimeoutExpired:
            raise ModelFailure(backend.FAILED, "model_timeout") from None
        except (OSError, ValueError, KeyError, TypeError, StopIteration, subprocess.SubprocessError):
            raise ModelFailure(backend.FAILED, "model_failed") from None
        except Refused as exc:
            reason = "model_timeout" if now() >= req.deadline else "model_failed"
            raise ModelFailure(str(exc), reason) from None
        deadline = now() + TIMEOUT

        def poll():
            nonlocal data
            req.fresh()
            if now() >= deadline:
                raise ModelFailure(f"{backend.NAME} 起草超时。没有复制或发送。", "model_timeout")
            try:
                raw, _ = proc.communicate(data, timeout=0.03)
            except subprocess.TimeoutExpired:
                data = None
                return
            except OSError:
                raise ModelFailure(backend.FAILED, "model_failed") from None
            if proc.returncode:
                raise ModelFailure(backend.FAILED, "model_failed", proc.returncode)
            try:
                req.draft = answer(backend, raw, web=web)
            except Refused as exc:
                raise ModelFailure(str(exc), "invalid_result") from None
            except (ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
                raise ModelFailure(backend.FAILED, "invalid_result") from None

        with proc:
            try:
                yield poll
            finally:
                if proc.poll() is None:
                    proc.kill()
