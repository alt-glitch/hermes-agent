"""local: bash on this host, each command a child in its own session (see `_spawn`)."""

import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.proc import ProcessId, Verdict, verdict
from hermes.core.units import Seconds
from hermes.tools.exec import spawn
from hermes.tools.exec.backends.contract import EXIT_UNSEEN, Capabilities, ExitUnseen, Yielded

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

    @property
    def tree(self) -> spawn.Tree:
        return self._child.tree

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


def still_running(leader: ProcessId) -> bool:
    """Whether the recorded incarnation may still run (`main`'s rule for a recovered pid, 7550800d8b): provably it,
    or something runs under the pid and nothing proves it is another process (an unreadable start time is not proof
    the pid was reused). Gone, or a start time that positively differs, is not."""
    judged = verdict(leader)
    return judged is Verdict.SAME or (judged is Verdict.UNKNOWN and ProcessId.read(leader.pid) is not None)


class ReattachedJob:
    """A process tree on this host that another program started and left running when it died, taken over by tree
    identity: it can be watched (is its leader still that incarnation?) and ended, but its output went to the dead
    program and its exit status can no longer be collected (`EXIT_UNSEEN`)."""

    interval = 1.0
    stdin = None

    def __init__(self, tree: spawn.Tree) -> None:
        self._tree = tree
        self.pid: int | None = tree.leader.pid

    @property
    def tree(self) -> spawn.Tree:
        return self._tree

    def fileno(self) -> int | None:
        return None

    def read(self) -> bytes | None:
        return None

    def poll(self) -> ExitUnseen | None:
        return None if still_running(self._tree.leader) else EXIT_UNSEEN

    def kill(self, grace: float) -> bool:
        return self._tree.kill(grace)

    def write(self, data: bytes) -> int:
        raise BrokenPipeError("a reattached process has no stdin")

    def close_stdin(self) -> None:
        raise BrokenPipeError("a reattached process has no stdin")

    def release(self) -> None:
        pass


class Local:
    name = "local"
    caps = CAPS

    def __init__(self, *, bash: str, env: Mapping[str, str], skill_env: Mapping[str, str],
                 scratch: str, home: str, wrap: Wrap | None = None) -> None:
        self._skill_env = skill_env
        self._bash, self._env, self.scratch, self.home = bash, dict(env), scratch, home
        self._wrap = wrap   # a plugin backend's box around each command line (`TerminalSetup.host_shell`)

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> spawn.Finished:
        here = cwd if os.path.isdir(cwd) else "/"
        argv = [self._bash, "-c", script]
        return spawn.run(argv if self._wrap is None else self._wrap(argv, here), cwd=here,
                         env={**self._env, **self._skill_env}, timeout=timeout, stop=stop, stdin=stdin)

    def run_or_yield(self, script: str, place: Path, timeout: Seconds, *, stop: Callable[[], bool],
                     hand_off: Callable[[], bool], stdin: bytes | None = None) -> spawn.Finished | Yielded:
        child = spawn.spawn([self._bash, "-c", script], cwd=str(place) if place.is_dir() else "/",
                            env={**self._env, **self._skill_env},
                            stdin=spawn.Stdin.NULL if stdin is None else spawn.Stdin.PIPE)
        ran = spawn.wait_or_hand(child, timeout, stop=stop, hand_off=hand_off, feed=stdin or b"")
        return Yielded(LocalJob(ran.child), ran.output) if isinstance(ran, spawn.Handed) else ran

    def start(self, script: str, *, cwd: str, pty: bool) -> LocalJob:
        env = {**self._env, **self._skill_env, "PYTHONUNBUFFERED": "1"}
        if pty:
            env.setdefault("GIT_PAGER", "cat")
            env.setdefault("PAGER", "cat")
        here = cwd if os.path.isdir(cwd) else "/"
        argv = [self._bash, "-c", script]
        return LocalJob(spawn.spawn(argv if self._wrap is None else self._wrap(argv, here), cwd=here, env=env,
                                    stdin=spawn.Stdin.PTY if pty else spawn.Stdin.NULL))

    def close(self) -> None:
        pass


def create(_policy: TerminalPolicy, setup: Setup) -> Local:
    bash = setup.which("bash") or "/bin/bash"
    return Local(bash=bash, env=setup.environ, skill_env=setup.skill_env, scratch=setup.scratch,
                 home=setup.environ.get("HOME") or "/")
