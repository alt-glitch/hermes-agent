"""The bash every backend runs around a command, so the working directory and exported variables
carry from one command to the next wherever commands run.

A foreground script restores the conversation's exports from a snapshot file inside the
environment, enters the directory, runs the command, saves the exports back (owner-only: they may
hold secrets) and prints where the command ended between two markers. A background script only
restores and enters: what a background process changes stays its own."""

import shlex
import uuid

_PRELUDE = ('export AI_AGENT="${AI_AGENT:-hermes-agent}" HERMES_AGENT="${HERMES_AGENT:-true}"\n'
            'export GIT_PAGER="${GIT_PAGER:-cat}" PAGER="${PAGER:-cat}"')


def snapshot_path(scratch: str) -> str:
    return f"{scratch.rstrip('/')}/hermes-snap-{uuid.uuid4().hex}.sh"


def new_marker() -> str:
    return f"__HERMES_CWD_{uuid.uuid4().hex[:12]}__"


_ENTER = "builtin cd -- {} || exit 126"   # the line that enters the command's directory (`rebase` moves it)


def _restore(snap: str, cwd: str) -> list[str]:
    q = shlex.quote(snap)
    return [f"if [ -f {q} ]; then source {q} >/dev/null 2>&1 || true; fi", _PRELUDE, _ENTER.format(shlex.quote(cwd))]


def rebase(script: str, old: str, new: str) -> str:
    """*script* (a `foreground` or `background` one entering *old*) entering *new* instead: for a backend whose
    mounts hide *old* (`TerminalSetup.rebase`). Only the script's own line changes, never the command's text."""
    lines = script.split("\n")
    try:
        at = lines.index(_ENTER.format(shlex.quote(old)))
    except ValueError:
        return script
    lines[at] = _ENTER.format(shlex.quote(new))
    return "\n".join(lines)


def _eval(command: str) -> str:
    return "eval '" + command.replace("'", "'\\''") + "'"


def foreground(command: str, cwd: str, marker: str, snap: str, *, save: bool = True,
               transient: tuple[str, ...] = ()) -> str:
    """*save* False: exports do not carry to the next command (the directory still does)."""
    q = shlex.quote(snap)
    # Grants are supplied independently on every invocation. Keep them out of
    # the export snapshot, including when a setting was changed mid-session.
    hide = "export -n " + shlex.join(transient) + " 2>/dev/null || true\n" if transient else ""
    keep = hide + f"export -p > {q}.tmp 2>/dev/null && mv -f {q}.tmp {q} 2>/dev/null || rm -f {q}.tmp 2>/dev/null"
    return "\n".join((
        *_restore(snap, cwd),
        _eval(command),
        "__hermes_ec=$?",
        "umask 077",
        keep if save else ":",
        f"printf '\\n{marker}%s{marker}\\n' \"$(pwd -P)\"",
        "exit $__hermes_ec"))


def login(snap: str, init_files: tuple[str, ...], keep_path: str, *, transient: tuple[str, ...] = ()) -> str:
    """The script run once under `bash -l` that seeds the snapshot from the user's login shell (`main`
    `init_session`, `_snapshot_bootstrap_script`): the init files sourced quietly (`_prepend_shell_init`), the
    *keep_path* directories a resetting profile dropped put back after the login PATH (#56634), then exports,
    functions (not `_private` ones) and aliases written owner-only and published whole."""
    q, tmp = shlex.quote(snap), shlex.quote(snap + ".tmp")
    sourced = [f"[ -r {shlex.quote(f)} ] && . {shlex.quote(f)} 2>/dev/null || true" for f in init_files]
    kept = [d for d in dict.fromkeys(keep_path.split(":")) if d.startswith("/")]
    restore = (f"for __hermes_p in {' '.join(shlex.quote(d) for d in kept)}; do case \":$PATH:\" in "
               '*":$__hermes_p:"*) ;; *) PATH="${PATH:+$PATH:}$__hermes_p" ;; esac; done; unset __hermes_p; '
               "export PATH") if kept else ":"
    hide = "export -n " + shlex.join(transient) + " 2>/dev/null || true" if transient else ":"
    return "\n".join((
        "set +e", *sourced, restore, hide, "umask 077",
        f"export -p > {tmp} || exit 1",
        "__hermes_fns=$(declare -F | awk '{print $3}' | grep -vE '^_[^_]') || true",
        f'[ -n "$__hermes_fns" ] && declare -f $__hermes_fns >> {tmp} 2>/dev/null || true',
        f"alias -p >> {tmp}",
        f"printf '%s\\n' 'shopt -s expand_aliases' 'set +e' 'set +u' >> {tmp}",
        f"mv -f {tmp} {q} || rm -f {tmp}"))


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


class WithoutEnd:
    """A foreground script's output read as it arrives, without the line it prints last (`foreground`: the marker
    around the directory it ended in), for a command that outlives its foreground run (yielded to the background).
    `feed` returns what may be shown now; a piece that could be the start of that line is held until it is not."""

    def __init__(self, marker: str) -> None:
        self._needle = ("\n" + marker).encode()
        self._held, self._ended = b"", False

    def feed(self, chunk: bytes) -> bytes:
        if self._ended:
            return b""
        data = self._held + chunk
        at = data.find(self._needle)
        if at != -1:
            self._held, self._ended = b"", True
            return data[:at]
        keep = next((n for n in range(min(len(data), len(self._needle) - 1), 0, -1)
                     if self._needle.startswith(data[-n:])), 0)
        self._held = data[len(data) - keep:]
        return data[:len(data) - keep]

    def end(self) -> bytes:
        """What was held when the output ended without the line (the script was killed before printing it)."""
        held, self._held = self._held, b""
        return held


def under_deadline(script: str, timeout: float) -> str:
    """For an environment we can only reach through a client: the command ends itself at the
    deadline (`timeout` signals its process group), so a killed client does not leave it running."""
    secs = max(1, int(timeout + 0.999))
    q = shlex.quote(script)
    return (f"if command -v timeout >/dev/null 2>&1; then exec timeout -k 2 {secs} bash -c {q}; "
            f"else exec bash -c {q}; fi")


def merged(script: str, timeout: float) -> str:
    """`under_deadline` with stderr folded into stdout, for clients that return the two apart."""
    return "{ " + under_deadline(script, timeout) + "\n} 2>&1"
