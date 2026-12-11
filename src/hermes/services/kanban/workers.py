"""Worker processes as the kanban verbs see them: is the one a row names still ours, and stop it.

A row records the worker's pid and a fingerprint, `<instantiation epoch>|<start time>` in `main`'s
format (`unverified` when the start time could not be read). A pid alone is never trusted with a
signal: after a reboot or a long run the number may name another process. This build compares the
start-time half (`/proc/<pid>/stat` field 22) and does not signal a process it cannot verify.
"""

import contextlib
import os
import signal
import socket
import time
from pathlib import Path

from hermes.store.kanban_transaction import UNVERIFIED_WORKER

GRACE = 5.0  # seconds a worker has to exit after SIGTERM before SIGKILL (`main`'s `_poll_worker_exit`)


def alive(pid: int) -> bool:
    """The process exists and has not exited. An exited child of this process (a zombie: the dispatcher
    starts its workers and never waits on them) is reaped here and counts as gone."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    if _state(pid) == "Z":
        with contextlib.suppress(ChildProcessError, OSError):
            os.waitpid(pid, os.WNOHANG)
        return False
    return True


def _state(pid: int) -> str | None:
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    fields = text[text.rfind(")") + 2 :].split()
    return fields[0] if fields else None


def start_time(pid: int) -> str | None:
    """Field 22 of `/proc/<pid>/stat` (clock ticks since boot), None where it cannot be read."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    fields = text[text.rfind(")") + 2 :].split()
    return fields[19] if len(fields) > 19 else None


def same_process(pid: int, fingerprint: str | None) -> bool | None:
    """True when `pid` is the process the fingerprint names, False when the pid was reused (another start
    time, or a fingerprint from an earlier boot), None when the fingerprint cannot tell (unverified, or no
    start time here)."""
    if not fingerprint or fingerprint == UNVERIFIED_WORKER or "|" not in fingerprint:
        return None
    now = start_time(pid)
    if now is None:
        return None
    epoch, _, started = fingerprint.rpartition("|")
    if epoch and epoch != instantiation():
        return False
    return started == now


def instantiation() -> str:
    """This machine instantiation (`<boot id>:<pid 1 start>`): changes on every reboot or container
    recreate, so a fingerprint never outlives one (`main`'s `current_instantiation_epoch`)."""
    boot = first = ""
    with contextlib.suppress(OSError):
        boot = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
    first = start_time(1) or ""
    return f"{boot}:{first}" if (boot or first) else ""


def fingerprint(pid: int) -> str:
    """`<instantiation>|<start time>` of a live process (`main`'s format), `unverified` when unreadable."""
    started = start_time(pid)
    return f"{instantiation()}|{started}" if started is not None else UNVERIFIED_WORKER


def running(pid: int, fingerprint: str | None) -> bool:
    """The worker still runs and is not a reused pid (an unverifiable one counts as running: a claim is
    never released beside a possibly live worker)."""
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


__all__ = [
    "GRACE",
    "alive",
    "fingerprint",
    "host_prefix",
    "instantiation",
    "running",
    "same_process",
    "start_time",
    "terminate",
]
