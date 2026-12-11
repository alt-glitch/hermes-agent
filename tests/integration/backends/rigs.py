"""The backends the conformance suite (`tests/integration/test_tools_exec_conformance.py`) runs over.

A `Rig` makes a `ToolContext` whose `terminal.backend` is one backend, and reaches the place where
that backend's commands run *without* Hermes (`outside`), so a test can check what is left there:
a process, a file, a container. Local runs on this host; docker runs `hermes-conformance-sshd:1`
(built here from `Dockerfile.sshd`); ssh reaches a container of the same image running sshd on a
loopback port; the hosted sandboxes run on the replay of their recorded wire (`replay.py`)."""

import contextlib
import os
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec.backends import Backend
from hermes.tools.registry.types import ConversationState, ToolContext

HERE = Path(__file__).parent
_SESSION = ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")    # a desktop session's bus: rootless cgroups need it
IMAGE = "hermes-conformance-sshd:1"


@dataclass
class Rig:
    name: str
    tmp: Path
    config: str                                           # the `terminal:` block, indented two spaces
    outside: Callable[[str], str]                         # a bash script where the commands run, not via Hermes
    path: str = ""                                        # PATH entries the backend's client needs first
    gone: Callable[[Backend], list[str]] = field(default=lambda _b: [])   # what close() should have removed
    current: Backend | None = None                        # the backend of the context the test drives
    secrets: Mapping[str, str] = field(default_factory=dict)  # the backend's own credentials, in the session
    packages: Any = None                                  # the package provisioner (None: the default)
    sweep: Callable[["Rig"], list[str]] = field(default=lambda _r: [])  # remove what is left; say what was
    sessions: list[str] = field(default_factory=list)     # the session ids this rig's contexts were given

    def context(self, extra: Mapping[str, str] | None = None, dotenv: Mapping[str, str] | None = None,
                session: str = "") -> ToolContext:
        home_dir = self.tmp / "home"
        (home_dir / "cache" / "scratch").mkdir(parents=True, exist_ok=True)
        (self.tmp / "work").mkdir(exist_ok=True)
        (home_dir / "config.yaml").write_text(f"terminal:\n  backend: {self.name}\n{self.config}", encoding="utf-8")
        if dotenv:
            (home_dir / ".env").write_text("".join(f"{k}={v}\n" for k, v in dotenv.items()), encoding="utf-8")
        environ = {"PATH": f"{self.path}{os.environ['PATH']}", "HOME": str(self.tmp), "LANG": "C.UTF-8",
                   "TMPDIR": str(home_dir / "cache" / "scratch"), "HERMES_HOME": str(home_dir),
                   **{k: os.environ[k] for k in _SESSION if k in os.environ},
                   **self.secrets, **(dotenv or {}), **(extra or {})}
        home = Home.at(home_dir)
        self.sessions.append(session or f"conf-{uuid.uuid4().hex[:8]}")
        ctx = ToolContext(home=home, cwd=(self.tmp / "work").resolve(), environ=environ,
                          config=ConfigStore(Path(os.fspath(home))).load(lookup=environ.get),
                          session_id=self.sessions[-1], platform="cli",
                          state=ConversationState(), **({"packages": self.packages} if self.packages else {}))
        return ctx


def backend_of(ctx: ToolContext) -> Backend:
    """The backend the conversation's first command created."""
    return ctx.state.extra["exec.environment"].backend


def processes(rig: Rig, pattern: str) -> int:
    """How many processes whose command line holds *pattern* run where the backend's commands run."""
    script = ("for f in /proc/[0-9]*/cmdline; do tr '\\000' ' ' 2>/dev/null < \"$f\"; echo; done | "
              f"grep -c -- '[{pattern[0]}]{pattern[1:]}' || true")
    return int(rig.outside(script).strip().splitlines()[-1] or 0)


def settle(rig: Rig, pattern: str, seconds: float = 8.0) -> int:
    """`processes` after waiting up to *seconds* for the count to reach zero."""
    until = time.monotonic() + seconds
    while (count := processes(rig, pattern)) and time.monotonic() < until:
        time.sleep(0.25)
    return count


def _sh(argv: list[str], timeout: float = 60) -> str:
    done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False, cwd="/")
    return done.stdout + done.stderr


def docker_ready() -> bool:
    docker = shutil.which("docker")
    if docker is None:
        return False
    try:
        return subprocess.run([docker, "version"], capture_output=True, timeout=20, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def build_image() -> None:
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, check=False).returncode != 0:
        subprocess.run(["docker", "build", "-q", "-t", IMAGE, "-f", str(HERE / "Dockerfile.sshd"), str(HERE)],
                       capture_output=True, check=True, timeout=900)


def local(tmp: Path) -> Rig:
    def outside(script: str) -> str:
        return _sh(["bash", "-c", script])

    def gone(backend: Backend) -> list[str]:
        scratch = Path(backend.scratch)
        return [str(p) for p in scratch.glob("hermes*")] if scratch.is_dir() else []
    return Rig("local", tmp, "", outside, gone=gone)


def docker(tmp: Path) -> Rig:
    def outside(script: str) -> str:
        assert rig.current is not None, "no command has run yet"
        return _sh(["docker", "exec", getattr(rig.current, "container", ""), "bash", "-c", script])

    def gone(backend: Backend) -> list[str]:
        cid = getattr(backend, "container", "")
        return [f"container {cid[:12]}"] if _sh(["docker", "ps", "-a", "-q", "--no-trunc", "--filter",
                                                 f"id={cid}"]).strip() else []
    rig = Rig("docker", tmp, f"  docker_image: {IMAGE}\n  container_persistent: false\n  docker_network: false\n",
              outside, gone=gone, sweep=_docker_sweep)
    return rig


def _docker_sweep(rig: Rig) -> list[str]:
    """Remove every container the docker backend started for this rig's sessions (labelled with the task id)."""
    left = [cid for session in rig.sessions for cid in _sh(
        ["docker", "ps", "-a", "-q", "--filter", f"label=hermes-task-id={session}"]).split()]
    if left:
        _sh(["docker", "rm", "-f", "-v", *left])
    return [f"container {cid}" for cid in left]


@contextmanager
def sshd(base: Path) -> Iterator[tuple[str, int, Path]]:
    """A container running sshd on a loopback port; yields (container, port, private key)."""
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(base / "key")], check=True)
    cid = _sh(["docker", "run", "-d", "--rm", "-p", "127.0.0.1::22", "--label", "hermes-conformance=sshd",
               IMAGE]).strip().splitlines()[-1]
    try:
        subprocess.run(["docker", "cp", str(base / "key.pub"), f"{cid}:/root/.ssh/authorized_keys"], check=True,
                       capture_output=True)
        _sh(["docker", "exec", cid, "chown", "root:root", "/root/.ssh/authorized_keys"])
        port = int(_sh(["docker", "port", cid, "22/tcp"]).strip().splitlines()[0].rsplit(":", 1)[1])
        until = time.monotonic() + 20
        while time.monotonic() < until:
            with socket.socket() as sock, contextlib.suppress(OSError):
                sock.settimeout(1)
                sock.connect(("127.0.0.1", port))
                if sock.recv(4).startswith(b"SSH"):
                    break
            time.sleep(0.2)
        yield cid, port, base / "key"
    finally:
        _sh(["docker", "rm", "-f", "-v", cid])


def ssh(tmp: Path, server: tuple[str, int, Path]) -> Rig:
    cid, port, key = server
    bindir = tmp / "sshbin"
    bindir.mkdir(exist_ok=True)
    (bindir / "ssh").write_text(f"#!/bin/sh\nexec {shutil.which('ssh')} -F /dev/null -o UserKnownHostsFile="
                                f"{tmp / 'known_hosts'} -o GlobalKnownHostsFile=/dev/null \"$@\"\n")
    (bindir / "ssh").chmod(0o755)

    def outside(script: str) -> str:
        return _sh(["docker", "exec", cid, "bash", "-c", script])

    def gone(backend: Backend) -> list[str]:
        left = outside(f"ls -d {backend.scratch} /tmp/hermes* 2>/dev/null; true").split()
        return left
    config = (f"  ssh_host: 127.0.0.1\n  ssh_user: root\n  ssh_port: {port}\n  ssh_key: {key}\n")
    return Rig("ssh", tmp, config, outside, path=f"{bindir}:", gone=gone)


def apptainer() -> str | None:
    """The `apptainer` (or `singularity`) to run, or None: `HERMES_TEST_APPTAINER` names one that is
    not on PATH (an unprivileged copy unpacked from its .deb, see the report)."""
    named = os.environ.get("HERMES_TEST_APPTAINER", "")
    return named if named and os.access(named, os.X_OK) else shutil.which("apptainer") or shutil.which("singularity")


def apptainer_sandbox(cli: str, base: Path) -> Path:
    """`IMAGE` as an Apptainer sandbox directory, built without root from `docker save`."""
    archive, sandbox = base / "image.tar", base / "sandbox"
    subprocess.run(["docker", "save", IMAGE, "-o", str(archive)], check=True, capture_output=True, timeout=600)
    try:
        subprocess.run([cli, "build", "--sandbox", str(sandbox), f"docker-archive://{archive}"], check=True,
                       capture_output=True, timeout=900)
    finally:
        archive.unlink(missing_ok=True)
    return sandbox


def singularity(tmp: Path, cli: str, sandbox: Path) -> Rig:
    bindir = tmp / "appbin"
    bindir.mkdir(exist_ok=True)
    (bindir / "apptainer").symlink_to(cli)

    def outside(script: str) -> str:
        assert rig.current is not None, "no command has run yet"
        return _sh([cli, "exec", f"instance://{getattr(rig.current, 'instance', '')}", "bash", "-c", script])

    def gone(backend: Backend) -> list[str]:
        name = getattr(backend, "instance", "")
        return [f"instance {name}"] if name in _sh([cli, "instance", "list"]) else []
    def sweep(_rig: Rig) -> list[str]:
        """Stop every instance running this rig's sandbox: the suite's own, whatever the backend's close did."""
        rows = [line.split() for line in _sh([cli, "instance", "list"]).splitlines()[1:]]
        left = [row[0] for row in rows if row and row[-1] == str(sandbox)]
        for name in left:
            _sh([cli, "instance", "stop", name])
        return [f"instance {name}" for name in left]
    rig = Rig("singularity", tmp, f"  singularity_image: {sandbox}\n", outside, path=f"{bindir}:", gone=gone,
              sweep=sweep)
    return rig
