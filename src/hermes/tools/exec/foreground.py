"""Bounded child runs on this host for the other tool families (ripgrep, git, node), through the one
spawn primitive: own session, deadline reads, the whole tree killed at the bound or the deadline."""

from collections.abc import Mapping, Sequence

from hermes.core.units import Seconds
from hermes.tools.exec import spawn


def run_bounded(argv: Sequence[str], *, cwd: str, env: Mapping[str, str], max_lines: int, timeout: Seconds,
                keep_stderr: bool = True) -> tuple[int, list[str], str]:
    """(exit code, first *max_lines* stdout lines, stderr): exit 0 when the bound cut the child
    short, 124 on the deadline (its partial lines kept)."""
    try:
        done = spawn.run(argv, cwd=cwd, env=env, timeout=timeout, merge=False, max_lines=max_lines)
    except OSError as exc:
        return 2, [], f"rg: {exc}"
    lines = done.output.decode("utf-8", errors="replace").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return done.returncode, lines[:max_lines], done.stderr.decode("utf-8", "replace") if keep_stderr else ""


def run_text(argv: Sequence[str], *, cwd: str, env: Mapping[str, str], timeout: Seconds,
             stdin: bytes | None = None, merge: bool = True) -> tuple[int, str, str, bool]:
    """(exit code, stdout, stderr, timed out) of a short helper run. Raises `OSError` when the
    program cannot start."""
    done = spawn.run(argv, cwd=cwd, env=env, timeout=timeout, stdin=stdin, merge=merge)
    return (done.returncode, done.output.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace"),
            done.timed_out)
