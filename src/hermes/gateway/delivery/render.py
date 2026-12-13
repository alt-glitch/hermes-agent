"""The text a chat platform shows for a thing a user sees: one function per value type, nothing composed elsewhere.

The product catalogue (`plans/product.md`, "Surfaces", the chat column) declares each value once in the package
that owns it; a surface decides how it looks, never what it is. For a chat platform that is Markdown text in
`main`'s words (`locales/en.yaml`), which the adapter then renders to its markup. Nobody parses this text back.

Values rendered here:
- a background process (`hermes.core.background.Process`): its end, as `main`'s gateway tells the chat
  (`gateway/run.py` `_format_concise_process_notification`, `gateway/run_notifications.py`
  `_format_process_final_message`, `_format_process_running_message`), by the profile's
  `display.background_process_notifications` mode.
"""

from collections.abc import Mapping
from typing import Final, Literal, assert_never

from hermes.core.background import Exited, Lost, Process, Running, Signalled, exit_code
from hermes.core.units import Seconds, seconds

type ProcessNotices = Literal["off", "concise", "all", "result", "error"]
"""`display.background_process_notifications` (`HERMES_BACKGROUND_NOTIFICATIONS` over it): what the chat is told
about a background process: nothing, a one-line status (failures add the last lines), the status and its final
output (`all` also while it runs, `result` at its end, `error` at its end only when it failed)."""
PROCESS_NOTICES: Final[tuple[ProcessNotices, ...]] = ("off", "concise", "all", "result", "error")

FINISHED: Final = "✅ Background task finished"                  # gateway.background.task_finished
FAILED: Final = "❌ Background task failed"                      # gateway.background.task_failed
EXIT_CODE: Final = "exit {code}"                                 # gateway.background.exit_code
LAST_OUTPUT: Final = ". Last output:\n```\n{tail}\n```"         # gateway.background.last_output
RERUN_HINT: Final = "\nAsk me to rerun it or show the full log."  # gateway.background.rerun_hint
FINAL_OUTPUT: Final = "{header}\n\nFinal output:\n```\n{output}\n```"   # gateway.background.final_output
STILL_RUNNING: Final = "⏳ Background task still running"         # gateway.background.still_running
RECENT_OUTPUT: Final = "{header}\n\nRecent output:\n```\n{output}\n```"  # gateway.background.recent_output

FINAL_TAIL: Final = 1000
RUNNING_TAIL: Final = 500
COMMAND_CHARS: Final = 80


def process_notices(display: Mapping[str, object], environ: Mapping[str, str]) -> ProcessNotices:
    """The profile's mode: the variable, else `display.background_process_notifications` (`false` is `off`), else
    `concise`; an unknown word is `concise`, as `main` reads it."""
    raw: object = environ.get("HERMES_BACKGROUND_NOTIFICATIONS") or display.get("background_process_notifications")
    word = "off" if raw is False else str(raw or "concise").strip().lower()
    return next((mode for mode in PROCESS_NOTICES if mode == word), "concise")


def process_finished(process: Process, mode: ProcessNotices) -> str | None:
    """What the chat is told when *process* ends, or None when this mode says nothing about this end."""
    state = process.state
    match state:
        case Running():
            return None
        case Exited() | Signalled() | Lost():
            pass
        case _:
            assert_never(state)
    code = exit_code(state)
    failed = code != 0
    if mode == "off" or (mode == "error" and not failed):
        return None
    took = seconds(max(0.0, state.at - process.started_at))
    tail = process.output.tail[-FINAL_TAIL:]
    if mode == "concise":
        return _status(process.command, code, tail, took)
    header = _status(process.command, code, "", took)
    return FINAL_OUTPUT.format(header=header, output=tail.strip()) if tail.strip() else header


def process_running(process: Process) -> str:
    """The `all` mode's update while *process* runs: the status line and what it printed last."""
    command = _short(process.command)
    header = STILL_RUNNING + (f" — `{command}`" if command else "")
    tail = process.output.tail[-RUNNING_TAIL:].strip()
    return RECENT_OUTPUT.format(header=header, output=tail) if tail else header


def _status(command: str, code: int, output: str, took: Seconds) -> str:
    """`main`'s one line: finished or failed, the command on one line, the duration, the exit code of a failure;
    a failure adds its last five non-empty lines (at most 500 characters) and the offer to rerun."""
    failed = code != 0
    parts = [FAILED if failed else FINISHED]
    if short := _short(command):
        parts.append(f"— `{short}`")
    details = [_duration(took)]
    if failed:
        details.append(EXIT_CODE.format(code=code))
    parts.append(f"({', '.join(details)})")
    text = " ".join(parts)
    if failed and output:
        tail = "\n".join([line for line in output.strip().splitlines() if line.strip()][-5:])[-500:]
        if tail:
            text += LAST_OUTPUT.format(tail=tail)
    return text + RERUN_HINT if failed else text


def _duration(took: Seconds) -> str:
    secs = int(took)
    if secs >= 3600:
        return f"{secs // 3600}h {(secs % 3600) // 60}m"
    if secs >= 60:
        return f"{secs // 60}m {secs % 60}s"
    return f"{secs}s"


def _short(command: str) -> str:
    one_line = " ".join(command.split())
    return one_line[:COMMAND_CHARS - 1] + "…" if len(one_line) > COMMAND_CHARS else one_line
