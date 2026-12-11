"""Running a job's script: the pre-run data collector, the whole job (`no_agent`), or a monitor source.

What `main` promises (`cron/scheduler_script.py`; security history 931624feda, 878b1d3d33, da7253215d):

- the script is a file under `<home>/scripts/`; a relative name is joined there, an absolute or `~`
  path is accepted only if it resolves there, and `..`, a symlink out, or a NUL byte is refused;
- the interpreter is chosen by extension (`.sh`/`.bash` run under bash; anything else under Python:
  the job's `interpreter` when set, else Hermes's own), never by the shebang, never through a shell;
- it runs in the job's `workdir`, else the script's own folder, in its own process group, with an
  environment built from an allowlist (no provider or bot credential reaches it unless granted in
  `terminal.env_passthrough`), and is killed with its whole group at the timeout
  (`HERMES_CRON_SCRIPT_TIMEOUT`, then `cron.script_timeout_seconds`, then an hour) or when the run
  is cancelled;
- its output is stripped and redacted before anything else sees it.

The result is typed: `Ran(output)` or `Failed(why, text, diagnostic)`. `text` is `main`'s runner
text (for the run document and the log); only `summary()` and `notice()` may leave the host, and
they never carry captured output (a crashed script's traceback carries its own command line,
credentials included: `main` a7702ffd76, 6b6db4ae75).
"""

import contextlib
import enum
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from hermes.core.ids import JobId
from hermes.core.redact import Redactor

DEFAULT_TIMEOUT = 3600
_PYTHON_NAME = re.compile(r"python(\d+(\.\d+)*)?(\.exe)?", re.IGNORECASE)
_SCRIPT_NAME = re.compile(r"(?:(?:[A-Za-z]:)?[\w.~+\\/-]*[\\/])?[\w.+-]+\.(?:py|sh|bash)")


class Why(enum.StrEnum):
    BLOCKED = "blocked"            # the path is not one cron may run
    NOT_FOUND = "not_found"
    NOT_A_FILE = "not_a_file"
    INTERPRETER = "interpreter"    # the job's `interpreter` is unusable, or bash is missing
    EXIT = "exit"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    ERROR = "error"                # it could not be started


@dataclass(frozen=True, slots=True)
class Ran:
    output: str


@dataclass(frozen=True, slots=True)
class Failed:
    why: Why
    text: str                      # `main`'s runner text: for the run document and the log only
    diagnostic: str = ""           # a fixed line that names the cause without captured output

    def summary(self) -> str:
        """One line that may reach the model (and through its reply, the chat)."""
        if self.diagnostic:
            return self.diagnostic
        head = re.match(r"(Script exited with code -?\d+|Script timed out after \d+s|Script cancelled)", self.text)
        return head.group(1) if head else "The script did not finish successfully."

    def notice(self, job_name: str, job_id: JobId, shown_folder: str) -> str:
        """`main`'s chat notice for a run that failed before any model was called."""
        if self.why is Why.TIMEOUT:
            return (f"⚠️ Cron '{job_name}' failed: its script timed out. No model was invoked. Check the script's "
                    f"output under {shown_folder} or `hermes cron runs {job_id}`, then run it again with "
                    f"`hermes cron run {job_id}`.")
        detail = self.diagnostic.strip()
        if detail and detail[-1] not in ".!?":
            detail += "."
        head = (f"⚠️ Cron '{job_name}' failed: {detail} No model was invoked." if detail else
                f"⚠️ Cron '{job_name}' failed: its script or monitor source did not finish successfully. "
                "No model was invoked.")
        return (f"{head} The captured output is in {shown_folder} (`hermes cron runs {job_id}`) and may contain "
                "credentials the script printed — read it there, then fix the script or source and retry with "
                f"`hermes cron run {job_id}` (or pause it: `hermes cron pause {job_id}`).")


type Result = Ran | Failed


@dataclass(frozen=True, slots=True)
class Runner:
    """How this profile runs scripts: where they live, the child environment, the limits."""

    scripts: Path                  # `<home>/scripts`
    environ: Mapping[str, str]     # the child environment, already built from the allowlist
    timeout: int = DEFAULT_TIMEOUT
    python: str = sys.executable
    redactor: Redactor = field(default_factory=Redactor)

    def run(self, name: str, workdir: str | None = None, interpreter: str | None = None,
            cancel: threading.Event | None = None) -> Result:
        found = self.locate(name)
        if isinstance(found, Failed):
            return found
        argv = self.argv(found, interpreter)
        if isinstance(argv, Failed):
            return argv
        cwd = Path(workdir) if workdir and Path(workdir).is_dir() else found.parent
        return self._spawn(argv, cwd, found, cancel)

    def locate(self, name: str) -> Path | Failed:
        """The script file *name* names, inside the scripts folder, or why not."""
        self.scripts.mkdir(parents=True, exist_ok=True)
        root = self.scripts.resolve()
        if "\x00" in name:
            return Failed(Why.BLOCKED, f"Blocked: script path contains a NUL byte: {name!r}")
        try:
            raw = Path(name).expanduser()
            path = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
        except (ValueError, RuntimeError, OSError):
            return Failed(Why.BLOCKED, f"Blocked: script path is not a valid filesystem path: {name!r}")
        if not path.is_relative_to(root):
            return Failed(Why.BLOCKED,
                          f"Blocked: script path resolves outside the scripts directory ({root}): {name!r}")
        try:
            exists = path.exists()
        except OSError:   # a script body pasted as the name is too long to be a path
            exists = False
        if not exists:
            return Failed(Why.NOT_FOUND, f"Script not found: {path}. Cron scripts are looked up only in this profile's "
                          f"folder ({root}); if the job was copied from another profile, copy the script there too, "
                          "or edit the job with `hermes cron edit`.", _path_line("Script not found", str(path)))
        if not path.is_file():
            return Failed(Why.NOT_A_FILE, f"Script path is not a file: {path}",
                          _path_line("Script path is not a file", str(path)))
        return path

    def argv(self, path: Path, interpreter: str | None) -> list[str] | Failed:
        if path.suffix.lower() in (".sh", ".bash"):
            bash = shutil.which("bash", path=self.environ.get("PATH")) or (
                "/bin/bash" if os.path.isfile("/bin/bash") else None)
            if bash is None:
                return Failed(Why.INTERPRETER, f"Cannot run .sh/.bash script {path.name!r}: bash not found on PATH. On "
                              "Windows, install Git for Windows (which ships Git Bash) or rewrite the script as Python "
                              "(.py).")
            return [bash, str(path)]
        if interpreter:
            python = _interpreter(interpreter)
            return python if isinstance(python, Failed) else [python, str(path)]
        return [self.python, str(path)]

    def _spawn(self, argv: Sequence[str], cwd: Path, path: Path, cancel: threading.Event | None) -> Result:
        try:
            child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, errors="replace", cwd=cwd, env=dict(self.environ),
                                     start_new_session=True)
        except OSError as error:
            return Failed(Why.ERROR, f"Script execution failed: {error}")
        deadline = time.monotonic() + self.timeout
        while True:
            if cancel is not None and cancel.is_set():
                _kill_group(child)
                return Failed(Why.CANCELLED, "Script cancelled: the run was cancelled")
            left = deadline - time.monotonic()
            if left <= 0:
                _kill_group(child)
                return Failed(Why.TIMEOUT, f"Script timed out after {self.timeout}s: {path}")
            try:
                out, err = child.communicate(timeout=min(0.1, left))
                break
            except subprocess.TimeoutExpired:
                continue
        stdout = self.redactor.redact((out or "").strip())
        stderr = self.redactor.redact((err or "").strip())
        if child.returncode != 0:
            parts = [f"Script exited with code {child.returncode}", *([f"stderr:\n{stderr}"] if stderr else []),
                     *([f"stdout:\n{stdout}"] if stdout else [])]
            text = "\n".join(parts)
            return Failed(Why.EXIT, text)
        return Ran(str(stdout))


def _path_line(cause: str, value: str) -> str:
    """The cause always; the path only when it reads as a script name (a pasted secret never does)."""
    return f"{cause}: {value}" if len(value) <= 200 and _SCRIPT_NAME.fullmatch(value) else cause


def _interpreter(raw: str) -> str | Failed:
    """The job's Python: an absolute or `~` path to an executable whose name is a Python (bare names
    change meaning with PATH; `pythonw` discards output)."""
    raw = raw.strip()
    try:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            return Failed(Why.INTERPRETER, f"Interpreter must be an absolute or ~-prefixed path (got {raw!r}). Bare "
                          "names like 'python3' are not stable across PATH changes.")
        mode = path.stat().st_mode
        names = {path.name.lower(), path.resolve().name.lower()}
    except FileNotFoundError:
        return Failed(Why.INTERPRETER, f"Interpreter not found: {raw}", "Interpreter not found")
    except (RuntimeError, OSError) as error:
        return Failed(Why.INTERPRETER, f"Unable to resolve interpreter path {raw!r}: {error}")
    if not path.is_file():
        return Failed(Why.INTERPRETER, f"Interpreter path is not a file: {path}", "Interpreter path is not a file")
    if os.name == "posix" and not mode & 0o111:
        return Failed(Why.INTERPRETER, f"Interpreter is not executable: {path}", "Interpreter is not executable")
    if not all(_PYTHON_NAME.fullmatch(n) and not n.startswith("pythonw") for n in names):
        return Failed(Why.INTERPRETER, "Interpreter must be a Python executable (python, python3, python3.12, ...): "
                      f"{path}")
    return str(path)


def _kill_group(child: subprocess.Popen[str]) -> None:
    """The script and everything it started in its group; then its pipes are drained."""
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        child.kill()
    with contextlib.suppress(subprocess.TimeoutExpired, ValueError, OSError):
        child.communicate(timeout=5)


def wakes(output: str) -> bool:
    """The wake gate (`main` e017131403): a last non-empty line that is a JSON object with
    `"wakeAgent": false` skips the model; anything else wakes it."""
    lines = [line for line in output.splitlines() if line.strip()]
    if not lines:
        return True
    try:
        gate = json.loads(lines[-1])
    except ValueError:
        return True
    return not isinstance(gate, dict) or gate.get("wakeAgent", True) is not False


def timeout(environ: Mapping[str, str], configured: object) -> int:
    """`HERMES_CRON_SCRIPT_TIMEOUT`, then `cron.script_timeout_seconds`, then an hour; each a
    positive number of seconds (a fraction is cut), anything else skipped."""
    for value in (environ.get("HERMES_CRON_SCRIPT_TIMEOUT"), configured):
        try:
            seconds = int(float(value)) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else 0
        except (ValueError, OverflowError):
            seconds = 0
        if seconds > 0:
            return seconds
    return DEFAULT_TIMEOUT
