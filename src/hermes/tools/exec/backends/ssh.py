"""ssh: bash on a remote host over one multiplexed connection (ControlMaster), `main`'s options."""

import contextlib
import hashlib
import os
import shlex
import tempfile
import time
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from hermes.core import units
from hermes.core.units import ByteCount, Seconds
from hermes.tools.exec import shell, spawn
from hermes.tools.exec.backends.contract import (
    BackendDegraded,
    BackendError,
    Capabilities,
    FileJob,
    SandboxFile,
    fetch_through,
    put_through,
    run_recorded,
    scratch_dir,
)

if TYPE_CHECKING:
    from hermes.tools.exec.environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

CAPS = Capabilities(isolated=False, host_files=False, pty=False, stdin=False)


class Ssh:
    name = "ssh"
    caps = CAPS

    def __init__(self, base: list[str], target: str, env: Mapping[str, str]) -> None:
        self._base, self._target, self._env = base, target, dict(env)
        self.home, self.scratch = "~", scratch_dir()

    def _ssh(self, remote: str, timeout: Seconds, stop: Callable[[], bool], stdin: bytes | None) -> spawn.Finished:
        return spawn.run([*self._base, self._target, remote], cwd="/", env=self._env, timeout=timeout, stop=stop,
                          stdin=stdin)

    def run(self, script: str, *, cwd: str, timeout: Seconds, stop: Callable[[], bool],
            stdin: bytes | None = None) -> spawn.Finished:
        started = time.monotonic()
        # stderr folded into stdout on the host: ssh relays the two apart, so their order would be a race
        done = run_recorded(lambda wrapped, limit, halt, feed: self._ssh(
            "bash -c " + shlex.quote(shell.both(wrapped)), units.seconds(limit + 10), halt, feed), self.scratch, script,
            timeout, stop, stdin)
        if done.returncode == 255 and not done.timed_out and not done.interrupted:
            raise BackendDegraded(f"SSH connection failed: {done.output.decode('utf-8', 'replace').strip()[-300:]}")
        if done.returncode == 124 and time.monotonic() - started >= timeout - 0.5:
            return spawn.Finished(done.output, done.stderr, 124, timed_out=True)
        return done

    def start(self, script: str, *, cwd: str, pty: bool) -> FileJob:
        return FileJob(self, script, cwd)

    def put(self, data: bytes, path: SandboxFile) -> None:
        put_through(self, data, path)

    def fetch(self, path: SandboxFile, max_bytes: ByteCount) -> bytes:
        return fetch_through(self, path, max_bytes)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            spawn.run([*self._base, "-O", "exit", self._target], cwd="/", env=self._env, timeout=units.seconds(10))


def _control_dir(environ: Mapping[str, str]) -> str:
    """A private directory for the control socket: the runtime dir when it is ours alone, else one
    under the temp directory named for this user."""
    runtime = environ.get("XDG_RUNTIME_DIR") or ""
    uid = os.getuid() if hasattr(os, "getuid") else 0
    for path in ([os.path.join(runtime, "hermes-ssh")] if runtime else []) + [
            os.path.join(tempfile.gettempdir(), f"hermes-ssh-{uid}"), f"/tmp/hermes-ssh-{uid}"]:
        try:
            os.makedirs(path, mode=0o700, exist_ok=True)
            st = os.stat(path)
            if st.st_uid == uid and not st.st_mode & 0o077:
                return path
        except OSError:
            continue
    return tempfile.mkdtemp(prefix="hssh-")


def create(policy: TerminalPolicy, setup: Setup) -> Ssh:
    ssh = setup.which("ssh")
    if ssh is None:
        raise BackendError("SSH is not installed or not in PATH. Install OpenSSH client: apt install openssh-client")
    if not policy.ssh_host or not policy.ssh_user:
        raise BackendError("SSH environment requires ssh_host and ssh_user to be configured")
    target = f"{policy.ssh_user}@{policy.ssh_host}"
    sock = hashlib.sha256(f"{target}:{policy.ssh_port}".encode()).hexdigest()[:16]
    base = [ssh, "-o", f"ControlPath={_control_dir(setup.secrets)}/{sock}.sock", "-o", "ControlMaster=auto",
            "-o", "ControlPersist=300", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
            *[a for name in policy.env_passthrough for a in ("-o", f"SendEnv={name}")],
            *(["-p", str(policy.ssh_port)] if policy.ssh_port != 22 else []),
            *(["-i", os.path.expanduser(policy.ssh_key)] if policy.ssh_key else [])]
    env = {**setup.environ, **{n: setup.secrets[n] for n in policy.env_passthrough if n in setup.secrets}}
    backend = Ssh(base, target, env)
    try:
        probe = spawn.run([*base, target, 'printf %s "$HOME"'], cwd="/", env=env, timeout=units.seconds(15))
    except OSError as exc:
        raise BackendDegraded(f"SSH connection failed: {exc}") from exc
    if probe.timed_out:
        raise BackendDegraded(f"SSH connection to {target} timed out")
    if probe.returncode != 0:
        raise BackendDegraded(f"SSH connection failed: {probe.output.decode('utf-8', 'replace').strip()[-300:]}")
    lines = probe.output.decode("utf-8", "replace").strip().splitlines()   # a first connect also warns
    home = lines[-1] if lines else ""
    backend.home = home if home.startswith("/") else "~"
    return backend
