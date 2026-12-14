"""ssh: bash on a remote host over private multiplexed connections, `main`'s options."""

import contextlib
import os
import shlex
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.tools.exec import shell, spawn
from hermes.tools.exec.backends.contract import BackendDegraded, BackendError, Capabilities, FileJob

if TYPE_CHECKING:
    from hermes.tools.exec.environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

CAPS = Capabilities(isolated=False, host_files=False, pty=False, stdin=False)


class Ssh:
    name = "ssh"
    caps = CAPS
    scratch = "/tmp"

    def __init__(self, base: list[str], target: str, env: Mapping[str, str],
                 skill_env: Mapping[str, str]) -> None:
        self._base, self._target, self._env = list(base), target, dict(env)
        self._skill_env = skill_env
        self.home = "~"
        self._control = _control_dir()
        if self._control is None and os.name != "nt":
            self._base.extend(["-o", "ControlPath=none"])

    def _ssh(self, remote: str, timeout: float, stop: Callable[[], bool], stdin: bytes | None) -> spawn.Finished:
        skills = dict(self._skill_env)
        forward = [arg for name in skills for arg in ("-o", f"SendEnv={name}")]
        # A master fixes SendEnv on connect. Grants only grow within a chat,
        # so each new count needs its own socket. Keep earlier jobs alive.
        if self._control is not None:
            socket = f"{self._control.name}/m{len(skills)}"
            forward.extend(["-S", socket, "-o", "ControlMaster=auto", "-o", "ControlPersist=300"])
        return spawn.run([*self._base, *forward, self._target, remote], cwd="/", env={**self._env, **skills},
                         timeout=timeout, stop=stop, stdin=stdin)

    def _alive(self) -> bool:
        """Whether the host still answers an empty command."""
        try:
            return self._ssh("true", 15, lambda: False, None).returncode == 0
        except OSError:
            return False

    def connect(self) -> None:
        try:
            probe = self._ssh('printf %s "$HOME"', 15, lambda: False, None)
        except OSError as exc:
            raise BackendDegraded(f"SSH connection failed: {exc}") from exc
        if probe.timed_out:
            raise BackendDegraded(f"SSH connection to {self._target} timed out")
        if probe.returncode != 0:
            raise BackendDegraded(f"SSH connection failed: {probe.output.decode('utf-8', 'replace').strip()[-300:]}")
        lines = probe.output.decode("utf-8", "replace").strip().splitlines()   # a first connect also warns
        home = lines[-1] if lines else ""
        self.home = home if home.startswith("/") else "~"

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> spawn.Finished:
        started = time.monotonic()
        done = self._ssh("bash -c " + shlex.quote(shell.under_deadline(script, timeout)), timeout + 10, stop, stdin)
        if done.returncode == 255 and not done.timed_out and not done.interrupted and not self._alive():
            # ssh's own failure code; a command's own 255 comes back over a connection that still answers
            raise BackendDegraded(f"SSH connection failed: {done.output.decode('utf-8', 'replace').strip()[-300:]}")
        if done.returncode == 124 and time.monotonic() - started >= timeout - 0.5:
            return spawn.Finished(done.output, done.stderr, 124, timed_out=True)
        return done

    def start(self, script: str, *, cwd: str, pty: bool) -> FileJob:
        return FileJob(self, script, cwd)

    def close(self) -> None:
        control, self._control = self._control, None
        if control is not None:
            try:
                for socket in Path(control.name).glob("m[0-9]*"):
                    with contextlib.suppress(OSError):
                        spawn.run([*self._base, "-S", str(socket), "-O", "exit", self._target],
                                  cwd="/", env=self._env, timeout=10)
            finally:
                control.cleanup()


def _control_dir() -> tempfile.TemporaryDirectory[str] | None:
    """Each backend owns its master. Sharing by target can reuse another profile's login or SendEnv.
    Keep the socket short even when TMPDIR is deep. OpenSSH adds a suffix before binding it.
    """
    if os.name != "nt":
        with contextlib.suppress(OSError):
            return tempfile.TemporaryDirectory(dir="/tmp", prefix="hermes-ssh-")
    return None


def create(policy: TerminalPolicy, setup: Setup) -> Ssh:
    ssh = setup.which("ssh")
    if ssh is None:
        raise BackendError("SSH is not installed or not in PATH. Install OpenSSH client: apt install openssh-client")
    if not policy.ssh_host or not policy.ssh_user:
        raise BackendError("SSH environment requires ssh_host and ssh_user to be configured")
    target = f"{policy.ssh_user}@{policy.ssh_host}"
    base = [ssh, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
            *[a for name in policy.env_passthrough for a in ("-o", f"SendEnv={name}")],
            *(["-p", str(policy.ssh_port)] if policy.ssh_port != 22 else []),
            *(["-i", os.path.expanduser(policy.ssh_key)] if policy.ssh_key else [])]
    env = {**setup.environ, **{n: setup.secrets[n] for n in policy.env_passthrough if n in setup.secrets}}
    backend = Ssh(base, target, env, setup.skill_env)
    with contextlib.ExitStack() as rollback:
        rollback.callback(backend.close)
        backend.connect()
        rollback.pop_all()
    return backend
