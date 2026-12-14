"""A verification pass: bootstrap, build and test commands in order, then the app started in the background,
its readiness polled over HTTP, and the app stopped (`main`'s `agent/verify/runner.py`).

The commands are the project's own recipe and run through the shell on purpose: a developer tool running the
project's build in its own checkout, the trust the terminal tool has. Every command runs as a process tree
of its own (`hermes.tools.exec.spawn`), so a timeout or the end of the pass stops all of it.
"""

import contextlib
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.core.units import Seconds, seconds
from hermes.services.verify.recipes import PHASES, Recipe
from hermes.tools.exec import spawn

PHASE_TIMEOUT = seconds(600)
READY_TIMEOUT = seconds(60)
_TAIL = 2000
_POLL_EVERY = 1.0
_SHELL = "/bin/sh"


@dataclass(frozen=True, slots=True)
class PhaseResult:
    phase: str
    command: str
    exit_code: int | None
    """None when the command ran out of time."""
    duration: float
    output_tail: str
    """The last 2000 characters of its output (stdout and stderr together)."""
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out

    def json(self) -> dict[str, object]:
        return {"phase": self.phase, "command": self.command, "exitCode": self.exit_code,
                "duration": round(self.duration, 3), "ok": self.ok, "timedOut": self.timed_out,
                "outputTail": self.output_tail}


@dataclass(frozen=True, slots=True)
class Readiness:
    url: str
    ready: bool
    """The server answered, whatever its status."""
    status_code: int | None
    duration: float
    error: str | None = None
    output_tail: str = ""

    def json(self) -> dict[str, object]:
        return {"url": self.url, "ready": self.ready, "statusCode": self.status_code,
                "duration": round(self.duration, 3), "error": self.error, "outputTail": self.output_tail}


@dataclass(frozen=True, slots=True)
class VerifyResult:
    recipe_name: str
    phases: tuple[PhaseResult, ...] = ()
    readiness: Readiness | None = None

    @property
    def ok(self) -> bool:
        return all(p.ok for p in self.phases) and (self.readiness is None or self.readiness.ready)

    def json(self) -> dict[str, object]:
        return {"recipe": self.recipe_name, "ok": self.ok, "phases": [p.json() for p in self.phases],
                "readiness": self.readiness.json() if self.readiness else None}


def _tail(text: str) -> str:
    return text[-_TAIL:]


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _phase(phase: str, command: str, root: Path, environ: Mapping[str, str], timeout: Seconds) -> PhaseResult:
    started = time.monotonic()
    done = spawn.run([_SHELL, "-c", command], cwd=str(root), env=environ, timeout=timeout)
    duration = time.monotonic() - started
    code = None if done.timed_out else done.returncode
    return PhaseResult(phase, command, code, duration, _tail(_text(done.output)), done.timed_out)


def _answers(url: str) -> tuple[bool, int | None, str | None]:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return True, response.status, None
    except urllib.error.HTTPError as error:   # it answered: up, even with a 4xx/5xx
        return True, error.code, None
    except (urllib.error.URLError, OSError, TimeoutError) as error:
        return False, None, str(error)


def _drain(child: spawn.Child, out: bytearray) -> None:
    """Read what the app has printed so far into *out* (its pipe must not fill while it is polled)."""
    while chunk := spawn.read_some(child.fd):
        out += chunk


def _start(recipe: Recipe, root: Path, environ: Mapping[str, str], ready_timeout: Seconds,
           port: int | None) -> Readiness:
    assert recipe.start is not None
    url = f"http://127.0.0.1:{port or recipe.port or 8000}{recipe.readiness_path}"
    started = time.monotonic()
    child = spawn.spawn([_SHELL, "-c", recipe.start], cwd=str(root), env=environ)
    out = bytearray()
    ready, status, error = False, None, None
    try:
        deadline = time.monotonic() + ready_timeout
        while time.monotonic() < deadline:
            _drain(child, out)
            ready, status, error = _answers(url)
            if ready:
                break
            time.sleep(_POLL_EVERY)
    finally:
        child.kill()
        with contextlib.suppress(OSError):
            _drain(child, out)    # the tree is gone: what is left in the pipe, then its end
        child.close()
    return Readiness(url, ready, status, time.monotonic() - started, error, _tail(_text(bytes(out))))


def _compose_running(root: Path) -> str | None:
    """Why `docker compose build`/`up` must not run in *root* (None: go ahead). A read-only `docker compose
    ps`: only a missing docker goes ahead (the build would fail the same way); a hung or failing probe
    refuses, since live containers cannot be ruled out (main #103567: a rebuild replaced live containers
    and lost their state)."""
    try:
        done = subprocess.run(["docker", "compose", "ps", "--status", "running", "--format", "{{.Name}}"],
                              cwd=root, capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
                              check=False)
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired:
        return "docker compose ps timed out after 15s; live containers cannot be ruled out"
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip().splitlines()
        return f"docker compose ps failed (exit {done.returncode}): {detail[-1] if detail else 'no output'}"
    names = [line for line in done.stdout.splitlines() if line.strip()]
    return f"this compose project already has running container(s): {', '.join(names)}" if names else None


def run(root: Path, recipe: Recipe, environ: Mapping[str, str], *, phases: tuple[str, ...] = (),
        phase_timeout: Seconds = PHASE_TIMEOUT, ready_timeout: Seconds = READY_TIMEOUT, skip_start: bool = False,
        port: int | None = None) -> VerifyResult:
    """The chosen phases (all four when none), stopping at the first failure; then, unless skipped or a phase
    failed, the app started and polled until it answers or *ready_timeout* passes."""
    selected = phases or (*PHASES, "start")
    if recipe.kind == "compose" and ("build" in selected or ("start" in selected and not skip_start)):
        reason = _compose_running(root)
        if reason:
            return VerifyResult(recipe.name, (PhaseResult(
                "build", recipe.build[0] if recipe.build else "docker compose build", 1, 0.0,
                f"Refusing to run: {reason}. `docker compose build` + `up` would replace live containers on an "
                "image-hash change, destroying any container-local state they carry. If you intend to rebuild "
                "this live deployment, run `docker compose build`/`up` yourself."),))
    done: list[PhaseResult] = []
    for phase in PHASES:
        if phase not in selected:
            continue
        for command in recipe.commands(phase):
            done.append(_phase(phase, command, root, environ, phase_timeout))
            if not done[-1].ok:
                return VerifyResult(recipe.name, tuple(done))
    readiness = None
    if not skip_start and "start" in selected and recipe.start:
        readiness = _start(recipe, root, environ, ready_timeout, port)
    return VerifyResult(recipe.name, tuple(done), readiness)
