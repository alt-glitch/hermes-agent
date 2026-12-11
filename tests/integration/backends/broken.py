"""Deliberately broken variants of the backends, one per conformance property, chosen with
`HERMES_CONFORMANCE_BREAK=<name>`. Each must make its property's tests fail on every backend; the
runs are kept under `_refs/tmp/tools4/backends/broken/<name>.log`."""
from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import pytest

from hermes.tools.exec import _environment, _shell, _spawn
from hermes.tools.exec.backends import _base, docker, local, singularity, ssh


def _classes() -> list[type]:
    from tests.integration.backends import replay

    return [local.Local, docker.Docker, ssh.Ssh, singularity.Singularity, *replay.backend_classes()]


def _complete(mp: pytest.MonkeyPatch) -> None:
    """Output cut at 64 KiB, as a client that reads one buffer would."""
    def cut(run: Callable[..., _spawn.Finished]) -> Callable[..., _spawn.Finished]:
        def wrapped(*a: Any, **k: Any) -> _spawn.Finished:
            done = run(*a, **k)
            return _spawn.Finished(done.output[:65536], done.stderr, done.returncode, timed_out=done.timed_out,
                                   interrupted=done.interrupted)
        return wrapped
    for cls in _classes():
        mp.setattr(cls, "run", cut(cls.run))


def _stream(mp: pytest.MonkeyPatch) -> None:
    """A background job's output is held back until it exits."""
    for cls in (_base.FileJob, local.LocalJob):
        original = cls.read

        def held(self: Any, _read: Callable[[Any], bytes | None] = original) -> bytes | None:
            out = _read(self)
            buf = self.__dict__.setdefault("_held", bytearray())
            if out:
                buf += out
            if self.poll() is None:
                return b""
            if buf:
                data = bytes(buf)
                buf.clear()
                return data
            return out
        mp.setattr(cls, "read", held)


def _timeout(mp: pytest.MonkeyPatch) -> None:
    """The deadline ends only the command's own shell, not what it started."""
    original = _spawn.Child.members
    mp.setattr(_spawn.Child, "members", lambda self: [m for m in original(self) if m.pid == self.id.pid])
    recorded = _shell.recorded
    mp.setattr(_shell, "recorded", lambda script, timeout, pidfile: recorded(script, timeout, pidfile).replace(
        "timeout -k 2", "timeout --foreground -k 2").replace("kill -TERM -- -$__hermes_pid", "kill -TERM"))
    stop = _shell.stop_recorded
    mp.setattr(_shell, "stop_recorded", lambda pidfile: stop(pidfile).replace('-- "-$g"', '"$g"'))


def _interrupt(mp: pytest.MonkeyPatch) -> None:
    """The user's stop is not passed on: the command runs to its deadline."""
    for cls in _classes():
        original = cls.run

        def deaf(self: Any, script: str, *, _run: Callable[..., Any] = original, **k: Any) -> Any:
            return _run(self, script, **{**k, "stop": lambda: False})
        mp.setattr(cls, "run", deaf)


def _state(mp: pytest.MonkeyPatch) -> None:
    """Nothing carries: exports are not saved and the directory is not read back."""
    foreground = _shell.foreground
    mp.setattr(_shell, "foreground", lambda command, cwd, marker, snap, *, save=True: foreground(
        command, cwd, marker, snap, save=False))
    mp.setattr(_shell, "split_marker", lambda output, marker: (None, _cut_marker(output, marker)))


def _cut_marker(output: str, marker: str) -> str:
    return "\n".join(line for line in output.split("\n") if marker not in line).rstrip("\n") + (
        "\n" if output.endswith("\n") else "")


def _background(mp: pytest.MonkeyPatch) -> None:
    """Kill reports success and signals nothing."""
    for cls in (_base.FileJob, local.LocalJob):
        mp.setattr(cls, "kill", lambda self, grace: True)


def _files(mp: pytest.MonkeyPatch) -> None:
    """Files travel as text: bytes that are not UTF-8 are replaced."""
    for cls in _classes():
        original = cls.put
        mp.setattr(cls, "put", lambda self, data, path, _put=original: _put(
            self, data.decode("utf-8", "replace").encode(), path))


def _cleanup(mp: pytest.MonkeyPatch) -> None:
    """Close forgets the environment: no scratch removal, no backend teardown."""
    mp.setattr(_environment.Environment, "close", lambda self: None)


def _credentials(mp: pytest.MonkeyPatch) -> None:
    """The child allowlist is open and every remote client passes the whole environment on."""
    mp.setattr(_environment, "child_environ", lambda environ, passthrough=(): dict(environ))
    client = docker.Docker._client

    def forward_all(self: Any, wrapped: str, timeout: float, stop: Any, stdin: Any) -> Any:
        self._forward = tuple(self._env)
        return client(self, wrapped, timeout, stop, stdin)
    mp.setattr(docker.Docker, "_client", forward_all)
    mp.setattr(ssh.Ssh, "_ssh", lambda self, remote, timeout, stop, stdin, _o=ssh.Ssh._ssh: _o(
        _with_sendenv(self), remote, timeout, stop, stdin))
    run = _spawn.run

    def no_cleanenv(argv: Any, **k: Any) -> Any:
        return run([a for a in argv if a != "--cleanenv"], **k)
    mp.setattr(singularity._spawn, "run", no_cleanenv)


def _with_sendenv(backend: Any) -> Any:
    if "SendEnv=*" not in backend._base:
        backend._base = [backend._base[0], "-o", "SendEnv=*", *backend._base[1:]]
    return backend


VARIANTS: dict[str, Callable[[pytest.MonkeyPatch], None]] = {
    "complete": _complete, "stream": _stream, "timeout": _timeout, "interrupt": _interrupt, "state": _state,
    "background": _background, "files": _files, "cleanup": _cleanup, "credentials": _credentials}


def apply(monkeypatch: pytest.MonkeyPatch) -> None:
    name = os.environ.get("HERMES_CONFORMANCE_BREAK", "")
    if not name:
        return
    if name not in VARIANTS:
        raise KeyError(f"no broken variant {name!r}; known: {sorted(VARIANTS)}")
    VARIANTS[name](monkeypatch)
