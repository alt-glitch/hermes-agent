"""The words of a background process's completion notice, made from the process as a value
(`hermes.core.background.Process`, the catalogue's §5: its id, its redacted command, how it ended, its
output by reference with a redacted tail), never from a string the tools wrote. `main`'s wording
(`agent/completion_notices/rendering.py`), byte for byte.
"""

from hermes.core.background import Finished, Process, Running, completion_reason, exit_code, termination_source


def finished(process: Process) -> str | None:
    """The notice body for *process* once it ended (None while it runs)."""
    state = process.state
    if isinstance(state, Running):
        return None
    return _ended(process, state)


def _ended(process: Process, state: Finished) -> str:
    code, reason, source = exit_code(state), completion_reason(state), termination_source(state)
    status = (f"terminated by {source or 'Hermes'}" if reason == "killed"
              else "marked lost because the process backend disappeared" if reason == "lost"
              else "completed normally" if code == 0 else "exited")
    signal = ", SIGTERM" if code in (-15, 143) else ""
    output, cut = process.output.tail, process.output.tail_cut
    shown = (f"...(first {cut} characters cut — process_manage(action=\"log\", session_id=\"{process.id}\") has the "
             f"full output)\n{output}") if cut else output
    return (f"Background process {process.id} {status} (exit code {code}{signal}).\n"
            f"Command: {process.command}\nOutput:\n{shown}")
