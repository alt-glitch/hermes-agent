"""Worker processes as the kanban verbs see them: is the one a row names still ours, and stop it.

A row records the worker's pid and a fingerprint, `<instantiation epoch>|<start time>` in `main`'s
format (`unverified` when the start time could not be read). A pid alone is never trusted with a
signal: after a reboot or a long run the number may name another process. This build compares the
start-time half (`/proc/<pid>/stat` field 22) and does not signal a process it cannot verify.
"""

import os
import signal
import socket
import time
from pathlib import Path

from hermes.store.kanban_writes import UNVERIFIED_WORKER

GRACE = 5.0  # seconds a worker has to exit after SIGTERM before SIGKILL (`main`'s `_poll_worker_exit`)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def start_time(pid: int) -> str | None:
    """Field 22 of `/proc/<pid>/stat` (clock ticks since boot), None where it cannot be read."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    fields = text[text.rfind(")") + 2 :].split()
    return fields[19] if len(fields) > 19 else None


def same_process(pid: int, fingerprint: str | None) -> bool | None:
    """True when `pid` is the process the fingerprint names, False when the pid was reused, None when
    the fingerprint cannot tell (unverified, or no start time here)."""
    if not fingerprint or fingerprint == UNVERIFIED_WORKER or "|" not in fingerprint:
        return None
    now = start_time(pid)
    if now is None:
        return None
    return fingerprint.rsplit("|", 1)[1] == now


def still_running(pid: int, fingerprint: str | None) -> bool:
    """An unverifiable live worker must not be orphaned by a manual completion."""
    return alive(pid) and same_process(pid, fingerprint) is not False


def host_prefix() -> str:
    """The claim-lock prefix of a claim made on this host (`<host>:`)."""
    return f"{socket.gethostname() or 'unknown'}:"


def terminate(pid: int | None, lock: str | None, fingerprint: str | None) -> dict[str, object]:
    """Stop the worker a reclaimed claim had, when it runs on this host and is provably ours; the report
    is `main`'s (`prev_pid`, `host_local`, `termination_attempted`, `terminated`, `sigkill`, and
    `signal_refused` / `pid_recycled` when they apply)."""
    report: dict[str, object] = {
        "prev_pid": pid or None,
        "host_local": False,
        "termination_attempted": False,
        "terminated": False,
        "sigkill": False,
    }
    if not pid or pid <= 0 or not lock or not lock.startswith(host_prefix()):
        return report
    report["host_local"] = True
    if alive(pid):
        ours = same_process(pid, fingerprint)
        if ours is None:  # never signal a bare number: an unverifiable live worker is left alone
            report["signal_refused"] = True
            return report
        if not ours:
            report.update(terminated=True, pid_recycled=True)
            return report
    report["termination_attempted"] = True
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        report["terminated"] = not alive(pid)
        return report
    deadline = time.monotonic() + GRACE
    while time.monotonic() < deadline and alive(pid):
        time.sleep(0.1)
    if alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
            report["sigkill"] = True
        except OSError:
            pass
    report["terminated"] = not alive(pid)
    return report


__all__ = ["GRACE", "alive", "host_prefix", "same_process", "start_time", "still_running", "terminate"]
