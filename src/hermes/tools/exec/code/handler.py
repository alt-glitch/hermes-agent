"""The execute_code handler and its approval request.

A script runs on the configured terminal backend. Locally it runs in the conversation's session
kernel (state survives between calls; `reset` starts a fresh one); elsewhere it is shipped and run
once. Its `hermes_tools` calls come back through `run_tool`, so the approval gate and the same
handlers apply. `code_execution.timeout` bounds the call and `code_execution.max_tool_calls` its
tool calls; output is redacted before it is cut."""

import json
import os
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core import units
from hermes.core.config.views import ConfigRoot
from hermes.tools.exec.code import calls as _calls
from hermes.tools.exec.code import kernel as _kernel
from hermes.tools.exec.code import output, remote
from hermes.tools.registry.types import ToolContext

_KERNEL, _CLOSER = "code.kernel", "code.closer"
_MODES = ("project", "strict")


def _error(message: str) -> str:
    from hermes.tools.registry.dispatch import tool_error

    return tool_error(message)


def _failure(error: str, *, made: int = 0, duration: float = 0) -> str:
    return json.dumps({"status": "error", "error": error, "tool_calls_made": made, "duration_seconds": duration},
                      ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class Settings:
    """`code_execution.*`, read once per call."""

    timeout: float = 300
    max_tool_calls: int = 50
    mode: str = "project"
    idle_timeout: float = 1800

    @classmethod
    def parse(cls, config: Any) -> Settings:
        section = config.get("code_execution")
        section = section if isinstance(section, dict) else {}

        def number(key: str, default: float) -> float:
            try:
                return max(1.0, float(section.get(key, default)))
            except (TypeError, ValueError):
                return default
        mode = str(section.get("mode", "project")).strip().lower()
        return cls(timeout=number("timeout", 300), max_tool_calls=int(number("max_tool_calls", 50)),
                   mode=mode if mode in _MODES else "project", idle_timeout=number("kernel_idle_timeout", 1800))


def guard(args: Mapping[str, Any], ctx: ToolContext) -> Any:
    """The whole script is one approval request; a sandbox that cannot touch this host says so."""
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        return None  # the handler refuses it before anything runs
    from hermes.tools.approval import Kind, Request
    from hermes.tools.exec import isolated

    return Request(Kind.CODE, code, isolated=isolated(ctx.config, ctx.environ))


def execute_code(args: Mapping[str, Any], ctx: ToolContext) -> str:
    if "code" not in args and "command" in args:
        return _error("execute_code received a 'command' parameter, but it requires Python source in 'code'. Use "
                      "terminal(command=...) for shell commands; for Python, retry as execute_code(code=...).")
    code = args.get("code", "")
    if code is not None and not isinstance(code, str):
        return _error(f"execute_code received a {type(code).__name__} in 'code', but it requires Python source as a "
                      'string. Retry as execute_code(code="...").')
    if not code or not code.strip():
        return _error("No code provided. execute_code requires a non-empty 'code' parameter containing Python source. "
                      "To run shell commands, use terminal(command=...) instead.")
    from hermes.tools.exec import PolicyError, policy

    try:
        terminal = policy(ctx.config, ctx.environ)
    except PolicyError as exc:
        return _error(f"execute_code refused: {exc} (profile terminal policy unresolved; fix the profile's "
                      "config.yaml / .env and retry)")
    settings = Settings.parse(ctx.config)
    calls = _calls.Calls(ctx, _calls.sandbox_tools(ctx), settings.max_tool_calls)
    if terminal.backend != "local":
        return _run_remote(code, ctx, terminal, settings, calls)
    return json.dumps(_run_local(code, ctx, settings, calls, reset=bool(args.get("reset", False))), ensure_ascii=False)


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
    env = ctx.state.extra.get("exec.environment")
    wanted = [str(p) for p in (getattr(env, "cwd", None), str(ctx.cwd)) if p]
    for directory in wanted:
        if os.path.isdir(directory):
            return directory, "" if directory == wanted[0] else wanted[0]
    return "", wanted[0] if wanted else ""


def _environ(ctx: ToolContext, passthrough: tuple[str, ...]) -> dict[str, str]:
    from hermes.tools.exec import child_environ

    env = child_environ(ctx.environ, passthrough)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
               HERMES_HOME=os.fspath(ctx.home))
    if (zone := ctx.config.view(ConfigRoot).timezone).strip():
        env["TZ"] = zone.strip()
    return env


def _kernel_for(ctx: ToolContext, spec: _kernel.Spec, settings: Settings,
                reset: bool) -> tuple[_kernel.Kernel, bool, bool]:
    """(kernel, reused, state_reset): the conversation's kernel for *spec*, replaced when asked, dead,
    idle past `kernel_idle_timeout`, or started for another spec."""
    from hermes.tools.exec import policy

    current: _kernel.Kernel | None = ctx.state.extra.get(_KERNEL)
    state_reset = current is not None and current.spec == spec and (reset or not current.alive)
    stale = current is not None and (
        current.spec != spec or time.monotonic() - current.last_used > settings.idle_timeout)
    if current is not None and (state_reset or stale):
        ctx.state.extra.pop(_KERNEL, None)
        current.close()
        current = None
    if current is not None:
        return current, True, False
    if _CLOSER not in ctx.state.extra:
        ctx.state.extra[_CLOSER] = True
        ctx.state.on_close(lambda: _close(ctx.state.extra))
    scratch = ctx.environ.get("TMPDIR") or None
    kernel = _kernel.Kernel(spec, _environ(ctx, policy(ctx.config, ctx.environ).env_passthrough), scratch)
    ctx.state.extra[_KERNEL] = kernel
    return kernel, False, state_reset


def _close(extra: dict[str, Any]) -> None:
    if (kernel := extra.pop(_KERNEL, None)) is not None:
        kernel.close()


def _run_local(code: str, ctx: ToolContext, settings: Settings, calls: _calls.Calls, *, reset: bool) -> dict[str, Any]:
    started = time.monotonic()
    mode = settings.mode
    cwd, missing = _directory(ctx, mode)
    spec = _kernel.Spec(_python(mode, ctx.environ), cwd, mode, calls.tools)
    try:
        kernel, reused, state_reset = _kernel_for(ctx, spec, settings, reset)
        settled = kernel.run(code, timeout=units.seconds(settings.timeout), cancelled=lambda: ctx.cancel.is_set,
                             dispatch=calls)
    except OSError as exc:
        _close(ctx.state.extra)
        return json.loads(_failure(str(exc), made=calls.made, duration=round(time.monotonic() - started, 2)))
    kernel.last_used = time.monotonic()
    if settled.status in ("timeout", "interrupted", "error") or settled.payload.get("status") == "exit":
        _close(ctx.state.extra)
    result = _cell_result(ctx, settled, settings, calls, started, kernel={
        "mode": "session", "reused": reused, "execution_count": kernel.count, "state_reset": state_reset})
    if missing:
        used = settled.payload.get("cwd") or cwd or kernel.staging
        result["cwd_fallback"] = (f"Working directory {missing} no longer exists or is not accessible; this script ran "
                                  f"in {used} instead, so relative paths resolved there. Check where you are before "
                                  "anything destructive and use absolute paths, or `os.chdir()` to the intended "
                                  "directory in the script.")
    return result


def _cell_result(ctx: ToolContext, settled: _kernel.Settled, settings: Settings, calls: _calls.Calls, started: float,
                 kernel: dict[str, Any]) -> dict[str, Any]:
    clean = output.redactor(ctx)
    payload = settled.payload
    text, meta = output.capped(clean(str(payload.get("stdout", "")) + settled.raw), Path(os.fspath(ctx.home)))
    stderr = clean(str(payload.get("stderr", "")) + settled.stderr)
    result: dict[str, Any] = {"status": settled.status, "output": text, "exit_code": 0, "tool_calls_made": calls.made,
                              "duration_seconds": round(time.monotonic() - started, 2), "kernel": kernel, **meta}
    if calls.errors:
        result["tool_errors"] = calls.errors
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


def _run_remote(code: str, ctx: ToolContext, terminal: Any, settings: Settings, calls: _calls.Calls) -> str:
    from hermes.tools.exec import environment
    from hermes.tools.exec.backends import BackendError

    started = time.monotonic()
    try:
        env = environment.environment(ctx, terminal)
        if not remote.has_python(env.backend):
            return _failure(f"Python 3 is not available in the {terminal.backend} terminal environment. Install Python "
                            "to use execute_code with remote backends.")
        ran = remote.run(env.backend, code, calls.tools, calls, timeout=units.seconds(settings.timeout),
                          cwd=env.cwd or env.default_cwd, cancelled=lambda: ctx.cancel.is_set)
    except (BackendError, ImportError, OSError) as exc:
        return _failure(str(exc), made=calls.made, duration=round(time.monotonic() - started, 2))
    status = {124: "timeout", 130: "interrupted"}.get(ran.exit_code, "success")
    text, meta = output.capped(output.redactor(ctx)(ran.output), Path(os.fspath(ctx.home)))
    result: dict[str, Any] = {"status": status, "output": text, "exit_code": ran.exit_code,
                              "tool_calls_made": calls.made, "duration_seconds": round(time.monotonic() - started, 2),
                              **meta}
    if calls.errors:
        result["tool_errors"] = calls.errors
    if status == "timeout":
        message = f"Script timed out after {settings.timeout:g}s and was killed."
        result.update(error=message, output=output.with_timeout(text, message))
    elif status == "interrupted":
        reason = "" if ctx.cancel.reason in ("", "interrupted") else ctx.cancel.reason
        result["output"] = output.interrupted(text, reason)
    elif ran.exit_code != 0:
        result.update(status="error", error=f"Script exited with code {ran.exit_code}")
    return json.dumps(result, ensure_ascii=False)
