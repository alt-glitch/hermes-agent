"""process_manage: list, poll, read, wait on, kill and type into the conversation's background
processes (`main`'s actions, result shapes and wording).

Every output the model reads is redacted whole and cut after (TS11). A result the model has seen
in full (wait to the end, a log read to the last line, a kill, an acknowledged poll) is consumed:
its completion notice is not delivered again."""

import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.core import units
from hermes.core.background import (
    Finished,
    NotSent,
    Sent,
    Signalled,
    completion_reason,
    exit_code,
    from_receipt,
    termination_source,
)
from hermes.core.scalars import parse_bool
from hermes.core.text import strip_ansi
from hermes.core.units import epoch_seconds
from hermes.tools.exec import environment
from hermes.tools.exec.policy import PolicyError, policy
from hermes.tools.exec.processes import COMPLETION_CHARS, Proc, Processes, tail_of
from hermes.tools.files.paths import dumps, error
from hermes.tools.registry.types import ToolContext

ACTIONS = ("list", "poll", "log", "wait", "kill", "write", "submit", "close", "handoff")
_PROMOTE_AFTER = 2
STOP_NOTE = (
    "The process is still running and has printed nothing new since your last check. Hermes has turned on "
    "notify_on_complete for it: when it exits, a message with its exit code and final output starts a new turn "
    "automatically, even after you end this turn. Do NOT call process_manage wait or poll on {sid} again, and do not "
    "sleep or loop to wait for it. If you have other work, do it now; otherwise end your turn with a one-line status "
    "and report the result when the completion message arrives.")
_NON_INTERACTIVE = "Pass input non-interactively instead (arguments, a here-doc, or `printf ... | cmd`)."
NO_STDIN = ("This process was started without stdin (terminal background=true without pty=true). Relaunch it with "
            "terminal(background=true, pty=true) to send input.")
REMOTE_STDIN = ("Process stdin not available: it runs on a non-local terminal backend (or was recovered after a "
                f"restart), which has no live stdin. {_NON_INTERACTIVE}")
FINISHED_NO_STDIN = ("Process has already finished. It was started without stdin (terminal background=true without "
                     "pty=true), so if it read stdin, it got end-of-file at once. Relaunch it with "
                     "terminal(background=true, pty=true) to send input.")


@dataclass(frozen=True, slots=True)
class _Receipt:
    """A finished process known only from its saved result."""

    id: str
    command: str
    cwd: str
    started: float
    state: Finished
    output: str
    notify: bool


def _not_found(ref: str) -> dict[str, Any]:
    return {"status": "not_found", "error": f"No process with ID {ref}"}


def process_manage(args: Mapping[str, Any], ctx: ToolContext) -> str:
    action = args.get("action", "")
    ref = str(args.get("session_id")) if args.get("session_id") is not None else ""
    procs = environment.processes(ctx, _grace(ctx))
    if action == "list":
        return dumps({"processes": _list(procs)})
    if action == "handoff":
        if not ref:
            return error("session_id is required for handoff")
        return dumps({"status": "error", "error": "handoff is only available to a running subagent with a live "
                                                  "parent; you are not one."})
    if action not in ACTIONS:
        return error(f"Unknown process action: {action}. Use: list, poll, log, wait, kill, write, submit, close, "
                     "handoff")
    if not ref:
        return error(f"session_id is required for {action}")
    target = procs.find(ref) or _receipt(procs, ref)
    if target is None:
        return dumps(_not_found(ref))
    if action in ("write", "submit", "close"):
        return dumps(_stdin(procs, target, action, str(args.get("data", ""))))
    result = _ACTIONS[action](procs, target, args, ctx)
    if isinstance(target, Proc) and action in ("poll", "wait"):
        result = _quiet_policy(target, action, result, ctx)
    return dumps(result)


def _grace(ctx: ToolContext) -> float:
    try:
        return policy(ctx.config, ctx.environ).daemon_term_grace_seconds
    except PolicyError:
        return 2.0


def _receipt(procs: Processes, ref: str) -> _Receipt | None:
    data = procs.receipt(ref)
    if data is None:
        return None
    state = from_receipt(int(data.get("exit_code") or 0), str(data.get("completion_reason") or "exited"),
                         str(data.get("termination_source") or ""), epoch_seconds(float(data.get("started_at") or 0)))
    return _Receipt(str(data.get("id")), str(data.get("command") or ""), str(data.get("cwd") or ""),
                    float(data.get("started_at") or 0), state, str(data.get("output") or ""),
                    bool(data.get("notify_on_complete")))


# --- views --------------------------------------------------------------------------------------


def _text(procs: Processes, target: Proc | _Receipt) -> str:
    """The whole retained output, ANSI stripped and redacted for what the command printed."""
    if isinstance(target, _Receipt):
        return strip_ansi(target.output)
    return procs.redact_as(target.tail.text, target.launch.command)


def _command(procs: Processes, target: Proc | _Receipt) -> str:
    return procs.redact_command(target.launch.command) if isinstance(target, Proc) else target.command


def _head(procs: Processes, target: Proc | _Receipt) -> dict[str, Any]:
    running = isinstance(target, Proc) and target.running
    return {"session_id": target.id, "command": _command(procs, target), "status": "running" if running else "exited"}


def _exit_fields(target: Proc | _Receipt) -> dict[str, Any]:
    state = target.state if isinstance(target, _Receipt) else target.completion.get()
    assert state is not None
    return {"exit_code": exit_code(state), "completion_reason": completion_reason(state),
            "termination_source": termination_source(state)}


def _completion_output(procs: Processes, target: Proc | _Receipt) -> dict[str, Any]:
    output, cut = tail_of(_text(procs, target), COMPLETION_CHARS)
    return {"output": output, **({"output_cut": cut} if cut else {})}


def _started(target: Proc | _Receipt) -> float:
    return target.started


# --- actions ------------------------------------------------------------------------------------


def _list(procs: Processes) -> list[dict[str, Any]]:
    rows = []
    for proc in procs.all():
        procs.settle(proc)
        entry: dict[str, Any] = {
            "session_id": proc.id, "command": procs.redact_command(proc.launch.command)[:200], "cwd": proc.launch.cwd,
            "pid": proc.job.pid, "owner_task_id": proc.owner,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(proc.started)),
            "uptime_seconds": int(time.time() - proc.started), "status": "running" if proc.running else "exited",
            "output_preview": procs.redact_as(proc.tail.text, proc.launch.command)[-200:]}
        if proc.launch.watch and not proc.watch_off:
            entry.update(watch_patterns=list(proc.launch.watch), watch_hit=proc.watch_hits > 0)
        if proc.notify:
            entry["notify_on_complete"] = True
        if proc.launch.persist:
            entry["persist_on_release"] = True
        if (state := proc.completion.get()) is not None:
            entry.update(exit_code=exit_code(state), exited_at=state.at, completion_reason=completion_reason(state))
        rows.append(entry)
    return rows


def _poll(procs: Processes, target: Proc | _Receipt, args: Mapping[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    if isinstance(target, Proc):
        procs.settle(target)
    result = {**_head(procs, target), "pid": target.job.pid if isinstance(target, Proc) else None,
              "uptime_seconds": int(time.time() - _started(target)), "output_preview": _text(procs, target)[-1000:]}
    if result["status"] == "exited":
        result.update(_exit_fields(target))
        if isinstance(target, Proc) and args.get("acknowledge") is True:
            target.consumed = True
    return result


def _log(procs: Processes, target: Proc | _Receipt, args: Mapping[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    if isinstance(target, Proc):
        procs.settle(target)
    offset, limit = args.get("offset"), args.get("limit", 200)
    limit = limit if isinstance(limit, int) and not isinstance(limit, bool) else 200
    lines = _text(procs, target).splitlines()
    if offset is None and limit > 0:
        selected, seen_end = lines[-limit:], True
    else:
        start = offset if isinstance(offset, int) and not isinstance(offset, bool) else 0
        selected = lines[start:start + limit]
        seen_end = not lines or (bool(selected) and slice(start, start + limit).indices(len(lines))[1] == len(lines))
    result = {**_head(procs, target), "output": "\n".join(selected), "total_lines": len(lines),
              "showing": f"{len(selected)} lines"}
    if isinstance(target, Proc) and result["status"] == "exited" and seen_end:
        target.consumed = True
    return result


def _wait_cap(ctx: ToolContext) -> int:
    try:
        return policy(ctx.config, ctx.environ).timeout
    except PolicyError:
        return 180


def _wait(procs: Processes, target: Proc | _Receipt, args: Mapping[str, Any], ctx: ToolContext) -> dict[str, Any]:
    timeout, cap = args.get("timeout"), _wait_cap(ctx)
    if timeout is not None and timeout <= 0:
        return {"status": "error", "error": f"timeout must be positive (got {timeout})"}
    clamp = f"Requested wait of {timeout}s was clamped to configured limit of {cap}s" if timeout and timeout > cap \
        else None
    window = min(timeout, cap) if timeout else cap
    if isinstance(target, Proc):
        procs.wait(target, units.seconds(window), lambda: ctx.cancel.is_set)
    if not isinstance(target, Proc) or not target.running:
        if isinstance(target, Proc):
            target.consumed = True
        result = {"status": "exited", "command": _command(procs, target), **_exit_fields(target),
                  **_completion_output(procs, target)}
        return {**result, **({"timeout_note": clamp} if clamp else {})}
    if ctx.cancel.is_set:
        result = {"status": "interrupted", "command": _command(procs, target),
                  "output": _text(procs, target)[-1000:], "note": "User sent a new message -- wait interrupted"}
        return {**result, **({"timeout_note": clamp} if clamp else {})}
    note = (f"Wait window of {window}s elapsed — the process is still running. This is not an error. Uptime: "
            f"{int(time.time() - target.started)}s." + (
                " notify_on_complete is set: you will be notified on exit — do more work instead of waiting again."
                if target.notify else " Poll again later or use terminal(background=true, notify_on_complete=true) "
                                      "next time for automatic notification."))
    return {"status": "timeout", "command": _command(procs, target), "output": _text(procs, target)[-1000:],
            "process_running": True, "timeout_note": f"{clamp}. {note}" if clamp else note}


def _kill(procs: Processes, target: Proc | _Receipt, _args: Mapping[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    if isinstance(target, Proc) and procs.settle(target) is None:
        survivors = procs.kill(target)
        if survivors:
            alive = ", ".join(map(str, survivors))
            return {"status": "error", "error": f"Kill incomplete: {len(survivors)} process(es) still alive ({alive}); "
                                                "session running",
                    "session_id": target.id, "survivors": survivors, "process_running": True}
        target.consumed = True
        state = target.completion.get()
        if isinstance(state, Signalled) and state.stopped_by == "model":
            return {"status": "killed", "session_id": target.id, "completion_reason": "killed",
                    "termination_source": "process.kill", **_completion_output(procs, target)}
    if isinstance(target, Proc):
        target.consumed = True
    return {"status": "already_exited", "command": _command(procs, target), **_exit_fields(target),
            **_completion_output(procs, target)}


_ACTIONS = {"poll": _poll, "log": _log, "wait": _wait, "kill": _kill}


def _stdin(procs: Processes, target: Proc | _Receipt, action: str, data: str) -> dict[str, Any]:
    if isinstance(target, _Receipt):
        return {"status": "already_exited", "error": FINISHED_NO_STDIN}
    pty = target.job.stdin == "pty"
    text = "" if action == "close" else data + (("\r" if pty else "\n") if action == "submit" else "")
    match procs.send(target, text, eof=action == "close"):
        case Sent(closed=True):
            return {"status": "ok", "message": "EOF sent" if pty else "stdin closed"}
        case Sent(written=written):
            return {"status": "ok", "bytes_written": written}
        case NotSent(reason="finished"):
            return {"status": "already_exited",
                    "error": "Process has already finished" if target.job.stdin is not None else FINISHED_NO_STDIN}
        case NotSent(reason="no_stdin"):
            return {"status": "error", "error": NO_STDIN}
        case NotSent(reason="remote"):
            return {"status": "error", "error": REMOTE_STDIN}
        case NotSent(detail=detail):
            return {"status": "error", "error": detail}


def _quiet_policy(proc: Proc, action: str, result: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """After two wait/poll results in a row with nothing new from a running process, turn notify on
    and tell the model to stop checking (only where a notice can reach it)."""
    running = result.get("status") == ("timeout" if action == "wait" else "running")
    if not running:
        if result.get("status") != "interrupted":
            proc.quiet_checks, proc.last_total = 0, proc.tail.total
        return result
    proc.quiet_checks = proc.quiet_checks + 1 if proc.tail.total == proc.last_total else 0
    proc.last_total = proc.tail.total
    enabled = parse_bool(ctx.config.get("terminal.process_wait_auto_notify"), True)
    deliverable = ctx.async_delivery and not (ctx.environ.get("HERMES_KANBAN_TASK") or "").strip()
    if proc.quiet_checks < _PROMOTE_AFTER or not enabled or not deliverable:
        return result
    with proc.lock:
        if not proc.running:
            return result
        proc.notify = True
    note = STOP_NOTE.format(sid=proc.id)
    result["notify_on_complete"] = True
    if action == "wait":
        clamp = str(result.get("timeout_note", ""))
        result["timeout_note"] = (clamp.split(". Wait window", 1)[0] + ". " if clamp.startswith("Requested wait")
                                  else "") + note
    else:
        result["note"] = note
    return result

