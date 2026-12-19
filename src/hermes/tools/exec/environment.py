"""The execution state one conversation owns: its backend (created on the first command, replaced
when the configured backend changes), its export snapshot, and its background processes. All of it
lives in `ConversationState.extra` and is torn down by `ConversationState.close()` (processes
first, then the backend). The directory the last command ended in is `ConversationState.workdir`."""

import contextlib
import importlib
import logging
import os
import posixpath
import re
import shlex
import threading
import time
from collections.abc import Callable, Generator, Iterable, Mapping, Set
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from hermes_plugin.terminal import BackendError, TerminalSetup

from hermes.core import layout, platform, units
from hermes.core.background import OutputChunk, Process
from hermes.core.paths import user_home
from hermes.core.redact import Redactor, RedactPolicy
from hermes.core.scalars import parse_bool
from hermes.tools.device.backend import DeviceBackend
from hermes.tools.device.route import DeviceCall
from hermes.tools.exec import shell, staging
from hermes.tools.exec.backends import local
from hermes.tools.exec.backends.contract import Backend, FileJobs
from hermes.tools.exec.child_env import child_environ
from hermes.tools.exec.completion import PROCESSES_KEY
from hermes.tools.exec.policy import BACKENDS, TerminalPolicy, policy, unknown_backend
from hermes.tools.exec.processes import Processes, claim, orphaned, recover
from hermes.tools.files.paths import write_denied
from hermes.tools.registry.types import ConversationState, PluginTerminal, Provisioner, ToolContext, Workdir

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from hermes_plugin.terminal import Wrap

_ENV, _LOCK, _CLOSER = "exec.environment", "exec.lock", "exec.closer"
_DEVICES = "exec.devices"   # device id -> the user's computer's environment (`device="user"` calls)
_PROCS = PROCESSES_KEY
# Values masked in background and handed-off output from the moment they are known (a sudo password typed in this
# conversation), guarded by their own lock: it is taken last, under the state's lock or an environment's.
_MASKS, _MASKS_LOCK = "exec.masks", "exec.masks.lock"
_HOST_PATH_PREFIXES = ("/home/", "/Users/")   # a host home: never a directory inside a sandbox


@dataclass(frozen=True, slots=True)
class Setup:
    """What a backend module's `create(policy, setup)` may use."""

    home: Path                      # HERMES_HOME of the profile
    profile: str
    conversation: str
    host_cwd: str                   # the conversation's directory on this host
    environ: Mapping[str, str] = field(repr=False)
    secrets: Mapping[str, str] = field(repr=False)
    skill_env: Mapping[str, str] = field(repr=False)  # live grants, sampled per command
    packages: Provisioner
    which: Callable[[str], str | None]
    scratch: str                    # a private directory on this host
    # the credential files a sandbox gets (`staging.credentials`): (host file, path relative to the sandbox's home)
    credential_files: tuple[tuple[Path, str], ...] = ()


class Environment:
    """A backend plus the shell state the conversation keeps in it."""

    def __init__(self, backend: Backend, policy: TerminalPolicy, default_cwd: str, *, own_dir: bool = False) -> None:
        self.backend, self.policy, self.default_cwd = backend, policy, default_cwd
        # The conversation's own environment keeps its directory on the conversation (`ConversationState.workdir`,
        # which the file tools follow). A device slot (the user's computer) keeps its own, here: a `cd` there never
        # moves where the agent's commands and file tools start.
        self.own_dir = own_dir
        self.cwd: str | None = None
        self.key = (policy.backend, policy.image)
        self.snapshot = shell.snapshot_path(backend.scratch)
        self.lock = threading.Lock()
        self.seeded = False   # the login shell snapshot was taken (`_from_login` ran there, whatever its exit)
        self.python_peer = True   # the file tools' peer finds a Python 3 there (False: shell commands answer)
        # The idle reaper's view, under the conversation's lock: calls holding it, and when the last one ended.
        self.calls, self.used = 0, time.monotonic()
        self.idle: threading.Timer | None = None   # armed when the last call ends: `reap` at the lifetime
        self._clients = contextlib.ExitStack()
        # where the home's staged files are seen inside (`in_sandbox`): docker's mounts, a remote machine's copy
        self.staged_at = layout.SANDBOX_HOME if backend.name == "docker" else \
            backend.staging.base if isinstance(backend, FileJobs) and backend.staging is not None else None

    def on_close(self, teardown: Callable[[], None]) -> None:
        """Dispose of clients that still need the backend when this environment is replaced."""
        self._clients.callback(teardown)

    def close(self) -> None:
        if self.idle is not None:
            self.idle.cancel()
        try:
            self._clients.close()
            if isinstance(self.backend, FileJobs) and self.backend.staging is not None:
                self.backend.staging.pull_back()   # what was written in the remote copy comes back first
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
    down its backends."""
    procs: Processes | None = state.extra.get(_PROCS)
    env: Environment | None = state.extra.pop(_ENV, None)
    devices: dict[str, Environment] = state.extra.pop(_DEVICES, {})
    try:
        if procs is not None:
            procs.close()
    finally:
        for device in devices.values():
            device.close()
        if env is not None:
            env.close()


def setup(ctx: ToolContext, policy: TerminalPolicy) -> Setup:
    search = platform.Search.for_child(ctx.environ, parent=ctx.environ)
    home = Path(os.fspath(ctx.home))
    scratch = policy.temp_dir if policy.temp_dir.startswith("/") and os.path.isdir(policy.temp_dir) else \
        ctx.environ.get("TMPDIR") or str(ctx.home.mkdir("cache", "terminal"))
    return Setup(home=home, profile=ctx.home.profile.name, conversation=ctx.session_id,
                 host_cwd=str(ctx.cwd), environ=child_environ(ctx.environ, policy.env_passthrough),
                 secrets=ctx.environ, skill_env=ctx.state.skill_env,
                 packages=ctx.packages, which=lambda name: platform.which(name, search),
                 scratch=scratch, credential_files=tuple((e.host, e.remote) for e in staging.credentials(ctx)))




def _plugin_backend(row: PluginTerminal, ctx: ToolContext, policy: TerminalPolicy, built: Setup) -> Backend:
    """A plugin's backend for this conversation: its factory gets the `TerminalSetup` facts and Hermes' local shell
    (its spawn, deadlines and stop) to wrap. Raises `BackendError` when the plugin cannot make one."""
    bash = built.which("bash") or "/bin/bash"

    def host_shell(wrap: Wrap) -> Backend:
        return local.Local(bash=bash, env=built.environ, skill_env=built.skill_env, scratch=built.scratch,
                           home=built.environ.get("HOME") or "/", wrap=wrap)

    denied, prefixes = write_denied(ctx)
    terminal_setup = TerminalSetup(
        home=built.home, profile=built.profile, conversation=built.conversation,
        key=f"{built.profile}:{built.conversation or 'default'}", host_cwd=built.host_cwd,
        configured_cwd=policy.cwd, home_mode=policy.home_mode, timeout=float(policy.timeout),
        sandbox_dir=os.path.expanduser(policy.sandbox_dir) if policy.sandbox_dir else str(built.home / "sandboxes"),
        user_home=_account_home(ctx.environ, built.home), scratch_dir=built.environ.get("TMPDIR") or built.scratch,
        staging_dirs=tuple(str(built.home / name) for name in layout.SANDBOX_STAGING), write_denied=denied,
        write_denied_prefixes=prefixes, environ=built.environ, which=built.which, host_shell=host_shell,
        rebase=shell.rebase)
    return row.create(terminal_setup)


def _account_home(environ: Mapping[str, str], home: Path) -> str:
    """The OS user's home: `HOME`, unless that is the profile home (`<HERMES_HOME>/home`, which commands may get under
    `terminal.home_mode: profile`), then the account database's (main's `get_real_home`)."""
    named = user_home(environ)
    if named and os.path.realpath(named) != os.path.realpath(home / "home"):
        return named
    return user_home({}) or os.path.expanduser("~")


def in_sandbox(path: Path, home: Path, base: str = layout.SANDBOX_HOME) -> str | None:
    """Where a sandbox sees *path*, a file under one of the home's staged directories (`layout.SANDBOX_STAGING`,
    mounted by docker at `layout.SANDBOX_HOME`, copied to a remote machine's *base* by `staging`), else None. Matched
    as spelled and through symlinks (a staged path may arrive resolved while the home is spelled through a link:
    `main` #103147)."""
    for candidate, root in ((path, home), (path.resolve(), home.resolve())):
        for name in layout.SANDBOX_STAGING:
            if candidate.is_relative_to(staged := root / name):
                return posixpath.join(base, name, candidate.relative_to(staged).as_posix())
    return None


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
    spec = BACKENDS.get(policy.backend)
    fallback = spec.default_cwd if spec is not None else "~"   # a plugin's backend starts in its own home
    return backend.home if fallback == "~" or wanted == "~" else fallback


def where(env: Environment, state: ConversationState) -> str:
    """Where the next command starts inside *env*: where the last one ended, else the backend's default."""
    if env.own_dir:
        return env.cwd or env.default_cwd
    return state.workdir.path if state.workdir is not None else env.default_cwd


def moved(env: Environment, state: ConversationState, ended: str | None) -> None:
    """A command in *env* ended in *ended* (None: start from the backend's default again)."""
    if env.own_dir:
        env.cwd = ended
    else:
        state.workdir = Workdir(ended, host=env.backend.caps.host_files) if ended else None


def active(state: ConversationState) -> Environment | None:
    """The conversation's existing backend. A completion must not launch or replace one."""
    return state.extra.get(_ENV)


def environment(ctx: ToolContext, policy: TerminalPolicy) -> Environment:
    """The conversation's environment for *policy*, created on first use. Raises `BackendError`
    (or its subclasses) when the backend cannot be created, `ImportError` when a package is missing.
    A `device="user"` call (`ctx.device_call`) gets the user's computer's environment instead."""
    if ctx.device_call is not None:
        return _device(ctx, ctx.device_call, policy)
    with _lock(ctx.state):
        return _conversations(ctx, policy)


def hold(ctx: ToolContext, policy: TerminalPolicy) -> Environment:
    """`environment`, kept from the idle reaper until `release` (`main` lifecycle `_call_in_flight`: a command longer
    than `terminal.lifetime_seconds` lost its sandbox under it). A device environment is never reaped."""
    if ctx.device_call is not None:
        return _device(ctx, ctx.device_call, policy)
    with _lock(ctx.state):
        env = _conversations(ctx, policy)
        env.calls += 1
        return env


def release(ctx: ToolContext, env: Environment) -> None:
    """The call holding *env* ended: its idle time counts from now."""
    if ctx.device_call is not None:
        return
    with _lock(ctx.state):
        env.calls -= 1
        env.used = time.monotonic()
        if not env.calls and ctx.state.extra.get(_ENV) is env:   # not one evicted or replaced meanwhile
            _arm(env, ctx.state, units.seconds(env.policy.lifetime_seconds + 1))


@contextlib.contextmanager
def held(ctx: ToolContext, policy: TerminalPolicy) -> Generator[Environment]:
    """`hold` for the length of a block."""
    env = hold(ctx, policy)
    try:
        yield env
    finally:
        release(ctx, env)


def _conversations(ctx: ToolContext, policy: TerminalPolicy) -> Environment:
    """Under the conversation's lock."""
    env: Environment | None = ctx.state.extra.get(_ENV)
    if env is not None and env.key == (policy.backend, policy.image):
        env.used = time.monotonic()
        return env
    if env is not None:
        ctx.state.workdir = None   # a directory in the old backend means nothing in the new one
        env.close()
    spec = BACKENDS.get(policy.backend)
    plugin = ctx.terminals.get(policy.backend)
    if spec is None and plugin is None:
        raise BackendError(unknown_backend(policy.backend, ctx.terminals))
    built = setup(ctx, policy)
    backend: Backend = (_plugin_backend(plugin, ctx, policy, built) if plugin is not None and spec is None
                        else importlib.import_module(BACKENDS[policy.backend].module).create(policy, built))
    try:
        staging.attach(backend, built.home, partial(staging.credentials, ctx), cap=policy.sync_back_max_bytes)
    except BaseException:
        backend.close()
        raise
    env = Environment(backend, policy, default_cwd(policy, backend, built.host_cwd))
    if plugin is None:
        here = policy.backend == "local"   # this computer: its init files and the PATH Hermes started with
        _from_login(env, init_files(policy, built.environ) if here else (),
                    built.environ.get("PATH", "") if here else "", transient=tuple(built.skill_env))
    ctx.state.extra[_ENV] = env
    _register_close(ctx.state)
    _arm(env, ctx.state, units.seconds(policy.lifetime_seconds + 1))
    return env


# `main`'s idle reaper (terminal_backends/lifecycle.py `_cleanup_inactive_envs`, a pass every 60 s): a conversation's
# environment unused for longer than `terminal.lifetime_seconds` is closed and made again on its next use. What
# `main` shows then, probed through b.sh: the next command runs where the conversation was (the directory is the
# conversation's, `ConversationState.workdir`), in a fresh shell (exports gone), with no note; finished jobs still
# read. A persistent docker container stays running (its `close` keeps it, as `main`'s cleanup does); an
# environment whose files would go with it is left (`_files_outlive_close`). Never while a call holds it (`held`)
# or a job of its own still runs. Each
# environment arms its own timer when its last call ends (as the browser's idle timer), not one sweep for all.

# A conversation whose jobs still run is looked at again this often (`main`'s reaper pass).
_RECHECK = units.seconds(60)


def _files_outlive_close(policy: TerminalPolicy) -> bool:
    """Whether what the conversation made in the environment is still there after `close`: on this computer and
    an ssh host, yes; a docker container is kept running when it persists (`Docker.close` keeps it, as `main`'s
    cleanup does with `docker_persist_across_processes`, its default, whatever `container_persistent` says: `main`
    reattaches to it and its files are there, probed). A throwaway container here, a cloud sandbox or a plugin's
    backend would take the conversation's files with it, which `main`'s reaper does not do by default: not reaped."""
    return policy.backend in ("local", "ssh") or (
        policy.backend == "docker" and policy.container_persistent and policy.docker_persist_across_processes)


def _arm(env: Environment, state: ConversationState, delay: units.Seconds) -> None:
    """Under the conversation's lock: `reap` it after *delay*, in place of any earlier timer."""
    if not _files_outlive_close(env.policy):
        return
    if env.idle is not None:
        env.idle.cancel()
    env.idle = threading.Timer(min(delay, threading.TIMEOUT_MAX / 2), lambda: reap(state, time.monotonic()))
    env.idle.daemon = True
    env.idle.start()


def reap(state: ConversationState, now: float) -> bool:
    """Close the conversation's environment if it has been idle past its lifetime at monotonic time *now*."""
    with _lock(state):
        env: Environment | None = state.extra.get(_ENV)
        if env is None or env.calls or not _files_outlive_close(env.policy):   # a call holding it arms a timer
            return False
        if (idle := now - env.used) <= env.policy.lifetime_seconds:
            _arm(env, state, units.seconds(env.policy.lifetime_seconds - idle + 1))   # not due yet: look again then
            return False
        procs: Processes | None = state.extra.get(_PROCS)
        if procs is not None and any(p.running and p.backend == env.backend.name for p in procs.all()):
            env.used = now   # its jobs would die with it: `main` counts them as activity
            _arm(env, state, _RECHECK)
            return False
        del state.extra[_ENV]
    try:
        env.close()
    except (BackendError, OSError) as exc:
        logger.warning("closing an idle %s terminal environment failed: %s", env.backend.name, exc)
    return True


_LOGIN_FILES = ("~/.profile", "~/.bash_profile", "~/.bashrc")


def init_files(policy: TerminalPolicy, environ: Mapping[str, str]) -> tuple[str, ...]:
    """The files the login snapshot sources (`main` `_resolve_shell_init_files`): `terminal.shell_init_files`, else
    with `auto_source_bashrc` ~/.profile and ~/.bash_profile (where nvm, asdf, pyenv put PATH) then ~/.bashrc;
    `~` and `$VAR` expanded against the commands' environment, missing ones dropped."""
    names = [f for f in policy.shell_init_files if f] or (list(_LOGIN_FILES) if policy.auto_source_bashrc else [])
    home = environ.get("HOME", "")

    def expand(raw: str) -> str:
        raw = home + raw[1:] if raw == "~" or raw.startswith("~/") else raw
        return re.sub(r"\$(?:\{(\w+)\}|(\w+))", lambda m: environ.get(m[1] or m[2], m[0]), raw)
    return tuple(path for path in map(expand, names) if os.path.isfile(path))


def _from_login(env: Environment, sourced: tuple[str, ...] = (), keep_path: str = "", *,
                transient: tuple[str, ...] = (), stop: Callable[[], bool] = lambda: False) -> None:
    """Seed the snapshot from the login shell where commands run, once per environment (`main` `init_session`, every
    backend and the user's computer), so what the profile there sets (PATH, variables, functions, aliases) is there
    when Hermes was not started from that shell. On this computer the init files (*sourced*) are sourced too and the
    *keep_path* a resetting profile dropped is put back (`main` local.py). A failure is logged and commands run
    without it."""
    script = shell.login(env.snapshot, sourced, keep_path, transient=transient)
    try:
        done = env.backend.run(f'exec "$BASH" -l -c {shlex.quote(script)}', cwd=env.default_cwd, timeout=30,
                               stop=stop)
    except (BackendError, OSError) as error:
        logger.warning("terminal: the login shell snapshot could not be taken (%s)", error)
        return
    if done.interrupted or (isinstance(env.backend, DeviceBackend) and env.backend.refused(done)):
        return   # never reached the shell there (stopped, or the app did not run it): the next call tries again
    env.seeded = True
    if done.returncode != 0:
        logger.warning("terminal: the login shell snapshot failed (exit %d): %s", done.returncode,
                       done.output.decode("utf-8", "replace").strip()[-300:])


def evict(state: ConversationState, env: Environment) -> None:
    """Forget *env* after its backend failed (`BackendDegraded`), so the next command creates one from scratch: a
    stopped or vanished VM or container is never kept answering for the conversation (`main` lifecycle evicts a
    degraded environment). Its background processes stay tracked; their next look settles them."""
    with _lock(state):
        if state.extra.get(_ENV) is not env:
            return
        del state.extra[_ENV]
        state.workdir = None
    env.close()


def _device(ctx: ToolContext, call: DeviceCall, chosen: TerminalPolicy) -> Environment:
    """The user's computer's environment for this conversation: its own slot, shell state and cwd (starting in the
    declared directory), so the agent's own environment is never replaced or entered (`main`'s 5d70920c37)."""
    device = call.route.device
    with _lock(ctx.state):
        devices: dict[str, Environment] = ctx.state.extra.setdefault(_DEVICES, {})
        env = devices.get(device.device_id)
        if env is None or not isinstance(env.backend, DeviceBackend) or env.backend.route is not call.route:
            if env is not None:
                env.close()
            env = Environment(DeviceBackend(call.route), replace(chosen, backend="device"), device.cwd or "~",
                              own_dir=True)
            devices[device.device_id] = env
            _register_close(ctx.state)
    # Outside the conversation's lock (a renewed grant can put a consent card up), under this call's grant, and never
    # sent once the call is stopped; a seed that did not reach the computer is tried again by the next call.
    if env.seeded:   # read first: a running command holds env.lock for its whole run
        return env
    with env.lock:
        if not env.seeded and isinstance(backend := env.backend, DeviceBackend):
            with backend.calling(call.grant):
                _from_login(env, stop=lambda: ctx.cancel.is_set)
    return env


def device_backend(ctx: ToolContext, call: DeviceCall) -> DeviceBackend:
    """The backend *call* (a `device="user"` call on *ctx*'s conversation) runs on."""
    backend = _device(ctx, call, policy(ctx.config, ctx.environ)).backend
    if not isinstance(backend, DeviceBackend):
        raise TypeError("the device slot holds another backend")
    return backend


def grant(state: ConversationState, values: Mapping[str, str]) -> None:
    """Add settings after skill setup, including to sessions already running jobs.

    Keep a grant stable for this conversation. A later rotation cannot make
    old background output suddenly readable. Refresh masks before publishing.
    """
    with _lock(state):
        env: Environment | None = state.extra.get(_ENV)
        with env.lock if env else contextlib.nullcontext():
            new = {key: value for key, value in values.items() if key not in state.skill_env}
            if not new:
                return
            procs: Processes | None = state.extra.get(_PROCS)
            if procs is not None:
                with state.extra.setdefault(_MASKS_LOCK, threading.Lock()):
                    # The masks so far stay (the profile's secrets, earlier grants, a typed password), the new join.
                    procs.redactor = Redactor(procs.redactor.policy, (*procs.redactor.exact.pairs, *new.values()))
            state.skill_env.update(new)


def mask(state: ConversationState, values: Iterable[str]) -> None:
    """Mask *values* in background and handed-off output too, from now on: running jobs' notices included."""
    with state.extra.setdefault(_MASKS_LOCK, threading.Lock()):
        known: tuple[str, ...] = state.extra.get(_MASKS, ())
        new = tuple(dict.fromkeys(value for value in values if value and value not in known))
        if not new:
            return
        state.extra[_MASKS] = (*known, *new)
        procs: Processes | None = state.extra.get(_PROCS)
        if procs is not None:
            procs.redactor = Redactor(procs.redactor.policy, (*procs.redactor.exact.pairs, *new))


def processes(ctx: ToolContext, grace: float = 2.0) -> Processes:
    with _lock(ctx.state):
        procs: Processes | None = ctx.state.extra.get(_PROCS)
        if procs is None:
            enabled = parse_bool(ctx.config.get("security.redact_secrets"), True)
            # A background process's output reaches the model as a notice, outside the tool result: the secret
            # sources' values are masked there too.
            recover(Path(os.fspath(ctx.home)))  # what a crashed owner left reaches its one end first
            state = ctx.state

            def tell(value: Process) -> None:  # whoever watches now: a host may start watching later
                if (observe := state.observe_process) is not None:
                    observe(value)

            def printed() -> Callable[[OutputChunk], None] | None:
                return state.observe_output

            def posted() -> None:
                if (observe := state.observe_notice) is not None:
                    observe()
            with state.extra.setdefault(_MASKS_LOCK, threading.Lock()):
                redactor = Redactor(RedactPolicy(enabled=enabled), (*ctx.exact_secrets, *state.skill_env.values(),
                                                                    *state.extra.get(_MASKS, ())))
                procs = Processes(home=ctx.home, owner=ctx.session_id, redactor=redactor,
                                  grace=grace, observe=tell, printed=printed, posted=posted)
                ctx.state.extra[_PROCS] = procs
            _register_close(ctx.state)
        return procs


def reattach(ctx: ToolContext, owners: Set[str]) -> tuple[Process, ...]:
    """Take over the processes a dead program (a backend killed and restarted, a crashed gateway) left for this
    conversation, whose segments are *owners*: what still runs joins the conversation's processes as reattached
    (listed, stoppable, one end); what ended meanwhile is settled `Lost(owner_died)`. The conversation's next owner
    calls this when it opens it. Returns the processes taken over. Cheap when nothing was left (one read)."""
    home = Path(os.fspath(ctx.home))
    if not orphaned(home, owners):
        return ()
    recover(home)
    taken = claim(home, owners)
    if not taken:
        return ()
    procs = processes(ctx)
    return tuple(procs.value(procs.adopt(orphan)) for orphan in taken)


def existing_processes(state: ConversationState) -> Processes | None:
    return state.extra.get(_PROCS)

