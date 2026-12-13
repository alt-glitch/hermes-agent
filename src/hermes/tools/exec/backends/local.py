"""local: bash on this host, each command a child in its own session (see `_spawn`)."""

import os
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from hermes.tools.exec import spawn
from hermes.tools.exec.backends.contract import Capabilities

if TYPE_CHECKING:
    from hermes_plugin.terminal import Wrap

    from hermes.tools.exec.environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

CAPS = Capabilities(isolated=False, host_files=True, pty=True, stdin=True)


class LocalJob:
    interval = 0.25

    def __init__(self, child: spawn.Child) -> None:
        self._child = child
        self.pid: int | None = child.id.pid
        self.stdin: str | None = "pty" if child.pty else None

    def fileno(self) -> int | None:
        return self._child.fd

    def read(self) -> bytes | None:
        return spawn.read_some(self._child.fd)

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

    def __init__(self, *, bash: str, env: Mapping[str, str], skill_env: Mapping[str, str],
                 scratch: str, home: str, wrap: Wrap | None = None) -> None:
        self._skill_env = skill_env
        self._bash, self._env, self.scratch, self.home = bash, dict(env), scratch, home
        self._wrap = wrap   # a plugin backend's box around each command line (`TerminalSetup.host_shell`)

    def _argv(self, script: str, cwd: str) -> list[str]:
        argv = [self._bash, "-c", script]
        return argv if self._wrap is None else self._wrap(argv, cwd)

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> spawn.Finished:
        here = cwd if os.path.isdir(cwd) else "/"
        return spawn.run(self._argv(script, here), cwd=here, env={**self._env, **self._skill_env}, timeout=timeout,
                         stop=stop, stdin=stdin)

    def start(self, script: str, *, cwd: str, pty: bool) -> LocalJob:
        env = {**self._env, **self._skill_env, "PYTHONUNBUFFERED": "1"}
        if pty:
            env.setdefault("GIT_PAGER", "cat")
            env.setdefault("PAGER", "cat")
        here = cwd if os.path.isdir(cwd) else "/"
        return LocalJob(spawn.spawn(self._argv(script, here), cwd=here, env=env,
                                    stdin=spawn.Stdin.PTY if pty else spawn.Stdin.NULL))

    def close(self) -> None:
        pass


def create(_policy: TerminalPolicy, setup: Setup) -> Local:
    bash = setup.which("bash") or "/bin/bash"
    return Local(bash=bash, env=setup.environ, skill_env=setup.skill_env, scratch=setup.scratch,
                 home=setup.environ.get("HOME") or "/")
