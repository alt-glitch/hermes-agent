"""Worker processes as the kanban verbs see them: is the one a row names still ours, and stop it.

A row records the worker's pid and a fingerprint, `<instantiation epoch>|<start time>` in `main`'s
format (`unverified` when the start time could not be read). A pid alone is never trusted with a
signal: after a reboot or a long run the number may name another process. Both halves are required to signal. The
process layer rechecks the incarnation at delivery and treats a zombie as already gone.
"""

import os
import signal
import socket
import time

from hermes.core.proc import ProcessId, send_signal
from hermes.store.kanban_writes import UNVERIFIED_WORKER

GRACE = 5.0  # seconds a worker has to exit after SIGTERM before SIGKILL (`main`'s `_poll_worker_exit`)


def alive(pid: int) -> bool:
    return 0 < pid < 2**31 and ProcessId.read(pid) is not None


def start_time(pid: int) -> str | None:
    record = ProcessId.read(pid)
    return str(record.start_ticks) if record and record.start_ticks is not None else None


def _fingerprint(record: ProcessId) -> str:
    if record.start_ticks is None:
        return UNVERIFIED_WORKER
    boot = record.boot_id or ""
    init = (start_time(1) or "") if boot else ""
    epoch = f"{boot}:{init}" if boot or init else ""
    return f"{epoch}|{record.start_ticks}"


def fingerprint(pid: int) -> str:
    record = ProcessId.read(pid)
    return _fingerprint(record) if record else UNVERIFIED_WORKER


def same_process(pid: int, fingerprint: str | None) -> bool | None:
    """Unknown means keep a live claim and never signal on this evidence."""
    if not isinstance(fingerprint, str) or "|" not in fingerprint:
        return None
    current = ProcessId.read(pid)
    if current is None:
        return False
    seen = _fingerprint(current)
    return None if seen == UNVERIFIED_WORKER else seen == fingerprint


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
    if not pid or not 0 < pid < 2**31 or not lock or not lock.startswith(host_prefix()):
        return report
    report["host_local"] = True
    if pid == os.getpid():
        report["signal_refused"] = True
        return report
    current = ProcessId.read(pid)
    if current is None:
        report.update(terminated=True)
        return report
    seen = _fingerprint(current)
    if not isinstance(fingerprint, str) or "|" not in fingerprint or seen == UNVERIFIED_WORKER:
        report["signal_refused"] = True
        return report
    if seen != fingerprint:
        report.update(terminated=True, pid_recycled=True)
        return report
    report["termination_attempted"] = True
    try:
        send_signal(current, signal.SIGTERM)
        deadline = time.monotonic() + GRACE
        while time.monotonic() < deadline and still_running(pid, fingerprint):
            time.sleep(0.05)
        if still_running(pid, fingerprint) and hasattr(signal, "SIGKILL"):
            report["sigkill"] = send_signal(current, signal.SIGKILL)
    except OSError:
        pass
    report["terminated"] = not still_running(pid, fingerprint)
    return report


__all__ = ["GRACE", "alive", "fingerprint", "host_prefix", "same_process", "start_time", "still_running", "terminate"]
