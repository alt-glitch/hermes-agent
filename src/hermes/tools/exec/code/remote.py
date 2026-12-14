"""Private file transfer, tool dispatch and the one-shot fallback for remote Python sessions."""

import base64
import contextlib
import json
import secrets
import shlex
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from hermes.core.json import NotJson, parse_object
from hermes.core.units import Seconds, seconds
from hermes.tools.exec.backends import Backend, BackendError
from hermes.tools.exec.code import runner
from hermes.tools.exec.spawn import Finished

_POLL_S = 0.1
_TRANSFER = seconds(30)


@dataclass(frozen=True, slots=True)
class Ran:
    output: str
    exit_code: int


def _checked(backend: Backend, script: str, what: str, stdin: bytes | None = None,
             timeout: Seconds = _TRANSFER) -> Finished:
    done = backend.run(script, cwd="/", timeout=timeout, stop=lambda: False, stdin=stdin)
    if done.returncode != 0:
        raise BackendError(f"{what} failed: {done.output.decode('utf-8', 'replace')!r}")
    return done


def ship(backend: Backend, path: str, text: str) -> None:
    """Owner-only, through stdin: the payload never sits in an argv another user can read."""
    target = shlex.quote(path)
    _checked(backend, f"umask 077 && base64 -d > {target}.tmp && mv -f {target}.tmp {target}",
             f"remote file ship for {path!r}", stdin=base64.b64encode(text.encode()))


def private_directory(backend: Backend) -> str:
    """Require exclusive creation before sending code or tokens to a shared remote host."""
    scratch = backend.scratch.rstrip("/") or "/tmp"
    base = f"{scratch}/hermes_exec_{uuid.uuid4().hex}"
    _checked(backend, f"umask 077 && mkdir -p {shlex.quote(scratch)} && mkdir {shlex.quote(base)}",
             "remote sandbox setup", timeout=seconds(10))
    return base


def cleanup(backend: Backend, base: str) -> None:
    with contextlib.suppress(BackendError, OSError):  # the backend may already have gone away
        backend.run(f"rm -rf {shlex.quote(base)}", cwd="/", timeout=15, stop=lambda: False)


def answer_request(backend: Backend, rpc: str, token: str, body: bytes,
                   answer: Callable[[str, object], str]) -> None:
    try:
        request = parse_object(body)
    except NotJson:
        return
    seq, supplied = request.get("seq"), request.get("token")
    if type(seq) is not int or not isinstance(supplied, str) or not secrets.compare_digest(
            supplied.encode("utf-8", "replace"), token.encode()):
        return
    result = answer(str(request.get("tool", "")), request.get("args", {}))
    ship(backend, f"{rpc}/res_{seq:06d}", json.dumps(result))


def next_request(rpc: str) -> str:
    """Only read completed files under our RPC directory. Keep filenames on the remote side."""
    return (f'for request in {shlex.quote(rpc)}/req_*; do case "$request" in *.tmp) continue;; esac; '
            'if test -f "$request"; then cat "$request"; rm -f "$request"; break; fi; done')


def _serve(backend: Backend, rpc: str, token: str, answer: Callable[[str, object], str], stop: threading.Event) -> None:
    """Answer request files until *stop*: a malformed or unauthorized request is removed unanswered."""
    while not stop.is_set():
        try:
            event = backend.run(next_request(rpc), cwd="/", timeout=10, stop=stop.is_set)
            if event.output and not stop.is_set():
                answer_request(backend, rpc, token, event.output, answer)
        except (BackendError, OSError):  # a poll that fails is retried; the script times out on its own
            pass
        stop.wait(_POLL_S)


def has_python(backend: Backend) -> bool:
    done = backend.run("command -v python3 >/dev/null 2>&1 && echo OK", cwd="/", timeout=15, stop=lambda: False)
    return b"OK" in done.output


def run(backend: Backend, code: str, tools: frozenset[str], answer: Callable[[str, object], str], *, timeout: Seconds,
        cwd: str, cancelled: Callable[[], bool], functions: str | None = None) -> Ran:
    """Run *code* once; raises `BackendError` when the sandbox cannot be set up."""
    base = private_directory(backend)
    rpc, token, stop = base, secrets.token_urlsafe(32), threading.Event()
    server: threading.Thread | None = None
    try:
        library = runner.tools_module(tools, "files") if functions is None else \
            runner.program_module(functions, "files")
        ship(backend, f"{base}/hermes_tools.py", library)
        ship(backend, f"{base}/script.py", code)
        ship(backend, f"{base}/sandbox.env", "".join(
            f"{k}={shlex.quote(v)}\n" for k, v in (("HERMES_RPC_DIR", rpc), ("HERMES_RPC_TOKEN", token),
                                                   ("PYTHONDONTWRITEBYTECODE", "1"), ("PYTHONPATH", base))))
        server = threading.Thread(target=_serve, args=(backend, rpc, token, answer, stop), daemon=True,
                                  name="hermes-code-rpc")
        server.start()
        # A subshell: the env file and the cd must not reach the session shell's saved state.
        launch = (f"( cd {shlex.quote(cwd)} 2>/dev/null && set -a && . {shlex.quote(base)}/sandbox.env && set +a && "
                  f"exec python3 {shlex.quote(base)}/script.py )")
        done = backend.run(launch, cwd=cwd, timeout=timeout, stop=cancelled)
        return Ran(done.output.decode("utf-8", "replace"), done.returncode)
    finally:
        stop.set()
        if server is not None:
            server.join(timeout=5)
        cleanup(backend, base)
