"""execute_code on a backend without a local process handle (docker, ssh, the cloud sandboxes): the
script and `hermes_tools` are shipped into a fresh private directory there, run once with python3,
and its tool calls arrive as request files that a polling thread answers through the same backend.
The directory is removed afterwards; nothing persists between calls on these backends."""

import base64
import contextlib
import json
import secrets
import shlex
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from hermes.core import units
from hermes.core.units import Seconds
from hermes.tools.exec.backends import Backend, BackendError
from hermes.tools.exec.code import runner
from hermes.tools.exec.spawn import Finished

_POLL_S = 0.1


SETUP_TIMEOUT = units.seconds(30)


@dataclass(frozen=True, slots=True)
class Ran:
    output: str
    exit_code: int


def _checked(backend: Backend, script: str, what: str, stdin: bytes | None = None,
             timeout: Seconds = SETUP_TIMEOUT) -> Finished:
    done = backend.run(script, cwd="/", timeout=timeout, stop=lambda: False, stdin=stdin)
    if done.returncode != 0:
        raise BackendError(f"{what} failed: {done.output.decode('utf-8', 'replace')!r}")
    return done


def _ship(backend: Backend, path: str, text: str) -> None:
    """Owner-only, through stdin: the payload never sits in an argv another user can read."""
    target = shlex.quote(path)
    _checked(backend, f"umask 077 && base64 -d > {target}.tmp && mv -f {target}.tmp {target}",
             f"remote file ship for {path!r}", stdin=base64.b64encode(text.encode()))


def _serve(backend: Backend, rpc: str, token: str, answer: Callable[[str, object], str], stop: threading.Event) -> None:
    """Answer request files until *stop*: a malformed or unauthorized request is removed unanswered."""
    quoted = shlex.quote(rpc)
    while not stop.is_set():
        try:
            listing = backend.run(f"ls -1 {quoted}/req_* 2>/dev/null || true", cwd="/", timeout=units.seconds(10),
                                  stop=stop.is_set)
            names = sorted(n for n in listing.output.decode("utf-8", "replace").split() if not n.endswith(".tmp"))
            for name in names:
                body = backend.run(f"cat {shlex.quote(name)}; rm -f {shlex.quote(name)}", cwd="/",
                                   timeout=units.seconds(10),
                                   stop=lambda: False).output.decode("utf-8", "replace")
                try:
                    request = json.loads(body)
                except ValueError:
                    continue
                seq = request.get("seq") if isinstance(request, dict) else None
                if not isinstance(seq, int) or not secrets.compare_digest(str(request.get("token") or "").encode(),
                                                                          token.encode()):
                    continue
                result = answer(str(request.get("tool", "")), request.get("args", {}))
                _ship(backend, f"{rpc}/res_{seq:06d}", json.dumps(result))
        except Exception:  # a poll that fails is retried; the script times out on its own
            pass
        stop.wait(_POLL_S)


def has_python(backend: Backend) -> bool:
    done = backend.run("command -v python3 >/dev/null 2>&1 && echo OK", cwd="/", timeout=units.seconds(15),
                       stop=lambda: False)
    return b"OK" in done.output


def run(backend: Backend, code: str, tools: frozenset[str], answer: Callable[[str, object], str], *, timeout: Seconds,
        cwd: str, cancelled: Callable[[], bool]) -> Ran:
    """Run *code* once; raises `BackendError` when the sandbox cannot be set up."""
    base = f"{backend.scratch.rstrip('/') or '/tmp'}/hermes_exec_{uuid.uuid4().hex[:12]}"
    rpc, token, stop = f"{base}/rpc", secrets.token_urlsafe(32), threading.Event()
    server: threading.Thread | None = None
    try:
        _checked(backend, f"umask 077 && mkdir -p {shlex.quote(rpc)} && chmod 700 {shlex.quote(base)} "
                          f"{shlex.quote(rpc)}", "remote sandbox setup", timeout=units.seconds(10))
        _ship(backend, f"{base}/hermes_tools.py", runner.tools_module(tools, "files"))
        _ship(backend, f"{base}/script.py", code)
        _ship(backend, f"{base}/sandbox.env", "".join(
            f"{k}={shlex.quote(v)}\n" for k, v in (("HERMES_RPC_DIR", rpc), ("HERMES_RPC_TOKEN", token),
                                                   ("PYTHONDONTWRITEBYTECODE", "1"), ("PYTHONPATH", base))))
        server = threading.Thread(target=_serve, args=(backend, rpc, token, answer, stop), daemon=True,
                                  name="hermes-code-rpc")
        server.start()
        # A subshell: the env file and the cd must not reach the session shell's saved state.
        launch = (f"( cd {shlex.quote(cwd)} 2>/dev/null; set -a && . {shlex.quote(base)}/sandbox.env && set +a && "
                  f"exec python3 {shlex.quote(base)}/script.py )")
        done = backend.run(launch, cwd=cwd, timeout=timeout, stop=cancelled)
        return Ran(done.output.decode("utf-8", "replace"), done.returncode)
    finally:
        stop.set()
        if server is not None:
            server.join(timeout=5)
        with contextlib.suppress(Exception):  # a sandbox that is gone took the directory with it
            backend.run(f"rm -rf {shlex.quote(base)}", cwd="/", timeout=units.seconds(15), stop=lambda: False)
