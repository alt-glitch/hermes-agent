"""(API 1.6) Terminal backends: where the `terminal` tool, `execute_code` and the file tools run commands.

A plugin declares one in its manifest, chosen by `terminal.backend` (or `TERMINAL_ENV`) in config.yaml::

    [[backend]]
    family = "terminal"
    name = "bubblewrap"
    label = "Bubblewrap"
    summary = "Every command in a bwrap sandbox on this machine."
    factory = "provider:create"
    check = "provider:check"
    doctor = "provider:doctor"
    setup = ["Install bubblewrap (apt/dnf/pacman: bubblewrap)."]

`factory(setup: TerminalSetup, plugin) -> Backend` builds one per conversation, the first time a command runs, and
Hermes closes it when the conversation ends (or the configured backend changes), exactly as a built-in. Hermes keeps
everything around the commands: the shell state that carries the directory and exports from one command to the
next, background-process tracking, output limits, approvals and redaction. A backend only runs a bash script.

`check(plugin) -> str | None` says why the backend cannot run here (at most 2 s; Hermes then offers no terminal
rather than one on the host the backend meant to sandbox), `doctor(plugin) -> list[DoctorRow]` gives `hermes doctor`
its rows, and `setup` lines are what `hermes setup` prints after the backend is picked.

A backend on this machine need not spawn processes itself: `setup.host_shell(wrap)` is Hermes' own local shell (its
process groups, deadlines, stop and output limits) with every command's argv passed through `wrap(argv, cwd)` first,
so a sandbox is the argv prefix that boxes the command. A plugin backend is never treated as isolated from the host:
dangerous commands still ask for approval.

Errors: raise `BackendError` (the model reads the message) when the environment cannot be created or a command
cannot start; `BackendDegraded(reason, retry_hint)` when its host or daemon does not answer.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Protocol

from hermes_plugin.ids import Seconds, Workdir, seconds, workdir


class BackendError(Exception):
    """The environment cannot be created or reached, or a command cannot start; the message is shown to the
    model."""


_RETRY_HINT = ("This is an infrastructure failure, not a command failure. Verify the backend is reachable (network, "
               "service running, credentials), then retry the same command — recovery is automatic once the backend "
               "is back.")


class BackendDegraded(BackendError):
    """The backend's host or daemon does not answer (docker daemon down, ssh host unreachable)."""

    def __init__(self, reason: str, retry_hint: str = _RETRY_HINT) -> None:
        super().__init__(reason)
        self.reason, self.retry_hint = reason, retry_hint


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What the place where commands run can do."""

    isolated: bool              # cannot read or write the host's files or signal its processes
    host_files: bool            # paths mean the same as on the host (the file tools see what commands see)
    pty: bool                   # background processes may run on a pseudo-terminal
    stdin: bool                 # a background process can be written to


@dataclass(frozen=True, slots=True)
class Finished:
    """How a `run` ended. `output` is stdout (with stderr merged unless asked apart)."""

    output: bytes
    stderr: bytes
    returncode: int
    timed_out: bool = False
    interrupted: bool = False      # the caller's stop fired; the tree was killed
    bounded: bool = False          # the line bound was reached; the tree was killed (like `| head`)
    recreated: bool = False        # the environment was gone (removed or stopped out of band) and this run went to a
                                   # new or restarted one: earlier processes and unpersisted files may be lost (1.6)


@dataclass(frozen=True, slots=True)
class ExitUnseen:
    """A job's process ended where nobody could collect its exit status (it was reattached after the program that
    started it died, or its environment stopped under it)."""


EXIT_UNSEEN: Final = ExitUnseen()


class Job(Protocol):
    """A background process. `read` and `poll` never block."""

    pid: int | None
    stdin: str | None           # "pty", "pipe" or None (no input channel)
    interval: float             # how often the monitor reads it when it has no descriptor

    def fileno(self) -> int | None: ...

    def read(self) -> bytes | None:
        """Output that arrived since the last read (b"" when none); None once it is all read."""
        ...

    def poll(self) -> int | ExitUnseen | None:
        """The exit status once it has ended (`EXIT_UNSEEN` when it ended but the status cannot be had); None while
        it runs."""
        ...

    def kill(self, grace: float) -> bool:
        """End the process tree; True when it is proven gone."""
        ...

    def write(self, data: bytes) -> int: ...

    def close_stdin(self) -> None: ...

    def release(self) -> None: ...


class Backend(Protocol):
    """A place where bash scripts run."""

    name: str
    caps: Capabilities
    scratch: str                # a writable directory inside the environment (snapshots, job files)
    home: str                   # where `~` and a relative default cwd point inside the environment

    def run(self, script: str, *, cwd: Workdir, timeout: Seconds, stop: Callable[[], bool],
            stdin: bytes | None = None) -> Finished:
        """Run a bash script to its end or the deadline; stdout and stderr merged."""
        ...

    def start(self, script: str, *, cwd: Workdir, pty: bool) -> Job:
        """Start a background process, or raise `BackendError` saying why this backend cannot keep one."""
        ...

    def close(self) -> None:
        """Tear down what this backend started."""
        ...


type Wrap = Callable[[list[str], str], list[str]]
"""`wrap(argv, cwd) -> argv`: the command line that runs *argv* (`[bash, "-c", script]`) starting in *cwd*."""


@dataclass(frozen=True, slots=True)
class TerminalSetup:
    """What a terminal backend's factory is handed, read-only: the conversation, the `terminal.*` settings as
    written, and the folders Hermes keeps for it."""

    home: Path                      # HERMES_HOME of the profile
    profile: str
    conversation: str               # the session id
    key: str                        # stable while this conversation's environment is re-created (a private dir's name)
    host_cwd: str                   # the conversation's directory on this host
    configured_cwd: str             # `terminal.cwd` as written ("" when unset; placeholders kept)
    home_mode: str                  # `terminal.home_mode` ("" when unset)
    timeout: float                  # `terminal.timeout`, seconds
    sandbox_dir: str                # `terminal.sandbox_dir` (default `<home>/sandboxes`): per-environment state
    user_home: str                  # the real home directory of the user Hermes runs as
    scratch_dir: str                # the scratch directory the system prompt names and TMPDIR points at
    staging_dirs: tuple[str, ...]   # where Hermes stages chat inputs (attachments, images, composer pastes)
    write_denied: tuple[str, ...]           # Hermes' file-safety paths: credential files never written
    write_denied_prefixes: tuple[str, ...]  # ... and directories whose contents are never written
    environ: Mapping[str, str] = field(repr=False)  # the child environment (after `terminal.env_passthrough`)
    which: Callable[[str], str | None] = field(repr=False)
    host_shell: Callable[[Wrap], Backend] = field(repr=False)
    """Hermes' local shell on this host with every command line passed through *wrap* first."""
    rebase: Callable[[str, str, str], str] = field(repr=False)
    """`rebase(script, old, new)`: a script Hermes handed `run`/`start` (which enters the tracked directory *old*
    first) entering *new* instead, for a directory the backend's mounts hide."""


@dataclass(frozen=True, slots=True)
class DoctorRow:
    """One line of `hermes doctor`: a check, whether it passed, and the detail shown after it."""

    ok: bool
    label: str
    detail: str = ""


__all__ = ["EXIT_UNSEEN", "Backend", "BackendDegraded", "BackendError", "Capabilities", "DoctorRow", "ExitUnseen",
           "Finished", "Job", "Seconds", "TerminalSetup", "Workdir", "Wrap", "seconds", "workdir"]
