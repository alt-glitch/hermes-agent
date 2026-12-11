"""local: bash on this host, each command a child in its own session (see `_spawn`)."""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from hermes.core.units import ByteCount
from hermes.tools.exec import _spawn
from hermes.tools.exec.backends._base import Capabilities, FileFetchError, SandboxFile

if TYPE_CHECKING:
    from hermes.tools.exec._environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

CAPS = Capabilities(isolated=False, host_files=True, pty=True, stdin=True)


class LocalJob:
    interval = 0.25

    def __init__(self, child: _spawn.Child) -> None:
        self._child = child
        self.pid: int | None = child.id.pid
        self.stdin: str | None = "pty" if child.pty else None

    def fileno(self) -> int | None:
        return self._child.fd

    def read(self) -> bytes | None:
        return _spawn.read_some(self._child.fd)

    def poll(self) -> int | None:
        return self._child.poll()

    def kill(self, grace: float) -> bool:
        return self._child.kill(grace)

    def write(self, data: bytes) -> int:
        return self._child.write(data)

    def close_stdin(self) -> None:
        if self._child.pty:
            self._child.write(b"\x04")      # end-of-file at the start of a line
        else:
            self._child.close_stdin()

    def release(self) -> None:
        self._child.close()


class Local:
    name = "local"
    caps = CAPS

    def __init__(self, *, bash: str, env: Mapping[str, str], scratch: str, home: str) -> None:
        self._bash, self._env, self.scratch, self.home = bash, dict(env), scratch, home

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> _spawn.Finished:
        return _spawn.run([self._bash, "-c", script], cwd=cwd if os.path.isdir(cwd) else "/", env=self._env,
                          timeout=timeout, stop=stop, stdin=stdin)

    def start(self, script: str, *, cwd: str, pty: bool) -> LocalJob:
        env = {**self._env, "PYTHONUNBUFFERED": "1"}
        if pty:
            env.setdefault("GIT_PAGER", "cat")
            env.setdefault("PAGER", "cat")
        return LocalJob(_spawn.spawn([self._bash, "-c", script], cwd=cwd if os.path.isdir(cwd) else "/", env=env,
                                     stdin=_spawn.Stdin.PTY if pty else _spawn.Stdin.NULL))

    def put(self, data: bytes, path: SandboxFile) -> None:
        os.makedirs(os.path.dirname(path) or "/", exist_ok=True)
        part = f"{path}.hermes-{os.getpid()}"
        with open(part, "wb") as handle:
            handle.write(data)
        os.replace(part, path)

    def fetch(self, path: SandboxFile, max_bytes: ByteCount) -> bytes:
        try:
            if not os.path.isfile(path):
                raise FileFetchError(f"could not read {path!r} in the sandbox (missing, not a regular file, or "
                                     "unreadable)")
            with open(path, "rb") as handle:
                data = handle.read(max_bytes + 1)
        except OSError as exc:
            raise FileFetchError(f"could not read {path!r} in the sandbox (missing, not a regular file, or "
                                 "unreadable)") from exc
        if len(data) > max_bytes:
            raise FileFetchError(f"{path!r} exceeds the {max_bytes // (1024 * 1024)} MB delivery limit")
        return data

    def close(self) -> None:
        pass


def create(_policy: TerminalPolicy, setup: Setup) -> Local:
    bash = setup.which("bash") or "/bin/bash"
    return Local(bash=bash, env=setup.environ, scratch=setup.scratch, home=setup.environ.get("HOME") or "/")
