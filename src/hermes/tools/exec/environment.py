"""The execution state one conversation owns: its backend (created on the first command, replaced
when the configured backend changes), the directory its last command ended in, its export
snapshot, and its background processes. All of it lives in `ConversationState.extra` and is torn
down by `ConversationState.close()` (processes first, then the backend)."""

import contextlib
import importlib
import os
import shlex
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.core import platform, units
from hermes.core.background import Process, ProcId
from hermes.core.redact import Mode, Redactor, RedactPolicy, Source
from hermes.core.scalars import parse_bool
from hermes.core.text import strip_ansi
from hermes.tools.exec import shell
from hermes.tools.exec.backends.contract import Backend, BackendError
from hermes.tools.exec.child_env import child_environ
from hermes.tools.exec.completion import PROCESSES_KEY
from hermes.tools.exec.output import redaction_source
from hermes.tools.exec.policy import BACKENDS, TerminalPolicy, unknown_backend
from hermes.tools.exec.processes import Processes, recover
from hermes.tools.registry.types import ConversationState, Provisioner, ToolContext

_ENV, _LOCK, _CLOSER = "exec.environment", "exec.lock", "exec.closer"
_PROCS = PROCESSES_KEY
_HOST_PATH_PREFIXES = ("/home/", "/Users/")   # a host home: never a directory inside a sandbox


@dataclass(frozen=True, slots=True)
class Setup:
    """What a backend module's `create(policy, setup)` may use."""

    home: Path                      # HERMES_HOME of the profile
    profile: str
    conversation: str
    host_cwd: str                   # the conversation's directory on this host
    environ: Mapping[str, str]      # the child environment (allowlist plus grants)
    secrets: Mapping[str, str]      # the profile's environment: the backend's own credentials
    packages: Provisioner
    which: Callable[[str], str | None]
    scratch: str                    # a private directory on this host


class Environment:
    """A backend plus the shell state the conversation keeps in it."""

    def __init__(self, backend: Backend, policy: TerminalPolicy, default_cwd: str) -> None:
        self.backend, self.policy, self.default_cwd = backend, policy, default_cwd
        self.key = (policy.backend, policy.image)
        self.snapshot = shell.snapshot_path(backend.scratch)
        self.cwd: str | None = None
        self.lock = threading.Lock()

    def prepare(self) -> None:
        """Make a remote backend's scratch directory (owner-only: snapshots may hold secrets)."""
        if not self.backend.caps.host_files:
            done = self.backend.run(f"mkdir -p -m 700 {shlex.quote(self.backend.scratch)}", cwd="/",
                                    timeout=units.seconds(30),
                                    stop=lambda: False)
            if done.returncode != 0:
                raise BackendError(f"could not make the scratch directory {self.backend.scratch}: "
                                   f"{done.output.decode('utf-8', 'replace').strip()[-300:]}")

    def close(self) -> None:
        """Remove what this conversation left in the environment, then tear the backend down."""
        try:
            if not self.backend.caps.host_files:
                with contextlib.suppress(BackendError, OSError):
                    self.backend.run(f"rm -rf {shlex.quote(self.backend.scratch)}", cwd="/", timeout=units.seconds(30),
                                     stop=lambda: False)
        finally:
            try:
                self.backend.close()
            finally:
                if self.backend.name == "local":
                    for path in (self.snapshot, self.snapshot + ".tmp"):
                        with contextlib.suppress(OSError):
                            os.unlink(path)


def _lock(state: ConversationState) -> threading.Lock:
    return state.extra.setdefault(_LOCK, threading.Lock())


def _register_close(state: ConversationState) -> None:
    """Called under the state's lock: one teardown per conversation, whatever was created first."""
    if _CLOSER not in state.extra:
        state.extra[_CLOSER] = True
        state.on_close(lambda: close(state))


def close(state: ConversationState) -> None:
    """Kill the conversation's background processes (except those asked to persist), then tear
    down its backend."""
    procs: Processes | None = state.extra.get(_PROCS)
    env: Environment | None = state.extra.pop(_ENV, None)
    try:
        if procs is not None:
            procs.close()
    finally:
        if env is not None:
            env.close()


def setup(ctx: ToolContext, policy: TerminalPolicy) -> Setup:
    search = platform.Search.for_child(ctx.environ, parent=ctx.environ)
    home = Path(os.fspath(ctx.home))
    scratch = policy.temp_dir if policy.temp_dir.startswith("/") and os.path.isdir(policy.temp_dir) else \
        ctx.environ.get("TMPDIR") or str(ctx.home.mkdir("cache", "terminal"))
    return Setup(home=home, profile=ctx.home.profile.name, conversation=ctx.session_id,
                 host_cwd=str(ctx.cwd), environ=child_environ(ctx.environ, policy.env_passthrough),
                 secrets=ctx.environ, packages=ctx.packages, which=lambda name: platform.which(name, search),
                 scratch=scratch)


def default_cwd(policy: TerminalPolicy, backend: Backend, host_cwd: str) -> str:
    """Where commands start: the conversation's directory on the host, else the configured
    directory when it makes sense inside the backend, else the backend's own default."""
    if backend.caps.host_files:
        return host_cwd if policy.backend == "local" or not policy.cwd else policy.cwd
    if policy.backend == "docker" and policy.docker_mount_cwd_to_workspace:
        return "/workspace"
    wanted = policy.cwd
    if wanted and wanted.startswith("/") and not wanted.startswith(_HOST_PATH_PREFIXES):
        return wanted
    fallback = BACKENDS[policy.backend].default_cwd
    return backend.home if fallback == "~" or wanted == "~" else fallback


def environment(ctx: ToolContext, policy: TerminalPolicy) -> Environment:
    """The conversation's environment for *policy*, created on first use. Raises `BackendError`
    (or its subclasses) when the backend cannot be created, `ImportError` when a package is missing."""
    with _lock(ctx.state):
        env: Environment | None = ctx.state.extra.get(_ENV)
        if env is not None and env.key == (policy.backend, policy.image):
            return env
        if env is not None:
            env.close()
        spec = BACKENDS.get(policy.backend)
        if spec is None:
            raise BackendError(unknown_backend(policy.backend))
        built = setup(ctx, policy)
        backend: Backend = importlib.import_module(spec.module).create(policy, built)
        env = Environment(backend, policy, default_cwd(policy, backend, built.host_cwd))
        try:
            env.prepare()
        except BaseException:
            backend.close()
            raise
        ctx.state.extra[_ENV] = env
        _register_close(ctx.state)
        return env


def redactors(ctx: ToolContext) -> tuple[Callable[[str, str], str], Callable[[str], str]]:
    """(what a command printed, a command line) redaction under `security.redact_secrets`."""
    redactor = Redactor(RedactPolicy(enabled=parse_bool(ctx.config.get("security.redact_secrets"), True)))
    return (lambda text, command: str(redactor.redact(strip_ansi(text), Mode(source=redaction_source(command)))),
            lambda text: str(redactor.redact(text, Mode(source=Source.TEXT))))


def processes(ctx: ToolContext, grace: float = 2.0) -> Processes:
    with _lock(ctx.state):
        procs: Processes | None = ctx.state.extra.get(_PROCS)
        if procs is None:
            output, command = redactors(ctx)
            recover(Path(os.fspath(ctx.home)))  # what a crashed owner left reaches its one end first
            state = ctx.state

            def tell(value: Process) -> None:  # whoever watches now: a host may start watching later
                if (observe := state.observe_process) is not None:
                    observe(value)

            def printed(process: ProcId) -> None:
                if (observe := state.observe_output) is not None:
                    observe(process)
            procs = Processes(home=Path(os.fspath(ctx.home)), owner=ctx.session_id, redact_as=output,
                              redact_command=command, grace=grace, observe=tell, printed=printed)
            ctx.state.extra[_PROCS] = procs
            _register_close(ctx.state)
        return procs


def existing_processes(state: ConversationState) -> Processes | None:
    return state.extra.get(_PROCS)

