"""terminal: run one foreground shell command on this host in the conversation's directory.

The session's `cd` and exported variables carry to the next command (the directory in
`ctx.state.extra`, the exports in an owner-only snapshot file the next command sources). Output is
shaped by `output` (redaction before the cut: a cut through a secret leaves a fragment no rule
recognises). Background processes and PTYs are not in this build."""
from __future__ import annotations

import os
import re
import shlex
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.core import platform
from hermes.core.paths import expand_user
from hermes.core.scalars import parse_bool, parse_int
from hermes.tools.exec import _hints as hints
from hermes.tools.exec import _output as output
from hermes.tools.exec.local import run_shell
from hermes.tools.files.paths import dumps, error
from hermes.tools.types import Mutation, ToolContext

FOREGROUND_MAX_TIMEOUT = 600
_CWD_KEY, _SNAP_KEY = "terminal.cwd", "terminal.snapshot"
_TRAILING_AMP = re.compile(r"\s&\s*(?:#.*)?$")
_WORKDIR_SAFE = frozenset("/\\:_-.~ +@=,")


def _error_json(message: str, *, exit_code: int = -1, status: str | None = None, **extra: Any) -> str:
    body: dict[str, Any] = {"output": "", "exit_code": exit_code, "error": message}
    if status is not None:
        body["status"] = status
    return dumps({**body, **extra})


def _unavailable(what: str) -> str:
    return _error_json(f"{what} is not available in this build: only foreground commands run. Re-run the command "
                       "in the foreground (background=false), or split it into steps that finish.", status="error")


def _usable(path: str) -> bool:
    return os.path.isdir(path) and os.access(path, os.X_OK)


def _start_dir(ctx: ToolContext, workdir: str | None) -> tuple[str, dict[str, str] | None]:
    """Where the command starts, and the fallback note when the session's directory is gone (only an
    inherited directory falls back; a named `workdir` is refused by the caller)."""
    wanted = ctx.state.extra.get(_CWD_KEY) or str(ctx.cwd)
    if workdir:
        return os.path.join(wanted, expand_user(workdir, ctx.environ)), None
    used = wanted
    while used and not _usable(used):
        parent = os.path.dirname(used)
        used = "" if parent == used else parent
    used = used or str(ctx.cwd)
    return used, None if used == wanted else {"requested": wanted, "used": used}


def _snapshot(ctx: ToolContext) -> str:
    """This conversation's export snapshot path (the file appears after its first command)."""
    if _SNAP_KEY not in ctx.state.extra:
        base = ctx.environ.get("TMPDIR") or str(ctx.home.mkdir("cache", "terminal"))
        ctx.state.extra[_SNAP_KEY] = os.path.join(base, f"hermes-snap-{uuid.uuid4().hex}.sh")
    return ctx.state.extra[_SNAP_KEY]


def _script(command: str, cwd: str, marker: str, snap: str) -> str:
    """Restore the exports, advertise the harness, keep pagers from waiting, run in *cwd*, save the
    exports (owner-only: they may hold secrets) and report where the command ended."""
    q = shlex.quote(snap)
    return "\n".join((
        f"if [ -f {q} ]; then source {q} >/dev/null 2>&1 || true; fi",
        'export AI_AGENT="${AI_AGENT:-hermes-agent}" HERMES_AGENT="${HERMES_AGENT:-true}"',
        'export GIT_PAGER="${GIT_PAGER:-cat}" PAGER="${PAGER:-cat}"',
        f"builtin cd -- {shlex.quote(cwd)} || exit 126",
        "eval '" + command.replace("'", "'\\''") + "'",
        "__hermes_ec=$?",
        "umask 077",
        f"export -p > {q}.tmp 2>/dev/null && mv -f {q}.tmp {q} 2>/dev/null || rm -f {q}.tmp 2>/dev/null",
        f"printf '\\n{marker}%s{marker}\\n' \"$(pwd -P)\"",
        "exit $__hermes_ec"))


def _split_marker(output: str, marker: str) -> tuple[str | None, str]:
    last = output.rfind(marker)
    first = output.rfind(marker, max(0, last - 4096), last) if last != -1 else -1
    if first == -1 or first == last:
        return None, output
    start = output.rfind("\n", 0, first)
    end = output.find("\n", last + len(marker))
    return output[first + len(marker):last] or None, \
        output[:first if start == -1 else start] + output[len(output) if end == -1 else end + 1:]


def _refusal(args: Mapping[str, Any]) -> str | None:
    """Calls the foreground terminal refuses, and what this build cannot run."""
    if "command" not in args and "code" in args:
        return error("terminal received a 'code' parameter, but it requires a shell command in 'command'. Use "
                     "execute_code(code=...) for Python; for shell, retry as terminal(command=...).")
    heartbeat = args.get("heartbeat") or 0
    if not isinstance(heartbeat, int) or isinstance(heartbeat, bool) or heartbeat < 0:
        return error("heartbeat must be a whole number of seconds (0 disables; positive values are clamped to min 60).")
    if args.get("background"):
        return _unavailable("background=true")
    if args.get("notify") or args.get("watch_patterns") or args.get("notify_on_complete"):
        return error("notify only applies to background commands (foreground results return directly). Either drop "
                     "it, or run as terminal(command=..., background=true, notify=...).")
    if args.get("pty"):
        return _unavailable("pty=true")
    if args.get("persist_on_release"):
        return error("persist_on_release only applies to background commands (a foreground process is awaited "
                     "inline and has nothing to persist). Retry as terminal(command=..., background=true, "
                     "persist_on_release=true).")
    command = args.get("command")
    if not isinstance(command, str):
        return _error_json(f"Invalid command: expected string, got {type(command).__name__}", status="error")
    timeout = args.get("timeout")
    if timeout is not None and timeout <= 0:
        return error(f"timeout must be a positive number of seconds (got {timeout}).")
    if (timeout and timeout > FOREGROUND_MAX_TIMEOUT) or _TRAILING_AMP.search(command):
        return _unavailable("A background process (a trailing `&` or a timeout over 600s)")
    return _workdir_refusal(args.get("workdir"))


def _workdir_refusal(workdir: Any) -> str | None:
    for ch in workdir or "":
        if not (ch.isalnum() or ch in _WORKDIR_SAFE) or ord(ch) < 32 or ord(ch) == 127:
            return _error_json(f"Blocked: workdir contains disallowed character {ch!r}. Use a simple filesystem path "
                               "without shell metacharacters.", status="blocked")
    return None


def _before(args: Mapping[str, Any], ctx: ToolContext) -> None:
    """The conversation's watch (checkpoints) sees every command before it runs, where it would run;
    the watch decides which commands change files."""
    command, workdir = args.get("command"), args.get("workdir") or None
    if ctx.mutations is not None and isinstance(command, str) and isinstance(workdir, str | None):
        ctx.mutations.before(Mutation("terminal", Path(_start_dir(ctx, workdir)[0]), command))


def terminal(args: Mapping[str, Any], ctx: ToolContext) -> str:
    _before(args, ctx)
    if refused := _refusal(args):
        return refused
    command, workdir = args["command"], args.get("workdir") or None
    cwd, fallback = _start_dir(ctx, workdir)
    if workdir and not _usable(cwd):
        return _error_json(f"workdir {workdir} does not exist or is not accessible; the command did not run. "
                           "Create it first or pass an existing directory.", exit_code=126, status="error")
    timeout = args.get("timeout") or parse_int(ctx.config.get("terminal.timeout"), 180)
    bash = platform.which("bash", platform.Search.for_child(ctx.environ, parent=ctx.environ), cwd=cwd) or "/bin/bash"
    marker = f"__HERMES_CWD_{uuid.uuid4().hex[:12]}__"
    done = run_shell(_script(command, cwd, marker, _snapshot(ctx)), bash=bash, cwd=cwd, env=ctx.environ,
                     timeout=timeout, stop=lambda: ctx.cancel.is_set)
    ended, raw = _split_marker(done.output, marker)
    if ended and not workdir:
        ctx.state.extra[_CWD_KEY] = ended
    limit = parse_int(ctx.config.get("tool_output.max_bytes"), 50_000)
    note = ("\n[Command interrupted]" if done.interrupted
            else f"\n[Command timed out after {timeout}s]" if done.timed_out else "")
    seen = output.shown(raw, command, note, ctx,
                        limit=limit, enabled=parse_bool(ctx.config.get("security.redact_secrets"), True))
    return dumps(_result(command, cwd, done.returncode, seen, ended, fallback))


def _result(command: str, cwd: str, code: int, seen: output.Shown, ended: str | None,
            fallback: dict[str, str] | None) -> dict[str, Any]:
    """output, exit_code, error, then the optional fields, in the order the model has always seen."""
    result: dict[str, Any] = {"output": seen.text, "exit_code": code, "error": None}
    if ended and os.path.realpath(ended) != os.path.realpath(cwd):
        result["cwd"] = ended
    if fallback:
        result["cwd_fallback"] = (
            f"Working directory {fallback['requested']} no longer exists or is not accessible; this command ran in "
            f"{fallback['used']} instead, so relative paths resolved there. Check where you are before anything "
            "destructive and `cd` to the intended directory explicitly.")
    if seen.spill_path:
        result["output_total_chars"] = seen.total_chars
        result["full_output_path"] = seen.spill_path
        result["truncation_note"] = (
            f"Output exceeded the capture window (head+tail shown). Full output ({seen.total_chars:,} chars) saved "
            f"to {seen.spill_path} — search it with search_files or page it with read_file instead of re-running "
            "the command.")
    meaning = output.exit_meaning(command, code)
    if meaning:
        result["exit_code_meaning"] = meaning
    if code and not meaning and (hint := hints.failure(code, seen.text)):
        result["hint"] = hint
    return result
