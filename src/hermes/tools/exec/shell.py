"""The bash every backend runs around a command, so the working directory and exported variables
carry from one command to the next wherever commands run.

A foreground script restores the conversation's exports from a snapshot file inside the
environment, enters the directory, runs the command, saves the exports back (owner-only: they may
hold secrets) and prints where the command ended between two markers. A background script only
restores and enters: what a background process changes stays its own."""

import shlex
import uuid

from hermes.core.units import Seconds

_PRELUDE = ('export AI_AGENT="${AI_AGENT:-hermes-agent}" HERMES_AGENT="${HERMES_AGENT:-true}"\n'
            'export GIT_PAGER="${GIT_PAGER:-cat}" PAGER="${PAGER:-cat}"')


def snapshot_path(scratch: str) -> str:
    return f"{scratch.rstrip('/')}/hermes-snap-{uuid.uuid4().hex}.sh"


def new_marker() -> str:
    return f"__HERMES_CWD_{uuid.uuid4().hex[:12]}__"


def _restore(snap: str, cwd: str) -> list[str]:
    q = shlex.quote(snap)
    return [f"if [ -f {q} ]; then source {q} >/dev/null 2>&1 || true; fi", _PRELUDE,
            f"builtin cd -- {shlex.quote(cwd)} || exit 126"]


def _eval(command: str) -> str:
    return "eval '" + command.replace("'", "'\\''") + "'"


def foreground(command: str, cwd: str, marker: str, snap: str, *, save: bool = True) -> str:
    """*save* False: exports do not carry to the next command (the directory still does)."""
    q = shlex.quote(snap)
    keep = f"export -p > {q}.tmp 2>/dev/null && mv -f {q}.tmp {q} 2>/dev/null || rm -f {q}.tmp 2>/dev/null"
    return "\n".join((
        *_restore(snap, cwd),
        _eval(command),
        "__hermes_ec=$?",
        "umask 077",
        keep if save else ":",
        f"printf '\\n{marker}%s{marker}\\n' \"$(pwd -P)\"",
        "exit $__hermes_ec"))


def background(command: str, cwd: str, snap: str) -> str:
    return "\n".join((*_restore(snap, cwd), _eval(command)))


def split_marker(output: str, marker: str) -> tuple[str | None, str]:
    """(the directory the command ended in, the output without the marker line)."""
    last = output.rfind(marker)
    first = output.rfind(marker, max(0, last - 4096), last) if last != -1 else -1
    if first == -1 or first == last:
        return None, output
    start = output.rfind("\n", 0, first)
    end = output.find("\n", last + len(marker))
    return output[first + len(marker):last] or None, \
        output[:first if start == -1 else start] + output[len(output) if end == -1 else end + 1:]


def under_deadline(script: str, timeout: Seconds) -> str:
    """For an environment we can only reach through a client: the command ends itself at the
    deadline (`timeout` signals its process group), so a killed client does not leave it running."""
    secs = max(1, int(timeout + 0.999))
    q = shlex.quote(script)
    return (f"if command -v timeout >/dev/null 2>&1; then exec timeout -k 2 {secs} bash -c {q}; "
            f"else exec bash -c {q}; fi")


def recorded(script: str, timeout: Seconds, pidfile: str) -> str:
    """`under_deadline` for a client whose death does not reach the far side (killing `docker exec`
    or `ssh` leaves the command running there): the command's process group is written to *pidfile*
    while it runs, so `stop_recorded`, sent over another connection, can end it. A stop that lands
    before the record leaves `<pidfile>.stop`, and the command then does not start."""
    secs = max(1, int(timeout + 0.999))
    q, p = shlex.quote(script), shlex.quote(pidfile)
    return (f"if [ -e {p}.stop ]; then rm -f {p}.stop; exit 130; fi\n"
            f"if command -v timeout >/dev/null 2>&1; then timeout -k 2 {secs} bash -c {q} 0<&0 & "
            f"else bash -c {q} 0<&0 & fi\n"
            f"__hermes_pid=$!; {{ echo $__hermes_pid > {p}; }} 2>/dev/null\n"
            f"if [ -e {p}.stop ]; then kill -TERM -- -$__hermes_pid 2>/dev/null || kill -TERM $__hermes_pid; fi\n"
            f"wait $__hermes_pid; __hermes_rc=$?; rm -f {p} {p}.stop; exit $__hermes_rc")


def stop_recorded(pidfile: str) -> str:
    """End what `recorded` started: TERM to its process group, a second of grace, then KILL."""
    p = shlex.quote(pidfile)
    return (f': 2>/dev/null > {p}.stop; g=$(cat {p} 2>/dev/null); [ -n "$g" ] || exit 0; rm -f {p}.stop; '
            'kill -TERM -- "-$g" 2>/dev/null || kill -TERM "$g" 2>/dev/null || exit 0; '
            'for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 -- "-$g" 2>/dev/null || exit 0; sleep 0.1; done; '
            'kill -KILL -- "-$g" 2>/dev/null; exit 0')


def both(script: str) -> str:
    """*script* with its stderr folded into stdout, for clients that return the two apart."""
    return "{ " + script + "\n} 2>&1"


def merged(script: str, timeout: Seconds) -> str:
    """`under_deadline` with stderr folded into stdout, for clients that return the two apart."""
    return "{ " + under_deadline(script, timeout) + "\n} 2>&1"
