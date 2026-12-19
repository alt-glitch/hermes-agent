"""The execute_code handler and its approval request.

A script runs in the conversation's Python session on its configured terminal backend.
`reset` starts a fresh session. A remote host without background jobs runs the script once.
Its `hermes_tools` calls come back through `run_tool`, so the approval gate and the same
handlers apply. `code_execution.timeout` bounds the call and `code_execution.max_tool_calls` its
tool calls; output is redacted before it is cut."""

import json
import math
import os
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.core.config.store import Config
from hermes.core.config.views import CodeExecutionSection
from hermes.core.json import JsonObject, to_json
from hermes.core.scalars import parse_bool
from hermes.core.units import Seconds, seconds
from hermes.tools.approval import Kind, Request
from hermes.tools.exec import PolicyError, TerminalPolicy, child_environ, environment, isolated, policy
from hermes.tools.exec.backends import BackendError
from hermes.tools.exec.code import calls as _calls
from hermes.tools.exec.code import kernel as _kernel
from hermes.tools.exec.code import output, remote, remote_kernel, signatures
from hermes.tools.exec.code.capacity import Capacity, Limits, Owner
from hermes.tools.exec.code.program import ProgramRun, default_surface
from hermes.tools.registry.dispatch import tool_error
from hermes.tools.registry.types import Status, ToolContext, ToolOutcome
from hermes.tools.registry.verdict import reads_failed

_KERNEL = "code.kernel"
_LOCAL = Capacity[_kernel.Kernel]()
_MODES = ("project", "strict")


def _failure(error: str, *, made: int = 0, duration: float = 0) -> str:
    return json.dumps({"status": "error", "error": error, "tool_calls_made": made, "duration_seconds": duration},
                      ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class Settings:
    """`code_execution.*`, read once per call."""

    timeout: Seconds
    max_tool_calls: int
    mode: str
    limits: Limits
    code_mode: bool = False            # programs call every tool of the conversation (`hermes.tools.exec.code.program`)

    @classmethod
    def parse(cls, config: Config) -> Settings:
        section = config.view(CodeExecutionSection)

        def number(key: str, default: float) -> float:
            candidate = section.unknown.get(key)
            try:
                value = float(candidate) if isinstance(candidate, (int, float, str)) else default
                return max(1.0, value) if math.isfinite(value) else default
            except (ValueError, OverflowError):
                return default

        mode = section.mode.strip().lower()
        return cls(timeout=seconds(number("timeout", 300)), max_tool_calls=int(number("max_tool_calls", 50)),
                   mode=mode if mode in _MODES else "project",
                   limits=Limits(max(1, section.max_session_kernels), seconds(max(1, section.kernel_idle_timeout))),
                   code_mode=parse_bool(section.unknown.get("code_mode")))


def guard(args: Mapping[str, object], ctx: ToolContext) -> Request | None:
    """The whole script is one approval request; a sandbox that cannot touch this host says so."""
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        return None  # the handler refuses it before anything runs

    return Request(Kind.CODE, code, isolated=isolated(ctx.config, ctx.environ))


def execute_code(args: Mapping[str, object], ctx: ToolContext) -> str | ToolOutcome:
    if "code" not in args and "command" in args:
        return tool_error("execute_code received a 'command' parameter, but it requires Python source in 'code'. Use "
                          "terminal(command=...) for shell commands; for Python, retry as execute_code(code=...).")
    code = args.get("code", "")
    if code is not None and not isinstance(code, str):
        return tool_error(f"execute_code received a {type(code).__name__} in 'code', but it requires Python source "
                          'as a string. Retry as execute_code(code="...").')
    if not code or not code.strip():
        return tool_error("No code provided. execute_code requires a non-empty 'code' parameter containing Python "
                          "source. To run shell commands, use terminal(command=...) instead.")

    try:
        terminal = policy(ctx.config, ctx.environ)
    except PolicyError as exc:
        return tool_error(f"execute_code refused: {exc} (profile terminal policy unresolved; fix the profile's "
                          "config.yaml / .env and retry)")
    settings = Settings.parse(ctx.config)
    reset = bool(args.get("reset", False))
    if settings.code_mode:
        return _run_program(code, ctx, terminal, settings, reset=reset)
    calls = _calls.Calls(ctx, _calls.sandbox_tools(ctx), settings.max_tool_calls)
    if terminal.backend != "local":
        return _run_remote(code, ctx, terminal, settings, calls, reset=reset)
    return json.dumps(_run_local(code, ctx, settings, calls, reset=reset), ensure_ascii=False)


def _run_program(code: str, ctx: ToolContext, terminal: TerminalPolicy, settings: Settings, *,
                 reset: bool) -> ToolOutcome:
    """Code mode: the program's calls go through `ProgramRun` (every tool of the conversation, typed failures,
    concurrent reads, a published `Program`); where the program runs is execute_code's, unchanged."""
    surface = ctx.tools or default_surface()
    program = ProgramRun(ctx, surface, settings.max_tool_calls)
    stubs = (signatures.stub(name, surface.served(name) or spec.schema) for name in sorted(program.tools)
             if (spec := surface.lookup(name)) is not None)
    functions = "".join(signatures.function(stub) for stub in stubs if stub is not None)
    with program.attached():
        if terminal.backend != "local":
            result = json.loads(_run_remote(code, ctx, terminal, settings, program, reset=reset, functions=functions))
        else:
            result = _run_local(code, ctx, settings, program, reset=reset, functions=functions)
        match result.get("status"):
            case "success":
                ran = program.end("success")
            case "timeout":
                ran = program.end("timeout")
            case "interrupted":
                ran = program.end("interrupted")
            case _:
                ran = program.end("error", str(result.get("error") or "")[:300])
    text = json.dumps(result, ensure_ascii=False)
    # The program rides with the result so its row stores the calls (D10); the status is read from the text as
    # the registry reads every text result (`verdict.reads_failed`, main's rule).
    return ToolOutcome(text, Status.ERROR if reads_failed("execute_code", text) else Status.OK,
                       shown=ran if ran is not None else ())


# --- the local session kernel --------------------------------------------------------------------


def _python(mode: str, environ: Mapping[str, str]) -> str:
    """Project mode runs the project's activated venv or conda python when there is one."""
    if mode == "project":
        for var in ("VIRTUAL_ENV", "CONDA_PREFIX"):
            root = (environ.get(var) or "").strip()
            for exe in ("python", "python3") if root else ():
                candidate = os.path.join(root, "bin", exe)
                if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                    return candidate
    return sys.executable


def _directory(ctx: ToolContext, mode: str) -> tuple[str, str]:
    """(where the kernel starts, the directory the session expected but which is gone). Project mode
    follows the terminal's `cd`, then the conversation's directory; strict mode its own directory."""
    if mode != "project":
        return "", ""
    wanted = list(dict.fromkeys((str(ctx.workdir), str(ctx.cwd))))
    for directory in wanted:
        if os.path.isdir(directory):
            return directory, "" if directory == wanted[0] else wanted[0]
    return "", wanted[0] if wanted else ""


def _environ(ctx: ToolContext, passthrough: tuple[str, ...]) -> dict[str, str]:

    env = child_environ(ctx.environ, passthrough)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
               HERMES_HOME=os.fspath(ctx.home))
    if isinstance(zone := ctx.config.get("timezone"), str) and zone.strip():
        env["TZ"] = zone.strip()
    return env


def _kernel_for(ctx: ToolContext, spec: _kernel.Spec, owner: Owner[_kernel.Kernel],
                reset: bool) -> tuple[_kernel.Kernel, bool, bool]:
    """(kernel, reused, state_reset): the conversation's kernel for *spec*, replaced when asked, dead,
    idle past `kernel_idle_timeout`, or started for another spec."""

    current = owner.current
    state_reset = current is not None and current.spec == spec and (reset or not current.alive)
    if current is not None and not state_reset and current.spec == spec:
        return current, True, False
    owner.discard()
    scratch = ctx.environ.get("TMPDIR") or None
    kernel = _kernel.Kernel(spec, _environ(ctx, policy(ctx.config, ctx.environ).env_passthrough), scratch)
    owner.current = kernel
    return kernel, False, state_reset


def _run_local(code: str, ctx: ToolContext, settings: Settings, calls: _calls.Calls | ProgramRun, *, reset: bool,
               functions: str | None = None) -> JsonObject:
    started = time.monotonic()
    mode = settings.mode
    cwd, missing = _directory(ctx, mode)
    spec = _kernel.Spec(_python(mode, ctx.environ), cwd, mode, calls.tools, functions)
    candidate = Owner[_kernel.Kernel](ctx.home.key, ctx.delegated)
    owner: Owner[_kernel.Kernel] = ctx.state.extra.setdefault(_KERNEL, candidate)
    if owner is candidate:
        ctx.state.on_close(owner.close)
    with _LOCAL.attach(owner, settings.limits):
        try:
            kernel, reused, state_reset = _kernel_for(ctx, spec, owner, reset)
            settled = kernel.run(code, timeout=settings.timeout, cancelled=lambda: ctx.cancel.is_set,
                                 dispatch=calls, skill_env=ctx.state.skill_env.copy())
        except OSError as exc:
            owner.discard()
            return json.loads(_failure(str(exc), made=calls.made, duration=round(time.monotonic() - started, 2)))
        if settled.status != "success" or settled.payload.get("status") == "exit":
            owner.discard()
        meta: JsonObject = {"mode": "session", "reused": reused, "execution_count": kernel.count,
                            "state_reset": state_reset}
        if owner.lost:
            meta.update(state_lost=True, note="The previous Python session ended. Starting fresh.")
            owner.lost = False
    result = _cell_result(ctx, settled, settings, calls, started, kernel=meta)
    if missing:
        used = settled.payload.get("cwd") or cwd or kernel.staging
        result["cwd_fallback"] = (f"Working directory {missing} no longer exists or is not accessible; this script ran "
                                  f"in {used} instead, so relative paths resolved there. Check where you are before "
                                  "anything destructive and use absolute paths, or `os.chdir()` to the intended "
                                  "directory in the script.")
    return result


def _cell_result(ctx: ToolContext, settled: _kernel.Settled, settings: Settings, calls: _calls.Calls | ProgramRun,
                 started: float, kernel: JsonObject) -> JsonObject:
    clean = output.redactor(ctx)
    payload = settled.payload
    if warning := output.stale_warning(payload.get("stale_modules"), clean):
        kernel["warning"] = warning
    text, meta = output.capped(clean(str(payload.get("stdout", "")) + settled.raw), Path(os.fspath(ctx.home)))
    stderr = clean(str(payload.get("stderr", "")) + settled.stderr)
    result: JsonObject = {"status": settled.status, "output": text, "exit_code": 0, "tool_calls_made": calls.made,
                              "duration_seconds": round(time.monotonic() - started, 2), "kernel": kernel, **meta}
    if calls.errors:
        result["tool_errors"] = to_json(calls.errors)
    if settled.status == "timeout":
        message = (f"Cell timed out after {settings.timeout:g}s; the session kernel was killed and its state was lost. "
                   "The next execute_code call starts a fresh kernel.")
        result.update(exit_code=-1, error=message, output=output.with_timeout(text, message))
    elif settled.status == "interrupted":
        reason = "" if ctx.cancel.reason in ("", "interrupted") else ctx.cancel.reason
        result.update(exit_code=-1, output=output.interrupted(text, reason),
                      error="Interrupted; the session kernel was killed and its state was lost.")
    elif payload.get("status") == "error":
        trace = clean(str(payload.get("traceback", "")))
        result.update(status="error", exit_code=1, error=trace or "Cell raised an exception.",
                      output=f"{text}\n--- stderr ---\n{stderr}{trace}" if stderr or trace else text)
        if hint := output.hint(trace, calls.tools):
            result["hint"] = hint
    elif payload.get("status") == "exit":
        kernel["ended"] = True
        if stderr:
            result["output"] = f"{text}\n--- stderr ---\n{stderr}"
    elif settled.status == "error":
        died = settled.stderr.strip()
        result.update(exit_code=-1, error="The session kernel died while running the cell" + (
            f": {clean(died)}" if died else "."))
    elif stderr:
        result["output"] = f"{text}\n--- stderr ---\n{stderr}"
    return result


# --- other backends ------------------------------------------------------------------------------


def _run_remote(code: str, ctx: ToolContext, terminal: TerminalPolicy, settings: Settings,
                calls: _calls.Calls | ProgramRun, *, reset: bool, functions: str | None = None) -> str:

    started = time.monotonic()
    env: environment.Environment | None = None   # held: not closed as idle while the cell runs
    try:
        env = environment.hold(ctx, terminal)
        if not remote.has_python(env.backend):
            return _failure(f"Python 3 is not available in the {terminal.backend} terminal environment. Install Python "
                            "to use execute_code with remote backends.")
        with env.lock:
            session: remote_kernel.Session | None = ctx.state.extra.get("code.remote")
            if session is None or session.backend is not env.backend:
                session = remote_kernel.Session(env.backend, Owner(ctx.home.key, ctx.delegated))
                ctx.state.extra["code.remote"] = session
                env.on_close(session.close)
            cwd = environment.where(env, ctx.state)
        spec = remote_kernel.Spec(cwd, calls.tools, settings.limits.idle, functions)
        cell = session.execute(spec, code, timeout=settings.timeout, reset=reset, limits=settings.limits,
                               cancelled=lambda: ctx.cancel.is_set, dispatch=calls)
        if cell is not None:
            settled, meta = cell
            result = _cell_result(ctx, settled, settings, calls, started, meta)
            return json.dumps(result, ensure_ascii=False)
        if ctx.cancel.is_set:
            return _failure("Interrupted before the remote session could start.")
        ran = remote.run(env.backend, code, calls.tools, calls, timeout=settings.timeout,
                         cwd=cwd, cancelled=lambda: ctx.cancel.is_set, functions=functions)
    except (BackendError, ImportError, OSError) as exc:
        return _failure(output.redactor(ctx)(str(exc)), made=calls.made, duration=round(time.monotonic() - started, 2))
    finally:
        if env is not None:
            environment.release(ctx, env)
    status = {124: "timeout", 130: "interrupted"}.get(ran.exit_code, "success")
    text, meta = output.capped(output.redactor(ctx)(ran.output), Path(os.fspath(ctx.home)))
    result: JsonObject = {"status": status, "output": text, "exit_code": ran.exit_code,
                              "tool_calls_made": calls.made, "duration_seconds": round(time.monotonic() - started, 2),
                              **meta}
    if calls.errors:
        result["tool_errors"] = to_json(calls.errors)
    if status == "timeout":
        message = f"Script timed out after {settings.timeout:g}s and was killed."
        result.update(error=message, output=output.with_timeout(text, message))
    elif status == "interrupted":
        reason = "" if ctx.cancel.reason in ("", "interrupted") else ctx.cancel.reason
        result["output"] = output.interrupted(text, reason)
    elif ran.exit_code != 0:
        result.update(status="error", error=f"Script exited with code {ran.exit_code}")
    return json.dumps(result, ensure_ascii=False)
