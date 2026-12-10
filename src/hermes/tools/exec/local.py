"""Child processes on this host: each in its own session so a timeout kills the whole group, and
read through a deadline so a silent child cannot hold the caller past it.

POSIX only: the local backend in this build runs `bash`."""
from __future__ import annotations

import os
import select
import signal
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

_STDERR_KEEP = 64 * 1024
_GRACE_S = 2.0
_AFTER_EXIT_S = 0.3  # a background child (`server &`) may hold the pipe open past the shell's exit


@dataclass(frozen=True, slots=True)
class Finished:
    output: str
    returncode: int
    timed_out: bool
    interrupted: bool = False          # the caller's stop fired; the group was killed


def _never() -> bool:
    return False


def _kill_group(proc: subprocess.Popen[bytes]) -> None:
    """SIGTERM the group, then SIGKILL what is left after a grace period."""
    for sig, wait in ((signal.SIGTERM, _GRACE_S), (signal.SIGKILL, None)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def _spawn(argv: Sequence[str], cwd: str, env: Mapping[str, str], *, merge: bool) -> subprocess.Popen[bytes]:
    return subprocess.Popen(list(argv), cwd=cwd, env=dict(env), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT if merge else subprocess.PIPE, start_new_session=True)


def _pump(proc: subprocess.Popen[bytes], deadline: float, limit_lines: int | None,
          stop: Callable[[], bool] = _never) -> tuple[bytes, bytes, bool]:
    """Drain stdout (and stderr when separate) until EOF, the line bound, the deadline or *stop*;
    returns (stdout, stderr, timed_out). A bound reached kills the child like `| head` would."""
    assert proc.stdout is not None
    out_fd = proc.stdout.fileno()
    err_fd = proc.stderr.fileno() if proc.stderr is not None else None
    streams = {fd: bytearray() for fd in (out_fd, err_fd) if fd is not None}
    open_fds, exited_at, timed_out = set(streams), None, False
    while open_fds:
        now = time.monotonic()
        if now > deadline:
            timed_out = True
            break
        if stop():
            break
        if exited_at is None and proc.poll() is not None:
            exited_at = now
        if exited_at is not None and now - exited_at > _AFTER_EXIT_S:
            break
        for fd in select.select(list(open_fds), [], [], 0.05)[0]:
            chunk = os.read(fd, 65536)
            if not chunk:
                open_fds.discard(fd)
            elif fd == out_fd or len(streams[fd]) < _STDERR_KEEP:
                streams[fd] += chunk
        if limit_lines is not None and streams[out_fd].count(b"\n") >= limit_lines:
            _kill_group(proc)
            break
    return bytes(streams[out_fd]), bytes(streams.get(err_fd, b"")) if err_fd is not None else b"", timed_out


def run_shell(script: str, *, bash: str, cwd: str, env: Mapping[str, str], timeout: float,
              stop: Callable[[], bool] = _never) -> Finished:
    """`bash -c script` with stdout and stderr merged, as the terminal shows them. *stop* is polled
    while the command runs; when it answers True the process group is killed."""
    proc = _spawn([bash, "-c", script], cwd, env, merge=True)
    try:
        out, _, timed_out = _pump(proc, time.monotonic() + timeout, None, stop)
    finally:
        if proc.poll() is None:
            _kill_group(proc)
        if proc.stdout:
            proc.stdout.close()
    code = proc.wait()
    if stop():
        return Finished(out.decode("utf-8", errors="replace"), 130, False, interrupted=True)
    return Finished(out.decode("utf-8", errors="replace"), 124 if timed_out else code, timed_out)


def run_bounded(argv: Sequence[str], *, cwd: str, env: Mapping[str, str], max_lines: int, timeout: float,
                keep_stderr: bool = True) -> tuple[int, list[str], str]:
    """(exit code, first *max_lines* stdout lines, stderr): exit 0 when the bound cut the child
    short, 124 on the deadline (its partial lines kept)."""
    try:
        proc = _spawn(argv, cwd, env, merge=False)
    except OSError as exc:
        return 2, [], f"rg: {exc}"
    try:
        out, err, timed_out = _pump(proc, time.monotonic() + timeout, max_lines)
    finally:
        if proc.poll() is None:
            _kill_group(proc)
        for pipe in (proc.stdout, proc.stderr):
            if pipe:
                pipe.close()
    code = proc.wait()
    lines = out.decode("utf-8", errors="replace").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    bounded = len(lines) >= max_lines
    lines = lines[:max_lines]
    return (124 if timed_out else 0 if bounded else code), lines, err.decode("utf-8", "replace") if keep_stderr else ""
