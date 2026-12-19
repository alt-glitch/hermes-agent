"""terminal: run one shell command in the conversation's environment, in the foreground or as a
tracked background process.

The conversation's `cd` and exported variables carry to the next command on every backend (the
shared wrapper in `shell`). Output is shaped by `output` (redaction before the cut). A trailing `&`
runs the command in the background; a foreground timeout over the cap starts it in the background
with notify on; a command that detaches itself or starts a server is refused with the call to make.
Results keep `main`'s keys, order and wording."""

import os
import shlex
import time
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any

from hermes.core import units
from hermes.core.paths import expand_user
from hermes.core.scalars import parse_bool, parse_int
from hermes.tools.exec import environment, guards, shell, spawn, sudo, sudo_askpass
from hermes.tools.exec import hints as hints
from hermes.tools.exec import output as output
from hermes.tools.exec.backends.contract import (
    BackendDegraded,
    BackendError,
    BackendMissing,
    ExitUnseen,
    Job,
    Yielded,
    Yielding,
)
from hermes.tools.exec.policy import PolicyError, TerminalPolicy, policy
from hermes.tools.exec.processes import Launch
from hermes.tools.files.paths import dumps, error
from hermes.tools.registry.types import Mutation, ToolContext

_WORKDIR_SAFE = frozenset("/\\:_-.~ +@=,")
SILENT_HINT = (
    "background=true without notify_on_complete=true means this process runs SILENTLY — you will not be told when "
    "it exits. If this is a bounded task (test suite, build, CI poller, deploy, anything with a defined end), you "
    "almost certainly wanted notify_on_complete=true so the system pings you on exit. Re-launch with "
    "notify_on_complete=true, or call process_manage(action='poll') / process_manage(action='wait') yourself to learn "
    "the outcome. Only ignore this hint for genuine long-lived processes that never exit (servers, watchers, daemons).")
CI_POLLER_HINT = (
    "This looks like a homebrewed CI poller built from `gh pr view --json statusCheckRollup` and/or `gh pr checks | "
    "jq`. That shape has burned us repeatedly in hermes-agent dev work (PRs #31329, #31448, #31695, #31709, #31745, "
    "#32264, #33131) — stdout buffering kills output capture, jq null-key edge cases silently exit the loop, "
    "conclusion-vs-status field confusion exits early with bogus all-green verdicts, TTY-only summary banners never "
    "appear when piped. Use the canonical snippets in the green-ci-policy skill instead: the exit-code-driven `gh pr "
    "checks $PR >/dev/null` (rc 0 = green, 8 = pending, else fail) for exit-on-first-fail behavior, or the column-2 "
    "awk-on-tabs poller (`awk -F\"\\t\" \"$2==\\\"pending\\\"\"`) for sharded matrices. Load "
    "skill_view(name='github/hermes-agent-dev', file_path='references/green-ci-policy.md') for the verbatim "
    "snippets. If you must roll a custom loop with rich structured output, write each tick to a known file (`tee -a "
    "$TMPDIR/ci.log`) and rely on `process_manage(action='log')` to read THAT file — do not rely on "
    "background-process stdout capture for line-buffered shell loops.")
AUTO_BACKGROUND_NOTE = (
    "Ran in the background (the trailing & was converted to background=true; Hermes tracks the process). Do NOT "
    "re-run it. Use process_manage (poll/log/wait/kill, session_id above) to check it.")
ASYNC_UNSUPPORTED_NOTE = (
    "notify_on_complete / watch_patterns are not available in this session — it cannot receive an async completion "
    "after the turn ends (a one-shot runner such as `hermes -z`, a /bg background task, a cron job, a Kanban worker, "
    "a hosted agent, or a stateless HTTP endpoint). The process is running in the background; retrieve its result "
    "with process_manage(action='poll') or process_manage(action='wait').")
PTY_DISABLED_NOTE = (
    "PTY disabled for this command because it expects piped stdin/EOF (for example gh auth login --with-token). For "
    "local background processes, call process_manage(action='close') after writing so it receives EOF.")
PROMOTED_NOTE = (
    "Requested foreground timeout {requested}s exceeds the {cap}s cap, so this command was started as a tracked "
    "background process with notify_on_complete=true instead of being refused. Do NOT re-run it. Its completion "
    "(exit code + output tail) arrives as a notification; poll with process_manage(action=\"poll\", session_id=...) "
    "if you need it sooner.")
PROMOTED_NOTE_POLL_ONLY = (
    "Requested foreground timeout {requested}s exceeds the {cap}s cap, so this command was started as a tracked "
    "background process instead of being refused. Do NOT re-run it. This session cannot receive completion "
    "notifications, so poll it with process_manage(action=\"poll\", session_id=...) until it exits.")
YIELDED_NOTE = ("The user sent a message while this command was running, so it was moved to the background WITHOUT "
                "being killed and is still running. You will be notified when it exits (notify_on_complete). Read the "
                "user's message and respond to it now; use process_manage(action='poll'|'wait'|'log', session_id=...) "
                "to check on this command.")
# Harness item 53 (opt-in, `terminal.background_on_timeout`; `main` always cuts the command at its timeout).
TIMED_OUT_NOTE = ("This command was still running at its {timeout}s timeout, so it was moved to the background WITHOUT "
                  "being killed (terminal.background_on_timeout) and is still running. You will be notified when it "
                  "exits (notify_on_complete); use process_manage(action='poll'|'wait'|'log', session_id=...) to check "
                  "on it, or process_manage(action='kill', ...) to stop it.")
WATCH_CONFLICT = ("watch_patterns ignored because notify_on_complete=True; these two flags produce duplicate "
                  "notifications when combined")
HEARTBEAT_IGNORED = "heartbeat needs notify=true delivery, which this session cannot receive"


@dataclass(frozen=True, slots=True)
class Request:
    command: str
    background: bool
    timeout: int | None
    workdir: str | None
    pty: bool
    notify: bool
    watch: tuple[str, ...]
    heartbeat: int
    persist: bool


def _error_json(message: str, *, exit_code: int = -1, status: str | None = None, **extra: Any) -> str:
    body: dict[str, Any] = {"output": "", "exit_code": exit_code, "error": message}
    if status is not None:
        body["status"] = status
    return dumps({**body, **extra})


def _parse(args: Mapping[str, Any]) -> Request | str:
    """The call as a `Request`, or the refusal `main` gives for it (in `main`'s order)."""
    if "command" not in args and "code" in args:
        return error("terminal received a 'code' parameter, but it requires a shell command in 'command'. Use "
                     "execute_code(code=...) for Python; for shell, retry as terminal(command=...).")
    notify, notify_on_complete = args.get("notify"), args.get("notify_on_complete", False)
    watch, heartbeat, background = args.get("watch_patterns"), args.get("heartbeat") or 0, bool(args.get("background"))
    if not isinstance(heartbeat, int) or isinstance(heartbeat, bool) or heartbeat < 0:
        return error("heartbeat must be a whole number of seconds (0 disables; positive values are clamped to min 60).")
    if not background:
        if notify or watch or notify_on_complete:
            return error("notify only applies to background commands (foreground results return directly). Either "
                         "drop it, or run as terminal(command=..., background=true, notify=...).")
        heartbeat = 0
        if args.get("pty"):
            return error("pty requires background=true (a PTY session is interacted with via "
                         "process_manage(action='write'/'submit'), which needs a tracked background process). Retry "
                         "as terminal(command=..., background=true, pty=true).")
        if args.get("persist_on_release"):
            return error("persist_on_release only applies to background commands (a foreground process is awaited "
                         "inline and has nothing to persist). Retry as terminal(command=..., background=true, "
                         "persist_on_release=true).")
    if notify is not None:
        if isinstance(notify, bool):
            notify_on_complete, watch = notify, None
        elif isinstance(notify, list):
            notify_on_complete, watch = False, notify
        else:
            return error("notify must be true/false (notify on exit) or a list of strings (notify on output pattern "
                         "match).")
    command, timeout = args.get("command"), args.get("timeout")
    if not isinstance(command, str):
        return _error_json(f"Invalid command: expected string, got {type(command).__name__}", status="error")
    if timeout is not None and timeout <= 0:
        return error(f"timeout must be a positive number of seconds (got {timeout}).")
    return Request(command, background, timeout, args.get("workdir") or None, bool(args.get("pty")),
                   bool(notify_on_complete or heartbeat), tuple(str(w) for w in watch or ()), heartbeat,
                   bool(args.get("persist_on_release")))


def _workdir_refusal(workdir: str | None) -> str | None:
    for ch in workdir or "":
        if not (ch.isalnum() or ch in _WORKDIR_SAFE) or ord(ch) < 32 or ord(ch) == 127:
            return _error_json(f"Blocked: workdir contains disallowed character {ch!r}. Use a simple filesystem path "
                               "without shell metacharacters.", status="blocked")
    return None


def _before(ctx: ToolContext, command: str, cwd: str) -> None:
    """The conversation's watch (checkpoints) sees every command before it runs, where it would run;
    the watch decides which commands change files."""
    if ctx.mutations is not None:
        ctx.mutations.before(Mutation("terminal", Path(cwd), command))


def terminal(args: Mapping[str, Any], ctx: ToolContext) -> str:
    request = _parse(args)
    if isinstance(request, str):
        return request
    try:
        pol = policy(ctx.config, ctx.environ)
    except PolicyError as exc:
        return _error_json(f"Failed to execute command: {exc}", status="error")
    promoted, auto = None, False
    if not request.background:
        if (stripped := guards.trailing_amp(request.command)) is not None:
            request = Request(stripped, True, request.timeout, request.workdir, False, False, (), 0, False)
            auto = True
        elif guidance := guards.foreground_guidance(request.command):
            return _error_json(guidance, status="error")
        elif request.timeout and request.timeout > pol.max_foreground_timeout:
            promoted = request.timeout
            request = Request(request.command, True, request.timeout, request.workdir, False, True, (), 0, False)
    try:
        env = environment.hold(ctx, pol)
    except (ImportError, BackendMissing) as exc:
        return _error_json(f"Terminal tool disabled: environment creation failed ({exc})", status="disabled")
    except BackendDegraded as exc:
        return _degraded(exc, pol)
    except BackendError as exc:
        return _error_json(f"Failed to execute command: {exc}", status="error")
    try:
        return _in(ctx, env, pol, request, auto=auto, promoted=promoted)
    finally:
        environment.release(ctx, env)


def _in(ctx: ToolContext, env: environment.Environment, pol: TerminalPolicy, request: Request, *, auto: bool,
        promoted: int | None) -> str:
    """The command run in *env*, which the call holds."""
    if refused := _workdir_refusal(request.workdir):
        return refused
    cwd, fallback = _start_dir(env, request.workdir, ctx)
    if request.workdir and env.backend.caps.host_files and not _usable(cwd):
        return _error_json(f"workdir {request.workdir} does not exist or is not accessible; the command did not run. "
                           "Create it first or pass an existing directory.", exit_code=126, status="error")
    _before(ctx, request.command, cwd)
    try:
        if request.background:
            return _background(ctx, env, request, cwd, fallback, auto=auto, promoted=promoted)
        return _foreground(ctx, env, request, cwd, fallback)
    except BackendDegraded as exc:
        environment.evict(ctx.state, env)   # the next call starts from scratch, as `main` never caches a failed one
        return _degraded(exc, pol)
    except BackendError as exc:
        return _error_json(f"Failed to execute command: {exc}", status="error")


# `main`'s words (tools/terminal_tool_result.py `_ENV_RECREATED_NOTE`, a49a9d79b3, from lobehub#19329).
RECREATED_NOTE = (
    "The execution environment was recreated while running this command (the previous container/sandbox was gone). "
    "Persistent files were restored where the backend supports it, but background processes and any files outside "
    "persisted paths from earlier commands may be lost — verify state before relying on prior work.")


def _degraded(exc: BackendDegraded, pol: TerminalPolicy) -> str:
    if pol.degraded_mode.strip().lower() == "fail":
        return _error_json(f"Failed to execute command: {exc.reason}", status="error")
    return dumps({"output": "", "exit_code": -1, "status": "degraded", "reason": exc.reason,
                  "retry_hint": exc.retry_hint, "error": f"Terminal backend degraded: {exc.reason}"})


def _usable(path: str) -> bool:
    return os.path.isdir(path) and os.access(path, os.X_OK)


def _start_dir(env: environment.Environment, workdir: str | None, ctx: ToolContext
               ) -> tuple[str, dict[str, str] | None]:
    """Where the command starts, and the fallback note when the session's directory is gone (only an
    inherited directory on the host falls back; a named `workdir` is refused by the caller)."""
    wanted = environment.where(env, ctx.state)
    if workdir:
        named = expand_user(workdir, ctx.environ) if env.backend.caps.host_files else workdir
        return os.path.join(wanted, named) if not named.startswith(("/", "~")) else named, None
    if not env.backend.caps.host_files:
        return wanted, None
    used = wanted
    while used and not _usable(used):
        parent = os.path.dirname(used)
        used = "" if parent == used else parent
    used = used or str(ctx.cwd)
    return used, None if used == wanted else {"requested": wanted, "used": used}


def _fallback_note(fallback: dict[str, str]) -> str:
    return (f"Working directory {fallback['requested']} no longer exists or is not accessible; this command ran in "
            f"{fallback['used']} instead, so relative paths resolved there. Check where you are before anything "
            "destructive and `cd` to the intended directory explicitly.")


def _foreground(ctx: ToolContext, env: environment.Environment, request: Request, cwd: str,
                fallback: dict[str, str] | None) -> str:
    timeout = request.timeout or env.policy.timeout
    marker = shell.new_marker()
    with env.lock:
        # The user's computer keeps its own sudo: this host's password and cache never go there (`main` device.py).
        piped = None if env.backend.name == "device" else sudo.piped(request.command, ctx,
                                                                      partial(_nopasswd, env, cwd, ctx))
        command, feed = ((sudo_askpass.with_timeout(piped.command, units.seconds(timeout)), piped.stdin) if piped
                         else (request.command, None))
        if piped is not None and env.backend.name != "local":
            sudo.note_sent(env.backend.name, ctx)
        environment.mask(ctx.state, sudo.secrets(ctx))   # a handed-off or adopted run's notices too
        script = shell.foreground(command, cwd, marker, env.snapshot, save=env.policy.persists_env,
                                  transient=tuple(ctx.state.skill_env))
        def stop() -> bool:
            return ctx.cancel.is_set

        asked = ctx.yield_asked if ctx.async_delivery else None
        adopt = env.policy.background_on_timeout and ctx.async_delivery
        if (asked is not None or adopt) and isinstance(env.backend, Yielding):
            due = time.monotonic() + timeout
            late: list[bool] = []

            def hand_off() -> bool:
                if adopt and time.monotonic() >= due:
                    late.append(True)
                    return True
                return asked is not None and asked()
            # Adopted at its timeout: the backend's own cut-off comes later, so the hand-off is what ends the wait.
            ran = env.backend.run_or_yield(script, Path(cwd), units.seconds(timeout + 60 if adopt else timeout),
                                           stop=stop, hand_off=hand_off, stdin=feed)
            if isinstance(ran, Yielded):
                launch = Launch(request.command, cwd, True, (), 0, False, False, turn=ctx.turn, call=ctx.call_id)
                return _yielded(ctx, env, launch, fallback, ran, marker, timeout if late else None)
            done = ran
        else:
            done = env.backend.run(script, cwd=cwd, timeout=timeout, stop=stop, stdin=feed)
        ended, raw = shell.split_marker(done.output.decode("utf-8", errors="replace"), marker)
        if done.recreated and ended is None and not request.workdir and cwd != env.default_cwd \
                and _gone(env, PurePosixPath(cwd), ctx):
            # The directory went with the old environment, so the script stopped at entering it and the command
            # never ran: it runs once in the new environment's own directory, and the conversation moves there.
            fallback, cwd = {"requested": cwd, "used": env.default_cwd}, env.default_cwd
            environment.moved(env, ctx.state, None)
            script = shell.foreground(command, cwd, marker, env.snapshot, save=env.policy.persists_env,
                                      transient=tuple(ctx.state.skill_env))
            done = replace(env.backend.run(script, cwd=cwd, timeout=timeout, stop=lambda: ctx.cancel.is_set,
                                           stdin=feed), recreated=True)
            ended, raw = shell.split_marker(done.output.decode("utf-8", errors="replace"), marker)
        if ended and not request.workdir:
            environment.moved(env, ctx.state, ended)
    note = ("\n[Command interrupted]" if done.interrupted
            else f"\n[Command timed out after {timeout}s]" if done.timed_out else "")
    noted = sudo.annotated(raw, request.command, piped, ctx)
    seen = _shown(ctx, noted.output, request.command, note, sudo.secrets(ctx))
    approval = ctx.approval_note
    if approval and done.interrupted:
        approval = approval.rstrip(".") + ", then interrupted."
    result = _result(request.command, cwd, done.returncode, seen, ended, fallback, approval,
                     recreated=done.recreated)
    if noted.auth_failed:
        result["sudo_auth_failed"] = True
    if noted.cache_cleared:
        result["sudo_cache_cleared"] = True
    return dumps(result)


# The backends `main` probes for passwordless sudo (`_passwordless_sudo_probe_supported`); elsewhere a person is asked.
_PROBED = frozenset({"local", "docker", "ssh"})


def _nopasswd(env: environment.Environment, cwd: str, ctx: ToolContext) -> bool:
    """`sudo -n true` succeeds where the command runs (sudoers NOPASSWD, or a fresh timestamp): sudo asks nothing.
    Fails closed, within `main`'s 3 s."""
    if env.backend.name not in _PROBED:
        return False
    try:
        done = env.backend.run(shell.background("sudo -n true", cwd, env.snapshot), cwd=cwd, timeout=3,
                               stop=lambda: ctx.cancel.is_set)
    except BackendError:
        return False
    return done.returncode == 0


def _gone(env: environment.Environment, directory: PurePosixPath, ctx: ToolContext) -> bool:
    """Whether *directory* is missing in *env* now (asked of the environment itself, never read from output)."""
    probe = env.backend.run(f"test -d {shlex.quote(str(directory))}", cwd="/", timeout=15,
                            stop=lambda: ctx.cancel.is_set)
    return probe.returncode == 1


def _shown(ctx: ToolContext, raw: str, command: str, note: str, secrets: tuple[str, ...] = ()) -> output.Shown:
    """A foreground command's output as the model is shown it (capped, redacted; *secrets* masked by value)."""
    return output.shown(raw, command, note, ctx, limit=parse_int(ctx.config.get("tool_output.max_bytes"), 50_000),
                        enabled=parse_bool(ctx.config.get("security.redact_secrets"), True), secrets=secrets)


def _yielded(ctx: ToolContext, env: environment.Environment, launch: Launch, fallback: dict[str, str] | None,
             ran: Yielded, marker: str, timed_out: float | None = None) -> str:
    """A person's message arrived while the command ran: it goes on running in the background, the model hears of
    its end (notify_on_complete), and the turn reads the message now. `main`'s keys in `main`'s order (terminal_tool
    `yielded_to_background`). *timed_out*: it was handed over at that timeout instead (`background_on_timeout`)."""
    procs = environment.processes(ctx, env.policy.daemon_term_grace_seconds)
    job = _Unmarked(ran.job, marker)
    printed = job.seed(ran.output)   # a command that ended just before the hand-off has printed the end line too
    proc = procs.hand(job, launch, printed, env.backend.name)
    seen = _shown(ctx, printed.decode("utf-8", errors="replace"), launch.command, "")
    status, note = ("yielded_to_background", YIELDED_NOTE) if timed_out is None else \
        ("backgrounded_on_timeout", TIMED_OUT_NOTE.format(timeout=f"{timed_out:g}"))
    result: dict[str, object] = {"output": seen.text, "exit_code": None, "error": None, "status": status,
                                 "session_id": proc.id, "pid": proc.job.pid, "notify_on_complete": True, "note": note}
    if fallback:
        result["cwd_fallback"] = _fallback_note(fallback)
    return dumps(result)


class _Unmarked:
    """A yielded foreground command's job, read without the end line its script prints last (the marker around the
    directory it ended in): the background process shows what the command printed, nothing of the wrapper."""

    def __init__(self, job: Job, marker: str) -> None:
        self._job, self._output = job, shell.WithoutEnd(marker)
        self.pid, self.stdin, self.interval = job.pid, job.stdin, job.interval

    @property
    def tree(self) -> spawn.Tree | None:
        return self._job.tree

    def seed(self, printed: bytes) -> bytes:
        """What the foreground run read before the hand-off, through the same filter as what follows."""
        return self._output.feed(printed)

    def fileno(self) -> int | None:
        return self._job.fileno()

    def read(self) -> bytes | None:
        chunk = self._job.read()
        if chunk is None:
            return self._output.end() or None
        return self._output.feed(chunk)

    def poll(self) -> int | ExitUnseen | None:
        return self._job.poll()

    def kill(self, grace: float) -> bool:
        return self._job.kill(grace)

    def write(self, data: bytes) -> int:
        return self._job.write(data)

    def close_stdin(self) -> None:
        self._job.close_stdin()

    def release(self) -> None:
        self._job.release()


def _result(command: str, cwd: str, code: int, seen: output.Shown, ended: str | None,
            fallback: dict[str, str] | None, approval: str | None, *, recreated: bool = False) -> dict[str, Any]:
    """output, exit_code, error, then the optional fields, in the order the model has always seen."""
    result: dict[str, Any] = {"output": seen.text, "exit_code": code, "error": None}
    if ended and os.path.realpath(ended) != os.path.realpath(cwd):
        result["cwd"] = ended
    if recreated:
        result["environment_recreated"] = RECREATED_NOTE
    if fallback:
        result["cwd_fallback"] = _fallback_note(fallback)
    if seen.spill_path:
        result["output_total_chars"] = seen.total_chars
        result["full_output_path"] = seen.spill_path
        result["truncation_note"] = (
            f"Output exceeded the capture window (head+tail shown). Full output ({seen.total_chars:,} chars) saved "
            f"to {seen.spill_path} — search it with search_files or page it with read_file instead of re-running "
            "the command.")
    if approval:
        result["approval"] = approval
    meaning = output.exit_meaning(command, code)
    if meaning:
        result["exit_code_meaning"] = meaning
    if code and not meaning and (hint := hints.failure(code, seen.text)):
        result["hint"] = hint
    return result


def _ci_poller(command: str) -> bool:
    has_gh = "gh pr view" in command or "gh pr checks" in command
    has_jq = " jq " in command or "| jq" in command or "$(jq" in command
    return "statusCheckRollup" in command or (has_gh and has_jq)


def _background(ctx: ToolContext, env: environment.Environment, request: Request, cwd: str,
                fallback: dict[str, str] | None, *, auto: bool, promoted: int | None) -> str:
    """Start the process, then report it with `main`'s keys in `main`'s order."""
    normalized = " ".join(request.command.lower().split())
    pty_off = request.pty and normalized.startswith("gh auth login") and "--with-token" in normalized
    pty = request.pty and not pty_off and env.backend.caps.pty
    can_deliver = ctx.async_delivery and not (ctx.environ.get("HERMES_KANBAN_TASK") or "").strip()
    notify, watch = request.notify, request.watch
    flags: dict[str, Any] = {}
    if (notify or watch) and not can_deliver:
        flags = {"notify_on_complete": False, "notify_unsupported": ASYNC_UNSUPPORTED_NOTE}
        notify, watch = False, ()
    if notify and watch:
        flags["watch_patterns_ignored"] = WATCH_CONFLICT
        watch = ()
    procs = environment.processes(ctx, env.policy.daemon_term_grace_seconds)
    launch = Launch(request.command, cwd, notify, watch, request.heartbeat if notify else 0, request.persist, pty,
                    turn=ctx.turn, call=ctx.call_id)
    try:
        proc = procs.start(env.backend, shell.background(request.command, cwd, env.snapshot), launch)
    except (OSError, BackendError) as exc:
        return dumps({"output": "", "exit_code": -1,
                      "error": procs.redact_command(f"Failed to start background process: {exc}")})
    result: dict[str, Any] = {"output": "Background process started", "session_id": proc.id, "pid": proc.job.pid,
                              "exit_code": 0, "error": None}
    if request.persist:
        result["persist_on_release"] = True
    if fallback:
        result["cwd_fallback"] = _fallback_note(fallback)
    if ctx.approval_note:
        result["approval"] = ctx.approval_note
    if pty_off:
        result["pty_note"] = PTY_DISABLED_NOTE
    if auto:
        result["auto_backgrounded"] = AUTO_BACKGROUND_NOTE
    elif not request.notify and not request.watch:
        result["hint"] = SILENT_HINT
    if _ci_poller(request.command):
        result["hint"] = result["hint"] + "\n\n" + CI_POLLER_HINT if result.get("hint") else CI_POLLER_HINT
    result.update(flags)
    if notify:
        result["notify_on_complete"] = True
        if request.heartbeat:
            result["heartbeat_seconds"] = max(request.heartbeat, 60)
    elif request.heartbeat:
        result["heartbeat_ignored"] = HEARTBEAT_IGNORED
    if watch:
        result["watch_patterns"] = list(watch)
    if promoted is not None:
        note = PROMOTED_NOTE if notify else PROMOTED_NOTE_POLL_ONLY
        result["promoted_from_foreground"] = note.format(requested=promoted, cap=env.policy.max_foreground_timeout)
    return dumps(result)
